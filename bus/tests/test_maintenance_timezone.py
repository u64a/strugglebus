"""The site time zone: release A (0.2.79) taught every part to read a zone, and release B
lets the operator change it, only when a rollback could read it too.

"Old" here means the maintenance modules exactly as released in
bus 0.2.78, kept in ``tests/data/maintenance_0_2_78`` and loaded under their real module
names, so an old supervisor or an old application reader runs its own released code.
"""

import asyncio
import importlib.util
import json
import os
import sys
import time
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_crap_maintenance_client import _reply, _Supervisor
from test_crap_maintenance_daemon import (  # noqa: F401 (fixtures)
    _Connection,
    _reader,
    _Writer,
    config,
    handler,
    peer_credentials,
)
from test_operator_dashboard import PASSWORD, csrf, login, verifier  # noqa: F401 (fixture)

import strugglebus.maintenance_client as client_module
import strugglebus.maintenance_daemon as daemon_module
import strugglebus.maintenance_runtime as runtime_module
import strugglebus.maintenance_types as types_module
from strugglebus import update_rendering as ui
from strugglebus.app import create_app
from strugglebus.maintenance_client import MaintenanceClient
from strugglebus.maintenance_runtime import HostReleaseInstaller
from strugglebus.maintenance_state import MaintenanceJournal, MaintenanceState
from strugglebus.maintenance_supervisor import MaintenanceController, MaintenanceRunner
from strugglebus.maintenance_types import (
    MAINTENANCE_REQUEST_BYTES,
    MAINTENANCE_RESPONSE_BYTES,
    MaintenanceCapabilities,
    MaintenanceError,
    MaintenancePolicy,
    MaintenanceRequest,
    capabilities_from_json,
    capabilities_to_json,
    request_from_json,
    request_to_json,
    require_timezone,
    response_from_json,
    response_to_json,
)
from strugglebus.update_types import decode_frame, encode_frame

OPERATION = "a" * 32
ACTOR = "operator:test"
OLD_DIRECTORY = Path(__file__).parent / "data" / "maintenance_0_2_78"
OLD_MODULES = ("maintenance_types", "maintenance_state", "maintenance_supervisor", "maintenance_daemon")
posix_only = pytest.mark.skipif(os.name != "posix", reason="requires symbolic links")


def _load_old():
    """The 0.2.78 modules, each importing the others' 0.2.78 copies, never the new ones."""
    names = [f"strugglebus.{short}" for short in OLD_MODULES]
    saved = {name: sys.modules[name] for name in names}
    loaded = {}
    try:
        for short, name in zip(OLD_MODULES, names):
            spec = importlib.util.spec_from_file_location(name, OLD_DIRECTORY / f"{short}.py")
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
            loaded[short.removeprefix("maintenance_")] = module
    finally:
        sys.modules.update(saved)
    return SimpleNamespace(**loaded)


OLD = _load_old()


def utc(*fields):
    return datetime(*fields, tzinfo=UTC)


# --- the zone is a validated key ---------------------------------------------


BAD_ZONES = [
    pytest.param("/Australia/Sydney", id="leading-slash"),
    pytest.param("Australia/../Sydney", id="dot-dot"),
    pytest.param("Australia\\Sydney", id="backslash"),
    pytest.param("Australia/Sydney\0", id="nul"),
    pytest.param("Not/AZone", id="unknown-name"),
    pytest.param("", id="empty"),
    pytest.param("A" * 65, id="65-characters"),
    pytest.param(10, id="number"),
    pytest.param(None, id="null"),
    pytest.param(["Australia/Sydney"], id="list"),
]


@pytest.mark.parametrize("zone", BAD_ZONES)
def test_validator_refuses_every_bad_shape(zone):
    with pytest.raises(MaintenanceError, match="invalid_request"):
        require_timezone(zone)


@pytest.mark.parametrize("zone", ["Australia/Brisbane", "Australia/Sydney", "America/Los_Angeles", "Etc/GMT+10"])
def test_validator_accepts_real_zone_keys(zone):
    assert require_timezone(zone) == zone


def _zoned_configure(zone):
    value = request_to_json(MaintenanceRequest("configure", OPERATION, ACTOR, False, 4, 30))
    value["timezone"] = zone
    # Built by hand: the frame encoder would refuse a NUL before the supervisor saw it.
    return json.dumps(value).encode("ascii") + b"\n"


@pytest.mark.parametrize("zone", BAD_ZONES)
async def test_supervisor_refuses_a_bad_zone_and_keeps_the_stored_policy(handler, zone):
    await handler.handle(encode_frame(request_to_json(MaintenanceRequest("status")), MAINTENANCE_REQUEST_BYTES))
    before = handler.config.state_path.read_bytes()

    writer = await handler.handle(_zoned_configure(zone))

    # A control character is refused with the frame itself, before the zone is looked at.
    error = "internal_error" if zone == "Australia/Sydney\0" else "invalid_request"
    assert writer.reply() == {"version": 1, "ok": False, "error": error, "status": None}
    assert handler.config.state_path.read_bytes() == before


def _store(path, zone, last_window=None):
    """A stored policy built directly: nothing in release A can store a zone but the default."""
    policy = MaintenancePolicy(enabled=True, hour=1, minute=0, timezone=zone)
    MaintenanceState(path, "0.2.79")._save(MaintenanceJournal(policy, last_window))
    return policy


@pytest.mark.parametrize(
    ("stored", "sent"),
    [
        pytest.param("Australia/Brisbane", "Australia/Sydney", id="brisbane-to-sydney"),
        pytest.param("Australia/Sydney", "Europe/London", id="sydney-to-london"),
    ],
)
async def test_without_a_rollback_record_a_change_is_refused_and_keeps_everything(
    handler, stored, sent, capsys,
):
    _store(handler.config.state_path, stored, last_window="2026-06-14")
    before = handler.config.state_path.read_bytes()

    writer = await handler.handle(_zoned_configure(sent))

    assert writer.reply() == {"version": 1, "ok": False, "error": "rollback_unreadable", "status": None}
    # The policy, the journal and the "window used today" are byte for byte as they were.
    assert handler.config.state_path.read_bytes() == before
    assert "trigger" not in handler.events
    assert capsys.readouterr().err == "maintenance-timezone-refused reason=rollback-unreadable\n"


@pytest.mark.parametrize("stored", ["Australia/Brisbane", "Australia/Sydney"])
async def test_configure_may_carry_the_zone_already_stored(handler, stored, capsys):
    _store(handler.config.state_path, stored, last_window="2026-06-14")

    status = response_from_json((await handler.handle(_zoned_configure(stored))).reply())

    assert (status.policy.enabled, status.policy.hour, status.policy.minute) == (False, 4, 30)
    assert (status.policy.timezone, status.last_window) == (stored, "2026-06-14")
    assert capsys.readouterr().err == ""


