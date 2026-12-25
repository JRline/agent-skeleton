"""`python -m kit <verb>`: the command line over kit.api, printing plain text for the coding agent to read."""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from agent import datalake

from . import api, broker, hosts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kit", description="Analysis scripts: start, check and run them.")
    verbs = parser.add_subparsers(dest="verb", required=True)
    p = verbs.add_parser("start", help="the first command of every analysis: a session and what the request needs")
    p.add_argument("request", help="the analyst's request, as they wrote it")
    p.add_argument("--names", nargs="*", default=[], help="names in the request to check (capitalised words and "
                   "glossary words are found anyway)")
    p.add_argument("--lookup", nargs="*", default=[], metavar="DATASET.COLUMN[@LEVEL=VALUE][=WORD,WORD]",
                   help="dimension values to read from the data (names only)")
    p.add_argument("--skill", help="the skill to use, when the analyst picked one")
    p.add_argument("--profile", action="store_true", help="also the datasets' names and dates from their small views "
                   "(shows the analyst the queries first; kept a day)")
    p = verbs.add_parser("profile", help="a dataset's levels and dates loaded, from its small views (reads data)")
    p.add_argument("dataset")
    p.add_argument("--refresh", action="store_true", help="read again instead of the copy kept for a day")
    p.add_argument("--scan", action="store_true", help="where the dataset names no small view, read the dataset "
                   "itself once within its required filters (one aggregate pass; the analyst agrees first)")
    p.add_argument("--where", nargs="+", default=[], metavar="COLUMN=VALUE", help="with --scan: a required filter that has no default")
    p = verbs.add_parser("new", help="start an analysis script")
    p.add_argument("title")
    p.add_argument("--skill", help="skill whose steps become the script's cells")
    p.add_argument("--request", default="", help="the request, as the user wrote it")
    p = verbs.add_parser("check", help="check a script, or one query to look around with, and print it for the "
                         "analyst's yes; sends nothing")
    p.add_argument("script", metavar="SCRIPT_OR_SQL", help='the script, a .sql file, or the query itself: "SELECT ..." in the '
                   "source's own SQL dialect")
    p.add_argument("--why", default="", help="for a query: what it is for, in one line the analyst reads")
    p = verbs.add_parser("run", help="after the analyst's yes: run the script, or send the queries shown last")
    p.add_argument("script", nargs="?", help="the script; left out for queries outside a script")
    p.add_argument("--plan", help="the code printed with the message the analyst said yes to")
    p.add_argument("--fresh", action="store_true", help="send every query again instead of reusing the saved "
                   "results of earlier steps (e.g. the final run, on today's data)")
    p = verbs.add_parser("page", help="redraw answer.html from the last run and page.json (charts); runs nothing")
    p.add_argument("script")
    p = verbs.add_parser("find", help="what the analyst's words mean in the data (glossaries and documentation)")
    p.add_argument("terms", nargs="+", help='each name as the analyst wrote it, e.g. "Markets" "CIB" "Europe"')
    p = verbs.add_parser("brief", help="setup, skills, datasets, the request's names and lookups in one command")
    p.add_argument("request", help="the analyst's request, as they wrote it")
    p.add_argument("--names", nargs="*", default=[], help="names in the request to check (capitalised words and "
                   "glossary words are found anyway)")
    p.add_argument("--lookup", nargs="*", default=[], metavar="DATASET.COLUMN[@LEVEL=VALUE][=WORD,WORD]",
                   help="dimension values to read from the data (names only)")
    p = verbs.add_parser("lookup", help="the values a dimension has in the data, matched against words (reads data)")
    p.add_argument("dataset")
    p.add_argument("column", help="a dimension column (kit.py describe <dataset> lists them)")
    p.add_argument("terms", nargs="*", help="the analyst's words; none lists the values")
    p.add_argument("--refresh", action="store_true", help="read again instead of the copy kept for a day")
    p.add_argument("--under", help="LEVEL=VALUE: only the block under this known node")
    p.add_argument("--where", nargs="+", default=[], metavar="COLUMN=VALUE", help="a required filter that has no default")
    p = verbs.add_parser("describe", help="list the datasets, or explain one")
    p.add_argument("dataset", nargs="?")
    verbs.add_parser("status", help="check the setup and data sources, and list the next steps to offer")
    verbs.add_parser("skills", help="list the skills a script can start from")
    verbs.add_parser("broker", help="(the analyst, in their own terminal) sign in and serve kit run's queries")
    verbs.add_parser("signin-test", help="(the analyst, in their own terminal) find the login form the driver accepts")
    p = verbs.add_parser("install", help="write the host's global rule: any folder the agent opens sets itself up "
                         "on its first question")
    p.add_argument("--host", required=True, choices=hosts.HOSTS)
    p.add_argument("--to", help="the host's global rules folder (default for Cline: Documents/Cline/Rules)")
    p = verbs.add_parser("init", help="make (or refresh) an analyst's workspace for a coding agent")
    p.add_argument("--host", required=True, choices=hosts.HOSTS)
    p.add_argument("folder")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):    # a console or pipe in a legacy code page (cp932 on a Japanese
        if hasattr(stream, "reconfigure"):      # Windows) cannot show every character: show "?" rather than fail
            stream.reconfigure(errors="replace")
    try:
        if args.verb == "start":
            if api.COMMAND == api.KIT_COMMAND:
                print(NOT_A_WORKSPACE + "\n")
            print(api.start(args.request, args.names, args.lookup, args.skill, args.profile))
            return 0
        if args.verb == "profile":
            print(api.profile(args.dataset, args.refresh, args.scan, args.where) + api.card([]))
            return 0
        if args.verb == "new":
            out = api.new(args.title, args.skill, args.request, need_session=True)
            script = _short(out["script"])
            print(f"Created {script}\nFill in its cells, then: {api.COMMAND} check {script}\n\n"
                  f"{SCRIPT_RULES}\n\nIts text (no need to open it before editing):\n\n"
                  f"{Path(out['script']).read_text(encoding='utf-8')}" + api.card([]))
            return 0
        if args.verb in ("describe", "skills", "status"):
            print(api.describe(args.dataset) if args.verb == "describe" else
                  api.skills() if args.verb == "skills" else api.status())
            return 0
        if args.verb == "broker":
            api.start_broker()
            return 0
        if args.verb == "signin-test":
            from agent import connectors
            broker.signin_test(datalake.needs_login() or list(connectors.enabled()))
            return 0
        if args.verb == "install":
            path = hosts.install(args.host, args.to)
            print(f"Wrote {path}. Open any folder, start a new conversation and ask a question about data.")
            return 0
        if args.verb == "init":
            written = hosts.init(args.host, args.folder)
            print(f"Workspace ready for {args.host}: {args.folder}\n" + "\n".join(f"  {w}" for w in written)
                  + f"\n\nNext: open this folder itself in your editor (not a folder above it), or the agent does not "
                  f"load its rule:\n  {Path(args.folder).expanduser().resolve()}\nThen check that the agent lists "
                  f"{hosts.CARD[args.host]} among its rules, and start a new conversation.")
            return 0
        if args.verb == "brief":
            print(api.brief(args.request, args.names, args.lookup))
            return 0
        if args.verb == "lookup":
            print(api.lookup(args.dataset, args.column, args.terms, args.refresh, args.under, args.where) + api.card([]))
            return 0
        if args.verb == "find":
            print(api.find(args.terms))
            return 0
        if args.verb == "page":
            print(api.page(args.script))
            return 0
        if args.verb == "check":
            sql = _query(args.script)
            out = api.propose(sql, args.why) if sql else api.check(args.script)
            print(out["report"] + api.card([]))
            return 0 if out["ok"] else 1
        if not args.script:
            if not args.plan:
                raise ValueError("give the script, or `--plan <code>` for the queries the analyst just approved.")
            print(api.approved(args.plan) + api.card([]))
            return 0
        out = api.run(args.script, args.plan, args.fresh)
        print(out["report"] + api.card(AFTER_ANSWER if out["status"] == "answered" else []))
        return 0 if out["status"] in ("ran", "answered") else 1
    except (ValueError, FileNotFoundError, datalake.LakeError) as e:
        print(f"kit {args.verb}: {e}", file=sys.stderr)
        return 2


