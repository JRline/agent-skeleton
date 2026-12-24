# Setting up the analysis kit with Cline (or Claude Code)

How to put the kit (design: `docs/agent_kit.md`) in front of an analyst. The coding agent (Cline in VS Code, or Claude
Code) is the loop. The kit is its toolbox and its guards. Every analysis is one Python script that the agent writes
and the kit runs, so each number in an answer traces back to a query or a line of code.

The steps are the same on a laptop with the synthetic lake and in the closed environment with the real one. Only
step 4 (the lake connector) and step 7 (sign-in) differ.

Status (2026-12-03): `kit init` and the generated files are tested. A Claude Code dry run on a golden task answered
correctly. An end-to-end trial in Cline has not been done yet: report anything that differs from this guide.

## 1. What you need

- **VS Code with the Cline extension.** Set its model provider in Cline's settings to the one your organisation
  approves. The kit does not call a model itself.
- **Python 3.10 or newer**, in a virtual environment, preferably on the analyst's local drive (faster).
- **The kit's folder**, readable from the analyst's computer: a local folder or a shared drive. The workspace
  calls into it and the kit writes nothing into it while it runs.

## 2. Get the kit

From git:

    git clone -b agent-kit <repository URL> agent-kit

Into a closed environment, package only what git tracks, so that no runs, logs or local data travel with it:

    git archive --format=zip -o agent-kit.zip agent-kit
    unzip -l agent-kit.zip        # check the list before transferring it

## 3. Python, packages and a check

The kit's folder can stay on a shared drive. Put the Python environment on each analyst's **local drive** if you
can: it works on a shared drive too, but Python reads thousands of small files from it (pandas, numpy) at every
start, so each `kit.py` command and each run is noticeably slower there. The kit itself writes nothing into its
folder while it runs (no `__pycache__`), so many analysts can use one shared copy.

Each analyst, once, in their own terminal (these steps are outside the agent: it never installs anything).

Windows (PowerShell), with the kit at `S:\tools\agent-kit` (use your own path):

    py -3 -m venv "$env:LOCALAPPDATA\agent-kit\.venv"
    & "$env:LOCALAPPDATA\agent-kit\.venv\Scripts\Activate.ps1"
    pip install -r S:\tools\agent-kit\requirements.txt
    cd S:\tools\agent-kit
    python -B -m kit describe                         # lists the datasets: the kit and its packages work

macOS or Linux, with the kit at `/shared/agent-kit`:

    python3 -m venv ~/.venvs/agent-kit && source ~/.venvs/agent-kit/bin/activate
    pip install -r /shared/agent-kit/requirements.txt
    cd /shared/agent-kit && python -B -m kit describe

`-B` keeps Python from writing `__pycache__` into the shared folder. If PowerShell refuses to run `Activate.ps1`,
call the environment's Python directly instead: `& "$env:LOCALAPPDATA\agent-kit\.venv\Scripts\python.exe" -B -m kit ...`.

The kit's administrator checks a new version on their own copy (not the shared one), which also builds the trial
data:

    python scripts/setup_local.py                         # trial only: builds the synthetic lake and sample inputs
    python -m unittest discover -s tests -t .

`requirements.txt` lists only the kit's packages: pydantic, pydantic-settings, pandas (with numpy), openpyxl (Excel
inputs), sqlglot (the SQL guard) and pyodbc (a real lake, together with the lake's ODBC driver). In the closed
environment, every package needs approval. The tests use the synthetic SQLite lake and need no network.

## 4. The lake connector (closed environment only)

1. Copy `extensions/connectors/_template/` to a folder named after the source.
2. Set `KIND = "odbc"` and its `CONNECTION_STRING`. Never put a user or password in it: the analyst signs in
   through the broker (step 7). Set the driver's own query timeout in the connection string (15 minutes).
3. Describe each dataset and its required filters in `datasets/<dataset>.md` (format: `docs/dataset_entry.md`).
4. Check with `python -m kit describe`: it should list the datasets.

## 5. Create the analyst's workspace

Create one folder per analyst or per piece of work, preferably on the analyst's local drive (a shared or synced
folder works but is slower). It may be inside a project (a git repository) or a subfolder of the kit's folder
(e.g. `workspace`), not the kit's folder itself. Analyses always go to the workspace's `runs/`, and the kit's
state to `.kit/`: each holds a `.gitignore` of `*`, so git never takes them up and the project's own `.gitignore`
is left alone. A workspace inside the kit's folder is ignored whole. Run `kit init` from the kit's folder with the environment
from step 3 active.
The workspace remembers that interpreter, so the agent can call plain `python` or `python3`:

    python -B -m kit init --host cline ~/analysis                       # Windows: ... "$env:USERPROFILE\analysis"

