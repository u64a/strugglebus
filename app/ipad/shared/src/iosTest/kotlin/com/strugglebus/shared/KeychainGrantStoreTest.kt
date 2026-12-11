package com.strugglebus.shared

import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class KeychainGrantStoreTest {
    // Its own service, so the test never touches a real grant.
    private val service = "com.strugglebus.ipad.test"
    private val grants = KeychainGrantStore(service)
    private val sessions = KeychainCredentialStore(service)

    private val grant = StoredGrant(deviceId = "test-device", grantSecret = "test-grant-secret-not-real")
    private val session = StoredSession(
        endpoint = "https://bus.test:8443",
        host = "bus.test",
        credential = "test-credential-not-real",
        caDer = byteArrayOf(0x30, 0x03, 0x02, 0x01, 0x00),
        deviceLabel = "Test iPad",
    )

    @BeforeTest
    @AfterTest
    fun clean() {
        grants.clear()
        sessions.clear()
    }

    @Test
    fun roundTripsTheGrant() {
        grants.save(grant)

        assertEquals(grant, grants.load())
    }

    @Test
    fun savingAgainReplacesTheGrant() {
        grants.save(grant)
        grants.save(grant.copy(grantSecret = "second-test-secret"))

        assertEquals("second-test-secret", assertNotNull(grants.load()).grantSecret)
    }

    @Test
    fun itemsAreWhenUnlockedThisDeviceOnly() {
        grants.save(grant)

        assertTrue(grants.allFieldsWhenUnlockedThisDeviceOnly())
    }

    @Test
    fun clearRemovesOnlyTheGrant() {
        grants.save(grant)
        sessions.save(session)

        grants.clear()

        assertNull(grants.load())
        assertEquals(session.credential, assertNotNull(sessions.load()).credential)
    }

    @Test
    fun clearingTheSessionKeepsTheGrant() {
        grants.save(grant)
        sessions.save(session)

        sessions.clear()

        assertNull(sessions.load())
        assertEquals(grant, grants.load())
    }
}
