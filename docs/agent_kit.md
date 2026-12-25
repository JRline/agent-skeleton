# Design: an analysis kit for any coding agent (branch `agent-kit`)

Status: agreed 2026-11-19 (all recommendations in §10 taken). Being built in stages (§11). Usable for trials
with Cline and Claude Code since 2026-12-03; tried end to end in Cline on the synthetic lake by 2026-12-08: the setup guide is `docs/deploy_kit.md`. This branch started from
`langgraph-prototype` at `40c0418` and was cut down to the kit on 2026-12-03 (§9).

## 1. Situation and goal

- **Goal:** a tool and skill set that analysts use from **Claude Code or GitHub Copilot**. Neither is available
  yet.
- **Until then:** the only official way to reach a model is **Cline**. It has no MCP, and every action needs a
  person's approval: reading a file, writing a file and running a terminal command alike.
- **The rules stay:**
  - production is closed (only the packages in `requirements.txt`);
  - data is read-only;
  - the model never does arithmetic, and numbers must trace to their source;
  - the repo holds synthetic data only.

So everything built for Cline must carry over to Claude Code and Copilot with **only a thin adapter changing**.
The design puts as much as possible into parts that no host can see the difference in: Python code, plain
Markdown, and the analysis script.

## 2. Layers: what is written once, and what is per host

| Layer | Contents | Depends on the host? | Kept when moving to Claude Code / Copilot |
|---|---|---|---|
| **1. Core** (`kit/`) | Script library, runner, broker, evidence check, grading | No: plain Python, tested without a model | All of it |
| **2. Interface** | `kit` CLI now; the same functions over MCP later | Only in how they are called | The functions; the CLI stays as a fallback |
| **3. Content** (`content/`) | Skills, dataset notes, working rules, script templates | No: Markdown and Python in a neutral format | All of it |
| **4. Host adapter** (`kit/hosts.py` for now) | Generates the host's own files from layer 3; host-specific guards | Yes | Replaced: about one small module per host |
| **5. Workspace** | The folder the analyst opens: generated host files, `runs/`, `inputs/` | Generated | Regenerated with `kit init --host claude` |

Rules that keep it portable:

1. **The core never knows which host is running.** It takes arguments and returns plain dicts or text. Each
   CLI verb is a thin wrapper around one function. `kit/commands.py` holds the ones an agent needs (`start`, `query`, `run`,
   `new`): plain values in, `{"ok", "text"}` out, so a later MCP server is just another wrapper over the same functions.
2. **Content is written once, in the most widely supported format.** Skills follow the **Agent Skills `SKILL.md`
   layout**: a folder per skill with a `SKILL.md` that has `name` and `description` front matter, plus its
   resource files. Claude Code reads that layout as it is, and recent Copilot versions do too. Hosts that do not
   pick skills themselves (Cline versions without workflows) read one with `kit describe <skill>`; `kit start` names the one that fits.
3. **Content names no host features.** Skills say "add a cell that…" or "run the script with `kit run`", never
   "use Cline's Plan mode" or "call the Bash tool".
4. **Guards live in the core, not in host rules.** A host rule can only ask. The core refuses. Where a host can
   call our code before a tool runs (Claude Code hooks, for example), the adapter calls the same core check
   (`kit guard`), so nothing about the guard is rewritten.
5. **The analysis script is the product.** It is plain Python that every host can edit, every reviewer can
   read, and anyone can run without an agent.

## 3. The script is the analysis (layer 1 + 3)

Every analysis is **one Python script**, with the same cell layout as today's replay script: `# %%` cells,
`run_sql(SQL, source)`, and an answer with bound numbers. Here it is written **from the first step**, not
rebuilt at the end:

- The agent never runs queries or analysis code as loose terminal commands. It edits the script, and the person
  approves each edit as a diff.
- One command runs it: `kit run <script>`. That command checks the script, runs it in the sandbox, routes its
  queries through the guards, and records what each cell produced.
- The answer is a template whose numbers are **references to script variables**. The model never types a
  number into it.
- **Two ways to get there.** For a question one query answers, the agent writes only the query (`kit query "SELECT ..." --answer
  "<title>"`) and the kit writes the script around it (`kit/api.py` `ask`). For a question in two parts, several sources or an
  input file, `kit new` writes the layout and the agent fills it. Checks, record, answer page and shared copy are the same.
- The script keeps the layout the kit wrote (docstring, Setup, `Step N:` cells, Answer); `kit query <script>` refuses any
  other (`runner.check_layout`), so messages, records and copies can rely on it.
