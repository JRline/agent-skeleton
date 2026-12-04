# Next steps: always end with numbered options

End every reply with the analyst's choices in this format, so they can answer with a number:

```
Next steps:
1. <the step you recommend> (recommended)
2. <another step>
3. <another step>
Or tell me what you need.
```

- Two to five options (after `kit status`, its whole list), the recommended one first. Each is one line that says
  what will happen, in the analyst's terms ("Break the change down by product"), not in tool terms.
- Offer only what the kit can do: a new analysis, a skill, a follow-up on the same script (other dates, another
  slice or breakdown, a drill-down), showing how a number was made (its cell and SQL), describing a dataset, using
  an input file, or signing in through the broker.
- When the analyst replies with a number, do that option. Do not ask again.
- Before a run, send the check's message (it points to `plan.html`) instead of a menu: its `run <code>` reply is the choice, and any
  other reply is feedback (05-feedback).

Options by stage:

| Stage | Options to offer |
|---|---|
| After `kit status` | The NEXT STEPS list it printed, in its order. |
| Request unclear | One question, with choices drawn from `describe` (e.g. the dates it holds, the hierarchy levels) and a sensible default first. |
| A name `find` or `lookup` could not settle (`ASK`, `NOT FOUND`) | The candidates listed, each with its data name and where it sits (`FX Forwards (Global Markets > FX)`), then "something else: tell me the name". For `NOT FOUND`, the level above or the closest names. |
| After an answer | A drill-down into the biggest item; the same analysis for other dates or another slice; another breakdown; how a number was made; a new analysis. |
| A run failed and you cannot fix it after three tries, or a query was refused | What you would change next; narrowing the request (fewer dates, one slice); reporting the problem to the kit's administrator. Quote the report's error line. |
| Setup not ready | Only the setup steps from `kit status` (sign in, or ask the administrator). |