def test_controller_refuses_a_change_it_cannot_show_is_safe_without_writing(tmp_path, capsys):
    path = tmp_path / "maintenance.json"
    policy = _store(path, "Australia/Brisbane", last_window="2026-06-14")
    before = path.read_bytes()
    state = MaintenanceState(path, "0.2.79")
    controller = MaintenanceController(state, trigger=lambda: None, clock=lambda: utc(2026, 6, 15, 0, 10))

    with pytest.raises(MaintenanceError, match="rollback_unreadable") as caught:
        controller.dispatch(MaintenanceRequest("configure", OPERATION, ACTOR, True, 1, 0, "Europe/London"))

    assert caught.value.refused == "rollback-unreadable"
    assert path.read_bytes() == before
    assert state.journal == MaintenanceJournal(policy, "2026-06-14")
    # The supervisor's request handler writes the refusal's line; the controller writes nothing.
    assert capsys.readouterr().err == ""


async def test_configure_without_the_key_leaves_the_zone_as_it_is(handler):
    _store(handler.config.state_path, "Australia/Sydney")
    frame = encode_frame(
        request_to_json(MaintenanceRequest("configure", OPERATION, ACTOR, True, 2, 0)),
        MAINTENANCE_REQUEST_BYTES,
    )
    status = response_from_json((await handler.handle(frame)).reply())
    assert (status.policy.enabled, status.policy.hour, status.policy.timezone) == (True, 2, "Australia/Sydney")


@pytest.mark.parametrize("action", ["status", "install", "capabilities"])
def test_only_configure_may_carry_a_zone(action):
    value = request_to_json(MaintenanceRequest("configure", OPERATION, ACTOR, True, 1, 0)) | {
        "action": action, "timezone": "Australia/Sydney",
    }
    if action != "install":
        value |= {"operation_id": None, "actor_id": None}
    value |= {"enabled": None, "hour": None, "minute": None}
    with pytest.raises(MaintenanceError, match="invalid_request"):
        request_from_json(value)


def test_a_zoned_request_survives_a_wire_round_trip():
    request = MaintenanceRequest("configure", OPERATION, ACTOR, True, 1, 0, "Asia/Kolkata")
    assert request_from_json(json.loads(json.dumps(request_to_json(request)))) == request


# --- the window follows the zone ---------------------------------------------


def _attempts(policy, start, end, tmp_path):
    """Run the timer once a minute from ``start`` to ``end``; the instants it started an update."""
    state = MaintenanceState(tmp_path / "maintenance.json", "0.2.79")
    state._save(MaintenanceJournal(policy))
    now = start
    runner = MaintenanceRunner(state, None, None, None, clock=lambda: now)
    started = []
    while now < end:
        operation_id = runner.accept_automatic_if_due()
        if operation_id is not None:
            started.append(now)
            state.finish(operation_id, now=int(now.timestamp()))
        now += timedelta(minutes=1)
    return started


SYDNEY_DAYS = [
    # (local date, hour, minute, the instant the window opens)
    pytest.param((2026, 6, 15), 1, 0, utc(2026, 6, 14, 15, 0), id="ordinary-day"),
    pytest.param((2026, 10, 4), 1, 0, utc(2026, 10, 3, 15, 0), id="forward-change-before-the-gap"),
    pytest.param((2026, 10, 4), 2, 30, utc(2026, 10, 3, 16, 0), id="forward-change-inside-the-skipped-hour"),
    pytest.param((2026, 4, 5), 1, 0, utc(2026, 4, 4, 14, 0), id="back-change-before-the-repeat"),
    pytest.param((2026, 4, 5), 2, 30, utc(2026, 4, 4, 15, 30), id="back-change-inside-the-repeated-hour"),
]


@pytest.mark.parametrize(("day", "hour", "minute", "opens"), SYDNEY_DAYS)
def test_sydney_window_opens_once_at_the_right_instant(tmp_path, day, hour, minute, opens):
    policy = MaintenancePolicy(hour=hour, minute=minute, timezone="Australia/Sydney")
    start, end, identity = policy.window(opens)
    assert (start, end, identity) == (opens, opens + timedelta(minutes=30), "{:04d}-{:02d}-{:02d}".format(*day))
    assert _attempts(policy, opens - timedelta(hours=12), opens + timedelta(hours=12), tmp_path) == [opens]


@pytest.mark.parametrize(("day", "hour", "minute", "opens"), SYDNEY_DAYS)
def test_sydney_next_window_the_day_before(day, hour, minute, opens):
    policy = MaintenancePolicy(hour=hour, minute=minute, timezone="Australia/Sydney")
    assert policy.next_window(opens - timedelta(hours=14)) == int(opens.timestamp())


def test_skipped_time_opens_at_the_first_moment_after_the_gap():
    policy = MaintenancePolicy(hour=2, minute=30, timezone="Australia/Sydney")
    # 02:00 AEST becomes 03:00 AEDT at 16:00 UTC; nothing opens before it.
    assert policy.due(utc(2026, 10, 3, 15, 59, 59), None) is False
    assert policy.due(utc(2026, 10, 3, 16, 0), None) is True
    assert policy.due(utc(2026, 10, 3, 16, 30), None) is False


def test_repeated_time_opens_only_at_its_first_occurrence():
    policy = MaintenancePolicy(hour=2, minute=30, timezone="Australia/Sydney")
    first, second = utc(2026, 4, 4, 15, 30), utc(2026, 4, 4, 16, 30)
    assert policy.due(first, None) is True
    # 02:30 again an hour later, now in standard time: the window has closed.
    assert policy.due(second, None) is False
    assert policy.due(second + timedelta(minutes=10), None) is False


def test_window_across_the_change_is_thirty_minutes_of_elapsed_time():
    policy = MaintenancePolicy(hour=1, minute=45, timezone="Australia/Sydney")
    start, end, _ = policy.window(utc(2026, 10, 3, 16, 0))
    assert (start, end) == (utc(2026, 10, 3, 15, 45), utc(2026, 10, 3, 16, 15))


def test_zone_west_of_utc_names_its_window_by_its_own_date(tmp_path):
    policy = MaintenancePolicy(hour=20, minute=0, timezone="America/Los_Angeles")
    opens = utc(2026, 7, 2, 3, 0)  # 20:00 on 1 July, Pacific daylight time
    assert policy.window(opens) == (opens, opens + timedelta(minutes=30), "2026-07-01")
    assert policy.next_window(utc(2026, 7, 1, 12, 0)) == int(opens.timestamp())
    assert _attempts(policy, opens - timedelta(hours=12), opens + timedelta(hours=12), tmp_path) == [opens]


def test_zone_with_a_half_hour_offset(tmp_path):
    policy = MaintenancePolicy(hour=1, minute=0, timezone="Asia/Kolkata")
    opens = utc(2026, 6, 14, 19, 30)  # 01:00 on 15 June in India
    assert policy.window(opens) == (opens, opens + timedelta(minutes=30), "2026-06-15")
    assert _attempts(policy, opens - timedelta(hours=12), opens + timedelta(hours=12), tmp_path) == [opens]


