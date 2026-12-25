"""Analysis skills: reusable step lists written in Markdown (extensions/skills/*.md), no code needed.

A skill file has front matter (name, description, when_to_use, datasets, and the older toolkits and references) and
three sections. `datasets` lists the datasets the skill is written for, from any of the connectors; a skill without
datasets is general (e.g. any input file). Sections:
  ## Steps   numbered steps: guidance for the agent, never a form to fill in. Lines under a step (sub-points, wrapped
             text, code) are its notes, not steps
  ## Checks  bullet points: what to verify before answering
  ## Output  what the answer should look like
`kit start` names the skill that fits; `kit describe <skill>` prints it. `kit init` renders each for hosts that load skills.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import config
from .connectors import parse_front_matter    # one front-matter format for skills, connectors and datasets


@dataclass
class Skill:
    name: str
    description: str = ""
    when_to_use: str = ""
    toolkits: list[str] = field(default_factory=list)   # enabled when the skill is used
    datasets: list[str] = field(default_factory=list)   # datasets it is written for (any connectors); [] = general
    references: list[str] = field(default_factory=list) # sandbox docs (definitions, methods) put in context
    steps: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    output: str = ""


LIST_ITEM = re.compile(r"^(\s*)(\d+[.)]|[-*+])\s+(.*)$")


def parse_steps(section: str) -> list[str]:
    """The main steps only: the numbered lines at the outermost level (the bullets there when none is numbered). Every
    other line belongs to the step above it and is kept as its notes, so a step with ten sub-points stays one step."""
    fenced, items, lines = False, {}, section.expandtabs(4).splitlines()
    for n, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced and (m := LIST_ITEM.match(line)):
            items[n] = (len(m.group(1)), m.group(2)[0].isdigit(), m.group(3).strip())
    outer = min((indent for indent, _, _ in items.values()), default=0)
    numbered = any(number for indent, number, _ in items.values() if indent == outer)
    steps, before = [], []                    # before: an introduction or a heading, kept with the step that follows it
    for n, line in enumerate(lines):
        indent, number, text = items.get(n, (None, None, ""))
        if indent == outer and number == numbered:
            steps.append([text, *before])
            before = []
        elif line.strip():
            heading = line.startswith("#") and not fenced
            (steps[-1] if steps and not heading else before).append(line.rstrip())
    return ["\n".join(step) for step in steps]


def parse_skill(text: str) -> Skill:
    meta, body = parse_front_matter(text)
    sections = {h.strip().lower(): c for h, c in re.findall(r"^##\s+(.+?)\s*\n(.*?)(?=^##\s|\Z)", body, re.M | re.S)}
    items = lambda s: [re.sub(r"^\s*(?:\d+[.)]|[-*])\s+", "", line).strip()
                       for line in s.splitlines() if re.match(r"^\s*(?:\d+[.)]|[-*])\s+", line)]
    return Skill(name=meta.get("name", ""), description=meta.get("description", ""),
                 when_to_use=meta.get("when_to_use", ""),
                 toolkits=[t.strip() for t in meta.get("toolkits", "").split(",") if t.strip()],
                 datasets=[d.strip() for d in meta.get("datasets", "").split(",") if d.strip()],
                 references=[r.strip() for r in meta.get("references", "").split(",") if r.strip()],
                 steps=parse_steps(sections.get("steps", "")),
                 checks=items(sections.get("checks", "")), output=sections.get("output", "").strip())


def list_skills() -> list[Skill]:
    skills = [parse_skill(p.read_text(encoding="utf-8")) for p in sorted(config.SKILLS_DIR.glob("*.md"))
              if not p.name.startswith("_")]
    return [s for s in skills if s.name and s.steps]


def get_skill(name: str | None) -> Skill | None:
    return next((s for s in list_skills() if s.name == name), None) if name else None


def render_skill_list() -> str:
    return "\n".join(f"- {s.name}" + (f" [datasets: {', '.join(s.datasets)}]" if s.datasets else " [general]")
                     + f": {s.description} Use when: {s.when_to_use}"
                     + (f" (needs toolkits: {', '.join(s.toolkits)})" if s.toolkits else "")
                     for s in list_skills()) or "(none)"


def render_skill(skill: Skill) -> str:
    """One skill as the agent reads it: a method to follow where it fits, not a form."""
    steps = "\n".join(f"{i}. {s}" for i, s in enumerate(skill.steps, 1))
    checks = "\n".join(f"- {c}" for c in skill.checks)
    return (f"## Skill {skill.name}: {skill.description}\nGuidance: use the steps that fit, in as few queries as the "
            f"question needs. In a script, read \"sql_query\" as run_sql, "
            f"\"run_python\" as pandas code and \"save_as X\" as the variable X.\n{steps}\n"
            f"Checks:\n{checks}\nOutput: {skill.output}")
