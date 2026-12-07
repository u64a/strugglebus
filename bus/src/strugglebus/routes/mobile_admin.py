"""Operator management from an enrolled device.

The owner chose to let an enrolled, granted device do what the console does:
list agents, devices and service principals, and unblock, retire, rotate and
revoke them. These restore or mint authority, which the containment
confirmations in ``routes/mobile.py`` never do, so they follow the device
enrollment routes instead: the per-device write grant, released on the device
by user presence, is the authorisation, and every write is audited as
``device:<label>;human:<human id>``: the device, and beside it the human who
owns it.

Each write names the exact target the owner was shown - its identifier, name
and version - and is refused if any of the three no longer matches, the same
binding the console's control form uses. Lists are operator-class reads and
need only the device credential, like every other monitor read.
"""

from __future__ import annotations

import asyncio
import functools
import re
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import Response

from strugglebus import __version__, audit_feed, bus_events, server_log
from strugglebus.errors import (
    AgentAccessFrozenError,
    AgentNotFoundError,
    ConfigurationError,
    CredentialConflictError,
    CredentialLimitError,
    CredentialNotFoundError,
    DomainValidationError,
    DuplicateAgentNameError,
    ServicePrincipalNotFoundError,
    StorageError,
)
from strugglebus.auth import mint_human_invite
from strugglebus.maintenance_types import MaintenanceStatus
from strugglebus.models import Agent, LifecycleActor, MobileIdentity, ServicePrincipal
from strugglebus.offboarding import OffboardingRecordClosedError, OffboardingRecordNotFoundError
from strugglebus.operator_updates import UpdateConsole
from strugglebus.selfhost_updates import SelfHostUpdates
from strugglebus.site_documents import decode_document
from strugglebus.store._host_enrollment import HostEnrollmentRecord
from strugglebus.update_types import UpdateDiscovery, UpdateError, UpdateOperation, UpdateStatus
from strugglebus.routes.dependencies import _secret_response_headers
from strugglebus.routes.schemas import (
    BusStatusOperation,
    BusStatusUpdates,
    BusStatusWindow,
    MobileAdminActionOption,
    MobileAdminControlResponse,
    MobileAgentControlRequest,
    MobileBusStatusResponse,
    MobileDisplayNameRequest,
    MobileFullLogRequest,
    MobileFleetOffer,
    MobileFleetOffersResponse,
    MobileGrantRequest,
    MobileHostHistoryResponse,
    MobileHostMarkRequest,
    MobileHostsResponse,
    MobileHostStatus,
    MobileHuman,
    MobileHumansResponse,
    MobileInvite,
    MobileInviteCreated,
    MobileInviteRequest,
    MobileInvitesResponse,
    MobileRemoveHumanRequest,
    MobileRemoveHumanResponse,
    MobileLogEntry,
    MobileLogResponse,
    MobileManagedAgentResponse,
    MobileManagedAgentWithCreatorResponse,
    MobileManagedDeviceResponse,
    MobileManagedServicePrincipalResponse,
    MobileOffboardingEntryResponse,
    MobileOffboardingRecord,
    MobileOffboardingRecordsRequest,
    MobileOffboardingRecordsResponse,
    MobileOffboardingRequest,
    MobileOffboardingStarted,
    MobileOffboardingTrailEntry,
    MobileOffboardingTrailResponse,
    MobileServicePrincipalControlRequest,
    MobileSiteDocumentRequest,
    SiteDocumentResponse,
)

if TYPE_CHECKING:
    from strugglebus.store import SQLiteStore


#: What the owner reads before approving. Written as the effect, not the verb.
AGENT_ACTION_EFFECTS = {
    "block": (
        "Block this agent. It loses access immediately; history, keys and "
        "cursors are kept, and it can be unblocked later."
    ),
    "unblock": (
        "Unblock this agent. Its existing credentials work again straight "
        "away."
    ),
    "retire": (
        "Retire this agent permanently. Its credentials are revoked, its name "
        "stays reserved, and it cannot be brought back; a replacement is a "
        "new agent with a new name."
    ),
}
_AGENT_ACTIONS_BY_STATE = {
    "enabled": ("block", "retire"),
    "blocked": ("unblock", "retire"),
}

SPN_ACTION_EFFECTS = {
    "block": (
        "Block this service principal. It can no longer onboard agents until "
        "it is unblocked. Agents it already onboarded are not changed."
    ),
    "unblock": "Unblock this service principal. It can onboard agents again.",
    "rotate": (
        "Replace this service principal's credential. The current secret "
        "stops working and the new one is shown once."
    ),
    "revoke": (
        "Revoke this service principal permanently. Its credential stops "
        "working and it cannot be restored. Agents it already onboarded are "
        "not changed."
    ),
}
_SPN_ACTIONS_BY_STATUS = {
    "enabled": ("block", "rotate", "revoke"),
    "blocked": ("unblock", "revoke"),
}

_DEVICE_REVOKE_EFFECT = (
    "Permanently revoke this device. Its read credential and write grant both "
    "stop working immediately, and the label can never be reused. Uses the "
    "revoke-device confirmation."
)


def _timestamp(value: object) -> datetime | None:
    return datetime.fromisoformat(value) if isinstance(value, str) else None


def _options(actions: tuple[str, ...], effects: dict[str, str]) -> list[MobileAdminActionOption]:
    return [MobileAdminActionOption(action=action, effect=effects[action]) for action in actions]


def _agent_response(agent: Agent) -> MobileManagedAgentResponse:
    return MobileManagedAgentResponse(
        id=agent.id,
        name=agent.name,
        description=agent.description,
        host=agent.host,
        state=agent.state,
        credential_epoch=agent.credential_epoch,
        created_at=agent.created_at,
        last_seen_at=agent.last_seen_at,
        blocked_at=agent.blocked_at,
        retired_at=agent.revoked_at,
        actions=_options(_AGENT_ACTIONS_BY_STATE.get(agent.state, ()), AGENT_ACTION_EFFECTS),
    )


