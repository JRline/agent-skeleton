"""The analysis kit (docs/agent_kit.md): checking, running and recording an analysis script. No model needed."""
from __future__ import annotations

import json
import re
import unittest
from unittest import mock
from pathlib import Path

from agent import config
from kit import api, approval, broker, gate, hosts, query, runner
from kit.answer import AnswerError, fill
from tests.helpers import TempDirs

FILTERS = ("partition_key = 'FY2025' AND entity = 'DemoBank Group' AND rule = 'JFSA B3' AND currency = 'JPY' "
           "AND version = 'CLOSED' AND method = 'BOOKED' AND scenario = 'USED' AND resource = 'RWA'")
TWO_DATES = f'''
SELECT as_of_date, division, SUM(amount) AS rwa FROM usage_limits
WHERE {FILTERS} AND as_of_date IN ('2025-09-30', '2026-03-26')
GROUP BY as_of_date, division
'''
GOOD = f'''"""RWA by division, FY2025Q3 end vs latest (synthetic data)."""
# %% Setup
from kit.script import run_sql, read_input, answer

# %% Step 1: RWA by division on both dates
both = run_sql("""{TWO_DATES}""", source="sample_lake")

# %% Step 2: change by division
compare = both.pivot(index="division", columns="as_of_date", values="rwa")
compare.columns = ["q3_end", "latest"]
compare["change"] = compare["latest"] - compare["q3_end"]
top = compare.sort_values("change", ascending=False).reset_index().iloc[0]

# %% Answer
answer("""RWA rose most in {{top.division}}, by {{top.change:,.0f}}.""", tables={{"Change by division": compare}})
'''


def agreed(text: str) -> str:
    """A command's output once the analyst has said yes to every query it asked for."""
    while "YES NEEDED" in text:
        text = api.approved(re.findall(r"run --plan (\w+)", text)[-1])
    return text


class ScriptTestCase(TempDirs):
    ASKS = False            # True: queries outside a script wait for a yes; else the analyst has said yes to all of them

    def setUp(self):
        super().setUp()
        gate.asked.clear()
        self.agree = mock.patch.object(gate, "need", lambda queries: None)
        self.agree.start()
        api.profile("usage_limits")          # the flow profiles before the script: the size check reads it
        if self.ASKS:
            self.agree.stop()
        else:
            self.addCleanup(self.agree.stop)

    def sent(self, call) -> tuple[str, list[str]]:
        """(what a call says, the queries it sent)."""
        queries, real = [], runner.send
        with mock.patch.object(runner, "send", lambda sql, path, *a, **k: (queries.append(sql), real(sql, path, *a, **k))[1]):
            try:
                return call(), queries
            except ValueError as e:
                return f"ValueError: {e}", queries

    def script(self, text: str) -> Path:
        path = Path(api.new("Test analysis")["script"])
        path.write_text(text, encoding="utf-8")
        return path


class CheckScript(ScriptTestCase):
    def test_good_script_passes(self):
        self.assertEqual(runner.check_script(GOOD), [])

    def test_refuses_files_imports_and_internals(self):
        for code, word in [("import os", "os"), ("x = open('a')", "open"), ("import subprocess", "subprocess"),
                           ("df = pd.read_csv('inputs/a.csv')", "read_csv"), ("y = (1).__class__", "__class__"),
                           ("from kit.script import secret", "kit.script has only")]:
            with self.subTest(code=code):
                problems = runner.check_script(code)
                self.assertTrue(problems and word in " ".join(problems), problems)

    def test_answer_template_is_a_plain_string(self):
        head = "from kit.script import answer\nx = 1\n"
        for code, word in [('answer(f"Total {x}")', "f-string"), ('t = "a {x}"\nanswer(t)', "not a plain string"),
                           ('answer("Total {total}", total=x)', "total")]:
            with self.subTest(code=code):
                problems = runner.check_script(head + code)
                self.assertTrue(problems and word in " ".join(problems), problems)
        self.assertEqual(runner.check_script(head + 'answer("""Total {x:,.0f}""", tables={})'), [])

    def test_answer_once_and_last(self):
        self.assertIn("once", " ".join(runner.check_script('answer("a")\nanswer("b")')))
        self.assertIn("last", " ".join(runner.check_script('answer("a")\nx = 1')))

    def test_sql_checked_before_running(self):
        for sql, word in [("DELETE FROM usage_limits", "SELECT"), ("SELECT * FROM secret_table", "secret_table"),
                          ("SELECT SUM(amount) FROM usage_limits", "partition_key")]:
            with self.subTest(sql=sql):
                problems = runner.check_script(f'from kit.script import run_sql\nx = run_sql("{sql}")')
                self.assertTrue(problems and word in " ".join(problems), problems)

    def test_refused_script_runs_nothing_but_is_kept(self):
        path = self.script("import os\n")
        record = runner.run(path)
        self.assertEqual(record["status"], "refused")
        self.assertEqual(record["cells"], [])
        self.assertTrue((path.parent / "history" / "001.py").is_file())


class Layout(ScriptTestCase):
    """kit check holds the script to the layout kit new wrote, so an agent cannot skip it."""

    def problems(self, text):
        return runner.check_layout(text)

    def test_the_written_layout_passes(self):
        self.assertEqual(self.problems(GOOD), [])

    def test_a_script_with_no_cells_is_refused(self):
        flat = "\n".join(line for line in GOOD.splitlines() if not line.startswith("# %%"))
        problems = self.problems(flat)
        self.assertIn('the first cell must be "# %% Setup"', problems[0])
        self.assertIn("Keep the layout `kit new` wrote", problems[-1])

    def test_each_broken_rule_is_named(self):
        cases = {
            GOOD.replace('"""RWA by division, FY2025Q3 end vs latest (synthetic data)."""\n', ""): "docstring",
            GOOD.replace("# %% Step 2: change by division", "# %% Compare"): '"# %% Step 2: <short title>"',
            GOOD.replace("# %% Step 2: change by division", "# %% Step 3: change by division"): '"# %% Step 2: ',
            GOOD.replace("# %% Answer\n", "# %% Answer\nx = 1\n"): "the Answer cell holds only",
            GOOD.replace("# %% Answer", "# %% Result"): 'the last cell must be "# %% Answer"',
            GOOD.replace("from kit.script import run_sql, read_input, answer",
                         "from kit.script import run_sql, read_input, answer\nday = 1"): "the Setup cell holds only",
            GOOD.replace("# %% Step 2: change by division\n", "# %% Step 2: change by division\n# %% Step 3: empty\n"):
                "has no code",
        }
        for text, words in cases.items():
            with self.subTest(words):
                self.assertTrue(any(words in p for p in self.problems(text)), self.problems(text))

    def test_kit_check_refuses_a_broken_layout(self):
        path = self.script(GOOD.replace("# %% Step 2: change by division", "# %% Compare"))
        out = api.check(str(path))
        self.assertFalse(out["ok"])
        self.assertIn("layout:", out["report"])


class CheckBeforeRun(ScriptTestCase):
    """The LangGraph agent's order: checks first (problems go back to the agent), then the analyst approves a run
    whose queries they were shown."""

    def test_plan_lists_each_query_and_input(self):
        text = GOOD.replace('# %% Answer', '# %% Step 3: map\nmap_ = read_input("division_map.csv")\n\n# %% Answer')
        path = self.script(text)
        out = api.check(str(path))
        self.assertTrue(out["ok"], out["report"])
        query, read = out["plan"]
        self.assertEqual((query["op"], query["source"], query["cell"], query["literal"]), ("run_sql", "sample_lake", 2, True))
        self.assertIn("FROM usage_limits", query["text"])
        self.assertEqual((read["op"], read["text"]), ("read_input", "division_map.csv"))
        self.assertIn("CHECK PASSED", out["report"])
        message = out["report"].split(api.RULE)[1]                                 # all the analyst needs, in the chat
        self.assertIn("**[Workflow 2/3 · Query]** RWA by division, FY2025Q3 end vs latest (synthetic data). Nothing", message)
        self.assertIn("1. Step 1: RWA by division on both dates, on `sample_lake`:\n```sql\n" + TWO_DATES.strip() + "\n```", message)
        self.assertIn("It reads the input file division_map.csv.", message)
        self.assertIn("**To approve:** reply `yes`", message)
        self.assertNotIn(out["code"], message)
        self.assertIn(f"--plan {out['code']}", out["report"])
        self.assertFalse((path.parent / "plan.html").exists())                    # only the answer is a page
        self.assertFalse((path.parent / "results").exists())                      # nothing ran

    def test_query_built_at_run_time_is_shown_as_its_template(self):
        path = self.script('from kit.script import run_sql\nday = "2025-09-30"\n'
                           'x = run_sql(f"SELECT * FROM usage_limits WHERE as_of_date = \'{day}\'", source="sample_lake")\n')
        (step,) = runner.plan(path.read_text(encoding="utf-8"))
        self.assertEqual((step["literal"], step["source"]), (False, "sample_lake"))
        self.assertIn("{day}", step["text"])

    def test_run_needs_a_passed_check_of_this_version(self):
        path = self.script(GOOD)
        with self.assertRaises(ValueError):
            api.run(str(path), "abc123")                                          # never checked
        code = api.check(str(path))["code"]
        path.write_text(GOOD.replace("rose most", "grew most"), encoding="utf-8")
        with self.assertRaises(ValueError):
            api.run(str(path), code)                                              # edited since its check
        code = api.check(str(path))["code"]
        self.assertEqual(api.run(str(path), code)["status"], "answered")

    def test_run_needs_the_plan_code_the_analyst_sent_back(self):
        path = self.script(GOOD)
        code = api.check(str(path))["code"]
        for wrong in (None, "", "000000"):
            with self.assertRaises(ValueError) as e:
                api.run(str(path), wrong)
            self.assertIn("--plan", str(e.exception))
        self.assertFalse((path.parent / "results").exists())                      # nothing ran
        self.assertEqual(api.run(str(path), code.upper())["status"], "answered")

    def test_failed_check_runs_nothing_and_blocks_the_run(self):
        path = self.script(GOOD)
        api.check(str(path))
        path.write_text(GOOD.replace("AND resource = 'RWA'", ""), encoding="utf-8")
        out = api.check(str(path))
        self.assertFalse(out["ok"])
        self.assertIn("resource", out["report"])
        self.assertIn("Nothing ran", out["report"])
        path.write_text(GOOD, encoding="utf-8")                                                     # back to the checked text
        with self.assertRaises(ValueError):
            api.run(str(path), runner.sha(GOOD)[:6])                                                    # the failed check cleared it


