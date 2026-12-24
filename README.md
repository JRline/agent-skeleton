# Analysis kit for coding agents

A toolbox and a set of guards that let an analyst answer data questions with a coding agent (Cline in VS Code now;
Claude Code or GitHub Copilot later). The agent is the loop. The kit makes every analysis **one Python script**
that the agent writes and the kit checks and runs, so each number in an answer traces back to a query or a line of
code.

- **Read-only data.** Every query is checked (one SELECT on documented datasets, required filters) before it
  reaches the lake, and runs on a read-only connection.
- **No arithmetic by the model.** The answer is a template whose numbers are references to script variables.
- **Isolated runs.** Scripts run in a separate `python -I` process with restricted imports and no file writes.
- **Sign-in stays with the analyst.** A login broker in the analyst's own terminal holds the password in memory;
  the agent never sees it. For such a source the broker's window also shows each run's queries with a one-time code,
  and only the queries you approve there reach the lake.
- **Synthetic data only** in this repository.

## Contents

1. [Install the kit (once per computer)](#1-install-the-kit-once-per-computer)
2. [Set up a workspace](#2-set-up-a-workspace): by hand with `kit init`, or automatically with the global rule
3. [Set up Cline](#3-set-up-cline)
4. [Sign in to a data source](#4-sign-in-to-a-data-source)
5. [Run an analysis](#5-run-an-analysis)
6. [Results and re-running](#6-results-and-re-running)
7. [Keep it up to date](#7-keep-it-up-to-date)
8. [Troubleshooting](#8-troubleshooting)

The kit's administrator also connects the real data source (`extensions/connectors/`,
[docs/extensions.md](docs/extensions.md)) and checks each new version (`python -m unittest discover -s tests -t .`).
Every step below that runs a command is done **by the analyst in their own terminal**: the agent never installs
anything, never runs `kit init` or `kit install`, and never starts the sign-in broker.

### Trying it on a laptop (synthetic lake)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python scripts/setup_local.py                     # builds the synthetic lake and sample inputs (no data is in git)
python -m unittest discover -s tests -t .
python -m kit init --host cline ~/analysis        # or --host claude
```

Then open `~/analysis` in VS Code and ask Cline, e.g. "How did RWA by division change between 2025-09-30 and the
latest date?". The synthetic lake needs no sign-in, so step 4 does not apply.

## 1. Install the kit (once per computer)

You need VS Code with the Cline extension (its model provider set to the one your organisation approves), Python
3.10 or newer, and the kit's folder, local or on a shared drive. Put the Python environment on your **local drive**
if you can: on a shared drive every command starts noticeably slower.

Windows (PowerShell), with the kit at `S:\tools\agent-kit`:

```powershell
py -3 -m venv "$env:LOCALAPPDATA\agent-kit\.venv"
& "$env:LOCALAPPDATA\agent-kit\.venv\Scripts\Activate.ps1"
pip install -r S:\tools\agent-kit\requirements.txt
cd S:\tools\agent-kit
python -B -m kit describe          # lists the datasets: the kit and its packages work
```

macOS or Linux, with the kit at `/shared/agent-kit`:

```bash
python3 -m venv ~/.venvs/agent-kit && source ~/.venvs/agent-kit/bin/activate
pip install -r /shared/agent-kit/requirements.txt
cd /shared/agent-kit && python -B -m kit describe
```

`-B` keeps Python from writing into the kit's folder, so many analysts can share one copy. If PowerShell refuses to
run `Activate.ps1`, call the environment's Python directly: `& "$env:LOCALAPPDATA\agent-kit\.venv\Scripts\python.exe" -B -m kit ...`.

## 2. Set up a workspace

A workspace is the folder you open in VS Code: one per analyst or per piece of work, preferably on your local
drive. Not your home folder and not the kit's folder itself (a subfolder of it is fine). There are two ways; both
write the same files. Run either from the kit's folder with the environment from step 1 active.

### Option A: by hand, per folder (`kit init`)

```bash
python -B -m kit init --host cline ~/analysis       # Windows: ... "$env:USERPROFILE\analysis"
```

Use this when you want to control which folders are workspaces, or for Claude Code (`--host claude`).

### Option B: automatically, with the global rule (`kit install`, Cline only)

```bash
python -B -m kit install --host cline
```

This writes one file, `analysis-kit.md`, into Cline's global rules folder (`Documents/Cline/Rules` in your home
folder; give another with `--to "<folder>"`). Cline loads global rules in **every** task on the computer, in every
folder. How it works:

1. The rule says: in a folder with **no** `kit.py`, when you ask a question about data, the agent's first and only
   command is
   `py "<kit folder>\kit_here.py" --python "<the environment's python>" --host cline start "<your question>"`.
   In a folder that has `kit.py`, the rule does nothing and the folder's own card applies.
2. You approve that one command. `kit_here.py` switches to the environment's Python, writes the workspace (what
   `kit init` writes) into the open folder, and starts the analysis. It refuses to run in your home folder.
3. From then on the folder's own card (`.clinerules/00-kit.md`) and its short `python kit.py ...` commands take over.

What to know:

- The rule holds **absolute paths**: the kit's folder and the environment's Python, as they were when you ran
  `kit install`. Run `kit install` again after moving or renaming the kit's folder or rebuilding the environment.
- `kit init` and the first-question setup refresh a workspace, never the global rule. Only `kit install` writes it.
- Use it only where that Cline is used for analysis: every Cline task on the computer sees the rule.
- If the agent does not follow it, open Cline's rules popover (under the chat box): `analysis-kit.md` should be
  listed under the global rules and switched on. If it is missing, Cline reads its global rules from another folder
  on your computer (for example when Documents is redirected): run `kit install --to "<that folder>"`.
- To remove it, delete `analysis-kit.md` from the global rules folder.

### What a workspace holds

| File | What it is for |
|---|---|
| `kit.py` | The launcher the agent calls. It stores the kit's folder and the environment's Python: don't edit it, run `kit init` again instead |
| `.clinerules/00-kit.md` | The working rule: the whole procedure, every step and limit, in one file. Cline loads it on every turn and needs no other file |
| `kit-rules/` | Longer background on each stage, for people and rare cases. No step depends on it |
| `AGENTS.md` | The index of the card, rules and commands |
| `glossary.md` | Your own words for things in the data. The agent adds a line only after you confirm a meaning; `kit init` never overwrites it |
| `.clineignore` | Hides query results and the broker's key from the agent |
| `runs/`, `.kit/` | One folder per analysis, and the kit's state (each with its own `.gitignore`) |

## 3. Set up Cline

1. **Open the workspace folder itself** (File > Open Folder), not a parent folder and not the kit's own folder. Cline
   loads rules only from the folder that is open: opened one level up, it works without the kit's rule.
2. In Cline's rules popover (under the chat box), check that `00-kit.md` is listed and switched on. Then ask a question:
   the first command must be `kit.py start ... --profile` and each reply must start with `[Workflow N/5 · ...]`. If
   not, the rule is not loaded: check the open folder first.
3. **Approvals.** Keep "Edit files" set to ask (each script edit is shown as a diff) and "Execute all commands" off
   (`kit.py run`, the step that reads data, must always ask). "Execute safe commands" may be on: only
   `kit.py status / skills / describe / check / new` touch no data. If your Cline asks for every action, nothing
   changes: the procedure needs about four or five approvals per analysis.
4. **Terminal.** If Cline says it cannot read the terminal's output ("shell integration unavailable"), update VS Code
   and set the default terminal profile to PowerShell, bash or zsh.

## 4. Sign in to a data source

Only for a source that needs a login. `kit.py status` (or the agent's setup line) says when, and prints the exact
command. Open **your own** terminal (a separate window, or a VS Code terminal Cline did not open) and run the
workspace's `kit.py` by its full path:

```powershell
python "C:\Users\<you>\analysis\kit.py" broker
```

- The full path matters: a new terminal starts in your home or another folder, and in the Command Prompt `cd` does
  not change drive. The broker's first line names the workspace it serves: `Broker ready for <workspace> ...`.
  Check it is the folder you opened in VS Code.
- Enter your user ID and password **there, never in the chat**. They stay in that window's memory only. A wrong
  password is reported and asked again (three tries).
- **Leave the window open** while you work. Ctrl+C stops it. Start it again each working session.
- **You approve each run here.** When a script passes its check, this window shows its queries and a one-time code. If
  they are what you want, reply `run <code>` in the chat with that code. The agent cannot see it. A code works once,
  within 30 minutes.
- If `kit.py status` says "A broker was started but does not answer", its window was closed (start it again) or a
  security tool blocks local connections (127.0.0.1) for Python: the line gives the error.
- If the sign-in keeps failing with the right password, run `python "<workspace>\kit.py" signin-test` in the same
  window and send its result to the kit's administrator.

## 5. Run an analysis

**One question per Cline task.** Start a new task (not `/newtask`, which copies the old conversation) and ask in
plain words. The first line of each reply says where you are: `**[Workflow N/5 · stage]**`, or
`**[Ad hoc · outside the workflow]**` for anything that is not an analysis (nothing in an ad hoc reply is checked or
recorded by the kit).

| Step | What you say or do | What the agent does | What you check before you go on |
|---|---|---|---|
| 1 Setup | Start a chat: "Check the setup" (or ask your question straight away) | Runs `kit.py status` and tells you which data sources are ready, then offers numbered next steps | Every source you need says READY. If not, follow the steps it gives (step 4 above) |
| 2 Agree the request | Ask in your own words in a **new** chat, e.g. "How has RWA moved since the quarter end?" | Runs `kit.py start ... --profile`: what your words mean in the data (checked against the cached data dictionaries), the skill that fits, and the dates loaded. Asks you, with numbered choices, about any open name, a relative date ("lately", "last quarter") or a missing measure, period or slice, then sends the whole request back as bullets | Each name and date in the bullets. Reply "agree", or say what to change. It must not guess a period or slice |
| 3 Script | Approve each edit (shown as a diff) | Writes `runs/<folder>/analysis.py`, one cell per step, and runs `kit.py check` until the checks pass. Then writes **the plan** to `runs/<folder>/plan.html` and sends you a short message with a link to it. Open it in your browser: each step shows what it reads; click a query to unfold its SQL and a table of its filters; then a "Before you approve, check" list and the code | The dates or period, the fiscal year, the slice and the business filters in the filter table. Reply `run <code>` to approve, or say what to change |
| 4 Run and answer | Reply `run <code>` (the code is in the plan message, or in your broker window for a source that needs a login); approve the `kit.py run ... --plan <code>` command when your tool asks | Runs the checked script, writes **the answer** to `runs/<folder>/answer.html` and sends you its text with a link to the page. The page has the answer, any charts (ask the agent for one: it writes `page.json` and redraws the page without re-running), the result tables (each with a Copy button that pastes into Excel), each step as it ran with its queries folded under it, and a table of where each number comes from (the script variable). `answer.xlsx` beside it holds the same tables for Excel | The numbers come only from the answer and its tables. `answer.html` shows which script variable each number is |
| 5 Next steps | Reply with a number, or ask a follow-up | Offers 2 to 5 numbered options: a drill-down, other dates, another breakdown, how a number was made, a new analysis | A follow-up goes back to step 2 on the same script |

- A follow-up on the same analysis (other dates, another breakdown) stays in the same task; a different question
  goes to a new task.
- If a run fails, the agent fixes the script, checks it again and sends you the new plan in full before asking to
  run again. After three failed runs on the same problem it stops and offers you options.
- When you reject an edit or a result, give a reason: the agent treats it as outranking its plan.
- To use a file of your own, put it in the input folder that `kit.py status` shows and tell the agent its name.
- **A large extract** (e.g. 50,000 rows for Excel): say so. The agent adds a "Large extract" line to the script, and
  the plan page shows it for your approval.
- **Japanese (or other non-English) Windows** works unchanged: every file is UTF-8, names are matched after Unicode
  normalisation (half-width ｶﾅ = カナ), and a partial Japanese name is offered for you to confirm. In PowerShell the
  agent puts words containing `$` in single quotes.

## 6. Results and re-running

Each analysis folder `runs/<date>-<title>/` keeps `analysis.py` (the script: the audit trail), `history/` (every
version run), `plan.html` and `answer.html`, `answer.xlsx`, `record.json` (the last run's queries and values) and
`results/` (the query results, hidden from the agent).

To re-run an analysis yourself, or to give it to someone who has no kit, use `analysis_standalone.py` beside the
script: `python analysis_standalone.py`. It needs only Python, pandas and, for an ODBC source, pyodbc and the
driver. It asks for your user ID and password itself (the password hidden) and saves nothing.

## 7. Keep it up to date

| After... | Do this, from the kit's folder with the environment active |
|---|---|
| A kit update (new version, skills or datasets) | Restart the broker if it is running (Ctrl+C, then the same command), and run `python -B -m kit init --host cline <workspace>` for **each** workspace: it rewrites the card, rules and `kit.py`, removes files it no longer uses, and keeps `runs/`, `glossary.md` and rule files of your own |
| Moving or renaming the kit's folder | `kit init` for each workspace, and `kit install --host cline` again if you use the global rule |
| Rebuilding or moving the Python environment | The same as moving the kit: `kit init` for each workspace, and `kit install` again |
| A new workspace | Nothing with the global rule: ask your first question there. Otherwise `kit init` |

Check what changed for you in [CHANGELOG.md](CHANGELOG.md): each entry says what to re-run.

## 8. Troubleshooting

| What you see | What to do |
|---|---|
| `python: command not found`, or `python` opens the Microsoft Store | Run `kit init` again: it writes `python3 kit.py` or `py kit.py` into the rules, whichever works on the computer |
| `No module named 'pydantic'` (or pandas), or the interpreter is not found | The environment was moved or deleted: recreate it (step 1), then `kit init` again (and `kit install` for the global rule) |
| In a new folder the agent reads or lists files instead of setting the folder up | The global rule is not loaded: check Cline's rules popover (step 2, option B), or run `kit init` on the folder |
| "ask the analyst to start the broker", or a source shows NEEDS THE ANALYST | Start the broker in your own terminal (step 4) |
| `Broker ready for` names another folder | You ran another workspace's `kit.py`: stop it and use the full path that `kit.py status` prints |
| A source shows NEEDS THE KIT'S ADMINISTRATOR | The status line says what is missing (a connector, the pyodbc package, local data): for the kit's administrator |
| The agent queries data in the terminal (`python -c`, `sqlite3`, running `analysis.py` directly) | Reject it with the reason "only through kit.py", and run `kit init` on the workspace if its rules are old |
| "has not passed `kit.py check`" or "needs `--plan <code>`" | Normal: the agent checks again and sends you the plan; reply `run <code>` once you have read it |
| No run code anywhere | Without a login: it is on the `To approve` line in the chat and at the end of `plan.html`. With a login: only in your broker window, under `APPROVE A RUN?`. If that window shows none, press Ctrl+C in it, start the broker again (step 4) and tell the agent "signed in" |
| `CHECK WAITS`, or "not a code the broker is waiting for" | The broker is not running, or the code was used, replaced or is over 30 minutes old: start the broker if needed (step 4), let the agent check again and use the new code |

More cases, and the Claude Code setup, are in [docs/deploy_kit.md](docs/deploy_kit.md).

## Documentation

| I want to... | Read |
|---|---|
| Set up and use the kit (full reference, Claude Code, before production) | [docs/deploy_kit.md](docs/deploy_kit.md) |
| Understand the design and the build stages | [docs/agent_kit.md](docs/agent_kit.md) |
| Add a connector, dataset or skill | [docs/extensions.md](docs/extensions.md) |
| Write a dataset file | [docs/dataset_entry.md](docs/dataset_entry.md) |
| Work on the code as a coding agent | [AGENTS.md](AGENTS.md) |

All documentation is listed in [docs/README.md](docs/README.md).

## Project layout

```
kit/             the kit: script helpers (script.py), runner and isolated child (runner.py, _child.py), answer
                 templates (answer.py), login broker (broker.py), host adapters (hosts.py), one function per verb
                 (api.py) and the command line (cli.py, `python -m kit`)
content/rules/   the working rules, written into each workspace by `kit init`
agent/           the data access the kit builds on: connectors (sqlite, mock, odbc), the read-only SQL guard
                 (datalake.py), sign-in in memory (credentials.py), the code check (pysandbox.py), skills, settings
extensions/      added per environment (contract: docs/extensions.md):
  connectors/    one folder per data source: connector.py + datasets/<dataset>.md (one file per table)
  skills/        Markdown recipes that may use datasets of several connectors
scripts/         setup_local.py (synthetic data), mock_lake_server.py (a lake server for local tests)
tests/           unit tests (no model, no network) · tests/golden/ tasks for grading
docs/            all documentation (index: docs/README.md)
sandbox/, runs/  runtime only, not in git
```

The earlier model-driven agent (LangGraph, Streamlit chat, prompts, model backends, evals) is on the
`langgraph-prototype` branch, and the first version (custom step machine) is on `main`.
