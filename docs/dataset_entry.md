# How to write a dataset file

A dataset is one table or view on a data source. The agent learns it only from its file,
`extensions/connectors/<connector>/datasets/<dataset>.md` (one file per dataset). `kit describe` lists its front
matter, `kit describe <dataset>` returns the whole file, and `kit run` uses `required_filters` to refuse a query with
a missing filter before it reaches the lake. A wrong or
missing line here becomes a wrong number in an answer, so every file follows the same format. Only described
datasets can be queried: the files are the allowlist.

Each environment keeps its own connectors and datasets; the repository only has a synthetic example
(`sample_lake/datasets/usage_limits.md`; `credit_detail.md` is a detail view linked to it). When a coding agent drafts one, check every line marked **TO CONFIRM**
with the data owner.

## The format

**Small views keep the lake's load low.** On a large dataset, learning its shape from the dataset itself
(`COUNT(DISTINCT ...)`, `MIN`/`MAX` of the date, `SELECT DISTINCT` of names) scans a whole partition. Name the
server's small views instead: `dictionary` (one row per hierarchy path in use: `kit lookup` and `kit profile`
read names and level counts there; one of up to 20,000 rows is cached whole by the profile, so every later name
is checked against it with no query) and `dates` (one row per split and date loaded: `kit profile` reads the first
and latest dates there, and `kit check` then refuses MIN/MAX of the date column in scripts). Without them, the
profile reads nothing unless the analyst allows `kit profile <dataset> --scan`: one aggregate pass within the
required filters, kept a day. Judge it per dataset: a scan once a day beats a script sending MAX(date) on every
run, but a view beats both.

Keep the front matter keys and the headings in this order. `description` is what `kit describe` lists: one line.
Copy `extensions/connectors/_template/datasets/_template.md`.

```markdown
---
name: <dataset name, exactly as the server has it>
description: <One sentence: what one row holds, for which entity, in which unit.>
partition_column: <partition column, if the dataset is partitioned>
required_filters: `<column>`, `<column>` or `<column>`, `<column>` (or GROUP BY), ...
default_filters: <column> = '<value>' AND <column> = '<value>' ...
dimensions: <top level> > <level> > <leaf name> > <leaf key>; <other hierarchy> > ...; <single dimension>
date_column: <the as-of date column>
dictionary: <a small dimension view holding the same columns, if the server has one>
dates: <a small view of the dates loaded> by <column>, <column>   # e.g. by resource, version
---
### Grain and keys
- Partitioned by <what> in `<partition column>`. Always filter on it.
- One row per `<key>` x `<key>` x ... (name the leaf of each hierarchy).
- Value column(s), unit, and whether rows exist for zero amounts. Say whether the dataset holds leaf rows only.
### Filters needed for correct numbers (each one double counts if left out)
- `<column>`: its values and meaning. Why leaving it out double counts. Which value is the default.
### Time and the latest date
- The date column, its calendar (business days?), and where the latest date comes from (`kit profile` reads it
  from the `dates` view; never MIN/MAX over the dataset itself).
- Month and quarter ends: which day is used.
- Whether amounts are balances (never add across dates) or flows.
### Hierarchies (first level = top)
- <Hierarchy>: `<level 1>` > `<level 2>` > ... ; `<leaf key>` is the leaf key. List the values of small levels.
### Measures and notes
- Units, and the grain at which limits or targets are set (compare at that grain).
- Anything not in the dataset (and where it is instead).
### Columns
- `<column>` (<type>): <what it holds>. Fixed: `<value>` (<meaning>), `<value>`
- `<column>` (<type>): <what it holds>. Scan
- `<column>` (<type>): <what it holds>. Scan, also filter on `<other column>`
- `<column>` (<type>): <what it holds>
```

## The column list

The `### Columns` section comes last and names every column, one line each. The end of the line says where its values come from:

| End of the line | Use it for | What the kit does |
|---|---|---|
| ``Fixed: `A` (meaning), `B` `` | a column with few values that rarely change | Checks a name against this list with no query, and refuses any other value. List **every** value, spelled exactly as in the data |
| `Scan` | a column with many values, or values that change (names, keys, dates) | Knows that the values must be read from the data. The agent writes that query itself, in the source's SQL. The check refuses it unless every `required_filters` column has a value, and it is sent after the analyst's yes |
| ``Scan, also filter on `x` `` | a Scan column that is still too large within the required filters | The same, and the query must filter on `x` too |
| nothing | amounts, technical keys | Never lists its values. They can still be summed, counted or shown in an answer |

