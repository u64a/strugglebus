# Removing a worker host (B-30): the PC side

Status: **built** (serials 35 and 36, App 1.7.30, bus 0.2.87 and 0.2.88): the PC side (`bootstrap.ps1 -Offboard`:
part 1 PR 288, part 2a PR 292), the host's signed `offboard` (part 2b, PR 298, `sign_outs` PR 312), the bus's events
(B-30a) and the App's Remove a host (B-30b, B-30c). Still to come: the VM trial of a whole removal, with a disposable
host. Reviewed by u64-security, prox-manager and bus-dev. It builds on the November design agreed on
#humans 28890-28897, and on what has changed since: admin-owned homes (B-104), the machine's SYSTEM updater shared
by every host on a PC, the account-only `creds` folder, and the lessons of the VM tests.

The App's Remove screen and the bus calls are bus-dev's (B-114a takes a host out of the fleet already). This
document is what happens **on the PC**, and what proves each step.

## 1. Decisions already made

- **Two ways in:** (A) **normal**, the PC is reachable and an administrator runs the removal on it; (B) **lost**, the
  PC is gone or untrusted, and everything is done centrally. Both start with the same operator-approved record.
- **Chris, 27 Nov: the host's local logs are deleted**, not zipped or kept.
- **Admin-side confirmation in both cases.** The host's own calls (retiring its identities, deleting its own vault
  entries) are tidying only; nothing counts as done until the admin side has checked it.
- **A host identity record is deleted only after the bus confirms that exact identity retired** (30 Nov: six
  relayed as retired, five actually were; the sixth was left live with its only secret gone).
- **Names are never reused:** a removed host's name, SPN and leaf SAN are not given to a new host.
- **Only what the installer made is removed.** The account is deleted only if `host-account-<name>.json` says
  `created_by_bootstrap: true`, and it is identified by the **SID** recorded there, never by name alone.

## 2. The offboarding record (both ways)

Made in the App's Remove screen and approved by a human (Windows Hello), then posted as the bus event
`offboarding-started`:
`{host_name, spn, agent_ids[], leaf_san, leaf_serials[], ca_serials[], mode: normal|lost, account, sid}`
No credentials, ever. Every later step is a bus event under the same record, so the bus holds the whole trail.

## 3. The order, normal way (A)

| # | Step | Who | Proof |
|---|---|---|---|
| 1 | **Out of the fleet** (signed fleet without the host) | App (B-114a) | the host logs `fleet-loaded` without itself, and stops claiming |
| 2 | **Drain** (signed `drain`) | App, then the host | `workers=0` in its status |
| 3 | **The host tidies itself** (signed `offboard` command), **first writing its own unsaved-work report** (below): retires its **agents** (one call each, `POST /api/spn/agents/{name}/retire`); deletes its own KV; signs out of gh, Copilot and Claude locally. **Not its SPN:** there is no self-revoke route, by design (bus-dev 35397) | the host, as its account | its events; checked again centrally in 5 |
| 4 | **Unsaved work** in its worker folders (uncommitted, unpushed, held `git-failed`) | the removal script, from the host's report and its own file-only check | listed; **refused** unless `-DiscardUnsaved`. Then, for each discarded folder, the report and the bus get the repo's remote URL, the branch, the HEAD commit id, the unpushed commits' count and ids, and the **count** of uncommitted files: never names, diffs or content (u64-security 35408) |
| 5 | **Central revocation** (below) | bus-dev, prox-manager | each read back (below) |
| 6 | **Local removal** (below) | an admin, `bootstrap.ps1 -Offboard` | the leftovers check (7) |
| 7 | **The leftovers check** | the removal script | nothing found for the SID |
| 8 | **The report and a confirmation code**, compared in the App | the script, then a human | `offboarding-finished` on the bus |

### 5. Central revocation (also the whole of way B)

