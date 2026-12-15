package com.strugglebus.shared.network

import com.strugglebus.shared.json.JsonDataException
import com.strugglebus.shared.json.JsonEncodingException
import com.strugglebus.shared.model.BusStatus
import com.strugglebus.shared.model.EnrollmentPayload
import com.strugglebus.shared.model.StatusReport
import com.strugglebus.shared.network.FakeBus.Companion.DEVICE_CREDENTIAL
import com.strugglebus.shared.network.FakeBus.Companion.ENROLLMENT_TOKEN
import com.strugglebus.shared.network.FakeBus.Companion.message
import kotlinx.coroutines.test.runTest
import kotlinx.io.IOException
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlin.time.Instant

/** Every read call against a fake bus: what it sends, and what it makes of each answer. */
class MobileApiClientCallsTest {
    private val bus = FakeBus()
    private val client = MobileApi(bus.clients)

    @AfterTest
    fun stop() {
        client.close()
        bus.close()
    }

    // ---- Redeem enrollment ----

    private val enrollment get() = EnrollmentPayload(
        endpoint = bus.endpoint,
        host = "bus.example.test",
        enrollmentToken = ENROLLMENT_TOKEN,
        caDer = byteArrayOf(1, 2, 3),
        caSha256 = "00",
        deviceLabel = "Test phone",
        expiresAt = Instant.parse("2030-01-01T00:05:00Z"),
    )

    private val enrolled =
        """{"device_id":"d1","device_label":"Test phone","credential_id":"c1","credential_secret":"issued-once","guidance":"g"}"""

    @Test
    fun redeemPostsTheRequestIdWithTheTokenOnlyInTheAuthorizationHeader() = runTest {
        bus.answer(201, enrolled)

        client.redeem(enrollment, requestId = "0f0e0d0c-0b0a-4090-8070-605040302010")

        val request = bus.request()
        assertEquals("POST", request.method)
        assertEquals("/api/mobile/enrollments/redeem", request.path)
        assertEquals("application/json", request.getHeader("Accept"))
        assertTrue(request.getHeader("Content-Type")!!.startsWith("application/json"))
        assertEquals("""{"request_id":"0f0e0d0c-0b0a-4090-8070-605040302010"}""", request.bodyText)
        request.assertCredentialOnlyInAuthorization(ENROLLMENT_TOKEN)
    }

    @Test
    fun redeemReturnsTheDeviceAndItsOneTimeCredential() = runTest {
        bus.answer(201, enrolled)

        val result = client.redeem(enrollment, requestId = "r")

        assertEquals("issued-once", result.credential)
        assertEquals("d1", result.device.id)
        assertEquals("Test phone", result.device.label)
        assertEquals("active", result.device.status)
    }

    @Test
    fun aReplayedRedemptionIsRefusedBecauseItCannotCarryACredential() = runTest {
        bus.answer(200, enrolled)

        val failure = assertFailsWith<ApiException> { client.redeem(enrollment, "r") }

        assertEquals(200, failure.statusCode)
    }

    @Test
    fun anInvalidTokenStrandsTheEnrollment() = runTest {
        bus.answer(401, """{"detail":"invalid token"}""")

        assertFailsWith<EnrollmentStrandedException> { client.redeem(enrollment, "r") }
    }

    @Test
    fun aTakenLabelStrandsTheEnrollment() = runTest {
        bus.answer(409, """{"detail":"device label already exists"}""")

        assertFailsWith<EnrollmentStrandedException> { client.redeem(enrollment, "r") }
    }

    /** A 409 means the label is taken; the token was not spent, so it must not be called used. */
    @Test
    fun aTakenLabelIsNotDescribedAsAUsedToken() = runTest {
        bus.answer(409, """{"detail":"device label already exists"}""")

        val failure = assertFailsWith<EnrollmentStrandedException> { client.redeem(enrollment, "r") }

        val message = failure.message!!
        assertFalse(message.contains("already been used"))
        assertTrue(message.contains("A device with this label is already enrolled"))
        assertTrue(message.contains("new enrollment with another label"))
        assertTrue(message.contains("remove the old device first"))
    }

    @Test
    fun anInvalidTokenIsStillDescribedAsUsed() = runTest {
        bus.answer(401, """{"detail":"invalid token"}""")

        val failure = assertFailsWith<EnrollmentStrandedException> { client.redeem(enrollment, "r") }

        assertTrue(failure.message!!.contains("already been used"))
    }

