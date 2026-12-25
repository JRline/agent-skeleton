"""`kit brief`: all the kit's documentation and the request's names, in one command (one click in Cline).

Where every command and every file read needs the analyst's click, stage 1 and 2 used to cost five or more:
status, skills, a skill file, describe, describe <dataset>, find, then a lookup per name. `brief` prints them in
one go, in this order:

1. setup (the `status` report: sources, sign-in, next steps);
2. every skill, in full (steps, checks, output);
3. every dataset, in full (`describe <dataset>` for each), and the glossaries (the connectors' and the analyst's);
4. the request's names (`find`): the names the agent passes, plus the request's capitalised words and glossary words;
5. optional lookups of dimension values (`--lookup`), which read names from the data.

Without `--lookup` it reads no data. With it, the agent says so when it asks for the click.
"""
from __future__ import annotations

import re
from pathlib import Path

from agent import connectors
from agent.skills import list_skills

from . import lookup as _lookup, names, status as _status

FULL_DOCS = 3                     # datasets whose whole documentation is included
COMMON = {"what", "how", "why", "show", "give", "list", "which", "the", "is", "are", "did", "does", "do", "please",
          "can", "could", "and", "vs", "by", "for", "of", "in", "on", "at", "to", "from", "i", "we", "me", "my",
          "a", "an", "each", "every", "over", "as", "with", "per", "all", "any", "this", "that", "it", "its", "be",
          "was", "were", "has", "have", "into", "out", "up", "chart", "graph", "plot", "table", "since", "between",
          "extract", "export", "compare", "summarise", "summarize", "get", "find", "calculate", "compute", "draw",
          "break", "analyse", "analyze", "check", "explain", "tell", "pull", "download", "load", "make", "build",
          "excel", "csv", "xlsx", "pdf", "html", "workbook", "spreadsheet", "file", "report", "page", "dashboard",
          "also", "then", "just", "only", "look", "doing", "going", "stuff", "things", "fine", "ok", "okay", "need",
          "want", "like", "about", "should", "would", "will", "there", "here", "what's", "how's", "much", "many"}
MONTHS = {"january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november",
          "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec"}
TIME = MONTHS | {"latest", "lately", "recent", "recently", "now", "today", "yesterday", "current", "currently", "last",
        "previous", "prior", "next", "day", "days", "week", "weeks", "month", "months", "quarter", "quarters",
        "year", "years", "daily", "monthly", "quarterly", "yearly", "end", "start", "trend", "ytd", "mtd", "qtd"}
LOOSE = ("glossary", "exact", "initials", "word")      # a lowercase word counts only on these, never on close spelling
PERIOD = re.compile(r"^(FY\d{2,4}(Q[1-4]|H[12])?|Q[1-4]|H[12]|\d{4}(-\d{2}){0,2})$", re.I)   # dates: rule 01


def request_names(request: str, workspace: Path | None) -> list[str]:
    """Names in the request worth checking: runs of capitalised words or codes ("Harbour View", "HVS")
    and any glossary word it contains. Sentence-initial question words are left out."""
    found = []
    for run in re.findall(r"(?:\b[A-Z][\w&.-]*(?:\s+(?:&\s+)?[A-Z][\w&.-]*)*)", request):
        words = run.split()
        while words and words[0].lower() in COMMON:
            words = words[1:]
        words = [w for w in words if not PERIOD.match(w.strip(".,")) and w.strip(".,").lower() not in MONTHS]
        if len(words) > 1 and names.find([" ".join(words)], workspace)[0]["verdict"] == "NOT FOUND":
            found += words                      # two names side by side, not one phrase
        elif words:
            found.append(" ".join(words))
    text = f" {names.norm(request)} "
    for alias in {n.alias for n in names.glossaries(workspace)}:
        if f" {names.norm(alias)} " in text and alias.lower() not in (f.lower() for f in found):
            found.append(alias)
    for first in re.findall(r"(?:^|[.?!;]\s+)([A-Z][\w-]*)", request):   # capitalised only because a sentence
        if first in found and names.find([first], workspace)[0]["verdict"] == "NOT FOUND":   # starts with it:
            found.remove(first)                           # a verb ("Extract ...", "Also ..."), not a name
    columns = {t for ds in connectors.datasets().values() for c in [*sum(ds.dimensions, []), *ds.columns]
               for t in names._words(c.replace("_", " "))}       # the breakdown ("by store"), not a name
    columns |= {t for name in connectors.datasets() for t in names._words(name.replace("_", " "))}   # a dataset
    lower = {w for w in re.findall(r"\b[a-z][a-z&-]{3,}\b", request)
             if w not in COMMON and w not in TIME and names.norm(w) not in {names.norm(f) for f in found}
             and not set(names._words(w)) & columns}
    for result in names.find(sorted(lower), workspace) if lower else []:   # a name in lower case
        if result["verdict"] != "NOT FOUND" and any(h["how"] in LOOSE for h in result["hits"]):
            found.append(result["term"])
    for phrase in _before_a_kind(request, workspace):   # "the harbour view store": a name nobody wrote in capitals, known
        inside = set(names.norm(phrase).split())       # or not: left out, it would drop out of the request in silence
        if not any(inside <= set(names.norm(f).split()) for f in found):
            found = [f for f in found if not set(names.norm(f).split()) <= inside] + [phrase]
    seen, out = set(), []
    for f in found:
        if names.norm(f) and names.norm(f) not in seen:
            seen.add(names.norm(f))
            out.append(f)
    return out


