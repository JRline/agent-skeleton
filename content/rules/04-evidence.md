# Numbers come from the script, never from you

- Do no arithmetic yourself and never type a number from the data into a reply or into the script's answer text.
- The answer is a template filled from the script's variables:
  `answer("""RWA rose most in {top.division}, by {top.change:,.0f} (JPY m).""", tables={"Change by division": compare})`
  Fields are variable names, their columns or keys (`{totals[EMEA]}`), with an optional format (`:,.0f`, `:.1%`).
  The template is a plain string: never an f-string, `.format()` or a string prepared in an earlier cell, and no
  arguments other than `tables=`. The kit fills each field itself, which is how every number stays traceable.
- Charts are not part of the script: the script computes, the page presents. A chart helps when the answer compares
  several values (by division, over dates). Write `page.json` beside the script, one entry per chart, each drawing
  one of the answer's `tables=` by its title:
  `{"charts": [{"table": "Change by division", "kind": "barh", "y": "change", "title": "RWA change by division"}]}`
  `kind` is `bar` (a few categories), `barh` (long names or a ranking), `line` (dates or ordered steps) or `pie`
  (shares of one positive total, at most 8 slices; one y column); `"stacked": true` stacks bar or barh series
  (parts of a whole). `x` is
  the category column (default: the first); `y` is one number column or a list (several give grouped bars or several
  lines; default: every number column). At most 60 bars or 1,000 points: answer with a shorter table for the chart.
  `kit.py run` draws them; after changing only `page.json`, `python kit.py page <script>` redraws `answer.html` from
  the last run without running anything. A chart that cannot be drawn is left out and the report says how to fix it.
- After the run says `answered`, send the ANSWER message from the report (between its lines of dashes: the mark,
  the answer text and how to open `answer.html`) as it is. `answer.html`, beside the script, is the analyst's page: the
  text, each table, where each number comes from and the queries run. Do not copy its tables into the chat and do
  not edit it. Add no other numbers: not from the report's previews, not totals or percentages you work out.
  If the reply needs another number, put it in the answer template (computed in a cell) and run again.
- Then add the next-step options (06-next-steps). Options name what to do next, with no numbers from the data.
