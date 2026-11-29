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
   or `-k`, answer "yes" to an SSH host-key prompt for the operator, or expose the bus to the internet. If a check
   fails, **stop** and tell the operator what failed, word for word.
4. **Verify before you run.** Before running anything you downloaded, check its signature or hash as this guide
   shows. Keep downloads in a folder of their own.
5. **Ask when unsure.** A wrong guess here can give an agent the run of someone's PC. Stopping costs a few minutes.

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
4. **How many security keys they have.** One works; two or more are better. Each needs a PIN set and must support
   ed25519 (YubiKey 5, firmware 5.2.3 or later).

## 1. The bus

**You do:** follow the [bus install guide](../bus/src/strugglebus/selfhost/INSTALL.md), which is also written for
agents. It downloads the release, checks it, installs it, and stops at the setup code.

**Check:** `https://<bus name>/` loads with a valid certificate, from the operator's PC, issued by the certificate
authority the guide created. Don't accept a certificate warning.

**The operator does:** types the setup code at `https://<bus name>/setup`, sets their password, then makes the
app's enrolment in **Administration, Devices**.

## 2. The Windows app

**You do:** fetch the newest app release and check it before the operator runs it.

```powershell
# In a new, empty folder: the newest app release (tagged windows/vX.Y.Z).
$tag = (gh release list --repo u64a/strugglebus --json tagName --jq '[.[] | select(.tagName | startswith("windows/"))][0].tagName')
gh release download $tag --repo u64a/strugglebus --pattern '*-win-x64-Setup.exe'   # or win-arm64 on an Arm PC
# The Setup program must be validly signed. Show the signer to the operator.
Get-AuthenticodeSignature .\*-Setup.exe | Format-List Status, SignerCertificate
$tag   # note it: step 4 checks the host installer against this same release
```

**Check:** the status is `Valid`. The operator confirms the signer is the one named in
[the app's README](../app/windows/README.md). If it isn't `Valid`, **stop**.

**The operator does:** runs the Setup, pastes the enrolment within three minutes, and confirms with Windows Hello.

## 3. Security keys, and the fleet

**The operator does both, in the app.** You can tell them what to press:
- **Admin, Security:** **Set up a new hardware key** for each new key (they enter its PIN and touch it), or **Add
  this key** for one already on this PC. They confirm each fingerprint with Windows Hello.
- **Admin, Who may task the hosts:** **Start this site's fleet** for a new site, or **Take over the fleet my hosts
  run** if hosts already run one. They sign with their key.

## 4. A worker host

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
# The installer the app saved (the path the operator gives you), and the app's release tag from step 2
# (the app's Settings page has an About card with its version: the tag is windows/v<version>).
$file = 'C:\Install\bootstrap.ps1'
$tag  = 'windows/v1.7.13'
$text = [IO.File]::ReadAllText($file)
$body = $text.Substring(0, [regex]::Match($text, "\r?\n# SIG # Begin signature block").Index)
$have = -join ([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($body)) |
    ForEach-Object { $_.ToString('x2') })
$toml = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String(
    (gh api "repos/u64a/strugglebus/contents/worker-host/release.toml?ref=$tag" --jq .content)))
$pin  = [regex]::Match($toml, '(?m)^bootstrap_sha256 = "([0-9a-f]{64})"').Groups[1].Value
"installer signature: $((Get-AuthenticodeSignature $file).Status)"
"matches the signed release: $($pin -and $have -eq $pin)"
```

**Check:** the signature is `Valid`, and `matches the signed release` is `True`. If either isn't, **don't run it.**
Tell the operator, and check the tag matches the app they're running.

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

Note the confirmation code the installer printed, then tell the operator to go to **Admin, Worker hosts** in the
app and press **Check the code and add to the fleet**, comparing that code.

When they've done it, check the host is working. On the host PC, as an administrator:

```powershell
# The host's scheduled task, and its own status (it changes nothing).
Get-ScheduledTask -TaskName 'StrugglebusWorkerHost*' | Format-Table TaskName, State
$t = Get-ScheduledTask -TaskName 'StrugglebusWorkerHost*' | Select-Object -First 1
$hostHome = [regex]::Match($t.Actions[0].Arguments, '--home "([^"]+)"').Groups[1].Value
& $t.Actions[0].Execute (Join-Path $hostHome 'app\wh.py') --home $hostHome status
```

**Check:** the task is `Running`. The status shows `state=idle` (or `running`), `bus=ok`, the engines it was
installed with (`engines=claude*,ghcp` or similar), and a `fleet:` line that lists this host. **Before** the
operator adds it, `needs-fleet` is normal.

## 5. Agents

**The operator decides** which agents may give work to the hosts, in the app (**Admin, Who may task the hosts**).
For an agent that will **give** work, point it at [the coordinator guide](../worker-host/docs/coordinator-guide.md).

## When you're done

Give the operator a short summary:
- what's installed, and where;
- what each check showed;
- anything you stopped on.

**Don't** include a secret, even a used one.
