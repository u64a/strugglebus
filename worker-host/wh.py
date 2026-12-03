"""Entry point for wh.cmd and the scheduled task: python -I wh.py [--home <folder>] <command>.

Before anything else of the host's is imported, the host checks its own installed code (workerhost/selfcheck.py,
standard library only; B-104, u64-security 32451.4). Its folder is APPENDED to sys.path, never put first, so a file
planted beside this one (a json.py, say) can never stand in for the standard library.
"""
import sys

sys.dont_write_bytecode = True

import types  # noqa: E402
from pathlib import Path  # noqa: E402

APP = Path(__file__).resolve().parent
# selfcheck.py is compiled from its source, never from bytecode, and registered as workerhost.selfcheck: the host
# reads this same module's RESULT, and signing and the rest take the machine's folders from it.
_path = APP / "workerhost" / "selfcheck.py"
selfcheck = types.ModuleType("workerhost.selfcheck")
selfcheck.__file__ = str(_path)
sys.modules["workerhost.selfcheck"] = selfcheck
exec(compile(_path.read_bytes(), str(_path), "exec"), selfcheck.__dict__)
# STOPGAP (selfcheck.reexec_isolated): started without -I, run again under -I and pass its exit code on. Weaker than -I
# on the task line, because the account's user-site hooks have already run in this interpreter; the re-run looks for
# them (`user-site`). Remove when every host's task line carries -I.
_code = selfcheck.reexec_isolated(str(Path(__file__).resolve()), sys.argv[1:])
if _code is not None:
    raise SystemExit(_code)
sys.argv[1:], selfcheck.REEXECUTED = selfcheck.strip_reexec_flag(sys.argv[1:])
# Then, before any other import of the host's (u64-security 32482.2): bytecode only under a prefix in the admin-only
# strugglebus folder that doesn't exist, found from Windows itself, never %ProgramData% (u64-security 32593).
sys.pycache_prefix = selfcheck.pycache_prefix()
selfcheck.startup(APP, selfcheck.home_from_argv(sys.argv[1:]))

if str(APP) not in sys.path:
    sys.path.append(str(APP))

from workerhost.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
