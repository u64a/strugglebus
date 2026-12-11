package com.strugglebus.shared

import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class KeychainCredentialStoreTest {
    // Its own service, so the test never touches a real session.
    private val store = KeychainCredentialStore(service = "com.strugglebus.ipad.test")

    private val session = StoredSession(
        endpoint = "https://bus.test:8443",
        host = "bus.test",
        credential = "test-credential-not-real",
        caDer = byteArrayOf(0x30, 0x03, 0x02, 0x01, 0x00),
        deviceLabel = "Test iPad",
    )

    @BeforeTest
    @AfterTest
    fun clean() = store.clear()

    @Test
    fun roundTripsTheSession() {
        store.save(session)

        val loaded = assertNotNull(store.load())
        assertEquals(session.endpoint, loaded.endpoint)
        assertEquals(session.host, loaded.host)
        assertEquals(session.credential, loaded.credential)
        assertContentEquals(session.caDer, loaded.caDer)
        assertEquals(session.deviceLabel, loaded.deviceLabel)
    }

    @Test
    fun savingAgainReplacesTheSession() {
        store.save(session)
        store.save(session.copy(credential = "second-test-credential"))

        assertEquals("second-test-credential", assertNotNull(store.load()).credential)
    }

    @Test
    fun itemsAreWhenUnlockedThisDeviceOnly() {
        store.save(session)

        assertTrue(store.allFieldsWhenUnlockedThisDeviceOnly())
    }

    @Test
    fun clearRemovesTheSession() {
        store.save(session)
        store.clear()

        assertNull(store.load())
    }

    @Test
    fun loadsNothingWhenEmpty() {
        assertNull(store.load())
    }
}
