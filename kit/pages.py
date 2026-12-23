"""plan.html and answer.html: what the analyst reads, as pages for a browser.

Every page is the one predefined template, `kit/templates/page.html` (a warm, quiet look; self-contained: no
external fonts, scripts or styles, so it opens offline and can be mailed). This module only fills its `{{title}}`,
`{{mark}}` and `{{body}}` with the template's components: cards, data tables, chips and expansion panels
(<details>). Each major step is a card; its queries (SQL, filters, rows) and code fold open with a click. Every
data table has a Copy button (tab-separated raw numbers for Excel, plus HTML for Word). Charts are SVG from
kit/charts.py, asked for in page.json beside the script: presentation stays out of the analysis script.
"""
from __future__ import annotations

import itertools
import re
from datetime import datetime
from html import escape
from pathlib import Path

from . import charts, runner, settle

PLAN, ANSWER = "plan.html", "answer.html"
TEMPLATE = Path(__file__).resolve().parent / "templates" / "page.html"
SLOT = re.compile(r"\{\{(title|mark|body)\}\}")
TABLE_ROWS = 200          # rows of each answer table on the page; the full table is the CSV it names
COPY_ICON = ('<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M16 1H4a2 2 0 0 0-2 2v14h2V3h12V1zm3 4H8a2 2 0 '
             '0 0-2 2v14a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2zm0 16H8V7h11v14z"/></svg>')


# ---------------------------------------------------------------- the two pages

def plan_page(text: str, steps: list[dict], code: str | None, script: str, checklist: list[str], mark: str,
              reused: dict[str, int] | None = None, notice: str = "") -> str:
    """What a run would do, step by step, for the analyst to approve with `run <code>`. `notice`: what the analyst
    must see first (a large extract), above everything else. `code` None: the broker's window shows it, never this
    page, which the agent could read."""
    ids = itertools.count(1)
    title, request = header(text)
    cells = _step_cells(text)
    queries = [s for s in steps if s["op"] == "run_sql"]
    number = {id(s): n for n, s in enumerate(queries, 1)}
    body = [_card("Large extract", f'<p class="bad">{escape(notice)}</p>')] if notice else []
    body += [_card("Nothing has read any data yet", facts([("Request", request or "(not recorded)"),
                                                          ("Script", script),
                                                          ("Checked", f"{datetime.now():%Y-%m-%d %H:%M}")]))]
    words = settle.parse(text)
    if words:
        body.append(_card("Your words, as the data names them",
                          '<p class="muted">The agent settled each of these before writing the queries. Check that '
                          "each one is what you meant: the filters below use these names.</p>" +
                          data_table([[w, became] for w, became in words.values()],
                                     ["You wrote", "In the data"], next(ids))))
    for i, cell in enumerate(cells, 1):
        mine = [s for s in steps if s["cell"] == cell["number"]]
        if not runner._written("\n" + cell["code"]):
            body.append(_step(i, cell["short"], '<span class="chip">Not written yet</span>',
                              '<p class="muted">Written after the steps before it have run and their result is '
                              "seen: you approve it then, with its own plan.</p>"))
            continue
        reused = reused or {}
        reads = ", ".join(f"query {number[id(s)]} on {s.get('source') or 'its source'}"
                          + (f" (run {reused[s['text']]}'s saved result: nothing sent)" if s["text"] in reused else "")
                          if s["op"] == "run_sql" else f"input file {s['text']}" for s in mine) or "no data (pandas only)"
        panels = [_plan_query(number[id(s)], s, ids) for s in mine if s["op"] == "run_sql"]
        panels.append(_fold("Code of this step", f"<pre>{escape(cell['code'])}</pre>"))
        body.append(_step(i, cell["short"], f'<span class="chip">Reads: {escape(reads)}</span>', "".join(panels)))
    if not cells:
        body.append(_card("Steps", "<p>(no steps)</p>"))
    body.append(_card("Before you approve, check", '<ul class="checks">' + "".join(
        "<li>" + re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escape(c.lstrip("- "))) + "</li>" for c in checklist) + "</ul>"))
    reply = (f'<p>Reply in the chat: <span class="code">run {escape(code)}</span></p>' if code else
             "<p>Your broker window shows these queries and a one-time code. Check that they are the same as here (the "
             'window decides: only what it shows can run), then reply in the chat: <span class="code">run</span> and '
             "that code.</p>")
    body.append(_card("Your reply", reply +
                      '<p class="muted">Or tell the agent what to change. This page is rewritten at every check; a '
                      "changed script gets a new plan code.</p>"))
    return page(f"Plan: {title}", mark.strip("*"), body)


