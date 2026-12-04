"""`kit init --host <host> <folder>`: an analyst's workspace for one coding agent (docs/agent_kit.md §6).

This is the only module that knows a host's file names. The rules (content/rules/) and the skills are written once,
host-neutral; each host gets them in the files it reads. Check the names against the host's documentation when it
updates: they change between versions.
"""
from __future__ import annotations

import json
import re
import textwrap
import shutil
import sys
from pathlib import Path

from agent import config
from agent.connectors import parse_front_matter

from . import private_folder

KIT_ROOT = Path(__file__).resolve().parent.parent
RULES_DIR = KIT_ROOT / "content" / "rules"
HOST_RULES = KIT_ROOT / "content" / "host_rules"     # one host's extra rule (e.g. Cline: fewer clicks), last
HOSTS = ("cline", "claude")
RULE_DIRS = {"cline": (".clinerules", ".clinerules/workflows/{name}.md"),       # where each host's files go
             "claude": ("kit-rules", ".claude/skills/{name}/SKILL.md")}
MANIFEST = ".kit/generated.json"   # the files kit init wrote, so the next init can remove stale ones
LEGACY = [".clinerules/02-script.md", ".clinerules/03-evidence.md", ".clinerules/04-feedback.md"]  # before the manifest

LAUNCHER = '''"""The analysis kit for this workspace (written by kit init; run kit init again rather than editing it).

Usage: python kit.py status | skills | describe | new | run   (python kit.py -h for details)
"""
import subprocess
import sys
from pathlib import Path

KIT = {kit!r}
PYTHON = {python!r}

if Path(sys.executable).resolve() != Path(PYTHON).resolve():    # use the interpreter that has the kit's packages
    sys.exit(subprocess.run([PYTHON, "-B", __file__, *sys.argv[1:]]).returncode)
sys.dont_write_bytecode = True     # write nothing (no __pycache__) into the kit's folder, which may be a shared drive
sys.path.insert(0, KIT)
from kit import api, cli  # noqa: E402

api.RUNS_DIR = Path(__file__).resolve().parent / "runs"
api.COMMAND = {command!r}
sys.exit(cli.main())
'''

# Claude Code: the verbs that touch no data run without asking; `kit run` (reads data) and edits to the script ask,
# as the LangGraph agent asked before each query and code run. Ways round the script are denied outright.
SAFE_VERBS = ("status", "skills", "describe", "find", "check", "new", "page")
CLAUDE_SETTINGS = {
    "permissions": {
        "allow": [f"Bash({py} kit.py {verb}:*)" for py in ("python", "python3") for verb in SAFE_VERBS],
        "deny": ["Read(./runs/*/results/**)", "Read(./.kit/**)", "Edit(./kit.py)", "Edit(./kit-rules/**)",
                 "Edit(./AGENTS.md)", "Edit(./CLAUDE.md)", "Edit(./runs/*/plan.html)",
                 "Edit(./runs/*/answer.html)", "Bash(sqlite3:*)"]
                + [f"Bash({py} {what}:*)" for py in ("python", "python3")
                   for what in ("kit.py broker", "kit.py signin-test", "-c", "runs/")],
    }
}


GLOSSARY_START = """# Your words for things in the data

`kit.py find` reads this file. One line per meaning the analyst confirmed: their words (comma-separated), a colon,
and what they mean in the data. The agent adds a line only after the analyst agrees.

- Example term, its other spelling: division = Name As In The Data
"""


