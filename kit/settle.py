"""Names are settled before the query, and the kit checks that they were (not only the rules).

Two gates in `kit check`:

A. **Known values only.** Every literal filter on a column whose values matter (a declared dimension, or a column the
   file's list marks Fixed or Scan: `<column> = 'X'`, `<column> IN ('X', 'Y')`) must be a value the kit has seen for that
   column. A Fixed column: one of the values its list gives, nothing else. Any other: a value from the documentation, a
   glossary, the default filters, the data dictionary, a lookup or an approved query (for a Scan column, one read under
   the same required filters: kit/scan.py). A name the agent made up is refused with the way to look it up. Values a
   script takes from an earlier query's result are data, not names, and are not checked.

B. **Open names are answered.** `find`, `lookup` and `brief` record each of the analyst's words and its verdict
   (`.kit/names.json`). `kit new` writes them into the script's docstring under `Names:`, one line each:
   `- <word> → <column> = <value> (glossary)`, or `- <word> → ? (ASK: <value>; <value>)` for one still
   open. `kit check` refuses a script with an open line (`?`) or without a line for a word looked up since; the
   check's message shows the lines first, so the analyst confirms what each word became when they approve.
"""
from __future__ import annotations

import ast
import csv
import json
import re
import time
from pathlib import Path

from agent import connectors, datalake, dialects
from agent.connectors import FIXED, SCAN

from . import names, private_folder, scan

LOG = "names.json"
OPEN = ("ASK", "NOT FOUND")
ARROW = re.compile(r"^\s*[-*]\s*(.+?)\s*(?:→|->)\s*(.+?)\s*$")
HEADING = "Names"


# ---------------------------------------------------------------- B: the record of the analyst's words

def _log(state: Path) -> dict:
    path = state / LOG
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def record(state: Path, term: str, verdict: str, candidates: list[str], how: str) -> None:
    """One word and what the kit found for it. A word asked again replaces its entry (and is open again)."""
    private_folder(state)
    log = _log(state)
    log[names.norm(term)] = {"term": term, "verdict": verdict, "candidates": candidates[:6], "how": how,
                             "at": time.time(), "claimed": None}
    (state / LOG).write_text(json.dumps(log, indent=1), encoding="utf-8")


def words(state: Path) -> dict[str, dict]:
    """Every word recorded, by its normalised form."""
    return _log(state)


def pending(state: Path) -> list[dict]:
    """The words recorded and not yet in a script that passed its check."""
    return [e for e in _log(state).values() if not e.get("claimed")]


def drop_pending(state: Path, reason: str) -> None:
    """A new session: the words of the previous request that no script took up stop being pending, so they cannot
    reach the next analysis's Names lines or block its check (kit/session.py)."""
    log = _log(state)
    changed = False
    for e in log.values():
        if not e.get("claimed"):
            e["claimed"] = reason
            changed = True
    if changed:
        (state / LOG).write_text(json.dumps(log, indent=1), encoding="utf-8")


def names_lines(entries: list[dict]) -> list[str]:
    """The docstring's Names lines for `kit new`: settled words filled in, open ones with `?` and their options."""
    lines = []
    for e in entries:
        if e["verdict"] == "USE" and e["candidates"]:
            lines.append(f"- {e['term']} → {e['candidates'][0]} ({e['how']})")
        else:
            options = "; ".join(e["candidates"]) or "nothing matches in the data"
            lines.append(f"- {e['term']} → ? ({e['verdict']}: {options})")
    return lines


def parse(text: str) -> dict[str, tuple[str, str]]:
    """The script's Names lines: normalised word -> (word as written, what it became)."""
    try:
        doc = ast.get_docstring(ast.parse(text)) or ""
    except SyntaxError:
        return {}
    out, inside = {}, False
    for line in doc.splitlines():
        if line.strip().startswith(HEADING):
            inside = True
            continue
        m = ARROW.match(line) if inside else None
        if m:
            out[names.norm(m.group(1))] = (m.group(1), m.group(2))
        elif inside and line.strip() and not line.strip().startswith(("-", "*")):
            inside = False
    return out