def answer_page(record: dict, run_dir: Path, text: str, script: str) -> tuple[str, int, list[str]]:
    """The answer, its charts (page.json) and tables, each step as it ran with its queries folded, and where each
    number comes from. Returns the page, how many charts it draws, and what in page.json could not be drawn."""
    ids = itertools.count(1)
    title, request = header(text)
    answer = record["answer"]
    done = [q for q in record["queries"] if q["ok"]]
    read = (f"{len(done)} quer{'y' if len(done) == 1 else 'ies'} on "
            f"{', '.join(sorted({q.get('source') or '?' for q in done}))} ({sum(q['rows'] for q in done):,} rows)"
            if done else "no queries")
    body = [_card("Answer", f'<div class="answer">{escape(answer["text"])}</div>'),
            _card("About this run", facts([("Request", request or "(not recorded)"),
                                           ("Script", f"{script}, run {record['run']}"),
                                           ("Run at", record["started"].replace("T", " ")), ("Read", read)])
                           + ('<p class="muted">Excel: <a href="answer.xlsx">answer.xlsx</a> (every table, one '
                              'sheet each, and an About sheet)</p>' if (run_dir / "answer.xlsx").is_file() else ""))]
    drawn, problems = chart_cards(answer, run_dir, ids)
    body += drawn
    for name, path in answer["tables"].items():
        body.append(csv_card(name, run_dir / path, path, ids))
    ran = {c["cell"]: c for c in record["cells"]}
    for i, cell in enumerate(_step_cells(text), 1):
        this = ran.get(cell["number"])
        state = ('<span class="chip status-ok">ok</span>' if this and this["ok"] else
                 '<span class="chip status-bad">failed</span>' if this else '<span class="chip">not run</span>')
        inner = f'<p class="bad">{escape(this["error"])}</p>' if this and not this["ok"] else ""
        for q in (q for q in record["queries"] if q["cell"] == cell["number"]):
            summary = (f"Query {q['q']} on {q.get('source')}: {q['rows']:,} rows" if q["ok"]
                       else f"Query {q['q']}: refused")
            result = (f'<p class="muted">Result: {escape(q["path"])}</p>' if q["ok"]
                      else f'<p class="bad">{escape(q.get("error", ""))}</p>')
            inner += _fold(summary, f"<pre>{escape(runner.pretty(q['sql']))}</pre>{result}")
        inner += _fold("Code of this step", f"<pre>{escape(cell['code'])}</pre>")
        body.append(_step(i, cell["short"], state, inner))
    if answer["bindings"]:
        body.append(_card("Where each number comes from",
                          '<p class="muted">Each number in the answer is a variable of the script, filled in by the '
                          "kit, not typed by the agent.</p>" +
                          data_table([[b["field"], b["value"]] for b in answer["bindings"]],
                                     ["Script variable", "Value"], next(ids))))
    body.append('<p class="muted">To re-run this analysis without the agent or the kit, or to share it: '
                "analysis_standalone.py beside the script. This page is rewritten at every run.</p>")
    return page(f"Answer: {title}", "[Workflow 4/5 · Answer]", body), len(drawn), problems


def _plan_query(n: int, s: dict, ids) -> str:
    sql = s["text"] if s["literal"] else s.get("template")
    filters = runner.filters(runner.parsable(sql)) if sql else []
    summary = f"Query {n} on {s.get('source') or 'its source'}" + (f": {len(filters)} filters" if filters else "")
    inner = ""
    if not s["literal"]:
        inner += ('<p class="muted">Completed when the script runs: each <code>{...}</code> is a value taken from '
                  "an earlier step's result. The kit checks the full SQL again before sending it.</p>")
    if filters:
        inner += data_table([list(r) for r in filters], ["Column", "Condition"], next(ids))
    shown = runner.pretty(sql) if sql and runner.parsable(sql) == sql else (sql or s["text"])   # a bare {x}: as written
    return _fold(summary, inner + f"<pre>{escape(shown)}</pre>")


# ---------------------------------------------------------------- components

def page(title: str, mark: str, body: list[str]) -> str:
    """The template with its three slots filled (the only place a page's HTML document is made)."""
    values = {"title": escape(title), "mark": escape(mark), "body": "\n".join(body)}
    return SLOT.sub(lambda m: values[m.group(1)], TEMPLATE.read_text(encoding="utf-8"))   # one pass: no slot is
                                                                                           # filled inside another


def _card(title: str, inner: str, tools: str = "") -> str:
    head = (f'<div class="card-head"><h2>{escape(title)}</h2>{tools}</div>' if tools
            else f"<h2>{escape(title)}</h2>")
    return f'<section class="card">{head}{inner}</section>'


def _step(i: int, short: str, chip: str, inner: str) -> str:
    return (f'<section class="card step"><div class="card-head"><h3 class="step-title">Step {i}: {escape(short)}'
            f"</h3>{chip}</div>{inner}</section>")


def _fold(summary: str, inner: str) -> str:
    return f'<details><summary>{escape(summary)}</summary><div class="panel">{inner}</div></details>'


def facts(pairs: list[tuple[str, str]]) -> str:
    return '<dl class="facts">' + "".join(f"<dt>{escape(k)}</dt><dd>{escape(str(v))}</dd>" for k, v in pairs) + "</dl>"


def copy_button(table_id: str) -> str:
    return f'<button class="button" type="button" data-copy="{table_id}">{COPY_ICON}Copy</button>'


