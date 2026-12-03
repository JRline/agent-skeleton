"""`kit init --host <host> <folder>`: an analyst's workspace for one coding agent (docs/agent_kit.md §6).

This is the only module that knows a host's file names. The rules (content/rules/) and the skills are written once,
host-neutral; each host gets them in the files it reads. Check the names against the host's documentation when it
updates: they change between versions.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

from agent import config
from agent.connectors import parse_front_matter

KIT_ROOT = Path(__file__).resolve().parent.parent
RULES_DIR = KIT_ROOT / "content" / "rules"
HOSTS = ("cline", "claude")

LAUNCHER = '''"""The analysis kit for this workspace (written by kit init; run kit init again rather than editing it).

Usage: python kit.py new | run | describe | skills   (python kit.py -h for details)
"""
import subprocess
import sys
from pathlib import Path

KIT = {kit!r}
PYTHON = {python!r}

if Path(sys.executable).resolve() != Path(PYTHON).resolve():    # use the interpreter that has the kit's packages
    sys.exit(subprocess.run([PYTHON, __file__, *sys.argv[1:]]).returncode)
sys.path.insert(0, KIT)
from kit import api, cli  # noqa: E402

api.RUNS_DIR = Path(__file__).resolve().parent / "runs"
api.COMMAND = {command!r}
sys.exit(cli.main())
'''

# Claude Code: the kit's own verbs need no approval (they are checked and sandboxed); edits to the script still do.
CLAUDE_SETTINGS = {
    "permissions": {
        "allow": [f"Bash({py} kit.py {verb}:*)" for py in ("python", "python3")
                  for verb in ("run", "describe", "skills", "new")],
        "deny": ["Read(./runs/*/results/**)", "Read(./.kit/**)", "Edit(./kit.py)"]
                + [f"Bash({py} kit.py broker:*)" for py in ("python", "python3")],
    }
}


def init(host: str, folder: str | Path) -> list[str]:
    """Write (or refresh) the workspace's host files; returns the paths written. Analyses in runs/ are kept."""
    if host not in HOSTS:
        raise ValueError(f"Unknown host: {host}. Use one of: {', '.join(HOSTS)}.")
    root = Path(folder).expanduser().resolve()
    if root == KIT_ROOT or KIT_ROOT in root.parents:
        raise ValueError("Make the workspace outside the kit's own folder, so its rules don't mix with the kit's.")
    command = python_command() + " kit.py"
    here = lambda text: text.replace("python kit.py", command)     # the command that works on this machine
    files = {"kit.py": LAUNCHER.format(kit=str(KIT_ROOT), python=sys.executable, command=command)}
    rules = {p.name: here(p.read_text()) for p in sorted(RULES_DIR.glob("*.md"))}
    skills = {p.stem: p.read_text() for p in sorted(config.SKILLS_DIR.glob("*.md")) if not p.name.startswith("_")}
    if host == "cline":
        files.update({f".clinerules/{name}": text for name, text in rules.items()})
        files.update({f".clinerules/workflows/{name}.md": here(skill_text(text, name)) for name, text in skills.items()})
        files[".clineignore"] = "runs/*/results/\n.kit/\n"
    else:
        files["CLAUDE.md"] = "\n".join(rules.values())
        files.update({f".claude/skills/{name}/SKILL.md": here(skill_text(text, name, front_matter=True))
                      for name, text in skills.items()})
        files[".claude/settings.json"] = json.dumps(CLAUDE_SETTINGS, indent=2) + "\n"
    (root / "runs").mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return [str(root / rel) for rel in files]


def python_command() -> str:
    """`python` where it exists, else `python3` (macOS has only python3): the launcher then switches to the
    kit's own interpreter, so any Python 3 on the PATH will do."""
    return "python" if shutil.which("python") else "python3"


def skill_text(source: str, name: str, front_matter: bool = False) -> str:
    """A skill as a host reads it: how to start the script, then the skill's own sections unchanged.
    Hosts pick skills by `description`, so `when_to_use` is folded into it."""
    meta, body = parse_front_matter(source)
    description = " ".join(x for x in (meta.get("description", ""), meta.get("when_to_use", "")) if x)
    datasets = [d.strip() for d in meta.get("datasets", "").split(",") if d.strip()]
    start = [f"# {name}", "", description, "",
             f'Start with `python kit.py new "<short title>" --skill {name} --request "<the analyst\'s words>"`, '
             "fill one cell per step below, then `python kit.py run <script>` until it answers."]
    if datasets:
        start.append("Before writing SQL, read " + ", ".join(f"`python kit.py describe {d}`" for d in datasets) + ".")
    head = f"---\nname: {name}\ndescription: {json.dumps(description)}\n---\n" if front_matter else ""
    return head + "\n".join(start) + "\n\n" + body.strip() + "\n"