def test_brisbane_window_is_where_it_always_was():
    policy = MaintenancePolicy()
    assert policy.window(utc(2026, 9, 30, 15, 5)) == (
        utc(2026, 9, 30, 15, 0), utc(2026, 9, 30, 15, 30), "2026-10-01",
    )


def test_the_tz_variable_does_not_move_the_window(monkeypatch):
    now = utc(2026, 10, 3, 16, 5)
    policies = [MaintenancePolicy(), MaintenancePolicy(hour=2, minute=30, timezone="Australia/Sydney")]
    before = [(policy.window(now), policy.next_window(now)) for policy in policies]
    monkeypatch.setenv("TZ", "America/New_York")
    if hasattr(time, "tzset"):
        time.tzset()
    try:
        assert [(policy.window(now), policy.next_window(now)) for policy in policies] == before
    finally:
        monkeypatch.undo()
        if hasattr(time, "tzset"):
            time.tzset()
    assert before[1][0][0] == utc(2026, 10, 3, 16, 0)


# --- the capability probe -----------------------------------------------------


async def test_new_supervisor_answers_the_probe_without_touching_state(handler):
    frame = encode_frame(request_to_json(MaintenanceRequest("capabilities")), MAINTENANCE_REQUEST_BYTES)
    writer = await handler.handle(frame)
    assert writer.reply() == {
        "version": 1, "ok": True, "error": None, "reads_timezone": True, "accepts_timezone": False,
    }
    assert capabilities_from_json(writer.reply()) == MaintenanceCapabilities(True, False)
    assert handler.events == []
    assert not handler.config.state_path.exists()


def test_a_later_supervisor_that_accepts_a_change_is_read_as_such():
    answer = capabilities_to_json() | {"reads_timezone": True, "accepts_timezone": True}
    assert capabilities_from_json(answer) == MaintenanceCapabilities(True, True)


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param({"version": 1, "ok": False, "error": "invalid_request", "status": None}, id="old-refusal"),
        pytest.param(capabilities_to_json() | {"ok": 1}, id="integer-ok"),
        pytest.param(capabilities_to_json() | {"reads_timezone": 1}, id="integer-reads"),
        pytest.param(capabilities_to_json() | {"accepts_timezone": None}, id="null-accepts"),
        pytest.param(capabilities_to_json() | {"version": 2}, id="other-version"),
        pytest.param(capabilities_to_json() | {"extra": True}, id="extra-key"),
        pytest.param({"version": 1, "ok": True, "error": None, "accepts_timezone": True}, id="missing-reads"),
        pytest.param(
            capabilities_to_json() | {"reads_timezone": False, "accepts_timezone": True},
            id="accepts-without-reading",
        ),
        pytest.param([], id="not-an-object"),
    ],
)
def test_any_answer_but_the_exact_shape_is_no_to_both(answer):
    assert capabilities_from_json(answer) == MaintenanceCapabilities(False, False)


async def test_client_probe_reads_the_new_answer(monkeypatch):
    supervisor = _Supervisor(monkeypatch, encode_frame(capabilities_to_json(), MAINTENANCE_RESPONSE_BYTES))
    assert await MaintenanceClient("/run/x/control.sock").capabilities() == MaintenanceCapabilities(True, False)
    assert supervisor.request() == MaintenanceRequest("capabilities")


@pytest.mark.parametrize(
    "reply",
    [
        pytest.param(_reply(None, "invalid_request"), id="refused"),
        pytest.param(_reply(), id="status-shaped"),
        pytest.param(b"not json\n", id="malformed"),
        pytest.param(b"", id="closed"),
    ],
)
async def test_client_probe_treats_every_other_reply_as_no(monkeypatch, reply):
    _Supervisor(monkeypatch, reply)
    assert await MaintenanceClient("/run/x/control.sock").capabilities() == MaintenanceCapabilities()


async def test_client_probe_treats_a_timeout_as_no(monkeypatch):
    supervisor = _Supervisor(monkeypatch)
    supervisor.reader = asyncio.StreamReader()
    assert await MaintenanceClient("/run/x/control.sock", timeout=0.05).capabilities() == MaintenanceCapabilities()


async def test_probe_with_no_supervisor_is_no(monkeypatch):
    monkeypatch.setattr(client_module.sys, "platform", "win32")
    assert await client_module.capabilities("/run/x/control.sock") == MaintenanceCapabilities()


def test_technical_details_say_what_the_updater_does_with_a_zone():
    html = ui.technical(None, None, None, "csrf", zone=MaintenanceCapabilities(True, False))
    assert "<dt>Updater reads a site time zone</dt><dd>yes</dd>" in html
    assert "<dt>Updater accepts a change of zone</dt><dd>no</dd>" in html
    assert "zone" not in ui.technical(None, None, None, "csrf")


# --- every normal response keeps its exact shape ------------------------------


def _same_status(module, attempt=None):
    return module.MaintenanceStatus(module.MaintenancePolicy(), "0.2.79", "2026-06-15", 1_800_000_000, attempt)


def test_every_normal_response_and_request_is_byte_for_byte_the_old_one():
    for error in (None, "busy"):
        new = response_to_json(None if error else _same_status(types_module), error)
        old = OLD.types.response_to_json(None if error else _same_status(OLD.types), error)
        assert encode_frame(new, MAINTENANCE_RESPONSE_BYTES) == encode_frame(old, MAINTENANCE_RESPONSE_BYTES)
    for arguments in (("status",), ("install", OPERATION, ACTOR), ("configure", OPERATION, ACTOR, True, 1, 0)):
        new = request_to_json(MaintenanceRequest(*arguments))
        old = OLD.types.request_to_json(OLD.types.MaintenanceRequest(*arguments))
        assert encode_frame(new, MAINTENANCE_REQUEST_BYTES) == encode_frame(old, MAINTENANCE_REQUEST_BYTES)


# --- mixed versions -----------------------------------------------------------


def _supervisor(daemon, version, config, monkeypatch):
    """A supervisor module's own request handler, with only its root-only edges recorded."""
    events = []

    @contextmanager
    def lock(lock_config, *, blocking):
        yield

    monkeypatch.setattr(daemon, "_state_lock", lock)
    monkeypatch.setattr(daemon, "active_application_version", lambda lock_config: version)
    monkeypatch.setattr(daemon, "_trigger", lambda lock_config: events.append("trigger"))

    async def handle(data):
        writer = _Writer(_Connection(998))
        await daemon._handle(_reader(data), writer, config)
        return bytes(writer.sent)

    return SimpleNamespace(handle=handle, events=events, config=config, daemon=daemon)


@pytest.fixture
def old_supervisor(config, monkeypatch, peer_credentials):
    """The 0.2.78 supervisor's request handler."""
    return _supervisor(OLD.daemon, "0.2.78", config, monkeypatch)


