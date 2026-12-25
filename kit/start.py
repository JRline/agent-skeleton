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
new session, and so does `--profile` alone once the session has read the profile (the usual first command carries
it). `--profile` reads the dataset's shape from its small views (kit/profile.py); once read, every later
`start` shows it without reading anything. The full documentation stays one command away
(`describe <dataset>`), and nothing here reads data unless lookups or the profile are asked for.
"""
from __future__ import annotations

from pathlib import Path

from agent import connectors
from agent.skills import get_skill, list_skills

from . import brief as _brief, gate, lookup as _lookup, names, near, profile as _profile, session, settle, \
    status as _status

DATASETS_SHOWN = 2          # datasets documented in full; any others the request touches are listed in one line


def _same(a: str, b: str) -> bool:
    return names.norm(a) == names.norm(b)


def _columns_named(request: str) -> list[str]:
    """Datasets whose dimension columns the request names (a counterparty column, say):
    a breakdown the request asks for brings in the dataset that has it, even when no value names it. Small views
    (a dictionary or dates view) are left out: they serve their dataset."""
    known = connectors.datasets()
    views = {d.dictionary for d in known.values()} | {d.dates.split(" by ")[0].strip() for d in known.values()}
    words = set(names._words(request))
    out = []
    for name, ds in known.items():
        if name in views:
            continue
        cols = {t for levels in ds.dimensions for c in levels for t in names._words(c.replace("_", " "))}
        own = cols - {t for other, o in known.items() if other != name and other not in views
                      for levels in o.dimensions for c in levels for t in names._words(c.replace("_", " "))}
        if words & own:                                      # a column word only this dataset has
            out.append(name)
    return out


def _datasets(skill, results: list[dict], request: str = "") -> list[str]:
    """The datasets this request uses: the skill's when it names them (the skill decides the data, as the layers
    say), else those the request's names were found in; plus any dataset whose own columns the request names."""
    known = connectors.datasets()
    extra = _columns_named(request) if request else []
    if skill and skill.datasets:
        return list(dict.fromkeys([d for d in skill.datasets if d in known] + extra))
    found = []
    for r in results:
        for h in r["hits"]:
            where = h["where"].split(".")[0]                 # "<dataset>.<column>": a cached dictionary
            if where in known and where not in found:
                found.append(where)
    return list(dict.fromkeys([d for d in found if d in known] + extra))


def _block(r: dict, state: Path) -> None:
    """A word that names a node holding several members (a business line of two products) is a question, not an
    answer: the whole block, or some of its members. Read from the cached dictionary; marks the result ASK."""
    if r["verdict"] != "USE" or not r["hits"] or "." not in r["hits"][0]["where"]:
        return
    dataset, column = r["hits"][0]["where"].split(".", 1)
    ds = connectors.datasets().get(dataset)
    frame = _profile.dictionary(state, dataset)
    levels = ds.hierarchy(column) if ds else []
    full = next((h for h in (ds.dimensions if ds else []) if column in h), [])
    if frame is None or not levels or len(full) <= len(levels):
        return
    if any(column in group for group in ds.required):   # a measure selector (resource): chosen, never narrowed
        return
    child = full[len(levels)]
    members = sorted(set(frame.loc[frame[column] == r["hits"][0]["name"], child]))
    if len(members) > 1:
        r["verdict"] = "ASK"
        r["block"] = {"column": column, "value": r["hits"][0]["name"], "child": child, "members": members}


def _holds(hit: dict, state: Path) -> str:
    """For a candidate that is a node in a cached dictionary: how many members it holds (", a block of 2 product")."""
    if "." not in hit["where"]:
        return ""
    dataset, column = hit["where"].split(".", 1)
    ds, frame = connectors.datasets().get(dataset), _profile.dictionary(state, dataset)
    full = next((h for h in (ds.dimensions if ds else []) if column in h), [])
    if frame is None or column not in full or full.index(column) + 1 >= len(full):
        return ""
    child = full[full.index(column) + 1]
    n = frame.loc[frame[column] == hit["name"], child].nunique()
    return f", a block of {n} {child}" if n > 1 else ""


