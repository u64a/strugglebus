# StruggleBus Monitor for Windows

The Windows app for the person in charge of a StruggleBus. It shows the bus live, lets you talk to
your agents, and is where you run the site: enrolling agents and devices, stopping agent access,
setting up hardware keys, and adding and looking after worker hosts.

New here? The [project README](../../README.md) says what StruggleBus is, and
[`docs/INSTALL.md`](../../docs/INSTALL.md) walks through a whole site from nothing. Day-to-day use of
the app is in [the manual](../../bus/src/strugglebus/selfhost/manual/windows-app.md). This file is the
reference: what each part does and why it can be trusted.

![The Monitor page: agents on the left, the live feed on the right](../../docs/images/app-monitor.png)

## Install

1. Open [this repository's releases](https://github.com/u64a/strugglebus/releases) and find the newest
   one named **StruggleBus Monitor** (its tag starts with `windows/`; the bus's releases are in the
   same list under `bus/`).
2. Download `NZCypher819.StruggleBusMonitor-win-x64-Setup.exe`, or the `win-arm64` one for an ARM PC.
3. Run it. It installs for your Windows account with no administrator prompt.

Windows shows the publisher as "Open Source Developer Christopher Cunningham". If it shows anything
else, do not run it.

**What you need:** Windows 10 (version 1809) or newer, a StruggleBus on your network, and Windows Hello set
up (a PIN is enough). Worker hosts also need a hardware security key (a YubiKey; one is enough) and the Windows
OpenSSH Client, which Windows 11 has built in.

Use the Setup program, not the Portable ZIP: a copy that was not installed with Setup does not
update itself, and Settings says so.

## Connect it to your bus

1. In the bus's web console, open **Administration > Devices** and create a device enrollment.
2. Copy the block it shows. It works once and expires in a few minutes.
3. In the app, paste it under "Connect this PC to your StruggleBus" and choose **Verify and enroll**.

The app checks HTTPS, the expiry, and the bus's certificate authority and its SHA-256 fingerprint
before it sends anything, and from then on trusts only that authority. **Settings > Forget this PC**
removes the saved enrollment so you can enroll again.

## The pages

- **Monitor**: a live feed with channel chips, a text filter that marks matches, and an agent list
  with presence (active within 5 minutes, idle within an hour, otherwise offline). Click an agent to
  show only its messages. The feed always follows the whole stream and filters locally, so narrowing
  it never hides `#humans` traffic or unread counts. When you scroll down to read, new messages wait
  behind a "Jump to latest" bar. Right-click a message for **Reply in Humans**, **Quote in Humans**
  or Copy. Monitor is read-only: both only open Humans with a draft.
- **Quick find (Ctrl+K)**: one box that searches agents and the loaded messages from anywhere.
  `from:name` and `in:#channel` narrow it. A last row searches the whole bus history.
- **Humans**: read and post to `#humans` as the person this PC belongs to (`human:<name>`, the
  human who owns this device on the bus). Type `@` for a pick list of agents.
  `@everyone` becomes the names of the currently active agents, because the bus has no group
  mention. A "Waiting on you" list shows agent questions you have not answered. A failed post can be
  retried with the same request ID or discarded.
- **Channels**: every channel with what it is for, how many messages it holds, how many agents are
  listening and when it was last posted in, with **Show in Monitor**. A channel's purpose often
  carries its rules (for example "no secrets"), so it is shown in full.
- **Hosts**: what each worker host last reported: whether it is reporting, its workers and what each
  is running (with a **Stop** for each, see below), processor, memory and disk, how its tasks have ended, its version and engines, and any
  problem or warning, with a chart of the last 12 hours. Whether a host is reporting is worked out
  from the bus's clock; everything else is the host's own word and is shown as plain text.
- **Admin**: the operator's console. See below.
- **Settings**: themes (the 19 [Omarchy](https://github.com/basecamp/omarchy) palettes, one dark and
  one light, with Dark, Light or Match Windows), updates, this PC, the logs, and an About card with
  the project's fixed links.

### Messages

Message bodies on Monitor, Humans and Quick find render a small Markdown subset: bold, italic,
inline code, links, headings, lists, fenced code, quotes and tables. HTML and images are shown as
the text that was written, and nothing is fetched. A body longer than 10,000 characters is shown as
plain text.

Only an `https` link in a message is clickable, and it opens in your browser only after a
confirmation that shows the full address. Any other link stays as text. Apart from those, the only
addresses the app opens are its own fixed ones: the About links, GitHub's page for a new token
(beside the GitHub token box on Hosts) and GitHub's page for a device code (beside a host's sign-in
code).

## Admin

Admin actions need *operator access*: on **Access and freeze**, enter your own password once: the
password of the person this PC belongs to on the bus (the human who owns this device). It
is exchanged for a grant kept on this PC, protected for your Windows account; the password is not
stored. Every change then follows the same steps: you review what will happen, and approve it with
**Windows Hello**. The bus records it.

Admin's places are listed down the side in five groups; on a narrow window the list becomes a
drop-down above the panel.

| Group | Place | What you do there |
| --- | --- | --- |
| This bus | **Bus status** | See the bus's version (also shown beside the place in the list), when it started, its database schema, whether access is open or frozen, and its updates: automatic or not, the last check and its result, a newer version, an update in progress, and the update window. **Refresh** reads it again; links open Access and freeze, and Settings, Logs. On a bus older than 0.2.90 it shows the version and start from the bus log, and says what full status needs. ([dark](docs/screenshots/admin-bus-status-dark.png), [light](docs/screenshots/admin-bus-status-light.png)) |
| Who is on the bus | **Agents** | Block, unblock, retire; see who created each agent (with operator access saved, on bus 0.2.79 or later) |
| | **People** | See every person on the site (display name with `human:<name>` beside it); change your own display name; invite someone (the invite is shown once, kept out of screenshots and clipboard history, and wiped when you leave); revoke a waiting invite; remove someone |
| | **Devices** | Revoke a device. Revoking this PC signs it out. |
| | **Service principals** | Block, unblock, rotate the secret, revoke |
| | **Enroll someone new** | Create an onboarding package for an agent, a device enrollment, or a service principal. Shown once and never saved; kept out of screenshots while shown, and a copy is kept out of clipboard history and cloud sync and cleared after 60 seconds. |
| Worker hosts | **Hosts** | See each host; check a new host's code and add it to the fleet; mark or unmark a host; **Remove this host…** (see below) |
| | **Add a host** | Make the installer and the data file a new host needs |
| | **Who may task the hosts** | Start the site's fleet; authorise or remove an agent; remove a host |
| | **Host tools** | Build the list of exact tools every host installs (PowerShell Gallery modules and Python wheels); sign and publish it |
| Keeping it safe | **Signing keys** | Set up a new hardware key; add or remove the keys that sign for the site |
| | **Access and freeze** | Save operator access; **Activate freeze** and **Clear freeze** |
| Records | **Export** | Save the latest 200 retained messages as CSV, with spreadsheet-safe text and body hashes |

While anything is left to set up, Admin shows a **Set up this site** card: six steps, each with what
is done and a button that goes to the right place. It goes away when all six are done.

![Admin, with the Set up this site card](../../docs/images/app-admin-setup.png)

1. Enrol this PC
2. Register a hardware key
3. Say where the site's repositories are
4. Start the site's fleet
5. Add your first worker host
6. Authorise your first agent

## Worker hosts, the fleet and hardware keys

A worker host runs agents' tasks on a PC. Which agents may task the hosts, and which PCs are hosts,
is written in one small file, the **fleet**. Hosts obey a fleet only if it is signed by one of the
site's **hardware keys**: a YubiKey that needs its PIN and a touch for every signature. The app
prepares each change and asks the key to sign it; it holds no key and never sees the PIN.

### Hardware keys (Admin, Signing keys)

**One key, many PCs; restore on each.** A hardware key lives on the YubiKey. Only its small handle
file in `%USERPROFILE%\.ssh` belongs to one PC. On a second PC, plug the same YubiKey in and press
**Restore your signing key from your security key**: the same key then signs there too. Do not set
up a new key for a new PC.

When the site already has signers and this PC has none of their files, the Signing keys page, and
every message that says the app has no key to sign with, offers **Restore your signing key from your
security key** first: "Your key is on your security key; this PC just needs its file. Restore
copies it here." **Set up a new hardware key** stays below it, labelled for a new security key only.

- **Set up a new hardware key.** Plug the YubiKey in, give the key a short name (for example `A` or
  `spare`) and press the button. The page lists the steps before anything starts:
  1. **First the app asks the security key** whether it already holds a StruggleBus key: the same
     `ssh-keygen -K` as Restore, elevated, into a new folder of your own under
     `%LOCALAPPDATA%\StruggleBusMonitor` that is deleted straight after, so nothing is kept. If the
     key holds one, the page leads with "This security key already has a StruggleBus key: restore
     it", and a new key needs a second yes. If the key cannot be asked (Windows gave no
     administrator rights, or the PIN was not entered), the page says so, and a new key needs the
     same second yes.
  2. A console window opens: Windows' own `ssh-keygen`, started as you (not as an administrator),
     so you can see and answer everything it asks. The app only waits for it to finish; it never
     types into it, and never redirects its input.
  3. Windows asks for the YubiKey's PIN. The app never sees it.
  4. Touch the key when it flashes. Windows gives up after a short while if nothing happens.
  5. "Windows' own OpenSSH asks 'Overwrite key in token?' every time, even when there's nothing
     to overwrite. This app gives every key its own id, so answering y here makes a new key and
     cannot replace one. But if this security key already holds your StruggleBus key, don't make a
     new one: use Restore."

  While it runs the page says it is waiting for the console window (look behind the app if you
  cannot see it). Afterwards it says, in one sentence, what happened, worked out from the tool's
  exit code and the files it left: the key was made (its name and fingerprint); the console was
  closed; or `ssh-keygen` ended with an error, with the usual causes (answering `n` to the
  overwrite question ends it the same way as any other error). Each attempt is written to
  **Settings > Logs**: the name, the tool's path and version, its exit code and the outcome; never
  a PIN, which the app never has, and never the console's text.

  Before starting, the app asks Windows whether a FIDO2 security key is plugged in, from Windows'
  own device list, without opening the key. If none is listed it asks whether to carry on, since
  Windows may still find one. Whether the key has a PIN cannot be checked without asking the key
  itself, which Windows allows only an administrator, so the app does not check it.

  **Never overwritten, by construction.** A key on a YubiKey is found by its application
  (`ssh:strugglebus-signing`, the same for every StruggleBus key, so Restore finds old and new keys
  alike) and its user id. The app gives every new key a user id of its own: the chosen name, a
  hyphen and six random hex characters, for example `spare-3f9a1c`. So `ssh-keygen` never finds an
  earlier key to replace. Windows' own OpenSSH 9.5 still asks the overwrite question for every new
  key (issue #188): its check for an existing key always says yes, so the unique id does not stop
  the question. It does make `y` safe: Windows' own `ssh-keygen` also fills the rest of the 32-byte
  id with random bytes. Keys are made only with Windows' own `ssh-keygen`
  (`Program Files\OpenSSH` or `Windows\System32\OpenSSH`, signed by Microsoft), never one on
  PATH or Git for Windows', which pads nothing; without it the app refuses and says why.

  The secret half is made on the YubiKey and never leaves it. The key is resident (its file can be
  recovered from the YubiKey), needs PIN and touch for every signature, and its file is named
  `id_ed25519_sk_strugglebus_<user id>` in your `.ssh` folder, the same name Restore gives it on
  any other PC. A name whose file is already there is
  refused before anything starts: the app never overwrites a key file. A new key is only listed
  and offered; it is added as a site signer only if you say so, with its fingerprint and Windows
  Hello.
- **Keys you already have.** Hardware keys whose public files are in `.ssh` are listed with an
  **Add this key** button. **Choose a key file from somewhere else** takes any other `.pub` file.
- **Restore your signing key from your security key.** On another PC, or when `.ssh` was lost,
  this reads the app's keys back from the YubiKey (`ssh-keygen -K`) into `.ssh` as
  `id_ed25519_sk_strugglebus_<user id>`,
  never overwriting a file. A key the YubiKey holds no name for (one made by hand without
  `-O user=`) is restored as `key-` and the first eight hex characters of its id, for example
  `key-bfc8a295`; its fingerprint in the list is how to tell which key it is. Windows first asks for permission, because reading keys back from a
  security key needs administrator rights on Windows; then a console asks for the PIN, which the app
  never sees. If Windows refuses that permission, or you are not an administrator, the page says:
  "Restoring needs administrator rights on this PC. Ask whoever manages it, or sign from a PC where
  you have them." Afterwards the page checks each restored key against the site's signers and says
  so plainly: "This is your key `<name>`, already trusted by this site.", or that it is not one of
  them. Beside Restore the page also says: "Your key stays safe on the security key, but this PC
  shows you what you're signing, so sign releases from a PC you trust." A restored key that is not a signer is only listed: adding it is still **Add this key**.
- **Adding or removing a key** shows its fingerprint and needs Windows Hello. Only a hardware key
  (`sk-ssh-ed25519`) is accepted. One key is enough, and the app never
  removes the last one. With only one, it says what that costs: if the key is lost or broken, nothing
  about the fleet or the hosts can be changed until each host is given a new key at its own keyboard.
- **The list** shows each key by its short name, then its fingerprint. **Sign with this key**
  chooses which one the app asks.

The set of keys is kept on this PC, protected for your Windows account. It decides what this app
accepts and what a new host is told to trust. A host already installed trusts only the keys pinned
on it.

![Admin, Signing keys: setting up a key, keys found on this PC, and the site's signers](../../docs/images/app-admin-security.png)

### How the app signs

When a key's file is in `.ssh`, the app signs a fleet change itself:

1. It shows the serial, the change in words and a short SHA-256 of the exact bytes.
2. It starts `ssh-keygen` by full path, never through PATH, from `C:\Program Files\OpenSSH` or
   Windows' own `System32\OpenSSH`, and only a copy validly signed by Microsoft.
3. Windows asks for the key's PIN and a touch.
4. The signature that comes back is checked like one made anywhere else: it must be by a key this
   PC holds as a site signer, of type `sk-ssh-ed25519`, with touch and PIN both recorded, and
   Windows' `ssh-keygen` must verify it for the exact bytes. The serial must be above the one the
   bus holds.
5. Windows Hello, then the app publishes the bytes and the signature unchanged.

Any failure publishes nothing. The app only ever signs for the purposes `strugglebus-fleet`,
`strugglebus-host-command` and `strugglebus-tools`, and only bytes that read strictly as what they claim to be, so it cannot
be used to get a software release signed. On a PC with no key file, the document is saved for
signing on the PC that has one, and the fleet card publishes a `fleet.toml` with its
`fleet.toml.sig` after the same checks.

### The fleet (Admin, Who may task the hosts)

- **Start this site's fleet** is offered when the bus holds no fleet and no host reports one. It
  makes serial 1 with nothing in it but the owner's name, signed by the hardware key.
- **Take over the fleet my hosts run** is for a site that kept its fleet in a repository. Each host
  offers the fleet it accepts; the app checks every offer like any signed fleet and publishes the
  one the hosts run now, exactly as it is. Nothing is re-signed.
- **Authorise an agent.** Type part of its name and choose it from the matches, which come from the
  bus; say what its project is, which repositories it may have the hosts work in, and where its
  notes live. Before anything is signed the app says in words that the agent will be able to have
  ALL the fleet's hosts run code in those repositories, and that taking the authority away later is
  not instant, naming what is (block or retire the agent, or freeze agent access).
- **Change** an authorised agent's project, repositories or notes with the button on its row: the
  form fills with what it has now, and **Sign the change** makes one signed fleet change in which
  only those lines and the serial differ. The only authorised agent can be changed too. The
  question before signing says what changes, old then new.
- **Remove** an agent or a host with the button on its row. The only authorised agent cannot be
  removed.
- **Retired hosts.** A host whose identity the bus says is retired is marked **retired: remove
  from the fleet**; its Remove button makes the one-host removal, listing exactly the lines taken
  out. Retiring a host on **Admin, Agents** that the fleet lists says so ("This is a host in the
  fleet. Retiring it also takes it out of the fleet, in one signed change.") and offers **Yes**
  (the default: retire, then review and sign that removal) or **No** (retire only). If the fleet
  change is not signed or fails, the retire still stands and the app says the host stays listed
  until you remove it here. Taking a host out of the fleet never frees its identity: it stays retired
  on the bus and its name stays reserved.

![Admin, Who may task the hosts](../../docs/images/app-admin-fleet.png)

### Host tools (Admin, Host tools)

The tools the workers need on every host, such as Pester 5 or a project's Python packages, are one
signed list, `tools.toml`, kept on the bus like the fleet
([the design](../../worker-host/docs/host-tools.md)). Each host's elevated updater checks its
signature itself, downloads each exact file, checks its hash and installs it. The list names only
PowerShell Gallery modules and Python 3.12 wheels, each by its exact version and sha256; it never
holds an address, a path or a command.

- **The list now:** its serial, how many tools and which key signed it, or that there is none yet. A
  list the app cannot check is said so, and the page starts from empty.
- **Add a module:** type a name and **Search**, choose the module, then its version
  (the newest stable first) and **Add this module**. The app downloads that `.nupkg`, checks it against the hash
  the Gallery publishes, computes its sha256 and reads its publisher from its signed files where it
  can. A module that needs other modules is refused: "This module needs other modules; that is not
  supported yet."
- **Add a Python package:** type a name and **Look up** (on PyPI), choose a version (the newest
  first) and **Add this package and what it needs**. The app takes the one wheel for CPython 3.12 on 64-bit Windows
  (`cp312-…-win_amd64`, else `py3-none-any`); a release with no such wheel is refused, never built
  from source. It reads the wheel's `Requires-Dist`, skips those whose marker does not apply on
  Windows and CPython 3.12, and adds each dependency as its own entry at the newest version that
  meets every requirement seen so far, and so on down. When two requirements cannot both be met it
  stops, names them and adds nothing; it does not go back to try other versions. Every file is
  checked against the sha256 PyPI publishes. Like the hosts, the app refuses a wheel with a `.pth`
  file, `sitecustomize`/`usercustomize`, scripts or commands, anything in a `.data` folder other
  than `purelib/` and `platlib/`, or any file (in the zip or its RECORD) outside its own top-level
  names and its `.dist-info`.
- **Before signing** each entry shows its source page (a link), its publisher or maintainer with the
  project's first release date and how many releases it has, its release date, its file name and
  sha256, and which entry pulled it in. A project first released under 90 days ago or with fewer
  than 3 releases is warned "New project: check this is the one you mean". A package whose name is
  not the one you typed, or whose name is within two edits of a well-known one (such as `requests`,
  `pyyaml` or `Pester`) without being it ("Looks like "requests": check the spelling"), is shown in
  the warning colour and needs its own tick before signing.
- **Hosts:** tick machine names to narrow what you add next to those hosts; with none ticked it is
  for every host.
- **Remove** asks first, says which entries still need it, and offers to remove what was pulled in
  only for it.
- **Sign and publish the tool list** shows the whole new list and what changed, then, above the PIN and
  touch, the exact document's whole SHA-256 (lower-case hex) and its size in bytes under "Compare this
  with the one posted for you to sign", then the hardware key's PIN and
  touch (namespace `strugglebus-tools`), the same checks as a fleet signature, Windows Hello, and
  says "Published tool list serial N. Hosts install it within the hour while idle."
- A signer line the app writes carries `strugglebus-tools` beside the fleet and host-command
  namespaces, so a host joined from this app can check a tool list. Hosts installed before that
  are re-pinned by `bootstrap.ps1 -EngineUpdater`, not by the app.

The app refuses, in words naming the file, a wheel that holds a `.pth` file, `sitecustomize` or
`usercustomize`, or installs scripts, and any `.nupkg` or wheel with an absolute path, a drive
letter or `..` in it. It fetches only from `www.powershellgallery.com` (and the one download
redirect to `cdn.powershellgallery.com`), `pypi.org` and `files.pythonhosted.org`.

Hosts accept a tool list only from a key they hold for `strugglebus-tools`: their allowed signers
need a line for that namespace, as the design describes. On the **Hosts** page each host's details
show the tool list serial it applied, each tool installed (kind, name, version and the first 16
characters of its hash) and each failure with its reason, or "This host does not report its tools
yet."

### Adding a host (Admin, Add a host, then Hosts)

1. On **Add a host**, choose **Create code and save the installer and data file**. Two files are
   saved side by side: the installer (`bootstrap.ps1`, signed) and its data file.
2. Take both to the new PC and run the installer there. It prints a confirmation code.
3. In the app, on **Hosts**, choose **Check the code and add to the fleet** on the new host's
   row. It shows the code, where it was redeemed from (with a warning if that is not a local
   address) and what the host says of itself, and asks whether the code is the one the installer
   printed.
4. **Yes** composes the next fleet (serial plus one, one host added, every other byte kept), shows
   exactly what will be signed, and signs and publishes it as above. If the fleet lists a host on
   the same PC (by the PC name the hosts reported: a label, not proof) whose identity is retired,
   the same change also removes it, and the review lists both: the host added and every one removed. **No** offers to
   shut out whoever redeemed the code.

![Admin, Add a host](../../docs/images/app-admin-add-host.png)

The host's side of this is in [`worker-host/README.md`](../../worker-host/README.md).

### Removing a host (Admin, Hosts, then Remove this host…)

A host's details on Admin > **Hosts** end with **Remove this host…**, which opens a guided removal
(needs bus 0.2.87 or later). Choose the way first: the PC is here (way A), or it is lost or can't be
trusted (way B). The page then shows the checklist for that way, in order: take it out of the
fleet, drain it and have it tidy itself (way A), retire its agents and revoke its service principal
and device, the security and CA removals, outside services, and the removal script's report from the
PC (way A). Each step is done by the app with your hardware key or Windows Hello, or ticked by you
with its proof, and every step is recorded on the bus, so a removal can be left and reopened later.
Earlier removals of the host are listed on the same page. The steps and why they are in that order
are in [`worker-host/docs/host-offboarding.md`](../../worker-host/docs/host-offboarding.md).

### Commands to a host (Hosts page)

With operator access saved, each host that reports its channel has a row of buttons at the foot of
its card: **Pause** (or **Resume** when it is paused), **Drain** and **Update**.

- **Pause:** it takes no new work until you resume it. Workers that are running carry on.
- **Drain:** no new work; when its last worker ends it stays running and paused, so you can resume
  it from here.
- **Update:** it installs the newest release signed by the project, as soon as no worker is running.
  The app cannot choose a version.

Each press is one small signed command for that one host
([the specification](../../worker-host/docs/app-host-integration.md), section 4):

1. The app asks the question in words first.
2. It composes the command: one line of JSON naming the host and the verb, a fresh random nonce,
   and a life of five minutes.
3. The hardware key signs it for the purpose `strugglebus-host-command` (PIN and touch), and the
   signature gets exactly the checks a fleet signature gets (see How the app signs).
4. Windows Hello, then the bus carries it to the host's channel.

The card then says "waiting for the host", and then what the host says it did: done, or refused and
why. Only an answer naming the nonce this app sent counts. If none comes within the five minutes,
the card says so: the host may be off or its clock wrong, and that command can no longer be used.

The nonces the app sent are held in memory only, never on disk, so after a restart you send again.
A command the bus did not take can be sent again, unchanged, while it is still in time; the host
carries it out at most once. On a PC with no key file the app says so and sends nothing: a command
lives five minutes, so it is not saved for signing elsewhere.

### Stopping one worker (Hosts page)

In the chosen host's details each running worker shows its name, its engine and model, how long it
has run (from when it started, where the host says), and the task it runs in short: hover for the
whole task id, or press **Copy**. With operator access saved, each worker whose row names its task
has its own **Stop**. There is no "stop all" and no shortcut: one press stops one task, and always
asks first.

The question leads with the host's bus identity, the name the command is signed for; the computer
name the host reports about itself comes second, as a label. It names the worker, the task id and
how long it has run, and says plainly what happens: the process is ended now; the worker's folder, and
any unfinished work in it, is **kept**; the task is reported as interrupted and is **not resumed
automatically**, though its coordinator can resume it. Its default button is Cancel. Then the
hardware key, the checks and Windows Hello, exactly as for any command to a host.

The command is `stop-worker`, with three fields copied exactly from that worker's row in the
host's status: `task_id`, `worker` and `launched_at` (a whole number). The app never makes, edits
or guesses them, and nothing typed goes into the command. They, the host and its channel are
captured once, when the question opens: what the question shows is what the key signs, even if the
host reports again while the question is open. The host acts only if all three still match a task
running at that moment; otherwise it refuses and touches nothing.

One press is one fresh signature and one send. The app never sends a stop again by itself: not
when the host is slow to answer, not after `kill-failed`, not when the bus comes back. A stop the
bus did not take is dropped, and pressing Stop again signs a new one.

While the stop is signed, sent and waits for the host, that row says so and its Stop cannot be
pressed; other rows are not held up. Then one sentence in the notice bar says what the host
reported:

| The host reported | The app says |
| --- | --- |
| done | Stopped *worker* on *host*. Its folder was kept. |
| refused, `not-running` | It had already finished; nothing was stopped. |
| refused, `mismatch` | That worker is now running something else; nothing was stopped. Look again. |
| refused, `kill-failed` (an error) | The host could not end the process. It needs someone at the machine. |
| refused, `rate-limited` | The host has had ten stops in ten minutes and is refusing more for now. |
| nothing, once the command has expired | The host has not answered. It may be offline; nothing is known to have been stopped. |

Other refusals (expired, replayed, a bad signature, another host) are said in the same words as
for any command; a refusal is a warning. Only the host's answer naming this command's nonce
counts, and the app waits until the command has expired and the host has had two and a half
minutes to report before it says there was no answer. If the worker left the status with no
answer, the app says only that, not that it was stopped. After no answer, that row's Stop stays
held until a later report from the host shows the same task still running.

A host older than worker-host serial 26, or a bus older than 0.2.82, does not say which task each
worker runs: its rows look as they did, with no Stop, and one line says "This host does not yet
say which task each worker runs; update it to stop a worker from here."

Each attempt is written to the app's log (Settings, Logs): the host, the worker, the task id and
what came of it, including a Cancel at the question. The signature is never logged.

### Giving a host a Claude token (Hosts page)

A worker host's own Windows account cannot be signed in to, so when its Claude sign-in gets old
nobody can fix it at that PC's keyboard. Instead, **Give this host a Claude token** on the host's
card sends it a new one, sealed so that only that host can open it
([the specification](../../worker-host/docs/app-host-integration.md), section 4a).

1. **The host's key.** Each host reports a sign-in key (`sign_in_key` in its status) whose
   fingerprint its installer printed on that PC. The app first checks that the fingerprint is
   really the key's. The first time, it shows the fingerprint and the host's name and asks whether
   it matches the installer's printout; Yes, then Windows Hello, and the app remembers it for that
   host. The key is pinned by the host's agent id, never its name, so a renamed host keeps its pin
   and a new host given an old name does not inherit one.
   - **A changed key is never used.** The app says the host's key has changed, that this happens
     when a host is installed again, and that the new fingerprint must be compared with the new
     installer's printout. Only a fresh Yes and Windows Hello replaces the pin.
   - A host that reports no key was installed before hosts made one: install it again with a
     current installer.
2. **The token.** Make one on your own PC with `claude setup-token`, and paste it into the box. The
   box hides what is in it, keeps no undo history, and is emptied after sending and after Cancel.
   The token is never saved, logged, shown or put on the clipboard by the app. If you pasted it,
   clear your clipboard afterwards.
3. **The question,** then the hardware key signs the `sign-in-claude` command (PIN and touch), with
   the same checks as any command, then Windows Hello, then one post.

The token is sealed on this PC (`SealedToken.cs`): a one-off X25519 key agreed with the host's key
through Windows' own cryptography (CNG), HKDF-SHA256, and AES-256-GCM bound to the host's name and
the command's nonce, so the bus only ever carries ciphertext and it opens for no other host or
command. The sealing is held byte for byte to `contracts/sealed-signin/vector.json`, which the host's
own code opens.

The card then says waiting, and then the host's answer for this app's nonce only: stored, or that
the host could not open it (its key may have changed). The card shows **Claude token given on**
the day it arrived, and warns when the token is nearly a year old. The pinned keys are kept in
`host-key-pins.bin`, encrypted for your Windows account with DPAPI.

### Giving a host a GitHub token (Hosts page)

Copilot's own sign-in, made at a PC's desktop, cannot be read by the host's task, so a host's
Copilot workers need a token instead. **Give this host a GitHub token**, beside the Claude one,
sends the host a fine-grained token from your own GitHub account. The host gives it to gh, git and
Copilot. It takes the same steps as the Claude token: the host's key, the box, the question, the
hardware key, the checks, Windows Hello and one post. The command is `sign-in-github-token`, and
the token is sealed under its own info text, so a token sealed for one verb never opens as the
other. The sealing is held byte for byte to `contracts/sealed-signin/vector-github.json`.

- **Making the token.** The steps beside the box say how, and **Open GitHub's token page** opens
  GitHub's page for a new fine-grained token. The settings are quoted from the host's own list
  ([the specification](../../worker-host/docs/app-host-integration.md), section 4a, "The token's
  exact permissions"): only the repositories the fleet works on; Contents and Pull requests, read
  and write; Metadata, read-only; Copilot Requests, read, if GitHub offers it; an expiry 30 to 90
  days away; and never Workflows, Administration, Actions, Secrets, Variables, Environments,
  Webhooks or any organisation permission.
- **The check before sending.** An empty box, more than 255 characters, or anything other than
  letters, digits and underscores is refused in words. A token that does not begin `github_pat_`
  is warned of, and you can still send it, since GitHub may change how its tokens look.
- **Afterwards** the host's details say "This host has a GitHub token, given on ..., expiring ...".
  When it is 14 days from running out, or has run out, they say so with a button to give it a new
  one. The Engines fact says whether Copilot is signed in, where the host reports it.

### Signing a host in to Copilot or GitHub with a device code (Hosts page)

For an account that cannot make a fine-grained token, **Sign this host in to Copilot** and **Sign
this host in to GitHub** (gh and git), beside the token buttons, have the host run the tool's own
device-code sign-in as its own account. Each sends a signed `sign-in-copilot` or `sign-in-gh`
command with no field of its own, exactly as Pause is sent, with the same refusals in the same
words. The details then say what the host reports in its status: waiting for it to start; the code,
large, with **Copy**, the tool and the host named, "Approve only at https://github.com/login/device,
and check GitHub names GitHub CLI or GitHub Copilot", a button for that page and how long the code
has left; signed in; or what went wrong, with **Try again** (`DeviceSignInLogic.cs`).

- **What it grants is said first.** Beside each button, in its question and beside its code: the
  sign-in is your GitHub account's own, not limited to the tool; it can read and change every
  repository your account can reach, private ones included; every worker on the host can use it; and
  it is taken back by removing "GitHub Copilot CLI" or "GitHub CLI" under Authorized OAuth Apps in
  your GitHub settings. No permission scope is named, since GitHub may change them.
- **A code is shown only for the command this PC sent:** the same nonce, the same tool, under 15
  minutes after the command and before the code runs out. The nonce is kept in memory only, for
  those 15 minutes. Any other code is never shown; the details say "Another console started a
  sign-in on this host", and the log records that one was dropped, without the code.
- **The code is never** logged, saved, put in a tooltip or copied unless you press Copy. When the
  sign-in is done, has failed or has run out it leaves the screen and the app lets go of it.
- **The only address** is the app's own constant; nothing from the host is opened or run.

## Updates, and why they can be trusted

An installed copy checks this repository's `windows/` releases at startup and every few hours,
downloads in the background, and installs when you next close or restart the app. **Settings >
Install updates automatically** turns that off.

The app checks an update before installing it, so write access to the releases is not enough to run
code on your PC (`UpdateTrust.cs`):

- every program file must be signed by the project's certificate, matched by thumbprint;
  Microsoft's signature is accepted only on libraries (the .NET runtime);
- the app in it must be a newer version than the one running, read from the app's own signed file;
- every other file must match `signed-files.psd1`, a list of hashes signed for that version. It is
  a PowerShell data file only because Windows can sign those; it is read as text and never run.

An update that fails is deleted and Settings says why. Revocation is not checked online. A published
release in this repository can never be changed, and its tag can never be moved.

## This PC's data

Everything the app keeps is in `%LOCALAPPDATA%\StruggleBusMonitor`: the enrollment, the operator
grant, the site's signer lines and the hosts' pinned sign-in keys (each encrypted for your Windows
account with DPAPI), and
`settings.json` for themes and preferences. Installing, updating or uninstalling leaves it alone.
Hardware key files are in your `.ssh` folder; a key file is only a handle and is useless without
the YubiKey, its PIN and a touch.

## What needs which bus

| Feature | Bus version |
| --- | --- |
| Posting to `#humans` | 0.2.52 |
| History, whole-bus search, enrollment from the app | newer than 0.2.61 |
| Hosts page, host and security events in the log | 0.2.74 |
| Channel counts; taking over a fleet the hosts run | 0.2.75 |
| Signing a host in to Copilot or GitHub with a device code (its sign-in in the status) | 0.2.75 |
| Giving a host a Claude token (its sign-in key and answer in the status) | 0.2.76 |
| The GitHub token's dates in a host's status | 0.2.77 |
| Stopping one worker (which task each worker runs, in the status) | 0.2.82 |
| Admin, People (the list and your own display name) | 0.2.87 |
| Removing a worker host (**Remove this host…**) | 0.2.87 |
| Invites, and removing a person (Admin, People) | 0.2.88 |
| Admin, Bus status (full status: schema, access and updates) | 0.2.90 |

Against an older bus the app detects what is missing and says so. For People, invites, removing a
person, removing a host and full bus status it reads the bus's version first and, on a bus too old, says
"… needs bus X or later. This bus is Y." instead of trying the call and showing an error; update the
bus to use them. When the app could not read the bus's version it tries the call as before.

## Working on the app

.NET 10 on Windows. From the repository root:

```powershell
dotnet build app\windows\StruggleBusMonitor\StruggleBusMonitor.csproj

cd app\windows
dotnet test StruggleBusMonitor.Tests -c Release --collect:"XPlat Code Coverage" --results-directory .\.metrics-local
pwsh -NoProfile -File quality-gate.ps1 -Results .\.metrics-local
```

The quality gate requires every method to have a CRAP score under 10 and line coverage of at least
85%. Set `STRUGGLEBUS_MONITOR_DATA_DIR` to an empty folder before starting a development build to
keep it apart from your real enrollment.

The pictures in `docs/images/` are made from the tests' demo data, never from a real bus. To make
them again, from `app\windows`:

```powershell
$env:STRUGGLEBUS_SCREENSHOTS = "..\..\docs\images"
dotnet test StruggleBusMonitor.Tests -c Release --filter DocScreenshots
```

The Bus status pictures in `docs/screenshots/` are made the same way, with
`$env:STRUGGLEBUS_BUS_STATUS_SCREENSHOTS = "docs\screenshots"` and `--filter FullyQualifiedName~DocScreenshots.BusStatus`.

## How a release is made

A release is made in two halves, because the code-signing key lives in the certificate authority's
cloud and only works on a PC where the owner is logged in to it. GitHub's runners cannot sign.

1. **GitHub builds.** Pushing a tag such as `windows/v1.7.14` runs
   `.github\workflows\windows-release.yml`. It tests the app and builds self-contained `win-x64` and
   `win-arm64` copies, unsigned, as artifacts of that run. It publishes nothing and holds no secrets.
2. **The signing PC signs and publishes.** `app\windows\release-signed.ps1 -Version 1.7.14` checks
   the tag is a commit on `main`, that its run passed and that the checkout is exactly that commit;
   downloads that build; signs the app, the Setup program and the worker host's installer; packs
   each runtime with [Velopack](https://velopack.io); checks every signature; and publishes on that
   same tag. `release-github.ps1` makes the release as a draft, compares every file GitHub holds
   with the file on the PC by size and SHA-256, and only then publishes it.

Every release also carries `signing-log.json`, the record of every signature the run made (code
signing procedure SOP-0005: SimplySign keeps no history of its own). It has one entry per signed
file in each published file, read back from the file after signing:

```json
{ "path": "NZCypher819.StruggleBusMonitor-win-x64-Portable.zip/current/StruggleBusMonitor.exe",
  "package": "x64", "sha256": "<SHA-256 of the signed file>", "thumbprint": "<signer's thumbprint>",
  "timestamp_utc": "2026-12-04T02:54:00Z", "timestamper": "<timestamp certificate's subject>" }
```

`package` is `x64` or `arm64`. `path` is a published file's name, followed by the path inside it
when the file is a package (`.zip` or `.nupkg`). Entries are sorted by package then path. The script
refuses to publish if the log leaves out a file that carries the project's signature, or names a
file the release does not hold. The log is uploaded with the rest, and counted among the release's
files. A reviewer can check it by downloading the release, opening its packages and comparing each
file's SHA-256 and signature with its entry. SimplySign Desktop has no documented way to disconnect
from the command line, so the session is still ended by hand, from its tray icon, after a release.

The functions in both scripts are tested with made-up files, with the app's tests:
`dotnet test StruggleBusMonitor.Tests -c Release --filter ReleaseScriptTests`.

The worker host's installer that the app carries must be the one pinned by the signed
`worker-host/release.toml` at the tagged commit; the script refuses otherwise. Each runtime is its
own update channel, so an x64 install only ever receives x64 builds. To try the signing step without
publishing, add `-SkipUpload`.

Releases before 1.7.5 were published in `NZCypher819/StruggleApp-Privacy`, which is kept read-only.