- Each run that answers also writes `analysis_standalone.py` (`kit/standalone.py`): the same analysis cells with a
  Setup cell that connects by itself (standard library, pandas, pyodbc for ODBC sources; connection strings only,
  no sign-in), asking for the user ID and the password (getpass) and keeping them in memory. Anyone can run or
  share it without the kit. The script is the deliverable, the audit trail and the replay all at once.

```python
"""RWA by division, FY2025Q3 end vs latest.
Request: /usage_comparison RWA by division, FY2025Q3 end vs latest
Dates: 2025-09-30 (FY2025Q3 end) vs 2026-03-26 (latest CLOSED date in today's profile)
"""
# %% Setup (written by kit new; do not edit)
from kit.script import run_sql, sql_list, read_input, answer   # analysis_standalone.py defines these itself

# %% Step 1: RWA by division on both dates
both = run_sql("""
    SELECT as_of_date, division, SUM(rwa) AS rwa
    FROM usage_limits
    WHERE as_of_date IN ('2025-09-30', '2026-03-26')      -- dates as literals from the profile, never MAX()
    GROUP BY as_of_date, division
""", source="sample_lake")

# %% Step 2: change by division
compare = both.pivot(index="division", columns="as_of_date", values="rwa")
compare.columns = ["q3_end", "latest"]
compare["change"] = compare["latest"] - compare["q3_end"]
top = compare.sort_values("change", ascending=False).reset_index().iloc[0]

# %% Answer
answer("""
RWA rose most in {top.division}, by {top.change:,.0f}, from {top.q3_end:,.0f} to {top.latest:,.0f}.
""", tables={"Change by division": compare})
```

Charts are presentation, so they are not in the script: an optional `page.json` beside it names answer tables to
draw, and `kit page` redraws `answer.html` from the last run when only the look changes:

```json
{"charts": [{"table": "Change by division", "kind": "barh", "y": "change", "title": "RWA change by division"}]}
```

The runner's static check enforces these rules for the script (they are not just written in the host's
instructions):
- Imports are limited to `kit.script` and `pysandbox.ALLOWED_MODULES`.
- No file writes, and no `open`, `os` or network.
- Data comes in only through `run_sql` and `read_input`.
- A list of values goes into one query, `<column> IN ({sql_list(values)})`. `run_sql` in a loop, a comprehension or a function, or
  three queries that differ only in a value, is refused (`runner.repeat_problems`): the analyst would approve one query and the
  source would get one per value. `sql_list` (`kit/sqllist.py`) quotes the values and stops at 1,000, where some databases do.
- `answer` is called once, at the end. A literal number in its text is flagged unless it appears in the request
  or in a skill reference.

## 4. The core (`kit/`, layer 1)

