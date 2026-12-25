"""`kit start "<request>"`: the fixed first command of every analysis, and only what this request needs.

Where every command costs the analyst a click and the agent's context is small, `brief` (everything the kit knows)
is too much: every skill and every dataset in full, most of it about other analyses. `start` opens a session
(kit/session.py) and prints what the next query needs, nothing else:

1. Data: the rules of the datasets this request uses (grain, filters, measures), the dates loaded, each request word and
   the data name it became, and the words still open.
2. Next: ask, answer with one query, or write a script. The skill that fits is named, not printed.

The profile (names and dates, from each dataset's small views) comes with it unless turned off: its queries are shown to
the analyst first, once a day. The full documentation and a skill's steps stay one command away (`describe <name>`). Run
again with the same request and `--lookup` or `--names`, it continues the session and prints only the names.
"""
from __future__ import annotations

from pathlib import Path

from agent import connectors
from agent.skills import get_skill

from . import brief as _brief, gate, lookup as _lookup, names, near, profile as _profile, session, settle, \
    status as _status

DATASETS_SHOWN = 2          # datasets documented in full; any others the request touches are listed in one line


def _same(a: str, b: str) -> bool:
    return names.norm(a) == names.norm(b)


def _column_words(ds) -> set[str]:
    """The words in the names of the columns an analyst may break down or filter by."""
    listed = [c.name for c in ds.columns.values() if c.kind and not c.is_date]
    return {t for c in [*sum(ds.dimensions, []), *listed] for t in names._words(c.replace("_", " "))}


def _columns_named(request: str) -> list[str]:
    """Datasets whose dimension columns the request names:
    a breakdown the request asks for brings in the dataset that has it, even when no value names it. Small views
    (a dictionary or dates view) are left out: they serve their dataset."""
    known = connectors.datasets()
    views = {d.dictionary for d in known.values()} | {d.dates.split(" by ")[0].strip() for d in known.values()}
    words = set(names._words(request))
    out = []
    for name, ds in known.items():
        if name in views:
            continue
        cols = _column_words(ds)
        own = cols - {t for other, o in known.items() if other != name and other not in views for t in _column_words(o)}
        if words & own:                                      # a column word only this dataset has
            out.append(name)
    return out


def _datasets(skill, results: list[dict], request: str = "") -> list[str]:
    """The datasets this request uses, among the skill's when it names some: the fewest that hold all the request's names
    (one word alone may be in many), plus any dataset whose own columns the request names."""
    known = connectors.datasets()
    extra = _columns_named(request) if request else []
    mine = [d for d in (skill.datasets if skill else []) if d in known]
    holds: dict[str, set] = {}                               # dataset -> the request's words found in it
    for r in results:
        for h in r["hits"]:
            where = h["where"].split(".")[0]                 # "<dataset>.<column>": a cached dictionary
            if where in (mine or known):
                holds.setdefault(where, set()).add(r["term"])
    found, left = [], set().union(*holds.values())
    while left:
        most = max(len(w & left) for w in holds.values())
        best = [d for d, w in holds.items() if len(w & left) == most]        # equally good ones are all shown
        found += best
        left -= set().union(*(holds[d] for d in best))
    return list(dict.fromkeys((found or mine) + extra))


def _block(r: dict, state: Path) -> None:
    """A word that is exactly the name of a node holding several members (a group of two) means all of
    them. Not a question to ask first: the message the analyst says yes to states it, so they can narrow it there."""
    if r["verdict"] != "USE" or not r["hits"] or "." not in r["hits"][0]["where"]:
        return
    dataset, column = r["hits"][0]["where"].split(".", 1)
    ds = connectors.datasets().get(dataset)
    frame = _profile.dictionary(state, dataset)
    levels = ds.hierarchy(column) if ds else []
    full = next((h for h in (ds.dimensions if ds else []) if column in h), [])
    if frame is None or not levels or len(full) <= len(levels):
        return
    if any(column in group for group in ds.required):   # a measure selector (which of several amounts): chosen, never narrowed
        return
    child = full[len(levels)]
    members = sorted(set(frame.loc[frame[column] == r["hits"][0]["name"], child]))
    if len(members) > 1:
        r["block"] = {"column": column, "value": r["hits"][0]["name"], "child": child, "members": members}


