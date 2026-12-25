"""One approval, one plan, one run, for sources that need a sign-in (docs/agent_kit.md §4).

For a source that needs a sign-in, the broker holds the password, so the broker also holds the approval. `kit check` sends
it a script, or the queries to look around with; the broker reads the queries itself, shows them in the analyst's own
window, and makes a random one-time code for them, kept in memory only. After the analyst's yes in the chat, the agent
passes that code on, and the broker sends the lake only those queries, once. The agent can read the code: that the
analyst really said yes first rests on the working rule and on the host's prompt for `kit run` (the owner's choice,
2026-12-24).

Two parts: what a plan allows (`read`, `allows`: a query as written, or one whose f-string values are plain literals),
and the plans the broker holds (`propose`, `propose_queries`, `begin`, `permitted`, `end`, over one dict from `new_book`).
"""
from __future__ import annotations

import ast
import re
import secrets
import time
import unicodedata

from agent import datalake

from . import runner, settle

VALID_S = 30 * 60           # an unused code, and a run that has sent nothing for this long, lapse
TRIES = 5                   # wrong codes before every waiting plan is dropped: a code cannot be guessed
ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"      # no 0/o, 1/l/i: the analyst copies it from a window

# What an f-string value may become: a plain literal. Inside quotes, text that cannot close them (a doubled quote
# is fine, a backslash is not: some lakes read it as an escape). Outside, numbers or quoted text, comma-separated.
INSIDE = r"(?:[^'\\]|'')*"
_LITERAL = rf"(?:-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?|'{INSIDE}')"
OUTSIDE = rf"{_LITERAL}(?:\s*,\s*{_LITERAL})*"
_NOT_A_VALUE = re.compile(r"(?:^|\b(?:SELECT|DISTINCT|FROM|JOIN|BY|WHERE|ON|HAVING|OR|NOT))\s*$", re.IGNORECASE)
_THEN_COMPARED = re.compile(r"\s*(?:=|<|>|!=|(?:NOT\s+)?(?:IN|BETWEEN)\b|IS\b)", re.IGNORECASE)
CLOSES = {"'": "'", '"': '"', "`": "`", "[": "]"}

HOW = ('write the SQL directly in the call, run_sql("""SELECT ...""") or run_sql(f"""... {value} ..."""), with each '
       "{value} standing for a number, a date or a name, or {sql_list(values)} for a list of them, never for a column, a "
       "condition or other SQL")


# ---------------------------------------------------------------- what a plan allows

def read(text: str) -> tuple[list[str], list[str]]:
    """The queries a script may send to sources that need a sign-in, each as a regular expression the whole SQL must
    match, and why any of its queries cannot be approved in advance. Both empty: nothing here needs a sign-in."""
    protected = set(datalake.needs_login())
    if not protected:
        return [], []
    allowed, problems = [], []
    for node in ast.walk(ast.parse(text)):
        if not (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "run_sql"):
            continue
        source = _source(node)
        if source and source not in protected:
            continue                       # a source without sign-in: the broker does not hold its queries back
        pattern, problem = _pattern(node.args[0] if node.args else None)
        if problem:
            problems.append(f"line {node.lineno}: the analyst approves each query before it is sent, so the kit must "
                            f"be able to read it: {problem}. Instead, {HOW}.")
        else:
            allowed.append(pattern)
    return allowed, problems


def _source(node: ast.Call) -> str | None:
    """The connector a call reads: from its SQL when that can be read, else its `source=`; None when unknown."""
    arg = node.args[0] if node.args else None
    sql = (arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
           else runner.parsable(runner.template(arg) or "") if arg is not None else "")
    try:
        return datalake.connector_for(sql)
    except Exception:                     # not readable here (LakeError, or sqlglot on a template it cannot parse)
        given = [k.value for k in node.keywords if k.arg == "source"] + node.args[1:2]
        return given[0].value if given and isinstance(given[0], ast.Constant) else None


