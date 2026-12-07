# StruggleBus worker host

The worker host turns a Windows 11 PC into a place where AI coding agents do real work. A **coordinator** agent
posts a task on the bus: a repository, a branch, and a brief pinned to a commit in its notes repository. The host
checks the task and agrees with the other hosts which of them takes it. It then runs the agent (**Claude Code** or
**GitHub Copilot CLI**) in a clone of its own, watches it, and reports back on the bus. The agent pushes a branch
and opens a pull request; a person decides whether to merge it.

Windows 11 only. Python 3.13 (3.12 still works), standard library only.

- **Install a host:** use the Windows app; see [docs/INSTALL.md](../docs/INSTALL.md#6-add-a-worker-host). With an AI
  agent helping: [docs/INSTALL-FOR-AGENTS.md](../docs/INSTALL-FOR-AGENTS.md#4-a-worker-host).
- How it works: [`docs/design.md`](docs/design.md). How the app and a host fit together:
  [`docs/app-host-integration.md`](docs/app-host-integration.md).
- For coordinators (posting tasks, reading replies): [`docs/coordinator-guide.md`](docs/coordinator-guide.md).
- Signing the fleet list and releases: [`docs/signing-keys.md`](docs/signing-keys.md).

Nothing in this repository holds a secret. Each host's credentials are made on the host and kept there, protected
for the host's own Windows account (DPAPI).

## What the host does

A small Python program runs as a scheduled task, under its **own** Windows account.
- **What it listens to:** one bus channel (`worker-hosts` by default). It considers only `question` messages from
  the coordinators the **signed fleet** names.
- **The checks:** every field of a task against fixed patterns.
- **The brief:** read from the coordinator's notes repository, at the exact commit the task pins.
- **Its capacity:** it checks it has room, in memory, disk and CPU, for another worker.
- **The claim:** it claims the task against the other hosts, and the lowest claim wins.
- **The run:** the winner starts the agent in that worker's own clone, with a fixed preamble plus the brief,
  supervises it, posts `finished`, and cleans up only what can't lose work.

An ordinary bus message can't stop, update or reconfigure the host, beyond `cancel` (of a task not started yet, or
a coordinator's own started task), `set-model` and `status`. Anything more is a command **signed by a site key in the
Windows app**: pause, resume, drain, update, `stop-worker`, the sign-ins and `offboard`. The signature is the
authority, and the bus only carries it ([docs/app-host-integration.md](docs/app-host-integration.md) §4).

## Trust, in short

- **Bus messages are data, never commands.** The host never logs or runs message text, or puts it in a prompt. A
  worker's prompt is a fixed preamble plus a brief read from git at a pinned commit.
- **Who may task a host** is decided by the **fleet**: a document the bus holds, changed in the Windows app, and
  signed with the operator's hardware key (a touch and its PIN). Each host checks the signature against keys pinned
  in `C:\ProgramData\strugglebus\allowed_signers`, which only administrators can write. Nothing on the bus, and no
  repository, can change who a host trusts.
- **What a worker may clone** is fenced twice: by the host's own allowed remotes, and by each coordinator's signed
  `repos`.
- **The host's own Windows account** (made by the installer) is a standard user. It can't sign in at the keyboard
  or remotely, can't administer the PC, and can't change programs installed for the whole PC. The agent programs are
  installed machine-wide, and **the machine** updates them (a SYSTEM task, in the nightly window). The installer
  checks that nothing this account can change runs as anyone else.
- **What the account does NOT separate: one task from the next.** Every task on a host runs as that one account and
  shares its profile, so a task that turns hostile could change what later tasks run, including other coordinators'
  tasks for other repositories. For example, Copilot CLI's machine-wide program is a launcher that runs a copy kept
  in the account's own profile, which the account can change (found 29 Nov 2026; checks for it are being added). So
  **only authorise coordinators on one host that you'd trust with each other's work.** Separating tasks from each
  other (a fresh profile per task, or per coordinator) is a design decision still to make.
- **Self-update** takes only releases signed with the project's hardware keys. It checks the code's hash, tests it
  before switching, and rolls back a release that keeps failing.
- **Workers have unrestricted shells** (the agents need them). That's why the host has its own account, away from
  anything a worker shouldn't read.

## Put a host on a PC

**Use the Windows app** (**Admin, Add a host**). It saves a signed installer and a data file; you run the installer
once, as administrator, at the new PC's own keyboard. It installs everything, makes the host's account, enrols it,
and signs its agent programs in. Step by step: [docs/INSTALL.md](../docs/INSTALL.md#6-add-a-worker-host). About
fifteen minutes.

What the PC needs first:
- **Windows 11**, with an administrator account;
- **App Installer** (winget) from the Microsoft Store;
- Windows' **OpenSSH Client** (Settings, System, Optional features);
- a **GitHub account** for the host's agents, and a **Claude** subscription and/or a **GitHub Copilot** licence.

The installer adds Python, Git, PowerShell 7, the GitHub CLI and the agent programs itself.

**Where it puts things:**
- **The host's home:** `C:\ProgramData\strugglebus\host\<account>`. That's where `config.toml`, `logs\`, `state\`
  and the code (`app\`) live.
- **Workers' clones:** `C:\sb-workers\<account>`, the host's own folder (B-127). The shared root, `C:\sb-workers`,
  is administrators-only. A host installed before B-127 keeps its clones in the root until an administrator moves
  it (`bootstrap.ps1 -EngineUpdater -PerAccountWorkers`).
- **The task:** `StrugglebusWorkerHost`, or `StrugglebusWorkerHost-<account>` if the PC already has a host.

## Day to day

Most of this is in the Windows app's **Hosts** page.

**On the PC itself, never run the host's own code as an administrator.** Its home belongs to the host's account,
by design, and the agents it runs can act as that account. So whatever is in the home may have been changed, and an
administrator running `wh.py` from there would hand that account administrator rights. As an administrator, only
**read** the host's files, and **drop** the small instruction files it acts on. Both are data, never code.

```powershell
$t = Get-ScheduledTask -TaskName 'StrugglebusWorkerHost*' | Select-Object -First 1
$hostHome = [regex]::Match($t.Actions[0].Arguments, '--home "([^"]+)"').Groups[1].Value

# What it is doing: the line `wh status` would print.
(Get-Content (Join-Path $hostHome 'state\status.json') -Raw | ConvertFrom-Json).heartbeat_line

# Tell it to pause, resume or drain: a file the host reads, acts on, and deletes.
function Send-HostControl([ValidateSet('pause', 'resume', 'drain', 'status')][string]$cmd) {
    $name = '{0:D20}-{1}.json' -f [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds(), [guid]::NewGuid().ToString('n').Substring(0, 8)
    $dir = Join-Path $hostHome 'state\control'
    New-Item -ItemType Directory -Force $dir | Out-Null
    [IO.File]::WriteAllText((Join-Path $dir $name), "{`"cmd`": `"$cmd`", `"args`": {}}")
}
Send-HostControl pause
```

The table below is the `wh` command line. Use it as written on a host installed **by hand** under your own account.
On a host with its own account, use the snippet above for the same commands (`pause`, `resume`, `drain`), and Task
Scheduler (`Start-ScheduledTask` / `Stop-ScheduledTask`) to start and stop it.

| You want | Type | What happens |
|---|---|---|
| The machine back for a while, keep the half-done worker | `wh pause` | No new claims (tasks are refused `paused`); running workers continue. |
| Take tasks again | `wh resume` | Claims resume. |
| Let workers finish, then switch off | `wh drain` | No new claims; when the last worker ends, the host posts `stopped` and exits. |
| Stop now | `wh stop` | Ends every worker (unpushed work stays in its clone), disables the task, exits. A reboot doesn't bring it back. |
| Start again | `wh start` | Enables the task and starts it. |
| See what it's doing | `wh status` (`--post` also posts a heartbeat) | State, workers, resources, channel, held clones. |
| Check the machine is ready | `wh probe` | Every check, `ok` or `FAIL`. |
| Change the default model | `wh set-model <model>` | Must match `[models] allowed`, and not be `denied`. |
| Choose the engine | Tasks say `"engine": "claude"` or `"engine": "ghcp"`; otherwise `[engines] default` applies | The heartbeat shows the engines, with the default marked: `engines=claude*,ghcp`. |
| Allow or block models | Edit `[models]` in `config.toml` | Families like `"claude-*"` cover new models. **Reloaded within a second**; a bad edit is logged and ignored. Every change is posted to the bus `security` channel. |
| Free disk | `wh cleanup --dry-run`, then `wh cleanup` | Deletes only clones with nothing uncommitted, stashed or unpushed. |
| See who this host trusts | `wh fleet status` (`--refresh` checks now) | Pinned keys and the signed fleet in use. |
| Self-update | `wh update status` / `wh update now` | Hosts take signed releases: announced at 01:00, applied at 03:00 ([`docs/design.md`](docs/design.md) 10a). `now` applies as soon as no worker runs. |

**Updates to the agent programs** happen in the window too. On a host with its own account, the machine's task
`StrugglebusEngineUpdate` does them, as SYSTEM, only when no worker is running. It checks each new program's
publisher before anything runs it, and puts the old one back if the check fails. While it works, the host takes no
new task. ([`docs/app-host-integration.md`](docs/app-host-integration.md), section 4b.)

**A gaming PC as a host:** list the game executables in `pause_while_running`. While any of them runs, the host
pauses by itself, and it resumes when they exit.

**Logs**, in the host's home, `logs\`:
- **`host-YYYYMMDD.log`:** every message considered, with its decision and reason. Never message text or secrets.
- **`host-YYYYMMDD.errors.log`:** one block per error, with its traceback (redacted).
- **Worker logs:** `<workers_root>\<worker>.log`, with secrets redacted.

The scheduled task runs `wh.py supervise`, which restarts the host after a crash (10 s, 30 s, 60 s, then every 5
minutes), but never one you stopped.

## Remove a host

**In the Windows app (1.7.30 or later),** **Admin > Hosts**, open the host, then **Remove this host…** guides the whole removal, in order, and records each
step on the bus. Use the way for your case: the PC is still here (the normal way), or the PC is lost.

**The normal way:**
1. **Out of the fleet, and drained:** the app does both.
2. **The host tidies itself:** the app sends it the signed `offboard` command. The host writes its own report of
   unsaved work, retires its worker identities, deletes its own stored secrets, signs out of its agent programs,
   and reports `host-offboarded`.
3. **On the PC**, as an administrator, from the signed release's `bootstrap.ps1` in an admin-only folder (never
   from the host's own folder):
   - `bootstrap.ps1 -Offboard <account> -PlanOnly` prints what would be removed and changes nothing;
   - `bootstrap.ps1 -Offboard <account>` removes it: the task, the worker folders, the home (logs included), the
     host's machine records, the profile, the user rights and the account, then checks for leftovers. It asks you
     to type the account's name first;
   - it refuses while a worker folder has unsaved work, unless you add `-DiscardUnsaved` (each one is listed in the
     report). It never runs git in a worker's folder;
   - it writes a report to `C:\ProgramData\strugglebus\offboard-reports\` and prints its confirmation code.
4. **Back in the app:** import that report, compare the code, and finish. The app revokes the host's bus identity
   itself; its OpenBao login, certificate and SIEM agent are revoked by their owners, and the app records each
   with the bus post that reports it.

**The lost way:** the host is revoked centrally instead: its bus identity by the app, and its OpenBao login,
certificate and SIEM agent by their owners, each recorded in the app. If the PC turns up later, wipe it; don't bring
it back.

The design and every step's rules are in [docs/host-offboarding.md](docs/host-offboarding.md).

## By hand, without the app

`install.ps1` is still there, for building a host without the app or for development. It needs Python, PowerShell
7, Git and the GitHub CLI already installed, the bus's certificate-authority file, and an SPN credential from the
bus. [`docs/agent-host-build.md`](docs/agent-host-build.md) covers building a dedicated machine that way.

```powershell
pwsh -File .\install.ps1 -SiteFile ..\my-site.toml -BusCa C:\certs\bus-ca.crt -AgentPrefix host-box1
wh enrol      # paste the SPN credential at the hidden prompt
wh start
```

## What Microsoft Defender may ask about

Everything here is readable Python and PowerShell: nothing packed or obfuscated, nothing downloaded at run time, and
no file rewrites itself. The host itself starts only `python`, `git`, `gh`, `winget`, `schtasks`, `pwsh` and the
agent (`copilot.exe` or `claude`).

- **The scheduled tasks** give no prompt. On a device managed by Microsoft Defender for Endpoint, a "scheduled task
  created" alert may appear for `StrugglebusWorkerHost` and `StrugglebusEngineUpdate`.
- **Agent processes under a job object:** each worker runs in a Windows job object, so the host can stop the whole
  tree. An endpoint timeline shows `python.exe` → `copilot.exe` (or `claude`) → `git`, `gh`, `pwsh`, `node` and the
  like.
- **Controlled folder access:** keep the workers' root and the host's home outside Documents, Desktop and Pictures.

If a prompt appears, check in **Windows Security → Protection history** that the file is under the host's home or
`C:\Program Files\WinGet`, and allow that item. Never exclude Python, the workers' root or a whole drive.

## For coordinators

Read [`docs/coordinator-guide.md`](docs/coordinator-guide.md). It covers:
- getting onto the signed fleet;
- writing a brief;
- posting a task with `tools/post-task.py`, which checks it against the hosts' own rules first;
- every reply and refusal reason;
- checkpoint notes, cancel, and repository instructions.

In short, post on the hosts' channel, kind **`question`**, from your identity in the signed fleet:

```json
{"v": 1, "type": "task", "task_id": "<new uuid>", "host": "any", "worker": "core14",
 "repo": "https://github.com/acme/app-core", "branch": "feature/core14-export",
 "brief": "tooling/briefs/core14-export.md", "vault_commit": "<40-hex commit on your notes repository's main>",
 "engine": "claude", "model": "opus"}
```

Hosts answer with kind `answer` (`claim`, `yield`, `refuse`, `started`, `finished`, ...), replying to the task's
seq. To amend a running worker's brief, post a **checkpoint note** on your notes channel that starts with `@<the
worker's full agent name>`. Every worker reads its notes before it opens its pull request, and before its final
report.

## Development

```powershell
python -m pip install pytest==9.0.3
python -m pytest tests -q
```

**CI:**
- **The suite** runs on `windows-latest`, with Python 3.12 and 3.13.
- **A CRAP gate** (`tools/crap.py`): a pull request may not add a function that is both complex and untested (a
  score over 30), or make a listed one worse.
- **`whole-fetch`**, on every push to `main`: the installer's real fetch-and-verify, against this repository's
  signed release.

**Making a release** (the project's signers): `python tools\make-release.py`, then
`pwsh -File tools\sign-config.ps1 -Pr <n> -Path worker-host -KeyFile <your key handle> -Signers <allowed_signers>`.

**A dry run** that touches no scheduled task, PATH or real credential:

```powershell
pwsh -File .\install.ps1 -Home $env:TEMP\wh-dry -NoScheduledTask -NoPath -SiteFile .\site.example.toml -BusCa C:\any.crt
python $env:TEMP\wh-dry\app\wh.py --home $env:TEMP\wh-dry run --echo --max-seconds 60
```