# Everyday words that stand before a noun without naming anything. Words of one subject do not belong here: `_vocabulary`
# takes those from the dataset files, the skills and the glossaries.
PLAIN = {"biggest", "largest", "smallest", "top", "main", "total", "whole", "entire", "same", "new", "old", "single",
         "other", "another", "certain", "some", "both", "few", "several", "different", "specific", "individual", "first",
         "second", "third", "higher", "lower", "highest", "lowest", "best", "worst", "or", "no", "average", "overall",
         "one", "two", "three", "four", "five", "six", "ten", "own", "our", "their", "your", "his", "her", "its", "these", "those",
         "change", "changed", "changes", "move", "moved", "moves", "movement", "but", "not", "than", "when", "where",
         "who", "if", "so", "within", "across", "under", "above", "below", "inside", "off", "through", "during", "using",
         "use", "used", "drive", "drives", "drove", "driven", "drivers", "caused", "went", "go", "goes", "rose", "rise",
         "fell", "fall", "split", "broken", "down", "including", "excluding", "without", "versus", "against", "towards", "until",
         "after", "before", "it's", "amount", "number", "level", "contributed", "contribute", "most", "more", "less", "least",
         "holds", "hold", "held", "increase", "increased", "decrease", "decreased", "grew", "grow", "growth", "difference",
         "question", "answer", "data", "figure", "figures", "percent", "percentage", "share", "between", "because", "their",
         "they", "them", "been", "being", "had", "know", "see", "help", "us", "let", "highest", "still", "yet", "ever", "each"}


def _vocabulary(workspace: Path | None) -> set[str]:
    """Every word the dataset files, skills and glossaries use: a word of the subject, not an unknown name."""
    texts = [ds.doc() for ds in connectors.datasets().values()] + list(connectors.datasets())
    texts += [f"{s.name} {s.description} {s.when_to_use}" for s in list_skills()]
    texts += [f"{n.alias} {n.text}" for n in names.glossaries(workspace)]
    return {w for t in texts for w in names._words(t)}


def _before_a_kind(request: str, workspace: Path | None = None) -> list[str]:
    """Lower-case words written straight before a kind of thing in the singular: with a column `store_name`, "the harbour
    view store" -> "harbour view". The kinds come from the dataset files (names.kinds). At most three words, ended by any
    everyday word; words the documentation itself uses are no name."""
    kinds, known = names.kinds(), _vocabulary(workspace)
    words, out = re.findall(r"[\w&'-]+|[.,;:?!()]", request), []
    for i, word in enumerate(words):
        if word.lower() not in kinds or (i + 1 < len(words) and words[i + 1].lower() in kinds):
            continue
        run, j = [], i - 1
        while j >= 0 and len(run) < 3 and re.fullmatch(r"[a-z][a-z&-]+", words[j]) \
                and not {words[j]} & (COMMON | TIME | PLAIN):
            run.insert(0, words[j])
            j -= 1
        if not run:
            continue
        whole = " ".join([*run, word])                 # the value may hold the noun itself ("north coast" in column coast)
        hit = names.find([whole], workspace)[0]
        if hit["verdict"] == "USE" and "." in hit["hits"][0]["where"]:        # a value, not the column's own name
            out.append(whole)
        elif not set(names._words(" ".join(run))) <= known:
            out.append(" ".join(run))
    return out


