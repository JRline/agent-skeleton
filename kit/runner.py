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
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

import sqlglot
from sqlglot import exp

from agent import config, credentials, datalake, pysandbox

from . import broker

STATE_DIR = lambda: config.SANDBOX_DIR / ".kit"   # where the broker's address is; set by kit.api

CPU_SECONDS = 120            # the script's own work; time spent waiting for the lake does not count
MAX_STDOUT = 2000            # printed output kept per cell
REPORT_ROWS = 10
STANDALONE = "import sys; sys.path.insert(0, "          # starts the Setup line that lets a person run a script by hand
_CELL = re.compile(r"^# %%(.*)$", re.MULTILINE)
_KIT_CALLS = {"run_sql", "read_input", "answer"}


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
    lines = text.splitlines()
    for node in tree.body:
        if STANDALONE in lines[node.lineno - 1]:                  # the Setup line for running the script by hand
            message = (f"line {node.lineno}: comment out the line for running the script yourself (`# {STANDALONE}"
                       "...`) again. `kit check` and `kit run` set up the kit themselves.")
            if message not in problems:
                problems.append(message)
            continue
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
    return problems + check_sql(tree)


def _answer_shape(call: ast.Call) -> list[str]:
    """The template must be a plain string literal with {variable} fields, so the kit fills each number itself and
    records where it came from. A prepared string (an f-string, .format, a variable) arrives with the numbers already
    in it and nothing to trace."""
    how = ('write answer("""... {variable} ...""", tables={...}): a plain string with {fields} naming script '
           'variables (e.g. {rwa_total:,.0f}, {top.risk_type}, {top.share:.1%}); the kit fills them')
    template = call.args[0] if call.args else None
    problems = []
    if not (isinstance(template, ast.Constant) and isinstance(template.value, str)):
        kind = "an f-string" if isinstance(template, ast.JoinedStr) else "not a plain string"
        problems.append(f"line {call.lineno}: the answer template is {kind}, so its numbers cannot be traced: {how}.")
    extra = [k.arg for k in call.keywords if k.arg != "tables"] + (["a third argument"] if len(call.args) > 2 else [])
    if extra:
        problems.append(f"line {call.lineno}: answer() takes only the template and tables=; "
                        f"not {', '.join(map(str, extra))}: {how}.")
    return problems


def _is_answer(node: ast.stmt) -> bool:
    return (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
            and getattr(node.value.func, "id", "") == "answer")


def check_sql(tree: ast.Module) -> list[str]:
    """Every query written literally in a run_sql call, checked without the server, so a bad query is refused
    before any other query runs. A query built at run time is checked when it is sent."""
    problems = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "run_sql" and node.args
                and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
            problem = datalake.static_problem(node.args[0].value)
            if problem:
                problems.append(f"line {node.lineno}: {problem}")
    return problems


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


def filters(sql: str) -> list[tuple[str, str]]:
    """Each condition the query's WHERE clauses join with AND, as (column, condition), outer query first: what the
    analyst checks before approving (dates, partition, slice, business filters). Empty when the SQL does not parse."""
    try:
        tree = sqlglot.parse_one(sql, read="sqlite")
    except sqlglot.errors.ParseError:
        return []
    seen, out = set(), []
    for where in tree.find_all(exp.Where):
        parts, todo = [], [where.this]
        while todo:
            node = todo.pop(0)
            if isinstance(node, exp.And):
                todo[:0] = [node.left, node.right]
            else:
                parts.append(node.unnest() if isinstance(node, exp.Paren) else node)
        for cond in parts:
            cond = cond.copy()
            for sub in list(cond.find_all(exp.Select)):          # a subquery's own filters get their own rows
                sub.replace(exp.var("<subquery>"))
            cols = list(dict.fromkeys(c.name for c in cond.find_all(exp.Column)))
            text = cond.sql(dialect="sqlite")
            if text not in seen:
                seen.add(text)
                out.append((", ".join(cols), text))
    return out


