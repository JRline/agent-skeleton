"""`kit run`: check an analysis script, run it in the sandbox, record what each cell produced, report.

The script is the analysis (docs/agent_kit.md §3): the coding agent edits it, the person approves each edit, and
this runner is the only way it runs. Two layers, as for run_python (agent/pysandbox.py):
1. Before anything runs: the static check of every statement (imports, no files, no internals), the script's own
   rules, and every SQL literal through check_select and the required filters.
2. At run time: an isolated `python -I` process (kit/_child.py) with restricted builtins; each run_sql call comes
   back here and goes through the lake's checks on a read-only connection.
Every run is kept: the script as it ran (history/NNN.py), its record (history/NNN.json, and record.json for the
latest) and its query results (results/). The report is short and fixed in form, so the agent never needs to
open a result file.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from sqlglot import exp

from agent import config, credentials, datalake, dialects, pysandbox

from . import broker, session

STATE_DIR = lambda: config.SANDBOX_DIR / ".kit"   # where the broker's address is; set by kit.api

CPU_SECONDS = 120            # the script's own work; time spent waiting for the lake does not count
MAX_STDOUT = 2000            # printed output kept per cell
REPORT_ROWS = 10
_CELL = re.compile(r"^# %%(.*)$", re.MULTILINE)
_KIT_CALLS = {"run_sql", "sql_list", "read_input", "answer"}


# ---------------------------------------------------------------- the script and its cells

def split_cells(text: str) -> list[dict]:
    """The script's `# %%` cells: title, first line, code. Text before the first marker is cell 0 (the
    docstring), kept with the first cell so line numbers stay true."""
    marks = list(_CELL.finditer(text))
    if not marks:
        return [{"title": "Script", "line": 1, "code": text}]
    cells, start = [], 0
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        title = m.group(1).strip() or f"Cell {i + 1}"
        cells.append({"title": title, "line": text.count("\n", 0, start) + 1, "code": text[start:end]})
        start = end
    return cells


def check_script(text: str) -> list[str]:
    """Why the script may not run (empty: it may). Runs before anything is executed."""
    try:
        tree = ast.parse(text)
    except SyntaxError as e:
        return [f"line {e.lineno}: syntax error: {e.msg}"]
    problems = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "kit.script" and not node.level:
            bad = [a.name for a in node.names if a.name not in _KIT_CALLS]
            if bad:
                problems.append(f"line {node.lineno}: kit.script has only {', '.join(sorted(_KIT_CALLS))}.")
            continue
        problem = pysandbox.check_code(ast.get_source_segment(text, node) or ast.unparse(node))
        if problem:
            problems.append(f"line {node.lineno}: {problem}")
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in ("read_csv", "read_excel", "read_json", "ExcelFile"):
            problems.append(f"line {node.lineno}: read data with run_sql(...) or read_input('<file name>'), "
                            f"not .{node.attr}.")
    answers = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "answer"]
    if len(answers) > 1:
        problems.append(f"line {answers[1].lineno}: answer() may be called once, at the end of the script.")
    for call in answers[:1]:
        problems += _answer_shape(call)
    if answers and any(n.lineno > answers[0].lineno for n in tree.body if not _is_answer(n)):
        problems.append(f"line {answers[0].lineno}: answer() must be the last statement of the script.")
    return problems + repeat_problems(tree) + check_sql(tree)


ONE_QUERY = ("One query takes the whole list: `<column> IN ({sql_list(values)})`, with that column in the SELECT and the GROUP BY, "
             "then work on the rows in pandas. When the values come from a condition in the same source, the condition can go "
             "inside: `IN (SELECT ...)`, with its own required filters.")
_AGAIN = (ast.For, ast.While, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.Lambda, ast.FunctionDef)
SAME = 3                     # this many queries that differ only in a value are one query with a list


def repeat_problems(tree: ast.Module) -> list[str]:
    """A query that a script would send again and again, once per value: in a loop, in a function, handed to map, or
    copied. The analyst sees one query and approves it, and the source gets as many as the list is long."""
    problems, inside, called = [], set(), set()
    for node in ast.walk(tree):
        if isinstance(node, _AGAIN):
            once = {id(n) for part in [getattr(node, "iter", None)] + [g.iter for g in getattr(node, "generators", [])[:1]]
                    if part is not None for n in ast.walk(part)}            # what a loop goes over is read once
            inside |= {id(n) for n in ast.walk(node) if id(n) not in once}
        if isinstance(node, ast.Call):
            called.add(id(node.func))
    shapes: dict[str, set[str]] = {}
    lines: dict[str, int] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Name) and node.id == "run_sql"):
            continue
        if id(node) in inside or id(node) not in called:
            problems.append(f"line {node.lineno}: run_sql in a loop or a function sends the same query again for each value. "
                            + ONE_QUERY)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "run_sql" and node.args \
                and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            sql = node.args[0].value
            if shape := _shape(sql):
                shapes.setdefault(shape, set()).add(sql)
                lines.setdefault(shape, node.lineno)
    problems += [f"line {lines[s]}: {len(same)} queries here differ only in a value. " + ONE_QUERY.replace("{sql_list(values)}", "'A', 'B'")
                 for s, same in shapes.items() if len(same) >= SAME]
    return problems


def _shape(sql: str) -> str:
    """The query with its `= value` and IN values blanked; "" when it has a range, whose copies are not one IN."""
    try:
        tree = datalake.parse(sql)[0].copy()
    except datalake.LakeError:
        return ""
    if tree.find(exp.Between, exp.GT, exp.GTE, exp.LT, exp.LTE):
        return ""
    for literal in list(tree.find_all(exp.Literal)):
        if isinstance(literal.parent, (exp.EQ, exp.In)):
            literal.replace(exp.Placeholder())
    return tree.sql()


_STEP = re.compile(r"^Step (\d+)\s*:\s*\S")
LAYOUT = ('Keep the layout `kit new` wrote: the docstring (title, Request, Skill); "# %% Setup" with only the kit '
          'import; one "# %% Step N: <short title>" cell per step, numbered from 1, each with its code; then '
          '"# %% Answer" with only the answer(...) call')


def check_layout(text: str) -> list[str]:
    """The script's shape, which the plan, the record and the shared copy all rely on: the cells `kit new` wrote,
    in order, each step's code in its own cell. Run by the check beside check_script; an agent that rewrites the file freely is sent back here."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []                                            # check_script reports it
    problems = []
    if not ast.get_docstring(tree):
        problems.append("the script must start with its docstring (title, Request, Skill) as `kit new` wrote it.")
    cells = split_cells(text)
    titles = [c["title"] for c in cells] if _CELL.search(text) else []
    if not titles or not titles[0].startswith("Setup"):
        problems.append('the first cell must be "# %% Setup" (no cell markers found, or a different first cell).')
        return _layout(problems)
    statements = lambda cell: [n for n in tree.body if cell["line"] <= n.lineno < cell["end"]]
    for i, c in enumerate(cells):
        c["end"] = cells[i + 1]["line"] if i + 1 < len(cells) else 10**9
    setup = [n for n in statements(cells[0]) if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
    if any(not (isinstance(n, ast.ImportFrom) and n.module == "kit.script") for n in setup):
        problems.append("the Setup cell holds only `from kit.script import ...` as `kit new` wrote it: move "
                        "other code into a Step cell.")
    steps, last = cells[1:-1], cells[-1]
    if len(cells) < 2 or last["title"].lower() != "answer":
        problems.append('the last cell must be "# %% Answer".')
        steps = cells[1:]
    elif any(not _is_answer(n) for n in statements(last)):
        problems.append("the Answer cell holds only the answer(...) call: compute its values in the Step cells.")
    written = [bool(statements(c)) for c in steps]          # step by step: later steps may wait for a result
    for n, c in enumerate(steps, 1):
        m = _STEP.match(c["title"])
        if not m or int(m.group(1)) != n:
            problems.append(f'cell "{c["title"]}" (line {c["line"]}) should be "# %% Step {n}: <short title>".')
        elif not written[n - 1] and (any(written[n:]) or statements(last)):
            problems.append(f"Step {n} (line {c['line']}) has no code but a later cell does: write the steps in "
                            "order (a step may wait only while every step after it and the Answer wait too).")
    if steps and not any(written):                          # a plan that does nothing is not worth an approval
        problems.append("no Step cell has code yet: write the steps (at least Step 1) before checking.")
    return _layout(problems)


def _layout(problems: list[str]) -> list[str]:
    return [f"layout: {p}" for p in problems] + ([f"layout: {LAYOUT}."] if problems else [])


def _answer_shape(call: ast.Call) -> list[str]:
    """The template must be a plain string literal with {variable} fields, so the kit fills each number itself and
    records where it came from. A prepared string (an f-string, .format, a variable) arrives with the numbers already
    in it and nothing to trace."""
    how = ('write answer("""... {variable} ...""", tables={...}): a plain string with {fields} naming script '
           'variables (e.g. {total:,.0f}, {top.name}, {top.share:.1%}); the kit fills them')
    template = call.args[0] if call.args else None
    problems = []
    if not (isinstance(template, ast.Constant) and isinstance(template.value, str)):
        kind = "an f-string" if isinstance(template, ast.JoinedStr) else "not a plain string"
        problems.append(f"line {call.lineno}: the answer template is {kind}, so its numbers cannot be traced: {how}.")
    extra = [k.arg for k in call.keywords if k.arg != "tables"] + \
        (["a third argument"] if len(call.args) > 2 else [])
    if extra:
        problems.append(f"line {call.lineno}: answer() takes only the template and tables=; "
                        f"not {', '.join(map(str, extra))}: {how}.")
    return problems


def _is_answer(node: ast.stmt) -> bool:
    return (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
            and getattr(node.value.func, "id", "") == "answer")


PLACE = re.compile(r"\{[^{}]+\}")


def template(arg: ast.expr) -> str | None:
    """The SQL of a query built at run time from an f-string, with each value shown as `{expression}`, so its
    filters can be listed and checked before the run (a step's query is usually built from an earlier result).
    None when the SQL is a variable or an expression the kit cannot read."""
    if not isinstance(arg, ast.JoinedStr):
        return None
    return "".join(v.value if isinstance(v, ast.Constant) else "{" + ast.unparse(v.value).replace("'", '"') + "}"
                   for v in arg.values).strip()


def parsable(sql: str) -> str:
    """A template the SQL parser reads: a `{expression}` outside quotes becomes the string `'{expression}'`, one
    inside a quoted string stays as it is; either stands for the value the run fills in."""
    parts = sql.split("'")                      # even parts are outside quotes ('' escapes split into two empties)
    return "'".join(PLACE.sub(lambda m: f"'{m.group(0)}'", part) if i % 2 == 0 else part
                    for i, part in enumerate(parts))


def pretty(sql: str) -> str:
    """The SQL laid out one clause and one condition per line, for reading only (the kit runs the SQL as the script
    wrote it). Unchanged when the parser cannot read it."""
    try:
        tree, dialect = datalake.parse(sql)
        return tree.sql(dialect=dialects.reads(dialect) or None, pretty=True)
    except datalake.LakeError:
        return sql.strip()


def readable(sql: str) -> str | None:
    """The template when the SQL parser reads it, else None: a `{...}` that stands for SQL rather than a value
    (a keyword, a whole condition) is checked only when the run sends the full query."""
    try:
        return sql if sql and datalake.parse(sql) else None
    except datalake.LakeError:
        return None


def check_sql(tree: ast.Module) -> list[str]:
    """Every query in a run_sql call, checked without the server, so a bad query is refused before any other
    query runs: a literal one as it is, an f-string one as its template (its `{values}` stand for what the run
    fills in; the full SQL is checked again when it is sent)."""
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "run_sql" and node.args:
            arg = node.args[0]
            sql = (arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                   else readable(parsable(template(arg) or "")))
            problem = sql and (fuzzy_problem(sql) or datalake.static_problem(sql))
            if problem:
                problems.append(f"line {node.lineno}: {problem}")
            elif isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                problem = _source_problem(node, arg.value)
                if problem:
                    problems.append(f"line {node.lineno}: {problem}")
    return problems


def _source_problem(node: ast.Call, sql: str) -> str | None:
    """`source=` names the connector the query's datasets belong to, never a dataset: caught here rather than at run
    time, where it would cost the analyst a second approval."""
    given = next((k.value.value for k in node.keywords if k.arg == "source" and isinstance(k.value, ast.Constant)),
                 node.args[1].value if len(node.args) > 1 and isinstance(node.args[1], ast.Constant) else None)
    if not given:
        return None
    try:
        right = datalake.connector_for(sql)
    except datalake.LakeError:
        return None
    if given != right:
        return (f"source={given!r} is wrong: this query reads datasets of {right}, so use source={right!r} (the "
                "connector, not the dataset; or leave it out).")
    return None


def plan(text: str) -> list[dict]:
    """What a run would do, read from the script without running it: each run_sql call (its SQL, or the template
    for one built at run time, and its source) and each read_input call, with cell and line. This is what the
    analyst approves before `kit run` touches any data, as the LangGraph agent's approval card showed each query."""
    tree = ast.parse(text)
    cells = split_cells(text)
    cell_of = lambda line: max((i for i, c in enumerate(cells, 1) if c["line"] <= line), default=1)
    steps = []
    for node in sorted((n for n in ast.walk(tree) if isinstance(n, ast.Call)), key=lambda n: n.lineno):
        name = getattr(node.func, "id", "")
        if name not in ("run_sql", "read_input") or not node.args:
            continue
        arg = node.args[0]
        literal = isinstance(arg, ast.Constant) and isinstance(arg.value, str)
        step = {"op": name, "cell": cell_of(node.lineno), "title": cells[cell_of(node.lineno) - 1]["title"],
                "line": node.lineno, "literal": literal,
                "text": arg.value.strip() if literal else ast.unparse(arg)}
        if name == "run_sql" and not literal and template(arg):
            step["template"] = template(arg)          # an f-string: its SQL with {values} filled in at run time
        if name == "run_sql":
            given = next((k.value.value for k in node.keywords if k.arg == "source"
                          and isinstance(k.value, ast.Constant)), None)
            if not given and len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                given = node.args[1].value
            try:
                step["source"] = datalake.connector_for(arg.value) if literal else given
            except datalake.LakeError:
                step["source"] = given
        steps.append(step)
    return steps


def markdown_table(rows: list[list], header: list[str]) -> str:
    """A table for the CLI and chat (GitHub markdown, no extra package): numbers right-aligned with thousands
    separators. Cline, Claude Code and VS Code render it; in a plain terminal it still reads as columns."""
    def cell(v):
        if v is None:
            return ""
        if isinstance(v, bool):
            return str(v)
        if isinstance(v, int) or (isinstance(v, float) and v.is_integer() and abs(v) < 1e15):
            return f"{int(v):,}"
        if isinstance(v, float):
            return f"{v:,.4g}" if abs(v) < 1 else f"{v:,.2f}"
        return str(v).replace("|", "\\|").replace("\n", " ")
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    numeric = [any(number(r[i]) for r in rows) and all(number(r[i]) or r[i] is None for r in rows)
               for i in range(len(header))]
    lines = ["| " + " | ".join(str(h).replace("|", "\\|") for h in header) + " |",
             "|" + "|".join("---:" if n else "---" for n in numeric) + "|"]
    lines += ["| " + " | ".join(cell(v) for v in r) + " |" for r in rows]
    return "\n".join(lines)


def sha(text: str) -> str:
    """The script's fingerprint: `kit check` records it, `kit run` runs only a script whose check it matches."""
    return hashlib.sha256(text.encode()).hexdigest()


# ---------------------------------------------------------------- running it

def run(script: Path, fresh: bool = False, approved: str | None = None) -> dict:
    """Check and run one script; keep the record beside it. `approved`: the broker's token for this run (kit/approval.py),
    passed on with each query and kept out of the record. Returns the record (never raises for the script's
    own errors: they are in the record)."""
    script = Path(script).resolve()
    run_dir = script.parent
    text = script.read_text(encoding="utf-8")
    n = _next_number(run_dir)
    (run_dir / "history").mkdir(exist_ok=True)
    (run_dir / "history" / f"{n:03d}.py").write_text(text, encoding="utf-8")
    record = {"run": n, "script": script.name, "started": datetime.now().isoformat(timespec="seconds"),
              "sha": hashlib.sha256(text.encode()).hexdigest()[:12], "queries": [], "cells": [], "answer": None,
              "fresh": fresh}
    started = time.monotonic()
    problems = check_script(text)
    if problems:
        record.update(status="refused", problems=problems)
    else:
        _execute(text, run_dir, n, record, approved)
        _mark_steps(text, run_dir, n, record)
    record["seconds"] = round(time.monotonic() - started, 2)
    _keep(run_dir, n, record)
    return record


def _written(code: str) -> bool:
    return any(line.strip() and not line.strip().startswith("#") for line in code.splitlines()[1:])


def _mark_steps(text: str, run_dir: Path, n: int, record: dict) -> None:
    """Step by step: which cells are as the last run had them with every query reused (the report folds them),
    and which steps are still to write (the report says what comes next)."""
    cells = split_cells(text)
    before = run_dir / "history" / f"{n - 1:03d}.py"
    old = {c["title"]: c["code"] for c in split_cells(before.read_text(encoding="utf-8"))} if before.is_file() else {}
    for cell in record["cells"]:
        code = cells[cell["cell"] - 1]["code"] if cell["cell"] <= len(cells) else None
        mine = [q for q in record["queries"] if q["cell"] == cell["cell"]]
        cell["unchanged"] = bool(code and old.get(cell["title"]) == code and mine
                                 and all(q.get("reused_from") for q in mine))
    record["waiting"] = [c["title"] for c in cells[1:] if not _written(c["code"])]


def _execute(text: str, run_dir: Path, n: int, record: dict, approved: str | None = None) -> None:
    results = run_dir / "results"
    results.mkdir(exist_ok=True)
    job = {"cells": split_cells(text), "inputs": str(config.inputs_dir().resolve()),
           "answer_module": str(Path(__file__).with_name("answer.py")), "cpu_seconds": CPU_SECONDS,
           "max_stdout": MAX_STDOUT, "allowed_modules": sorted(pysandbox.ALLOWED_MODULES),
           "banned_submodules": sorted(pysandbox._BANNED_SUBMODULES),
           "internal_modules": sorted(pysandbox._INTERNAL_MODULES)}
    child = Path(__file__).with_name("_child.py")
    with tempfile.TemporaryDirectory() as empty:
        proc = subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", str(child)], cwd=empty,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                encoding="utf-8", errors="replace", env=child_env())
        try:
            done = _talk(proc, job, results, n, record, approved)
        finally:
            proc.stdin.close()
            proc.wait(timeout=10)
            err = proc.stderr.read()
            proc.stderr.close()
            proc.stdout.close()
    if done is None:
        record.update(status="failed", problems=[f"The script process ended unexpectedly: "
                                                 f"{credentials.scrub(err.strip()[-600:]) or 'no output'}"])
        return
    record["cells"] = done["cells"]
    record["answer"] = _keep_tables(done["answer"], results) if done["answer"] else None
    failed = next((c for c in done["cells"] if not c["ok"]), None)
    record["status"] = "failed" if failed else ("answered" if record["answer"] else "ran")
    if failed:                          # the cells after the failed one never ran: the report lists them as such
        record["not_run"] = [{"cell": i, "title": c["title"], "line": c["line"]}
                             for i, c in enumerate(job["cells"], 1) if i > failed["cell"]]


def child_env() -> dict:
    """The script process's environment: nearly empty, so no setting of the analyst's leaks into it. UTF-8 whatever
    the system's language (`-X utf8` too: a Japanese Windows defaults to cp932). Windows needs SYSTEMROOT (and
    keeps TEMP) or Python cannot start its random numbers, sockets or temporary files."""
    keep = ("SYSTEMROOT", "TEMP", "TMP") if os.name == "nt" else ()
    return {"LANG": "C.UTF-8", **{k: os.environ[k] for k in keep if k in os.environ}}


def _talk(proc, job: dict, results: Path, n: int, record: dict, approved: str | None = None) -> dict | None:
    """Serve the child's queries until it reports the end (None if it died first)."""
    proc.stdin.write(json.dumps(job) + "\n")
    proc.stdin.flush()
    for line in proc.stdout:
        msg = json.loads(line)
        if msg.get("op") == "done":
            return msg
        if msg.get("op") == "sql":
            reply = _query(msg, results, n, len(record["queries"]) + 1, record, approved)
            proc.stdin.write(json.dumps(reply) + "\n")
            proc.stdin.flush()
    return None


def _query(msg: dict, results: Path, n: int, k: int, record: dict, approved: str | None = None) -> dict:
    """One run_sql call: checked, run on its connector, saved to results/ and recorded."""
    sql, entry = str(msg["sql"]), {"q": k, "cell": msg["cell"], "sql": msg["sql"], "source": msg.get("source")}
    path = results / f"r{n:03d}_q{k}.csv"
    try:
        problem = fuzzy_problem(sql)
        if problem:
            raise datalake.LakeError(problem)
        lake = datalake.lake_for(sql)
        if entry["source"] and entry["source"] != lake.connector.name:
            raise datalake.LakeError(f"source={entry['source']!r} is wrong: this query reads datasets of "
                                     f"{lake.connector.name}, so use source={lake.connector.name!r} (or leave it out).")
        started = time.monotonic()
        earlier = None if record.get("fresh") else reusable(results.parent, sql)
        if earlier:                     # step by step: an earlier step's query, unchanged, is not sent again
            shutil.copyfile(results.parent / earlier["path"], path)
            cols, rows = earlier["columns"], earlier["rows"]
            entry["reused_from"] = earlier["run"]
        else:
            entry["sent"] = True          # past the kit's own checks: an error now is the server's
            cols, rows = send(sql, path, approved)
        entry.update(ok=True, source=lake.connector.name, path=f"results/{path.name}", rows=rows, columns=cols,
                     seconds=round(time.monotonic() - started, 2), fingerprint=_sha(path))
        reply = {"ok": True, "path": str(path)}
    except Exception as e:
        error = credentials.scrub(str(e)) if isinstance(e, datalake.LakeError) else f"{type(e).__name__}: {e}"
        entry.update(ok=False, error=error)
        reply = {"ok": False, "error": error}
    record["queries"].append(entry)
    return reply


REUSE_S = 24 * 3600            # an earlier run's result of the same SQL is reused for this long (kit run --fresh: never)


def reusable(run_dir: Path, sql: str) -> dict | None:
    """The newest earlier run of this analysis that sent exactly this query and kept its result, if recent enough:
    replaying the steps already done costs no query, so a step-by-step analysis never re-reads what it has."""
    for path in sorted((run_dir / "history").glob("*.json"), reverse=True):
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        age = time.time() - datetime.fromisoformat(old["started"]).timestamp()
        if age > REUSE_S:
            break
        for q in old.get("queries", []):
            if q.get("ok") and q["sql"].strip() == sql.strip() and (run_dir / q["path"]).is_file() \
                    and _sha(run_dir / q["path"]) == q.get("fingerprint"):
                return {**q, "run": q.get("reused_from") or old["run"]}
    return None


def send(sql: str, path: Path, approved: str | None = None, rows: int | None = None) -> tuple[list[str], int]:
    """Run one checked SELECT and save it as CSV at `path`: through the broker when one is running (it holds the
    sign-ins), else directly when the source needs none. Every query comes here: a script's, and those that passed
    kit/gate.py. `approved` is the broker's token for this approval; `rows` keeps only the first rows of the result."""
    lake = datalake.lake_for(sql)
    sent = broker.send(STATE_DIR(), {"op": "sql", "sql": sql, "path": str(path), "run": approved, "rows": rows})
    if sent is not None:
        if not sent["ok"]:
            raise datalake.LakeError(sent["error"])
        return sent["columns"], sent["rows"]
    if lake.connector.needs_login:
        raise datalake.LakeError(f"{lake.connector.name} needs your sign-in: ask the analyst to start the broker "
                                 "in their own terminal (python kit.py broker), then run again.")
    return lake.export(sql, path, rows, cut=rows is not None)


def fuzzy_problem(sql: str) -> str | None:
    """Matching names inside an analysis query (LIKE, ILIKE, regular expressions, LOWER(col) = ...) hides which rows
    were picked, and on a real lake makes a slow query slower. Names are settled before the script, with
    `kit lookup` and the analyst; the script filters on the exact values they confirmed."""
    try:
        tree, _ = datalake.parse(sql)
    except datalake.LakeError:
        return None                                # the SQL guard reports what is wrong with it
    kinds = [k for k in (getattr(exp, n, None) for n in ("Like", "ILike", "RegexpLike", "RegexpILike", "SimilarTo"))
             if k]
    found = [node.sql() for node in tree.find_all(*kinds)]
    found += [node.sql() for node in tree.find_all(exp.EQ, exp.In)
              if any(isinstance(side, (exp.Lower, exp.Upper)) for side in node.iter_expressions())]
    if not found:
        return None
    return (f"this query matches names ({found[0]}). Settle names before the script: `kit.py find` and "
            "`kit.py lookup <dataset> <column> <words>`, confirm with the analyst, then filter on the exact values "
            "(= or IN).")


def _keep_tables(answer: dict, results: Path) -> dict:
    """The answer's tables as CSV files beside the results; the record keeps their paths."""
    saved = {}
    for i, (title, text) in enumerate(answer.pop("tables").items(), 1):
        path = results / f"answer_{i}_{_slug(title)}.csv"
        path.write_text(text, encoding="utf-8")
        saved[title] = f"results/{path.name}"
    answer["tables"] = saved
    return answer


def _keep(run_dir: Path, n: int, record: dict) -> None:
    text = json.dumps(record, indent=1, default=str)
    (run_dir / "history" / f"{n:03d}.json").write_text(text, encoding="utf-8")
    (run_dir / "record.json").write_text(text, encoding="utf-8")


def _next_number(run_dir: Path) -> int:
    numbers = [int(p.stem) for p in (run_dir / "history").glob("*.py") if p.stem.isdigit()]
    return max(numbers, default=0) + 1


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40] or "table"