def _names(results: list[dict], used: list[str], state: Path | None = None) -> list[str]:
    """One line per word: what it became, or its candidates; matches in the datasets this request uses first, and
    only those when there are any (a word in another dataset's notes is not a candidate for this request)."""
    lines = []
    for r in results:
        mine = [h for h in r["hits"] if h["where"].split(".")[0] in used or h["where"].startswith("glossary")
                or "." in h["where"]]          # a value in any cached dictionary is real; another dataset's prose is not
        hits = mine if used and mine else r["hits"]
        if r.get("block"):
            b = r["block"]
            shown = ", ".join(b["members"][:8]) + (f" (+{len(b['members']) - 8} more)" if len(b["members"]) > 8 else "")
            lines.append(f"- {r['term']} → ? BLOCK: {b['column']} = '{b['value']}' holds {len(b['members'])} "
                         f"{b['child']} values ({shown}): the whole block, or some of them?")
        elif r["verdict"] == "USE":
            h = hits[0]
            where = h["where"] if h["how"] != "glossary" else h["where"].replace("glossary ", "")
            lines.append(f"- {r['term']} → {h['name']} ({h['how']}, {where})")
        elif hits:
            options = "; ".join(f"{h['name']} ({h['where']}{_holds(h, state)})" for h in hits)
            lines.append(f"- {r['term']} → ? ASK: {options}")
        else:
            close = [f"{h['name']} ({h['where']})" for h in r.get("near") or []] or r["nearest"]
            near = f" Closest: {'; '.join(close)}." if close else ""
            lines.append(f"- {r['term']} → ? NOT FOUND in the documentation or glossaries.{near}")
    return lines


