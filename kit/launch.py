"""Run the kit for the folder a coding agent has open, setting the folder up first when it is not a workspace yet.

Why: the analyst should not have to run `kit init` before the agent can work. The host's global rule (written
once by `kit install --host <host>`) tells the agent, in a folder with no kit.py, to call `kit_here.py` at the kit's
root with the analyst's question; this writes the workspace (what `kit init` writes), then runs the verb as the
workspace's own `kit.py` would. From then on the folder's card and its `kit.py` carry the short command.
"""
from __future__ import annotations

import sys
from pathlib import Path

from . import api, cli, hosts


def here(argv: list[str]) -> int:
    """`kit_here.py [--host HOST] <verb> ...` for the current folder (kit_here.py has already switched to the
    kit's interpreter)."""
    host = "cline"
    if argv[:1] == ["--host"] and len(argv) > 1:
        host, argv = argv[1], argv[2:]
    root = Path.cwd().resolve()
    if root == Path.home().resolve():
        print("kit: open a folder for your analyses in the editor first (File > Open Folder), not your home "
              "folder: the kit keeps its files in the folder that is open.", file=sys.stderr)
        return 2
    if not (root / "kit.py").is_file():
        try:
            hosts.init(host, root)
        except ValueError as e:
            print(f"kit: {e}", file=sys.stderr)
            return 2
        print(f"Set up this folder for the analysis kit ({host}): the card, rules and kit.py written; analyses go "
              f"to runs/. From now on: {hosts.python_command()} kit.py <verb>.\n")
    api.RUNS_DIR = root / "runs"
    api.COMMAND = hosts.python_command() + " kit.py"
    return cli.main(argv)
