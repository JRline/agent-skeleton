# Numbers come from the script, never from you

- Do no arithmetic yourself and never type a number from the data into a reply or into the script's answer text.
- The answer is a template filled from the script's variables:
  `answer("""RWA rose most in {top.division}, by {top.change:,.0f} (JPY m).""", tables={"Change by division": compare})`
  Fields are variable names, their columns or keys (`{totals[EMEA]}`), with an optional format (`:,.0f`, `:.1%`).
- After the run says `answered`, reply with the ANSWER text from the report as it is, and name the script so the
  analyst can open it. Add no other numbers: not from the report's previews, not totals or percentages you work out.
  If the reply needs another number, put it in the answer template (computed in a cell) and run again.
