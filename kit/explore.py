"""`kit explore`: look around in the data dictionaries while the request is still vague.

`find` and `lookup` settle a name the analyst is sure of. When they are not ("the hedge fund book, or something like
it"), an analyst browses: reads the dictionary, tries other words, looks at a table's columns. This verb does that, as
often as needed, before the request is agreed. Four steps, each dearer than the one before:

1. **Names, free.** Words are matched loosely against every dataset's dictionary view, its column names (also the ones
   its file does not describe) and the glossaries. Nothing close, or no word given: what each level holds.
2. **A light profile, free** (`--in <dataset>`, `--column <column>`): dates and levels from the small views, and a
   sample of at most SAMPLE rows within the dataset's default filters, so the server stops early whatever the size of
   the table. It counts: how filled each column is, how many values it has. It lists values only of columns the
   dataset's file declares as names (dimensions, filters, dates), never an amount.
3. **The names inside an agreed range, free** (`--column <column> --where "<date column>=<date>" ...`): every value of a
   column with its row count, GROUP BY within those filters (at most MAX_DAYS days). "Which books are there on that
   date?" is answered whole, not from a sample. A column that turns out to hold numbers and is not declared as names is
   not shown: it may be an amount.
4. **Everything else, after the analyst's `run <code>`**: every value of an undeclared column over the whole default
   partition, a longer range, or a column of numbers. It may read a lot, or show amounts nobody has described. For a source with a sign-in the
   broker makes the code and sends only that query (kit/approval.py).

The kit writes every query. Results are kept for a day in `.kit/profiles/`. Exploring settles nothing by itself: the
analyst chooses, and only a word from their request must be answered in the script.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import time
from datetime import date
from pathlib import Path

from agent import connectors, datalake

from . import broker, lookup, names, private_folder, profile, runner

SAMPLE = 10_000             # rows a light profile may read from the dataset itself
VALUES_MAX = 5_000          # values read of one column in a range or after the analyst's code (the most frequent ones)
MAX_DAYS = 31               # the longest date range read without a code
SHOWN = 12                  # matches per word
LEVEL_SHOWN = 40            # names per level when the dictionary itself is listed
PENDING = "explore.json"    # in .kit/: the query waiting for the analyst's code
GENERIC = {"book", "desk", "portfolio", "business", "line", "product", "division", "unit", "team", "area", "group",
           "name", "code", "type", "data", "total", "something", "like", "any", "all", "other"}


# ---------------------------------------------------------------- the queries (the broker builds them again)

def _plain(column: str) -> str:
    if not re.fullmatch(r"[^\W\d]\w*", column):
        raise ValueError(f"{column!r}: the kit cannot read a column with this name.")
    return column


def _where(ds, chosen: dict[str, str] | None = None) -> str:
    """The dataset's default filters (one on a column in `chosen`, column -> condition, gives way to it), and a condition that keeps every value of a required column with no default
    (nothing is added up here, so mixing scenarios is harmless). A partition with no default is refused: the query
    could then read every partition."""
    chosen = chosen or {}
    terms = [t.strip() for t in re.split(r"\s+AND\s+", ds.defaults, flags=re.I) if t.strip()]
    terms = [t for t in terms if not any(re.match(rf"{re.escape(c)}\b", t, re.I) for c in chosen)] + list(chosen.values())
    for options in ds.required:
        cols = [c for c in options if c != "GROUP BY"]
        if any(c.lower() in {k.lower() for k in chosen} for c in cols) or any(re.search(rf"\b{re.escape(c)}\b", ds.defaults, re.I) for c in cols):
            continue
        if "GROUP BY" not in options:
            raise ValueError(f"{ds.name} needs a filter on {' or '.join(cols)} with no default value: the kit's "
                             "administrator adds one to its default_filters.")
        terms.append(f"{cols[0]} = {cols[0]}")
    return " AND ".join(terms)


def declared(ds) -> list[str]:
    """The columns the dataset's file declares as names: a light profile may list their values."""
    cols = [c for levels in ds.dimensions for c in levels] + [c for g in ds.required for c in g if c != "GROUP BY"]
    return list(dict.fromkeys(cols + [c for c in (ds.partition_column, ds.date_column) if c]))


