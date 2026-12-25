"""`sql_list`: a list of values as one SQL condition, so a script sends one query for the list and never one per value.

Used by the isolated process (kit/_child.py), by a script run on its own (kit/script.py) and, as text, by the copy
anyone can run (kit/standalone.py): standard library only, nothing imported.
"""


def sql_list(values) -> str:
    """Values for one `column IN ({sql_list(values)})`: quoted for SQL, each once, numbers as they are. The whole list goes in
    one query; an empty or a very long one stops the run and says what to do."""
    seen = []
    for value in values:
        value = value.item() if hasattr(value, "item") else value
        if value is None or value != value or value in seen:           # NaN is not equal to itself
            continue
        seen.append(value)
    if not seen:
        raise ValueError("sql_list: the list is empty, so there is nothing to filter on. The query before it found no rows.")
    if len(seen) > 1_000:
        raise ValueError(f"sql_list: {len(seen):,} values are more than some databases take in one IN (at most 1,000). Put "
                         "the condition that finds them in the main query, as IN (SELECT ...) with its own required filters, or "
                         "GROUP BY that column and pick the rows in pandas.")
    if any("\\" in str(v) for v in seen):
        raise ValueError("sql_list: a value holds a backslash, which some databases read as an escape.")
    return ", ".join(repr(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else
                     "'" + str(v).replace("'", "''") + "'" for v in seen)
