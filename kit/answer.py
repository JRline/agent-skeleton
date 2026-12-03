"""Fills an answer template from the script's variables, and records where each number came from.

The answer of an analysis is a template: "RWA rose most in {top.division}, by {top.change:,.0f}". The model never
types a number into it, so every number traces to the variable (and the cell) that computed it.

Loaded by path in the isolated process (kit/_child.py), so it imports only the standard library.
"""
from __future__ import annotations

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
            value, _ = string.Formatter().get_field(field, (), namespace)
            text = format(value, spec)
        except (KeyError, AttributeError, IndexError) as e:
            raise AnswerError(f"{{{field}}} is not a variable of the script ({type(e).__name__}: {e}).") from None
        except (TypeError, ValueError) as e:
            raise AnswerError(f"{{{field}:{spec}}} cannot be formatted: {e}") from None
        bindings.append({"field": field, "spec": spec, "value": text})
        parts.append(text)
    return "".join(parts), bindings