- **The bus:** any agent the host didn't retire itself is retired, then **the SPN is revoked by the App's Remove
  screen** (operator-only, a human's approved act; there is no route for a host to revoke its own SPN, so a
  compromised host has one route fewer). **Read the SPN's state back** before step 6 depends on it (the 30 Nov rule).
- **OpenBao: one script, u64-security's** (it owns the cert roles and the `agent-<host>` policies; prox-manager has
  no OpenBao admin rights, and shouldn't). Keyed by the host name, each step read back, one tick on the Remove screen
  (prox-manager 35428):
  1. **The policy first:** `agent-<host>` must grant only `agents/{data,metadata}/<host>/*`, or the script stops.
     This is what confines step 4's advisory KV delete (its account may be the compromised party).
  2. **Disable the login** by deleting `auth/cert/certs/<host>` (cert auth has no disabled flag). Read back: 404.
  3. **Tokens:** list the token accessors and revoke those whose `meta.cert_name` is `<host>`
     (`revoke-prefix` on the cert login would revoke every host). Read back: none left. Normally empty, since hosts
     revoke their own token after each use.
  4. **KV:** recursive delete of `agents/metadata/<host>/...` (destroys every version; a soft delete is not
     revocation). Read back: `LIST` gives 404.
  5. **The policy itself** is deleted. Read back: 404.
  - There's no AppRole: hosts use cert auth only.
  - **"A fresh login is refused"** needs the host's leaf, so it's checked in way A only, before step 6 deletes it.
    In way B, the role's 404 is the evidence, and u64-security's audit alert covers any later attempt.
