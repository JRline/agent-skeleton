"""Fills an answer template from the script's variables, and records where each number came from.

The answer of an analysis is a template: "The total rose most in {top.store}, by {top.change:,.0f}". The model never
types a number into it, so every number traces to the variable (and the cell) that computed it.

Loaded by path in the isolated process (kit/_child.py), so it imports only the standard library.
"""
from __future__ import annotations

import _string                      # what string.Formatter itself uses to split a field
import re
import string

# A name, column or key: letters, digits, spaces, '-' and '/' allowed, but never a leading '_' (private or dunder).
_SAFE_PART = re.compile(r"[^\W_][\w \-/]*")


class AnswerError(ValueError):
    pass


def field_allowed(field: str) -> bool:
    """Whether a template field such as `top.change` or `totals[2025]` may be looked up.

    str.format can follow attributes and items of any object, so a field like `x.__class__` would reach
    Python internals from inside the sandbox. The answer may only read plain names and their data.
    """
    parts = [p.strip("'\"") for p in re.split(r"[.\[\]]", field) if p]
    return bool(parts) and parts[0].isidentifier() and all(_SAFE_PART.fullmatch(p) for p in parts)


def _lookup(field: str, namespace: dict):
    """The value a field names. For `row.product` on a pandas row or table, the data's own label comes before the
    method of the same name (Series.product, .count, .size, .rank ...): `{top.product}` must never print a method."""
    first, rest = _string.formatter_field_name_split(field)
    value = namespace[first]
    for is_attribute, key in rest:
        labels = getattr(value, {1: "index", 2: "columns"}.get(getattr(value, "ndim", 0), ""), None)
        if is_attribute and labels is not None and hasattr(value, "loc") and key in labels:
            value = value[key]
        else:
            value = getattr(value, key) if is_attribute else value[key]
    if callable(value):
        raise AnswerError(f"{{{field}}} is a function, not a value of the data. Name a variable, a column or a row's item.")
    return value


def _one(field: str, value):
    """The single value a field must name. A column or table of one element counts as that element; anything larger
    would print as a block of pandas text (index, dtype) in the analyst's answer, so it is refused."""
    if getattr(value, "ndim", 0) >= 1:                 # pandas Series/DataFrame or numpy array: no import needed
        if getattr(value, "size", 0) != 1:
            raise AnswerError(f"{{{field}}} is a column or table of {getattr(value, 'size', '?')} values, not one "
                              "value. Name one value, e.g. {table.iloc[0].column} or {totals['EMEA']}, or put the "
                              "table in tables=.")
        value = value.squeeze() if hasattr(value, "squeeze") else value
        value = value.item() if hasattr(value, "item") and getattr(value, "ndim", 0) >= 1 else value
    if isinstance(value, (list, tuple, dict, set)):
        raise AnswerError(f"{{{field}}} is a {type(value).__name__}, not one value. Name one of its items, or put "
                          "the data in a table in tables=.")
    return value


def _readable(value):
    """A number with no format spec, as an analyst reads it: 245,463 (not 245463.0), 1,043.57, 12."""
    import numbers
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return value
    v = float(value)
    if v != v:                                            # NaN: say so rather than print "nan"
        return "no value"
    return f"{v:,.0f}" if v.is_integer() else f"{v:,.2f}"


def fill(template: str, namespace: dict) -> tuple[str, list[dict]]:
    """The answer text, and one binding per field: {field, spec, value} (value as text, for the record)."""
    bindings, parts = [], []
    for literal, field, spec, conversion in string.Formatter().parse(template):
        parts.append(literal)
        if field is None:
            continue
        if not field or not field_allowed(field):
            raise AnswerError(f"Not allowed in an answer: {{{field}}}. Use a script variable, e.g. {{total}}, "
                              "{top.change} or {totals['EMEA']}.")
        if conversion:
            raise AnswerError(f"{{{field}!{conversion}}}: conversions are not allowed; use a format spec instead.")
        try:
            value = _lookup(field, namespace)
            text = format(_readable(_one(field, value)) if not spec else _one(field, value), spec)
        except (KeyError, AttributeError, IndexError) as e:
            raise AnswerError(f"{{{field}}} is not a variable of the script ({type(e).__name__}: {e}).") from None
        except (TypeError, ValueError) as e:
            raise AnswerError(f"{{{field}:{spec}}} cannot be formatted: {e}") from None
        bindings.append({"field": field, "spec": spec, "value": text})
        parts.append(text)
    return "".join(parts), bindings