def unplaced(request: str, found: list[str], workspace: Path | None) -> list[str]:
    """The request's lower-case words that match nothing: not everyday words, not in the documentation, not part of a name
    already found. One of them may be a name nobody recognised, so `start` shows them instead of dropping them."""
    known = _vocabulary(workspace) | {w for f in found for w in names._words(f)}
    return [w for w in dict.fromkeys(re.findall(r"\b[a-z][a-z'&-]{2,}\b", request))
            if w not in COMMON | TIME | PLAIN and not set(names._words(w)) <= known]


def matching_skills(request: str) -> list[str]:
    words = set(names._words(request)) - COMMON
    scored = sorted(((len(words & set(names._words(f"{s.name} {s.description} {s.when_to_use}"))), s.name)
                     for s in list_skills()), reverse=True)
    return [name for score, name in scored if score >= 2][:2]


SPEC = "DATASET.COLUMN=WORD,WORD, or DATASET.COLUMN@LEVEL=VALUE for the block under a known node"


def parse_lookup(spec: str) -> tuple[str, str, list[str], tuple[str, str] | None]:
    """`sales.item=red tea,cups` -> (dataset, column, words, None);
    `sales.item@category=Drinks` -> (dataset, column, [], ("category", "Drinks")): the block under a node;
    `sales.item@category=Drinks=tea` -> both: words matched inside that block."""
    m = re.match(r"\s*([\w.]+)\.(\w+)\s*(?:@\s*(\w+)\s*=\s*([^=]+?))?\s*(?:=\s*(.*))?$", spec)
    if not m:
        raise ValueError(f"--lookup {spec!r}: write {SPEC}.")
    under = (m.group(3), m.group(4).strip()) if m.group(3) else None
    return m.group(1), m.group(2), [w.strip() for w in (m.group(5) or "").split(",") if w.strip()], under


def brief(request: str, extra_names: list[str], lookups: list[str], runs: Path, state: Path, command: str,
          table, describe, skills, log=None) -> str:
    workspace = runs.parent
    specs = [parse_lookup(s) for s in lookups]               # a mistyped spec fails before anything is read
    out = ["KIT BRIEF: setup, skills, datasets and the request's names in one command. Do not run status, skills, "
           "describe or find separately for this request: everything they print is here.", "",
           "## 1. Setup", "", _status.report(runs, state, command)]
    from agent import config
    fits = matching_skills(request)
    out += ["", "## 2. Skills (all of them, in full: no skill file needs opening)", "", skills(),
            f"\nSkills whose words match the request: {', '.join(fits)}." if fits else ""]
    for path in sorted(config.SKILLS_DIR.glob("*.md")):
        if not path.name.startswith("_"):
            out += ["", f"### Skill {path.stem}", "", path.read_text(encoding="utf-8").split("---", 2)[-1].strip()]
    out += ["", "## 3. Datasets and glossaries (all of them, in full)", "", describe(None)]
    for name in sorted(connectors.datasets()):
        out += ["", describe(name)]
    for where, path in names.glossary_files(workspace):
        out += ["", f"### Glossary ({where})", "", path.read_text(encoding="utf-8").strip()]
    terms = list(dict.fromkeys(extra_names + request_names(request, workspace)))
    out += ["", "## 4. Names in the request (documentation and glossaries; no data read)", ""]
    results = names.find(terms, workspace) if terms else []
    for r in results if log else []:
        log(r["term"], r["verdict"], [h["name"] for h in r["hits"]] or r["nearest"],
            r["hits"][0]["how"] if r["hits"] else "")
    out.append(names.report(results, table) if terms else
               "(no names to check: pass them with --names if the request has any)")
    if specs:
        out += ["", "## 5. Lookups (names read from the data)"]
        for dataset, column, words, under in specs:
            try:
                out += ["", f"### {dataset}.{column}", "", _lookup.report(dataset, column, words, state, table,
                                                                         under=under, log=log)]
            except (ValueError, OSError) as e:
                out += ["", f"### {dataset}.{column}", "", f"! {e}"]
    out += ["", "NEXT: agree the request from this brief (rule 01, stage 2). If a name is still ASK or NOT FOUND and "
            "is a member of a dimension, one more brief with every lookup at once: "
            f"`{command} brief \"<request>\" --lookup {SPEC.split(', or')[0]} ...`."]
    return "\n".join(line for line in out if line is not None)
