"""Data lake sign-in: the user's ID and password reach the lake and nothing else (memory only)."""

from agent import config, connectors, credentials
from agent.connectors import odbc
from agent.datalake import LakeError, get_lake

from tests.helpers import STD, TempDirs

SECRET = "s3cret-Pa55"
SQL = f"SELECT COUNT(*) AS n FROM usage_limits WHERE {STD} AND scenario = 'ALLOC' AND resource = 'RWA'"


class LakeLogin(TempDirs):
    def setUp(self):
        super().setUp()
        self.serve_mock(use=True, users={"analyst": SECRET})
        connectors.OVERRIDES["sample_lake"]["needs_login"] = True
        self.addCleanup(credentials.forget, "r1", "r2", credentials.DEFAULT)


    def test_without_a_login_the_message_says_how_to_sign_in(self):
        with self.assertRaises(LakeError) as cm:
            get_lake("r2", "sample_lake").list_datasets()
        self.assertIn("Data sign-in", str(cm.exception))


    def test_errors_that_echo_the_password_are_masked(self):
        credentials.use("r1", "sample_lake", credentials.Login("analyst", SECRET))
        self.assertEqual(credentials.scrub(f"connect failed: UID=analyst;PWD={SECRET}"),
                         "connect failed: UID=analyst;PWD=***")
        self.assertNotIn(SECRET, repr(credentials.login_for("r1", "sample_lake")))



class BrokerSignIn(TempDirs):
    """The broker tests the login while the analyst is at its window, and asks again instead of failing later."""

    def setUp(self):
        super().setUp()
        self.serve_mock(use=True, users={"analyst": SECRET})
        connectors.OVERRIDES["sample_lake"]["needs_login"] = True
        self.addCleanup(credentials.forget, credentials.DEFAULT)

    def serve(self, passwords):
        import contextlib
        import io
        from kit import api, broker
        answers = iter(passwords)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            broker.serve(api.state_dir(), api.runs_dir(), ask=lambda _: "analyst",
                         ask_secret=lambda _: next(answers), stop=lambda: True)
        return out.getvalue(), answers

    def test_a_wrong_password_is_asked_again(self):
        printed, left = self.serve(["wrong", SECRET, "unused"])
        self.assertIn("Sign-in to sample_lake failed", printed)
        self.assertIn("Signed in to sample_lake as analyst", printed)
        self.assertIn("Broker ready", printed)
        self.assertEqual(next(left), "unused")                       # asked exactly twice
        self.assertNotIn("wrong", printed)

    def test_three_wrong_passwords_stop_the_broker(self):
        from kit import api, broker
        printed, _ = self.serve(["bad1", "bad2", "bad3"])
        self.assertIn("Broker not started", printed)
        self.assertNotIn("Broker ready", printed)
        self.assertFalse(broker.address_file(api.state_dir()).exists())
        self.assertIsNone(credentials.login_for(None, "sample_lake"))  # a refused login is not kept

    def test_a_rejected_login_while_serving_is_asked_again(self):
        import re
        import time
        from kit import api, approval, broker
        book = approval.new_book()                                      # a run the analyst approved for this query
        book["runs"]["t"] = {"allowed": [re.escape(SQL.strip())], "at": time.monotonic()}
        request = {"sql": SQL, "path": str(api.runs_dir() / "r" / "q.csv"), "run": "t"}
        credentials.use(credentials.DEFAULT, "sample_lake", credentials.Login("analyst", "expired"))
        (api.runs_dir() / "r").mkdir(parents=True)
        asked = []

        def relogin(name):
            asked.append(name)
            credentials.use(credentials.DEFAULT, name, credentials.Login("analyst", SECRET))
            return True
        out = broker.handle(request, api.runs_dir(), relogin, None, book)
        self.assertTrue(out["ok"], out)
        self.assertEqual(asked, ["sample_lake"])
        out = broker.handle(request, api.runs_dir(), lambda name: False, None, book)
        self.assertTrue(out["ok"], out)                                 # signed in now: not asked again


class FakeDriver:
    """A stand-in for pyodbc whose driver reads braces as part of the value (as some do): it accepts the sign-in
    only when the password arrives exactly as typed, under the keywords it knows."""
    class Error(Exception):
        pass

    def __init__(self, keywords=("UID", "PWD")):
        self.keywords, self.tried = keywords, []

    def drivers(self):
        return ["Lake ODBC Driver"]

    def connect(self, text):
        self.tried.append(text)
        parts = dict(p.split("=", 1) for p in text.split(";") if "=" in p)
        if parts.get(self.keywords[0]) == "analyst" and parts.get(self.keywords[1]) == SECRET:
            return type("Conn", (), {"close": lambda self: None})()
        raise self.Error(f"[28000] Login failed for user. Connection string: {text}")