def open_problems(text: str, state: Path) -> list[str]:
    """Words still open in the script, and words looked up but missing from it."""
    have = parse(text)
    problems = [f"names: {word!r} is still open ({became}). Ask the analyst, then write its line as "
                f"`- {word} → <column> = <value>` (or `→ dropped: <their reason>`)."
                for word, became in have.values() if became.startswith("?")]
    for e in pending(state):
        if e["verdict"] in OPEN and names.norm(e["term"]) not in have:
            problems.append(f"names: {e['term']!r} was looked up ({e['verdict']}) but the script's docstring has no "
                            f"line for it under `{HEADING}:`. Settle it with the analyst and add "
                            f"`- {e['term']} → <column> = <value>` (or `→ dropped: <their reason>`).")
    return problems


def claim(text: str, state: Path, script: str) -> None:
    """After a passing check: the words the script answers are no longer pending."""
    have, log = parse(text), _log(state)
    for key, e in log.items():
        if not e.get("claimed") and key in have:
            e["claimed"] = script
    if log:
        (state / LOG).write_text(json.dumps(log, indent=1), encoding="utf-8")


# ---------------------------------------------------------------- A: only values the kit has seen

def _checked() -> dict[str, set[str]]:
    """The columns whose filter values must be known, per dataset: its dimensions, and every column its list marks Fixed
    or Scan. Dates are checked elsewhere (the profile holds the ones loaded)."""
    return {name: ({c.lower() for h in ds.dimensions for c in h}
                   | {c.name.lower() for c in ds.columns.values() if c.kind and not c.is_date}) - {ds.date_column.lower()}
            for name, ds in connectors.datasets().items()}


def _documented(ds, dims: set[str]):
    """(column, value) for each value the dataset's file gives. From its column list when it has one; else a guess from its
    prose: on a line that names a dimension, the other words in backticks."""
    for col, value in re.findall(r"\b(\w+)\s*=\s*'([^']*)'", ds.defaults):
        yield col, value
    if ds.columns:
        yield from ((c.name, v) for c in ds.columns.values() for v in c.values)
        return
    for line in (ds.doc() + "\n" + ds.defaults).splitlines():
        ticks = re.findall(r"`([^`]+)`", line)
        for col in (t for t in ticks if t.lower() in dims):
            yield from ((col, value) for value in ticks if value.lower() not in dims)


def known_values(state: Path, workspace: Path | None) -> dict[tuple[str, str], dict[str, list[dict]]]:
    """(dataset, column) -> each value the kit has seen -> the filter values it was read under, one entry per query
    ([]: it holds everywhere)."""
    dims, found = _checked(), connectors.datasets()
    known: dict[tuple[str, str], dict[str, list[dict]]] = {}

    def add(ds: str, col: str, value: str, scope: dict | None = None) -> None:
        seen = known.setdefault((ds, col.lower()), {})
        marked = found[ds].column(col)
        if marked and marked.kind == FIXED and value not in marked.values:
            return                                     # the file lists every value: nothing else adds one
        if not scope or not (marked and marked.kind == SCAN):
            seen[value] = []
        elif seen.get(value) != []:
            seen.setdefault(value, []).append(scope)

    for name, ds in found.items():
        for col, value in _documented(ds, dims[name]):
            add(name, col, value)
    for entry in names.glossaries(workspace):          # glossary meanings: col = value, col IN ('a', 'b')
        meant = [(m.group(1), re.findall(r"'([^']*)'", m.group(2)))
                 for m in re.finditer(r"\b(\w+)\s+IN\s*\(([^)]*)\)", entry.text, re.I)]
        meant += [(m.group(1), [m.group(2) if m.group(2) is not None else m.group(3).strip()])
                  for m in re.finditer(r"\b(\w+)\s*=\s*(?:'([^']*)'|([^;('=]+))", entry.text)]
        for col, values in meant:
            for ds_name, cols in dims.items():
                if col.lower() in cols:
                    for v in values:
                        add(ds_name, col, v)
    from . import profile
    for name in found:                                  # the whole dictionary today's profile cached
        frame = profile.dictionary(state, name)
        for col in (c for c in (frame.columns if frame is not None else []) if c.lower() in dims[name]):
            for value in frame[col].unique():
                if value:
                    add(name, col, value)
    from . import query
    for name, col, values, scope in query.saved_names(state):       # names the agent's approved queries brought back
        for value in values if col.lower() in dims.get(name, set()) else []:
            add(name, col, value, scope)
    for path in (state / "lookups").glob("*.csv") if (state / "lookups").is_dir() else []:
        dataset = path.stem.split("__")[0]
        with path.open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                for col, value in row.items():
                    if col and col.lower() in dims.get(dataset, set()):
                        add(dataset, col, value)
    return known