def markdown_table(rows: list[list], header: list[str]) -> str:
    """A GitHub-style table (no extra package): numbers right-aligned with thousands separators, so the analyst
    reads the result directly in chat panes that render markdown (VS Code, Cline, Claude Code)."""
    def cell(v):
        if isinstance(v, bool) or v is None:
            return "" if v is None else str(v)
        if isinstance(v, int) or (isinstance(v, float) and v.is_integer() and abs(v) < 1e15):
            return f"{int(v):,}"
        if isinstance(v, float):
            return f"{v:,.4g}" if abs(v) < 1 else f"{v:,.2f}"
        return str(v).replace("|", "\\|").replace("\n", " ")
    numeric = [all(isinstance(r[i], (int, float)) and not isinstance(r[i], bool) for r in rows if r[i] is not None)
               and any(r[i] is not None for r in rows) for i in range(len(header))]
    lines = ["| " + " | ".join(map(str, header)) + " |",
             "|" + "|".join("---:" if n else "---" for n in numeric) + "|"]
    lines += ["| " + " | ".join(cell(v) for v in r) + " |" for r in rows]
    return "\n".join(lines)


def sha(text: str) -> str:
    """The script's fingerprint: `kit check` records it, `kit run` runs only a script whose check it matches."""
    return hashlib.sha256(text.encode()).hexdigest()


# ---------------------------------------------------------------- running it

def run(script: Path) -> dict:
    """Check and run one script; keep the record beside it. Returns the record (never raises for the script's
    own errors: they are in the record)."""
    script = Path(script).resolve()
    run_dir = script.parent
    text = script.read_text()
    n = _next_number(run_dir)
    (run_dir / "history").mkdir(exist_ok=True)
    (run_dir / "history" / f"{n:03d}.py").write_text(text)
    record = {"run": n, "script": script.name, "started": datetime.now().isoformat(timespec="seconds"),
              "sha": hashlib.sha256(text.encode()).hexdigest()[:12], "queries": [], "cells": [], "answer": None}
    started = time.monotonic()
    problems = check_script(text)
    if problems:
        record.update(status="refused", problems=problems)
    else:
        _execute(text, run_dir, n, record)
    record["seconds"] = round(time.monotonic() - started, 2)
    _keep(run_dir, n, record)
    return record


def _execute(text: str, run_dir: Path, n: int, record: dict) -> None:
    results = run_dir / "results"
    results.mkdir(exist_ok=True)
    job = {"cells": split_cells(text), "inputs": str(config.inputs_dir().resolve()),
           "answer_module": str(Path(__file__).with_name("answer.py")), "cpu_seconds": CPU_SECONDS,
           "max_stdout": MAX_STDOUT, "allowed_modules": sorted(pysandbox.ALLOWED_MODULES),
           "banned_submodules": sorted(pysandbox._BANNED_SUBMODULES),
           "internal_modules": sorted(pysandbox._INTERNAL_MODULES)}
    child = Path(__file__).with_name("_child.py")
    with tempfile.TemporaryDirectory() as empty:
        proc = subprocess.Popen([sys.executable, "-I", "-B", str(child)], cwd=empty, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env={"LANG": "C.UTF-8"})
        try:
            done = _talk(proc, job, results, n, record)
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


def _talk(proc, job: dict, results: Path, n: int, record: dict) -> dict | None:
    """Serve the child's queries until it reports the end (None if it died first)."""
    proc.stdin.write(json.dumps(job) + "\n")
    proc.stdin.flush()
    for line in proc.stdout:
        msg = json.loads(line)
        if msg.get("op") == "done":
            return msg
        if msg.get("op") == "sql":
            reply = _query(msg, results, n, len(record["queries"]) + 1, record)
            proc.stdin.write(json.dumps(reply) + "\n")
            proc.stdin.flush()
    return None


