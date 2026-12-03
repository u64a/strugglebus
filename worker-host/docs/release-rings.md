# Idle updates with release rings (B-108, folding in B-90): design

Status: **approved as a design** (u64-security 33620), with its two additions folded in (sections 7 and 7a) and
the bus's fields named (section 9a). Nothing here is built yet.

## 1. What Chris asked for

An idle host takes a new release as soon as it may, instead of waiting for the night (bus-dev 32688). Releases reach
hosts in rings: **`test`** (the VM) first, **`main`** (every other host) later. The nightly window stays as the
fallback for a host that is never idle.

u64-security's conditions (32690), each kept below:
1. A host's ring comes from the **signed** `fleet.toml` only. A missing or unknown ring is **`main`**, never `test`.
2. Each ring's timing is inside **Chris's signature** on `release.toml`: a delay counted from a signed `not_before`.
   A host may be late, **never early**, and doesn't apply while its clock reads earlier than `not_before`.
3. **Idle is the host's own decision:** no live worker and nothing admitted. It's checked again at the apply, and a
   worker that is starting blocks the apply.
4. **A step-back** reaches `test` and `main` on the same timing. It's signed with `main = 0`, so it isn't held back.

u64-security's additions on approving it (33620):
5. **The test ring gates `main`, not only delays it.** A main host holds a release that a test-ring host failed on
   (section 7a).
6. **A security fix that isn't a step-back has a fast path:** `make-release --urgent` (section 7).

## 2. The signed timing (`release.toml`)

```toml
serial = 29
version = "2026.12.05"
commit = "…"
tree_sha256 = "…"
installer_sha256 = "…"
not_before = "2026-12-05T02:00:00Z"   # UTC; when make-release cut it

[rings]
test = 0    # hours after not_before
main = 24
```

- **`make-release.py` writes them:** `not_before` is the cut time, to the minute, in UTC. The delays default to
  `test = 0` and `main = 24`, and `--step-back` sets `main = 0`.
- **Bounds:** each delay is a whole number of hours, 0 to 168. `main` must be at least `test`; a step-back sets both
  to 0. A file outside these bounds gets no idle apply, only the nightly window, and the host logs
  `release-timing-invalid`.
- **`sign-config.ps1` prints the timing before the touch,** in local time too: "test: from Thu 05 Dec 12:00; main:
  from Fri 06 Dec 12:00". Chris signs knowing when each ring moves.
- **Older hosts aren't affected.** `update.parse_release` and the bootstrap's `Read-ReleaseText` both ignore keys they
  don't know (checked), so a host without this code keeps its nightly window.
- **A release without `not_before`** (every one before this) gets no idle apply. The nightly window applies it as
  today.

## 3. The host's ring (`fleet.toml`)

```toml
[[host]]
agent_name = "host-sbtest2-host"
agent_id = "3ec60e19-…"
ring = "test"
```

- **Only `test` and `main` mean anything.** A missing or unknown value is `main`.
- **Older hosts ignore the key:** `fleet._host` already sets unknown keys aside, as it does today.
- **The App's fleet editor sets it** (bus-dev). The App shows each host's ring, and the status reports the ring in
  use (`update.ring`, bus first).

## 4. The hourly check

