"""Limits and paths for the analysis kit's data access (docs/agent_kit.md).

Everything is read at call time as `config.<NAME>`, so tests can point the paths at a temporary folder by assigning
to these attributes. The values that may come from the environment are read once, typed and checked, by `Settings`.
"""
from __future__ import annotations

from pathlib import Path

from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

_HOME = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Every setting that may come from an environment variable (the name in each alias). A bad value, e.g.
    SQL_TIMEOUT_S=abc, stops the kit at start with the variable named, instead of failing deep inside a run."""
    model_config = SettingsConfigDict(extra="ignore")

    agent_home: Path = Field(_HOME, alias="AGENT_HOME")
    export_max_rows: int = Field(5_000_000, gt=0, alias="EXPORT_MAX_ROWS")
    extensions_dir: Path = Field(_HOME / "extensions", alias="AGENT_EXTENSIONS")
    skills_dir: Path | None = Field(None, alias="AGENT_SKILLS")
    sql_timeout_s: int = Field(900, gt=0, alias="SQL_TIMEOUT_S")


def load_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as e:
        bad = "; ".join(f"{err['loc'][0]}: {err['msg']}" for err in e.errors())
        raise RuntimeError(f"Invalid setting in the environment: {bad}") from None


_ENV = load_settings()

# ---------------------------------------------------------------- paths
ROOT = _ENV.agent_home
RUNS_DIR = ROOT / "runs"          # runtime only, not in git
SANDBOX_DIR = ROOT / "sandbox"    # the analyst's local files (inputs/); `kit run` defaults its runs/ here too

# ---------------------------------------------------------------- data (connectors and datasets: extensions/connectors/)
# Data sources are remote and read-only: nothing is ever loaded or written to them, and their data is never inside
# sandbox/ (that is the analyst's local files). Which connectors are on: CONNECTORS (default all; agent/connectors).
MAX_SQL_ROWS = 5000             # rows a query may return; more is an error that asks for aggregation in SQL
# A query result is streamed straight to a CSV (never into memory), so this cap only protects the server and the disk.
EXPORT_MAX_ROWS = _ENV.export_max_rows
LAKE_META_TTL_S = 600           # datasets, columns and partitions are cached this long (one round trip per session)
# A lake query on a large view can legitimately run for many minutes (set the driver's own timeout to match).
SQL_TIMEOUT_S = _ENV.sql_timeout_s

# ---------------------------------------------------------------- extensions
EXTENSIONS_DIR = _ENV.extensions_dir
SKILLS_DIR = _ENV.skills_dir or EXTENSIONS_DIR / "skills"


def inputs_dir() -> Path:
    return SANDBOX_DIR / "inputs"


def connectors_dir() -> Path:
    """Connectors, their dataset files and any local synthetic data. Outside SANDBOX_DIR: scripts never read it."""
    return EXTENSIONS_DIR / "connectors"
