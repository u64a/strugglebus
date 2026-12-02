"""The host checks its own installed code against the signed release it was installed from (B-104 phase 1).

Workers run as the host's own account, which can write <home>\\app today (the host updates itself), so a worker could
change code the host runs at its next start (u64-security 31793; docs/host-code-integrity.md). At every start, before
anything else of the host's is imported (u64-security 32451.4), wh.py loads THIS FILE BY PATH and calls startup():

1. every `__pycache__` under app\\ is removed and no bytecode is written from then on: a planted .pyc whose header
   matches a genuine source would otherwise run instead of it;
2. the kept signed release (app\\RELEASE.toml and .sig, written when the release was applied) is verified with
   ssh-keygen against the admin-only allowed_signers, in the strugglebus-release namespace. This file has its own
   verifier: using workerhost.signing would mean trusting code that is not checked yet;
3. app\\'s files are hashed exactly as update.tree_sha256 hashes a release, and compared with its tree_sha256. A file
   the release doesn't have, where Python would import it (an extra .py, an extension module, a package folder),
   is a mismatch too;
4. Python must be running isolated (-I): no user site-packages, PYTHONPATH or PYTHONSTARTUP, all the account's to
   write (u64-security 32451.1).

A failure is the host's problem `self-check-failed` and its event of the same name, with reason tree-mismatch,
signature-invalid, release-missing or not-isolated. A dev install (serial 0, "manual") has nothing to check.

ENFORCE: this first release only reports. Hosts coming from serial 26/27 have no kept release until the host adopts
it from its mirror, and their scheduled tasks start Python without -I until each is re-registered. Once every host
reports `ok`, the next release sets ENFORCE and a failed check means no work.

This is not a boundary on its own: a worker that rewrites wh.py or this file can skip the check. Phase 2 (app\\
admin-only, releases applied by the SYSTEM task) is the boundary; this catches every other change.

Standard library only, and nothing of the host's: keep it that way (a test reads its imports).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
import uuid
from dataclasses import dataclass
from pathlib import Path

ENFORCE = False
KEPT, KEPT_SIG = "RELEASE.toml", "RELEASE.toml.sig"   # the signed release.toml the installed code came from
INSTALLED = "RELEASE.json"                            # update.INSTALLED
ROOT_FILES = ("wh.py", "config.template.toml", "README.md")  # update.ROOT_FILES (a test keeps them equal)
PACKAGE = "workerhost"                                # update.PACKAGE
ROOT_OTHER = frozenset({"wh.cmd", INSTALLED, KEPT, KEPT_SIG, PACKAGE, "__pycache__"})  # install.ps1 writes wh.cmd
MODULE_RE = re.compile(r"[A-Za-z0-9_]+\.py")          # update.wanted's package module
NAMESPACE = "strugglebus-release"                     # signing.NS_RELEASE


# --- the machine's folders: from Windows itself, NEVER from the environment (u64-security 32593) --------------------
# The host's account can set ProgramData, SystemRoot and windir in HKCU\Environment, and a new logon session (the
# host's next start) takes a user value over the system's. Every trust anchor and tool path the host uses is built
# from these two functions; signing, engineupdate and winupdate use them too, and nothing reads the variables.
DEFAULT_PROGRAM_DATA, DEFAULT_WINDOWS = "C:\\ProgramData", "C:\\Windows"


def windows_dir() -> str:
    """GetSystemWindowsDirectoryW: the system's Windows folder, from the kernel, not %SystemRoot%."""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(520)
        n = ctypes.windll.kernel32.GetSystemWindowsDirectoryW(buf, len(buf))
        if 0 < n < len(buf):
            return buf.value
    except (AttributeError, OSError):
        pass
    return DEFAULT_WINDOWS


def program_data() -> str:
    """SHGetKnownFolderPath(FOLDERID_ProgramData): read from the machine's own setting, not %ProgramData%."""
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD),
                        ("d4", ctypes.c_ubyte * 8)]

        fid = GUID(0x62AB5D82, 0xFDC1, 0x4DC3, (ctypes.c_ubyte * 8)(0xA9, 0xDD, 0x07, 0x0D, 0x1D, 0x49, 0x5D, 0x97))
        out = ctypes.c_wchar_p()
        # KF_FLAG_DONT_VERIFY | KF_FLAG_NO_ALIAS: the path itself, no environment expansion of the user's
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0x00004000 | 0x00001000, None,
                                                      ctypes.byref(out)) == 0 and out.value:
            value = out.value
            ctypes.windll.ole32.CoTaskMemFree(out)
            return value
    except (AttributeError, OSError):
        pass
    return DEFAULT_PROGRAM_DATA


