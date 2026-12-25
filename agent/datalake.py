"""Read-only SQL access to the datasets of the enabled connectors, for the kit's run_sql (kit/runner.py,
kit/broker.py).

Connectors and datasets are extensions (extensions/connectors/<name>/: connector.py, datasets/*.md; loaded by
agent/connectors). Each query runs on the one connector that holds its datasets, signed in as the user when the
connector needs it. Data sources are remote and read-only: the agent never loads, uploads or writes anything.

Two independent safety layers: `check_select` (one SELECT/WITH statement on documented datasets only, from the
query parsed by sqlglot) and a read-only connection (SQLite: an authorizer that denies anything but reading; servers: a read-only account and
connection). Rows are capped with fetchmany so a query can never flood the prompt.
"""
from __future__ import annotations

import sqlite3
import time

import pandas as pd
import sqlglot
from sqlglot import exp

from . import config, connectors, credentials, dialects


class LakeError(Exception):
    pass


# Statements and clauses a read-only query may never contain, found in the parsed query (not by keyword search, so
# a column named "set" or "copy" is fine and a keyword inside a string or comment never counts).
_WRITES = (exp.DML, exp.DDL, exp.Into, exp.Command, exp.Pragma, exp.Set, exp.Copy, exp.Grant, exp.Use,
           exp.Transaction, exp.Commit, exp.Rollback, exp.Attach, exp.Detach, exp.LoadData, exp.Execute)
_FILTERS = (exp.EQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.In, exp.Between)


def parse(sql: str) -> tuple[exp.Expression, str]:
    """The one statement in `sql` and the dialect it was read in: that of the source it reads, so the kit checks what
    that server will run. A query that names no known dataset is read in the first dialect that can. Raises
    LakeError when no enabled source's dialect can read it: such a query is never sent."""
    found, errors = None, []
    for connector in connectors.enabled().values():
        name = dialects.named(connector)
        bad = dialects.problem(connector)
        try:
            statements = [e for e in sqlglot.parse(sql, read=(None if bad else dialects.reads(name)) or None) if e is not None]
        except sqlglot.errors.SqlglotError as e:
            errors.append(f"{name or 'standard SQL'}: {str(e).splitlines()[0]}")
            continue
        if len(statements) != 1:
            raise LakeError("Send exactly one SQL statement.")
        if {t.lower() for t in _tables(statements[0])} & {d.lower() for d in connector.datasets}:
            if bad:
                raise LakeError(f"{bad} The query was not sent.")
            return statements[0], name
        found = found or (statements[0], "" if bad else name)
    if found:
        return found
    raise LakeError("The query could not be read as SQL, so it is not sent. Write one plain SELECT statement in the "
                    f"source's dialect ({'; '.join(dict.fromkeys(errors)) or 'no source is enabled'}).")


def _tables(query: exp.Expression) -> list[str]:
    """The tables a query reads (not its own CTEs), as written: schema.table when qualified."""
    ctes = {c.alias_or_name.lower() for c in query.find_all(exp.CTE)}
    names = (".".join(p for p in (t.catalog, t.db, t.name) if p) for t in query.find_all(exp.Table))
    return [n for n in names if n and n.lower() not in ctes]


def check_select(sql: str, datasets: list[str]) -> str:
    """Return the cleaned statement, or raise LakeError if it is not one read-only query on allowed datasets."""
    query, _ = parse(sql)
    if not isinstance(query, exp.Query):
        raise LakeError("Only SELECT queries (optionally starting with WITH) are allowed.")
    bad = next(query.find_all(*_WRITES), None)
    if bad is not None:
        raise LakeError(f"Not allowed in a read-only query: {bad.key.upper()}.")
    if any(not isinstance(t.this, exp.Identifier) for t in query.find_all(exp.Table)):
        raise LakeError("Only documented datasets may be read: no function or file in FROM.")
    allowed = {v.lower() for v in datasets}
    for name in _tables(query):
        if name.lower() not in allowed:
            raise LakeError(f"Unknown or not allowed dataset: {name}. Allowed: {', '.join(datasets)}.")
    return sql.strip().rstrip(";").strip()


