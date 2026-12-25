"""One query the agent writes to look around: `kit query "SELECT ..."`, then `kit run --plan <code>` after the yes.

The dataset files give the principles (what may be read, required filters, how not to double count), not everything the
source holds. So while a request is vague, or a result needs explaining, the agent writes its own small query, in the
source's own SQL dialect, and it takes the same path as an analysis: checked here, shown in the chat, approved, sent.

The check: one SELECT that parses in that dialect, on documented datasets of one source, with every required filter.
What it cannot judge it says to the analyst (`notes`): amounts, a long or open date range, columns the dataset's file does
not describe, functions the parser does not know. At most ROWS rows come back. The result is kept for a day in
`.kit/queries/`; names seen in it count as known names (kit/settle.py). It is for looking, never an answer: with
`--answer "<title>"` the kit writes the query into a script instead, and the answer comes from there (kit/api.py `ask`).
"""
from __future__ import annotations

import difflib
import json
import re
import time
from pathlib import Path

import sqlglot
from sqlglot import exp

from agent import connectors, datalake, dialects
from agent.connectors import SCAN

from . import filters, gate, private_folder, runner, scan

ROWS = 5_000                # rows one query may bring back
SHOWN = 50                  # rows printed
FRESH_S = 24 * 3600
MAX_DAYS = 31               # a longer range is pointed out to the analyst


def clean(sql: str) -> str:
    return sql.strip().rstrip(";").strip()


def problem(sql: str, state: Path, look: bool = False) -> str | None:
    """Why this query cannot be proposed, with the values a missing required filter could have. `look`: a query to look
    around with, which also keeps to what the dataset's column list allows to be listed (kit/scan.py)."""
    found = datalake.static_problem(sql) or (scan.problem(sql) if look else None)
    if not found or "needs a filter on" not in found:
        return found
    seen = {}
    for ds in _datasets(datalake.parse(sql)[0]):
        cols = [c for group in ds.required for c in group if c != "GROUP BY"]
        cols += [f for c in ds.columns.values() for f in c.filters if look and f not in cols]
        seen.update(filters.known(ds, cols, state))
    values = "; ".join(f"{c}: {', '.join(v[:12])}{', ...' if len(v) > 12 else ''}" for c, v in seen.items())
    return ("NEEDS A FILTER: the data specification requires it. " + found + " Use the value the analyst agreed, or ask them."
            + (f" Values loaded: {values}." if values else ""))


def _datasets(tree) -> list:
    known = connectors.datasets()
    return [known[n] for n in dict.fromkeys(datalake._tables(tree)) if n in known]


def documented(ds) -> set[str]:
    """The columns a dataset's file describes: its column list, else every word its text has in backticks."""
    told = {c.lower() for c in filters.declared(ds)}
    return told | {c.lower() for c in ds.columns} if ds.columns else told | {t.lower() for t in re.findall(r"`(\w+)`", ds.body)}


def conditions(sql: str) -> list[str]:
    """What the query selects, in lines the analyst can read without SQL: the conditions this query chose, then the ones the
    dataset's file sets by default. Taken from the SQL that is sent, not from the agent's words."""
    tree, dialect = datalake.parse(sql)
    text = lambda node: node.sql(dialect=dialect or None).replace('"', "")
    split = lambda node: list(node.flatten()) if isinstance(node, exp.And) else [node]
    usual = set()
    for ds in _datasets(tree):
        if ds.defaults:
            usual |= {text(c) for c in split(sqlglot.parse_one(f"SELECT 1 FROM t WHERE {ds.defaults}").args["where"].this)}
    found = [text(c) for w in tree.find_all(exp.Where) for c in split(w.this)]
    chosen = [c for c in dict.fromkeys(found) if c not in usual]
    standard = [c for c in dict.fromkeys(found) if c in usual]
    return ([f"- **Selects:** {'; '.join(chosen)}"] if chosen else []) + (
        [f"- **Usual filters:** {'; '.join(standard)}"] if standard else [])


