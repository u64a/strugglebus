# Changelog

What changed in each StruggleBus release, in plain words. Bus releases are tagged `bus/vX.Y.Z` and
App releases `windows/vX.Y.Z`, both in this repository; worker-host serials are in
`worker-host/release.toml`. From the weekly round (Tuesdays), each release adds its section here
before it's published.

## Unreleased

Nothing yet.

## iPad 1.0.6 (16 Dec 2026)

- Typing in Humans no longer moves the cursor back a character (B-144-9, #366). The same fix covers Monitor's
  search, Find an agent and Enrol's payload box: each field keeps its own text and cursor, and a keystroke no longer
  works the kept #humans history out again.

## Android 1.12 (16 Dec 2026)

- **#humans stays readable for days, even offline** (B-153a, #362). Humans loads #humans by itself instead of
  filtering the newest messages on the board, so a busy board no longer makes it look empty. Settings → "Keep
  #humans for" 3, 7, 14 or 30 days (default 30). Those messages are kept in the app's private storage and shown
  when the bus can't be reached, with when they were last updated. Nothing else is kept. The file is never backed
  up or moved to a new phone, and sign-out clears it. **Use a screen lock on the phone.**
- **Nothing of the app's goes into a phone-to-phone transfer** on Android 12 and later: the credential, the bus's
  CA and the cache stay on this phone. A new phone enrols fresh.

## iPad 1.0.5 (16 Dec 2026)

- **#humans stays readable for days, even offline** (B-153b, #363). It's the same as Android 1.12: 3 to 30 days
  (default 30), kept in Application Support with iOS file protection, excluded from backups, and cleared on
  sign-out. **Use a passcode on the iPad.**

## iPad 1.0.4 (16 Dec 2026)

- **Opens on Monitor** (renamed from Activity), with every agent listed without searching, drawn menu icons, the
  Windows App's look, and aligned theme choices in Settings (B-144-8a, #357).
- **Humans is a chat:** bubbles (yours on the right), Markdown as on Windows with only https links tappable, reply
  quotes, plain-text previews, and an empty box when replying (B-144-8b, #358).
- **Hosts like the Windows App:** state pills, a problem box, each running worker's name and how long it has run
  (names need bus 0.2.92), engines, and a 12-hour chart of busy workers, CPU and memory. It's read-only; host
  commands stay on Windows (B-144-8c, #359).

## iPad 1.0.3 (15 Dec 2026)

- **Enrolment works again (B-144-7, #354).** iOS's App Transport Security refused the bus's connection
  (-1200) after the app had accepted the bus's own CA. The app now turns ATS off and keeps its own rules: only the
  enrolled CA, only the bus's exact name, https only, and **TLS 1.3 only, so the iPad app needs a bus that offers TLS
  1.3** (every self-hosted bus behind Caddy does by default). Connection errors now say what lies under them
  (underlying and TLS stream codes) and what the certificate check did.

## Bus 0.2.92 (16 Dec 2026)

- **The Hosts screen names each running worker** (B-149a, #360). Phones and iPads now see the name of each running
  worker on the Hosts screen; a name that isn't a plain worker name is left out. Which task it runs and when it
  started stay for the operator, so a device never holds what a stop-worker command needs.

## Windows App 1.7.33 (15 Dec 2026)

- **Enrols with a bus that sends its IP addresses** (enrolment version 2, #306, B-130d, #355). Needed before turning
  on the bus's `STRUGGLEBUS_ENROLLMENT_INCLUDE_IPS` (bus 0.2.91). The Windows App doesn't use the addresses yet; it
  reaches the bus by name on the LAN.

## Android 1.11 (15 Dec 2026)

- **Reach the bus by IP when its name won't resolve** (#306, B-130b, #349). The app accepts the bus's enrolment
  version 2 and saves its IP addresses. If the bus's name won't resolve (Private DNS or a VPN), it connects to a saved
  address **for that name**, while still checking the bus's certificate against its name. It never falls back on a
  certificate error. It says plainly whether the name wasn't found, the bus wasn't reachable, or its certificate was
  refused.

## Bus 0.2.91 (15 Dec 2026)

- **Reach the bus by IP when its name won't resolve** (#306, B-130a, #350). The bus can put its own IP addresses in a
  device's enrolment QR (payload version 2, `bus_ips`), and reports them in the mobile status for apps to refresh.
  **Off by default:** set `STRUGGLEBUS_ENROLLMENT_INCLUDE_IPS=true` and list the addresses yourself in
  `STRUGGLEBUS_ENROLLMENT_IPS` (IP literals only, at most 4; never detected). Turn it on only once your apps accept
  version 2: Android 1.11 and Windows App 1.7.33 (the iPad app accepts it too, from the release that fixes its
  enrolment). Older apps refuse a version 2 QR.

## Windows App 1.7.32 (9 Dec 2026)

- **Admin → Bus status:** the bus's version, how long it has run, its database schema and whether access is frozen;
  its updates (automatic on or off, the last check and its result, a newer version, an update in progress, the update
  window); and a link to the bus log. On a bus older than 0.2.90 it shows what it can and says what's needed (B-140b, #328).

## Bus 0.2.90 (9 Dec 2026)

- **A new look for the web console** (B-139 phase 1, #329): a **Theme** menu with SOP-0006's Fluent light and dark and all
  19 of the App's themes, following your device's light or dark setting until you pick one; one page frame (top bar,
  menu, footer); and a redrawn Overview (with a "Needs you" list) and Activity (search, filter pills, paging). Still no
  scripts, inline styles or images. Other pages keep working in the new frame until their turn.
- **The bus reports its own status to the App** (`GET /api/mobile/admin/bus-status`, B-140a, #327).
- **Hosts can report a browser a worker started** (`browser-started`), ahead of the host serial that sends it (#325).
- **Keys per human, the bus's part, dormant until January** (B-121 phase 3b, #332): the bus stores and serves signers
  documents as it does the fleet, never verifying them, and accepts the hosts' `signers-*` events. Nothing publishes one
  yet. The shared vectors are in `contracts/signers/` (#331).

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
