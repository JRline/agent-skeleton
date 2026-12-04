"""One function per kit verb, taking and returning plain values (docs/agent_kit.md §2).

The CLI is a thin wrapper over these; a later MCP server would be another. Nothing here knows which coding agent
is calling.
"""
from __future__ import annotations

import json
import re
import sys
import textwrap
from datetime import datetime
from pathlib import Path

from agent import config, connectors
from agent.skills import get_skill, list_skills

from . import broker, runner, status as _status


RUNS_DIR: Path | None = None    # set by a workspace's kit.py (kit init), so analyses live in that workspace
COMMAND = "python -m kit"        # how the agent calls the kit; a workspace's kit.py sets "python kit.py"


def runs_dir() -> Path:
    """Where analyses live: one folder per analysis, holding its script, history, results and record."""
    return RUNS_DIR or config.SANDBOX_DIR / "runs"


def state_dir() -> Path:
    """The kit's own files beside runs/ (the broker's address): hidden from the agent by the host settings."""
    return runs_dir().parent / ".kit"


runner.STATE_DIR = state_dir


def start_broker() -> None:
    """Sign in and serve queries in this terminal until Ctrl+C (kit/broker.py)."""
    try:
        broker.serve(state_dir(), runs_dir())
    except KeyboardInterrupt:                  # Ctrl+C at the sign-in prompts: stop quietly, nothing was started
        print("\nBroker not started.", flush=True)


def new(title: str, skill: str | None = None, request: str = "") -> dict:
    """Start an analysis: a script with one empty cell per step of the skill (or one cell when there is none)."""
    found = get_skill(skill) if skill else None
    if skill and found is None:
        raise ValueError(f"Unknown skill: {skill}.")
    slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")[:40] or "analysis"
    folder = runs_dir() / f"{datetime.now():%Y%m%d-%H%M%S}-{slug}"
    folder.mkdir(parents=True)
    script = folder / "analysis.py"
    script.write_text(scaffold(title, found, request))
    return {"script": str(script), "folder": str(folder)}


def standalone_note() -> str:
    """Commented lines in every script's Setup cell: how a person re-runs the script by hand, with no agent and no
    broker. Uncommented, the line makes the kit importable; `run_sql` then asks for the user ID and password with
    getpass at the first query that needs a sign-in (kit/script.py) and keeps them in memory for that run only."""
    kit_dir = Path(__file__).resolve().parent.parent
    return ("# To re-run this script yourself, without the agent or the broker: uncomment the next line, then run\n"
            f'#     "{sys.executable}" <path to this file>\n'
            "# It asks for your user ID and password (getpass) at the first query that needs them and stores nothing.\n"
            "# Comment the line out again before the agent checks or runs the script.\n"
            f'# {runner.STANDALONE}r"{kit_dir}")\n')


def scaffold(title: str, skill=None, request: str = "") -> str:
    head = [title] + ([f"Request: {request}"] if request else []) + ([f"Skill: {skill.name}"] if skill else [])
    parts = ['"""' + "\n".join(head) + '\n"""',
             "# %% Setup (written by kit new; do not edit)\n" + standalone_note() +
             "from kit.script import run_sql, read_input, answer"]
    steps = skill.steps if skill else ["Load the data the request needs."]
    for i, step in enumerate(steps, 1):
        short = re.split(r"(?<=[.:;])\s", step, maxsplit=1)[0][:70].rstrip(".:;")
        body = textwrap.fill(step, 112, initial_indent="# ", subsequent_indent="# ")
        parts.append(f"# %% Step {i}: {short}\n{body}")
    parts.append('# %% Answer\n# answer("""... {variable} ...""", tables={"Title": table})')
    return "\n\n".join(parts) + "\n"


RULE = "-" * 40               # brackets the text the agent sends the analyst as written
MARK_APPROVE = "**[Workflow 3/5 · Script: approve the queries]**"
CHECKLIST = ["- The dates or period in the filters are the ones you asked about (and the fiscal year holds them).",
             "- The slice (entity, division, ...) and the measure are the ones you mean.",
             "- The dataset's required business filters are there (see `kit describe <dataset>`).",
             "- The steps compute what you asked, in that order."]
CHECKED = "checked.json"     # beside the script: the fingerprint of the version that last passed `kit check`


