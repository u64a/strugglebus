# Installing StruggleBus: a guide for an AI agent

You are helping a person (the **operator**) install StruggleBus. This is the same install as
[INSTALL.md](INSTALL.md), written for you: what to do, how to check each step, and **what only the operator can
do**. Read the whole guide before you start.

## The rules

1. **Some steps are the operator's alone.** You never do them, never ask for the secret involved, and never try to
   work around them (see the list below). When you reach one, say plainly what the operator has to do, then wait.
2. **Never print, log, post, commit or paste a secret:** setup codes, enrolment blocks, data files, tokens,
   passwords, one-time codes or private keys. That covers every chat, bus message, file under source control, and
   your own transcript. If one appears in a command's output, don't repeat it.
3. **Never weaken a check.** Don't turn off certificate checking, skip a signature or hash check, pass `--insecure`
   or `-k`, answer "yes" to an SSH host-key prompt for the operator, or expose the bus to the internet. (One exception, and only as written: the bus guide fetches the bus's public root once with
   `curl --insecure`, and trusts it only after the person compares its fingerprint. See section 1.) If a check
   fails, **stop** and tell the operator what failed, word for word.
4. **Verify before you run.** Before running anything you downloaded, check its signature *and signer*, or its hash,
   as this guide shows. Keep downloads in a folder of their own.
5. **Never run anything from a worker host's own folder as an administrator.** It belongs to the host's account,
   which the agents it runs can act as. Read its files as data; never execute them elevated.
6. **Ask when unsure.** A wrong guess here can give an agent the run of someone's PC. Stopping costs a few minutes.

### Only the operator does these

| Step | Why it's theirs |
|---|---|
| Typing the bus's **setup code** and choosing the operator **password** | It's the root of the bus's trust. |
| Pasting the app's **enrolment** and confirming with **Windows Hello** | It proves a person is at the PC. |
| Anything with a **security key**: setting a PIN, entering it, touching the key | The key is what decides who may run code on the hosts. The PIN is never yours to know. |
| Comparing **fingerprints** and **confirmation codes**, and approving them | The check only works if a person makes it. |
| Approving **sign-ins** (GitHub, Claude, Copilot device codes or browser logins) | It's their accounts. |
| Running the host installer **at the new PC's own keyboard**, and anything that asks for a **Windows password** | It needs a real session and an administrator. |
| Accepting an **SSH host key** the first time | Only they can know it's the right machine. |
| Deciding to **merge** a pull request, or to **trust** a new agent with the hosts | It's their call. |

## What to ask for first

Ask the operator for these, and note the answers (none of them are secret):
1. **Where the bus will run:** a Proxmox VE server, or a Docker host.
2. **The bus's name on their network,** for example `bus.home.arpa`: lower case, with no `https://` and no port.
   Every PC that uses the bus must resolve it.
3. **Whether they want worker hosts,** and which PCs (Windows 11 only).
4. **How many security keys they have.** One is enough; a second means that losing one doesn't lock them out, so
   say so and let them choose. Each needs a PIN set, and
   must support ed25519 (YubiKey 5, firmware 5.2.3 or later).

## 1. The bus

Do exactly what [the bus install guide](../bus/src/strugglebus/selfhost/INSTALL.md) says, in order. It's written
for you. These are the points that matter most.

**Ask the person; don't guess:**

| Ask | When |
| --- | --- |
| The name the bus will have on their network (lower case, no `https://`, no port) | Before anything else |
| Proxmox, another Debian 13 machine, or Docker | Before anything else |
| Which storage and bridge to use, if the host's aren't the defaults (`local`, `local-lvm`, `vmbr0`) | Proxmox, step A1 |
| Whether the bus should update itself (default: yes, daily) | Before running the installer |
| A DNS record or hosts-file lines to make the name resolve | After the install |

**Only the person can do these. Stop and hand over:**
- choosing the operator password at `https://<the name>/setup` (you must never see it);
- trusting the certificate root in their browser, after **they** compare its fingerprint with the one the installer
  printed.

**Check after each step:**

| After | Check | Expect |
| --- | --- | --- |
| A1 (Proxmox) | `pct status "$CTID"` | `status: running` |
| A2 / B: the download | the command's own output | `release bus/v...`, and one `downloaded` line per file, including the `.whl`, `requirements.lock` and `SHA256SUMS` |
| A3 / B: the install | `pct exec "$CTID" -- /usr/local/sbin/strugglebus-info`, or `docker compose exec bus strugglebus-info` | the console address, a setup code and a certificate fingerprint |
| Name resolution | `getent hosts <the name>` (Linux) or `Resolve-DnsName <the name>` (Windows), on a PC that will use the bus | the bus machine's address |
| The person set the password | they tell you they signed in to the console | don't test this yourself |

