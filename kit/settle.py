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
   open. `kit check` refuses a script with an open line (`?`) or without a line for a word looked up since; the plan
   page shows the lines first, so the analyst confirms what each word became when they approve.
"""
from __future__ import annotations

import ast
import csv
import json
import re
import time
from pathlib import Path

from agent import connectors

from . import names, private_folder

LOG = "names.json"
OPEN = ("ASK", "NOT FOUND")
ARROW = re.compile(r"^\s*[-*]\s*(.+?)\s*(?:→|->)\s*(.+?)\s*$")
HEADING = "Names"


# ---------------------------------------------------------------- B: the record of the analyst's words

def _log(state: Path) -> dict:
    path = state / LOG
    return json.loads(path.read_text()) if path.is_file() else {}


def record(state: Path, term: str, verdict: str, candidates: list[str], how: str) -> None:
    """One word and what the kit found for it. A word asked again replaces its entry (and is open again)."""
    private_folder(state)
    log = _log(state)
    log[names.norm(term)] = {"term": term, "verdict": verdict, "candidates": candidates[:6], "how": how,
                             "at": time.time(), "claimed": None}
    (state / LOG).write_text(json.dumps(log, indent=1))


def pending(state: Path) -> list[dict]:
    """The words recorded and not yet in a script that passed its check."""
    return [e for e in _log(state).values() if not e.get("claimed")]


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
        (state / LOG).write_text(json.dumps(log, indent=1))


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
    import sqlglot
    from sqlglot import exp
    try:
        tree = sqlglot.parse_one(sql)
    except sqlglot.errors.ParseError:
        return []
    dims = _dimension_columns()
    used = [t.name for t in tree.find_all(exp.Table) if t.name in dims]
    problems = []
    for node in tree.find_all(exp.EQ, exp.NEQ, exp.In):
        col = next((c for c in node.find_all(exp.Column)), None)
        if col is None:
            continue
        literals = [lit.this for lit in node.find_all(exp.Literal)
                    if lit.is_string and not lit.this.startswith("{")]     # `{x}`: filled in at run time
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
UNSIZED_LEVEL = 20          # members assumed at a top level nobody looked up (top levels are small)
DATES = 260                 # dates assumed when a date column is grouped but not listed (a year of business days)
OTHER = 3                   # values assumed for another grouped column that is not listed (a scenario, a version)


def _cache_rows(state: Path, dataset: str, levels: list[str], need: int) -> list[dict] | None:
    """The dictionary rows of a hierarchy down to level `need` (any lookup at that level or deeper), or None."""
    for col in levels[need:]:
        path = state / "lookups" / f"{dataset}__{col}.csv"
        if path.is_file():
            with path.open(newline="", encoding="utf-8") as f:
                return list(csv.DictReader(f))
    return None


def size_problems(sql: str, state: Path, limit: int = MAX_ROWS) -> list[str]:
    """Queries that would return the dataset at fine granularity: estimated from the dictionary (the lookups) per
    hierarchy, at the deepest level grouped and within its filters, times the dates and other columns grouped. A fine
    level nobody looked up cannot be sized: the agent looks it up first, as an analyst checks the dictionary."""
    import sqlglot
    from sqlglot import exp
    try:
        tree = sqlglot.parse_one(sql)
    except sqlglot.errors.ParseError:
        return []
    found = connectors.datasets()
    problems = []
    for select in tree.find_all(exp.Select):
        mine = lambda n: n.find_ancestor(exp.Select) is select
        tables = [t.name for t in select.find_all(exp.Table) if mine(t) and t.name in found and found[t.name].dimensions]
        if not tables:
            continue
        ds = found[tables[0]]
        if any(isinstance(e, exp.Star) or e.find(exp.Star) and not e.find(exp.Count) for e in select.expressions):
            problems.append(f"SELECT * on {ds.name}: name the columns you need, aggregated to the level the "
                            "question needs.")
            continue
        filters: dict[str, set[str]] = {}
        where = select.args.get("where")
        for node in (where.find_all(exp.EQ, exp.In) if where else []):
            col = next(node.find_all(exp.Column), None)
            values = [lit.this for lit in node.find_all(exp.Literal)]
            if col is not None and values and mine(node):
                filters.setdefault(col.name.lower(), set()).update(values)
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
                if depth >= len(levels) - 2 and len(levels) > 1 or len(levels) == 1:
                    unsized.append(levels[depth])
                    continue
                factors.append((levels[depth], UNSIZED_LEVEL ** (depth + 1) if depth else UNSIZED_LEVEL))
                continue
            keep = [r for r in rows if all(r.get(levels[low.index(c)]) in v for c, v in filters.items() if c in low)]
            factors.append((levels[depth], max(1, len({tuple(r[l] for l in levels[:depth + 1]) for r in keep}))))
        for col in grouped:
            if col in in_dims:
                continue
            listed = filters.get(col)
            factors.append((col if col != "*rows" else "dates (raw rows)",
                            len(listed) if listed else DATES if "date" in col or col == "*rows" else OTHER))
        if unsized:
            problems.append(f"{ds.name} grouped by {', '.join(unsized)}, a fine level the kit has not sized: look "
                            f"it up first (`kit.py lookup {ds.name} {unsized[0]}`, or `--lookup "
                            f"{ds.name}.{unsized[0]}` in a brief) to see how many there are, then aggregate higher "
                            "or filter the block the question needs.")
            continue
        estimate = 1
        for _, n in factors:
            estimate *= n
        if estimate > limit:
            how = " × ".join(f"{name} {n:,}" for name, n in factors)
            problems.append(f"this query on {ds.name} would return about {estimate:,} rows ({how}), more than "
                            f"{limit:,}: it pulls the data at full granularity. Aggregate to the level the question "
                            "needs, filter the block it is about (settled with the analyst), or fewer dates.")
    return problems
