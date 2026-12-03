"""The login broker: the analyst signs in once in their own terminal, and `kit run` sends its queries here.

A coding agent's terminal cannot (and must not) type a password. So the analyst runs `python kit.py broker` in a
terminal of their own; it asks for the user ID and password of each source that needs one, holds them in memory
only, and runs each query `kit run` sends it: checked again here, exported to a file inside the workspace's runs/.
The agent never sees the password, and the broker never runs code, only SELECT statements.

Standard library only: a local socket (127.0.0.1) with a random key in a file only the analyst can read.
"""
from __future__ import annotations

import getpass
import json
import os
import secrets
import time
from multiprocessing.connection import Client, Listener
from pathlib import Path

from agent import credentials, datalake


def address_file(state: Path) -> Path:
    return state / "broker.json"


def serve(state: Path, runs: Path, ask=input, ask_secret=getpass.getpass, stop=lambda: False) -> None:
    """Sign in, then answer queries until stopped (Ctrl+C). `ask`/`ask_secret`/`stop` are for tests."""
    for name in datalake.needs_login():
        user = ask(f"User ID for {name}: ").strip()
        credentials.use(credentials.DEFAULT, name, credentials.Login(user, ask_secret(f"Password for {user} on {name}: ")))
    key = secrets.token_bytes(32)
    with Listener(("127.0.0.1", 0), authkey=key) as listener:
        state.mkdir(parents=True, exist_ok=True)
        path = address_file(state)
        path.write_text(json.dumps({"port": listener.address[1], "key": key.hex(), "pid": os.getpid()}))
        path.chmod(0o600)
        print(f"Broker ready (sources: {', '.join(datalake.needs_login()) or 'none need a login'}). "
              "Leave this window open; Ctrl+C to stop.", flush=True)
        try:
            while not stop():
                with listener.accept() as conn:
                    request = conn.recv()
                    if request.get("op") == "stop":
                        conn.send({"ok": True})
                        break
                    conn.send(handle(request, runs))
        except KeyboardInterrupt:
            pass
        finally:
            path.unlink(missing_ok=True)


def handle(request: dict, runs: Path) -> dict:
    """One query: checked, run on its connector, exported to `path` (which must be a CSV inside runs/)."""
    sql, out = str(request.get("sql", "")), Path(str(request.get("path", ""))).resolve()
    if runs.resolve() not in out.parents or out.suffix != ".csv":
        return {"ok": False, "error": "The broker writes results only into the workspace's runs/ folder."}
    try:
        lake = datalake.lake_for(sql)
        started = time.monotonic()
        cols, rows = lake.export(sql, out)
        print(f"{time.strftime('%H:%M:%S')} {lake.connector.name}: {rows} rows -> {out.name}", flush=True)
        return {"ok": True, "columns": cols, "rows": rows, "seconds": round(time.monotonic() - started, 2),
                "source": lake.connector.name}
    except Exception as e:
        error = credentials.scrub(str(e)) if isinstance(e, datalake.LakeError) else f"{type(e).__name__}: {e}"
        return {"ok": False, "error": credentials.scrub(error)}


def send(state: Path, request: dict) -> dict | None:
    """Send one request to the running broker; None when no broker is running."""
    path = address_file(state)
    if not path.is_file():
        return None
    info = json.loads(path.read_text())
    try:
        with Client(("127.0.0.1", info["port"]), authkey=bytes.fromhex(info["key"])) as conn:
            conn.send(request)
            return conn.recv()
    except (ConnectionRefusedError, EOFError, OSError):
        return None
