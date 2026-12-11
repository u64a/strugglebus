package com.strugglebus.shared.network

import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.network.FakeBus.Companion.DEVICE_CREDENTIAL
import com.strugglebus.shared.network.FakeBus.Companion.message
import com.strugglebus.shared.text.Utf8
import io.ktor.utils.io.ByteReadChannel
import io.ktor.utils.io.WriterJob
import io.ktor.utils.io.writeFully
import io.ktor.utils.io.writer
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.io.IOException
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

/** The live stream against a fake bus: the request, each kind of event, and how it ends. */
class MobileApiClientStreamTest {
    private val bus = FakeBus()
    private val client = MobileApi(bus.clients)
    private val received = mutableListOf<BusMessage>()
    private var opened = 0
    private val producers = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    @AfterTest
    fun stop() {
        producers.cancel()
        client.close()
        bus.close()
    }

    private suspend fun stream(cursor: Long = 0, channel: String? = null): StreamEnd =
        client.stream(bus.session(), cursor, channel, onOpen = { opened += 1 }, onMessage = { received += it })

    private fun events(body: String) =
        bus.answer(200, listOf("Content-Type" to "text/event-stream; charset=utf-8"), body)

    private fun messageEvent(sequence: Long, channel: String = "announce") =
        "id: $sequence\nevent: message\ndata: ${message(sequence, channel)}\n\n"

    /** A body the bus writes by itself, as [produce] does, and that fails if [produce] throws. */
    private fun produced(started: CompletableDeferred<WriterJob>? = null, produce: suspend io.ktor.utils.io.WriterScope.() -> Unit): () -> ByteReadChannel = {
        val job = producers.writer(Dispatchers.Default, autoFlush = true) { produce() }
        started?.complete(job)
        job.channel
    }

