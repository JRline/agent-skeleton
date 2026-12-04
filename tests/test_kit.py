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


class CheckBeforeRun(ScriptTestCase):
    """The LangGraph agent's order: checks first (problems go back to the agent), then the analyst approves a run
    whose queries they were shown."""

    def test_plan_lists_each_query_and_input(self):
        text = GOOD.replace('# %% Answer', '# %% Map\nmap_ = read_input("division_map.csv")\n\n# %% Answer')
        path = self.script(text)
        out = api.check(str(path))
        self.assertTrue(out["ok"], out["report"])
        query, read = out["plan"]
        self.assertEqual((query["op"], query["source"], query["cell"], query["literal"]), ("run_sql", "sample_lake", 2, True))
        self.assertIn("FROM usage_limits", query["text"])
        self.assertEqual((read["op"], read["text"]), ("read_input", "division_map.csv"))
        self.assertIn("CHECK PASSED", out["report"])
        self.assertIn(f"Reply `run {out['code']}`", out["report"])
        self.assertIn(f"--plan {out['code']}", out["report"])
        self.assertIn("**[Workflow 3/5 · Script: approve the queries]**", out["report"])
        self.assertIn("/plan.md` (1 query on sample_lake and 1 input file)", out["report"])   # the chat points there
        self.assertNotIn("```sql", out["report"])
        doc = (path.parent / "plan.md").read_text()                                # what the analyst reads
        self.assertEqual(out["file"], str(path.parent.resolve() / "plan.md"))
        self.assertTrue(doc.startswith("# Plan: RWA by division, FY2025Q3 end vs latest (synthetic data).\n"))
        self.assertIn(f"| Plan code | `{out['code']}` |", doc)
        self.assertIn("| 1 | RWA by division on both dates | Query 1 on sample_lake |", doc)  # steps as a table
        self.assertIn("| 3 | Map | Input file division_map.csv |", doc)
        self.assertIn("```sql\nSELECT as_of_date, division", doc)
        self.assertIn("| partition_key | partition_key = 'FY2025' |", doc)                     # what the analyst checks
        self.assertIn("## Input files\n\n| File | Step |", doc)
        self.assertIn("## Before you approve, check", doc)
        self.assertIn("- The input files are the ones you mean.", doc)
        self.assertIn(f"Reply `run {out['code']}` in the chat", doc)
        self.assertFalse((path.parent / "results").exists())                      # nothing ran

    def test_query_built_at_run_time_is_shown_as_its_template(self):
        path = self.script('from kit.script import run_sql\nday = "2025-09-30"\n'
                           'x = run_sql(f"SELECT * FROM usage_limits WHERE as_of_date = \'{day}\'", source="sample_lake")\n')
        (step,) = runner.plan(path.read_text())
        self.assertEqual((step["literal"], step["source"]), (False, "sample_lake"))
        self.assertIn("{day}", step["text"])

    def test_run_needs_a_passed_check_of_this_version(self):
        path = self.script(GOOD)
        with self.assertRaises(ValueError):
            api.run(str(path), "abc123")                                          # never checked
        code = api.check(str(path))["code"]
        path.write_text(GOOD.replace("rose most", "grew most"))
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
        path.write_text(GOOD.replace("AND resource = 'RWA'", ""))
        out = api.check(str(path))
        self.assertFalse(out["ok"])
        self.assertIn("resource", out["report"])
        self.assertIn("Nothing ran", out["report"])
        path.write_text(GOOD)                                                     # back to the checked text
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
        self.assertIn("**[Workflow 4/5 · Answer]**", out["report"])
        self.assertIn("/answer.md`. Open it in VS Code's markdown preview", out["report"])    # the chat points there
        doc = (path.parent / "answer.md").read_text()                              # what the analyst reads
        self.assertTrue(doc.startswith("# Answer: RWA by division, FY2025Q3 end vs latest (synthetic data).\n"))
        self.assertIn("RWA rose most in Retail & Commercial Banking, by 1,043.", doc)
        self.assertIn("## Change by division", doc)
        self.assertRegex(doc, r"\| division \|.*\n\|---\|---:")                               # a markdown table
        self.assertRegex(doc, r"\| \d{1,3}(,\d{3})+ \|")                                       # thousands separators
        self.assertIn("| `top.change` | 1,043 |", doc)                                       # where each number comes from
        self.assertIn("| 1 | sample_lake | 8 | `results/r001_q1.csv` |", doc)
        self.assertIn("| Read | 1 query on sample_lake (8 rows) |", doc)
        self.assertEqual([b["field"] for b in record["answer"]["bindings"]], ["top.division", "top.change"])
        table = path.parent / record["answer"]["tables"]["Change by division"]
        self.assertIn("q3_end", table.read_text())
        saved = json.loads((path.parent / "record.json").read_text())
        self.assertEqual(saved["run"], 1)
        self.assertIn("ANSWER", out["report"])
        self.assertIn("top.change", out["report"])

    def test_a_run_with_no_answer_leaves_no_old_answer_file(self):
        path = self.script(GOOD)
        api.run(str(path), api.check(str(path))["code"])
        self.assertTrue((path.parent / "answer.md").is_file())
        path.write_text(GOOD.split("# %% Answer")[0])
        out = api.run(str(path), api.check(str(path))["code"])
        self.assertEqual(out["status"], "ran", out["report"])
        self.assertFalse((path.parent / "answer.md").exists())     # an older run's answer must not pass for this one's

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

    def test_a_script_runs_by_hand_with_its_setup_line_uncommented(self):
        """The commented Setup line is the one change a person makes to re-run a script without the agent or the
        broker; kit check names it if it is left uncommented."""
        import subprocess
        import sys
        path = Path(api.new("By hand")["script"])
        head = path.read_text().split("# %% Step 1")[0]
        line = next(row for row in head.splitlines() if runner.STANDALONE in row)
        self.assertTrue(line.startswith("# "))                                    # commented out by default
        self.assertEqual(runner.check_script(head + GOOD.split("# %% Setup\n", 1)[1].split("\n", 1)[1]), [])
        path.write_text(head.replace(line, line[2:]) + "# %% Step 1" + GOOD.split("# %% Step 1", 1)[1])
        problems = runner.check_script(path.read_text())
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("comment out the line for running the script yourself", problems[0])
        out = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, cwd=path.parent,
                             stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("RWA rose most in", out.stdout)


