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
