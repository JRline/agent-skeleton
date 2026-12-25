"""One function per kit verb, taking and returning plain values (docs/agent_kit.md §2).

The CLI is a thin wrapper over these; a later MCP server would be another. Nothing here knows which coding agent
is calling.
"""
from __future__ import annotations

import ast
import json
import re
import sys
import textwrap
from datetime import datetime
from pathlib import Path

from agent import config, connectors, datalake
from agent.skills import get_skill, list_skills, render_skill

from . import private_folder
from . import approval, brief as _brief, broker, gate, lookup as _lookup, names, near, pages, query, runner, scan, settle, \
    session as _session, standalone, start as _start, status as _status


RUNS_DIR: Path | None = None    # set by a workspace's kit.py (kit init), so analyses live in that workspace
KIT_COMMAND = "python -m kit"    # from the kit's own folder
COMMAND = KIT_COMMAND            # how the agent calls the kit; a workspace's kit.py sets "python kit.py"


def runs_dir() -> Path:
    """Where analyses live: one folder per analysis, holding its script, history, results and record."""
    return RUNS_DIR or config.SANDBOX_DIR / "runs"


def state_dir() -> Path:
    """The kit's own files beside runs/ (the broker's address): hidden from the agent by the host settings."""
    return runs_dir().parent / ".kit"


runner.STATE_DIR = state_dir


def start_broker() -> None:
    """Sign in and serve queries in this terminal until Ctrl+C (kit/broker.py). It serves the workspace whose kit.py
    started it (the folder it prints), whatever the terminal's current folder."""
    if RUNS_DIR is None:            # `python -m kit broker`: the kit's own sandbox, which no workspace's kit run uses
        print(f"Note: this broker serves the kit's own folder ({runs_dir().parent}), not a workspace. For a "
              "workspace, run that workspace's kit.py: python \"<workspace>\\kit.py\" broker", flush=True)
    try:
        broker.serve(state_dir(), runs_dir())
    except KeyboardInterrupt:                  # Ctrl+C at the sign-in prompts: stop quietly, nothing was started
        print("\nBroker not started.", flush=True)


def new(title: str, request: str = "", need_session: bool = False) -> dict:
    """A script for an analysis that one query cannot answer: the layout and one empty Step cell.
    `need_session` (the command line): refuse without a session from `kit start`, so every analysis begins from
    the same fixed steps and none inherits another's names (kit/session.py)."""
    current = _session.load(state_dir())
    if need_session and current is None:
        raise ValueError(f"No analysis session is open. Start with `{COMMAND} start \"<the analyst's request>\"`.")
    request = request or (current or {}).get("request", "")
    script = _new_script(title, scaffold(title, request, settle.names_lines(settle.pending(state_dir()))))
    _session.update(state_dir(), stage=2, script=_display(script), state="script written, not checked yet")
    return {"script": str(script), "folder": str(script.parent)}


def _new_script(title: str, text: str) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")[:40] or "analysis"
    base = private_folder(runs_dir()) / f"{datetime.now():%Y%m%d-%H%M%S}-{slug}"
    folder = next(f for f in (base, *(base.with_name(f"{base.name}-{n}") for n in range(2, 1000))) if not f.exists())
    folder.mkdir(parents=True)                 # two analyses started in the same second get -2, -3, ...
    script = folder / "analysis.py"
    script.write_text(text, encoding="utf-8")
    return script


def _in_quotes(text: str) -> str:
    """Text as it stands inside a triple-quoted string of the script. Quotes stay readable unless they would end it."""
    text = text.replace("\\", "\\\\")
    return text.replace('"', '\\"') if '"""' in text or text.endswith('"') else text