# ---------------------------------------------------------------- the report

CHAT_ROWS = 10               # rows of an answer's table repeated in the chat when its text names no figure


def _dated(known) -> bool:
    """Whether every number reads as a month (YYYYMM) or a day (YYYYMMDD)."""
    month = known if known.between(190001, 210012).all() else known // 100 if known.between(19000101, 21001231).all() else None
    return month is not None and (month % 100).between(1, 12).all() and (month is known or (known % 100).between(1, 31).all())


def _figures(column) -> list[str]:
    """A column as an analyst reads it: 33,040 and 4,200, or 0.0345. Years, id
    numbers and dates written as a number (202506, 20250601) stay as they are."""
    import pandas as pd
    if not pd.api.types.is_numeric_dtype(column) or pd.api.types.is_bool_dtype(column):
        return ["(none)" if pd.isna(v) else str(v) for v in column]
    known = column.dropna()
    plain = pd.api.types.is_integer_dtype(column) and (known.between(1900, 2100).all() or _dated(known)
                                                         or re.search(r"(^|_)(id|year|code)s?$", str(column.name), re.I))
    whole = (known == known.round()).all() or known.abs().max() >= 1000
    return ["(none)" if pd.isna(v) else str(v) if plain else f"{v:,.0f}" if whole else f"{v:,.4g}" for v in column]