@pytest.fixture
def linked_to_old(monkeypatch, old_supervisor):
    return _link(monkeypatch, old_supervisor)


def _link(monkeypatch, supervisor):
    """The new application's client, connected in-process to ``supervisor``."""

    class Link:
        def __init__(self):
            self.sent = bytearray()
            self.reader = asyncio.StreamReader()

        def write(self, data):
            self.sent.extend(data)

        def write_eof(self):
            pass

        async def drain(self):
            self.reader.feed_data(await supervisor.handle(bytes(self.sent)))
            self.reader.feed_eof()

        def close(self):
            pass

        async def wait_closed(self):
            pass

    async def connect(path, *, limit):
        link = Link()
        return link.reader, link

    monkeypatch.setattr(client_module, "_verify_socket_path", lambda path: (5, 9))
    monkeypatch.setattr(client_module, "_verify_root_peer", lambda writer: None)
    monkeypatch.setattr(client_module.asyncio, "open_unix_connection", connect, raising=False)
    return supervisor


async def test_old_supervisor_refuses_the_probe_as_any_unknown_request(old_supervisor):
    frame = encode_frame(request_to_json(MaintenanceRequest("capabilities")), MAINTENANCE_REQUEST_BYTES)
    reply = decode_frame(await old_supervisor.handle(frame), MAINTENANCE_RESPONSE_BYTES)
    assert reply == {"version": 1, "ok": False, "error": "invalid_request", "status": None}
    assert capabilities_from_json(reply) == MaintenanceCapabilities(False, False)
    assert not old_supervisor.config.state_path.exists()


async def test_new_application_with_old_supervisor(linked_to_old):
    client = MaintenanceClient("/run/strugglebus-maintenance/control.sock")
    assert await client.capabilities() == MaintenanceCapabilities(False, False)

    status = await client.configure(OPERATION, ACTOR, enabled=False, hour=3, minute=5)
    assert (status.policy.enabled, status.policy.hour, status.policy.minute) == (False, 3, 5)
    assert status.policy.timezone == "Australia/Brisbane"
    saved = OLD.state.MaintenanceState(linked_to_old.config.state_path, "0.2.78").journal.policy
    assert (saved.enabled, saved.hour, saved.minute) == (False, 3, 5)


async def test_old_supervisor_meeting_a_stored_zone_fails_closed(old_supervisor, monkeypatch):
    # Release A cannot store this; the test builds it, as a later release could leave it.
    _store(old_supervisor.config.state_path, "Australia/Sydney")

    with pytest.raises(OLD.types.MaintenanceError, match="state_corrupt"):
        OLD.state.MaintenanceState(old_supervisor.config.state_path, "0.2.78")
    status = encode_frame(request_to_json(MaintenanceRequest("status")), MAINTENANCE_REQUEST_BYTES)
    assert decode_frame(await old_supervisor.handle(status), MAINTENANCE_RESPONSE_BYTES) == {
        "version": 1, "ok": False, "error": "state_corrupt", "status": None,
    }

    # Its timer, run inside the very window Sydney names: no attempt, the existing error.
    prepared = []
    monkeypatch.setattr(OLD.daemon, "PreparedReleaseGateway", lambda run_config: prepared.append("gateway"))
    monkeypatch.setattr(OLD.daemon, "HostReleaseInstaller", lambda run_config: prepared.append("installer"))
    monkeypatch.setattr(OLD.daemon, "BoardAnnouncer", lambda run_config: prepared.append("announcer"))
    with pytest.raises(OLD.types.MaintenanceError, match="state_corrupt"):
        OLD.daemon.run(old_supervisor.config)
    assert prepared == []
    assert MaintenanceState(old_supervisor.config.state_path, "0.2.79").journal.attempt is None


def test_old_application_reading_a_reported_zone_fails_closed(tmp_path):
    path = tmp_path / "maintenance.json"
    _store(path, "Australia/Sydney")
    state = MaintenanceState(path, "0.2.79")
    reply = json.loads(json.dumps(response_to_json(state.status(utc(2026, 6, 1)))))
    assert response_from_json(reply).policy.timezone == "Australia/Sydney"
    with pytest.raises(OLD.types.MaintenanceError, match="invalid_request"):
        OLD.types.response_from_json(reply)


def test_old_supervisor_still_reads_brisbane_state_written_by_the_new_one(tmp_path):
    path = tmp_path / "maintenance.json"
    MaintenanceState(path, "0.2.79").configure(enabled=False, hour=2, minute=15)
    old = OLD.state.MaintenanceState(path, "0.2.78").journal
    assert (old.policy.enabled, old.policy.hour, old.policy.minute, old.policy.timezone) == (
        False, 2, 15, "Australia/Brisbane",
    )


# --- a failed activation: the link goes back to the old supervisor -----------


@pytest.fixture
def failed_activation(config, monkeypatch, peer_credentials, tmp_path):
    """Run the real ``_activate_updater`` while the new supervisor fails to start.

    The failure is injected at the one child command that fails when a new supervisor
    will not start, ``systemctl restart strugglebus-maintenance.service``, and only
    while the link names the new release. The link switch, the rollback of the link
    and the best-effort restarts all run as written. The supervisor driven afterwards
    is the one the link then names.
    """
    installed = replace(
        config,
        updater_release_root=tmp_path / "updater" / "releases",
        updater_current_link=tmp_path / "updater" / "current",
    )
    old = installed.updater_release_root / "0.2.78"
    new = installed.updater_release_root / "0.2.79"
    old.mkdir(parents=True)
    new.mkdir()
    installed.updater_current_link.symlink_to(old, target_is_directory=True)
    commands = []

    def run(argv, **kwargs):
        commands.append(argv[1:])
        if (
            argv[1:] == ["restart", "strugglebus-maintenance.service"]
            and installed.updater_current_link.resolve() == new.resolve()
        ):
            raise MaintenanceError("installation_failed")
        return b""

    monkeypatch.setattr(runtime_module, "_run", run)
    with pytest.raises(MaintenanceError, match="installation_failed"):
        HostReleaseInstaller(installed)._activate_updater("0.2.79")

    assert installed.updater_current_link.resolve() == old.resolve()
    assert commands == [
        ["restart", "strugglebus-updater.service"],
        ["restart", "strugglebus-maintenance.service"],
        ["restart", "strugglebus-updater.service"],
        ["restart", "strugglebus-maintenance.service"],
    ]
    releases = {old.resolve(): (OLD.daemon, "0.2.78"), new.resolve(): (daemon_module, "0.2.79")}
    daemon, version = releases[installed.updater_current_link.resolve()]
    return _link(monkeypatch, _supervisor(daemon, version, config, monkeypatch))