def ask(sql: str, title: str, chosen: list[str] | None = None) -> dict:
    """`kit query "SELECT ..." --answer "<title>"`: the short path, for a question one query answers. The kit writes the
    script itself (one step, the query's table as the answer) and checks it like any other, so the answer page, the
    Excel file, the record and the shared copy are the same as for a longer analysis. `chosen`: "<word> = <data name>",
    the analyst's choice for each word that was open."""
    sql, names_ = query.clean(sql), {}
    for spec in chosen or []:
        word, sep, became = next((p for p in (spec.partition(mark) for mark in ("→", "->", "=")) if p[1]), (spec, "", ""))
        if not sep or not became.strip():
            raise ValueError(f"--name {spec!r}: write \"<the analyst's word> = <the name they chose>\".")
        names_[names.norm(word)] = (word.strip(), became.strip())
    known = {key: e["candidates"][0] for key, e in settle.words(state_dir()).items()
             if e["verdict"] == "USE" and e["candidates"]}
    for key in [k for k, (_, became) in names_.items() if names.norm(became) in (k, names.norm(known.get(k, "")))]:
        if key in known:                       # already settled by the kit: not a choice the analyst made
            names_.pop(key)
    waiting = settle.pending(state_dir())
    picked = {names.norm(became.split("=")[-1]): became for _, became in names_.values()}
    for e in waiting:                          # "Repo" was open and the analyst chose "Repo & Securities Lending"
        same = [picked[names.norm(c.split("=")[-1])] for c in e["candidates"] if names.norm(c.split("=")[-1]) in picked]
        if e["verdict"] in settle.OPEN and same:
            names_.setdefault(names.norm(e["term"]), (e["term"], same[0]))
    still = [e for e in waiting if e["verdict"] in settle.OPEN and names.norm(e["term"]) not in names_]
    if still:
        return {"ok": False, "report": "CHECK FAILED: names are still open. Nothing was sent.\n" + "\n".join(
            f"  ! {e['term']!r} ({e['verdict']}{': ' + '; '.join(e['candidates']) if e['candidates'] else ''})" for e in still)
            + "\nAsk the analyst, then add their choice for each: --name \"<word> = <data name>\" (or \"<word> = dropped\"). "
            "To look in the source for a name first, send the query with --why \"<reason>\" and no --answer."}
    lines = settle.names_lines([e for e in waiting if names.norm(e["term"]) not in names_]) + [
        f"- {word} → {became} (the analyst's choice)" for word, became in names_.values()]
    title = " ".join(title.split()).replace("{", "(").replace("}", ")") or "Answer"
    try:
        source = datalake.connector_for(sql)
    except datalake.LakeError as e:
        return {"ok": False, "report": f"CHECK FAILED: this query. Nothing was sent.\n  ! {e}\nFix it and check again."}
    request = (_session.load(state_dir()) or {}).get("request", "")
    text = scaffold(title, request, lines).split("# %% Step 1")[0] + (
        f'# %% Step 1: The query that answers it\nrows = run_sql("""{_in_quotes(sql)}""", source={source!r})\n\n'
        f'# %% Answer\nanswer("""{_in_quotes(title)}""", tables={{{title!r}: rows}})\n')
    script = _new_script(title, text)
    out = check(str(script))
    if not out["ok"]:                          # nothing to keep: the agent sends the corrected query again
        script.unlink()
        script.parent.rmdir()
        found = query.problem(sql, state_dir())      # the same refusal, with the values a missing filter could have
        if found and "NEEDS A FILTER" in found:
            out["report"] = f"CHECK FAILED: this query. Nothing was sent.\n  ! {found}\nFix it and check again."
    return out


def standalone_note() -> str:
    """The Setup cell's pointer to the copy anyone can run without the kit (kit/standalone.py)."""
    return (f"# To run this analysis without the agent or the kit (or to share it), use {standalone.FILE}: each run\n"
            "# that answers writes it beside this file. It asks for your user ID and password itself.\n")


def scaffold(title: str, request: str = "", names_lines: list[str] | None = None) -> str:
    head = [title] + ([f"Request: {request}"] if request else [])
    if names_lines:          # the analyst's words and what each became (kit/settle.py); `?` lines are still open
        head += [f"{settle.HEADING} (each of the analyst's words and the data name it became; the check refuses a `?`):",
                 *names_lines]
    doc = "\n".join(head).replace("\\", "\\\\").replace('"""', "\'\'\'")
    return "\n\n".join(['"""' + doc + '\n"""',
                        "# %% Setup (written by the kit; do not edit)\n" + standalone_note() +
                        "from kit.script import run_sql, sql_list, read_input, answer",
                        "# %% Step 1: Load the data\n# rows = run_sql(\"\"\"SELECT ...\"\"\", source=\"...\")",
                        '# %% Answer\n# answer("""... {variable} ...""", tables={"Title": table})']) + "\n"


