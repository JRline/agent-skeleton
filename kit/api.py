"""One function per kit verb, taking and returning plain values (docs/agent_kit.md §2).

The CLI is a thin wrapper over these; a later MCP server would be another. Nothing here knows which coding agent
is calling.
"""
from __future__ import annotations

import re
import textwrap
from datetime import datetime
from pathlib import Path

from agent import config, connectors
from agent.skills import get_skill, list_skills

from . import broker, runner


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
    broker.serve(state_dir(), runs_dir())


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


def scaffold(title: str, skill=None, request: str = "") -> str:
    head = [title] + ([f"Request: {request}"] if request else []) + ([f"Skill: {skill.name}"] if skill else [])
    parts = ['"""' + "\n".join(head) + '\n"""',
             "# %% Setup (written by kit new; do not edit)\nfrom kit.script import run_sql, read_input, answer"]
    steps = skill.steps if skill else ["Load the data the request needs."]
    for i, step in enumerate(steps, 1):
        short = re.split(r"(?<=[.:;])\s", step, maxsplit=1)[0][:70].rstrip(".:;")
        body = textwrap.fill(step, 112, initial_indent="# ", subsequent_indent="# ")
        parts.append(f"# %% Step {i}: {short}\n{body}")
    parts.append('# %% Answer\n# answer("""... {variable} ...""", tables={"Title": table})')
    return "\n\n".join(parts) + "\n"


def run(script: str) -> dict:
    """Check and run a script; the record and the report the agent reads."""
    record = runner.run(Path(script))
    return {"status": record["status"], "record": record, "report": runner.report(record)}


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


def skills() -> str:
    """The skills a script can start from, one line each."""
    return "\n".join(f"- {s.name}: {s.description}" for s in list_skills()) or "(no skills)"
