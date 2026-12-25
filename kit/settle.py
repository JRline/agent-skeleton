"""Names are settled before the query, and the kit checks that they were (not only the rules).

Two gates in `kit check`:

A. **Known values only.** Every literal filter on a dataset's declared dimension (`division = 'X'`,
   `product IN ('X', 'Y')`) must be a value the kit has seen for that column: in the dataset's documentation, a
   glossary, the default filters, or a lookup of the data (`kit lookup`, kept in `.kit/lookups/`). A name the agent
   made up ("Markets", "Germany") is refused with the command that looks it up. Values a script takes from an
   earlier query's result are data, not names, and are not checked.

B. **Open names are answered.** `find`, `lookup` and `brief` record each of the analyst's words and its verdict
   (`.kit/names.json`). `kit new` writes them into the script's docstring under `Names:`, one line each:
   `- Markets → division = Global Markets (glossary)`, or `- loans → ? (ASK: SME Loans; Term Loans)` for one still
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

from . import names, private_folder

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

def _dimension_columns() -> dict[str, set[str]]:
    return {name: {c.lower() for h in ds.dimensions for c in h} for name, ds in connectors.datasets().items()}


def known_values(state: Path, workspace: Path | None) -> dict[tuple[str, str], set[str]]:
    """(dataset, column) -> the values the kit has seen for a dimension column."""
    dims = _dimension_columns()
    known: dict[tuple[str, str], set[str]] = {}
    add = lambda ds, col, value: known.setdefault((ds, col.lower()), set()).add(value)
    for name, ds in connectors.datasets().items():
        text = ds.doc() + "\n" + ds.defaults
        for line in text.splitlines():                  # documented values: on a line about the column
            ticks = re.findall(r"`([^`]+)`", line)
            for col in (t for t in ticks if t.lower() in dims[name]):
                for value in ticks:
                    if value.lower() not in dims[name]:
                        add(name, col, value)
        for col, value in re.findall(r"\b(\w+)\s*=\s*'([^']*)'", ds.defaults):
            add(name, col, value)
    for entry in names.glossaries(workspace):          # glossary meanings: col = value, col IN ('a', 'b')
        found = [(m.group(1), re.findall(r"'([^']*)'", m.group(2)))
                 for m in re.finditer(r"\b(\w+)\s+IN\s*\(([^)]*)\)", entry.text, re.I)]
        found += [(m.group(1), [m.group(2) if m.group(2) is not None else m.group(3).strip()])
                  for m in re.finditer(r"\b(\w+)\s*=\s*(?:'([^']*)'|([^;('=]+))", entry.text)]
        for col, values in found:
            for ds_name, cols in dims.items():
                if col.lower() in cols:
                    for v in values:
                        add(ds_name, col, v)
    from . import profile
    for name in connectors.datasets():                  # the whole dictionary today's profile cached
        frame = profile.dictionary(state, name)
        for col in (c for c in (frame.columns if frame is not None else []) if c.lower() in dims.get(name, set())):
            for value in frame[col].unique():
                if value:
                    add(name, col, value)
    from . import query
    for name, col, values in query.saved_names(state):       # names the agent's approved queries brought back
        for value in values if col.lower() in dims.get(name, set()) else []:
            add(name, col, value)
    for path in (state / "lookups").glob("*.csv") if (state / "lookups").is_dir() else []:
        dataset = path.stem.split("__")[0]
        with path.open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                for col, value in row.items():
                    if col and col.lower() in dims.get(dataset, set()):
                        add(dataset, col, value)
    return known


def value_problems(sql: str, known: dict[tuple[str, str], set[str]]) -> list[str]:
    """Literal filters on declared dimensions whose value the kit has not seen."""
    from sqlglot import exp
    try:
        tree, _ = datalake.parse(sql)
    except datalake.LakeError:                   # the same reading as the SQL guard's, which reports it (check_sql)
        return []
    dims = _dimension_columns()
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
        literals = [lit.this for lit in items if isinstance(lit, exp.Literal)
                    and lit.is_string and not lit.this.startswith("{")]     # `{x}`: filled in at run time
        owners = [d for d in used if col.name.lower() in dims[d]]
        for value in literals:
            for dataset in owners:
                seen = known.get((dataset, col.name.lower()), set())
                if value in seen:
                    continue
                same = [v for v in seen if v.lower() == value.lower()]
                hint = (f" The data writes it {same[0]!r}." if same else
                        f" No {col.name} values seen yet." if not seen else "")
                problems.append(f"{col.name} = {value!r} is not a {col.name} the kit has seen in {dataset}.{hint} "
                                f"Look it up first (`kit.py lookup {dataset} {col.name} \"{value}\"`, or "
                                f"`--lookup {dataset}.{col.name}={value}` in a brief), settle it with the analyst, "
                                "and filter on the exact value.")
    return problems


# ---------------------------------------------------------------- C: no whole-table pulls at full granularity

MAX_ROWS = 50_000           # a query's estimated result; above it, aggregate higher, filter a block, or fewer dates
OTHER = 3                   # values assumed for a small split column (a scenario, a version) the profile does not list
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


def _filter(node) -> tuple[str | None, list[str]]:
    """One `column = value` or `column IN (...)` filter: the column and its values. A scalar subquery (`= (SELECT
    MAX(...))`) counts as one value; literals inside a subquery belong to the subquery, not to this filter."""
    from sqlglot import exp
    if isinstance(node, exp.In):
        if not isinstance(node.this, exp.Column) or node.args.get("query"):
            return None, []                         # IN (SELECT ...): any number of values
        items = node.expressions
        col = node.this
    else:
        col, other = (node.this, node.expression) if isinstance(node.this, exp.Column) else (node.expression, node.this)
        if not isinstance(col, exp.Column):
            return None, []
        items = [other]
    values = []
    for item in items:
        if (value := dialects.value(item)) is not None:
            values.append(value)
        elif isinstance(item, (exp.Subquery, exp.Select)):
            values.append(f"<subquery {id(item)}>")
        else:
            return None, []                         # an expression the kit cannot count
    return col.name.lower(), values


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
        filters: dict[str, set[str]] = {}
        where = select.args.get("where")
        for node in (where.find_all(exp.EQ, exp.In) if where else []):
            if mine(node):                         # this SELECT's own filters, never a subquery's
                col, values = _filter(node)
                if col and values:
                    filters.setdefault(col, set()).update(values)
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
                n = profile.date_count(prof, *_date_range(where, mine, date_col or col))
                if n is None:
                    unsized.append(col if col != "*rows" else "every row")
                else:
                    factors.append((col if col != "*rows" else "dates (raw rows)", n))
            else:
                split = {r.get(col) for r in (prof or {}).get("dates", []) if col in r}
                factors.append((col, len(split) or OTHER))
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