RULE = "-" * 40               # brackets the text the agent sends the analyst as written
MARK_APPROVE = f"**{_session.mark(2)}**"
ANSWER_FILE = pages.ANSWER   # beside the script: the page the analyst opens in a browser
CHECKED = "checked.json"     # beside the script: the fingerprint of the version that last passed `kit check`


def check(script: str) -> dict:
    """Check a script without running it or touching any data: the code check and every query's SQL check, then
    the plan the analyst approves (each query with its source, each input file). The order is the LangGraph
    agent's: a problem goes back to the agent first, and the analyst only approves a script that passed.
    The message it prints holds every query in full: the analyst approves them in the chat with a yes."""
    path = Path(script).resolve()
    text = path.read_text(encoding="utf-8")
    problems = runner.check_script(text) + runner.check_layout(text)
    limit, extract, extract_problems = settle.extract_limit(text)     # a large extract the analyst asked for
    problems += extract_problems
    if not problems:         # names settled before the query: known values only (A), no open words (B)
        known = settle.known_values(state_dir(), runs_dir().parent)
        sizes: list[int] = []
        problems += [f"line {s['line']}: {p}" for s in runner.plan(text) if s["op"] == "run_sql" and s["literal"]
                     for p in settle.value_problems(s["text"], known)
                     + settle.size_problems(s["text"], state_dir(), limit, sizes)
                     + settle.scan_problems(s["text"])]
        problems += [f"line {s['line']}: {p}" for s in runner.plan(text) if s.get("template")   # values typed into
                     for p in settle.value_problems(runner.parsable(s["template"]), known)]      # a built query
        problems += settle.open_problems(text, state_dir())
        problems += settle.extract_fit(limit, extract, sizes)
    windowed = False                   # a source that needs a sign-in: the broker gives the code, for one run
    if not problems:
        allowed, problems = approval.read(text)
        windowed = bool(allowed)
    rel = _display(path)
    if problems:
        (path.parent / CHECKED).unlink(missing_ok=True)
        _session.update(state_dir(), stage=2, script=rel, state="check failed: fix and check again")
        lines = [f"CHECK FAILED: {rel}. Nothing ran.", *[f"  ! {p}" for p in problems],
                 "Fix these cells and check again. Do not ask the analyst to run a script that failed its check."]
        return {"ok": False, "problems": problems, "report": "\n".join(lines)}
    code, refused = _propose(text, rel) if windowed else (runner.sha(text)[:6], None)
    if refused:
        (path.parent / CHECKED).unlink(missing_ok=True)
        _session.update(state_dir(), stage=2, script=rel, state="check waits for the broker: then check again")
        return {"ok": False, "problems": [refused], "report": f"CHECK WAITS: {rel}. Nothing ran.\n  ! {refused}"
                + _broker_steps()}
    steps = runner.plan(text)
    settle.claim(text, state_dir(), rel)
    (path.parent / CHECKED).write_text(json.dumps({"sha": runner.sha(text), "code": None if windowed else code}), encoding="utf-8")
    reused = {s["text"]: r["run"] for s in steps if s["op"] == "run_sql" and s["literal"]
              for r in [runner.reusable(path.parent, s["text"])] if r}
    current = _session.update(state_dir(), stage=2, script=rel, state="check passed; waiting for the analyst's yes")
    (state_dir() / gate.PENDING).unlink(missing_ok=True)      # `run --plan` now means this script
    lines = [f"CHECK PASSED: {rel}. Nothing has run yet.",
             "Send the analyst the message between the lines, exactly as written, as your whole reply, and stop.",
             RULE, *_script_message(text, steps, reused, limit if extract else 0, extract), RULE,
             f"Only when the analyst's reply says yes: {COMMAND} run {'' if current else rel + ' '}--plan {code}",
             "Any other reply is not a yes. An edit of the script needs a new check and a new yes."
             + (" The code works once, within 30 minutes." if windowed else "")]
    return {"ok": True, "plan": steps, "code": code, "report": "\n".join(lines)}


