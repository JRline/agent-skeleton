"""The kit's commands for an agent: start, query, run, and new for a script. Each takes plain values and returns
{"ok": bool, "text": what the agent reads}; a call that cannot go on raises ValueError with the reason.

Nothing here knows how the agent calls it. The command line (kit/cli.py) parses arguments and prints `text`. A later
tool server for hosts that allow one (MCP) would register these same functions, so the checks and the analyst's yes stay
one piece of code. The texts name `api.COMMAND` for the next step: such a server sets its own wording there.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import api

AFTER_ANSWER = ["<a drill-down into the biggest item the answer names>", "Other dates or another slice",
                "A chart of this answer", "Done"]


def start(request: str, names: list[str] | None = None, lookups: list[str] | None = None, skill: str | None = None,
          profile: bool = True) -> dict:
    """A new analysis: the filters, dates and names this question needs. Reads names and dates only, after a yes."""
    return {"ok": True, "text": api.start(request, names, lookups, skill, profile)}


def query(what: str, answer: str | None = None, names: list[str] | None = None, why: str = "") -> dict:
    """Check a query, or a script (a path), and give the message for the analyst's yes. Sends nothing. `answer`: the
    title of the answer this query gives; without it, a query only looks around."""
    sql = _sql(what)
    if answer and not sql:
        raise ValueError("--answer goes with a query, not a script: a script has its own answer(...) cell.")
    out = api.ask(sql, answer, names) if answer else api.propose(sql, why) if sql else api.check(what)
    return {"ok": out["ok"], "text": out["report"] + api.card([])}


def run(plan: str | None, script: str | None = None, fresh: bool = False) -> dict:
    """Send what the analyst said yes to: `plan` is the code of the message they answered. The only one that reads data."""
    if not script and not plan:
        raise ValueError("give `--plan <code>`: the code printed with the message the analyst said yes to.")
    out = api.run(script, plan, fresh) if script else api.approved(plan, fresh)
    said = out["report"]
    if "\nSESSION " not in said:                 # `start` repeated after a yes ends with its own card
        said += api.card(AFTER_ANSWER if out["status"] == "answered" else [])
    return {"ok": out["status"] in ("ran", "answered", "read"), "text": said}


def new(title: str, request: str = "") -> dict:
    """A script for what one query cannot answer, with the rules for filling it."""
    path = Path(api.new(title, request, need_session=True)["script"])
    script = _short(path)
    return {"ok": True, "text": f"Created {script}\nFill in its cells, then: {api.COMMAND} query {script}\n\n{SCRIPT_RULES}\n\n"
            f"Its text (no need to open it before editing):\n\n{path.read_text(encoding='utf-8')}" + api.card([])}


def _sql(text: str) -> str | None:
    """The SQL when given a query (or a .sql file), None when given a script."""
    if text.lower().endswith(".sql") and Path(text).is_file():
        return Path(text).read_text(encoding="utf-8-sig")
    return None if text.lower().endswith(".py") or not re.match(r"\s*(\(|--|/\*|select\b|with\b)", text, re.I) else text


def _short(path: Path) -> str:
    """The path relative to the current folder when it is inside it: shorter for the agent to repeat."""
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return str(path)


# The script's rules arrive with the command that makes one, not in the rule every conversation loads.
SCRIPT_RULES = '''RULES FOR THE SCRIPT:
- Fill it in ONE edit. Keep the docstring and `# %% Setup`; one `# %% Step N: <title>` cell per step, each with code; the
  last cell, `# %% Answer`, holds only answer(...). Replace each `?` in the Names lines with the analyst's choice.
- Data: only run_sql("SELECT ...", source="<source>") and read_input("<file>"). Write the SQL inside the call. In an f-string
  a {value} is a number, a date or a name. One query reads one source: combine sources in pandas.
- A list of values (names an earlier step found, several dates) goes into ONE query: `<column> IN ({sql_list(values)})`, with
  <column> in the SELECT and the GROUP BY. Never one query per value: run_sql in a loop or a function is refused.
- Every SELECT, subqueries too, has the dataset's required filters, exact names (never LIKE), dates as literals (never
  MIN/MAX of the date column), and a GROUP BY at the level the question needs. Over 50,000 rows only when the analyst asked:
  the docstring line `Large extract: up to N rows (<their reason>)`.
- pandas and numpy only, imported in the first Step that uses them. No files, no network.
- answer("text with {variable:,.0f} fields", tables={"Title": dataframe}): a plain string, never an f-string. Every figure in the text
  is a field, computed in a Step cell.
- When a result decides the next step, write only the steps so far and run them: later runs reuse their saved results.
EXAMPLE (each <...> stands for a name from the data specification or the analyst's request, never to be copied as it is):
# %% Step 1: Change by <group>
import pandas as pd
rows = run_sql("""SELECT <group column>, <date column>, SUM(<amount column>) AS total FROM <dataset>
WHERE <every required filter> AND <date column> IN ('<first date>', '<last date>')
GROUP BY <group column>, <date column>""", source="<source>")
table = rows.pivot(index="<group column>", columns="<date column>", values="total").fillna(0).reset_index()
table["change"] = table["<last date>"] - table["<first date>"]
table = table.sort_values("change", key=abs, ascending=False)
top, total = table.iloc[0], table["change"].sum()

# %% Step 2: The items behind the largest changes
biggest = table.head(5)["<group column>"]
items = run_sql(f"""SELECT <group column>, <item column>, SUM(<amount column>) AS total FROM <dataset>
WHERE <every required filter> AND <date column> = '<last date>' AND <group column> IN ({sql_list(biggest)})
GROUP BY <group column>, <item column>""", source="<source>")

# %% Answer
answer("""<Measure> changed by {total:,.0f} (<unit>), most in {top.<group column>} ({top.change:,.0f}).""",
       tables={"Change by <group>": table, "Items": items})'''
