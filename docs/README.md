# Documentation

Every document for the analysis kit, by who needs it. Start with the first row that matches what you are doing.

## For people setting up or using the kit

| Document | What it covers |
|---|---|
| [deploy_kit.md](deploy_kit.md) | Setting up the kit for Cline (or Claude Code): packages, the lake connector, `kit init`, Cline settings and approvals, the login broker, running an analysis, troubleshooting |

## For people extending it

| Document | What it covers |
|---|---|
| [extensions.md](extensions.md) | The contract for connectors, datasets and skills: format, safety rules, tests |
| [dataset_entry.md](dataset_entry.md) | The exact format of a dataset file (one per table or view), and its rules |

## For understanding the design

| Document | What it covers |
|---|---|
| [agent_kit.md](agent_kit.md) | The design: the coding agent as the loop, one traceable script per analysis, layers and host adapters, guards, build stages |

## For coding agents

[`AGENTS.md`](../AGENTS.md) at the project root: the rules any coding agent must follow when working on the kit,
recipes for common changes, and the current status. `CLAUDE.md` only points Claude Code to it.

## Where else documentation lives

- [`README.md`](../README.md): what the kit is, a quick start, and the project layout.
- [`CHANGELOG.md`](../CHANGELOG.md): what changed, why, and what it means for the next agent or administrator;
  newest first, every change logged under Unreleased in the same commit.
- [`extensions/README.md`](../extensions/README.md): a short note on the extension folders and their templates.
- `extensions/connectors/<name>/datasets/*.md`: the dataset files themselves (shown by `kit describe`).
- `content/rules/*.md`: the working rules `kit init` writes into each workspace.
