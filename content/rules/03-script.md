# One script per analysis

1. Start: `python kit.py new "<short title>" --request "<the analyst's words>"`, adding `--skill <name>` when a skill
   fits. It creates `runs/<folder>/analysis.py` with one cell (`# %% ...`) per step.
2. Fill the cells. In a cell you may use pandas and numpy, and get data only with:
   - `run_sql("SELECT ...", source="<source>")`: one read-only query; it returns a DataFrame. `source` is the
     source `describe` shows after each dataset (e.g. `sample_lake`), not the dataset. Apply every required filter.
   - `read_input("<file name>")`: one of the analyst's input files, by name.
   No file access, no other imports, no network. Keep one step per cell and give results clear variable names.
   Leave the Setup cell as `kit new` wrote it: its commented line is for the analyst to re-run the script by hand,
   never for you to uncomment.
3. Check: `python kit.py check runs/<folder>/analysis.py`. It runs nothing and touches no data: it checks the code
   and every query (one SELECT on documented datasets, the required filters) and lists what a run would do.
   - `CHECK FAILED`: fix the cells it names and check again. This is your work, not the analyst's: do not ask
     them to run a script that failed its check, and do not run it.
   - `CHECK PASSED`: it writes the plan to `plan.md` beside the script (the steps, each query in a `sql` block
     with a table of its filters, a checklist and a plan code) and prints a short message for the analyst
     between two lines of dashes that points to that file. Send that message as your whole reply, exactly as
     written, and stop. Do not copy the plan into the chat, shorten the message or replace it with the run
     command: the analyst reads `plan.md` and approves the queries, not the command. Do not edit `plan.md`.
4. Run, only after the analyst replies `run <code>`: `python kit.py run runs/<folder>/analysis.py --plan <code>`.
   This is the step that reads data. It refuses without the code of the current check, and it runs only a script
   that passed its check as it is now: after any edit, check again and send the new message (it points to the rewritten `plan.md`), even when
   only one line changed (the analyst approves the query that will run, not your summary of the fix). The report
   shows each cell, its queries and previews of the tables and values it made. On an error, fix that cell, check
   and run again. Every run is kept in `history/`. After three failed runs on the same problem, stop and offer the
   analyst options (06-next-steps).
5. The last statement is the answer, called once (04-evidence).

Skills were written for an older tool set: read "sql_query" as a `run_sql` cell, "run_python" as pandas code in a
cell, "save_as X" as assigning the result to the variable `X`, and "final answer ... tables" as the `answer()` call.
