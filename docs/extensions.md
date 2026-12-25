# Extending the kit: connectors, datasets, skills (for people and coding agents)

Read this before adding anything to `extensions/`. It is the contract between extensions and the kit.

| Type | What it is | Where | Code? | Template |
|---|---|---|---|---|
| Connector | one connection to a data source (server, database, local sample) | `extensions/connectors/<name>/connector.py` | only for a new connection kind | `extensions/connectors/_template/` |
| Dataset | one table or view on a connector: meaning, filters, columns | `extensions/connectors/<connector>/datasets/<name>.md` | no | `…/_template/datasets/_template.md` |
| Skill | a recipe: steps, checks, output; may use datasets of several connectors | `extensions/skills/<name>.md` | no | `extensions/skills/_template.md` |

Files and folders starting with `_` are templates: never loaded. After adding or changing a skill, run `kit init`
again in each workspace so the host (Cline, Claude Code) gets the new version.

## Scope rule (do not skip)
When you are asked to add a connector, dataset or skill, **only add files under `extensions/`** and their tests
(`tests/test_ext_<name>.py`). **Do not change the kit** (`kit/`, `agent/`, `content/`, `scripts/`) **or the docs**
(`README.md`, `AGENTS.md`, `CLAUDE.md`, everything in `docs/`) unless the user specifically agrees. If an extension seems to need
a kit change, stop and ask; describe it.

