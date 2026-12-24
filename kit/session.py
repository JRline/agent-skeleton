"""One analysis session: the kit's own record of where the current analysis stands, in three parts that follow the
three layers (skill, meaning in the data, run).

Why the kit keeps it, not the agent: a coding agent's conversation carries everything said before, so a second
analysis in the same conversation inherits the first one's names, dates and filters, and the way a conversation
starts depends on the analyst's first words. `kit start` opens a session from fixed steps; every later command
updates it and ends its output with the same short card (where the analysis stands and the options for the next
step). The newest output then holds the whole state, so the agent never needs to search back through the
conversation, and the step order comes from this file rather than from the model's memory.

Kept in `.kit/session.json` (hidden from the agent by the host settings); plain JSON.
"""
from __future__ import annotations

import json
import secrets
import time
from pathlib import Path

from . import private_folder, settle

FILE = "session.json"
STAGES = {1: "Setup", 2: "Agree the request", 3: "Script", 4: "Answer", 5: "Next steps"}


def load(state: Path) -> dict | None:
    path = state / FILE
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (OSError, ValueError):
        return None


def _save(state: Path, session: dict) -> dict:
    private_folder(state)
    (state / FILE).write_text(json.dumps(session, indent=1), encoding="utf-8")
    return session


def open_(state: Path, request: str, skill: str | None, ready: bool) -> tuple[dict, dict | None]:
    """A new session for this request; returns (new, the one it replaces). The previous request's open names are
    dropped from the pending list, so they cannot reach this analysis's script or block its check."""
    previous = load(state)
    settle.drop_pending(state, f"dropped: session {previous['id']} ended" if previous else "dropped: new session")
    session = {"id": secrets.token_hex(2), "request": request, "started": time.time(),
               "stage": 2 if ready else 1,
               "skill": {"name": skill},
               "run": {"script": None, "state": "no script yet"}}
    return _save(state, session), previous


def update(folder: Path, stage: int | None = None, **run) -> dict | None:
    """Move the session on (a stage, the run's script or state). No session: nothing to update. `folder` is the
    kit's state folder (named so that `state=` stays free for the run's state)."""
    session = load(folder)
    if session is None:
        return None
    if stage is not None:
        session["stage"] = stage
    session["run"].update({k: v for k, v in run.items() if v is not None})
    return _save(folder, session)


def set_(folder: Path, **fields) -> dict | None:
    """Change the session's own fields (its skill, whether it read the profile). No session: nothing to change."""
    session = load(folder)
    return None if session is None else _save(folder, {**session, **fields})


def meaning_line(state: Path) -> str:
    """The request's words and what each became, from the names the kit recorded (kit/settle.py)."""
    done, still = [], []
    for e in settle.pending(state):
        if e["verdict"] == "USE" and e["candidates"]:
            done.append(f"{e['term']} → {e['candidates'][0]}")
        else:
            still.append(e["term"])
    parts = done + ([f"open: {', '.join(still)}"] if still else [])
    if not parts and ((load(state) or {}).get("run") or {}).get("script"):
        return "as in the script's Names lines"              # a script that passed its check took the words up
    return "; ".join(parts) or "no names to settle"


def card(state: Path, options: list[str]) -> str:
    """The short card every command ends with while a session is open: the three parts and the next options."""
    session = load(state)
    if session is None:
        return ""
    stage = session["stage"]
    skill = session["skill"].get("name") or "none (a free question)"
    run = session["run"]
    script = f"{run['script']}: " if run.get("script") else ""
    lines = ["", "-" * 60,
             f"SESSION {session['id']} · [Workflow {stage}/5 · {STAGES[stage]}]",
             f"Request: {session['request']}",
             f"Skill: {skill}",
             f"Meaning: {meaning_line(state)}",
             f"Run: {script}{run['state']}"]
    if options:
        lines += ["NEXT (offer these to the analyst as numbered options, as written):",
                  *[f"{i}. {o}" for i, o in enumerate(options, 1)]]
    return "\n".join(lines)


NEW_ANALYSIS = ("This is a new analysis: please start a new conversation (a new task) and ask it there. This "
                "one already holds another analysis, and its names and dates would carry over.")
