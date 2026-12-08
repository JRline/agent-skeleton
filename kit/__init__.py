"""The analysis kit: an analysis is one Python script; the kit checks it, runs it in the sandbox and records it
(docs/agent_kit.md). Host-independent: nothing here knows which coding agent (Cline, Claude Code, Copilot) edits
the script. Layers: script.py (what a script calls), runner.py (kit run), api.py (one function per verb), cli.py.
"""
from pathlib import Path


def private_folder(folder: Path) -> Path:
    """Make a folder the kit owns (runs/, .kit/) with a `.gitignore` of `*` inside it, so whatever git repository
    the project is in never takes up analyses, results or the kit's state, without editing the project's own
    .gitignore. Returns the folder."""
    folder.mkdir(parents=True, exist_ok=True)
    ignore = folder / ".gitignore"
    if not ignore.exists():
        ignore.write_text("# Written by the analysis kit: nothing in this folder goes into git.\n*\n", encoding="utf-8")
    return folder