def _query(msg: dict, results: Path, n: int, k: int, record: dict) -> dict:
    """One run_sql call: checked, run on its connector, saved to results/ and recorded."""
    sql, entry = str(msg["sql"]), {"q": k, "cell": msg["cell"], "sql": msg["sql"], "source": msg.get("source")}
    path = results / f"r{n:03d}_q{k}.csv"
    try:
        lake = datalake.lake_for(sql)
        if entry["source"] and entry["source"] != lake.connector.name:
            raise datalake.LakeError(f"source={entry['source']!r} is wrong: this query reads datasets of "
                                     f"{lake.connector.name}, so use source={lake.connector.name!r} (or leave it out).")
        started = time.monotonic()
        sent = broker.send(STATE_DIR(), {"op": "sql", "sql": sql, "path": str(path)})
        if sent is not None:                       # a broker is running: it holds the logins and runs the query
            if not sent["ok"]:
                raise datalake.LakeError(sent["error"])
            cols, rows = sent["columns"], sent["rows"]
        elif lake.connector.needs_login:
            raise datalake.LakeError(f"{lake.connector.name} needs your sign-in: ask the analyst to start the broker "
                                     "in their own terminal (python kit.py broker), then run again.")
        else:
            cols, rows = lake.export(sql, path)
        entry.update(ok=True, source=lake.connector.name, path=f"results/{path.name}", rows=rows, columns=cols,
                     seconds=round(time.monotonic() - started, 2), fingerprint=_sha(path))
        reply = {"ok": True, "path": str(path)}
    except Exception as e:
        error = credentials.scrub(str(e)) if isinstance(e, datalake.LakeError) else f"{type(e).__name__}: {e}"
        entry.update(ok=False, error=error)
        reply = {"ok": False, "error": error}
    record["queries"].append(entry)
    return reply


def _keep_tables(answer: dict, results: Path) -> dict:
    """The answer's tables as CSV files beside the results; the record keeps their paths."""
    saved, shown = {}, {}
    for i, (title, text) in enumerate(answer.pop("tables").items(), 1):
        path = results / f"answer_{i}_{_slug(title)}.csv"
        path.write_text(text)
        saved[title] = f"results/{path.name}"
        shown[title] = _table_markdown(path, saved[title])
    answer["tables"], answer["shown"] = saved, shown
    return answer


def _keep(run_dir: Path, n: int, record: dict) -> None:
    text = json.dumps(record, indent=1, default=str)
    (run_dir / "history" / f"{n:03d}.json").write_text(text)
    (run_dir / "record.json").write_text(text)


def _next_number(run_dir: Path) -> int:
    numbers = [int(p.stem) for p in (run_dir / "history").glob("*.py") if p.stem.isdigit()]
    return max(numbers, default=0) + 1


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40] or "table"


# ---------------------------------------------------------------- the report

def report(record: dict, answer_file: str | None = None) -> str:
    """What the agent reads after a run: status, each cell, each query, the filled answer. The analyst's copy of
    the answer is `answer_file` (answer.md): the chat message gives its text and points there for the tables."""
    lines = [f"Run {record['run']} of {record['script']}: {record['status'].upper()} ({record['seconds']} s)"]
    for p in record.get("problems", []):
        lines.append(f"  ! {p}")
    queries = {}
    for q in record["queries"]:
        queries.setdefault(q["cell"], []).append(q)
    for cell in record["cells"]:
        lines.append(f"\n[{cell['cell']}] {cell['title']} (line {cell['line']}): {'ok' if cell['ok'] else 'FAILED'}")
        for q in queries.get(cell["cell"], []):
            lines.append(f"  query q{q['q']} on {q.get('source')}: " +
                         (f"{q['rows']:,} rows -> {q['path']}" if q["ok"] else f"refused: {q['error']}"))
        if not cell["ok"]:
            lines.append(f"  ! {cell['error']}")
        for name, v in cell["values"].items():
            if v["kind"] == "value":
                lines.append(f"  {name} = {v['value']!r}")
            else:
                lines.append(f"  {name}: {' x '.join(map(str, v['shape']))}")
                lines += ["    " + row for row in v["head"].splitlines()[:REPORT_ROWS + 1]]
        if cell["stdout"].strip():
            lines += ["  printed:"] + ["    " + row for row in cell["stdout"].strip().splitlines()[-REPORT_ROWS:]]
    answer = record.get("answer")
    if answer:
        rule = "-" * 40
        where = f"`{answer_file}`" if answer_file else "answer.md beside the script"
        tables = f" and {len(answer['tables'])} table{'s' * (len(answer['tables']) != 1)}" if answer["tables"] else ""
        lines += ["\nANSWER: send the analyst the message between the lines below, exactly as written, then the "
                  "next steps.", rule, "**[Workflow 4/5 · Answer]**", "", answer["text"], "",
                  f"The full answer{tables}, with where each number comes from, is in {where}. Open it in VS Code's "
                  "markdown preview (Ctrl+Shift+V; Cmd+Shift+V on a Mac) to see its tables.", rule]
        if answer["bindings"]:
            lines.append("Numbers: " + "; ".join(f"{{{b['field']}}} = {b['value']}" for b in answer["bindings"]))
        lines += [f"Table: {title} -> {path}" for title, path in answer["tables"].items()]
    elif record["status"] == "ran":
        lines.append("\nNo answer yet: end the script with answer(...).")
    return "\n".join(lines)


