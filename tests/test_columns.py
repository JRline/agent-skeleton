"""The column list of a data specification, and the kit on a dataset that has nothing to do with the bundled samples.

The dataset here (ferry crossings) shares no column, value or subject with the sample connectors, so a name or a word list
left in the kit's generic parts shows up as a failure."""
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent import config, connectors, datalake
from agent.connectors import columns
from kit import api, approval, brief, commands, gate, runner, scan, sqllist
from tests.helpers import TempDirs

SPEC = '''---
name: crossings
description: Ferry crossings per day, ship and route, in thousands of passengers.
date_column: sailed_on
required_filters: `season`, `status` (or GROUP BY)
default_filters: status = 'FINAL'
---
### Grain and keys
- One row per season, status, day, ship and route. {padding}
### Columns
- `season` (text): the sailing season. Fixed: `S24`, `S25`
- `status` (text): how final the count is. Fixed: `FINAL` (checked), `DRAFT` (may still change)
- `coast` (text): where the route starts. Fixed: `North Coast`, `South Coast`
- `sailed_on` (date YYYYMMDD): the day of the crossing. Scan
- `route_name` (text): the route. Scan, also filter on `coast`
- `ship_name` (text): the ship. Scan
- `passengers` (number): the measure, in thousands
- `load_id` (text): technical key, not for analysis
'''
ROWS = [f"{s},{st},{c},{d},{r},{sh},{n},L{i}" for i, (s, st, c, d, r, sh, n) in enumerate(
    (s, st, c, d, r, sh, 10 + k)
    for s in ("S24", "S25") for st in ("FINAL", "DRAFT")
    for c, r, sh, k in (("North Coast", "Gull Bay Link", "Aster", 1), ("North Coast", "O'Hara Sound", "Birch", 2),
                        ("South Coast", "Palm Run", "Aster", 3))
    for d in (("20240601", "20240602") if s == "S24" else ("20250601", "20250602")))]
WITHIN = "season = 'S25' AND status = 'FINAL'"
SHIPS = f"SELECT DISTINCT ship_name FROM crossings WHERE {WITHIN}"


