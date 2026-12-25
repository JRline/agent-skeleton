"""Connectors and their datasets, loaded from extensions/connectors/ (docs/extensions.md).

A connector is one connection to a data source (a server, a database, the local synthetic lake): a folder with
`connector.py` (upper-case constants: NAME, KIND, DESCRIPTION, NEEDS_LOGIN, ABOUT (notes every dataset shares) and the
kind's settings, e.g. CONNECTION_STRING and DIALECT for odbc) and `datasets/<name>.md`, one file per dataset (a table
or view: its meaning, filters and columns). The connection code is a built-in kind in this package (`sqlite`, `mock`,
`odbc`), or, with KIND = "custom", the functions below defined in connector.py itself.

A kind module provides:
  connect(connector, login) -> DB-API connection (read-only)
  list_datasets(connector, login) -> names the server has
  partitions(connector, dataset, column, login) -> values        (optional: from catalogue metadata)
  limit_sql(sql, n) -> sql                                       (optional: the dialect's row limit)
  source(connector) -> str                                       (optional: identifies the server, for caching)

Settings: CONNECTORS (comma-separated names; default every folder not starting with "_") picks the enabled ones.
A connection is set only in its connector.py, never in an environment variable: one process connects to several
sources at once, each with its own connection string or URL.
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from .. import config
from . import columns as _columns
from .columns import FIXED, SCAN, Column

ERRORS: list[str] = []                 # connectors that could not be loaded (shown in the UI, never fatal)
OVERRIDES: dict[str, dict] = {}        # name -> settings set in code (tests: a mock server's port, a data copy)


def parse_front_matter(text: str) -> tuple[dict, str]:
    """`---` / `key: value` lines / `---`, then the body. Shared by skills and datasets; a line starting
    with # and a trailing " # comment" are ignored."""
    m = re.match(r"---\s*\n(.*?)\n---\s*\n?(.*)", text, flags=re.S)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.lstrip().startswith("#"):
            key, value = line.split(":", 1)
            meta[key.strip()] = value.split(" #", 1)[0].strip()
    return meta, m.group(2)


def _required(spec: str) -> list[list[str]]:
    """`a` or `b`, `c` (or GROUP BY) -> [["a", "b"], ["c", "GROUP BY"]]: every group must be filtered on one of its
    columns; a group marked (or GROUP BY) may instead be split by in GROUP BY."""
    groups = []
    for part in [p for p in spec.split(",") if p.strip()]:
        cols = re.findall(r"`([^`]+)`", part) or [part.strip(" .")]
        groups.append(cols + (["GROUP BY"] if re.search(r"group by", part, re.I) else []))
    return [g for g in groups if g and g[0]]


COLUMNS_SHOWN = 40           # a longer column list is printed by `kit start` as names only
SHORT_BODY = 1_500           # characters: a file this small is printed whole by `kit start`