- **A column that is not in the list is not refused.** The list says which columns to use first. When a query uses another one, the message
  the analyst approves says so, names the closest listed column, and says that the kit has not checked its values. The
  required filters and the yes still hold.
- A name found by a scan counts only for the filter values it was read under. Read for one year, it is refused in a query on
  another year until it is listed again there. Dates are the exception: a name read on one date holds for another.
- `(or GROUP BY)` on a required filter does not hold for a scan: it needs a value, unless that column is the one being listed.
- A dimension with a `dictionary` view is still read from that small view (`kit profile`, `kit lookup`), also when it is marked `Scan`.
- When a new value appears in the data, add it to the `Fixed` list. Until then the kit refuses it and says so.
- The type is free text (`text`, `number`, `date`). A date stored in another form than YYYY-MM-DD names it: `(date YYYYMMDD)`,
  `(date DD/MM/YYYY)`.
- A line may wrap. `kit status` lists every mistake with its line number: a `Fixed` with no value in backticks, a list that ends in
  "...", a column listed twice, a filter column or dimension that is missing, a default filter that is not a Fixed value. The
  rest of the file still works.
- With a column list, names come only from the list, the front matter, the glossaries and the data. A file without one works as
  before: the kit then takes the words in backticks beside a column's name as its values, which is a guess. Add the list.

`dimensions` are the columns whose values analysts name in their own words, each hierarchy top first. `kit.py lookup <dataset> <column> <words>` reads the distinct values of a
column's path (e.g. `division, business_line, product`) with the default filters, so the agent can settle a name
before writing the analysis. On a large dataset set `dictionary` to a dimension view with the same columns (and
its own dataset file): the lookup reads that instead of the fact table. `kit.py find` and the connector's
`glossary.md` cover the names that are documented; `lookup` covers the rest. `kit check` uses the lookups to
size each query (whole-table pulls at full granularity are refused) and accepts a dimension filter only on a value
it has seen, so mark the small levels `Fixed` in the column list.

**Linked detail views.** When a detail dataset (e.g. by counterparty) breaks down a summary one, give it a
`### Linked to <summary>` section: the shared key columns, the summary's filters under which the two sum to the same
figure, and what the detail does not hold. Skills join only on those keys and check the reconciliation.

**Required filters hold everywhere.** A script's query is refused without them, and so is every query the kit writes
itself (`lookup`, `profile --scan`) or the agent writes to look around. There a filter with no value in `default_filters` is asked for (`NEEDS A
FILTER`, answered with `--where "<column>=<value>"`), also when the file allows `(or GROUP BY)`: give each a default
where one value is right for most questions. Only a comparison with a value counts: not a column matched with itself,
not `<>` or NOT, not one branch of an OR. If a `dictionary` or `dates` view must be filtered too (it is partitioned, for
example), give that view's own file `required_filters` and `default_filters`: the kit reads it without `--where`.

**What `kit start` prints.** Only the `###` sections whose heading contains "grain", "filter" or "measure", with the front matter
(filters, defaults, dimensions) and the column list, one short line per column (names only above 40 columns). It names the other sections, and the agent opens them with `kit describe <dataset>` when it
needs them. So put every rule that keeps a number right under one of those headings. A file under 1,500 characters, or one
with none of these headings, is printed whole.

## Rules

1. **Write only what is true for the real dataset.** Mark anything unconfirmed as `TO CONFIRM`; never guess.
2. **Every filter that double counts gets a line**, with the reason. These lines are what `kit run` checks every query against.
3. **Name the default for every filter** (e.g. the recommended version), so a "latest" question needs no
   confirmation.
4. **State the grain** at which comparisons are valid (e.g. limits set per component, location and product). Skills
   compare at that grain; a sum over a coarser level can hide a breach.
5. **Give the exact query for the latest date**, filters included.
6. **Use the column and value names exactly as the dataset has them.** Skills and golden tasks copy them.
7. **No data rows, no credentials, no server names.** The file describes the dataset; it does not contain it.

## After writing or changing a dataset file

1. Put it in the folder of the connector that serves it (a new connector first, if needed: docs/extensions.md).
   Its name must be unique across the enabled connectors.
2. Skills for this dataset list it in `datasets:` and use the names above.
3. Add golden tasks for the dataset (`tests/golden/`), for `kit grade` (docs/agent_kit.md §11).

Notes every dataset of a connector shares (calendar, units) go in `ABOUT` in its `connector.py`, once. Sign-in is
not part of a dataset: a connector that needs each user's own login says `NEEDS_LOGIN = True`; never put a user ID or
password in any file.