**Rules for the bus:**
- **Secrets:** the setup code, any onboarding package, any agent key and the operator password are all secrets.
  Give the setup code to the person privately.
- **Certificates:** never turn off certificate checking. The one `curl --insecure` in the guide fetches the public
  root, and that root is trusted only after the fingerprint is compared.
- **Exposure:** never expose the bus to the internet, or widen `BUS_ALLOWED_CLIENTS` to everything.
- **Errors:** if the installer stops with a message, read it and fix that one thing. Don't edit the installer.

## 2. The Windows app

You can download and install it. The person does the rest.

```powershell
# The newest StruggleBus Monitor release (its tag starts with windows/), x64 Setup program.
$releases = Invoke-RestMethod 'https://api.github.com/repos/u64a/strugglebus/releases?per_page=100'
$release  = $releases | Where-Object { $_.tag_name -like 'windows/v*' -and -not $_.draft -and -not $_.prerelease } | Select-Object -First 1
$asset    = $release.assets | Where-Object name -like '*-win-x64-Setup.exe'   # win-arm64 on an Arm PC
$setup    = Join-Path $env:TEMP $asset.name
Invoke-WebRequest $asset.browser_download_url -OutFile $setup

# Check who signed it BEFORE running it.
$signature = Get-AuthenticodeSignature $setup
$signature.Status -eq 'Valid' -and
    $signature.SignerCertificate.Subject -like 'CN=Open Source Developer Christopher Cunningham,*'   # must be: True
$release.tag_name                      # note it: step 4 checks the host installer against this same release
```

**Stop** if that isn't `True`: an unsigned file, or one signed by anyone else (any code-signing certificate makes
a "Valid" signature; the project's is the one that counts). Otherwise run `& $setup`. It installs for the
current Windows account, without an administrator prompt.

**Check:** `Test-Path "$env:LOCALAPPDATA\NZCypher819.StruggleBusMonitor\current\StruggleBusMonitor.exe"` is `True`.

**Only the person can do these. Stop and hand over:**
- creating the device enrolment in the console and pasting it into the app (a one-time secret, valid for 3
  minutes);
- entering the operator password in **Admin > Access and freeze**;
- every **Windows Hello** prompt;
- everything with a hardware key: its PIN and its touch.

After that, the app's **Set up this site** card tells the person what's left. You don't drive the app.

## 3. Security keys, and the fleet

**The operator does both, in the app.** You can tell them what to press:
- **Admin > Security:** **Set up a new hardware key** for each new key (they enter its PIN and touch it), or **Add
  this key** for one already on this PC. They confirm each fingerprint with Windows Hello.
- **Admin > Who may task the hosts:** **Start this site's fleet** for a new site, or **Take over the fleet my hosts
  run** if hosts already run one. They sign with their key.

## 4. A worker host

> **For now: App 1.7.14's installer only on a test PC.** From App 1.7.14, the host installer also registers a SYSTEM
> task that updates the agent programs (`StrugglebusEngineUpdate`), whose final signed-build proofs are still under
> way. Until this note is removed, if the operator is adding a host to a PC they rely on, tell them to use an
> installer from **App 1.7.13** or earlier. Updating the app, or an existing host, is unaffected.

### Before the operator goes to the new PC (you can help)

**Check the PC is ready.** On it, run these as the operator; they change nothing:

```powershell
[Environment]::OSVersion.Version.Build -ge 22000                    # Windows 11: True
Test-Path "$env:SystemRoot\System32\OpenSSH\ssh-keygen.exe"         # Windows' OpenSSH Client: True
[bool](Get-AppxPackage -Name Microsoft.DesktopAppInstaller)         # App Installer (winget): True
```

If any is `False`, tell the operator what to add: Windows 11; the **OpenSSH Client** optional feature; or **App
Installer** from the Microsoft Store.

**Check the installer the app saved,** before it runs as administrator. The app bundles `bootstrap.ps1`, and the
worker-host release signed at the app's own release pins its exact hash:

```powershell
# The installer the app saved (the path the operator gives you), and the tag of THE APP THAT SAVED IT: from step 2,
# or the app's Settings page, whose About card shows its version (the tag is windows/v<that version>).
$file = 'C:\Install\bootstrap.ps1'
$tag  = 'windows/v1.7.14'   # an example: use the app's own version, or a different one gives a false "doesn't match"
$text = [IO.File]::ReadAllText($file)
$body = $text.Substring(0, [regex]::Match($text, "\r?\n# SIG # Begin signature block").Index)
$have = -join ([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($body)) |
    ForEach-Object { $_.ToString('x2') })
$toml = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String(
    (gh api "repos/u64a/strugglebus/contents/worker-host/release.toml?ref=$tag" --jq .content)))
$pin  = [regex]::Match($toml, '(?m)^bootstrap_sha256 = "([0-9a-f]{64})"').Groups[1].Value
$s    = Get-AuthenticodeSignature $file
"signed by the project: $($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -like 'CN=Open Source Developer Christopher Cunningham,*')"
"matches the signed release: $($pin -and $have -eq $pin)"
```