| Module | Does | Reuses from `agent/` |
|---|---|---|
| `kit/script.py` | `run_sql`, `read_input`, `answer`. Under `kit run` they talk to the runner; imported outside it they connect directly (the password is asked once and not stored) | replay `_SETUP`, `run_sql`, `fill` |
| `kit/pages.py`, `kit/templates/page.html`, `kit/charts.py` | The analyst's answer page: one predefined template (a warm, quiet look: ivory, clay accent, serif headings; self-contained, a Copy button per table that sends tab-separated raw numbers for Excel plus HTML), filled by `pages.py`; charts from `page.json` drawn as inline SVG (bar, barh, stacked bars, line, pie) with the exact value on hover for every kind, a crosshair on lines and legend keys that highlight a series on click (up to 5,000 points; each table shown once, long ones linked as CSV); category labels thinned and slanted so none overlap or leave the picture, axis labels that never repeat, a legend that wraps | — |
| `kit/names.py` | `kit find`: the analyst's words matched against the connectors' and the workspace's `glossary.md` and the datasets' documentation (glossary, exact, initials, shared word, close spelling), with a verdict USE / ASK / NOT FOUND. Documentation only | `connectors.datasets` |
| `kit/settle.py` | The gates in `kit check` that names were settled before the query: filter values on dimensions, and on every column the file's list marks, must be known (a Fixed column: its list only; else docs, glossary, lookups, approved queries); the analyst's open words (`.kit/names.json`) must be answered in the docstring's `Names:` lines, shown in the check's message; each query's rows are estimated (from lookups, else the profile: an upper bound per filtered level, capped by the paths in use) and whole-table pulls refused, unless the docstring's `Large extract: up to N rows (<reason>)` line covers it (at most 1,000,000, and not above twice the estimate), shown in the check's message for the analyst | `connectors`, `names`, `profile` |
| `kit/start.py` | `kit start "<request>"` (request words that nothing in the documentation explains are printed, never dropped): the fixed first command of every analysis. Opens a session and prints only what the next query needs: the grain, filters and measures of the datasets this request uses (the fewest that hold its names, at most two, plus any whose own column it names), the other datasets in one line each, the dates loaded, what each word became, the words still open, and what to do next. It names the skill that fits and does not print it. A word that is exactly the name of a block (a division) means the whole block; the message the analyst approves says so. Reads the names and dates first, after the analyst's yes, once a day (`--no-profile` leaves it out). Again with the same request and `--lookup` or `--names`: names only | `session`, `brief`, `names`, `lookup`, `status` |
| `kit/excel.py` | `answer.xlsx` beside `answer.html` for every run that answers: an About sheet (the answer, request, script and run) and one sheet per answer table, numbers as numbers, header frozen; built from the run's saved CSVs (reads nothing new); a table longer than a sheet stays CSV only | `openpyxl` |
| `kit/profile.py` | `kit profile <dataset>` (and `start --profile`): members per hierarchy level and the dates loaded per split (first, latest, how many), from the dataset's small views (`dictionary`, `dates`), never the fact table; `--scan` reads the dataset itself once within its required filters (defaults and `--where`), only where it names no view and the analyst agrees. A dictionary view of up to 20,000 paths is cached whole: `find`, `start` and `lookup` then check names against it (several datasets at once: the same word in two dictionaries is asked, a node is asked as whole block or members) with no query. Kept a day; the size check reads it (an upper bound per filtered level) instead of guessing, and `check` refuses MIN/MAX of a date column the profile holds | `runner`, `connectors` |
| `kit/session.py` | The analysis session in `.kit/session.json`: id, request, stage (1 to 3), skill, run state. `start` opens one (and drops the last request's open names, so they cannot reach the next script); `new`, `check` and `run` move it; every command's output ends with its card (stage mark, request, run state, and NEXT options after an answer). The newest output holds the whole state, so nothing depends on the conversation's history | `settle` |
| `kit/launch.py`, `kit_here.py` | Self-setup: the host's global rule (`kit install --host cline`) tells the agent, in a folder with no `kit.py`, to call `kit_here.py`, which switches to the kit's interpreter, sets up the folder (`kit init`) and runs `start` | `hosts`, `cli` |
| `kit/brief.py` | `kit brief`: status, every skill and dataset in full, the glossaries, the request's names (`find`) and any lookups in one command, for hosts that ask a click per command (Cline; rule `content/host_rules/cline.md`) | `status`, `names`, `lookup` |
| `kit/lookup.py` | `kit lookup`: a Fixed column's values from the file's list; for a Scan column with no dictionary view, what the agent's own query needs; else a dimension's real values (dataset file `dimensions:`, optional `dictionary:` view), read by a query the kit writes, kept a day, matched against the analyst's words; analysis SQL may not match names (`runner.fuzzy_problem`) | `connectors`, `datalake.check_required_filters` |
| `kit/gate.py` | The analyst's yes for every query the kit would send (profile, lookup, scan, one of the agent's own). `need` raises when a query has no yes; the command then ends with `message`: the exact SQL for the chat, noted in `.kit/approval.json`. After the yes `kit run --plan <code>` opens the gate for those queries only (`use`), repeats the command and closes it. Once, within 30 minutes | `approval`, `broker`, `runner` |
| `kit/query.py` | One query the agent writes to look around: `kit query "SELECT ..."` (or a `.sql` file). Checked like a script's query, in the source's dialect, with every required filter. What the check cannot judge it tells the analyst: amounts, whole rows, a range over 31 days, columns the dataset's file does not describe, functions the parser does not know. At most 5,000 rows, kept a day in `.kit/queries/`; names seen there count as known, numbers never feed an answer. `conditions` reads a query's filters back in plain lines for the message | `gate`, `datalake`, `filters` |
| `kit/scan.py`, `agent/connectors/columns.py` | The column list of a dataset file: `columns.py` reads it (Fixed, Scan, no mark, date form) and reports mistakes with their line; `scan.py` applies it to a query: which filters a Scan column needs, that a column with no mark is not listed, and for which filter values a name counts (docs/dataset_entry.md) | `connectors`, `datalake` |
| `kit/near.py` | Loose matching of a vague word against the saved dictionaries, for `kit find`. Sends nothing | `profile`, `names` |
| `agent/dialects.py` | Each source's SQL dialect (`DIALECT` in `connector.py`): common names mapped to sqlglot's, an unknown one reported by `kit status`, the row limit and date literals written in it, and the line that tells the agent which SQL to write | `sqlglot` |
| `kit/filters.py` | The WHERE of every query the kit writes itself (`lookup`, `profile`): each of the dataset file's `required_filters` from its `default_filters` or `--where`, else `NEEDS A FILTER` with the values loaded, and nothing is read. No column matched with itself, no split over the whole table in place of a filter. `datalake.check_required_filters` checks the SQL again where it is sent, for scripts too | `connectors`, `profile` |
| `kit/standalone.py` | `analysis_standalone.py` after each answered run: the script's cells with a Setup cell that needs no kit (getpass sign-in, CSV round trip as under the kit) | — |
| `kit/runner.py` | `plan(script)`: the queries and input files a run would use, read without running it. `run(script)`: static check; SQL pre-check (`check_select`, required filters); isolated `python -I`; query cache; step by step (runs up to the last written step; `reusable` replays a query run within a day from its saved result, `--fresh` re-reads); per-cell record; compact report | `pysandbox`, `datalake`, `tablecache` |
| `kit/broker.py` | Started by the person once per session: logins held in memory, read-only connections, the 15-minute query limit. Holds the approvals (`kit/approval.py`): on a source that needs a sign-in it refuses any query without the analyst's yes, whoever wrote it | `connectors`, `datalake.Lake`, `credentials` |
| `kit/approval.py` | One approval, one plan, one run, for sources that need a sign-in. `read(script)`: each query as a pattern the sent SQL must match whole (a literal as written; an f-string with each `{value}` limited to a number or quoted text, so a value cannot carry SQL), and why a query cannot be read in advance. The broker's plans, in memory only: `propose` for a script and `propose_queries` for queries outside one (shows them and a random code in the broker's window, and returns the code to the kit, which prints it for the agent, outside the message the analyst sees), `begin` (uses a code once, for that script version, within 30 minutes; five wrong codes drop every waiting plan), `permitted`, `end` | `runner`, `settle`, `datalake` |
| `kit/evidence.py` | Checks the answer template: lists what each `{…}` bound to; flags untraced literals | number helpers in `checks.py`, `replay.py` |
| `kit/guard.py` | `guard(command or edit) -> allow / deny + reason`: no `python` on a script outside `kit run`, no reads of `runs/*/results/` or `inputs/` except through the kit, no edits to `kit/` | — |
| `kit/content.py` | Loads skills, dataset notes and templates from `content/` | `skills.py` (parser extended for the folder layout) |
| `kit/status.py` | `status`: each data source's state (READY, needs the analyst's sign-in, needs the administrator) from settings and local files only, recent analyses, and the numbered next steps the agent offers | `connectors`, `skills` |
| `kit/api.py` | One function per verb: `status`, `new`, `check` (a script or one query: the checks, then the message that shows every query's SQL in the chat, with the code; records the script's fingerprint), `run` (only a script whose current version passed `check`, with that check's plan code; writes `answer.html`), `page` (redraws `answer.html` from the last run's record and `page.json`; runs nothing), `describe`, `grade`, `guard`, `init` | — |
| `kit/commands.py` | What an agent calls: `start`, `query`, `run`, and `new` for a script. Each returns `{"ok", "text"}`, the whole text the agent reads, and knows nothing of the terminal. An MCP server would register these four | `api` |
| `kit/cli.py` | `kit <verb>`: argument parsing over `commands` and `api`, printing plain text | — |

