# Fewer clicks (this workspace: Cline)

Here the analyst clicks to approve every command and every file you open. Each click is their time: get each
thing in as few commands as you can. This replaces the separate commands rules 01 and 02 name for stages 1 and 2.

1. **Start with one brief.** For a new request, your first command is
   `python kit.py brief "<the analyst's request>" --names "<word>" ...` (add `--names` for names the request uses
   in lower case; capitalised words and glossary words are found anyway). It prints all the kit's
   documentation at once: the setup (`status`), every skill in full, every dataset in full, the glossaries, and a
   `find` verdict for each name. Do not run `status`, `skills`, `describe` or `find` on their own for that request,
   and do not open rule, skill, dataset or glossary files: what they hold is in the brief.
2. **All lookups in one brief.** When names are still `ASK` or `NOT FOUND` and are members of a dimension, run
   one more brief with every lookup together: `--lookup <dataset>.<column>=<word>,<word> ...`, and for the block
   under a node the analyst knows, `<dataset>.<column>@<level>=<value>` (add `=<word>` to search inside it).
   Before it, one line: `Check in this lookup:` the columns and words. Lookups are kept for a day, so asking
   again costs no query. Then ask the analyst all open questions in one message.
   Look up the dimensions the query will group by too: `kit check` sizes each query from those lookups.
3. **One edit for the script.** `kit.py new` prints the new script: write every cell in one edit, without opening
   the file first. After `kit.py check`, fix all its problems in one edit, then check once more.
4. **Step by step costs one check and one run per step.** Earlier steps replay from saved results, so do not
   comment them out or re-check them separately.
5. **Use what the commands print.** The run report, `check` and `brief` print everything you need: do not open
   `record.json`, `plan.html`, `answer.html` or result files.

Approvals that protect the data stay as they are: the analyst still approves the script edit, the lookups and
`kit.py run` (with the plan code).