def notes(sql: str, look: bool = True) -> list[str]:
    """What the analyst should know before a yes: the things the kit can see but not judge. `look`: a query to look around
    with, not the answer's own."""
    tree, _ = datalake.parse(sql)
    out, used = [], _datasets(tree)
    if look and any(tree.find_all(exp.Sum, exp.Avg, exp.Min, exp.Max, exp.Median, exp.Stddev, exp.Variance)):
        out.append("- It adds up or compares values, so it may show amounts. It is for looking, not an answer.")
    if tree.find(exp.Star) and any(isinstance(e, exp.Star) or isinstance(e, exp.Column) and isinstance(e.this, exp.Star)
                                   for s in tree.find_all(exp.Select) for e in s.expressions):
        out.append("- It reads whole rows, amounts included.")
    out += unlisted(sql)
    for ds in used:
        if ds.date_column:
            days = _days(tree, ds)
            if days is None:
                out.append(f"- No fixed range on {ds.date_column}: it may read every date loaded within its other filters.")
            elif days > MAX_DAYS:
                out.append(f"- It covers {days} days of {ds.name}.")
    for ds in used:                 # a breakdown by a column nobody has counted: the table may be long
        group = tree.args.get("group") if isinstance(tree, exp.Select) else None
        cols = [ds.column(c.name) for c in (group.find_all(exp.Column) if group else [])]
        open_ = [c.name for c in cols if c and c.kind == SCAN and not c.is_date and not ds.hierarchy(c.name)]
        if open_ and not look:
            out.append(f"- One row for each {', '.join(open_)}: the data specification does not say how many there are.")
    strange = sorted({f.name.upper() for f in tree.find_all(exp.Anonymous)})
    if strange:
        out.append(f"- The kit does not know the function {', '.join(strange)}, so it could not check what it does.")
    return ["", *out] if out else []


def unlisted(sql: str) -> list[str]:
    """The columns a query uses that the data specification does not describe: a recommendation, never a refusal (the owner's
    decision, 2026-12-25). The analyst sees it before the yes; the source itself says when a column does not exist."""
    try:
        tree, _ = datalake.parse(sql)
    except datalake.LakeError:
        return []
    used = _datasets(tree)
    told = set().union(*(documented(d) for d in used)) if used else set()
    aliases = {a.alias.lower() for a in tree.find_all(exp.Alias)}
    names_ = {d.name.lower() for d in used}
    unknown = {}
    for c in tree.find_all(exp.Column):
        if not c.name or c.name.lower() in told:
            continue
        if c.name.lower() in aliases:             # a result's own name, unless the alias only renames the source's column
            inside, select = c.find_ancestor(exp.Alias), c.find_ancestor(exp.Select)
            tables = {t.alias_or_name.lower(): t.name.lower() for t in select.find_all(exp.Table)
                      if t.find_ancestor(exp.Select) is select} if select else {}
            read = {tables.get(c.table.lower(), "")} if c.table else set(tables.values())
            if not (inside and inside.alias.lower() == c.name.lower() and read and read <= names_):
                continue
        unknown.setdefault(c.name.lower(), c.name)
    if not unknown:
        return []
    shown = ", ".join(sorted(unknown.values()))
    if not any(d.columns for d in used):
        return [f"- The data specification does not describe: {shown}. What it means is yours to confirm."]
    every = {c.lower(): c for d in used for c in d.columns}
    near = list(dict.fromkeys(every[m] for u in unknown for m in difflib.get_close_matches(u, every, 2, 0.6)))
    return [f"- Not in the data specification's column list: {shown}. The kit cannot say what it means and has not checked its "
            "values. A listed column is recommended where one fits" + (f" (closest: {', '.join(near)})" if near else "") + "."]


