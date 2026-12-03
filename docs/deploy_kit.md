# Deploying the analysis kit (Cline or Claude Code)

How to put the kit (docs/agent_kit.md) in front of an analyst. The same steps work on the Mac with the synthetic
lake and in the closed environment with the real one; only step 4 differs.

## 1. Get the framework there

Package only what git tracks, so no runs, logs or sample data travel with it:

    git archive --format=zip -o agent-kit.zip agent-kit
    unzip -l agent-kit.zip        # check the list before transferring it

## 2. Python and packages

Python 3.10 or newer, in its own environment. The kit needs only part of `requirements.txt`: pandas, numpy,
pydantic, pydantic-settings and sqlglot, plus pyodbc and the lake's ODBC driver for a real lake. Streamlit and
LangChain are not needed by the kit. Every package needs approval in the closed environment.

## 3. Check it

    python -m unittest discover -s tests -t .

The tests use the synthetic SQLite lake and need no network.

## 4. The lake connector (closed environment only)

Copy `extensions/connectors/_template/` to a folder named after the source, set `KIND = "odbc"` and its
`CONNECTION_STRING` (never a user or password: the analyst signs in through the broker), and describe its datasets
and their required filters. `python -m kit describe` should then list them.

## 5. Make the analyst's workspace

One folder per analyst (or per piece of work), outside the kit's own folder:

    python -m kit init --host claude ~/analysis        # or --host cline

It writes:

| File | Cline | Claude Code |
|---|---|---|
| `kit.py` | the launcher the agent calls (`python kit.py run ...`) | same |
| Rules | `.clinerules/01-role.md` ... | `CLAUDE.md` |
| Skills | `.clinerules/workflows/<skill>.md` | `.claude/skills/<skill>/SKILL.md` |
| Hidden from the agent | `.clineignore`: `runs/*/results/`, `.kit/` | `.claude/settings.json` deny rules |
| Fewer approvals | none (Cline asks for each) | allow rules for `kit.py run/new/describe/skills` |

Run `kit init` again after updating the kit or its skills: it rewrites these files and keeps `runs/`.

## 6. Sign in (sources that need a login)

The analyst opens their own terminal in the workspace and runs:

    python kit.py broker

It asks for the user ID and password once, keeps them in memory only and serves `kit run`'s queries until
Ctrl+C. Without it, a query on a source that needs a login fails with a message saying to start it. The agent is
not allowed to start the broker.

## 7. Use it

Open the workspace folder in Cline (VS Code) or start `claude` in it. Claude Code applies the workspace's allow
rules only after you accept its trust prompt once; until then it asks before every `kit.py` call. Then ask a question, e.g. "RWA by division,
FY2025Q3 end vs latest". The agent:

1. runs `python kit.py new "<title>" --skill <skill> --request "..."`;
2. fills the cells of `runs/<folder>/analysis.py` (you approve the edit);
3. runs `python kit.py run runs/<folder>/analysis.py` and fixes cells until it answers;
4. replies with the ANSWER from the report.

Each analysis folder keeps the script, every run in `history/`, the query results and `record.json`. The script
is the audit trail: open it to see where each number came from.

## Before production

- Security review of `agent/pysandbox.py` (no OS-level network or memory isolation).
- Read-only lake account with the view allowlist; the ODBC driver's own query timeout set to 15 minutes.
- Workspaces outside shared or synced folders.
- Still to build (docs/agent_kit.md §11): the query cache, the evidence check, `kit grade`.
