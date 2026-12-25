"""`python -m kit <verb>`: the command line over kit.api, printing plain text for the coding agent to read."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from agent import datalake

from . import api, broker, commands, hosts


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
    p.add_argument("--profile", action=argparse.BooleanOptionalAction, default=True, help="the datasets' names and dates "
                   "from their small views (shows the analyst the queries first; kept a day)")
    p = verbs.add_parser("profile", help="a dataset's levels and dates loaded, from its small views (reads data)")
    p.add_argument("dataset")
    p.add_argument("--refresh", action="store_true", help="read again instead of the copy kept for a day")
    p.add_argument("--scan", action="store_true", help="where the dataset names no small view, read the dataset "
                   "itself once within its required filters (one aggregate pass; the analyst agrees first)")
    p.add_argument("--where", nargs="+", default=[], metavar="COLUMN=VALUE", help="with --scan: a required filter that has no default")
    p = verbs.add_parser("new", help="start an analysis script")
    p.add_argument("title")
    p.add_argument("--request", default="", help="the request, as the user wrote it")
    p = verbs.add_parser("query", aliases=["check"], help="check one query, or a script, and print it for the analyst's "
                         "yes; sends nothing")
    p.add_argument("script", metavar="SQL_OR_SCRIPT", help='the query itself, "SELECT ..." in the source\'s own SQL dialect, a '
                   ".sql file, or a script")
    p.add_argument("--answer", metavar="TITLE", help="this query answers the question: its title, with the unit")
    p.add_argument("--name", nargs="+", action="extend", default=[], metavar="WORD=NAME",
                   help="with --answer: what the analyst chose for an open word")
    p.add_argument("--why", default="", help="for a query to look around with: what it is for, in one line")
    p = verbs.add_parser("run", help="after the analyst's yes: run the script, or send the queries shown last")
    p.add_argument("script", nargs="?", help="only to run another script than the one shown last")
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
            return _say(commands.start(args.request, args.names, args.lookup, args.skill, args.profile))
        if args.verb == "profile":
            print(api.profile(args.dataset, args.refresh, args.scan, args.where) + api.card([]))
            return 0
        if args.verb == "new":
            return _say(commands.new(args.title, args.request))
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
        if args.verb in ("query", "check"):
            return _say(commands.query(args.script, args.answer, args.name, args.why))
        return _say(commands.run(args.plan, args.script, args.fresh))
    except (ValueError, FileNotFoundError, datalake.LakeError) as e:
        print(f"kit {args.verb}: {e}", file=sys.stderr)
        return 2


def _say(out: dict) -> int:
    print(out["text"])
    return 0 if out["ok"] else 1


# An agent opened on the kit's own folder reads the maintainers' AGENTS.md, not the workspace's rule: say so at once.
NOT_A_WORKSPACE = ("NOTE: this is the kit's own folder, not an analysis workspace, so the working rule for analyses is not "
                   "loaded here. For an analysis, tell the analyst to open their workspace folder itself in the editor and "
                   "ask there (`python -m kit init --host <host> <folder>` makes one). Go on here only to test the kit.")

if __name__ == "__main__":
    sys.exit(main())