ANSWER_ROWS = 20


def _table_markdown(full: Path, path: str, limit: int = ANSWER_ROWS) -> str:
    """An answer table as markdown for the analyst: the first `limit` rows, and where the full table is."""
    import pandas as pd
    try:
        df = pd.read_csv(full)
    except (OSError, ValueError) as e:
        return f"(table not readable: {e})"
    rows = [[None if pd.isna(v) else (v.item() if hasattr(v, "item") else v) for v in r]
            for r in df.head(limit).itertuples(index=False)]
    note = "" if len(df) <= limit else f"\n\nFirst {limit} of {len(df):,} rows; full table: `{path}`"
    return markdown_table(rows, list(df.columns)) + note


FILE_ROWS = 200     # answer.md holds more of each table than the chat message would


def answer_markdown(record: dict, run_dir: Path, title: str, request: str, script: str) -> str:
    """answer.md: the analyst's copy of the answer, as a document for a markdown preview. The text, each table,
    then where every number comes from (its field in the script) and what the run read."""
    answer = record["answer"]
    queries = record["queries"]
    done = [q for q in queries if q["ok"]]
    read = [f"{len(done)} quer{'y' if len(done) == 1 else 'ies'} on "
            f"{', '.join(sorted({q.get('source') or '?' for q in done}))} ({sum(q['rows'] for q in done):,} rows)"] \
        if done else []
    lines = [f"# Answer: {title}", "", "**[Workflow 4/5 · Answer]**", "",
             markdown_table([["Request", request or "(not recorded)"], ["Script", f"`{script}`, run {record['run']}"],
                             ["Run at", record["started"].replace("T", " ")],
                             ["Read", ", ".join(read) or "no queries"]], ["Item", "Value"]),
             "", "## Answer", "", answer["text"]]
    for name, path in answer["tables"].items():
        lines += ["", f"## {name}", "", _table_markdown(run_dir / path, path, FILE_ROWS)]
    if answer["bindings"]:
        lines += ["", "## Where each number comes from", "",
                  "Each number in the answer is a variable of the script, filled in by the kit, not typed by the agent.",
                  "", markdown_table([[f"`{b['field']}`", b["value"]] for b in answer["bindings"]], ["Field", "Value"])]
    if queries:
        lines += ["", "## Queries run", "", markdown_table(
            [[q["q"], q.get("source") or "", q.get("rows") if q["ok"] else "refused",
              f"`{q['path']}`" if q["ok"] else q.get("error", "")] for q in queries],
            ["#", "Source", "Rows", "Result file"])]
    lines += ["", f"The SQL of each query is in the script (`{script}`); this file is rewritten at every run.", ""]
    return "\n".join(lines)
