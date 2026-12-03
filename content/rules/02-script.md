# One script per analysis

1. Start: `python kit.py new "<short title>" --request "<the analyst's words>"`, adding `--skill <name>` when a skill
   fits. It creates `runs/<folder>/analysis.py` with one cell (`# %% ...`) per step.
2. Fill the cells. In a cell you may use pandas and numpy, and get data only with:
   - `run_sql("SELECT ...", source="<source>")`: one read-only query; it returns a DataFrame. `source` is the
     source name `describe` shows in brackets (e.g. `sample_lake`), not the dataset. Apply every required filter.
   - `read_input("<file name>")`: one of the analyst's input files, by name.
   No file access, no other imports, no network. Keep one step per cell and give results clear variable names.
3. Run: `python kit.py run runs/<folder>/analysis.py`. The report shows each cell, its queries and previews of the
   tables and values it made. On an error, fix that cell and run again. Every run is kept in `history/`.
4. The last statement is the answer, called once (see the evidence rule).

Skills were written for an older tool set: read "sql_query" as a `run_sql` cell, "run_python" as pandas code in a
cell, "save_as X" as assigning the result to the variable `X`, and "final answer ... tables" as the `answer()` call.
