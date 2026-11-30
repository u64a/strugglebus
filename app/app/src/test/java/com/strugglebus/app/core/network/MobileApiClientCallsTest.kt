package com.strugglebus.app.core.network

import com.squareup.moshi.JsonDataException
import com.squareup.moshi.JsonEncodingException
import com.strugglebus.app.core.model.BusStatus
import com.strugglebus.app.core.model.EnrollmentPayload
import com.strugglebus.app.core.network.FakeBus.Companion.DEVICE_CREDENTIAL
import com.strugglebus.app.core.network.FakeBus.Companion.ENROLLMENT_TOKEN
import com.strugglebus.app.core.network.FakeBus.Companion.message
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException
import java.time.Instant

/** Every read call against a fake bus: what it sends, and what it makes of each answer. */
class MobileApiClientCallsTest {
    private val bus = FakeBus()
    private val client = MobileApiClient(bus.moshi, clientProvider = bus.clients)

    @After
    fun stop() = bus.close()

    // ---- Redeem enrollment ----

    private val enrollment get() = EnrollmentPayload(
        endpoint = bus.endpoint,
        enrollmentToken = ENROLLMENT_TOKEN,
        caDer = byteArrayOf(1, 2, 3),
        caSha256 = "00",
        deviceLabel = "Test phone",
        expiresAt = Instant.parse("2030-01-01T00:05:00Z"),
    )

    private val enrolled =
        """{"device_id":"d1","device_label":"Test phone","credential_id":"c1","credential_secret":"issued-once","guidance":"g"}"""

    @Test
    fun redeemPostsTheRequestIdWithTheTokenOnlyInTheAuthorizationHeader() {
        bus.answer(201, enrolled)

        runBlocking { client.redeem(enrollment, requestId = "0f0e0d0c-0b0a-4090-8070-605040302010") }

        val request = bus.request()
        assertEquals("POST", request.method)
        assertEquals("/api/mobile/enrollments/redeem", request.path)
        assertEquals("application/json", request.getHeader("Accept"))
        assertTrue(request.getHeader("Content-Type")!!.startsWith("application/json"))
        assertEquals("""{"request_id":"0f0e0d0c-0b0a-4090-8070-605040302010"}""", request.body.clone().readUtf8())
        request.assertCredentialOnlyInAuthorization(ENROLLMENT_TOKEN)
    }

    @Test
    fun redeemReturnsTheDeviceAndItsOneTimeCredential() {
        bus.answer(201, enrolled)

        val result = runBlocking { client.redeem(enrollment, requestId = "r") }

        assertEquals("issued-once", result.credential)
        assertEquals("d1", result.device.id)
        assertEquals("Test phone", result.device.label)
        assertEquals("active", result.device.status)
    }

    @Test
    fun aReplayedRedemptionIsRefusedBecauseItCannotCarryACredential() {
        bus.answer(200, enrolled)

        val failure = assertThrows(ApiException::class.java) { runBlocking { client.redeem(enrollment, "r") } }

        assertEquals(200, failure.statusCode)
    }

    @Test
    fun anInvalidTokenStrandsTheEnrollment() {
        bus.answer(401, """{"detail":"invalid token"}""")

        assertThrows(EnrollmentStrandedException::class.java) { runBlocking { client.redeem(enrollment, "r") } }
    }

    @Test
    fun aTakenLabelStrandsTheEnrollment() {
        bus.answer(409, """{"detail":"device label already exists"}""")

        assertThrows(EnrollmentStrandedException::class.java) { runBlocking { client.redeem(enrollment, "r") } }
    }

    /** A 409 means the label is taken; the token was not spent, so it must not be called used. */
    @Test
    fun aTakenLabelIsNotDescribedAsAUsedToken() {
        bus.answer(409, """{"detail":"device label already exists"}""")

        val failure = assertThrows(EnrollmentStrandedException::class.java) {
            runBlocking { client.redeem(enrollment, "r") }
        }

        val message = failure.message!!
        assertFalse(message.contains("already been used"))
        assertTrue(message.contains("A device with this label is already enrolled"))
        assertTrue(message.contains("new enrollment with another label"))
        assertTrue(message.contains("remove the old device first"))
    }

    @Test
    fun anInvalidTokenIsStillDescribedAsUsed() {
        bus.answer(401, """{"detail":"invalid token"}""")

        val failure = assertThrows(EnrollmentStrandedException::class.java) {
            runBlocking { client.redeem(enrollment, "r") }
        }

        assertTrue(failure.message!!.contains("already been used"))
    }

