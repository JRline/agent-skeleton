"""One query tool for analysis and file extracts: every row of a result is streamed to its saved table and only a
preview reaches the model; a row limit (QUERY_MAX_ROWS) is optional and off by default."""
from unittest import mock

import pandas as pd

from agent import config
from agent.tools import TOOLS, ToolContext, dispatch

from tests.helpers import STD, TempDirs

LEAVES = f"SELECT as_of_date, location, product_id, amount FROM usage_limits WHERE scenario = 'USED' AND resource = 'RWA' AND {STD}"


class LargeResults(TempDirs):
    def ctx(self):
        d = config.RUNS_DIR / "r1"
        d.mkdir(parents=True, exist_ok=True)
        return ToolContext("r1", d)

    def query(self, sql=LEAVES, save_as="rwa_leaves", ref="sql_query-1"):
        return dispatch("sql_query", {"sql": sql, "save_as": save_as}, self.ctx(), ref)

    def test_every_row_is_saved_and_the_model_sees_a_preview(self):
        obs = self.query()
        self.assertTrue(obs["ok"], obs.get("error"))
        df = pd.read_csv(config.work_dir("r1") / "rwa_leaves.csv")
        self.assertGreater(len(df), config.QUERY_TEXT_ROWS)          # no row cap by default
        self.assertEqual(list(df.columns), ["as_of_date", "location", "product_id", "amount"])
        self.assertIn(f"rows={len(df)}", obs["result"])
        self.assertIn("saved as work/r1/rwa_leaves.csv", obs["result"])
        self.assertLess(len(obs["result"]), 3000)                     # the model sees a preview only
        stored = (config.RUNS_DIR / "r1" / "outputs" / "sql_query-1.txt").read_text()
        self.assertIn(f"the first 200 of {len(df):,} rows", stored)  # the stored text points at the whole table

    def test_an_optional_row_limit_refuses_a_larger_result_and_leaves_no_partial_table(self):
        with mock.patch.object(config, "QUERY_MAX_ROWS", 1000):
            obs = self.query()
        self.assertFalse(obs["ok"])
        self.assertIn("more than 1,000 rows (QUERY_MAX_ROWS)", obs["error"])
        self.assertEqual(list(config.work_dir("r1").glob("*.csv")), [])

    def test_an_earlier_table_is_never_overwritten(self):
        self.assertTrue(self.query(LEAVES + " AND as_of_date = '2025-04-01'")["ok"])
        obs = self.query(LEAVES + " AND as_of_date = '2025-04-02'", ref="sql_query-2")
        self.assertIn("work/r1/rwa_leaves_2.csv", obs["result"])
        self.assertTrue((config.work_dir("r1") / "rwa_leaves.csv").exists())

    def test_the_guards_still_apply(self):
        self.assertIn("Only SELECT", self.query("DROP TABLE usage_limits")["error"])
        missing = self.query("SELECT amount FROM usage_limits WHERE scenario = 'USED'")
        self.assertFalse(missing["ok"])
        self.assertIn("partition_key", missing["error"])

    def test_there_is_one_query_tool_and_it_needs_approval(self):
        self.assertNotIn("export_query", TOOLS)
        self.assertTrue(TOOLS["sql_query"].risky)