class Ferry(TempDirs):
    def setUp(self):
        super().setUp()
        gate.asked.clear()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name) / "connectors" / "ferries"
        (folder / "datasets").mkdir(parents=True)
        (folder / "data").mkdir()
        (Path(tmp.name) / "skills").mkdir()
        (folder / "connector.py").write_text('NAME = "ferries"\nKIND = "sqlite"\nDATA = "data"\n', encoding="utf-8")
        self.file = folder / "datasets" / "crossings.md"
        self.file.write_text(SPEC.format(padding=""), encoding="utf-8")
        (folder / "data" / "crossings.csv").write_text(
            "season,status,coast,sailed_on,route_name,ship_name,passengers,load_id\n" + "\n".join(ROWS), encoding="utf-8")
        for name, value in (("EXTENSIONS_DIR", Path(tmp.name)), ("SKILLS_DIR", Path(tmp.name) / "skills")):
            patch = mock.patch.object(config, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def yes(self, said: str) -> str:
        script, code = re.search(r"kit(?:\.py)? run (?:(\S+) )?--plan (\w+)", said).groups()
        return commands.run(code, str(api.runs_dir().parent / script) if script else None)["text"]

    def script(self, steps: str, answer: str = 'answer("""Done.""")') -> str:
        text = api.scaffold("Test").split("# %% Step 1")[0] + steps + "\n\n# %% Answer\n" + answer + "\n"
        return str(api._new_script("Test", text))


class ReadingTheList(Ferry):
    def test_each_mark_is_read(self):
        ds = connectors.datasets()["crossings"]
        self.assertEqual(connectors.ERRORS, [])
        self.assertEqual({c.name: c.kind for c in ds.columns.values()}, {
            "season": "fixed", "status": "fixed", "coast": "fixed", "sailed_on": "scan", "route_name": "scan",
            "ship_name": "scan", "passengers": "", "load_id": ""})
        self.assertEqual(ds.column("STATUS").values, {"FINAL": "checked", "DRAFT": "may still change"})
        self.assertEqual(ds.column("route_name").filters, ["coast"])
        self.assertEqual(str(ds.day("20250601")), "2025-06-01")

    def test_a_mistake_is_reported_with_its_line_and_stops_nothing(self):
        text = SPEC.format(padding="").replace("Fixed: `S24`, `S25`", "Fixed: S24, S25").replace("`coast`\n", "`shore`\n").replace(
            "- `load_id` (text): technical key", "- `ship_name` (text): technical key")
        self.file.write_text(text, encoding="utf-8")
        self.assertIn("crossings", connectors.datasets())
        said = "\n".join(connectors.ERRORS)
        line = next(n for n, row in enumerate(text.splitlines(), 1) if row.startswith("- `season`"))
        self.assertIn(f"line {line}: `season` is Fixed but no value can be read", said)
        self.assertIn("`ship_name` is listed twice", said)
        self.assertIn("also filters on shore, which the Columns list does not have", said)
        self.assertIn("Columns: ", api.status())

    def test_the_list_and_the_front_matter_must_agree(self):
        self.file.write_text(SPEC.format(padding="").replace("status = 'FINAL'", "status = 'CHECKED'").replace(
            "- `season` (text)", "- `year` (text)"), encoding="utf-8")
        connectors.datasets()
        said = "\n".join(connectors.ERRORS)
        self.assertIn("required_filters names season", said)
        self.assertIn("status = 'CHECKED', which is not one of its Fixed values", said)

    def test_ways_of_writing_it(self):
        got, wrong = columns.read("### Columns\n* `a` (text): one\n  that wraps. Fixed values: `x`,\n  `y`\n- b: two. Scan.\n"
                                  "- `c`（text）：三。Scan\n- `d`: Scan the paper by hand\n### Notes\n- `e`: not a column")
        self.assertEqual(wrong, [])
        self.assertEqual([(c.name, c.kind, list(c.values)) for c in got.values()],
                         [("a", "fixed", ["x", "y"]), ("b", "scan", []), ("c", "scan", []), ("d", "", [])])
        self.assertIn("not all listed", columns.read("### Columns\n- `a`: x. Fixed: `1`, `2`, ...")[1][0])

    def test_start_prints_the_columns_of_a_long_file(self):
        self.file.write_text(SPEC.format(padding="x" * 1500 + "\n### History\n- old"), encoding="utf-8")
        said = commands.start("Passengers by ship for S25", profile=False)["text"]
        self.assertIn("- `coast` (text): one of `North Coast`, `South Coast`", said)
        self.assertIn("- `route_name` (text): values read from the data, also filter on coast", said)


class FixedAndScan(Ferry):
    def test_a_fixed_value_needs_no_query_and_another_is_refused(self):
        self.assertIn("USE", api.find(["north coast"]))
        self.assertIn("Use coast = 'North Coast'", api.lookup("crossings", "coast", ["north coast"]))
        self.assertEqual(gate.asked, [])
        out = commands.query(f"SELECT SUM(passengers) AS n FROM crossings WHERE {WITHIN} AND coast = 'West Coast'", "Passengers")
        self.assertFalse(out["ok"])
        self.assertIn("not one of the values the data specification of crossings lists: 'North Coast', 'South Coast'", out["text"])

    def test_a_scan_needs_every_required_filter_and_its_own(self):
        for sql, missing in (
                ("SELECT DISTINCT ship_name FROM crossings WHERE status = 'FINAL'", "season"),
                ("SELECT status, ship_name FROM crossings WHERE season = 'S25' GROUP BY status, ship_name", "status"),
                (f"SELECT route_name, COUNT(*) AS n FROM crossings WHERE {WITHIN} GROUP BY route_name", "coast")):
            with self.subTest(missing=missing):
                out = commands.query(sql, why="names")
                self.assertFalse(out["ok"])
                self.assertIn(f"crossings needs a filter on {missing}", out["text"])
                self.assertIn("NEEDS A FILTER", out["text"])
        out = commands.query(SHIPS, why="names")
        self.assertIn("YES NEEDED", out["text"])
        self.assertIn("Aster", self.yes(out["text"]))

    def test_a_column_without_a_mark_is_never_listed(self):
        for what in ("load_id", "*"):
            out = commands.query(f"SELECT {what} FROM crossings WHERE {WITHIN}", why="look")
            self.assertFalse(out["ok"])
            self.assertIn("neither Fixed nor Scan", out["text"])
        with self.assertRaisesRegex(ValueError, "neither Fixed nor Scan"):
            api.lookup("crossings", "load_id", [])
        self.assertTrue(commands.query(f"SELECT COUNT(DISTINCT load_id) AS n FROM crossings WHERE {WITHIN}", why="look")["ok"])

    def test_the_agent_writes_the_scan_not_the_kit(self):
        self.assertRegex(api.lookup("crossings", "route_name", ["gull"]),
                         "Write one query yourself, in sqlite SQL.*season, status, coast")
        self.assertEqual(gate.asked, [])

    def test_names_count_only_for_the_filters_they_were_read_under(self):
        ask = lambda season: commands.query(f"SELECT SUM(passengers) AS n FROM crossings WHERE season = '{season}' AND "
                                            "status = 'FINAL' AND ship_name = 'Aster'", "Passengers")
        self.assertIn("Look first: the values of `ship_name`", ask("S25")["text"])
        self.yes(commands.query(SHIPS, why="names")["text"])
        self.assertTrue(ask("S25")["ok"])
        out = ask("S24")
        self.assertFalse(out["ok"])
        self.assertIn("only for season = S25, status = FINAL", out["text"])

    def test_scope_leaves_dates_out(self):
        self.assertEqual(scan.scope(SHIPS + " AND sailed_on = '20250601'", "crossings"), {"season": ["S25"], "status": ["FINAL"]})

    def test_a_date_is_read_in_the_form_the_list_names(self):
        from kit import query
        said = " ".join(query.notes(f"SELECT COUNT(*) AS n FROM crossings WHERE {WITHIN} AND sailed_on BETWEEN '20250601' AND '20250901'"))
        self.assertIn("It covers 93 days", said)
        nested = f"WITH a AS (SELECT ship_name FROM crossings WHERE {WITHIN} AND sailed_on = '20250601' GROUP BY ship_name) SELECT * FROM a"
        self.assertNotIn("No fixed range", " ".join(query.notes(nested)))
        import pandas as pd
        self.assertEqual(runner._figures(pd.Series([202506, 202507])), ["202506", "202507"])
        self.assertEqual(runner._figures(pd.Series([20250601])), ["20250601"])
        self.assertEqual(runner._figures(pd.Series([202506, 202599])), ["202,506", "202,599"])


class NotInTheList(Ferry):
    """The list recommends columns. One it leaves out is pointed out to the analyst, and never refused for that."""

    def setUp(self):
        super().setUp()
        self.file.write_text(SPEC.format(padding="").replace("- `ship_name` (text): the ship. Scan\n", ""), encoding="utf-8")

    def noted(self, out: dict) -> None:
        self.assertTrue(out["ok"], out["text"])
        self.assertIn("Not in the data specification's column list: ship_name.", out["text"])
        self.assertIn("A listed column is recommended where one fits", out["text"])

    def test_a_query_to_look_around(self):
        out = commands.query(SHIPS, why="names")
        self.noted(out)
        self.assertIn("Aster", self.yes(out["text"]))

    def test_the_answer_of_one_query(self):
        out = commands.query(f"SELECT UPPER(ship_name) AS ship_name, SUM(passengers) AS n FROM crossings WHERE {WITHIN} "
                             "AND ship_name = 'Aster' GROUP BY ship_name", "Aster")
        self.noted(out)
        self.assertIn("48", self.yes(out["text"]))

    def test_a_query_with_values_filled_in(self):
        out = commands.query(self.script(STEP1.replace("route_name", "coast") + f'rows = run_sql(f"""SELECT ship_name, SUM(passengers) '
                                         f'AS n FROM crossings WHERE {WITHIN} AND coast IN ({{sql_list(names)}}) GROUP BY ship_name""", '
                                         'source="ferries")'))
        self.noted(out)

    def test_the_kits_own_commands(self):
        said = api.lookup("crossings", "ship_name", ["aster"])
        self.assertIn("RECOMMENDATION: ship_name is not in the column list", said)
        self.assertIn("go on with ship_name", said)
        self.assertIn("Not in the data specification's column list: ship_name", api.profile(
            "crossings", scan=True, where=["season=S25", "ship_name=Aster"]))

    def test_required_filters_still_hold(self):
        out = commands.query("SELECT DISTINCT ship_name FROM crossings WHERE status = 'FINAL'", why="names")
        self.assertFalse(out["ok"])
        self.assertIn("NEEDS A FILTER", out["text"])

    def test_a_result_name_is_not_a_column(self):
        from kit import query
        self.assertEqual(query.unlisted(f"WITH t AS (SELECT coast, SUM(passengers) AS n FROM crossings WHERE {WITHIN} GROUP BY coast) "
                                        "SELECT coast, n AS n FROM t ORDER BY n"), [])


class NoSampleWords(Ferry):
    def test_an_unknown_name_in_lower_case_is_never_dropped(self):
        self.assertEqual(brief.request_names("passengers on the north harbour route", None), ["north harbour"])
        self.assertEqual(brief.request_names("passengers by route and ship for each season", None), [])
        self.assertEqual(brief.request_names("which north coast routes lost passengers between June and Jul 2025", None), ["north coast"])
        said = commands.start("How many passengers used the green lantern pier in S25?", profile=False)["text"]
        self.assertRegex(said, r"WORDS THE KIT DOES NOT KNOW: green, lantern, pier")

    def test_the_whole_way_to_an_answer(self):
        said = commands.start("Passengers by ship in S25, Final")["text"]
        self.assertNotIn("YES NEEDED", said)                           # no small view to read
        self.assertIn("FINAL", said)
        out = commands.query(f"SELECT ship_name, SUM(passengers) AS passengers FROM crossings WHERE {WITHIN} "
                             "GROUP BY ship_name ORDER BY passengers DESC", "Passengers by ship, S25, final, thousands")
        self.assertTrue(out["ok"], out["text"])
        self.assertIn("One row for each ship_name", out["text"])
        self.assertIn("- Aster: 48\n- Birch: 24", self.yes(out["text"]))      # two days, the final count only


STEP1 = f'''# %% Step 1: Routes
found = run_sql("""SELECT route_name, SUM(passengers) AS n FROM crossings WHERE {WITHIN} GROUP BY route_name""", source="ferries")
names = found["route_name"].tolist()

# %% Step 2: Days
'''
MAIN = f"SELECT route_name, sailed_on, SUM(passengers) AS n FROM crossings WHERE {WITHIN} AND route_name "


class OneQueryPerList(Ferry):
    def test_the_whole_list_goes_in_one_query(self):
        path = self.script(STEP1 + f'rows = run_sql(f"""{MAIN}IN ({{sql_list(names)}}) GROUP BY route_name, sailed_on""", '
                           'source="ferries")\ncount = len(rows)', 'answer("""{count} rows.""", tables={"Rows": rows})')
        out = commands.query(path)
        self.assertTrue(out["ok"], out["text"])
        self.assertIn("the whole list of values from an earlier step, in this one query", out["text"])
        said = self.yes(out["text"])
        self.assertIn("6 rows.", said)                                    # three routes, one with a quote in its name
        import json
        record = json.loads((Path(path).parent / "record.json").read_text(encoding="utf-8"))
        self.assertEqual(len(record["queries"]), 2)
        self.assertIn("def sql_list(", (Path(path).parent / "analysis_standalone.py").read_text(encoding="utf-8"))

    def test_a_query_per_value_is_refused(self):
        one = f'run_sql(f"""{MAIN}= \'{{n}}\' GROUP BY route_name, sailed_on""", source="ferries")'
        for code in (f"parts = [{one} for n in names]", f"for n in names:\n    rows = {one}", f"def load(n):\n    return {one}",
                     "parts = list(map(run_sql, names))", "\n".join(
                         f'r{i} = run_sql("""{MAIN}= \'{v}\' GROUP BY route_name, sailed_on""", source="ferries")'
                         for i, v in enumerate("ABC"))):
            with self.subTest(code=code[:40]):
                out = commands.query(self.script(STEP1 + code))
                self.assertFalse(out["ok"])
                self.assertIn("One query takes the whole list", out["text"])

    def test_what_a_loop_goes_over_is_read_once(self):
        path = self.script(f"""# %% Step 1: Sum
total = 0
for n in run_sql(\"\"\"SELECT SUM(passengers) AS n FROM crossings WHERE {WITHIN}\"\"\", source="ferries")["n"]:
    total += n""")
        self.assertTrue(commands.query(path)["ok"])

    def test_required_filters_hold_with_a_list(self):
        out = commands.query(self.script(STEP1 + 'rows = run_sql(f"""SELECT route_name FROM crossings WHERE route_name IN '
                                         '({sql_list(found["route_name"])}) GROUP BY route_name""", source="ferries")'))
        self.assertFalse(out["ok"])
        self.assertIn("crossings needs a filter on season", out["text"])

    def test_the_list_as_sql(self):
        self.assertEqual(sqllist.sql_list(["a", "O'Hara", "a", None, float("nan"), 3]), "'a', 'O''Hara', 3")
        for bad, said in (([], "empty"), (range(1001), "more than some databases"), (["a\\"], "backslash")):
            with self.assertRaisesRegex(ValueError, said):
                sqllist.sql_list(bad)

    def test_a_sign_in_source_accepts_the_list_and_nothing_else(self):
        query = f"{MAIN}IN ({{sql_list(names)}}) GROUP BY route_name"
        with mock.patch.object(datalake, "needs_login", lambda: ["ferries"]):
            allowed, problems = approval.read(f'run_sql(f"""{query}""", source="ferries")')
        self.assertEqual(problems, [])
        filled = lambda value: query.replace("{sql_list(names)}", value)
        self.assertTrue(approval.allows(allowed, filled(sqllist.sql_list(["Palm Run", "O'Hara Sound"]))))
        self.assertFalse(approval.allows(allowed, filled("'a') OR (1=1")))


if __name__ == "__main__":
    unittest.main()