@pytest.fixture
def page_after_failed_activation(app_config, monkeypatch, verifier, failed_activation):
    """The new Updates page, after the supervisor's activation failed and its link went back."""
    root = Path(app_config.data_dir.anchor)
    app = replace(app_config, maintenance_socket_path=root / "maintenance-fixture" / "control.sock")
    monkeypatch.setattr("strugglebus.operator_auth.load_password_verifier", lambda path: verifier)
    with TestClient(create_app(config=app), base_url="https://bus.lan", follow_redirects=False) as client:
        yield client, failed_activation


@posix_only
async def test_after_a_failed_activation_the_old_supervisor_reads_new_brisbane_state_as_before(
    failed_activation, tmp_path,
):
    supervisor = failed_activation
    assert supervisor.daemon is OLD.daemon
    client = MaintenanceClient("/run/strugglebus-maintenance/control.sock")
    assert await client.capabilities() == MaintenanceCapabilities(False, False)

    # The same Brisbane policy, stored once by the new version and once by the old.
    MaintenanceState(supervisor.config.state_path, "0.2.79").configure(enabled=False, hour=2, minute=15)
    by_old = tmp_path / "old" / "supervisor.json"
    OLD.state.MaintenanceState(by_old, "0.2.78").configure(enabled=False, hour=2, minute=15)
    written = supervisor.config.state_path.read_bytes()
    assert written == by_old.read_bytes()

    status = await client.status()
    assert (status.policy.enabled, status.policy.hour, status.policy.minute) == (False, 2, 15)
    assert status.policy.timezone == "Australia/Brisbane"
    assert OLD.state.MaintenanceState(supervisor.config.state_path, "0.2.78").journal == (
        OLD.state.MaintenanceState(by_old, "0.2.78").journal
    )
    assert supervisor.config.state_path.read_bytes() == written


@posix_only
def test_after_a_failed_activation_the_page_shows_and_updates_still_run(page_after_failed_activation):
    client, supervisor = page_after_failed_activation
    assert supervisor.daemon is OLD.daemon
    login(client)
    overview = client.get("/operator/updates")
    assert overview.status_code == 200
    assert "<dt>Updater reads a site time zone</dt><dd>no</dd>" in overview.text
    assert "<dt>Updater accepts a change of zone</dt><dd>no</dd>" in overview.text
    assert "Maintenance unavailable" not in overview.text

    confirm = client.get("/operator/updates/maintenance/install")
    assert confirm.status_code == 200
    response = client.post(
        "/operator/updates/maintenance/install",
        data={"csrf": csrf(confirm), "password": PASSWORD},
        headers={"Origin": "https://bus.lan"},
    )
    assert response.status_code == 303
    assert supervisor.events == ["trigger"]
    attempt = OLD.state.MaintenanceState(supervisor.config.state_path, "0.2.78").journal.attempt
    assert (attempt.mode, attempt.phase) == ("manual", "accepted")


# --- a machine with no zone data ----------------------------------------------


def _no_such_zone(key):
    raise types_module.ZoneInfoNotFoundError(key)


@pytest.fixture
def no_zone_data(monkeypatch):
    """No system zone data and no tzdata package: no names, and no zone resolves."""
    monkeypatch.setattr(types_module, "available_timezones", set)
    monkeypatch.setattr(types_module, "ZoneInfo", _no_such_zone)
    types_module._zone_names.cache_clear()
    yield
    monkeypatch.undo()
    types_module._zone_names.cache_clear()


BRISBANE_DAYS = [
    # (an instant inside the 01:00 window, when it opens, its local date)
    pytest.param(utc(2027, 1, 14, 15, 5), utc(2027, 1, 14, 15, 0), "2027-01-15", id="summer"),
    pytest.param(utc(2026, 6, 14, 15, 5), utc(2026, 6, 14, 15, 0), "2026-06-15", id="winter"),
    pytest.param(utc(2026, 10, 3, 15, 5), utc(2026, 10, 3, 15, 0), "2026-10-04", id="sydney-forward-change"),
    pytest.param(utc(2026, 4, 4, 15, 5), utc(2026, 4, 4, 15, 0), "2026-04-05", id="sydney-back-change"),
]


def _brisbane_answers(inside, opens, identity):
    policy = MaintenancePolicy()
    assert policy.window(inside) == (opens, opens + timedelta(minutes=30), identity)
    assert policy.due(inside, None) is True
    assert policy.due(opens - timedelta(seconds=1), None) is False
    assert policy.due(inside, identity) is False
    assert policy.next_window(opens - timedelta(hours=14)) == int(opens.timestamp())
    assert policy.next_window(opens + timedelta(minutes=30)) == int((opens + timedelta(days=1)).timestamp())


@pytest.mark.parametrize(("inside", "opens", "identity"), BRISBANE_DAYS)
def test_brisbane_needs_no_zone_data(no_zone_data, inside, opens, identity):
    _brisbane_answers(inside, opens, identity)


@pytest.mark.parametrize(("inside", "opens", "identity"), BRISBANE_DAYS)
def test_brisbane_gives_the_same_instants_with_zone_data(inside, opens, identity):
    _brisbane_answers(inside, opens, identity)
    real = types_module.ZoneInfo("Australia/Brisbane")
    for instant in (inside, opens + timedelta(days=1), opens - timedelta(days=1)):
        assert instant.astimezone(real).utcoffset() == instant.astimezone(types_module._DEFAULT_FIXED).utcoffset()


def test_default_and_stored_brisbane_policies_load_without_zone_data(no_zone_data, tmp_path):
    assert require_timezone("Australia/Brisbane") == "Australia/Brisbane"
    assert MaintenancePolicy().timezone == "Australia/Brisbane"
    state = MaintenanceState(tmp_path / "maintenance.json", "0.2.79")
    state._save(MaintenanceJournal(MaintenancePolicy(enabled=False, hour=3, minute=15)))
    saved = MaintenanceState(tmp_path / "maintenance.json", "0.2.79").journal.policy
    assert (saved.enabled, saved.hour, saved.minute, saved.timezone) == (False, 3, 15, "Australia/Brisbane")


async def test_without_zone_data_another_zone_is_refused_and_the_policy_kept(handler, no_zone_data):
    status = response_from_json(
        (await handler.handle(encode_frame(request_to_json(MaintenanceRequest("status")), MAINTENANCE_REQUEST_BYTES))).reply()
    )
    assert status.policy.timezone == "Australia/Brisbane"
    before = handler.config.state_path.read_bytes()

    writer = await handler.handle(_zoned_configure("Australia/Sydney"))

    assert writer.reply() == {"version": 1, "ok": False, "error": "invalid_request", "status": None}
    assert handler.config.state_path.read_bytes() == before
    with pytest.raises(MaintenanceError, match="invalid_request"):
        MaintenancePolicy(timezone="Australia/Sydney")


async def test_without_zone_data_the_probe_says_no(handler, no_zone_data):
    frame = encode_frame(request_to_json(MaintenanceRequest("capabilities")), MAINTENANCE_REQUEST_BYTES)
    reply = (await handler.handle(frame)).reply()
    assert reply == {"version": 1, "ok": True, "error": None, "reads_timezone": False, "accepts_timezone": False}
    assert capabilities_from_json(reply) == MaintenanceCapabilities(False, False)


