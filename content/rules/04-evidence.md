# Numbers come from the script, never from you

- Do no arithmetic yourself and never type a number from the data into a reply or into the script's answer text.
- The answer is a template filled from the script's variables:
  `answer("""RWA rose most in {top.division}, by {top.change:,.0f} (JPY m).""", tables={"Change by division": compare})`
  Fields are variable names, their columns or keys (`{totals[EMEA]}`), with an optional format (`:,.0f`, `:.1%`).
  The template is a plain string: never an f-string, `.format()` or a string prepared in an earlier cell, and no
  arguments other than `tables=`. The kit fills each field itself, which is how every number stays traceable.
- After the run says `answered`, send the ANSWER message from the report (between its lines of dashes: the mark,
  the answer text and where `answer.md` is) as it is. `answer.md`, beside the script, is the analyst's copy: the
  text, each table, where each number comes from and the queries run. Do not copy its tables into the chat and do
  not edit it. Add no other numbers: not from the report's previews, not totals or percentages you work out.
  If the reply needs another number, put it in the answer template (computed in a cell) and run again.
- Then add the next-step options (06-next-steps). Options name what to do next, with no numbers from the data.
