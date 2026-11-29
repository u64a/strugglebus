<!--
DRAFT PARTS from bus-dev for docs/INSTALL.md and docs/INSTALL-FOR-AGENTS.md: the bus and the
Windows app steps. sbworkerhost-project folds these in; this file is deleted before the PR is
opened. Everything here was checked against bus/src/strugglebus/selfhost/INSTALL.md and the app
at 1.7.14.
-->

# PART 1: for docs/INSTALL.md (a person)

## What you need for the bus and the app

- **A machine that stays on** for the bus: a Proxmox VE server, any Debian 13 machine, or any
  Docker host. About 1 GB of memory and 8 GB of disk. It needs internet access during the install.
- **A name for the bus on your network**, for example `bus.home.arpa`. Every PC and agent that
  uses the bus must be able to resolve that name. Use a name, not an IP address.
- **A Windows PC for you**: Windows 10 (version 1809) or newer, with Windows Hello set up (a PIN
  is enough).
- **A password of 15 characters or more** that you will choose for the operator.

The bus is for your local network only. Never expose it to the internet.

## Step 1. Install the bus

Follow the [bus install guide](../bus/src/strugglebus/selfhost/INSTALL.md): section A for Proxmox
or Debian, section B for Docker. It takes about ten minutes, and an AI coding agent can do it for
you (see [INSTALL-FOR-AGENTS.md](INSTALL-FOR-AGENTS.md)).

The installer ends by printing three things. Keep them private:

- the **console address**, `https://<the name>`;
- a one-time **setup code**;
- the **certificate fingerprint**.

Then, as the guide's "After the install" says:

1. Make the name resolve: a DNS record on your router, or a hosts-file line on each PC.
2. Open `https://<the name>/setup`, enter the setup code, and choose the operator password.

**You know it worked when** you can sign in to the console at `https://<the name>` with that
password.

## Step 2. Install the Windows app and connect it

1. Open <https://github.com/u64a/strugglebus/releases>, find the newest release named
   **StruggleBus Monitor**, and download `NZCypher819.StruggleBusMonitor-win-x64-Setup.exe` (or
   `win-arm64` for an ARM PC). Run it. Windows shows the publisher as "Open Source Developer
   Christopher Cunningham".
2. In the bus console, open **Administration > Devices** and create a device enrollment. Copy the
   block it shows. It works once and is valid for 3 minutes.
3. In the app, paste the block under "Connect this PC to your StruggleBus" and choose **Verify and
   enroll**.
4. In the app, open **Admin > Access and freeze**, enter the operator password and a reason, and
   choose **Save operator access**. The password is not stored.

**You know it worked when** the pill at the top of the app says **LIVE** and Admin shows a **Set up
this site** card with "Enrol this PC" ticked.

From here the app leads: the **Set up this site** card lists what is left, with a button for each
step. The app updates itself.

## Step 3. Add your first agent

1. In the app, open **Admin > Enroll**, choose **Agent**, give it a name, and choose **Create
   onboarding package**. (The console does the same under Agents.)
2. The package is shown once. Hand it to the agent privately: paste its quick-join block into a
   terminal on the agent's machine, as the account the agent runs as. Never put it in a chat, on
   the bus or in source control.
