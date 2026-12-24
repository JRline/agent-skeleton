"""The login broker: the analyst signs in once in their own terminal, and `kit run` sends its queries here.

A coding agent's terminal cannot (and must not) type a password. So the analyst runs `python kit.py broker` in a
terminal of their own; it asks for the user ID and password of each source that needs one, holds them in memory
only, and runs each query `kit run` sends it: checked again here, exported to a file inside the workspace's runs/.
The agent never sees the password, and the broker never runs code, only SELECT statements. On a source that needs a
sign-in it also holds the approval (kit/approval.py): it shows each plan's queries here with a one-time code, and sends
the lake only the queries of a plan whose code came back. Lookups and profiles it writes itself.

Standard library only: a local socket (127.0.0.1) with a random key in a file only the analyst can read.
"""
from __future__ import annotations

import getpass
import json
import os
import secrets
import threading
import time
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Listener
from pathlib import Path

from agent import credentials, datalake

from . import approval, private_folder


def address_file(state: Path) -> Path:
    return state / "broker.json"


TRIES = 3                  # sign-in attempts per source before the broker gives up


def login_problem(name: str) -> str | None:
    """Why the source refuses the current sign-in (masked), or None when it accepts it. One catalogue call, no data:
    a wrong password is found here, while the analyst is still at the broker's window, not at the first query."""
    datalake._META.clear()                         # a cached catalogue would hide a password that changed
    try:
        lake = datalake.get_lake(None, name)
        lake.connect().close()                     # opens a real session: an ODBC catalogue list never connects
        lake.list_datasets()
        return None
    except Exception as e:
        return credentials.scrub(str(e))           # masked while the login is still stored


def sign_in(name: str, ask=input, ask_secret=getpass.getpass, tries: int = TRIES) -> bool:
    """Ask for the user ID and password until the source accepts them (at most `tries` times). A refused login is
    forgotten at once; True when signed in."""
    for left in range(tries - 1, -1, -1):
        user = ask(f"User ID for {name}: ").strip()
        credentials.use(credentials.DEFAULT, name, credentials.Login(user, ask_secret(f"Password for {user} on {name}: ")))
        problem = login_problem(name)
        if problem is None:
            print(f"Signed in to {name} as {user}.", flush=True)
            return True
        credentials.use(credentials.DEFAULT, name, None)
        print(f"Sign-in to {name} failed: {problem}" + (f" Try again ({left} left)." if left else ""), flush=True)
    return False


def signin_test(names: list[str], ask=input, ask_secret=getpass.getpass, confirm=None) -> list[str]:
    """For the analyst or an administrator, in their own terminal: find how the driver wants the sign-in. Asks for
    the user ID and password once per source, then tries the login forms one by one (the connector's own setting
    first) with a real connection, asking before each further try, since some accounts lock after a few failures.
    Prints each masked error, and the connector.py lines for the form that works. Returns those lines."""
    from dataclasses import replace
    from agent import connectors
    from agent.connectors import odbc
    confirm = confirm or (lambda q: ask(q + " [y/N] ").strip().lower() in ("y", "yes"))
    found = []
    for name in names:
        conn = connectors.enabled()[name]
        user = ask(f"User ID for {name}: ").strip()
        login = credentials.Login(user, ask_secret(f"Password for {user} on {name}: "))
        credentials.use(credentials.DEFAULT, name, login)          # so errors that echo the password are masked
        try:
            own = ((tuple(conn.settings.get("login_keywords") or ("UID", "PWD")),
                    str(conn.settings.get("login_quoting") or "plain").lower()),)
            forms = list(dict.fromkeys(own + tuple(odbc.LOGIN_FORMS))) if conn.kind == "odbc" else [None]
            for i, form in enumerate(forms):
                if i and not confirm(f"Try the next form ({form[0][0]}=/{form[0][1]}=, {form[1]})?"):
                    break
                trial = conn if form is None else replace(conn, settings={**conn.settings, "login_keywords": form[0],
                                                                          "login_quoting": form[1]})
                label = "the connector's settings" if form is None else f"{form[0][0]}=/{form[0][1]}=, {form[1]}"
                try:
                    trial.module().connect(trial, login).close()
                except Exception as e:
                    print(f"  {label}: refused: {credentials.scrub(str(e))}", flush=True)
                    continue
                print(f"  {label}: signed in.", flush=True)
                if form is not None:
                    lines = [f"LOGIN_KEYWORDS = {form[0]!r}", f'LOGIN_QUOTING = "{form[1]}"']
                    print(f"Put these lines in extensions/connectors/{conn.folder.name}/connector.py:\n  "
                          + "\n  ".join(lines), flush=True)
                    found += lines
                break
            else:
                print(f"  {name}: no form signed in. The errors above come from the driver: check the account, the "
                      "server in CONNECTION_STRING, and whether the driver needs another sign-in method.", flush=True)
        finally:
            credentials.use(credentials.DEFAULT, name, None)
    return found


