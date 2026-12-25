"""Read-only data lake: SQL guard and the local SQLite stand-in (synthetic CSVs)."""
import sqlite3

from agent import connectors, datalake
from agent.datalake import LakeError, check_select

from tests.helpers import STD, TempDirs

VIEWS = ["capital_components", "rwa_by_risk_type"]


class SqlGuard(TempDirs):
    def test_plain_select_and_cte_are_allowed(self):
        check_select("SELECT entity, period FROM capital_components WHERE period = '2026Q3';", VIEWS)
        check_select("WITH t AS (SELECT entity, SUM(rwa) AS rwa FROM rwa_by_risk_type GROUP BY entity) "
                     "SELECT * FROM t JOIN capital_components c ON c.entity = t.entity", VIEWS)

    def test_writes_and_multiple_statements_are_rejected(self):
        for sql in ["DELETE FROM capital_components",
                    "SELECT 1; DROP TABLE capital_components",
                    "UPDATE capital_components SET cet1_capital = 0",
                    "SELECT * INTO copy FROM capital_components",
                    "/* hi */ CREATE TABLE x (a)"]:
            with self.assertRaises(LakeError, msg=sql):
                check_select(sql, VIEWS)

    def test_unknown_view_is_rejected(self):
        with self.assertRaisesRegex(LakeError, "secret_view"):
            check_select("SELECT * FROM secret_view", VIEWS)

    def test_keywords_inside_strings_do_not_trip_the_guard(self):
        check_select("SELECT * FROM capital_components WHERE entity = 'Drop Bank'", VIEWS)

    def test_the_query_is_parsed_not_searched_for_keywords(self):
        """Columns named like keywords are fine; a dataset hidden in a subquery or after a comment is still found."""
        check_select("SELECT entity AS set_name, period AS copy FROM capital_components -- delete later", VIEWS)
        for sql in ["SELECT * FROM (SELECT * FROM secret_view) AS s",
                    "SELECT * FROM capital_components WHERE entity IN (SELECT entity FROM /* x */ secret_view)",
                    "WITH c AS (SELECT * FROM secret_view) SELECT * FROM c"]:
            with self.assertRaisesRegex(LakeError, "secret_view", msg=sql):
                check_select(sql, VIEWS)
        with self.assertRaisesRegex(LakeError, "Only SELECT"):
            check_select("PRAGMA table_info(capital_components)", VIEWS)

    def test_row_limits_follow_the_dialect_and_never_raise_a_query_limit(self):
        from agent.datalake import limit_sql
        self.assertEqual(limit_sql("SELECT a FROM t", 5), "SELECT a FROM t LIMIT 5")
        self.assertEqual(limit_sql("SELECT a FROM t", 5, "tsql"), "SELECT TOP 5 a FROM t")
        self.assertIn("FETCH FIRST 5 ROWS ONLY", limit_sql("SELECT a FROM t", 5, "oracle"))
        wrapped = limit_sql("SELECT a FROM t ORDER BY a LIMIT 3", 5001)
        self.assertIn("LIMIT 3", wrapped)                               # the query's own limit is kept
        self.assertTrue(wrapped.endswith("LIMIT 5001"))

    def test_required_filters_are_found_in_the_parsed_query(self):
        from agent.datalake import check_required_filters
        req = {"capital_components": [["period"], ["entity", "GROUP BY"]]}
        check_required_filters("SELECT entity, SUM(x) FROM capital_components WHERE period IN ('2026Q3') "
                               "GROUP BY entity", req)
        check_required_filters("SELECT * FROM capital_components c JOIN rwa_by_risk_type r ON c.entity = r.entity "
                               "AND c.period = '2026Q3' WHERE c.entity = 'A'", req)
        with self.assertRaisesRegex(LakeError, "period"):               # named in SELECT only: not a filter
            check_required_filters("SELECT period, entity FROM capital_components GROUP BY period, entity", req)

    def test_every_select_that_reads_a_dataset_needs_its_own_filters(self):
        """A subquery or WITH part reads the data too: without its own partition filter it scans every partition,
        and without the business filters it mixes rows (e.g. the limits' dates into a "latest" lookup)."""
        from agent.datalake import check_required_filters
        req = {"big": [["fy"], ["scenario", "GROUP BY"]]}
        ok = "fy = 'FY2025' AND scenario = 'USED'"
        check_required_filters(f"SELECT SUM(x) FROM big WHERE {ok} AND d = (SELECT MAX(d) FROM big WHERE {ok})", req)
        check_required_filters(f"WITH t AS (SELECT d, SUM(x) s FROM big WHERE {ok} GROUP BY d) SELECT MAX(s) FROM t", req)
        with self.assertRaisesRegex(LakeError, "fy in every SELECT"):
            check_required_filters(f"SELECT SUM(x) FROM big WHERE {ok} AND d = (SELECT MAX(d) FROM big "
                                   "WHERE scenario = 'USED')", req)
        with self.assertRaisesRegex(LakeError, "scenario"):
            check_required_filters(f"WITH l AS (SELECT MAX(d) m FROM big WHERE fy = 'FY2025') "
                                   f"SELECT SUM(x) FROM big WHERE {ok} AND d = (SELECT m FROM l)", req)


