"""Executed by kit/runner.py in a separate `python -I` process, in an empty folder. Not imported by the kit.

Runs one analysis script cell by cell with restricted builtins and imports (as the old agent's code runner did for
run_python), and talks to the runner over its stdin/stdout, one JSON object per line:
  runner -> child: the job          {"code", "cells": [{"title", "line", "code"}], "inputs", "answer_module", ...}
  child -> runner: a query          {"op": "sql", "cell": 1, "sql": "...", "source": null}
  runner -> child: its result       {"ok": true, "path": "...csv"} or {"ok": false, "error": "..."}
  child -> runner: the end          {"op": "done", "cells": [...], "answer": {...} or null}
The script never sees the lake or the record: run_sql is the only way out, and the runner checks every query.
"""
import builtins
import contextlib
import importlib.util
import io
import json
import math
import sys
import traceback
import types
from pathlib import Path

try:
    import resource
except ImportError:          # not on Windows
    resource = None

import numpy as np
import pandas as pd

BLOCKED_BUILTINS = {"open", "exec", "eval", "compile", "__import__", "input", "breakpoint", "exit", "quit",
                    "help", "globals", "locals", "vars", "getattr", "setattr", "delattr", "memoryview"}
SCRIPT = "analysis.py"
PREVIEW_ROWS = 10
_READ_CSV, _READ_EXCEL, _READ_JSON = pd.read_csv, pd.read_excel, pd.read_json


def main():
    proto_in, proto_out = sys.stdin, sys.stdout
    job = json.loads(proto_in.readline())
    if resource is not None:
        with contextlib.suppress(Exception):
            resource.setrlimit(resource.RLIMIT_CPU, (job["cpu_seconds"], job["cpu_seconds"]))
    answer_mod = _load(job["answer_module"], "kit_answer")
    sql_list = _load(job["answer_module"].replace("answer.py", "sqllist.py"), "kit_sqllist").sql_list
    inputs = Path(job["inputs"])
    state = {"cell": 0, "answer": None}

    def send(msg):
        proto_out.write(json.dumps(msg, default=str) + "\n")
        proto_out.flush()

    def run_sql(sql, source=None):
        send({"op": "sql", "cell": state["cell"], "sql": sql, "source": source})
        reply = json.loads(proto_in.readline())
        if not reply.get("ok"):
            raise RuntimeError(reply.get("error", "query failed"))
        return _READ_CSV(reply["path"])

    def read_input(name, **kwargs):
        full = (inputs / name).resolve()
        if inputs.resolve() not in full.parents or not full.is_file():
            raise FileNotFoundError(f"No input file {name!r}: name one of the files in inputs/.")
        suffix = full.suffix.lower()
        readers = {".csv": _READ_CSV, ".xlsx": _READ_EXCEL, ".xlsm": _READ_EXCEL, ".xls": _READ_EXCEL,
                   ".json": _READ_JSON}
        if suffix not in readers:
            raise ValueError(f"{name}: not a table file (CSV, Excel or JSON).")
        return readers[suffix](full, **kwargs)

    def answer(template, tables=None):
        if state["answer"] is not None:
            raise RuntimeError("answer() was already called: a script has one answer, at the end.")
        text, bindings = answer_mod.fill(template, env)
        state["answer"] = {"cell": state["cell"], "template": template, "text": text.strip(), "bindings": bindings,
                           "tables": {str(t): _csv(v) for t, v in (tables or {}).items()}}
        return text

    def blocked(*args, **kwargs):
        raise PermissionError("Read data with run_sql(...) or read_input('<file name>') only.")

    for name in ("read_csv", "read_excel", "read_json", "read_parquet", "read_table", "read_sql", "ExcelFile"):
        setattr(pd, name, blocked)

    script = types.ModuleType("kit.script")
    script.run_sql, script.read_input, script.answer, script.sql_list = run_sql, read_input, answer, sql_list
    package = types.ModuleType("kit")
    package.script = script
    fakes = {"kit": package, "kit.script": script}

    real_import = builtins.__import__
    allowed, banned_parts = set(job["allowed_modules"]), set(job["banned_submodules"])
    internal = set(job["internal_modules"])

    def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name in fakes:
            return fakes[name] if fromlist else package
        parts = name.split(".")
        if name in internal:
            return real_import(name, globals, locals, fromlist, level)
        if level or parts[0] not in allowed or set(parts[1:]) & banned_parts:
            raise ImportError(f"import of {name} is not allowed in an analysis script")
        return real_import(name, globals, locals, fromlist, level)

    safe = {k: v for k, v in vars(builtins).items() if k not in BLOCKED_BUILTINS}
    safe["__import__"] = guarded_import
    env = {"__builtins__": safe, "__name__": "__main__"}

    cells = []
    for i, cell in enumerate(job["cells"], 1):
        state["cell"] = i
        before = {k: id(v) for k, v in env.items()}
        out = io.StringIO()
        record = {"cell": i, "title": cell["title"], "line": cell["line"]}
        try:
            code = compile("\n" * (cell["line"] - 1) + cell["code"], SCRIPT, "exec")
            with contextlib.redirect_stdout(out):
                exec(code, env)  # noqa: S102 - checked by the runner, isolated process
            record["ok"] = True
        except Exception as e:
            record.update(ok=False, error=_error(e))
        record["stdout"] = out.getvalue()[-job["max_stdout"]:]
        record["values"] = {k: _preview(v) for k, v in env.items()
                            if (k not in before or before[k] != id(v)) and _shown(k, v)}
        cells.append(record)
        if not record["ok"]:
            break
    send({"op": "done", "cells": cells, "answer": state["answer"]})


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _error(e: Exception) -> str:
    """The error with the script line it happened on (the frames of the kit itself are left out)."""
    lines = [f.lineno for f in traceback.extract_tb(e.__traceback__) if f.filename == SCRIPT]
    where = f"line {lines[-1]}: " if lines else ""
    return f"{where}{type(e).__name__}: {e}"[:800]


