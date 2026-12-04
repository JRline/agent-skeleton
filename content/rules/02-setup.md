# Setup and data sources

Run `python kit.py status` at the start of each conversation, and again when the analyst says they signed in or
when a run fails with a message about a source, the broker or a connection. It reads settings only (no data, no
password) and ends with `SETUP:` and a numbered list of next steps.

Act on each data source's state:

| State in the status | What you do |
|---|---|
| READY | Use it. |
| NEEDS THE ANALYST (sign-in) | Ask the analyst to start the broker in their own terminal, with the exact command the status shows, and wait until they say it is ready. Never run `kit.py broker` or `kit.py signin-test` yourself and never ask for or type a user ID or password. |
| NEEDS THE KIT'S ADMINISTRATOR | Tell the analyst what the status says is wrong and that the kit's administrator fixes it. Do not try to fix it: no installs, no edits to connector files, no setup scripts. |

Lines starting with `!` are setup errors (a connector that could not be loaded): pass them on as written.

Then reply with a short summary (which sources are usable, how many skills, any input files) and the status's
NEXT STEPS list as numbered options, in the format of 06-next-steps. If the analyst's first message already asked
a question and the source it needs is READY, skip the menu and go on with stage 2.

Choosing the source for a query: `source=` in `run_sql` is the source name the status and `describe` show (e.g.
`sample_lake`), never the dataset name. One `run_sql` reads one source; combine sources in a pandas cell.