@dataclass
class Dataset:
    name: str
    connector: str
    description: str = ""
    partition_column: str = ""
    required: list[list[str]] = field(default_factory=list)
    defaults: str = ""
    body: str = ""                     # meaning, grain, filters, columns: what describe_dataset returns
    dimensions: list[list[str]] = field(default_factory=list)   # hierarchies, top first: names to look up
    dictionary: str = ""               # a dataset to look dimension values up in (a small dimension view)
    date_column: str = ""              # the as-of date column
    dates: str = ""                    # a small view of the dates loaded: `<view> by <col>, <col>` (`kit profile`)
    columns: dict[str, Column] = field(default_factory=dict)    # the list at the end of the file ({}: it has none)

    def column(self, name: str) -> Column | None:
        """A column of the list, by name in any case; None when the file has no list or does not name it."""
        return next((c for c in self.columns.values() if c.name.lower() == name.lower()), None)

    def day(self, text: str):
        """A date of this dataset's date column, in the form its list names (ISO when it names none)."""
        return _columns.day(text, self.column(self.date_column))

    def hierarchy(self, column: str) -> list[str]:
        """The hierarchy a dimension column belongs to, from its top down to the column ([] if not a dimension)."""
        for levels in self.dimensions:
            if column.lower() in [c.lower() for c in levels]:
                return levels[: [c.lower() for c in levels].index(column.lower()) + 1]
        return []

    def short(self, about: str = "", sql: str = "") -> str:
        """What every query on this dataset needs: the rules that keep a number right (grain, filters, measures) and its
        columns. The other sections are named, for `kit describe`. A short file, or one with other headings, comes whole."""
        parts = re.split(r"(?m)^(?=### )", self.body.strip())
        keep = [p for p in parts if re.match(r"### .*(grain|filter|measure)", p.split("\n")[0], re.I)]
        listed = [p for p in parts if self.columns and re.match(r"### *columns\b", p, re.I)]
        rest = [p.split("\n")[0].lstrip("# ").strip() for p in parts if p not in keep + listed and p.strip()]
        if not keep or not rest or len(self.body) < SHORT_BODY:
            return self.doc(about, sql)
        more = f"More, only if you need it (`kit.py describe {self.name}`): {'; '.join(rest)}."
        cols = ["### Columns", *(c.line() for c in self.columns.values())] if len(self.columns) <= COLUMNS_SHOWN else [
            f"Columns ({len(self.columns)}): " + ", ".join(self.columns)]
        body = "\n".join(["".join(keep).strip(), *(cols if listed else [])])
        return replace(self, body=body).doc("", sql) + "\n" + more

    def doc(self, about: str = "", sql: str = "") -> str:
        """The dataset's whole documentation, as the agent reads it (`sql`: the source's dialect, agent/dialects.py)."""
        head = [f"## {self.name} (connector {self.connector})", self.description, *([sql] if sql else [])]
        if self.required:
            head.append("Required filter: " + ", ".join(
                " or ".join(f"`{c}`" for c in g if c != "GROUP BY") + (" (or GROUP BY)" if "GROUP BY" in g else "")
                for g in self.required) + ".")
        if self.defaults:
            head.append(f"Default filters: {self.defaults}.")
        if self.dimensions:
            head.append("Dimensions (top level first): "
                        + "; ".join(" > ".join(h) for h in self.dimensions)
                        + (f", in {self.dictionary}" if self.dictionary else "") + ".")
        return "\n".join([*head, self.body.strip()] + ([f"Notes for every dataset of this connector: {about}"]
                                                        if about else []))


@dataclass
class Connector:
    name: str
    kind: str
    folder: Path
    description: str = ""
    needs_login: bool = False
    settings: dict = field(default_factory=dict)
    about: str = ""
    datasets: dict[str, Dataset] = field(default_factory=dict)
    code: object = field(default=None, repr=False)     # the loaded connector.py

    def setting(self, key: str, default: str = "") -> str:
        return str(self.settings.get(key, default))

    def path(self, key: str, default: str = "") -> Path:
        value = Path(self.setting(key, default)).expanduser()
        return value if value.is_absolute() else self.folder / value

    def module(self):
        """The connection code: a built-in kind, or connector.py itself (KIND = "custom")."""
        if self.kind == "custom":
            return self.code
        return importlib.import_module(f"agent.connectors.{self.kind}")


def _module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load(folder: Path) -> Connector:
    """A connector from its connector.py: Python, so a connection string is a plain literal (no front-matter parsing
    or quoting rules) and a custom kind's code sits next to its settings."""
    if not (folder / "connector.py").exists():
        old = (" connector.md is no longer read: copy _template/connector.py and move its settings there"
               if (folder / "connector.md").exists() else "")
        raise FileNotFoundError(f"no connector.py in {folder}.{old}")
    code = _module(folder / "connector.py", f"connector_{folder.name}")
    meta = {k.lower(): v for k, v in vars(code).items() if k.isupper()}
    meta.update(OVERRIDES.get(meta.get("name", folder.name), {}))
    name = meta.get("name") or folder.name
    conn = Connector(name=name, kind="", folder=folder, description=meta.get("description", ""),
                     settings=meta, about=" ".join(str(meta.get("about", "")).split()), code=code)
    conn.kind = conn.setting("kind")
    if not conn.kind:
        raise ValueError('connector.py sets no KIND ("odbc", "mock", "sqlite" or "custom")')
    if conn.kind == "odbc":
        from .odbc import missing_connection
        if missing_connection(conn):
            raise ValueError(missing_connection(conn))
    conn.needs_login = conn.setting("needs_login", "no").lower() in ("yes", "true", "1")
    for path in sorted((folder / "datasets").glob("*.md")):
        if path.name.startswith("_"):
            continue
        text = path.read_text(encoding="utf-8")
        dmeta, body = parse_front_matter(text)
        listed, wrong = _columns.read(body, text[: len(text) - len(body)].count("\n") + 1)
        ds = Dataset(name=dmeta.get("name") or path.stem, connector=name, description=dmeta.get("description", ""),
                     partition_column=dmeta.get("partition_column", ""),
                     required=_required(dmeta.get("required_filters", "")),
                     defaults=dmeta.get("default_filters", "").rstrip("."), body=body,
                     dimensions=_dimensions(dmeta.get("dimensions", "")), dictionary=dmeta.get("dictionary", ""),
                     date_column=dmeta.get("date_column", ""), dates=dmeta.get("dates", ""), columns=listed)
        for problem in wrong + _columns.cross_check(listed, ds):       # the rest of the file still counts
            ERRORS.append(f"dataset {ds.name} ({path.name}), Columns: {problem}.")
        conn.datasets[ds.name] = ds
    return conn


