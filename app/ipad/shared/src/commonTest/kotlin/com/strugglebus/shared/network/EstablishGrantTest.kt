package com.strugglebus.shared.network

import com.strugglebus.shared.json.JsonEncodingException
import com.strugglebus.shared.json.WireJson
import com.strugglebus.shared.network.FakeBus.Companion.DEVICE_CREDENTIAL
import com.strugglebus.shared.network.FakeBus.Companion.GRANT
import com.strugglebus.shared.text.Utf8
import kotlinx.coroutines.test.runTest
import kotlinx.io.IOException
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

/**
 * The iPad's grant: the password goes in as a CharArray, is written straight to the body's bytes,
 * and is zeroed once the request is done. Not in Android, whose grant takes a String.
 */
class EstablishGrantTest {
    private val bus = FakeBus()
    private val client = MobileApi(bus.clients)

    @AfterTest
    fun stop() {
        client.close()
        bus.close()
    }

    private val granted = """{"device_id":"d1","grant_secret":"$GRANT","guidance":"g"}"""

    private val passwords = listOf(
        "plain",
        "",
        "quote\"inside",
        "back\\slash",
        "controls\u0000\u0001\b\t\n\u000b\u000c\r\u001b\u001f\u007f",
        "separators\u2028and\u2029",
        "pässwörd ünïcödé 日本語 ©",
        "pair \uD83D\uDE00 emoji",
        "lone high \uD83D end",
        "lone low \uDE00 end",
        "trailing high \uD83D",
        "\"\\/<>&'",
    )

    private fun zeroed(chars: CharArray) = chars.all { it == '\u0000' }

    @Test
    fun theBodyIsWhatWireJsonWouldSendForEveryPassword() = runTest {
        for (password in passwords) {
            bus.answer(201, granted)
            val chars = password.toCharArray()

            client.establishGrant(bus.session(), "req-1", chars, "Set up \"the\" phone\n")

            val request = bus.request()
            val expected = Utf8.encode(
                WireJson.encode(GrantRequestWire.serializer(), GrantRequestWire("req-1", password, "Set up \"the\" phone\n")),
            )
            assertContentEquals(expected, request.body, "body for ${password.map { it.code }}")
            assertTrue(zeroed(chars), "the caller's password was not zeroed")
        }
    }

    @Test
    fun theGrantIsAPostWithTheBearerExpecting201() = runTest {
        bus.answer(201, granted)

        val result = client.establishGrant(bus.session(), "req-1", "secret".toCharArray(), "Set up")

        val request = bus.request()
        assertEquals("POST", request.method)
        assertEquals("/api/mobile/grants", request.path)
        assertEquals("Bearer $DEVICE_CREDENTIAL", request.getHeader("Authorization"))
        assertTrue(request.getHeader("Content-Type")!!.startsWith("application/json"))
        assertEquals("d1", result.deviceId)
        assertEquals(GRANT, result.grantSecret)

        bus.answer(200, granted)
        assertEquals(200, assertFailsWith<ApiException> { client.establishGrant(bus.session(), "r", "x".toCharArray(), "r") }.statusCode)
    }

    @Test
    fun theSentBodyIsZeroedAfterwards() = runTest {
        bus.answer(201, granted)

        client.establishGrant(bus.session(), "req-1", "secret".toCharArray(), "Set up")

        val sent = assertNotNull(bus.request().sentBodyArray, "the body was not sent as the API's own bytes")
        assertTrue(sent.all { it == 0.toByte() }, "the body still holds the password")
    }

    @Test
    fun thePasswordIsZeroedWhateverTheOutcome() = runTest {
        val outcomes = listOf<Pair<() -> Unit, (Throwable?) -> Boolean>>(
            { bus.answer(401, """{"detail":"operator password is not valid"}""") } to { it is ApiException },
            { bus.answer(429, """{"detail":"slow down"}""") } to { it is ApiException },
            { bus.answer(201, "{not json") } to { it is JsonEncodingException },
            { bus.answer(201, """{"device_id":"","grant_secret":"g","guidance":"g"}""") } to { it is IllegalArgumentException },
            { bus.dropConnection() } to { it is IOException },
        )
        for ((answer, expected) in outcomes) {
            answer()
            val chars = "pässword\"\uD83D\uDE00".toCharArray()

            val failure = runCatching { client.establishGrant(bus.session(), "req-1", chars, "Set up") }.exceptionOrNull()

            assertTrue(expected(failure), "unexpected outcome $failure")
            assertTrue(zeroed(chars), "the password was not zeroed after $failure")
            assertTrue(bus.request().sentBodyArray!!.all { it == 0.toByte() }, "the body was not zeroed after $failure")
        }
    }

    @Test
    fun aBlankDeviceIdOrSecretIsAnIncompleteGrant() = runTest {
        for (answer in listOf(
            """{"device_id":" ","grant_secret":"g","guidance":"g"}""",
            """{"device_id":"d1","grant_secret":"","guidance":"g"}""",
        )) {
            bus.answer(201, answer)
            val failure = assertFailsWith<IllegalArgumentException> {
                client.establishGrant(bus.session(), "req-1", "x".toCharArray(), "Set up")
            }
            assertEquals("Grant response was incomplete.", failure.message)
        }
    }

    @Test
    fun refusalsAreMappedAsForTheHumansPost() = runTest {
        bus.answer(401, """{"detail":"operator password is not valid"}""")
        val refused = assertFailsWith<ApiException> { client.establishGrant(bus.session(), "r", "x".toCharArray(), "r") }
        assertFalse(refused is CredentialEndedException)
        assertEquals(401, refused.statusCode)
        assertEquals("operator password is not valid", refused.message)

        bus.answer(
            401,
            listOf("Content-Type" to "application/json", "WWW-Authenticate" to "Bearer"),
            """{"detail":"invalid mobile credential"}""",
        )
        val ended = assertFailsWith<CredentialEndedException> { client.establishGrant(bus.session(), "r", "x".toCharArray(), "r") }
        assertEquals("invalid mobile credential", ended.message)

        bus.answer(429, listOf("Retry-After" to "5"), """{"detail":"too many grants"}""")
        val limited = assertFailsWith<ApiException> { client.establishGrant(bus.session(), "r", "x".toCharArray(), "r") }
        assertFalse(limited is CredentialEndedException)
        assertEquals(429, limited.statusCode)
        assertEquals("too many grants", limited.message)
    }
}