def value_problems(sql: str, known: dict[tuple[str, str], dict[str, list[dict]]]) -> list[str]:
    """Literal filters on a checked column whose value the kit has not seen, or has seen only under other filters."""
    from sqlglot import exp
    try:
        tree, _ = datalake.parse(sql)
    except datalake.LakeError:                   # the same reading as the SQL guard's, which reports it (check_sql)
        return []
    dims, found = _checked(), connectors.datasets()
    used = [t.name for t in tree.find_all(exp.Table) if t.name in dims]
    problems = []
    for node in tree.find_all(exp.EQ, exp.NEQ, exp.In):
        if isinstance(node, exp.In):
            col = node.this if isinstance(node.this, exp.Column) else None
            items = [] if node.args.get("query") else node.expressions
        else:                                    # this comparison's own sides, never a subquery's literals
            col = next((s for s in (node.this, node.expression) if isinstance(s, exp.Column)), None)
            items = [s for s in (node.this, node.expression) if not isinstance(s, exp.Column)]
        if col is None:
            continue
        literals = [lit for lit in items if isinstance(lit, exp.Literal)
                    and not lit.this.startswith("{")]                       # `{x}`: filled in at run time
        where = scan.chosen(node.find_ancestor(exp.Select))
        for dataset in (d for d in dict.fromkeys(used) if col.name.lower() in dims[d]):
            seen, column = known.get((dataset, col.name.lower()), {}), found[dataset].column(col.name)
            fixed = bool(column and column.kind == FIXED)
            for value in (lit.this for lit in literals if lit.is_string or fixed):
                if value in seen:
                    read_for = scan.outside(where, seen[value]) if seen[value] else ""
                    if read_for:
                        problems.append(f"{col.name} = {value!r} was read from {dataset} only for {read_for}. This query has "
                                        f"other filters: list the values again under them. {scan.how(found[dataset], column)}")
                    continue
                problems.append(_unknown(found[dataset], column, col.name, value, seen))
    return problems


def _unknown(ds, column, name: str, value: str, seen) -> str:
    """Why a value is refused, and where the real ones are: in the file's list, in the data, or one lookup away."""
    same = [v for v in seen if v.lower() == value.lower()]
    if column and column.kind == FIXED:
        shown = ", ".join(repr(v) for v in list(column.values)[:30])
        return (f"{name} = {value!r} is not one of the values the data specification of {ds.name} lists: {shown}. "
                + (f"The data writes it {same[0]!r}. " if same else "Ask the analyst which one they mean. "))
    hint = (f" The data writes it {same[0]!r}." if same else f" No {name} values seen yet." if not seen else "")
    if column and column.kind == SCAN and not ds.dictionary:
        return f"{name} = {value!r} is not a {name} the kit has seen in {ds.name}.{hint} Look first: {scan.how(ds, column)}"
    return (f"{name} = {value!r} is not a {name} the kit has seen in {ds.name}.{hint} "
            f"Look it up first (`kit.py lookup {ds.name} {name} \"{value}\"`), settle it with the analyst, "
            "and filter on the exact value.")


# ---------------------------------------------------------------- C: no whole-table pulls at full granularity

MAX_ROWS = 50_000           # a query's estimated result; above it, aggregate higher, filter a block, or fewer dates
OTHER = 3                   # values assumed for a split column that neither the file's list nor the profile sizes
HARD_MAX = 1_000_000        # the most a declared large extract may ask for (Excel holds 1,048,576 rows)
EXTRACT = re.compile(r"^\s*Large extract:\s*up to\s*([\d,]+)\s*rows\s*\((.+)\)\s*$", re.I | re.M)


def extract_limit(text: str) -> tuple[int, str, list[str]]:
    """The row limit for this script's queries: MAX_ROWS, or what its docstring's `Large extract: up to N rows
    (<reason>)` line declares (the analyst asked for a large extract and approves it with the plan). Returns the
    limit, the reason ("" when none is declared) and any problem with the line."""
    try:
        doc = ast.get_docstring(ast.parse(text)) or ""
    except SyntaxError:
        return MAX_ROWS, "", []
    m = EXTRACT.search(doc)
    if not m:
        return MAX_ROWS, "", []
    n, reason = int(m.group(1).replace(",", "")), m.group(2).strip()
    if n > HARD_MAX:
        return MAX_ROWS, "", [f"Large extract: {n:,} rows is more than the kit's ceiling of {HARD_MAX:,}: split the "
                              "extract (by period or block) into several scripts."]
    return max(n, MAX_ROWS), reason, []