    @Test
    fun theStreamAsksForEventsFromTheCursorWithTheCredentialOnlyInAuthorization() = runTest {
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
    fun messagesAreHandedOnInOrderAndAQuietEndIsARoutineClosure() = runTest {
        events(": heartbeat\n\n" + messageEvent(5) + ": heartbeat\n\n" + messageEvent(6))

        val end = stream(cursor = 4)

        assertEquals(StreamEnd.RoutineClosure, end)
        assertEquals(1, opened)
        assertEquals(listOf(5L, 6L), received.map { it.sequence })
        assertEquals("example-agent", received.first().agentName)
    }

    @Test
    fun aTerminalEventEndsTheStreamWithItsNameAndDetail() = runTest {
        events(messageEvent(5) + "event: credential_inactive\ndata: {\"detail\":\"authenticated credential is inactive\"}\n\n")

        val end = stream()

        assertEquals(StreamEnd.Terminal("credential_inactive", "authenticated credential is inactive"), end)
        assertEquals(listOf(5L), received.map { it.sequence })
    }

    @Test
    fun aServerStoppingEventEndsTheStreamAsTerminal() = runTest {
        events("event: server_stopping\ndata: {\"detail\":\"restarting\"}\n\n")

        assertEquals(StreamEnd.Terminal("server_stopping", "restarting"), stream())
    }

    @Test
    fun aMalformedEventIsAProtocolFailure() = runTest {
        events("id: 7\nevent: message\ndata: ${message(8)}\n\n")

        val end = stream()

        assertEquals(StreamEnd.ProtocolFailure("Message sequence does not match its SSE id."), end)
        assertTrue(received.isEmpty())
    }

    @Test
    fun aMessageOutsideTheRequestedChannelIsAProtocolFailure() = runTest {
        events(messageEvent(3, channel = "announce"))

        assertEquals(
            StreamEnd.ProtocolFailure("Received a message outside the requested channel."),
            stream(channel = "humans"),
        )
    }

    @Test
    fun anUnknownEventIsAProtocolFailure() = runTest {
        events("event: surprise\ndata: {}\n\n")

        assertEquals(StreamEnd.ProtocolFailure("Unsupported SSE event type."), stream())
    }

    @Test
    fun anAnswerThatIsNotAnEventStreamIsAProtocolFailureAndNeverOpens() = runTest {
        bus.answer(200, "[]")

        assertEquals(StreamEnd.ProtocolFailure("Stream response is not text/event-stream."), stream())
        assertEquals(0, opened)
    }

    @Test
    fun anUnauthorizedStreamEndsWithTheBusesDetail() = runTest {
        bus.answer(401, """{"detail":"credential is not valid"}""")

        assertEquals(StreamEnd.Unauthorized("credential is not valid"), stream())
    }

    @Test
    fun aRateLimitedStreamWaitsAsLongAsTheBusAsks() = runTest {
        bus.answer(429, listOf("Retry-After" to "1"), """{"detail":"busy"}""")

        assertEquals(StreamEnd.RateLimited(1_000L), stream())
    }

    @Test
    fun otherRefusalsAreRetryableWithTheBusesDetail() = runTest {
        for (code in listOf(404, 503)) {
            bus.answer(code, """{"detail":"refused with $code"}""")
            assertEquals(StreamEnd.RetryableFailure("refused with $code"), stream())
        }
        assertEquals(0, opened)
    }

    @Test
    fun aConnectionDroppedBeforeTheAnswerIsRetryable() = runTest {
        bus.dropConnection()

        assertEquals(StreamEnd.RetryableFailure("Connection interrupted."), stream())
    }

    @Test
    fun aConnectionDroppedMidStreamIsRetryableAndKeepsWhatArrived() = runTest {
        bus.answer(
            200,
            listOf("Content-Type" to "text/event-stream"),
            produced {
                channel.writeFully(Utf8.encode(messageEvent(5) + ": heartbeat\n\n".repeat(200)))
                channel.flush()
                delay(200)
                throw IOException("The fake bus dropped the connection mid-stream.")
            },
        )

        val end = withContext(Dispatchers.Default) { stream() }

        assertEquals(StreamEnd.RetryableFailure("Connection interrupted."), end)
        assertEquals(1, opened)
        assertEquals(listOf(5L), received.map { it.sequence })
    }

    /**
     * Cancelling the stream (the app going to the background) cancels the HTTP call at once, so a
     * read blocked on a quiet bus ends and the body is let go, not kept until the bus ends the
     * stream. Here heartbeats would trickle in for about 30 s.
     */
    @Test
    fun cancellingTheStreamClosesTheConnection() = runTest {
        val producer = CompletableDeferred<WriterJob>()
        // Heartbeats trickle in for about half a minute, as a quiet bus sends them.
        bus.answer(
            200,
            listOf("Content-Type" to "text/event-stream"),
            produced(producer) {
                repeat(60) {
                    channel.writeFully(Utf8.encode(": heartbeat\n\n"))
                    channel.flush()
                    delay(500)
                }
            },
        )
        withContext(Dispatchers.Default) {
            val open = CompletableDeferred<Unit>()
            val job = launch {
                client.stream(bus.session(), 0, null, onOpen = { open.complete(Unit) }, onMessage = {})
            }
            withTimeout(5_000) { open.await() }

            job.cancel()

            assertNotNull(withTimeoutOrNull(3_000) { job.join() }, "the stream was still reading 3 s after it was cancelled")
            // OkHttp's connection pool has no Ktor counterpart: the bus's side of the body must be let go.
            assertNotNull(
                withTimeoutOrNull(3_000) { producer.await().job.join() },
                "the body was still being written 3 s after the stream was cancelled",
            )
        }
    }

    @Test
    fun aStreamThatEndsByItselfLeavesItsCallerRunning() = runTest {
        events("event: server_stopping\ndata: {\"detail\":\"restarting\"}\n\n")

        val end = client.stream(bus.session(), 0, null, onOpen = {}, onMessage = {})

        assertEquals(StreamEnd.Terminal("server_stopping", "restarting"), end)
        assertTrue(coroutineContext.isActive, "the caller was cancelled by the stream's own end")
    }
}