def _script_message(text: str, steps: list[dict], reused: dict[str, int], limit: int, extract: str) -> list[str]:
    """What the analyst approves in the chat: their words as data names, then every query as the script holds it."""
    queries = [s for s in steps if s["op"] == "run_sql"]
    new = [s for s in queries if s["text"] not in reused]
    inputs = [s["text"] for s in steps if s["op"] == "read_input"]
    out = [f"{MARK_APPROVE} {header(text)[0].rstrip(".")}. Nothing has read any data yet."]
    if limit:
        out += ["", f"**Large extract: up to {limit:,} rows** ({extract}). It reads far more than an analysis does: approve it "
                "only if you need the detail."]
    words = settle.parse(text)
    if words:
        out += ["", "Your words, as the data names them:", *(f"- {w} → {became}" for w, became in words.values())]
    for i, s in enumerate(new, 1):
        sql = s["text"] if s["literal"] else s.get("template") or s["text"]
        out += ["", f"{i}. {s['title']}, on `{s.get('source') or 'its source'}`:", "```sql", sql, "```"]
        if s["literal"]:
            out += query.conditions(sql) + [n for n in query.notes(sql, look=False) if n]
        else:
            if "{sql_list(" in sql:
                out.append("`{sql_list(...)}` is the whole list of values from an earlier step, in this one query.")
            if re.search(r"\{(?!sql_list\()", sql):
                out.append("Each `{...}` is a value (a number, a date or a name) filled in from an earlier step.")
            out += query.unlisted(runner.parsable(sql))
    if not new:
        out += ["", "It sends no new query."]
    if reused:
        out += ["", f"{len(reused)} earlier result{'s' * (len(reused) != 1)} reused, nothing sent for "
                f"{'them' if len(reused) > 1 else 'it'}."]
    if inputs:
        out += ["", f"It reads the input file{'s' * (len(inputs) != 1)} {', '.join(inputs)}."]
    waiting = [c["title"].split(":")[0] for c in runner.split_cells(text)[1:]
               if not runner._written(c["code"]) and c["title"].lower() != "answer"]
    if waiting:
        out += ["", f"It runs the written steps only: {_these(waiting)} ha{'s' if len(waiting) == 1 else 've'} no code yet."]
    what = "these queries" if len(new) > 1 else "this query" if new else "this script"
    return out + ["",
                  f"**To approve:** reply `yes` and I run exactly {what}. Or tell me what to change."]


def _these(steps: list[str]) -> str:
    """Step 3; Step 3 and Step 4; or Step 3 to Step 9 (7 steps): empty steps always come one after another."""
    return " and ".join(steps) if len(steps) < 3 else f"{steps[0]} to {steps[-1]} ({len(steps)} steps)"


def _broker_steps() -> str:
    """How the analyst starts (or restarts) the broker, when that is what the check waits for: in the check's own
    output, so there is no second command to run and no dead end where nobody can see a code."""
    broker_is = broker.state_of(state_dir())
    if broker_is == "on":
        return ""
    steps = _status.sign_in_steps(datalake.needs_login(), runs_dir().parent, COMMAND, broker_is == "old")
    return "\n".join(["\nSend the analyst this as written (between the lines), wait for \"signed in\", then check again.",
                      RULE, *steps, RULE])


def _propose(text: str, rel: str) -> tuple[str | None, str | None]:
    """Give the broker the script's queries: (the one-time code it made for them, None), or (None, why it did not)."""
    if broker.state_of(state_dir()) == "old":
        return None, ("The broker was started before the kit was updated, so it cannot take the approval for this "
                      "run. The analyst must restart it.")
    reply = broker.send(state_dir(), {"op": "plan", "text": text, "script": rel})
    if reply is None:
        return None, ("This script reads a source that needs the analyst's sign-in, and the broker that holds it is not "
                      "running.")
    if not reply["ok"]:
        return None, ("The broker did not accept this plan: " + reply["error"] + " If a connector or dataset changed "
                      "since the broker started, ask the analyst to restart it (Ctrl+C, then the same command).")
    return reply["code"], None


def open_hint() -> str:
    """How the analyst opens a page: in the editor (VS Code from 1.10x has an integrated browser), or any browser."""
    return "To open it: right-click it in the Explorer > Open in Integrated Browser, or double-click it in the file explorer."


header = pages.header


