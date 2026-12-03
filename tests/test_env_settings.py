"""Settings from the environment: typed and checked once at start (agent/config.py Settings)."""
import unittest
from pathlib import Path
from unittest import mock

from agent import config


class EnvSettings(unittest.TestCase):
    def test_defaults_without_environment(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            s = config.load_settings()
        self.assertEqual((s.sql_timeout_s, s.export_max_rows, s.skills_dir), (900, 5_000_000, None))

    def test_environment_variables_override_by_their_documented_names(self):
        env = {"SQL_TIMEOUT_S": "60", "EXPORT_MAX_ROWS": "1000", "AGENT_SKILLS": "/tmp/skills"}
        with mock.patch.dict("os.environ", env, clear=True):
            s = config.load_settings()
        self.assertEqual((s.sql_timeout_s, s.export_max_rows), (60, 1000))
        self.assertEqual(s.skills_dir, Path("/tmp/skills"))

    def test_a_bad_value_names_the_variable(self):
        for env, name in [({"SQL_TIMEOUT_S": "abc"}, "SQL_TIMEOUT_S"), ({"EXPORT_MAX_ROWS": "0"}, "EXPORT_MAX_ROWS")]:
            with mock.patch.dict("os.environ", env, clear=True), self.assertRaisesRegex(RuntimeError, name):
                config.load_settings()