def limit_sql(sql: str, n: int, dialect: str = "") -> str:
    """Ask the server for at most n rows, so a dataset with billions of rows is never scanned in full for a preview.
    Read and written in the connector's dialect. A connection kind may still supply its own `limit_sql`."""
    return dialects.limited(sqlglot.parse_one(sql, read=dialects.reads(dialect) or None), n, dialect)


def _narrowed(cond: exp.Expression, select: exp.Select) -> set[str]:
    """The columns a condition really narrows: compared with a value, or with another table's column in a join. A
    column compared with itself, one under NOT or `<>`, or one named in only some branches of an OR narrows nothing."""
    if isinstance(cond, exp.Paren):
        return _narrowed(cond.this, select)
    if isinstance(cond, exp.And):
        return _narrowed(cond.left, select) | _narrowed(cond.right, select)
    if isinstance(cond, exp.Or):
        return _narrowed(cond.left, select) & _narrowed(cond.right, select)
    if not isinstance(cond, _FILTERS):
        return set()
    mine = [c for c in cond.find_all(exp.Column) if c.find_ancestor(exp.Select) is select]
    keys = [(c.table.lower(), c.name.lower()) for c in mine]
    return {name for table, name in keys if keys.count((table, name)) == 1
            and (len(keys) == 1 or len({t for t, _ in keys}) > 1)}


def check_required_filters(sql: str, required: dict[str, list[list[str]]]) -> None:
    """Large datasets marked in their dataset file must be filtered on their key column (e.g. a date), so a query
    cannot scan them in full: a comparison with a value, IN or BETWEEN on the column in a WHERE or JOIN ... ON, or (where the
    dataset allows it) the column in GROUP BY. Checked per SELECT, so a subquery or WITH part that reads the dataset
    needs its own filters (one without the partition filter would scan every partition). The read-only account and the server's own limits remain the real
    protection."""
    query, _ = parse(sql)
    ctes = {c.alias_or_name.lower() for c in query.find_all(exp.CTE)}
    nested = sum(1 for _ in query.find_all(exp.Select)) > 1
    for select in query.find_all(exp.Select):       # each SELECT on its own: a subquery or WITH part reads the
        mine = lambda node: node.find_ancestor(exp.Select) is select          # data too, so it needs its own filters
        used = {".".join(p for p in (t.catalog, t.db, t.name) if p).lower() for t in select.find_all(exp.Table)
                if mine(t)} - ctes
        conditions = [c for c in [getattr(select.args.get("where"), "this", None)]
                      + [j.args.get("on") for j in select.args.get("joins") or []] if c is not None]
        filtered = set().union(*(_narrowed(cond, select) for cond in conditions)) if conditions else set()
        group = select.args.get("group")
        grouped = {col.name.lower() for col in (group.find_all(exp.Column) if group else []) if mine(col)}
        for dataset, groups in required.items():
            if dataset.lower() not in used:
                continue
            for options in groups:                   # each group: any one of these columns must be filtered
                cols = [c for c in options if c != "GROUP BY"]
                if any(c.lower() in filtered for c in cols):
                    continue
                if "GROUP BY" in options and any(c.lower() in grouped for c in cols):
                    continue                         # split by it: the values are never added together
                how = " (or GROUP BY it)" if "GROUP BY" in options else ""
                where = " in every SELECT that reads it, including subqueries and WITH parts" if nested else ""
                raise LakeError(f"{dataset} needs a filter on {' or '.join(cols)}{how}{where} "
                                f"(e.g. WHERE {cols[0]} = ... or IN (...)), and aggregate in SQL.")


_META: dict[tuple, tuple[float, object]] = {}      # (source, kind, dataset) -> (time, value): one round trip per TTL


def _cached(key: tuple, make):
    hit = _META.get(key)
    if hit and time.monotonic() - hit[0] < config.LAKE_META_TTL_S:
        return hit[1]
    value = make()
    _META[key] = (time.monotonic(), value)
    return value