def _spn_response(
    principal: ServicePrincipal, host: HostEnrollmentRecord | None = None,
) -> MobileManagedServicePrincipalResponse:
    return MobileManagedServicePrincipalResponse(
        host_redeem_request_id=None if host is None else host.redeem_request_id,
        host_redeemed_from=None if host is None else host.redeemed_from,
        host_redeemed_at=None if host is None else host.redeemed_at,
        id=principal.id,
        name=principal.name,
        agent_name_prefix=principal.agent_name_prefix,
        status=principal.status,
        version=principal.version,
        created_at=principal.created_at,
        blocked_at=principal.blocked_at,
        revoked_at=principal.revoked_at,
        actions=_options(_SPN_ACTIONS_BY_STATUS.get(principal.status, ()), SPN_ACTION_EFFECTS),
    )


def _document_subject(row: dict[str, object]) -> str | None:
    if row["document"] is None:
        return None
    return f"{row['document']} serial {row['serial']}"


def _audit_subject(row: dict[str, object]) -> str | None:
    """What an audit row is about: the first of these it has."""

    candidates = (
        row["agent_name"], row["spn_id"], row["agent_id"], row["credential_id"],
        row["host_prefix"], _document_subject(row),
    )
    return next((str(value) for value in candidates if value), None)


def _event_entry(stored: bus_events.StoredEvent) -> MobileLogEntry:
    """A stored event as a log row. Its source says where it came from; a host's are its own claims."""

    event = stored.event
    return MobileLogEntry(
        ts=stored.received_at, source=event.source, level=event.level, event=event.type,
        subject=event.subject or None, actor=None, status=None, remote_address=None,
        detail=bus_events.detail(event),
    )


def _audit_entry(row: dict[str, object]) -> MobileLogEntry:
    moment = datetime.fromisoformat(str(row["ts"]))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)

    actor = ":".join(str(part) for part in (row["actor_type"], row["actor_id"]) if part)
    return MobileLogEntry(
        ts=moment,
        source="audit",
        level="info",
        event=str(row["event"]),
        subject=_audit_subject(row),
        actor=actor or None,
        status=None,
        remote_address=None,
        detail=str(row["table"]).removesuffix("_audit").replace("_", " "),
    )


def _failure(error: Exception) -> HTTPException:
    if isinstance(error, CredentialNotFoundError):
        # Raised by the device revalidation: the device or its credential died
        # between the grant check and the write.
        return HTTPException(status_code=401, detail=str(error))
    if isinstance(error, (AgentNotFoundError, ServicePrincipalNotFoundError)):
        return HTTPException(status_code=404, detail=str(error))
    if isinstance(error, (CredentialConflictError, CredentialLimitError)):
        return HTTPException(
            status_code=409,
            detail="The target changed or a limit was reached. Reload the list "
            "before trying again.",
        )
    if isinstance(error, (ConfigurationError, DomainValidationError)):
        return HTTPException(status_code=422, detail=str(error))
    if isinstance(error, AgentAccessFrozenError):
        return HTTPException(
            status_code=503,
            detail="agent access is frozen; this action restores or creates "
            "access and is refused until the freeze is cleared",
        )
    if isinstance(error, StorageError):
        return HTTPException(status_code=503, detail=str(error))
    raise error


_CONTROL_ERRORS = (
    AgentAccessFrozenError, AgentNotFoundError, ConfigurationError,
    CredentialConflictError, CredentialLimitError, CredentialNotFoundError,
    DomainValidationError, ServicePrincipalNotFoundError, StorageError,
)

_CONTROL_RESPONSES = {
    401: {"description": "Write grant or device is not valid"},
    404: {"description": "Target not found"},
    409: {"description": "Target changed since it was listed"},
    422: {"description": "Action is not valid for this target"},
    503: {"description": "Agent access is frozen"},
}


# ---- Bus status (B-140a) ---------------------------------------------------

#: How long the route waits for the updater, in all, before answering without it.
UPDATER_SECONDS = 2.0
#: An operation that ended longer ago than this is history, not news.
JUST_ENDED_SECONDS = 3600
#: A self-hosted updater's word for its last check, as the bus's own code. Anything else is unknown.
_SELFHOST_RESULTS = {
    "current": "up-to-date", "updated": "updated", "off": "off",
    "unreachable": "source-unreachable", "invalid": "release-refused", "failed": "install-failed",
}
_VERSION = re.compile(r"(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})")


_SHORT_CODE = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


def _code(value: str) -> str:
    return value.replace("_", "-")


def _check_error(error: str) -> str:
    """The updater's check error as a short code, or check-failed when it is anything else."""
    code = _code(error)
    return code if len(code) <= 32 and _SHORT_CODE.fullmatch(code) else "check-failed"


def _at(seconds: int | None) -> datetime | None:
    return None if seconds is None else datetime.fromtimestamp(seconds, UTC)


def _schema_version(store: SQLiteStore) -> int:
    with store._read_transaction() as connection:
        return int(connection.execute("PRAGMA user_version").fetchone()[0])


def _found(discovery: UpdateDiscovery) -> str:
    if discovery.candidate is not None:
        return "update-available"
    if discovery.blocked_version is not None:
        return "blocked"
    return "up-to-date" if discovery.complete else "incomplete"


def _check_failed_since(operation: UpdateOperation | None, checked: int | None) -> bool:
    """Whether the worker's last operation is a check that failed after its last observation."""
    return (
        operation is not None and operation.action == "check" and operation.error is not None
        and (checked is None or (operation.finished_at or 0) >= checked)
    )


def _last_check(status: UpdateStatus | None) -> tuple[datetime | None, str | None]:
    """When the worker last looked for a release, and what it found, as a code."""
    if status is None:
        return None, None
    observation, operation = status.observation, status.operation
    checked = None if observation is None else observation.checked_at
    if _check_failed_since(operation, checked):
        return _at(operation.finished_at), _check_error(operation.error)
    if observation is None:
        return None, None
    return _at(checked), _found(observation.discovery)


def _known_operations(
    status: UpdateStatus | None, maintenance: MaintenanceStatus | None,
) -> list[tuple[int, str, str, int | None]]:
    """Each operation the two services report: when it started, its action, phase and end."""
    known = []
    if maintenance is not None and maintenance.attempt is not None:
        attempt = maintenance.attempt
        known.append((attempt.started_at, "install", attempt.phase, attempt.finished_at))
    if status is not None and status.operation is not None:
        operation = status.operation
        known.append((operation.started_at, operation.action, operation.phase, operation.finished_at))
    return known


