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

import base64
import binascii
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


FOLDERID_PROGRAM_DATA = (0x62AB5D82, 0xFDC1, 0x4DC3, (0xA9, 0xDD, 0x07, 0x0D, 0x1D, 0x49, 0x5D, 0x97))
FOLDERID_PROGRAM_FILES = (0x905E63B6, 0xC1BF, 0x494E, (0xB2, 0x9C, 0x65, 0xB7, 0x32, 0xD3, 0xD2, 0x1A))
FOLDERID_ROAMING_APP_DATA = (0x3EB685DB, 0x65F9, 0x4CF6, (0xA0, 0x3A, 0xE3, 0xEF, 0x65, 0x72, 0x9F, 0x3D))


def known_folder(fid: tuple, default: str | None) -> str | None:
    """SHGetKnownFolderPath(fid) with KF_FLAG_DONT_VERIFY | KF_FLAG_NO_ALIAS: the folder itself, never an expansion
    of the process environment. `default` when it can't be read (or off Windows)."""
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD),
                        ("d4", ctypes.c_ubyte * 8)]

        guid = GUID(fid[0], fid[1], fid[2], (ctypes.c_ubyte * 8)(*fid[3]))
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0x00004000 | 0x00001000, None,
                                                      ctypes.byref(out)) == 0 and out.value:
            value = out.value
            ctypes.windll.ole32.CoTaskMemFree(out)
            return value
    except (AttributeError, OSError):
        pass
    return default


def program_data() -> str:
    """FOLDERID_ProgramData: read from the machine's own setting, not %ProgramData%."""
    return known_folder(FOLDERID_PROGRAM_DATA, DEFAULT_PROGRAM_DATA)


def program_files() -> str:
    """FOLDERID_ProgramFiles: where the admin-only machine Python lives, not %ProgramFiles%."""
    return known_folder(FOLDERID_PROGRAM_FILES, "C:\\Program Files")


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
REASONS = ("tree-mismatch", "signature-invalid", "release-missing", "not-isolated", "env-override", "user-site",
           "signer-not-sk")


# --- STOPGAP: isolated mode without changing the scheduled task (u64-security 32911.2, bus-dev 32908) ---------------
# The real fix is -I on the task line. Changing a task that stores its account's password needs that password, and
# resetting it loses everything the account keeps under DPAPI (the VM, 2 Dec). Until the bootstrap keeps the password
# sealed machine-side (phase 2), wh.py re-runs itself with -I when it was started without it. THIS IS WEAKER than -I on
# the task line: the first interpreter has already run the account's user-site hooks (usercustomize, sitecustomize,
# .pth) before wh.py's first line, and they control everything that interpreter does next, the re-run included. So the
# isolated host also looks for exactly those hooks and fails `user-site` when it finds one, and `not-isolated` stays a
# reason for a host whose Python couldn't be re-run. Remove this when every host's task line carries -I.
REEXEC_FLAG = "--sb-isolated-reexec"   # the loop guard: on the re-run's command line, never needed on a task line
USER_ENV_REFUSED = ("APPDATA", "LOCALAPPDATA", "USERPROFILE")  # plus any PYTHON* name


def admin_python(exe: str) -> bool:
    """Is exe the machine's own Python: <Program Files>\\Python3<n>\\python.exe, a folder only administrators write.
    Weak while user-site hooks run first (they can change sys.executable), but it stops an accidental re-run of a
    per-user Python."""
    try:
        p = Path(exe).resolve()
        base = Path(program_files()).resolve()
    except OSError:
        return False
    return (p.name.lower() == "python.exe" and p.parent.parent == base and p.parent.name.lower().startswith("python3")
            and p.is_file())


def reexec_isolated(wh: str, argv: list[str], isolated: bool | None = None, exe: str | None = None,
                    run=None) -> int | None:
    """wh.py's first step: when Python wasn't started with -I, run wh.py again under -I with the same arguments (plus
    the loop guard), wait, and return its exit code. None means carry on in this process: already isolated, or this
    IS a re-run that still isn't isolated (never loop), or the Python isn't the machine's own (then the check says
    not-isolated)."""
    global REEXEC_ERROR
    isolated = bool(sys.flags.isolated) if isolated is None else isolated
    exe = sys.executable if exe is None else exe
    if isolated or REEXEC_FLAG in argv or not admin_python(exe):
        return None
    run = run or run_in_kill_job
    try:
        return run([exe, "-I", wh, REEXEC_FLAG, *argv]).returncode
    except OSError as e:
        # A stopgap that can't isolate must not take the host down (u64-security 32929): run_in_kill_job has already
        # ended a child that never ran, so this process carries on as the host, the check says not-isolated, and the
        # host logs why.
        REEXEC_ERROR = f"{type(e).__name__}: {e}"[:200]
        return None


