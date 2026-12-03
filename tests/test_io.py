"""Lake IO: server-side row limits, metadata fetched once per session, required filters."""
from agent import config, datalake
from agent.datalake import Lake, LakeError, check_required_filters, get_lake, limit_sql

from tests.helpers import STD, TempDirs


class RecordingLake:
    """A DB-API stand-in that records the SQL the server would receive."""

    def __init__(self, rows=3):
        self.sent, self.rows, self.view_calls = [], rows, 0

    def connect(self):
        lake = self

        class Cursor:
            description = [("a",), ("b",)]

            def execute(self, sql):
                lake.sent.append(sql)

            def fetchmany(self, n):
                return [(i, i * 10) for i in range(min(n, lake.rows))]

        class Conn:
            def cursor(self):
                return Cursor()

            def close(self):
                pass

        return Conn()

    def views(self):
        self.view_calls += 1
        return ["v"]

    def lake(self, source):
        """A Lake on a connector whose connection kind is this recorder."""
        import types
        from agent.connectors import Connector, Dataset
        module = types.SimpleNamespace(connect=lambda c, login: self.connect(),
                                       list_datasets=lambda c, login: self.views(), source=lambda c: source)
        conn = Connector(name="rec", kind="rec", folder=config.EXTENSIONS_DIR, datasets={"v": Dataset("v", "rec")})
        conn.module = lambda: module
        return Lake(conn)


class LakeLimits(TempDirs):
    def test_every_query_asks_the_server_for_a_limited_number_of_rows(self):
        rec = RecordingLake()
        lake = rec.lake("rec-1")
        lake.query("SELECT a, b FROM v ORDER BY a")
        lake.describe("v")
        self.assertEqual(rec.sent[0], f"SELECT a, b FROM v ORDER BY a LIMIT {config.MAX_SQL_ROWS + 1}")
        self.assertEqual(rec.sent[1], "SELECT * FROM v LIMIT 0")             # columns only, no data rows

    def test_a_query_with_its_own_limit_is_wrapped(self):
        self.assertEqual(limit_sql("SELECT a FROM v LIMIT 10", 6), "SELECT * FROM (SELECT a FROM v LIMIT 10) AS limited_q LIMIT 6")

    def test_views_and_samples_are_fetched_once_per_session(self):
        rec = RecordingLake()
        lake = rec.lake("rec-2")
        for _ in range(3):
            lake.list_datasets()
            lake.describe("v")
        self.assertEqual(rec.view_calls, 1)
        self.assertEqual(len(rec.sent), 1)                       # one metadata query

    def test_large_views_need_their_filters(self):
        required = {"big": [["as_of_date", "fiscal_year"], ["scenario"]]}
        with self.assertRaisesRegex(LakeError, "needs a filter on as_of_date or fiscal_year"):
            check_required_filters("SELECT book, SUM(x) FROM big WHERE scenario = 'USED' GROUP BY book", required)
        with self.assertRaisesRegex(LakeError, "needs a filter on scenario"):
            check_required_filters("SELECT SUM(x) FROM big WHERE as_of_date = '2026-03-31'", required)
        check_required_filters("SELECT book, SUM(x) FROM big WHERE scenario = 'USED' "
                               "AND as_of_date IN ('2026-02-27', '2026-03-31') GROUP BY book", required)
        check_required_filters("SELECT SUM(x) FROM big WHERE fiscal_year = 'FY2025' AND scenario IN ('USED')", required)
        check_required_filters("SELECT * FROM small", required)                      # not a large view
        split = {"big": [["as_of_date"], ["scenario", "GROUP BY"]]}
        check_required_filters("SELECT scenario, SUM(x) FROM big WHERE as_of_date = '2026-03-31' GROUP BY scenario", split)
        with self.assertRaisesRegex(LakeError, r"scenario \(or GROUP BY it\)"):
            check_required_filters("SELECT SUM(x) FROM big WHERE as_of_date = '2026-03-31'", split)
        with self.assertRaisesRegex(LakeError, "as_of_date"):                         # dates must still be filtered
            check_required_filters("SELECT as_of_date, SUM(x) FROM big WHERE scenario = 'USED' GROUP BY as_of_date", split)

    def test_the_dictionary_marks_resources_and_the_lake_enforces_it(self):
        required = datalake.required_filters()["usage_limits"]
        self.assertEqual(required[0], ["partition_key"])                                     # the partition, always
        self.assertIn(["version", "GROUP BY"], required)
        self.assertIn(["method", "GROUP BY"], required)
        # the dictionary's own query for the latest dates passes: split by resource and version, partition filtered
        get_lake(None, "sample_lake").query("SELECT resource, version, MAX(as_of_date) AS latest_date FROM usage_limits "
                         "WHERE partition_key = 'FY2025' AND scenario = 'USED' AND method = 'BOOKED' AND entity = 'DemoBank Group' "
                         "AND rule = 'JFSA B3' AND currency = 'JPY' GROUP BY resource, version")
        with self.assertRaisesRegex(LakeError, "version"):                          # flash + final would double count
            get_lake(None, "sample_lake").query("SELECT SUM(amount) FROM usage_limits WHERE partition_key = 'FY2025' AND as_of_date = '2026-03-26' "
                             "AND scenario = 'USED' AND resource = 'RWA' AND method = 'BOOKED' "
                             "AND entity = 'DemoBank Group' AND rule = 'JFSA B3' AND currency = 'JPY'")


DAY = f"as_of_date = '2026-03-26' AND scenario = 'USED' AND resource = 'RWA' AND {STD}"

















