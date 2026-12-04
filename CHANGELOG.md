# Changelog of the analysis kit

What changed, why, and what it means for whoever works on the kit next (a person or a coding agent). Newest first.

**Keep it up to date.** Every change to the kit (`kit/`, `agent/`, `content/rules/`, `extensions/`, the docs) adds a
line under **Unreleased** in the same commit: what changed (with the module or file), why, and, in **What this
changes for you**, anything another agent or the kit's administrator must do or know (re-run `kit init`, a renamed
file, a new refusal). When you commit, give the section the date and the commit's title; add the commit hash in the
next commit. Read the latest sections before you start a task: they say what is new since the docs were written.

## Unreleased

- **A failed later query reads clearly.** The run report says `failed` when the lake rejected a query and keeps
  `refused` for one the kit stopped before sending; shows the failed query's SQL as the script built it (the
  values filled in from earlier results); lists the cells after the failure as `not run`; and ends with what to
  do (fix that cell, check, run: the queries that ran replay from saved results). SQL on the plan, the answer
  page and the report is laid out one clause and condition per line (`runner.pretty`, display only).
- **The plan shows and checks every query, not only the first.** A query built at run time from an earlier result
  (an f-string such as `division = '{top}'`, the usual shape of a later step) used to show no filters on the plan
  page and was checked only when sent. It is now read as a template (`runner.template`, `runner.parsable`): the
  plan lists its filters with each `{value}` marked as filled in at run time, and `kit check` refuses it before
  approval for a missing required filter, LIKE, or a made-up value typed into it. Placeholders are not
  value-checked (they come from data); the full SQL is still checked when sent.
- **Run folders in the project, out of git.** Every folder the kit makes (`runs/`, `.kit/`) gets its own
  `.gitignore` of `*` (`kit.private_folder`), so a workspace can live inside a git project without its analyses,
  results or lookups being committed, and without editing the project's `.gitignore`. `kit init` now accepts a
  subfolder of the kit's folder (ignored whole); only the kit's folder itself is refused, since the workspace's
  AGENTS.md would overwrite the kit's. Why: refusing the project made agents put analyses in folders of their own
  choosing.
- **Step by step: one block per run.** A script may stop at the last written step: later Step cells may be
  comments only, and the Answer cell may be empty until the last run. A query identical to one run within 24 h
  (`runner.REUSE_S`) is replayed from its saved result (no query sent; the check, plan and report say "reused");
  `kit.py run --fresh` reads the data again. The report folds cells that did not change and says what to write
  next. Why: the agent should run one block, read it, decide, then write the next, without commenting out earlier
  cells, so the script stays whole for the answer and the standalone copy.
