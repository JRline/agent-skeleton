"""`kit init --host <host> <folder>`: an analyst's workspace for one coding agent (docs/agent_kit.md §6).

This is the only module that knows a host's file names. The card (content/card.md), the rules (content/rules/) and
the skills are written once, host-neutral, and every host gets the same layout: the card, loaded every turn; the
full rules in kit-rules/ for reference; AGENTS.md (the index) and kit.py. Only where the card is loaded from and a
few host files differ. Check the names against the host's documentation when it updates: they change between
versions.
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
CARD_SOURCE = KIT_ROOT / "content" / "card.md"
HOSTS = ("cline", "claude")
RULES = "kit-rules"                 # the full rules, for reference: the card sends the agent there for rare cases
# The card is the one rule file loaded every turn: short, because a host may ask a click per file read and a small
# model's context is small. Each stage's details arrive in the output of the command that starts it.
CARD = {"cline": ".clinerules/00-kit.md",          # Cline loads every file in .clinerules/
        "claude": f"{RULES}/00-kit.md"}            # Claude Code: imported by CLAUDE.md
SKILLS = {"claude": ".claude/skills/{name}/SKILL.md"}   # hosts that pick skills themselves; `start` prints the skill
GLOBAL_RULES = {"cline": Path.home() / "Documents" / "Cline" / "Rules"}   # a host's rules for every folder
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

# Claude Code: the verbs that touch no data run without asking; those that read data, and every edit in runs/, ask in
# every permission mode (an "ask" rule outranks an allow rule, auto mode and accepting edits). Ways round the script are
# denied outright. The rules match the command as the agent types it, so they cover each way to call Python in both
# shells; they catch slips, not intent: the broker's approval (kit/approval.py) is what cannot be talked round.
SAFE_VERBS = ("status", "skills", "describe", "find", "check", "new", "page")
DATA_VERBS = ("run", "lookup", "profile", "start", "brief")       # start and brief read data with --lookup/--profile
SHELLS, PYTHONS = ("Bash", "PowerShell"), ("python", "python3", "py")


def _commands(*what: str) -> list[str]:
    return [f"{shell}({py} {w}:*)" for shell in SHELLS for py in PYTHONS for w in what]


CLAUDE_SETTINGS = {
    "permissions": {
        "allow": _commands(*(f"kit.py {verb}" for verb in SAFE_VERBS)),
        "ask": _commands(*(f"kit.py {verb}" for verb in DATA_VERBS)) + ["Edit(./runs/**)"],
        "deny": ["Read(./runs/*/results/**)", "Read(./.kit/**)", "Edit(./.kit/**)", "Edit(./.claude/**)",
                 "Edit(./kit.py)", "Edit(./kit-rules/**)", "Edit(./AGENTS.md)", "Edit(./CLAUDE.md)",
                 "Edit(./runs/*/plan.html)", "Edit(./runs/*/answer.html)", "Edit(./runs/*/checked.json)"]
                + [f"{shell}(sqlite3:*)" for shell in SHELLS]
                + _commands("kit.py broker", "kit.py signin-test", "-c", "runs/"),
        "disableAutoMode": "disable",                  # a person approves, not a classifier
        "disableBypassPermissionsMode": "disable",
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
    rules = {f"{RULES}/{p.name}": with_paths(here(p.read_text(encoding="utf-8")), RULES)
             for p in sorted(RULES_DIR.glob("*.md"))}
    card = CARD[host]
    files.update(rules)
    files[card] = with_paths(here(CARD_SOURCE.read_text(encoding="utf-8")), RULES)
    skills = {}
    if host in SKILLS:
        skills = {SKILLS[host].format(name=p.stem):
                  here(skill_text(p.read_text(encoding="utf-8"), p.stem, front_matter=True))
                  for p in sorted(config.SKILLS_DIR.glob("*.md")) if not p.name.startswith("_")}
        files.update(skills)
    files["AGENTS.md"] = index(rules, skills, command, card)
    if host == "cline":
        files[".clineignore"] = "runs/*/results/\n.kit/\n"
    else:                    # Claude Code loads CLAUDE.md and the files it imports (@path): the index and the card
        files["CLAUDE.md"] = "# Analysis workspace (written by kit init)\n\n@AGENTS.md\n@" + card + "\n"
        files[".claude/settings.json"] = json.dumps(CLAUDE_SETTINGS, indent=2) + "\n"
    private_folder(root / "runs")                 # analyses and results: never in git
    private_folder(root / ".kit")
    if inside_kit:                                # a workspace inside the kit's project: none of it goes into the
        private_folder(root)                      # kit's repository (generated files, the analyst's glossary, inputs)
    glossary = root / "glossary.md"           # the analyst's own words: kept across `kit init`, never overwritten
    if not glossary.exists():
        glossary.write_text(GLOSSARY_START, encoding="utf-8")
    remove_stale(root, set(files))
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    manifest = root / MANIFEST
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(sorted(files), indent=1) + "\n", encoding="utf-8")
    return [str(root / rel) for rel in files]


def remove_stale(root: Path, keep: set[str]) -> None:
    """Delete files an earlier `kit init` wrote that this one does not (a renamed rule, a removed skill), so the
    host never reads an old rule beside the new one. Only files in the manifest: the analyst's own files stay."""
    manifest = root / MANIFEST
    old = json.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else LEGACY
    for rel in set(old) - keep:
        path = (root / rel).resolve()
        if root in path.parents and path.is_file():
            path.unlink()


