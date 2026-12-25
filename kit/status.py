"""`kit status`: is the workspace ready, which data sources can be used now, and what the analyst can do next.

The agent runs it at the start of every conversation (content/rules/02-setup.md). It reads settings and files
only: no query, no data rows, no password. The checks are deliberately cheap and certain; a connection to a real
lake is proven by the first query, whose error the run report shows.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

from agent import config, connectors, dialects
from agent.skills import list_skills

from . import broker
from .runner import markdown_table

READY, ANALYST, ADMIN = "ready", "needs the analyst", "needs the kit's administrator"


def source_state(conn, broker_is: str) -> tuple[str, str]:
    """(state, what to say) for one connector, from its settings and local files only."""
    if dialects.problem(conn):
        return ADMIN, dialects.problem(conn).split(": ", 1)[1]
    if conn.kind == "odbc" and importlib.util.find_spec("pyodbc") is None:
        return ADMIN, "the pyodbc package is not installed in the kit's Python"
    if conn.kind == "sqlite":
        data = conn.path("data", "data")
        missing = [d for d in conn.datasets if not (data / f"{d}.csv").is_file()]
        if missing:
            return ADMIN, f"no local data for {', '.join(missing)} (run scripts/setup_local.py in the kit)"
    if conn.needs_login and broker_is == "old":
        return ANALYST, ("the broker was started before the kit was updated, so it cannot take the approval for a "
                         "run: it must be restarted")
    if conn.needs_login and broker_is == "off":
        return ANALYST, "needs your sign-in: the broker is not running"
    if conn.needs_login:
        return READY, "signed in through the broker"
    if conn.kind == "sqlite":
        return READY, "local data, no sign-in needed"
    return READY, "no sign-in needed; the connection itself is tested by the first query"


def recent_analyses(runs: Path, n: int = 3) -> list[tuple[str, str]]:
    """The latest analyses (folder name, last status), newest first."""
    folders = sorted((p for p in runs.glob("*") if (p / "analysis.py").is_file()), reverse=True)[:n] \
        if runs.is_dir() else []
    out = []
    for folder in folders:
        record = folder / "record.json"
        status = (json.loads(record.read_text(encoding="utf-8")).get("status", "?") if record.is_file()
                  else "not run yet")
        out.append((folder.name, status))
    return out


def report(runs: Path, state: Path, command: str) -> str:
    """The status text the agent reads and relays: facts first, then the setup verdict and the options."""
    conns = connectors.enabled()
    broker_is = broker.state_of(state)
    states = {name: source_state(c, broker_is) for name, c in conns.items()}
    skills = list_skills()
    inputs = sorted(p.name for p in config.inputs_dir().glob("*") if p.is_file()) if config.inputs_dir().is_dir() else []
    recent = recent_analyses(runs)

    lines = ["KIT STATUS", f"Python {sys.version.split()[0]} at {sys.executable}; analyses in {runs}"]
    if _venv_in_kit():
        lines.append(f"Tip (no action needed): the kit's Python environment ({sys.prefix}) is inside the kit's "
                     "folder. It works there; if that folder is on a shared drive and commands feel slow, an "
                     "environment on this computer's local drive is faster (docs/deploy_kit.md step 3).")
    lines += ["", "Data sources:", "", markdown_table(
        [[name, c.kind, states[name][0].upper(), states[name][1], ", ".join(sorted(c.datasets)) or "none"]
         for name, c in conns.items()], ["Source", "Kind", "State", "Note", "Datasets"]) if conns else "(none)"]
    lines += [f"! {e}" for e in connectors.ERRORS]
    if broker.LAST_PROBLEM and any(c.needs_login for c in conns.values()):
        lines.append(f"! A broker was started but does not answer ({broker.LAST_PROBLEM[0]}). If its window is closed, "
                     "start it again; if it is open, a firewall or security tool may block local connections "
                     "(127.0.0.1) for Python: show the analyst this line.")
    lines += ["", markdown_table([["Skills", ", ".join(s.name for s in skills) or "(none)"],
                                  [f"Input files ({config.inputs_dir()})", ", ".join(inputs) or "(none)"],
                                  ["Recent analyses", "; ".join(f"{f} ({s})" for f, s in recent) or "(none)"]],
                                 ["What", "Found"])]

    usable = [n for n, (s, _) in states.items() if s == READY]
    admin = [f"{n}: {note}" for n, (s, note) in states.items() if s == ADMIN] + list(connectors.ERRORS)
    if not conns:
        admin.append("no data source is set up (extensions/connectors/, docs/deploy_kit.md step 4)")
    needs_sign_in = [n for n, (s, _) in states.items() if s == ANALYST]
    verdict = READY if usable or inputs else (ANALYST if needs_sign_in else ADMIN)
    lines += ["", f"SETUP: {verdict.upper()}" + (f" (usable now: {', '.join(usable)})" if usable else "")]
    lines += ["", "NEXT STEPS TO OFFER THE ANALYST (numbered, as written):"]
    lines += [f"{i}. {text}" for i, text in enumerate(options(usable, needs_sign_in, admin, skills, recent, inputs,
                                                               command), 1)]
    if needs_sign_in:
        lines += ["", "IF THE ANALYST PICKS SIGN-IN, SEND THEM THIS AS WRITTEN (between the lines), then wait:",
                  "-" * 40, *sign_in_steps(needs_sign_in, runs.parent, command, broker_is == "old"), "-" * 40]
    return "\n".join(lines)


def sign_in_steps(sources: list[str], workspace: Path, command: str, restart: bool = False) -> list[str]:
    """The sign-in, as steps the analyst follows outside the chat: the agent never runs the broker or sees the
    password, so the steps say where to type, what to type, what they should see and what to tell the agent.
    The command names the workspace's kit.py by its full path: a terminal opens in the user's home or the Python
    folder, and `cd` in the Windows Command Prompt does not change drive, so `kit.py` alone may not be found or may
    be another folder's. Quoted, it works in PowerShell, the Command Prompt and macOS shells alike."""
    full = command.replace("kit.py", f'"{workspace / "kit.py"}"') if "kit.py" in command else command
    return ["**[Workflow 1/5 · Setup] · Needs you, outside this chat**", "",
            "Do this in **your own terminal**: a new terminal window, or a VS Code terminal you open yourself "
            "(Terminal > New Terminal), not the one I use.",
            *(["First stop the broker that is open: press Ctrl+C in its window. It was started before the kit was "
               "updated and cannot take the approval for a run."] if restart else []),
            f"1. Run this (it works from any folder: it names this workspace's kit.py in full): `{full} broker`",
            f"2. Enter your user ID and password for {', '.join(sources)} when it asks (the password does not show "
            f"as you type). You should see `Broker ready for {workspace} (sources: ...)`.",
            "3. Leave that window open while you work, come back here and tell me \"signed in\".",
            f"If it says the sign-in failed three times, check your user ID and password. If they are right, run "
            f"`{full} signin-test` in the same window and send its last lines to the kit's administrator.",
            "Never paste your password into this chat."]


