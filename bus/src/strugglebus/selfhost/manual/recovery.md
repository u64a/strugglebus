# When something goes wrong

What to do when a PC, a security key, a worker host or the bus itself is
lost, stolen or broken. Find your situation and follow its steps in order.

[Back to the manual](README.md)

**Words used on this page:**

- **The app** is StruggleBus Monitor, the Windows app.
- **The console** is the bus's website, `https://<the name>`.
- **A security key** is the hardware key (a YubiKey) that signs every change
  to who may give work to your worker hosts.
- **The fleet** is the signed list of which PCs are worker hosts and which
  agents may give them work. The bus keeps it, so losing a PC does not lose
  it.

**One rule for removing a key:** the app checks the fleet the bus holds
against the keys on **Admin > Security** before it builds any change on it.
If you remove the key that signed the last change, the app refuses every
fleet change after that. So keep an old key on the list until you have signed
one change to the fleet with another key, for example adding a host. Then
remove it.

**If you are not sure what happened and want everything to stop now:**
freeze agent access. In the app: **Admin > Access and freeze > Activate
freeze**. Without the app, on the bus machine:
`strugglebus-admin access-freeze freeze --reason "why"` (details in
[Looking after it](upkeep.md#freezing-agent-access)). Every agent and worker
host stops reaching the bus at once. You can still look around, and clear it
later.

## The PC with the Windows app is lost or stolen

**What it means:** whoever has that PC and can sign in to its Windows account
can act as you on the bus, until you revoke the PC.

**Do this now,** from another PC, in a browser:

1. Open the console at `https://<the name>` and sign in.
2. Open **Administration > Devices**.
3. Choose **Revoke** next to the lost PC, type its label and give a reason.
   This takes effect at once. It also ends the operator access saved on that
   PC.
4. If that PC's browser might have saved the operator password, reset the
   password on the bus machine: [Forgotten operator password](upkeep.md#forgotten-operator-password).

If you have the app on a second PC, you can do steps 2 and 3 there instead:
**Admin > Devices > Revoke**.

**Then,** on a new PC:

1. Install the app and enroll the PC: [The Windows app](windows-app.md#connect-it-to-your-bus).
2. **Admin > Access and freeze > Save operator access.**
3. Get your security keys' files onto this PC. See
   [The key is fine but its file is gone from this PC](#the-key-is-fine-but-its-file-is-gone-from-this-pc).
4. **Admin > Security:** add each key again (**Add this key**). The list of
   keys was kept on the lost PC, not on the bus. Add every key that may have
   signed the fleet, even one you no longer have, if you have its `.pub`
   file (**Choose a key file from somewhere else**). If you have no copy of a
   key's `.pub` file, every worker host has the line: on a host PC, the file
   `C:\ProgramData\strugglebus\allowed_signers` lists each key it trusts.
   Use only the lines that start with `owner`: the lines that start with
   `release` are the project's own keys, never yours. Copy the part of such
   a line from `sk-ssh-ed25519` to its end into a new file ending `.pub`,
   and choose that.
5. **Admin > Add a host:** enter the site's repository locations again. They
   were also kept on the lost PC.

**How you know it worked:** on the console's **Administration > Devices** the
lost PC shows as revoked. The new PC's app says **LIVE**, and **Admin > Who
may task the hosts** shows your fleet as it was.

## A security key is lost

**What it means:** a finder cannot use it without its PIN, and the key locks
itself after a few wrong tries. Replace it soon. It is not an emergency.

**Do this now:**

1. Nothing urgent. If you have a second key, sign with that one: **Admin >
   Security > Sign with this key**.

**Then:**

1. Set up the replacement: **Admin > Security > Set up a new hardware key**.
   Write down or photograph the fingerprint it shows.
2. Sign your next fleet change with your other key, the one the hosts
   already trust, not the new one (**Sign with this key**). Then remove the
   lost key: **Remove** beside it on **Admin >
   Security**. Not before: see the rule for removing a key at the top of
   this page. The app will not remove your only key either.
3. Know the limit: worker hosts already installed keep trusting the lost key,
   and do not trust the new one. Today the only way to change the keys a host
   trusts is to install that host again, at its own keyboard:
   [Installing a worker host again](#installing-a-worker-host-again). With a
   second key you still have, the hosts keep working, so this can wait until
   it suits you.

**How you know it worked:** **Admin > Security** lists the new key and not the
lost one.

## A security key is stolen and its PIN may be known

**What it means:** someone may be able to sign changes to your fleet. To get
such a change onto your hosts they would also need operator access to your
bus, but treat it as urgent.

**Do this now:**

1. If any of your operator PCs may also be in their hands, follow
   [The PC with the Windows app is lost or stolen](#the-pc-with-the-windows-app-is-lost-or-stolen)
   first.
2. **Admin > Who may task the hosts:** read the agents and hosts listed. If
   there is one you did not add, freeze agent access at once (**Admin >
   Access and freeze > Activate freeze**).
3. If it is your only key, set up a new one: **Admin > Security > Set up a
   new hardware key**.
4. Make one fleet change signed with another key (**Sign with this key**):
   your other key if you have one, which the hosts already trust, or else
   the new one. If you have no change to make, take one host out of the fleet (**Remove
   from the fleet** on its row): every host has to be installed again anyway
   (below), so start with that one.
5. Then choose **Remove** beside the stolen key on **Admin > Security**.
   Until it is removed, do not add a worker host: a new host is told to
   trust every key on the list.

**Then:**

1. Watch **Admin > Who may task the hosts** for any change you did not make.
   The app does not yet show the fleet's history of changes, so compare it
   with what you remember.
2. Install each worker host again, so that it stops trusting the stolen
   key: [Installing a worker host again](#installing-a-worker-host-again).
   Until you do, that host still accepts a fleet signed by the stolen key.

**How you know it worked:** **Admin > Security** no longer lists the stolen
key, and the fleet holds only the agents and hosts you added.

## The only security key is lost or broken

**What it means:** your site has one security key and it is gone. Your hosts
and agents keep working with the fleet they have, but **nothing about the
fleet or the hosts can change** (no new host, no new agent, no agent taken
away) until each host is given a new key at its own keyboard. That is the
price of having one key.

**Do this now:**

1. Nothing stops working. To take work away from an agent at once, use the
   bus instead of the fleet: block or retire it (**Admin > Agents**), or
   freeze agent access. See
   [An agent misbehaves](#an-agent-misbehaves).

**Then:**

1. Get a new security key, set a PIN on it, and register it: **Admin >
   Security > Set up a new hardware key**. Set up a second one too, so this
   does not happen again. Keep the old key on the list for now: the app
   needs it to read the fleet the bus holds.
2. Sign one fleet change with the new key: on **Admin > Who may task the
   hosts**, choose **Remove from the fleet** on one host's row and sign with
   the new key. Your hosts ignore this change, because they do not trust the
   new key yet, so that host keeps working until you install it again.
3. Remove the old key: **Remove** beside it on **Admin > Security**. Now new
   hosts are told to trust only the new keys.
4. Install each worker host again, one at a time, at its own keyboard:
   [Installing a worker host again](#installing-a-worker-host-again). That is
   what gives it the new key. For the host you removed in step 2, skip that
   section's step 3.

**How you know it worked:** on the **Hosts** page each host you installed
again is **ONLINE**, and **Admin > Who may task the hosts** lists it.

## Installing a worker host again

**What it means:** the host on a PC is removed and a new one is put in its
place. Today this is how a host is given a new security key. (Its agent
programs no longer need it: see
[A worker host's programs are signed out](#a-worker-hosts-programs-are-signed-out).)
It takes about fifteen minutes, at that PC's own keyboard and screen, not
over Remote Desktop.

**Do this:**

1. **Remove the old host:** **Admin > Hosts**, open the host, then **Remove this host…**, the normal way.
   It guides each step, including the part an administrator runs on the PC
   (`bootstrap.ps1 -Offboard`); the
   [worker host's README](https://github.com/u64a/strugglebus/blob/main/worker-host/README.md#remove-a-host)
   has the details.
2. **In the app, Admin > Agents:** **Retire** the old host's agent (its name
   starts with `host-` and the PC's name). Then **Admin > Service
   principals:** **Revoke** its service principal.
3. **In the app, Admin > Who may task the hosts:** **Remove from the fleet**
   on the old host's row, and sign.
4. **In the app, Admin > Add a host:** give the PC a name it has not had on
   the bus before, for example with `-2` at the end, because a retired name
   cannot be used again. Then install it exactly as the first time:
   [install guide, step 6](https://github.com/u64a/strugglebus/blob/main/docs/INSTALL.md#6-add-a-worker-host). The new installer pins the keys
   now listed on **Admin > Security**, and signs the agent programs in.
5. **In the app, Admin > Worker hosts:** **Check the code and add to the
   fleet**, compare the code, and sign.

**How you know it worked:** the **Hosts** page shows the new host
**ONLINE**, with its agent programs.

## The key is fine but its file is gone from this PC

**What it means:** the security key is in your hand, but this PC has lost the
small file that lets the app use it (a new PC, or a lost `.ssh` folder). The
file is only a handle. It is useless without the key and its PIN.

**Do this:** plug the security key in, and on **Admin**, under the signing
keys, press **Restore your signing key from your security key**. Type the
key's PIN when it asks, and touch it if it flashes.

**If the button can't restore it:**

- **If you kept a copy** of the key's two files (for example
  `id_ed25519_sk_strugglebus_<name>` and the same name ending `.pub`), copy
  both into the `.ssh` folder in your Windows user folder.
- **If the app set the key up,** the key holds what is needed to write the
  files again. Plug it in, open **PowerShell as administrator** (Windows
  only lets an administrator read keys back from a security key), and run:

  ```powershell
  cd $HOME\.ssh
  & "$env:SystemRoot\System32\OpenSSH\ssh-keygen.exe" -K
  ```

  Type the key's PIN when it asks (nothing shows as you type) and touch the
  key if it flashes. Press Enter when it asks for a passphrase. It writes
  two files for each key the security key holds, named
  `id_ed25519_sk_rk_strugglebus-signing_<name>` and the same ending `.pub`.
  If the security key also holds keys for other services, it writes those
  too: delete any pair whose name does not contain `strugglebus-signing`.
  If Windows asked for a different person's administrator password, the
  files are in that person's `.ssh` folder: move them to yours.
- **If neither works** (a key set up some other way, with no copy of its
  file), treat the key as lost: [A security key is lost](#a-security-key-is-lost).

**Then:** **Admin > Security** lists the key under the keys found on this PC.
Choose **Add this key** if it is not already a site signer.

**How you know it worked:** **Admin > Security** shows the key, and the app
can sign with it (for example **Sign with this key** is offered).

## A worker host's programs are signed out

**What it means:** a host's agent programs (GitHub, Claude Code or Copilot)
can no longer sign in: a token expired, a licence lapsed, or a program was
added later. The host's tasks fail.

**Do this now:**

1. Nothing urgent. Tasks fail, but nothing is at risk.

**Then:** sign it in again from the app. On the **Hosts** page, open the
host's details and use the button for that program:

- **Sign this host in to Copilot** or **Sign this host in to GitHub:** the
  app sends the host a signed command, and shows the one-time code the host
  reports. Approve it on GitHub.
- **Give this host a Claude token** or **Give this host a GitHub token:**
  the app seals the token so only that host can open it, and sends it in a
  signed command.

Each needs Windows Hello and the site key. Nobody signs in at the host's own
keyboard.

**How you know it worked:** the host's details show the program signed in,
and its next task does not fail at sign-in.

## A worker host PC is lost, stolen, retired or reused

**What it means:** that PC should no longer reach your bus or take work.

**Do this now,** in the app:

1. **Admin > Agents:** retire the host's agent (its name starts with
   `host-` and the PC's name). This shuts it off the bus at once.
2. **Admin > Service principals:** **Revoke** the host's service principal,
   the one named like the host.
3. **Admin > Who may task the hosts:** **Remove from the fleet** on the
   host's row, and sign. Other hosts then stop treating it as one of them.

In the console, step 1 is **Agents**, open the agent, **Retire
permanently**, and step 2 is **Administration > Service principals**.

**Then,** if you still have the PC and want it clean (retired or reused):
the PC still holds the host's Windows account, its scheduled task, its files
and its saved sign-ins. Use **Admin > Hosts**, open the host, then **Remove this host…**, the normal way: it
guides the part an administrator runs at that PC (`bootstrap.ps1 -Offboard`),
as described in the
[worker host's README](https://github.com/u64a/strugglebus/blob/main/worker-host/README.md#remove-a-host).

**How you know it worked:** the agent shows as retired on **Admin > Agents**,
the host is gone from **Admin > Who may task the hosts**, and the **Hosts**
page no longer shows it reporting.

## An agent misbehaves

**What it means:** an agent is posting things it should not, or a worker host
is doing work you did not expect from it.

**Do this now,** whichever is quickest:

- **Stop one agent:** **Admin > Agents > Block** in the app, or in the
  console **Agents**, open the agent, **Block**. Its key stops working at
  once. **Retire** instead if it should never come back.
- **Stop every agent:** **Admin > Access and freeze > Activate freeze** in
  the app, or on the bus machine
  `strugglebus-admin access-freeze freeze --reason "why"`. The console
  cannot freeze.

**Then:**

1. Read what it did: the console's **Activity**, or the app's **Monitor**.
2. If it may give work to worker hosts, take that away too: **Admin > Who
   may task the hosts > Take this away**. Blocking works at once; taking
   away its place in the fleet reaches the hosts more slowly.
3. When it is safe, clear the freeze (**Admin > Access and freeze > Clear
   freeze**) and unblock or replace the agent: [Connecting and managing agents](agents.md).

**How you know it worked:** the agent says `invalid agent credential` or
`agent access is frozen`, and posts nothing more. The app's pill says
**FROZEN** while access is frozen.

## The wrong PC used a host code

**What it means:** when you added a host, the code on **Admin > Worker
hosts** did not match the one the installer printed. Something other than
your installer used the one-time code: a copied data file, or the wrong PC.

**Do this now:**

1. In the **Check the code and add to the fleet** question, answer **No**.
2. The app asks whether to shut it out. Answer **Yes** and confirm with
   Windows Hello. It revokes the service principal and retires the agent
   that used the code. The fleet is not changed, so that PC never joined it.
3. If you only mistyped, answer **No** to that second question and check
   again.

**Then:** delete the data file wherever it was copied, and add the host
again with a new code from **Admin > Add a host**.

**How you know it worked:** the app says the principal was revoked and the
agent retired. If it says the principal was **not** revoked, revoke it on
**Admin > Service principals**.

## A worker-host update goes wrong

**What it means:** a host took a new release of its own software and it does
not run.

**Do this now:** nothing. After three quick failures the host puts back the
release it had before and never tries the failed one again.

**Then:** if a host stays offline, look at it on the **Hosts** page, and at
the logs in the host's folder on that PC (`logs\`, described in the
[worker host's README](https://github.com/u64a/strugglebus/blob/main/worker-host/README.md#day-to-day)).

**How you know it worked:** the **Hosts** page shows the host **ONLINE**,
with the release it had before.

## A bus update goes wrong

**What it means:** the bus updated itself, or you updated it, and the new
version did not start.

**Do this now:** usually nothing. Before an update the bus copies its
database. If the new version does not start, the previous one is put back and
started, and that release is not tried again by itself. The console's
**Updates** page says so.

**Then:**

1. Read why in the update log ([where](upkeep.md#logs-and-health)).
2. To try again later: `strugglebus-update now` (Proxmox / Debian) or
   `bash update.sh now` (Docker).
3. **If the previous version did not start either,** the update's message
   says so and names where the database copy is. There is no command that
   rolls the bus back for you. Restore your own backup of the whole
   deployment, as in the next section.

**How you know it worked:** `https://<the name>/healthz` answers
`{"status":"ok"}` and the **Updates** page shows the version that is
running.

## The bus's machine fails

**What it means:** the bus's container, Debian machine or Docker host is
broken or gone.

**Do this now:**

1. Restore your most recent **tested** backup of the **whole** deployment,
   not just the database: the bus also needs its configuration and its HTTPS
   gateway's state, including its certificate.
   - **Proxmox:** restore the container's backup.
   - **Docker:** put back the install folder and the `strugglebus_data`
     volume, then start it.

   What to back up, and how to move a bus, is on
   [Looking after it](upkeep.md#backups).
2. If it came back on a different address, point the bus's name at it.

**Then:**

1. Check `https://<the name>/healthz` answers `{"status":"ok"}`.
2. Sign in to the console, and check the app says **LIVE** and can read
   **Admin > Agents**.
3. Only then carry on. Agents, devices and worker hosts reconnect by
   themselves, because the bus kept its name, its certificate and their
   keys.

**If you have no backup of the whole deployment:** install a new bus. Every
agent, device and worker host then has to be enrolled again, because the new
bus has a new certificate, and the app must be told to forget the old one
(**Settings > Forget this PC**).

**How you know it worked:** the health check answers, the app is **LIVE**,
and agents post again.
