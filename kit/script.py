"""The calls an analysis script makes: run_sql (with sql_list for a list of values), read_input and answer.

This file is what a script gets when it is run on its own (`python analysis.py`, outside any coding agent): it
queries directly, asking for the password once if the source needs a login. Under `kit run` the isolated process
gets its own versions of these calls instead (kit/_child.py), which send each query back to the runner to be
checked and recorded. A script is written the same way for both.
"""
from __future__ import annotations

import getpass
import inspect
import os
import tempfile
from pathlib import Path

import pandas as pd

from agent import config, credentials, datalake
from kit.answer import fill
from kit.sqllist import sql_list  # noqa: F401 - scripts import it from here


def run_sql(sql: str, source: str | None = None) -> pd.DataFrame:
    """One read-only SELECT. `source` (a connector name) is optional: the datasets a query reads decide it."""
    lake = datalake.lake_for(sql)
    if source and source != lake.connector.name:
        raise datalake.LakeError(f"The query reads {lake.connector.name} datasets, not {source}.")
    if lake.connector.needs_login and lake.login is None:
        _sign_in(lake.connector.name)
        lake = datalake.lake_for(sql)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "result.csv"
        lake.export(sql, path)
        return pd.read_csv(path)


def read_input(name: str, **kwargs) -> pd.DataFrame:
    """One of the user's input files (CSV, Excel or JSON) by file name."""
    return load_table(config.inputs_dir(), name, **kwargs)


def answer(template: str, tables: dict | None = None) -> str:
    """Print the answer with each {variable} filled from the script, and its tables."""
    text, _ = fill(template, inspect.currentframe().f_back.f_globals)
    print(text.strip())
    for title, table in (tables or {}).items():
        print(f"\n{title}\n{table}")
    return text


def load_table(folder: Path, name: str, **kwargs) -> pd.DataFrame:
    full = (folder / name).resolve()
    if folder.resolve() not in full.parents:
        raise PermissionError(f"{name}: read input files by name, e.g. 'mapping.csv'.")
    suffix = full.suffix.lower()
    if suffix == ".csv":
        return pd.read_csv(full, **kwargs)
    if suffix in (".xlsx", ".xlsm", ".xls"):
        return pd.read_excel(full, **kwargs)
    if suffix == ".json":
        return pd.read_json(full, **kwargs)
    raise ValueError(f"{name}: not a table file (CSV, Excel or JSON).")


def _sign_in(connector: str) -> None:
    """Asked once per source per process; held in memory only (agent/credentials.py)."""
    user = os.getenv("ANALYSIS_USER") or input(f"User ID for {connector}: ")
    credentials.use(credentials.DEFAULT, connector,
                    credentials.Login(user, getpass.getpass(f"Password for {user} on {connector}: ")))
