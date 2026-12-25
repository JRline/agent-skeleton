"""`kit find`: what the analyst's words mean in the data, from the documentation only (no data is read).

Analysts name things their own way ("Markets", "CIB", "Europe", "IRB", "flash") and sometimes name things the data
does not have at all. A model that meets an unknown name tends to put it straight into a filter (0 rows) or guess a
mapping. So every name of an entity, division, product, region, measure or period is looked up here first:

- glossaries: each connector's `glossary.md` (kept by the kit's administrator) and the workspace's `glossary.md`
  (meanings the analyst confirmed), lines like `- Markets, GM: division = Global Markets`;
- the datasets' documentation (`describe`): dataset and column names, documented values and hierarchy members.

Each term gets ranked candidates (glossary, exact, initials, word, close spelling) and a verdict: USE (one sure
match), ASK (several, or only close ones) or NOT FOUND (say so; never invent a filter value).
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from agent import connectors

GLOSSARY = "glossary.md"
HOW = ("glossary", "exact", "initials", "word", "close")      # best first
SURE = ("glossary", "exact")
SHOWN = 5
SKIP = {"and", "of", "the", "for", "in", "on", "to", "a", "an", "incl", "excl", "eg", "ie"}


@dataclass
class Name:
    text: str           # as documented (or the glossary's meaning)
    where: str          # dataset, or the glossary it came from
    context: str        # the documentation line, for the agent to read
    alias: str = ""     # for a glossary line: the alias that matched
    exact_only: bool = False   # a code ("CIB-CL-RF"): only its exact spelling matches, never a word inside it


def _script(ch: str) -> str:
    """The writing system of a letter, to split Japanese, which has no spaces between words, where it changes:
    ベルメア工業 -> ベルメア 工業, so a katakana name matches without its kanji suffix (and 株式会社 apart)."""
    if "\u30a0" <= ch <= "\u30ff":
        return "katakana"                         # includes ー, the long-vowel mark
    if "\u3040" <= ch <= "\u309f":
        return "hiragana"
    if "\u4e00" <= ch <= "\u9fff" or ch in "々〆":
        return "kanji"
    return "other"


def norm(text: str) -> str:
    """Lower-case words with spaces between them. NFKC first: half-width ｶﾅ and full-width ＡＢＣ (common in
    Japanese systems) become カナ and abc. Letters of any language are kept (é, 東京), not only a-z."""
    text = unicodedata.normalize("NFKC", text).casefold().replace("&", " and ")
    text = re.sub(r"[\W_]+", " ", text)
    out = []
    for prev, ch in zip(" " + text, text):
        if prev != " " and ch != " " and _script(prev) != _script(ch):
            out.append(" ")
        out.append(ch)
    return "".join(out).strip()


def _words(text: str) -> list[str]:
    return [w[:-3] + "y" if len(w) > 4 and w.endswith("ies") else w[:-1] if len(w) > 3 and w.endswith("s") else w
            for w in norm(text).split()]          # Markets ~ Market, counterparties ~ counterparty


def read_glossary(path: Path, where: str) -> list[Name]:
    """`- alias, alias: meaning` lines; anything else in the file is the reader's notes."""
    out = []
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*[-*]\s+(.+?):\s*(.+)$", line)
        if m:
            for alias in m.group(1).split(","):
                if alias.strip():
                    out.append(Name(m.group(2).strip(), where, line.strip(), alias.strip()))
    return out


def documented() -> list[Name]:
    """Every name the documentation uses: dataset and column names, backticked values, and the short phrases of
    each line (hierarchy members such as "Global Markets" are written as lists, not as code)."""
    out = []
    for name, ds in connectors.datasets().items():
        out.append(Name(name, name, ds.description))
        for line in ds.doc().splitlines():
            if line.startswith("## "):                 # the doc's own header (dataset and connector names)
                continue
            line = line.strip(" -#")
            if not line:
                continue
            context = line if len(line) <= 140 else line[:139] + "…"
            phrases = set(re.findall(r"`([^`]+)`", line))
            for part in re.split(r"[,;()\[\]>:=`]|\s-\s|\.\s|\bx\b|\be\.g\.|\bi\.e\.", line):
                part = part.strip(" .'\"")
                if 1 < len(part) <= 50 and len(part.split()) <= 6 and (part[0].isupper() or re.search(r"[\d_]", part)):
                    phrases.add(part)        # prose fragments count only when they look like names ("Hong Kong")
            out += [Name(p, name, context) for p in phrases]
    return out