class Lake:
    """One connector as this conversation's user sees it: its documented datasets, queries, columns, partitions."""

    def __init__(self, connector: "connectors.Connector", login=None):
        self.connector, self.login, self.module = connector, login, connector.module()
        self.name = f"{connector.name} ({connector.kind})"
        source = getattr(self.module, "source", lambda c: c.name)(connector)
        self.source = f"{source}#{login.user if login else ''}"     # each user's own catalogue view
        self._limit = getattr(self.module, "limit_sql", lambda sql, n: limit_sql(sql, n, dialects.named(connector)))

    def _login(self):
        if self.connector.needs_login and self.login is None:
            raise LakeError(f"Not signed in to {self.connector.name}: enter your user ID and password under "
                            "'Data sign-in' (or run the CLI with --sign-in).")
        return self.login

    def connect(self):
        return self.module.connect(self.connector, self._login())

    def list_datasets(self) -> list[str]:
        """The documented datasets the server has: a dataset file is the allowlist."""
        found = _cached((self.source, "datasets"), lambda: self.module.list_datasets(self.connector, self._login()))
        return [d for d in self.connector.datasets if d in found]

    def query(self, sql: str, max_rows: int | None = None) -> tuple[pd.DataFrame, bool]:
        """Run one checked query, limited on the server to max_rows + 1. Returns (rows, truncated)."""
        sql = check_select(sql, self.list_datasets())
        check_required_filters(sql, required_filters())
        limit = max_rows or config.MAX_SQL_ROWS
        conn = self.connect()
        try:
            cur = conn.cursor()
            cur.execute(self._limit(sql, limit + 1))
            cols = [d[0] for d in cur.description]
            rows = cur.fetchmany(limit + 1)
        except LakeError:
            raise
        except Exception as e:
            raise LakeError(f"Query failed: {credentials.scrub(str(e))}") from None
        finally:
            conn.close()
        return pd.DataFrame([tuple(r) for r in rows[:limit]], columns=cols), len(rows) > limit

    def export(self, sql: str, path, max_rows: int | None = None, chunk: int = 10_000,
               cut: bool = False) -> tuple[list[str], int]:
        """Stream one checked query into a CSV file, chunk by chunk, so a large table never sits in memory (or in
        the prompt). Limited on the server to max_rows + 1; over the limit the partial file is removed and the
        query refused, or, with `cut`, only the first max_rows are kept. Returns (columns, rows written)."""
        import csv
        sql = check_select(sql, self.list_datasets())
        check_required_filters(sql, required_filters())
        limit = max_rows or config.EXPORT_MAX_ROWS
        conn = self.connect()
        written = 0
        try:
            cur = conn.cursor()
            cur.execute(self._limit(sql, limit + 1))
            cols = [d[0] for d in cur.description]
            with open(path, "w", newline="", encoding="utf-8") as f:
                out = csv.writer(f)
                out.writerow(cols)
                while rows := cur.fetchmany(chunk):
                    if written + len(rows) > limit and cut:
                        rows = rows[:limit - written]
                    elif written + len(rows) > limit:
                        raise LakeError(f"The export has more than {limit:,} rows (EXPORT_MAX_ROWS). Filter it "
                                        "further (dates, entity, slice) or split it into several exports.")
                    out.writerows(rows)
                    written += len(rows)
        except Exception as e:
            path.unlink(missing_ok=True)                       # never leave a partial file that looks complete
            if isinstance(e, LakeError):
                raise
            raise LakeError(f"Query failed: {credentials.scrub(str(e))}") from None
        finally:
            conn.close()
        return cols, written

    def describe(self, dataset: str) -> list[str]:
        """Columns of a dataset: catalogue metadata only (a zero-row query; cached), never data rows."""
        if dataset not in self.list_datasets():
            raise LakeError(f"Unknown dataset: {dataset}. Use one of: {', '.join(self.list_datasets())}.")
        return _cached((self.source, "columns", dataset), lambda: self._columns(dataset))

    def partitions(self, dataset: str) -> list[str]:
        """The partitions (e.g. fiscal years) of a partitioned dataset, from catalogue metadata. Empty when the
        dataset is not partitioned or the connection kind cannot list them cheaply."""
        ds = self.connector.datasets.get(dataset)
        fn = getattr(self.module, "partitions", None)
        if not ds or not ds.partition_column or fn is None or ds.partition_column not in self.describe(dataset):
            return []
        return _cached((self.source, "partitions", dataset),
                       lambda: sorted(fn(self.connector, dataset, ds.partition_column, self._login())))

    def _columns(self, dataset: str) -> list[str]:
        conn = self.connect()
        try:
            cur = conn.cursor()
            cur.execute(self._limit(f"SELECT * FROM {dataset}", 0))
            cur.fetchmany(1)
            return [d[0] for d in cur.description]
        except Exception as e:
            raise LakeError(f"Query failed: {credentials.scrub(str(e))}") from None
        finally:
            conn.close()


