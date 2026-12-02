"""Entry point for wh.cmd and the scheduled task: python -I wh.py [--home <folder>] <command>.

Before anything else of the host's is imported, the host checks its own installed code (workerhost/selfcheck.py,
loaded by path, standard library only; B-104, u64-security 32451.4). Its folder is APPENDED to sys.path, never put
first, so a file planted beside this one (a json.py, say) can never stand in for the standard library.
"""
import os
import sys

# Before anything else (u64-security 32482.2): Python reads and writes bytecode only under this prefix, never in a
# __pycache__ beside a source in app\, so a planted .pyc is never read, not even between the purge and an import. The
# folder is under C:\ProgramData\strugglebus, where the host's account can read but not create anything; it doesn't
# exist, and nothing is written there (dont_write_bytecode).
sys.pycache_prefix = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "strugglebus", "no-bytecode")
sys.dont_write_bytecode = True

import importlib.util  # noqa: E402
from pathlib import Path  # noqa: E402

APP = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("workerhost.selfcheck", APP / "workerhost" / "selfcheck.py")
selfcheck = importlib.util.module_from_spec(_spec)
sys.modules["workerhost.selfcheck"] = selfcheck  # the host reads this same module's RESULT
_spec.loader.exec_module(selfcheck)
selfcheck.startup(APP, selfcheck.home_from_argv(sys.argv[1:]))

if str(APP) not in sys.path:
    sys.path.append(str(APP))

from workerhost.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
