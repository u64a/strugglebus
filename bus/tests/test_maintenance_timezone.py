"""Release A of the site time zone: the supervisor and the application read a zone.

Nothing sends one, and the supervisor refuses any change of zone: release A reads,
release B writes. "Old" here means the maintenance modules exactly as released in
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
from pathlib import Path
from types import SimpleNamespace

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
        pytest.param("Australia/Sydney", "Australia/Brisbane", id="sydney-to-brisbane"),
        pytest.param("Australia/Sydney", "Europe/London", id="sydney-to-london"),
    ],
)
async def test_supervisor_refuses_any_change_of_zone_and_keeps_everything(handler, stored, sent):
    _store(handler.config.state_path, stored, last_window="2026-06-14")
    before = handler.config.state_path.read_bytes()

    writer = await handler.handle(_zoned_configure(sent))

    assert writer.reply() == {"version": 1, "ok": False, "error": "invalid_request", "status": None}
    # The policy, the journal and the "window used today" are byte for byte as they were.
    assert handler.config.state_path.read_bytes() == before
    assert "trigger" not in handler.events


@pytest.mark.parametrize("stored", ["Australia/Brisbane", "Australia/Sydney"])
async def test_configure_may_carry_the_zone_already_stored(handler, stored):
    _store(handler.config.state_path, stored, last_window="2026-06-14")

    status = response_from_json((await handler.handle(_zoned_configure(stored))).reply())

    assert (status.policy.enabled, status.policy.hour, status.policy.minute) == (False, 4, 30)
    assert (status.policy.timezone, status.last_window) == (stored, "2026-06-14")


def test_controller_refuses_a_change_of_zone_without_writing_or_logging(tmp_path, capsys):
    path = tmp_path / "maintenance.json"
    policy = _store(path, "Australia/Brisbane", last_window="2026-06-14")
    before = path.read_bytes()
    state = MaintenanceState(path, "0.2.79")
    controller = MaintenanceController(state, trigger=lambda: None, clock=lambda: utc(2026, 6, 15, 0, 10))

    with pytest.raises(MaintenanceError, match="invalid_request"):
        controller.dispatch(MaintenanceRequest("configure", OPERATION, ACTOR, True, 1, 0, "Europe/London"))

    assert path.read_bytes() == before
    assert state.journal == MaintenanceJournal(policy, "2026-06-14")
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
