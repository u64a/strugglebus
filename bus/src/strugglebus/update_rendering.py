"""Escaped views for the prepare-only operator update workflow."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from html import escape
from typing import TYPE_CHECKING

from strugglebus import __version__
from strugglebus.operator_lifecycle_rendering import disclosure, facts, hidden, panel
from strugglebus.maintenance_types import (
    DEFAULT_TIMEZONE, MaintenanceAttempt, MaintenanceCapabilities, MaintenancePolicy,
    MaintenanceStatus, _zone, zone_names,
)
from strugglebus.update_types import (
    ERROR_MESSAGES, UPDATE_REPOSITORY, UpdateCandidate, UpdateObservation, UpdateStatus,
)

if TYPE_CHECKING:
    from strugglebus.operator_updates import UpdateReview

ROOT = "/operator/updates"
BOUNDARY = (
    "Prepared means verified release files only. Nothing is installed or executed; "
    "the running application, database and freeze state are unchanged. "
    "A later deployment requires separate approval and live safety checks."
)


def _time(value: int | None) -> str:
    if value is None:
        return "Not recorded"
    if value > 253402300799:
        return f"{value} UTC epoch seconds"
    return (datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=value)).isoformat()


def navigation() -> str:
    return f'<p class="section-gap"><a href="{ROOT}">Update overview</a> &middot; <a href="/system">Administration</a></p>'


def refresh(path: str) -> str:
    return f'<p><a class="button secondary" href="{escape(path, quote=True)}">Refresh status</a></p>'


def disabled() -> str:
    return panel(
        "Update preparation is disabled",
        "<p>This bus is not set up to fetch releases from this page. Whoever runs the "
        "server turns that on as a separate, approved setup step.</p>",
        description=BOUNDARY,
    )


def maintenance_disabled() -> str:
    return panel(
        "Self-installation is disabled",
        "<p>This bus is not set up to install releases itself. Finding and fetching a "
        "release never installs, activates or schedules it.</p>",
    )


def _what_went_wrong(messages: dict[str, str], code: str | None) -> dict[str, str]:
    """A failure code in plain words, as one more row; nothing when there was no failure."""
    if code is None or code not in messages:
        return {}
    return {"What went wrong": messages[code]}


def maintenance_failure(code: str) -> str:
    message = MAINTENANCE_MESSAGES.get(code, f"The maintenance supervisor refused this operation ({code}).")
    return panel("Maintenance unavailable", f'<p role="alert">{escape(message)}</p>')


MAINTENANCE_MESSAGES = {
        "unavailable": "The root-owned maintenance supervisor is unavailable.",
        "unknown_outcome": (
            "The maintenance supervisor received the request, but its result could not "
            "be confirmed. Inspect current status before retrying."
        ),
        "busy": "A maintenance operation is already active.",
        "conflict": "The requested maintenance operation conflicts with current state.",
        "paused": "Automatic maintenance is paused. Manual updates remain available.",
        "outside_window": "The automatic request is outside its configured maintenance window.",
        "no_candidate": "No eligible newer release is available.",
        "updater_unavailable": (
            "The check for a release did not finish. The update worker's recorded operation, "
            "higher on this page, says why."
        ),
        "preparation_failed": "The release could not be independently prepared and verified.",
        "installation_failed": (
            "Installation failed. The supervisor stopped and preserved recovery evidence."
        ),
        "state_corrupt": "Maintenance state is corrupt or unsupported. Protected recovery is required.",
        "forbidden": "The maintenance supervisor refused the caller identity.",
        "rollback_unreadable": (
            "The time zone was not changed, because a rollback could not read the new zone: "
            "the version this bus would go back to if an update failed is older than 0.2.79, "
            "or the bus cannot show which version that is. Going back to Brisbane is always allowed."
        ),
}


def _today_used(value: MaintenanceStatus, now: datetime) -> bool:
    """Whether today's window, in the policy's zone, has already been used."""
    return value.last_window is not None and value.last_window == value.policy.window(now)[2]


def _last_automatic(value: MaintenanceStatus) -> int | None:
    attempt = value.attempt
    return None if attempt is None or attempt.mode != "automatic" else attempt.started_at


def next_automatic(value: MaintenanceStatus, now: datetime) -> int:
    """When the next window an automatic update could start in opens."""
    return value.policy.next_attempt(now, value.last_window, _last_automatic(value))


def _zoned(value: int, key: str) -> str:
    moment = datetime.fromtimestamp(value, _zone(key))
    return f"{moment:%H:%M} on {moment.day} {moment:%b %Y}"


def _utc(value: int) -> str:
    moment = datetime.fromtimestamp(value, UTC)
    return f"{moment:%H:%M} on {moment.day} {moment:%b %Y}"


def _policy_facts(value: MaintenanceStatus) -> str:
    policy = value.policy
    used = (
        {"Today's window": "Used. The next automatic update waits for the next day's window."}
        if _today_used(value, datetime.now(UTC)) else {}
    )
    return facts({
        "Automatic updates": "Enabled" if policy.enabled else "Paused",
        "Daily window": f"{policy.hour:02d}:{policy.minute:02d} {policy.timezone}",
        "Window length": f"{policy.window_minutes} minutes",
        "Advance notice": f"{policy.notice_seconds // 60} minutes in #announce",
        "Next window": f"{_day(value.next_window)} (Brisbane time)",
        **used,
        "Current application version": value.current_version,
    }) + (
        "<p>At most one automatic update is tried in each daily window. If one fails, "
        "the bus waits for the next window and keeps what is needed to recover.</p>"
    )


def _attempt_facts(attempt: MaintenanceAttempt) -> str:
    return facts({
        "Operation ID": attempt.operation_id,
        "Mode": attempt.mode,
        "Phase": attempt.phase,
        "Deciding identity": attempt.actor_id,
        "Candidate version": attempt.candidate_version or "None",
        "Started": _time(attempt.started_at),
        "Finished": _time(attempt.finished_at),
        "Failure code": attempt.error or "None",
        **_what_went_wrong(MAINTENANCE_MESSAGES, attempt.error),
    })


def maintenance_status(value: MaintenanceStatus) -> str:
    """The supervisor's next window and record of the last attempt, for the technical fold.

    The schedule is shown in words with the schedule form instead.
    """
    schedule = panel("Maintenance schedule", facts({"Next window": _time(value.next_window)}))
    if value.attempt is None:
        return schedule
    return schedule + panel("Last maintenance attempt", _attempt_facts(value.attempt))


def _password(identifier: str) -> str:
    return (
        f'<div class="field"><label for="{identifier}">Operator password</label>'
        f'<input id="{identifier}" name="password" type="password" '
        'autocomplete="current-password" maxlength="1024" required></div>'
    )


def maintenance_controls(
    value: MaintenanceStatus, csrf: str, zone: MaintenanceCapabilities | None = None,
) -> str:
    """The schedule, time zone and pause forms, each with its own password box, in their own fold."""
    policy = value.policy
    toggle = "false" if policy.enabled else "true"
    toggle_label = "Pause automatic updates" if policy.enabled else "Resume automatic updates"
    hour_label = (
        "Brisbane hour (0-23)" if policy.timezone == DEFAULT_TIMEZONE
        else f"Hour in {escape(policy.timezone)} (0-23)"
    )
    return disclosure(
        "Change the schedule or pause automatic updates",
        _policy_facts(value)
        + "<p>Every change asks for your operator password again. Pausing automatic "
        "updates does not stop you updating by hand.</p>"
        f'<form method="post" action="{ROOT}/maintenance/toggle" class="form-stack">'
        f'{hidden("csrf", csrf)}{hidden("enabled", toggle)}'
        + _password("maintenance-toggle-password")
        + f'<div class="form-actions"><button type="submit">{toggle_label}</button></div></form>'
        f'<form method="post" action="{ROOT}/maintenance/schedule" class="form-stack">'
        f'{hidden("csrf", csrf)}'
        f'<div class="field"><label for="maintenance-hour">{hour_label}</label>'
        f'<input id="maintenance-hour" name="hour" type="number" min="0" max="23" '
        f'value="{policy.hour}" required></div>'
        '<div class="field"><label for="maintenance-minute">Minute (0-59)</label>'
        f'<input id="maintenance-minute" name="minute" type="number" min="0" max="59" '
        f'value="{policy.minute}" required></div>'
        + _password("maintenance-schedule-password")
        + '<div class="form-actions"><button type="submit">Change daily window</button></div></form>'
        + timezone_control(policy.timezone, zone),
    )


TIMEZONE_PATH = ROOT + "/maintenance/timezone"


def _timezone_refusal(zone: MaintenanceCapabilities | None) -> str | None:
    """Why the time zone cannot be changed now, in plain words; nothing when it can."""
    if zone is None or not zone.reads_timezone:
        return (
            "The part of the bus that installs updates cannot use another time zone: it is "
            "older than 0.2.79, or this machine has no time zone data."
        )
    if not zone.accepts_timezone:
        return (
            "A rollback could not read the new zone. If an update failed, the bus would go "
            "back to a version older than 0.2.79, or it cannot show which version that is. "
            "This clears after the bus installs its next update by itself."
        )
    return None


def timezone_control(current: str, zone: MaintenanceCapabilities | None) -> str:
    """Choose the zone the daily window is in; shown first, then confirmed with the password."""
    shown = escape(current, quote=True)
    reason = _timezone_refusal(zone)
    if reason is not None:
        back = "" if current == DEFAULT_TIMEZONE else (
            f'<form method="get" action="{TIMEZONE_PATH}" class="form-stack">'
            f'{hidden("zone", DEFAULT_TIMEZONE)}'
            '<div class="form-actions"><button type="submit">Go back to Brisbane time</button></div></form>'
        )
        return (
            '<div class="field"><label for="maintenance-zone">Time zone</label>'
            f'<input id="maintenance-zone" value="{shown}" disabled></div>'
            f"<p>{escape(reason)}</p>" + back
        )
    options = "".join(f'<option value="{escape(key, quote=True)}">' for key in zone_names())
    return (
        f'<form method="get" action="{TIMEZONE_PATH}" class="form-stack">'
        '<div class="field"><label for="maintenance-zone">Time zone</label>'
        f'<input id="maintenance-zone" name="zone" list="maintenance-zones" value="{shown}" '
        'maxlength="64" autocomplete="off" required>'
        f'<datalist id="maintenance-zones">{options}</datalist></div>'
        "<p>Type to search, for example Sydney. You see when the next window would be "
        "before anything is saved.</p>"
        '<div class="form-actions"><button type="submit">Show the new window</button></div></form>'
    )


def _change_note(policy: MaintenancePolicy, used: str | None, now: datetime) -> str:
    """What the change does to the windows it touches, in plain words."""
    never = "Changing the zone never starts an update by itself.</p>"
    if used is None:
        return "<p>" + never
    zone = escape(policy.timezone)
    start, end, today = policy.window(now)
    if used == today and start <= now < end:
        return f"<p><strong>Today's window in {zone} has already begun, so it counts as used.</strong> " + never
    return (
        f"<p><strong>The window on {escape(used)} in {zone} would be on the same day as the last "
        "automatic update, so it counts as used.</strong> " + never
    )


def timezone_confirm(value: MaintenanceStatus, key: str, csrf: str, now: datetime) -> str:
    """The window the new zone implies, in that zone and in UTC, and the confirm form."""
    current = value.policy
    if key == current.timezone:
        return panel("Nothing to change", (
            f"<p>The daily window is already in {escape(key)}.</p>"
            f'<p><a href="{ROOT}">Back to Updates</a></p>'
        ))
    policy = replace(current, timezone=key)
    used = policy.used_by_change(now, _last_automatic(value), current.timezone)
    start = policy.next_attempt(now, used or value.last_window, _last_automatic(value))
    zone = escape(key)
    note = _change_note(policy, used, now)
    paused = "" if current.enabled else "<p>Automatic updates are paused, and stay paused.</p>"
    return panel("Check the new window", (
        f"<p>The daily window would be {current.hour:02d}:{current.minute:02d} in {zone}, "
        f"for {current.window_minutes} minutes, instead of in {escape(current.timezone)}.</p>"
        + facts({
            f"Next automatic window, {key} time": _zoned(start, key),
            "The same moment in UTC": _utc(start),
        })
        + note + paused
        + f'<form method="post" action="{TIMEZONE_PATH}" class="form-stack">'
        f'{hidden("csrf", csrf)}{hidden("zone", key)}'
        + _password("maintenance-zone-password")
        + f'<div class="form-actions"><button type="submit">Change the time zone to {zone}</button></div></form>'
        f'<p><a href="{ROOT}">Cancel</a></p>'
    ))


def timezone_changed(old: str, new: str) -> str:
    """The plain outcome of a change of zone."""
    if old == new:
        body = f"<p>The daily window was already in {escape(new)}. Nothing changed.</p>"
    else:
        body = (
            f"<p>The daily window is now in {escape(new)}, instead of {escape(old)}.</p>"
            "<p>The change did not start an update. If the new window had already begun "
            "today, today's window counts as used and the next automatic update waits for "
            "the next day's window.</p>"
        )
    return panel("Time zone changed", body + f'<p><a href="{ROOT}">Back to Updates</a></p>')


INSTALL_PATH = ROOT + "/maintenance/install"
PROGRESS_REFRESH_SECONDS = 10
_RUNNING = frozenset({"accepted", "running"})
_LOOK_FIRST = "Do not try again until whoever runs the bus machine has looked at it."
WHAT_TO_DO = {
    "busy": "Wait for that update to finish.",
    "no_candidate": "There is nothing to do.",
    "installation_failed": _LOOK_FIRST,
    "state_corrupt": _LOOK_FIRST,
    "paused": "",
    "outside_window": "You can still update by hand with Update now.",
}
_TRY_AGAIN = "Look at the Updates page, then try Update now again if you still want to update."


def progress_path(operation_id: str) -> str:
    return ROOT + "/maintenance/attempts/" + escape(operation_id, quote=True)


def _brisbane(value: int) -> datetime:
    return datetime.fromtimestamp(value, _zone(DEFAULT_TIMEZONE))


def _clock(value: int) -> str:
    return _brisbane(value).strftime("%H:%M")


def _day(value: int) -> str:
    moment = _brisbane(value)
    return f"{moment:%H:%M} on {moment.day} {moment:%b %Y}"


def failure_sentence(code: str) -> str:
    """What went wrong and what to do, with the code beside it."""
    message = MAINTENANCE_MESSAGES.get(code, "The update stopped for a reason the bus does not explain.")
    advice = WHAT_TO_DO.get(code, _TRY_AGAIN)
    words = " ".join(part for part in (message, advice) if part)
    return f"{escape(words)} (code: <code>{escape(code)}</code>)"


def _to(attempt: MaintenanceAttempt) -> str:
    version = attempt.candidate_version
    return f" to version {escape(version)}" if version else ""


def _attempt_sentence(attempt: MaintenanceAttempt) -> str:
    link = f'<a href="{progress_path(attempt.operation_id)}">'
    if attempt.phase in _RUNNING:
        return (
            f"<strong>An update{_to(attempt)} is under way.</strong> It started at "
            f"{_clock(attempt.started_at)} (Brisbane time). {link}See how it is going</a>."
        )
    finished = _day(attempt.finished_at or attempt.started_at)
    if attempt.phase == "failed":
        return (
            f"<strong>The last update{_to(attempt)}, at {finished} (Brisbane time), did not "
            f"finish.</strong> {failure_sentence(attempt.error or 'internal_error')} "
            f"{link}What happened</a>."
        )
    if attempt.candidate_version is None:
        return f"The last update, at {finished} (Brisbane time), found nothing newer to install."
    return f"The last update{_to(attempt)} finished at {finished} (Brisbane time). {link}How it went</a>."


def _newer_sentence(worker: UpdateStatus | None) -> str | None:
    if worker is None:
        return None
    observation = worker.observation
    if observation is None:
        return "It has not checked for a newer version yet."
    discovery = observation.discovery
    if discovery.candidate is not None:
        return f"<strong>Version {escape(discovery.candidate.version)} is available.</strong>"
    if discovery.blocked_version is not None:
        return (
            f"Version {escape(discovery.blocked_version)} has been published, but it did not "
            "pass its checks, so it will not be installed."
        )
    return (
        "It is up to date: no newer version was found when it last checked, at "
        f"{_day(observation.checked_at)} (Brisbane time)."
    )


def _automatic_sentence(maintenance: MaintenanceStatus | None, error: str | None) -> str:
    if error is not None:
        return f"The part of the bus that installs updates could not be reached. {failure_sentence(error)}"
    if maintenance is None:
        return "This bus is not set up to install updates by itself, so it has no Update now button."
    if not maintenance.policy.enabled:
        return "Automatic updates are paused. You can still update by hand with Update now."
    if _today_used(maintenance, datetime.now(UTC)):
        nxt = next_automatic(maintenance, datetime.now(UTC))
        return (
            "Automatic updates are on. Today's window is used, so the next automatic update "
            f"waits for the window at {_day(nxt)} (Brisbane time)."
        )
    return (
        "Automatic updates are on. The next window is at "
        f"{_day(maintenance.next_window)} (Brisbane time)."
    )


def _sentences(
    worker: UpdateStatus | None, maintenance: MaintenanceStatus | None, error: str | None,
) -> list[str]:
    attempt = maintenance.attempt if maintenance is not None else None
    said = [] if attempt is None else [_attempt_sentence(attempt)]
    urgent = attempt is not None and attempt.phase != "succeeded"
    newer = _newer_sentence(worker)
    return [
        *(said if urgent else []),
        f"This bus is on version {escape(__version__)}.",
        *([newer] if newer else []),
        _automatic_sentence(maintenance, error),
        *([] if urgent else said),
    ]


def summary(
    worker: UpdateStatus | None, maintenance: MaintenanceStatus | None, error: str | None,
) -> str:
    """Where the bus stands, in sentences, with anything under way or failed first."""
    if worker is None and maintenance is None and error is None:
        return panel("Where this bus stands", (
            f"<p>This bus is on version {escape(__version__)}.</p>"
            "<p>Updates are not set up on this bus. Whoever runs the server turns them "
            "on as a separate setup step.</p>"
        ))
    body = "".join(f"<p>{sentence}</p>" for sentence in _sentences(worker, maintenance, error))
    if maintenance is not None and (maintenance.attempt is None or maintenance.attempt.phase not in _RUNNING):
        body += f'<p><a class="button" href="{INSTALL_PATH}">Update now</a></p>'
    return panel("Where this bus stands", body)


def install_confirm(value: MaintenanceStatus, csrf: str) -> str:
    attempt = value.attempt
    if attempt is not None and attempt.phase in _RUNNING:
        return panel("Already under way", (
            "<p>An update is already under way. "
            f'<a href="{progress_path(attempt.operation_id)}">See how it is going</a>.</p>'
        ))
    minutes = value.policy.notice_seconds // 60
    return panel("What happens", (
        f"<p>The bus posts a notice in #announce, waits {minutes} minutes so people can "
        "finish what they are doing, then installs the newest release.</p>"
        "<p>While it installs, the bus stops for about a minute and then starts again "
        "on the new version.</p>"
        f'<form method="post" action="{INSTALL_PATH}" class="form-stack">'
        f'{hidden("csrf", csrf)}' + _password("maintenance-install-password")
        + '<div class="form-actions"><button type="submit">Update now</button></div></form>'
        f'<p><a href="{ROOT}">Cancel</a></p>'
    ))


def _current_step(attempt: MaintenanceAttempt, install_at: int, now: int) -> int:
    """Which of the five steps the attempt is on; 5 when all are done."""
    if attempt.phase == "succeeded":
        return 5
    if attempt.candidate_version is None:
        return 0
    if (attempt.finished_at or now) < install_at:
        return 2
    return 3


def _left(seconds: int) -> str:
    if seconds < 60:
        return "less than a minute"
    minutes = -(-seconds // 60)
    return f"about {minutes} minutes"


def _label(index: int, current: int, failed: bool) -> str:
    if index < current:
        return "Done"
    if index == current:
        return "Stopped here" if failed else "Now"
    return "Not done" if failed else "Next"


def _steps(attempt: MaintenanceAttempt, policy: MaintenancePolicy, now: int) -> str:
    install_at = attempt.started_at + policy.notice_seconds
    current = _current_step(attempt, install_at, now)
    wait = f"Wait {policy.notice_seconds // 60} minutes after the notice so people can finish."
    if current == 2 and attempt.phase in _RUNNING:
        wait += (
            f" Installing starts at {_clock(install_at)} at the earliest, "
            f"{_left(install_at - now)} from now."
        )
    steps = (
        "Find and check the newest release.",
        "Post the notice in #announce.",
        wait,
        "Install it. The bus stops for about a minute while it does.",
        f"Back on version {attempt.candidate_version or 'the new version'}.",
    )
    failed = attempt.phase == "failed"
    items = "".join(
        f"<li><strong>{_label(index, current, failed)}:</strong> {escape(text)}</li>"
        for index, text in enumerate(steps)
    )
    return f"<ol>{items}</ol>"


RESTART_NOTE = (
    f"<p>This page reloads itself every {PROGRESS_REFRESH_SECONDS} seconds until the "
    "update finishes.</p>"
    "<p><strong>When installing starts, the bus stops for about a minute and this "
    "page cannot reload itself.</strong> Your browser shows an error page instead. "
    "Wait about a minute, then reload it. The restart signs you out, so you will be "
    "asked to sign in again; then open Updates to see how it ended.</p>"
)


def _outcome(attempt: MaintenanceAttempt, policy: MaintenancePolicy, now: int) -> str:
    if attempt.phase in _RUNNING:
        return _steps(attempt, policy, now) + RESTART_NOTE
    finished = _day(attempt.finished_at or attempt.started_at)
    if attempt.phase == "failed":
        return _steps(attempt, policy, now) + (
            f'<p role="alert"><strong>The update stopped at {finished} (Brisbane time).</strong> '
            f"{failure_sentence(attempt.error or 'internal_error')}</p>"
        )
    if attempt.candidate_version is None:
        return (
            f"<p>Finished at {finished} (Brisbane time). No newer version was found, "
            "so nothing was installed.</p>"
        )
    return _steps(attempt, policy, now) + (
        f"<p>Finished at {finished} (Brisbane time). This bus is now on version "
        f"{escape(attempt.candidate_version)}.</p>"
    )


def _heading(attempt: MaintenanceAttempt) -> str:
    verb = "accepted" if attempt.mode == "manual" else "started"
    heading = f"Update{_to(attempt)} {verb} at {_clock(attempt.started_at)}"
    lead = f'<p role="status"><strong>{heading}</strong> (Brisbane time).'
    if attempt.candidate_version is None and attempt.phase in _RUNNING:
        lead += " The bus is finding the newest release; its version shows here once it has been checked."
    return lead + "</p>"


def progress(value: MaintenanceStatus, operation_id: str, now: int) -> tuple[str, bool]:
    """The progress of one update, and whether the page should keep reloading itself."""
    attempt = value.attempt
    if attempt is None or attempt.operation_id != operation_id:
        return panel("This is not the latest update", (
            "<p>The bus keeps a record of its most recent update only. This one has been "
            f'replaced by a later one, or the bus has no record of it. <a href="{ROOT}">The '
            "Updates page</a> shows the latest.</p>"
        )), False
    body = (
        _heading(attempt) + _outcome(attempt, value.policy, now)
        + disclosure("Technical details", _attempt_facts(attempt))
    )
    running = attempt.phase in _RUNNING
    return panel("How it is going" if running else "How it went", body), running


def technical(
    worker: UpdateStatus | None, maintenance: MaintenanceStatus | None, error: str | None,
    csrf: str, *, zone: MaintenanceCapabilities | None = None,
) -> str:
    """Every internal fact the page used to show at full weight, folded."""
    body = disabled() if worker is None else status(worker) + refresh(ROOT) + controls(worker, csrf)
    if error is not None:
        body += maintenance_failure(error)
    else:
        body += maintenance_disabled() if maintenance is None else maintenance_status(maintenance)
    if zone is not None:
        body += facts({
            "Updater reads a site time zone": "yes" if zone.reads_timezone else "no",
            "Updater accepts a change of zone": "yes" if zone.accepts_timezone else "no",
        })
    return disclosure("Technical details", body)


def failure(message: str, path: str | None) -> str:
    body = f'<p role="alert">{escape(message)}</p>'
    if path is not None:
        body += (
            "<p>A lost acknowledgement is not proof that no work occurred. "
            "Inspect this operation before starting another job.</p>" + refresh(path)
        )
    return panel("Update operation unavailable", body, description=BOUNDARY)


def worker_failure(code: str, path: str | None) -> str:
    message = {
        "unavailable": "The protected update worker is unavailable. The bus remains independent of it.",
        "unknown_outcome": "Worker acceptance could not be confirmed. Reconcile the exact operation receipt.",
        "invalid_response": "The worker reply could not be validated. No outcome can be inferred from this reply.",
        "busy": "The worker already has an active operation; there is no job queue.",
        "cooldown": "Release discovery is cooling down. Wait before explicitly checking again.",
        "rate_limited": ERROR_MESSAGES["rate_limited"],
        "authentication_failed": "The worker could not authenticate its dedicated release-source credential.",
        "history_unavailable": "The receipt is absent or evicted, not proof that no work occurred.",
        "observation_expired": "The release observation expired. Check and review the release again.",
        "observation_mismatch": "The observed release changed. Review the current observation again.",
        "policy_mismatch": "The installed verifier policy does not match the reviewed candidate.",
        "verification_failed": "Release verification failed; the candidate is not prepared.",
        "publication_changed": "Publication identity changed during verification; the candidate was refused.",
        "storage_full": "The isolated cache cannot preserve its storage budget and free-space reserve.",
        "storage_unsafe": "Protected cache ownership, paths or filesystem checks were refused.",
        "state_corrupt": "Worker history is corrupt or unsupported. Protected local investigation is required.",
        "cleanup_pending": "Cache cleanup is unresolved. No new operation can bypass it.",
    }.get(code, f"The worker refused this operation ({code}). Inspect its status before retrying.")
    return failure(message, path)


def candidate(value: UpdateCandidate) -> str:
    identity = facts({
        "Version": value.version, "Repository": UPDATE_REPOSITORY,
        "Release ID": value.release_id, "Annotated tag": value.tag,
        "Tag object": value.tag_object_sha, "Source commit": value.commit,
        "Source tree": value.tree, "Verifier policy": value.policy_id,
        "Exact candidate digest": value.digest,
    })
    rows = "".join(
        "<tr>"
        f'<td>{escape(asset.name)}</td><td>{asset.asset_id}</td><td>{asset.size_bytes}</td>'
        f'<td><code>{escape(asset.sha256)}</code></td><td>{escape(asset.media_type)}</td></tr>'
        for asset in value.assets
    )
    assets = (
        '<div class="table-wrap"><table><caption>Exact published assets</caption><thead><tr>'
        '<th scope="col">File</th><th scope="col">ID</th><th scope="col">Bytes</th>'
        '<th scope="col">SHA-256</th><th scope="col">Media type</th>'
        "</tr></thead><tbody>" + rows + "</tbody></table></div>"
    )
    return identity + disclosure("Five verified-file identities", assets)


def _observation(value: UpdateObservation) -> str:
    discovery = value.discovery
    body = facts({
        "Checked": _time(value.checked_at), "Observation expires": _time(value.expires_at),
        "Application version checked": value.application_version,
        "Application release checked": value.application_release_id,
        "Release records inspected": discovery.inspected,
    })
    if not discovery.complete:
        body += "<p role=\"status\">Discovery is incomplete: only the bounded release window was inspected.</p>"
    if discovery.blocked_version is not None:
        body += facts({"Blocked version": discovery.blocked_version, "Reason": discovery.blocked_reason})
    elif discovery.candidate is not None:
        body += candidate(discovery.candidate)
    else:
        body += "<p>No eligible newer candidate was found in the inspected release window.</p>"
    return panel("Last release observation", body)


def status(value: UpdateStatus) -> str:
    body = panel("Worker", facts({
        "Current state": value.state, "Worker version": value.worker_version,
        "Verifier policy": value.policy_id,
    }), description=BOUNDARY)
    if not value.history_available:
        body += panel(
            "History unavailable",
            "<p>The requested receipt is absent or was evicted. This does not prove the operation did not run.</p>",
        )
    if value.operation is not None:
        operation = value.operation
        body += panel("Recorded operation", facts({
            "Operation ID": operation.operation_id, "Action": operation.action,
            "Phase": operation.phase, "Deciding identity": operation.actor_id,
            "Accepted": _time(operation.started_at), "Finished": _time(operation.finished_at),
            "Failure code": operation.error or "None",
            **_what_went_wrong(ERROR_MESSAGES, operation.error),
        }))
    if value.observation is not None:
        body += _observation(value.observation)
    if value.prepared is not None:
        body += panel(
            "Currently prepared files",
            facts({
                "Verified": _time(value.prepared.verified_at),
                "Preparation operation": value.prepared.operation_id,
            }) + candidate(value.prepared.candidate),
            description="These cached files have not been installed. No runtime readiness is implied.",
        )
    return body


def controls(value: UpdateStatus, csrf: str) -> str:
    if value.state in {"checking", "preparing", "unavailable"}:
        return "<p>Refresh to reconcile the current operation before starting another job.</p>"
    body = (
        f'<form method="post" action="{ROOT}/check" class="form-stack">{hidden("csrf", csrf)}'
        '<div class="form-actions"><button type="submit">Check published releases</button></div></form>'
    )
    observation = value.observation
    if observation is not None and observation.discovery.candidate is not None:
        body += (
            f'<p><a class="button secondary" href="{ROOT}/review/{escape(observation.observation_id, quote=True)}">'
            "Review exact release</a></p>"
        )
    return body


def review(value: UpdateReview, csrf: str, seconds: int) -> str:
    body = candidate(value.candidate) + facts({
        "Application version": value.observation.application_version,
        "Application release": value.observation.application_release_id,
        "Worker version reviewed": value.worker_version,
        "Preparation operation": value.operation_id,
    })
    body += (
        "<p>This downloads exactly five release files into isolated cache storage. "
        "It may replace the previous inactive prepared cache; it never installs or activates a release. "
        "Hashes establish byte integrity, not independent publisher authenticity.</p>"
        f"<p>This session-bound review expires within {seconds} seconds. "
        "Your password authorizes only this exact cache job, not a later installation.</p>"
        f'<form method="post" action="{ROOT}/prepare" class="form-stack">{hidden("csrf", csrf)}'
        f'{hidden("review_id", value.review_id)}'
        '<div class="field"><label for="update-password">Operator password</label>'
        '<input id="update-password" name="password" type="password" autocomplete="current-password" '
        'maxlength="1024" required></div><div class="form-actions">'
        '<button type="submit">Prepare verified files</button></div></form>'
    )
    return panel("Prepare this exact release", body, description=BOUNDARY)