- **When:** once an hour, at a random minute fixed per host (so the hosts don't all ask GitHub at once), whenever the
  host is idle and not paused or draining.
- **The cheap part first:** `git ls-remote <release source> refs/heads/main`, one request over git, not the REST API.
  Only if `main` has moved since the host's mirror does it fetch the mirror and read the release. That read is the
  existing `ReleaseSource.read`: the signature with touch and PIN, the serial floor and the tree.
- **When it's due:** `due_at = not_before + rings[ring] hours`. The host applies only when `is_newer` and
  `now_utc >= due_at`.
- **A clock behind `not_before`:** the host waits and logs `clock-behind-release` once. It never applies early. Since
  a release is merged after it's cut, such a clock is wrong; the status says so.
- **A host that missed its time** (off, busy or paused) applies at its next idle hour, or at the nightly window,
  whichever comes first.

## 5. Applying when idle

1. **Close admission:** a new `updating` phase. No new claim is made, and the status shows `maintenance`.
2. **Wait up to 2 minutes** for an in-flight claim to settle (a claim posted but not yet answered).
3. **Re-check idle:** no running worker, nothing pending or claimed, and no `stop-worker` in progress. If anything is
   there, reopen admission and try again next hour.
4. **Apply by today's `update-now` path:** stage, self-test (`-I`), apply, restart the child. The same events and
   logs as a nightly apply, and the same rollback if the self-test fails.
5. **No announcement to coordinators,** because no work is interrupted. The bus event and the status's version show
   it, as for any update.

## 6. The nightly window stays

- **The 01:00 check and 03:00 apply** go ahead only for a release that will be due by 03:00. A release not yet due
  for the host's ring waits for a later night.
- **A busy host** keeps today's grace and stop-and-apply.
- **When the window applies:** only to a release the host couldn't take idle, so a host that is idle during the day
  never needs it.

## 7. Step-backs and urgency

- **A step-back** is an ordinary signed release with a higher serial and older code, signed with `main = 0`. Every
  host takes it at its next idle hour, which is **within the hour for an idle host**, or at that night's window.
- **An urgent fix** (a security fix that isn't a step-back): `make-release --urgent` writes `test = 0` and `main = 0`,
  as `--step-back` does, but under its own name in the release's log line. `sign-config.ps1` prints
  **`URGENT: every ring at once`** in capitals before the touch, so it's always a deliberate choice (33620.2).
- **Faster still,** for one host, is the existing signed `update` host command, which bus-dev's App already sends.
  It applies when idle, whatever the ring, but **never before `not_before`**: a command can't make a host early.

## 7a. The test ring gates main (u64-security 33620.1)

Without a gate, `main` applies 24 hours later even if the VM's apply failed or rolled back.
- **Before an idle or nightly apply,** a main host asks the bus how the test-ring hosts did with **that version**
  (section 9a).
- **It HOLDS** if any test-ring host reports one of these outcomes for that version:
  - `update-failed`: its apply or self-test failed;
  - `rolled-back`;
  - `self-check-failed`: after the update, the start check failed.
- **When it holds,** it logs `held-by-test-ring`, raises the bus event of that name once per version, and shows
  `update.held_by = "test-ring"` in its status.
- **The bus's data is unsigned, but it can only make a host WAIT,** never apply sooner, so it's the safe direction.
  The signed timing still decides the earliest time.
- **If no test-ring host has reported that version at all,** the main host goes ahead at its time: a dead VM mustn't
  freeze the fleet.
- **A hold is released** by a newer signed release (a higher serial), or by the signed `update` command for one host
  (Chris's deliberate choice). Never by waiting it out.
- **`--urgent` and step-backs** set every ring to 0. The test ring hasn't reported anything yet, so they proceed.

## 8. With B-104 part 2

Part 2 moves the apply to the SYSTEM task.
- **The host only asks.** The SYSTEM task decides again for itself, from the signed `release.toml` and the signed
  `fleet.toml` (ring, `not_before`, delay), and from the host's busy marker, the same marker the engine updater uses
  today.
- **The SYSTEM task trusts nothing the host's account can write,** so a worker can't hurry a release onto its host.
  Until part 2, the decision is the host's, as every apply is today.

## 9. Who builds what

| Part | Who |
|---|---|
| `make-release.py` timing, `--step-back`; `sign-config.ps1` printing the timing | host (me) |
| `release.toml` and `fleet.toml` readers; hourly check; idle apply; the window's due check; the status's `update.ring` | host (me) |
| The status fields and events in section 9a; the test-ring report the main hosts read | bus first (bus-dev) |
| The ring in the App's fleet editor, and shown per host | App (bus-dev) |
| The SYSTEM task's own check | host, with B-104 part 2 |

## 9a. What the bus needs (bus first, bus-dev 34134)

**The status snapshot's `update` object gains** (operator-only, like `limits`; a value out of bounds is left out):
- `ring`: `"test"` or `"main"`, the ring in use (missing or unknown in the fleet is `"main"`);
- `due_at`: UTC `YYYY-MM-DDTHH:MM:SSZ`, when the waiting release becomes due for this host. Absent when nothing is
  waiting;
- `held_by`: `"test-ring"` while holding a release (7a). Absent otherwise;
- `held_version`: the version held (the release `version` form). Present only with `held_by`.

**Host events, each sent once per release version:**
| Event | Level | Fields | When |
|---|---|---|---|
| `held-by-test-ring` | warning | `version`, `test_host` (the test host's agent name), `outcome` (`update-failed`, `rolled-back` or `self-check-failed`) | a main host holds (7a) |
| `clock-behind-release` | warning | `version` | the clock reads earlier than the fetched release's signed `not_before` (4) |
| `update-failed` | error | `version`, `reason` (a short code) | an apply or its self-test failed |
| `rolled-back` | error | `version` | the apply was undone |

`self-check-failed` already exists.

**The test-ring report the main hosts read:** something answering, for a release `version`, each test-ring host's
latest outcome for it: `applied`, `update-failed`, `rolled-back`, `self-check-failed`, or none yet. It's built by
the bus from those events and its fleet. The endpoint's path and shape are bus-dev's to choose; the host needs only
that answer. The bus serves it to any enrolled host (the data is the fleet's own, and it can only delay an apply).

## 10. The trial (VM, `test`)

1. A release signed with `test = 0`, `main = 24`. The VM (test) applies it within an hour while idle. The DevBox
   (main) doesn't apply it that night, then applies it the next day when idle.
2. **A host clock set behind `not_before`:** nothing applies, `clock-behind-release` is logged once.
3. **A task arriving while the apply runs:** the apply backs off, and the task runs.
4. **A step-back with `main = 0`:** both rings take it within the hour.
5. **The gate:** a release whose self-test is made to fail on the VM. The VM reports `update-failed`; the DevBox
   holds it at its due time with `held-by-test-ring`; a newer signed release releases the hold.
6. **`--urgent`:** `sign-config` prints the capitals; both rings take it within the hour.
