"""The static check for model-written analysis code: data in, one result out, nothing else.

`check_code` is an AST check that runs before the user is even asked to approve: imports only from ALLOWED_MODULES
(standard analysis packages that ship with the project, so nothing is ever installed), no dunders, no
eval/exec/open, reads only through pd.read_csv/read_excel/read_json, pd.ExcelFile or read_table, and no writing
methods (`.to_csv`, `np.save` ...). The kit's runner (kit/runner.py) applies it to every cell, then runs the script
in an isolated `python -I` process (kit/_child.py) with restricted builtins and imports.
"""
from __future__ import annotations

import ast

MAX_CODE_CHARS = 8000
# Standard analysis packages, all installed with requirements.txt (pandas brings numpy) or the standard library.
ALLOWED_MODULES = {"pandas", "numpy", "math", "statistics", "datetime", "collections", "itertools",
                   "functools", "re", "json", "decimal", "fractions", "operator", "string"}
_BANNED_SUBMODULES = {"io", "lib", "f2py", "distutils", "testing", "ctypeslib", "_libs", "plotting", "api"}
_ALLOWED_READS = {"read_csv", "read_excel", "read_json"}       # guarded in the runner: sandbox files only
MAX_STDOUT_CHARS = 2000
_BANNED_NAMES = {"open", "exec", "eval", "compile", "getattr", "setattr", "delattr", "globals", "locals",
                 "vars", "input", "breakpoint", "exit", "quit", "help", "memoryview", "__import__",
                 "os", "sys", "subprocess", "socket", "shutil", "pathlib", "io", "builtins"}
_BANNED_ATTRS = {"save", "savez", "savez_compressed", "savetxt", "load", "loadtxt", "fromfile", "tofile",
                 "genfromtxt", "memmap", "DataSource", "HDFStore", "ExcelWriter", "write", "writelines",
                 "system", "popen", "remove", "unlink", "rmdir", "mkdir", "chmod", "savefig"}
# `rename` is allowed: it is how pandas renames columns, and the file renames (os, pathlib, open) are blocked anyway.
# .to_* methods that only convert in memory; every other .to_* (to_csv, to_excel, to_sql ...) writes somewhere
_SAFE_TO = {"to_dict", "to_list", "to_numpy", "to_frame", "to_string", "to_datetime", "to_numeric",
            "to_timedelta", "to_period", "to_timestamp", "to_records", "to_pydatetime", "to_series", "to_flat_index"}


def module_allowed(name: str) -> bool:
    parts = name.split(".")
    return parts[0] in ALLOWED_MODULES and not (set(parts[1:]) & _BANNED_SUBMODULES)


def normalize_code(code: str) -> str:
    """Small models sometimes send code with literal \\n instead of line breaks."""
    if "\n" not in code.strip() and "\\n" in code:
        return code.replace("\\n", "\n").replace("\\t", "\t")
    return code


def check_code(code: str) -> str | None:
    """Return why the code is not allowed, or None if it passes. Runs before approval."""
    code = normalize_code(code)
    if len(code) > MAX_CODE_CHARS:
        return f"Code is too long ({len(code)} chars, max {MAX_CODE_CHARS}). Keep the analysis focused."
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return f"Syntax error on line {e.lineno}: {e.msg}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            bad = [a.name for a in node.names if not module_allowed(a.name)]
            if bad:
                return f"Not allowed: import of {', '.join(bad)}. Allowed: {', '.join(sorted(ALLOWED_MODULES))}."
        if isinstance(node, ast.ImportFrom):
            if node.level or not module_allowed(node.module or ""):
                return (f"Not allowed: import from {node.module}. "
                        f"Allowed: {', '.join(sorted(ALLOWED_MODULES))}.")
        if isinstance(node, ast.Name) and (node.id.startswith("__") or node.id in _BANNED_NAMES):
            return f"'{node.id}' is not allowed in analysis code."
        if isinstance(node, ast.Attribute):
            attr = node.attr
            if attr.startswith("_"):
                return f"Private or dunder attribute '{attr}' is not allowed."
            if attr.startswith("read_") and attr not in _ALLOWED_READS:
                return f"'{attr}' is not allowed: read with pd.read_csv/read_excel/read_json, pd.ExcelFile or read_table(path)."
            if attr in _BANNED_ATTRS or (attr.startswith("to_") and attr not in _SAFE_TO):
                return f"'.{attr}' is not allowed: analysis code must not write files; set `result` instead."
    return None


# Imported by pandas/datetime internals during analysis (e.g. date parsing imports _strptime); allowed at run time
# only, never in the code itself (the static check still refuses `import time`).
_INTERNAL_MODULES = {"_strptime", "time", "calendar", "locale", "_locale"}