- **The CA: one script, prox-manager's** (`scripts/lan-ca/offboard-host.py`, a dry run by default), the second tick:
  remove the host's `jwk-host-<x>` provisioner and its x509-policy name from `ca.json` (keeping a backup), restart
  step-ca, revoke its current serials. Read back: the provisioner is gone from `/provisioners`, a token mint for
  `<host>.u64.lan` is refused, `/health` is OK.
  - **OpenBao doesn't check CA revocation today,** so the deny at OpenBao (the role's deletion) and the bus is what
    closes the door. **An option for later** (not needed for B-30, u64-security's call): OpenBao's cert auth can
    check a CRL or OCSP published by step-ca, so a revoked serial would itself be refused at the vault.
- **The App:** revoke the host's device enrolment.
- **The SIEM** (u64-security): for a PC that runs a Wazuh agent, remove the agent from the manager and its key from
  `client.keys`, and confirm it shows as removed. Way A does it after local removal; way B at once. On the Remove
  screen's checklist as "SIEM agent removed (u64-security)".
- **A removed identity trying again is loud:** the bus logs `retired-identity-used` (the name and the source
  address) whenever a retired SPN or agent tries to authenticate, and OpenBao's audit shows the disabled role's
  refusals. u64-security alerts both at L12; in way B that's the signal the lost PC is in use.
- **Outside services** (a checklist on the Remove screen, ticked by the human): GitHub (the host's token and any
  deploy keys), Copilot, Claude (its OAuth token at claude.ai), Forgejo.

### The unsaved-work check: never git as an administrator (u64-security 35610)

An administrator running git in a worker's repository runs what that repository's own `.git/config` names (filters,
`core.fsmonitor`, hooks, `includeIf`, a pager): code execution as admin, chosen by the worker. `safe.directory` would
defeat exactly the guard against it. So the removal **never runs git in a worker folder**:
- **(a) host-reported:** the host, as its own account, writes `state\offboard-unsaved.json` in step 3: per folder, the
  remote URL, branch, HEAD id, unpushed ids and uncommitted count. A lying host hides only its own loss.
- **(b) admin-checked:** the script reads `.git` **as files**, with nothing executed: only `HEAD`, `refs/heads/*`,
  `refs/remotes/*/*` and `packed-refs`, each capped at 1 MB; only 40- or 64-hex ids and git's ref-name rules are
  accepted, and nothing else is echoed. **A link anywhere read is refused and reported** (the no-follow test, as
  `Remove-TreeNoFollow`), and a `.git` **file** (a worktree's `gitdir:` pointer) isn't followed: that folder is
  possibly unsaved. A folder whose local tip differs from every remote-tracking ref, or which the host didn't list,
  is flagged. It can't count uncommitted files; that comes from (a).
- **(c)** If (a) is missing or malformed (a broken host), **every** worker folder of the host is possibly unsaved, so
  `-DiscardUnsaved` is required.

The report labels each finding `host-reported` or `admin-checked`.

### 6. Local removal (`bootstrap.ps1 -Offboard <account>`, normal way only)

It's a **mode of the bootstrap**: already pinned by the signed release's `bootstrap_sha256` and shipped
Authenticode-signed by the App, so there's no new pin or download path. It runs **elevated, never from the host's own
folder**, and changes nothing until it has printed the whole plan and the operator has confirmed it. `-PlanOnly` prints
the plan and changes nothing (B-30 part 1); `-DiscardUnsaved` and `-LastHost` are as below. In way A, its report file
(no secrets) goes to the App's "import the host's report", which checks the schema and the confirmation code (the
first 8 hex digits, in capitals, of the SHA-256 of the file's bytes) before posting the steps. The operator confirms by
typing the account's name, or a script gives it as `-ConfirmAccount <name>`; **`-Yes` never confirms a removal** (it's
refused with `-Offboard`: u64-security 35665.3). Each step's outcome is printed and recorded, and after a failure the
rest are skipped. Tasks are matched to the account **by SID only**, never by name (on a domain-joined PC,
`DOMAIN\sbworker` is another account).

**The report** (`C:\ProgramData\strugglebus\offboard-reports\offboard-report-<account>-<UTC stamp>.json`, written
whatever happened): `v`, `account`, `sid`, `home`, `workers_root`, `mode`, `host_reported` (`present` or `missing`),
`unsaved` (one summary per discarded folder: `folder`, `source`, and B-30a's fields as far as that source knows them;
an `admin-checked` one has no remote address and no uncommitted count, and says so by leaving them out), `local_removal`
(`detail`, `outcome`, `note` per step), `leftovers` (step 7's findings), `left`, `isolation` (the check's `exec` and
`info` counts, or null if the account step never came), `credential_manager` (a note: those entries live in the profile
and go with it), `written_at`.

**Where the worker folders are** comes from an admin-owned source (u64-security 35631.2): the account record's
`workers_root` (written at install from now on), or for a host installed before that, `C:\sb-workers`, the folder the
bootstrap gives every host. An admin can say otherwise with `-WorkersRoot`. The host's `config.toml` is only a
cross-check: a different path there, a link, or anything but a full path refuses the plan.

**Taking over what administrators are kept out of** (the account's `creds`, or a worker's own ACLs): the walk deletes
whatever it can, and only an entry it can't list or delete is taken over: owner Administrators, DACL Administrators
and SYSTEM, set on **that entry alone** (`SetFileSecurity`, with SeRestorePrivilege), never with `icacls /T` or
`SetNamedSecurityInfo`, which walk the tree below to propagate inheritance and could walk through a worker's link. A
link is never taken over or entered: it's removed as a link.

1. **Stop the host:** `Stop-ScheduledTask`, then stop **every** process of the SID (any image), with a bounded wait.
   `Unregister-ScheduledTask` alone does **not** stop a running host (VM, 28 Nov), and a live process keeps the
   profile's hive loaded.
2. **Unregister the host's task** (found exactly, as `Get-HostTask` finds it: name, account, Program Files
   Python, `--home`).