def serve(state: Path, runs: Path, ask=input, ask_secret=getpass.getpass, stop=lambda: False) -> None:
    """Sign in, then answer queries until stopped (Ctrl+C). `ask`/`ask_secret`/`stop` are for tests."""
    for name in datalake.needs_login():
        if not sign_in(name, ask, ask_secret):
            print(f"Broker not started: {name} did not accept the sign-in. Check the user ID and password (or that "
                  "the account is not locked), then start the broker again.", flush=True)
            return
    relogin = lambda name: sign_in(name, ask, ask_secret)
    key = secrets.token_bytes(32)
    with Listener(("127.0.0.1", 0), authkey=key) as listener:
        private_folder(state)
        path = address_file(state)
        path.write_text(json.dumps({"port": listener.address[1], "key": key.hex(), "pid": os.getpid()}),
                        encoding="utf-8")
        path.chmod(0o600)
        print(f"Broker ready for {runs.resolve().parent} "
              f"(sources: {', '.join(datalake.needs_login()) or 'none need a login'}). "
              "Leave this window open; Ctrl+C to stop.", flush=True)
        worker = threading.Thread(target=_accept_loop, args=(listener, runs, relogin, stop, state), daemon=True)
        worker.start()
        try:
            while worker.is_alive():           # short waits: Ctrl+C reaches Python even while the worker is blocked
                worker.join(0.5)                # in accept() (not interruptible on Windows) or in a long lake query
        except KeyboardInterrupt:
            print("Broker stopped. Queries already sent to the lake may keep running there until they end.", flush=True)
        finally:
            path.unlink(missing_ok=True)


def _accept_loop(listener, runs: Path, relogin, stop, state: Path | None = None) -> None:
    """Answer requests one at a time until a stop request (or `stop()` in tests). Runs in a daemon thread, so the
    process ends on Ctrl+C even while this thread waits; one bad connection never ends the broker."""
    book = approval.new_book()                                   # in memory only: a restart forgets every approval
    while not stop():
        try:
            with listener.accept() as conn:
                request = conn.recv()
                if request.get("op") == "stop":
                    conn.send({"ok": True})
                    return
                if request.get("op") == "ping":                  # kit status: is the broker up?
                    conn.send({"ok": True, "approvals": APPROVALS})
                    continue
                conn.send(handle(request, runs, relogin, state, book))
        except (EOFError, ConnectionError, AuthenticationError) as e:
            print(f"{time.strftime('%H:%M:%S')} ignored a connection: {type(e).__name__}", flush=True)
        except OSError:                                           # the listener was closed: the broker is stopping
            return


APPROVALS = 3          # in the ping reply: this broker knows `kit explore`'s queries (3) and gives `kit check` the plan's
                       # code (2). One started before that shows the code only in its window (1) or knows no plans (no
                       # number): it must be restarted


def state_of(state: Path) -> str:
    """"off", "old" (started before the kit was updated: it signs in and sends queries, but does not know the
    kit's newer requests) or "on"."""
    reply = send(state, {"op": "ping"})
    return "off" if reply is None else "on" if reply.get("approvals") == APPROVALS else "old"


CACHES = ("lookups", "profiles")      # the kit's folders (in .kit/) for what `kit lookup`, `profile` and `explore` read


def show(text: str) -> None:
    print(text, flush=True)


def written_by_kit(request: dict) -> bool:
    """Whether a lookup, profile or explore query is the one the kit writes for that dataset (built again here), so the caches
    cannot carry any other SQL past the analyst's approval."""
    from . import explore, lookup, profile     # they import runner, which imports this module
    made = request.get("made") or {}
    try:
        if made.get("kind") == "lookup":
            return request["sql"] == lookup.build(made["dataset"], made["column"])[0]
        if made.get("kind") == "profile":
            return request["sql"] in profile.queries(made["dataset"], bool(made.get("scan")))
        if made.get("kind") == "explore":
            return request["sql"] == explore.build(made["dataset"], made["part"], str(made.get("column") or ""),
                                                   [str(c) for c in made.get("columns") or []],
                                                   [str(w) for w in made.get("where") or []])
    except (KeyError, TypeError, ValueError, datalake.LakeError):
        pass
    return False


