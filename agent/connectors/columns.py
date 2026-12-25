"""The column list at the end of a dataset file (docs/dataset_entry.md): what each column holds and where its values come from.

    ### Columns
    - `status` (text): how final the row is. Fixed: `FINAL` (checked), `DRAFT` (may still change)
    - `owner_name` (text): who holds the item. Scan, also filter on `category`
    - `value` (number): the amount, in thousands

`Fixed:` lists every value the column can hold, so a name is checked with no query. `Scan`: the values are read from the
data, by a query that has every required filter (and the columns after "also filter on"). No mark: the values are never
listed. The kit takes these from the file instead of guessing them from its prose or from how a column is called.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime

FIXED, SCAN = "fixed", "scan"

_HEADING = re.compile(r"^#{1,6}\s*columns\b.*$", re.I)
_ENTRY = re.compile(r"^\s*[-*]\s+(?:`([^`]+)`|(\w+))\s*(?:[(（]([^)）]*)[)）])?\s*[:：-]?\s*(.*)$")
_FIXED = re.compile(r"\bFixed(?:\s+values?)?\s*[:：]")
_SCAN = re.compile(r"\bScan\b(?=\s*(?:[.,;、。(]|also\b|$))")
_VALUE = re.compile(r"`([^`]*)`\s*(?:[(（]([^)）]*)[)）])?")
_DATE_PARTS = (("YYYY", "%Y"), ("YY", "%y"), ("MM", "%m"), ("DD", "%d"))


@dataclass
class Column:
    name: str
    type: str = ""                                          # as written: text, number, date, date YYYYMMDD
    meaning: str = ""
    kind: str = ""                                          # FIXED, SCAN or "" (never listed)
    values: dict[str, str] = field(default_factory=dict)    # a fixed column's values -> what each means
    filters: list[str] = field(default_factory=list)        # a scan's own filters, beside the required ones

    @property
    def is_date(self) -> bool:
        return self.type.lower().startswith(("date", "time"))

    def line(self, most: int = 12) -> str:
        """The column in one short line, for `kit start`."""
        text = f"- `{self.name}`" + (f" ({self.type})" if self.type else "")
        if self.kind == FIXED:
            shown = list(self.values)[:most]
            more = f" (+{len(self.values) - most} more)" if len(self.values) > most else ""
            return f"{text}: one of " + ", ".join(f"`{v}`" for v in shown) + more
        if self.kind == SCAN:
            return f"{text}: values read from the data" + (f", also filter on {', '.join(self.filters)}" if self.filters else "")
        return text


def read(body: str, first_line: int = 1) -> tuple[dict[str, Column], list[str]]:
    """(columns by name, what is wrong with the list, each with its line in the file). No list: ({}, [])."""
    columns: dict[str, Column] = {}
    problems: list[str] = []
    entries: list[list] = []                                # [line number, text], a wrapped line joined to its entry
    inside = False
    for n, line in enumerate(body.splitlines(), first_line):
        if line.lstrip().startswith("#"):
            inside = bool(_HEADING.match(line.strip()))
        elif inside and re.match(r"\s*[-*]\s", line):
            entries.append([n, line])
        elif inside and line.strip() and entries:
            entries[-1][1] += " " + line.strip()
        elif inside and line.strip():
            problems.append(f"line {n}: not a column. Write each as - `name` (type): what it holds. Fixed: `A`, `B`")
    for n, text in entries:
        column, problem = _entry(text)
        if column and column.name.lower() in {c.lower() for c in columns}:
            problem = f"`{column.name}` is listed twice"
        if problem:
            problems.append(f"line {n}: {problem}")
        if column and column.name not in columns:
            columns[column.name] = column
    return columns, problems


def _entry(text: str) -> tuple[Column | None, str]:
    m = _ENTRY.match(text)
    if not m:
        return None, "the column's name cannot be read. Write - `name` (type): what it holds"
    name, rest = (m.group(1) or m.group(2)).strip(), m.group(4)
    column = Column(name, (m.group(3) or "").strip(), rest.strip(" ."))
    fixed, scan = _FIXED.search(rest), _SCAN.search(rest)
    if fixed and scan:
        return column, f"`{name}` has both Fixed and Scan: keep one"
    if fixed:
        tail = rest[fixed.end():]
        column.meaning = rest[: fixed.start()].strip(" .")
        column.values = {v.strip().strip("'\""): (why or "").strip() for v, why in _VALUE.findall(tail) if v.strip()}
        left = _VALUE.sub("", tail)
        if not column.values:
            return column, f"`{name}` is Fixed but no value can be read: put each one in backticks, Fixed: `A`, `B`"
        column.kind = FIXED
        if re.search(r"\.\.\.|…|\betc\b|\be\.g\.", left, re.I):
            column.kind, column.values = "", {}
            return column, f"`{name}` is Fixed but its values are not all listed: list every one, or mark it Scan"
    elif scan:
        column.kind, column.meaning = SCAN, rest[: scan.start()].strip(" .")
        column.filters = [f.strip() for f in re.findall(r"`([^`]+)`", rest[scan.end():])]
        if not column.filters and re.search(r"\bfilter", rest[scan.end():], re.I):
            return column, f"`{name}`: put the columns to filter on in backticks, Scan, also filter on `other_column`"
    return column, ""


def cross_check(columns: dict[str, Column], ds) -> list[str]:
    """Where the list and the file's front matter disagree. A list that leaves out a filter column would make the kit refuse
    or miss names later, far from the cause."""
    if not columns:
        return []
    low, out = {c.lower(): c for c in columns}, []
    used = {"required_filters": [c for g in ds.required for c in g if c != "GROUP BY"],
            "dimensions": [c for h in ds.dimensions for c in h],
            "date_column": [ds.date_column], "partition_column": [ds.partition_column]}
    for key, names in used.items():
        missing = [c for c in dict.fromkeys(names) if c and c.lower() not in low]
        if missing:
            out.append(f"{key} names {', '.join(missing)}, which the Columns list does not have")
    for c in columns.values():
        missing = [f for f in c.filters if f.lower() not in low]
        if missing:
            out.append(f"`{c.name}` also filters on {', '.join(missing)}, which the Columns list does not have")
    for name, value in re.findall(r"\b(\w+)\s*=\s*'([^']*)'", ds.defaults):
        c = columns.get(low.get(name.lower(), ""))
        if c and c.kind == FIXED and value not in c.values:
            out.append(f"default_filters sets {name} = '{value}', which is not one of its Fixed values")
    return out


def day(text: str, column: Column | None = None) -> date:
    """A date as the source writes it: in the form the column's type names (`date YYYYMMDD`), else ISO. ValueError if not."""
    form = date_form(column)
    if not form:
        return date.fromisoformat(str(text).strip()[:10])
    for part, code in _DATE_PARTS:
        form = form.replace(part, code)
    return datetime.strptime(str(text).strip(), form).date()


def date_form(column: Column | None) -> str:
    """The form a date column's type names (YYYYMMDD, DD/MM/YYYY), "" for ISO or none."""
    m = re.search(r"[YMD][YMD/.\- ]*[YMD]", column.type) if column else None
    return "" if not m or m.group(0) == "YYYY-MM-DD" else m.group(0)