# --- release B: the operator changes the zone ---------------------------------

NEW = "0.2.80"


def _rollback(
    monkeypatch, config, *, application_previous="0.2.79", updater_previous="0.2.79",
    recorded=NEW, running=NEW,
):
    """The supervisor's own record of what it installed, and what root's links say runs now.

    ``application_previous=None`` writes no record: the supervisor cannot show anything.
    """
    monkeypatch.setattr(daemon_module, "active_application_version", lambda lock_config: running)
    monkeypatch.setattr(daemon_module, "active_updater_version", lambda lock_config: running)
    if application_previous is not None:
        config.state_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        runtime_module.write_rollback_record(
            config, application=recorded, application_previous=application_previous,
            updater=recorded, updater_previous=updater_previous,
        )


async def _probe(handler):
    frame = encode_frame(request_to_json(MaintenanceRequest("capabilities")), MAINTENANCE_REQUEST_BYTES)
    return capabilities_from_json((await handler.handle(frame)).reply())


def _changed(old, new, source="-"):
    return f"maintenance-timezone-changed old={old} new={new} operator={ACTOR} source={source}\n"


@pytest.mark.parametrize("zone", BAD_ZONES)
async def test_every_bad_key_is_refused_with_its_audit_line_and_the_policy_kept(
    handler, monkeypatch, zone, capsys,
):
    _rollback(monkeypatch, handler.config)
    _store(handler.config.state_path, "Australia/Brisbane")
    before = handler.config.state_path.read_bytes()

    writer = await handler.handle(_zoned_configure(zone))

    assert handler.config.state_path.read_bytes() == before
    if zone == "Australia/Sydney\0":
        # Refused with the frame itself, before the zone is looked at.
        assert writer.reply()["error"] == "internal_error"
        assert capsys.readouterr().err == ""
    else:
        assert writer.reply() == {"version": 1, "ok": False, "error": "invalid_request", "status": None}
        assert capsys.readouterr().err == "maintenance-timezone-refused reason=bad-key\n"


ROLLBACKS = [
    pytest.param({}, True, id="both-0.2.79"),
    pytest.param({"application_previous": "0.2.81", "updater_previous": "0.2.80"}, True, id="both-later"),
    pytest.param({"application_previous": "0.2.78"}, False, id="application-older"),
    pytest.param({"updater_previous": "0.2.78"}, False, id="updater-older"),
    pytest.param({"application_previous": None}, False, id="unknown"),
    pytest.param({"recorded": "0.2.80", "running": "0.2.81"}, False, id="record-of-other-releases"),
    pytest.param({"recorded": "0.2.78", "running": "0.2.78"}, False, id="running-older"),
]


@pytest.mark.parametrize(("targets", "accepted"), ROLLBACKS)
async def test_a_change_needs_both_rollback_targets_to_read_a_zone_and_the_probe_agrees(
    handler, monkeypatch, targets, accepted, capsys,
):
    _rollback(monkeypatch, handler.config, **targets)
    _store(handler.config.state_path, "Australia/Brisbane")
    before = handler.config.state_path.read_bytes()

    assert await _probe(handler) == MaintenanceCapabilities(True, accepted)
    reply = (await handler.handle(_zoned_configure("Australia/Sydney"))).reply()

    if accepted:
        assert response_from_json(reply).policy.timezone == "Australia/Sydney"
        assert capsys.readouterr().err == _changed("Australia/Brisbane", "Australia/Sydney")
    else:
        assert reply == {"version": 1, "ok": False, "error": "rollback_unreadable", "status": None}
        assert handler.config.state_path.read_bytes() == before
        assert capsys.readouterr().err == "maintenance-timezone-refused reason=rollback-unreadable\n"


@pytest.mark.skipif(os.name != "posix", reason="file modes")
@pytest.mark.parametrize("damage", ["mode", "content", "extra-key"])
async def test_an_unreadable_record_refuses_the_change(handler, monkeypatch, damage):
    _rollback(monkeypatch, handler.config)
    record = runtime_module.rollback_record_path(handler.config)
    if damage == "mode":
        record.chmod(0o644)
    elif damage == "content":
        record.write_text("not json")
    else:
        record.write_text(json.dumps(json.loads(record.read_text()) | {"note": "x"}))

    assert await _probe(handler) == MaintenanceCapabilities(True, False)
    reply = (await handler.handle(_zoned_configure("Australia/Sydney"))).reply()
    assert reply["error"] == "rollback_unreadable"


async def test_the_application_claiming_a_newer_release_does_not_count(handler, monkeypatch, capsys):
    # The daemon's own record says the application it would go back to is 0.2.78.
    _rollback(monkeypatch, handler.config, application_previous="0.2.78")
    _store(handler.config.state_path, "Australia/Brisbane")
    before = handler.config.state_path.read_bytes()
    claim = json.loads(_zoned_configure("Australia/Sydney")) | {"application_version": "0.2.80"}

    refused = (await handler.handle(json.dumps(claim).encode("ascii") + b"\n")).reply()
    plain = (await handler.handle(_zoned_configure("Australia/Sydney"))).reply()

    # A version in the request is not a field the supervisor knows: the frame itself is refused.
    assert refused["error"] == "internal_error"
    assert plain["error"] == "rollback_unreadable"
    assert handler.config.state_path.read_bytes() == before
    assert await _probe(handler) == MaintenanceCapabilities(True, False)


async def test_back_to_brisbane_is_accepted_whatever_the_rollback_targets(handler, monkeypatch, capsys):
    _rollback(monkeypatch, handler.config, application_previous="0.2.40", updater_previous="0.2.40")
    _store(handler.config.state_path, "Australia/Sydney")

    status = response_from_json((await handler.handle(_zoned_configure("Australia/Brisbane"))).reply())

    assert status.policy.timezone == "Australia/Brisbane"
    assert capsys.readouterr().err == _changed("Australia/Sydney", "Australia/Brisbane")
    assert OLD.state.MaintenanceState(handler.config.state_path, "0.2.78").journal.policy.timezone == (
        "Australia/Brisbane"
    )


@pytest.fixture
def no_system_zone_data(monkeypatch, tmp_path):
    """The system zone database is missing; a tzdata package may still be installed."""
    monkeypatch.setattr(types_module, "SYSTEM_TZPATH", str(tmp_path / "no-zoneinfo"))
    types_module._zone_names.cache_clear()
    yield
    monkeypatch.undo()
    types_module._zone_names.cache_clear()


async def test_without_system_zone_data_only_brisbane_is_accepted(
    handler, monkeypatch, no_system_zone_data, capsys,
):
    _rollback(monkeypatch, handler.config)

    assert await _probe(handler) == MaintenanceCapabilities(False, False)
    refused = (await handler.handle(_zoned_configure("Australia/Sydney"))).reply()
    kept = response_from_json((await handler.handle(_zoned_configure("Australia/Brisbane"))).reply())

    assert refused["error"] == "invalid_request"
    assert kept.policy.timezone == "Australia/Brisbane"
    assert capsys.readouterr().err == "maintenance-timezone-refused reason=bad-key\n"


