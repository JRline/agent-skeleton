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
- **Python 3.10 or newer**, in its own virtual environment.
- **The kit's folder**, on the same machine as the workspace. The workspace calls into it.

## 2. Get the kit

From git:

    git clone -b agent-kit <repository URL> agent-kit

Into a closed environment, package only what git tracks, so that no runs, logs or local data travel with it:

    git archive --format=zip -o agent-kit.zip agent-kit
    unzip -l agent-kit.zip        # check the list before transferring it

## 3. Python, packages and a check

    cd agent-kit
    python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
    pip install -r requirements.txt
    python scripts/setup_local.py                         # trial only: builds the synthetic lake and sample inputs
    python -m unittest discover -s tests -t .

The kit itself needs only part of `requirements.txt`: pandas, numpy, pydantic, pydantic-settings and sqlglot. A real
lake also needs pyodbc and the lake's ODBC driver. Streamlit and LangChain are not used by the kit. In the closed
environment, every package needs approval. The tests use the synthetic SQLite lake and need no network.

## 4. The lake connector (closed environment only)

1. Copy `extensions/connectors/_template/` to a folder named after the source.
2. Set `KIND = "odbc"` and its `CONNECTION_STRING`. Never put a user or password in it: the analyst signs in
   through the broker (step 7). Set the driver's own query timeout in the connection string (15 minutes).
3. Describe each dataset and its required filters in `datasets/<dataset>.md` (format: `docs/dataset_entry.md`).
4. Check with `python -m kit describe`: it should list the datasets.

## 5. Create the analyst's workspace

Create one folder per analyst or per piece of work. Put it outside the kit's folder, and not in a shared or synced
folder. Run `kit init` with the virtual environment active. The workspace remembers that interpreter, so the agent
can call plain `python` or `python3`:

    python -m kit init --host cline ~/analysis

For Cline, it writes:

| File | What it is for |
|---|---|
| `kit.py` | The launcher the agent calls (`python kit.py new / run / describe / skills`). It points to the kit's folder and its interpreter: don't edit it, run `kit init` again instead. |
| `.clinerules/01-role.md` … `04-feedback.md` | The working rules: work only through `kit.py`; one script per analysis; no arithmetic by the model, numbers only from the answer; a rejection reason outranks the plan. Cline loads every file in `.clinerules/` as workspace rules. |
| `.clinerules/workflows/<skill>.md` | One workflow per skill (e.g. `usage_comparison.md`). Start one by typing `/usage_comparison.md` in Cline's chat. |
| `.clineignore` | Hides `runs/*/results/` (the query results) and `.kit/` (the broker's address and key) from Cline. The agent sees results only through the kit's report. |
| `runs/` | One folder per analysis. |

The rules name the command that works on this machine: `python3 kit.py` where there is no `python` command.

Input files (spreadsheets, CSVs) that `read_input("<name>")` reads go in the kit's `sandbox/inputs/` folder for now.
The workspace does not have an inputs folder of its own yet.

Run `kit init` again after updating the kit or its skills, or after moving the kit's folder. It rewrites these files
and keeps `runs/`.

## 6. Set up Cline in the workspace

1. **Open the workspace folder itself** in VS Code (File > Open Folder…), not a parent folder. Cline reads
   `.clinerules/` and `.clineignore` from the workspace root.
2. **Check the rules are on.** In Cline's rules popover (under the chat box), the four files in `.clinerules/` should
   be listed and switched on. The workflows are listed there too.
3. **Auto-approve.** Keep "Edit files" and "Execute commands" set to ask. Each script edit is shown to you as a diff,
   and each `kit.py run` asks for your approval: that is the main safeguard in Cline. Auto-approving reads of
   project files is acceptable, because `.clineignore` already hides the results and the broker files.
4. **Terminal.** Cline runs `kit.py` in VS Code's terminal and reads its output. If Cline says it cannot read the
   output ("shell integration unavailable"), update VS Code and set the default terminal profile to bash, zsh or
   PowerShell.
5. **Plan and Act.** Either mode works. Plan mode is useful when you want the agent to agree the steps with you
   before it creates the script.

## 7. Sign in (only for sources that need a login)

The analyst opens their **own** terminal in the workspace (a separate window, or a VS Code terminal that Cline did
not open) and runs:

    python kit.py broker

It asks for the user ID and password once and keeps them in memory only. It then serves `kit run`'s queries until
Ctrl+C, printing one line per query. The broker writes results only into the workspace's `runs/` folder, and only
for checked read-only SELECTs. Without it, a query on a source that needs a login fails with a message saying to
start it. The agent must not start the broker. Refuse if it asks to run it.

The synthetic trial lake needs no login, so skip this step for a trial.

## 8. Run an analysis

Ask in Cline's chat, e.g. "How did RWA by division change between 2025-09-30 and the latest date?". Or start a
skill's workflow: type `/usage_comparison.md` followed by the question. The agent then:

| Step | What the agent does | What you approve |
|---|---|---|
| 1 | `python kit.py skills` and `python kit.py describe <dataset>` to learn the skills and the datasets | the commands |
| 2 | `python kit.py new "<title>" --skill <skill> --request "..."`: creates `runs/<date>-<title>/analysis.py` with one cell per step | the command |
| 3 | Fills the cells: `run_sql(...)` queries, pandas steps, and an `answer()` template whose numbers are script variables | the edit, shown as a diff (read the SQL here) |
| 4 | `python kit.py run runs/<folder>/analysis.py`: checks the script, runs it in an isolated process and prints a report | the command |
| 5 | On an error, fixes the cell named in the report and runs again | each edit and run |
| 6 | Replies with the ANSWER text from the report, unchanged | — |

Count the approvals a task takes: that is the baseline for the next build stage.

**Follow-ups and rejections.** Ask a follow-up in the same chat: the agent adds cells to the same script and runs it
again. When you reject an edit or a result, give a reason. The rules tell the agent that your reason outranks its
plan.

## 9. Where the results are

Each analysis folder `runs/<date>-<title>/` keeps:

- `analysis.py`: the script, which is the audit trail. Anyone can read it to see where each number came from.
- `history/NNN.py` and `NNN.json`: every version that was run, with its outcome.
- `results/`: the query results (hidden from the agent).
- `record.json`: the last run's cells, queries, values and answer.

## 10. Troubleshooting

| What you see | What to do |
|---|---|
| `python: command not found` in Cline | Run `kit init` again: it writes `python3 kit.py` into the rules when there is no `python` command. |
| `No module named 'pydantic'` (or pandas), or the interpreter is not found | `kit.py` stores the path of the virtual environment's Python, and it was moved or deleted. Recreate it (step 3), activate it and run `kit init` again. |
| "ask the analyst to start the broker…" | The source needs a login: start `python kit.py broker` in your own terminal (step 7). |
| "source='X' is wrong…" | The agent used the dataset name as the source. The message names the right one, and the agent normally fixes it on the next run. |
| The agent runs other commands (`cat`, `sqlite3`, `pip`, …) | Reject them, with the reason "only through kit.py". The rules already say so. |
| The answer has numbers that are not in the report's ANSWER | Ask the agent to reply with the ANSWER text only (rule `03-evidence.md`). |
| The kit's folder was moved or renamed | Run `kit init` again from the new location: `kit.py` stores the old path. |

## Claude Code instead of Cline

    python -m kit init --host claude ~/analysis

This writes `CLAUDE.md` (the same rules, joined), `.claude/skills/<skill>/SKILL.md`, and `.claude/settings.json`.
The settings file allows `kit.py run / new / describe / skills` without asking, and denies reading
`runs/*/results/` and `.kit/`, editing `kit.py`, and starting the broker. Start `claude` in the folder and accept its
trust prompt once: until you do, Claude Code ignores the workspace's allow rules and asks before every `kit.py` call.
Skills run as `/usage_comparison`. Everything else (broker, runs, results) is the same.

## Before production

- Security review of `agent/pysandbox.py`, which has no OS-level network or memory isolation.
- A read-only lake account, with the dataset files as the allowlist, and the ODBC driver's own query timeout set to
  15 minutes.
- Pin `pyodbc` (and every package) to production's versions.
- Still to build (`docs/agent_kit.md` §11): the query cache, the evidence check (`kit/evidence.py`), and `kit grade`.