def _values(answer: dict, folder: Path) -> list[str]:
    """The figures of an answer whose text holds none (one query, kit/api.py `ask`), read from the saved result: the
    analyst sees them in the chat, and no model copied them."""
    import pandas as pd
    if not _one_query(answer):
        return []
    frame = pd.read_csv(folder / next(iter(answer["tables"].values())))
    if frame.empty:
        return ["", "No rows: no data matches these filters."]
    top, names_ = frame.head(CHAT_ROWS), list(frame.columns)
    columns = {c: _figures(top[c]) for c in names_}
    labels = [c for c in names_ if not pd.api.types.is_numeric_dtype(top[c])]
    lines = []
    for n in range(len(top)):
        label = ", ".join(columns[c][n] for c in labels)
        rest = [c for c in names_ if c not in labels]
        values = columns[rest[0]][n] if label and len(rest) == 1 else "; ".join(f"{c} {columns[c][n]}" for c in rest)
        lines.append("- " + ": ".join(x for x in (label, values) if x))
    more = len(frame) - CHAT_ROWS
    return ["", *lines] + ([f"- and {more:,} more rows in the full answer"] if more > 0 else [])


def _one_query(answer: dict | None) -> bool:
    """An answer whose figures are only in its table: its text names none."""
    return bool(answer and answer["tables"] and not answer["bindings"])