`kit status` shows the Python the workspace uses, and adds a tip if that environment is inside the kit's folder.

**Or let Cline set the folder up itself.** Run once, from the kit's folder with the environment active:

    python -B -m kit install --host cline

It writes a global Cline rule, `analysis-kit.md`, in Cline's global rules folder (`Documents/Cline/Rules`, or the
folder given with `--to`). In any folder without `kit.py`, the analyst's first question then makes the agent set the
folder up (what `kit init` writes) and start the analysis, in one approval. A global rule applies to every Cline
task on the machine: use it where that Cline is for analysis. Later updates still need `kit init` on the folder.
The rule holds absolute paths (the kit's `kit_here.py` and the environment's Python, as they were at `kit install`):
run `kit install` again after moving the kit or rebuilding the environment; `kit init` never rewrites it. If the
agent ignores it, check that `analysis-kit.md` is listed and on under the global rules in Cline's rules popover; if
Cline reads its global rules from another folder, give that folder with `--to`. Delete the file to remove it.
Claude Code has no such folder the kit writes to: run `kit init --host claude` per folder.

For Cline, it writes:

| File | What it is for |
|---|---|
| `kit.py` | The launcher the agent calls (`python kit.py start / new / check / run`). It points to the kit's folder and its interpreter: don't edit it, run `kit init` again instead. |
| `.clinerules/00-kit.md` | The working rule, complete in one file (about 3,600 tokens, loaded every turn): the first command, every command and when to use it, the five stages step by step with the message forms, an example script, what to do for each result of `check` and `run`, and what the agent must never do. It needs no other file, workflow or skill feature. The commands print the rest (datasets, names, dates, the skill's steps). The same text serves every host. |
| `kit-rules/01-role.md` … `06-next-steps.md` | Longer background on each stage, for people and rare cases. Not loaded, and no step depends on it. |
| `glossary.md` | Your own words for things in the data (`- Markets: division = Global Markets`). The agent adds a line only after you confirm a meaning; `kit init` never overwrites it. |
| `AGENTS.md` | The index: the card, every rule file by its exact path, and the commands. Rules refer to each other by path too. |
| `.clineignore` | Hides `runs/*/results/` (the query results) and `.kit/` (the broker's address and key) from Cline. The agent sees results only through the kit's report. |
| `runs/` | One folder per analysis. |

The rules name the command that works on this machine: `python3 kit.py` where there is no `python` command.

Input files (spreadsheets, CSVs) that `read_input("<name>")` reads go in the kit's `sandbox/inputs/` folder for now.
The workspace does not have an inputs folder of its own yet.

Run `kit init` again after updating the kit or its skills, or after moving the kit's folder. It rewrites these files,
removes the ones an earlier `kit init` wrote that are no longer used (listed in `.kit/generated.json`), and keeps
`runs/` and any rule files of your own.

## 6. Set up Cline in the workspace

1. **Open the workspace folder itself** in VS Code (File > Open Folder…), not a parent folder. Cline reads
   `.clinerules/` and `.clineignore` from the workspace root. Opened one level up, or on the kit's own folder, it works
   without the rule (`kit.py` cannot see which folder is open, so `kit init` prints the folder to open).
2. **Check the rule is on.** In Cline's rules popover (under the chat box), `00-kit.md` should be
   listed and switched on. A quick test: ask a question; the first command must be `kit.py start ... --profile` and
   each reply must start with `[Workflow N/5 · ...]`.
3. **Auto-approve.** The approvals follow the LangGraph agent's: you approve writing code and reading data, and
   you approve a run only after the kit has checked it and the agent has shown you its queries.
   - Keep **"Edit files"** set to ask: each script edit is shown to you as a diff.
   - Keep **"Execute all commands"** off: `kit.py run`, the step that reads data, must always ask.
   - **"Execute safe commands"** may be on, if your Cline version has it: the rules tell the agent that only
     `kit.py status / skills / describe / check / new` are safe (they touch no data), so those run without asking.
     With it off, you approve those too; nothing else changes.
   - Keep reads of project files set to ask if you can: the agent needs no file reads (the commands print
     everything), so a read request shows it has gone off the procedure. `.clineignore` hides the results and the
     broker files in any case.
   - If your Cline asks for every action, nothing changes: the procedure is built for one command per stage
     (about four or five approvals per analysis).
4. **Terminal.** Cline runs `kit.py` in VS Code's terminal and reads its output. If Cline says it cannot read the
   output ("shell integration unavailable"), update VS Code and set the default terminal profile to bash, zsh or
   PowerShell.
5. **Plan and Act.** Either mode works. Plan mode is useful when you want the agent to agree the steps with you
   before it creates the script.

## Daily use

- **A new question: a new Cline task.** Type the question; the agent's first command is `kit.py start ... --profile`. Approve
  it; the agent shows what your words mean in the data and asks about anything open.
- After each step the agent offers the next options (the session card at the end of every kit output). Pick one.
- You approve: any lookup of names in the data, the script edit, then `run <code>` after reading `plan.html` (the code
  is in the chat and at the end of that page).
- A follow-up on the same analysis (other dates, another breakdown, a drill-down) stays in the same task. A
  different question goes to a new task: the conversation would otherwise carry the last analysis's names and
  dates into it. The agent says so if you ask one in the old task.
- Do not use Cline's `/newtask` for a new question: it copies the old conversation's context.

## 7. Sign in (only for sources that need a login)

The analyst opens their **own** terminal (a separate window, or a VS Code terminal that Cline did not open) and
runs the workspace's `kit.py` by its full path, which `kit.py status` prints in the sign-in steps:

    python "C:\Users\me\analysis\kit.py" broker

The full path matters: a new terminal opens in the home or the Python folder, and in the Windows Command Prompt
`cd` does not change drive, so a bare `kit.py` may not be found, or may be another folder's. The broker serves the
workspace whose `kit.py` started it, whatever the current folder, and says which in its first line
(`Broker ready for <workspace> ...`). Started as `python -m kit broker` from the kit's folder, it serves the kit's
own sandbox instead (it prints a note): no workspace's `kit run` would reach it.

It asks for the user ID and password once and keeps them in memory only. It tests them straight away with one
catalogue call (no data): a wrong password is reported in the broker's window and asked again, up to three times,
after which the broker stops without starting. It then serves `kit run`'s queries until Ctrl+C, printing one line per
query. Ctrl+C stops it within a second, also on Windows and in the middle of a long query (a query already sent
keeps running on the lake server until it ends). If the source stops accepting the sign-in while it runs (a password changed or expired), the broker asks for
it again in its window and retries that query once. The broker writes results only into the workspace's `runs/` folder and the kit's
lookup and profile caches (`.kit/lookups/`, `.kit/profiles/`), and only for checked read-only SELECTs. Without it, a query on a source that needs a login fails with a message saying to
start it. The agent must not start the broker. Refuse if it asks to run it.

**Approving a run.** For a source that needs a login, `kit.py check` sends the script to the broker, which reads the
queries out of it and makes a one-time code. The code is on the `To approve` line in the chat, at the end of `plan.html`
and in the broker's window. Read the queries (in `plan.html`, laid out with their filters, or in the window), then reply
`run <code>` in the chat.

- The broker must be running before `kit.py check`. If it is not, the check says `CHECK WAITS`.
- A code works once, for that version of the script, within 30 minutes. A re-run, an edit or a restarted broker needs
  a new check and a new code. After five wrong codes the broker drops every waiting plan.
- During the run the broker sends only the queries it showed. In a query with `{values}`, only the values may differ,
  and each must be a number, a date or a name.
- `check` refuses SQL it cannot read in advance (`run_sql(sql)` with a variable): the agent writes it in the call.
- Name lookups, profiles and exploring need no code: the broker writes those small queries itself. The exceptions are
  a range over 31 days, a column of numbers the dataset's file does not declare as names (it may be an amount), and an
  undeclared column with no range: `kit.py explore` shows that query and waits for your `run <code>`. Your tool still asks you
  before the command.
- **Not sure of a name?** Say so ("something like the hedge fund book"). The agent then explores the data dictionaries
  with `kit.py explore` and offers likely names; you choose. Exploring never shows amounts. Its light profile reads at
  most 10,000 rows of a table, so the server can stop early. Once a date is agreed it can also list every name in a
  column on that date (up to 31 days), which reads those days; there is no time limit except your driver's own.
- A source without a login needs no broker: its code belongs to the script's text and works until you change it.

**What keeps the approval yours.** The agent can read the code, so the kit cannot prove that you replied before a run.
Two things do: the rule, which makes the agent stop after the check and wait for your `run <code>`, and your tool's own
prompt before `kit.py run`. Keep "Execute all commands" off, and refuse a `kit.py run` you did not reply to. The broker
still sends only the queries of the plan, once.

The synthetic trial lake needs no login, so skip this step for a trial.

If `kit.py status` says "A broker was started but does not answer", the broker's window was closed (start it
again) or a firewall or security tool blocks local connections (127.0.0.1) for Python: the line gives the error.

**Windows with a Japanese (or other non-English) system language.** The kit reads and writes every file as UTF-8,
whatever the system's code page (cp932 on a Japanese Windows), so rules, skills, results and Japanese names in the
data work unchanged. Names are matched after Unicode normalisation (half-width ｶﾅ = カナ, ＡＢＣ = ABC), and a
Japanese name is split where the script changes (ベルメア工業 = ベルメア + 工業), so a partial name is found and
offered for the analyst to confirm. Output a console cannot show appears as `?` rather than stopping the command.
Where `python` is only the Microsoft Store stub, `kit init` writes `py kit.py` into the rules.

## 8. Run an analysis

Start a new Cline task and ask, e.g. "How did RWA by division change between 2025-09-30 and the latest date?".
The agent's first command is `kit.py start ... --profile`: it picks the skill that fits and shows what your words mean in the
data. The agent then:

| Step | What the agent does | What you approve |
|---|---|---|
| 0 | `python kit.py start "<your question>" --profile`: opens the session and prints, for this question only, what your words mean in the data (the datasets it needs, including one whose column you name, e.g. "counterparties"), the suggested skill and the next command. It starts with one setup line; the full status (which sources are ready, whether you need to sign in: step 7) only when a source is not ready | the command |
| 1 | Part of the same command (`--profile`): reads the datasets' small dictionary and dates views (never the data itself; `kit.py profile <dataset> --scan` only if you allow it), caches a dictionary of up to 20,000 paths, and checks every word against it with no further query. Asks you, in one message with numbered choices, about each open name ("Markets": Global Markets or Market risk? a node with several members: the whole block or some?), a relative date (offered as the dates loaded) and a missing measure or period; `kit.py lookup` only for a name no cached dictionary holds. Then sends the agreed request as bullets | the commands, and "agree"; `glossary.md` in your workspace remembers meanings you confirmed |
| 2 | `python kit.py new "<title>" --skill <skill> --request "..."`: creates `runs/<date>-<title>/analysis.py` with one cell per step | the command |
| 3 | Fills the cells: `run_sql(...)` queries, pandas steps, and an `answer()` template whose numbers are script variables | the edit, shown as a diff |
| 4 | `python kit.py check runs/<folder>/analysis.py`: checks the code and every query (one SELECT, documented datasets, required filters) without running anything. A problem goes back to the agent, which fixes the cell and checks again; you are not asked | nothing, if "Execute safe commands" is on |
| 5 | Writes the plan to `runs/<folder>/plan.html` and sends you a short message with a link to it. Open it in VS Code (right-click it in the Explorer > Open in Integrated Browser, if your VS Code has the integrated browser; it reloads when the page is rewritten) or in your browser: each step with what it reads, and under it each query (click to unfold its SQL, its source and a table of its filters), any input file, a list of what to check, and a plan code. For a source that needs a login the code is in your broker window instead (step 7). Reply `run <code>` to approve, or say what to change | **your reply: this is the approval of the queries** |
| 6 | `python kit.py run runs/<folder>/analysis.py --plan <code>`: runs the checked script in an isolated process and prints a report. The kit refuses a script that has not passed its check as it is now, or a code other than that check's | **the command: the approval to read data** |
| 7 | On an error, fixes the cell named in the report, checks and runs again | each edit and run |
| 8 | Writes `runs/<folder>/answer.html` (the answer, any charts, its result tables, each step as it ran with its queries folded, where each number comes from) and `answer.xlsx` (the same tables for Excel), and replies with the ANSWER message from the report, unchanged (the text and a pointer to the file), then numbered next steps (a drill-down, other dates, another breakdown, how a number was made, a new analysis) | — |

Every reply ends with a short numbered list of next steps, the recommended one first: reply with the number to pick
one. After three failed runs on the same problem the agent stops and offers options instead of retrying.

Count the approvals a task takes: that is the baseline for the next build stage.

**Large extracts.** `kit.py check` estimates each query's rows from the profile and refuses one that pulls a dataset
at full granularity. When you do want a large table (e.g. 50,000 rows for Excel), say so: the agent adds the line
`Large extract: up to N rows (<reason>)` to the script's docstring (at most 1,000,000, and not more than twice the
estimate), and the plan page shows it for your approval. Long tables are linked as CSV from the answer page.