def _is_declared(ds, column: str) -> bool:
    return column.lower() in {c.lower() for c in declared(ds)}


def conditions(ds, where: list[str]) -> tuple[dict[str, str], bool]:
    """The `--where` items (`column=value`; `date=first..last`; one column given twice means either value) as SQL
    conditions on declared columns, and whether they make the range narrow enough to read without a code."""
    given: dict[str, list[str]] = {}
    for item in where:
        name, sep, value = (x.strip() for x in item.partition("="))
        column = next((c for c in declared(ds) if c.lower() == name.lower()), None)
        if not sep or not value or "\\" in value:
            raise ValueError(f"--where {item!r}: write <column>=<value>, or <date column>=<first>..<last>.")
        if column is None:
            raise ValueError(f"--where {item!r}: filter on a column the dataset's file declares: {', '.join(declared(ds))}.")
        given.setdefault(column, []).append(value)
    out, days = {}, None
    for column, values in given.items():
        if column == ds.date_column:
            first, _, last = values[0].partition("..")
            if len(values) == 1 and last:
                a, b = _day(first), _day(last)
                out[column], days = f"{column} BETWEEN '{a}' AND '{b}'", (b - a).days + 1
                continue
            values = [str(_day(v)) for v in values]
            days = len(values)
        quoted = ", ".join("'" + v.replace("'", "''") + "'" for v in values)
        out[_plain(column)] = f"{column} = {quoted}" if len(values) == 1 else f"{column} IN ({quoted})"
    return out, bool(out) and (days is not None and days <= MAX_DAYS if ds.date_column else True)


def _day(text: str) -> date:
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        raise ValueError(f"{text!r} is not a date: write YYYY-MM-DD.") from None


def build(dataset: str, part: str, column: str = "", columns: list[str] | None = None,
          where: list[str] | None = None) -> str:
    """One of the queries explore sends without a code: `columns` (no rows, only the table's column names), `sample`
    (counts per column), `top` (a declared column's values in the sample) or `range` (a column's values in a range narrow
    enough, given as `where`)."""
    ds = profile._dataset(dataset)[0]
    if part == "range":
        if not conditions(ds, where or [])[1]:
            raise ValueError("this range is too wide to read without the analyst's code.")
        return values_sql(dataset, column, where)
    where = _where(ds)
    if part == "columns":
        return f"SELECT * FROM {ds.name} WHERE {where + ' AND ' if where else ''}1 = 0"
    inner = lambda cols: (f"(SELECT {', '.join(map(_plain, cols))} FROM {ds.name}" + (f" WHERE {where}" if where else "")
                          + f" LIMIT {SAMPLE}) AS s")
    if part == "sample" and columns:
        counts = ", ".join(f"COUNT({c}) AS filled_{i}, COUNT(DISTINCT {c}) AS values_{i}" for i, c in enumerate(columns))
        return f"SELECT COUNT(*) AS rows_read, {counts} FROM {inner(columns)}"
    if part == "top" and _is_declared(ds, column):
        return f"SELECT {_plain(column)}, COUNT(*) AS rows_read FROM {inner([column])} GROUP BY {column}"
    raise ValueError(f"{column or part}: not something explore reads without the analyst's code.")


def values_sql(dataset: str, column: str, where: list[str] | None = None) -> str:
    """Every value of one column with its row count, the most frequent first, within the default filters and `where`."""
    ds = profile._dataset(dataset)[0]
    where = _where(ds, conditions(ds, where or [])[0])
    return (f"SELECT {_plain(column)}, COUNT(*) AS rows_read FROM {ds.name}" + (f" WHERE {where}" if where else "")
            + f" GROUP BY {column} ORDER BY COUNT(*) DESC LIMIT {VALUES_MAX}")


# ---------------------------------------------------------------- reading, once a day

