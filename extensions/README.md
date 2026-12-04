# Extensions: everything added per environment

Two types, one folder each. Copy the template (names starting with `_` are never loaded), fill it in, then run
`kit init` again in each workspace.

- `connectors/<name>/` — one connection to a data source: `connector.py` (kind, sign-in, connection string) and
  `datasets/<dataset>.md`, one file per table or view. Template: `connectors/_template/`.
  Optional `glossary.md`: what analysts call things in this source and the name in the data, one line each
  (`- Markets, GM: division = Global Markets`); `kit find` reads it. Example: `connectors/sample_lake/glossary.md`.
- `skills/<name>.md` — Markdown recipes (steps, checks, output) that may use datasets of several connectors.
  Template: `skills/_template.md`.

The contract (formats, tests, and the rule to leave the kit alone) is `docs/extensions.md`.