class SignInForms(TempDirs):
    """Production: a correct password refused because of how the sign-in is written into the connection string."""

    def setUp(self):
        super().setUp()
        import sys
        from unittest import mock
        from agent.connectors import Connector
        self.driver = FakeDriver(("User", "Password"))              # wants other keywords, values as typed
        self.conn = Connector(name="lake", kind="odbc", folder=config.EXTENSIONS_DIR, needs_login=True,
                              settings={"connection_string": "DRIVER={Lake ODBC Driver};SERVER=s"})
        for p in (mock.patch.dict(sys.modules, {"pyodbc": self.driver}),
                  mock.patch.object(connectors, "enabled", lambda: {"lake": self.conn})):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(credentials.forget, credentials.DEFAULT)

    def test_the_login_form_is_set_per_connector(self):
        login = credentials.Login("analyst", SECRET)
        self.assertTrue(odbc.connection_string(self.conn, login).endswith(f"UID=analyst;PWD={SECRET}"))
        self.conn.settings.update(login_keywords=("User", "Password"), login_quoting="braces")
        self.assertTrue(odbc.connection_string(self.conn, login).endswith("User={analyst};Password={" + SECRET + "}"))

    def test_signin_test_finds_the_form_the_driver_accepts(self):
        import contextlib
        import io
        from kit import broker
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            lines = broker.signin_test(["lake"], ask=lambda _: "analyst", ask_secret=lambda _: SECRET,
                                       confirm=lambda _: True)
        self.assertEqual(lines, ["LOGIN_KEYWORDS = ('User', 'Password')", 'LOGIN_QUOTING = "plain"'])
        self.assertIn("UID=/PWD=, plain: refused", out.getvalue())
        self.assertNotIn(SECRET, out.getvalue())                       # masked in the driver's echoed error
        self.assertEqual(len(self.driver.tried), 3)                    # stopped at the first form that worked
        self.assertIsNone(credentials.login_for(None, "lake"))         # nothing kept after the test

    def test_signin_test_asks_before_each_further_try(self):
        import contextlib
        import io
        from kit import broker
        with contextlib.redirect_stdout(io.StringIO()):
            lines = broker.signin_test(["lake"], ask=lambda _: "analyst", ask_secret=lambda _: SECRET,
                                       confirm=lambda _: False)
        self.assertEqual((lines, len(self.driver.tried)), ([], 1))     # one try only: accounts may lock

    def test_broker_check_opens_a_real_connection(self):
        from kit import broker
        credentials.use(credentials.DEFAULT, "lake", credentials.Login("analyst", SECRET))
        self.assertIn("Login failed", broker.login_problem("lake"))   # UID/PWD: refused by this driver
        self.conn.settings["login_keywords"] = ("User", "Password")
        self.assertIsNone(broker.login_problem("lake"))
        self.conn.settings["login_quoting"] = "braces"
        self.assertIn("Login failed", broker.login_problem("lake"))   # braces become part of the password


