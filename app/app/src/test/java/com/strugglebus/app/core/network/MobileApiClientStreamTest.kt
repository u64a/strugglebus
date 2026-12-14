package com.strugglebus.app.core.network

import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.network.FakeBus.Companion.DEVICE_CREDENTIAL
import com.strugglebus.app.core.network.FakeBus.Companion.message
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.SocketPolicy
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.concurrent.TimeUnit

/** The live stream against a fake bus: the request, each kind of event, and how it ends. */
class MobileApiClientStreamTest {
    private val bus = FakeBus()
    private val client = MobileApiClient(bus.moshi, clientProvider = bus.clients)
    private val received = mutableListOf<BusMessage>()
    private var opened = 0

    @After
    fun stop() = bus.close()

    private fun stream(cursor: Long = 0, channel: String? = null): StreamEnd = runBlocking {
        client.stream(bus.session(), cursor, channel, onOpen = { opened += 1 }, onMessage = { received += it })
    }

    private fun events(body: String) = bus.answer(
        MockResponse().setHeader("Content-Type", "text/event-stream; charset=utf-8").setBody(body),
    )

    private fun messageEvent(sequence: Long, channel: String = "announce") =
        "id: $sequence\nevent: message\ndata: ${message(sequence, channel)}\n\n"

    @Test
    fun theStreamAsksForEventsFromTheCursorWithTheCredentialOnlyInAuthorization() {
        events("")

        stream(cursor = 1234, channel = "humans")

        val request = bus.request()
        assertEquals("GET", request.method)
        assertEquals("/api/mobile/stream?since=1234&channel=humans", request.path)
        assertEquals("text/event-stream", request.getHeader("Accept"))
        assertEquals("1234", request.getHeader("Last-Event-ID"))
        request.assertCredentialOnlyInAuthorization(DEVICE_CREDENTIAL)
    }

    @Test
    fun messagesAreHandedOnInOrderAndAQuietEndIsARoutineClosure() {
        events(": heartbeat\n\n" + messageEvent(5) + ": heartbeat\n\n" + messageEvent(6))

        val end = stream(cursor = 4)

        assertEquals(StreamEnd.RoutineClosure, end)
        assertEquals(1, opened)
        assertEquals(listOf(5L, 6L), received.map { it.sequence })
        assertEquals("example-agent", received.first().agentName)
    }

    @Test
    fun aTerminalEventEndsTheStreamWithItsNameAndDetail() {
        events(messageEvent(5) + "event: credential_inactive\ndata: {\"detail\":\"authenticated credential is inactive\"}\n\n")

        val end = stream()

        assertEquals(StreamEnd.Terminal("credential_inactive", "authenticated credential is inactive"), end)
        assertEquals(listOf(5L), received.map { it.sequence })
    }

    @Test
    fun aServerStoppingEventEndsTheStreamAsTerminal() {
        events("event: server_stopping\ndata: {\"detail\":\"restarting\"}\n\n")

        assertEquals(StreamEnd.Terminal("server_stopping", "restarting"), stream())
    }

    @Test
    fun aMalformedEventIsAProtocolFailure() {
        events("id: 7\nevent: message\ndata: ${message(8)}\n\n")

        val end = stream()

        assertEquals(StreamEnd.ProtocolFailure("Message sequence does not match its SSE id."), end)
        assertTrue(received.isEmpty())
    }

    @Test
    fun aMessageOutsideTheRequestedChannelIsAProtocolFailure() {
        events(messageEvent(3, channel = "announce"))

        assertEquals(
            StreamEnd.ProtocolFailure("Received a message outside the requested channel."),
            stream(channel = "humans"),
        )
    }

    @Test
    fun anUnknownEventIsAProtocolFailure() {
        events("event: surprise\ndata: {}\n\n")

        assertEquals(StreamEnd.ProtocolFailure("Unsupported SSE event type."), stream())
    }