def glossary_files(workspace: Path | None) -> list[tuple[str, Path]]:
    """The glossaries that exist: the analyst's (the workspace's), then each enabled connector's."""
    files = [("yours", workspace / GLOSSARY)] if workspace is not None else []
    files += [(conn.name, conn.folder / GLOSSARY) for conn in connectors.enabled().values()]
    return [(where, path) for where, path in files if path.is_file()]


def cached_dictionaries(workspace: Path | None) -> list[Name]:
    """Every value of every data dictionary today's profiles cached (kit/profile.py), as names: a business line in
    <dataset>.<column>, with its path. A word is then checked against the data itself, with no query. Codes (with a
    digit or a dash, no space) match only exactly."""
    if workspace is None:
        return []
    from . import profile
    out, state = [], workspace / ".kit"
    for name, ds in connectors.datasets().items():
        frame = profile.dictionary(state, name)
        if frame is None:
            continue
        for levels in ds.dimensions:
            cols = [c for c in levels if c in frame.columns]
            for i, col in enumerate(cols):
                for path in frame[cols[: i + 1]].drop_duplicates().itertuples(index=False):
                    value = path[-1]
                    if value:
                        code = " " not in value and bool(re.search(r"[\d_-]", value))
                        out.append(Name(value, f"{name}.{col}", " > ".join(path), exact_only=code))
    return out


def glossaries(workspace: Path | None) -> list[Name]:
    return [n for where, path in glossary_files(workspace) for n in read_glossary(path, f"glossary ({where})")]


def _initials(phrase: str) -> str:
    return "".join(w[0] for w in norm(phrase).split() if w not in SKIP)


def match(term: str, name: Name) -> str | None:
    """How `term` matches `name`, or None."""
    if name.alias:
        return "glossary" if norm(term) == norm(name.alias) else None
    t, p = norm(term), norm(name.text)
    if not t or not p:
        return None
    if t == p or t.replace(" ", "") == p.replace(" ", ""):
        return "exact"
    if name.exact_only:
        return None
    if len(t) >= 2 and " " not in t and len(p.split()) > 1 and t == _initials(name.text):
        return "initials"
    if set(_words(term)) <= set(_words(name.text)) and len(p.split()) <= 4:     # a name, not a sentence
        return "word"
    if difflib.SequenceMatcher(None, t, p).ratio() >= 0.8:
        return "close"
    return None


def find(terms: list[str], workspace: Path | None = None) -> list[dict]:
    """For each term: its candidates (best first, one per name and dataset) and a verdict."""
    names = glossaries(workspace) + cached_dictionaries(workspace) + documented()
    results = []
    for term in terms:
        hits, seen = [], set()
        for name in names:
            how = match(term, name)
            key = (norm(name.text), name.where.split(".")[0])     # once per dataset: the dictionary's hit first
            if how and key not in seen:
                seen.add(key)
                hits.append({"how": how, "name": name.text, "where": name.where, "context": name.context})
        dictionaries = {h["where"].split(".")[0] for h in hits if "." in h["where"]}
        hits = [h for h in hits if h["where"] not in dictionaries]   # a cached dictionary outranks its docs' prose
        hits.sort(key=lambda h: (HOW.index(h["how"]), len(h["name"].split())))    # then the shortest names
        sure = [h for h in hits if h["how"] in SURE]
        glossed = [h for h in hits if h["how"] == "glossary"]       # a curated meaning settles the word, even when
        if glossed and len({norm(h["name"]) for h in glossed}) == 1:    # the documentation also uses it ("CLOSED")
            sure = glossed
        best = sure or hits
        places = {h["where"] for h in sure if "." in h["where"]}   # the same value in two dictionaries: ask which
        if sure and len({norm(h["name"]) for h in sure}) == 1 and len(places) <= 1:
            verdict = "USE"
        elif hits:
            verdict = "ASK"
        else:
            verdict = "NOT FOUND"
        nearest = [] if hits else _nearest(term, names)
        results.append({"term": term, "verdict": verdict, "hits": best[:SHOWN] if verdict == "USE" else hits[:SHOWN],
                        "nearest": nearest})
    return results