# The stage rules arrive with the command that starts the stage, not all at once at the beginning: the agent reads
# them right before it needs them (docs/agent_kit.md §5).
SCRIPT_RULES = """RULES FOR THE SCRIPT:
- Edit the cells in place in ONE edit; keep the docstring, `# %% Setup` and the cell titles as written.
- Every Step cell holds code: a step that settles parameters writes them as variables (start = "2025-12-30");
  comments alone do not count. Record agreed dates in the docstring as `Dates: ... (approved by the analyst)`.
- Data only through run_sql("SELECT ...", source="<connector>") and read_input("<file>"); source is the connector
  `start` shows beside the dataset, never the dataset. pandas and numpy only, imported in the first Step cell that
  uses them (never in Setup); no files, no other imports, no network.
- Write each query inside its call, run_sql("...") or run_sql(f"... {value} ..."), never sql = "..." first:
  the analyst approves it as written. A {value} is a number, a date or a name, never a column or a condition.
- Filter on the exact names in the docstring's Names lines; never LIKE, ILIKE, regular expressions or LOWER(...).
- Query at the level the question needs: GROUP BY that level, every required filter, only the dates needed. Over
  50,000 rows only for a large extract the analyst asked for and confirmed: the docstring line
  `Large extract: up to N rows (<their reason>)` (at most 1,000,000), shown with the queries for their yes.
- Every SELECT, subqueries too, filters the dataset's required columns (`start` listed them: e.g. partition_key).
- Dates: write the profile's dates as literals (as_of_date IN ('2025-12-30', '2026-03-26')); never MIN/MAX of the
  date column, which scans the whole table.
- The Answer cell holds only answer("text with {variable} fields", tables={"Title": a_dataframe}): a plain
  string (never an f-string), each table a DataFrame computed in a Step cell.
- Every number in the answer comes from a result: no arithmetic of your own. The answer text states the headline
  figures (totals, changes, the largest items) as {variable} fields; the charts and tables add detail to it.
- For Excel: the run writes answer.xlsx beside answer.html (every answer table, one sheet each); never write
  files yourself.
- A chart is not code: write page.json beside the script ({"charts": [{"table": "<answer table title>", "kind":
  "line|bar|barh|pie", "x": "<column>"}]}; "stacked": true on bar/barh); the run draws it on answer.html. Pick
  the kind the analysis needs (or the analyst asks for): line for dates, bar/barh for categories, pie for shares of
  one total (at most 8 slices). Never draw one yourself.
- Then check once; fix every problem it lists in one edit and check again."""