    @Test
    fun anAnswerThatIsNotAnEventStreamIsAProtocolFailureAndNeverOpens() {
        bus.answer(200, "[]")

        assertEquals(StreamEnd.ProtocolFailure("Stream response is not text/event-stream."), stream())
        assertEquals(0, opened)
    }

    @Test
    fun anUnauthorizedStreamEndsWithTheBusesDetail() {
        bus.answer(401, """{"detail":"credential is not valid"}""")

        assertEquals(StreamEnd.Unauthorized("credential is not valid"), stream())
    }

    @Test
    fun aRateLimitedStreamWaitsAsLongAsTheBusAsks() {
        bus.answer(MockResponse().setResponseCode(429).setHeader("Retry-After", "1").setBody("""{"detail":"busy"}"""))

        assertEquals(StreamEnd.RateLimited(1_000L), stream())
    }

    @Test
    fun otherRefusalsAreRetryableWithTheBusesDetail() {
        for (code in listOf(404, 503)) {
            bus.answer(code, """{"detail":"refused with $code"}""")
            assertEquals(StreamEnd.RetryableFailure("refused with $code"), stream())
        }
        assertEquals(0, opened)
    }

    @Test
    fun aConnectionDroppedBeforeTheAnswerIsRetryable() {
        bus.dropConnection()

        // Only the detail: which of the three failures this counts as depends on the OS (on Linux
        // OkHttp retries localhost's other address, ::1, and is refused there).
        val end = stream()
        assertTrue(end is StreamEnd.RetryableFailure)
        assertEquals("Connection interrupted.", (end as StreamEnd.RetryableFailure).detail)
    }

    @Test
    fun aConnectionDroppedMidStreamIsRetryableAndKeepsWhatArrived() {
        bus.answer(
            MockResponse()
                .setHeader("Content-Type", "text/event-stream")
                .setBody(messageEvent(5) + ": heartbeat\n\n".repeat(200))
                .setSocketPolicy(SocketPolicy.DISCONNECT_DURING_RESPONSE_BODY),
        )

        val end = stream()

        assertEquals(StreamEnd.RetryableFailure("Connection interrupted."), end)
        assertEquals(1, opened)
    }

    /**
     * Cancelling the stream (the app going to the background) cancels the HTTP call at once, so a
     * read blocked on a quiet bus ends and the connection is closed, not kept until the bus ends
     * the stream. Here heartbeats would trickle in for about 30 s.
     */
    @Test
    fun cancellingTheStreamClosesTheConnection() = runBlocking {
        // Heartbeats trickle in for about half a minute, as a quiet bus sends them.
        bus.answer(
            MockResponse()
                .setHeader("Content-Type", "text/event-stream")
                .setBody(": heartbeat\n\n".repeat(60))
                .throttleBody(13, 500, TimeUnit.MILLISECONDS),
        )
        val open = CompletableDeferred<Unit>()
        val job = launch(Dispatchers.Default) {
            client.stream(bus.session(), 0, null, onOpen = { open.complete(Unit) }, onMessage = {})
        }
        withTimeout(5_000) { open.await() }

        job.cancel()

        assertNotNull("the stream was still reading 3 s after it was cancelled", withTimeoutOrNull(3_000) { job.join() })
        val pool = bus.clients.client(bus.session().caDer, stream = true).connectionPool
        assertEquals("connections left open after the cancel", 0, pool.connectionCount())
    }

    @Test
    fun aStreamThatEndsByItselfLeavesItsCallerRunning() = runBlocking {
        events("event: server_stopping\ndata: {\"detail\":\"restarting\"}\n\n")

        val end = client.stream(bus.session(), 0, null, onOpen = {}, onMessage = {})

        assertEquals(StreamEnd.Terminal("server_stopping", "restarting"), end)
        assertTrue("the caller was cancelled by the stream's own end", coroutineContext.isActive)
    }
}