Each run's record sits next to its script:
- `runs/<run>/analysis.py`;
- `history/NNN.py`, one snapshot per version that ran;
- `record.json`, holding each cell's code hash, result fingerprint, preview and notes, plus the answer's bindings;
- `results/<cell>.csv`.

`kit grade <run> <golden>` scores a finished run against `tests/golden/`. It works the same whichever host
produced the run, so eval results can be compared across Cline, Claude Code and Copilot.

## 5. Content (`content/`, layer 3)

```
content/
  card.md                the working rule: the whole procedure in one file, all a host needs to load
  skills/
    usage_comparison/
      SKILL.md             name, description (+ our fields: datasets, source); Steps, Checks, Output
      reference.md         optional: definitions the steps rely on
  datasets/                one note per dataset (columns, required filters, meanings)
```

Moving today's skills over: the front matter and the `## Steps / ## Checks / ## Output` sections stay, and the steps are reworded
from the old tool names to the kit's. A skill is guidance, never a form: its steps do not become cells, and no check compares a
script with it (decided 2026-12-25, after a skill with many sub-points gave a script of 138 empty cells). Our extra front-matter fields (`datasets`, `source`, `when_to_use`) are allowed in
`SKILL.md`; hosts ignore fields they don't know. `when_to_use` is folded into `description`, since that is the
field hosts use to pick a skill.