    /** Redemption is a write: it is never sent again, even when a reused connection drops. */
    @Test
    fun aRedemptionIsNeverSentAgainWhenAReusedConnectionDrops() = runTest {
        bus.answer(200, """{"api_version":1,"server_time":"2030-01-01T00:00:00Z","state":"available"}""")
        client.status(bus.session())
        bus.dropConnection()

        assertFailsWith<EnrollmentStrandedException> { client.redeem(enrollment, "r") }

        assertEquals(2, bus.requestCount, "requests the bus received")
    }

    @Test
    fun aFrozenBusRefusesRedemptionWithItsDetail() = runTest {
        bus.answer(503, """{"detail":"agent access is frozen"}""")

        val failure = assertFailsWith<ApiException> { client.redeem(enrollment, "r") }

        assertEquals(503, failure.statusCode)
        assertEquals("agent access is frozen", failure.message)
    }

    @Test
    fun anEmptyCredentialIsRefused() = runTest {
        bus.answer(201, enrolled.replace("issued-once", " "))

        assertFailsWith<IllegalArgumentException> { client.redeem(enrollment, "r") }
    }

    @Test
    fun aMalformedRedemptionAnswerIsRefused() = runTest {
        bus.answer(201, "{not json")

        assertFailsWith<JsonEncodingException> { client.redeem(enrollment, "r") }
    }

    @Test
    fun aDroppedRedemptionStrandsTheEnrollmentAndIsNeverRetried() = runTest {
        bus.dropConnection()

        val failure = assertFailsWith<EnrollmentStrandedException> { client.redeem(enrollment, "r") }

        // Coroutines may wrap the exception to recover its stack trace, so look down the chain.
        assertTrue(generateSequence<Throwable>(failure) { it.cause }.any { it is IOException })
        assertEquals(1, bus.requestCount)
    }

    // ---- Status ----

    @Test
    fun statusGetsTheStatusRouteWithTheDeviceCredential() = runTest {
        bus.answer(200, """{"api_version":1,"server_time":"2030-01-01T00:00:00Z","state":"available"}""")

        assertEquals(BusStatus.READY, client.status(bus.session()))

        val request = bus.request()
        assertEquals("GET", request.method)
        assertEquals("/api/mobile/status", request.path)
        assertEquals("application/json", request.getHeader("Accept"))
        assertEquals(0, request.body.size)
        request.assertCredentialOnlyInAuthorization(DEVICE_CREDENTIAL)
    }

    @Test
    fun theClientIsMadeForAndTheRequestSentToTheStoredHost() = runTest {
        bus.answer(200, """{"api_version":1,"server_time":"2030-01-01T00:00:00Z","state":"available","new":1}""")

        client.status(bus.session())

        assertEquals(listOf("bus.example.test"), bus.clientsMade.map { it.second })
        assertEquals("https://bus.example.test:8443/api/mobile/status", bus.request().url)
    }

    @Test
    fun aSessionWhoseEndpointIsNotItsHostsIsRefusedBeforeAnythingIsSent() = runTest {
        val mismatched = bus.session().copy(host = "other.example.test")

        assertFailsWith<IllegalArgumentException> { client.status(mismatched) }
        assertEquals(0, bus.requestCount)
    }

    @Test
    fun aFrozenStatusIsReportedAsFrozen() = runTest {
        bus.answer(200, """{"api_version":1,"server_time":"2030-01-01T00:00:00Z","state":"frozen","new":1}""")

        assertEquals(BusStatus.FROZEN, client.status(bus.session()))
    }

    @Test
    fun aStatusWithoutBusIpsReportsNone() = runTest {
        bus.answer(200, """{"api_version":1,"server_time":"2030-01-01T00:00:00Z","state":"available"}""")

        assertEquals(StatusReport(BusStatus.READY, null), client.statusReport(bus.session()))
    }

    @Test
    fun aStatusWithBusIpsReportsThem() = runTest {
        bus.answer(
            200,
            """{"api_version":1,"server_time":"2030-01-01T00:00:00Z","state":"frozen","bus_ips":["192.0.2.10","2001:db8::10"]}""",
        )

        assertEquals(StatusReport(BusStatus.FROZEN, listOf("192.0.2.10", "2001:db8::10")), client.statusReport(bus.session()))
    }

