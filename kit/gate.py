"""The analyst's yes, for every query the kit itself would send (docs/agent_kit.md §4).

One rule for all of them, whoever wrote the SQL: nothing is sent until the analyst has seen the query in the chat and
said yes. A command that needs a query (`profile`, `lookup`, `start --profile`, `check "SELECT ..."`) asks here with
`need`. Without a yes the query is only noted and `Waits` is raised; the command then ends with `message`, which shows
the exact SQL and stores it in `.kit/approval.json`. After the yes, `kit run --plan <code>` opens the gate for exactly
those queries (`use`), runs the same command again, and closes it (`close`).

What the kit enforces: a query is sent only after it was shown by a check, only with the exact text shown, once, within
30 minutes; for a source with a sign-in the broker enforces the same itself (kit/approval.py). What it cannot see is the
chat: that the analyst really said yes rests on the working rule and on the host's own prompt for `kit run`.
"""
from __future__ import annotations

import json
import secrets
import time
from pathlib import Path

from agent import datalake

from . import approval, broker, private_folder, runner, session

PENDING = "approval.json"
RULE = "-" * 40               # brackets the text the agent sends the analyst as written

asked: list[str] = []         # the queries this command needs and has no yes for
_open: dict = {"queries": [], "run": None}


class Waits(ValueError):
    """A query waits for the analyst's yes: nothing was sent."""


def need(queries: list[str]) -> None:
    """Raise unless the analyst approved every one of these queries, noting those that wait."""
    waiting = [q for q in queries if q not in _open["queries"]]
    asked.extend(q for q in waiting if q not in asked)
    if waiting:
        raise Waits("waits for the analyst's yes: the query is shown at the end.")


def is_open() -> bool:
    """Whether this command runs again after the analyst's yes."""
    return bool(_open["queries"])


def send(sql: str, path: Path, rows: int | None = None) -> tuple[list[str], int]:
    """Send one approved query (never another: `need` is asked again here)."""
    need([sql])
    return runner.send(sql, path, _open["run"], rows)


def sha(queries: list[str]) -> str:
    return runner.sha("\n;\n".join(queries))


def message(state: Path, command: str, again: dict, why: str = "", notes: dict[str, list[str]] | None = None) -> str:
    """The queries that wait, as the message the agent sends the analyst, and the command to run after the yes.
    `again`: the kit command to repeat then. Raises ValueError when the broker is needed and did not take them."""
    queries, notes = list(asked), notes or {}
    sources = [datalake.connector_for(q) for q in queries]
    windowed = bool(set(sources) & set(datalake.needs_login()))
    code = "".join(secrets.choice(approval.ALPHABET) for _ in range(6))
    if windowed:
        reply = broker.send(state, {"op": "plan", "queries": queries, "script": why or "queries to look around"})
        if reply is None or not reply["ok"]:
            raise ValueError("the broker did not take this query: " + (reply["error"] if reply else "it is not running."))
        code = reply["code"]
    (private_folder(state) / PENDING).write_text(json.dumps(
        {"sha": sha(queries), "code": None if windowed else code, "queries": queries, "again": again, "at": time.time()}),
        encoding="utf-8")
    stage = (session.load(state) or {}).get("stage") or 2
    many = len(queries) > 1
    lines = ["", "", f"YES NEEDED: {len(queries)} quer{'ies wait' if many else 'y waits'}; nothing was sent. Send the analyst "
             "the message between the lines, exactly as written, and stop.", RULE,
             f"**[Workflow {stage}/5 · {session.STAGES[stage]}]** " + (f"{why.strip().rstrip('.')}. " if why.strip() else "")
             + f"I would send {'these queries' if many else 'this query'}:"]
    for i, (q, source) in enumerate(zip(queries, sources), 1):
        lines += ["", (f"{i}. " if many else "") + f"On `{source}`:", "```sql", q, "```", *notes.get(q, [])]
    lines += ["", f"**To approve:** reply `yes` and I send exactly {'these' if many else 'this'}. Or tell me what to change.", RULE,
              f"Only when the analyst's reply says yes: {command} run --plan {code}", "Any other reply is not a yes. The code "
              "works once, within 30 minutes, for this exact SQL."]
    return "\n".join(lines)


def use(state: Path, code: str) -> dict:
    """Open the gate for the queries this code was shown with, once. Returns the command to repeat."""
    path, code = state / PENDING, code.strip().lower()
    waiting = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    old = time.time() - waiting.get("at", 0) > approval.VALID_S
    if not waiting or old or (waiting["code"] and waiting["code"] != code):
        raise ValueError("this code is not for the queries that wait now (each works once, within 30 minutes). Nothing was "
                         "sent. Propose the query again, send the analyst its message, and wait for their yes.")
    run = None
    if not waiting["code"]:
        reply = broker.send(state, {"op": "begin", "code": code, "sha": waiting["sha"]})
        if reply is None or not reply["ok"]:
            raise ValueError("nothing was sent: " + (reply["error"] if reply else "the broker is not running.")
                             + " Propose the query again.")
        run = reply["run"]
    path.unlink()
    _open.update(queries=waiting["queries"], run=run)
    return waiting["again"]


def close(state: Path) -> None:
    if _open["run"]:
        broker.send(state, {"op": "end", "run": _open["run"]})
    _open.update(queries=[], run=None)
