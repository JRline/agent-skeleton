"""The filters on the queries the kit writes itself (`lookup`, `profile`): the same rule as for a script.

A dataset's file names its `required_filters`. A query the kit writes takes each one from the file's `default_filters`
or from `--where`; when neither gives it, the query is not written and the agent is told what to ask the analyst. A
required column is never left out, matched with itself, or split by over the whole table to get round the rule. The
one exception: the file allows `(or GROUP BY)` for a column, and that very column is the one being listed.

`datalake.check_required_filters` checks the SQL once more where it is sent.
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import sqlglot
from sqlglot import exp

from agent import connectors, dialects
from agent.connectors import FIXED
from agent.connectors.columns import date_form


class NeedsFilter(ValueError):
    """A required filter has no value: `columns` are the ones to ask for."""

    def __init__(self, message: str, columns: list[str]):
        super().__init__(message)
        self.columns = columns


def plain(column: str) -> str:
    if not re.fullmatch(r"[^\W\d]\w*", column):
        raise ValueError(f"{column!r}: the kit cannot read a column with this name.")
    return column


def declared(ds) -> list[str]:
    """The columns the dataset's file declares as names, filters or dates, and those its list marks Fixed or Scan: the ones
    `--where` may filter on."""
    cols = [c for levels in ds.dimensions for c in levels] + [c for g in ds.required for c in g if c != "GROUP BY"]
    cols += [c for c in (ds.partition_column, ds.date_column) if c] + [c.name for c in ds.columns.values() if c.kind]
    return list({c.lower(): c for c in reversed(cols)}.values())[::-1]


def day(text: str, ds=None) -> date:
    """A date as the dataset writes it: its column list may name another form than YYYY-MM-DD."""
    try:
        return ds.day(text) if ds else date.fromisoformat(text.strip())
    except ValueError:
        form = date_form(ds.column(ds.date_column)) if ds else ""
        raise ValueError(f"{text!r} is not a date: write {form or 'YYYY-MM-DD'}.") from None


def conditions(ds, where: list[str] | None) -> tuple[dict[str, str], int | None]:
    """The `--where` items (`column=value`; `date=first..last`; one column given twice means either value) as SQL
    conditions, one per declared column, and how many days they cover (None: no date given)."""
    given: dict[str, list[str]] = {}
    for item in where or []:
        name, sep, value = (x.strip() for x in item.partition("="))
        column = next((c for c in declared(ds) if c.lower() == name.lower()), None)
        if not sep or not value or "\\" in value:
            raise ValueError(f"--where {item!r}: write <column>=<value>, or <date column>=<first>..<last>.")
        if column is None and ds.columns:           # the list recommends columns: another one is pointed out in the message
            column = name
        if column is None:
            raise ValueError(f"--where {item!r}: filter on a column the dataset's file declares: {', '.join(declared(ds))}.")
        given.setdefault(plain(column), []).append(value)
    out, days = {}, None
    for column, values in given.items():
        if column == ds.date_column:
            first, _, last = values[0].partition("..")
            if len(values) == 1 and last:
                a, b = day(first, ds), day(last, ds)
                out[column], days = f"{column} BETWEEN '{first.strip()}' AND '{last.strip()}'", (b - a).days + 1
                continue
            for v in values:
                day(v, ds)
            days = len(values)
        marked = ds.column(column)
        if marked and marked.kind == FIXED and (wrong := [v for v in values if v not in marked.values]):
            raise ValueError(f"--where {column}={wrong[0]}: the data specification lists only {', '.join(marked.values)}.")
        quoted = ", ".join("'" + v.replace("'", "''") + "'" for v in values)
        out[column] = f"{column} = {quoted}" if len(values) == 1 else f"{column} IN ({quoted})"
    return out, days


def _defaults(ds) -> list[tuple[set[str], str]]:
    """The dataset's default filters, one condition at a time, each with the columns it is on."""
    if not ds.defaults:
        return []
    try:
        name = dialects.reads(dialects.named(connectors.enabled()[ds.connector])) or None
        node = sqlglot.condition(ds.defaults, dialect=name)
    except (sqlglot.errors.SqlglotError, KeyError, ValueError):
        return [({c.lower() for c in declared(ds) if re.search(rf"\b{re.escape(c)}\b", ds.defaults, re.I)}, ds.defaults)]
    parts = list(node.flatten()) if isinstance(node, exp.And) else [node]
    return [({c.name.lower() for c in p.find_all(exp.Column)}, p.sql(dialect=name)) for p in parts]


def clause(ds, where: list[str] | None = None, listed: list[str] | None = None) -> str:
    """The WHERE conditions of a query the kit writes on this dataset: its defaults, with `where` in place of the
    default on the same column. `listed`: the columns the query groups by. Raises NeedsFilter when a required column
    has no value."""
    chosen, _ = conditions(ds, where)
    low = {c.lower() for c in chosen}
    kept = [(cols, text) for cols, text in _defaults(ds) if not cols & low]
    have = low.union(*(cols for cols, _ in kept)) if kept else low
    missing = []
    for options in ds.required:
        cols = [c for c in options if c != "GROUP BY"]
        split = "GROUP BY" in options and any(c.lower() in {x.lower() for x in listed or []} for c in cols)
        if not split and not any(c.lower() in have for c in cols):
            missing.append(" or ".join(cols))
    if missing:
        example = " ".join(f'"{m.split(" or ")[0]}=<value>"' for m in missing)
        raise NeedsFilter(
            f"NEEDS A FILTER: the data specification of {ds.name} requires a filter on {', '.join(missing)}, and gives no "
            f"default for it. Nothing was read. Use the value the analyst agreed, or ask them, then add `--where {example}`.",
            [m.split(" or ")[0] for m in missing])
    return " AND ".join([*(text for _, text in kept), *chosen.values()])


def known(ds, columns: list[str], state: Path) -> dict[str, list[str]]:
    """The values today's profile holds for these columns (its dictionary and its dates per split). Reads nothing new."""
    from . import profile
    out, frame, prof = {}, profile.dictionary(state, ds.name), profile.cached(state, ds.name) or {}
    for c in columns:
        if (marked := ds.column(c)) and marked.kind == FIXED:
            out[c] = list(marked.values)
        elif frame is not None and c in frame.columns:
            out[c] = sorted(v for v in frame[c].unique() if v)
        elif found := sorted({r[c] for r in prof.get("dates", []) if r.get(c)}):
            out[c] = found
        elif c == ds.date_column and prof.get("dates"):
            out[c] = [_latest(ds, [r["latest_date"] for r in prof["dates"]])]
    return out


def _latest(ds, dates: list[str]) -> str:
    try:
        return max(dates, key=ds.day)
    except ValueError:                       # not in the form the file says: as text, as before
        return max(dates)


def explain(error: NeedsFilter, ds, state: Path) -> NeedsFilter:
    """The same error with the values the analyst can choose from, where the kit has seen them."""
    seen = known(ds, error.columns, state)
    if not seen:
        return error
    return NeedsFilter(f"{error} Values loaded: " + "; ".join(
        f"{c}: {', '.join(v[:12])}{', ...' if len(v) > 12 else ''}" for c, v in seen.items()) + ".", error.columns)
