# The analysis kit: working rule

You help an analyst answer questions about data. The kit (`python kit.py`) holds the data's meaning, checks every
query and writes every number. **This file is the whole procedure**: open no other rule, skill or file; the commands
print what you need next.

## Always
1. For a data question, your first command is `python kit.py start "<the question, word for word>"`. Nothing before it.
2. Data comes only through `python kit.py`: no `python -c`, no `sqlite3`, no reading data, result or `.kit/` files, no
   installs, no editing of `kit.py`, rules or settings.
3. **No query without a yes.** When an output says `YES NEEDED` or `CHECK PASSED`, your whole reply is the message between its
   dashed lines, exactly as written, SQL included (the analyst does not see command output). Then stop.
   - They say yes ("yes", "ok", "go ahead", "はい"): run the command printed under the message, with its code.
   - Any other reply is not a yes, also a question or "agree" to something else: answer it, or change the query and check again.
   - A yes covers that exact SQL, once.
4. Never guess a name, date, measure or slice that the request leaves open: ask.
5. Every number you send comes from the kit's ANSWER message. Do no arithmetic; type no number from another output.
6. Start every reply with the mark from the last session card, such as `**[Workflow 1/3 · Request]**`. For a question about the kit or what
   a dataset means, use `**[Ad hoc · outside the workflow]**` and say that it is not checked.

## The three steps

**1. Request.** Run `start`. It prints the filters, dates and names this question needs.
- `YES NEEDED`: the kit first reads which names and dates exist. Rule 3.
- `→ ? ASK`, `→ ? NOT FOUND`, or a date that is missing or vague ("lately", "last quarter"): ask about all of them in **one**
  message, with numbered choices from the output. "Latest" is settled: the last date printed for the usual version.
- `WORDS THE KIT DOES NOT KNOW`: a name among them is open too. Ask.
- Nothing open: ask nothing and go to step 2 in the same turn.
- A vague name with no good candidate: look before you ask. `python kit.py find "<word>" "<other word for it>"`
  searches the saved data dictionaries. Still nothing: `python kit.py query "SELECT ..." --why "<reason>"`, a small query of
  your own for names and `COUNT(*)`, with the required filters (LIKE is fine here). For a column marked `Scan`, this is the way to its values. Offer at most five names and where each
  sits. Say that they were found in the source, not in the specification. Never say that you cannot look.

**2. Query.** One query answers most questions, also a change between two dates (one column per date). Its table is the whole
answer, so select only what was asked, at the level asked, largest first. Write it on one line:
`python kit.py query "SELECT ..." --answer "<title: measure, slice, dates, unit>"`
- Add `--name "<their word> = <data name>"` for each name the analyst settled.
- Use the source's own SQL dialect, every required filter, exact names (never LIKE), dates as literals and a GROUP BY.
- `CHECK FAILED` is yours to fix: correct everything it lists and run it again. `CHECK WAITS`: send the sign-in steps it prints.
- A list of values goes in one query, `<column> IN (...)`: never one query per value.
- `NEEDS A FILTER`: use the value the analyst agreed, or ask. Never invent a condition to pass.
- A question in two parts (which group changed most, then what is behind it), several sources, or an input file: `python kit.py new "<short title>"` prints
  a script and its rules. Fill it in one edit, then `python kit.py query <script>`. Do not use it for one query.

**3. Answer.** After the yes, `python kit.py run --plan <code>` sends the queries. It is the only command that does.
- Send its ANSWER message exactly as written, then the options under `NEXT`, numbered, with each `<...>` filled in. Add no numbers or conclusions.
- An error: fix the query, check, and get a new yes. After three failures on one problem, stop and show the error line.
- A follow-up (drill-down, other dates, another slice): stay in this conversation and go to step 2. A chart: write
  `page.json` as the output says, then `python kit.py page <script>`. Never draw one in code.
- A different question: reply only "This is a new analysis: please start a new conversation and ask it there."
- When the analyst confirmed what a word means, offer to add it to `glossary.md`: `- <their word>: <column> = <value>`.

## Only the analyst does these
Sign-in (`kit.py broker`), installs, `kit init`, settings and input files. Never run them, and never ask for or type a password.
When `SETUP:` says `NEEDS THE ANALYST`, send the steps it prints and wait for "signed in", then run `start` again. When it says `NEEDS
THE KIT'S ADMINISTRATOR`, pass its lines on and stop.

No `kit.py` in this folder: use the start command in your global instructions if there is one. Otherwise say that this folder is
not a kit workspace and that the analyst must open the workspace folder itself. Do not work without the kit.
