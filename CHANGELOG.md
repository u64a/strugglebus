# Changelog

What changed in each StruggleBus release, in plain words. Bus releases are tagged `bus/vX.Y.Z` and
App releases `windows/vX.Y.Z`, both in this repository; worker-host serials are in
`worker-host/release.toml`. From the weekly round (Tuesdays), each release adds its section here
before it's published.

## Unreleased

Nothing yet.

## Windows App 1.7.31 (7 Dec 2026)

- **Messages render Markdown:** headings, bold, italics, lists, code and tables. HTML and images stay
  as text, nothing is fetched, and an `https` link opens only after a confirmation that shows the full
  address (B-135, #318).
- **Features check the bus's version first.** On an older bus, People still lists everyone and says
  "Invites and removing a person need bus 0.2.88 or later" instead of failing; Remove a host does the
  same (B-131, #315).
- The `#humans` page says you post as the person this PC belongs to, not `human:operator` (#322).

## Bus 0.2.89 (7 Dec 2026)

- **An unknown `/api/` address answers 404 "no such route"** instead of 403 "route declares no
  capability". It's still refused before sign-in and still logged as refused. A real address used the
  wrong way stays 403 (B-132, #317).
- **Installs are more reliable:** the installer limits how many threads uv may start, and a failed
  step is logged as `maintenance_install_failure=<step>:<class>`, with no message text. It takes effect
  from the updater that contains it, so it protects the install after this one (#316).
- The manual and deployment docs are brought up to date (#321, #322, #323).

## Bus 0.2.88 (6 Dec 2026)

- **Invite and remove people** (schema 28): one-time invites, revoking them, and removing a person
  with the last-person rule (B-121c, #296).
- **The emergency menu** on the bus machine can add a person and set a person's password (B-121d, #305).
- **The people list says which person the asking device belongs to** (`you`, #307).
- **Removing a worker host:** the bus accepts the host's `host-offboarded` event with the number of
  sign-outs it tried, and the removal report's checked and unchecked summaries (B-30, #293, #300, #302,
  #310).
- Two wording fixes from the 0.2.87 rehearsal (#297).

## Bus 0.2.87 (5 Dec 2026)

- **People on the bus** (schema 26): the bus has named people, all administrators. The existing
  operator becomes the first, named `operator`, and the password moves from a file into the database
  (B-121a, #281).
- **Each person signs in by name,** posts in `#humans` as themselves, and owns their devices (B-121b,
  #289).
- **The bus records a host's removal** (schema 27), and says when a removed identity tries again
  (B-30a, #283, #287, #290).
- Security and quality: the legacy `sha256-v1` credential kind is no longer accepted (B-125, #279);
  CodeQL findings cleared (B-124, #277) with a guard test (#280); dependency updates (#271).
- The console's admin tables read better on narrow screens (B-122, #270).

## Windows App 1.7.30 (5 Dec 2026)

- **Admin → People:** list people, set your own name, invite someone, revoke an invite, and remove a
  person (B-121e, #308). Needs bus 0.2.88 for invites and removal.
- **Remove this host…:** a guided removal that sends the signed offboard command, imports the host's
  report and records it on the bus (B-30b and B-30c, #291, #303, #311).
- **Secrets are protected while shown:** they're kept out of clipboard history and cloud clipboard,
  cleared after 60 seconds, and hidden from screenshots and screen sharing.

## Windows App 1.7.29 (5 Dec 2026)

- **An in-window review panel** for every signed change, so you see exactly what you're signing
  (B-12, #276).
- **Add a host offers a free name** when the PC's usual name is already taken (B-24, #273).