## Connectors (`extensions/connectors/<name>/connector.py`)
```python
NAME = "lake_odbc"
KIND = "odbc"              # odbc | mock | sqlite | custom (the functions below, defined in this file)
DESCRIPTION = "The production data lake, read-only."
NEEDS_LOGIN = True         # each analyst signs in with their own user ID and password (through the broker)
CONNECTION_STRING = "DRIVER={Lake ODBC Driver};SERVER=lake.example.internal;PORT=9996;DATABASE=analytics"  # no UID/PWD
DIALECT = "trino"
ABOUT = """Notes every dataset of this connector shares (calendar, units, how dates work)."""
```
- Built-in kinds live in `agent/connectors/`: `odbc` (pyodbc; UID and PWD come from the analyst's sign-in),
  `mock` (the local mock lake server, `URL`), `sqlite` (a folder of CSVs, `DATA`). Set `DIALECT` to the server's SQL
  dialect: trino, tsql (SQL Server), oracle, postgres, teradata, snowflake, hive, impala, db2, databricks, bigquery and
  others sqlglot knows. The agent is told to write in it, and every query is read, checked and limited in it, so a wrong one makes
  good queries fail. An unknown name is reported by `kit status`; with none set, queries are read as standard SQL.
  Use `custom` only when none fits: `KIND = "custom"` and `connector.py` itself defines `connect(connector, login)`,
  `list_datasets(connector, login)` and optionally `partitions(connector, dataset, column, login)`,
  `limit_sql(sql, n)`, `source(connector)`. Read-only, always.
- Sign-in: with `NEEDS_LOGIN = True`, `kit run` sends the connector's queries through the login broker, which the
  analyst starts in their own terminal (`python kit.py broker`, docs/deploy_kit.md step 7). The login is held in
  the broker's memory only, never written anywhere, and masked in errors.
- Settings: `CONNECTORS=a,b` picks the enabled connectors (default all). A connection (connection string, URL)
  is set only in its `connector.py`, never in an environment variable: each connector has its own, so the kit
  connects to several sources at once. Never put a user ID, password or token in a file.
- `KIND` is required. An `odbc` connector needs `CONNECTION_STRING` (or `DSN = "<name>"` for a data source defined on
  the machine), upper case. Without one the connector is not loaded: `python -m kit describe` does not list it, and
  `agent.connectors.ERRORS` holds the reason (what the file must set, and any old environment variable such as
  `LAKE_ODBC` or `LAKE_DSN` that is set but no longer read).
- The analyst's sign-in is added to the connection string, the only place it goes: by default as
  `UID=user;PWD=password`, with no braces (many drivers read braces as part of the password and refuse a correct
  one). A password containing `;`, `{` or `}` is refused in that form, since it would break the string. Drivers
  differ: set `LOGIN_KEYWORDS = ("User", "Password")` and/or `LOGIN_QUOTING = "braces"` (`UID={user};PWD={password}`,
  for a driver that supports the ODBC standard's quoting) in `connector.py`. `python kit.py signin-test`, run by the analyst in
  their own terminal, tries the forms one by one with a real connection, asking before each further try (accounts may
  lock), and prints the lines to set.
- An `odbc` connector is opened with `pyodbc.connect(<connection string>)` and nothing else (no readonly,
  autocommit or timeout attributes, which some drivers reject). Reading only is enforced by the SQL guard and the
  read-only account; put driver options, such as a query timeout, in `CONNECTION_STRING` in the driver's own keywords.
- "Data source name not found" (ODBC IM002, a missing DSN): the `DRIVER={...}` name in `CONNECTION_STRING` is not
  installed under that exact name. The error lists the installed drivers; copy the name exactly.
- Optional `sample.py` with `write()` builds synthetic data for local runs (`scripts/setup_local.py` calls it), and
  optional `inputs()` returns sample input files that go with it (e.g. a mapping table); data folders are git-ignored.
- Sample connectors, datasets and their data are extensions only: the core (`agent/`, `kit/`, `scripts/`) never
  names one; it finds them through `agent.connectors` (`tests/test_extension_boundary.py` checks this). Nor does it name a sample's columns, values or subject, not in an example or a
  word list either: what counts as a name comes from the dataset files.

## Datasets (`extensions/connectors/<connector>/datasets/<name>.md`)
One file per table or view; **only described datasets can be queried** (the files are the allowlist). Dataset
names are unique across the enabled connectors, so a query's datasets say which connector runs it; one `run_sql`
reads one connector (combine connectors in a pandas cell). The format is in `docs/dataset_entry.md`: front matter
`name`, `description` (one line), `partition_column`, `required_filters`, `default_filters`, then the sections (grain
and keys, filters needed for correct numbers, time, hierarchies, measures) and last the column list, which marks each column
`Fixed` (its values are listed) or `Scan` (they are read from the data, within the required filters). `kit describe <dataset>` shows the agent
the whole file, and `kit run` refuses a query that misses a required filter.

## Skill contract (`extensions/skills/<name>.md`, no code)
```markdown
---
name: rwa_variance
description: One line: what the skill produces.
datasets: usage_limits, fx_rates    # optional: the datasets it is written for (any connectors); omit for a general skill
when_to_use: When the agent should use it (and when not).
---
## Steps
1. Numbered steps of the method: what to query, what to compute, what to show.
## Checks
- What to verify before answering.
## Output
What the answer looks like.
```
A skill is guidance: the agent reads it with `kit describe <name>` when it helps, and its steps never become cells of a script.
Only the outermost numbered lines count as steps; sub-points, wrapped text and code stay with their step. Three to eight steps are
enough. `kit start` names the skill that matches the request, for every host; `kit init` also renders it as a Claude Code skill (`.claude/skills/<name>/SKILL.md`). The bundled skills were written for the older tool names (`sql_query`,
`run_python`, `save_as`); `kit describe` says how to read them until they are converted (docs/agent_kit.md §11).

**General or tied to datasets.** A skill that knows datasets' fields and rules (filters, versions, hierarchies)
lists them in `datasets:` and is only for questions about them; they may come from different connectors. A general
skill (e.g. summarising an input file) has no `datasets:` and must not assume any dataset's fields.

**Make skills general.** A skill describes a kind of analysis, not one question: take the entity, dates, slice and
breakdown from the request (with sensible defaults, and ask the analyst only when they can't be inferred). Prefer
one skill per analysis pattern (e.g. "compare a measure between two dates") over one per report or per number. Every
calculation happens in SQL or pandas; the answer's numbers are references to script variables.

**Dates and names in skills.** Take "latest" and month or quarter ends from the profile's dates (`kit start
--profile`) and write them as literals; never `MAX(as_of_date)` in a step (`kit check` refuses it where a dates view
exists). Names come settled from `kit start`; a step never matches names with LIKE.

**Linked views.** A skill may walk from a summary dataset to a detail one (e.g. `change_source`: when a figure moved
most in the summary's daily series, then by product, then by counterparty in the detail view). List both in
`datasets:`, join only on the keys both dataset files name as shared, and add a check that the detail sums back to
the summary on those keys.

## Tests (required for every extension)
Add `tests/test_ext_<name>.py`. A skill: `get_skill(name)` has steps and checks. A connector or dataset:
`connectors.enabled()` has it and `connectors.ERRORS == []` (`tests/test_skills.py` already checks that every skill's
datasets exist and that the templates parse). Run `python -m unittest discover -s tests -t .`.

## Checklist
- [ ] Only files under `extensions/` and `tests/` changed.
- [ ] No user ID, password or token in any file; connections are read-only.
- [ ] Synthetic data only.
- [ ] Tests pass; `python -m kit describe` and `python -m kit skills` list the new items.