def _holds(hit: dict, state: Path) -> str:
    """For a candidate that is a node in a cached dictionary: how many members it holds (", a block of 2 <members>")."""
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
        hits = names.distinct(mine if used and mine else r["hits"])
        if r.get("block"):
            b = r["block"]
            shown = ", ".join(b["members"][:8]) + (f" (+{len(b['members']) - 8} more)" if len(b["members"]) > 8 else "")
            lines.append(f"- {r['term']} → {b['column']} = {b['value']} (exact: all {len(b['members'])} "
                         f"{b['child']} values, {shown})")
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
        for r in results:     # a word only one dataset has outweighs one that three have
            hit = {h["where"].split(".")[0] for h in r["hits"]} & set(known)
            for d in hit:
                words[d] = words.get(d, 0) + 1 / len(hit)
        named = sorted(words, key=lambda d: -words[d])
        for name in (used or named)[:DATASETS_SHOWN]:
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
        here = [h for h in r["hits"] if h["how"] == "exact" and "." in h["where"] and h["where"].split(".")[0] in used]
        if r["verdict"] == "ASK" and len({h["where"] for h in here}) == 1 and not any(
                h["how"] == "glossary" for h in r["hits"]):
            r["verdict"], r["hits"] = "USE", here          # also a value of another dataset, which this request does not use
        _block(r, state)
        if r["verdict"] == "NOT FOUND":
            r["near"] = near.nearest(r["term"], workspace)
            r["nearest"] = [h["name"] for h in r["near"]] or r["nearest"]
        b = r.get("block")
        log(r["term"], r["verdict"], [f"{b['column']} = {b['value']}, all {len(b['members'])} {b['child']} values"] if b
            else [h["name"] for h in names.distinct(r["hits"])] or r["nearest"],
            r["hits"][0]["how"] if r["hits"] else "")
    out = ["## Data", ""]
    if docs:
        for name in used[:DATASETS_SHOWN]:
            out += [connectors.dataset_doc(name, short=True), ""]
        if any(connectors.datasets()[d].columns for d in used[:DATASETS_SHOWN]):
            out += ["Use the listed columns first. Another column is allowed when none fits: the message for the analyst says that "
                    "it is not in the list.", ""]
        rest = [d for d in sorted(connectors.datasets()) if d not in used[:DATASETS_SHOWN]]
        if rest:
            known = connectors.datasets()
            views = {d.dictionary for d in known.values()} | {d.dates.split(" by ")[0].strip() for d in known.values()}
            out += [f"Other datasets (`{command} describe <dataset>` for one):"] + [
                f"- {d}: {known[d].description}" for d in rest if d not in views]
    out += ["", "Names in the request:",
            *(_names(results, used, state) or ["(none: pass names with --names if the request has any)"])]
    if loose := _brief.unplaced(request, terms, workspace):
        out += ["", f"WORDS THE KIT DOES NOT KNOW: {', '.join(loose)}. If one is a name, a group or a measure, it is not settled: "
                "ask about it with the other open points, never leave it out silently. Everyday words need nothing."]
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


def next_part(skill, command: str, open_words: list[str]) -> list[str]:
    """What to do with it: the short path first. A skill is guidance the agent may read, never a form to fill in."""
    out = ["## Next", "",
           "1. " + ("Names are open: ask first. " if open_words else "") + "Ask, in one message, only what the request leaves "
           "open (a name, the date or period, the measure). Nothing open: ask nothing and go on.",
           f"2. One query answers it: `{command} query \"SELECT ...\" --answer \"<title, with the unit>\""
           + ("" if not open_words else f" --name \"{open_words[0]} = <the analyst's choice>\"") + "`. The kit writes the answer.",
           "3. Only for a question in two parts (which group changed most, then what is behind it), several sources or an input "
           f"file: `{command} new \"<short title>\"` writes a script."]
    if skill:
        out.append(f"A skill may help with the method: {skill.name}, {skill.description} (`{command} describe {skill.name}`)")
    return out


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
                          "in its first output)", "", *part, "", *([] if gate.asked else next_part(skill, command, open_words)),
                          session.card(state, [])])
    status = _status.report(runs, state, command)
    ready = any(line.startswith("SETUP: READY") for line in status.splitlines())
    fits = _brief.matching_skills(request)
    chosen = skill_name or (fits[0] if fits else None)
    skill = get_skill(chosen) if chosen else None
    if chosen and skill is None:
        raise ValueError(f"Unknown skill: {chosen}.")
    new, previous = session.open_(state, request, skill.name if skill else None, ready)
    session.set_(state, profiled=profile and ready)
    out = [f"KIT START: session {new['id']} for this request. Everything the next step needs is below: open and search no files."]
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
    out += ["", *part, "", *([] if gate.asked else next_part(skill, command, open_words))]
    return "\n".join(out + [session.card(state, [])])


def _unread(state: Path) -> None:
    """A profile that still waits for a yes was not read: the same command after it continues this session."""
    if gate.asked:
        session.set_(state, profiled="waits")