## 6. Host adapters (layer 4)

`kit init --host <name> <folder>` creates the analyst's workspace from `content/`. It is the only code that
knows a host's file names. The folders the kit writes (`runs/`, `.kit/`) are made by `kit.private_folder`, which puts
a `.gitignore` of `*` in each: analyses stay in one known place in the project and out of git.

| | Cline (now) | Claude Code (later) | GitHub Copilot (later) |
|---|---|---|---|
| Rules (every host: the same card from `content/card.md`, and `AGENTS.md`) | the card as `.clinerules/00-kit.md` (loaded every turn) | the card as `kit-rules/00-kit.md`, imported by `CLAUDE.md` with `AGENTS.md` | `.github/copilot-instructions.md`, `.github/instructions/*.instructions.md` |
| Skills | named by `kit start`, printed by `kit describe <skill>` (works without Cline workflows) | `.claude/skills/<skill>/` (copied as is), and the same commands | Agent Skills folder (copied as is) or `.github/prompts/<skill>.prompt.md` |
| Hiding data from the agent | `.clineignore` | permission deny rules for `Read(runs/*/results/**)` and similar | content exclusion settings |
| Fewer approvals | "Execute safe commands" for the verbs that touch no data | allow rules for every other verb that sends no query; ask rules, in every permission mode, for `run` (the only one that sends queries) and edits in `runs/` (Bash and PowerShell); auto and bypass modes off | tool approval settings |
| Guard before an action | rules only, plus your approval | `PreToolUse` hook calling `kit guard` | rules plus approval (hooks where available) |
| Tools | `kit` CLI in the terminal | `kit` CLI; MCP server over `kit.api` when allowed | the same |

**A fixed start and a kit-kept session (every host).** Two problems come from the host, not the kit: a
conversation that held one analysis carries its names, dates and filters into the next, and the way a conversation
sets itself up depends on the analyst's first words. So every analysis starts in a new conversation, and the card's
first rule makes `kit start` its first command (a host feature such as a workflow is not needed: some Cline versions
have none); the kit, not the model, keeps the session
(`kit/session.py`) and ends every output with its card, so the next step comes from stored state. Context follows
the same idea: one rule file is loaded every turn and holds the whole procedure by itself (some hosts load only rules:
no workflows, no skills, no `AGENTS.md`), and the details of this request arrive in the output of the command
that needs them (`start` for filters, dates and names, `new` for the script rules, `query` and `run` for theirs). The kit cannot see where a host's conversation begins: a second question asked in an old task is
caught only by the card's rule and `start`'s notice, which is why the analyst's habit is "new question, new task".

Check the exact file names and settings against each host's own documentation when its adapter is built. They
change between versions, which is one more reason to keep them confined to this one layer.

**MCP later.** The owner's plan is that the last stage of this kit is an MCP server, once the production host supports one (the
production Cline does not, 2026-12-25). `kit/mcp_server.py` would register `start`, `query`, `run` and `new` from
`kit/commands.py` as tools. It must be written with the standard library (MCP over stdio is JSON-RPC), unless you approve
adding an MCP package to `requirements.txt`. The checks, the yes and the broker do not change. Left for that stage: the texts name
the next command line (`api.COMMAND`), so the server needs its own wording there, and the host's prompt must be on for `run`.

## 7. Running it (identical in every host)

**A question one query answers** (three steps: request, query, answer):

1. `kit start "<question>"`. The first time each day it asks for a yes to read names and dates; `kit run --plan <code>` reads them.
2. `kit query "SELECT ..." --answer "<title>"` checks the query, writes the script around it and prints the message for the
   analyst: the SQL, its filters in plain lines and what each word became.
3. After the yes, `kit run --plan <code>` sends it and prints the ANSWER message with the figures.

That is four commands and two yeses, or two commands and one yes when the names were read earlier that day.