KEYGEN_CANDIDATES = (                                 # signing uses these (a test keeps them the same object)
    "C:\\Program Files\\OpenSSH\\ssh-keygen.exe",
    os.path.join(windows_dir(), "System32", "OpenSSH", "ssh-keygen.exe"),
    "C:\\Program Files\\Git\\usr\\bin\\ssh-keygen.exe",
)
ENV_TRUTH = (("ProgramData", program_data), ("ALLUSERSPROFILE", program_data), ("SystemRoot", windows_dir),
             ("windir", windows_dir))


def env_overridden(env=None) -> list[str]:
    """The names among ENV_TRUTH whose environment value isn't the machine's folder (case and slashes aside)."""
    env = os.environ if env is None else env
    norm = lambda p: os.path.normcase(os.path.normpath(p))  # noqa: E731
    return [name for name, truth in ENV_TRUTH if name in env and norm(env[name]) != norm(truth())]
PRINCIPAL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]{0,63}")  # signing.PRINCIPAL_RE
SIG_HEADER = b"-----BEGIN SSH SIGNATURE-----"
MAX_BYTES = 16 * 1024
REASONS = ("tree-mismatch", "signature-invalid", "release-missing", "not-isolated", "env-override")


@dataclass(frozen=True)
class Result:
    state: str          # "ok", "none" (a dev install: nothing to check) or "failed"
    reason: str = ""    # one of REASONS when failed
    detail: str = ""    # for the local log only, never the bus

    @property
    def failed(self) -> bool:
        return self.state == "failed"

    @property
    def refuses(self) -> bool:
        """Whether the host takes no work because of it."""
        return self.failed and ENFORCE


RESULT: Result | None = None  # what startup() found; the host reads it


def pinned_signers() -> Path:
    """C:\\ProgramData\\strugglebus\\allowed_signers, admin-write only (signing.pinned_path is this)."""
    return Path(program_data()) / "strugglebus" / "allowed_signers"


def pycache_prefix() -> str:
    """Where Python looks for bytecode (wh.py sets it first): a folder under the admin-only strugglebus folder that
    doesn't exist and that the host's account can't create, so no .pyc is ever read (u64-security 32482.2)."""
    return os.path.join(program_data(), "strugglebus", "no-bytecode")


def find_keygen() -> str | None:
    return next((c for c in KEYGEN_CANDIDATES if os.path.isabs(c) and os.path.isfile(c)), None)


def purge_bytecode(app: Path) -> None:
    """Remove every __pycache__ under app (its top and the package), so no .pyc is ever loaded instead of a source."""
    for d in (Path(app) / "__pycache__", Path(app) / PACKAGE / "__pycache__"):
        shutil.rmtree(d, ignore_errors=True)


def tree_sha256(files: dict[str, bytes]) -> str:
    """update.tree_sha256 (a test keeps them equal)."""
    lines = "".join(f"{hashlib.sha256(files[p]).hexdigest()}  {p}\n" for p in sorted(files))
    return hashlib.sha256(lines.encode("utf-8")).hexdigest()


def installed_files(app: Path) -> tuple[dict[str, bytes], list[str]]:
    """(the files a release installs, as update.current_files reads them; anything else where Python could import
    it). In the package every entry must be a module source or __pycache__: an extension module (.pyd) or a
    sub-package would be imported before or instead of a checked .py."""
    app = Path(app)
    files: dict[str, bytes] = {}
    extra: list[str] = []
    for name in ROOT_FILES:
        if (app / name).is_file():
            files[name] = (app / name).read_bytes()
    for entry in sorted(app.iterdir()) if app.is_dir() else []:
        if entry.name not in ROOT_FILES and entry.name not in ROOT_OTHER:
            extra.append(entry.name)
    pkg = app / PACKAGE
    for entry in sorted(pkg.iterdir()) if pkg.is_dir() else []:
        if entry.is_file() and MODULE_RE.fullmatch(entry.name):
            files[f"{PACKAGE}/{entry.name}"] = entry.read_bytes()
        elif entry.name != "__pycache__":
            extra.append(f"{PACKAGE}/{entry.name}")
    return files, extra


def principals(signers: Path) -> list[str]:
    """The principals in the pinned list that may sign releases (signing.principals_for, for this one namespace)."""
    out: list[str] = []
    try:
        lines = signers.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        tokens = line.split()
        if len(tokens) < 3 or tokens[0].startswith("#"):
            continue
        found = re.search(r'(?:^|,)namespaces="([^"]*)"', " ".join(tokens[1:]))
        if found and NAMESPACE not in found.group(1).split(","):
            continue
        for p in tokens[0].split(","):
            if PRINCIPAL_RE.fullmatch(p) and p not in out:
                out.append(p)
    return out


