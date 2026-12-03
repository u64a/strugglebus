"""Bounded application client for the root-owned maintenance supervisor."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import math
import os
from pathlib import Path
import socket
import stat
import struct
import sys

from strugglebus.maintenance_types import (
    MAINTENANCE_REQUEST_BYTES,
    MAINTENANCE_RESPONSE_BYTES,
    MaintenanceCapabilities,
    MaintenanceError,
    MaintenanceRequest,
    MaintenanceStatus,
    capabilities_from_json,
    request_to_json,
    response_from_json,
)
from strugglebus.update_types import JsonValue, UpdateError, decode_frame, encode_frame


def _verify_protected_parents(path: Path) -> None:
    """Every ancestor, from the filesystem root down, is root's unshared directory."""
    for parent in reversed(path.parents):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise MaintenanceError("forbidden")


def _verify_socket_path(path: Path) -> tuple[int, int]:
    if sys.platform != "linux" or not path.is_absolute():
        raise MaintenanceError("unavailable")
    _verify_protected_parents(path)
    info = path.lstat()
    if (
        not stat.S_ISSOCK(info.st_mode)
        or info.st_uid != 0
        or stat.S_IMODE(info.st_mode) != 0o660
    ):
        raise MaintenanceError("forbidden")
    return info.st_dev, info.st_ino


def _verify_root_peer(writer: asyncio.StreamWriter) -> None:
    peer = writer.get_extra_info("socket")
    if peer is None:
        raise MaintenanceError("forbidden")
    credentials = peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    _, uid, _ = struct.unpack("3i", credentials)
    if uid != 0:
        raise MaintenanceError("forbidden")


async def _read_response(reader: asyncio.StreamReader) -> bytes:
    """Read to end of stream, stopping one byte past the response ceiling."""
    data = bytearray()
    while len(data) <= MAINTENANCE_RESPONSE_BYTES:
        part = await reader.read(
            MAINTENANCE_RESPONSE_BYTES + 1 - len(data),
        )
        if not part:
            break
        data.extend(part)
    return bytes(data)


async def _close(writer: asyncio.StreamWriter | None) -> None:
    if writer is None:
        return
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass


class MaintenanceClient:
    def __init__(self, socket_path: str | Path, timeout: float = 2):
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise ValueError("invalid maintenance timeout")
        if not math.isfinite(timeout) or not 0 < timeout <= 2:
            raise ValueError("invalid maintenance timeout")
        self.socket_path = Path(socket_path)
        self.timeout = timeout

    async def status(self) -> MaintenanceStatus:
        return await self._exchange(MaintenanceRequest("status"))

    async def configure(
        self, operation_id: str, actor_id: str, *,
        enabled: bool, hour: int, minute: int,
        timezone: str | None = None, source: str | None = None,
    ) -> MaintenanceStatus:
        return await self._exchange(MaintenanceRequest(
            "configure", operation_id, actor_id, enabled, hour, minute, timezone, source,
        ))

    async def refused(self, operation_id: str, actor_id: str, reason: str) -> None:
        """Tell the supervisor the page turned a change of zone away, for its audit line.

        Best effort: the supervisor always answers no, and an older one does not know
        the request at all.
        """
        try:
            await self._exchange(MaintenanceRequest(
                "refused", operation_id, actor_id, reason=reason,
            ))
        except (MaintenanceError, UpdateError):
            pass

    async def install(self, operation_id: str, actor_id: str) -> MaintenanceStatus:
        return await self._exchange(MaintenanceRequest("install", operation_id, actor_id))

    async def capabilities(self) -> MaintenanceCapabilities:
        """Ask whether the supervisor reads a site time zone, and accepts a change of one.

        An older supervisor refuses the probe as it refuses any request it does
        not know. That, a timeout, or any answer not exactly of the probe's shape, is
        no to both.
        """
        try:
            return await self._exchange(
                MaintenanceRequest("capabilities"), capabilities_from_json,
            )
        except (MaintenanceError, UpdateError):
            return MaintenanceCapabilities()

    async def _exchange[T](
        self, request: MaintenanceRequest,
        decode: Callable[[JsonValue], T] = response_from_json,
    ) -> T:
        raw = encode_frame(request_to_json(request), MAINTENANCE_REQUEST_BYTES)
        writer: asyncio.StreamWriter | None = None
        dispatched = False
        try:
            async with asyncio.timeout(self.timeout):
                identity = _verify_socket_path(self.socket_path)
                reader, writer = await asyncio.open_unix_connection(
                    self.socket_path, limit=MAINTENANCE_RESPONSE_BYTES + 1,
                )
                _verify_root_peer(writer)
                if _verify_socket_path(self.socket_path) != identity:
                    raise MaintenanceError("forbidden")
                writer.write(raw)
                writer.write_eof()
                await writer.drain()
                dispatched = True
                return decode(
                    decode_frame(await _read_response(reader), MAINTENANCE_RESPONSE_BYTES),
                )
        except MaintenanceError as error:
            # A refused change of zone is a definite answer: nothing was stored.
            if error.code == "rollback_unreadable":
                raise
            if dispatched and request.action in {"configure", "install"}:
                raise MaintenanceError("unknown_outcome") from None
            raise
        except (TimeoutError, OSError, NotImplementedError):
            raise MaintenanceError("unknown_outcome" if dispatched else "unavailable") from None
        finally:
            await _close(writer)


async def capabilities(socket_path: str | Path) -> MaintenanceCapabilities:
    """The capability probe on a connection of its own; see ``MaintenanceClient``."""
    return await MaintenanceClient(socket_path).capabilities()


def application_uid() -> int:
    if sys.platform != "linux":
        raise MaintenanceError("forbidden")
    return os.getuid()
