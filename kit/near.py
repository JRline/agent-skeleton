"""Loose matching for `kit find`: the names closest to a word nobody is sure of, from what is already saved here.

`find` settles a name the analyst is sure of. For "the <something> team, or a name like it", this module looks more
loosely (another ending, a slip, one shared word) through the dictionaries saved by today's profile, the results of
queries the analyst approved, and the glossaries; when nothing is close it lists what each level holds. It sends no query.
To look further, the agent writes one itself: `kit query "SELECT ..."` (kit/query.py). Finding settles nothing: the
analyst chooses.
"""
from __future__ import annotations

import difflib
import os
import re
from pathlib import Path

from agent import connectors

from . import names, profile, query

SHOWN = 12                  # matches per word
LEVEL_SHOWN = 40            # names per level when the dictionary itself is listed
EVERYDAY = {"data", "group", "something", "like", "any", "all", "other"}


def _generic() -> set[str]:
    """Words that say what kind of thing is meant, not which one: everyday ones, and those the columns are called by."""
    return EVERYDAY | names.STRUCTURE | {w for k in names.kinds() for w in names._words(k)}


def _shared(term: str, name: str) -> list[str]:
    """The term's words that also appear in the name, allowing for another ending or a slip ("finance", "financing")."""
    theirs, out, generic = names._words(name), [], _generic()
    for t in names._words(term):
        if t in generic or t in names.SKIP or len(t) < 2:
            continue
        for n in theirs:
            stem = len(os.path.commonprefix([t, n]))
            if (t == n or (min(len(t), len(n)) >= 4 and (t in n or n in t)) or (stem >= 5 and stem >= 0.6 * min(len(t), len(n)))
                    or (len(t) >= 4 and difflib.SequenceMatcher(None, t, n).ratio() >= 0.8)):
                out.append(t)
                break
    return out


def closeness(term: str, name: names.Name) -> tuple[int, str] | None:
    """(rank, why) of a name for a vague word, or None. Rank 0 is best."""
    how = names.match(term, name)
    if how:
        return names.HOW.index(how), how
    if name.alias:
        return None
    t = names.norm(term).replace(" ", "")
    if (len(t) >= 3 or re.search(r"\d", t)) and t in names.norm(name.text).replace(" ", "") and t not in _generic():
        return len(names.HOW), "part of the name"
    shared = _shared(term, name.text)
    return (len(names.HOW) + 5 - min(len(shared), 5), "shares " + ", ".join(shared)) if shared else None


def nearest(term: str, workspace: Path, n: int = 5) -> list[dict]:
    """The names closest to a word nothing matched, from the dictionaries already cached (reads nothing): what
    `kit start` offers beside NOT FOUND."""
    hits = {}
    for name in names.cached_dictionaries(workspace):
        got = closeness(term, name)
        if got and (name.text, name.where) not in hits:
            hits[(name.text, name.where)] = (got[0], len(name.text), name)
    return [{"name": h[2].text, "where": h[2].where} for h in sorted(hits.values(), key=lambda h: h[:2])[:n]]


def browse(terms: list[str], state: Path, workspace: Path, table) -> str:
    """Each word's possible names, and what the saved dictionaries hold when one has no match."""
    pool = names.glossaries(workspace) + names.cached_dictionaries(workspace) + [
        names.Name(v, f"{d}.{c}", "") for d, c, values, _ in query.saved_names(state) for v in values]
    lines, missed = ["## Close names (saved dictionaries, approved queries and glossaries; nothing was read)"], []
    for term in terms:
        hits = {}
        for n in pool:
            if got := closeness(term, n):
                hits.setdefault((n.text, n.where), (*got, len(n.text), n))
        best = sorted(hits.values(), key=lambda h: (h[0], h[2]))
        lines.append(f"\n### {term}: " + (f"{len(best)} possible" if best else "nothing close"))
        if best:
            lines += ["", table([[n.text, n.where, why] for _, why, _, n in best[:SHOWN]], ["Name", "Where", "Match"])]
        else:
            missed.append(term)
    if missed:
        shown = []
        for d in sorted(connectors.datasets()):
            frame = profile.dictionary(state, d)
            for c in (frame.columns if frame is not None else []):
                held = sorted({v for v in frame[c] if v})
                shown.append(f"- {d}.{c} ({len(held)}): " + "; ".join(held[:LEVEL_SHOWN])
                             + ("; ..." if len(held) > LEVEL_SHOWN else ""))
        lines += ["", f"Nothing is close to {', '.join(missed)}. "
                  + ("What the saved dictionaries hold:" if shown else "No dictionary is saved today: "
                     "`kit.py profile <dataset>` asks the analyst to read one."), *shown]
    return "\n".join([*lines, "", LOOK])


LOOK = ("Still vague? Try other words for the same thing, or look in the source: write one small query in its own SQL "
        "dialect and propose it with `kit.py query \"SELECT ...\" --why \"<reason>\"`. Then show the analyst the likely "
        "names as numbered choices, each with where it sits. Never choose for them.")