def verify(data: bytes, sig: bytes, signers: Path, keygen: str | None, workdir: Path) -> bool:
    """Is sig a good strugglebus-release signature over exactly data, by a key in the pinned list?"""
    if not keygen or not signers.is_file() or not sig.startswith(SIG_HEADER) or len(sig) > MAX_BYTES:
        return False
    workdir.mkdir(parents=True, exist_ok=True)
    stem = workdir / f"selfcheck-{uuid.uuid4().hex}"
    sig_file, data_file = stem.with_suffix(".sig"), stem.with_suffix(".data")
    try:
        sig_file.write_bytes(sig)
        data_file.write_bytes(data)
        for principal in principals(signers):
            # The signed bytes go in as a file on stdin, never a pipe (signing._verify_as: Windows' ssh-keygen).
            with open(data_file, "rb") as stdin:
                r = subprocess.run([keygen, "-Y", "verify", "-f", str(signers), "-I", principal, "-n", NAMESPACE,
                                    "-s", str(sig_file)], stdin=stdin, capture_output=True, timeout=60)
            good = f'Good "{NAMESPACE}" signature for {principal} with '
            if r.returncode == 0 and r.stdout.decode("utf-8", "replace").strip().startswith(good):
                return True
    except (OSError, subprocess.TimeoutExpired):
        return False
    finally:
        for f in (sig_file, data_file):
            try:
                f.unlink()
            except OSError:
                pass
    return False


def installed_serial(app: Path) -> int:
    try:
        rec = json.loads((Path(app) / INSTALLED).read_text(encoding="utf-8"))
        return int(rec.get("serial", 0) or 0) if isinstance(rec, dict) else 0
    except (OSError, ValueError, TypeError):
        return 0


def check(app: Path, signers: Path, keygen: str | None, workdir: Path, isolated: bool, env=None) -> Result:
    """Pure apart from reading app, the signers, the environment (env, default os.environ) and running ssh-keygen."""
    app = Path(app)
    if installed_serial(app) == 0 and not (app / KEPT).exists():
        return Result("none", detail="a dev install: no signed release to check against")
    try:
        data, sig = (app / KEPT).read_bytes(), (app / KEPT_SIG).read_bytes()
    except OSError:
        return Result("failed", "release-missing", "no kept signed release.toml")
    if len(data) > MAX_BYTES or not verify(data, sig, signers, keygen, workdir):
        return Result("failed", "signature-invalid", "the kept release.toml's signature does not verify")
    try:
        want = tomllib.loads(data.decode("utf-8"))["tree_sha256"]
    except (UnicodeDecodeError, tomllib.TOMLDecodeError, KeyError, TypeError):
        return Result("failed", "signature-invalid", "the kept release.toml has no tree_sha256")
    files, extra = installed_files(app)
    if extra:
        return Result("failed", "tree-mismatch", "not in the release: " + ", ".join(extra[:5]))
    if tree_sha256(files) != want:
        return Result("failed", "tree-mismatch", "the installed files differ from the signed release")
    overridden = env_overridden(env)
    if overridden:
        return Result("failed", "env-override", "set by the environment: " + ", ".join(overridden))
    if not isolated:
        return Result("failed", "not-isolated", "Python was started without -I")
    return Result("ok")


def startup(app: Path, home: Path | None = None, isolated: bool | None = None) -> Result:
    """wh.py's first step: no bytecode, then the check, then the environment made safe for everything the host starts.
    Never raises: a broken check is a failed one."""
    global RESULT
    sys.dont_write_bytecode = True
    try:
        purge_bytecode(app)
        workdir = (Path(home) / "state" if home else Path(app).parent / "state") / "selfcheck-tmp"
        RESULT = check(app, pinned_signers(), find_keygen(), workdir,
                       bool(sys.flags.isolated) if isolated is None else isolated)
    except Exception as e:  # noqa: BLE001 - nothing may stop the host from starting and saying so
        RESULT = Result("failed", "tree-mismatch", f"the check failed: {type(e).__name__}")
    safe_environment()
    return RESULT


def safe_environment() -> None:
    """After the check (which reports an override): the machine's own folders back in the environment, for anything
    the host or its workers start, and no program found in the current folder by a bare name (CreateProcess would
    otherwise look in the host's current folder, app, before PATH)."""
    for name, truth in ENV_TRUTH:
        if name in os.environ:
            os.environ[name] = truth()
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"


def home_from_argv(argv: list[str]) -> Path | None:
    """--home <folder> from wh.py's arguments, the way cli.py reads it, or None."""
    for i, a in enumerate(argv):
        if a == "--home" and i + 1 < len(argv):
            return Path(argv[i + 1])
        if a.startswith("--home="):
            return Path(a.split("=", 1)[1])
    return None