def _days(tree, ds) -> int | None:
    """How many days the query's own conditions on the date column cover (the widest SELECT); None when open."""
    widest = 0
    for select in tree.find_all(exp.Select):
        mine = lambda n: n.find_ancestor(exp.Select) is select
        if not any(mine(t) and t.name == ds.name for t in select.find_all(exp.Table)):      # not one that reads a WITH part
            continue
        lo = hi = fixed = None
        for node in (select.args["where"].find_all(exp.EQ, exp.In, exp.Between, exp.GT, exp.GTE, exp.LT, exp.LTE)
                     if select.args.get("where") else []):
            if not (mine(node) and isinstance(node.this, exp.Column) and node.this.name.lower() == ds.date_column.lower()):
                continue
            if isinstance(node, exp.EQ):
                fixed = 1
            elif isinstance(node, exp.In):
                fixed = len(node.expressions) or None
            elif isinstance(node, exp.Between):
                lo, hi = dialects.value(node.args["low"]), dialects.value(node.args["high"])
            elif isinstance(node, (exp.GT, exp.GTE)):
                lo = dialects.value(node.expression)
            else:
                hi = dialects.value(node.expression)
        if fixed is None:
            try:
                fixed = (ds.day(hi) - ds.day(lo)).days + 1
            except (TypeError, ValueError, AttributeError):
                return None
        widest = max(widest, fixed)
    return widest


# ---------------------------------------------------------------- the result, kept for a day

def _files(state: Path, sql: str) -> tuple[Path, Path]:
    folder = private_folder(state) / "queries"
    folder.mkdir(exist_ok=True)
    stem = runner.sha(sql)
    return folder / f"{stem}.csv", folder / f"{stem}.json"


def _names(sql: str) -> tuple[str, list[str]]:
    """The dataset and the plain columns of a query on one dataset: their values are real names in the data."""
    tree, _ = datalake.parse(sql)
    used = _datasets(tree)
    if len(used) != 1 or not isinstance(tree, exp.Select):
        return "", []
    return used[0].name, [e.name for e in tree.expressions if isinstance(e, exp.Column) and not isinstance(e.this, exp.Star)]


def read(sql: str, state: Path):
    """(result as text, whether it was cut), from the copy kept for a day, else sent through the gate."""
    import pandas as pd
    path, meta = _files(state, sql)
    kept = _meta(meta)
    if kept.get("sql") != sql or time.time() - kept.get("at", 0) > FRESH_S or not path.is_file():
        rows = gate.send(sql, path, ROWS)[1]
        dataset, columns = _names(sql)
        kept = {"sql": sql, "at": time.time(), "dataset": dataset, "names": columns, "cut": rows >= ROWS}
        meta.write_text(json.dumps(kept), encoding="utf-8")
    return pd.read_csv(path, dtype=str, keep_default_na=False), kept["cut"]


def _meta(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except ValueError:
        return {}


def saved_names(state: Path) -> list[tuple[str, str, list[str], dict]]:
    """(dataset, column, values, the filter values they were read under) from the results kept today: names really in the
    data."""
    import pandas as pd
    out = []
    for meta in sorted((state / "queries").glob("*.json")) if (state / "queries").is_dir() else []:
        kept, path = _meta(meta), meta.with_suffix(".csv")
        if not kept.get("names") or time.time() - kept.get("at", 0) > FRESH_S or not path.is_file():
            continue
        frame = pd.read_csv(path, dtype=str, keep_default_na=False)
        scope = scan.scope(kept["sql"], kept["dataset"])
        out += [(kept["dataset"], c, sorted({v for v in frame[c] if v}), scope) for c in kept["names"] if c in frame.columns]
    return out


def report(sql: str, state: Path, table) -> str:
    """What the agent reads after the yes (or when today's result of the same query is still here)."""
    frame, cut = read(sql, state)
    source = datalake.connector_for(sql)
    lines = [f"QUERY RESULT: found in {source}, not in the data specification. {len(frame):,} rows"
             + (f" (cut at {ROWS:,}: there are more)" if cut else "") + ". For looking around: never put these numbers in an "
             "answer, and let the analyst confirm what a name means.", "", f"Query: `{' '.join(sql.split())}`", "",
             table(frame.head(SHOWN).values.tolist(), list(frame.columns)) if len(frame) else
             "No rows: no data matches these filters (the date may not be loaded, or a name is spelled another way)."]
    if len(frame) > SHOWN:
        lines.append(f"\nThe first {SHOWN} of {len(frame):,}. `kit.py find \"<word>\"` searches the names in all of them.")
    return "\n".join(lines)