def check(script: str) -> dict:
    """Check a script without running it or touching any data: the code check and every query's SQL check, then
    the plan the analyst approves (each query with its source, each input file). The order is the LangGraph
    agent's: a problem goes back to the agent first, and the analyst only approves a script that passed."""
    path = Path(script).resolve()
    text = path.read_text()
    problems = runner.check_script(text)
    rel = _display(path)
    if problems:
        (path.parent / CHECKED).unlink(missing_ok=True)
        lines = [f"CHECK FAILED: {rel}. Nothing ran.", *[f"  ! {p}" for p in problems],
                 "Fix these cells and check again. Do not ask the analyst to run a script that failed its check."]
        return {"ok": False, "problems": problems, "report": "\n".join(lines)}
    steps = runner.plan(text)
    code = runner.sha(text)[:6]
    (path.parent / CHECKED).write_text(json.dumps({"sha": runner.sha(text), "code": code}))
    lines = [f"CHECK PASSED: {rel}. Nothing has run yet.",
             "Send the analyst the message between the lines below, exactly as written, and wait for their reply.",
             RULE, f"{MARK_APPROVE} Nothing has read any data yet.", "", "### Steps"]
    titles = [c["title"] for c in runner.split_cells(text)[1:] if c["title"].lower() != "answer"]
    lines += [f"{i}. {t.split(':', 1)[-1].strip() if t.lower().startswith('step') else t}"
              for i, t in enumerate(titles, 1)] or ["(none)"]
    built_later = []
    for n, s in enumerate((s for s in steps if s["op"] == "run_sql"), 1):
        lines += ["", f"### Query {n} on {s.get('source') or 'its source'} (step {s['cell'] - 1})",
                  "```sql", s["text"], "```"]
        rows = runner.filters(s["text"]) if s["literal"] else []
        if rows:
            lines += ["Filters it applies:", "", runner.markdown_table([list(r) for r in rows], ["Column", "Condition"])]
        if not s["literal"]:
            built_later.append(n)
    inputs = [s["text"] for s in steps if s["op"] == "read_input"]
    if inputs:
        lines += ["", "### Input files", *[f"- {name}" for name in inputs]]
    if not steps:
        lines += ["", "It reads no data (pandas code only)."]
    lines += ["", "### Before you approve, check", *CHECKLIST]
    if inputs:
        lines.append("- The input files are the ones you mean.")
    if built_later:
        lines.append(f"- Query {', '.join(map(str, built_later))} is completed when the script runs (values filled "
                     "in from earlier steps); the kit checks the final SQL again then.")
    lines += ["", f"Reply `run {code}` to run it, or tell me what to change.", RULE,
              f"Only when the analyst replies `run {code}`: {COMMAND} run {rel} --plan {code}",
              "When the command's approval prompt appears, the analyst checks that its --plan code is the one they sent."]
    return {"ok": True, "plan": steps, "code": code, "report": "\n".join(lines)}


def run(script: str, plan: str | None = None) -> dict:
    """Run a script that passed `kit check` as it is now (checked again inside); the record and the report.
    `plan` is the code the check gave and the analyst sent back: it ties the run to the plan they saw, so a run
    cannot start from a check whose plan was never shown."""
    path = Path(script).resolve()
    stamp = path.parent / CHECKED
    checked = json.loads(stamp.read_text()) if stamp.is_file() else {}
    if checked.get("sha") != runner.sha(path.read_text()):
        raise ValueError(f"{_display(path)} has not passed `{COMMAND} check` in its current form. Run the check, "
                         "send the analyst the message it prints, then wait for their reply.")
    if (plan or "").strip().lower() != checked.get("code"):
        raise ValueError(f"`{COMMAND} run` needs `--plan <code>`, the code in the analyst's reply to the plan "
                         f"message from `{COMMAND} check`. Send them that message and wait for `run <code>`.")
    record = runner.run(path)
    return {"status": record["status"], "record": record, "report": runner.report(record)}


def _display(path: Path) -> str:
    """The script's path from the workspace (what the agent types), else as given."""
    try:
        return str(path.relative_to(runs_dir().parent.resolve()))
    except ValueError:
        return str(path)


def describe(dataset: str | None = None) -> str:
    """The datasets the scripts may query (no argument), or one dataset's columns, required filters and meanings.
    Documentation only: never data rows."""
    found = connectors.datasets()
    if dataset is None:
        lines = [f"- {name} (source: {ds.connector})" for name, ds in sorted(found.items())]
        return "Datasets:\n" + ("\n".join(lines) or "(none)") + "\nDetails: kit describe <dataset>"
    if dataset not in found:
        raise ValueError(f"Unknown dataset: {dataset}. Known: {', '.join(sorted(found)) or 'none'}.")
    return connectors.dataset_doc(dataset)


def status() -> str:
    """Setup and data-source readiness, and the next steps the analyst can pick (kit/status.py)."""
    return _status.report(runs_dir(), state_dir(), COMMAND)


def skills() -> str:
    """The skills a script can start from, one line each."""
    return "\n".join(f"- {s.name}: {s.description}" for s in list_skills()) or "(no skills)"
