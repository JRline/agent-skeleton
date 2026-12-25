"""`kit lookup`: the values a dimension really has in the data, to settle a name before the script is written.

`kit find` reads the documentation; the real names are rarely documented in full. An
analyst would open the data dictionary; the agent runs this. It is one small query the kit writes itself (never
the agent), sent after the analyst's yes like any other: the distinct values of the column's hierarchy path (`<top level> > <level> > <column>`), with the
dataset's default filters, from the dataset or from the dimension view its documentation names (`dictionary:`).
Names only, never amounts. The values are kept for a day (`.kit/lookups/`), so asking about another word in the
same column reads nothing more. Matching the analyst's words happens here in Python (exact, initials, shared word,
close spelling): analysis queries never match names (runner.fuzzy_problem refuses LIKE and the like).
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from agent import connectors, datalake
from agent.connectors import FIXED, SCAN, Column

from . import filters, gate, names, private_folder, scan

FRESH_S = 24 * 3600
SHOWN = 20


def build(dataset: str, column: str, where: list[str] | None = None) -> tuple[str, list[str], str]:
    """The lookup query for one dimension column: (sql, the hierarchy path it selects, the dataset it reads)."""
    found = connectors.datasets()
    ds = found.get(dataset)
    if ds is None:
        raise ValueError(f"Unknown dataset: {dataset}. Known: {', '.join(sorted(found)) or 'none'}.")
    levels = ds.hierarchy(column)
    if not levels:
        known = "; ".join(" > ".join(h) for h in ds.dimensions) or "none (the dataset file lists no dimensions)"
        raise ValueError(f"{column} is not a dimension of {dataset} that can be looked up. Its dimensions: {known}.")
    source = found.get(ds.dictionary) if ds.dictionary else ds
    if source is None:
        raise ValueError(f"{dataset} names {ds.dictionary} as its dictionary, which is not an enabled dataset: "
                         "tell the kit's administrator.")
    limits = filters.clause(source, where, listed=levels)      # raises when a required filter has no value
    sql = (f"SELECT {', '.join(levels)} FROM {source.name}" + (f" WHERE {limits}" if limits else "")
           + f" GROUP BY {', '.join(levels)}")
    datalake.check_required_filters(sql, datalake.required_filters())
    return sql, levels, source.name


def values(dataset: str, column: str, state: Path, refresh: bool = False,
           where: list[str] | None = None) -> tuple[list[list[str]], list[str], dict]:
    """The distinct hierarchy paths for a column (from the cache when fresh) and how they were read."""
    import pandas as pd
    if (listed := _listed(dataset, column, state)) is not None:
        return listed
    try:
        sql, levels, source = build(dataset, column, where)
    except filters.NeedsFilter as e:
        raise filters.explain(e, connectors.datasets()[dataset], state) from None
    from . import profile
    whole = profile.dictionary(state, dataset)       # today's profile cached the whole dictionary: no query
    if not refresh and whole is not None and set(levels) <= set(whole.columns):
        rows = sorted(whole[levels].drop_duplicates().values.tolist())
        return rows, levels, {"sql": "(the data dictionary cached by today's profile)", "source": source,
                              "seconds": 0, "at": profile.cached(state, dataset)["at"], "cached": True}
    folder = private_folder(state) / "lookups"
    folder.mkdir(exist_ok=True)
    stem = f"{dataset}__{levels[-1]}"
    path, meta_path = folder / f"{stem}.csv", folder / f"{stem}.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
    if source != dataset and any(q in gate.asked for q in profile.queries(dataset)):
        raise gate.Waits("read from the data dictionary once the analyst has said yes to it.")   # no second query for it
    if refresh or meta.get("sql") != sql or time.time() - meta.get("at", 0) > FRESH_S or not path.is_file():
        started = time.monotonic()
        gate.send(sql, path)
        meta = {"sql": sql, "at": time.time(), "source": source, "seconds": round(time.monotonic() - started, 2)}
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
    df = pd.read_csv(path, dtype=str, keep_default_na=False)[levels].drop_duplicates()
    rows = sorted(df.values.tolist())
    return rows, levels, meta


def _listed(dataset: str, column: str, state: Path) -> tuple[list[list[str]], list[str], dict] | None:
    """What the dataset's column list says about this column, before any query: a Fixed column's values, or the reason
    there is nothing the kit can look up itself. None: the dictionary or the dimensions answer it, as for a file with no list."""
    from . import profile
    ds = connectors.datasets().get(dataset)
    marked = ds.column(column) if ds else None
    if marked is None and ds and ds.columns and not ds.hierarchy(column):
        own = scan.how(ds, Column(filters.plain(column), kind=SCAN))
        raise scan.Look(f"RECOMMENDATION: {column} is not in the column list of {dataset}. Use a listed column when one fits: "
                        f"{', '.join(ds.columns)}. If none does, go on with {column}: {own}")
    if marked is None or (ds.hierarchy(column) and profile.dictionary(state, dataset) is not None):
        return None
    if marked.kind == FIXED:
        return [[v] for v in marked.values], [marked.name], {"sql": "(none: the data specification lists the values)",
                                                             "source": f"the column list of {dataset}", "at": time.time()}
    if marked.kind != SCAN:
        raise ValueError(f"{marked.name} has neither Fixed nor Scan in the column list of {dataset}, so its values are not listed.")
    if ds.hierarchy(column) and ds.dictionary:
        return None
    raise scan.Look(f"VALUES TO READ: {scan.how(ds, marked)}")


def nodes(term: str, rows: list[list[str]], levels: list[str]) -> list[dict]:
    """Every node of the hierarchy, at any level of the path, whose name matches the word, best first, each with its
    block: the rows (down to the looked-up column) under it. A word may name a whole group; matching only the leaves would hide
    that the analyst meant all of it."""
    hits = {}
    for i, level in enumerate(levels):
        for value in sorted({r[i] for r in rows}):
            how = names.match(term, names.Name(value, "", ""))
            if how is None and len(names.norm(term)) > 1 and names.norm(term) in names.norm(value):
                how = "word"                                   # inside a longer name
            if how:
                block = [r for r in rows if r[i] == value]
                hits[(i, value)] = {"how": how, "level": level, "depth": i, "value": value, "path": block[0][:i],
                                    "block": block}
    return sorted(hits.values(), key=lambda h: (names.HOW.index(h["how"]), -h["depth"], len(h["value"])))


def verdict(hits: list[dict]) -> str:
    exact = {(h["level"], h["value"]) for h in hits if h["how"] == "exact"}
    return "USE" if len(exact) == 1 else "ASK" if hits else "NOT FOUND"


def _members(block: list[list[str]], n: int = 8) -> str:
    leaves = list(dict.fromkeys(r[-1] for r in block))
    return ", ".join(leaves[:n]) + (f" (+{len(leaves) - n} more)" if len(leaves) > n else "")


def _under(rows: list[list[str]], levels: list[str], under: tuple[str, str]) -> list[list[str]]:
    """The block under a known node (its level, its name): its rows only. The node must exist exactly."""
    level, value = under
    if level not in levels:
        raise ValueError(f"{level} is not above this column; its path is {' > '.join(levels)}.")
    i = levels.index(level)
    block = [r for r in rows if r[i] == value]
    if not block:
        known = sorted({r[i] for r in rows})
        raise ValueError(f"no {level} is exactly {value!r}; the {level} values are: {', '.join(known[:30])}. "
                         "Settle the node first (look up that level).")
    return block


def report(dataset: str, column: str, terms: list[str], state: Path, table, refresh: bool = False,
           under: tuple[str, str] | None = None, log=None, where: list[str] | None = None) -> str:
    rows, levels, meta = values(dataset, column, state, refresh, where)
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(meta["at"]))
    lines = [f"Looked up {' > '.join(levels)} of {dataset} in the data: {len(rows):,} {levels[-1]} paths (read from "
             f"{meta['source']} at {when}; kept for a day, `--refresh` reads again). Names only, no amounts.", "",
             f"Query: `{meta['sql']}`"]
    if under:
        rows = _under(rows, levels, under)
        lines.append(f"\nThe block under {under[0]} = {under[1]!r}: {len(rows):,} {levels[-1]} values.")
    if not terms:
        lines += ["", table(rows[:100], levels)]
        if len(rows) > 100:
            lines.append(f"\nFirst 100 of {len(rows):,}: give words, or a node to look under, to narrow it down.")
        if under:
            lines.append(f"\nDecide with the analyst: the whole block ({under[0]} = '{under[1]}') or some of its "
                         f"{levels[-1]} values ({levels[-1]} IN (...)). Never pick members by a pattern.")
        return "\n".join(lines)
    for term in terms:
        hits = nodes(term, rows, levels)
        found = verdict(hits)
        if found == "USE":
            hits = [h for h in hits if h["how"] == "exact"]
        lines.append(f"\n### {term}: {found}")
        if log:                  # a word that is exactly a block's name means the whole block; the check's message says so
            selector = any(hits and hits[0]["level"] in g for g in connectors.datasets()[dataset].required)
            block = found == "USE" and hits[0]["depth"] < len(levels) - 1 and not selector   # chosen, not narrowed
            options = ([f"{hits[0]['level']} = {hits[0]['value']}, all {len(hits[0]['block'])} {levels[-1]} values"] if block else
                       [f"{h['level']} = {h['value']}" for h in hits])
            log(term, found, options, hits[0]["how"] if hits else "")
        if hits:
            lines += ["", table([[h["level"], h["value"], " > ".join(h["path"]) or "(top)", len(h["block"]),
                                  _members(h["block"]), h["how"]] for h in hits[:SHOWN]],
                                ["Level", "Name", "Under", f"{levels[-1]} values", "Block", "Match"])]
            if len(hits) > SHOWN:
                lines.append(f"\n{len(hits):,} nodes match; the first {SHOWN} are shown: ask for a narrower word.")
        if found == "USE":
            h = hits[0]
            if h["depth"] == len(levels) - 1:
                lines.append(f"\nUse {h['level']} = '{h['value']}' and say so in the title or the Names line.")
            else:
                lines.append(f"\n{term!r} names a whole block: {h['level']} = '{h['value']}', holding "
                             f"{len(h['block'])} {levels[-1]} values. Use all of it, unless the analyst asked for "
                             f"some: then {levels[-1]} IN (...) with the ones they pick.")
        elif found == "ASK" and len(hits) == 1:
            lines.append(f"\nProbably {hits[0]['level']} = '{hits[0]['value']}' ({hits[0]['how']} match): confirm "
                         "with the analyst before using it.")
        elif found == "ASK":
            lines.append("\nAsk the analyst which they mean, with these as numbered choices (where each sits and "
                         "what its block holds help them choose), and \"none of these\". Do not pick one yourself.")
        else:
            lines.append(f"\nNo node of {' > '.join(levels)} matches. Tell the analyst it is not there; offer to list "
                         f"the block under a node they know (`--under <level>=<value>`), or another dimension "
                         f"(`kit.py describe {dataset}` lists them). Never filter on it, and do not search the "
                         f"folder's files for it: the lookup has read the data dictionary.")
    lines.append("\nThe script then filters on exact values the analyst confirmed: a node (= its whole block) or "
                 "members (IN), never a pattern (LIKE). Offer to remember a confirmed meaning in glossary.md.")
    return "\n".join(lines)