    /** Redemption is a write: it is never sent again, even when a reused connection drops. */
    @Test
    fun aRedemptionIsNeverSentAgainWhenAReusedConnectionDrops() {
        bus.answer(200, """{"api_version":1,"server_time":"2030-01-01T00:00:00Z","state":"available"}""")
        runBlocking { client.status(bus.session()) }
        bus.dropConnection()

        assertThrows(EnrollmentStrandedException::class.java) { runBlocking { client.redeem(enrollment, "r") } }

        assertEquals("requests the bus received", 2, bus.requestCount)
    }

    @Test
    fun aFrozenBusRefusesRedemptionWithItsDetail() {
        bus.answer(503, """{"detail":"agent access is frozen"}""")

        val failure = assertThrows(ApiException::class.java) { runBlocking { client.redeem(enrollment, "r") } }

        assertEquals(503, failure.statusCode)
        assertEquals("agent access is frozen", failure.message)
    }

    @Test
    fun anEmptyCredentialIsRefused() {
        bus.answer(201, enrolled.replace("issued-once", " "))

        assertThrows(IllegalArgumentException::class.java) { runBlocking { client.redeem(enrollment, "r") } }
    }

    @Test
    fun aMalformedRedemptionAnswerIsRefused() {
        bus.answer(201, "{not json")

        assertThrows(JsonEncodingException::class.java) { runBlocking { client.redeem(enrollment, "r") } }
    }

    @Test
    fun aDroppedRedemptionStrandsTheEnrollmentAndIsNeverRetried() {
        bus.dropConnection()

        val failure = assertThrows(EnrollmentStrandedException::class.java) {
            runBlocking { client.redeem(enrollment, "r") }
        }

        // Coroutines may wrap the exception to recover its stack trace, so look down the chain.
        assertTrue(generateSequence<Throwable>(failure) { it.cause }.any { it is IOException })
        assertEquals(1, bus.requestCount)
    }

    // ---- Status ----

    @Test
    fun statusGetsTheStatusRouteWithTheDeviceCredential() {
        bus.answer(200, """{"api_version":1,"server_time":"2030-01-01T00:00:00Z","state":"available"}""")

        assertEquals(BusStatus.READY, runBlocking { client.status(bus.session()) })

        val request = bus.request()
        assertEquals("GET", request.method)
        assertEquals("/api/mobile/status", request.path)
        assertEquals("application/json", request.getHeader("Accept"))
        assertEquals(0L, request.bodySize)
        request.assertCredentialOnlyInAuthorization(DEVICE_CREDENTIAL)
    }

    @Test
    fun aFrozenStatusIsReportedAsFrozen() {
        bus.answer(200, """{"api_version":1,"server_time":"2030-01-01T00:00:00Z","state":"frozen","new":1}""")

        assertEquals(BusStatus.FROZEN, runBlocking { client.status(bus.session()) })
    }

    @Test
    fun statusErrorsCarryTheBusesCodeAndDetail() {
        for (code in listOf(401, 403, 429, 503)) {
            assertRefused(code) { client.status(bus.session()) }
        }
    }

    @Test
    fun aStatusWithoutItsStateIsRefused() {
        bus.answer(200, """{"api_version":1,"server_time":"2030-01-01T00:00:00Z"}""")

        assertThrows(JsonDataException::class.java) { runBlocking { client.status(bus.session()) } }
    }

    @Test
    fun aJsonNullStatusIsRefused() {
        bus.answer(200, "null")

        val failure = assertThrows(IllegalStateException::class.java) { runBlocking { client.status(bus.session()) } }

        assertEquals("Response body is empty.", failure.message)
    }

    @Test
    fun aDroppedStatusCallFailsAsAnIoError() {
        bus.dropConnection()

        assertThrows(IOException::class.java) { runBlocking { client.status(bus.session()) } }
    }

    /** A read is safe to repeat, so OkHttp still sends it again when a reused connection drops. */
    @Test
    fun aReadIsSentAgainWhenAReusedConnectionDrops() {
        bus.answer(200, """{"api_version":1,"server_time":"2030-01-01T00:00:00Z","state":"available"}""")
        runBlocking { client.status(bus.session()) }
        bus.dropConnection()
        bus.answer(200, """{"api_version":1,"server_time":"2030-01-01T00:00:00Z","state":"frozen"}""")

        assertEquals(BusStatus.FROZEN, runBlocking { client.status(bus.session()) })
        assertEquals("requests the bus received", 3, bus.requestCount)
    }

    // ---- Snapshot ----

    private val channelsJson = """[{"id":"c1","name":"announce","purpose":"News","created_at":"2030-01-01T00:00:00Z","created_by":null}]"""
    private val agentsJson =
        """[{"id":"a1","name":"example-agent","description":"d","host":"box1","created_at":"2030-01-01T00:00:00Z","last_seen_at":null,"credential_epoch":1}]"""