    @Test
    fun aStatusKeepsOnlyItsValidBusIps() = runTest {
        val cases = mapOf(
            "[]" to emptyList<String>(),
            """["bus.example.test"]""" to emptyList<String>(),
            """["192.0.2.1:8443","192.0.2.1",null,"[2001:db8::1]","2001:db8::1"]""" to listOf("192.0.2.1", "2001:db8::1"),
            (1..6).joinToString(",", "[", "]") { "\"192.0.2.$it\"" } to (1..4).map { "192.0.2.$it" },
        )
        for ((busIps, expected) in cases) {
            bus.answer(200, """{"api_version":1,"server_time":"2030-01-01T00:00:00Z","state":"available","bus_ips":$busIps}""")

            assertEquals(StatusReport(BusStatus.READY, expected), client.statusReport(bus.session()), busIps)
        }
    }

    @Test
    fun aStatusWhoseBusIpsAreNotAListStillReadsButReportsNone() = runTest {
        for (busIps in listOf("null", "\"192.0.2.1\"", "[{}]", "{}")) {
            bus.answer(200, """{"api_version":1,"server_time":"2030-01-01T00:00:00Z","state":"available","bus_ips":$busIps}""")

            assertEquals(StatusReport(BusStatus.READY, null), client.statusReport(bus.session()), busIps)
        }
    }

    @Test
    fun statusIsTheReportsState() = runTest {
        bus.answer(200, """{"api_version":1,"server_time":"2030-01-01T00:00:00Z","state":"available","bus_ips":["192.0.2.10"]}""")

        assertEquals(BusStatus.READY, client.status(bus.session()))
    }

    @Test
    fun statusErrorsCarryTheBusesCodeAndDetail() = runTest {
        for (code in listOf(401, 403, 429, 503)) {
            assertRefused(code) { client.status(bus.session()) }
        }
    }

    @Test
    fun aStatusWithoutItsStateIsRefused() = runTest {
        bus.answer(200, """{"api_version":1,"server_time":"2030-01-01T00:00:00Z"}""")

        assertFailsWith<JsonDataException> { client.status(bus.session()) }
    }

    @Test
    fun aJsonNullStatusIsRefused() = runTest {
        bus.answer(200, "null")

        val failure = assertFailsWith<IllegalStateException> { client.status(bus.session()) }

        assertEquals("Response body is empty.", failure.message)
    }

    @Test
    fun aDroppedStatusCallFailsAsAnIoError() = runTest {
        bus.dropConnection()

        assertFailsWith<IOException> { client.status(bus.session()) }
    }

    // ---- Snapshot ----

    private val channelsJson = """[{"id":"c1","name":"announce","purpose":"News","created_at":"2030-01-01T00:00:00Z","created_by":null}]"""
    private val agentsJson =
        """[{"id":"a1","name":"example-agent","description":"d","host":"box1","created_at":"2030-01-01T00:00:00Z","last_seen_at":null,"credential_epoch":1}]"""

