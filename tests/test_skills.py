"""Skills (Markdown step lists): parsing, and that every bundled skill names real datasets."""
from agent import config
from agent.skills import list_skills, parse_skill

from tests.helpers import TempDirs

SKILL = """---
name: demo_skill
description: Does the demo.
when_to_use: For demos.
---
## Steps
1. First step.
2. Second step.

## Checks
- A check.

## Output
One line.
"""


class Skills(TempDirs):
    def test_parse(self):
        s = parse_skill(SKILL)
        self.assertEqual((s.name, s.description), ("demo_skill", "Does the demo."))
        self.assertEqual(s.steps, ["First step.", "Second step."])
        self.assertEqual(s.checks, ["A check."])

    def test_skill_front_matter_ignores_comments(self):
        """Skills use the connectors' front-matter parser: a trailing comment is not part of the value."""
        s = parse_skill("---\nname: x\n# a note\ndatasets: usage_limits, fx_rates    # optional\n---\n"
                        "## Steps\n1. Go.\n")
        self.assertEqual((s.name, s.datasets, s.steps), ("x", ["usage_limits", "fx_rates"], ["Go."]))

    def test_bundled_skills_parse(self):
        names = {s.name for s in list_skills()}
        self.assertTrue({"usage_comparison", "usage_overview", "file_summary"} <= names)
        for s in list_skills():
            self.assertTrue(s.steps and s.checks, s.name)









class ExtensionsFitTogether(TempDirs):
    """What another model adds must load: connectors, their datasets, skills naming real datasets, templates."""

    def test_every_connector_loads_and_every_skill_names_real_datasets(self):
        from agent import connectors
        enabled = connectors.enabled()
        self.assertEqual(connectors.ERRORS, [])
        self.assertIn("usage_limits", enabled["sample_lake"].datasets)
        known = set(connectors.datasets())
        for skill in list_skills():
            self.assertLessEqual(set(skill.datasets), known, skill.name)

    def test_the_templates_parse(self):
        from agent import connectors
        conn = connectors._load(config.connectors_dir() / "_template")
        self.assertEqual((conn.kind, conn.needs_login), ("odbc", True))
        self.assertEqual(conn.datasets, {})                                  # its _template.md is skipped
        meta, _ = connectors.parse_front_matter(
            (config.connectors_dir() / "_template" / "datasets" / "_template.md").read_text(encoding="utf-8"))
        self.assertEqual(connectors._required(meta["required_filters"]), [["fiscal_year"], ["scenario", "GROUP BY"]])
        skill = parse_skill((config.SKILLS_DIR / "_template.md").read_text(encoding="utf-8"))
        self.assertEqual((skill.datasets, len(skill.steps)), (["my_dataset"], 3))
        self.assertNotIn("my_skill", [s.name for s in list_skills()])       # templates are never loaded
        self.assertNotIn("_template", connectors.all_connectors())

    def test_a_query_reads_datasets_of_one_connector(self):
        from agent.datalake import LakeError, connector_for
        self.assertEqual(connector_for("SELECT * FROM usage_limits"), "sample_lake")
        with self.assertRaisesRegex(LakeError, "no known dataset"):
            connector_for("SELECT * FROM nowhere")
