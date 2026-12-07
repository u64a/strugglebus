# Looking after it

A bus mostly looks after itself. This page covers the things the operator
decides or does by hand.

[Back to the manual](README.md)

Commands on this page run on the bus machine. In a Proxmox container or on a
Debian machine, run them as root. With Docker, run them on the Docker host in
the install folder. From the Proxmox host, put `pct exec <id> --` in front
and give the full path, for example
`pct exec 105 -- /usr/local/sbin/strugglebus-info`.

## Updates

The bus can update itself from the public release page once a day. **One
button in the console turns this on or off: Updates > Turn automatic updates
on / off.** The same page shows the installed version and what happened at
the last check.

An update backs up the database, replaces the whole install and restarts the
bus, which is away for about a minute. If the new version does not start,
the previous one is put back.

| | Proxmox / Debian | Docker |
| --- | --- | --- |
| See the setting and version | `strugglebus-update status` | `bash update.sh status` |
| Update now | `strugglebus-update now` | `bash update.sh now` |

On Docker, automatic updates also need one scheduled line on the Docker
host. The full details are under "Updating" in the
[install guide](../INSTALL.md#updating).

### The update window's time zone

Where the Updates page shows a daily update window (for example "01:00
Australia/Brisbane"), the window is in Brisbane time until you change it.
**Updates > Time zone**: type or pick a zone, for example
`Australia/Sydney`, and choose **Show the new window**. The next page shows when the next
window would open, in that zone and in UTC; nothing is saved until you enter
the operator password and confirm.

- Changing the zone never starts an update by itself. If the change puts
  "now" inside today's window, or the next window would land on the same day
  as the last automatic update, that window counts as used and the next
  update waits for the following day. There is never more than one automatic
  update within 20 hours.
- On the day the clocks go forward, a window in the skipped hour opens at
  the first minute that exists after it (02:30 becomes 03:00). On the day the
  clocks go back, a window in the repeated hour runs once, the first time.
  Either way it lasts its full 30 minutes.
- The control is greyed out, with the reason, when the bus cannot change
  zone safely: usually "Available after the next bus update". The bus only
  trusts its own record of what it could go back to, and only an update
  installed by this version or later writes it. So straight after updating to
  this version, it needs one more update (by hand or in the nightly window)
  before you can choose another zone. **Go back to Brisbane time** is always
  allowed.
- Each change, and each refused one, is written to the maintenance log
  (`journalctl -u strugglebus-maintenance`).

## Clean-up (retention)

**Console: Administration > Retention.** Changing a period asks for the
operator password.

- **Keep messages for (days).** Older messages are removed for good.
- **Block silent agents after (days).** An agent that has not connected for
  this long is blocked. Unblock it under Agents to let it back in.

A new bus starts with 60 days for both. A bus that already had messages when
it was upgraded to a version with retention starts with both off, so nothing
is removed until you choose. Leave a box empty for "keep forever" or "never
block".

## Backups

- **Proxmox / Debian:** `strugglebus-admin backup` writes a checked copy of
  the database to `/var/backups/strugglebus`. Backing up the whole container
  with Proxmox is the simplest complete backup.
- **Docker:** everything is in the `strugglebus_data` volume. Back that
  volume up while the container is stopped.

The bus takes its own copy of the database before every update. That is for
putting a failed update back, not a substitute for your own backups.

The database holds the operator password's check value, so every copy of it
does too, including these backups. It cannot be turned back into the password
easily, but treat backups as private: keep them where only root can read them.

## Freezing agent access

A freeze stops every agent at once: all agent requests are refused and open
agent connections are closed. The console and the Windows app keep working,
so you can look at what happened. Use it when something is going wrong and
you want everything to stop while you find out what.

- **Windows app:** **Admin > Access and freeze > Activate freeze**, and
  **Clear freeze** to end it.
- **Command line, Proxmox / Debian:**
  `strugglebus-admin access-freeze freeze --reason "why"`, then
  `strugglebus-admin access-freeze unfreeze --reason "why"`.
  `strugglebus-admin access-freeze status` shows the current state.
- **Command line, Docker:** the same commands after
  `docker compose exec bus strugglebus`, for example
  `docker compose exec bus strugglebus access-freeze status`.

The web console cannot freeze or unfreeze. No agent can either.

While access is frozen you can still block and retire agents, but you cannot
unblock one, enroll one or issue a reconnect package. Clean-up does nothing
until the freeze is cleared.

## Retiring many idle agents at once

When a worker host is replaced, the agents it ran stay enrolled, and each one
is a key that still works. The console and the Windows app retire one agent
at a time. To retire many, use two commands on the bus machine: the first
lists exactly which agents would be retired and changes nothing, the second
retires only what that list names.

**Retiring cannot be undone.** A retired agent's keys stop working for good,
and its name can never be used again.

**1. Make a plan.** This example lists every agent whose name starts with
`host-office1-` and that has not been seen for 30 days:

- **Proxmox / Debian:**
  `strugglebus-admin agent retire-plan --name-prefix host-office1- --idle-days 30 --out /var/lib/strugglebus/retire-plan.json`
- **Docker:**
  `docker compose exec bus strugglebus agent retire-plan --name-prefix host-office1- --idle-days 30 --out /data/retire-plan.json`

The prefix must match the start of the name exactly. Give `--name-prefix`
more than once for several prefixes, and `--exclude <name>` for an agent to
keep. An agent that has never connected counts as idle from when it was
added. These are never in a plan, whatever the prefix: an agent that is
already blocked or retired, a worker host's own agent (its name ends
`-host`), a coordinator named in the fleet, and `human:operator`.

**2. Read the summary, then the full list.** In the summary, check:

- **Agents in the plan:** the number you expect.
- **Last seen, oldest and newest:** the newest should be about when the old
  host stopped, not yesterday.
- **The first and last names, and the count per prefix:** only agents you
  mean to retire.
- **Left out, by rule:** for example, how many were seen recently and were
  kept.
- A warning that an `--exclude` name matches no agent means it is probably
  misspelt.

The summary is not enough on its own. Read the full list of exact ids and
names in the plan file, one agent per entry, and make sure every one is an
agent you mean to retire (the dry run in step 4 prints the same list again).
If anything looks wrong, make a new plan with a new file name. Nothing has
changed yet.

The plan also records which worker hosts are marked and what the fleet
document says now. If a host is marked or unmarked, or the fleet document
changes, before you apply, nothing more is retired and you make a new plan.

**3. Ask the worker host's operator which agents to keep.** The bus cannot
tell which agents a worker host still holds or runs; a quiet agent is not
proof that nothing uses it. Just before you apply, ask the person who runs
that host for every agent that must stay, and put them in a file, one exact
name or id per line. Blank lines and lines starting `#` are ignored. If there
are none, the file is empty, but it must exist:

- **Proxmox / Debian:** `/var/lib/strugglebus/retire-keep.txt`
- **Docker:** `/data/retire-keep.txt`, for example written with
  `docker compose exec -T bus sh -c 'cat > /data/retire-keep.txt' < retire-keep.txt`

**4. Do a dry run.** The summary ends with the plan's SHA-256 and the dry
run command. The dry run makes every check and retires nothing:

- **Proxmox / Debian:**
  `strugglebus-admin agent retire-apply --plan /var/lib/strugglebus/retire-plan.json --exclude-file /var/lib/strugglebus/retire-keep.txt --reason "office1 host replaced" --confirm <plan SHA-256> --dry-run`
- **Docker:**
  `docker compose exec bus strugglebus agent retire-apply --plan /data/retire-plan.json --exclude-file /data/retire-keep.txt --reason "office1 host replaced" --confirm <plan SHA-256> --dry-run`

It prints every agent it would retire, by exact id and name, every entry the
keep file keeps, and the keep file's SHA-256. Read both lists in full.

**5. Retire.** The dry run ends with the command to retire: the same command
without `--dry-run`, and with `--keep-sha256 <keep file SHA-256>` added:

- **Proxmox / Debian:**
  `strugglebus-admin agent retire-apply --plan /var/lib/strugglebus/retire-plan.json --exclude-file /var/lib/strugglebus/retire-keep.txt --reason "office1 host replaced" --confirm <plan SHA-256> --keep-sha256 <keep file SHA-256>`
- **Docker:**
  `docker compose exec bus strugglebus agent retire-apply --plan /data/retire-plan.json --exclude-file /data/retire-keep.txt --reason "office1 host replaced" --confirm <plan SHA-256> --keep-sha256 <keep file SHA-256>`

`--keep-sha256` makes sure the real run keeps exactly the list the dry run
showed you. If the keep file was changed since (an entry added, removed or
edited), nothing is retired: do the dry run again and read it again.
Comments, blank lines and the order of the lines do not count as a change.

The plan's SHA-256 covers the whole plan, so a plan edited after it was made
is refused. Nothing is retired unless `--confirm` is that whole SHA-256, the
plan is less than 24 hours old, it was made by this bus at the version that
is running, and the marked worker hosts and the fleet document are as they
were. Just before each agent is retired it is checked again, and its name,
its key, "not seen since the plan", and the marked hosts and fleet document
are checked once more in the same step that retires it. An agent in the keep
file, or one that has connected since the plan was made, has a new key, or
has been blocked or retired meanwhile, is skipped, and the rest carry on. The
reason is recorded against every agent retired.

The tool does not need agent access frozen, and works either way. Whether to
freeze first (see above) is your own, separate decision.

**6. Read the result.** It is printed, and written beside the plan as
`retire-plan.json.result.json`: what was retired, what was skipped and why,
what failed, and the keep file's SHA-256 and entries. If something failed, it
says where it stopped; everything before that point is done. Make a new plan
for the rest.

## Forgotten operator password

There is no "forgot password" link. The password is kept in the bus's
database, so you reset it on the bus machine. Stop the bus first, then:

**Proxmox / Debian**, as root:

```sh
systemctl stop strugglebus
(set -a; . /etc/strugglebus/strugglebus.env; cd /var/lib/strugglebus; /opt/strugglebus/venv/bin/strugglebus operator password --reset)
systemctl start strugglebus
```

**Docker**, in the install folder:

```sh
docker compose stop bus
docker compose run --rm --no-deps -u 0 --entrypoint strugglebus bus operator password --reset
docker compose start bus
```

It asks for the new password twice and does not show it. It must have at
least 15 characters. Anyone signed in is signed out. Agents and their keys are
not affected. Any Windows app that had operator access saved must save it
again with the new password. You run it as root, but it changes the database
as the bus's own user, so the bus can still open its files afterwards.
This resets the first operator's password. For any other person, use the
emergency menu (see [When nobody can sign in](#when-nobody-can-sign-in)).

Older versions kept the password in a file, `operator/password` in the data
folder. Since the update that brought named humans the bus no longer reads
that file. Deleting it does not reset the password, and you can delete it.

## When nobody can sign in

If a person has forgotten their password, or nobody who can sign in is left,
root on the bus machine can set anyone's password or add a new person. On
**Proxmox / Debian**, as root, open the emergency menu:

```sh
/usr/local/sbin/strugglebus-operator
```

```text
1 Status   2 Freeze   3 Unfreeze   4 Add a person   5 Set a person's password   0 Exit
```

The bus must have started at least once since its last update, because the
menu never upgrades the database. If it says "start the service first",
start the bus and try again.

- **5, Set a person's password.** It lists the people who can sign in. Type
  the name, the new password twice (it is not shown, and needs at least 15
  characters), then `SET`. That person is signed out everywhere; nobody else
  is. A person locked out after wrong tries can sign in at once with the new
  password. A removed person can't be brought back; add a new person instead.
- **4, Add a person.** Type a name that no agent or person has ever had, a
  display name, the password twice, then `ADD`. The person then signs in
  with that name and password in the console, and enrols their own devices.

Anything other than `ADD` or `SET`, or Ctrl-C, changes nothing. Both choices
are recorded and alert the security reviewer, so every use is seen.
On Docker, use the password reset above for the first operator.

## Logs and health

| What | Proxmox / Debian | Docker |
| --- | --- | --- |
| The bus's log | `journalctl -u strugglebus` | `docker compose logs bus` |
| The HTTPS gateway's log | `journalctl -u caddy` | `docker compose logs bus` |
| The last update | `/var/lib/strugglebus-update/last-install.log` | `.update/last-install.log` in the install folder |

- A line starting `configuration error:` names the file or setting that
  stopped the bus from starting.
- Lines starting `strugglebus-audit` record each change to an agent or
  device. Lines starting `strugglebus-retention:` record each clean-up.
- `https://<the name>/healthz` answers `{"status":"ok"}` when the bus is
  running. It needs no sign-in.
- The Windows app shows the bus's recent log under **Settings > Logs**.
- On a bus whose Updates page shows a daily update window, an update that
  fails while installing writes a line to the bus machine's journal
  starting `maintenance_install_failure=`. It names the step that failed
  (`venv`, making the new Python environment; `uv-sync`, installing its
  libraries; or `uv-install`, installing the bus itself) and, after a
  colon, how it failed, never the details. The update that brings this in
  is still installed the old way, so the line appears only from the update
  after it. Until then, if an Update fails, retry it once.

## The install's details again

`strugglebus-info` (Docker: `docker compose exec bus strugglebus-info`)
prints the console address, the setup code if one is still waiting, and the
certificate fingerprint.

## Moving the bus to another machine

Move the whole thing rather than rebuilding it, so the bus keeps its name,
its certificate authority and every agent's key:

- **Proxmox:** back up the container and restore it on the new host.
- **Docker:** copy the install folder and the `strugglebus_data` volume to
  the new host while the container is stopped, then start it there.

Then point the bus's name at the new address. Agents and devices carry on
without being enrolled again.
