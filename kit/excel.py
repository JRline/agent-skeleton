"""The answer as an Excel workbook (`answer.xlsx` beside `answer.html`), written by every run that answers.

Why: analysts take results into Excel. The CSVs are the record, but a CSV loses its types on opening (dates and codes
change) and holds one table; the workbook holds every answer table, one sheet each, numbers as numbers, and an About
sheet that says what the numbers are (the answer, the request, the script and run), so a copy sent on stays
traceable. Built from the run's saved CSVs, never from the data source: writing it reads nothing new.
"""
from __future__ import annotations

import re
from pathlib import Path

FILE = "answer.xlsx"
MAX_ROWS = 1_048_575          # Excel's rows less the header: a longer table stays CSV only, and the About sheet says so


def sheet_name(title: str, taken: set[str]) -> str:
    """Excel's rules: at most 31 characters, none of []:*?/\\, unique in the workbook."""
    base = re.sub(r"[\[\]:*?/\\]", " ", title).strip()[:31] or "Table"
    name, n = base, 2
    while name.lower() in taken:
        suffix = f" ({n})"
        name, n = base[: 31 - len(suffix)] + suffix, n + 1
    taken.add(name.lower())
    return name


def write(run_dir: Path, record: dict, title: str, request: str, script: str) -> tuple[Path | None, list[str]]:
    """answer.xlsx for an answered run: (its path, or None when it has no tables; notes on tables left out)."""
    import pandas as pd
    from openpyxl import Workbook
    from openpyxl.styles import Font
    answer = record.get("answer") or {}
    tables = answer.get("tables") or {}
    path = run_dir / FILE
    if not tables:
        path.unlink(missing_ok=True)
        return None, []
    book = Workbook(write_only=True)
    about = book.create_sheet("About")
    bold = Font(bold=True)
    rows = [("Answer", answer.get("text", "")), ("Request", request or "(not recorded)"),
            ("Script", f"{script}, run {record.get('run')}"), ("Run at", record.get("started", "")),
            ("Source", "Each table is the CSV of the same name in results/, as the script made it.")]
    for label, value in rows:
        about.append(_bold_row(about, [label], bold) + [value])
    about.append([])
    about.append(_bold_row(about, ["Sheet", "Table", "Rows"], bold))
    notes, taken = [], {"about"}
    sheets = []
    for name, rel in tables.items():
        df = pd.read_csv(run_dir / rel)
        if len(df) > MAX_ROWS:
            notes.append(f"{name}: {len(df):,} rows, more than a sheet holds; it is in {rel} only.")
            about.append(["(CSV only)", name, len(df)])
            continue
        sheet = sheet_name(name, taken)
        sheets.append((sheet, name, df))
        about.append([sheet, name, len(df)])
    for sheet, name, df in sheets:
        ws = book.create_sheet(sheet)
        ws.freeze_panes = "A2"
        for i, col in enumerate(df.columns, 1):               # widths from the header and the first rows
            sample = [str(col)] + [str(v) for v in df[col].head(200)]
            ws.column_dimensions[_letter(i)].width = min(60, max(8, max(len(s) for s in sample) + 2))
        ws.append(_bold_row(ws, [str(c) for c in df.columns], bold))
        for row in df.itertuples(index=False):
            ws.append([None if (isinstance(v, float) and v != v) else (v.item() if hasattr(v, "item") else v)
                       for v in row])
    book.save(path)
    return path, notes


def _bold_row(ws, values, font):
    from openpyxl.cell import WriteOnlyCell
    cells = []
    for v in values:
        c = WriteOnlyCell(ws, value=v)
        c.font = font
        cells.append(c)
    return cells


def _letter(n: int) -> str:
    out = ""
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out