def extract_fit(limit: int, reason: str, sizes: list[int]) -> list[str]:
    """A declared large extract asks for about what its queries need, not an arbitrary ceiling: more than twice the
    largest estimate is refused with the number to declare (the analyst approves a size, not a blank cheque)."""
    if not reason or not sizes:
        return []
    need = max(sizes)
    if need <= MAX_ROWS:
        return [f"Large extract: the queries are estimated at about {need:,} rows, within the usual "
                f"{MAX_ROWS:,}: remove the `Large extract:` line."]
    if limit > 2 * need:
        fit = (need + 999) // 1000 * 1000
        return [f"Large extract: up to {limit:,} rows is far more than the queries need (about {need:,}): declare "
                f"`Large extract: up to {fit:,} rows ({reason})` and confirm that size with the analyst."]
    return []


def _cache_rows(state: Path, dataset: str, levels: list[str], need: int) -> list[dict] | None:
    """The dictionary rows of a hierarchy down to level `need` (any lookup at that level or deeper, or the whole
    dictionary today's profile cached), or None."""
    from . import profile
    whole = profile.dictionary(state, dataset)
    if whole is not None and set(levels) <= set(whole.columns):
        return whole[levels].drop_duplicates().to_dict("records")
    for col in levels[need:]:
        path = state / "lookups" / f"{dataset}__{col}.csv"
        if path.is_file():
            with path.open(newline="", encoding="utf-8") as f:
                return list(csv.DictReader(f))
    return None


def _count(ds, column: str, state: Path) -> int | None:
    """How many values a listed column has: its Fixed values, or those an approved query brought back today."""
    from . import query
    marked = ds.column(column)
    if marked and marked.kind == FIXED:
        return len(marked.values)
    seen = {v for name, col, values, _ in query.saved_names(state) if name == ds.name and col.lower() == column.lower()
            for v in values} if marked else set()
    return len(seen) or None


def scan_problems(sql: str) -> list[str]:
    """MIN or MAX of a dataset's date column scans the whole table (a partition at best) to find one date. Where the
    dataset names a dates view, the profile already holds the first and latest dates: the script uses them."""
    from sqlglot import exp
    try:
        tree, _ = datalake.parse(sql)
    except datalake.LakeError:                   # the same reading as the SQL guard's, which reports it (check_sql)
        return []
    found = connectors.datasets()
    problems = []
    for select in tree.find_all(exp.Select):
        mine = lambda n: n.find_ancestor(exp.Select) is select
        tables = [found[t.name] for t in select.find_all(exp.Table) if mine(t) and t.name in found]
        for ds in tables:
            if not (ds.dates and ds.date_column):
                continue
            for agg in select.find_all(exp.Max, exp.Min):
                col = agg.find(exp.Column)
                if mine(agg) and col is not None and col.name.lower() == ds.date_column.lower():
                    problems.append(f"{type(agg).__name__.upper()}({col.name}) on {ds.name} scans the table for one "
                                    "date: use the first or latest date from the dataset's profile as a literal "
                                    f"(`kit.py profile {ds.name}`, or `start` again).")
    return problems


def _date_range(where, mine, column: str) -> tuple[str | None, str | None]:
    """A query's own range on its date column (>=, >, <=, <, BETWEEN with literal dates): (from, to), either open."""
    from sqlglot import exp
    lo = hi = None
    if where is None or not column:
        return lo, hi
    for node in where.find_all(exp.GTE, exp.GT, exp.LTE, exp.LT, exp.Between):
        if not mine(node):
            continue
        col = node.this if isinstance(node.this, exp.Column) else None
        if col is None or col.name.lower() != column.lower():
            continue
        if isinstance(node, exp.Between):
            low, high = node.args.get("low"), node.args.get("high")
            lo, hi = dialects.value(low) or lo, dialects.value(high) or hi
        elif (value := dialects.value(node.expression)) is not None:
            lo, hi = (value, hi) if isinstance(node, (exp.GTE, exp.GT)) else (lo, value)
    return lo, hi