3. **Worker folders:** the folders under the workers root that the account owns, found again at this point; delete
   them (after step 4's check), link-safe (a junction a worker made must never lead the delete outside its folder).
   A folder whose owner can't be read refuses the plan: whose it is can't be told.
4. **The home:** delete it, link-safe, **logs included** (Chris). On an admin-owned home this needs no ownership
   change; `creds` is the account's alone, so it's taken over as above (it's being destroyed).
5. **The machine-wide records of this host only:** its entries in the SYSTEM updater's `apply-record.json`,
   `app-check.json` and `settings.json` (`host_homes`), and its `acl-before-flip-<name>-*.json` saves.
6. **The account** (only if `created_by_bootstrap`), in this order, which the VM taught us:
   - the profile (`Win32_UserProfile` by SID), **while the account still exists** (after `Remove-LocalUser` the
     owner lookup fails). If the hive is still loaded, the script says so and offers a retry after a reboot;
     it never reboots by itself;
   - **every user right naming the SID** (`LsaRemoveAccountRights`, all rights): the logon denials and the batch
     right. Deleting the account leaves them behind as orphaned SIDs otherwise (found on the VM, 5 Dec);
   - its `SpecialAccounts\UserList` entry;
   - `Remove-LocalUser`, then `host-account-<name>.json`.
7. **Left as they are, and listed in the report:** the tools installed machine-wide (Python, Git, PowerShell 7, gh,
   Copilot CLI, Claude Code), the machine policy from `setup\`, and, **unless this was the last host on the PC**, the
   SYSTEM updater's task and folder, the pinned `allowed_signers` and `bus-ca.crt`. With `-LastHost` (refused if any
   other host's home remains under `host\`), those go too, with the same link-safe delete. **(B-30 part 2a runs the
   removal without `-LastHost`; with it, only the plan, until a later part.)** The workers root itself stays, but
   **the account's grant on it is removed** (step 3): install.ps1 gave it full control there, inherited by every folder
   below, other hosts' included. The change propagates to those inherited copies, and propagation goes through real
   folders only, never through a junction (tested on Windows PowerShell 5.1 and 7, and pinned by a test; a standard
   account can make junctions, not symbolic links).

### 7. The leftovers check

Nothing may name the SID afterwards: no process, scheduled task, folder owner or ACE under `C:\ProgramData\strugglebus`
or the workers root, user right, `UserList` entry, Credential Manager entry, or profile. `Get-WorkerIsolationHits`
runs once more for the SID. Any hit is reported, never silently fixed.

As built (B-30 part 2a, u64-security 35665.2):
- **The two trees** are scanned by a no-follow walk (a link is neither entered nor read), each entry's owner and every
  ACE, inherited ones included, at most 200,000 entries per tree. The codes are `acl-or-owner:<tree>:<count>`,
  `acl-unreadable:<tree>:<count>` and `acl-scan-capped:<tree>`; the first 20 paths are printed, never put in the report.
- **The isolation check** runs just before the account step, because it finds the account by name. It runs from the
  SYSTEM updater's admin-only folder, where `-EngineUpdater` copies it from the verified stage from this release on,
  **never from the host's own folder**. Its exec hits give `isolation-exec:<count>`; if it isn't there or fails, the
  code is `isolation-unchecked`. Unknown is not clean.
- **Credential Manager entries** live in the account's profile, so they go with it (or after a reboot, if the profile
  was loaded). The report says so rather than claim a check it didn't make.

### Step 3 as built: the host's signed `offboard` (B-30 part 2b; u64-security 35690, bus-dev 35691)

- **The command:** `verb: "offboard"` with one field, `record` (the offboarding record's UUID), and nothing else: no
  path, program or list (`unknown-field`). It's refused `not-drained`, with nothing touched, unless the host is paused
  with no worker running or claimed. The App's `drain` comes first.
- **Then the host is permanently `offboarding`:** it takes no work again. `resume`, `update` and every sign-in are
  refused `offboarding`, a second `offboard` is `already-offboarding`, a local `resume` is refused, and no update is
  ever started. It keeps sending its heartbeat and status.
- **One step a tick, kept in its state** (a restart carries on):
  1. the unsaved-work report (`workerhost/offboard.py`, through `safegit`; a clone it can't check is listed
     `unchecked`, and a name the removal can't take or more than 256 clones marks the report `truncated`, which the
     removal treats as missing);
  2. each worker identity it minted and still holds is retired, one every 7 seconds (under the SPN's ~10 a minute).
     The bus goes first, then the copy. A 404 or a failure is **unconfirmed, never counted as retired**;
  3. its own KV is deleted: the unconfirmed identities' copies (the App's bus step revokes them centrally), the Claude
     and GitHub tokens, its sealing key and its SPN copy. **Never its own agent's entry:** it still reports, and the
     App retires it;
  4. the sign-outs, each read back (four today; Codex adds a fifth, B-111): `gh auth logout` until `gh auth status` fails; the Copilot CLI, which has no
     sign-out command, by deleting its two generic credentials (`copilot-cli/https://github.com:<login>` and
     `https://github.com:<login>.copilot-cli`, exact forms only) from the account's own vault; Claude (its token
     gone, and any `.claude\.credentials.json` in the profile); the GitHub token (gone);
  5. `host-offboarded`: `record`, `unsaved_folders`, `unchecked_folders`, `agents_retired`, `agents_unconfirmed`,
     `kv_deleted`, `signed_out`, `sign_outs` (how many it tried, PR 312) and `sign_out_failed` (the first that didn't
     take). Counts and codes only. Clean is `signed_out == sign_outs` with `agents_unconfirmed == 0`, whatever the
     host's engines.
