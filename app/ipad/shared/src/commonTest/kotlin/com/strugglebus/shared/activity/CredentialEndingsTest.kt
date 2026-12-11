package com.strugglebus.shared.activity

import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.withTimeoutOrNull

/**
 * The part of Android's CredentialEndingsTest about [CredentialEndings] itself. The rest drives
 * MobileMonitorRepository, AdminRepository and HumansRepository, which this module does not have.
 * Every credential here is made up.
 */
class CredentialEndingsTest {
    @Test
    fun credentialEndingsDeliversEachCredentialOnce() = runTest {
        val endings = CredentialEndings()
        endings.report("made-up-a")
        endings.report("made-up-a")
        endings.report("made-up-b")

        assertTrue(endings.hasEnded("made-up-a"))
        assertFalse(endings.hasEnded("made-up-c"))
        assertNotNull(withTimeoutOrNull(100) { endings.events.first() })
        assertNotNull(withTimeoutOrNull(100) { endings.events.first() })
        assertNull(withTimeoutOrNull(100) { endings.events.first() })
    }
}