- **The kit checks that names were settled before the query** (`kit/settle.py`), not only the rules. Three gates in
  `kit check`:
  - A, known values: a literal filter on a declared dimension must be a value the kit has seen (the dataset's
    documentation, a glossary, the default filters, or a lookup); a made-up name ("Markets", "Germany") is refused
    with the lookup command, and a wrong case gets the data's spelling.
  - B, open words: `find`, `lookup` and `brief` record each of the analyst's words (`.kit/names.json`); `kit new`
    writes them into the script's docstring under `Names:` (settled ones filled in, open ones as `- loans → ?
    (ASK: ...)`); `kit check` refuses an open `?` or a word looked up since without a line. A word naming a block
    stays open until the analyst picks the whole block or members. The plan page shows the lines first ("Your
    words, as the data names them") and its checklist asks the analyst to confirm them. A passing check marks the
    words answered.
  - C, no whole-table pulls: each query's rows are estimated from the data dictionary (the lookups): distinct
    members per hierarchy at the deepest level grouped, within its filters, times the dates and other columns
    grouped; raw rows count as every leaf and date. Refused: over 50,000 rows (`settle.MAX_ROWS`), `SELECT *`, or a
    fine level grouped that nobody looked up ("look it up first"). Values taken from an earlier query's result
    (queries built at run time) are data and are not checked.
  Why: rules alone let an agent invent a filter value or pull the whole table at full granularity; the LangGraph
  agent had a reviewer model for this, the kit has deterministic checks and the analyst's plan approval.

- **Fewer clicks in Cline: `kit brief`** (`kit/brief.py`). Production Cline asks a click for every command and
  every file read; stages 1 and 2 cost five or more. `kit.py brief "<request>" [--names ...] [--lookup
  dataset.column=word,word ...]` prints, in one command: all the kit's documentation (the status, every skill in full,
  every dataset in full, the connectors' and the analyst's glossaries), a `find` verdict for each name in
  the request (capitalised words and glossary words found automatically; periods left to the date rule), and any
  number of lookups. Without `--lookup` it reads no data. `kit new` now prints the new script, so the agent need
  not open it before filling it in.
- **Cline-only rule** `content/host_rules/cline.md`, written by `kit init --host cline` as
  `.clinerules/07-cline.md`: one brief per request, every lookup in one brief, the script in one edit, no opening
  of files the commands already print. Approvals that protect the data are unchanged. Other hosts do not get it
  (`hosts.HOST_RULES`).

- **Blurry names: `kit find`** (`kit/names.py`). Analysts use their own words ("Markets", "CIB", "Europe", "flash")
  and sometimes name things the data does not have; agents put them straight into filters (0 rows) or guessed a
  mapping. `kit.py find <words>` matches each word against the glossaries and the datasets' documentation (no data
  read) and gives a verdict: `USE` (a glossary or exact match), `ASK` (several candidates, or one by initials, a
  shared word or close spelling: confirm), `NOT FOUND` (say so; never a filter). Rule 01, stage 2: every name in
  the request goes through `find` before SQL; the agreed request says which data name each word became.
- **Names are settled before the script, not in its SQL: `kit lookup`** (`kit/lookup.py`). Agents tended to
  resolve every blurry name inside one big query (LIKE '%Markets%'), which on a real lake is slow and hides which
  rows were picked. Now: dataset files declare `dimensions:` (hierarchies, top first) and optionally `dictionary:`
  (a dimension view to read instead of the fact table). `kit.py lookup <dataset> <column> <words>` sends one query
  the kit writes (distinct values of the column's path, default filters, names only), keeps the values for a day
  (`.kit/lookups/`, `--refresh`), and matches the words in Python with `find`'s verdicts against every level of the
  path, not only the leaf: a word that names a node ("FX", a business line) comes back as that node with its block
  (the products under it), and the analyst decides between the whole block (filter on the node) and some members
  (IN). `--under <level>=<value>` (in a brief: `dataset.column@level=value`) lists, or searches, only the block
  under a known node; the node must exist exactly. It reads data, so it is not a safe verb: the analyst approves
  it. `kit check` (and a query built at run time) refuses LIKE, ILIKE, regular expressions and LOWER()/UPPER()
  matching (`runner.fuzzy_problem`). Query execution is one function for scripts and lookups (`runner.send`).
  Rule 01, stage 2: `find`, then `lookup` for dimension members, then the analyst; only then `kit new`.
- **Glossaries.** Each connector may ship `glossary.md` (the kit's administrator's: `- Markets, GM: division =
  Global Markets`; the sample lake has one). Each workspace gets its own `glossary.md` from `kit init` (kept across
  refreshes): the agent adds a line only after the analyst confirms a meaning.
- **Empty results are flagged.** The run report marks every query that returned no rows and tells the agent to check
  the names with `find` and never report an empty result as a zero (`runner.report`).

- **Predefined page template, Material look.** Both pages come from one file, `kit/templates/page.html` (app bar,
  cards, data tables, chips, expansion panels, light and dark; no external fonts, scripts or styles).
  `kit/pages.py` only fills its three slots (title, mark, body), in one pass. Change the look there, not in code.
- **Copyable tables.** Every data table on a page has a Copy button: tab-separated text with raw numbers (`data-v`,
  so 1,234.5 pastes into Excel as a number) plus the table as HTML for Word and Outlook; a fallback for browsers
  without the clipboard API.
- **Charts, outside the analysis script.** An optional `page.json` beside the script lists charts, each drawing one
  of the answer's tables by title: `{"charts": [{"table": ..., "kind": "bar"|"barh"|"line", "x": col, "y": col or
  [cols], "title": ...}]}`. Drawn as inline SVG on `answer.html` (`kit/charts.py`: exact value on hover, rounded
  axis, legend for several y columns) with the table's data, copyable, folded under it. At most 60 bars or 1,000
  points. A chart that cannot be drawn is left out; the run stays answered and the report lists `Charts not drawn`
  with the fix (`charts.read_spec`, `charts.prepare`). Why: the script is the analysis; how it looks should change
  without re-running it or touching its checked code.
- **`kit page <script>`** redraws `answer.html` from `record.json`, the run's own copy of the script
  (`history/NNN.py`) and `page.json`. It reads no data and runs nothing, so it is a safe verb (`hosts.SAFE_VERBS`).
  `kit run` builds its page with the same function (`api._write_page`).
- **Chart labels never collide** (`kit/charts.py`): category labels are thinned to every k-th by measured spacing
  and slanted only when they do not fit flat (lines keep dates flat); the left margin makes room for the first
  slanted label; the first and last flat labels stay inside the picture; the legend wraps onto rows; long names are
  cut in the middle (names that differ only at the end stay apart) with the full name on hover; axis labels never
  repeat (`tick_labels`: 10,001 and 10,002 are not both "10K"). Checked with real text boxes in a browser over 17
  edge cases (60 bars, long names, 8 series, 1,000 dates, narrow ranges, negatives); `tests/test_kit.py` keeps the
  arithmetic.
- **Fix:** two `kit new` calls with the same title in the same second no longer fail (the second folder gets `-2`).

- **CLI tables.** Everything tabular the kit prints is a markdown table, which Cline, Claude Code and VS Code
  render and a plain terminal still shows as columns: the run report's cells, queries and every value preview
  (DataFrames and Series, via rows from `kit/_child.py` `_preview`), the ANSWER block's numbers and tables,
  `kit status` (data sources), `kit skills` and `kit describe` (`kit/runner.py` `markdown_table`).
- **HTML pages for the analyst.** `kit check` writes `plan.html` and `kit run` writes `answer.html` beside the
  script (`kit/pages.py`), replacing `plan.md`/`answer.md`: each major step visible, its queries (SQL, filters, rows)
  and its code folded under it (`<details>`, no JavaScript, no external files). The chat messages stay short and
  link to the page.
- **Layout enforced.** `kit check` refuses a script that drops the layout `kit new` wrote (docstring, `# %% Setup`
  with only the kit import, `# %% Step N:` cells numbered from 1 with code, one per skill step, `# %% Answer` with
  only `answer()`): `runner.check_layout`. Agents were rewriting the file freely.