def _dimensions(text: str) -> list[list[str]]:
    """`level_1 > level_2 > leaf; other_top > other_leaf`: hierarchies, top level first."""
    return [[c.strip(" `") for c in h.split(">") if c.strip(" `")] for h in text.split(";") if h.strip()]


def all_connectors() -> dict[str, Connector]:
    """Every connector folder (template folders, starting with "_", left out)."""
    ERRORS.clear()
    out = {}
    root = config.EXTENSIONS_DIR / "connectors"
    for folder in sorted(p for p in root.glob("*") if p.is_dir() and not p.name.startswith("_")) if root.exists() else []:
        try:
            conn = _load(folder)
        except Exception as e:                         # a broken connector is reported, not fatal
            ERRORS.append(f"connector {folder.name}: {type(e).__name__}: {e}")
            continue
        out[conn.name] = conn
    return out


def enabled() -> dict[str, Connector]:
    """The connectors this deployment uses (CONNECTORS, default all). A dataset name must be unique among them, so
    a query's datasets say which connector runs it."""
    conns = all_connectors()
    names = [n for n in os.getenv("CONNECTORS", "").split(",") if n.strip()] or list(conns)
    picked = {n: conns[n] for n in names if n in conns}
    seen: dict[str, str] = {}
    for c in picked.values():
        for ds in list(c.datasets):
            if ds in seen:
                ERRORS.append(f"dataset {ds} is in connectors {seen[ds]} and {c.name}; the second is ignored")
                del c.datasets[ds]
            else:
                seen[ds] = c.name
    return picked


def datasets() -> dict[str, Dataset]:
    """Every dataset of the enabled connectors, by name."""
    return {name: ds for c in enabled().values() for name, ds in c.datasets.items()}


def build_samples(force: bool = False) -> list[str]:
    """Run each connector's optional `sample.py` (its `write()` builds synthetic data for local runs) when a
    dataset's data is missing. Data is never committed: a fresh clone builds the same files from the seed."""
    built = []
    for conn in all_connectors().values():
        script = conn.folder / "sample.py"
        data = conn.path("data", "data")
        if not script.exists() or (not force and all((data / f"{d}.csv").exists() for d in conn.datasets)):
            continue
        _module(script, f"sample_{conn.name}").write()
        built.append(conn.name)
    return built


def sample_inputs() -> dict[str, str]:
    """Synthetic input files the connectors' sample data goes with (file name -> text), from each `sample.py` that
    defines `inputs()`, e.g. a user's mapping table from the source's own codes to the keys of another dataset."""
    out = {}
    for conn in all_connectors().values():
        script = conn.folder / "sample.py"
        if script.exists():
            module = _module(script, f"sample_{conn.name}")
            out.update(module.inputs() if hasattr(module, "inputs") else {})
    return out


def dataset_doc(name: str, short: bool = False) -> str:
    ds = datasets().get(name)
    if ds is None:
        return ""
    from .. import dialects
    conn = enabled()[ds.connector]
    return (ds.short if short else ds.doc)(conn.about, dialects.hint(conn))
