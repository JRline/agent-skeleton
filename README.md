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
  the agent never sees it.
- **Synthetic data only** in this repository.

## Quick start (synthetic lake, Cline)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python scripts/setup_local.py                     # builds the synthetic lake and sample inputs (no data is in git)
python -m unittest discover -s tests -t .
python -m kit init --host cline ~/analysis        # or --host claude
```

Then open `~/analysis` in VS Code and ask Cline a question, e.g. "How did RWA by division change between 2025-09-30
and the latest date?". The full setup, approvals, sign-in and troubleshooting are in
[docs/deploy_kit.md](docs/deploy_kit.md).

## Working with the agent

Open the workspace in VS Code and talk to the agent in plain words. It follows a fixed procedure, and the first
line of each reply says where you are: `**[Workflow N/5 · stage]**`, or `**[Ad hoc · outside the workflow]**` for
anything that is not an analysis (nothing in an ad hoc reply is checked or recorded by the kit).

| Step | What you say or do | What the agent does | What you check before you go on |
|---|---|---|---|
| 1 Setup | Start a chat: "Check the setup" (or ask your question straight away) | Runs `kit.py status` and tells you which data sources are ready, then offers numbered next steps | Every source you need says READY. If not, follow the steps it gives (below) |
| 2 Agree the request | Ask in your own words in a **new** chat, e.g. "How has RWA moved since the quarter end?" | Runs `kit.py start`: what your words mean in the data (checked against the cached data dictionaries), the skill that fits, and the dates loaded. Asks you, with numbered choices, about any open name, a relative date ("lately", "last quarter") or a missing measure, period or slice, then sends the whole request back as bullets | Each name and date in the bullets. Reply "agree", or say what to change. It must not guess a period or slice |
| 3 Script | Approve each edit (shown as a diff) | Writes `runs/<folder>/analysis.py`, one cell per step, and runs `kit.py check` until the checks pass. Then writes **the plan** to `runs/<folder>/plan.html` and sends you a short message with a link to it. Open it in your browser: each step shows what it reads; click a query to unfold its SQL and a table of its filters; then a "Before you approve, check" list and the code | The dates or period, the fiscal year, the slice and the business filters in the filter table. Reply `run <code>` to approve, or say what to change |
| 4 Run and answer | Reply `run <code>`; approve the `kit.py run ... --plan <code>` command when your tool asks | Runs the checked script, writes **the answer** to `runs/<folder>/answer.html` and sends you its text with a link to the page. The page has the answer, any charts (ask the agent for one: it writes `page.json` and redraws the page without re-running), the result tables (each with a Copy button that pastes into Excel), each step as it ran with its queries folded under it, and a table of where each number comes from (the script variable). `answer.xlsx` beside it holds the same tables for Excel | The numbers come only from the answer and its tables. `answer.html` shows which script variable each number is |
| 5 Next steps | Reply with a number, or ask a follow-up | Offers 2 to 5 numbered options: a drill-down, other dates, another breakdown, how a number was made, a new analysis | A follow-up goes back to step 2 on the same script |

If a run fails, the agent fixes the script, checks it again and sends you the new plan in full before asking to run
again. After three failed runs on the same problem it stops and offers you options.

**Things you do outside the agent's terminal.** The agent never runs these. When one is needed it says
`· Needs you, outside this chat`, gives you the exact command, the folder to run it in and what you should see,
and waits for your reply.

| When | What you do, in your own terminal |
|---|---|
| Once per computer | Create the Python environment (on your local drive if you can: faster than a shared drive) and install the packages ([docs/deploy_kit.md](docs/deploy_kit.md) step 3) |
| Once per workspace, and after a kit update | `python -B -m kit init --host cline <workspace>`, from the kit's folder (step 5) |
| Each working session, for a source that needs a login | `python kit.py broker` in the workspace; enter your user ID and password there, never in the chat. Leave the window open. Ctrl+C stops it (step 7) |
| If the sign-in keeps failing with the right password | `python kit.py signin-test` in the same window; send its result to the kit's administrator |
| To use a file of your own | Put it in the input folder that `kit.py status` shows and tell the agent its name |
| To re-run an analysis yourself, or share it with someone who has no kit | Use `analysis_standalone.py` beside the script (written by each run that answers): `python analysis_standalone.py`. It needs only Python, pandas and, for an ODBC source, pyodbc and the driver. It asks for the user ID and password itself (the password with getpass) and saves nothing |

## Documentation

| I want to... | Read |
|---|---|
| Set up the kit for Cline or Claude Code, and run an analysis | [docs/deploy_kit.md](docs/deploy_kit.md) |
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
