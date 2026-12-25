"""The whole procedure in a real workspace: `kit init` writes it, then every command goes through its own `kit.py` in
a separate process, as a coding agent runs it. The working rule must be enough by itself: a host may load only that."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from kit import cli, hosts
from kit.session import STAGES
from tests.test_kit import FILTERS

REQUEST = "How did the RWA of Markets change by business line between 2025-12-30 and 2026-03-26?"


class Workspace(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "my analysis"          # a space, as in many Windows folders
        out = subprocess.run([sys.executable, "-B", "-m", "kit", "init", "--host", "cline", str(self.root)],
                             cwd=hosts.KIT_ROOT, capture_output=True, text=True, encoding="utf-8", env=self.env())
        self.assertEqual(out.returncode, 0, out.stderr)
        self.init_said = out.stdout
        self.rule = (self.root / ".clinerules" / "00-kit.md").read_text(encoding="utf-8")

    def env(self) -> dict:
        return dict(os.environ, PYTHONIOENCODING="utf-8")

    def kit(self, *args: str, code: int = 0) -> str:
        out = subprocess.run([sys.executable, "-B", "kit.py", *args], cwd=self.root, capture_output=True, text=True,
                             encoding="utf-8", env=self.env())
        self.assertEqual(out.returncode, code, out.stdout + out.stderr)
        return out.stdout

    def example(self, said: str) -> str:
        """The example script `new` prints, with its placeholders filled for the synthetic lake."""
        text = (said.split("EXAMPLE", 1)[1].split("# %% Step 1", 1)[1].split("\n\nIts text (", 1)[0].split("\n---", 1)[0])
        for place, name in {"<dataset>": "usage_limits", "<every required filter>": FILTERS + " AND division = 'Global Markets'",
                            "<source>": "sample_lake", "<group>": "business line", "<group column>": "business_line",
                            "<item column>": "product", "<date column>": "as_of_date", "<amount column>": "amount",
                            "<first date>": "2025-12-30", "<last date>": "2026-03-26", "<Measure>": "RWA",
                            "<unit>": "JPY m"}.items():
            text = text.replace(place, name)
        self.assertNotRegex(text, r"<[a-z ]+>")
        return text

    def test_the_procedure_from_start_to_answer_and_follow_up(self):
        said = self.kit("start", REQUEST)
        self.assertIn("SETUP: READY", said)
        self.assertIn("YES NEEDED", said)                                      # the names and dates: shown, not read
        self.assertIn("SQL dialect: sqlite", said)
        said = self.kit("run", "--plan", re.search(r"run --plan (\w+)", said).group(1))
        self.assertIn("continues: same request", said)
        self.assertIn("2026-03-26", said)
        self.assertIn("Markets → division = Global Markets", said)
        self.assertIn("[Workflow 1/3 · Request]", said)
        self.assertNotIn("not an analysis workspace", said)

        said = self.kit("new", "RWA by business line", "--request", REQUEST)
        script = re.search(r"Created (\S+)", said).group(1)
        path = self.root / script
        self.assertIn("runs", Path(script).parts)
        self.assertIn("CHECK FAILED", self.kit("query", script, code=1))       # not filled in yet
        written = path.read_text(encoding="utf-8")
        path.write_text(written.split("# %% Step 1", 1)[0] + "# %% Step 1" + self.example(said), encoding="utf-8")

        said = self.kit("query", script)                                       # the rule's example passes as it is
        self.assertIn("CHECK PASSED", said)
        code = re.search(r"--plan (\w+)", said).group(1)
        message = said.split("-" * 40 + "\n")[1]                               # what the agent sends the analyst
        self.assertIn("**To approve:** reply `yes`", message)
        self.assertIn("```sql\nSELECT business_line", message)
        self.kit("run", script, code=2)                                        # no code: refused
        said = self.kit("run", "--plan", code)
        self.assertIn("ANSWERED", said)
        self.assertIn("[Workflow 3/3 · Answer]", said)
        for name in ("answer.html", "answer.xlsx", "analysis_standalone.py"):
            self.assertTrue((path.parent / name).is_file(), name)

        chart = '{"charts": [{"table": "Change by business line", "kind": "barh", "x": "business_line", "y": "change"}]}'
        (path.parent / "page.json").write_text(chart, encoding="utf-8")
        self.kit("page", script)
        self.assertIn("<svg", (path.parent / "answer.html").read_text(encoding="utf-8"))

        by_product = path.read_text(encoding="utf-8").replace("business_line", "product")   # `{top.product}`: also a
        path.write_text(by_product, encoding="utf-8")                                       # pandas method's name
        code = re.search(r"--plan (\w+)", self.kit("query", script)).group(1)
        said = self.kit("run", script, "--plan", code)
        self.assertIn("ANSWERED", said)
        self.assertNotIn("bound method", said)
        copy = subprocess.run([sys.executable, "-I", "analysis_standalone.py"], cwd=path.parent, capture_output=True,
                              text=True, encoding="utf-8", env=self.env())
        self.assertEqual(copy.returncode, 0, copy.stderr)
        self.assertNotIn("bound method", copy.stdout)
        headline = copy.stdout.strip().splitlines()[0]
        self.assertIn(headline, said)                                          # the shared copy gives the same answer

        path.write_text(path.read_text(encoding="utf-8").replace("2025-12-30", "2025-09-30"), encoding="utf-8")
        self.kit("run", script, "--plan", code, code=2)                        # an edit needs a new check and code
        self.assertIn("CHECK PASSED", self.kit("query", script))

    def test_a_simple_question_takes_four_commands_and_two_yeses(self):
        said = self.kit("start", "RWA of Markets by business line at the latest date")
        said = self.kit("run", *re.findall(r"kit\.py run (--plan) (\w+)", said)[-1])
        self.assertEqual(said.count("\nSESSION "), 1)
        said = self.kit("query", f"SELECT business_line, SUM(amount) AS rwa FROM usage_limits WHERE {FILTERS} AND division = "
                        "'Global Markets' AND as_of_date = '2026-03-26' GROUP BY business_line", "--answer", "RWA (JPY m)")
        said = self.kit("run", *re.findall(r"kit\.py run (--plan) (\w+)", said)[-1])
        self.assertIn("[Workflow 3/3 · Answer]", said)
        self.assertRegex(said, r"\n- Rates: \d")
        self.assertIn("A drill-down".lower(), said.lower())
        self.assertIn("give `--plan <code>`", self.fails("run"))
        self.assertIn("not a script", self.fails("query", "runs/x/analysis.py", "--answer", "T"))

    def fails(self, *args: str) -> str:
        out = subprocess.run([sys.executable, "-B", "kit.py", *args], cwd=self.root, capture_output=True, text=True,
                             encoding="utf-8", env=self.env())
        self.assertNotEqual(out.returncode, 0)
        return out.stdout + out.stderr

    def test_the_usual_first_command_asked_again_opens_a_new_session(self):
        """A new conversation with the same question needs the full output."""
        self.assertIn("## usage_limits", self.kit("start", REQUEST))
        self.assertIn("## usage_limits", self.kit("start", REQUEST))
        self.kit("start", REQUEST, "--no-profile")
        self.assertIn("continues: same request", self.kit("start", REQUEST))                  # adds the profile only

    def test_the_rule_is_complete_by_itself(self):
        rule = self.rule
        self.assertFalse(rule.startswith("---"))                                # front matter could make it conditional
        for name in STAGES.values() if isinstance(STAGES, dict) else STAGES:
            self.assertIn(str(name).split(",")[0], rule)
        for verb in ("start", "query", "find", "new", "run", "page", "broker"):
            self.assertIn(f"kit.py {verb}", rule)
        for outcome in ("NEEDS THE ANALYST", "ADMINISTRATOR", "ASK", "NOT FOUND",
                        "CHECK FAILED", "CHECK WAITS", "CHECK PASSED", "NEEDS A FILTER", "page.json",
                        "YES NEEDED", "is not a yes", "A yes covers that exact SQL", "glossary.md", "new conversation"):
            self.assertIn(outcome, rule)
        self.assertNotIn("kit-rules/", rule)                                    # sends the agent to no other file
        self.assertNotIn("AGENTS.md", rule)
        self.assertIsNone(re.search(r"\b0[1-6]-[a-z]", rule))
        self.assertNotIn("workflow file", rule)

    def test_the_analyst_is_told_which_folder_to_open(self):
        self.assertIn("open this folder itself", self.init_said)
        self.assertIn(str(self.root.resolve()), self.init_said)
        self.assertIn("workspace folder itself", cli.NOT_A_WORKSPACE)


if __name__ == "__main__":
    unittest.main()
