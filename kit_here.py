"""Run the analysis kit for the folder a coding agent has open, setting the folder up first if needed.

Called through the host's global rule that `python -m kit install --host <host>` writes (kit/launch.py). Not for daily use:
in a set-up folder the agent calls that folder's own `kit.py`.
"""
import subprocess
import sys
from pathlib import Path

args = sys.argv[1:]
if args[:1] == ["--python"] and len(args) > 1:   # switch to the interpreter that has the kit's packages, first
    python, args = args[1], args[2:]
    if Path(python).resolve() != Path(sys.executable).resolve():
        sys.exit(subprocess.run([python, "-B", __file__, *args]).returncode)
sys.dont_write_bytecode = True     # write nothing into the kit's folder, which may be a shared drive
sys.path.insert(0, str(Path(__file__).resolve().parent))
from kit import launch  # noqa: E402

sys.exit(launch.here(args))