**Follow-ups and rejections.** Ask a follow-up in the same chat: the agent adds cells to the same script and runs it
again. When you reject an edit or a result, give a reason. The rules tell the agent that your reason outranks its
plan.

## 9. Where the results are

Each analysis folder `runs/<date>-<title>/` keeps:

- `analysis.py`: the script, which is the audit trail. Anyone can read it to see where each number came from.
- `history/NNN.py` and `NNN.json`: every version that was run, with its outcome.
- `results/`: the query results (hidden from the agent).
- `record.json`: the last run's cells, queries, values and answer.
- `plan.html` and `answer.html`: the plan you approved and the latest answer, as pages for your browser.
- `answer.xlsx`: the answer's tables, one sheet each, with an About sheet (the answer, request, script and run).
- `page.json` (when you asked for a chart): which tables to draw and how (bar, barh, stacked, line, pie). Ask the
  agent to change it; `kit.py page` redraws the page without running anything.
- `analysis_standalone.py`: the same analysis, runnable by anyone without the kit, the agent or the broker.

To re-run an analysis yourself, or to give it to someone who has no kit, use `analysis_standalone.py`:
`python analysis_standalone.py`. It needs Python, pandas and, for an ODBC source, pyodbc and the driver its
connection string names. It asks for your user ID, and your password with getpass (not shown), once per source,
keeps them in memory for that run only and prints the answer. It holds each source's connection string (server and
database, never a user ID or password). Input files go in an `inputs` folder beside it. Each run that answers
rewrites it; a failed run removes it, so it always matches the latest answer.