**A question in two parts, several sources or an input file:** `kit new "<title>"` instead of step 2. The agent fills the script in
one edit and runs `kit query <script>`; one message shows all its queries, and one yes covers them. After an error or your
feedback it edits one cell and checks again; unchanged queries replay from their saved results.

## 8. Where each rule is enforced

| Rule | Enforced by |
|---|---|
| Lake read-only, `check_select`, required filters | Runner (before the run) and broker (every query): core |
| Every query needs the analyst's yes | Core: only `kit run` sends, and only the exact text a check showed, once, within 30 minutes (`kit/gate.py`, `checked.json`); for a source with a sign-in the broker holds the same itself (`kit/approval.py`). Not enforced by code: the kit cannot see the chat, so that the agent waits for the yes rests on the rule, and the host's own prompt for `kit run` is the second look |
| SQL is read in the source's own dialect | `agent/dialects.py`, `datalake.parse`: a query that cannot be read is not sent |
| Model code only in the sandbox, no writes | `kit run` is the only way to run the script; `kit guard` in hosts with hooks; your approval in Cline |
| No arithmetic by the model; numbers trace | Answer numbers are references; `kit/evidence.py` flags literals: core |
| Credentials in memory only; connections only in `connector.py` | Broker: core |
| Evals | `kit grade`: core, so it works the same in every host |

## 9. What happens to the current framework

Done 2026-12-03: this branch now holds only the kit and what it uses.

- **Kept in `agent/`** (imported by `kit/`): `connectors/` (sqlite, mock, odbc), `datalake.py` (the read-only SQL
  guard), `credentials.py`, `skills.py`, `config.py` (trimmed to the data settings) and `pysandbox.py` (trimmed to
  the static check `check_code`). Also kept: `extensions/connectors`, `extensions/skills`, the mock lake server,
  the synthetic data scripts and the golden tasks.
- **Removed from this branch** (they stay on `langgraph-prototype`): the loop and graph, prompts, model backends,
  the chat model adapter and the effort policy; the Streamlit chat and its UI helpers; the toolkits and planner
  examples; the code runner `_pyrunner.py` (the kit has `kit/_child.py`), `tablecache.py`, `workbook.py`,
  `export.py`, `checks.py`, `replay.py`; the eval, smoke and GPT-pack scripts; and their tests and docs.
- **Bring back from `langgraph-prototype` when a stage needs them:** `tablecache.py` for the query cache (stage 2),
  the number helpers in `checks.py` and `replay.py` for `kit/evidence.py` (stage 2), and parts of `agent/ui/` for a
  read-only Streamlit **run viewer** (script versions, cell results, answer).
- **Moves into content, reworded:** `extensions/skills/*.md` (stage 3).

## 10. Decisions (agreed 2026-11-19: the recommended option in each)

1. **Canonical skill format.** Agent Skills `SKILL.md` folders (recommended), or keep today's single-file skills
   and convert them in each adapter.
2. **Package layout.** A new `kit/` that imports the reused modules from `agent/` for now (recommended: small
   and reversible), or moving them into `kit/` at once.
3. **Answer in the script.** Recommended: it is what makes numbers trace, the same way in every host.
4. **Broker.** Recommended. Without it, the password is asked for on every run.
5. **MCP later.** Standard-library MCP server, or approve an MCP package when the time comes.

## 11. Build stages (one focused session each)

1. Done: core `kit/script.py`, `kit/runner.py`, `kit/api.py`, `kit/cli.py`, with the static check, the record and
   the report, on the mock lake.
2. Partly done (2026-12-03): the login broker (`kit/broker.py`, `kit broker`, run by the analyst in their own
   terminal) and `kit describe` / `kit skills`. Still to do: the query cache and `kit/evidence.py`.
3. Partly done: `content/card.md`. The skills are still read from `extensions/skills/` and rendered for each host
   (`kit/hosts.py`, with a note mapping the old tool names to cells); converting them to `SKILL.md`
   remains.
4. Partly done: `kit init --host cline|claude <folder>` (Claude Code moved up from stage 5) and `kit install`
   (self-setup), with a setup guide (`docs/deploy_kit.md`). A Claude Code dry run on one golden task answered
   correctly; manual Cline trials and nine simulated Cline-style runs (names, dates, drill-downs, linked views) all
   answered. Still to do: counting approvals in the production Cline; `kit grade`.
5. When available: the `kit guard` hook for Claude Code, then `hosts/copilot`. Grade the same golden tasks and
   compare with Cline.
6. Last: the MCP server over `kit/commands.py` (§6), when the production host supports MCP.
