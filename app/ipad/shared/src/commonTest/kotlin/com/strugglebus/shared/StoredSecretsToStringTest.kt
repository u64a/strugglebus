package com.strugglebus.shared

import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class StoredSecretsToStringTest {
    @Test
    fun aSessionNeverPrintsItsCredentialOrCa() {
        val text = StoredSession(
            endpoint = "https://bus.test:8443",
            host = "bus.test",
            credential = "test-credential-not-real",
            caDer = byteArrayOf(0x30, 0x03, 0x02, 0x01, 0x7f),
            deviceLabel = "Test iPad",
        ).toString()

        assertFalse("test-credential-not-real" in text)
        assertFalse("127" in text, "the CA bytes")
        assertTrue("bus.test" in text)
    }

    @Test
    fun aGrantNeverPrintsItsSecret() {
        val text = StoredGrant(deviceId = "test-device", grantSecret = "test-grant-secret-not-real").toString()

        assertFalse("test-grant-secret-not-real" in text)
        assertTrue("test-device" in text)
    }
}
