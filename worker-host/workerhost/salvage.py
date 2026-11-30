"""What the host may push when it saves a worker's unsaved work (B-64; bus-dev #humans 30079, u64-security 30082).

The rules, strongest first, each one u64-security's:
1. **Never the task's own branch.** A salvage goes only to `wip/<task id>`, a branch no pull request is open from, so
   a reviewed pull request never moves under its reviewer.
2. **Nothing after a clean finish** (finished, exit 0) with the branch pushed: there is nothing to save, only
   leftovers (cleanup keeps those in a local zip).
3. **Tracked changes only**, never an untracked file: that is where downloads, build outputs and secrets live.
   Untracked work stays in the clone, which is then held locally for a resume.
4. **Checked before any push:** no known secret shape in the added lines, no binary, nothing over SIZE_CAP. What is
   pushed is ONE new commit (HEAD's tree on the last commit origin has), so no intermediate history travels and the
   diff checked is exactly what goes out (prox-manager 30119, u64-security 30120). A refusal, or any step of the check
   failing, keeps the commits local (the clone held) and raises the host problem `wip-refused`.
5. **Only to a private GitHub repository**, asked of GitHub about the push URL. On a public one a `wip/` branch is
   public too, and anything not confirmed private (another forge, no answer) counts as public: the salvage stays local.
"""
from __future__ import annotations

import re

SIZE_CAP = 2 * 1024 * 1024        # bytes of diff text a salvage push may carry
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
# Known secret shapes, matched in ADDED lines only: GitHub tokens, Anthropic keys, the bus's credentials, private keys,
# AWS access keys, OpenBao tokens, a credential response's secret, a bearer header (the last three u64-security 30117).
# Prefixes are assembled so this file itself doesn't read as a credential to a scanner.
SECRET_RE = re.compile("|".join([
    r"\b" + "gh" + r"[pousr]_[A-Za-z0-9]{30,}",
    r"\b" + "github" + r"_pat_[A-Za-z0-9_]{40,}",
    r"\b" + "sk" + r"-ant-[A-Za-z0-9_-]{20,}",
    r"\b" + "sb1" + r"_[A-Za-z0-9_-]{20,}",
    "-----BEGIN [A-Z ]*" + "PRIVATE " + "KEY-----",
    r"\b" + "AKIA" + r"[0-9A-Z]{16}\b",
    r"\b" + "hv" + r"[sb]\.[A-Za-z0-9_-]{20,}",                      # OpenBao / Vault tokens
    r'"credential_' + "secret" + r'"\s*:\s*"[^"]{16,}"',            # a bus credential response
    r"(?i:authorization:\s*" + "bearer" + r")\s+[A-Za-z0-9._~+/=-]{20,}",  # an Authorization header
]))


def wip_ref(task_id: str) -> str:
    """The only ref a salvage may push to."""
    return f"refs/heads/wip/{re.sub(r'[^A-Za-z0-9_.-]', '-', task_id)}"


def binary_files(numstat: str) -> list[str]:
    """Pure: files git's --numstat marks as binary ("-<TAB>-<TAB>name")."""
    return [ln.split("\t", 2)[2] for ln in numstat.splitlines() if ln.startswith("-\t-\t") and ln.count("\t") >= 2]


def refusal(numstat: str, diff: str, cap: int = SIZE_CAP) -> str | None:
    """Pure: why this salvage must not be pushed ('binary', 'too-big', 'secret'), or None."""
    if binary_files(numstat):
        return "binary"
    if len(diff.encode("utf-8", "replace")) > cap:
        return "too-big"
    added = "\n".join(ln[1:] for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
    if SECRET_RE.search(added):
        return "secret"
    return None
