"""Entry point for wh.cmd and the scheduled task: python -I wh.py [--home <folder>] <command>.

Before anything else of the host's is imported, the host checks its own installed code (workerhost/selfcheck.py,
loaded by path, standard library only; B-104, u64-security 32451.4). Its folder is APPENDED to sys.path, never put
first, so a file planted beside this one (a json.py, say) can never stand in for the standard library.
"""
import importlib.util
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # before any import of the host's: a planted .pyc never runs instead of a source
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