def _operation(
    status: UpdateStatus | None, maintenance: MaintenanceStatus | None, now: float,
) -> BusStatusOperation | None:
    """The operation running, else the latest that ended within JUST_ENDED_SECONDS."""
    known = _known_operations(status, maintenance)
    running = [entry for entry in known if entry[3] is None]
    recent = [entry for entry in known if entry[3] is not None and now - entry[3] <= JUST_ENDED_SECONDS]
    chosen = running or recent
    if not chosen:
        return None
    _, action, phase, finished = max(chosen, key=lambda entry: entry[0])
    return BusStatusOperation(action=action, phase=phase, finished_at=_at(finished))


def _available_version(status: UpdateStatus | None) -> str | None:
    """The version prepared, else the one the last check found."""
    if status is None:
        return None
    if status.prepared is not None:
        return status.prepared.candidate.version
    observation = status.observation
    candidate = None if observation is None else observation.discovery.candidate
    return None if candidate is None else candidate.version


def _state(status: UpdateStatus | None, maintenance: MaintenanceStatus | None) -> str:
    attempt = None if maintenance is None else maintenance.attempt
    if attempt is not None and attempt.phase in {"accepted", "running"}:
        return "installing"
    return "idle" if status is None else _code(status.state)


def _window(maintenance: MaintenanceStatus | None) -> BusStatusWindow | None:
    if maintenance is None:
        return None
    policy = maintenance.policy
    return BusStatusWindow(
        days=["daily"], start=f"{policy.hour:02d}:{policy.minute:02d}", timezone=policy.timezone,
    )


def _managed_updates(
    status: UpdateStatus | None, maintenance: MaintenanceStatus | None, now: float,
) -> BusStatusUpdates:
    """An Ansible install: the update worker and the maintenance supervisor."""
    checked_at, result = _last_check(status)
    return BusStatusUpdates(
        automatic=maintenance is not None and maintenance.policy.enabled,
        state=_state(status, maintenance), last_check_at=checked_at, last_check_result=result,
        available_version=_available_version(status),
        operation=_operation(status, maintenance, now), window=_window(maintenance),
    )


def _selfhost_updates(selfhost: SelfHostUpdates) -> BusStatusUpdates | None:
    """A self-hosted install's updater, from the files it shares with the bus; None if it has none."""
    if not selfhost.available():
        return None
    check = selfhost.last_check()
    available = None
    if check is not None and _VERSION.fullmatch(check.latest_version) and check.latest_version != __version__:
        available = check.latest_version
    return BusStatusUpdates(
        automatic=selfhost.enabled(), state="idle",
        last_check_at=None if check is None else check.checked_at,
        last_check_result=None if check is None else _SELFHOST_RESULTS.get(check.result, "unknown"),
        available_version=available, operation=None, window=None,
    )


async def _read_updates(console: UpdateConsole) -> tuple[BusStatusUpdates | None, str | None]:
    selfhost = await asyncio.to_thread(_selfhost_updates, console.selfhost)
    if selfhost is not None:
        return selfhost, None
    if console.client is None and console.maintenance is None:
        return None, "not-self-updating"
    status = None if console.client is None else await console.client.status()
    maintenance = None if console.maintenance is None else await console.maintenance.status()
    return _managed_updates(status, maintenance, time.time()), None


async def _bus_updates(console: object) -> tuple[BusStatusUpdates | None, str | None]:
    """The updater's state, or why there is none, as a code. Never slower than UPDATER_SECONDS."""
    if not isinstance(console, UpdateConsole):
        return None, "updater-unreachable"
    try:
        async with asyncio.timeout(UPDATER_SECONDS):
            return await _read_updates(console)
    except TimeoutError:
        return None, "timeout"
    except UpdateError as error:
        return None, "timeout" if error.code == "timeout" else "updater-unreachable"
    except Exception:
        # Whatever went wrong, its text stays here: a device is told only that the updater could not be read.
        return None, "updater-unreachable"