@pytest.mark.parametrize("reason", ["password", "csrf"])
async def test_a_refusal_on_the_page_is_audited_by_the_supervisor(handler, reason, capsys):
    frame = encode_frame(
        request_to_json(MaintenanceRequest("refused", OPERATION, ACTOR, reason=reason)),
        MAINTENANCE_REQUEST_BYTES,
    )
    assert (await handler.handle(frame)).reply()["error"] == "forbidden"
    assert capsys.readouterr().err == f"maintenance-timezone-refused reason={reason}\n"
    assert not handler.config.state_path.exists()


@pytest.mark.parametrize("reason", ["bad-key", "other", None])
def test_only_the_page_refusals_can_be_reported(reason):
    with pytest.raises(MaintenanceError, match="invalid_request"):
        MaintenanceRequest("refused", OPERATION, ACTOR, reason=reason)


def test_new_requests_keep_the_old_frame_when_they_carry_nothing_new():
    request = MaintenanceRequest("configure", OPERATION, ACTOR, True, 1, 0, "Asia/Kolkata", "192.0.2.7")
    assert request_from_json(json.loads(json.dumps(request_to_json(request)))) == request
    with pytest.raises(MaintenanceError, match="invalid_request"):
        MaintenanceRequest("configure", OPERATION, ACTOR, True, 1, 0, None, "192.0.2.7")
    with pytest.raises(MaintenanceError, match="invalid_request"):
        MaintenanceRequest("configure", OPERATION, ACTOR, True, 1, 0, "Asia/Kolkata", "a b")


# --- once only ------------------------------------------------------------------


def _timeline(tmp_path, start, end, changes, *, hour=1, step=timedelta(minutes=5)):
    """The timer every ``step`` from ``start`` to ``end``, with the zone changed at each instant
    in ``changes``; the instants it started an automatic update."""
    state = MaintenanceState(tmp_path / f"{uuid4().hex}.json", NEW)
    state._save(MaintenanceJournal(MaintenancePolicy(hour=hour, minute=0)))
    now = start
    controller = MaintenanceController(
        state, trigger=lambda: None, clock=lambda: now, rollback_reads_timezone=lambda: True,
    )
    runner = MaintenanceRunner(state, None, None, None, clock=lambda: now)
    started = []
    while now < end:
        if now in changes:
            controller.dispatch(MaintenanceRequest(
                "configure", uuid4().hex, ACTOR, True, hour, 0, changes[now],
            ))
        operation_id = runner.accept_automatic_if_due()
        if operation_id is not None:
            started.append(now)
            state.finish(operation_id, now=int(now.timestamp()))
        now += step
    return started


def _once_a_day(started, zones):
    for earlier, later in pairwise(started):
        assert later - earlier >= timedelta(hours=20)
    for key in zones:
        days = [moment.astimezone(types_module._zone(key)).date() for moment in started]
        assert len(days) == len(set(days)), (key, started)


def test_a_change_that_puts_now_inside_the_new_window_uses_it(tmp_path, capsys):
    # 13:10 UTC on 14 June is 01:10 on 15 June in Auckland: inside its 01:00 window.
    now = utc(2026, 6, 14, 13, 10)
    started = _timeline(tmp_path, now, now + timedelta(days=2), {now: "Pacific/Auckland"})
    assert started[0] == utc(2026, 6, 15, 13, 0)
    _once_a_day(started, ["Australia/Brisbane", "Pacific/Auckland"])


def test_the_state_records_the_window_a_change_used(tmp_path):
    path = tmp_path / "maintenance.json"
    _store(path, "Australia/Brisbane")
    state = MaintenanceState(path, NEW)
    state.configure(enabled=True, hour=1, minute=0, timezone="Pacific/Auckland", now=utc(2026, 6, 14, 13, 10))
    assert (state.journal.policy.timezone, state.journal.last_window) == ("Pacific/Auckland", "2026-06-15")
    state.configure(enabled=True, hour=1, minute=0, timezone="Australia/Perth", now=utc(2026, 6, 14, 13, 20))
    assert (state.journal.policy.timezone, state.journal.last_window) == ("Australia/Perth", "2026-06-15")


@pytest.mark.parametrize("zone", ["Pacific/Kiritimati", "Pacific/Auckland", "Australia/Perth", "Asia/Kolkata"])
def test_a_change_just_after_an_attempt_never_gives_a_second_that_day(tmp_path, zone):
    # The Brisbane window opens at 15:00 UTC; the change comes twenty minutes after its attempt.
    start = utc(2026, 6, 14, 14, 0)
    started = _timeline(tmp_path, start, start + timedelta(days=3), {utc(2026, 6, 14, 15, 20): zone})
    assert started[0] == utc(2026, 6, 14, 15, 0)
    _once_a_day(started, ["Australia/Brisbane", zone])


def test_the_twenty_hour_rule_holds_whatever_the_window_says():
    policy = MaintenancePolicy(hour=1, minute=0, timezone="Pacific/Kiritimati")
    inside = utc(2026, 6, 15, 11, 10)  # 01:10 on 16 June in Kiritimati
    assert policy.due(inside, None) is True
    assert policy.due(inside, None, int((inside - timedelta(hours=19, minutes=59)).timestamp())) is False
    assert policy.due(inside, None, int((inside - timedelta(hours=20)).timestamp())) is True


@pytest.mark.parametrize("first", [timedelta(hours=hours) for hours in range(0, 24, 3)])
@pytest.mark.parametrize("gap", [timedelta(minutes=10), timedelta(hours=2), timedelta(hours=7)])
def test_zone_hops_within_a_day_give_at_most_one_attempt_a_day(tmp_path, first, gap):
    start = utc(2026, 6, 14, 12, 0)
    changes = {start + first: "Pacific/Auckland", start + first + gap: "Australia/Perth"}
    started = _timeline(tmp_path, start, start + timedelta(days=3), changes)
    _once_a_day(started, ["Australia/Brisbane", "Pacific/Auckland", "Australia/Perth"])
    within = [moment for moment in started if moment < start + timedelta(hours=24)]
    assert len(within) <= 1


# --- daylight saving: once, for the window's whole length -----------------------


def test_a_window_in_the_spring_forward_gap_runs_once_for_thirty_minutes(tmp_path):
    policy = MaintenancePolicy(hour=2, minute=30, timezone="Australia/Sydney")
    # 02:30 never happens on 4 October 2026; the window opens at 03:00 AEDT, 16:00 UTC.
    opens = utc(2026, 10, 3, 16, 0)
    assert policy.window(opens)[:2] == (opens, opens + timedelta(minutes=30))
    assert policy.due(opens + timedelta(minutes=29, seconds=59), None) is True
    assert policy.due(opens + timedelta(minutes=30), None) is False
    assert _attempts(policy, opens - timedelta(hours=6), opens + timedelta(hours=6), tmp_path) == [opens]