def run(script: str, plan: str | None = None, fresh: bool = False) -> dict:
    """Run a script that passed `kit check` as it is now (checked again inside); the record and the report.
    `plan` is the code `check` printed: it ties the analyst's yes to the script they saw. For a source that needs a sign-in
    only the broker knows the code, and only the broker decides (kit/approval.py)."""
    path = Path(script).resolve()
    stamp = path.parent / CHECKED
    checked = json.loads(stamp.read_text(encoding="utf-8")) if stamp.is_file() else {}
    sha = runner.sha(path.read_text(encoding="utf-8"))
    if checked.get("sha") != sha:
        raise ValueError(f"{_display(path)} has not passed `{COMMAND} query` in its current form. Run the check, "
                         "send the analyst the message it prints, then wait for their reply.")
    code, approved = (plan or "").strip().lower(), None
    if not code or (checked["code"] and code != checked["code"]):
        raise ValueError(f"`{COMMAND} run` needs `--plan <code>`, the code `{COMMAND} query` printed "
                         "for this script. Send the analyst its message and run only after their yes.")
    if not checked["code"]:
        reply = broker.send(state_dir(), {"op": "begin", "code": code, "sha": sha})
        if reply is None or not reply["ok"]:
            raise ValueError("Nothing ran: " + (reply["error"] if reply else "the broker is not running, so the code "
                             "it gave is gone: ask the analyst to start it in their own terminal.") +
                             f" Run `{COMMAND} query` again, send the analyst its message, and wait for their yes.")
        approved = reply["run"]
    try:
        record = runner.run(path, fresh, approved)
    finally:
        if approved:
            broker.send(state_dir(), {"op": "end", "run": approved})
    answer_file = path.parent / ANSWER_FILE
    shared = path.parent / standalone.FILE
    drawn, problems, notes = 0, [], []
    if record.get("answer"):
        text = path.read_text(encoding="utf-8")
        title, request = header(text)
        drawn, problems, notes = _write_page(path, record, text)
        shared.write_text(standalone.build(text, title, request, _display(path), record["run"]), encoding="utf-8")
    else:                       # never leave an older run's answer, or its copy, looking like this one's
        answer_file.unlink(missing_ok=True)
        (path.parent / "answer.xlsx").unlink(missing_ok=True)
        shared.unlink(missing_ok=True)
    shown = _display(answer_file) if record.get("answer") else None
    workbook = path.parent / "answer.xlsx"
    how = open_hint() if shown else ""
    if shown and workbook.is_file():
        how += (" For Excel: answer.xlsx in the same folder." + "".join(f" ({n})" for n in notes))
    if record.get("answer"):
        _session.update(state_dir(), stage=3, script=_display(path), state=f"answered (run {record['run']})")
    else:
        _session.update(state_dir(), stage=2, script=_display(path), state=f"run {record['run']} {record['status']}: "
                        "fix the cell the report names, then check again")
    return {"status": record["status"], "record": record,
            "report": runner.report(record, shown, how, drawn, problems, path.parent)}


def page(script: str) -> str:
    """Rebuild answer.html from the last run's record and its CSVs, with the charts page.json asks for now. Reads
    no data source and runs no code: how the answer looks is changed here, never by editing the analysis script."""
    path = Path(script).resolve()
    run_dir = path.parent
    if not (run_dir / "record.json").is_file():
        raise ValueError(f"{_display(path)} has no run yet: `{COMMAND} run` it first.")
    record = json.loads((run_dir / "record.json").read_text(encoding="utf-8"))
    if not record.get("answer"):
        raise ValueError(f"Run {record['run']} of {_display(path)} gave no answer, so there is no page to draw.")
    ran = run_dir / "history" / f"{record['run']:03d}.py"
    drawn, problems, notes = _write_page(path, record, (ran if ran.is_file() else path).read_text(encoding="utf-8"))
    answer_file = run_dir / ANSWER_FILE
    lines = [f"Rebuilt `{_display(answer_file)}` from run {record['run']} "
             f"({drawn} chart{'s' * (drawn != 1)}; nothing was run). {open_hint()}"]
    lines += [f"  ! {p}" for p in problems]
    if not drawn and not problems and record["answer"].get("tables"):
        from . import charts
        lines.append(charts.hint(list(record["answer"]["tables"])))
    return "\n".join(lines)


