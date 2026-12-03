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

from agent import config, credentials, datalake, pysandbox

from . import broker

STATE_DIR = lambda: config.SANDBOX_DIR / ".kit"   # where the broker's address is; set by kit.api

CPU_SECONDS = 120            # the script's own work; time spent waiting for the lake does not count
MAX_STDOUT = 2000            # printed output kept per cell
REPORT_ROWS = 10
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
    if answers and any(n.lineno > answers[0].lineno for n in tree.body if not _is_answer(n)):
        problems.append(f"line {answers[0].lineno}: answer() must be the last statement of the script.")
    return problems + check_sql(tree)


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
        proc = subprocess.Popen([sys.executable, "-I", str(child)], cwd=empty, stdin=subprocess.PIPE,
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
    saved = {}
    for i, (title, text) in enumerate(answer.pop("tables").items(), 1):
        path = results / f"answer_{i}_{_slug(title)}.csv"
        path.write_text(text)
        saved[title] = f"results/{path.name}"
    answer["tables"] = saved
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

def report(record: dict) -> str:
    """What the agent reads after a run: status, each cell, each query, the filled answer."""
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
        lines += ["\nANSWER", answer["text"]]
        if answer["bindings"]:
            lines.append("Numbers: " + "; ".join(f"{{{b['field']}}} = {b['value']}" for b in answer["bindings"]))
        lines += [f"Table: {title} -> {path}" for title, path in answer["tables"].items()]
    elif record["status"] == "ran":
        lines.append("\nNo answer yet: end the script with answer(...).")
    return "\n".join(lines)
