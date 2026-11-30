package com.strugglebus.app.activity

import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.receiveAsFlow

/**
 * Where every call to the bus reports that the bus has ended this phone's credential. Each
 * credential is reported once, however many calls hear it at the same moment. The report is an
 * event, not a state: nothing later can take it back, it waits until something collects it, and it
 * is delivered once.
 */
class CredentialEndings {
    // The credentials the bus has ended in this process. They are dead, are never sent again and
    // are never shown or logged.
    private val ended = mutableSetOf<String>()
    private val reports = Channel<Unit>(Channel.UNLIMITED)

    val events: Flow<Unit> = reports.receiveAsFlow()

    /** Records that the bus has ended [credential]; only the first report of it is delivered. */
    @Synchronized
    fun report(credential: String) {
        if (ended.add(credential)) reports.trySend(Unit)
    }

    /** True when the bus has already ended [credential], so it must not be sent again. */
    @Synchronized
    fun hasEnded(credential: String): Boolean = credential in ended

    companion object {
        /** What the enroll screen says after the bus has ended this phone's credential. */
        const val ENDED_SENTENCE = "This phone's access to the bus has ended. Enroll it again to carry on."
    }
}