def _write_page(path: Path, record: dict, text: str) -> tuple[int, list[str], list[str]]:
    """answer.xlsx and answer.html for a run (kit run and kit page share this): how many charts the page drew, and
    page.json's problems and the workbook's notes (a table too long for a sheet)."""
    from . import excel
    title, request = header(text)
    _, notes = excel.write(path.parent, record, title, request, _display(path))
    html, drawn, problems = pages.answer_page(record, path.parent, text, _display(path))
    (path.parent / ANSWER_FILE).write_text(html, encoding="utf-8")
    return drawn, problems, notes


def _display(path: Path) -> str:
    """The script's path from the workspace (what the agent types), else as given."""
    try:
        return str(path.relative_to(runs_dir().parent.resolve()))
    except ValueError:
        return str(path)


def describe(dataset: str | None = None) -> str:
    """The datasets the scripts may query (no argument), one dataset's columns, required filters and meanings, or one
    skill's steps. Documentation only: never data rows."""
    found = connectors.datasets()
    if dataset and dataset not in found and (skill := get_skill(dataset)):
        return render_skill(skill)
    if dataset is None:
        rows = [[name, ds.connector, ds.description] for name, ds in sorted(found.items())]
        return ("Datasets:\n" + (runner.markdown_table(rows, ["Dataset", "Source", "What it holds"]) if rows else "(none)")
                + f"\nDetails: {COMMAND} describe <dataset>")
    if dataset not in found:
        raise ValueError(f"Unknown dataset: {dataset}. Known: {', '.join(sorted(found)) or 'none'}.")
    return connectors.dataset_doc(dataset)


def find(terms: list[str]) -> str:
    """What the analyst's words mean in the data: glossary and documentation matches for each term, and whether to
    use one, ask, or say it is not there (kit/names.py). Documentation only: never data rows."""
    results = names.find(terms, runs_dir().parent)
    asked = names.norm((_session.load(state_dir()) or {}).get("request") or "")
    for r in results:
        if r["verdict"] == "NOT FOUND" and asked and names.norm(r["term"]) not in asked:
            continue            # the agent's own other word for a vague name: not the analyst's, so nothing to settle
        _note(r["term"], r["verdict"], [h["name"] for h in names.distinct(r["hits"])] or r["nearest"],
              r["hits"][0]["how"] if r["hits"] else "")
    text = names.report(results, runner.markdown_table)
    vague = [r["term"] for r in results if r["verdict"] != "USE"]
    return text + ("\n\n" + near.browse(vague, state_dir(), runs_dir().parent, runner.markdown_table) if vague else "")


def _note(term: str, verdict: str, candidates: list[str], how: str) -> None:
    """Record one of the analyst's words and what the kit found (kit/settle.py): `kit new` writes it into the
    script, and `kit check` refuses the script while it is open."""
    settle.record(state_dir(), term, verdict, candidates, how)


def lookup(dataset: str, column: str, terms: list[str], refresh: bool = False, under: str | None = None,
           where: list[str] | None = None) -> str:
    """The values a dimension has in the data, matched against the analyst's words (kit/lookup.py). Reads data (one
    small query the kit writes, names only), so the analyst approves it like a run."""
    node = None
    if under:
        level, sep, value = under.partition("=")
        if not sep or not value.strip():
            raise ValueError(f"--under {under!r}: write <level>=<value>, a level above this column.")
        node = (level.strip(), value.strip())
    def show(*_):
        try:
            return _lookup.report(dataset, column, terms, state_dir(), runner.markdown_table, refresh, node, log=_note, where=where)
        except scan.Look as e:
            return str(e)
    return _asking("lookup", show, [dataset, column, terms, refresh, under, where],
                   f"To see which names {dataset}.{column} holds")


def brief(request: str, extra_names: list[str] | None = None, lookups: list[str] | None = None) -> str:
    """Setup, skills, datasets, the request's names and any lookups in one command (kit/brief.py): one click where
    the host asks for each command."""
    show = lambda *_: _brief.brief(request, extra_names or [], lookups or [], runs_dir(), state_dir(), COMMAND,
                                   runner.markdown_table, describe, skills, log=_note)
    return _asking("brief", show, [request, extra_names, lookups], "To match your words with the names in the data")