def run_in_kill_job(cmd: list[str]):
    """Run cmd as a child that can never outlive this process (u64-security 32920): it starts suspended, goes into a
    kill-on-close Job Object, then runs, and this process holds the Job's only handle until the child ends. If Task
    Scheduler stops the task (this process), Windows closes that handle and ends the child and everything under it, as
    the supervisor already does for its own child (winapi.start_in_job). Without it the isolated host would run on,
    unseen by the task, and the next start would make a second host on the same home. Standard library only (ctypes):
    nothing of the host's is trusted yet. Returns the finished Popen (its returncode)."""
    import ctypes
    from ctypes import wintypes

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class IO(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in ("Reads", "Writes", "Others", "ReadBytes", "WriteBytes",
                                                       "OtherBytes")]

    class EXTENDED(ctypes.Structure):
        _fields_ = [("Basic", BASIC), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p)
    k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    k32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    ntdll.NtResumeProcess.argtypes = (wintypes.HANDLE,)
    job = k32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(ctypes.get_last_error(), "CreateJobObject failed")
    try:
        info = EXTENDED()
        info.Basic.LimitFlags = 0x00002000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):  # ExtendedLimitInformation
            raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")
        proc = subprocess.Popen(cmd, creationflags=0x00000004)  # CREATE_SUSPENDED; the console and stdio are shared
        if not k32.AssignProcessToJobObject(job, int(proc._handle)):  # noqa: SLF001
            proc.kill()
            raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject failed")
        if ntdll.NtResumeProcess(int(proc._handle)) != 0:  # noqa: SLF001
            k32.TerminateJobObject(job, 1)
            raise OSError("NtResumeProcess failed")
        proc.wait()
        return proc
    finally:
        k32.CloseHandle(job)  # the child has ended (or never ran): closing kills nothing that should live


def strip_reexec_flag(argv: list[str]) -> tuple[list[str], bool]:
    """(the arguments without the loop guard, whether it was there)."""
    return [a for a in argv if a != REEXEC_FLAG], REEXEC_FLAG in argv


def user_environment_names() -> list[str]:
    """The value names in the account's own Environment key (HKCU\\Environment), read from the REGISTRY: that is
    what the first, non-isolated interpreter's process was given at logon, whatever this one's os.environ says."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            names, i = [], 0
            while True:
                try:
                    names.append(winreg.EnumValue(key, i)[0])
                except OSError:
                    return names
                i += 1
    except (ImportError, OSError):
        return []


def user_site_folders(env=None) -> list[Path]:
    """Where this Python's user site-packages can be, for the account: under the known-folder Roaming AppData, and
    under %APPDATA% as the first interpreter saw it (site follows the environment). Both are checked."""
    env = os.environ if env is None else env
    tail = Path("Python") / f"Python{sys.version_info[0]}{sys.version_info[1]}" / "site-packages"
    roots = [r for r in (known_folder(FOLDERID_ROAMING_APP_DATA, None), env.get("APPDATA")) if r]
    out: list[Path] = []
    for r in roots:
        p = Path(r) / tail
        if p not in out:
            out.append(p)
    return out


def user_site_problems(names: list[str] | None = None, folders: list[Path] | None = None) -> list[str]:
    """What would let the account's own files run inside a host Python started without -I: a PYTHON* name or a
    redirected APPDATA, LOCALAPPDATA or USERPROFILE in its Environment key, or a startup hook in its user site."""
    names = user_environment_names() if names is None else names
    folders = user_site_folders() if folders is None else folders
    found = [f"env:{n}" for n in names if n.upper().startswith("PYTHON") or n.upper() in USER_ENV_REFUSED]
    for f in folders:
        try:
            entries = sorted(f.iterdir()) if f.is_dir() else []
        except OSError:
            entries = []
        found += [f"hook:{e.name}" for e in entries
                  if e.name.lower() in ("usercustomize.py", "sitecustomize.py") or e.suffix.lower() == ".pth"]
    return found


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
REEXECUTED = False  # wh.py ran itself again under -I (the STOPGAP), as opposed to -I on the task line
REEXEC_ERROR = ""  # why the STOPGAP could not run wh.py again (the host logs it), or ""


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


# The namespaces whose signatures the host or its machine trust for something that runs or decides (a release, the
# fleet, a host command, the tool list, and the signers document, which decides every key the PC trusts: B-121 phase
# 3a). Every key pinned for one of them must be a security key (u64-security 33902).
TRUSTED_NAMESPACES = ("strugglebus-release", "strugglebus-fleet", "strugglebus-host-command", "strugglebus-tools",
                      "strugglebus-signers")


def plain_signers(signers: Path) -> list[str]:
    """Pure but for the read: `principal (key type)` for each pinned line that may sign in a TRUSTED_NAMESPACE with a key
    that isn't a security key. A line without namespaces="..." may sign in every namespace, so it counts too. No key
    material is returned. Empty when the file can't be read (the signature check then fails on its own)."""
    out: list[str] = []
    try:
        lines = signers.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return out
    for line in lines:
        tokens = line.split()
        if len(tokens) < 3 or tokens[0].startswith("#"):
            continue
        found = re.search(r'(?:^|,)namespaces="([^"]*)"', tokens[1])
        if found:
            if not set(found.group(1).split(",")) & set(TRUSTED_NAMESPACES):
                continue
            kind = tokens[2]
        else:
            # no options, or options without namespaces: the key type follows them
            kind = tokens[1] if not ("=" in tokens[1] or "," in tokens[1]) else tokens[2]
        if not kind.startswith("sk-"):
            out.append(f"{tokens[0]} ({kind})")
    return out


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


