"""The analysis kit: an analysis is one Python script; the kit checks it, runs it in the sandbox and records it
(docs/agent_kit.md). Host-independent: nothing here knows which coding agent (Cline, Claude Code, Copilot) edits
the script. Layers: script.py (what a script calls), runner.py (kit run), api.py (one function per verb), cli.py.
"""