- **The contract** is document-only: `contracts/host-command/cmd-offboard.json` and `offboard-composed.json`. The
  set's signer was a throwaway nobody holds, so the host's test signs the App's exact bytes at test time with an
  in-memory hardware-shaped key.

## 4. The lost way (B)

Steps 1 and 5 only, plus the report. Without the PC, local removal is impossible, so the central revocation is what
makes the host harmless: its SPN revoked, its OpenBao login and tokens refused, its leaf revoked and denied, its App
device revoked, its SIEM agent removed. **If the PC is found later, it is wiped, never brought back** (its name
isn't reused).

**The leaf's private key stays on the lost PC**, and OpenBao doesn't check CA revocation, so a revoked serial alone
stops nothing. The real control is the deny at OpenBao and the bus, and it is **a step with its own read-back:** a
login attempt with the old leaf is refused at both (u64-security 35408).

## 5. Events (bus first, bus-dev)

`offboarding-started`, `offboarding-step` (`{step, outcome, detail}`, no secrets), `offboarding-finished`
(`{confirmation, left: [...]}`), and `retired-identity-used` (`{name, source}`, §3 step 5). The host's own tidy step
emits its usual events (`identity-retired` and so on).

## 6. Tests and the trial

- **CI:** the plan from fixtures (normal, lost, last host, not created by the bootstrap, unsaved work); the order
  (stop, processes, task, folders, profile, rights, user); the link-safe deletes (a junction inside a worker folder
  and inside the home); the user-rights removal by SID; refusals (a name whose SID doesn't match the record).
- **The VM:** a disposable second host (`sbworker2`, as in the November coexistence test) enrolled, then removed
  the normal way; the first host keeps working throughout; then the leftovers check; then a lost-way run against a
  third disposable identity. Each with Chris's "VM go".

## 7. Open questions

1. ~~**bus-dev:** the SPN's self-retire call~~ **Answered (35397):** none, by design. The host retires its agents;
   the App revokes the SPN in step 5, both ways.
2. ~~**prox-manager:** OpenBao in one scripted step~~ **Answered (35428):** two scripts, two ticks: OpenBao
   (u64-security) and the CA (prox-manager), each step read back (§3, step 5).
3. ~~**u64-security:** `-DiscardUnsaved`'s list~~ **Answered (35408):** more than folder names, never content (step 3).
