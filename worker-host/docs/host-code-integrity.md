# Workers must not change the host's own code (B-104): design

Status: **design for review**, not built. Asked by u64-security (31793); Chris said "Ok" (bus-dev 32408).

## 1. The problem, measured

Two facts make the host's code writable by its workers:

- **The account.** On a dedicated host the host and every worker run as one standard account (`sbworker`). The
  host's code is `<home>\app`, and that account has **FullControl** of it (inherited from `<home>`, read on the DevBox
  on 1 Dec). It needs it today because the host **updates itself**: `update.apply` writes the new release into
  `app\`.
- **The allowed directory.** Every worker is given `--add-dir <home>\app` so it can run the bus client
  (`app\workerhost\busclient.py`). That puts the host's code inside Copilot's and Claude Code's allowed file paths. On
  1 Dec two Darkstar sessions on the test VM tried to snapshot `app\README.md` (31791).

A worker, or a prompt-injected agent, could therefore change code the host runs at its next start: persistence
across tasks and coordinators. Workers already hold the account's credentials ("Honest limit", design.md), so what
this adds is code that runs **as the host**, outside any task, at a time no task chose.

## 2. What would and wouldn't close it

| Measure | What it stops | What it doesn't |
|---|---|---|
| (a) give workers only a copy of the bus client, not `app\` | the agent's own file tools writing `app\` by the allowed-directory route (the accidental case seen) | a **shell command**: `--add-dir` limits the agent's file tools, not processes it starts, and the account can still write `app\` |
| (b) the host checks its installed tree against the signed `tree_sha256` at every start | a changed file, an injected module, an edited release, when the checking code itself is intact | **a worker that also rewrites the check**: it runs inside the code being checked (and so does the supervisor) |
| (c) **`app\` admin-only**, and host releases installed by the machine's **SYSTEM** updater | **any** write by the account to the host's code, by any route | the host's **state, logs and saved briefs**, which stay the account's (the known limit; state is re-validated from the bus and the vault already) |

(a) and (b) are worth having and cheap, but **only (c) is a boundary.** So: phase 1 does (a) and (b) now, and
phase 2 does (c).

## 3. Phase 1 (one host release; bus first for one event)

**(a) A copy of the bus client, per task.** Before each launch the host copies the client's files to the task's own
folder, `<workers_root>\bin\<worker>-<seq>\workerhost\`: `busclient.py` and what it imports of the host's package
(`creds.py`, `redact.py`, `winapi.py`, `__init__.py`; a test keeps that set closed). Each copy is hash-checked against
its source (which the start check verified) and marked read-only. The worker's prompt and environment name that copy, and the agent gets `--add-dir` for
that folder **instead of `app\`**. The folder is deleted when the task ends. A worker that edits its own copy changes
only its own task.

**(b) A self-check at every start.** At start, before it polls or admits anything, the host:
1. re-verifies the **signed** `release.toml` it was installed from, against the admin-only `allowed_signers`
   (namespace `strugglebus-release`). It keeps a copy of that file and its `.sig` in `state\installed-release\` at
   apply time; their integrity rests on the signature, not on where they are kept;
2. hashes `app\`'s installed files exactly as `update.read_tree` and `update.tree_sha256` do, and compares the
   result with that release's `tree_sha256`;
3. on any mismatch, **takes no work**: the status problem `self-check-failed`, and a host event
   `self-check-failed` (`reason`: `tree-mismatch`, `signature-invalid` or `release-missing`), **bus first**. It still
   heartbeats, so the owner sees it.

A dev install from source (serial 0, `RELEASE.json` "manual") has no signed release to check against. It says so in
its status (`self-check: none`) and runs, as today.

**(b) runs before anything else of the host's is imported** (u64-security 32451.4). `wh.py` imports only the standard
library and one checker module, `workerhost/selfcheck.py`, which imports only the standard library too. Only after
the check passes does `wh.py` import `workerhost.cli` and the rest. `wh.py` today does
`sys.path.insert(0, <app>)`; that becomes an **append**, so a file planted in `app\` (a `json.py`, say) can never
shadow the standard library, which is in the machine's admin-only `Program Files`. A test plants a module whose
import leaves a marker file, changes the tree, and proves the marker is never written and the host refuses.

**(c) Interpreter isolation** (32451.1). Today every host's scheduled task starts
`python.exe "<app>\wh.py" --home <home> supervise`, read on the VM, the DevBox and the Surface on 2 Dec, and the
supervisor starts its child the same way. **Without `-I`**, Python reads the account's user `site-packages` (a
`usercustomize.py` or a `.pth` there runs inside the host), `PYTHONPATH` and `PYTHONSTARTUP`, and all of those are
the worker's to write. So:
- **every Python the host starts gets `-I`**: the supervisor's child, `wh start` without a task, the release
  self-test (`update.run_selftest`), the probe and the panel's `wh` calls;
- **the scheduled tasks' arguments get `-I`** in `install.ps1` and `tools/bootstrap.ps1`. **This one needs each
  existing host's task re-registered.** The supervisor is the task's own process, so `-I` in the child alone doesn't
  help: a `usercustomize.py` in the supervisor controls every child. It's the same kind of step as a re-pin (Chris
  OKs each, an elevated command, nothing of the host's run as admin);
- **the host reports it:** the self-check fails `not-isolated` when `sys.flags.isolated` is 0 in a host from a
  signed release, so a host whose task wasn't re-registered takes no work and says why.

**(d) No profiles, no AutoRun** (32451.2). The host's own PowerShell calls already pass `-NoProfile -NonInteractive`
(the pwsh version, the leaf key, winupdate), as does the engine updater's task, and the host starts no `cmd`. The one
`cmd` is the sign-in window the bootstrap opens for Chris (`cmd /k`); it gets `/d`. A test keeps it so: every
`pwsh`/`powershell` the code starts carries both flags, and every `cmd` carries `/d`.

## 4. Phase 2: the boundary (bootstrap and engine updater)

- **`<home>\app` becomes admin-only:** Administrators and SYSTEM have full control; the host's account gets **read
  and execute**. The bootstrap sets it, and a re-pin step for existing hosts does too.
- **Host releases are applied by the SYSTEM engine-update task**, the one that already installs Copilot and Claude
  from verified sources and reads nothing the account can write:
  - the host still finds, announces and **stages** a release, but it can no longer write `app\`;
  - the SYSTEM task fetches the release itself (the same pinned source and signature check as `update.py`, from an
    admin-only mirror), verifies `tree_sha256`, installs into `app\`, and keeps `app.prev` for the rollback;
  - it applies only while the host is idle, under the existing `updating.json` marker;
  - the host's own `update.apply` becomes a request to the SYSTEM task.
- **The SYSTEM task also checks `app\` against the signed tree every hour and at boot.** That check runs from an
  admin-only copy, so a worker can't edit it. On a mismatch it restores the signed tree from its own admin-only
  cache, and records `self-check-failed` in its admin-only `result.json` for the host to report. The DevBox's Wazuh
  FIM (rule 100711) independently alerts on any change outside an update.
- **The host's own `config.toml` moves under the admin-only part too** (32451.3). Today it's the account's to write,
  unlike the signed `fleet.toml`, and its change only shows as `models-changed-at-start`. In phase 2 it's written by
  the bootstrap or the App's deploy step and read-only to the host, so a worker can't change the host's channel,
  models or limits for later tasks. Changing it is then an owner step, like the fleet.

Phase 2 changes the self-update path: it's the largest piece, and gets its own review and a VM trial like serial 26's.

## 5. Bus, App and host

| Part | Owner | Bus first? |
|---|---|---|
| Host event `self-check-failed` (`reason`: `tree-mismatch`, `signature-invalid`, `release-missing`, `not-isolated`) and the status problem `self-check-failed` | **bus** | yes |
| SIEM rule for `self-check-failed` at level 12 (u64-security 32451.5) | **u64-security** | after the bus |
| Each existing host's scheduled task re-registered with `-I` | **host** (me) + Chris's OK per host | before the release that refuses `not-isolated` |
| Phase 1: the bus client copy, the start check, the kept signed release | **host** (me) | after the bus |
| Phase 2: the admin-only `app\`, the SYSTEM task applying releases and checking `app\` hourly, the bootstrap and re-pin steps | **host** (me) + Chris for each existing host's re-pin | |
| The App shows `self-check-failed` as a problem, with its reason | **App** | after the bus |
