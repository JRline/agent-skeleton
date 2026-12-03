"""The analysis kit (docs/agent_kit.md): checking, running and recording an analysis script. No model needed."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from agent import config
from kit import api, broker, hosts, runner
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


class ScriptTestCase(TempDirs):
    def script(self, text: str) -> Path:
        path = Path(api.new("Test analysis")["script"])
        path.write_text(text)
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


class RunScript(ScriptTestCase):
    def test_runs_records_and_answers(self):
        path = self.script(GOOD)
        out = api.run(str(path))
        record = out["record"]
        self.assertEqual(record["status"], "answered", out["report"])
        self.assertEqual([c["ok"] for c in record["cells"]], [True, True, True, True])
        (query,) = record["queries"]
        self.assertEqual((query["cell"], query["source"], query["ok"]), (2, "sample_lake", True))
        self.assertTrue((path.parent / query["path"]).is_file())
        self.assertIn("RWA rose most in", record["answer"]["text"])
        self.assertEqual([b["field"] for b in record["answer"]["bindings"]], ["top.division", "top.change"])
        table = path.parent / record["answer"]["tables"]["Change by division"]
        self.assertIn("q3_end", table.read_text())
        saved = json.loads((path.parent / "record.json").read_text())
        self.assertEqual(saved["run"], 1)
        self.assertIn("ANSWER", out["report"])
        self.assertIn("top.change", out["report"])

    def test_each_run_is_kept(self):
        path = self.script(GOOD)
        runner.run(path)
        path.write_text(GOOD.replace("rose most", "grew most"))
        record = runner.run(path)
        self.assertEqual(record["run"], 2)
        history = path.parent / "history"
        self.assertEqual(sorted(p.name for p in history.iterdir()), ["001.json", "001.py", "002.json", "002.py"])
        self.assertIn("rose most", (history / "001.py").read_text())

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


class New(TempDirs):
    def test_scaffold_from_skill_passes_the_check(self):
        out = api.new("RWA by division", skill="usage_comparison", request="RWA by division, Q3 end vs latest")
        text = Path(out["script"]).read_text()
        self.assertIn("# %% Step 1:", text)
        self.assertIn("Skill: usage_comparison", text)
        self.assertEqual(runner.check_script(text), [])
        self.assertTrue(Path(out["folder"]).is_relative_to(config.SANDBOX_DIR))

    def test_unknown_skill(self):
        with self.assertRaises(ValueError):
            api.new("x", skill="no_such_skill")


class Standalone(TempDirs):
    def test_script_module_queries_directly(self):
        from kit import script
        df = script.run_sql(TWO_DATES)
        self.assertEqual(set(df.columns), {"as_of_date", "division", "rwa"})
        self.assertEqual(len(script.read_input("book_mapping.csv").columns), 4)


class Hosts(TempDirs):
    def test_describe_and_skills(self):
        self.assertIn("usage_limits", api.describe())
        self.assertIn("partition_key", api.describe("usage_limits"))
        self.assertIn("usage_comparison", api.skills())
        with self.assertRaises(ValueError):
            api.describe("no_such_dataset")

    def test_init_each_host(self):
        import tempfile
        for host, expected in [("cline", [".clinerules/02-script.md", ".clinerules/workflows/usage_comparison.md",
                                          ".clineignore"]),
                               ("claude", ["CLAUDE.md", ".claude/skills/usage_comparison/SKILL.md",
                                           ".claude/settings.json"])]:
            with self.subTest(host=host), tempfile.TemporaryDirectory() as folder:
                hosts.init(host, folder)
                root = Path(folder)
                for rel in expected + ["kit.py"]:
                    self.assertTrue((root / rel).is_file(), rel)
                self.assertTrue((root / "runs").is_dir())
                skill = next(root.rglob("usage_comparison*")).read_text() if host == "cline" else \
                    (root / ".claude/skills/usage_comparison/SKILL.md").read_text()
                self.assertIn("kit.py new", skill)
                self.assertIn("## Steps", skill)
        settings = json.loads(json.dumps(hosts.CLAUDE_SETTINGS))
        self.assertIn("Bash(python kit.py run:*)", settings["permissions"]["allow"])

    def test_skill_front_matter_for_claude(self):
        text = hosts.skill_text("---\nname: s\ndescription: Does a thing.\nwhen_to_use: Asked.\n---\n## Steps\n1. A\n",
                                "s", front_matter=True)
        self.assertTrue(text.startswith('---\nname: s\ndescription: "Does a thing. Asked."\n---'))

    def test_init_refuses_kit_folder_and_unknown_host(self):
        with self.assertRaises(ValueError):
            hosts.init("claude", hosts.KIT_ROOT / "workspace")
        with self.assertRaises(ValueError):
            hosts.init("notepad", "/tmp/x")


class Broker(ScriptTestCase):
    def start(self):
        import threading
        from unittest import mock
        self.handled = []
        real = broker.handle
        self.patch = mock.patch.object(broker, "handle", lambda req, runs: self.handled.append(req) or real(req, runs))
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

    def test_no_broker_means_none(self):
        self.assertIsNone(broker.send(api.state_dir(), {"op": "sql"}))


if __name__ == "__main__":
    unittest.main()