class Hosts(TempDirs):
    def test_describe_and_skills(self):
        self.assertIn("usage_limits", api.describe())
        self.assertIn("partition_key", api.describe("usage_limits"))
        self.assertIn("usage_comparison", api.skills())
        with self.assertRaises(ValueError):
            api.describe("no_such_dataset")

    def test_init_each_host(self):
        import tempfile
        for host, expected in [("cline", [".clinerules/03-script.md", ".clinerules/workflows/usage_comparison.md",
                                          ".clineignore"]),
                               ("claude", ["CLAUDE.md", "kit-rules/03-script.md",
                                           ".claude/skills/usage_comparison/SKILL.md", ".claude/settings.json"])]:
            with self.subTest(host=host), tempfile.TemporaryDirectory() as folder:
                hosts.init(host, folder)
                root = Path(folder)
                for rel in expected + ["kit.py", "AGENTS.md"]:
                    self.assertTrue((root / rel).is_file(), rel)
                self.assertTrue((root / "runs").is_dir())
                skill = next(root.rglob("usage_comparison*")).read_text() if host == "cline" else \
                    (root / ".claude/skills/usage_comparison/SKILL.md").read_text()
                self.assertIn("kit.py new", skill)
                self.assertIn("## Steps", skill)
        settings = json.loads(json.dumps(hosts.CLAUDE_SETTINGS))
        self.assertIn("Bash(python kit.py check:*)", settings["permissions"]["allow"])
        self.assertNotIn("Bash(python kit.py run:*)", settings["permissions"]["allow"])    # reading data: asks
        self.assertIn("Bash(python3 -c:*)", settings["permissions"]["deny"])

    def test_skill_front_matter_for_claude(self):
        text = hosts.skill_text("---\nname: s\ndescription: Does a thing.\nwhen_to_use: Asked.\n---\n## Steps\n1. A\n",
                                "s", front_matter=True)
        self.assertTrue(text.startswith('---\nname: s\ndescription: "Does a thing. Asked."\n---'))

    def test_rules_give_the_standard_procedure(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            hosts.init("cline", folder)
            rules = Path(folder) / ".clinerules"
            for name in ("01-role.md", "02-setup.md", "03-script.md", "06-next-steps.md"):
                self.assertTrue((rules / name).is_file(), name)
            self.assertIn("kit.py status", (rules / "02-setup.md").read_text())
            self.assertIn("Next steps:", (rules / "06-next-steps.md").read_text())

    def test_agents_index_lists_every_rule_and_skill_by_path(self):
        import re
        import tempfile
        for host in hosts.HOSTS:
            with self.subTest(host=host), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                written = {str(Path(p).relative_to(root.resolve())) for p in hosts.init(host, root)}
                index = (root / "AGENTS.md").read_text()
                listed = re.findall(r"`([^`]+\.md)`", index)
                rules_dir = hosts.RULE_DIRS[host][0]
                rules = sorted(p for p in written if p.startswith(rules_dir + "/0"))
                self.assertEqual(len(rules), len(list(hosts.RULES_DIR.glob("*.md"))))
                for rel in rules + [p for p in written if "workflows/" in p or "SKILL.md" in p]:
                    self.assertIn(rel, listed)
                for rel in listed:
                    self.assertTrue((root / rel).is_file(), rel)
                refs = re.findall(r"\(`([^`]+/0\d-[a-z-]+\.md)`\)", (root / rules_dir / "03-script.md").read_text())
                self.assertTrue(refs and all((root / r).is_file() for r in refs), refs)
                if host == "claude":
                    imports = re.findall(r"^@(\S+)$", (root / "CLAUDE.md").read_text(), re.MULTILINE)
                    self.assertEqual(imports, ["AGENTS.md"] + rules)

    def test_repo_reading_list_paths_exist(self):
        import re
        text = (hosts.KIT_ROOT / "AGENTS.md").read_text()
        table = text.split("## Documents to read", 1)[1].split("\n## ", 1)[0]
        for path in re.findall(r"`([\w./-]+/[\w./-]+)`", table):
            self.assertTrue((hosts.KIT_ROOT / path).exists(), path)
        for name in re.findall(r"`(0\d-[a-z-]+\.md)`", table):
            self.assertTrue((hosts.RULES_DIR / name).is_file(), name)
        self.assertEqual(sorted(re.findall(r"`(0\d-[a-z-]+\.md)`", table)),
                         sorted(p.name for p in hosts.RULES_DIR.glob("*.md")))

    def test_init_removes_stale_generated_files_only(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".clinerules").mkdir()
            (root / ".clinerules/02-script.md").write_text("an old rule")        # written by an older kit init
            (root / ".clinerules/my-team.md").write_text("the analyst's own")
            hosts.init("cline", root)
            self.assertFalse((root / ".clinerules/02-script.md").exists())
            self.assertTrue((root / ".clinerules/my-team.md").exists())
            manifest = root / hosts.MANIFEST
            manifest.write_text(json.dumps(json.loads(manifest.read_text()) + [".clinerules/workflows/gone.md"]))
            (root / ".clinerules/workflows/gone.md").write_text("a removed skill")
            hosts.init("cline", root)
            self.assertFalse((root / ".clinerules/workflows/gone.md").exists())
            self.assertTrue((root / ".clinerules/03-script.md").exists())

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

    def test_no_broker_means_none(self):
        self.assertIsNone(broker.send(api.state_dir(), {"op": "sql"}))

    def test_a_bad_connection_does_not_end_it(self):
        import json as _json
        from multiprocessing import AuthenticationError
        from multiprocessing.connection import Client
        self.start()
        port = _json.loads(broker.address_file(api.state_dir()).read_text())["port"]
        with self.assertRaises((AuthenticationError, EOFError, ConnectionError)):
            Client(("127.0.0.1", port), authkey=b"wrong key")
        self.assertEqual(broker.send(api.state_dir(), {"op": "ping"}), {"ok": True})     # still serving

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


class Status(ScriptTestCase):
    start = Broker.start          # a broker in a thread, as in Broker

    def test_ready_with_local_sources(self):
        text = api.status()
        self.assertIn("SETUP: READY", text)
        self.assertIn("sample_lake [sqlite]: READY", text)
        self.assertIn("1. Ask a question in your own words", text)
        self.assertIn("usage_comparison", text)
        self.assertNotIn("broker", text)

    def test_sign_in_needed_until_the_broker_runs(self):
        from agent import connectors
        connectors.OVERRIDES["sample_lake"] = {"needs_login": True}
        text = api.status()
        self.assertIn("sample_lake [sqlite]: NEEDS THE ANALYST", text)
        self.assertIn("1. Sign in to sample_lake: done by you in your own terminal", text)
        steps = text.split("IF THE ANALYST PICKS SIGN-IN", 1)[1]                  # the outside-the-chat steps
        self.assertIn("**[Workflow 1/5 · Setup] · Needs you, outside this chat**", steps)
        self.assertIn(f'`cd "{api.runs_dir().parent}"`', steps)
        self.assertIn(f"2. Run: `{api.COMMAND} broker`", steps)
        self.assertIn("You should see `Broker ready", steps)
        self.assertIn("Never paste your password into this chat.", steps)
        self.start()
        text = api.status()
        self.assertNotIn("IF THE ANALYST PICKS SIGN-IN", text)
        self.assertIn("sample_lake [sqlite]: READY: signed in through the broker", text)
        self.assertNotIn("Sign in to", text)

    def test_missing_local_data_needs_the_administrator(self):
        from agent import connectors
        connectors.OVERRIDES["sample_lake"] = {"data": str(Path(self._tmp) / "empty")}
        text = api.status()
        self.assertIn("sample_lake [sqlite]: NEEDS THE KIT'S ADMINISTRATOR", text)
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


class Markdown(unittest.TestCase):
    def test_filters_lists_each_and_condition_with_subqueries_on_their_own_rows(self):
        rows = runner.filters("WITH c AS (SELECT * FROM t WHERE k = 1) SELECT a FROM t WHERE partition_key = 'FY2025' "
                              "AND (x = 1 OR y = 2) AND z IN (SELECT 1 FROM t WHERE q = 'v')")
        self.assertEqual(rows, [("partition_key", "partition_key = 'FY2025'"), ("x, y", "x = 1 OR y = 2"),
                                ("z", "z IN (<subquery>)"), ("k", "k = 1"), ("q", "q = 'v'")])
        self.assertEqual(runner.filters("not sql at all ((("), [])

    def test_table_aligns_numbers_and_escapes_pipes(self):
        text = runner.markdown_table([["A|B", 71213, 0.786807, None], ["C", 5, 1234.5, 2]], ["name", "n", "r", "m"])
        self.assertEqual(text.splitlines()[1], "|---|---:|---:|---:|")
        self.assertIn("| A\\|B | 71,213 | 0.7868 |  |", text)
        self.assertIn("| C | 5 | 1,234.50 | 2 |", text)
