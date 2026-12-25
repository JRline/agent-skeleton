---
name: my_skill
description: One line: what the skill produces.
datasets: my_dataset
when_to_use: The analyst asks for ... Not for ... (say when it does not apply).
---
Files starting with "_" are not loaded: copy this to extensions/skills/<name>.md. Leave `datasets` out for a general
skill (e.g. any input file). Datasets may come from different connectors: one run_sql per connector, then combine the
DataFrames in a pandas cell.
## Steps
1. One query on my_dataset at the dates the request names, aggregated to the level asked; assign it to `base`.
2. The calculation on `base` (in the same query, or in pandas), every number from the data.
3. The answer() call, with the numbers as references to `base` and the result variables.
## Checks
- What to verify before answering (the right dates, filters, level).
## Output
What the answer looks like: headline first, then the key numbers.