class RunScript(ScriptTestCase):
    def test_runs_records_and_answers(self):
        path = self.script(GOOD)
        checked = api.check(str(path))
        self.assertTrue(checked["ok"])
        out = api.run(str(path), checked["code"])
        record = out["record"]
        self.assertEqual(record["status"], "answered", out["report"])
        self.assertEqual([c["ok"] for c in record["cells"]], [True, True, True, True])
        (query,) = record["queries"]
        self.assertEqual((query["cell"], query["source"], query["ok"]), (2, "sample_lake", True))
        self.assertTrue((path.parent / query["path"]).is_file())
        self.assertIn("RWA rose most in", record["answer"]["text"])
        self.assertIn("**[Workflow 3/3 · Answer]**", out["report"])
        self.assertIn("/answer.html`. To open it: right-click it", out["report"])   # the chat points there
        self.assertIn("Open in Integrated Browser", out["report"])                         # inside VS Code, no server
        self.assertIn("| q1 | 2 | sample_lake | 8 | results/r001_q1.csv |", out["report"])  # CLI tables, not text
        self.assertIn("compare (4 x 3):\n\n| division | q3_end | latest | change |\n|---|---:|---:|---:|", out["report"])
        self.assertIn("| item | value |", out["report"])                                  # a Series, labelled
        self.assertIn("| {top.change} | 1,043 |", out["report"])
        doc = (path.parent / "answer.html").read_text(encoding="utf-8")                            # what the analyst reads
        self.assertIn("<h1>Answer: RWA by division, FY2025Q3 end vs latest (synthetic data).</h1>", doc)
        self.assertIn('<div class="answer">RWA rose most in Retail &amp; Commercial Banking, by 1,043.</div>', doc)
        self.assertIn("<h2>Change by division</h2>", doc)
        self.assertIn('<th>division</th><th class="n">q3_end</th>', doc)
        self.assertRegex(doc, r'<td class="n" data-v="\d+">\d{1,3}(,\d{3})+</td>')                      # thousands separators
        self.assertIn('Step 1: RWA by division on both dates</h3><span class="chip status-ok">ok</span>', doc)
        self.assertIn("<details><summary>Query 1 on sample_lake: 8 rows</summary>", doc)   # folded under its step
        self.assertIn("<td>top.change</td><td>1,043</td>", doc)                        # where each number comes from
        self.assertIn("<dt>Read</dt><dd>1 query on sample_lake (8 rows)</dd>", doc)
        self.assertIn('<td class="n" data-v="1043">1,043</td>', doc)                 # copies as the number
        self.assertEqual([b["field"] for b in record["answer"]["bindings"]], ["top.division", "top.change"])
        table = path.parent / record["answer"]["tables"]["Change by division"]
        self.assertIn("q3_end", table.read_text(encoding="utf-8"))
        saved = json.loads((path.parent / "record.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["run"], 1)
        self.assertIn("ANSWER", out["report"])
        self.assertIn("top.change", out["report"])

    def test_a_failed_run_leaves_no_old_answer_or_copy(self):
        path = self.script(GOOD)
        api.run(str(path), api.check(str(path))["code"])
        self.assertTrue((path.parent / "answer.html").is_file())
        self.assertTrue((path.parent / "analysis_standalone.py").is_file())
        path.write_text(GOOD.replace("{top.change:,.0f}", "{no_such_value}"), encoding="utf-8")        # the answer fails as it runs
        out = api.run(str(path), api.check(str(path))["code"])
        self.assertNotEqual(out["status"], "answered", out["report"])
        self.assertFalse((path.parent / "answer.html").exists())     # an older run's answer must not pass for this one's
        self.assertFalse((path.parent / "analysis_standalone.py").exists())

    def test_charts_come_from_page_json_not_the_script(self):
        path = self.script(GOOD)
        (path.parent / "page.json").write_text(json.dumps({"charts": [
            {"table": "Change by division", "kind": "barh", "y": "change", "title": "RWA change by division"},
            {"table": "Change by division", "x": "division", "y": ["q3_end", "latest"], "title": "Both dates"}]}), encoding="utf-8")
        out = api.run(str(path), api.check(str(path))["code"])
        self.assertEqual(out["status"], "answered", out["report"])
        self.assertNotIn("charts", out["record"]["answer"])                          # nothing about charts in the run
        self.assertIn("and 2 charts", out["report"])
        doc = (path.parent / "answer.html").read_text(encoding="utf-8")
        self.assertEqual(doc.count('<svg class="chart"'), 2)
        self.assertIn("Retail &amp; Commercial Banking · change: 1,043</title>", doc)  # the exact value on hover
        self.assertIn("Data: the table “Change by division” below.", doc)        # the table once, not folded again
        self.assertEqual(doc.count('<table class="data" id='), 2)               # the answer table and the bindings
        ids = re.findall(r'<table class="data" id="(t\d+)"', doc)
        self.assertEqual(len(ids), len(set(ids)))                                     # each Copy finds its own table
        self.assertEqual(sorted(re.findall(r'data-copy="(t\d+)"', doc)), sorted(ids))

    def test_kit_page_redraws_without_running_anything(self):
        path = self.script(GOOD)
        api.run(str(path), api.check(str(path))["code"])
        runs = len(list((path.parent / "history").glob("*.json")))
        (path.parent / "page.json").write_text('{"charts": [{"table": "Change by division", "kind": "line"}]}', encoding="utf-8")
        path.write_text(path.read_text(encoding="utf-8") + "\n# edited after the run\n", encoding="utf-8")             # the page uses the run's copy
        said = api.page(str(path))
        self.assertIn("1 chart;", said)
        self.assertEqual(len(list((path.parent / "history").glob("*.json"))), runs)    # no new run
        doc = (path.parent / "answer.html").read_text(encoding="utf-8")
        self.assertEqual(doc.count('<svg class="chart"'), 1)
        self.assertNotIn("edited after the run", doc)
        (path.parent / "record.json").unlink()
        with self.assertRaisesRegex(ValueError, "no run yet"):
            api.page(str(path))

    def test_a_bad_chart_is_left_out_and_says_how_to_write_it(self):
        for spec, words in [("[1]", "one key, charts"), ("{bad", "not valid JSON"),
                            ('{"charts": [{"table": "Nope"}]}', "no answer table 'Nope'"),
                            ('{"charts": [{"table": "Change by division", "kind": "donut"}]}', "kind 'donut'"),
                            ('{"charts": [{"table": "Change by division", "y": "nope"}]}', "nope"),
                            ('{"charts": [{"table": "Change by division", "y": "division"}]}', "numbers")]:
            with self.subTest(words):
                path = self.script(GOOD)
                (path.parent / "page.json").write_text(spec, encoding="utf-8")
                out = api.run(str(path), api.check(str(path))["code"])
                self.assertEqual(out["status"], "answered", out["report"])              # the answer still stands
                self.assertIn("Charts not drawn", out["report"])
                self.assertIn(words, out["report"])
                self.assertNotIn('<svg class="chart"', (path.parent / "answer.html").read_text(encoding="utf-8"))

    def test_each_run_is_kept(self):
        path = self.script(GOOD)
        runner.run(path)
        path.write_text(GOOD.replace("rose most", "grew most"), encoding="utf-8")
        record = runner.run(path)
        self.assertEqual(record["run"], 2)
        history = path.parent / "history"
        self.assertEqual(sorted(p.name for p in history.iterdir()), ["001.json", "001.py", "002.json", "002.py"])
        self.assertIn("rose most", (history / "001.py").read_text(encoding="utf-8"))

    def test_error_names_the_line_and_stops(self):
        path = self.script("from kit.script import answer\n# %% One\nx = 1\n# %% Two\ny = x / 0\n# %% Three\nz = 2\n")
        record = runner.run(path)
        self.assertEqual(record["status"], "failed")
        self.assertEqual(len(record["cells"]), 2)
        self.assertIn("line 5: ZeroDivisionError", record["cells"][1]["error"])

    def test_query_built_at_run_time_is_checked_when_sent(self):
        path = self.script('from kit.script import run_sql\n# %% Q\nt = "usage_limits"\nx = run_sql("DROP TABLE " + t)\n')
        record = runner.run(path)
        self.assertEqual(record["status"], "failed")
        self.assertFalse(record["queries"][0]["ok"])
        self.assertIn("SELECT", record["queries"][0]["error"])

    def test_inputs_by_name_only(self):
        path = self.script('from kit.script import read_input\n# %% A\nm = read_input("book_mapping.csv")\n'
                           '# %% B\nn = read_input("../../agent/config.py")\n')
        record = runner.run(path)
        self.assertTrue(record["cells"][0]["ok"])
        self.assertEqual(record["cells"][0]["values"]["m"]["kind"], "table")
        self.assertIn("No input file", record["cells"][1]["error"])


class Answer(unittest.TestCase):
    def test_a_column_named_like_a_pandas_method_is_the_data(self):
        import pandas as pd
        table = pd.DataFrame({"product": ["IR Swaps"], "count": [3], "size": [2.5]})
        self.assertEqual(fill("{top.product} {top.count} {t.iloc[0].size}", {"top": table.iloc[0], "t": table})[0],
                         "IR Swaps 3 2.50")
        self.assertEqual(fill("{t.product}", {"t": table})[0], "IR Swaps")
        with self.assertRaisesRegex(AnswerError, "function"):
            fill("{top.mean}", {"top": table.iloc[0]})

    def test_fills_and_binds(self):
        import pandas as pd
        ns = {"top": pd.Series({"division": "Global Markets", "change": 1234.5}), "totals": {"EMEA": 7.0}}
        text, bindings = fill("{top.division} +{top.change:,.0f}; EMEA {totals[EMEA]:.1f}", ns)
        self.assertEqual(text, "Global Markets +1,234; EMEA 7.0")
        self.assertEqual([b["value"] for b in bindings], ["Global Markets", "1,234", "7.0"])

    def test_refuses_internals(self):
        for field in ("{x.__class__}", "{x._data}", "{x.__class__.__init__.__globals__}", "{x[__builtins__]}"):
            with self.subTest(field=field), self.assertRaises(AnswerError):
                fill(field, {"x": 1})

    def test_unknown_name(self):
        with self.assertRaises(AnswerError):
            fill("{missing}", {})

    def test_a_field_names_one_value(self):
        import pandas as pd
        t = pd.DataFrame({"as_of_date": ["2026-12-01"] * 3, "usage": [1, 2, 3]})
        for field in ("{t.as_of_date}", "{t}", "{lst}"):                           # would print pandas/list text
            with self.subTest(field=field), self.assertRaises(AnswerError) as e:
                fill(field, {"t": t, "lst": [1, 2]})
            self.assertIn("not one value", str(e.exception))
        one = t.head(1)
        text, _ = fill("{one.as_of_date} {one.usage:,.0f} {t.iloc[0].usage}", {"one": one, "t": t})
        self.assertEqual(text, "2026-12-01 1 1")                                    # one element counts as itself


class New(ScriptTestCase):
    def test_the_script_starts_with_one_empty_step(self):
        out = api.new("RWA by division", request="RWA by division, Q3 end vs latest")
        text = Path(out["script"]).read_text(encoding="utf-8")
        self.assertEqual(text.count("# %% Step"), 1)
        self.assertIn("Request: RWA by division, Q3 end vs latest", text)
        self.assertEqual(runner.check_script(text), [])
        self.assertTrue(Path(out["folder"]).is_relative_to(config.SANDBOX_DIR))

    def test_describe_prints_a_skill_as_guidance(self):
        said = api.describe("usage_comparison")
        self.assertIn("## Skill usage_comparison:", said)
        self.assertIn("Guidance: use the steps that fit", said)


class Standalone(ScriptTestCase):
    def test_script_module_queries_directly(self):
        from kit import script
        df = script.run_sql(TWO_DATES)
        self.assertEqual(set(df.columns), {"as_of_date", "division", "rwa"})
        self.assertEqual(len(script.read_input("book_mapping.csv").columns), 4)

    def test_the_copy_runs_without_the_kit(self):
        """analysis_standalone.py is for anyone: run in an empty folder, isolated (-I: no kit, no agent on the
        path), it gives the same answer as the kit's run."""
        import shutil
        import subprocess
        import sys
        path = Path(api.new("By hand", request="RWA change by division")["script"])
        charted = GOOD
        path.write_text(path.read_text(encoding="utf-8").split("# %% Step 1")[0] + "# %% Step 1" + charted.split("# %% Step 1", 1)[1], encoding="utf-8")
        out = api.run(str(path), api.check(str(path))["code"])
        self.assertEqual(out["status"], "answered", out["report"])
        copy = (path.parent / "analysis_standalone.py").read_text(encoding="utf-8")
        self.assertNotIn("from kit", copy)
        self.assertNotIn("from agent", copy)
        self.assertIn("getpass.getpass(", copy)
        self.assertNotIn(str(Path(self._tmp)), copy.split("SOURCES = ")[0] + copy.split("DATASETS = ")[1])   # no local paths
        self.assertTrue(copy.startswith('"""By hand\nRequest: RWA change by division\n'))
        self.assertIn("# %% Step 2: change by division", copy)                     # the analysis cells, unchanged
        elsewhere = Path(self._tmp) / "someone_else"
        elsewhere.mkdir()
        shutil.copy(path.parent / "analysis_standalone.py", elsewhere)
        ran = subprocess.run([sys.executable, "-I", "analysis_standalone.py"], capture_output=True, text=True,
                             cwd=elsewhere, stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertIn(out["record"]["answer"]["text"], ran.stdout)

    def test_the_copy_signs_in_with_getpass_and_keeps_no_password(self):
        from kit import standalone
        copy = standalone.SETUP.format(sources="{}", datasets="{}")
        self.assertIn('input(f"User ID for {name}: ")', copy)
        self.assertIn("getpass.getpass(", copy)
        self.assertIn('replace(password, "***")', copy)                           # a driver error never shows it
        import sqlite3
        import sys
        import types
        seen = []
        fake = types.SimpleNamespace(Error=Exception, connect=lambda text: seen.append(text) or sqlite3.connect(":memory:"))
        space = {"__file__": str(Path(self._tmp) / "copy.py")}
        sys.modules["pyodbc"] = fake
        try:
            exec(compile(copy, "copy.py", "exec"), space)
            space["getpass"].getpass = lambda prompt: "s3cret"
            import builtins
            saved, builtins.input = builtins.input, lambda prompt: "u1"
            try:
                space["_connect"]("lake", {"kind": "odbc", "needs_login": True, "connection": "DSN=lake",
                                           "quoting": "plain", "login_keywords": ["UID", "PWD"]})
            finally:
                builtins.input = saved
        finally:
            del sys.modules["pyodbc"]
        self.assertEqual(seen, ["DSN=lake;UID=u1;PWD=s3cret"])                   # asked, used, never written



class Hosts(TempDirs):
    def test_describe_and_skills(self):
        self.assertIn("usage_limits", api.describe())
        self.assertIn("partition_key", api.describe("usage_limits"))
        self.assertIn("usage_comparison", api.skills())
        with self.assertRaises(ValueError):
            api.describe("no_such_dataset")

    def test_init_each_host(self):
        import tempfile
        for host, expected in [("cline", [".clinerules/00-kit.md", ".clineignore"]),
                               ("claude", ["CLAUDE.md", "kit-rules/00-kit.md",
                                           ".claude/skills/usage_comparison/SKILL.md", ".claude/settings.json"])]:
            with self.subTest(host=host), tempfile.TemporaryDirectory() as folder:
                hosts.init(host, folder)
                root = Path(folder)
                for rel in expected + ["kit.py", "AGENTS.md"]:
                    self.assertTrue((root / rel).is_file(), rel)
                self.assertTrue((root / "runs").is_dir())
                card = (root / hosts.CARD[host]).read_text(encoding="utf-8")             # the same card for every host
                self.assertEqual(card, (Path(folder) / hosts.CARD[host]).read_text(encoding="utf-8"))
                self.assertIn("kit.py start", card)
                self.assertFalse(list(root.rglob("workflows")))       # no host-only start: some hosts have none
                if host == "claude":
                    skill = (root / ".claude/skills/usage_comparison/SKILL.md").read_text(encoding="utf-8")
                    self.assertIn("kit.py start", skill)
                    self.assertIn("## Steps", skill)
        settings = json.loads(json.dumps(hosts.CLAUDE_SETTINGS))
        self.assertIn("Bash(python kit.py query:*)", settings["permissions"]["allow"])
        self.assertNotIn("Bash(python kit.py run:*)", settings["permissions"]["allow"])    # reading data: asks
        self.assertIn("Bash(python3 -c:*)", settings["permissions"]["deny"])
        rules = settings["permissions"]
        for shell in ("Bash", "PowerShell"):                          # both shells, each way to call Python
            for py in ("python", "python3", "py"):
                self.assertIn(f"{shell}({py} kit.py run:*)", rules["ask"])
                for verb in ("lookup", "profile", "start", "brief", "check", "query"):   # they show queries, never send one
                    self.assertIn(f"{shell}({py} kit.py {verb}:*)", rules["allow"])
                self.assertIn(f"{shell}({py} kit.py broker:*)", rules["deny"])
        self.assertIn("Edit(./runs/**)", rules["ask"])
        self.assertFalse(set(rules["allow"]) & set(rules["ask"]))
        self.assertEqual(rules["disableAutoMode"], "disable")

    def test_skill_front_matter_for_claude(self):
        text = hosts.skill_text("---\nname: s\ndescription: Does a thing.\nwhen_to_use: Asked.\n---\n## Steps\n1. A\n",
                                "s", front_matter=True)
        self.assertTrue(text.startswith('---\nname: s\ndescription: "Does a thing. Asked."\n---'))

    def test_a_workspace_loads_one_rule_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            hosts.init("cline", folder)
            self.assertEqual(sorted(p.name for p in Path(folder).rglob("*.md")), ["00-kit.md", "AGENTS.md", "glossary.md"])

    def test_agents_index_lists_the_card_and_every_skill_by_path(self):
        import re
        import tempfile
        for host in hosts.HOSTS:
            with self.subTest(host=host), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                written = {str(Path(p).relative_to(root.resolve())) for p in hosts.init(host, root)}
                index = (root / "AGENTS.md").read_text(encoding="utf-8")
                listed = re.findall(r"`([^`]+\.md)`", index)
                self.assertIn(hosts.CARD[host], listed)
                for rel in (p for p in written if "SKILL.md" in p):
                    self.assertIn(rel, listed)
                for rel in listed:
                    self.assertTrue((root / rel).is_file(), rel)
                if host == "claude":
                    imports = re.findall(r"^@(\S+)$", (root / "CLAUDE.md").read_text(encoding="utf-8"), re.MULTILINE)
                    self.assertEqual(imports, ["AGENTS.md", hosts.CARD[host]])   # the card, not every rule

    def test_repo_reading_list_paths_exist(self):
        import re
        text = (hosts.KIT_ROOT / "AGENTS.md").read_text(encoding="utf-8")
        table = text.split("## Documents to read", 1)[1].split("\n## ", 1)[0]
        for path in re.findall(r"`([\w./-]+/[\w./-]+)`", table):
            self.assertTrue((hosts.KIT_ROOT / path).exists(), path)

    def test_init_removes_stale_generated_files_only(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".clinerules").mkdir()
            (root / ".clinerules/02-script.md").write_text("an old rule", encoding="utf-8")        # written by an older kit init
            (root / ".clinerules/my-team.md").write_text("the analyst's own", encoding="utf-8")
            hosts.init("cline", root)
            self.assertFalse((root / ".clinerules/02-script.md").exists())
            self.assertTrue((root / ".clinerules/my-team.md").exists())
            manifest = root / hosts.MANIFEST
            manifest.write_text(json.dumps(json.loads(manifest.read_text(encoding="utf-8")) + ["kit-rules/gone.md"]), encoding="utf-8")
            (root / "kit-rules").mkdir()
            (root / "kit-rules/gone.md").write_text("a removed skill", encoding="utf-8")
            hosts.init("cline", root)
            self.assertFalse((root / "kit-rules/gone.md").exists())

    def test_init_refuses_kit_folder_and_unknown_host(self):
        with self.assertRaises(ValueError):
            hosts.init("claude", hosts.KIT_ROOT)          # would overwrite the kit's own AGENTS.md
        with self.assertRaises(ValueError):
            hosts.init("notepad", "/tmp/x")


class BuiltQueries(ScriptTestCase):
    """A query built at run time from an earlier result (an f-string) is read as a template: its filters are on the
    plan and it is checked before the analyst approves, with its `{values}` standing for what the run fills in."""

    def script_with(self, second: str) -> Path:
        return self.script(GOOD.replace("# %% Step 2: change by division", f"""top = both.sort_values("rwa").iloc[-1]["division"]
detail = run_sql(f\"\"\"{second}\"\"\", source="sample_lake")

# %% Step 2: change by division"""))

    def test_plan_lists_the_filters_of_a_built_query(self):
        path = self.script_with(f"SELECT product, SUM(amount) AS rwa FROM usage_limits WHERE {FILTERS} "
                                "AND as_of_date = '2026-03-26' AND division = '{top}' GROUP BY product")
        out = api.check(str(path))
        self.assertTrue(out["ok"], out["report"])
        built = [s for s in out["plan"] if s.get("template")]
        self.assertEqual(len(built), 1)
        self.assertIn("division = '{top}'", built[0]["template"])
        self.assertIn("division = '{top}'", out["report"])
        self.assertIn("filled in from an earlier step", out["report"])

    def test_a_built_query_is_checked_before_the_run(self):
        for where, word in [("as_of_date = '{d}'", "partition_key"),                       # required filter missing
                            (f"{FILTERS} AND division = 'Markets' AND product = '{{p}}'", "Markets"),  # made-up value
                            (f"{FILTERS} AND product LIKE '%{{p}}%'", "LIKE")]:
            with self.subTest(word=word):
                out = api.check(str(self.script_with(f"SELECT SUM(amount) AS rwa FROM usage_limits WHERE {where}")))
                self.assertFalse(out["ok"])
                self.assertIn(word, out["report"])


class BrokenLaterQuery(BuiltQueries):
    """A later step's query that the lake rejects: the report says it failed (not refused), shows the SQL as built
    with its values, lists the cells that did not run and says what to do."""

    def test_report_of_a_later_query_the_lake_rejects(self):
        path = self.script_with(f"SELECT product, SUM(amountx) AS rwa FROM usage_limits WHERE {FILTERS} "
                                "AND as_of_date = '2026-03-26' AND division = '{top}' GROUP BY product")
        out = api.check(str(path))
        self.assertTrue(out["ok"], out["report"])
        report = api.run(str(path), out["code"])["report"]
        self.assertIn("failed: Query failed", report)
        self.assertNotIn("refused:", report)
        self.assertIn("| Answer | ", report.split("Queries:")[0])
        self.assertIn("not run", report)
        self.assertIn("(the lake ran and rejected):", report)
        self.assertIn("  AND division = 'Corporate & Investment Banking'\n", report)   # filled in, one per line
        self.assertIn("FAILED at [2] Step 1", report)
        self.assertIn("The query that ran before it replays from its saved result", report)

    def test_sql_is_laid_out_for_reading_only(self):
        self.assertEqual(runner.pretty("select a from t where x = 1 and y = 2"),
                         "SELECT\n  a\nFROM t\nWHERE\n  x = 1 AND y = 2")
        self.assertEqual(runner.pretty("not sql ((("), "not sql (((")


class Names(ScriptTestCase):
    """`kit find`: the analyst's words against the glossaries and the documentation (no data read)."""

    def verdicts(self, *terms):
        from kit import names
        return {r["term"]: (r["verdict"], [h["name"] for h in names.distinct(r["hits"])]) for r in names.find(list(terms),
                                                                                             api.runs_dir().parent)}

    def test_documented_names_are_used_and_blurry_ones_asked(self):
        from kit import names
        real = names.glossaries
        names.glossaries = lambda workspace: []                    # the documentation alone
        try:
            found = self.verdicts("Tokyo", "market risk", "FIRB", "Markets", "CIB", "Singapur", "Germany")
        finally:
            names.glossaries = real
        self.assertEqual(found["Tokyo"], ("USE", ["Tokyo"]))
        self.assertEqual(found["market risk"][0], "USE")
        self.assertEqual(found["FIRB"][0], "USE")                    # F-IRB, written without its hyphen
        self.assertEqual(found["Markets"][0], "ASK")                 # a division or a risk type: the analyst says
        self.assertIn("Global Markets", found["Markets"][1])
        self.assertIn("Market risk", found["Markets"][1])
        self.assertEqual(found["CIB"], ("ASK", ["Corporate & Investment Banking"]))   # initials: confirm first
        self.assertEqual(found["Singapur"], ("ASK", ["Singapore"]))   # close spelling: confirm first
        self.assertEqual(found["Germany"], ("NOT FOUND", []))         # not in the data: never a filter

    def test_glossaries_settle_the_analysts_own_words(self):
        found = self.verdicts("Markets", "Europe", "flash")             # the sample lake's glossary
        self.assertEqual(found["Markets"], ("USE", ["division = Global Markets"]))
        self.assertEqual(found["Europe"], ("USE", ["region_area = EMEA"]))
        (api.runs_dir().parent / "glossary.md").write_text("# Mine\n\n- the bank book: division = Treasury & ALM\n", encoding="utf-8")
        self.assertEqual(self.verdicts("The Bank Book")["The Bank Book"], ("USE", ["division = Treasury & ALM"]))

    def test_the_report_says_what_to_do(self):
        said = api.find(["Germany", "HK"])                            # HK: initials of Hong Kong, in no glossary
        self.assertIn("### Germany: NOT FOUND", said)
        self.assertIn("Never put it in a filter", said)
        self.assertIn("confirm with the analyst", said)
        self.assertIn("glossary.md", said)
        self.assertIn("find", hosts.SAFE_VERBS)

    def test_runs_and_state_stay_out_of_git(self):
        """Folders the kit makes carry their own `.gitignore` (`*`), so no repository takes up analyses or state;
        a workspace inside the kit's project is ignored whole."""
        import shutil, subprocess, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            hosts.init("cline", root)
            for folder in ("runs", ".kit"):
                self.assertEqual((root / folder / ".gitignore").read_text(encoding="utf-8").splitlines()[-1], "*")
            self.assertFalse((root / ".gitignore").exists())    # the analyst's own project files stay trackable
            if shutil.which("git"):
                subprocess.run(["git", "init", "-q", str(root)], check=True)
                (root / "runs" / "x").mkdir()
                (root / "runs" / "x" / "analysis.py").write_text("x = 1\n", encoding="utf-8")
                out = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "-uall"],
                                     capture_output=True, text=True).stdout
                self.assertNotIn("runs/", out)
                self.assertNotIn(".kit/", out)
                self.assertIn("kit.py", out)
        inside = hosts.KIT_ROOT / "_test_workspace"
        try:
            hosts.init("cline", inside)
            self.assertEqual((inside / ".gitignore").read_text(encoding="utf-8").splitlines()[-1], "*")
        finally:
            shutil.rmtree(inside, ignore_errors=True)

    def test_new_keeps_runs_out_of_git(self):
        out = api.new("Ignored")
        self.assertTrue((Path(out["folder"]).parent / ".gitignore").is_file())

    def test_init_starts_a_glossary_and_keeps_the_analysts(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            hosts.init("cline", folder)
            mine = Path(folder) / "glossary.md"
            self.assertIn("kit.py find", mine.read_text(encoding="utf-8"))
            mine.write_text("- Markets: division = Global Markets\n", encoding="utf-8")
            hosts.init("cline", folder)                                # a refresh keeps what the analyst confirmed
            self.assertEqual(mine.read_text(encoding="utf-8"), "- Markets: division = Global Markets\n")

    def test_a_query_with_no_rows_is_flagged(self):
        path = self.script(GOOD.replace("GROUP BY as_of_date, division", "AND division = 'Markets'\nGROUP BY as_of_date, division"))
        record = runner.run(path)
        self.assertIn("q1 returned no rows", runner.report(record))
        self.assertIn("never report an empty result as a zero", runner.report(record))


class Lookup(ScriptTestCase):
    """`kit lookup`: a dimension's real values, read by a query the kit writes, matched in Python."""

    def test_dataset_files_declare_their_dimensions(self):
        from agent import connectors
        ds = connectors.datasets()["usage_limits"]
        self.assertEqual(ds.hierarchy("product"), ["book_total", "division", "business_line", "product"])
        self.assertEqual(ds.hierarchy("nope"), [])
        self.assertIn("Dimensions (top level first): book_total > division", api.describe("usage_limits"))

    def test_the_kit_writes_a_small_guarded_query(self):
        from kit import lookup
        sql, levels, source = lookup.build("usage_limits", "product")
        self.assertEqual(levels[-1], "product")
        self.assertEqual(source, "usage_limits_dims")                    # its dictionary view: no scan of the facts
        self.assertIn("GROUP BY book_total, division, business_line, product", sql)
        import dataclasses
        from unittest import mock
        from agent import connectors
        real = connectors.datasets()
        plain = {**real, "credit_exposures": dataclasses.replace(real["credit_exposures"], dictionary="")}
        with mock.patch.object(connectors, "datasets", return_value=plain):   # a dataset with no dictionary view:
            sql, _, source = lookup.build("credit_exposures", "rating_grade")   # the dataset itself,
        self.assertEqual(source, "credit_exposures")
        self.assertIn("partition_key = 'FY2025'", sql)                    # within its default filters
        self.assertNotIn("LIKE", sql)                                    # matching happens in Python
        self.assertNotIn("amount", sql)                                  # names only, never amounts
        with self.assertRaisesRegex(ValueError, "not a dimension.*book_total > division"):
            lookup.build("usage_limits", "amount")
        with self.assertRaisesRegex(ValueError, "Unknown dataset"):
            lookup.build("nope", "division")

    def test_words_are_matched_against_the_real_values(self):
        said = api.lookup("usage_limits", "product", ["FX forwards", "loans", "Germany"])
        self.assertIn("### FX forwards: USE", said)
        self.assertIn("| product | FX Forwards | Group Total > Global Markets > FX | 1 | FX Forwards | exact |", said)
        self.assertIn("### loans: ASK", said)
        self.assertIn("SME Loans", said)
        self.assertIn("Term Loans", said)
        self.assertIn("### Germany: NOT FOUND", said)
        self.assertIn("Never filter on it", said)
        self.assertEqual(hosts.DATA_VERBS, ("run",))                     # one verb sends queries, after the yes

    def test_a_word_naming_a_node_returns_its_block(self):
        said = api.lookup("usage_limits", "product", ["FX"])
        self.assertIn("### FX: USE", said)
        self.assertIn("| business_line | FX | Group Total > Global Markets | 2 | FX Forwards, FX Options | exact |", said)
        self.assertIn("holding 2 product values. Use all of it", said)
        self.assertIn("product IN (...)", said)

    def test_the_block_under_a_known_node(self):
        said = api.lookup("usage_limits", "product", [], under="division=Global Markets")
        self.assertIn("6 product values", said)
        self.assertNotIn("Term Loans", said)                              # another division's block
        inside = api.lookup("usage_limits", "product", ["loans"], under="division=Corporate & Investment Banking")
        self.assertIn("Probably product = 'Term Loans'", inside)          # SME Loans is outside this block
        with self.assertRaisesRegex(ValueError, "no division is exactly 'Markets'.*Global Markets"):
            api.lookup("usage_limits", "product", [], under="division=Markets")
        with self.assertRaisesRegex(ValueError, "not above this column"):
            api.lookup("usage_limits", "division", [], under="product=IR Swaps")

    def test_values_are_kept_for_a_day(self):
        from kit import lookup
        calls, real = [], runner.send
        runner.send = lambda sql, path, *a, **k: (calls.append(sql), real(sql, path, *a, **k))[1]
        try:
            api.lookup("usage_limits", "division", ["Markets"])          # the profile cached the dictionary:
            self.assertEqual(len(calls), 0)                               # no query at all
            (api.state_dir() / "profiles" / "usage_limits__dictionary.csv").unlink()   # without it: one query
            api.lookup("usage_limits", "division", ["Markets"])
            api.lookup("usage_limits", "division", ["Treasury"])          # another word, same column: no query
            self.assertEqual(len(calls), 1)
            api.lookup("usage_limits", "division", [], refresh=True)
            self.assertEqual(len(calls), 2)
        finally:
            runner.send = real

    def test_scripts_may_not_match_names(self):
        for where in ("division LIKE '%Markets%'", "LOWER(division) = 'global markets'"):
            with self.subTest(where):
                path = self.script(GOOD.replace("GROUP BY as_of_date, division", f"AND {where}\nGROUP BY as_of_date, division"))
                out = api.check(str(path))
                self.assertFalse(out["ok"])
                self.assertIn("kit.py lookup", out["report"])
        built = self.script(GOOD.replace('both = run_sql("""', 'w = "LIKE"\nboth = run_sql(f"""').replace(
            "GROUP BY as_of_date, division", "AND division {w} '%Markets%'\nGROUP BY as_of_date, division"))
        record = runner.run(built)                                       # built at run time: refused when sent
        self.assertIn("matches names", record["queries"][0]["error"])


class Brief(ScriptTestCase):
    """`kit brief`: stage 1 and 2 in one command, for hosts that ask a click per command (Cline)."""

    def test_one_command_holds_setup_skills_datasets_and_names(self):
        said = api.brief("How did RWA of Markets and CIB in Europe move since FY2025Q3 end, flash numbers")
        for part in ("## 1. Setup", "KIT STATUS", "## 2. Skills", "### Skill usage_comparison", "## Steps",
                     "## 3. Datasets", "## usage_limits (connector sample_lake)", "## 4. Names in the request"):
            self.assertIn(part, said)
        for name in ("Markets", "CIB", "Europe", "flash"):            # capitalised words and glossary words
            self.assertIn(f"### {name}: USE", said)
        self.assertNotIn("### FY2025Q3", said)                        # periods are the date rule's, not names
        self.assertNotIn("## 5. Lookups", said)                       # no --lookup: no data read
        self.assertNotIn("OPEN NAMES", said)                          # all settled: no order to follow

    def test_open_names_go_to_the_dictionary_then_the_analyst_never_the_files(self):
        said = api.brief("RWA of Zorbex and loans", extra_names=["loans"])
        self.assertIn("OPEN NAMES: loans, Zorbex.", said)
        order = said[said.index("OPEN NAMES"):]
        self.assertLess(order.index("kit.py lookup"), order.index("Then ask the analyst about all of them in one message"))
        self.assertIn("Never search the files in this folder for a name", order)

    def test_every_lookup_in_the_same_command(self):
        said = api.brief("RWA of FX forwards and loans", lookups=["usage_limits.product=FX forwards,loans",
                                                                 "usage_limits.division=Treasury"])
        self.assertIn("## 5. Lookups", said)
        self.assertIn("### FX forwards: USE", said)
        self.assertIn("### loans: ASK", said)
        self.assertIn("### Treasury: ASK", said)                      # one candidate: Treasury & ALM, confirm
        with self.assertRaisesRegex(ValueError, "DATASET.COLUMN=WORD"):
            api.brief("x", lookups=["product FX"])
        block = api.brief("x", lookups=["usage_limits.product@division=Global Markets=swap"])
        self.assertIn("The block under division = 'Global Markets': 6 product values.", block)
        self.assertIn("Probably product = 'IR Swaps'", block)

    def test_the_brief_holds_all_the_documentation(self):
        from agent import config, connectors
        said = api.brief("anything")
        for path in config.SKILLS_DIR.glob("[!_]*.md"):
            self.assertIn(f"### Skill {path.stem}", said)
        for name, ds in connectors.datasets().items():
            self.assertIn(f"## {name} (connector {ds.connector})", said)
        self.assertIn("### Glossary (sample_lake)", said)

    def test_cline_gets_the_fewer_clicks_rule_and_new_prints_the_script(self):
        import contextlib, io, tempfile
        from kit import cli
        with tempfile.TemporaryDirectory() as folder:
            hosts.init("cline", folder)
            card = (Path(folder) / ".clinerules" / "00-kit.md").read_text(encoding="utf-8")
            self.assertIn("kit.py start", card)
            self.assertLess(len(card) // 4, 1500)       # complete, yet loaded every turn: keep it short
            self.assertIn("00-kit.md", (Path(folder) / "AGENTS.md").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as folder:
            hosts.init("claude", folder)
            self.assertFalse(any(Path(folder).rglob("07-*.md")))         # Claude Code asks less: not needed
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            cli.main(["start", "RWA of Markets by division"])
            cli.main(["new", "Blurry names"])
        self.assertIn("# %% Setup", printed.getvalue())                 # no need to open the file to fill it
        self.assertIn("RULES FOR THE SCRIPT", printed.getvalue())       # the stage's rules arrive with it


def connectors_datasets():
    from agent import connectors
    return connectors.datasets()


class Session(ScriptTestCase):
    """`kit start`: a fixed first command, only what the request needs (three layers), and a session the kit keeps,
    so analyses never inherit each other's names and each output says where the analysis stands."""
    REQUEST = "How did RWA of Markets move since FY2025Q3 end, by business line"

    def test_start_gives_the_requests_slice_of_each_layer(self):
        said = api.start(self.REQUEST)
        parts = [said.index(h) for h in ("## Data", "Names in the request:", "## Next", "SESSION ")]
        self.assertEqual(parts, sorted(parts))
        self.assertIn("## usage_limits (connector sample_lake)", said)  # the skill's dataset: its filters and measures
        self.assertIn("### Filters needed", said)
        self.assertNotIn("### Hierarchies", said)                       # the rest is named, one command away
        self.assertIn("More, only if you need it (`kit.py describe usage_limits`)", said)
        self.assertNotIn("## credit_exposures (connector", said)        # other datasets: one line only
        self.assertIn("Other datasets", said)
        self.assertIn("A skill may help with the method: usage_comparison", said)
        self.assertNotIn("## Steps", said)
        self.assertIn("- Markets → division = Global Markets", said)
        self.assertIn("- RWA → RWA (exact, usage_limits.resource)", said)   # the cached dictionary, not a block
        self.assertIn("[Workflow 1/3 · Request]", said)
        self.assertNotIn("NEXT (offer", said)                           # nothing to choose before the answer
        self.assertLess(len(said) // 4, 2000)
        self.assertLess(len(said), len(api.brief(self.REQUEST)) // 2)

    def test_a_breakdown_the_request_names_brings_in_the_dataset_that_has_it(self):
        """No value names the detail dataset, but its own column word does: without it the agent never finds the
        data for "top counterparties" and asks the analyst for a mapping instead."""
        said = api.start("Top 5 counterparties behind Term Loans in Tokyo at the latest date")
        detail = [n for n, d in connectors_datasets().items() if any("counterparty_name" in lv for lv in d.dimensions)]
        self.assertTrue(detail)
        self.assertIn(f"## {detail[0]} (connector", said)
        other = said[said.index("Other datasets"):]
        self.assertRegex(other, r"\n- \w+: \S")                          # each with its one-line description

    def test_the_same_request_again_continues_with_names_only(self):
        first = api.start(self.REQUEST)
        again = api.start(self.REQUEST, lookups=["usage_limits.business_line@division=Global Markets"])
        self.assertIn(first.split("session ")[1][:4], again)              # same session id
        self.assertIn("continues: same request", again)
        self.assertNotIn("## usage_limits (connector", again)           # the docs are in the first output
        self.assertIn("### Lookup usage_limits.business_line", again)
        self.assertLess(len(again) // 4, 900)

    def test_the_same_request_in_a_new_conversation_starts_fresh(self):
        first = api.start(self.REQUEST)
        again = api.start(self.REQUEST)                                  # a new task asking the same question
        self.assertNotEqual(first.split("session ")[1][:4], again.split("session ")[1][:4])
        self.assertIn("## usage_limits (connector sample_lake)", again)   # the full output, not a continuation
        self.assertIn("## Next", again)
        self.assertIn("[Workflow 1/3 · Request]", again)       # never the last run's stage

    def test_size_follows_the_filters_and_counts_a_date_subquery_once(self):
        import tempfile
        from kit import settle
        base = ("SELECT business_line, as_of_date, SUM(amount) FROM usage_limits WHERE partition_key = 'FY2025' "
                "AND resource = 'RWA' AND scenario = 'USED' AND version = 'CLOSED' AND method = 'BOOKED' ")
        two_dates = ("AND (as_of_date = '2025-12-30' OR as_of_date = (SELECT MAX(as_of_date) FROM usage_limits "
                     "WHERE partition_key = 'FY2025' AND resource = 'RWA' AND version = 'CLOSED')) ")
        from kit import profile
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            unsized = base + "AND division = 'Global Markets' GROUP BY business_line, as_of_date"
            self.assertIn("profile the dataset first", " ".join(settle.size_problems(unsized, state)))  # no guess
            profile.read("usage_limits", state)
            ok = base + "AND division = 'Global Markets' " + two_dates + "GROUP BY business_line, as_of_date"
            self.assertEqual(settle.size_problems(ok, state), [])         # 20 business lines x 2 dates at most
            whole = base.replace("SELECT business_line,", "SELECT product_id, location, component_code,") + \
                "GROUP BY product_id, location, component_code, as_of_date"
            self.assertIn("would return about", " ".join(settle.size_problems(whole, state)))   # full granularity

    def test_a_new_request_drops_the_last_ones_open_names(self):
        api.start("RWA of Zorbex", extra_names=["Zorbex"])
        self.assertIn("Zorbex", api.card([]))
        said = api.start(self.REQUEST)
        self.assertIn("is closed. If this conversation already worked on that analysis", said)
        self.assertNotIn("Zorbex", said.split("Names in the request:")[1])
        script = Path(api.new("Markets")["script"]).read_text(encoding="utf-8")
        self.assertNotIn("Zorbex", script)                              # the old word never reaches this script
        self.assertIn("Markets → division = Global Markets", script)

    def test_each_step_moves_the_card(self):
        api.start(self.REQUEST)
        out = api.new("RWA by business line")
        self.assertIn("[Workflow 2/3 · Query]", api.card([]))
        self.assertIn("script written, not checked yet", api.card([]))
        Path(out["script"]).write_text("broken(", encoding="utf-8")
        api.check(out["script"])
        self.assertIn("check failed", api.card([]))

    def test_new_from_the_command_line_needs_a_session(self):
        import contextlib, io
        from kit import cli
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            self.assertEqual(cli.main(["new", "No session"]), 2)
        self.assertIn("kit.py start", errors.getvalue().replace("python -m kit", "kit.py"))

    def test_an_empty_folder_sets_itself_up_on_the_first_start(self):
        import os, subprocess, sys, tempfile
        with tempfile.TemporaryDirectory() as wf, tempfile.TemporaryDirectory() as folder:
            rule = hosts.install("cline", wf).read_text(encoding="utf-8")
            self.assertIn("kit_here.py", rule)
            self.assertIn("has no `kit.py` yet", rule)
            with self.assertRaisesRegex(ValueError, "kit init"):
                hosts.install("claude")                             # no global rules folder: kit init per folder
            out = subprocess.run([sys.executable, "-B", str(hosts.KIT_ROOT / "kit_here.py"), "--python",
                                  sys.executable, "start", self.REQUEST], cwd=folder, capture_output=True, text=True,
                                 env=dict(os.environ))
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("Set up this folder for the analysis kit", out.stdout)
            self.assertIn("SESSION ", out.stdout)
            for rel in ("kit.py", ".clinerules/00-kit.md"):
                self.assertTrue((Path(folder) / rel).is_file(), rel)


class Profile(ScriptTestCase):
    """`kit profile`: the shape of a dataset from its small views; the fact table only when the analyst allows a scan."""

    def test_the_profile_reads_small_views_never_the_facts(self):
        from kit import profile
        queries = profile.build("usage_limits")
        self.assertIn("FROM usage_limits_dims", queries["levels"])
        self.assertIn("FROM usage_limits_dates", queries["dates"])
        self.assertNotIn("FROM usage_limits ", " ".join(queries.values()) + " ")
        self.assertNotIn("amount", " ".join(queries.values()))
        said = api.profile("usage_limits")
        self.assertIn("division 4 > business_line 11", said)
        self.assertIn("| RWA | USED | CLOSED | BOOKED | 2025-04-01 | 2026-03-26 |", said)   # the latest CLOSED date

    def test_no_view_means_no_scan_unless_allowed(self):
        from kit import profile
        views = profile.build("credit_exposures")                        # a dictionary view, no dates view:
        self.assertIn("FROM credit_exposures_dims", views["levels"])
        self.assertNotIn("dates", views)                                  # the dates are not read from the facts
        self.assertIn("--scan", api.profile("credit_exposures"))
        scanned = profile.build("credit_exposures", scan=True)
        self.assertIn("FROM credit_exposures WHERE partition_key = 'FY2025'", scanned["dates"])   # within its partition
        self.assertIn("by scanning credit_exposures", api.profile("credit_exposures", scan=True))

    def test_small_dictionaries_are_cached_and_answer_names_without_a_query(self):
        from kit import profile
        calls, real = [], runner.send
        q = "Compare the FX book RWA with VaR of the FX desks"
        said = api.start(q, profile=True)                                   # one approval: profiles and dictionaries
        self.assertIsNotNone(profile.dictionary(api.state_dir(), "desk_risk"))
        self.assertIn("FX (usage_limits.business_line, a block of 2 product)", said)   # the same word,
        self.assertIn("FX (desk_risk.risk_class, a block of 8 desk_code)", said)        # two dictionaries: ask
        self.assertIn("no lookup is needed", said)
        runner.send = lambda sql, path, *a, **k: (calls.append(sql), real(sql, path, *a, **k))[1]
        try:
            api.lookup("desk_risk", "risk_class", ["FX"])                  # answered from the cache
            api.start(q, lookups=["usage_limits.product=loans"])
        finally:
            runner.send = real
        self.assertEqual(calls, [])                                         # not one query sent

    def test_a_max_date_subquery_is_refused_where_the_profile_has_the_date(self):
        from kit import settle
        sql = ("SELECT division, SUM(amount) FROM usage_limits WHERE partition_key = 'FY2025' AND as_of_date = "
               "(SELECT MAX(as_of_date) FROM usage_limits WHERE partition_key = 'FY2025') GROUP BY division")
        self.assertIn("MAX(as_of_date) on usage_limits scans the table", " ".join(settle.scan_problems(sql)))
        self.assertEqual(settle.scan_problems("SELECT MAX(as_of_date) FROM desk_risk"), [])   # no dates view

    def test_start_shows_the_profile_once_read(self):
        said = api.start("RWA of Markets by business line, latest vs FY2025Q3 end")
        self.assertIn("### Profile usage_limits", said)                  # read in setUp, shown without a query


DAY = "partition_key = 'FY2025' AND as_of_date = '2026-03-26' AND scenario = 'USED' AND resource = 'RWA'"
BOOKS = f"SELECT product, COUNT(*) AS n FROM usage_limits WHERE {FILTERS} AND as_of_date = '2026-03-26' GROUP BY product"


class Look(ScriptTestCase):
    """Looking around while a name is vague: loose matching in what is saved, and the agent's own queries."""

    def test_find_matches_loosely_in_saved_dictionaries_and_sends_nothing(self):
        said, queries = self.sent(lambda: api.find(["prime finance", "zorbex"]))
        self.assertEqual(queries, [])
        self.assertIn("| Financing | usage_limits.business_line |", said)
        self.assertIn("Nothing is close to zorbex", said)
        self.assertIn("- usage_limits.division (4): Corporate & Investment Banking; Global Markets", said)
        self.assertIn('kit.py query "SELECT', said)

    def test_names_an_approved_query_brought_back_are_known(self):
        from kit import settle
        self.assertNotIn("Term Loans X", str(query.saved_names(api.state_dir())))
        api.propose(BOOKS)
        self.assertIn(("usage_limits", "product"), [(d, c) for d, c, *_ in query.saved_names(api.state_dir())])
        (api.state_dir() / "profiles" / "usage_limits__dictionary.csv").unlink()
        known = settle.known_values(api.state_dir(), None)
        self.assertIn("FX Forwards", known[("usage_limits", "product")])
        renamed = BOOKS.replace("SELECT product,", "SELECT product AS location,")      # another column's values: not names
        self.assertEqual(query._names(renamed), ("usage_limits", []))

    def test_a_lower_case_name_is_not_dropped_in_silence(self):
        said = api.start("How much RWA is in the prime finance book?", profile=True)
        self.assertIn("prime finance → ? NOT FOUND", said)
        self.assertIn("Financing (usage_limits.business_line)", said)
        self.assertIn("kit.py find", said[said.index("OPEN NAMES"):])
        from kit import brief
        for plain in ("How has Markets RWA moved lately by business line?", "Which counterparty drove the biggest product change?"):
            self.assertEqual(brief._before_a_kind(plain), [])


class Yes(ScriptTestCase):
    """No query leaves without the analyst's yes to that exact SQL, on a source without a sign-in too."""
    ASKS = True

    def test_nothing_is_sent_until_the_yes(self):
        for ask in (lambda: api.propose(BOOKS)["report"], lambda: api.profile("usage_limits", True),
                    lambda: api.lookup("usage_limits", "division", [], True),
                    lambda: api.brief("RWA", lookups=["credit_exposures.approach"]), lambda: api.profile("credit_exposures", scan=True),
                    lambda: api.start("Compare the FX book RWA with VaR of the FX desks", profile=True)):
            said, queries = self.sent(ask)
            self.assertEqual(queries, [])
            message = said.split(gate.RULE + "\n**[Workflow")[1]
            self.assertIn("```sql\nSELECT", message)
            self.assertIn("reply `yes`", message)
            shown = re.findall(r"```sql\n(.*?)\n```", message, re.DOTALL)
            code = re.findall(r"run --plan (\w+)", said)[-1]
            sent = self.sent(lambda: api.approved(code))[1]
            self.assertTrue(sent)
            self.assertLessEqual(set(sent), set(shown))                        # exactly what was shown, nothing else

    def test_a_yes_works_once_and_lapses(self):
        code = re.findall(r"run --plan (\w+)", api.propose(BOOKS)["report"])[-1]
        self.assertIn("| FX Forwards |", api.approved(code)["report"])
        with self.assertRaisesRegex(ValueError, "Nothing was sent"):
            api.approved(code)
        self.assertIn("QUERY RESULT", api.propose(BOOKS)["report"])               # today's result: nothing to send
        other = BOOKS.replace("product", "division")
        code = re.findall(r"run --plan (\w+)", api.propose(other)["report"])[-1]
        with mock.patch.object(approval, "VALID_S", -1), self.assertRaises(ValueError):
            api.approved(code)
        with self.assertRaises(gate.Waits):                                    # the gate is shut again after a run
            gate.send(BOOKS.replace("product", "location"), api.state_dir() / "x.csv")

    def test_the_analyst_is_told_what_the_kit_cannot_judge(self):
        notes = lambda sql: " ".join(query.notes(sql))
        self.assertEqual(query.notes(BOOKS), [])
        self.assertIn("may show amounts", notes(BOOKS.replace("COUNT(*)", "SUM(amount)")))
        self.assertIn("whole rows", notes(f"SELECT * FROM usage_limits WHERE {FILTERS}"))
        self.assertIn("No fixed range on as_of_date", notes(BOOKS.replace("AND as_of_date = '2026-03-26'", "")))
        self.assertIn("covers 360 days", notes(BOOKS.replace("as_of_date = '2026-03-26'", "as_of_date BETWEEN DATE '2025-04-01' AND DATE '2026-03-26'")))
        self.assertIn("does not describe: fiscal_quarterx", notes(BOOKS.replace("product", "fiscal_quarterx")))
        self.assertIn("ODD_ONE", notes(BOOKS.replace("COUNT(*)", "odd_one(product)")))

    def test_a_query_that_is_not_one_plain_select_is_refused(self):
        for bad in ("DELETE FROM usage_limits", "SELECT 1; SELECT 2", "SELECT * FROM secret", "SELECT a FROM read_csv('x')",
                    BOOKS.replace("FROM usage_limits", "FROM usage_limits, read_csv('x')"), "SELECT (((", ""):
            out = api.propose(bad)
            self.assertFalse(out["ok"], bad)
            self.assertIn("Nothing was sent", out["report"])

    def test_the_command_line_takes_a_query_or_a_script(self):
        from kit import commands
        self.assertEqual(commands._sql(" select 1"), " select 1")
        self.assertIsNone(commands._sql("runs/x/analysis.py"))
        path = config.SANDBOX_DIR / "q.sql"
        path.write_text(BOOKS, encoding="utf-8")
        self.assertEqual(commands._sql(str(path)), BOOKS)


class RequiredFilters(ScriptTestCase):
    """The data specification's required filters hold for every query, the kit's own and the agent's: a missing one is asked
    for, never left out, matched with itself or split by."""

    def spec(self, name: str, **fields):
        """The dataset's file as if it said something else (the files are read again on every call)."""
        from agent import connectors
        real = connectors.enabled

        def changed():
            found = real()
            for conn in found.values():
                if name in conn.datasets:
                    vars(conn.datasets[name]).update(fields)
            return found
        patch = mock.patch.object(connectors, "enabled", changed)
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_query_of_the_agents_needs_every_required_filter(self):
        said, queries = self.sent(lambda: api.propose(BOOKS.replace(" AND scenario = 'USED'", ""))["report"])
        self.assertIn("NEEDS A FILTER", said)
        self.assertIn("usage_limits needs a filter on scenario", said)
        self.assertIn("scenario: ALLOC, USED", said)                            # what the analyst can choose from
        self.assertEqual(queries, [])

    def test_a_scan_and_a_lookup_ask_too(self):
        from kit import lookup, profile
        self.spec("credit_exposures", defaults="partition_key = 'FY2025'", dictionary="")
        for call in (lambda: api.profile("credit_exposures", scan=True), lambda: api.lookup("credit_exposures", "approach", [])):
            said, queries = self.sent(call)
            self.assertIn("requires a filter on entity", said)
            self.assertEqual(queries, [])
        where = ["entity=DemoBank Group"]
        for q in [*profile.build("credit_exposures", True, where).values(), lookup.build("credit_exposures", "approach", where)[0]]:
            self.assertIn("WHERE partition_key = 'FY2025' AND entity = 'DemoBank Group'", q)
            self.assertNotIn("GROUP BY entity", q)
        self.assertIn("within its required filters", api.profile("credit_exposures", scan=True, where=where))
        self.assertIn("CRD_STD", api.lookup("credit_exposures", "approach", [], where=where))

    def test_a_small_views_own_required_filter_holds(self):
        self.spec("usage_limits_dates", required=[["partition_key"]])
        said, queries = self.sent(lambda: api.profile("usage_limits", refresh=True))
        self.assertIn("usage_limits_dates requires a filter on partition_key", said)
        self.assertEqual(queries, [])
        self.spec("usage_limits_dates", defaults="partition_key = 'FY2025'")
        self.assertIn("FROM usage_limits_dates WHERE partition_key = 'FY2025'", " ".join(self.sent(lambda: api.profile("usage_limits", refresh=True))[1]))

    def test_a_planned_query_cannot_get_round_a_filter(self):
        for dodge in ("partition_key = partition_key", "(partition_key = 'FY2025' OR 1 = 1)", "partition_key <> 'x'",
                      "NOT partition_key = 'x'"):
            text = GOOD.replace("partition_key = 'FY2025'", dodge)
            self.assertNotEqual(text, GOOD)
            out = api.check(str(self.script(text)))
            self.assertFalse(out["ok"], dodge)
            self.assertIn("usage_limits needs a filter on partition_key", out["report"])


class RunDeviations(ScriptTestCase):
    """What two Cline runs of the same question tripped on, caught where it is cheap."""

    def test_a_dataset_as_source_is_refused_by_the_check(self):
        wrong = GOOD.replace('source="sample_lake"', 'source="usage_limits"')
        self.assertNotEqual(wrong, GOOD)
        out = api.check(str(self.script(wrong)))
        self.assertFalse(out["ok"])
        self.assertIn("the connector, not the dataset", out["report"])   # before the analyst approves a run

    def test_a_run_with_tables_but_no_chart_says_how_to_add_one(self):
        path = self.script(GOOD)
        out = api.run(str(path), api.check(str(path))["code"])
        self.assertEqual(out["status"], "answered", out["report"])
        self.assertIn("No chart on the page", out["report"])             # the agent learns page.json when it matters
        self.assertIn("Never draw a chart yourself", out["report"])
        self.assertIn("No chart on the page", api.page(str(path)))

    def test_numbers_without_a_format_read_as_an_analyst_writes_them(self):
        text, _ = fill("total {t}, change {c}, count {n}, flag {f}", {"t": 245463.0, "c": 1043.567, "n": 12, "f": True})
        self.assertEqual(text, "total 245,463, change 1,043.57, count 12, flag True")   # never 245463.0

    def test_a_pie_without_y_draws_the_amounts(self):
        import pandas as pd
        from kit import charts
        table = pd.DataFrame({"division": ["a", "b"], "rwa": [3.0, 1.0], "share_pct": [75.0, 25.0]})
        _, kind, _, series, _ = charts.prepare({"table": "t", "kind": "pie", "x": "division"}, {"t": table})
        self.assertEqual(list(series), ["rwa"])                        # the first number column, not an error

    def test_a_request_starting_with_a_verb_has_no_open_name(self):
        from kit import brief
        self.assertNotIn("Extract", brief.request_names("Extract daily RWA by product for FY2025", None))
        self.assertIn("Markets", brief.request_names("Markets RWA by product", None))    # a real name stays

    def test_a_date_range_is_sized_from_the_profile(self):
        from kit import profile, settle
        prof = profile.cached(api.state_dir(), "usage_limits")
        self.assertEqual(profile.date_count(prof), 244)                          # the most dates of any split
        self.assertLess(profile.date_count(prof, "2026-01-01"), 70)              # a quarter, not the year
        sql = ("SELECT product_id, location, as_of_date, SUM(amount) FROM usage_limits WHERE partition_key = "
               "'FY2025' AND as_of_date >= '2026-01-01' GROUP BY product_id, location, as_of_date")
        self.assertEqual(settle.size_problems(sql, api.state_dir()), [])

    def test_a_large_extract_shows_200_rows_and_links_the_full_csv(self):
        text = (GOOD.split("# %% Step 1")[0] + '# %% Step 1: extract\ndetail = run_sql("""SELECT product_id, '
                'location, as_of_date, SUM(amount) AS rwa FROM usage_limits WHERE partition_key = \'FY2025\' AND '
                "entity = 'DemoBank Group' AND rule = 'JFSA B3' AND currency = 'JPY' AND version = 'CLOSED' AND "
                "method = 'BOOKED' AND scenario = 'USED' AND resource = 'RWA' GROUP BY product_id, location, "
                'as_of_date""", source="sample_lake")\nrows = len(detail)\n# %% Answer\nanswer("Extracted {rows} '
                'rows.", tables={"Detail": detail})\n')
        path = self.script(text)
        out = api.run(str(path), api.check(str(path))["code"])
        self.assertEqual(out["status"], "answered", out["report"])
        self.assertIn("Extracted 11,568 rows.", out["report"])
        page = (path.parent / "answer.html").read_text(encoding="utf-8")
        self.assertIn("First 200 of 11,568 rows shown", page)
        self.assertIn('<a href="results/answer_1_detail.csv">', page)            # the full table, one click away

    def test_a_large_extract_needs_the_analysts_declared_approval(self):
        from kit import settle
        f = ("partition_key = 'FY2025' AND entity = 'DemoBank Group' AND rule = 'JFSA B3' AND currency = 'JPY' AND "
             "version = 'CLOSED' AND method = 'BOOKED' AND scenario = 'USED' AND resource = 'RWA'")
        body = (GOOD.split("# %% Step 1")[0] + '# %% Step 1: extract\ndetail = run_sql("""SELECT product_id, '
                f'location, component_code, as_of_date, SUM(amount) AS rwa FROM usage_limits WHERE {f} GROUP BY '
                'product_id, location, component_code, as_of_date""", source="sample_lake")\nrows = len(detail)\n'
                '# %% Answer\nanswer("Extracted {rows} rows.", tables={"Detail": detail})\n')
        out = api.check(str(self.script(body)))
        self.assertFalse(out["ok"])                                       # combinations in use x a year: > 50,000
        self.assertIn("combinations in use", out["report"])
        self.assertIn("Large extract: up to", out["report"])              # says how, after asking the analyst
        declared = body.replace('(synthetic data)."""', '(synthetic data).\nLarge extract: up to 70,000 rows (component detail for Excel)\n"""', 1)
        path = self.script(declared)
        out = api.check(str(path))
        self.assertTrue(out["ok"], out["report"])
        self.assertIn("**Large extract: up to 70,000 rows** (component detail for Excel)", out["report"])
        too_big = body.replace('(synthetic data)."""', '(synthetic data).\nLarge extract: up to 2,000,000 rows (all of it)\n"""', 1)
        self.assertIn("ceiling of 1,000,000", api.check(str(self.script(too_big)))["report"])
        self.assertEqual(settle.extract_limit("x = 1")[0], settle.MAX_ROWS)

    def test_a_declared_extract_asks_for_about_what_it_needs(self):
        from kit import settle
        self.assertIn("declare `Large extract: up to 65,000 rows (detail)`",
                      " ".join(settle.extract_fit(600_000, "detail", [64_106])))
        self.assertEqual(settle.extract_fit(100_000, "detail", [64_106]), [])            # within twice: fine
        self.assertIn("remove the `Large extract:` line", " ".join(settle.extract_fit(70_000, "detail", [9_900])))

    def test_every_answered_run_writes_an_excel_workbook(self):
        import openpyxl
        path = self.script(GOOD)
        out = api.run(str(path), api.check(str(path))["code"])
        book = path.parent / "answer.xlsx"
        self.assertTrue(book.is_file())
        self.assertIn("For Excel: answer.xlsx in the same folder", out["report"])                     # the answer message says so
        wb = openpyxl.load_workbook(book)
        self.assertEqual(wb.sheetnames, ["About", "Change by division"])
        self.assertEqual(wb["About"]["A1"].value, "Answer")
        self.assertIsInstance(wb["Change by division"]["B2"].value, (int, float))        # numbers stay numbers
        self.assertIn('href="answer.xlsx"', (path.parent / "answer.html").read_text(encoding="utf-8"))
        broken = self.script(GOOD.replace("compare.columns", "compare.nope"))            # a failed run leaves none
        self.assertFalse((broken.parent / "answer.xlsx").exists())

    def test_a_profile_from_an_older_kit_is_read_again(self):
        import json as _json
        from kit import profile
        path = api.state_dir() / "profiles" / "usage_limits.json"
        prof = _json.loads(path.read_text(encoding="utf-8"))
        prof.pop("v")
        path.write_text(_json.dumps(prof), encoding="utf-8")
        self.assertIsNone(profile.cached(api.state_dir(), "usage_limits"))              # stale: may lack a count

    def test_a_blurry_request_gets_its_real_names_and_no_noise(self):
        from kit import brief
        words = brief.request_names("How are the markets books doing lately in Asia vs last quarter? flash is fine. "
                                    "Also look at loans, the FX stuff and Zorbex, for Excel", None)
        self.assertEqual(sorted(words), sorted(["Asia", "FX", "Zorbex", "Markets", "flash", "loans"]))
        self.assertEqual(brief.request_names("RWA of Markets by business line", None), ["RWA", "Markets"])
        said = api.start("How are the markets books doing lately in Asia vs last quarter? flash is fine. Also look "
                         "at loans, the FX stuff and Zorbex")              # a skill names usage_limits
        self.assertIn("- loans → ? ASK: Term Loans (usage_limits.product); SME Loans (usage_limits.product)", said)
        self.assertIn("- FX → business_line = FX (exact: all 2 product values, FX Forwards, FX Options)", said)
        self.assertIn("no lookup is needed", said)                     # the cached dictionary answered
        self.assertNotIn("(desk_risk)", said.split("Names in the request:")[1].split("###")[0])   # this request's data


class Gates(ScriptTestCase):
    """Names settled before the query, checked by the kit: known values (A), no open words (B), no whole-table pulls
    at full granularity (C)."""
    DOC = '"""RWA by division, FY2025Q3 end vs latest (synthetic data)."""'

    def with_filter(self, where: str, doc: str | None = None) -> Path:
        text = GOOD.replace("GROUP BY as_of_date, division", f"AND {where}\nGROUP BY as_of_date, division")
        return self.script(text.replace(self.DOC, doc) if doc else text)

    def test_a_made_up_name_is_refused(self):
        out = api.check(str(self.with_filter("division = 'Markets'")))
        self.assertFalse(out["ok"])
        self.assertIn("division = 'Markets' is not a division the kit has seen in usage_limits", out["report"])
        self.assertIn("kit.py lookup usage_limits division", out["report"])
        out = api.check(str(self.with_filter("division = 'global markets'")))
        self.assertIn("The data writes it 'Global Markets'", out["report"])
        self.assertTrue(api.check(str(self.with_filter("division = 'Global Markets'")))["ok"])   # glossary knows it
        api.lookup("usage_limits", "product", [])                                     # a lookup teaches the kit
        self.assertTrue(api.check(str(self.with_filter("product IN ('FX Forwards', 'FX Options')")))["ok"])

    def test_an_open_word_blocks_the_check_until_settled(self):
        api.find(["loans"])                                                           # ASK: two products
        out = api.check(str(self.script(GOOD)))
        self.assertFalse(out["ok"])
        self.assertIn("'loans' was looked up (ASK) but the script's docstring has no line", out["report"])
        doc = '"""RWA by division (synthetic data).\nNames:\n- loans → ? (ASK: SME Loans; Term Loans)\n"""'
        out = api.check(str(self.with_filter("division = 'Global Markets'", doc)))
        self.assertIn("'loans' is still open", out["report"])
        settled = doc.replace("→ ? (ASK: SME Loans; Term Loans)", "→ dropped: the analyst meant the division only")
        path = self.with_filter("division = 'Global Markets'", settled)
        out = api.check(str(path))
        self.assertTrue(out["ok"])
        self.assertIn("Your words, as the data names them", out["report"])
        self.assertTrue(api.check(str(self.script(GOOD)))["ok"])                     # answered: no longer pending

    def test_the_agents_own_words_for_a_vague_name_are_not_the_analysts(self):
        from kit import settle
        api.start("RWA of the zorbex book")
        api.find(["zorbex", "quuxfund"])
        self.assertEqual([w["term"] for w in settle.pending(api.state_dir())], ["RWA", "zorbex"])

    def test_new_writes_the_words_into_the_script(self):
        api.find(["Markets", "loans"])
        text = Path(api.new("Words")["script"]).read_text(encoding="utf-8")
        self.assertIn("- Markets → division = Global Markets (glossary)", text)
        self.assertIn("- loans → ? (ASK: ", text)

    def test_whole_table_pulls_are_refused(self):
        star = GOOD.replace("SELECT as_of_date, division, SUM(amount) AS rwa", "SELECT *").replace(
            "GROUP BY as_of_date, division", "")
        self.assertIn("SELECT * on usage_limits", api.check(str(self.script(star)))["report"])
        fine = GOOD.replace("division, SUM", "product_id, location, SUM").replace(
            "GROUP BY as_of_date, division", "GROUP BY as_of_date, product_id, location").replace(
            "as_of_date IN ('2025-09-30', '2026-03-26')", "as_of_date >= '2025-04-01'")
        out = api.check(str(self.script(fine)))
        self.assertTrue(out["ok"], out["report"])        # sized from the profile: 16 products x 6 places x 244 dates
        raw = fine.replace("SUM(amount) AS rwa", "component_code, amount").replace(
            "GROUP BY as_of_date, product_id, location", "")
        out = api.check(str(self.script(raw)))
        self.assertIn("would return about", out["report"])
        self.assertIn("full granularity", out["report"])
        self.assertTrue(api.check(str(self.script(GOOD)))["ok"])                     # two dates by division: fine


class OneQuery(ScriptTestCase):
    """The short path: `query "SELECT ..." --answer "<title>"`, one yes, and the answer with its page."""
    SQL = (f"SELECT business_line, SUM(amount) AS rwa FROM usage_limits WHERE {FILTERS} AND division = 'Global Markets' "
           "AND as_of_date = '2026-03-26' GROUP BY business_line ORDER BY rwa DESC")
    TITLE = "RWA of Global Markets by business line, 2026-03-26 (JPY m)"

    def test_one_query_one_yes_and_the_answer(self):
        api.start("RWA of Markets by business line at the latest date")
        out = api.ask(self.SQL, self.TITLE)
        self.assertTrue(out["ok"], out["report"])
        message = out["report"].split(api.RULE)[1]
        self.assertIn(self.SQL, message)
        self.assertIn("- Markets → division = Global Markets", message)
        self.assertIn("- **Selects:** ", message)                       # the filters, read from the SQL itself
        self.assertIn("division = 'Global Markets'; as_of_date = '2026-03-26'", message)
        self.assertRegex(message, r"\*\*Usual filters:\*\* .*partition_key = 'FY2025'")
        self.assertIn(f"run --plan {out['code']}", out["report"])
        done = api.approved(out["code"])                                # no script to name
        self.assertEqual(done["status"], "answered", done["report"])
        self.assertRegex(done["report"], r"\n- Rates: \d{2},\d{3}\n")   # the figures come from the kit, in the chat
        self.assertNotIn("Cells:", done["report"])
        folder = Path(done["record"]["folder"]) if "folder" in done["record"] else next(api.runs_dir().glob("*rwa_of_global*"))
        for name in ("analysis.py", "answer.html", "answer.xlsx", "analysis_standalone.py"):
            self.assertTrue((folder / name).is_file(), name)
        with self.assertRaises(ValueError):
            api.approved("000000")

    def test_an_open_name_needs_the_analysts_choice(self):
        api.start("RWA of loans by business line", extra_names=["loans"])
        out = api.ask(self.SQL, "Loans")
        self.assertFalse(out["ok"])
        self.assertIn("'loans' (ASK", out["report"])
        self.assertIn("--name", out["report"])
        self.assertEqual(list(api.runs_dir().glob("*loans")), [])            # a refused query leaves no folder
        with self.assertRaisesRegex(ValueError, "--name"):
            api.ask(self.SQL, "Loans", ["loans"])
        sql = self.SQL.replace("division = 'Global Markets'", "product = 'Term Loans'")
        out = api.ask(sql, "Loans", ["loans = product = Term Loans"])
        self.assertTrue(out["ok"], out["report"])
        self.assertIn("- loans → product = Term Loans (the analyst's choice)", out["report"])

    def test_a_name_the_kit_settled_is_never_called_the_analysts_choice(self):
        api.start("RWA of Markets by business line", extra_names=["loans"])
        for settled in ("Markets", "division = Global Markets"):
            out = api.ask(self.SQL.replace("division = 'Global Markets'", "product = 'Term Loans'"), "Loans",
                          [f"Markets = {settled}", "the lending book = Term Loans"])
            self.assertTrue(out["ok"], out["report"])                        # "loans" offered Term Loans: settled with it
            self.assertNotIn("- Markets → " + settled + " (the analyst's choice)", out["report"])
            self.assertIn("- the lending book → Term Loans (the analyst's choice)", out["report"])

    def test_a_bad_query_is_refused_before_it_is_shown(self):
        api.start("RWA of Markets by business line")
        for sql, word in ((self.SQL.replace("division = 'Global Markets'", "division LIKE '%Markets'"), "LIKE"),
                          (self.SQL.replace("partition_key = 'FY2025' AND ", ""), "partition_key"),
                          (self.SQL.replace("Global Markets", "Zorbex"), "Zorbex"), ("DROP TABLE usage_limits", "SELECT")):
            with self.subTest(word):
                out = api.ask(sql, "Bad")
                self.assertFalse(out["ok"])
                self.assertIn(word, out["report"])
                self.assertIn("Nothing was sent", out["report"].replace("Nothing ran", "Nothing was sent"))

    def test_the_last_thing_shown_is_what_a_yes_runs(self):
        api.start("RWA of Markets by business line")
        answer = api.ask(self.SQL, self.TITLE)
        title = 'He said "RWA" {x} \\ '                                  # quotes, braces and a backslash stay text
        other = api.ask(self.SQL.replace("2026-03-26", "2025-12-30"), title)
        self.assertTrue(other["ok"], other["report"])
        with self.assertRaises(ValueError):
            api.approved(answer["code"])                                # the older message no longer counts
        done = api.approved(other["code"])
        self.assertEqual(done["status"], "answered")
        self.assertIn('He said "RWA" (x)', done["report"])

    def test_figures_read_as_an_analyst_writes_them(self):
        import pandas as pd
        self.assertEqual(runner._figures(pd.Series([33040, 4200])), ["33,040", "4,200"])
        self.assertEqual(runner._figures(pd.Series([2024, 2025])), ["2024", "2025"])
        self.assertEqual(runner._figures(pd.Series([4200])), ["4,200"])
        self.assertEqual(runner._figures(pd.Series([12345], name="counterparty_id")), ["12345"])
        self.assertEqual(runner._figures(pd.Series([0.03456, None])), ["0.03456", "(none)"])
        self.assertEqual(runner._figures(pd.Series(["Rates"])), ["Rates"])


class StepByStep(ScriptTestCase):
    """One step at a time: run the written steps, read the result, write the next; earlier steps replay from their
    saved results (nothing sent again), so the script stays whole for the final run and the shared copy."""
    STEP1 = GOOD.split("# %% Step 2")[0]
    STEP2 = "# %% Step 2" + GOOD.split("# %% Step 2")[1].split("# %% Answer")[0]

    def stage(self, path: Path, step2: bool, answer: bool) -> dict:
        text = (self.STEP1 + (self.STEP2 if step2 else "# %% Step 2: change by division\n# (after step 1's result)\n\n")
                + ("# %% Answer" + GOOD.split("# %% Answer")[1] if answer else "# %% Answer\n# answer(...)\n"))
        path.write_text(text, encoding="utf-8")
        checked = api.check(str(path))
        self.assertTrue(checked["ok"], checked["report"])
        return {**api.run(str(path), checked["code"]), "check": checked}

    def test_a_long_skill_does_not_become_a_script_of_empty_cells(self):
        """A skill with 6 steps and 132 sub-points gave 138 cells, which the check would not let the agent remove."""
        from agent import skills
        folder, keep = Path(self._tmp) / "skills", config.SKILLS_DIR
        folder.mkdir()
        head = "---\nname: {}\ndescription: d\n---\n## Steps\n"
        (folder / "points.md").write_text(head.format("points") + "".join(
            f"{i}. Main step {i}\n" + "".join(f"   - point {i}.{n}\n" for n in range(22)) for i in range(1, 7)), encoding="utf-8")
        (folder / "long.md").write_text(head.format("long") + "".join(f"{i}. Do {i}\n" for i in range(1, 139)), encoding="utf-8")
        config.SKILLS_DIR = folder
        try:
            self.assertEqual(len(skills.get_skill("points").steps), 6)
            for name in ("points", "long"):
                api.start(f"RWA with the {name} skill", skill=name)
                text = Path(api.new(name)["script"]).read_text(encoding="utf-8")
                self.assertEqual(text.count("# %% Step"), 1)
            self.assertIn("point 6.21", api.describe("points"))
        finally:
            config.SKILLS_DIR = keep

    def test_run_one_step_then_the_next_without_sending_it_again(self):
        from kit import runner
        sent, real = [], runner.send
        runner.send = lambda sql, path, *a, **k: (sent.append(sql), real(sql, path, *a, **k))[1]
        try:
            path = Path(api.new("Step by step")["script"])
            first = self.stage(path, step2=False, answer=False)
            self.assertEqual(first["status"], "ran", first["report"])
            self.assertIn("Step 2 has no code yet", first["check"]["report"])
            self.assertIn("STEP BY STEP", first["report"])
            self.assertIn("write Step 2: change by division", first["report"])
            self.assertEqual(len(sent), 1)

            second = self.stage(path, step2=True, answer=False)
            self.assertEqual(len(sent), 1)                                     # step 1 replayed: nothing sent
            self.assertIn("1 earlier result reused", second["check"]["report"])
            self.assertIn("unchanged since the last run", second["report"])
            self.assertIn("saved result of run 1, not sent again", second["report"])
            self.assertIn("Write the Answer cell", second["report"])

            final = self.stage(path, step2=True, answer=True)
            self.assertEqual(final["status"], "answered", final["report"])
            self.assertEqual(len(sent), 1)
            self.assertTrue((path.parent / "analysis_standalone.py").is_file())   # the whole script, shareable

            api.check(str(path))
            fresh = api.run(str(path), api.check(str(path))["code"], fresh=True)
            self.assertEqual(len(sent), 2)                                     # --fresh: sent again
            self.assertNotIn("not sent again", fresh["report"])
        finally:
            runner.send = real

    def test_steps_are_written_in_order(self):
        gap = GOOD.replace("both = run_sql(", "# waits\nboth_later = None and run_sql(").split("# %% Step 1")[0] + \
            "# %% Step 1: RWA by division on both dates\n# waits\n\n" + self.STEP2 + "# %% Answer\n# later\n"
        out = api.check(str(self.script(gap)))
        self.assertFalse(out["ok"])
        self.assertIn("Step 1 (line", out["report"])
        self.assertIn("has no code but a later cell does", out["report"])


class Broker(ScriptTestCase):
    def start(self):
        import threading
        from unittest import mock
        self.handled = []
        real = broker.handle
        self.patch = mock.patch.object(broker, "handle", lambda req, runs, *more: self.handled.append(req) or real(req, runs, *more))
        self.patch.start()
        thread = threading.Thread(target=broker.serve, args=(api.state_dir(), api.runs_dir()),
                                  kwargs={"ask": lambda _: "u", "ask_secret": lambda _: "p"}, daemon=True)
        thread.start()
        for _ in range(100):
            if broker.address_file(api.state_dir()).is_file():
                break
            thread.join(0.05)
        self.addCleanup(lambda: (broker.send(api.state_dir(), {"op": "stop"}), thread.join(5), self.patch.stop()))

    def test_queries_go_through_a_running_broker(self):
        self.start()
        path = self.script(GOOD)
        record = runner.run(path)
        self.assertEqual(record["status"], "answered", runner.report(record))
        self.assertEqual(len(self.handled), 1)
        self.assertTrue((path.parent / record["queries"][0]["path"]).is_file())
        self.assertEqual(oct(broker.address_file(api.state_dir()).stat().st_mode & 0o777), "0o600")

    def test_broker_writes_only_into_runs(self):
        out = broker.handle({"sql": TWO_DATES, "path": str(config.SANDBOX_DIR / "elsewhere.csv")}, api.runs_dir())
        self.assertFalse(out["ok"])
        out = broker.handle({"sql": "DELETE FROM usage_limits", "path": str(api.runs_dir() / "x" / "a.csv")},
                            api.runs_dir())
        self.assertFalse(out["ok"])

    def test_lookups_and_profiles_go_through_the_broker(self):
        """`kit lookup` and `kit profile` save into .kit/lookups and .kit/profiles: a source that needs a sign-in
        must reach them through the broker too, but never .kit/ itself, which holds the broker's key."""
        state = api.state_dir()
        for sub in broker.CACHES:
            (state / sub).mkdir(parents=True, exist_ok=True)
            out = broker.handle({"sql": TWO_DATES, "path": str(state / sub / "q.csv")}, api.runs_dir(), None, state)
            self.assertTrue(out["ok"], out)
        out = broker.handle({"sql": TWO_DATES, "path": str(state / "broker.csv")}, api.runs_dir(), None, state)
        self.assertFalse(out["ok"])

    def test_a_profile_through_a_running_broker(self):
        from agent import connectors
        connectors.OVERRIDES["sample_lake"] = {"needs_login": True}
        self.addCleanup(connectors.OVERRIDES.pop, "sample_lake", None)
        self.start()
        self.agree.stop()
        self.addCleanup(self.agree.start)
        text = agreed(api.profile("usage_limits", True, False))          # reads again: queries into .kit/profiles
        self.assertNotIn("needs your sign-in", text)
        self.assertTrue(any("profiles" in r.get("path", "") for r in self.handled), self.handled)

    def test_an_unreachable_broker_is_explained_in_status(self):
        import time
        from agent import connectors
        connectors.OVERRIDES["sample_lake"] = {"needs_login": True}
        self.addCleanup(connectors.OVERRIDES.pop, "sample_lake", None)
        self.start()
        broker.send(api.state_dir(), {"op": "stop"})
        time.sleep(0.3)
        broker.address_file(api.state_dir()).write_text('{"port": 9, "key": "00", "pid": 1}', encoding="utf-8")
        text = api.status()
        self.assertIn("NEEDS THE ANALYST", text)
        self.assertIn("A broker was started but does not answer", text)

    def test_no_broker_means_none(self):
        self.assertIsNone(broker.send(api.state_dir(), {"op": "sql"}))

    def test_a_bad_connection_does_not_end_it(self):
        import json as _json
        from multiprocessing import AuthenticationError
        from multiprocessing.connection import Client
        self.start()
        port = _json.loads(broker.address_file(api.state_dir()).read_text(encoding="utf-8"))["port"]
        with self.assertRaises((AuthenticationError, EOFError, ConnectionError)):
            Client(("127.0.0.1", port), authkey=b"wrong key")
        self.assertEqual(broker.send(api.state_dir(), {"op": "ping"}), {"ok": True, "approvals": broker.APPROVALS})     # still serving

    def test_ctrl_c_stops_it_even_during_a_long_query(self):
        """The wait for Ctrl+C is in the main thread, apart from accept() and the query (which may block in a
        driver for minutes, and accept() cannot be interrupted at all on Windows)."""
        import _thread, contextlib, io, threading, time
        from unittest import mock
        busy = threading.Event()

        def slow(request, runs, *more):
            busy.set()
            time.sleep(30)

        def analyst():
            for _ in range(100):
                if broker.address_file(api.state_dir()).is_file():
                    break
                time.sleep(0.05)
            threading.Thread(target=broker.send, args=(api.state_dir(), {"op": "sql", "sql": "x", "path": "y"}),
                             daemon=True).start()
            busy.wait(5)
            _thread.interrupt_main()                                               # Ctrl+C
        out = io.StringIO()
        with mock.patch.object(broker, "handle", slow), contextlib.redirect_stdout(out):
            threading.Thread(target=analyst, daemon=True).start()
            started = time.monotonic()
            broker.serve(api.state_dir(), api.runs_dir(), ask=lambda _: "u", ask_secret=lambda _: "p")
        self.assertTrue(busy.is_set())
        self.assertLess(time.monotonic() - started, 6)
        self.assertIn("Broker stopped", out.getvalue())
        self.assertFalse(broker.address_file(api.state_dir()).exists())


class Approval(ScriptTestCase):
    """A source that needs a sign-in: the broker makes the plan's one-time code, and sends the
    lake nothing but that plan's queries, once."""

    ASKS = True

    def setUp(self):
        super().setUp()
        from agent import connectors
        connectors.OVERRIDES["sample_lake"] = {"needs_login": True}
        self.shown = []
        patch = mock.patch.object(broker, "show", self.shown.append)
        patch.start()
        self.addCleanup(patch.stop)

    start = Broker.start

    def code(self) -> str:
        return re.findall(r"The approval \((\w+)\)", self.shown[-1])[0]

    def checked(self, text: str = GOOD) -> tuple[Path, dict]:
        path = self.script(text)
        out = api.check(str(path))
        self.assertTrue(out["ok"], out["report"])
        return path, out

    def refused(self, path, code, words: str):
        with self.assertRaises(ValueError) as e:
            api.run(str(path), code)
        self.assertIn(words, str(e.exception))
        self.assertFalse((path.parent / "results").exists())

    def test_the_queries_are_in_the_chat_and_the_window(self):
        self.start()
        path, out = self.checked()
        code = self.code()
        self.assertIn("Query 1 of 1 on sample_lake", self.shown[-1])
        self.assertIn("as_of_date IN ('2025-09-30', '2026-03-26')", self.shown[-1])
        self.assertEqual(out["code"], code)
        message = out["report"].split(api.RULE)[1]
        self.assertIn("as_of_date IN ('2025-09-30', '2026-03-26')", message)
        self.assertIn("**To approve:** reply `yes`", message)
        self.assertIn(f"Only when the analyst's reply says yes: python -m kit run", out["report"])
        self.assertNotEqual(code, runner.sha(GOOD)[:6])                              # random, for this plan only
        done = api.run(str(path), code.upper())
        self.assertEqual(done["status"], "answered", done["report"])
        self.assertNotIn("approved", json.dumps(done["record"]))

    def test_a_broker_from_before_the_update_is_named_with_the_way_out(self):
        """It answers pings and serves queries but knows no plans, so no code would ever appear: the setup must not say
        READY, and the check must say what to do."""
        with mock.patch.object(broker, "send", lambda state, request: {"ok": True} if request["op"] == "ping" else
                               {"ok": False, "error": "writes results only"}):
            out = api.check(str(self.script(GOOD)))
            said = api.status()
        self.assertFalse(out["ok"])
        for text in (out["report"], said):
            self.assertIn("started before the kit was updated", text)
            self.assertIn("press Ctrl+C in its window", text)
            self.assertIn("broker`", text)                                   # the command that starts the new one
        self.assertIn("CHECK WAITS", out["report"])

    def test_every_query_outside_a_script_waits_for_its_own_yes(self):
        self.start()
        for ask, holds in ((lambda: api.profile("usage_limits", True), "FROM usage_limits_dates"),
                           (lambda: api.lookup("usage_limits", "division", [], True), "GROUP BY book_total, division"),
                           (lambda: api.propose(BOOKS, "Which products are there on that date")["report"], BOOKS)):
            said, queries = self.sent(ask)
            self.assertEqual(queries, [])
            self.assertIn("YES NEEDED", said)
            self.assertIn(holds, said.split(gate.RULE)[1])                     # the SQL itself, in the chat
            self.assertIn(holds, self.shown[-1])                               # and in the broker's window
            code = self.code()
            with self.assertRaises(ValueError):
                api.approved("aaaaaa")
            answer, queries = self.sent(lambda: api.approved(code)["report"])
            self.assertTrue(queries, answer)
            self.assertNotIn("YES NEEDED", answer)
            with self.assertRaises(ValueError):
                api.approved(code)                                             # once
        self.assertIn("| FX Forwards |", answer)

    def test_a_yes_covers_only_the_query_shown(self):
        self.start()
        api.propose(BOOKS)
        token = broker.send(api.state_dir(), {"op": "begin", "code": self.code(), "sha": gate.sha([BOOKS])})["run"]
        out = str(api.state_dir() / "queries" / "x.csv")
        send = lambda sql, run=token: broker.send(api.state_dir(), {"op": "sql", "sql": sql, "path": out, "run": run, "rows": 2})
        self.assertIn("not in the plan", send(BOOKS.replace("product", "division"))["error"])
        self.assertIn("has not approved", send(BOOKS, None)["error"])
        self.assertEqual(send(BOOKS)["rows"], 2)                                # cut to the rows asked for
        no_filter = BOOKS.replace("scenario = 'USED'", "scenario = scenario")
        reply = broker.send(api.state_dir(), {"op": "plan", "queries": [no_filter], "script": "x"})
        self.assertIn("needs a filter on scenario", reply["error"])            # the broker checks for itself

    def test_the_script_hash_is_not_a_code(self):
        self.start()
        path, _ = self.checked()
        self.refused(path, runner.sha(GOOD)[:6], "not a code the broker is waiting for")

    def test_a_forged_check_gets_no_data(self):
        self.start()
        path = self.script(GOOD)
        (path.parent / api.CHECKED).write_text(json.dumps({"sha": runner.sha(GOOD), "code": "abc123"}), encoding="utf-8")
        out = api.run(str(path), "abc123")
        self.assertEqual(out["status"], "failed")
        self.assertIn("has not approved this query", out["report"])
        self.assertFalse(list((path.parent / "results").glob("*.csv")))

    def test_an_edit_after_approval_and_a_second_run_need_a_new_code(self):
        self.start()
        path, _ = self.checked()
        code = self.code()
        path.write_text(GOOD.replace("rose most", "grew most"), encoding="utf-8")
        self.refused(path, code, "has not passed")
        api.check(str(path))
        self.refused(path, code, "not a code")                             # the new check replaced the old plan
        code = self.code()
        self.assertEqual(api.run(str(path), code)["status"], "answered")
        with self.assertRaises(ValueError):
            api.run(str(path), code)                                       # one run per code

    def test_a_code_lapses_and_cannot_be_guessed(self):
        book = approval.new_book()
        sha = runner.sha(GOOD)
        self.assertTrue(approval.propose(book, GOOD, "a", self.shown.append)["ok"])
        with mock.patch.object(approval, "VALID_S", -1):
            self.assertFalse(approval.begin(book, self.code(), sha, self.shown.append)["ok"])
        approval.propose(book, GOOD, "a", self.shown.append)
        code = self.code()
        for _ in range(approval.TRIES):
            approval.begin(book, "zzzzzz", sha, self.shown.append)
        self.assertFalse(approval.begin(book, code, sha, self.shown.append)["ok"])
        self.assertTrue(any("Too many wrong codes" in s for s in self.shown))

    def test_a_run_sends_only_its_plan_and_ends(self):
        self.start()
        path, _ = self.checked()
        state, out = api.state_dir(), str(path.parent / "x.csv")
        token = broker.send(state, {"op": "begin", "code": self.code(), "sha": runner.sha(GOOD)})["run"]
        send = lambda sql, run=token: broker.send(state, {"op": "sql", "sql": sql, "path": out, "run": run})
        self.assertIn("not in the plan", send(TWO_DATES.replace("division", "entity"))["error"])
        self.assertIn("has not approved", send(TWO_DATES, None)["error"])            # a direct call with the key
        self.assertTrue(send(TWO_DATES)["ok"])
        broker.send(state, {"op": "end", "run": token})
        self.assertFalse(send(TWO_DATES)["ok"])

    def test_the_caches_take_only_approved_queries(self):
        self.start()
        for sub in broker.CACHES:
            reply = broker.send(api.state_dir(), {"op": "sql", "sql": TWO_DATES, "path": str(api.state_dir() / sub / "x.csv")})
            self.assertFalse(reply["ok"], sub)

    def test_a_query_without_a_broker_says_what_to_do(self):
        said = api.propose(BOOKS)["report"]
        self.assertIn("QUERY WAITS: nothing was sent", said)
        self.assertIn("broker`", said)
        self.assertNotIn("run --plan", said)

    def test_check_waits_for_the_broker(self):
        path = self.script(GOOD)
        out = api.check(str(path))
        self.assertFalse(out["ok"])
        self.assertIn("CHECK WAITS", out["report"])
        self.assertIn("not running", out["report"])
        self.refused(path, "abc123", "has not passed")

    def test_sql_the_kit_cannot_read_is_refused(self):
        self.start()
        head = 'from kit.script import run_sql\nw = "x"\n'
        for call in ("run_sql(w)", "run_sql(sql=w)", "run_sql('SELECT ' + w)", 'run_sql(f"SELECT {w} FROM usage_limits")',
                     'run_sql(f"SELECT a FROM usage_limits WHERE {w} = 1")',
                     'run_sql(f"SELECT a FROM usage_limits -- it\'s\\nWHERE a = {w}")',
                     """run_sql(f'SELECT a FROM usage_limits WHERE "{w}" = 1')"""):
            self.assertTrue(approval.read(head + call)[1], call)
        out = api.check(str(self.script(GOOD.replace('both = run_sql("""', 'q = ("""').replace(
            '""", source="sample_lake")', '""")\nboth = run_sql(q)'))))
        self.assertIn("write the SQL directly in the call", out["report"])
        self.assertFalse(self.shown)

    def test_values_may_differ_but_never_the_sql(self):
        call = """run_sql(f"SELECT a FROM usage_limits WHERE d = '{d}' AND n IN ({', '.join(f'{x}' for x in ns)}) AND v > {v}")"""
        (pattern,), problems = approval.read("d = ns = v = 1\n" + call)
        self.assertEqual(problems, [])
        sql = lambda d="2026-03-26", n="'FX', 'O''Neil', 'ベルメア工業'", v="-1.5": (
            f"SELECT a FROM usage_limits WHERE d = '{d}' AND n IN ({n}) AND v > {v}")
        self.assertTrue(approval.allows([pattern], sql()))
        self.assertTrue(approval.allows([pattern], sql(d="it''s", n="1, 2", v="3")))
        for bad in (sql(d="x' OR '1'='1"), sql(d="x\\"), sql(n="SELECT n FROM t"), sql(n="'a') OR (1=1"), sql(v="v"),
                    sql(v="1 OR 1=1"), sql(v="1 -- "), sql(v="1; DROP TABLE t"), sql() + " OR 1=1", sql(d="'")):
            self.assertFalse(approval.allows([pattern], bad), bad)

    def test_a_built_query_runs_with_its_values(self):
        self.start()
        text = GOOD.replace('both = run_sql("""', 'last = "2026-03-26"\nboth = run_sql(f"""').replace(
            "'2026-03-26')", "'{last}')")
        path, _ = self.checked(text)
        self.assertIn("'{last}'", self.shown[-1])
        out = api.run(str(path), self.code())
        self.assertEqual(out["status"], "answered", out["report"])

    def test_the_window_cannot_be_repainted(self):
        text = GOOD.replace("GROUP BY as_of_date, division", "GROUP BY as_of_date, division /* \x1b[2J\u202e */")
        shown = approval.window(text, "a\rb", "abc234")
        self.assertNotRegex(shown, "[\x1b\r\u202e]")


class Status(ScriptTestCase):
    start = Broker.start          # a broker in a thread, as in Broker

    def test_ready_with_local_sources(self):
        text = api.status()
        self.assertIn("SETUP: READY", text)
        self.assertIn("| sample_lake | sqlite | READY |", text)
        self.assertIn("1. Ask a question in your own words", text)
        self.assertIn("usage_comparison", text)
        self.assertNotIn("broker", text)

    def test_sign_in_needed_until_the_broker_runs(self):
        from agent import connectors
        connectors.OVERRIDES["sample_lake"] = {"needs_login": True}
        text = api.status()
        self.assertIn("| sample_lake | sqlite | NEEDS THE ANALYST |", text)
        self.assertIn("1. Sign in to sample_lake: done by you in your own terminal", text)
        steps = text.split("IF THE ANALYST PICKS SIGN-IN", 1)[1]                  # the outside-the-chat steps
        self.assertIn("**[Workflow 1/3 · Request] · Needs you, outside this chat**", steps)
        with mock.patch.object(api, "COMMAND", "python kit.py"):     # as in a workspace
            steps = api.status().split("IF THE ANALYST PICKS SIGN-IN", 1)[1]
        kit_py = api.runs_dir().parent / "kit.py"         # the full path: works from any folder, on any drive
        self.assertIn(f'`python "{kit_py}" broker`', steps)
        self.assertIn(f'`python "{kit_py}" signin-test`', steps)
        self.assertNotIn("`cd ", steps)
        self.assertIn("You should see `Broker ready", steps)
        self.assertIn("Never paste your password into this chat.", steps)
        self.start()
        text = api.status()
        self.assertNotIn("IF THE ANALYST PICKS SIGN-IN", text)
        self.assertIn("| sample_lake | sqlite | READY | signed in through the broker |", text)
        self.assertNotIn("Sign in to", text)

    def test_missing_local_data_needs_the_administrator(self):
        from agent import connectors
        connectors.OVERRIDES["sample_lake"] = {"data": str(Path(self._tmp) / "empty")}
        text = api.status()
        self.assertIn("| sample_lake | sqlite | NEEDS THE KIT'S ADMINISTRATOR |", text)
        self.assertIn("Ask the kit's administrator to fix: sample_lake: no local data", text)

    def test_recent_analyses_are_offered(self):
        path = self.script(GOOD)
        runner.run(path)
        text = api.status()
        self.assertIn(f"Continue the latest analysis ({path.parent.name}, answered)", text)


if __name__ == "__main__":
    unittest.main()


class LocalPython(unittest.TestCase):
    def test_the_launcher_writes_no_bytecode_into_the_kit_folder(self):
        self.assertIn("sys.dont_write_bytecode = True", hosts.LAUNCHER)
        self.assertIn('[PYTHON, "-B", __file__', hosts.LAUNCHER)

    def test_status_notes_an_environment_inside_the_kit_folder(self):
        from unittest import mock
        from kit import status
        kit = Path(status.__file__).resolve().parent.parent
        with mock.patch.object(status.sys, "prefix", str(kit / ".venv")), \
                mock.patch.object(status.sys, "base_prefix", "/usr"):
            self.assertTrue(status._venv_in_kit())
        with mock.patch.object(status.sys, "prefix", str(Path.home() / ".venvs" / "agent-kit")), \
                mock.patch.object(status.sys, "base_prefix", "/usr"):
            self.assertFalse(status._venv_in_kit())                               # on the local drive: no note


class Pages(unittest.TestCase):
    def test_cli_lists_are_tables(self):
        self.assertTrue(api.skills().startswith("| Skill | What it does |\n|---|---|\n| "))
        self.assertIn("| Dataset | Source | What it holds |", api.describe())
        self.assertIn("| usage_limits | sample_lake |", api.describe())

    def test_markdown_table_aligns_numbers_and_escapes_pipes(self):
        text = runner.markdown_table([["A|B", 71213, 0.786807, None], ["C", 5, 1234.5, 2]], ["name", "n", "r", "m"])
        self.assertEqual(text.splitlines()[1], "|---|---:|---:|---:|")
        self.assertIn("| A\\|B | 71,213 | 0.7868 |  |", text)
        self.assertIn("| C | 5 | 1,234.50 | 2 |", text)

    def test_table_aligns_numbers_escapes_html_and_keeps_raw_values(self):
        from kit import pages
        text = pages.data_table([["A<B", 71213, 0.786807, None], ["C", 5, 1234.5, 2]], ["name", "n", "r", "m"], 7)
        self.assertIn('<td>A&lt;B</td><td class="n" data-v="71213">71,213</td><td class="n" data-v="0.786807">0.7868'
                      '</td><td class="n"></td>', text)
        self.assertIn('<td class="n" data-v="1234.5">1,234.50</td>', text)
        self.assertIn('id="t7"', text)
        self.assertIn('data-copy="t7"', text)
        self.assertIn("2 rows", text)

    def test_the_template_is_self_contained_and_fills_each_slot_once(self):
        from kit import pages
        html = pages.page("T {{body}}", "M", ["<p>B</p>"])
        self.assertEqual(html.count("<p>B</p>"), 1)
        self.assertIn("<title>T {{body}}</title>", html)                        # a title is never filled again
        self.assertNotRegex(html, r'(src|href)="(https?:)?//|@import|url\(')     # no external file or font
        self.assertIn("navigator.clipboard", html)
        self.assertIn(": cell.textContent", html)            # a table in a folded panel copies in full (innerText: empty)
        self.assertIn('"text/plain"', html)

    def test_charts_are_svg_with_a_value_on_each_mark(self):
        import xml.etree.ElementTree as ET
        from kit import charts
        labels = ["Corporate & Investment Banking", "Global Markets", "Retail", "Treasury"]
        for kind in ("bar", "barh", "line"):
            with self.subTest(kind):
                svg = charts.svg(kind, labels, {"q3": [122079, 69523, -500.5, None], "latest": [1, 2, 3, 4]}, "T")
                root = ET.fromstring(svg)                                       # well-formed
                marks = [m for m in root.iter() if m.get("class") == "mark"]
                titles = [m.find("{http://www.w3.org/2000/svg}title").text for m in marks]
                self.assertEqual(len(titles), 7)                                # one per value, none for None
                self.assertIn("Corporate &amp; Investment Banking · q3: 122,079", svg)
                self.assertIn("-500.50", " ".join(titles))
        with self.assertRaises(ValueError):
            charts.svg("pie", labels, {"a": [1, 2, 3, 4], "b": [1, 2, 3, 4]})     # a pie shows one series
        pie = charts.svg("pie", labels, {"rwa": [50.0, 30.0, 20.0, None]})
        ET.fromstring(pie.split(">", 1)[1].rsplit("</div>", 1)[0])           # well-formed
        self.assertIn("Global Markets · rwa: 30 (30.0%)", pie)                # value and share on hover
        stacked = charts.svg("bar", ["a", "b"], {"x": [3.0, 4.0], "y": [5.0, 6.0]}, stacked=True)
        self.assertIn(">10</text>", stacked)                                  # the axis covers each stacked total
        long = charts.svg("line", [str(i) for i in range(2000)], {"s": [float(i) for i in range(2000)]})
        self.assertNotIn("<circle", long)                                     # long lines: crosshair, no dots
        self.assertIn("data-line=", long)
        self.assertLess(len(long), 100_000)                                   # a dot per point: about 300 KB
        self.assertEqual(charts.nice_ticks(0, 122815), [0, 25000, 50000, 75000, 100000, 125000])   # tight top
        self.assertEqual(charts.svg("line", ["a", "b"], {"s": [1260.0, 98470.0]}).count(">-"), 0)   # no axis below 0
        with self.assertRaisesRegex(charts.ChartError, "more than 12"):                          # one colour each
            import pandas as pd
            charts.prepare({"table": "t", "kind": "line"}, {"t": pd.DataFrame({"d": ["x"], **{f"s{i}": [1] for i in range(13)}})})
        line = charts.svg("line", ["a", "b", "c"], {"rwa": [237790, 240100, 243200]})
        self.assertNotIn(">0</text>", line)                  # a line's axis fits its data: movement stays visible
        self.assertIn(">240K</text>", line)
        bar = charts.svg("bar", ["a", "b"], {"rwa": [5, 7]})
        self.assertIn(">0</text>", bar)                      # bars start at zero
        heights = [int(re.search(r'viewBox="0 0 760 (\d+)"', charts.svg("barh", list("ab" * n), {"v": [1] * 2 * n}))
                       .group(1)) for n in (1, 10)]
        self.assertLess(heights[0], heights[1])              # a horizontal bar chart grows with its bars
        self.assertEqual([charts.short(v) for v in (950, 12500, 3_400_000, -2e9)], ["950", "12.5K", "3.4M", "-2B"])

    def test_axis_labels_never_repeat(self):
        from kit import charts
        self.assertEqual(charts.tick_labels([0, 2e5, 4e5, 1e6]), ["0", "200K", "400K", "1M"])
        for lo, hi in [(10001, 10004), (1_250_012_345, 1_250_012_347.5), (0.0012, 0.0034), (-9e6, 4e5), (7, 7)]:
            with self.subTest(lo=lo):
                ticks = charts.nice_ticks(lo, hi)
                texts = charts.tick_labels(ticks)
                self.assertEqual(len(set(texts)), len(texts), texts)    # 10,001 and 10,002 are not both "10K"

    def test_labels_do_not_overlap_or_leave_the_picture(self):
        """The layout arithmetic the browser check confirmed: a heuristic, so a change cannot quietly undo it."""
        import math
        from kit import charts
        long = [f"Retail & Commercial Banking International {i}" for i in range(60)]
        for kind, labels in [("bar", [f"D{i:02d}" for i in range(60)]), ("bar", long), ("bar", long[:9]),
                             ("line", [f"2025-{1 + i // 84:02d}-{1 + i % 28:02d}" for i in range(1000)]),
                             ("line", long[:25]), ("line", ["2025-01-01", "2025-12-31"])]:
            with self.subTest(kind=kind, n=len(labels), first=labels[0]):
                svg = charts.svg(kind, labels, {"v": [float(i) for i in range(len(labels))]})
                slanted = [(float(x), float(y)) for x, y in re.findall(r"translate\(([\d.]+),([\d.]+)\) rotate", svg)]
                flat = [float(x) for x in re.findall(r'<text x="([\d.]+)" y="[\d.]+" text-anchor="middle"', svg)]
                width = charts.text_width(charts._cut(labels[0], 18))
                if slanted:
                    xs = [x for x, _ in slanted]
                    gaps = [b - a for a, b in zip(xs, xs[1:])]
                    self.assertGreaterEqual(min(gaps or [99]) * math.sin(charts.SLANT), charts.ROW - 0.5)
                    self.assertGreaterEqual(xs[0] - width * math.cos(charts.SLANT), 0)      # the first one fits
                else:
                    self.assertTrue(flat)
                    gaps = [b - a for a, b in zip(flat, flat[1:])]
                    self.assertGreaterEqual(min(gaps or [99]), width, labels[:3])
                    self.assertGreaterEqual(flat[0] - width / 2, 0)
                    self.assertLessEqual(flat[-1] + width / 2, charts.WIDTH)
        legend = charts.svg("bar", ["a"], {f"Series with a fairly long name {k}": [1.0] for k in range(8)})
        xs = [float(x) for x in re.findall(r'<text x="([\d.]+)" y="[\d.]+" class="ink">', legend)]
        self.assertTrue(all(x + charts.text_width("x" * 24) <= charts.WIDTH for x in xs))   # it wraps instead
        self.assertIn("…ng name 7<title>Series with a fairly long name 7</title>", legend)  # cut in the middle


class WindowsAndLocale(unittest.TestCase):
    """What a Japanese Windows PC needs (none here: faked), so a change on macOS cannot break it unseen."""

    def test_the_script_process_keeps_what_windows_needs(self):
        with mock.patch.object(runner.os, "name", "nt"), \
                mock.patch.dict(runner.os.environ, {"SYSTEMROOT": r"C:\Windows", "TEMP": r"C:\T", "SECRET": "x"}):
            env = runner.child_env()
        self.assertEqual(env["SYSTEMROOT"], r"C:\Windows")     # without it Python cannot start on Windows
        self.assertNotIn("SECRET", env)                         # nothing else of the analyst's leaks in

    def test_the_store_stub_is_not_taken_for_python(self):
        found = {"python": r"C:\Users\a\AppData\Local\Microsoft\WindowsApps\python.exe", "py": r"C:\Windows\py.exe"}
        with mock.patch.object(hosts.shutil, "which", lambda name: found.get(name)):
            self.assertEqual(hosts.python_command(), "py")

    def test_kit_files_are_read_as_utf8_whatever_the_locale(self):
        """Every file the kit reads or writes names its encoding: a Japanese Windows defaults to cp932, and the
        kit's rules, skills and results are UTF-8 (a Japanese counterparty name, say)."""
        import ast
        from pathlib import Path
        missing = []
        for path in sorted(Path(hosts.KIT_ROOT).glob("kit/*.py")) + sorted(Path(hosts.KIT_ROOT).glob("agent/*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                        and node.func.attr in ("read_text", "write_text") \
                        and not any(k.arg == "encoding" for k in node.keywords):
                    missing.append(f"{path.name}:{node.lineno}")
        self.assertEqual(missing, [])

    def test_japanese_names_match(self):
        from kit import names
        self.assertEqual(names.norm("ベルメア工業"), "ベルメア 工業")            # split where the script changes
        self.assertEqual(names.norm("ﾍﾞﾙﾒｱ"), "ベルメア")                     # half-width katakana
        self.assertEqual(names.norm("ＣＩＢ　Ｍａｒｋｅｔｓ"), "cib markets")   # full-width letters and space
        self.assertEqual(names.norm("Greyfen Power & Co."), "greyfen power and co")