def _pattern(arg: ast.expr | None) -> tuple[str, str]:
    """(regular expression, "") for a query the kit can read, else ("", why not)."""
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return re.escape(arg.value.strip()), ""
    if not isinstance(arg, ast.JoinedStr):
        return "", "its SQL is a variable or is put together by code"
    parts, quote, before = [], "", ""
    for i, piece in enumerate(arg.values):
        if isinstance(piece, ast.Constant):
            quote, problem = _scan(piece.value, quote)
            if problem:
                return "", problem
            parts.append(re.escape(piece.value))
            before = piece.value
            continue
        after = arg.values[i + 1].value if i + 1 < len(arg.values) and isinstance(arg.values[i + 1], ast.Constant) else ""
        shown = "{" + ast.unparse(piece.value) + "}"
        if quote == "'":
            parts.append(INSIDE)
        elif quote or _NOT_A_VALUE.search(before) or _THEN_COMPARED.match(after):
            return "", f"{shown} stands for SQL (a column, a table or a condition), not for a value"
        else:
            parts.append(OUTSIDE)
        before = "?"                       # a value directly after a value has no SQL before it
    return "".join(parts), ""


def _scan(sql: str, quote: str) -> tuple[str, str]:
    """Which quote is open after this fixed part of a query (it decides what the next value may hold), and why the
    part cannot be followed: a comment or a backslash could hide a quote."""
    for i, c in enumerate(sql):
        if c == "\\":
            return quote, "it holds a backslash beside {values}"
        if quote:
            quote = "" if c == CLOSES[quote] else quote      # a doubled quote closes and opens again: same result
        elif c in CLOSES:
            quote = c
        elif sql.startswith(("--", "/*"), i):
            return quote, "it holds a comment beside {values} (leave comments out of a query with values)"
    return quote, ""


def allows(patterns: list[str], sql: str) -> bool:
    return any(re.fullmatch(p, sql.strip()) or re.fullmatch(p, sql) for p in patterns)


# ---------------------------------------------------------------- the plans the broker holds, in memory only

def new_book() -> dict:
    """The broker's approvals: plans waiting for their code, runs under way, and wrong codes tried."""
    return {"waiting": {}, "runs": {}, "wrong": 0}


def propose(book: dict, text: str, script: str, show=print) -> dict:
    """A script that passed `kit check`: read its queries here (never taken from the request's word), show them and a
    new code in the broker's window. The reply carries the code, for `kit check` to show."""
    problems = runner.check_script(text)
    allowed, unreadable = read(text) if not problems else ([], [])
    problems += unreadable
    if problems or not allowed:
        return {"ok": False, "error": "; ".join(problems) or "this script reads no source that needs a sign-in."}
    code = _wait(book, script, runner.sha(text), allowed)
    show(window(text, script, code))
    return {"ok": True, "code": code}


def propose_queries(book: dict, queries: list[str], why: str, show=print) -> dict:
    """Queries outside a script (the agent's own, a profile's, a lookup's): checked again here, shown and given one code."""
    from . import gate
    problems = [p for q in queries if (p := datalake.static_problem(q))]
    if problems or not queries:
        return {"ok": False, "error": "; ".join(problems) or "there is no query to approve."}
    code = _wait(book, QUERIES, gate.sha(queries), [re.escape(q) for q in queries])
    rule = "=" * 72
    lines = ["", rule, f"APPROVE {len(queries)} QUER{'IES' if len(queries) > 1 else 'Y'}?  {_plain(why)}   ({time.strftime('%H:%M:%S')})"]
    for i, q in enumerate(queries, 1):
        lines += ["", f"Query {i} of {len(queries)} on {_plain(datalake.connector_for(q))}",
                  *("    " + _plain(row) for row in q.splitlines())]
    show("\n".join([*lines, "", APPROVE.format(code=code), rule]))
    return {"ok": True, "code": code}


QUERIES = "queries outside a script"
APPROVE = ("If these are the queries you want, reply yes in the chat. If not, tell the agent what to change.\nThe approval "
           "({code}) covers exactly this, once, within 30 minutes.")


