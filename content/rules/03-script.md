# One script per analysis

1. Start: `python kit.py new "<short title>" --request "<the analyst's words>"`, adding `--skill <name>` when a skill
   fits. It creates `runs/<folder>/analysis.py` with one cell (`# %% ...`) per step.
2. Fill the cells. In a cell you may use pandas and numpy, and get data only with:
   - `run_sql("SELECT ...", source="<source>")`: one read-only query; it returns a DataFrame. `source` is the
     source `describe` shows after each dataset (e.g. `sample_lake`), not the dataset. Apply every required filter.
     Filter on the exact names settled in stage 2 (`division = 'Global Markets'`, `product IN (...)`); a query that
     matches names (LIKE, ILIKE, regular expressions, LOWER(...) = ...) is refused: settle the name with
     `kit.py find` / `kit.py lookup` and the analyst instead.
     Query at the level the question needs, never the whole table at full granularity: aggregate (`GROUP BY` the
     level asked about) and filter the block and dates it is about. `kit check` estimates each query's rows from
     the data dictionary (the lookups) and refuses one over 50,000 rows, `SELECT *`, or one grouped by a fine
     level nobody has looked up (look it up first: the lookup shows how many there are).
   - `read_input("<file name>")`: one of the analyst's input files, by name.
   No file access, no other imports, no network. Give results clear variable names.
   **Keep the layout `kit new` wrote; `kit check` refuses any other.** Edit the cells in place, never rewrite the
   file from scratch:
   - the docstring at the top (title, `Request:`, `Skill:`), unchanged;
   - `# %% Setup`, unchanged: only its comments and the `from kit.script import ...` line;
   - one `# %% Step N: <short title>` cell per step, numbered from 1 in order, each with its code (with a skill:
     exactly one cell per skill step, in the skill's order);
   - `# %% Answer` last, holding only the `answer(...)` call (compute its values in the Step cells).
   A `layout:` problem from the check names the cell to fix.
3. Check: `python kit.py check runs/<folder>/analysis.py`. It runs nothing and touches no data: it checks the code
   and every query (one SELECT on documented datasets, the required filters) and lists what a run would do.
   - `CHECK FAILED`: fix the cells it names and check again. This is your work, not the analyst's: do not ask
     them to run a script that failed its check, and do not run it.
   - `CHECK WAITS`: the script is fine, but its source needs a sign-in and the broker is not running. Send the
     analyst the sign-in steps (`kit.py status` prints them), wait for "signed in", then check again.
   - `CHECK PASSED`: it writes the plan to `plan.html` beside the script, a page for the analyst's
     browser (each step with what it reads; each query's SQL and filters folded under its step; a checklist and a
     plan code) and prints a short message for the analyst
     between two lines of dashes that points to that file. Send that message as your whole reply, exactly as
     written, and stop. Do not copy the plan into the chat, shorten the message or replace it with the run
     command: the analyst reads `plan.html` and approves the queries, not the command. Do not edit `plan.html`.
4. Run, only after the analyst replies `run <code>`: `python kit.py run runs/<folder>/analysis.py --plan <code>`.
   For a source that needs a sign-in, only the analyst's broker window shows the code: use the one they type, never
   guess one or look for it. It works once, within 30 minutes, so every run needs a new check. Such a query must be
   written directly in the call, `run_sql("""...""")` or `run_sql(f"""... {value} ...""")`, never passed as a
   variable; each `{value}` is a number, a date or a name, never a column or a condition.
   This is the step that reads data. It refuses without the code of the current check, and it runs only a script
   that passed its check as it is now: after any edit, check again and send the new message (it points to the rewritten `plan.html`), even when
   only one line changed (the analyst approves the query that will run, not your summary of the fix). The report
   shows each cell, its queries and previews of the tables and values it made. On an error, fix that cell, check
   and run again. Every run is kept in `history/`. After three failed runs on the same problem, stop and offer the
   analyst options (06-next-steps).
5. **Step by step** when a step's result decides the next (which block to drill into, which dates look odd):
   write only Step 1 and leave the later cells as comments; check and run it (the analyst approves it as
   usual). Read the report, decide, then write the next cell below and check and run again. Leave the earlier
   cells as they are, never comment them out: a query identical to one already run within a day is not sent
   again (the check and the report say "reused") and its saved result is read instead, so the script stays one
   whole analysis that the final answer and the standalone copy rebuild. Write `answer(...)` only in the last
   run. Add `--fresh` to `kit.py run` only when the analyst wants the data read again.
6. The last statement is the answer, called once (04-evidence).

Skills were written for an older tool set: read "sql_query" as a `run_sql` cell, "run_python" as pandas code in a
cell, "save_as X" as assigning the result to the variable `X`, and "final answer ... tables" as the `answer()` call.
