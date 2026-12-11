package com.strugglebus.shared.network

import com.strugglebus.shared.model.BusUpdateWindow
import com.strugglebus.shared.network.FakeBus.Companion.DEVICE_CREDENTIAL
import com.strugglebus.shared.testing.contract
import kotlinx.coroutines.test.runTest
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlin.time.Instant

/** `GET /api/mobile/admin/bus-status`, read as the Windows App's `BusApi.ParseBusStatus` reads it. */
class BusDetailsTest {
    private val bus = FakeBus()
    private val client = MobileApi(bus.clients)

    @AfterTest
    fun stop() {
        client.close()
        bus.close()
    }

    private val sample get() = contract("bus-status/sample.json")

    private fun assertUnreadable(json: String) {
        val failure = assertFailsWith<IllegalStateException> { BusDetailsReader.read(json) }
        assertTrue(failure.message!!.startsWith("The bus's status could not be read"), failure.message)
    }

    @Test
    fun theFullSampleParses() {
        val status = BusDetailsReader.read(sample)

        assertEquals("0.2.90", status.version)
        assertEquals("0.2.90", status.releaseId)
        assertEquals(28, status.schema)
        assertEquals("available", status.access)
        assertEquals(Instant.parse("2026-12-08T09:00:00Z"), status.startedAt)
        assertNull(status.updatesUnavailable)
        val updates = assertNotNull(status.updates)
        assertTrue(updates.automatic)
        assertEquals("idle", updates.state)
        assertEquals("up-to-date", updates.lastCheckResult)
        assertEquals(Instant.parse("2026-12-08T02:00:00Z"), updates.lastCheckAt)
        assertNull(updates.availableVersion)
        assertNull(updates.operation)
        assertEquals(BusUpdateWindow(listOf("daily"), "02:00", "Australia/Brisbane"), updates.window)
    }

    @Test
    fun theNullUpdatesSampleParses() {
        val status = BusDetailsReader.read(contract("bus-status/sample-updates-null.json"))

        assertEquals("0.2.90", status.version)
        assertEquals(Instant.parse("2026-12-08T09:00:00Z"), status.startedAt)
        assertNull(status.updates)
        assertEquals("updater-unreachable", status.updatesUnavailable)
    }

    @Test
    fun anUnknownFieldIsIgnored() {
        val json = sample.replace("\"schema\":28", "\"schema\":28,\"brand_new\":{\"x\":[1,2]}")

        assertEquals(28, BusDetailsReader.read(json).schema)
    }

    @Test
    fun aMissingFieldIsAnError() {
        assertUnreadable(sample.replace("\"schema\":28,", ""))
        assertUnreadable(sample.replace("\"started_at\":\"2026-12-08T09:00:00Z\",", ""))
        assertUnreadable(sample.replace(",\"updates_unavailable\":null", ""))
    }

    @Test
    fun aNullWhereTheContractNeedsAValueIsAnError() {
        assertFailsWith<IllegalStateException> {
            BusDetailsReader.read(sample.replace("\"release_id\":\"0.2.90\"", "\"release_id\":null"))
        }
        assertEquals("Bus returned an empty response.", assertFailsWith<IllegalStateException> { BusDetailsReader.read("null") }.message)
    }

    @Test
    fun theCallGetsTheBusStatusRouteWithTheDeviceCredential() = runTest {
        bus.answer(200, sample)

        val status = client.busDetails(bus.session())

        assertEquals("0.2.90", status.version)
        val request = bus.request()
        assertEquals("GET", request.method)
        assertEquals("/api/mobile/admin/bus-status", request.path)
        assertEquals(0, request.body.size)
        request.assertCredentialOnlyInAuthorization(DEVICE_CREDENTIAL)
    }

    @Test
    fun aJsonNullAnswerIsAnEmptyResponse() = runTest {
        bus.answer(200, "null")

        val failure = assertFailsWith<IllegalStateException> { client.busDetails(bus.session()) }

        assertEquals("Bus returned an empty response.", failure.message)
    }

    @Test
    fun anOlderBusAnswers404() = runTest {
        bus.answer(404, """{"detail":"Not Found"}""")

        val failure = assertFailsWith<ApiException> { client.busDetails(bus.session()) }

        assertEquals(404, failure.statusCode)
        assertFalse(failure is CredentialEndedException)
    }
}