def _shown(name, value) -> bool:
    if name.startswith("_") or isinstance(value, (types.ModuleType, types.FunctionType, type)):
        return False
    return isinstance(value, (pd.DataFrame, pd.Series, int, float, str, np.generic))


def _preview(value) -> dict:
    """A value as the report shows it. Tables come as columns and rows (plain JSON values, the index as a column
    when it carries labels), so the runner prints them as markdown tables the chat renders."""
    if isinstance(value, pd.Series):
        named = value.rename_axis(value.index.name or "item")
        columns, rows = _rows(named.to_frame(name=value.name if isinstance(value.name, str) else "value"))
        return {"kind": "series", "shape": [len(value)], "columns": columns, "rows": rows}
    if isinstance(value, pd.DataFrame):
        columns, rows = _rows(value)
        return {"kind": "table", "shape": list(value.shape), "columns": columns, "rows": rows}
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        value = str(value)
    return {"kind": "value", "value": value.item() if isinstance(value, np.generic) else value}


def _rows(table: pd.DataFrame) -> tuple[list[str], list[list]]:
    if not isinstance(table.index, pd.RangeIndex):
        table = table.reset_index()
    head = table.head(PREVIEW_ROWS)
    return [str(c) for c in head.columns], [[_plain(v) for v in r] for r in head.itertuples(index=False)]


def _plain(v):
    """A cell as a JSON value: numbers stay numbers (the table right-aligns them), the rest is short text."""
    if isinstance(v, np.generic):
        v = v.item()
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(v, float) and math.isinf(v):
        return str(v)
    if isinstance(v, (bool, int, float)):
        return v
    return str(v)[:40]


def _csv(table) -> str:
    if isinstance(table, pd.Series):
        table = table.reset_index()
    if not isinstance(table, pd.DataFrame):
        raise TypeError("answer(tables=...) takes DataFrames, e.g. tables={'<title>': table}.")
    keep_index = not isinstance(table.index, pd.RangeIndex)
    return table.to_csv(index=keep_index)


if __name__ == "__main__":
    main()
