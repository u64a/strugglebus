package com.strugglebus.shared.network

/** The JVM build only runs the tests, against a fake bus: no platform error to read. */
actual fun classifyConnectionFailure(failure: Throwable): ConnectionFailure = ConnectionFailure(ConnectionFailureKind.UNKNOWN)