def _read(state: Path, dataset: str, what: str, sql: str, made: dict | None = None, approved: str | None = None):
    """The result of one explore query (a DataFrame of text), from the copy kept for a day when it is the same one."""
    import pandas as pd
    folder = private_folder(state) / "profiles"
    folder.mkdir(exist_ok=True)
    path, meta = folder / f"{dataset}__explore_{what}.csv", folder / f"{dataset}__explore_{what}.json"
    try:
        kept = json.loads(meta.read_text(encoding="utf-8")) if meta.is_file() else {}
    except ValueError:
        kept = {}
    if kept.get("sql") != sql or time.time() - kept.get("at", 0) > profile.FRESH_S or not path.is_file():
        if broker.state_of(state) == "old":
            raise ValueError("the broker was started before the kit was updated, so it cannot send this query. Run "
                             "`kit.py status` for the steps the analyst takes to restart it.")
        runner.send(sql, path, approved, made)
        meta.write_text(json.dumps({"sql": sql, "at": time.time()}), encoding="utf-8")
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def _kept(state: Path, dataset: str, what: str, sql: str) -> bool:
    meta = state / "profiles" / f"{dataset}__explore_{what}.json"
    try:
        kept = json.loads(meta.read_text(encoding="utf-8")) if meta.is_file() else {}
    except ValueError:
        return False
    return kept.get("sql") == sql and time.time() - kept.get("at", 0) <= profile.FRESH_S


def columns(state: Path, dataset: str) -> list[str]:
    """The columns the table really has, also those its file does not describe. No rows are read."""
    return list(_read(state, dataset, "columns", build(dataset, "columns"),
                      {"kind": "explore", "dataset": dataset, "part": "columns"}).columns)


def subjects() -> list[str]:
    """The datasets worth exploring: not the small views that serve another one."""
    found = connectors.datasets()
    views = {d.dictionary for d in found.values()} | {profile._dates_spec(d)[0] for d in found.values() if d.dates}
    return [n for n in sorted(found) if n not in views]


def _paths(state: Path, dataset: str) -> list[tuple[list[str], list[list[str]]]]:
    """Each hierarchy of a dataset with its paths, from its dictionary view: the copy today's profile keeps, or, when
    the view is too large for that, one lookup per hierarchy."""
    ds = profile._dataset(dataset)[0]
    if not ds.dictionary:
        raise ValueError(f"has no dictionary view, so its names were not searched (`kit.py lookup {dataset} <column> "
                         "<words>` reads one column from the dataset itself).")
    profile.read(dataset, state)
    whole = profile.dictionary(state, dataset)
    if whole is not None:
        return [(h, sorted(whole[h].drop_duplicates().values.tolist())) for h in ds.dimensions]
    return [(h, lookup.values(dataset, h[-1], state)[0]) for h in ds.dimensions]


# ---------------------------------------------------------------- matching, looser than `find`

def _shared(term: str, name: str) -> list[str]:
    """The term's words that also appear in the name, allowing for another ending or a slip ("finance", "financing")."""
    theirs, out = names._words(name), []
    for t in names._words(term):
        if t in GENERIC or t in names.SKIP or len(t) < 2:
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
    if (len(t) >= 3 or re.search(r"\d", t)) and t in names.norm(name.text).replace(" ", "") and t not in GENERIC:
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


# ---------------------------------------------------------------- what the agent reads

NEXT = ("Explore again with other words as often as you need (`kit.py explore \"<word>\" \"<word>\"`); `kit.py explore "
        "--in <dataset>` shows a table's columns. Then show the analyst the likely names as numbered choices, each with "
        "where it sits, and let them choose: never choose for them.")


