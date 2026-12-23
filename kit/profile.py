"""`kit profile <dataset>`: the shape of a dataset from its small views, never from the fact table.

Why: the size check and the agent both need to know how many members each level has and which dates are loaded
(the latest CLOSED date, say). Guessing gets it wrong (8,000 business lines for 4), and asking a large lake with
COUNT(DISTINCT ...) or MIN/MAX over the fact table scans every row of a partition. A real lake keeps small views for
this, and the dataset file names them:

- `dictionary: <view>`: one row per hierarchy path in use. The profile counts each level's members there.
- `dates: <view> by <col>, <col>`: one row per split and date loaded. The profile reads the first and latest date
  and the number of dates per split there.

A part with no view declared is not profiled unless the analyst allows a scan (`--scan`): then the kit reads the
dataset itself once, within its default filters (its partition), as one aggregate pass, and says so. That is worth
it when the alternative is worse: a script sending MAX(date) on every run, or a size check that cannot size a query.
Two small aggregate queries at most, written by the kit, names and dates only (no amounts); the analyst approves
them like a lookup. Kept for a day in `.kit/profiles/`.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from agent import connectors, datalake

from . import private_folder, runner

FRESH_S = 24 * 3600
VERSION = 3                 # what a profile holds; one cached by an older kit is read again (it may lack a count)
DICT_MAX = 20_000           # a dictionary view this small is cached whole: name lookups then send no query


def _dataset(name: str):
    found = connectors.datasets()
    if name not in found:
        raise ValueError(f"Unknown dataset: {name}. Known: {', '.join(sorted(found)) or 'none'}.")
    return found[name], found


def _dates_spec(ds) -> tuple[str, list[str]]:
    """`my_dates by scenario, version` -> ("my_dates", ["scenario", "version"])."""
    view, _, by = ds.dates.partition(" by ")
    return view.strip(), [c.strip() for c in by.split(",") if c.strip()]


def _splits(ds, keep_defaults: bool) -> tuple[list[str], str]:
    """For a query on the dataset itself: the required columns it splits by, and its WHERE. A required column with no
    default value is split by (GROUP BY); with `keep_defaults` False, the columns that may be split by are, and their
    defaults dropped (the dates of every version), keeping the partition and the other defaults."""
    terms = [t.strip() for t in re.split(r"\s+AND\s+", ds.defaults, flags=re.I) if t.strip()] if ds.defaults else []
    split = []
    for options in ds.required:
        cols = [c for c in options if c != "GROUP BY"]
        has_default = any(re.match(rf"{re.escape(c)}\b", t, re.I) for c in cols for t in terms)
        if "GROUP BY" in options and (not has_default or not keep_defaults):
            split.append(cols[0])
        elif not has_default:
            raise ValueError(f"{ds.name} needs a filter on {' or '.join(cols)} with no default value: the kit's "
                             "administrator adds one to its default_filters.")
    if not keep_defaults:
        terms = [t for t in terms if not any(re.match(rf"{re.escape(c)}\b", t, re.I) for c in split)]
    return split, (" WHERE " + " AND ".join(terms)) if terms else ""


def build(name: str, scan: bool = False) -> dict[str, str]:
    """The profile's queries: {"levels": sql, "dates": sql}, each on a small view, or with `scan` on the dataset
    itself where it names no view."""
    ds, found = _dataset(name)
    queries = {}
    columns = [c for levels in ds.dimensions for c in levels]
    if not ds.dictionary and columns and scan:
        split, where = _splits(ds, keep_defaults=True)
        counts = ", ".join(f"COUNT(DISTINCT {c}) AS {c}" for c in dict.fromkeys(columns) if c not in split)
        group = f" GROUP BY {', '.join(split)}" if split else ""
        queries["levels"] = f"SELECT {''.join(c + ', ' for c in split)}{counts} FROM {ds.name}{where}{group}"
    if ds.dictionary and columns:
        view = found.get(ds.dictionary)
        if view is None:
            raise ValueError(f"{name} names {ds.dictionary} as its dictionary, which is not an enabled dataset.")
        where = f" WHERE {view.defaults}" if view.defaults else ""
        counts = ", ".join(f"COUNT(DISTINCT {c}) AS {c}" for c in dict.fromkeys(columns))
        queries["levels"] = f"SELECT {counts}, COUNT(*) AS paths_in_use FROM {view.name}{where}"   # a row per path
    if not ds.dates and ds.date_column and scan:
        split, where = _splits(ds, keep_defaults=False)
        d = ds.date_column
        group = f" GROUP BY {', '.join(split)}" if split else ""
        queries["dates"] = (f"SELECT {''.join(c + ', ' for c in split)}MIN({d}) AS first_date, MAX({d}) AS "
                            f"latest_date, COUNT(DISTINCT {d}) AS dates FROM {ds.name}{where}{group}")
    if ds.dates and ds.date_column:
        view_name, by = _dates_spec(ds)
        view = found.get(view_name)
        if view is None:
            raise ValueError(f"{name} names {view_name} as its dates view, which is not an enabled dataset.")
        d = ds.date_column
        where = f" WHERE {view.defaults}" if view.defaults else ""
        group = f" GROUP BY {', '.join(by)}" if by else ""
        queries["dates"] = (f"SELECT {''.join(c + ', ' for c in by)}MIN({d}) AS first_date, MAX({d}) AS latest_date, "
                            f"COUNT(DISTINCT {d}) AS dates FROM {view.name}{where}{group}")
    for sql in queries.values():
        datalake.check_required_filters(sql, datalake.required_filters())
    return queries


def dictionary_sql(ds) -> str:
    """The query that caches a small dictionary view whole: every path in use, names only."""
    view, columns = connectors.datasets()[ds.dictionary], list(dict.fromkeys(c for h in ds.dimensions for c in h))
    where = f" WHERE {view.defaults}" if view.defaults else ""
    return f"SELECT {', '.join(columns)} FROM {view.name}{where} GROUP BY {', '.join(columns)}"


def queries(name: str, scan: bool = False) -> list[str]:
    """Every query a profile of this dataset may send: the broker accepts no other from `kit profile`."""
    ds, _ = _dataset(name)
    return [*build(name, scan).values()] + ([dictionary_sql(ds)] if ds.dictionary and ds.dimensions else [])


def _path(state: Path, name: str) -> Path:
    return private_folder(state) / "profiles" / f"{name}.json"


def cached(state: Path, name: str) -> dict | None:
    """The profile read within the day, or None. Reads nothing."""
    path = _path(state, name)
    try:
        prof = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (OSError, ValueError):
        return None
    fresh = prof and prof.get("v") == VERSION and time.time() - prof.get("at", 0) <= FRESH_S
    return prof if fresh else None


def read(name: str, state: Path, refresh: bool = False, scan: bool = False) -> dict:
    """The profile, from the cache when fresh, else from the small views (the queries `build` writes); with `scan`,
    from the dataset itself where it names no view."""
    import pandas as pd
    if not refresh and (prof := cached(state, name)) and (not scan or prof.get("scanned") is not None):
        return prof
    todo = build(name, scan)
    made = {"kind": "profile", "dataset": name, "scan": scan}      # the broker writes the queries again from this
    folder = _path(state, name).parent
    folder.mkdir(parents=True, exist_ok=True)
    ds, _ = _dataset(name)
    scanned = [part for part, sql in todo.items() if f" FROM {ds.name}" in sql + " "]
    prof = {"v": VERSION, "dataset": name, "at": time.time(), "queries": todo, "levels": {}, "dates": [], "by": [],
            "scanned": scanned if scan else None}
    started = time.monotonic()
    if "levels" in todo:
        out = folder / f"{name}__levels.csv"
        runner.send(todo["levels"], out, made=made)
        df = pd.read_csv(out)                           # one row, or one per split when it scanned: the most
        dims = dict.fromkeys(c for levels in ds.dimensions for c in levels)
        numeric = pd.api.types.is_numeric_dtype                 # counts are numbers; split columns hold names
        prof["levels"] = {c: int(df[c].max() if numeric(df[c]) else df[c].nunique()) for c in df.columns if c in dims}
        if "paths_in_use" in df.columns:              # the view's rows: every combination of the hierarchies in use
            prof["paths"] = int(df["paths_in_use"].max())
            if prof["paths"] <= DICT_MAX:             # small: keep the whole dictionary (names only), one query
                columns = list(dims)
                sql = dictionary_sql(ds)
                datalake.check_required_filters(sql, datalake.required_filters())
                runner.send(sql, folder / f"{name}__dictionary.csv", made=made)
                prof["queries"]["dictionary"] = sql
                prof["dictionary"] = {"rows": prof["paths"], "columns": columns}
    if "dates" in todo:
        out = folder / f"{name}__dates.csv"
        runner.send(todo["dates"], out, made=made)
        df = pd.read_csv(out, dtype=str, keep_default_na=False)
        prof["by"] = [c for c in df.columns if c not in ("first_date", "latest_date", "dates")]
        prof["dates"] = df.to_dict("records")
    prof["seconds"] = round(time.monotonic() - started, 2)
    _path(state, name).write_text(json.dumps(prof, indent=1), encoding="utf-8")
    return prof


def dictionary(state: Path, name: str):
    """The dataset's whole dictionary (a DataFrame of names, one row per path in use) when today's profile cached
    it, else None. Reads nothing from the data source."""
    import pandas as pd
    prof = cached(state, name)
    path = _path(state, name).parent / f"{name}__dictionary.csv"
    if not prof or not prof.get("dictionary") or not path.is_file():
        return None
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def level_count(prof: dict | None, column: str) -> int | None:
    return (prof or {}).get("levels", {}).get(column.lower()) or (prof or {}).get("levels", {}).get(column)


def date_count(prof: dict | None, lo: str | None = None, hi: str | None = None) -> int | None:
    """The most dates loaded for any split: an upper bound for a query grouped by date. With a range (ISO dates,
    either end open), that count times the share of the loaded span the range covers, rounded up."""
    from datetime import date
    rows = [r for r in (prof or {}).get("dates", []) if str(r.get("dates", "")).isdigit()]
    if not rows:
        return None
    best = max(rows, key=lambda r: int(r["dates"]))
    n = int(best["dates"])
    if not (lo or hi):
        return n
    try:
        first, last = date.fromisoformat(best["first_date"][:10]), date.fromisoformat(best["latest_date"][:10])
        a = max(first, date.fromisoformat(lo[:10])) if lo else first
        b = min(last, date.fromisoformat(hi[:10])) if hi else last
    except ValueError:
        return n
    span = (last - first).days or 1
    return 0 if b < a else min(n, -(-n * ((b - a).days + 1) // (span + 1)))


def estimate(prof: dict | None, levels: list[str], depth: int, filters: dict[str, set[str]]) -> int | None:
    """At most how many members of `levels[depth]` the query's filters leave, from the profile's counts: the level's
    count, or, under a filtered ancestor, the count less one member for each ancestor left out (every node holds at
    least one): 11 business lines in 4 divisions, filtered to one division, leaves at most 8. An upper bound, so the
    size check never under-counts. None when the profile has no count for it."""
    low = [c.lower() for c in levels]
    total = level_count(prof, levels[depth])
    if total is None:
        return None
    if low[depth] in filters:
        return len(filters[low[depth]])
    deeper = [i for i, c in enumerate(low) if c in filters and i > depth]
    if deeper:
        return min(total, len(filters[low[max(deeper)]]))
    above = [i for i, c in enumerate(low) if c in filters and i < depth]
    if not above:
        return total
    base = max(above)
    parents = level_count(prof, levels[base]) or 1
    return max(1, total - max(0, parents - len(filters[low[base]])))


def report(name: str, prof: dict, table) -> str:
    """What the agent reads: levels per hierarchy and the dates loaded per split; what was not profiled."""
    ds, _ = _dataset(name)
    age = int((time.time() - prof["at"]) // 60)
    how = (f"by scanning {name} within its default filters ({', '.join(prof['scanned'])})" if prof.get("scanned")
           else "from its small views")
    lines = [f"### Profile {name} (read {age} min ago {how}; counts and dates only, kept a day)"]
    if prof["levels"]:
        for levels in ds.dimensions:
            lines.append("- " + " > ".join(f"{c} {prof['levels'].get(c, '?')}" for c in levels))
        if prof.get("dictionary"):
            lines.append(f"- Data dictionary cached ({prof['dictionary']['rows']:,} paths): names are checked against "
                         "it with no query and no lookup.")
    else:
        lines.append(f"- Levels: not profiled (no dictionary view). `kit.py profile {name} --scan` reads them from the "
                     "dataset once, within its default filters: ask the analyst first; or look one level up.")
    if prof["dates"]:
        by = prof["by"]
        same = {c: prof["dates"][0][c] for c in by if len({r[c] for r in prof["dates"]}) == 1}
        cols = [c for c in by if c not in same]
        rows = [[r[c] for c in cols] + [r["first_date"], r["latest_date"], r["dates"]] for r in prof["dates"]]
        lines += ["", f"Dates loaded ({ds.date_column})" + (": " + ", ".join(f"{k} = {v}" for k, v in same.items())
                                                             + " throughout" if same else "") + ":", "",
                  table(rows, cols + ["first", "latest", "dates"]),
                  "", "Use these dates as literals in the script (e.g. the latest CLOSED date): no MAX() subquery."]
    else:
        lines.append(f"- Dates: not profiled (no dates view). `kit.py profile {name} --scan` reads them from the "
                     "dataset once, within its default filters: ask the analyst first.")
    return "\n".join(lines)
