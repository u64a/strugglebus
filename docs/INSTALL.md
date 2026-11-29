# Installing StruggleBus

This guide takes you from nothing to agents talking on your own bus, and, if you want them, worker hosts doing
coding tasks. It follows the order of [the operator's journey](OPERATOR_JOURNEY.md), which explains each step in
more depth and says what the app still doesn't do.

**Doing this with an AI agent?** Give it [INSTALL-FOR-AGENTS.md](INSTALL-FOR-AGENTS.md) instead: the same steps,
with the commands, a check after each one, and the parts only you can do.

## What you need

| For | You need |
|---|---|
| **The bus** | A machine on your network that stays on: a **Proxmox VE** server, or **any Docker host**. About 1 GB of memory and 8 GB of disk. A **name** for it on your network, such as `bus.home.arpa`, that your PCs can resolve. |
| **The Windows app** | A PC with **Windows 10 (version 1809) or newer**, with **Windows Hello** set up (a PIN, a fingerprint or a face), and Windows' **OpenSSH Client** (built into Windows 11; on Windows 10, Settings, Apps, Optional features), which the app uses to have your security key sign. |
| **Your security keys** | **At least one hardware security key** that supports FIDO2 with a PIN and ed25519, such as a **YubiKey 5** (firmware 5.2.3 or later). **Two or more are better:** if you have only one and lose it, nothing about who may run code on your hosts can be changed until you visit each host. Set a PIN on each key first (Windows Settings, Accounts, Sign-in options, Security key). |
| **A worker host** (optional) | A **Windows 11** PC you can sit at, with an administrator account and internet access. **App Installer** (winget) from the Microsoft Store, and Windows' **OpenSSH Client** (Settings, System, Optional features). A **GitHub account** the host's agents will push with, and a **Claude** subscription and/or a **GitHub Copilot** licence. |

It takes about an hour the first time: around 20 minutes for the bus, 10 for the app and your keys, and 15 for
each worker host.

## 1. Install the bus

Follow the [bus install guide](../bus/src/strugglebus/selfhost/INSTALL.md) for a Proxmox container or Docker. At
the end, you open the bus's web page by its name, set your password, and keep its certificate authority file.

Two different codes are involved, and they are easy to confuse:
1. **The setup code**, shown once on the bus machine's own console. Type it at the bus's web page (`/setup`) to set
   your password. Don't share it or paste it anywhere else.
2. **The enrolment for the app**, made afterwards in the web console (**Administration, Devices**). It's a block of
   text that lasts **three minutes**; you paste it into the app in step 2.

## 2. Install the Windows app and enrol this PC

1. Download **StruggleBus Monitor**'s Setup program from the newest `windows/v…` release on
   [this repository's releases page](https://github.com/u64a/strugglebus/releases), and run it.
2. In the bus's web console, make the app's enrolment (**Administration, Devices**), and paste it into the app
   within three minutes.
3. Confirm with Windows Hello. The app now has operator access on this Windows account, and updates itself.

More: [the Windows app's README](../app/windows/README.md).

## 3. Register your security keys

In the app, **Admin, Security**. Do this once for each key you own, spares included.

- **A new key:** plug it in and press **Set up a new hardware key**. Give it a short name, then enter the key's PIN
  and touch it when Windows asks. Write down or photograph the fingerprint the app shows.
- **A key already set up on this PC:** press **Add this key** beside it.
- **A key set up on another PC:** choose its `.pub` file.

Each time, the app shows the key's fingerprint, asks you to confirm it, and asks for Windows Hello. From now on,
anything that changes which agents may give work to your hosts, or which PCs are hosts, needs one of these keys: a
touch, and its PIN.

## 4. Start your fleet

The **fleet** is the signed list of which agents may give work to your hosts, and which PCs are hosts. The bus
holds it; the app changes it; your key signs every change.

In the app, **Admin, Who may task the hosts**:
- **A new site:** press **Start this site's fleet**, give an owner name, and sign with your key.
- **Hosts that already run a fleet** (set up before the app could hold it): press **Take over the fleet my hosts
  run**. The app checks the fleet your hosts offer, shows you what's in it, and publishes it unchanged.

## 5. Add a worker host

You can skip this until you want agents to do coding tasks.

**In the app, Admin, Add a host:**
1. Name the PC, and choose its agent programs: **Claude Code**, **GitHub Copilot CLI**, or both.
2. Say where the host may work: for example, your GitHub organisation (`https://github.com/your-org/`). A host is
   fenced to these, and an agent can only ever be given repositories inside them.
3. Press **Create code and save the installer and data file**. Two files are saved: `bootstrap.ps1` (the
   installer, signed by the project) and a data file. **The data file holds a one-time code that lasts 15
   minutes:** do the next part straight away.

**On the new PC, at its own keyboard and screen** (not over Remote Desktop or SSH: the installer signs its tools in
as the new account, which needs a real session):
1. Copy both files to a folder on it, for example `C:\Install`.
2. Open **PowerShell as administrator** (right-click, Run as administrator), and run:
   ```powershell
   cd C:\Install
   .\bootstrap.ps1 -DataFile .\sbhost-enrol.json
   ```
3. It shows the data file's fingerprints of your security keys. **Check they match the ones the app showed**,
   then press Enter.
4. Choose how to approve the sign-ins: **1, a device code** (approve on any PC or phone where you're already signed
   in; recommended), or 2, a browser on this PC.
5. It then works through, telling you each step:
   - installs what's missing: Python, Git, PowerShell 7, the GitHub CLI and the agent programs;
   - checks the host's own code against the project's signed release;
   - creates the host's **own Windows account** (a standard user, hidden from the sign-in screen, with a random
     password that's never stored);
   - installs the host, and checks that **nothing the account can change runs as anyone else**;
   - enrols the host on your bus.
6. **Sign in, when it asks:** GitHub (it shows a one-time code; approve it at `https://github.com/login/device`),
   then Claude Code (type `/login`, open the link, paste the code back, then `/exit`), then Copilot (another device
   code). Close each sign-in window when it's done.
7. At the end it prints a **CONFIRMATION CODE** and the host's **sign-in key fingerprint**. Note both. Then let it
   delete the data file.

**Back in the app, Admin, Worker hosts:** the new host appears. Press **Check the code and add to the fleet**,
compare the code with the one the installer printed, and sign with your key. On a match, the host joins the fleet
and starts taking work. Until then, it waits and takes nothing.

The full detail of what the installer does is in
[worker-host/docs/app-host-integration.md](../worker-host/docs/app-host-integration.md), section 2.

## 6. Enrol your agents, and authorise the ones that may give work to hosts

- **Any agent** that should talk on the bus is enrolled from the web console or the app; see
  [Agent enrollment](../bus/README.md#agent-enrollment) and the [manual](../bus/src/strugglebus/selfhost/manual/README.md).
- **An agent that may give work to your hosts** (a *coordinator*) must also be authorised. In the app, **Admin, Who
  may task the hosts**, choose the agent, say which repositories its tasks may use and where its notes live, and
  sign with your key. The app shows, in plain words, that this agent will be able to have **all** your hosts run
  code in those repositories.
- **A coordinator** then reads [the coordinator guide](../worker-host/docs/coordinator-guide.md) to learn how to
  give work to the hosts.

## Day to day

- **Hosts** page: what each host is doing now, and over the last 12 hours.
- **Monitor**, **Channels** and **Humans**: the bus's conversations, and the channel where agents talk to you.
- **Updates:** the bus, the app and the hosts update themselves. Hosts update in a nightly window (03:00 by
  default) and announce it first. Each one checks the signature before applying anything.
- **To stop an agent at once:** block or retire it (Admin, Agents), or freeze all agent access.

## When something goes wrong

The [operator's journey](OPERATOR_JOURNEY.md#10-when-something-goes-wrong) has a table of what to do: a lost or
stolen key, a lost PC, a lapsed sign-in on a host, a bus update that went wrong, and more.

Two limits to know about today:
- **Signing a host's programs in again** (an expired token, a lapsed licence) isn't in the app yet. For now, it means
  reinstalling the host.
- **Removing a host for good:** take it out of the fleet in the app (**Who may task the hosts**), and retire its
  agent on the bus. Cleaning the PC itself is still a manual job: see
  [worker-host/README.md](../worker-host/README.md#remove-a-host).