def report(record: dict, answer_file: str | None = None, how: str = "", charts: int = 0,
           problems: list[str] = (), folder: Path | None = None) -> str:
    """What the agent reads after a run: status, each cell, each query, the filled answer. The analyst's copy of
    the answer is `answer_file` (answer.html): the chat message gives its text and points there; `how` opens it."""
    lines = [f"Run {record['run']} of {record['script']}: {record['status'].upper()} ({record['seconds']} s)"]
    for p in record.get("problems", []):
        lines.append(f"  ! {p}")
    simple = record["status"] == "answered" and _one_query(record.get("answer"))    # its message below says it all
    if record["cells"] and not simple:
        lines += ["", "Cells:", "", markdown_table([[c["cell"], c["title"], c["line"], "ok" if c["ok"] else "FAILED"]
                                                for c in record["cells"]]
                                               + [[c["cell"], c["title"], c["line"], "not run"]
                                                  for c in record.get("not_run", [])], ["Cell", "Title", "Line", "Result"])]
    if record["queries"] and not simple:
        lines += ["", "Queries:", "", markdown_table(
            [[f"q{q['q']}", q["cell"], q.get("source") or "", q["rows"] if q["ok"] else None,
              (f"{q['path']} (saved result of run {q['reused_from']}, not sent again)" if q.get("reused_from")
               else q["path"]) if q["ok"] else f"{'failed' if q.get('sent') else 'refused'}: {q['error']}"]
             for q in record["queries"]],
            ["Query", "Cell", "Source", "Rows", "Result"])]
    empty = [f"q{q['q']}" for q in record["queries"] if q["ok"] and not q["rows"]]
    if empty:              # the usual sign of a name the data writes in another way
        lines += ["", f"! {', '.join(empty)} returned no rows. Check each filter value the request named with "
                  "`kit.py find` before anything else, and never report an empty result as a zero."]
    for cell in [] if simple else record["cells"]:
        if cell.get("unchanged") and cell["ok"]:
            lines.append(f"\n[{cell['cell']}] {cell['title']}: unchanged since the last run; its queries' saved "
                         "results were reused (nothing sent).")
            continue
        if cell["ok"] and not cell["values"] and not cell["stdout"].strip():
            continue
        lines.append(f"\n[{cell['cell']}] {cell['title']} (line {cell['line']}):")
        if not cell["ok"]:
            lines.append(f"  ! {cell['error']}")
            for q in (q for q in record["queries"] if q["cell"] == cell["cell"] and not q["ok"]):
                how = "the lake ran and rejected" if q.get("sent") else "the kit refused before sending"
                lines += ["", f"q{q['q']} as the script built it ({how}):", "", "```sql", pretty(str(q["sql"])), "```"]
        values = [(name, v) for name, v in cell["values"].items() if v["kind"] == "value"]
        if values:
            lines += ["", markdown_table([[name, v["value"] if isinstance(v["value"], (int, float, str, bool))
                                          or v["value"] is None else repr(v["value"])] for name, v in values],
                                        ["Variable", "Value"])]
        for name, v in cell["values"].items():
            if v["kind"] != "value":
                more = f", first {len(v['rows'])}" if len(v["rows"]) < v["shape"][0] else ""
                lines += ["", f"{name} ({' x '.join(map(str, v['shape']))}{more}):", "",
                          markdown_table(v["rows"], v["columns"])]
        if cell["stdout"].strip():
            lines += ["printed:"] + ["    " + row for row in cell["stdout"].strip().splitlines()[-REPORT_ROWS:]]
    answer = record.get("answer")
    if answer:
        rule = "-" * 40
        where = f"`{answer_file}`" if answer_file else "answer.html beside the script"
        counts = [(len(answer["tables"]), "table"), (charts, "chart")]
        tables = "".join(f" and {n} {what}{'s' * (n != 1)}" for n, what in counts if n)
        lines += ["\nANSWER: send the analyst the message between the lines below, exactly as written, then the "
                  "next steps.", rule, f"**{session.mark(3)}**", "", answer["text"], *(_values(answer, folder) if folder else []), "",
                  f"The full answer{tables}, each step with its queries, and where each number comes from: {where}. "
                  + how, rule]
        if answer["bindings"]:
            lines += ["", "Numbers in the answer:", "", markdown_table([["{" + b["field"] + "}", b["value"]]
                                                               for b in answer["bindings"]], ["Field", "Value"])]
        if answer["tables"] and not simple:
            lines += ["", "Answer tables:", "", markdown_table([[t, p] for t, p in answer["tables"].items()], ["Table", "File"])]
        if problems:
            lines += ["", f"Charts not drawn (the page was written without them; fix page.json, then the kit's "
                      f"`page` command redraws it):"] + [f"  ! {p}" for p in problems]
        elif answer["tables"] and not charts:
            from . import charts as _charts
            lines += ["", _charts.hint(list(answer["tables"]))]
    elif record["status"] == "failed" and record["cells"]:
        bad = next(c for c in record["cells"] if not c["ok"])
        earlier = sum(1 for q in record["queries"] if q["ok"])       # all ran before the failure: all replay
        lines.append(f"\nFAILED at [{bad['cell']}] {bad['title']}: fix that cell (for a query built from an earlier "
                     "result, the SQL above shows the values it was given), check and run again."
                     + (" The query that ran before it replays from its saved result, so it is not sent again." if earlier == 1
                        else f" The {earlier} queries that ran before it replay from saved results, so nothing is sent again."
                        if earlier else "")
                     + (f" {len(record.get('not_run', []))} later cell(s) did not run." if record.get("not_run") else ""))
    elif record["status"] == "ran":
        waiting = [t for t in record.get("waiting", []) if t.lower() != "answer"]
        if waiting:
            lines.append(f"\nSTEP BY STEP: the written steps ran. Read the result above and decide the next step "
                         f"from it (ask the analyst when it needs their choice). Then write {waiting[0]} (only "
                         "that cell), check and run again: the steps already done replay from their saved "
                         "results, so nothing is sent again.")
        else:
            lines.append("\nEvery step ran. Write the Answer cell (answer(...)), check and run again: the steps "
                         "replay from their saved results.")
    return "\n".join(lines)