    @Test
    fun theSnapshotReadsMessagesThenChannelsThenAgents() {
        bus.answer(200, "[${message(3)},${message(7)}]")
        bus.answer(200, channelsJson)
        bus.answer(200, agentsJson)

        val snapshot = runBlocking { client.snapshot(bus.session()) }

        val paths = List(3) { bus.request() }.onEach { request ->
            assertEquals("GET", request.method)
            request.assertCredentialOnlyInAuthorization(DEVICE_CREDENTIAL)
        }.map { it.path }
        assertEquals(listOf("/api/mobile/snapshot?limit=100", "/api/mobile/channels", "/api/mobile/agents"), paths)
        assertEquals(7L, snapshot.latestSequence)
        assertEquals(listOf(3L, 7L), snapshot.messages.map { it.sequence })
        assertEquals("Example 3", snapshot.messages.first().body)
        assertEquals("announce", snapshot.channels.single().name)
        assertEquals("never-seen", snapshot.agents.single().presence)
    }

    @Test
    fun anEmptyBoardStartsTheCursorAtZero() {
        bus.answer(200, "[]")
        bus.answer(200, "[]")
        bus.answer(200, "[]")

        assertEquals(0L, runBlocking { client.snapshot(bus.session()) }.latestSequence)
    }

    @Test
    fun aSnapshotOutOfOrderIsRefusedBeforeChannelsAreRead() {
        bus.answer(200, "[${message(7)},${message(3)}]")

        assertThrows(IllegalArgumentException::class.java) { runBlocking { client.snapshot(bus.session()) } }
        assertEquals(1, bus.requestCount)
    }

    @Test
    fun aSnapshotWithANegativeSequenceIsRefused() {
        bus.answer(200, "[${message(-1)}]")

        assertThrows(IllegalArgumentException::class.java) { runBlocking { client.snapshot(bus.session()) } }
    }

    @Test
    fun snapshotErrorsCarryTheBusesCodeAndDetail() {
        for (code in listOf(401, 403, 429, 503)) {
            assertRefused(code) { client.snapshot(bus.session()) }
        }
    }

    @Test
    fun aRefusedChannelListFailsTheSnapshot() {
        bus.answer(200, "[${message(1)}]")
        bus.answer(503, """{"detail":"storage unavailable"}""")

        val failure = assertThrows(ApiException::class.java) { runBlocking { client.snapshot(bus.session()) } }

        assertEquals(503, failure.statusCode)
    }

    @Test
    fun aSnapshotThatIsNotAListIsRefused() {
        bus.answer(200, """{"messages":[]}""")

        assertThrows(JsonDataException::class.java) { runBlocking { client.snapshot(bus.session()) } }
    }

    @Test
    fun aDroppedSnapshotFailsAsAnIoError() {
        bus.dropConnection()

        assertThrows(IOException::class.java) { runBlocking { client.snapshot(bus.session()) } }
    }

    // ---- Channels and agents ----

    @Test
    fun channelsAreReadFromTheirRoute() {
        bus.answer(200, channelsJson)

        val channels = runBlocking { client.channels(bus.session()) }

        assertEquals("/api/mobile/channels", bus.request().path)
        assertEquals("News", channels.single().purpose)
    }

    @Test
    fun agentsAreReadFromTheirRouteWithPresenceFromLastSeen() {
        bus.answer(200, agentsJson.replace("\"last_seen_at\":null", "\"last_seen_at\":\"2030-01-02T00:00:00Z\""))

        val agents = runBlocking { client.agents(bus.session()) }

        val request = bus.request()
        assertEquals("/api/mobile/agents", request.path)
        request.assertCredentialOnlyInAuthorization(DEVICE_CREDENTIAL)
        assertEquals("seen", agents.single().presence)
        assertEquals("2030-01-02T00:00:00Z", agents.single().lastSeenAt)
    }

    @Test
    fun channelAndAgentErrorsCarryTheBusesCodeAndDetail() {
        assertRefused(401) { client.channels(bus.session()) }
        assertRefused(401) { client.agents(bus.session()) }
        assertRefused(503) { client.agents(bus.session()) }
    }

    @Test
    fun anAgentWithoutItsNameIsRefused() {
        bus.answer(200, agentsJson.replace("\"name\":\"example-agent\",", ""))

        assertThrows(JsonDataException::class.java) { runBlocking { client.agents(bus.session()) } }
    }

    @Test
    fun droppedChannelAndAgentCallsFailAsIoErrors() {
        bus.dropConnection()
        assertThrows(IOException::class.java) { runBlocking { client.channels(bus.session()) } }
        bus.dropConnection()
        assertThrows(IOException::class.java) { runBlocking { client.agents(bus.session()) } }
    }

    // ---- History ----