def _wait(book: dict, script: str, sha: str, allowed: list[str]) -> str:
    """Keep a plan until its code is used: the newest one for a script replaces the older."""
    _lapse(book)
    for code in [c for c, p in book["waiting"].items() if p["script"] == script]:
        del book["waiting"][code]
    code = "".join(secrets.choice(ALPHABET) for _ in range(6))
    book["waiting"][code] = {"script": script, "sha": sha, "allowed": allowed, "at": time.monotonic()}
    book["wrong"] = 0
    return code


def begin(book: dict, code: str, sha: str, show=print) -> dict:
    """Use a code: once, for the script version it was shown for. Returns the run's token, which `kit run` sends
    with each query."""
    _lapse(book)
    plan = book["waiting"].get(code)
    if plan is None:
        book["wrong"] += 1
        if book["wrong"] >= TRIES and book["waiting"]:
            book["waiting"].clear()
            show("Too many wrong codes were tried: every waiting plan is dropped. If that was not you, ask the agent "
                 "what it ran.")
        return {"ok": False, "error": "this is not a code the broker is waiting for (each works once, for 30 minutes, "
                                      "until the broker is restarted)."}
    if plan["sha"] != sha:
        return {"ok": False, "error": "the script changed after the broker showed its queries."}
    del book["waiting"][code]
    token = secrets.token_hex(16)
    book["runs"][token] = {**plan, "at": time.monotonic()}
    show(f"{time.strftime('%H:%M:%S')} run approved with its code: {_plain(plan['script'])}")
    return {"ok": True, "run": token}


def permitted(book: dict, token: str | None, sql: str) -> str | None:
    """Why a query on a source that needs a sign-in may not be sent (None: it is in the plan this run was approved
    for)."""
    _lapse(book)
    run = book["runs"].get(token or "")
    if run is None:
        return ("The analyst has not approved this query. Run `kit.py check`, send the analyst "
                "its message, and run it only after their yes.")
    if not allows(run["allowed"], sql):
        return ("This query is not in the plan the analyst approved: only the {values} of a planned query may differ, "
                f"and each must be a number, a date or a name. To fix it, {HOW}; then check again.")
    return None


def touch(book: dict, token: str | None) -> None:
    """A query of this run just ended: a run lapses when it sends nothing, not because the lake was slow."""
    if token in book["runs"]:
        book["runs"][token]["at"] = time.monotonic()


def end(book: dict, token: str | None) -> dict:
    book["runs"].pop(token or "", None)
    return {"ok": True}


def _lapse(book: dict) -> None:
    now = time.monotonic()
    for held in (book["waiting"], book["runs"]):
        for key in [k for k, v in held.items() if now - v["at"] > VALID_S]:
            del held[key]


# ---------------------------------------------------------------- what the analyst sees in the broker's window

def window(text: str, script: str, code: str) -> str:
    """The plan as the broker's window shows it: every query and input file, then the code."""
    steps = runner.plan(text)
    reads = [s for s in steps if s["op"] == "run_sql"]
    limit, extract, _ = settle.extract_limit(text)
    rule = "=" * 72
    lines = ["", rule, f"APPROVE A RUN?  {_plain(script)}   ({time.strftime('%H:%M:%S')})"]
    if extract:
        lines.append(f"LARGE EXTRACT: up to {limit:,} rows ({_plain(extract)})")
    for i, s in enumerate(reads, 1):
        lines += ["", f"Query {i} of {len(reads)} on {_plain(s.get('source') or 'its source')} - {_plain(s['title'])}",
                  *("    " + _plain(row) for row in (s.get("template") or s["text"]).splitlines())]
    if any(s.get("template") for s in reads):
        lines += ["", "Each {...} is a value filled in when the script runs: a number, a date or a name, nothing else."]
    lines += [f"\nInput file: {_plain(s['text'])}" for s in steps if s["op"] == "read_input"]
    lines += ["", APPROVE.format(code=code), rule]
    return "\n".join(lines)


def _plain(text: str) -> str:
    """One line as the window can show it: control and invisible characters become `?`, so no text in a script can
    move the cursor, hide a line or repaint the window."""
    return "".join(c if unicodedata.category(c)[0] != "C" else " " if c == "\t" else "?" for c in str(text))
