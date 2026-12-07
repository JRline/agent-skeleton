"""`kit start "<request>"`: the fixed first command of every analysis, and only what this request needs.

Where every command costs the analyst a click and the agent's context is small, `brief` (everything the kit knows)
is too much: every skill and every dataset in full, most of it about other analyses. `start` opens a session
(kit/session.py) and prints the request's slice of each layer, in the order the layers stand:

1. Meaning in the data (the data semantic layer): the datasets this request uses, from the skill or the names;
   each request word and the data name it became, one line each; the order for settling open names.
2. Skill (the skill layer): the matching skill in full; the others one line each.
3. Run (the execution layer): the next command, once the request is agreed.

Then the session card with the options for the next step. Run again with the same request and `--lookup`,
`--names` or `--profile`, it continues the session and prints only the meaning part; a plain `start` always opens a
new session. `--profile` reads the dataset's shape from its small views (kit/profile.py); once read, every later
`start` shows it without reading anything. The full documentation stays one command away
(`describe <dataset>`), and nothing here reads data unless lookups are asked for.
"""
from __future__ import annotations

from pathlib import Path

from agent import connectors
from agent.skills import get_skill, list_skills

from . import brief as _brief, lookup as _lookup, names, profile as _profile, session, settle, status as _status

DATASETS_SHOWN = 2          # datasets documented in full; any others the request touches are listed in one line


def _same(a: str, b: str) -> bool:
    return names.norm(a) == names.norm(b)


def _datasets(skill, results: list[dict]) -> list[str]:
    """The datasets this request uses: the skill's when it names them (the skill decides the data, as the layers
    say), else those the request's names were found in."""
    known = connectors.datasets()
    if skill and skill.datasets:
        return [d for d in skill.datasets if d in known]
    found = []
    for r in results:
        for h in r["hits"]:
            if h["where"] in known and h["where"] not in found:
                found.append(h["where"])
    return [d for d in found if d in known]


def _names(results: list[dict], used: list[str]) -> list[str]:
    """One line per word: what it became, or its candidates; matches in the datasets this request uses first."""
    lines = []
    for r in results:
        hits = r["hits"]
        if r["verdict"] == "USE":
            h = hits[0]
            where = h["where"] if h["how"] != "glossary" else h["where"].replace("glossary ", "")
            lines.append(f"- {r['term']} → {h['name']} ({h['how']}, {where})")
        elif hits:
            options = "; ".join(f"{h['name']} ({h['where']})" for h in hits)
            lines.append(f"- {r['term']} → ? ASK: {options}")
        else:
            near = f" Closest: {', '.join(r['nearest'])}." if r["nearest"] else ""
            lines.append(f"- {r['term']} → ? NOT FOUND in the documentation or glossaries.{near}")
    return lines


def meaning(request: str, extra_names: list[str], lookups: list[str], skill, workspace: Path, state: Path,
            command: str, table, log, docs: bool = True, profile: bool = False) -> tuple[list[str], list[str]]:
    """Section 1 (the request's slice of the semantic layer) and the words still open."""
    specs = [_brief.parse_lookup(s) for s in lookups]        # a mistyped spec fails before anything is read
    terms = list(dict.fromkeys(extra_names + _brief.request_names(request, workspace)))
    results = names.find(terms, workspace) if terms else []
    used = _datasets(skill, results)
    for r in results:                  # matches in this request's datasets (and glossaries) first
        r["hits"] = sorted(r["hits"], key=lambda h: h["where"] not in used and not h["where"].startswith("glossary"))
        log(r["term"], r["verdict"], [h["name"] for h in r["hits"]] or r["nearest"],
            r["hits"][0]["how"] if r["hits"] else "")
    out = ["## 1. Meaning in the data (documentation, glossaries and lookups)", ""]
    if docs:
        for name in used[:DATASETS_SHOWN]:
            out += [connectors.dataset_doc(name), ""]
        rest = [d for d in sorted(connectors.datasets()) if d not in used[:DATASETS_SHOWN]]
        if rest:
            out.append(f"Other datasets (`{command} describe <dataset>` for one): " + ", ".join(rest) + ".")
    out += ["", "Names in the request:",
            *(_names(results, used) or ["(none: pass names with --names if the request has any)"])]
    for name in used[:DATASETS_SHOWN]:                  # the shape of the data: read with --profile, then kept
        try:
            prof = _profile.read(name, state) if profile else _profile.cached(state, name)
        except (ValueError, OSError) as e:
            out += ["", f"### Profile {name}", "", f"! {e}"]
            continue
        if prof:
            out += ["", _profile.report(name, prof, table)]
        elif _profile.build(name):
            out += ["", f"Profile of {name}: not read today. Before the script, add `--profile` to the next `start` "
                    "(with any lookups): levels and the dates loaded, from its small views, one approval."]
    for dataset, column, words, under in specs:
        try:
            out += ["", f"### Lookup {dataset}.{column}", "",
                    _lookup.report(dataset, column, words, state, table, under=under, log=log)]
        except (ValueError, OSError) as e:
            out += ["", f"### Lookup {dataset}.{column}", "", f"! {e}"]
    open_words = [e["term"] for e in settle.pending(state)
                  if e["verdict"] != "USE"]
    if open_words:
        out += ["", f"OPEN NAMES: {', '.join(open_words)}. {names.SETTLE_ORDER}"]
    return out, open_words