# ---------------------------------------------------------------- datasets and their rules

def required_filters() -> dict[str, list[list[str]]]:
    """Datasets whose file sets `required_filters`: every comma-separated group must be filtered on any one of its
    columns (e.g. a date range by as_of_date or fiscal_year); a group marked "(or GROUP BY)" may instead be split
    by in GROUP BY (e.g. one row per scenario: never added together)."""
    return {name: ds.required for name, ds in connectors.datasets().items() if ds.required}


def default_filters() -> dict[str, str]:
    """Datasets whose file sets `default_filters` (a WHERE condition): the recommended values."""
    return {name: ds.defaults for name, ds in connectors.datasets().items() if ds.defaults}


def dataset_rules() -> str:
    """Each dataset's required filters and default values, for the agent's standing guidance: the agent knows them
    before writing any SQL, instead of learning them from a refused query."""
    required, defaults = required_filters(), default_filters()
    lines = []
    for name in sorted(set(required) | set(defaults)):
        groups = [" or ".join(c for c in g if c != "GROUP BY") + (" (or GROUP BY it)" if "GROUP BY" in g else "")
                  for g in required.get(name, [])]
        line = f"Dataset {name}: every query must filter on " + "; ".join(groups) + "." if groups else f"Dataset {name}:"
        if name in defaults:
            line += f" Start from WHERE {defaults[name]} and change a value only when the user asks."
        lines.append(line)
    return " ".join(lines)


def static_problem(sql: str, run_id: str | None = None) -> str | None:
    """Why a query would be refused (one SELECT on documented datasets of one connector, required filters), checked
    without the server: a request with a problem goes back to the agent before the user is asked."""
    try:
        sql = check_select(sql, list(connectors.datasets()))
        connector_for(sql)
        check_required_filters(sql, required_filters())
    except LakeError as e:
        return str(e)
    return None


# ---------------------------------------------------------------- connectors and sign-in

def needs_login() -> list[str]:
    """The enabled connectors that need each user's own sign-in."""
    return [name for name, c in connectors.enabled().items() if c.needs_login]


def connector_for(sql: str) -> str:
    """The one connector that holds the datasets a query reads. Datasets of two connectors cannot be joined in
    one query: query each, then combine the saved extracts with run_python."""
    owners = connectors.datasets()
    used = {owners[n].connector for n in _tables(parse(sql)[0]) if n in owners}
    if len(used) > 1:
        raise LakeError(f"This query reads datasets of several connectors ({', '.join(sorted(used))}). Query each "
                        "one separately, then combine the saved extracts with run_python.")
    if not used:
        raise LakeError(f"The query reads no known dataset. Use one of: {', '.join(owners)}.")
    return used.pop()


def get_lake(run_id: str | None = None, connector: str | None = None) -> Lake:
    """A connector (by name; default: the first enabled) as this conversation's user sees it."""
    enabled = connectors.enabled()
    if not enabled:
        raise LakeError("No data connector is enabled (extensions/connectors/, CONNECTORS).")
    conn = enabled.get(connector) if connector else next(iter(enabled.values()))
    if conn is None:
        raise LakeError(f"Unknown connector: {connector}. Enabled: {', '.join(enabled)}.")
    login = credentials.login_for(run_id, conn.name) if conn.needs_login else None
    return Lake(conn, login)


def lake_for(sql: str, run_id: str | None = None) -> Lake:
    """The connector a query runs on (the statement is checked first, so a write is refused as such)."""
    check_select(sql, list(connectors.datasets()))
    return get_lake(run_id, connector_for(sql))


def dataset_notes() -> dict[str, str]:
    """Each dataset's one-line description (list_datasets)."""
    return {name: ds.description for name, ds in connectors.datasets().items()}
