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

    def example(self) -> str:
        """The rule's own example script, with its placeholders filled for the synthetic lake."""
        block = re.search(r"```python\n(.*?)```", self.rule, re.DOTALL).group(1)
        return (block.split("# %% Step 1", 1)[1]
                .replace("<dataset>", "usage_limits").replace("<every required filter>", FILTERS)
                .replace("<source>", "sample_lake"))

    def test_the_procedure_from_start_to_answer_and_follow_up(self):
        said = self.kit("start", REQUEST, "--profile")
        self.assertIn("SETUP: READY", said)
        self.assertIn("YES NEEDED", said)                                      # the names and dates: shown, not read
        self.assertIn("SQL dialect: sqlite", said)
        said = self.kit("run", "--plan", re.search(r"run --plan (\w+)", said).group(1))
        self.assertIn("continues: same request", said)
        self.assertIn("2026-03-26", said)
        self.assertIn("Markets → division = Global Markets", said)
        self.assertIn("[Workflow 2/5 · Agree the request]", said)
        self.assertNotIn("not an analysis workspace", said)

        said = self.kit("new", "RWA by business line", "--request", REQUEST)
        script = re.search(r"Created (\S+)", said).group(1)
        path = self.root / script
        self.assertIn("runs", Path(script).parts)
        self.assertIn("CHECK FAILED", self.kit("check", script, code=1))       # not filled in yet
        written = path.read_text(encoding="utf-8")
        path.write_text(written.split("# %% Step 1", 1)[0] + "# %% Step 1" + self.example(), encoding="utf-8")

        said = self.kit("check", script)                                       # the rule's example passes as it is
        self.assertIn("CHECK PASSED", said)
        code = re.search(r"--plan (\w+)", said).group(1)
        message = said.split("-" * 40 + "\n")[1]                               # what the agent sends the analyst
        self.assertIn("**To approve:** reply `yes`", message)
        self.assertIn("```sql\nSELECT business_line", message)
        self.kit("run", script, code=2)                                        # no code: refused
        said = self.kit("run", script, "--plan", code)
        self.assertIn("ANSWERED", said)
        self.assertIn("[Workflow 4/5 · Answer]", said)
        for name in ("answer.html", "answer.xlsx", "analysis_standalone.py"):
            self.assertTrue((path.parent / name).is_file(), name)

        chart = re.search(r'`(\{"charts".*?\})`', self.rule, re.DOTALL).group(1)    # the rule's chart example draws
        (path.parent / "page.json").write_text(chart, encoding="utf-8")
        self.kit("page", script)
        self.assertIn("<svg", (path.parent / "answer.html").read_text(encoding="utf-8"))

        by_product = path.read_text(encoding="utf-8").replace("business_line", "product")   # `{top.product}`: also a
        path.write_text(by_product, encoding="utf-8")                                       # pandas method's name
        code = re.search(r"--plan (\w+)", self.kit("check", script)).group(1)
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
        self.assertIn("CHECK PASSED", self.kit("check", script))

    def test_the_usual_first_command_asked_again_opens_a_new_session(self):
        """A new conversation with the same question needs the full output, though the command carries --profile."""
        self.assertIn("## 3. Run", self.kit("start", REQUEST, "--profile"))
        self.assertIn("## 3. Run", self.kit("start", REQUEST, "--profile"))
        self.kit("start", REQUEST)
        self.assertIn("continues: same request", self.kit("start", REQUEST, "--profile"))    # adds the profile only

    def test_the_card_names_the_skill_in_use_not_the_one_suggested(self):
        self.assertNotIn("Skill: none", self.kit("start", REQUEST))
        self.assertIn("Skill: none (a free question)", self.kit("new", "Free", "--request", REQUEST))

    def test_the_rule_is_complete_by_itself(self):
        rule = self.rule
        self.assertFalse(rule.startswith("---"))                                # front matter could make it conditional
        for name in STAGES.values() if isinstance(STAGES, dict) else STAGES:
            self.assertIn(str(name).split(",")[0], rule)
        for verb in ("start", "new", "check", "run", "page", "status", "describe"):
            self.assertIn(f"kit.py {verb}", rule)
        for outcome in ("READY", "NEEDS THE ANALYST", "NEEDS THE KIT'S ADMINISTRATOR", "ASK", "NOT FOUND",
                        "CHECK FAILED", "CHECK WAITS", "CHECK PASSED", "answered", "Large extract", "page.json",
                        "YES NEEDED", "is not a yes", "A yes covers only the SQL in that one message", "glossary.md", "new conversation"):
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