def search(terms: list[str], state: Path, workspace: Path, table, only: str | None = None) -> str:
    """Step 1: every dictionary, column name and glossary, for each word; the dictionaries themselves when a word has
    no match or none is given."""
    chosen, tree, cols, skipped = [only] if only else subjects(), {}, {}, []
    for d in chosen:
        for target, read in ((tree, lambda: _paths(state, d)), (cols, lambda: columns(state, d))):
            try:
                target[d] = read()
            except (ValueError, OSError, datalake.LakeError) as e:
                skipped.append(f"- {d}: {e}")
    pool = [(n, "", "") for n in names.glossaries(workspace)]
    for d, hierarchies in tree.items():
        seen = set()
        for levels, rows in hierarchies:
            for i, level in enumerate(levels):
                holds = {}
                for r in rows:
                    holds.setdefault(tuple(r[: i + 1]), set()).add(r[-1])
                for path, members in holds.items():
                    if path[-1] and (level, path[-1]) not in seen:
                        seen.add((level, path[-1]))
                        inside = f"{len(members)} {levels[-1]}" if i + 1 < len(levels) else ""
                        pool.append((names.Name(path[-1], f"{d}.{level}", ""), " > ".join(path[:-1]), inside))
    for d, found in cols.items():
        listed = _documented(d)
        pool += [(names.Name(c.replace("_", " "), f"{d}, a column", ""), "" if c.lower() in listed else
                  "not described in the dataset's file", "") for c in found]
    lines = [f"EXPLORE (names only, no amounts). Searched: {', '.join(tree) or 'no dictionary'}."]
    missed = []
    for term in terms:
        hits = sorted(((*got, len(n.text), n, under, inside) for n, under, inside in pool if (got := closeness(term, n))),
                      key=lambda h: (h[0], bool(re.search(r"[A-Z\d][_-][A-Z\d]", h[3].text)), h[2]))     # codes last
        lines.append(f"\n### {term}: " + (f"{len(hits)} possible name{'s' * (len(hits) != 1)}" if hits else "nothing close"))
        if hits:
            lines += ["", table([[n.text, n.where, under, inside, why] for _, why, _, n, under, inside in hits[:SHOWN]],
                                ["Name", "Where", "Under", "Holds", "Match"])]
            if len(hits) > SHOWN:
                lines.append(f"\nThe first {SHOWN} of {len(hits)}: a narrower word shows the rest.")
        else:
            missed.append(term)
    if missed or not terms:
        lines += ["", (f"Nothing is close to {', '.join(missed)}. " if missed else "") + "What the dictionaries hold (pick "
                  "the names that could be what the analyst means, or try a word of the business instead):"]
        for d, hierarchies in tree.items():
            lines.append(f"\n{d}")
            for levels, rows in hierarchies:
                lines += [f"- {level} ({len(vals)}): " + "; ".join(vals[:LEVEL_SHOWN])
                          + (f"; ... (`kit.py lookup {d} {level}` lists more)" if len(vals) > LEVEL_SHOWN else "")
                          for i, level in enumerate(levels) for vals in [sorted({r[i] for r in rows if r[i]})]]
    if skipped:
        lines += ["", "Not searched:", *skipped]
    return "\n".join([*lines, "", NEXT])


def _documented(dataset: str) -> set[str]:
    ds = profile._dataset(dataset)[0]
    return {c.lower() for c in declared(ds)} | {t.lower() for t in re.findall(r"`(\w+)`", ds.body)}