def add_mobile_admin_routes(router: APIRouter) -> None:
    def _identity(request: Request) -> MobileIdentity:
        identity = getattr(request.state, "mobile_identity", None)
        if identity is None:
            raise HTTPException(
                status_code=401,
                detail="mobile authentication required",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return identity

    async def _require_write_grant(
        request: Request, identity: MobileIdentity, grant_secret: str
    ) -> None:
        if not await asyncio.to_thread(
            request.app.state.mobile_service.verify_write_grant,
            device_id=identity.device_id,
            secret=grant_secret,
        ):
            raise HTTPException(
                status_code=401, detail="write grant is not valid for this device"
            )

    def _device_actor(request: Request, identity: MobileIdentity) -> LifecycleActor:
        service = request.app.state.mobile_service
        checking = False

        def still_live() -> None:
            # Runs under the writer lock, so a device revoked after the grant
            # check cannot land the write. The store re-validates the actor on
            # every transaction of an operator operation, including the reads
            # below, so the check must not re-enter itself.
            nonlocal checking
            if checking:
                return
            checking = True
            try:
                if not service.authorize_device(identity.credential_id):
                    raise CredentialNotFoundError(
                        "device credential is no longer active"
                    )
                if not service.device_is_enabled(identity.device_id):
                    raise CredentialNotFoundError("device is no longer enabled")
            finally:
                checking = False

        return LifecycleActor(
            actor_type="remote-admin",
            actor_id=identity.actor_id,
            revalidate=still_live,
        )

    async def _operator_operation(request: Request, actor: LifecycleActor, function):
        store = request.app.state.agent_service.store

        def run():
            token = store.begin_operator_operation(actor)
            try:
                return function()
            finally:
                store.end_operator_operation(token)

        return await asyncio.to_thread(run)

    # ---- Worker hosts ----------------------------------------------------

    def _hosts(request: Request, *, admin: bool) -> MobileHostsResponse:
        service = request.app.state.host_status_service
        return MobileHostsResponse(
            now=service.now(),
            hosts=[
                MobileHostStatus(
                    agent_id=host.agent_id, agent=host.agent, marked_at=host.marked_at,
                    received_at=host.received_at, snapshot=host.snapshot,
                )
                for host in service.latest(admin=admin)
            ],
        )

    @router.get("/api/mobile/hosts/status", response_model=MobileHostsResponse)
    async def mobile_hosts_status(request: Request) -> MobileHostsResponse:
        """What every worker host last reported, for any enrolled device.

        The account a host runs as, whether that account is its own, its
        warnings, its channel, its limits, the detail behind its problem,
        which sign-in its Copilot uses, the tools it installed, and each
        running worker's task id, name and start time are left out: those
        are for an administrator, on ``POST /api/mobile/admin/hosts/status``.
        """

        _identity(request)
        try:
            return await asyncio.to_thread(_hosts, request, admin=False)
        except StorageError as error:
            raise HTTPException(status_code=503, detail=str(error)) from None

    @router.post("/api/mobile/admin/hosts/status", response_model=MobileHostsResponse)
    async def mobile_admin_hosts_status(
        request: Request, payload: MobileGrantRequest, response: Response,
    ) -> MobileHostsResponse:
        """What every worker host last reported, whole, for an administrator.

        A read, sent as a POST so the grant travels in the body and never in an
        address or a header that a log might keep.
        """

        identity = _identity(request)
        await _require_write_grant(request, identity, payload.grant_secret)
        _secret_response_headers(response)
        try:
            return await asyncio.to_thread(_hosts, request, admin=True)
        except StorageError as error:
            raise HTTPException(status_code=503, detail=str(error)) from None

    @router.post("/api/mobile/admin/hosts/fleet-offers", response_model=MobileFleetOffersResponse)
    async def mobile_admin_fleet_offers(
        request: Request, payload: MobileGrantRequest, response: Response,
    ) -> MobileFleetOffersResponse:
        """The fleets worker hosts say they already accept, for an administrator.

        Offered only while the bus holds no fleet. Nothing here is verified:
        the App checks each signature against the signer keys it holds, and
        publishes one unchanged through the site-document route. A read, sent
        as a POST so the grant travels in the body.
        """

        identity = _identity(request)
        await _require_write_grant(request, identity, payload.grant_secret)
        _secret_response_headers(response)
        try:
            held, offers = await asyncio.to_thread(request.app.state.fleet_offer_service.offers)
        except StorageError as error:
            raise HTTPException(status_code=503, detail=str(error)) from None
        return MobileFleetOffersResponse(
            held=held,
            offers=[
                MobileFleetOffer(
                    agent_id=offer.agent_id, agent=offer.agent, serial=offer.serial,
                    fleet=offer.fleet, sig=offer.sig, received_at=offer.received_at,
                )
                for offer in offers
            ],
        )

    @router.get(
        "/api/mobile/hosts/{agent_id}/status/history",
        response_model=MobileHostHistoryResponse,
        responses={404: {"description": "Not a marked worker host"}},
    )
    async def mobile_host_history(
        request: Request,
        agent_id: str,
        since: Annotated[datetime | None, Query()] = None,
    ) -> MobileHostHistoryResponse:
        """Up to twelve hours of one host's samples, oldest first, for charts."""

        _identity(request)
        if since is not None and since.tzinfo is None:
            raise HTTPException(status_code=422, detail="since must name its time zone")
        service = request.app.state.host_status_service
        try:
            samples = await asyncio.to_thread(service.history, agent_id, since)
        except StorageError as error:
            raise HTTPException(status_code=503, detail=str(error)) from None
        if samples is None:
            raise HTTPException(status_code=404, detail="not a worker host")
        return MobileHostHistoryResponse(now=service.now(), agent_id=agent_id, samples=samples)

    @router.post(
        "/api/mobile/admin/agents/{agent_id}/host",
        response_model=MobileAdminControlResponse,
        responses=_CONTROL_RESPONSES,
    )
    async def mobile_admin_host_mark(
        request: Request,
        agent_id: str,
        payload: MobileHostMarkRequest,
        response: Response,
    ) -> MobileAdminControlResponse:
        """Mark an agent as a worker host, or take the mark away.

        Only a marked agent may report host status and host events. A host
        enrolled with a host code is marked by the bus when it registers; this
        is for a host enrolled before that, and for one that is a host no
        longer. Taking the mark away also removes its stored status. Both work
        during a freeze: the mark lets a machine report, and gives it no access.
        """

        identity = _identity(request)
        await _require_write_grant(request, identity, payload.grant_secret)
        actor = _device_actor(request, identity)
        store = request.app.state.agent_service.store
        marked = payload.action == "mark"

        def run():
            return store.set_host_mark(
                agent_id, marked=marked, expected_name=payload.expected_name,
                reason=payload.reason, request_id=payload.request_id, actor=actor,
                changed_at=datetime.now(UTC),
            )

        try:
            name, applied = await _operator_operation(request, actor, run)
        except _CONTROL_ERRORS as error:
            raise _failure(error) from None
        _secret_response_headers(response)
        state = "a worker host" if marked else "not a worker host"
        return MobileAdminControlResponse(
            action=payload.action, target_id=agent_id, target_label=name,
            applied=applied, state=state,
            detail=f"Agent is now {state}." if applied else f"Nothing changed. Agent is {state}.",
        )

    # ---- Lists -----------------------------------------------------------

    @router.get(
        "/api/mobile/admin/agents",
        response_model=list[MobileManagedAgentResponse],
    )
    async def mobile_admin_agents(
        request: Request,
        state: Annotated[
            str, Query(pattern="^(managed|enabled|blocked|retired|all)$")
        ] = "managed",
        after: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 200,
    ) -> list[MobileManagedAgentResponse]:
        """The managed roster by name, with the actions each state allows.

        Unlike ``/api/mobile/agents`` this includes blocked and retired
        agents. ``after`` is the last name of the previous page.
        """

        _identity(request)
        try:
            agents = await asyncio.to_thread(
                functools.partial(
                    request.app.state.agent_service.list_managed_agents,
                    state=state, after_name=after, limit=limit,
                    require_access=False,
                )
            )
        except DomainValidationError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        return [_agent_response(agent) for agent in agents]

    @router.post(
        "/api/mobile/admin/agents",
        response_model=list[MobileManagedAgentWithCreatorResponse],
    )
    async def mobile_admin_agents_with_creators(
        request: Request,
        payload: MobileGrantRequest,
        response: Response,
        state: Annotated[
            str, Query(pattern="^(managed|enabled|blocked|retired|all)$")
        ] = "managed",
        after: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 200,
    ) -> list[MobileManagedAgentWithCreatorResponse]:
        """The GET's roster, with who created each agent, for an administrator.

        A read, sent as a POST so the grant travels in the body and never in an
        address or a header that a log might keep. Both creator fields are null
        for an agent with no record of who created it.
        """

        identity = _identity(request)
        await _require_write_grant(request, identity, payload.grant_secret)
        _secret_response_headers(response)
        try:
            rows = await asyncio.to_thread(
                functools.partial(
                    request.app.state.agent_service.list_managed_agents_with_creators,
                    state=state, after_name=after, limit=limit,
                    require_access=False,
                )
            )
        except DomainValidationError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        except StorageError as error:
            raise HTTPException(status_code=503, detail=str(error)) from None
        return [
            MobileManagedAgentWithCreatorResponse(
                **_agent_response(agent).model_dump(),
                creator_principal_type=creator_type,
                creator_principal_id=creator_id,
            )
            for agent, creator_type, creator_id in rows
        ]

    @router.get(
        "/api/mobile/admin/devices",
        response_model=list[MobileManagedDeviceResponse],
    )
    async def mobile_admin_devices(request: Request) -> list[MobileManagedDeviceResponse]:
        """Every enrolled device, including revoked ones, by label."""

        identity = _identity(request)
        devices = await asyncio.to_thread(request.app.state.mobile_service.list_devices)
        return [
            MobileManagedDeviceResponse(
                id=str(device["id"]),
                label=str(device["label"]),
                status=str(device["status"]),
                created_at=_timestamp(device["created_at"]),
                last_seen_at=_timestamp(device["last_seen_at"]),
                revoked_at=_timestamp(device["revoked_at"]),
                has_write_grant=int(device["active_write_grants"]) > 0,
                this_device=device["id"] == identity.device_id,
                actions=(
                    [MobileAdminActionOption(action="revoke-device", effect=_DEVICE_REVOKE_EFFECT)]
                    if device["status"] == "enabled" else []
                ),
            )
            for device in devices
        ]

    @router.get(
        "/api/mobile/admin/service-principals",
        response_model=list[MobileManagedServicePrincipalResponse],
    )
    async def mobile_admin_service_principals(
        request: Request,
    ) -> list[MobileManagedServicePrincipalResponse]:
        _identity(request)
        principals = await asyncio.to_thread(request.app.state.spn_service.list)
        hosts = await asyncio.to_thread(
            request.app.state.host_enrollment_service.records,
        )
        return [_spn_response(principal, hosts.get(principal.id)) for principal in principals]

    # ---- Logs ------------------------------------------------------------

    def _log(request: Request, limit: int, *, admin: bool) -> MobileLogResponse:
        store = request.app.state.agent_service.store
        entries = [_audit_entry(row) for row in audit_feed.recent(store, limit)]
        entries += [MobileLogEntry(**entry) for entry in server_log.RECENT.recent(limit)]
        # Stored events outlast a restart, which the two sources above do not.
        entries += [_event_entry(stored) for stored in request.app.state.event_log.recent(limit, admin=admin)]
        entries.sort(key=lambda entry: entry.ts, reverse=True)
        installed = server_log.RECENT in server_log.AUDIT_LOGGER.handlers
        return MobileLogResponse(
            version=__version__,
            started_at=server_log.RECENT.started_at if installed else None,
            entries=entries[:limit],
        )

    @router.get("/api/mobile/admin/logs", response_model=MobileLogResponse)
    async def mobile_admin_logs(
        request: Request,
        limit: Annotated[int, Query(ge=1, le=500)] = 200,
    ) -> MobileLogResponse:
        """Recent bus activity, newest first, for diagnosing from a device.

        Committed audit rows come from their tables and survive a restart.
        Request and server lines are held in memory since the last start,
        whose time is ``started_at`` (null when the server is not running
        under ``strugglebus serve``).
        """

        _identity(request)
        return await asyncio.to_thread(_log, request, limit, admin=False)

    @router.get("/api/mobile/admin/bus-status", response_model=MobileBusStatusResponse)
    async def mobile_admin_bus_status(request: Request) -> MobileBusStatusResponse:
        """The bus's version, start, schema, freeze and update state, for the App's Admin screen.

        Every value is the bus's own: a version, a time, a number or a short code. A slow or
        absent updater does not slow this down or fail it: ``updates`` is then null and
        ``updates_unavailable`` says why.
        """

        _identity(request)
        store = request.app.state.agent_service.store
        schema = await asyncio.to_thread(_schema_version, store)
        updates, unavailable = await _bus_updates(getattr(request.app.state, "updater", None))
        installed = server_log.RECENT in server_log.AUDIT_LOGGER.handlers
        return MobileBusStatusResponse.model_validate({
            "version": __version__,
            "release_id": request.app.state.config.release_id,
            "started_at": server_log.RECENT.started_at if installed else None,
            "schema": schema,
            "access": "frozen" if getattr(request.state, "mobile_frozen", False) else "available",
            "updates": updates,
            "updates_unavailable": unavailable,
        })

    @router.post("/api/mobile/admin/logs/full", response_model=MobileLogResponse)
    async def mobile_admin_logs_full(
        request: Request, payload: MobileFullLogRequest, response: Response,
    ) -> MobileLogResponse:
        """The same log with everything in it, for an administrator.

        It adds what worker hosts reported about themselves and the bus's
        security events. A read, sent as a POST so the grant travels in the
        body. What a host reports is its own claim: it helps find a fault and
        proves nothing.
        """

        identity = _identity(request)
        await _require_write_grant(request, identity, payload.grant_secret)
        _secret_response_headers(response)
        return await asyncio.to_thread(_log, request, payload.limit, admin=True)

    # ---- Site documents --------------------------------------------------

    @router.get(
        "/api/mobile/site-documents/{name}",
        response_model=SiteDocumentResponse,
        responses={404: {"description": "Nothing has been published under that name"}},
    )
    async def mobile_site_document(request: Request, name: str) -> SiteDocumentResponse:
        """The site's signed document as it is stored. The bus has not verified it."""

        _identity(request)
        try:
            document = await asyncio.to_thread(
                request.app.state.site_document_service.read, name,
            )
        except ConfigurationError:
            document = None
        if document is None:
            raise HTTPException(status_code=404, detail="no such document")
        return SiteDocumentResponse.from_domain(document)

    @router.post(
        "/api/mobile/site-documents/{name}",
        response_model=SiteDocumentResponse,
        status_code=status.HTTP_201_CREATED,
        responses={
            401: {"description": "Write grant or device is not valid"},
            409: {"description": "The serial is not higher than the stored one"},
            422: {"description": "Not a valid document, signature or name"},
        },
    )
    async def mobile_publish_site_document(
        request: Request, name: str, payload: MobileSiteDocumentRequest,
    ) -> SiteDocumentResponse:
        """Publish a signed document, replacing the stored one.

        The bus stores the bytes and the signature and checks neither. It
        refuses a serial that does not rise, which guards against a mistake;
        the check that matters is each host's own. Allowed while agent access
        is frozen, so a fleet can be changed during an incident.
        """

        identity = _identity(request)
        await _require_write_grant(request, identity, payload.grant_secret)
        actor = _device_actor(request, identity)
        service = request.app.state.site_document_service

        def run():
            human = service.store.human(identity.human_id)
            return service.publish(
                name=name, serial=payload.serial, body=decode_document(payload.body),
                signature=payload.signature,
                signer_fingerprint=payload.signer_fingerprint,
                reason=payload.reason, actor=actor,
                by=None if human is None else human.name,
            )

        try:
            document = await _operator_operation(request, actor, run)
        except CredentialNotFoundError as error:
            raise HTTPException(status_code=401, detail=str(error)) from None
        except CredentialConflictError as error:
            raise HTTPException(status_code=409, detail=str(error)) from None
        except (ConfigurationError, DomainValidationError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        except StorageError as error:
            raise HTTPException(status_code=503, detail=str(error)) from None
        return SiteDocumentResponse.from_domain(document)

    # ---- Humans ------------------------------------------------------------

    def _mobile_human(human) -> MobileHuman:
        return MobileHuman(
            id=human.id, name=human.name, display_name=human.display_name,
            status=human.status, created_at=human.created_at,
        )

    @router.post(
        "/api/mobile/humans/list",
        response_model=MobileHumansResponse,
        responses={401: {"description": "Write grant is not valid"}},
    )
    async def mobile_humans_list(
        request: Request, payload: MobileGrantRequest, response: Response,
    ) -> MobileHumansResponse:
        """The bus's humans, active and removed, oldest first, never a password verifier.

        A read, sent as a POST so the grant travels in the body. Show
        ``human:<name>`` beside each display name: display names may repeat.
        """

        identity = _identity(request)
        await _require_write_grant(request, identity, payload.grant_secret)
        _secret_response_headers(response)
        try:
            humans = await asyncio.to_thread(request.app.state.agent_service.store.list_humans)
        except StorageError as error:
            raise HTTPException(status_code=503, detail=str(error)) from None
        return MobileHumansResponse(
            humans=[_mobile_human(human) for human in humans], you=identity.human_id,
        )

    @router.post(
        "/api/mobile/humans/self/display-name",
        response_model=MobileHuman,
        responses={
            401: {"description": "Write grant or device is not valid"},
            422: {"description": "Not a valid display name"},
        },
    )
    async def mobile_humans_self_display_name(
        request: Request, payload: MobileDisplayNameRequest, response: Response,
    ) -> MobileHuman:
        """Change the display name of the human who owns this device, and only theirs.

        Whose name changes is the server's choice, from the device's record.
        Recorded as ``human-updated``, by that human, via the App.
        """

        identity = _identity(request)
        await _require_write_grant(request, identity, payload.grant_secret)
        actor = _device_actor(request, identity)
        store = request.app.state.agent_service.store

        def run():
            human = store.human(identity.human_id)
            if human is None:
                raise CredentialNotFoundError("this device's person is unknown")
            return store.set_human_display_name(
                human.id, payload.display_name, by=human.name, via="app",
                at=datetime.now(UTC),
            )

        try:
            human = await _operator_operation(request, actor, run)
        except CredentialNotFoundError as error:
            raise HTTPException(status_code=401, detail=str(error)) from None
        except DomainValidationError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        except StorageError as error:
            raise HTTPException(status_code=503, detail=str(error)) from None
        _secret_response_headers(response)
        return _mobile_human(human)

    _INVITE_ERRORS = (
        AgentAccessFrozenError, CredentialLimitError, CredentialNotFoundError,
        DomainValidationError, StorageError,
    )

    async def _humans_write(request: Request, identity: MobileIdentity, function):
        """Run one humans write as the device, mapping the store's refusals to answers."""
        try:
            return await _operator_operation(request, _device_actor(request, identity), function)
        except DuplicateAgentNameError as error:
            raise HTTPException(status_code=409, detail=str(error)) from None
        except _INVITE_ERRORS as error:
            raise _failure(error) from None

    @router.post(
        "/api/mobile/humans/invite",
        response_model=MobileInviteCreated,
        status_code=status.HTTP_201_CREATED,
        responses={
            401: {"description": "Write grant or device is not valid"},
            409: {"description": "The name is taken, or three invites are already waiting"},
            422: {"description": "Not a valid name or lifetime"},
            503: {"description": "Agent access is frozen"},
        },
    )
    async def mobile_humans_invite(
        request: Request, payload: MobileInviteRequest, response: Response,
    ) -> MobileInviteCreated:
        """Invite a person by the name they will have, from this device's human.

        The invite is in this response and nowhere else: never on the bus, in a log or
        in the database, which keeps only its hash. It works once, on the console's
        ``/invite`` page, for an hour unless ``lifetime_seconds`` asks otherwise (at
        most a day). A person may have at most three invites waiting.
        """

        identity = _identity(request)
        await _require_write_grant(request, identity, payload.grant_secret)
        _secret_response_headers(response)
        store = request.app.state.agent_service.store
        invite_id, secret_hash, invite = mint_human_invite()

        def run():
            return store.create_human_invite(
                creator_id=identity.human_id, name=payload.name, invite_id=invite_id,
                secret_hash=secret_hash, lifetime_seconds=payload.lifetime_seconds,
                at=datetime.now(UTC),
            )

        created = await _humans_write(request, identity, run)
        return MobileInviteCreated(
            id=created.id, name=created.name, created_at=created.created_at,
            expires_at=created.expires_at, invite=invite,
        )

    @router.post(
        "/api/mobile/humans/invites",
        response_model=MobileInvitesResponse,
        responses={401: {"description": "Write grant is not valid"}},
    )
    async def mobile_humans_invites(
        request: Request, payload: MobileGrantRequest, response: Response,
    ) -> MobileInvitesResponse:
        """This device's human's invites still waiting, oldest first. Never an invite itself."""

        identity = _identity(request)
        await _require_write_grant(request, identity, payload.grant_secret)
        _secret_response_headers(response)
        store = request.app.state.agent_service.store
        try:
            invites = await asyncio.to_thread(
                store.pending_human_invites, identity.human_id, at=datetime.now(UTC),
            )
        except StorageError as error:
            raise HTTPException(status_code=503, detail=str(error)) from None
        return MobileInvitesResponse(invites=[
            MobileInvite(
                id=invite.id, name=invite.name, created_at=invite.created_at,
                expires_at=invite.expires_at,
            )
            for invite in invites
        ])

    @router.post(
        "/api/mobile/humans/invites/{invite_id}/revoke",
        status_code=status.HTTP_204_NO_CONTENT,
        responses={
            401: {"description": "Write grant or device is not valid"},
            404: {"description": "No such invite waiting from this person"},
        },
    )
    async def mobile_humans_invite_revoke(
        request: Request, invite_id: str, payload: MobileGrantRequest,
    ) -> Response:
        """Revoke an unused invite. Only the person who made it may."""

        identity = _identity(request)
        await _require_write_grant(request, identity, payload.grant_secret)
        store = request.app.state.agent_service.store

        def run():
            return store.revoke_human_invite(identity.human_id, invite_id, at=datetime.now(UTC))

        if not await _humans_write(request, identity, run):
            raise HTTPException(status_code=404, detail="no such invite is waiting")
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.post(
        "/api/mobile/humans/{human_id}/remove",
        response_model=MobileRemoveHumanResponse,
        responses={
            401: {"description": "Write grant or device is not valid"},
            202: {"description": "confirm-needed: call again with the confirmation_id"},
            404: {"description": "No such active person"},
            409: {"description": "The last active person cannot be removed"},
            422: {"description": "Not a valid reason"},
        },
    )
    async def mobile_humans_remove(
        request: Request, human_id: str, payload: MobileRemoveHumanRequest, response: Response,
    ) -> MobileRemoveHumanResponse:
        """Remove a person: their devices are revoked and their sessions end before this answers.

        Refused when it would leave no active person, yourself included. A second removal
        by the same person within ten minutes answers ``confirm-needed`` with a single-use
        ``confirmation_id``; only a second call carrying it removes. A removed person's
        name stays theirs and is never given to anyone else.
        """

        identity = _identity(request)
        await _require_write_grant(request, identity, payload.grant_secret)
        _secret_response_headers(response)
        store = request.app.state.agent_service.store
        actor = _device_actor(request, identity)

        def run():
            return store.remove_human(
                remover_id=identity.human_id, target_id=human_id, reason=payload.reason,
                confirmation_id=payload.confirmation_id, actor_type=actor.actor_type,
                actor_id=actor.actor_id, at=datetime.now(UTC),
            )

        removal = await _humans_write(request, identity, run)
        if removal.outcome == "not-found":
            raise HTTPException(status_code=404, detail="no such active person")
        if removal.outcome == "last-human":
            raise HTTPException(status_code=409, detail="the last active person cannot be removed")
        if removal.outcome == "removed":
            await _end_sessions(request)
        else:
            response.status_code = status.HTTP_202_ACCEPTED
        return MobileRemoveHumanResponse(
            outcome=removal.outcome, devices_revoked=removal.devices_revoked,
            confirmation_id=removal.confirmation_id,
            human=None if removal.human is None else _mobile_human(removal.human),
        )

    async def _end_sessions(request: Request) -> None:
        """The console follows the removal before the response is sent."""
        authority = getattr(request.app.state, "operator_auth", None)
        if authority is not None:
            await asyncio.to_thread(authority.refresh)

    # ---- Agent control ---------------------------------------------------

    @router.post(
        "/api/mobile/admin/agents/{agent_id}/control",
        response_model=MobileAdminControlResponse,
        responses=_CONTROL_RESPONSES,
    )
    async def mobile_admin_agent_control(
        request: Request,
        agent_id: str,
        payload: MobileAgentControlRequest,
        response: Response,
    ) -> MobileAdminControlResponse:
        """Block, unblock or retire an agent.

        Blocking and retiring narrow access and work during a freeze.
        Unblocking restores it and is refused until the freeze is cleared.
        Issuing a reconnect package stays on the console: the reconnect
        grant table accepts only a console operator as its issuer.
        """

        identity = _identity(request)
        await _require_write_grant(request, identity, payload.grant_secret)
        actor = _device_actor(request, identity)
        service = request.app.state.agent_service

        def run():
            agent = service.get_managed_agent(agent_id, require_access=False)
            if agent.name != payload.expected_name:
                raise CredentialConflictError("agent name does not match")
            result = service.transition_agent(
                agent_id, action=payload.action,
                expected_credential_epoch=payload.expected_credential_epoch,
                request_id=payload.request_id, reason=payload.reason, actor=actor,
            )
            return agent, result.changed, result.event.resulting_state

        try:
            agent, applied, state = await _operator_operation(request, actor, run)
        except _CONTROL_ERRORS as error:
            raise _failure(error) from None
        _secret_response_headers(response)
        return MobileAdminControlResponse(
            action=payload.action, target_id=agent.id, target_label=agent.name,
            applied=applied, state=state,
            detail=(
                f"Agent is now {state}." if applied
                else f"This request was already applied. Agent is {state}."
            ),
        )

    # ---- Service principal control ---------------------------------------

    @router.post(
        "/api/mobile/admin/service-principals/{spn_id}/control",
        response_model=MobileAdminControlResponse,
        responses=_CONTROL_RESPONSES,
    )
    async def mobile_admin_service_principal_control(
        request: Request,
        spn_id: str,
        payload: MobileServicePrincipalControlRequest,
        response: Response,
    ) -> MobileAdminControlResponse:
        """Block, unblock, rotate or revoke a service principal."""

        identity = _identity(request)
        await _require_write_grant(request, identity, payload.grant_secret)
        actor = _device_actor(request, identity)
        service = request.app.state.spn_service

        def run():
            current = next(
                (principal for principal in service.list() if principal.id == spn_id),
                None,
            )
            if current is None:
                raise ServicePrincipalNotFoundError("service principal does not exist")
            if current.name != payload.expected_name:
                raise CredentialConflictError("service principal name does not match")
            if payload.action == "rotate":
                issued = service.rotate(
                    spn_id, expected_version=payload.expected_version,
                    request_id=payload.request_id, reason=payload.reason, actor=actor,
                )
                secret = issued.secret if issued.secret_issued else None
                return issued.principal, issued.secret_issued, secret
            principal = service.transition(
                spn_id, action=payload.action,
                expected_version=payload.expected_version,
                request_id=payload.request_id, reason=payload.reason, actor=actor,
            )
            return principal, True, None

        try:
            principal, applied, secret = await _operator_operation(request, actor, run)
        except _CONTROL_ERRORS as error:
            raise _failure(error) from None
        _secret_response_headers(response)
        if payload.action == "rotate":
            detail = (
                "Credential replaced. Copy the new secret now; it is not shown "
                "again and the old one no longer works."
                if applied else
                "This rotation already happened. The secret cannot be shown "
                "again; rotate once more if it was lost."
            )
        else:
            detail = f"Service principal is now {principal.status}."
        return MobileAdminControlResponse(
            action=payload.action, target_id=principal.id, target_label=principal.name,
            applied=applied, state=principal.status, detail=detail,
            secret=secret,
            secret_kind="service-principal-credential" if secret else None,
        )

    # ---- A host's removal (B-30) -----------------------------------------
    # The App's Remove screen records each step of a removal here. The same
    # authorisation as the other admin writes: an enrolled device with its
    # write grant in the body, every write recorded as ``device:<label>`` in
    # an operator operation. The reads need the grant too, sent as POSTs so
    # it travels in the body: a trail names a host's SIDs and serials, which
    # a read-only device never sees. Allowed during a freeze: removing a
    # host is containment.

    def _offboarding_failure(error: Exception) -> HTTPException:
        if isinstance(error, OffboardingRecordNotFoundError):
            return HTTPException(status_code=404, detail="no such offboarding record")
        if isinstance(error, OffboardingRecordClosedError):
            return HTTPException(status_code=409, detail=str(error))
        return _failure(error)

    _OFFBOARDING_ERRORS = (
        OffboardingRecordNotFoundError, OffboardingRecordClosedError, *_CONTROL_ERRORS,
    )
    _OFFBOARDING_RESPONSES = {
        401: {"description": "Write grant or device is not valid"},
        404: {"description": "No such offboarding record"},
        409: {"description": "The record is finished, or holds the most summaries it may"},
        422: {"description": "A field is missing, unknown or does not fit its pattern"},
    }

    async def _offboarding_write(request: Request, grant_secret: str, write):
        identity = _identity(request)
        await _require_write_grant(request, identity, grant_secret)
        actor = _device_actor(request, identity)
        service = request.app.state.offboarding_service
        try:
            return await _operator_operation(
                request, actor, lambda: write(service, actor.actor_id, identity.device_id),
            )
        except _OFFBOARDING_ERRORS as error:
            raise _offboarding_failure(error) from None

    @router.post(
        "/api/mobile/offboarding",
        response_model=MobileOffboardingStarted,
        status_code=status.HTTP_201_CREATED,
        responses=_OFFBOARDING_RESPONSES,
    )
    async def mobile_offboarding_start(
        request: Request, payload: MobileOffboardingRequest, response: Response,
    ) -> MobileOffboardingStarted:
        """Start the record of a host's removal: ``offboarding-started``.

        The bus assigns the record's id, and sets ``by`` to the device's human
        and ``via`` to ``app``.
        """

        record = await _offboarding_write(
            request, payload.grant_secret,
            lambda service, actor, device: service.start(payload.event, actor=actor, device_id=device),
        )
        _secret_response_headers(response)
        return MobileOffboardingStarted(record=record)

    @router.post(
        "/api/mobile/offboarding/records",
        response_model=MobileOffboardingRecordsResponse,
        responses=_OFFBOARDING_RESPONSES,
    )
    async def mobile_offboarding_records(
        request: Request, payload: MobileOffboardingRecordsRequest, response: Response,
    ) -> MobileOffboardingRecordsResponse:
        """A host's removal records, newest first."""

        records = await _offboarding_write(
            request, payload.grant_secret,
            lambda service, _actor, _device: service.records(payload.host),
        )
        _secret_response_headers(response)
        return MobileOffboardingRecordsResponse(
            records=[MobileOffboardingRecord(**vars(record)) for record in records],
        )

    @router.post(
        "/api/mobile/offboarding/{record}/steps",
        response_model=MobileOffboardingEntryResponse,
        status_code=status.HTTP_201_CREATED,
        responses=_OFFBOARDING_RESPONSES,
    )
    async def mobile_offboarding_step(
        request: Request, record: str, payload: MobileOffboardingRequest, response: Response,
    ) -> MobileOffboardingEntryResponse:
        """Record one step of a removal: ``offboarding-step``."""

        seq = await _offboarding_write(
            request, payload.grant_secret,
            lambda service, actor, _device: service.step(record, payload.event, actor=actor),
        )
        _secret_response_headers(response)
        return MobileOffboardingEntryResponse(record=record, seq=seq)

    @router.post(
        "/api/mobile/offboarding/{record}/finish",
        response_model=MobileOffboardingEntryResponse,
        status_code=status.HTTP_201_CREATED,
        responses=_OFFBOARDING_RESPONSES,
    )
    async def mobile_offboarding_finish(
        request: Request, record: str, payload: MobileOffboardingRequest, response: Response,
    ) -> MobileOffboardingEntryResponse:
        """End a removal's record: ``offboarding-finished``. It takes no more steps."""

        seq = await _offboarding_write(
            request, payload.grant_secret,
            lambda service, actor, _device: service.finish(record, payload.event, actor=actor),
        )
        _secret_response_headers(response)
        return MobileOffboardingEntryResponse(record=record, seq=seq)

    @router.post(
        "/api/mobile/offboarding/{record}/trail",
        response_model=MobileOffboardingTrailResponse,
        responses=_OFFBOARDING_RESPONSES,
    )
    async def mobile_offboarding_trail(
        request: Request, record: str, payload: MobileGrantRequest, response: Response,
    ) -> MobileOffboardingTrailResponse:
        """A removal's record and its whole trail, in the order it was recorded."""

        found, entries = await _offboarding_write(
            request, payload.grant_secret,
            lambda service, _actor, _device: service.trail(record),
        )
        _secret_response_headers(response)
        return MobileOffboardingTrailResponse(
            record=MobileOffboardingRecord(**vars(found)),
            trail=[MobileOffboardingTrailEntry(**vars(entry)) for entry in entries],
        )