class OdbcTemplate(TempDirs):
    def test_the_connection_string_carries_the_users_login_safely(self):
        from agent.connectors import Connector, odbc
        conn = Connector(name="lake", kind="odbc", folder=config.EXTENSIONS_DIR,
                         settings={"connection_string": "DRIVER={D};SERVER=s"})
        self.assertEqual(odbc.connection_string(conn, credentials.Login("analyst", "pa55")),
                         "DRIVER={D};SERVER=s;UID=analyst;PWD=pa55")                # plain: no braces by default
        with self.assertRaisesRegex(RuntimeError, "cannot carry"):
            odbc.connection_string(conn, credentials.Login("analyst", "pa;ss"))      # would break the string
        conn.settings["login_quoting"] = "braces"
        text = odbc.connection_string(conn, credentials.Login("analyst", "pa;ss}x"))
        self.assertEqual(text, "DRIVER={D};SERVER=s;UID={analyst};PWD={pa;ss}}x}")   # ; and } cannot break out

    def test_an_odbc_connector_without_a_connection_string_says_so(self):
        from agent.connectors import Connector, odbc
        conn = Connector(name="lake", kind="odbc", folder=config.EXTENSIONS_DIR)
        with self.assertRaisesRegex(RuntimeError, "no CONNECTION_STRING"):
            odbc.connection_string(conn, None)

    def test_a_connector_without_a_connection_is_reported_at_load_with_the_reason(self):
        from pathlib import Path
        from unittest import mock
        root = Path(self._tmp) / "conns"
        cases = {"lower": 'KIND = "odbc"\nconnection_string = "DRIVER={D};SERVER=s"\n',
                 "near": 'KIND = "odbc"\nCONN_STR = "DRIVER={D};SERVER=s"\n',
                 "dsn": 'KIND = "odbc"\nDSN = "LakeDSN"\n', "nokind": 'DESCRIPTION = "Synthetic."\n'}
        for name, body in cases.items():
            (root / name).mkdir(parents=True)
            (root / name / "connector.py").write_text(body, encoding="utf-8")
        (root / "old").mkdir()
        (root / "old" / "connector.md").write_text("---\nkind: odbc\n---\n", encoding="utf-8")
        with mock.patch.dict("os.environ", {"LAKE_ODBC": "DRIVER={D};SERVER=s"}):
            errors = {}
            for name in [*cases, "old"]:
                try:
                    connectors._load(root / name)
                except (ValueError, FileNotFoundError) as e:
                    errors[name] = str(e)
        self.assertNotIn("dsn", errors)                                    # DSN = "<name>" is enough
        self.assertIn("Rename connection_string to CONNECTION_STRING", errors["lower"])
        self.assertIn("Rename CONN_STR", errors["near"])
        self.assertIn("LAKE_ODBC is set in the environment but not read", errors["near"])
        self.assertIn("no KIND", errors["nokind"])
        self.assertIn("connector.md is no longer read", errors["old"])

    def test_pyodbc_gets_the_connection_string_and_nothing_else(self):
        """No readonly, autocommit or timeout attributes: some drivers reject them."""
        import sys
        import types
        from unittest import mock
        from agent.connectors import Connector
        calls = []
        fake = types.SimpleNamespace(connect=lambda *a, **k: calls.append((a, k)) or object(), Error=Exception,
                                     drivers=lambda: [])
        conn = Connector(name="lake", kind="odbc", folder=config.EXTENSIONS_DIR,
                         settings={"connection_string": "DRIVER={D};SERVER=s"})
        with mock.patch.dict(sys.modules, {"pyodbc": fake}):
            odbc.connect(conn, credentials.Login("analyst", "p"))
        self.assertEqual(calls, [(("DRIVER={D};SERVER=s;UID=analyst;PWD=p",), {})])

    def test_a_dsn_alone_makes_the_connection_string(self):
        from agent.connectors import Connector
        conn = Connector(name="lake", kind="odbc", folder=config.EXTENSIONS_DIR, settings={"dsn": "LakeDSN"})
        self.assertEqual(odbc.connection_string(conn, credentials.Login("a", "p")), "DSN=LakeDSN;UID=a;PWD=p")

    def test_a_missing_dsn_names_the_driver_and_what_is_installed(self):
        from agent.connectors import Connector, odbc
        conn = Connector(name="lake", kind="odbc", folder=config.EXTENSIONS_DIR,
                         settings={"connection_string": "Driver={Lake ODBC 2.1};Server=s;Database=d"})
        text = odbc.driver_help(conn, ["Lake ODBC Driver 2.1", "SQLite3"])
        self.assertIn("'Lake ODBC 2.1'", text)
        self.assertIn("Installed drivers: Lake ODBC Driver 2.1, SQLite3", text)
        conn.settings["connection_string"] = "SERVER=s;DATABASE=d"
        self.assertIn("neither DRIVER", odbc.driver_help(conn, []))

    def test_a_custom_connector_is_its_own_connection_code(self):
        from pathlib import Path
        from agent import connectors
        folder = Path(self._tmp) / "my_lake"
        (folder / "datasets").mkdir(parents=True)
        (folder / "connector.py").write_text('KIND = "custom"\nDESCRIPTION = "Synthetic."\n'
                                             'def list_datasets(connector, login=None):\n    return ["a"]\n', encoding="utf-8")
        conn = connectors._load(folder)
        self.assertEqual((conn.name, conn.kind, conn.description), ("my_lake", "custom", "Synthetic."))
        self.assertEqual(conn.module().list_datasets(conn), ["a"])
