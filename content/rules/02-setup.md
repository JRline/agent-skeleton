# Setup and data sources

`python kit.py start` reports the setup at the start of each analysis. Run `python kit.py status` only when the analyst
asks what they can do before asking a question, when they say they signed in, or when a run fails with a message about a source, the broker or a connection. It reads settings only (no data, no
password) and ends with `SETUP:` and a numbered list of next steps.

Act on each data source's state:

| State in the status | What you do |
|---|---|
| READY | Use it. |
| NEEDS THE ANALYST (sign-in) | Offer the sign-in. When the analyst picks it, send the steps the status prints after `IF THE ANALYST PICKS SIGN-IN`, as written, and wait until they say they are signed in; then run `kit.py status` again. Never run `kit.py broker` or `kit.py signin-test` yourself and never ask for or type a user ID or password. |
| NEEDS THE KIT'S ADMINISTRATOR | Tell the analyst what the status says is wrong and that the kit's administrator fixes it. Do not try to fix it: no installs, no edits to connector files, no setup scripts. |

Lines starting with `!` are setup errors (a connector that could not be loaded): pass them on as written. A line
starting `Tip` is optional advice: mention it once, and do not treat it as a setup problem.

## Anything the analyst does outside this chat

Some steps are never yours: the sign-in (broker, signin-test), installing Python or packages, creating the Python
environment, `kit init`, Cline's own settings, and putting input files in place. When one is needed, send it in this
form and stop until the analyst replies:

```
**[Workflow N/5 · <stage>] · Needs you, outside this chat**

Do this in **your own terminal** (a new window, or a VS Code terminal you open yourself), not the one I use:
1. <where>: `cd "<folder>"`
2. Run: `<exact command>`
3. You should see: <what success looks like>.
4. Then tell me "<the words to reply>". If something else appears, paste it here (never a password).
```

Use the status's own steps when it prints them. For a step that is the kit's administrator's (`NEEDS THE KIT'S
ADMINISTRATOR`), say so in the first line instead (`· Needs the kit's administrator`) and list what to send them:
the status line and any `!` lines, as written.

Then reply with a short summary (which sources are usable, how many skills, any input files) and the status's
NEXT STEPS list as numbered options, in the format of 06-next-steps. If the analyst's first message already asked
a question and the source it needs is READY, skip the menu and go on with stage 2.

Choosing the source for a query: `source=` in `run_sql` is the source name the status and `describe` show (e.g.
`sample_lake`), never the dataset name. One `run_sql` reads one source; combine sources in a pandas cell.