def _nearest(term: str, names: list[Name], n: int = 3) -> list[str]:
    """The documented names closest in spelling, offered as choices when nothing matches."""
    t = norm(term)
    scored = sorted(((difflib.SequenceMatcher(None, t, norm(x.text)).ratio(), x.text)
                     for x in names if not x.alias and norm(x.text)), reverse=True)
    out = []
    for score, text in scored:
        if score < 0.7 or len(out) == n:
            break
        if text not in out:
            out.append(text)
    return out


def report(results: list[dict], table) -> str:
    """What the agent reads: one table per term and what to do about it."""
    lines = []
    for r in results:
        lines.append(f"\n### {r['term']}: {r['verdict']}")
        if r["hits"]:
            lines += ["", table([[h["name"], h["where"], h["how"], h["context"]] for h in r["hits"]],
                                ["Name", "Where", "Match", "Documented as"])]
        if r["verdict"] == "USE":
            lines.append(f"\nUse {r['hits'][0]['name']!r} and say so in the agreed request.")
        elif r["verdict"] == "ASK" and len(r["hits"]) == 1:
            lines.append(f"\nProbably {r['hits'][0]['name']!r} ({r['hits'][0]['how']} match): confirm with the "
                         "analyst before using it (\"By X, do you mean ...?\").")
        elif r["verdict"] == "ASK":
            lines.append("\nNot sure: the analyst chooses (these as numbered choices, and \"something else\"). Do "
                         "not pick one yourself.")
        else:
            lines.append("\nNot in the documentation or the glossaries" +
                         (f"; closest names: {', '.join(r['nearest'])}." if r["nearest"] else ".") +
                         " Never put it in a filter as it is.")
    still_open = [r["term"] for r in results if r["verdict"] != "USE"]
    if still_open:
        lines.append(f"\nOPEN NAMES: {', '.join(still_open)}. {SETTLE_ORDER}")
    lines.append("\nWhen the analyst confirms what a name means, offer to remember it: one line in glossary.md in "
                 "the workspace, `- <their word>: <column> = <value>` (or the dataset or measure it means).")
    return "\n".join(lines).strip()


# Looking around is welcome while a name is vague; the folder's files are not a dictionary.
EXPLORE = (
    "When no candidate fits, or the analyst is not sure of the name, look around first, as often as you need: `kit.py find "
    "\"<word>\" \"<another word for it>\"` searches the saved data dictionaries loosely, and `kit.py check \"SELECT ...\" "
    "--why \"<reason>\"` proposes a query of your own to the analyst. Do not search, list or open files in this folder to "
    "find a name (old runs, input files, scripts, notes): they are not the data dictionary, and a word found there is not a "
    "value in the data.")

# The one order for settling a name, printed wherever a name is still open. Without it a model that meets an
# unknown name searches the workspace's files (old runs, inputs, notes), where any match is a guess, not the data.
SETTLE_ORDER = (
    "Settle them in this order, and only here: 1. the data dictionary: for every one that may be a member of a "
    "dimension (a product, book, desk, region), one lookup with all of them (`kit.py start \"<the same request>\" --lookup "
    "<dataset>.<column>=<word>,<word> ...`; the dimensions are in the datasets' documentation), which shows the "
    "analyst its query first; 2. then ask the analyst everything still open, "
    "in one message, with the candidates as numbered choices. " + EXPLORE)
