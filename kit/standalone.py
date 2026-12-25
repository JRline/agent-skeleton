"""analysis_standalone.py: a copy of an analysis that runs on its own, for anyone, without the kit or the agent.

`kit run` writes it beside the script after each run that answers. Its analysis cells are the checked script's,
unchanged; only the Setup cell differs: instead of `from kit.script import ...` it defines run_sql, sql_list,
read_input and answer itself, with Python's standard library and pandas (pyodbc for an ODBC source). It holds each source's
connection string without any sign-in; the user ID is asked with input() and the password with getpass, held in
memory for that run only.

Under the kit a query's result reaches the script as a CSV file read back by pandas; the copy does the same round
trip, so dates, numbers and empty values have the same types as in the run the analyst approved.
"""
from __future__ import annotations

import ast
import inspect
import re
from datetime import datetime
from pathlib import Path

from agent import connectors
from agent.connectors import odbc

from . import runner, sqllist

FILE = "analysis_standalone.py"
KINDS = ("odbc", "sqlite")          # what the copy can connect to by itself; mock and custom kinds need the kit

SETUP = r'''# %% Setup (written by the analysis kit: how this copy connects on its own; the analysis starts at Step 1)
import getpass
import io
import re
import sqlite3
import string
from pathlib import Path

import pandas as pd

SOURCES = {sources}
DATASETS = {datasets}       # dataset -> source, for a run_sql call that names no source
HERE = Path(__file__).resolve().parent
INPUT_FOLDERS = [folder / "inputs" for folder in (HERE, *HERE.parents)]   # beside this file, else the nearest above
_OPEN = {{}}


def run_sql(sql, source=None):
    """One query on a source; the result as a table (a CSV round trip, as under the kit)."""
    if source is None:
        found = {{s for name, s in DATASETS.items() if re.search(rf"\b{{name}}\b", sql, re.I)}}
        if len(found) != 1:
            raise ValueError(f"Say which source the query reads: run_sql(sql, source=...), one of {{sorted(SOURCES)}}.")
        source = found.pop()
    if source not in SOURCES:
        raise ValueError(f"Unknown source {{source!r}}; this copy knows {{sorted(SOURCES)}}.")
    if source not in _OPEN:
        _OPEN[source] = _connect(source, SOURCES[source])
    cur = _OPEN[source].cursor()
    cur.execute(sql)
    table = pd.DataFrame.from_records(cur.fetchall(), columns=[d[0] for d in cur.description])
    buffer = io.StringIO()
    table.to_csv(buffer, index=False)
    buffer.seek(0)
    return pd.read_csv(buffer)


def _connect(name, s):
    if s["kind"] == "sqlite":
        conn = sqlite3.connect(":memory:")
        for path in sorted(Path(s["data"]).glob("*.csv")):
            pd.read_csv(path).to_sql(path.stem, conn, index=False)
        return conn
    if s["kind"] != "odbc":
        raise RuntimeError(f"{{name}}: this copy cannot connect to a {{s['kind']}} source on its own.")
    import pyodbc
    text, password = s["connection"], None
    if s["needs_login"]:
        user = input(f"User ID for {{name}}: ")
        password = getpass.getpass(f"Password for {{user}} on {{name}} (not shown): ")
        if s["quoting"] == "braces":
            value = lambda v: "{{" + v.replace("}}", "}}}}") + "}}"
        elif any(c in v for v in (user, password) for c in ";{{}}"):
            raise RuntimeError(f"{{name}}: the user ID or password contains ; {{{{ or }}}}, which this connection cannot carry.")
        else:
            value = lambda v: v
        user_kw, pwd_kw = s["login_keywords"]
        text = f"{{text}};{{user_kw}}={{value(user)}};{{pwd_kw}}={{value(password)}}"
    try:
        return pyodbc.connect(text)
    except pyodbc.Error as e:                      # never show the password, even if the driver echoes it
        raise RuntimeError(str(e).replace(password, "***") if password else str(e)) from None


def read_input(name, **kwargs):
    """An input file (CSV, Excel or JSON) by name, from an inputs folder beside this file (or the nearest one
    above it, as in the analyst's own workspace): the copy names no folder of the analyst's own."""
    for folder in INPUT_FOLDERS:
        path = folder / name
        if path.is_file():
            suffix = path.suffix.lower()
            if suffix == ".csv":
                return pd.read_csv(path, **kwargs)
            if suffix in (".xlsx", ".xlsm", ".xls"):
                return pd.read_excel(path, **kwargs)
            if suffix == ".json":
                return pd.read_json(path, **kwargs)
            raise ValueError(f"{{name}}: not a table file (CSV, Excel or JSON).")
    raise FileNotFoundError(f"Input file {{name}} not found: put it in an inputs folder beside this file ({{INPUT_FOLDERS[0]}}).")


def _field(field):
    """The value a field names; a column or row label comes before a pandas method of the same name."""
    first, rest = string._string.formatter_field_name_split(field)
    value = globals()[first]
    for is_attribute, key in rest:
        labels = getattr(value, {{1: "index", 2: "columns"}}.get(getattr(value, "ndim", 0), ""), None)
        if is_attribute and not (labels is not None and hasattr(value, "loc") and key in labels):
            value = getattr(value, key)
        else:
            value = value[key]
    return value


def answer(template, tables=None):
    """Print the answer with each {{variable}} filled from this script, then its tables."""
    parts = []
    for literal, field, spec, _ in string.Formatter().parse(template):
        parts.append(literal)
        if field is not None:
            value = _field(field)
            if hasattr(value, "item") and getattr(value, "size", 1) == 1:
                value = value.item()
            parts.append(format(value, spec))
    text = "".join(parts).strip()
    print(text)
    for title, table in (tables or {{}}).items():
        print(f"\n{{title}}\n{{table.to_string() if hasattr(table, 'to_string') else table}}")
    return text
'''


