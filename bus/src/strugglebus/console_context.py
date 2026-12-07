"""Request-local console state for rendering; never an authorization decision."""

import asyncio
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

from strugglebus.console_themes import THEME_COOKIE, chosen_theme
from strugglebus.errors import StorageError

ConsoleAccessState = Literal["unobserved", "available", "frozen", "unavailable"]

console_access_context: ContextVar[ConsoleAccessState] = ContextVar(
    "console_access_context", default="unobserved",
)


@dataclass(frozen=True, slots=True)
class ConsoleViewer:
    """Who is signed in, for the page shell. The CSRF token goes only into its forms."""

    human_name: str
    display_name: str
    csrf_token: str


@dataclass(frozen=True, slots=True)
class ConsoleShell:
    #: One of the fixed theme names, or None for the default (the device's setting).
    theme: str | None = None
    #: The page asked for, path and query, so the Theme menu can come back to it.
    location: str = "/"
    #: The bus's own host name, as people reach it.
    address: str = ""
    viewer: ConsoleViewer | None = None


console_shell_context: ContextVar[ConsoleShell] = ContextVar(
    "console_shell_context", default=ConsoleShell(),
)


async def _console_access(scope: dict[str, Any]) -> ConsoleAccessState:
    if scope["state"].get("operator_context") is None:
        return "unobserved"
    try:
        state = await asyncio.to_thread(scope["app"].state.access_freeze_service.status)
    except StorageError:
        return "unavailable"
    return "frozen" if state.frozen else "available"


def theme_from_headers(headers: Any) -> str | None:
    """The theme the request's one ``sb_theme`` cookie names; anything else is the default."""

    found: list[str] = []
    for key, value in headers or ():
        if key.lower() != b"cookie":
            continue
        try:
            text = value.decode("ascii")
        except UnicodeError:
            return None
        for part in text.split(";"):
            name, separator, content = part.strip().partition("=")
            if separator and name == THEME_COOKIE:
                found.append(content)
    return chosen_theme(found[0]) if len(found) == 1 else None


def _location(scope: dict[str, Any]) -> str:
    path = scope.get("path") or "/"
    query = scope.get("query_string", b"")
    try:
        text = query.decode("ascii") if query else ""
    except UnicodeError:
        text = ""
    return f"{path}?{text}" if text else path


async def _viewer(scope: dict[str, Any]) -> ConsoleViewer | None:
    context = scope["state"].get("operator_context")
    human_name = getattr(context, "human_name", None)
    csrf_token = getattr(context, "csrf_token", None)
    if not isinstance(human_name, str) or not isinstance(csrf_token, str):
        return None
    display_name = human_name
    try:
        human = await asyncio.to_thread(
            scope["app"].state.agent_service.store.human, context.human_id,
        )
    except (StorageError, AttributeError):
        human = None
    if human is not None and getattr(human, "display_name", None):
        display_name = human.display_name
    return ConsoleViewer(
        human_name=human_name, display_name=display_name, csrf_token=csrf_token,
    )


def _address(scope: dict[str, Any]) -> str:
    """The bus's host name (and port, if any), as the mock-ups show it: no scheme, no path."""

    config = getattr(scope["app"].state, "config", None)
    return urlsplit(str(getattr(config, "public_base_url", "") or "")).netloc


class ConsoleAccessMiddleware:
    """Expose the freeze state, the viewer and the theme to console rendering."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http" or "operator_context" not in scope.get("state", {}):
            await self.app(scope, receive, send)
            return
        token = console_access_context.set(await _console_access(scope))
        shell = console_shell_context.set(ConsoleShell(
            theme=theme_from_headers(scope.get("headers")),
            location=_location(scope),
            address=_address(scope),
            viewer=await _viewer(scope),
        ))
        try:
            await self.app(scope, receive, send)
        finally:
            console_shell_context.reset(shell)
            console_access_context.reset(token)