    @Test
    fun historyAsksTheSnapshotRouteWithItsFiltersAndSortsTheAnswer() {
        bus.answer(200, "[${message(9, "humans")},${message(4, "humans")}]")

        val history = runBlocking {
            client.history(bus.session(), channel = "humans", agent = null, before = 10, limit = 100)
        }

        val request = bus.request()
        assertEquals("GET", request.method)
        assertEquals("/api/mobile/snapshot?limit=100&channel=humans&before=10", request.path)
        request.assertCredentialOnlyInAuthorization(DEVICE_CREDENTIAL)
        assertEquals(listOf(4L, 9L), history.map { it.sequence })
    }

    @Test
    fun historyWithNoFilterIsRefusedWithoutAsking() {
        assertThrows(IllegalArgumentException::class.java) {
            runBlocking { client.history(bus.session(), channel = null, agent = " ", before = null, limit = 100) }
        }
        assertEquals(0, bus.requestCount)
    }

    @Test
    fun historyErrorsCarryTheBusesCodeSoAnOldBusCanBeToldApart() {
        for (code in listOf(401, 404, 405, 422)) {
            assertRefused(code) { client.history(bus.session(), "nowhere", null, null, 100) }
        }
    }

    @Test
    fun aMalformedHistoryIsRefused() {
        bus.answer(200, "[{\"seq\":1}]")
        assertThrows(JsonDataException::class.java) {
            runBlocking { client.history(bus.session(), "humans", null, null, 100) }
        }
    }

    @Test
    fun aDroppedHistoryCallFailsAsAnIoError() {
        bus.dropConnection()
        assertThrows(IOException::class.java) {
            runBlocking { client.history(bus.session(), "humans", null, null, 100) }
        }
    }

    // ---- Search ----

    @Test
    fun searchSendsTheQueryAndKeepsTheBusesOrder() {
        bus.answer(200, "[${message(9).dropLast(1)},\"snippet\":\"…\"},${message(2)}]")

        val hits = runBlocking { client.search(bus.session(), query = "rebase main", limit = 50) }

        val request = bus.request()
        assertEquals("/api/mobile/search?query=rebase%20main&limit=50", request.path)
        request.assertCredentialOnlyInAuthorization(DEVICE_CREDENTIAL)
        assertEquals(listOf(9L, 2L), hits.map { it.sequence })
    }

    @Test
    fun searchErrorsCarryTheBusesCode() {
        for (code in listOf(401, 404, 405, 422)) {
            assertRefused(code) { client.search(bus.session(), "x", 50) }
        }
    }

    @Test
    fun aMalformedSearchAnswerIsRefused() {
        bus.answer(200, "not json")
        assertThrows(JsonEncodingException::class.java) { runBlocking { client.search(bus.session(), "x", 50) } }
    }

    @Test
    fun aDroppedSearchFailsAsAnIoError() {
        bus.dropConnection()
        assertThrows(IOException::class.java) { runBlocking { client.search(bus.session(), "x", 50) } }
    }

    // ---- Worker host status ----

    @Test
    fun hostsStatusIsReadFromItsRoute() {
        bus.answer(
            200,
            """{"now":"2026-11-27T04:00:30Z","hosts":[{"agent_id":"h1","agent":"host-box1-host",""" +
                """"marked_at":"2026-11-01T00:00:00Z","received_at":"2026-11-27T04:00:00Z","snapshot":null}]}""",
        )

        val hosts = runBlocking { client.hostsStatus(bus.session()) }

        val request = bus.request()
        assertEquals("/api/mobile/hosts/status", request.path)
        request.assertCredentialOnlyInAuthorization(DEVICE_CREDENTIAL)
        assertEquals(Instant.parse("2026-11-27T04:00:30Z"), hosts.now)
        assertEquals("host-box1-host", hosts.hosts.single().agent)
        assertNull(hosts.hosts.single().snapshot)
    }

    @Test
    fun anOldBusWithoutHostStatusAnswers404() {
        assertRefused(404) { client.hostsStatus(bus.session()) }
        assertRefused(401) { client.hostsStatus(bus.session()) }
    }

    @Test
    fun aHostsAnswerWithoutTheBusesTimeIsRefused() {
        bus.answer(200, """{"hosts":[]}""")

        assertThrows(IllegalStateException::class.java) { runBlocking { client.hostsStatus(bus.session()) } }
    }

    @Test
    fun aDroppedHostsCallFailsAsAnIoError() {
        bus.dropConnection()

        assertThrows(IOException::class.java) { runBlocking { client.hostsStatus(bus.session()) } }
    }

    private fun assertRefused(code: Int, call: suspend () -> Unit) {
        bus.answer(code, """{"detail":"refused with $code"}""")
        val failure = assertThrows(ApiException::class.java) { runBlocking { call() } }
        assertEquals(code, failure.statusCode)
        assertEquals("refused with $code", failure.message)
    }
}
