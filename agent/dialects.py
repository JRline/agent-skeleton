"""Each source's SQL dialect: how the kit reads a query, writes a row limit, and what it tells the agent.

`DIALECT` in a connector's connector.py names the server's dialect. The parser (sqlglot) knows most by name; ALIASES
adds common names it does not know. A name neither knows is reported in words, and queries on that source are not sent:
a query read in the wrong dialect would be checked as something else than what the server runs.
"""
from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.dialects.dialect import Dialect

# Names people use -> the dialect the parser reads. db2 has none of its own: standard SQL, with FETCH FIRST for limits.
ALIASES = {"sqlserver": "tsql", "mssql": "tsql", "postgresql": "postgres", "impala": "hive", "db2": ""}
_FETCH = {"db2"}


def named(connector) -> str:
    """The dialect as connector.py names it; local data is SQLite; "" when a server's connector names none."""
    return connector.setting("dialect", "sqlite" if connector.kind in ("sqlite", "mock") else "").strip().lower()


def reads(name: str) -> str:
    """The parser's own name for a dialect ("" is standard SQL). Raises ValueError for one it cannot read."""
    name = ALIASES.get(name, name)
    if name and Dialect.get(name) is None:
        raise ValueError(f"DIALECT = {name!r} is not a dialect the kit can read. Use one of: "
                         + ", ".join(sorted({*(k for k in Dialect.classes if k), *ALIASES})) + ".")
    return name


def problem(connector) -> str | None:
    """What is wrong with a connector's DIALECT, for `kit status` and for a refused query."""
    try:
        reads(named(connector))
    except ValueError as e:
        return f"{connector.name}: {e}"
    return None


def limited(query: exp.Expression, n: int, name: str = "") -> str:
    """The query as SQL in its own dialect, returning at most n rows (LIMIT, TOP or FETCH FIRST). A query with a limit of
    its own is wrapped, so the cap never raises it."""
    if query.args.get("limit") or query.args.get("fetch"):
        query = exp.select("*").from_(query.subquery("limited_q"))
    query = query.limit(n)
    if name in _FETCH:
        query.set("limit", exp.Fetch(direction="FIRST", count=exp.Literal.number(n)))
    return query.sql(dialect=reads(name) or None)


def value(node) -> str | None:
    """The text of a literal, also when it is written as a date (DATE '2026-03-26', CAST('2026-03-26' AS DATE)); None for
    anything else."""
    if isinstance(node, (exp.Cast, exp.Date, exp.DateStrToDate, exp.TsOrDsToDate, exp.StrToDate, exp.StrToTime)):
        node = node.this
    return node.this if isinstance(node, exp.Literal) else None


def hint(connector) -> str:
    """One line for the agent: the dialect its SQL for this source is written in, and that dialect's row limit."""
    if problem(connector):
        return f"SQL dialect: ! {problem(connector)} No query is sent to this source until the kit's administrator fixes it."
    name = named(connector)
    example = limited(sqlglot.parse_one("SELECT a FROM t"), 10, name)
    if not name:
        return (f"SQL dialect: not set (DIALECT in its connector.py), so the kit writes standard SQL and `{example}`. If the "
                "server refuses that, tell the kit's administrator.")
    text = f"SQL dialect: {name}. Row limit: `{example}`."
    return text if name == "sqlite" else text + " A column of type DATE may need `DATE '2026-03-26'` or a CAST, not plain text."
