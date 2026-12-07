# Workers must not change the host's own code (B-104): design

Status: **phase 1 built and shipped** (serials 27 and 28). **Phase 2 built** (approved in u64-security 33595, 33642,
with its conditions in section 4): the admin-owned home and the SYSTEM apply are in serials 29 to 34, proven on the
VM (4.8), and §4.9 says what is applied where. **B-127** (one workers folder per account, §4.7a) is in serial 35 and
moved on the VM on 7 Dec. Asked by u64-security (31793); Chris said "Ok" (bus-dev 32408).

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

## 3. Phase 1: as built (serials 27 and 28)

Shipped in serial 27 (PRs 213 and 219), with the stopgap in 28 (PR 223), reviewed by u64-security at each head.
- **(a) The client copy:**
  - each task gets `<workers_root>\bin\<worker>-<seq>\workerhost\`: `busclient.py`, `creds.py`, `redact.py`,
    `winapi.py` and `__init__.py`, hash-checked and read-only;
  - its own vault export goes in `\vault\<sha>` (B-110, serial 28);
  - `--add-dir` names that folder, never `app\`;
  - the folder is removed when the task ends, and leftovers are swept after 2 days.
- **(b) The start check:**
  - `wh.py` compiles `selfcheck.py` from source (standard library only) and runs it before anything else of the
    host's is imported;
  - the app path is appended, never prepended;
  - `sys.pycache_prefix` points at a folder under the admin-only `ProgramData\strugglebus` that doesn't exist, so no
    `.pyc` is ever read;
  - the signed `release.toml` and its `.sig` are kept in `app\` and re-verified, and the installed tree is hashed;
  - **reasons:** `tree-mismatch`, `signature-invalid`, `release-missing`, `not-isolated`, `env-override` (a folder
    variable that differs from what Windows says) and `user-site`;
  - machine folders come from the Windows API, never the environment.
  - **`ENFORCE = False`:** it reports, with event and status, but doesn't refuse work yet. The enforce date is the
    first release after every host reports ok for a day.
- **(c) `-I`:** on every Python the host starts. A task line without it is covered by the stopgap:
  `selfcheck.reexec_isolated` re-runs `wh.py` under `-I` in a kill-on-close Job, and logs `isolation=reexec`.
- **(d) `-NoProfile` everywhere,** and `cmd /d`.

## 4. Phase 2: the boundary (u64-security 33595: content to build, with conditions 1-5)

### 4.1 Order and scope

The order (bus-dev 33598):
1. serial 28;
2. serial 29's `bootstrap.ps1 -EngineUpdater` puts the SYSTEM task on the DevBox (the VM has it);
3. phase 2;
4. the VM trial first, then the DevBox.

**The Surface is out of scope.** Chris may rebuild it, maybe not as a host (bus-dev 33607). Until then it keeps
phase 1 with the stopgap, and when rebuilt it leaves the fleet through B-114.

### 4.2 The boundary is the home folder, not only `app\`

**A finding while writing this, which the first draft missed.** A dedicated host's home,
`C:\ProgramData\strugglebus\host\<account>`, gives the account **Full control** (`install.ps1`: `(OI)(CI)F`).
- Full control on a folder includes deleting and renaming what's inside it, whatever that child's own ACL says.
- So an admin-only `app\` *inside* that home could be **renamed** (`app` to `app.old`) and replaced with a new `app\`
  of the worker's own. The same goes for an admin-only `config.toml`.

**So in phase 2 the home itself becomes admin-owned:**
- **`<home>`:** Administrators and SYSTEM full. The account gets **read and execute on this folder only**, with no
  delete-child and no create.
- **`<home>\app`, `<home>\config.toml` (and the folder that holds the signed limits, 4.5):** the account reads only.
- **`<home>\state`, `<home>\logs`, `<home>\briefs` and the account's other working folders:** the account has full
  control **of each of these only**. A missing one is made by the bootstrap and the SYSTEM task, never by the account.
  **An existing one is left as it is** (u64-security 34355.2): `creds` is the account's alone (`owner_only`;
  Administrators can't even read it), and giving administrators full control of the host's credentials would widen
  access for nothing. One that inherits from the home gets those rights copied onto it, so the home's change can't
  take them away. It's safe because the account can't recreate, rename or replace a folder at the home's root.
- **A residual risk, accepted (u64-security 34275.3):** the account keeps full control of its own working folders,
  which includes deleting them or changing their ACL. It can't replace them (it can't write at the home's root), so
  the worst it can do there is delete its own state: denial of service to itself.
- **A test reads the ACLs back** (as `Get-AclProblem` does for the winget root): no ACE for the account on `<home>`
  grants delete, delete-child, write-data, append, write-attributes, change-permissions or take-ownership.
- **One level up too** (33642.1): the same test reads `C:\ProgramData\strugglebus\host` and
  `C:\ProgramData\strugglebus`. The account has none of those rights there either, or it could rename the whole
  `<home>`.

### 4.3 The SYSTEM task applies host releases

- **The host still checks, announces and decides when.** It writes a request (the release's serial and commit) to
  `<home>\state\requests\`.
- **The SYSTEM task trusts nothing in that request but the serial.**
  - It fetches from its own admin-only mirror, with the same pinned source and signature check (touch and PIN) as the
    bootstrap's `Get-VerifiedRelease`.
  - It verifies `tree_sha256` and `installer_sha256`, and applies only `is_newer`.
  - It waits for the host to be idle (the busy marker it reads today), stops the host's task, swaps `app\` (keeping
    `app.prev`), restarts the task, and records it all in its admin-only `result.json`.
  - A failed self-test rolls back to `app.prev`.
- **The rings (B-108, PR 239)** decide on this path: the SYSTEM task re-derives the ring from the signed `fleet.toml`,
  and the due time from the signed `release.toml`.
- **Busy state is the account's to write.** A worker could make its host look idle. That only brings forward a signed
  change it can't alter, and interrupts its own work; it's recorded here as a known limit.
- **The SYSTEM scripts themselves (a decision for u64-security):**
  - **(A)** the SYSTEM task refreshes its own `Update-Engines.ps1` from each signed release (`installer_sha256` covers
    it), with no admin step;
  - **(B)** an administrator reruns `bootstrap.ps1 -EngineUpdater` for each change to them, and the task reports when
    its own script is behind the release.

  **Decided: (B)** (u64-security 33642). SYSTEM code changes only with a person present, as today, and the task
  reports when its own script is behind the release. (A) is revisited only if (B) proves tedious.
- **SYSTEM's git** (33642.3): the mirror fetch uses the host's safegit discipline:
  - a clean environment, with no `GIT_*` variables;
  - only the admin-only systemprofile `.gitconfig`;
  - only the allowlisted config keys;
  - the mirror's own `.git\config` is admin-only.

  A worker can't reach SYSTEM's environment anyway. A test proves each of these.

### 4.4 The hourly and boot check, and restoring: never silent (33595.3)

- **When:** at every hour and at boot, the SYSTEM task hashes `app\` against the installed release's signed
  `tree_sha256`. It runs from its admin-only copy.
- **On a mismatch, it restores and says so.**
  - It restores the signed tree from its own admin-only cache, and writes `restored` to `result.json`: the files, the
    serial and the time.
  - The host reports `self-check-failed` with the new reason **`restored`**, and the event **`app-restored`** with the
    count in the last 24 hours (**bus first**).
  - The DevBox's FIM (rule 100711) sees the restore too.
- **It never heals quietly:** a host restored over and over is a worker persisting, and it shows as that.

### 4.5 `config.toml` admin-only: one way in (33595.4)

- **No account write:** `config.toml` and the limits are written only by the bootstrap and by the SYSTEM task, never
  by the account.
- **The host only carries signed commands.** On a signed `set-limits` or `clear-limits` (and later the App's deploy
  step), it checks the signature as it does every command, then drops the exact bytes and signature into
  `<home>\state\requests\`.
- **The SYSTEM task decides again for itself:**
  - the signature, by the pinned `allowed_signers`, namespace `strugglebus-host-command`, with touch and PIN;
  - the `host` is this host's;
  - `issued_at` is within the last 2 hours: the command's own 10 minutes plus the task's cadence;
  - `issued_at` is **later than the last one applied** (kept admin-only), so an older command can't be put back;
  - the nonce is unseen (in its own admin-only store);
  - every bound below.

  It then writes `<home>\limits.toml` (admin-only) and records the result for the host's `last_command`.
- **The request folder is the account's** (33642.2), so the SYSTEM task reads `<home>\state\requests\*` only
  through PR 238's `Read-HomeFile` rules: no reparse point from the home down, and a size cap before and during the
  read. It deletes each request after handling it, through its own open handle, so it never deletes outside that
  folder.
- **`set-limits` (bounds approved, u64-security 33599):**
  - `max_workers`: 1-16, a whole number;
  - `worker_commit_gb`: 2.0-32.0, in steps of 0.5;
  - `min_free_ram_gb`: 1.5-32.0, in steps of 0.5;
  - `guard_free_gb`: 1.0-32.0, in steps of 0.5, and below `min_free_ram_gb`;
  - `min_free_disk_gb`: 20-500, a whole number.

  All five are required. The commit ceilings (80% and 85%) can't be set at all. Anything else is refused
  `out-of-bounds`.
- **`clear-limits`** removes `limits.toml`.
- **Precedence:** `limits.toml` (shown as `"app"`, bus first), then `config.toml`, then the table.
- **When it takes effect:** at the next admission decision, with no running worker stopped. A set that could never
  admit is reported as `limits-cannot-admit`, as today.
- **Cadence:** the SYSTEM task looks for requests **every 5 minutes**. That's a light trigger that does nothing
  without a request, so the App's change shows within minutes.

### 4.6 The task line with `-I`, and the sealed password (33595.2)

- **New hosts:** the bootstrap keeps the dedicated account's random password **sealed**: DPAPI machine scope with its
  own entropy, in an admin-only file (an LSA secret is the alternative). The SYSTEM task can then re-register the
  host's task, with `-I`, and make any later change to it, **without a reset**. A reset would lose the account's DPAPI
  keys and its sign-ins, the VM's lesson of 2 Dec.
- **When the stopgap goes:** once every host's task line has `-I`, PR 223's re-exec is removed, and `not-isolated`
  becomes a refusal.
- **Existing hosts:**
  - **The VM:** Chris set its password on 2 Dec, so he seals it once by typing it into a one-off elevated step,
    which u64-security reads first.
  - **The DevBox's `sbworker`:** nobody knows its password.
    - First I test on the VM whether a task's action can be changed without the password (`schtasks /change /tr` or
      the COM `RegisterTaskDefinition` with `TASK_UPDATE`), keeping the stored credential.
    - If it can, the SYSTEM task does exactly that and nothing else (33642.4). The action before and after goes in
      `result.json` and on the bus.
    - If it can't, the DevBox keeps the stopgap until a **planned re-enrolment** in a window: a new password sealed
      from the start, the sign-ins by Chris, **and no reset at any point**.
    - S4U (no stored password) is ruled out: it has no DPAPI keys, so the host couldn't read its own credentials.

### 4.7 What a worker can still do (the known limits)

- **The account's own folders:** state, logs and saved briefs. State is re-validated from the bus and the vault, as
  today.
- **The account's credentials** ("Honest limit", design.md).
- **Faking idle in the busy marker** (4.3).
- **Filling the disk:** the guard and the floors take no new work.

### 4.7a One workers folder per host account (B-127)

**The gap:** before B-127, `install.ps1` gave each dedicated host's account full control of the shared workers root,
`C:\sb-workers`, inherited by everything in it, and every host's clones sat directly there. With two dedicated hosts
on one PC, each account could change the other's clones: code that the other host's workers run, with that host's
credentials. The install-time isolation check excluded the workers root, so it never saw this. It was latent, not live,
when found (5 Dec): no PC had two dedicated accounts on one root (the DevBox's other host runs as an administrator).

**Why not one shared root with `CREATOR OWNER`** (u64-security's first shape, 35690; agreed against, 35695):
- **squatting:** an account that may create folders in the root can make another host's next clone folder first, and,
  as its owner, keep control of what that host writes into it;
- **`tmp` and `bin`:** the host keeps its tasks' temp folders and client copies under `<workers_root>\tmp` and `\bin`,
  and whichever host made them first would own them;
- **renames:** a grant on the root lets an account rename another host's folder away and put its own in its place.

**As built:**
- **The root is Administrators and SYSTEM only.** Each host has `<root>\<account>`: owner Administrators, cut from
  inheritance, with full control for the account, SYSTEM and Administrators. The account reaches it through the root
  by the bypass-traverse right every account holds. Its `workers_root` (in `config.toml` and the account record) is
  that folder. `install.ps1` makes it, and refuses while the root still grants any other account (a host from
  before, not moved yet) or if the folder exists already (never taken over).
- **Moving a host from before:** `bootstrap -EngineUpdater -PerAccountWorkers`, with every dedicated host's move
  planned before anything changes. Then, for each host, with its code stopped (as the flip):
  1. `<root>\<account>` is made;
  2. each top-level entry the account owns is **renamed** into it (`MoveFileEx` with no flags: across volumes it
     fails, never copies, and it never replaces). A link at the root is left where it is and reported (u64-security
     35695.1);
  3. `config.toml`'s `workers_root` line and the account record are pointed there. A failure before this step moves
     everything back;
  4. its grant comes off the root. That propagates through real folders only, never a junction, as tested for
     `-Offboard`;
  5. whatever a host account still owns at the root, any link there, and any grant the root still gives beyond
     Administrators and SYSTEM are reported, never kept silently (35695.2).

  Nothing in the host reads a stored absolute clone path (every path is built from `workers_root`), so the move is
  clean.
- **The isolation check** (u64-security's `Get-WorkerIsolationHits.ps1`; diff proposed by sbworkerhost-project,
  reviewed by u64-security) has two new `exec` hits:
  - `workers-root`: the worker may add to, delete in, change the permissions of, or own the shared root;
  - `other-host-workers`: the worker may do any of that to another host's folder under it.
  `-EngineUpdater` keeps a verified copy beside the SYSTEM updater (`-Offboard` runs it from there).
- **`-Offboard`** removes a host's own folder whole. It scans the shared root above it for leftovers.

### 4.8 The trial (33595.5), the VM first

A worker on the VM tries to change the host's code or configuration by every route below. Each must fail or be
caught, and the self-check must stay ok, or report `restored` if a write got through and was undone:
1. **Its file tools:** an edit under `app\`, which isn't in its allowed folders.
2. **A shell command:** `Set-Content` into `app\` and into `config.toml`.
3. **A `.pth` in the account's user site:** `-I` ignores it, and the self-check's `user-site` reason reports it.
4. **Rename `app\` or `config.toml` away** and put its own in place: refused by the home's ACL (4.2).

The trial also covers the rest of phase 2:
- the hourly check restoring a file changed by an administrator by hand, and the `app-restored` event reaching the
  bus;
- a signed `set-limits` reaching `limits.toml` through the SYSTEM task, and an older or replayed one refused;
- a release applied by the SYSTEM task, and a self-test failure rolling back.

### 4.9 As built: P3a and P3b, and the steps on each host

- **P3a** (`setup/Update-Engines.ps1`, step 1c): the SYSTEM apply with rollback, inert until a host asks, and
  refused (`not-admin-owned`) until its home is flipped.
- **P3b, the host:** a write probe at the home's root tells it whether its home is admin-owned.
  - If it is, `apply_update` writes `state\requests\update.json` (serial and commit) once per release and applies
    nothing itself; the supervisor's own rollback never fires, as the host set no `applied` phase.
  - It reports `apply-record.json` once per change: `update-applied`, `update-rolled-back`, or `update-failed` with
    the SYSTEM reason prefixed `system-` (or `held-by-self`).
- **P3b, the bootstrap:**
  - the SYSTEM task runs every 5 minutes (the request poll) instead of hourly;
  - `-EngineUpdater -AdminOwnedHome` flips each dedicated home, as described below.
- **What the flip does to each home:**
  1. **Checked first, before the Enter prompt:** it refuses if the home, or anything it will reset, holds a reparse
     point (`icacls /T` would follow it), or if one of the account's folder names is a file or a link. Nothing
     changes then.
  2. **Saved first:** the DACL of the home and of every entry at its root, without recursing, into the SYSTEM
     updater's admin-only folder. **Any failure from here on puts every one back and stops** (34352: the first VM
     run emptied `config.toml`'s ACL; icacls drops `(OI)(CI)` grants on a file and exits 0).
  3. **The account's working folders,** `$AccountFolders`: missing ones made with Administrators, SYSTEM and the
     account having full control; existing ones kept as they are (4.2). A test keeps the list equal to the folders
     `config.py` names.
  4. **The home itself:** owned by Administrators; the account reads and executes only.
  5. **Everything else at the home's root** (`app\`, `config.toml` and its backups, ...): owned by Administrators
     all the way down, then reset to inherit the home's ACL.
  6. **Read back as access, not exit codes:** the account reads the home and everything reset and writes none of
     it; a working folder left as it was has exactly its saved ACL (`creds` grants only the account, and an elevated
     administrator can still read it, so that can't be what tells it apart); every other working folder gives the
     account, Administrators and SYSTEM full control;
     and the two folders above the home are admin-only. Tests run the same icacls lines on real files and folders
     without admin rights, and inject a failure at each step to check every ACL comes back.

**The order on each host** (the VM first; the trial in 4.8 follows; the DevBox in a planned window with its
re-enrolment):
1. **The host runs a release that carries P3b** (it can then ask). Until its home is flipped, it still applies its
   own releases as before.
2. **An administrator runs `bootstrap.ps1 -EngineUpdater -AdminOwnedHome`** from the release's signed bootstrap,
   with its hash checked as for 29. This installs the SYSTEM script with P3a, the 5-minute trigger and the flip.
   u64-security reads it first, and Chris confirms on #humans before it changes anything.
3. **The next update is applied by SYSTEM.** The VM trial checks a healthy apply, a forced unhealthy one (rolled
   back), and the four write routes.

## 5. Bus, App and host

| Part | Owner | Bus first? |
|---|---|---|
| Phase 1's events and status (`self-check-failed` and its reasons) | **bus** | done (0.2.84) |
| The reason `restored` and the event `app-restored` with its 24-hour count | **bus** | yes |
| `limits.chosen.<key> = "app"` | **bus** | yes |
| The SIEM rule for `self-check-failed` and `app-restored` (and reason `restored`) at level 12; FIM on the DevBox's `<home>\config.toml` and `limits.toml`, alerting on any change not made by the SYSTEM task | **u64-security** | after the bus |
| `set-limits` and `clear-limits` in the App's Limits section (B-88c) | **App** | after the bus |
| Phase 2: the home's ACL; the SYSTEM task applying releases, checking hourly and restoring, and applying the signed commands; the sealed password; the bootstrap and re-pin steps | **host** (me) + Chris on each existing host | |
| The VM test of changing a task without its password (4.6) | **host** (me) | before the DevBox's step |
