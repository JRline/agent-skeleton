"""What the column list of a dataset file (agent/connectors/columns.py) means for a query.

- **Fixed**: the list is the authority. A name is checked against it with no query, and any other value is refused.
- **Scan**: the values are in the data. The agent writes the query that lists them, in the source's own SQL, like any other
  query (`kit query "SELECT ..." --why`). It needs a value for every required filter and for the columns the list adds,
  and the names it brings back count only for those filter values (`scope`).
- **No mark**: a query to look around may not list the values.

A file without a column list keeps the older checks (kit/settle.py).
"""
from __future__ import annotations

from sqlglot import exp

from agent import connectors, datalake, dialects
from agent.connectors import FIXED, SCAN


def compared(node) -> tuple[str | None, list[str]]:
    """One `column = value` or `column IN (...)` filter: the column and its values. A scalar subquery (`= (SELECT
    MAX(...))`) counts as one value; literals inside a subquery belong to the subquery, not to this filter."""
    if isinstance(node, exp.In):
        if not isinstance(node.this, exp.Column) or node.args.get("query"):
            return None, []                         # IN (SELECT ...): any number of values
        col, items = node.this, node.expressions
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


def chosen(select) -> dict[str, set[str]]:
    """The values one SELECT's own WHERE picks for each column (never a subquery's)."""
    out: dict[str, set[str]] = {}
    where = select.args.get("where") if select is not None else None
    for node in where.find_all(exp.EQ, exp.In) if where else []:
        if node.find_ancestor(exp.Select) is select:
            col, values = compared(node)
            if col and values:
                out.setdefault(col, set()).update(values)
    return out


def needed(ds, column) -> list[list[str]]:
    """The filters a query that lists this Scan column must have. A required filter that a normal query may split by
    (`or GROUP BY`) needs a value here too, unless it is the very column being listed."""
    groups = [g if column.name.lower() in {c.lower() for c in g} else [c for c in g if c != "GROUP BY"] for g in ds.required]
    return groups + [[c] for c in column.filters]


def _tables(select, known) -> list:
    return [known[t.name] for t in select.find_all(exp.Table)
            if t.find_ancestor(exp.Select) is select and t.name in known]


def listed(select) -> list[str]:
    """The columns whose values a SELECT brings back as they are, outside COUNT, SUM and the like."""
    if any(isinstance(e, exp.Star) or isinstance(e, exp.Column) and isinstance(e.this, exp.Star) for e in select.expressions):
        return ["*"]
    return list(dict.fromkeys(c.name for e in select.expressions for c in e.find_all(exp.Column)
                              if c.find_ancestor(exp.Select) is select and not c.find_ancestor(exp.AggFunc)))


def problem(sql: str) -> str | None:
    """Why a query to look around may not list what it lists: a column with no mark, or a Scan column without its
    filters."""
    try:
        tree, _ = datalake.parse(sql)
    except datalake.LakeError:
        return None                                 # reported by the SQL check
    known = connectors.datasets()
    for select in tree.find_all(exp.Select):
        for ds in _tables(select, known):
            if not ds.columns:
                continue
            names = listed(select)
            asked = [ds.column(n) for n in (ds.columns if names == ["*"] else names)]
            for column in sorted((c for c in asked if c), key=lambda c: bool(c.kind)):      # one with no mark first
                if column.kind == FIXED or column.name.lower() == ds.date_column.lower():
                    continue
                if column.kind != SCAN:
                    return (f"`{column.name}` has neither Fixed nor Scan in the column list of {ds.name}, so its values are not "
                            "listed. Leave it out, or use it inside COUNT or SUM.")
                try:
                    datalake.check_required_filters(sql, {ds.name: needed(ds, column)})
                except datalake.LakeError as e:
                    return f"{e} The values of `{column.name}` are read only within these filters."
    return None


def scope(sql: str, dataset: str) -> dict[str, list[str]]:
    """The filter values a query's names were read under: the dataset's required columns and those a Scan column adds.
    Dates are left out: a name read on one date is a name of the data on another."""
    ds = connectors.datasets().get(dataset)
    try:
        tree, _ = datalake.parse(sql)
    except datalake.LakeError:
        return {}
    if ds is None or not ds.columns or not isinstance(tree, exp.Select):
        return {}
    cols = {c.lower() for g in ds.required for c in g} | {f.lower() for c in ds.columns.values() for f in c.filters}
    dates = {ds.date_column.lower()} | {c.name.lower() for c in ds.columns.values() if c.is_date}
    return {c: sorted(v) for c, v in chosen(tree).items() if c in cols - dates}


def outside(where: dict[str, set[str]], scopes: list[dict[str, list[str]]]) -> str:
    """"" when one of the scopes covers a query's own filter values, else what the names were read for."""
    for s in scopes:
        if all(v.startswith(("{", "<")) or v in s[c] for c in s for v in where.get(c, ())):
            return ""
    return "; or ".join(", ".join(f"{c} = {' or '.join(v)}" for c, v in s.items()) for s in scopes)


class Look(ValueError):
    """The kit cannot look a column up itself, which is no reason to stop: the message says how the agent does it."""


def how(ds, column) -> str:
    """What the agent does to see a Scan column's values: it writes the query itself."""
    filters = [" or ".join(c for c in g if c != "GROUP BY") for g in needed(ds, column)
               if column.name.lower() not in {c.lower() for c in g}]
    within = f", with a filter on {', '.join(filters)}" if filters else ""
    usual = f" (usual values: {ds.defaults})" if ds.defaults else ""
    dialect = dialects.named(connectors.enabled()[ds.connector]) or "standard"
    return (f"the values of `{column.name}` are read from the data. Write one query yourself, in {dialect} SQL: the "
            f"distinct values of {column.name} from {ds.name}{within}{usual}. Check it with `kit.py query \"SELECT ...\" "
            "--why \"<reason>\"`: it is sent after the analyst's yes.")