def data_table(rows: list[list], header: list[str], n: int, copy: bool = True) -> str:
    """A Material data table: sticky header, numbers right-aligned with separators. Each number keeps its raw value
    in data-v, which the Copy button sends to Excel (so 1,234.5 pastes as the number 1234.5, not text)."""
    table_id = f"t{n}"
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    numeric = [any(number(r[i]) for r in rows) and all(number(r[i]) or r[i] is None for r in rows)
               for i in range(len(header))]
    head = "<tr>" + "".join(f'<th class="n">{escape(str(h))}</th>' if numeric[i] else f"<th>{escape(str(h))}</th>"
                            for i, h in enumerate(header)) + "</tr>"
    body = "".join("<tr>" + "".join(_td(v, numeric[i]) for i, v in enumerate(r)) + "</tr>" for r in rows)
    tools = f'<div class="card-head"><span class="muted">{len(rows):,} rows</span>{copy_button(table_id)}</div>' \
        if copy else ""
    return f'{tools}<div class="table-wrap"><table class="data" id="{table_id}">{head}{body}</table></div>'


def _td(v, numeric: bool) -> str:
    if v is None:
        return '<td class="n"></td>' if numeric else "<td></td>"
    if numeric:
        return f'<td class="n" data-v="{v!r}">{_number_text(v)}</td>'
    return f"<td>{escape(str(v))}</td>"


def _number_text(v) -> str:
    if isinstance(v, int) or (isinstance(v, float) and v.is_integer() and abs(v) < 1e15):
        return f"{int(v):,}"
    return f"{v:,.4g}" if abs(v) < 1 else f"{v:,.2f}"


def _read(full: Path):
    import pandas as pd
    df = pd.read_csv(full)
    plain = lambda v: None if pd.isna(v) else (v.item() if hasattr(v, "item") else v)
    return df, [[plain(v) for v in r] for r in df.itertuples(index=False)]


def csv_card(name: str, full: Path, path: str, ids, limit: int = TABLE_ROWS) -> str:
    """An answer table from its CSV: the first `limit` rows, copyable, and where the full table is."""
    try:
        df, rows = _read(full)
    except (OSError, ValueError) as e:
        return _card(name, f'<p class="bad">(table not readable: {escape(str(e))})</p>')
    link = f'<a href="{escape(path)}">{escape(path)}</a>'    # beside the page: opens the full CSV (Excel, editor)
    note = (f'<p class="muted">First {limit:,} of {len(df):,} rows shown (Copy copies these); the full table is '
            f'{link}.</p>' if len(df) > limit else f'<p class="muted">File: {link}</p>')
    return _card(name, data_table(rows[:limit], [str(c) for c in df.columns], next(ids)) + note)


def chart_cards(answer: dict, run_dir: Path, ids) -> tuple[list[str], list[str]]:
    """The charts page.json asks for, each drawn from its answer table, with that table's data folded under it;
    and a problem line for each chart that cannot be drawn (the page is still written without it)."""
    specs, problems = charts.read_spec(run_dir)
    tables = {}
    for name, path in answer["tables"].items():
        try:
            tables[name] = _read(run_dir / path)[0]
        except (OSError, ValueError):
            pass
    cards = []
    for i, spec in enumerate(specs, 1):
        try:
            title, kind, labels, series, stacked = charts.prepare(spec, tables)
            picture = charts.svg(kind, labels, series, title, stacked)
        except (charts.ChartError, ValueError) as e:
            problems.append(f"{charts.SPEC} chart {i}: {e}")
            continue
        what = {"pie": "slice", "line": "the chart"}.get(kind, "bar")
        hint = (f"Move the mouse over {what if kind == 'line' else 'a ' + what} for its value"
                + (" (every series at that date)" if kind == "line" and len(series) > 1 else "") + ". "
                + (f"Click a key to highlight its {'slice' if kind == 'pie' else 'series'}; click it again to show "
                   "all. " if len(series) > 1 or kind == "pie" else ""))
        cards.append(_card(title, picture + f'<p class="muted">{hint}Data: the table '
                                            f'“{escape(str(spec["table"]))}” below.</p>'))
    return cards, problems


def _step_cells(text: str) -> list[dict]:
    """The Step cells (cell number as the record counts them, short title, code), Setup and Answer left out."""
    out = []
    for number, c in enumerate(runner.split_cells(text), 1):
        if number == 1 or c["title"].lower() == "answer":
            continue
        short = c["title"].split(":", 1)[-1].strip() if c["title"].lower().startswith("step") else c["title"]
        out.append({"number": number, "short": short, "code": c["code"].split("\n", 1)[-1].strip()})
    return out


def header(text: str) -> tuple[str, str]:
    """The analysis title and the analyst's request, from the docstring `kit new` wrote."""
    import ast
    try:
        doc = ast.get_docstring(ast.parse(text)) or ""
    except SyntaxError:
        doc = ""
    lines = doc.splitlines()
    request = next((line.split(":", 1)[1].strip() for line in lines if line.startswith("Request:")), "")
    return (lines[0].strip() if lines else "Analysis"), request