def _venv_in_kit() -> bool:
    """Whether the kit runs from a virtual environment inside the kit's own folder: fine, but slow to start when
    that folder is on a shared drive, so status mentions a local environment as a faster option."""
    kit = Path(__file__).resolve().parent.parent
    prefix = Path(sys.prefix).resolve()
    return sys.prefix != sys.base_prefix and (prefix == kit or kit in prefix.parents)


def options(usable, needs_sign_in, admin, skills, recent, inputs, command) -> list[str]:
    """The menu, most useful first. Only actions the kit supports; setup fixes come before analysis choices."""
    out = []
    if needs_sign_in:
        out.append(f"Sign in to {', '.join(needs_sign_in)}: done by you in your own terminal (I will give you the "
                   "steps; I must not run it or see your password).")
    if admin:
        out.append("Ask the kit's administrator to fix: " + "; ".join(admin) + ".")
    if usable or inputs:
        out.append("Ask a question in your own words (I will pick the skill and dataset and confirm the details).")
        if skills:
            out.append("Use a skill (a ready-made analysis): " + ", ".join(s.name for s in skills) + ".")
        if recent:
            out.append(f"Continue the latest analysis ({recent[0][0]}, {recent[0][1]}): a follow-up, other dates or "
                       "another breakdown.")
        if usable:
            out.append("See what a dataset holds (its columns, required filters and meanings) before asking.")
    out.append(f"Add an input file: put it in {config.inputs_dir()} and tell me its name.")
    return out