def test_a_window_in_the_autumn_fold_runs_once_at_the_first_occurrence(tmp_path):
    policy = MaintenancePolicy(hour=2, minute=30, timezone="Australia/Sydney")
    # 02:30 happens twice on 5 April 2026: 15:30 UTC (AEDT), then 16:30 UTC (AEST).
    first = utc(2026, 4, 4, 15, 30)
    assert policy.window(first)[:2] == (first, first + timedelta(minutes=30))
    assert policy.due(first + timedelta(minutes=29, seconds=59), None) is True
    assert policy.due(first + timedelta(minutes=30), None) is False
    assert policy.due(utc(2026, 4, 4, 16, 40), None) is False
    assert _attempts(policy, first - timedelta(hours=6), first + timedelta(hours=6), tmp_path) == [first]


# --- the Updates page -----------------------------------------------------------


@pytest.fixture
def zone_page(app_config, monkeypatch, verifier, config, peer_credentials):
    """The Updates page, linked in-process to the new supervisor's request handler."""
    supervisor = _link(monkeypatch, _supervisor(daemon_module, NEW, config, monkeypatch))
    root = Path(app_config.data_dir.anchor)
    app = replace(app_config, maintenance_socket_path=root / "maintenance-fixture" / "control.sock")
    monkeypatch.setattr("strugglebus.operator_auth.load_password_verifier", lambda path: verifier)
    with TestClient(create_app(config=app), base_url="https://bus.lan", follow_redirects=False) as client:
        login(client)
        yield client, supervisor


ZONE_PATH = "/operator/updates/maintenance/timezone"
ORIGIN = {"Origin": "https://bus.lan"}


def _stored_zone(supervisor):
    return MaintenanceState(supervisor.config.state_path, NEW).journal.policy.timezone


def _change(client, zone, *, password=PASSWORD, token=None):
    preview = client.get(ZONE_PATH, params={"zone": zone})
    return client.post(
        ZONE_PATH,
        data={"csrf": token or csrf(preview), "zone": zone, "password": password},
        headers=ORIGIN,
    )


def test_the_page_offers_the_zones_the_supervisor_accepts(zone_page, monkeypatch):
    client, supervisor = zone_page
    _rollback(monkeypatch, supervisor.config)
    page = client.get("/operator/updates")
    assert page.status_code == 200
    assert 'name="zone" list="maintenance-zones" value="Australia/Brisbane"' in page.text
    assert '<option value="Australia/Sydney">' in page.text


def test_the_control_is_disabled_with_the_reason_when_the_probe_says_no(zone_page, monkeypatch):
    client, supervisor = zone_page
    _rollback(monkeypatch, supervisor.config, application_previous="0.2.78")
    page = client.get("/operator/updates")
    assert 'id="maintenance-zone" value="Australia/Brisbane" disabled' in page.text
    assert "Available after the next bus update." in page.text
    assert "A rollback could not read the new zone yet" in page.text
    assert "Go back to Brisbane time" not in page.text


def test_the_preview_shows_the_new_window_and_saves_nothing(zone_page, monkeypatch):
    client, supervisor = zone_page
    _rollback(monkeypatch, supervisor.config)
    before = _stored_zone(supervisor)
    preview = client.get(ZONE_PATH, params={"zone": "Australia/Sydney"})
    assert preview.status_code == 200
    assert "<dt>Next automatic window, Australia/Sydney time</dt><dd>01:00 on " in preview.text
    assert "<dt>The same moment in UTC</dt>" in preview.text
    assert 'name="password"' in preview.text
    assert _stored_zone(supervisor) == before == "Australia/Brisbane"


@pytest.mark.parametrize("zone", ["../etc/passwd", "/Australia/Sydney", "Not/AZone", "A" * 65])
def test_the_page_refuses_a_bad_key_before_anything_is_sent(zone_page, monkeypatch, zone):
    client, supervisor = zone_page
    _rollback(monkeypatch, supervisor.config)
    assert client.get(ZONE_PATH, params={"zone": zone}).status_code == 400
    assert _stored_zone(supervisor) == "Australia/Brisbane"


def test_a_confirmed_change_is_stored_and_audited(zone_page, monkeypatch, capsys):
    client, supervisor = zone_page
    _rollback(monkeypatch, supervisor.config)
    capsys.readouterr()
    response = _change(client, "Australia/Sydney")
    assert response.status_code == 200, response.text
    assert "The daily window is now in Australia/Sydney, instead of Australia/Brisbane." in response.text
    assert _stored_zone(supervisor) == "Australia/Sydney"
    assert supervisor.events == []
    line = capsys.readouterr().err
    assert line.startswith("maintenance-timezone-changed old=Australia/Brisbane new=Australia/Sydney operator=")
    assert line.endswith(" source=testclient\n")


def test_a_wrong_password_is_refused_and_audited(zone_page, monkeypatch, capsys):
    client, supervisor = zone_page
    _rollback(monkeypatch, supervisor.config)
    capsys.readouterr()
    response = _change(client, "Australia/Sydney", password="not the operator password")
    assert response.status_code >= 400
    assert _stored_zone(supervisor) == "Australia/Brisbane"
    assert capsys.readouterr().err == "maintenance-timezone-refused reason=password\n"


def test_a_bad_csrf_token_is_refused_and_audited(zone_page, monkeypatch, capsys):
    client, supervisor = zone_page
    _rollback(monkeypatch, supervisor.config)
    capsys.readouterr()
    response = _change(client, "Australia/Sydney", token="x" * 43)
    assert response.status_code >= 400
    assert _stored_zone(supervisor) == "Australia/Brisbane"
    assert capsys.readouterr().err == "maintenance-timezone-refused reason=csrf\n"


def test_a_change_a_rollback_could_not_read_is_explained(zone_page, monkeypatch):
    client, supervisor = zone_page
    _rollback(monkeypatch, supervisor.config, updater_previous="0.2.78")
    response = _change(client, "Australia/Sydney")
    assert response.status_code == 409
    assert "a rollback could not read the new zone" in response.text
    assert _stored_zone(supervisor) == "Australia/Brisbane"


def test_back_to_brisbane_is_offered_when_a_change_is_not(zone_page, monkeypatch):
    client, supervisor = zone_page
    _rollback(monkeypatch, supervisor.config)
    assert _change(client, "Australia/Sydney").status_code == 200
    _rollback(monkeypatch, supervisor.config, application_previous="0.2.78")
    page = client.get("/operator/updates")
    assert "Go back to Brisbane time" in page.text
    assert "Hour in Australia/Sydney (0-23)" in page.text
    assert _change(client, "Australia/Brisbane").status_code == 200
    assert _stored_zone(supervisor) == "Australia/Brisbane"