def describe(dataset: str, state: Path, table) -> str:
    """Step 2 for a table: its dates and levels, and each column's fill and number of values in a sample."""
    ds, found = profile._dataset(dataset)[0], columns(state, dataset)
    lines = [profile.report(dataset, profile.read(dataset, state), table), ""]
    readable = [c for c in found if re.fullmatch(r"[^\W\d]\w*", c)]
    got, why = None, ""
    try:
        got = _read(state, dataset, "sample", build(dataset, "sample", columns=readable),
                    {"kind": "explore", "dataset": dataset, "part": "sample", "columns": readable}).iloc[0]
    except (ValueError, OSError, datalake.LakeError) as e:
        why = f"The sample could not be read: {e}"
    n = int(got["rows_read"]) if got is not None else 0
    lines += [f"### Columns of {dataset}", "", why or (
        f"From a sample of {n:,} rows" + (f" (the first the server returned, so not representative; the table may "
                                          "hold more)" if n >= SAMPLE else " (all the rows there are)")
        + (f" within {ds.defaults}" if ds.defaults else "") + ". Counts only."), ""]
    documented, rows = _documented(dataset), []
    for c in found:
        i = readable.index(c) if c in readable else None
        blank = f"{(n - int(got[f'filled_{i}'])) / n:.0%}" if n and i is not None else "?"
        rows.append([c, "yes" if c.lower() in documented else "NO", blank,
                     got[f"values_{i}"] if n and i is not None else "?"])
    lines += [table(rows, ["Column", "In the dataset's file", "Blank", "Values in the sample"]), "",
              f"The values of one column: `kit.py explore --in {dataset} --column <column>`; every value inside the range "
              "already agreed: add `--where \"" + (ds.date_column or "<column>") + "=<value>\" \"<column>=<value>\"`. These counts describe a sample: "
              "never put them in an answer."]
    return "\n".join(lines)


def _numbers(values: list[str]) -> bool:
    """Whether a column holds numbers only: then it may be an amount."""
    filled = [v for v in values if v != ""]
    return bool(filled) and all(re.fullmatch(r"-?\d+(\.\d*)?([eE][-+]?\d+)?", v) for v in filled)


def column(dataset: str, name: str, terms: list[str], state: Path, table, command: str, code: str | None = None,
           where: list[str] | None = None) -> str:
    """The values of one column: all of them inside a narrow range (`where`), or from the sample when the dataset's file
    declares it; else all of them after the analyst's code."""
    ds, found = profile._dataset(dataset)[0], columns(state, dataset)
    real = next((c for c in found if c.lower() == name.lower()), None)
    if real is None:
        raise ValueError(f"{dataset} has no column {name}. Its columns: {', '.join(found)}.")
    where, narrow, shown = where or [], False, ""
    if where:
        narrow, shown = conditions(ds, where)[1], " and ".join(where)
        if narrow and not code:
            what, sql = f"range_{real}", values_sql(dataset, real, where)
            df = _read(state, dataset, what, sql,
                       {"kind": "explore", "dataset": dataset, "part": "range", "column": real, "where": where})
            if not _is_declared(ds, real) and _numbers(df[real].tolist()):
                (state / "profiles" / f"{dataset}__explore_{what}.csv").unlink(missing_ok=True)
                narrow = False                    # an undeclared column of numbers: not shown without the code
        elif narrow:
            narrow = False                        # with a code: the approved query below
    if narrow:
        head = (f"Every value of {dataset}.{real} where {shown} (and the default filters), with its number of rows. "
                + ("" if len(df) else "No rows: the date may not be loaded, or no row has these names. ")
                + ("" if _is_declared(ds, real) else "The dataset's file does not describe this column: what it means is "
                   "the analyst's to confirm. ")
                + (f"Only the {VALUES_MAX:,} most frequent are here." if len(df) >= VALUES_MAX else ""))
    elif _is_declared(ds, real) and not where:
        df = _read(state, dataset, f"top_{real}", build(dataset, "top", real),
                   {"kind": "explore", "dataset": dataset, "part": "top", "column": real})
        head = (f"Values of {dataset}.{real} in a sample of at most {SAMPLE:,} rows, so some may be missing"
                + (f": `kit.py lookup {dataset} {real}` lists them all" if ds.hierarchy(real) else "") + ".")
    else:
        sql = values_sql(dataset, real, where)
        if not _kept(state, dataset, f"values_{real}", sql):
            text = (f'# %% Values of {dataset}.{real}\nrun_sql("""{sql}""", source="{ds.connector}")\n')
            if not code:
                return _ask(state, dataset, real, terms, sql, text, ds, command, where)
            token = _approved(state, code, text)
            try:
                _read(state, dataset, f"values_{real}", sql, approved=token)
            finally:
                if token:
                    broker.send(state, {"op": "end", "run": token})
        df = _read(state, dataset, f"values_{real}", sql)
        head = (f"Values of {dataset}.{real}{' where ' + shown if shown else ''}, read with the analyst's code"
                + ("" if _is_declared(ds, real) else ". The dataset's file does not declare them as names: what they mean is "
                   "the analyst's to confirm") + ". Kept for a day: another word needs no new code."
                + (f" Only the {VALUES_MAX:,} most frequent are here." if len(df) >= VALUES_MAX else ""))
    df["rows_read"] = df["rows_read"].astype(int)
    rows = df.sort_values("rows_read", ascending=False).values.tolist()
    lines = [head]
    for term in terms:
        hits = sorted((*got, *r) for r in rows if (got := closeness(term, names.Name(str(r[0]), "", ""))))
        lines += [f"\n### {term}: " + (f"{len(hits)} possible" if hits else "nothing close"), ""]
        if hits:
            lines.append(table([[v, k, why] for _, why, v, k in hits[:SHOWN]], [real, "Rows", "Match"]))
    if not terms:
        lines += ["", table([[v or "(blank)", k] for v, k in rows[:LEVEL_SHOWN]], [real, "Rows"])]
        if len(rows) > LEVEL_SHOWN:
            lines.append(f"\nThe first {LEVEL_SHOWN} of {len(rows):,}: add words to search the rest.")
    return "\n".join([*lines, "", NEXT])