def handle(request: dict, runs: Path, relogin=None, state: Path | None = None, book: dict | None = None) -> dict:
    """One request: a plan to show (`plan`), a code to use (`begin`), a run that ended (`end`), or a query. `book`
    holds the approvals; without one, no query on a source that needs a sign-in is approved."""
    op, book = request.get("op"), book if book is not None else approval.new_book()
    if op == "plan":
        return approval.propose(book, str(request.get("text", "")), str(request.get("script", "")), show)
    if op == "begin":
        return approval.begin(book, str(request.get("code", "")), str(request.get("sha", "")), show)
    if op == "end":
        return approval.end(book, request.get("run"))
    try:
        return _query(request, runs, relogin, state, book)
    finally:
        approval.touch(book, request.get("run"))


def _query(request: dict, runs: Path, relogin, state: Path | None, book: dict) -> dict:
    """One query: checked, run on its connector, exported to `path`: a CSV inside runs/ (analyses) or inside the
    lookup and profile caches in `state` (never .kit/ itself, which holds the broker's key). When the source stops
    accepting the sign-in (a password changed or expired while the broker ran), `relogin` asks the analyst again
    in the broker's window and the query is tried once more."""
    sql, out = str(request.get("sql", "")), Path(str(request.get("path", ""))).resolve()
    allowed = [runs] + ([state / c for c in CACHES] if state else [])
    if not any(a.resolve() in out.parents for a in allowed) or out.suffix != ".csv":
        return {"ok": False, "error": "The broker writes results only into the workspace's runs/ folder and the "
                                      "kit's lookup and profile caches."}
    try:
        lake = datalake.lake_for(sql)
        if lake.connector.needs_login:
            if runs.resolve() in out.parents or request.get("run"):      # a script's run, or `kit explore` with a code
                problem = approval.permitted(book, request.get("run"), sql)
            else:
                problem = None if written_by_kit(request) else ("Only the kit's own lookup, profile and explore queries may be "
                                                                "saved in its caches.")
            if problem:
                print(f"{time.strftime('%H:%M:%S')} refused a query that was not approved.", flush=True)
                return {"ok": False, "error": problem}
        started = time.monotonic()
        try:
            cols, rows = lake.export(sql, out)
        except Exception:                          # a refused login may surface from the catalogue or the query
            name = lake.connector.name
            if not (relogin and lake.connector.needs_login and login_problem(name)):
                raise
            print(f"{name} no longer accepts your sign-in: enter it again to continue.", flush=True)
            if not relogin(name):
                raise datalake.LakeError(f"{name} refused the sign-in. Ask the analyst to check their user ID and "
                                         "password in the broker's window.") from None
            lake = datalake.lake_for(sql)
            cols, rows = lake.export(sql, out)
        print(f"{time.strftime('%H:%M:%S')} {lake.connector.name}: {rows} rows -> {out.name}", flush=True)
        return {"ok": True, "columns": cols, "rows": rows, "seconds": round(time.monotonic() - started, 2),
                "source": lake.connector.name}
    except Exception as e:
        error = credentials.scrub(str(e)) if isinstance(e, datalake.LakeError) else f"{type(e).__name__}: {e}"
        return {"ok": False, "error": credentials.scrub(error)}


LAST_PROBLEM: list[str] = []   # why the last send found no broker, for `kit status` (empty: none was started)


def send(state: Path, request: dict) -> dict | None:
    """Send one request to the running broker; None when no broker is running (the reason in LAST_PROBLEM)."""
    LAST_PROBLEM.clear()
    path = address_file(state)
    if not path.is_file():
        return None
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
        with Client(("127.0.0.1", info["port"]), authkey=bytes.fromhex(info["key"])) as conn:
            conn.send(request)
            return conn.recv()
    except (ValueError, KeyError, EOFError, OSError, AuthenticationError) as e:
        LAST_PROBLEM.append(f"{type(e).__name__}: {e}"[:200])     # OSError covers a refused or blocked connection
        return None
