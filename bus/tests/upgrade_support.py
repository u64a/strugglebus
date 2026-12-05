"""Upgrading an old test database the way the service does."""

import sqlite3


def _no_operator_configured(connection: sqlite3.Connection) -> None:
    """The schema 26 step on a bus with no operator password configured: nothing to copy."""


#: The steps ``serve`` passes to ``store.initialize``, for a bus with no password configured.
SERVICE_STEPS = {26: _no_operator_configured}