class Dialects(TempDirs):
    """A query is read, checked and limited in the dialect of the source it is sent to (DIALECT in connector.py)."""
    WHERE = f"WHERE {STD} AND scenario = 'USED' AND resource = 'RWA'"

    def use(self, name: str) -> None:
        connectors.OVERRIDES["sample_lake"] = {"dialect": name}

    def test_each_dialects_own_sql_is_read_and_limited_in_it(self):
        for name, columns, limit in [("tsql", "TOP 5 [product]", "TOP 9"), ("oracle", '"PRODUCT"', "FETCH FIRST 9 ROWS ONLY"),
                                     ("teradata", "TOP 5 product", "TOP 9"), ("impala", "`product`", "LIMIT 9"),
                                     ("db2", '"PRODUCT"', "FETCH FIRST 9 ROWS ONLY"), ("trino", '"product"', "LIMIT 9"),
                                     ("sqlserver", "TOP 5 [product]", "TOP 9")]:
            with self.subTest(name):
                self.use(name)
                sql = f"SELECT {columns} FROM usage_limits {self.WHERE}"
                self.assertIsNone(datalake.static_problem(sql))
                self.assertEqual(datalake.parse(sql)[1], name)
                self.assertIn(limit, datalake.limit_sql(sql, 9, name))
                self.assertIn(limit.replace("9", "10"), connectors.dataset_doc("usage_limits"))     # what the agent is told

    def test_filters_are_found_in_every_dialect(self):
        """A dialect's own syntax must not hide a missing filter, a second dataset or a write."""
        for name, quoted in [("tsql", "[{}]"), ("trino", '"{}"'), ("hive", "`{}`")]:
            self.use(name)
            q = quoted.format
            with self.subTest(name):
                bad = f"SELECT {q('product')} FROM usage_limits {self.WHERE}".replace("scenario = 'USED'", f"{q('scenario')} = {q('scenario')}")
                self.assertIn("needs a filter on scenario", datalake.static_problem(bad))
                self.assertIn("secret", datalake.static_problem(f"SELECT a FROM {q('secret')}"))
                self.assertIsNotNone(datalake.static_problem(f"DELETE FROM {q('usage_limits')}"))

    def test_a_query_no_dialect_can_read_is_not_sent(self):
        self.use("trino")
        self.assertIn("could not be read as SQL, so it is not sent", datalake.static_problem("SELECT TOP 5 FROM WHERE [x"))

    def test_an_unknown_dialect_is_named_and_stops_only_its_own_source(self):
        self.use("sybase9")
        self.assertIn("DIALECT = 'sybase9' is not a dialect", datalake.static_problem(f"SELECT product FROM usage_limits {self.WHERE}"))
        self.assertIn("sybase9", connectors.dataset_doc("usage_limits"))
        self.assertIsNone(datalake.static_problem("SELECT desk_code FROM desk_risk WHERE metric = 'VaR_1D_99'"))
        from kit import api
        self.assertIn("NEEDS THE KIT'S ADMINISTRATOR", api.status())

    def test_no_function_or_file_in_from(self):
        self.use("tsql")
        self.assertIn("no function or file in FROM", datalake.static_problem("SELECT * FROM OPENROWSET('a', 'b', 'c') AS x"))

    def test_dates_written_as_dates_are_sized_and_filtered(self):
        from kit import settle
        tree = datalake.parse("SELECT 1 FROM usage_limits WHERE as_of_date BETWEEN DATE '2026-01-01' AND CAST('2026-01-31' AS DATE)")[0]
        self.assertEqual(settle._date_range(tree.args["where"], lambda n: True, "as_of_date"), ("2026-01-01", "2026-01-31"))


USAGE_RWA = f"scenario = 'USED' AND resource = 'RWA' AND {STD}"


class SQLiteLake(TempDirs):
    def test_views_describe_and_query(self):
        lake = datalake.get_lake(None, "sample_lake")
        self.assertEqual(lake.list_datasets(), ["credit_detail", "credit_detail_dates", "credit_detail_dims", "credit_exposures",
                                               "credit_exposures_dims", "usage_limits",
                                               "usage_limits_dates", "usage_limits_dims"])
        cols = lake.describe("usage_limits")
        self.assertIn("component", cols)
        self.assertIn("amount", cols)
        df, truncated = lake.query(f"SELECT division, SUM(amount) AS rwa FROM usage_limits "
                                   f"WHERE as_of_date = '2026-03-26' AND {USAGE_RWA} GROUP BY division "
                                   f"ORDER BY division")
        self.assertEqual(df.to_dict("records")[0], {"division": "Corporate & Investment Banking", "rwa": 122815})
        self.assertFalse(truncated)

    def test_each_resource_and_version_has_its_own_latest_date(self):
        df, _ = datalake.get_lake(None, "sample_lake").query("SELECT resource, version, MAX(as_of_date) AS latest FROM usage_limits "
                                          "WHERE partition_key = 'FY2025' AND scenario = 'USED' AND method = 'BOOKED' "
                                          "AND entity = 'DemoBank Group' AND rule = 'JFSA B3' AND currency = 'JPY' "
                                          "GROUP BY resource, version ORDER BY resource, version")
        self.assertEqual(df.values.tolist(), [["Leverage exposure", "CLOSED", "2026-03-24"],
                                              ["Leverage exposure", "EARLY", "2026-03-27"],
                                              ["RWA", "CLOSED", "2026-03-26"], ["RWA", "EARLY", "2026-03-31"]])

    def test_partitions_come_from_the_catalogue(self):
        self.assertEqual(datalake.get_lake(None, "sample_lake").partitions("usage_limits"), ["FY2025"])

    def test_row_cap(self):
        df, truncated = datalake.get_lake(None, "sample_lake").query(f"SELECT * FROM usage_limits WHERE as_of_date = '2026-03-26' "
                                                  f"AND {USAGE_RWA}", max_rows=5)
        self.assertEqual(len(df), 5)
        self.assertTrue(truncated)

    def test_connection_itself_refuses_writes(self):
        conn = datalake.get_lake(None, "sample_lake").connect()
        with self.assertRaises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM usage_limits")