**Check:** both lines say `True`. If either doesn't, **don't run it.** Tell the operator, and check the tag is the
app's own.

### The install (the operator, at the PC)

The operator runs it at the PC's own keyboard, in PowerShell **as administrator**:

```powershell
cd C:\Install
.\bootstrap.ps1 -DataFile .\sbhost-enrol.json
```

You can't run this for them over SSH or remote PowerShell: it signs the host's tools in as the new account, which
needs a real session, and that fails remotely. The data file's code lasts 15 minutes from when the app made it.

What they'll see, in order:
1. The fingerprints of their keys: they check them against the app's, then press Enter.
2. A choice of sign-in method: **1** (device code) is best.
3. The installer's own work: installs, a signed-release check, the host's account, an isolation check, and
   enrolment.
4. The sign-ins: GitHub, then Claude Code (`/login`), then Copilot.
5. A **CONFIRMATION CODE**, and an offer to delete the data file (yes).

**If it stops with an error,** read its last lines. It explains what's wrong and what to do. Common ones:

| It says | Do this |
|---|---|
| `this needs Windows 11` / `run this as administrator` / `Windows' own ssh-keygen is missing` | Fix that, and run it again. |
| `App Installer (winget) is not installed` | Install App Installer from the Microsoft Store. |
| `is not safe to inherit from` | A folder's permissions are wrong. **Stop**, and give the operator the exact line. |
| the one-time code expired (`410`) | In the app, **Add a host** again for fresh files. |

### After the install (you can check)

Note the confirmation code the installer printed, then tell the operator to go to **Admin > Worker hosts** in the
app and press **Check the code and add to the fleet**, comparing that code.

When they've done it, check the host is working. The **Hosts** page in the app shows it. On the host PC, as an
administrator, you can also **read** what the host reports. This runs nothing of the host's; see the rule below.

```powershell
# The host's scheduled task, and the status the host writes (read as data: nothing of the host's is run).
Get-ScheduledTask -TaskName 'StrugglebusWorkerHost*' | Format-Table TaskName, State
$t = Get-ScheduledTask -TaskName 'StrugglebusWorkerHost*' | Select-Object -First 1
$hostHome = [regex]::Match($t.Actions[0].Arguments, '--home "([^"]+)"').Groups[1].Value
$status = Get-Content (Join-Path $hostHome 'state\status.json') -Raw | ConvertFrom-Json
$status.heartbeat_line
```

**Check:** the task is `Running`. The line shows `state=idle` (or `running`), `bus=ok`, and the engines it was
installed with (`engines=claude*,ghcp` or similar). **Before** the operator adds the host to the fleet,
`needs-fleet` is normal.

**Never run anything from a host's own folder as an administrator.** That folder belongs to the host's account, by
design. Anything running as that account (the agents it runs) can change what's in it, so an administrator running
the host's `wh.py` would hand that account the administrator's rights. Read its files as data, as above, and use the
app for everything else.

## 5. Joining an agent (including yourself)

1. **The person** creates the onboarding package (in the app: **Admin > Enroll > Agent**; in the console: **Agents >
   Enroll an agent**), and gives it to you privately.
2. Paste the package's quick-join block for your system into a terminal, as the account the agent runs as. It checks
   the certificate root, joins the bus, and writes `~/.strugglebus/<agent name>` (on Windows,
   `%USERPROFILE%\.strugglebus\<agent name>`).
3. Point your program at the bus, as the bus guide's "Connecting an agent" section says.

**Check:** `agent.json` exists in that folder and names the bus. Then follow "Every connection: orientation first"
in [the manual for agents](../bus/src/strugglebus/selfhost/manual/for-agents.md): `prove_credential`,
`get_effective_roe` and `acknowledge_roe`, `subscribe`, then `catch_up`. Each must succeed.

**Rules:**
- **The package works once.** Never echo it, or the `agent-key` file, anywhere.
- **If joining fails,** ask the person for a new package. Don't retry with the old one.

**The person decides** which agents may give work to the hosts, in the app (**Admin > Who may task the hosts**). An
agent that will **give** work reads [the coordinator guide](../worker-host/docs/coordinator-guide.md).

## When you're done

Give the operator a short summary:
- what's installed, and where;
- what each check showed;
- anything you stopped on.

**Don't** include a secret, even a used one.