# A security key's signature carries the authenticator's flags inside what it signs: 0x01 the user touched it, 0x04
# the user was verified (the PIN). `ssh-keygen -Y verify` accepts a security key's signature WHATEVER its flags, even
# 0x00 (twb-dev 33889, shown with genuine software-made signatures on Windows' OpenSSH 9.5 and Debian's 10.0), and
# allowed_signers has no option to demand them. So every verifier here reads the flags itself, after ssh-keygen has
# verified the signature (which is what makes them genuine), and refuses any key that isn't a security key: a plain
# key's signature carries no flags at all (u64-security 33891). signing.py uses these same two functions.
SK_TOUCH, SK_PIN = 0x01, 0x04
SK_ED25519 = "sk-ssh-ed25519@openssh.com"


def _sk_parts(sig: bytes) -> tuple[str, int | None]:
    """The signature's key type and, for a security key, its flags byte (None for any other type). Raises ValueError
    on a signature it can't take apart."""
    lines = sig.decode("ascii").strip().splitlines()
    try:
        blob = base64.b64decode("".join(line for line in lines if not line.startswith("-----")), validate=True)
    except binascii.Error:
        raise ValueError("not base64") from None

    def field(buf: bytes, i: int) -> tuple[bytes, int]:
        if i + 4 > len(buf):
            raise ValueError("short")
        n = int.from_bytes(buf[i:i + 4], "big")
        if i + 4 + n > len(buf):
            raise ValueError("short")
        return buf[i + 4:i + 4 + n], i + 4 + n

    if blob[:6] != b"SSHSIG":
        raise ValueError("not SSHSIG")
    i = 10  # magic and version
    for _ in range(4):  # public key, namespace, reserved, hash algorithm
        _, i = field(blob, i)
    inner, _ = field(blob, i)
    sig_type, j = field(inner, 0)
    kind = sig_type.decode("ascii", "replace")
    if not kind.startswith("sk-"):
        return kind, None
    _, j = field(inner, j)  # the signature itself
    if len(inner) != j + 5:  # then exactly one flags byte and a four-byte counter, and nothing after them
        raise ValueError("not a flags byte and a counter")
    return kind, inner[j]


def sk_flags(sig: bytes) -> int | None:
    """The flags byte of a security-key SSHSIG signature, None for any other key type. Raises ValueError on a
    signature it can't take apart."""
    return _sk_parts(sig)[1]


def touch_and_pin(sig: bytes, kinds: tuple[str, ...] | None = None) -> bool:
    """True only for a security key's signature made with both the touch and the PIN (0x05), and of one of `kinds`
    when given. Anything else is False: a plain key's signature, other flags, a signature that can't be read."""
    try:
        kind, flags = _sk_parts(sig)
    except (ValueError, UnicodeDecodeError):
        return False
    if flags is None or (kinds is not None and kind not in kinds):
        return False
    return flags & (SK_TOUCH | SK_PIN) == SK_TOUCH | SK_PIN


def verify(data: bytes, sig: bytes, signers: Path, keygen: str | None, workdir: Path) -> bool:
    """Is sig a good strugglebus-release signature over exactly data, by a key in the pinned list, made by a security
    key (sk-ssh-ed25519, as the release keys are) with the touch and the PIN (u64-security 33891.1)?"""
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
                return touch_and_pin(sig, (SK_ED25519,))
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


def check(app: Path, signers: Path, keygen: str | None, workdir: Path, isolated: bool, env=None,
          user_site: list[str] | None = None) -> Result:
    """Pure apart from reading app, the signers, the environment (env, default os.environ) and running ssh-keygen."""
    app = Path(app)
    if installed_serial(app) == 0 and not (app / KEPT).exists():
        return Result("none", detail="a dev install: no signed release to check against")
    plain = plain_signers(signers)
    if plain:  # the trust root itself: a key that could sign without touch or PIN (u64-security 33902)
        return Result("failed", "signer-not-sk", "pinned without a security key: " + ", ".join(plain[:5]))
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
    hooks = user_site_problems() if user_site is None else user_site
    if hooks:
        return Result("failed", "user-site", "the account could run code in a non-isolated host Python: "
                      + ", ".join(hooks[:5]))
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