def start(request: str, extra_names: list[str] | None = None, lookups: list[str] | None = None,
          skill: str | None = None, profile: bool = False) -> str:
    """The fixed first command of an analysis: opens a session and prints only what this request needs, layer by
    layer (kit/start.py). Again with the same request: adds names or lookups to the same session."""
    show = lambda *_: _start.start(request, extra_names or [], lookups or [], skill, runs_dir(), state_dir(), COMMAND,
                                   runner.markdown_table, log=_note, profile=profile)
    return _asking("start", show, [request, extra_names, lookups, skill, profile],
                   "To see which names and dates the data holds (no amounts)")


def profile(dataset: str, refresh: bool = False, scan: bool = False, where: list[str] | None = None) -> str:
    """A dataset's shape from its small views: members per level and the dates loaded (kit/profile.py). Reads data
    (two small aggregate queries on the views, never the fact table), so the analyst approves it like a lookup."""
    from . import profile as _profile
    if where and not scan:
        raise ValueError("--where goes with --scan: the small views are read whole.")
    show = lambda *_: _profile.report(dataset, _profile.read(dataset, state_dir(), refresh, scan, where),
                                      runner.markdown_table)
    return _asking("profile", show, [dataset, refresh, scan, where],
                   f"To see which names and dates {dataset} holds (no amounts)")


def propose(sql: str, why: str = "") -> dict:
    """`kit query "SELECT ..."`: check one query the agent wrote to look around (kit/query.py) and show it to the
    analyst for a yes. Sends nothing; the same query answered today prints its saved result instead."""
    gate.asked.clear()
    sql = query.clean(sql)
    found = query.problem(sql, state_dir(), look=True)
    if found:
        return {"ok": False, "report": f"CHECK FAILED: this query. Nothing was sent.\n  ! {found}\nFix it and check again."}
    try:
        return {"ok": True, "report": query.report(sql, state_dir(), runner.markdown_table)}
    except gate.Waits:
        return {"ok": True, "report": _waiting("", {"verb": "check", "args": [sql, why]}, why, {sql: query.notes(sql)})}


def _waiting(text: str, again: dict, why: str = "", notes: dict | None = None) -> str:
    """A command's text, with the queries it still needs a yes for at the end."""
    if not gate.asked:
        return text
    notes = notes or {q: query.unlisted(q) for q in gate.asked}
    try:
        return text + gate.message(state_dir(), COMMAND, again, why, notes)
    except ValueError as e:
        return text + f"\n\nQUERY WAITS: nothing was sent.\n  ! {e}" + _broker_steps()


def _asking(verb: str, call, args: list, why: str) -> str:
    """Run a command that may need the kit's own queries: what it can say now, then the queries that wait for a yes."""
    gate.asked.clear()
    try:
        text = call(*args)
    except gate.Waits:
        text = f"{verb.upper()}: nothing was read yet."
    return _waiting(text, {"verb": verb, "args": args}, why)


def approved(plan: str, fresh: bool = False) -> dict:
    """`kit run --plan <code>`: the analyst said yes to what was shown last, the queries of a command (repeated, now allowed
    to send exactly those) or this session's checked script. Returns {"report", "status"}."""
    script = ((_session.load(state_dir()) or {}).get("run") or {}).get("script")
    if script and not (state_dir() / gate.PENDING).is_file():
        return run(str(runs_dir().parent / script), plan, fresh)
    again = gate.use(state_dir(), plan)
    try:
        if again["verb"] == "check":
            text = propose(*again["args"])["report"]
        else:
            text = {"start": start, "brief": brief, "lookup": lookup, "profile": profile}[again["verb"]](*again["args"])
        return {"report": text, "status": "read"}
    finally:
        gate.close(state_dir())


def card(options: list[str]) -> str:
    """The session card a command's output ends with (empty when no session is open)."""
    return _session.card(state_dir(), options)


def status() -> str:
    """Setup and data-source readiness, and the next steps the analyst can pick (kit/status.py)."""
    return _status.report(runs_dir(), state_dir(), COMMAND)


def skills() -> str:
    """The skills a script can start from, one line each."""
    rows = [[s.name, s.description] for s in list_skills()]
    return runner.markdown_table(rows, ["Skill", "What it does"]) if rows else "(no skills)"