def meaning(request: str, extra_names: list[str], lookups: list[str], skill, workspace: Path, state: Path,
            command: str, table, log, docs: bool = True, profile: bool = False) -> tuple[list[str], list[str]]:
    """Section 1 (the request's slice of the semantic layer) and the words still open."""
    specs = [_brief.parse_lookup(s) for s in lookups]        # a mistyped spec fails before anything is read
    terms = list(dict.fromkeys(extra_names + _brief.request_names(request, workspace)))
    results = names.find(terms, workspace) if terms else []
    used = _datasets(skill, results, request)
    if profile and (terms or used):    # read the profiles (and small dictionaries) first: the names use them
        known = connectors.datasets()
        words = {}            # dataset -> the request's words pointing at it, each worth 1/(datasets it points at):
        for r in results:     # "VaR" (one dataset) outweighs "RWA" (three)
            hit = {h["where"].split(".")[0] for h in r["hits"]} & set(known)
            for d in hit:
                words[d] = words.get(d, 0) + 1 / len(hit)
        named = sorted(words, key=lambda d: -words[d])
        for name in list(dict.fromkeys(used + named))[:3]:
            try:
                _profile.read(name, state)
            except (ValueError, OSError):
                pass                       # reported below, where the profile is shown
        terms = list(dict.fromkeys(extra_names + _brief.request_names(request, workspace)))   # again: the dictionaries
        results = names.find(terms, workspace)                                # now cached hold the lower-case names too
        used = _datasets(skill, results, request)
    for r in results:                  # matches in this request's datasets (and glossaries) first
        r["hits"] = sorted(r["hits"], key=lambda h: (h["where"].split(".")[0] not in used
                                                     and not h["where"].startswith("glossary"), "." not in h["where"]))
        _block(r, state)
        if r["verdict"] == "NOT FOUND":
            r["near"] = near.nearest(r["term"], workspace)
            r["nearest"] = [h["name"] for h in r["near"]] or r["nearest"]
        log(r["term"], r["verdict"], [h["name"] for h in r["hits"]] or r["nearest"],
            r["hits"][0]["how"] if r["hits"] else "")
    out = ["## 1. Meaning in the data (documentation, glossaries and lookups)", ""]
    if docs:
        for name in used[:DATASETS_SHOWN]:
            out += [connectors.dataset_doc(name), ""]
        rest = [d for d in sorted(connectors.datasets()) if d not in used[:DATASETS_SHOWN]]
        if rest:
            known = connectors.datasets()
            views = {d.dictionary for d in known.values()} | {d.dates.split(" by ")[0].strip() for d in known.values()}
            out += [f"Other datasets (`{command} describe <dataset>` for one):"] + [
                f"- {d}: {known[d].description}" for d in rest if d not in views]
    out += ["", "Names in the request:",
            *(_names(results, used, state) or ["(none: pass names with --names if the request has any)"])]
    for name in used[:DATASETS_SHOWN]:                  # the shape of the data: read with --profile, then kept
        try:
            prof = _profile.read(name, state) if profile else _profile.cached(state, name)
        except (ValueError, OSError) as e:
            out += ["", f"### Profile {name}", "", f"! {e}"]
            continue
        if prof:
            out += ["", _profile.report(name, prof, table)]
        elif connectors.datasets()[name].dictionary or connectors.datasets()[name].dates:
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
    named = list(dict.fromkeys(used + [h["where"].split(".")[0] for r in results for h in r["hits"]
                                       if "." in h["where"]]))
    checked = [d for d in named if _profile.dictionary(state, d) is not None]
    if open_words and used and set(used) <= set(checked):   # every dictionary this request uses is cached
        out += ["", f"OPEN NAMES: {', '.join(open_words)}. They were checked against the whole data dictionary of "
                f"{', '.join(checked)} (cached by today's profile), so no lookup is needed: ask the analyst about all "
                "of them in one message, with the candidates above as numbered choices. " + names.EXPLORE]
    elif open_words:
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
    # `--profile` alone continues only a session that has not read the profile yet: the usual first command has it.
    # One that waited for the analyst's yes goes on only when that yes runs the command again.
    unread = not current.get("profiled") or (current["profiled"] == "waits" and gate.is_open()) if current else False
    more = lookups or extra_names or (profile and unread) if current else False
    if more and _same(current["request"], request):
        session.set_(state, profiled=profile or current.get("profiled", False))
        skill = get_skill(current["skill"].get("name") or "") if current["skill"].get("name") else None
        part, open_words = meaning(request, extra_names, lookups, skill, workspace, state, command, table, log,
                                   docs=False, profile=profile)
        _unread(state)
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
    session.set_(state, profiled=profile and ready)
    out = [f"KIT START: session {new['id']} for this request. Everything this request needs is below: do not open "
           f"or search files, and do not run status, skills or describe first. A vague name: `{command} find \"<word>\"`."]
    if previous:
        out += ["", f"(Session {previous['id']} for \"{previous['request']}\" is closed. If this conversation "
                "already worked on that analysis, tell the analyst: \"" + session.NEW_ANALYSIS + "\" and stop.)"]
    setup = next(line for line in status.splitlines() if line.startswith("SETUP:"))
    out += ["", setup if ready else status]
    if not ready:
        return "\n".join(out + [session.card(state, [])])
    part, open_words = meaning(request, extra_names, lookups, skill, workspace, state, command, table, log,
                               profile=profile)
    _unread(state)
    out += ["", *part, "", *skill_part(skill, request), "", *run_part(request, skill, command)]
    return "\n".join(out + [session.card(state, _options(open_words))])


def _unread(state: Path) -> None:
    """A profile that still waits for a yes was not read: the same command after it continues this session."""
    if gate.asked:
        session.set_(state, profiled="waits")


def _options(open_words: list[str]) -> list[str]:
    if gate.asked:                       # a query waits for a yes: its message comes first, and alone
        return []
    if open_words:
        return ["Answer the open questions about the names (one message)",
                "Change the request"]
    return ["Agree the request as stated and write the script", "Change the request"]