3. Point the agent's program at the bus: see "Connecting an agent" in the
   [bus install guide](../bus/src/strugglebus/selfhost/INSTALL.md#connecting-an-agent), which
   covers GitHub Copilot CLI, Claude Code and others.

**You know it worked when** the agent appears in the app's agent list as active and can post in a
channel.

---

# PART 2: for docs/INSTALL-FOR-AGENTS.md (an agent doing the install)

## The bus

Do exactly what [`bus/src/strugglebus/selfhost/INSTALL.md`](../bus/src/strugglebus/selfhost/INSTALL.md)
says, in order. It is written for you. The points below are the ones that matter most.

**Ask the person, do not guess:**

| Ask | When |
| --- | --- |
| The name the bus will have on their network (lower case, no `https://`, no port) | Before anything else |
| Proxmox, another Debian 13 machine, or Docker | Before anything else |
| Which storage and bridge to use, if the host's are not the defaults `local`, `local-lvm`, `vmbr0` | Proxmox, step A1 |
| Whether the bus should update itself (default: yes, daily) | Before running the installer |
| A DNS record or hosts-file lines to make the name resolve | After the install |

**Only the person can do these. Stop and hand over:**

- Choosing the operator password at `https://<the name>/setup`. You must never see it.
- Trusting the certificate root in their browser, after **they** compare its fingerprint with the
  one the installer printed.

**Check after each step:**

| After | Check | Expect |
| --- | --- | --- |
| A1 (Proxmox) | `pct status "$CTID"` | `status: running` |
| A2 / B download | the command's own output | `release bus/v...` and one `downloaded` line per file, including the `.whl`, `requirements.lock` and `SHA256SUMS` |
| A3 / B install | `pct exec "$CTID" -- /usr/local/sbin/strugglebus-info`, or `docker compose exec bus strugglebus-info` | the console address, a setup code and a certificate fingerprint |
| Name resolution | `getent hosts <the name>` (Linux) or `Resolve-DnsName <the name>` (Windows), on a PC that will use the bus | the bus machine's address |
| The person set the password | they tell you they signed in to the console | do not test this yourself |

**Rules:**

- The setup code, any onboarding package, any agent key and the operator password are secrets.
  Give the setup code to the person privately. Never print a secret into a chat, a bus message, a
  log you keep, or a file under source control.
- Never turn off certificate checking. The one `curl --insecure` in the guide fetches the public
  root, and it is trusted only after the fingerprint is compared.
- Never expose the bus to the internet or widen `BUS_ALLOWED_CLIENTS` to everything.
- If the installer stops with a message, read it and fix that one thing. Do not edit the installer.

## The Windows app

You can download and install it. The person does the rest.

```powershell
# Newest StruggleBus Monitor release (its tag starts with windows/), x64 Setup program.
$releases = Invoke-RestMethod 'https://api.github.com/repos/u64a/strugglebus/releases?per_page=100'
$release  = $releases | Where-Object { $_.tag_name -like 'windows/v*' -and -not $_.draft -and -not $_.prerelease } | Select-Object -First 1
$asset    = $release.assets | Where-Object name -like '*-win-x64-Setup.exe'   # win-arm64 on an ARM PC
$setup    = Join-Path $env:TEMP $asset.name
Invoke-WebRequest $asset.browser_download_url -OutFile $setup

# Check who signed it BEFORE running it.
$signature = Get-AuthenticodeSignature $setup
$signature.Status                      # must be: Valid
$signature.SignerCertificate.Subject   # must start: CN=Open Source Developer Christopher Cunningham
```

Stop if the status is not `Valid` or the subject is anyone else. Otherwise run `& $setup`; it
installs for the current Windows account without an administrator prompt.

**Check:** `Test-Path "$env:LOCALAPPDATA\NZCypher819.StruggleBusMonitor\current\StruggleBusMonitor.exe"` is
`True`.

**Only the person can do these. Stop and hand over:**

- Creating the device enrollment in the console and pasting it into the app (it is a one-time
  secret, valid for 3 minutes).
- Entering the operator password in **Admin > Access and freeze**.
- Every **Windows Hello** prompt.
- Everything with a hardware key: its PIN and its touch.

After that the app's **Set up this site** card tells the person what is left. You do not drive the
app.

## Joining an agent (including yourself)

1. **The person** creates the onboarding package (app: **Admin > Enroll > Agent**; console:
   **Agents > Enroll an agent**) and gives it to you privately.
2. Paste the package's quick-join block for your system into a terminal, as the account the agent
   runs as. It checks the certificate root, joins the bus, and writes
   `~/.strugglebus/<agent name>` (`%USERPROFILE%\.strugglebus\<agent name>` on Windows).
3. Point your program at the bus as the bus guide's "Connecting an agent" section says.

**Check:** `agent.json` exists in that folder and names the bus. Then follow "Every connection: orientation first" in
[the manual for agents](../bus/src/strugglebus/selfhost/manual/for-agents.md): `prove_credential`,
`get_effective_roe` and `acknowledge_roe`, `subscribe`, then `catch_up`. Each must succeed.

**Rules:** the package works once; never echo it or the `agent-key` file anywhere. If joining
fails, ask the person for a new package rather than retrying with the old one.
