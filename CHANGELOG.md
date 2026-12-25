# Changelog of the analysis kit

What changed, why, and what it means for whoever works on the kit next (a person or a coding agent). Newest first.

**Keep it up to date.** Every change to the kit (`kit/`, `agent/`, `content/`, `extensions/`, the docs) adds a
line under **Unreleased** in the same commit: what changed (with the module or file), why, and, in **What this
changes for you**, anything another agent or the kit's administrator must do or know (re-run `kit init`, a renamed
file, a new refusal). When you commit, give the section the date and the commit's title; add the commit hash in the
next commit. Read the latest sections before you start a task: they say what is new since the docs were written.

## Unreleased

- **The column list in a data specification, no dataset names in the kit, and one query per list** (the owner's request).
  - **`### Columns`, last in a dataset file, says where each column's values come from.** `Fixed:` lists every value: names are
    checked against it with no query and any other value is refused. `Scan`: the agent writes the query that lists the values, in
    the source's SQL; it needs a value for every required filter (and those after "also filter on"), and a name it finds counts
    only for those filter values. No mark: never listed. A column the list leaves out is not refused:
    the message for the yes points it out and recommends a listed one. New: `agent/connectors/columns.py`, `kit/scan.py`; format in
    `docs/dataset_entry.md`. `kit status` reports a mistake in the list with its line.
  - **The kit no longer assumes what the data is about.** Fixed lists of business words in `kit/brief.py` and `kit/near.py` decided what
    could be a name, so a name on another subject was dropped in silence. The nouns now come from the dataset files' columns, and
    `start` prints `WORDS THE KIT DOES NOT KNOW` for the rest. Sample names are out of the rule, the script example, the messages
    and the comments. `tests/test_extension_boundary.py` fails if one comes back.
  - **A list of values goes in one query.** A script had sent its main query 18 times, once per value: the rules never mentioned a
    list, and the check showed the query once. New `sql_list(values)` for `<column> IN ({sql_list(values)})` (`kit/sqllist.py`, at most 1,000
    values). The check refuses `run_sql` in a loop, a comprehension or a function, and three queries that differ only in a value.
  - Fixed on the way: a query with `{table["column"]}` in it was not checked before the run, only when it was sent. Month
    names no longer count as open names, and months or days written as a number (202506) print without a comma.
  **What this changes for you:** add a `### Columns` list to each dataset file (a file without one still works as before). Run `kit init`
  again in each workspace, restart open brokers and start new conversations. An older script with `run_sql` in a loop is refused at
  its next check. The sample input `sample_capital.csv` is now `sample_table.csv`. Not tried yet in a live Cline, on a real Windows PC
  or in production.
- **The command line is trimmed to three steps: request, query, answer** (the owner's decision: the agent spent its time looking
  things up in skills and specifications). In simulated Cline chats a simple question now takes 4 commands and 2 yeses. A vague
  book name took 6 and 8 commands instead of 8 commands and an edit.
  - **One query answers a simple question.** `kit query "SELECT ..." --answer "<title>"` checks it, writes the script around it and
    prints the message for the yes; `kit run --plan <code>` sends it and prints the figures in the answer message. `--name "<word> =
    <data name>"` adds what the analyst chose for an open name (`kit/api.py` `ask`, `kit/runner.py`). The answer page, Excel file, record
    and shared copy are as before. The message also reads the query's filters back in plain lines (`kit/query.py` `conditions`).
  - **Three main commands: `start`, `query`, `run`.** `query` also takes a script or, with `--why`, a query to look around;
    `check` still works. `run --plan <code>` needs no script path. `start` reads the names and dates by default (`--no-profile`).
  - **`start` prints what the query needs**, not the whole specification: the sections on grain, filters and measures, for the
    fewest datasets that hold the request's names. `describe <dataset or skill>` prints the rest (`kit/start.py`,
    `agent/connectors/__init__.py`).
  - **A skill is guidance, no longer the script's form.** `kit new` lost `--skill` and writes one empty step, and the check no longer
    compares a script with a skill. A skill with many sub-points had given a script of 138 cells that the check would not let
    the agent shorten. Only the outermost numbered lines of `## Steps` count as steps (`agent/skills.py`).
  - **A word that is exactly the name of a block** (a division, a business line) means the whole block, and the message says so. It
    was a question to the analyst before, each time.
  - **One short rule.** `content/card.md` is about 1,250 tokens (it was 3,900). The six background files in `content/rules/` are
    removed; the script's rules come with `kit new`.
  - **Ready for an MCP server later.** What an agent calls is in the new `kit/commands.py` (plain values in, `{"ok", "text"}` out);
    `kit/cli.py` only parses and prints. No server is built (docs/agent_kit.md §6).
  - **The cost:** a one-query answer has no separate "agree the request" message. The analyst confirms names, dates and filters in
    the same message as the SQL.
  **What this changes for you:** run `kit init` again in each workspace (it removes the old `kit-rules/0*.md` files) and start new
  conversations. In a dataset file, put every rule that keeps a number right under a heading with "grain", "filter" or "measure".
  Scripts already written still run. Entries below that mention five stages, `--skill` or `content/rules/` describe the version before.
  Not tried yet in a live Cline, on a real Windows PC or in production.