def skill_part(skill, request: str) -> list[str]:
    """Section 2: the matching skill in full (its steps become the script's cells), the others one line each."""
    out = ["## 2. Skill"]
    if skill:
        out += ["", f"Suggested skill {skill.name}: {skill.description}", "", "Use it only if it fits the question; "
                "if it does not, leave `--skill` out of `new` and write your own steps.", "", "Steps:",
                *[f"{i}. {s}" for i, s in enumerate(skill.steps, 1)], "", "Checks:", *[f"- {c}" for c in skill.checks],
                "", f"Output: {skill.output}"]
    others = [s for s in list_skills() if not skill or s.name != skill.name]
    if others:
        out += ["", "Other skills: " + "; ".join(f"{s.name} ({s.description.split(' - ')[0][:70]})" for s in others)]
    if not skill:
        out.append("No skill matches the request's words: pick one with the analyst, or work without one.")
    return out


def run_part(request: str, skill, command: str) -> list[str]:
    """Section 3: what comes once the analyst agrees the request."""
    flag = f" --skill {skill.name}" if skill else ""
    return ["## 3. Run", "", "When the analyst has agreed the request (measure, dates, slice, every name settled): "
            f"`{command} new \"<short title>\"{flag} --request \"{request}\"`" + (" (without `--skill` if the "
            "suggested skill does not fit)" if skill else "") + ". It prints the script and the rules for writing it."]


def start(request: str, extra_names: list[str], lookups: list[str], skill_name: str | None, runs: Path, state: Path,
          command: str, table, log, profile: bool = False) -> str:
    workspace = runs.parent
    current = session.load(state)
    # Only adding names or lookups continues a session. A plain start is a new analysis, even with the same words:
    # the kit cannot see where a conversation begins, and a new conversation needs the full output.
    if current and _same(current["request"], request) and (lookups or extra_names or profile):
        skill = get_skill(current["skill"].get("name") or "") if current["skill"].get("name") else None
        part, open_words = meaning(request, extra_names, lookups, skill, workspace, state, command, table, log,
                                   docs=False, profile=profile)
        return "\n".join([f"KIT START (session {current['id']} continues: same request; the documentation is "
                          "in its first output)", "", *part,
                          session.card(state, _options(open_words))])
    status = _status.report(runs, state, command)
    ready = any(line.startswith("SETUP: READY") for line in status.splitlines())
    fits = _brief.matching_skills(request)
    chosen = skill_name or (fits[0] if fits else None)
    skill = get_skill(chosen) if chosen else None
    if chosen and skill is None:
        raise ValueError(f"Unknown skill: {chosen}.")
    new, previous = session.open_(state, request, skill.name if skill else None, ready)
    out = [f"KIT START: session {new['id']} for this request. Everything this request needs is below: do not open "
           "or search files, and do not run status, skills, describe or find separately."]
    if previous:
        out += ["", f"(Session {previous['id']} for \"{previous['request']}\" is closed. If this conversation "
                "already worked on that analysis, tell the analyst: \"" + session.NEW_ANALYSIS + "\" and stop.)"]
    setup = next(line for line in status.splitlines() if line.startswith("SETUP:"))
    out += ["", setup if ready else status]
    if not ready:
        return "\n".join(out + [session.card(state, [])])
    part, open_words = meaning(request, extra_names, lookups, skill, workspace, state, command, table, log,
                               profile=profile)
    out += ["", *part, "", *skill_part(skill, request), "", *run_part(request, skill, command)]
    return "\n".join(out + [session.card(state, _options(open_words))])


def _options(open_words: list[str]) -> list[str]:
    if open_words:
        return ["Answer the open questions about the names (one message)",
                "Change the request"]
    return ["Agree the request as stated and write the script", "Change the request"]
