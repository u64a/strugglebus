package com.strugglebus.shared.activity

import kotlin.concurrent.atomics.AtomicReference
import kotlin.concurrent.atomics.ExperimentalAtomicApi
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.receiveAsFlow

/**
 * Where every call to the bus reports that the bus has ended this device's credential. Each
 * credential is reported once, however many calls hear it at the same moment. The report is an
 * event, not a state: nothing later can take it back, it waits until something collects it, and it
 * is delivered once.
 */
@OptIn(ExperimentalAtomicApi::class)
class CredentialEndings {
    // The credentials the bus has ended in this process. They are dead, are never sent again and
    // are never shown or logged. Android guards a set with @Synchronized; here the set is swapped
    // whole, so the first of several callers to add a credential is the one that reports it.
    private val ended = AtomicReference<Set<String>>(emptySet())
    private val reports = Channel<Unit>(Channel.UNLIMITED)

    val events: Flow<Unit> = reports.receiveAsFlow()

    /** Records that the bus has ended [credential]; only the first report of it is delivered. */
    fun report(credential: String) {
        while (true) {
            val current = ended.load()
            if (credential in current) return
            if (ended.compareAndSet(current, current + credential)) {
                reports.trySend(Unit)
                return
            }
        }
    }

    /** True when the bus has already ended [credential], so it must not be sent again. */
    fun hasEnded(credential: String): Boolean = credential in ended.load()

    companion object {
        /** What the enroll screen says after the bus has ended this device's credential. */
        const val ENDED_SENTENCE = "This phone's access to the bus has ended. Enroll it again to carry on."
    }
}
