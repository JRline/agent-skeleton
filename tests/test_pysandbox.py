"""The static check for model-written analysis code (applied by the kit's runner to every cell)."""
from agent.pysandbox import check_code

from tests.helpers import TempDirs

GOOD = """
df = tables["cap"]
df["cet1_ratio_pct"] = (df["cet1_capital"] / df["rwa"] * 100).round(2)
result = df[["period", "cet1_ratio_pct"]]
notes = "CET1 ratio per period"
print("rows", len(df))
"""


class StaticCheck(TempDirs):
    def test_normal_pandas_code_passes(self):
        self.assertIsNone(check_code(GOOD))

    def test_forbidden_patterns_are_rejected(self):
        for code in ["import os", "from pathlib import Path", "import subprocess", "import pandas.io.sql",
                     "from numpy.lib import format", "import pickle", "open('x', 'w')", "exec('1')", "eval('1')",
                     "x = df.__class__", "__import__('os')", "getattr(pd, 'read_csv')", "pd.read_sql('x', c)",
                     "pd.read_pickle('p')", "tables['a'].to_csv('out.csv')", "tables['a'].to_excel('o.xlsx')",
                     "np.save('x', 1)", "tables['a'].to_pickle('p')", "compile('1', 'x', 'exec')"]:
            self.assertIsNotNone(check_code(code), code)

    def test_standard_analysis_packages_and_reads_are_allowed(self):
        for code in ["import pandas as pd", "import numpy as np", "from datetime import date",
                     "import math, statistics", "from collections import defaultdict", "import re",
                     "from decimal import Decimal", "df = pd.read_csv('inputs/a.csv')",
                     "df = pd.read_excel('inputs/a.xlsx')"]:
            self.assertIsNone(check_code(code), code)

    def test_harmless_to_methods_are_allowed(self):
        self.assertIsNone(check_code("result = tables['a'].to_dict('records')"))
        self.assertIsNone(check_code("result = pd.to_datetime(tables['a']['d']).dt.year.to_list()"))

    def test_pandas_rename_is_allowed_but_file_renames_are_not(self):
        self.assertIsNone(check_code("result = tables['a'].rename(columns={'x': 'y'})"))
        for code in ["import os\nos.rename('a', 'b')", "from pathlib import Path\nPath('a').rename('b')",
                     "open('a').rename('b')", "import shutil\nshutil.move('a', 'b')"]:
            self.assertIsNotNone(check_code(code), code)


    def test_size_limit(self):
        self.assertIsNotNone(check_code("x = 1\n" * 5000))