## 10. Troubleshooting

| What you see | What to do |
|---|---|
| `python: command not found` in Cline | Run `kit init` again: it writes `python3 kit.py` into the rules when there is no `python` command. |
| `No module named 'pydantic'` (or pandas), or the interpreter is not found | `kit.py` stores the path of the virtual environment's Python, and it was moved or deleted. Recreate it (step 3), activate it and run `kit init` again. |
| The broker says "Sign-in … failed" although the user ID and password are correct | The driver may want the sign-in in another form. Run `python kit.py signin-test` in your own terminal: it tries each form with a real connection (asking before each further try, since accounts may lock) and prints the two lines to put in the connector's `connector.py`. |
| "ask the analyst to start the broker…", or a source shows NEEDS THE ANALYST in `kit.py status` | The source needs a login: start `python kit.py broker` in your own terminal (step 7). |
| A source shows NEEDS THE KIT'S ADMINISTRATOR in `kit.py status` | The status line says what is missing (local data, the pyodbc package, a connector that could not be loaded): fix it in the kit's folder (steps 3 and 4). |
| "source='X' is wrong…" | The agent used the dataset name as the source. The message names the right one, and the agent normally fixes it on the next run. |
| The agent queries data in the terminal (`python -c`, `sqlite3`, running `analysis.py` directly, `cat` on a data file) | Not normal: reject it with the reason "only through kit.py". Every query belongs in the script, where it is checked and shown to you first. Check that the workspace has the current rules (`.clinerules/00-kit.md` and `kit-rules/`; run `kit init` again if not). |
| "kit run: … has not passed `kit.py check` in its current form" | Normal: the agent ran before checking, or edited after the check. It checks, sends you the message pointing to the new `plan.html`, and waits for your `run <code>`. |
| "kit run: … needs `--plan <code>`" | The agent tried to run without your reply to the plan. It should send you the plan message; ask it to if it doesn't. |
| `CHECK WAITS` … the broker's window, which is not running | Start the broker (step 7), tell the agent "signed in", and it checks again. |
| "this is not a code the broker is waiting for" | The code was used, is older than 30 minutes, was replaced by a newer check, or the broker was restarted. The agent checks again; reply with the new code. |
| No run code anywhere after the check | It is on the `To approve` line in the chat and at the end of `plan.html`. Tell the agent "I see no code" and it checks again. |
| "The broker was started before the kit was updated" | It cannot give the check a code: Ctrl+C in its window, then start it again. |
| "This query is not in the plan the analyst approved" | A value in the query was not a number, a date or a name when it ran. Nothing was sent; the agent rewrites the query and checks again. |
| The answer has numbers that are not in the report's ANSWER | Ask the agent to reply with the ANSWER text only (rule `04-evidence.md`). |
| The kit's folder was moved or renamed | Run `kit init` again from the new location: `kit.py` stores the old path. |