# ---------------------------------------------------------------- the analyst's code for an undescribed column

RULE = "-" * 40


def _ask(state: Path, dataset: str, name: str, terms: list[str], sql: str, text: str, ds, command: str,
         where: list[str]) -> str:
    """The message that asks for the code. The broker makes it for a source with a sign-in, as for a script's plan."""
    windowed = ds.connector in datalake.needs_login()
    if windowed:
        reply = broker.send(state, {"op": "plan", "text": text, "script": f"values of {dataset}.{name}"})
        if reply is None or not reply["ok"]:
            raise ValueError("the broker did not take this query: " + (reply["error"] if reply else "it is not running")
                             + ". `kit.py status` prints the analyst's steps.")
        code = reply["code"]
    else:
        code = runner.sha(text)[:6]
    (private_folder(state) / PENDING).write_text(json.dumps({"sha": runner.sha(text), "code": None if windowed else code}),
                                                 encoding="utf-8")
    words = "".join(f' "{t}"' for t in terms)
    limits = " --where" + "".join(f' "{w}"' for w in where) if where else ""
    return "\n".join([
        "EXPLORE WAITS: nothing was read. Send the analyst the message between the lines, exactly as written, and wait.",
        RULE, f"**[Workflow 2/5 · Agree the request]** To see the values of `{name}` in {dataset}, the kit would read the table "
        "with this query (values and row counts, no other column). It asks because the range is wide, or the column may hold "
        "amounts or something the dataset's file does not describe:", "",
        "```sql", runner.pretty(sql), "```", "",
        f"**To approve:** Reply `run {code}` to read them, or tell me what to do instead.", RULE,
        f"Only when the analyst replies `run {code}`: {command} explore{words} --in {dataset} --column {name}{limits} --plan {code}"])


def _approved(state: Path, code: str, text: str) -> str | None:
    """Use the code once, for the query it was shown for: the broker's token, or None for a source without sign-in."""
    path, code, sha = state / PENDING, code.strip().lower(), runner.sha(text)
    waiting = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if waiting.get("sha") != sha or (waiting["code"] and waiting["code"] != code):
        raise ValueError("this code is not for this query. Run the command without --plan, send the analyst its message, "
                         "and use the code they reply with.")
    token = None
    if not waiting["code"]:
        reply = broker.send(state, {"op": "begin", "code": code, "sha": sha})
        if reply is None or not reply["ok"]:
            raise ValueError("nothing was read: " + (reply["error"] if reply else "the broker is not running.")
                             + " Run the command without --plan for a new code.")
        token = reply["run"]
    path.unlink()
    return token