- **One path for every query: shown in the chat, checked, your "yes", then sent** (the owner's decision). Before, the
  script had a plan page and a typed `run <code>`, while the kit's own lookups, profiles and exploring were sent with no
  approval of their SQL. Now each query, whoever wrote it, is checked, its exact SQL is shown in the chat, and the
  analyst answers "yes". `kit run --plan <code>` is the only command that sends anything (new `kit/gate.py`; `kit/api.py`,
  `kit/approval.py`, `kit/broker.py`). The agent passes the code on; the analyst never types it. It works once, within 30
  minutes, for exactly that text. The kit and the broker enforce that; they cannot see the chat, so that the agent waits
  for the yes rests on the rule and on the host's own prompt for `kit run`.
- **`kit explore` is gone.** It sent ready-made queries. The agent now writes its own small query in the source's dialect:
  `kit check "SELECT ..." --why "<reason>"`, then the same yes (new `kit/query.py`; at most 5,000 rows; amounts, long date
  ranges and columns the dataset's file does not describe are pointed out to the analyst). `kit find` matches vague
  words loosely against the saved dictionaries and sends nothing (new `kit/near.py`).
- **Each query is read, checked and limited in its source's own SQL dialect** (new `agent/dialects.py`, `agent/datalake.py`).
  A query that cannot be read is not sent. `start` tells the agent which dialect to write; `kit status` reports a
  `DIALECT` it does not know. A function or a file in FROM is refused.
- **Required filters hold for every query.** The kit's own queries met a required filter without a default by matching
  the column with itself, or split by it over the whole table. They now take it from `default_filters` or `--where`, else
  they read nothing and answer `NEEDS A FILTER` with the values to choose from (new `kit/filters.py`). The check
  is stricter for scripts too: a column matched with itself, `<>`, NOT, or one branch of an OR does not count.
- **Only the answer is a page.** `plan.html` is no longer written (`kit/pages.py`); the check's message holds the queries.
  **What this changes for you:** set `DIALECT` in every `connector.py` to the real database. Restart every running
  broker, and run `kit init` again in each workspace. Keep "Execute all commands" and YOLO mode off in Cline. A script
  that used `<>` on a required column is refused: write `=` or IN. Where a `dictionary` or `dates` view must be filtered
  too, say so in that view's own file (docs/dataset_entry.md). The entries below that mention `run <code>`, `plan.html`,
  the plan code or `kit explore` describe the version before this one. Not tried yet in a live Cline, on a real Windows PC or
  on a database other than SQLite.
- **Windows checkouts get CRLF line endings** (new `.gitattributes`: `* text=auto`). Git still stores LF, so diffs stay clean,
  and Mac and Linux checkouts keep LF. ZIP downloads from GitHub also stay LF. The kit works with either.
  **What this changes for you:** nothing to run; an existing checkout changes a file's line endings only when Git next
  writes that file.
- **The agent can explore vague names again: `kit explore`** (`kit/explore.py`). The complete rule had made it so strict that
  it said it could not open the data dictionary, and `lookup` matched only close spellings in declared columns. `explore`
  matches words loosely against every dictionary, the tables' real column names and the glossaries, and lists what
  there is when nothing matches. `--in <dataset>` adds a light profile: dates, levels, and each column's blanks and
  number of values, from a sample of at most 10,000 rows. `--column <column> --where "<date column>=<date>"` lists every
  name inside the agreed range with its row count (GROUP BY, up to 31 days). The line: names and row counts are free;
  a wider range, an undeclared column with no range, or an undeclared column of numbers (it may be an amount) needs the
  analyst's `run <code>`. The rule tells the
  agent to explore as often as it helps and to let the analyst choose (`content/card.md`, `content/rules/01-role.md`,
  `kit/names.py`, `kit/start.py`).
- **`start` no longer misses names in lower case.** "the prime finance book" was dropped in silence; it is now an open name,
  with the closest names in the data (`kit/brief.py`, `kit/start.py`).
  **What this changes for you:** restart every running broker (an older one cannot send these queries), and run
  `kit init` again in each workspace. No query has a time limit unless the driver sets one.
- **The run code shows in the chat and `plan.html` for every source** (the owner's decision). For a source with a sign-in it
  was only in the broker's window, and analysts did not find it. The broker now returns the code to `kit check`
  (`kit/approval.py`, `kit/api.py`, `kit/pages.py`). It still works once, within 30 minutes, for that script version, and
  the broker still sends only the plan's queries. Since the agent can now read the code, the rule says that only the
  analyst's own `run <code>` approves (`content/card.md`), and the host's prompt before `kit run` matters more: keep
  "Execute all commands" off. This replaces what the entries below say about the code being only in the window.
  **What this changes for you:** restart every running broker, and run `kit init` again in each workspace.
- **No more dead end without a run code.** A broker left open while the kit was updated still said READY but could show
  no code, so no run could be approved, and `check` gave an unrelated error. `kit status` now names it and gives the
  restart steps, and `kit check` prints the steps itself whenever it waits for the broker (`kit/broker.py` `state_of`,
  `kit/status.py`, `kit/api.py`). The plan message ends with a `To approve` line: the code, or, for a source with a
  sign-in, where to find it (the broker's window, by design). The rule tells the agent to keep that line and what to
  do when the analyst sees no code.
  **What this changes for you:** restart every running broker, and run `kit init` again in each workspace.
- **The workspace rule is complete by itself.** Analysts' Cline loads rules only (no `AGENTS.md`, skills or
  workflows), and the short card sent it to other files for the steps. `content/card.md` (`.clinerules/00-kit.md` in a
  workspace) now holds the whole procedure: every command, the stages with their message forms, a tested example
  script, and what to do for each result of `check` and `run`. It is about 3,500 tokens instead of 1,200. The first
  command now carries `--profile`, so dates and names are known after one approval; asking the same question in a new
  conversation still opens a new session (`kit/start.py`). `content/rules/` is background only.
- **The wrong folder is reported.** Cline loads a workspace's rule only when that folder itself is open. `kit init`
  prints the folder to open, and `python -m kit start` in the kit's own folder says that it is not a workspace.
- **Faults found by running the procedure in a real workspace.** `{row.product}` in an answer printed a pandas method
  instead of the product's name, also in `analysis_standalone.py` (`kit/answer.py`, `kit/standalone.py`: the data's own
  label now comes first). `check` passed a script with no code in any step (`kit/runner.py` refuses it). The session
  card named the suggested skill after `new` ran without it (`kit/api.py`).
- **Tests in a real workspace.** New `tests/test_workspace.py` runs `kit init`, then every command through that
  workspace's own `kit.py`, and checks that the rule names no other file.
  **What this changes for you:** run `kit init` again in each workspace and `kit install` again where the global rule
  is used, then open the workspace folder itself. Edit `content/card.md` first when a rule changes. Not tried in a live
  Cline or on a real Windows PC yet.

- **The analyst approves a run in the broker's window (sources that need a sign-in).** `kit check` printed its plan
  code where the agent reads it, so the code proved that the script was unchanged, not that a person had approved it.
  New `kit/approval.py`: `kit check` sends the script to the broker, which reads the queries out of it, shows them in
  its window with a random one-time code, and keeps the code in memory only. `kit run --plan <code>` uses it once, for
  that script version, within 30 minutes; five wrong codes drop every waiting plan. The broker then sends only the
  plan's queries (in an f-string query only the values may differ: numbers, dates, names), and refuses a direct call
  even with its key. It builds lookup and profile queries again itself, so those caches carry no other SQL. The
  chat flow is the same in every host: reply `run <code>`. Sources without a sign-in work as before.
  **What this changes for you:** restart every running broker and run `kit init` again in each workspace. The
  broker must run before `kit check` on such a source (else `CHECK WAITS`), a re-run needs a new check, and
  `check` refuses SQL it cannot read in advance (`run_sql(sql)` with a variable). Not tried on a real Windows PC or
  in the production Cline yet.

- **Claude Code settings ask where the guide said they did.** `kit/hosts.py` had no "ask" rule for `kit run` and
  covered only Bash. It now asks, in every permission mode, before `run`, `lookup`, `profile`, `start`, `brief` and
  edits in `runs/`; covers PowerShell and `py`; denies edits to `.kit/`, `.claude/` and `checked.json`; and turns auto
  and bypass modes off for the workspace. Checked against the published settings documentation, not in a live session.

- **The README is a complete guide.** Eight steps from installing the kit to troubleshooting, with both ways to set up
  a workspace; `docs/deploy_kit.md` says what the global rule holds and when to write it again.

- **The broker serves lookups and profiles, and works from any folder.** `kit/broker.py` refused every
  `kit lookup`, `kit profile` and `start --lookup/--profile` query, because those save into `.kit/lookups/` and
  `.kit/profiles/`, not `runs/`. On a source that needs a login (production), names could never be looked up. It now
  accepts those two caches (never `.kit/` itself, which holds its key). The sign-in steps in `kit.py status` name the
  workspace's `kit.py` by its full path (`python "<workspace>\kit.py" broker`), since a terminal may open in the
  Python folder and `cd` in the Command Prompt does not change drive. The broker prints the workspace it serves, and
  warns when started outside one (`python -m kit broker`). `kit.py status` says why a started broker does not answer
  (window closed, or local connections blocked). Tested across processes: mock lake with a password, broker in its
  own process started from another folder, `kit run` in a third, wrong password then the right one, broker killed.

- **Japanese Windows (cp932) and PowerShell.** Every file the kit reads or writes names UTF-8 (`kit/`, `agent/`,
  tests): on a Japanese system `kit init` failed at once with a decode error, and results with Japanese names would
  have been written in cp932. The script process runs with `-X utf8` and keeps `SYSTEMROOT`/`TEMP` on Windows
  (`runner.child_env`), without which Python cannot start there. Console output a code page cannot show prints `?`
  instead of stopping. `names.norm` keeps letters of any language (it kept only a-z, so a Japanese name never
  matched, even typed exactly), normalises half-width/full-width forms, and splits Japanese where the script changes.
  `kit init` writes `py kit.py` where `python` is only the Microsoft Store stub. The card tells the agent to put
  words holding `$` in single quotes in PowerShell. Tests run under a Shift-JIS locale too.
  **What this changes for you:** run `kit init` again in each workspace (the card changed); give the analyst the
  new sign-in steps from `kit.py status`.

- **Docs caught up with the kit.** `README.md`, `AGENTS.md`, `docs/deploy_kit.md`, `docs/agent_kit.md`,
  `docs/extensions.md` and `docs/dataset_entry.md` now describe `kit start` as the first command, profiles and
  cached dictionaries, column-named datasets, large extracts, chart kinds, `answer.xlsx`, and linked detail views
  (how to document them and write skills over them). The design doc's example takes dates from the profile, not
  MAX(). Comments and docs name the page style plainly, not after any vendor.

- **A breakdown the request names brings in the dataset that has it.** In the "top counterparties" run no value
  named the detail dataset, so `start` never showed it; the agent went to another dataset and the simulated analyst
  invented a mapping table (45 turns, no run). `start` now adds any dataset whose own dimension column the request
  names (a column word no other dataset has, dictionary and dates views left out) to the skill's or the names'
  datasets, and lists the other datasets with their one-line descriptions instead of names only.

- **Fixes from nine simulated Cline runs (a small model as agent and analyst) on book and measure questions.** The value check
  read literals inside a subquery as the outer column's values (`product_id = 'USED'`); now only a comparison's
  own sides count. `lookup` asked "whole block or some?" for a measure selector (resource = RWA); a required-filter
  column is chosen, never narrowed. Capitalised words side by side that match nothing together are checked one by
  one ("IRB RWA"). Plurals in -ies match their singular ("counterparties", so a column word, not a name). The
  bundled skills no longer contradict the kit: `usage_comparison` takes "latest" from the profile, never
  MAX(as_of_date), and `usage_overview` reads loaded dates from the dates view. New skill `change_source`: find
  when a figure moved most in the daily series, then what drove it by product and, for credit RWA, by
  counterparty from `credit_detail`, as changes, never levels.

- **A linked detail view for "when, then who" questions.** The sample lake gains `credit_detail`: daily credit RWA
  by counterparty, product, location and credit component, generated so it sums exactly to usage_limits (USED,
  CLOSED, BOOKED, credit components) on the shared keys, with its dictionary and dates views. The year's largest
  day-on-day credit increase belongs to one counterparty, so a test can find when in usage_limits' daily series
  and who in the detail. `start --profile` now picks the datasets to profile by how specific the request's words
  are for each (a word naming one dataset outweighs one that names three).

- **Small data dictionaries are cached: names need no lookup query.** `kit profile` (and `start --profile`, now
  also for the datasets the request's names point to, up to 3) caches a dictionary view of up to 20,000 paths whole
  (`profile.DICT_MAX`; profile format 3). `find` and `start` then check every word against all cached dictionaries
  at once: a value found in two (FX: a business line and a risk class) is asked with both places; a node that
  holds several members is asked as whole block or members, with its size; a code matches only exactly; a cached
  dictionary outranks its dataset's documentation prose. `lookup`, the size check and the known-values check read
  the cache instead of sending a query, and `OPEN NAMES` says no lookup is needed. Lower-case words that name a
  dataset ("credit exposures") are not names. The samples gain `credit_exposures_dims` and `desk_risk_dims`. The
  script rules say a parameter step holds code (it failed the layout check in every comparison run).

- **Relative dates are the analyst's choice, and the request is agreed after the names.** A Cline run of a blurry
  request settled every name well (one lookup, one message, a Names line each), then chose "lately" and "last
  quarter" itself and wrote the script without showing the agreed request. The card now says relative dates are
  offered as the profile's dates (with their version) for the analyst to pick, asked in the same message as the
  open names, and that the whole request goes back as bullets for "agree" before `kit.py new`.

- **Blurry requests: the real names, without noise.** `request_names` (`kit/brief.py`) now also checks lower-case
  words that match a documented name by glossary, exact, initials or word ("loans" → Term Loans?), skips words
  that name a column ("business line": the breakdown), time words ("lately", "quarter": the date rules), filler
  and file-format words ("Excel"), and drops a capitalised word at any sentence start that matches nothing
  ("Also ..."). `start` lists only candidates from the datasets the request uses when there are any ("FX" no
  longer offers desk_risk's notes).

- **Excel output, and a large extract asks for what it needs.** Every run that answers also writes `answer.xlsx`
  (`kit/excel.py`): an About sheet (the answer, request, script and run) and one sheet per answer table, numbers as
  numbers; the page links it and the answer message names it (a Cline run asked "for Excel" could only offer CSV).
  `kit page` rewrites it too; a failed run removes it. A declared `Large extract:` more than twice the queries'
  estimate is refused with the number to declare (an agent declared 600,000 rows for a 64,000-row extract); one
  within the usual 50,000 is refused as unneeded. Profiles carry a format version: one cached by an older kit is
  read again (it lacked the combinations-in-use count, so the size check over-estimated tenfold).

## 2026-12-07 · Kit: fixed start and session, data profiles, more charts, approved large extracts

- **Large extracts the analyst approves; truer size estimates.** A script may declare `Large extract: up to N rows
  (<the analyst's reason>)` in its docstring (at most 1,000,000): `check` then allows queries up to N instead of
  50,000, the plan page opens with a Large extract notice and lists it first in its checklist, and the check message
  names it, so the analyst approves the size with `run <code>`. The refusal says how, after asking the analyst;
  the card says the same. The profile also counts the dimension view's rows (every combination of the hierarchies
  in use), which caps a query grouped by several hierarchies: product x location x component for a quarter is
  about 16,000 (actual 9,900), not 140,000.

- **Consistent runs and large extracts.** Two Cline runs of one multi-chart question agreed on every shared figure
  but differed in three places, each a kit gap, now closed: a pie with no `"y"` draws the table's first number
  column (it used to fail, and the agent then picked a percentage column); an answer field with no format reads as
  an analyst writes it (245,463, not 245463.0); the script rules say the answer states the headline figures, and
  the card's proposal names each requested view's breakdown and chart. Large extracts: a request's first word that
  matches nothing is a verb, not a name ("Extract ..." used to block the check); a date range (>=, <=, BETWEEN) is
  sized from the profile's dates (a quarter: 61 dates, not 244); a table longer than the page shows links its full
  CSV. Dry run: 11,568 rows extracted in 0.4 s, page 35 KB; 140,000- and 562,000-row pulls refused with how to
  narrow them.

- **Charts: a hover tip on every kind, and clicking a key highlights.** Bars, stacked bars and pie slices show the
  same styled tip as the line crosshair, at once, and the one under the mouse stays bright while the rest dim (the
  marks' SVG titles become the tip, so the slow browser tip does not show as well; without the script the titles
  still work). Clicking a legend key highlights its series or slice and dims the rest (the line thickens, the
  crosshair puts it in bold); clicking it again shows all. It used to hide the series.

- **More chart kinds, interactive charts, each table once, a warm page style.** `kit/charts.py`: `pie` (shares of one
  positive total, at most 8 slices) and `"stacked": true` for bar and barh; clicking a legend key hides or shows its
  series; a line chart's crosshair shows every series' value at the date under the mouse (the values sit once in
  the chart's `data-line` attribute, read by the page's own script; no library). Lines draw a dot per point only up
  to 60 dates, so a long series stays small (11 lines x 241 dates: about 100 KB instead of 562 KB) and the line
  limit rises from 1,000 to 5,000 dates. A chart card no longer folds a second copy of its table: it names the
  table shown below. `kit/templates/page.html`: a warm, quiet look (ivory page, clay accent, quiet borders,
  system serif headings), light and dark; charts use a warm 12-colour palette, clay first. `names.find`: a single
  glossary meaning settles a word the documentation also uses ("CLOSED"). Limits: line 5,000 dates, bars 60, pie
  8 slices, 12 series per chart; each page table shows 200 rows (the full table is its CSV).

- **The agent learns how to chart when it needs to.** A Cline run asked for "a line chart" answered with the table
  only: the chart instruction (`page.json`) lived in rule 04, which the short card no longer loads, so the agent
  never wrote one, then tried to draw the chart itself from the result files (blocked). Now `new` prints the chart
  rule, the run report and `kit page` say how to add a chart whenever a page has tables but none (naming the
  table), and the card says a chart comes from `page.json`, never from the agent.

- **Long time series chart cleanly; skills are suggested, not imposed.** Line charts no longer pad the axis below
  zero when every value is 0 or more, ticks may step by 2.5 (a 98K top shows 125K, not 150K), and twelve distinct
  colours replace eight: a chart of more than 12 series is refused with how to fix it, instead of two series
  sharing a colour (`kit/charts.py`). Skill matching ignores filler words ("a", "each", "over" picked the breach
  skill for a daily time series), and `start` suggests a skill: `new` uses one only when `--skill` names it, so a
  question no skill fits gets its own steps. Dry run: a full year of daily RWA by business line (241 dates x 11
  series, 2,651 rows) checks, runs and charts in under a second on the sample lake.

- **What two Cline runs of one question tripped on, now caught early; pages open inside VS Code.** `check` refuses
  `source=` naming a dataset instead of its connector (it used to fail only at run time, costing a second
  approval). A follow-up's Step cells may come after the skill's steps (the layout check used to demand exactly one
  cell per skill step, which pushed a drill-down into the agreed steps). The script rules say where imports go,
  and the card spells out how a follow-up extends the script (no need to open rule 05). The plan and answer
  messages say how to open the page in VS Code's integrated browser (Explorer > Open in Integrated Browser: a
  local file, no server, reloaded when rewritten), with the system browser as before for editors without it.

- **The data's shape is measured, not guessed, and without scanning the facts.** New `kit profile <dataset>`
  (`kit/profile.py`; also `start ... --profile`): members per hierarchy level and the dates loaded per split, from
  the small views a dataset names: `dictionary:` (dimension view) and the new `dates: <view> by <cols>` key, with
  `date_column:`. Without a view nothing is read unless the analyst allows `--scan` (one aggregate pass within the
  default filters). Kept a day. The size check uses a lookup, else the profile (an upper bound under a filtered
  ancestor), else says "profile first"; the old guesses (20 per level, 260 dates) are gone. It also counts a
  filter's own values only (a date subquery is one date, not its literals). `check` refuses MIN/MAX of a date
  column a dates view covers (it scans the table). `start` shows a profile once read; a plain `start` always opens
  a new session (the same request in a new task used to continue the old one). The sample lake gains
  `usage_limits_dims` and `usage_limits_dates` (generated by `sample.py`), so lookups no longer scan
  `usage_limits`. What this changes for you: regenerate the sample data (`python
  extensions/connectors/sample_lake/sample.py`); in production, name each large dataset's dimension and dates
  views in its file (`docs/dataset_entry.md`); scripts write dates as literals from the profile.

- **A fixed start, a kit-kept session and concise context, the same for every host.** The card's first rule makes
  the new `kit start` (`kit/start.py`) the first command of every analysis, one analysis per conversation (no host
  feature needed: some Cline versions have no workflows). `start` opens a session (`kit/session.py`,
  `.kit/session.json`) and prints only the request's slice of each layer: meaning in the data (the skill's dataset
  in full, one line per name), the matching skill, and the next command. About 2,400 tokens instead of `brief`'s
  6,000; again with the same request, names and lookups only. `new`, `check`, `run` and `lookup` move the session
  and end with its card (stage mark, request, skill, meaning, run state, NEXT options). A new session drops the last
  request's open names, which used to reach the next script and block its check. `kit new` from the command line
  needs a session. Every host now gets the same layout: the card (`content/card.md`, about 1,000 tokens, loaded
  every turn: `.clinerules/00-kit.md` for Cline, imported by `CLAUDE.md` for Claude Code), the full rules in
  `kit-rules/` for reference, `AGENTS.md`; `new` prints the script rules. Cline no longer gets workflows (the
  skill comes from `start`); `content/host_rules/` is gone. Self-setup: `kit install --host cline` writes a global
  Cline rule; in a folder with no `kit.py` its command (`kit_here.py`) sets the folder up and starts. What this
  changes for you: run `kit init` again (it removes the old `.clinerules/0*.md` files and workflows); start each
  new question in a new conversation; optionally run `python -B -m kit install --host cline` once.

- **Open names go to the data dictionary, then the analyst, never the folder's files.** An agent with an open name
  searched the workspace's files instead of running a lookup or asking. `find` and `brief` now end with an
  `OPEN NAMES` line giving one order: one lookup for every dimension member (approved), then one message to the
  analyst; no file search (`kit/names.py` `SETTLE_ORDER`). The lookup's "not there" verdict, rule 01 stage 2 and the
  Cline rule say the same. What this changes for you: re-run `kit init` so the workspace gets the new rules.

## 2026-12-04 · Kit: settle names before querying, step by step, plan and chart pages (0e939a8)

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
