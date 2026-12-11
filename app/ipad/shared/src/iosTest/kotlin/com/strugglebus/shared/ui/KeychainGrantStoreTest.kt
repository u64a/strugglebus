package com.strugglebus.shared.ui

import com.strugglebus.shared.ui.port.StoredGrant
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlin.time.Instant

class KeychainGrantStoreTest {
    // Its own service, so the test never touches a real grant.
    private val store = KeychainGrantStore(service = "com.strugglebus.ipad.grant.test")

    @BeforeTest
    @AfterTest
    fun clean() = store.clear()

    @Test
    fun roundTripsTheGrant() {
        val grant = StoredGrant("device-test", "test-grant-not-real", Instant.parse("2026-12-20T10:00:00Z"))
        store.save(grant)
        assertEquals(grant, store.load())
    }

    @Test
    fun aGrantWithoutExpiryStaysWithoutOne() {
        store.save(StoredGrant("device-test", "test-grant-not-real"))
        assertNull(assertNotNull(store.load()).expiresAt)
    }

    @Test
    fun savingAgainReplacesTheGrant() {
        store.save(StoredGrant("device-test", "first", Instant.parse("2026-12-20T10:00:00Z")))
        store.save(StoredGrant("device-test", "second"))
        assertEquals(StoredGrant("device-test", "second"), store.load())
    }

    @Test
    fun itemsAreWhenUnlockedThisDeviceOnly() {
        store.save(StoredGrant("device-test", "test-grant-not-real", Instant.parse("2026-12-20T10:00:00Z")))
        assertTrue(store.allFieldsWhenUnlockedThisDeviceOnly())
    }

    @Test
    fun clearRemovesTheGrant() {
        store.save(StoredGrant("device-test", "test-grant-not-real"))
        store.clear()
        assertNull(store.load())
    }
}