def with_paths(text: str, rules_dir: str) -> str:
    """Rules name each other as "(06-next-steps)"; in a workspace that becomes the file's path, so an agent that
    has not loaded a rule can open it instead of guessing where it is."""
    return re.sub(r"\((0\d-[a-z-]+)\)", lambda m: f"(`{rules_dir}/{m.group(1)}.md`)", text)


def index(rules: dict[str, str], skills: dict[str, str], command: str, card: str) -> str:
    """The workspace's AGENTS.md: the card, every rule and skill file by its exact path, and the commands, so no
    agent has to assume its host loaded a folder. The card is the procedure; the rules are reference."""
    title = lambda text: next((line.lstrip("# ").strip() for line in text.splitlines() if line.startswith("# ")), "")
    lines = ["# Instructions for the coding agent in this analysis workspace (written by kit init: do not edit)", "",
             f"The procedure is the card `{card}`; open it if it is not in your context. The kit's commands print",
             "each stage's details when the stage starts. The rule files below are reference: open one only when the",
             "card or a command's output does not cover the case in front of you.", "", "## Rules (reference)", ""]
    lines += [f"{i}. `{rel}`: {title(text)}" for i, (rel, text) in enumerate(rules.items(), 1)]
    lines += ["", "## Skills (ready-made analyses)", "",
              "`start` prints the skill that matches the request in full; its steps become the script's cells.", ""]
    lines += [f"- `{rel}`: {_first_sentence(text)}" for rel, text in skills.items()]
    lines += ["", "## Commands", "",
              f"`{command} start \"<request>\" | new \"<title>\" | check <script> | run <script> --plan <code> | "
              "describe [<dataset>] | skills | status`.",
              f"Only the analyst runs `{command} broker`, in their own terminal.", ""]
    return "\n".join(lines)


def _first_sentence(skill: str) -> str:
    """The skill's description line (the one after its `# name` heading), cut to its first sentence."""
    body = skill.split("\n---\n", 1)[-1] if skill.startswith("---") else skill
    lines = [line for line in body.splitlines() if line.strip()]
    text = lines[1] if len(lines) > 1 else ""
    return textwrap.shorten(re.split(r"(?<=\.)\s", text, maxsplit=1)[0], 140, placeholder=" ...")


def global_rule(host: str) -> str:
    """The host's rule for every folder (`kit install`): in a folder with no kit.py, the first command sets it up and
    starts the analysis (kit_here.py), so the analyst never runs `kit init` by hand."""
    command = f'{python_command()} "{KIT_ROOT / "kit_here.py"}" --python "{sys.executable}" --host {host}'
    return f"""# Analysis kit (for every folder)

In a folder that has no `kit.py` yet, when the analyst asks a question about data, your first and only command is
`{command} start "<the question, word for word>"`. It sets the folder up for the analysis kit (one approval) and
starts the analysis; from then on follow the folder's own card (`{CARD[host]}`) and what the commands print.
In a folder that has `kit.py`, this rule does nothing: the folder's own card applies.
"""


def install(host: str, to: str | Path | None = None) -> Path:
    """Write the host's global rule (any folder the analyst opens sets itself up on its first question). Returns the
    file written. A host without a global rules folder is set up per folder with `kit init`."""
    if host not in GLOBAL_RULES and to is None:
        raise ValueError(f"{host} has no global rules folder the kit writes to: run `kit init --host {host} <folder>` "
                         "for each folder instead (or give --to).")
    folder = Path(to).expanduser() if to else GLOBAL_RULES[host]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "analysis-kit.md"
    path.write_text(global_rule(host), encoding="utf-8")
    return path


def python_command() -> str:
    """`python` where it exists, else `python3` (macOS has only python3): the launcher then switches to the
    kit's own interpreter, so any Python 3 on the PATH will do. On Windows, `python` may be only the Microsoft Store
    stub (in WindowsApps), which opens the Store instead of running: the `py` launcher is used then."""
    found = shutil.which("python")
    if found and "windowsapps" in found.lower() and shutil.which("py"):
        return "py"
    return "python" if found else "python3"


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