def build(text: str, title: str, request: str, script: str, run: int) -> str:
    """The standalone copy of a checked script: a new docstring and Setup cell, then its cells from Step 1 on."""
    used = _sources(text)
    every = connectors.enabled()
    sources = {name: _settings(every[name]) for name in sorted(used) if name in every}
    datasets = {ds: name for name in sources for ds in every[name].datasets}
    cells = runner.split_cells(text)
    body = "\n".join(text.splitlines()[cells[1]["line"] - 1:]) if len(cells) > 1 else ""
    inputs = [s["text"] for s in runner.plan(text) if s["op"] == "read_input" and s["literal"]]
    needs = ["Python 3.10 or later", "pandas"]
    for name, s in sources.items():
        if s["kind"] == "odbc":
            needs.append(f"pyodbc and the ODBC driver in {name}'s connection string")
    cannot = [f"{name} ({s['kind']})" for name, s in sources.items() if s["kind"] not in KINDS]
    doc = [title, *([f"Request: {request}"] if request else []), "",
           f"A copy of {script} (run {run}, {datetime.now():%Y-%m-%d %H:%M}) that runs on its own, without the",
           "analysis kit or the agent. The cells from Step 1 on are the analysis as it was checked and run.",
           f"Needs: {', '.join(needs)}.", f"Run:   python {FILE}"]
    if any(s["needs_login"] for s in sources.values()):
        doc.append("It asks for your user ID and password (the password with getpass, not shown) once per source, "
                   "and keeps\nthem in memory for this run only: nothing is saved.")
    if inputs:
        doc.append(f"Input files it reads, from an inputs folder beside this file: {', '.join(inputs)}.")
    if cannot:
        doc.append(f"Cannot connect on its own to: {', '.join(cannot)} (they need the kit).")
    setup = SETUP.format(sources=_literal(sources), datasets=_literal(datasets))
    setup = setup.replace("def _connect(", inspect.getsource(sqllist.sql_list) + "\n\ndef _connect(", 1)
    head = '"""' + "\n".join(doc).replace('"""', "'''") + '\n"""\n'
    return head + setup + "\n\n" + body.rstrip() + "\n"


def _sources(text: str) -> set[str]:
    """The sources the script's queries name, or would be routed to by their datasets."""
    found = {s.get("source") for s in runner.plan(text) if s["op"] == "run_sql"}
    if None in found or "" in found:                  # a query with no source we can tell: give the copy them all
        return set(connectors.enabled())
    return found


def _settings(c) -> dict:
    """What the copy needs to connect: never a user ID or password (connector.py holds none)."""
    s = {"kind": c.kind, "needs_login": bool(c.needs_login)}
    if c.kind == "odbc":
        s.update(connection=odbc._base(c), quoting=str(c.settings.get("login_quoting") or "plain").lower(),
                 login_keywords=list(c.settings.get("login_keywords") or ("UID", "PWD")))
    elif c.kind == "sqlite":
        s["data"] = str(c.path("data", "data").resolve())
    return s


def _literal(value) -> str:
    """A Python literal for the generated file (repr of plain dicts, lists and strings), checked to parse back."""
    text = repr(value)
    ast.literal_eval(text)
    return text