# An agent opened on the kit's own folder reads the maintainers' AGENTS.md, not the workspace's rule: say so at once.
NOT_A_WORKSPACE = ("NOTE: this is the kit's own folder, not an analysis workspace, so the working rule for analyses is not "
                   "loaded here. For an analysis, tell the analyst to open their workspace folder itself in the editor and "
                   "ask there (`python -m kit init --host <host> <folder>` makes one). Go on here only to test the kit.")

AFTER_ANSWER = ["<a drill-down into the biggest item the answer names> (recommended)",
                "The same analysis for other dates or another slice",
                "How a number was made (its step and query)",
                "A new question (a new task: this one holds this analysis)",
                "Done"]


def _query(text: str) -> str | None:
    """The SQL when `check` was given a query (or a .sql file), None when it was given a script."""
    if text.lower().endswith(".sql") and Path(text).is_file():
        return Path(text).read_text(encoding="utf-8-sig")
    return None if text.lower().endswith(".py") or not re.match(r"\s*(\(|--|/\*|select\b|with\b)", text, re.I) else text


def _short(path: str) -> str:
    """The path relative to the current folder when it is inside it: shorter for the agent to repeat."""
    try:
        return str(Path(path).relative_to(Path.cwd()))
    except ValueError:
        return path


if __name__ == "__main__":
    sys.exit(main())