- **Shareable copy.** Each run that answers writes `analysis_standalone.py` (`kit/standalone.py`): the same cells,
  with a Setup cell that needs no kit (pandas; pyodbc for ODBC sources), asks for the user ID and the password with
  getpass and keeps them in memory. A failed run removes it, with `answer.html`. Replaces the commented
  `sys.path` Setup line.
- **This changelog**, and the rule in `AGENTS.md` to keep it.

What this changes for you: re-run `kit init` in each workspace (it adds `glossary.md` and, for Cline, `07-cline.md`; the rules name `find`, `plan.html`/`answer.html`, the
layout, `page.json` and `kit.py page`; Claude Code's settings deny edits to the pages and allow `page`). Old scripts that do not keep the layout fail `kit check`
with `layout:` problems naming each cell to fix. Tests that read the report's text see tables now.

## 2026-12-04 · Kit: plan.md and answer.md for the analyst, with tables (1b9ddab)

- `kit check` wrote the plan to `plan.md`, `kit run` the answer to `answer.md`, for VS Code's markdown preview; the
  chat messages pointed to them. A run with no answer removed the old `answer.md`. (Replaced by the HTML pages.)

## 2026-12-04 · Kit setup: shared kit folder, local environment, steps outside the chat (8c64201)

- The kit's folder may be on a shared drive: nothing writes `__pycache__` there (`-B`, `sys.dont_write_bytecode`).
  A Python environment on the local drive is recommended for speed, not required (`kit status` shows a `Tip`).
- Steps the analyst does outside the chat (sign-in, installs, `kit init`) use one message format,
  `· Needs you, outside this chat`, with where, what to run, what they should see and what to reply.
- README: "Working with the agent", what to say and check at each of the five steps.

## 2026-12-04 · Analysis kit: standard procedure, check-before-run approval, safer sign-in (94878c0)

- Six rule files (`content/rules/`): setup, agree the request (ask when measure, period or slice is missing),
  script, answer, feedback, next steps. Every reply starts with a workflow or ad hoc marker.
- `kit check` prints the plan with a plan code; `kit run` needs `--plan <code>` from the analyst's `run <code>`
  reply and a check of the script as it is now (`checked.json`).
- Answer fields must name one value. The required-filter guard covers subqueries and WITH parts.
- Broker: checks the sign-in at start, stops on Ctrl+C even during a long query or on Windows. ODBC sign-in
  forms (`LOGIN_KEYWORDS`, `LOGIN_QUOTING`) and `kit signin-test`.

## 2026-12-03 · Cut the branch down to the analysis kit (cefbdc3)

- Removed the LangGraph agent, Streamlit app, model backends, prompts, toolkits and evals (kept on the
  `langgraph-prototype` branch). Kept what `kit/` uses: connectors, the SQL guard, sign-in, skills, a trimmed config
  and pysandbox's static check.

## 2026-12-03 · Docs: step-by-step Cline setup for the analysis kit (e0c3123)

- `docs/deploy_kit.md`: setting up the kit and an analyst's Cline workspace, step by step.

## 2026-12-03 · Analysis kit: usable from Cline and Claude Code (ac3f72f)

- `kit run`: checks a script (sandbox rules, SQL guards), runs it cell by cell in an isolated process, keeps every
  run (`history/`, `results/`, `record.json`) and prints a report; `answer()` fills a template from script variables.
- `kit new`, `describe`, `skills`, and `kit init --host cline|claude`: a workspace with the rules, the skills and
  the host's permission files. `kit broker`: the analyst signs in once in their own terminal.

## 2026-11-19 · Design: an analysis kit for any coding agent (85273e9)

- `docs/agent_kit.md`: the design, with Cline first and Claude Code or Copilot later.