def size_problems(sql: str, state: Path, limit: int = MAX_ROWS, sizes: list | None = None) -> list[str]:
    """Queries that would return the dataset at fine granularity: estimated per hierarchy at the deepest level grouped
    and within its filters, times the dates and other columns grouped. Sizes come from the dictionary, never a guess:
    a lookup of the level (exact), else the dataset's profile (kit/profile.py, from its small views). A level or a
    date column neither has sized is reported: the agent profiles the dataset first, as an analyst checks it."""
    from sqlglot import exp
    from . import profile
    try:
        tree, _ = datalake.parse(sql)
    except datalake.LakeError:                   # the same reading as the SQL guard's, which reports it (check_sql)
        return []
    found = connectors.datasets()
    problems = []
    for select in tree.find_all(exp.Select):
        mine = lambda n: n.find_ancestor(exp.Select) is select
        tables = [t.name for t in select.find_all(exp.Table) if mine(t) and t.name in found and found[t.name].dimensions]
        if not tables:
            continue
        ds = found[tables[0]]
        prof = profile.cached(state, ds.name)
        if any(isinstance(e, exp.Star) or e.find(exp.Star) and not e.find(exp.Count) for e in select.expressions):
            problems.append(f"SELECT * on {ds.name}: name the columns you need, aggregated to the level the "
                            "question needs.")
            continue
        where = select.args.get("where")
        filters = scan.chosen(select)              # this SELECT's own filters, never a subquery's
        group = select.args.get("group")
        if group:
            grouped = [c.name.lower() for c in group.find_all(exp.Column) if mine(c)]
        elif any(e.find(exp.AggFunc) for e in select.expressions):
            continue                                   # one row
        else:                                          # raw rows: every leaf, every date
            grouped = [h[-1].lower() for h in ds.dimensions] + ["*rows"]
        factors, unsized = [], []
        in_dims = set()
        for levels in ds.dimensions:
            low = [c.lower() for c in levels]
            in_dims |= set(low)
            depth = max((low.index(c) for c in grouped if c in low), default=-1)
            if depth < 0:
                continue
            need = max([depth] + [low.index(c) for c in filters if c in low])
            rows = _cache_rows(state, ds.name, levels, need)
            if rows is None:
                n = profile.estimate(prof, levels, depth, filters)
                if n is None and (count := _count(ds, levels[depth], state)):
                    n = min(count, len(filters.get(low[depth]) or range(count)))
                if n is None:
                    unsized.append(levels[depth])
                else:
                    factors.append((levels[depth], n))
                continue
            keep = [r for r in rows if all(r.get(levels[low.index(c)]) in v for c, v in filters.items() if c in low)]
            factors.append((levels[depth], max(1, len({tuple(r[l] for l in levels[:depth + 1]) for r in keep}))))
        paths = (prof or {}).get("paths")      # combinations in use across all hierarchies (the dimension view's rows)
        if paths and len(factors) > 1:          # products x places x components: most combinations do not exist
            product = 1
            for _, n in factors:
                product *= n
            if product > paths:
                factors = [(" x ".join(name for name, _ in factors) + " (combinations in use)", paths)]
        date_col = (ds.date_column or "").lower()
        for col in grouped:
            if col in in_dims:
                continue
            listed = filters.get(col)
            if listed:
                factors.append((col, len(listed)))
            elif col == date_col or col == "*rows" or "date" in col:
                n = profile.date_count(prof, *_date_range(where, mine, date_col or col), ds)
                if n is None:
                    unsized.append(col if col != "*rows" else "every row")
                else:
                    factors.append((col if col != "*rows" else "dates (raw rows)", n))
            else:
                split = {r.get(col) for r in (prof or {}).get("dates", []) if col in r}
                factors.append((col, _count(ds, col, state) or len(split) or OTHER))
        if unsized:
            problems.append(f"{ds.name} grouped by {', '.join(unsized)}, which the kit has not sized: profile the "
                            f"dataset first (`kit.py start \"<the same request>\"`, or `kit.py profile "
                            f"{ds.name}`: counts and dates from its small views, one approval, kept a day), or look "
                            "the level up, then aggregate higher or filter the block the question needs.")
            continue
        estimate = 1
        for _, n in factors:
            estimate *= n
        if sizes is not None:
            sizes.append(estimate)
        if estimate > limit:
            how = " × ".join(f"{name} {n:,}" for name, n in factors)
            problems.append(f"this query on {ds.name} would return about {estimate:,} rows ({how}), more than "
                            f"{limit:,}: it pulls the data at full granularity. Aggregate to the level the question "
                            "needs, filter the block it is about (settled with the analyst), or fewer dates. If the "
                            "analyst wants this large extract, confirm the size with them, then add the docstring "
                            f"line `Large extract: up to {(estimate + 999) // 1000 * 1000:,} rows (<their reason>)`: "
                            "the plan shows it for their approval.")
    return problems
