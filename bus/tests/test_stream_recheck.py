"""A stream's periodic access re-check retries a busy database, never a refusal."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from types import SimpleNamespace

import pytest

from strugglebus.errors import (
    AgentAccessFrozenError,
    CredentialNotFoundError,
    RoeAcknowledgementRequiredError,
    StorageError,
)
from strugglebus.routes import streams
from strugglebus.satellite import SITE_CERT_HEADER

MADE_UP_KEY = "made-up-credential-value-for-tests"


class _Lines(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


@pytest.fixture
def log_lines(monkeypatch):
    # Another test's logging configuration may have disabled or raised this logger.
    monkeypatch.setattr(streams.LOGGER, "disabled", False)
    level = streams.LOGGER.level
    streams.LOGGER.setLevel(logging.INFO)
    handler = _Lines()
    streams.LOGGER.addHandler(handler)
    try:
        yield handler.lines
    finally:
        streams.LOGGER.removeHandler(handler)
        streams.LOGGER.setLevel(level)


@pytest.fixture
def sleeps(monkeypatch) -> list[float]:
    waited: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        waited.append(seconds)

    monkeypatch.setattr(streams.asyncio, "sleep", fake_sleep)
    return waited


def _locked() -> StorageError:
    try:
        raise sqlite3.OperationalError("database is locked")
    except sqlite3.Error as error:
        try:
            raise StorageError("SQLite operation failed") from error
        except StorageError as wrapped:
            return wrapped


def _failing(failures: int, then):
    calls = {"n": 0}

    def call(*args):
        calls["n"] += 1
        if calls["n"] <= failures:
            raise _locked()
        return then(*args) if callable(then) else then

    call.calls = calls
    return call


def _agent_revalidate(*, status=None, active=None, receipt=None, admits=None, site=False):
    state = SimpleNamespace(
        access_freeze_service=SimpleNamespace(
            status=status or (lambda: SimpleNamespace(frozen=False))
        ),
        agent_service=SimpleNamespace(
            store=SimpleNamespace(credential_is_active=active or (lambda a, c: True))
        ),
        roe_service=SimpleNamespace(require_current_receipt=receipt or (lambda a, c: None)),
        satellite_service=SimpleNamespace(admits=admits or (lambda f: True)),
    )
    headers = {SITE_CERT_HEADER: "c" * 64} if site else {}
    request = SimpleNamespace(headers=headers, app=SimpleNamespace(state=state))
    identity = SimpleNamespace(
        agent=SimpleNamespace(id="agent-id", name="ad-lab"),
        credential=SimpleNamespace(id="credential-id", key=MADE_UP_KEY),
    )
    return streams._agent_revalidator(request, identity)


def _mobile_revalidate(authorize_device):
    state = SimpleNamespace(mobile_service=SimpleNamespace(authorize_device=authorize_device))
    request = SimpleNamespace(headers={}, app=SimpleNamespace(state=state))
    identity = SimpleNamespace(
        device_id="device-id", device_label="chris-phone", credential_id=MADE_UP_KEY,
    )
    return streams._mobile_revalidator(request, identity)


def test_one_busy_check_then_success_keeps_the_agent_stream_open(log_lines, sleeps) -> None:
    status = _failing(1, SimpleNamespace(frozen=False))

    assert asyncio.run(_agent_revalidate(status=status)()) is None

    assert status.calls["n"] == 2
    assert sleeps == [0.5]
    assert log_lines == [
        "stream access re-check failed (attempt 1 of 3) for agent 'ad-lab': database is locked"
    ]


def test_three_busy_checks_end_the_agent_stream_as_unavailable(log_lines, sleeps) -> None:
    active = _failing(3, True)

    denial = asyncio.run(_agent_revalidate(active=active)())

    assert denial == (
        "event: agent_access_unavailable\n"
        'data: {"detail":"agent access is unavailable"}\n\n'
    )
    assert active.calls["n"] == 3
    assert sleeps == [0.5, 2.0]
    assert [line.split(" for ")[0] for line in log_lines] == [
        f"stream access re-check failed (attempt {n} of 3)" for n in (1, 2, 3)
    ]
    for line in log_lines:
        assert MADE_UP_KEY not in line
        assert "credential-id" not in line


def _raise(error: Exception):
    def call(*args):
        raise error

    return call


@pytest.mark.parametrize(
    ("overrides", "event"),
    [
        ({"status": lambda: SimpleNamespace(frozen=True)}, "agent_access_frozen"),
        ({"active": lambda a, c: False}, "credential_inactive"),
        ({"active": _raise(CredentialNotFoundError("gone"))}, "credential_inactive"),
        (
            {"receipt": _raise(RoeAcknowledgementRequiredError("receipt"))},
            "roe_acknowledgement_required",
        ),
        ({"admits": lambda f: False, "site": True}, "satellite_site_revoked"),
        ({"status": _raise(AgentAccessFrozenError("frozen"))}, "agent_access_frozen"),
    ],
)
def test_refusals_end_the_agent_stream_at_once_without_retry(
    overrides, event, log_lines, sleeps
) -> None:
    denial = asyncio.run(_agent_revalidate(**overrides)())

    assert denial.startswith(f"event: {event}\n")
    assert sleeps == []
    assert log_lines == []


def test_mobile_stream_retries_a_busy_check_and_logs_the_device(log_lines, sleeps) -> None:
    authorize = _failing(2, True)

    assert asyncio.run(_mobile_revalidate(authorize)()) is None

    assert sleeps == [0.5, 2.0]
    assert log_lines == [
        f"stream access re-check failed (attempt {n} of 3) for device 'chris-phone': "
        "database is locked"
        for n in (1, 2)
    ]
    assert all(MADE_UP_KEY not in line for line in log_lines)


def test_mobile_stream_ends_as_unavailable_after_three_busy_checks(log_lines, sleeps) -> None:
    denial = asyncio.run(_mobile_revalidate(_failing(3, True))())

    assert denial.startswith("event: agent_access_unavailable\n")
    assert len(log_lines) == 3


def test_a_revoked_mobile_device_ends_the_stream_without_retry(log_lines, sleeps) -> None:
    denial = asyncio.run(_mobile_revalidate(lambda c: False)())

    assert denial.startswith("event: credential_inactive\n")
    assert sleeps == []
    assert log_lines == []


def test_the_wait_between_checks_does_not_block_the_event_loop(monkeypatch) -> None:
    monkeypatch.setattr(streams, "RECHECK_DELAYS", (0.05, 0.05))
    revalidate = _agent_revalidate(status=_failing(2, SimpleNamespace(frozen=False)))
    ticks: list[int] = []

    async def ticker() -> None:
        while True:
            ticks.append(1)
            await asyncio.sleep(0.01)

    async def main() -> str | None:
        task = asyncio.create_task(ticker())
        try:
            return await revalidate()
        finally:
            task.cancel()

    assert asyncio.run(main()) is None
    assert len(ticks) >= 3
