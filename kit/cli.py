"""`python -m kit <verb>`: the command line over kit.api, printing plain text for the coding agent to read."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import api, broker, hosts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kit", description="Analysis scripts: start, check and run them.")
    verbs = parser.add_subparsers(dest="verb", required=True)
    p = verbs.add_parser("new", help="start an analysis script")
    p.add_argument("title")
    p.add_argument("--skill", help="skill whose steps become the script's cells")
    p.add_argument("--request", default="", help="the request, as the user wrote it")
    p = verbs.add_parser("check", help="check a script without running it, and list the queries a run would send")
    p.add_argument("script")
    p = verbs.add_parser("run", help="run a script that passed its check (the analyst approves), then print its report")
    p.add_argument("script")
    p.add_argument("--plan", help="the plan code from `check`, as the analyst sent it back to approve the run")
    p = verbs.add_parser("describe", help="list the datasets, or explain one")
    p.add_argument("dataset", nargs="?")
    verbs.add_parser("status", help="check the setup and data sources, and list the next steps to offer")
    verbs.add_parser("skills", help="list the skills a script can start from")
    verbs.add_parser("broker", help="(the analyst, in their own terminal) sign in and serve kit run's queries")
    verbs.add_parser("signin-test", help="(the analyst, in their own terminal) find the login form the driver accepts")
    p = verbs.add_parser("init", help="make (or refresh) an analyst's workspace for a coding agent")
    p.add_argument("--host", required=True, choices=hosts.HOSTS)
    p.add_argument("folder")
    args = parser.parse_args(argv)
    try:
        if args.verb == "new":
            out = api.new(args.title, args.skill, args.request)
            script = _short(out["script"])
            print(f"Created {script}\nFill in its cells, then: {api.COMMAND} check {script}")
            return 0
        if args.verb in ("describe", "skills", "status"):
            print(api.describe(args.dataset) if args.verb == "describe" else
                  api.skills() if args.verb == "skills" else api.status())
            return 0
        if args.verb == "broker":
            api.start_broker()
            return 0
        if args.verb == "signin-test":
            from agent import connectors, datalake
            broker.signin_test(datalake.needs_login() or list(connectors.enabled()))
            return 0
        if args.verb == "init":
            written = hosts.init(args.host, args.folder)
            print(f"Workspace ready for {args.host}: {args.folder}\n" + "\n".join(f"  {w}" for w in written))
            return 0
        if args.verb == "check":
            out = api.check(args.script)
            print(out["report"])
            return 0 if out["ok"] else 1
        out = api.run(args.script, args.plan)
        print(out["report"])
        return 0 if out["status"] in ("ran", "answered") else 1
    except (ValueError, FileNotFoundError) as e:
        print(f"kit {args.verb}: {e}", file=sys.stderr)
        return 2


def _short(path: str) -> str:
    """The path relative to the current folder when it is inside it: shorter for the agent to repeat."""
    try:
        return str(Path(path).relative_to(Path.cwd()))
    except ValueError:
        return path


if __name__ == "__main__":
    sys.exit(main())