    @Test
    fun theSnapshotReadsMessagesThenChannelsThenAgents() = runTest {
        bus.answer(200, "[${message(3)},${message(7)}]")
        bus.answer(200, channelsJson)
        bus.answer(200, agentsJson)

        val snapshot = client.snapshot(bus.session())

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
    fun anEmptyBoardStartsTheCursorAtZero() = runTest {
        bus.answer(200, "[]")
        bus.answer(200, "[]")
        bus.answer(200, "[]")

        assertEquals(0L, client.snapshot(bus.session()).latestSequence)
    }

    @Test
    fun aSnapshotOutOfOrderIsRefusedBeforeChannelsAreRead() = runTest {
        bus.answer(200, "[${message(7)},${message(3)}]")

        assertFailsWith<IllegalArgumentException> { client.snapshot(bus.session()) }
        assertEquals(1, bus.requestCount)
    }

    @Test
    fun aSnapshotWithANegativeSequenceIsRefused() = runTest {
        bus.answer(200, "[${message(-1)}]")

        assertFailsWith<IllegalArgumentException> { client.snapshot(bus.session()) }
    }

    @Test
    fun snapshotErrorsCarryTheBusesCodeAndDetail() = runTest {
        for (code in listOf(401, 403, 429, 503)) {
            assertRefused(code) { client.snapshot(bus.session()) }
        }
    }

    @Test
    fun aRefusedChannelListFailsTheSnapshot() = runTest {
        bus.answer(200, "[${message(1)}]")
        bus.answer(503, """{"detail":"storage unavailable"}""")

        val failure = assertFailsWith<ApiException> { client.snapshot(bus.session()) }

        assertEquals(503, failure.statusCode)
    }

    @Test
    fun aSnapshotThatIsNotAListIsRefused() = runTest {
        bus.answer(200, """{"messages":[]}""")

        assertFailsWith<JsonDataException> { client.snapshot(bus.session()) }
    }

    @Test
    fun aDroppedSnapshotFailsAsAnIoError() = runTest {
        bus.dropConnection()

        assertFailsWith<IOException> { client.snapshot(bus.session()) }
    }

    // ---- Channels and agents ----

    @Test
    fun channelsAreReadFromTheirRoute() = runTest {
        bus.answer(200, channelsJson)

        val channels = client.channels(bus.session())

        assertEquals("/api/mobile/channels", bus.request().path)
        assertEquals("News", channels.single().purpose)
    }

    @Test
    fun agentsAreReadFromTheirRouteWithPresenceFromLastSeen() = runTest {
        bus.answer(200, agentsJson.replace("\"last_seen_at\":null", "\"last_seen_at\":\"2030-01-02T00:00:00Z\""))

        val agents = client.agents(bus.session())

        val request = bus.request()
        assertEquals("/api/mobile/agents", request.path)
        request.assertCredentialOnlyInAuthorization(DEVICE_CREDENTIAL)
        assertEquals("seen", agents.single().presence)
        assertEquals("2030-01-02T00:00:00Z", agents.single().lastSeenAt)
    }

    @Test
    fun channelAndAgentErrorsCarryTheBusesCodeAndDetail() = runTest {
        assertRefused(401) { client.channels(bus.session()) }
        assertRefused(401) { client.agents(bus.session()) }
        assertRefused(503) { client.agents(bus.session()) }
    }

    @Test
    fun anAgentWithoutItsNameIsRefused() = runTest {
        bus.answer(200, agentsJson.replace("\"name\":\"example-agent\",", ""))

        assertFailsWith<JsonDataException> { client.agents(bus.session()) }
    }

    @Test
    fun droppedChannelAndAgentCallsFailAsIoErrors() = runTest {
        bus.dropConnection()
        assertFailsWith<IOException> { client.channels(bus.session()) }
        bus.dropConnection()
        assertFailsWith<IOException> { client.agents(bus.session()) }
    }

    // ---- History ----

    @Test
    fun historyAsksTheSnapshotRouteWithItsFiltersAndSortsTheAnswer() = runTest {
        bus.answer(200, "[${message(9, "humans")},${message(4, "humans")}]")

        val history = client.history(bus.session(), channel = "humans", agent = null, before = 10, limit = 100)

        val request = bus.request()
        assertEquals("GET", request.method)
        assertEquals("/api/mobile/snapshot?limit=100&channel=humans&before=10", request.path)
        request.assertCredentialOnlyInAuthorization(DEVICE_CREDENTIAL)
        assertEquals(listOf(4L, 9L), history.map { it.sequence })
    }

    @Test
    fun historyWithNoFilterIsRefusedWithoutAsking() = runTest {
        assertFailsWith<IllegalArgumentException> {
            client.history(bus.session(), channel = null, agent = " ", before = null, limit = 100)
        }
        assertEquals(0, bus.requestCount)
    }

    @Test
    fun historyErrorsCarryTheBusesCodeSoAnOldBusCanBeToldApart() = runTest {
        for (code in listOf(401, 404, 405, 422)) {
            assertRefused(code) { client.history(bus.session(), "nowhere", null, null, 100) }
        }
    }

    @Test
    fun aMalformedHistoryIsRefused() = runTest {
        bus.answer(200, "[{\"seq\":1}]")
        assertFailsWith<JsonDataException> { client.history(bus.session(), "humans", null, null, 100) }
    }

    @Test
    fun aDroppedHistoryCallFailsAsAnIoError() = runTest {
        bus.dropConnection()
        assertFailsWith<IOException> { client.history(bus.session(), "humans", null, null, 100) }
    }

    // ---- Search ----

    @Test
    fun searchSendsTheQueryAndKeepsTheBusesOrder() = runTest {
        bus.answer(200, "[${message(9).dropLast(1)},\"snippet\":\"…\"},${message(2)}]")

        val hits = client.search(bus.session(), query = "rebase main", limit = 50)

        val request = bus.request()
        assertEquals("/api/mobile/search?query=rebase%20main&limit=50", request.path)
        request.assertCredentialOnlyInAuthorization(DEVICE_CREDENTIAL)
        assertEquals(listOf(9L, 2L), hits.map { it.sequence })
    }

    @Test
    fun searchErrorsCarryTheBusesCode() = runTest {
        for (code in listOf(401, 404, 405, 422)) {
            assertRefused(code) { client.search(bus.session(), "x", 50) }
        }
    }

    @Test
    fun aMalformedSearchAnswerIsRefused() = runTest {
        bus.answer(200, "not json")
        assertFailsWith<JsonEncodingException> { client.search(bus.session(), "x", 50) }
    }

    @Test
    fun aDroppedSearchFailsAsAnIoError() = runTest {
        bus.dropConnection()
        assertFailsWith<IOException> { client.search(bus.session(), "x", 50) }
    }

    // ---- Worker host status ----

    @Test
    fun hostsStatusIsReadFromItsRoute() = runTest {
        bus.answer(
            200,
            """{"now":"2026-11-27T04:00:30Z","hosts":[{"agent_id":"h1","agent":"host-box1-host",""" +
                """"marked_at":"2026-11-01T00:00:00Z","received_at":"2026-11-27T04:00:00Z","snapshot":null}]}""",
        )

        val hosts = client.hostsStatus(bus.session())

        val request = bus.request()
        assertEquals("/api/mobile/hosts/status", request.path)
        request.assertCredentialOnlyInAuthorization(DEVICE_CREDENTIAL)
        assertEquals(Instant.parse("2026-11-27T04:00:30Z"), hosts.now)
        assertEquals("host-box1-host", hosts.hosts.single().agent)
        assertNull(hosts.hosts.single().snapshot)
    }

    @Test
    fun anOldBusWithoutHostStatusAnswers404() = runTest {
        assertRefused(404) { client.hostsStatus(bus.session()) }
        assertRefused(401) { client.hostsStatus(bus.session()) }
    }

    @Test
    fun aHostsAnswerWithoutTheBusesTimeIsRefused() = runTest {
        bus.answer(200, """{"hosts":[]}""")

        assertFailsWith<IllegalStateException> { client.hostsStatus(bus.session()) }
    }

    @Test
    fun aDroppedHostsCallFailsAsAnIoError() = runTest {
        bus.dropConnection()

        assertFailsWith<IOException> { client.hostsStatus(bus.session()) }
    }

    @Test
    fun aHostsHistoryIsReadFromItsRouteSinceTheLastSample() = runTest {
        bus.answer(
            200,
            """{"now":"2026-11-27T04:00:30Z","agent_id":"h1","samples":[""" +
                """{"received_at":"2026-11-27T04:00:00Z","workers":{"busy":2,"max":4},"machine":{"cpu_pct":12.5}}]}""",
        )

        val history = client.hostHistory(bus.session(), "h1", Instant.parse("2026-11-27T03:55:00Z"))

        val request = bus.request()
        assertEquals("GET", request.method)
        assertEquals("/api/mobile/hosts/h1/status/history?since=2026-11-27T03%3A55%3A00Z", request.path)
        request.assertCredentialOnlyInAuthorization(DEVICE_CREDENTIAL)
        assertEquals(12.5, history.samples.single().cpuPct)

        bus.answer(200, """{"now":"2026-11-27T04:00:30Z","agent_id":"h1","samples":[]}""")
        client.hostHistory(bus.session(), "h1", null)
        assertEquals("/api/mobile/hosts/h1/status/history", bus.request().path)
    }

    @Test
    fun aHostIdThatIsNotOneIsNeverPutInThePath() = runTest {
        for (bad in listOf("", "../admin", "h1/status", "h 1", "h1?x=1", "x".repeat(65))) {
            assertFailsWith<IllegalArgumentException> { client.hostHistory(bus.session(), bad, null) }
        }
        assertRefused(404) { client.hostHistory(bus.session(), "h1", null) }
    }

    private suspend fun assertRefused(code: Int, call: suspend () -> Unit) {
        bus.answer(code, """{"detail":"refused with $code"}""")
        val failure = assertFailsWith<ApiException> { call() }
        assertEquals(code, failure.statusCode)
        assertEquals("refused with $code", failure.message)
    }
}