## Claude Code instead of Cline

    python -m kit init --host claude ~/analysis

This writes the same card and rules as for Cline (`kit-rules/00-kit.md`, the full rules in `kit-rules/`), an
`AGENTS.md` index, a `CLAUDE.md` that imports the index and the card (`@AGENTS.md`, `@kit-rules/00-kit.md`),
`.claude/skills/<skill>/SKILL.md`, and `.claude/settings.json`. The analysis flow is the same: `kit.py start` first,
the session card after every command, one analysis per conversation.
The settings file allows `kit.py status / skills / describe / find / check / new / page` without asking (they touch no
data). It asks before `kit.py run / lookup / profile / explore / start / brief` and every edit in `runs/`, whatever the permission
mode, and turns auto mode and bypass mode off for the workspace. It denies `python -c`, running scripts in `runs/`
directly, `sqlite3`, reading `runs/*/results/` and `.kit/`, editing `kit.py`, the rules, the index or these settings,
and starting the broker. Each command rule covers Bash and PowerShell, and `python`, `python3` and `py`. These rules
match the command as it is typed, so they catch slips, not a determined workaround; for a source that needs a login
the broker's code is the real approval. A setting your organisation manages outranks this file. Start `claude` in the folder and accept its
trust prompt once: until you do, Claude Code ignores the workspace's allow rules and asks before every `kit.py` call.
Skills run as `/usage_comparison`. Everything else (broker, runs, results) is the same.

## Before production

- Security review of `agent/pysandbox.py`, which has no OS-level network or memory isolation.
- A read-only lake account, with the dataset files as the allowlist, and the ODBC driver's own query timeout set to
  15 minutes.
- Pin `pyodbc` (and every package) to production's versions.
- Still to build (`docs/agent_kit.md` §11): the query cache, the evidence check (`kit/evidence.py`), and `kit grade`.