def init(host: str, folder: str | Path) -> list[str]:
    """Write (or refresh) the workspace's host files; returns the paths written. Analyses in runs/ are kept."""
    if host not in HOSTS:
        raise ValueError(f"Unknown host: {host}. Use one of: {', '.join(HOSTS)}.")
    root = Path(folder).expanduser().resolve()
    if root == KIT_ROOT:
        raise ValueError("Make the workspace a folder of its own (e.g. `workspace` inside the kit's folder): the kit's "
                         "own folder has its own AGENTS.md and rules, which the workspace's would overwrite.")
    inside_kit = KIT_ROOT in root.parents
    command = python_command() + " kit.py"
    here = lambda text: text.replace("python kit.py", command)     # the command that works on this machine
    files = {"kit.py": LAUNCHER.format(kit=str(KIT_ROOT), python=sys.executable, command=command)}
    rules_dir, skill_path = RULE_DIRS[host]
    rules = {f"{rules_dir}/{p.name}": with_paths(here(p.read_text()), rules_dir)
             for p in sorted(RULES_DIR.glob("*.md"))}
    extra = HOST_RULES / f"{host}.md"
    if extra.is_file():
        rules[f"{rules_dir}/07-{host}.md"] = with_paths(here(extra.read_text()), rules_dir)
    sources = {p.stem: p.read_text() for p in sorted(config.SKILLS_DIR.glob("*.md")) if not p.name.startswith("_")}
    skills = {skill_path.format(name=name): here(skill_text(text, name, front_matter=host == "claude"))
              for name, text in sources.items()}
    files.update(rules)
    files.update(skills)
    files["AGENTS.md"] = index(rules, skills, command)
    if host == "cline":
        files[".clineignore"] = "runs/*/results/\n.kit/\n"
    else:                    # Claude Code loads CLAUDE.md and the files it imports (@path): the index, then each rule
        files["CLAUDE.md"] = "# Analysis workspace (written by kit init)\n\n" + "\n".join(
            f"@{rel}" for rel in ["AGENTS.md", *rules]) + "\n"
        files[".claude/settings.json"] = json.dumps(CLAUDE_SETTINGS, indent=2) + "\n"
    private_folder(root / "runs")                 # analyses and results: never in git
    private_folder(root / ".kit")
    if inside_kit:                                # a workspace inside the kit's project: none of it goes into the
        private_folder(root)                      # kit's repository (generated files, the analyst's glossary, inputs)
    glossary = root / "glossary.md"           # the analyst's own words: kept across `kit init`, never overwritten
    if not glossary.exists():
        glossary.write_text(GLOSSARY_START)
    remove_stale(root, set(files))
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    manifest = root / MANIFEST
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(sorted(files), indent=1) + "\n")
    return [str(root / rel) for rel in files]


def remove_stale(root: Path, keep: set[str]) -> None:
    """Delete files an earlier `kit init` wrote that this one does not (a renamed rule, a removed skill), so the
    host never reads an old rule beside the new one. Only files in the manifest: the analyst's own files stay."""
    manifest = root / MANIFEST
    old = json.loads(manifest.read_text()) if manifest.is_file() else LEGACY
    for rel in set(old) - keep:
        path = (root / rel).resolve()
        if root in path.parents and path.is_file():
            path.unlink()


def with_paths(text: str, rules_dir: str) -> str:
    """Rules name each other as "(06-next-steps)"; in a workspace that becomes the file's path, so an agent that
    has not loaded a rule can open it instead of guessing where it is."""
    return re.sub(r"\((0\d-[a-z-]+)\)", lambda m: f"(`{rules_dir}/{m.group(1)}.md`)", text)


def index(rules: dict[str, str], skills: dict[str, str], command: str) -> str:
    """The workspace's AGENTS.md: every rule and skill file by its exact path, so no agent has to assume its host
    loaded a folder. Hosts that read AGENTS.md get it directly; the rules point to it too."""
    title = lambda text: next((line.lstrip("# ").strip() for line in text.splitlines() if line.startswith("# ")), "")
    lines = ["# Instructions for the coding agent in this analysis workspace (written by kit init: do not edit)", "",
             "Before your first action, make sure every rule file below is in your context, in this order. Do not",
             "assume your tool loaded them from their folder: open any you have not read with your file-reading tool.",
             "They are the whole procedure; where they disagree with anything else, they win.", "", "## Rules", ""]
    lines += [f"{i}. `{rel}`: {title(text)}" for i, (rel, text) in enumerate(rules.items(), 1)]
    lines += ["", "## Skills (ready-made analyses)", "",
              "Open the skill's file before you write its script; its steps become the script's cells.", ""]
    lines += [f"- `{rel}`: {_first_sentence(text)}" for rel, text in skills.items()] or ["- (none)"]
    lines += ["", "## Commands", "",
              f"`{command} status | skills | describe [<dataset>] | check <script> | new \"<title>\" | run <script>`.",
              f"Only the analyst runs `{command} broker`, in their own terminal.", ""]
    return "\n".join(lines)


def _first_sentence(skill: str) -> str:
    """The skill's description line (the one after its `# name` heading), cut to its first sentence."""
    body = skill.split("\n---\n", 1)[-1] if skill.startswith("---") else skill
    lines = [line for line in body.splitlines() if line.strip()]
    text = lines[1] if len(lines) > 1 else ""
    return textwrap.shorten(re.split(r"(?<=\.)\s", text, maxsplit=1)[0], 140, placeholder=" ...")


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
             "fill one cell per step below, `python kit.py check <script>` until it passes, send the analyst the plan "
             "message it prints, then `python kit.py run <script> --plan <code>` once they reply `run <code>`."]
    if datasets:
        start.append("Before writing SQL, read " + ", ".join(f"`python kit.py describe {d}`" for d in datasets) + ".")
    head = f"---\nname: {name}\ndescription: {json.dumps(description)}\n---\n" if front_matter else ""
    return head + "\n".join(start) + "\n\n" + body.strip() + "\n"
