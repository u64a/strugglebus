package com.strugglebus.app.activity

import com.strugglebus.app.core.EnrollmentParser
import com.strugglebus.app.core.MobileService
import com.strugglebus.app.core.MobileWriteService
import com.strugglebus.app.core.OperatorGrantStore
import com.strugglebus.app.core.ProfileStore
import com.strugglebus.app.core.model.ActionConfirmation
import com.strugglebus.app.core.model.BusAgent
import com.strugglebus.app.core.model.BusChannel
import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.model.BusStatus
import com.strugglebus.app.core.model.EnrollmentKind
import com.strugglebus.app.core.model.EnrollmentPayload
import com.strugglebus.app.core.model.EnrollmentRequest
import com.strugglebus.app.core.model.HumanMessageKind
import com.strugglebus.app.core.model.OperatorAction
import com.strugglebus.app.core.model.OperatorActionResult
import com.strugglebus.app.core.model.SnapshotResult
import com.strugglebus.app.core.model.WriteGrantResult
import com.strugglebus.app.core.network.ApiException
import com.strugglebus.app.core.network.CredentialEndedException
import com.strugglebus.app.core.network.EnrollmentResult
import com.strugglebus.app.core.network.StreamEnd
import com.strugglebus.app.core.security.StoredMobileSession
import com.strugglebus.app.core.model.HostsStatus
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.coroutines.yield
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant
import javax.crypto.Cipher

/**
 * Every call that sends this phone's credential reports, through [MobileMonitorRepository.withSession],
 * when the bus has ended it. Every credential here is made up.
 */
class CredentialEndingsTest {
    private val profile = HeldProfile()
    private val bus = EndingReads()
    private val writes = EndingWrites()
    private val grants = HeldGrant()
    private val repository = MobileMonitorRepository(
        payloadParser = object : EnrollmentParser {
            override fun parse(rawPayload: String): EnrollmentPayload = error("unused")
        },
        profileStore = profile,
        apiClient = bus,
        operatorGrantStore = grants,
    )
    private val admin = AdminRepository(repository, writes, grants)

    /** The next ending, or null when none is waiting. */
    private suspend fun nextEnding(): Unit? = withTimeoutOrNull(100) { repository.credentialEndings.first() }

    private val confirmation =
        ActionConfirmation("cf1", OperatorAction.ACTIVATE_FREEZE, "system", "global", "agent access", "2030-01-01T00:05:00Z", "e")

    @Test
    fun manyCallsHearingTheEndingAtOnceReportItOnce() = runBlocking {
        bus.ended = true
        val calls = listOf<suspend () -> Unit>(
            { repository.status() },
            { repository.snapshot() },
            { repository.channels() },
            { repository.agents() },
            { repository.hosts() },
            { repository.search("disk", 10) },
            { repository.history("help", null, null, 10) },
        )

        calls.map { call ->
            async { runCatching { yield(); call() }.exceptionOrNull() }
        }.awaitAll().forEach { assertTrue(it is CredentialEndedException) }

        assertNotNull(nextEnding())
        assertNull(nextEnding())
    }

    @Test
    fun aStreamRefusedOrToldTheCredentialIsInactiveReportsTheEndingOnce() = runBlocking {
        bus.streamEnds += StreamEnd.Terminal("credential_inactive", "authenticated credential is inactive")
        bus.streamEnds += StreamEnd.Unauthorized("invalid mobile credential")

        repository.stream(0, null, {}, {})

        assertNotNull(nextEnding())
        assertThrows(CredentialEndedException::class.java) { runBlocking { repository.stream(0, null, {}, {}) } }
        assertNull(nextEnding())
    }

    @Test
    fun aStreamThatEndsForAnyOtherReasonReportsNothing() = runBlocking {
        listOf(
            StreamEnd.RetryableFailure("offline"),
            StreamEnd.Terminal("agent_access_frozen", "frozen"),
            StreamEnd.Terminal("server_stopping", "restart"),
            StreamEnd.RoutineClosure,
        ).forEach { end ->
            bus.streamEnds += end
            assertEquals(end, repository.stream(0, null, {}, {}))
        }

        assertNull(nextEnding())
    }

    @Test
    fun aCredentialTheBusHasEndedIsNeverSentAgain() = runBlocking {
        bus.ended = true
        assertThrows(CredentialEndedException::class.java) { runBlocking { repository.status() } }
        val sent = bus.sent.size

        val failure = assertThrows(CredentialEndedException::class.java) { runBlocking { repository.agents() } }
        assertThrows(CredentialEndedException::class.java) { runBlocking { repository.stream(0, null, {}, {}) } }
        assertThrows(CredentialEndedException::class.java) {
            runBlocking { admin.requestConfirmation(OperatorAction.ACTIVATE_FREEZE, "global") }
        }

        assertEquals(sent, bus.sent.size)
        assertTrue(writes.sent.isEmpty())
        assertEquals(CredentialEndings.ENDED_SENTENCE, failure.message)
    }

    @Test
    fun aNewEnrollmentAfterTheEndingIsSentAndCanEndInItsTurn() = runBlocking {
        bus.ended = true
        runCatching { repository.status() }
        assertNotNull(nextEnding())

        profile.credential = "made-up-credential-2"
        bus.ended = false
        assertEquals(BusStatus.READY, repository.status())
        assertEquals("made-up-credential-2", bus.sent.last())

        bus.ended = true
        runCatching { repository.status() }
        assertNotNull(nextEnding())
    }

    @Test
    fun anEndingHeardForACredentialThePhoneNoLongerHoldsIsNotReported() = runBlocking {
        bus.ended = true
        bus.beforeAnswer = { profile.credential = "made-up-credential-2" }
        assertThrows(CredentialEndedException::class.java) { runBlocking { repository.status() } }

        bus.beforeAnswer = { profile.credential = null }
        profile.credential = "made-up-credential-3"
        assertThrows(CredentialEndedException::class.java) { runBlocking { repository.status() } }

        assertNull(nextEnding())
    }

    @Test
    fun theAdminTabsWritesReportTheEnding() = runBlocking {
        writes.failure = CredentialEndedException("invalid mobile credential")

        assertThrows(CredentialEndedException::class.java) {
            runBlocking { admin.performAction(confirmation, Cipher.getInstance("AES/GCM/NoPadding"), "Contain it") }
        }

        assertNotNull(nextEnding())
        assertEquals(listOf("made-up-credential-1"), writes.sent)
    }

    @Test
    fun theOtherAdminWritesReportItToo() = runBlocking {
        val spare = EnrollmentRequest(EnrollmentKind.DEVICE, "spare", "", "Spare phone")
        // Setting up a grant forgets the old one first, so it goes last.
        listOf<suspend () -> Unit>(
            { admin.createEnrollment(spare, Cipher.getInstance("AES/GCM/NoPadding")) },
            { admin.requestConfirmation(OperatorAction.ACTIVATE_FREEZE, "global") },
            { admin.establishGrant("made-up-operator-password") },
        ).forEachIndexed { index, call ->
            profile.credential = "made-up-credential-${index + 10}"
            writes.failure = CredentialEndedException("invalid mobile credential")
            assertThrows(CredentialEndedException::class.java) { runBlocking { call() } }
            assertNotNull(nextEnding())
        }
    }

    @Test
    fun aRefusedGrantOrAForbiddenRequestIsNotAnEnding() = runBlocking {
        writes.failure = ApiException("write grant is not valid for this device", 401)
        assertThrows(ApiException::class.java) {
            runBlocking { admin.performAction(confirmation, Cipher.getInstance("AES/GCM/NoPadding"), "Contain it") }
        }
        writes.failure = ApiException("operator password is not valid", 401)
        assertThrows(ApiException::class.java) { runBlocking { admin.establishGrant("made-up-operator-password") } }
        bus.failure = ApiException("route declares no capability", 403)
        assertThrows(ApiException::class.java) { runBlocking { repository.status() } }
        bus.failure = ApiException("mobile access is unavailable", 503)
        assertThrows(ApiException::class.java) { runBlocking { repository.status() } }

        assertNull(nextEnding())
        assertTrue(profile.isEnrolled())
        bus.failure = null
        assertEquals(BusStatus.READY, repository.status())
    }

    @Test
    fun everyReadSendsTheHeldCredentialWhileTheBusAcceptsIt() = runBlocking {
        val seen = mutableListOf<Long>()
        bus.streamMessages += posted("hello")
        bus.streamEnds += StreamEnd.RoutineClosure

        repository.snapshot()
        repository.channels()
        repository.history("help", null, null, 10)
        repository.search("disk", 10)
        repository.hosts()
        repository.stream(0, null, {}, { seen += it.sequence })

        assertEquals(List(6) { "made-up-credential-1" }, bus.sent)
        assertEquals(listOf(7L), seen)
        assertNull(nextEnding())
    }

    @Test
    fun aHumansPostSendsTheHeldCredential() = runBlocking {
        val humans = HumansRepository(repository, writes, grants)

        val message = humans.post("0f0e0d0c-0b0a-4090-8070-605040302010", "hello", HumanMessageKind.CHAT, null)

        assertEquals("hello", message.body)
        assertEquals(listOf("made-up-credential-1"), writes.sent)
    }

    @Test
    fun aCancelledHumansPostIsPassedOnAsItIs() = runBlocking {
        val humans = HumansRepository(repository, writes, grants)
        writes.failure = CancellationException("left the tab")

        // Nothing is logged for a cancelled post. (Other failures are logged through android.util.Log,
        // which these JVM tests do not have; they take the same withSession path as the Admin writes.)
        assertThrows(CancellationException::class.java) {
            runBlocking { humans.post("0f0e0d0c-0b0a-4090-8070-605040302010", "hello", HumanMessageKind.CHAT, null) }
        }
        assertEquals(listOf("made-up-credential-1"), writes.sent)
    }

    @Test
    fun credentialEndingsDeliversEachCredentialOnce() = runBlocking {
        val endings = CredentialEndings()
        endings.report("made-up-a")
        endings.report("made-up-a")
        endings.report("made-up-b")

        assertTrue(endings.hasEnded("made-up-a"))
        assertFalse(endings.hasEnded("made-up-c"))
        assertNotNull(withTimeoutOrNull(100) { endings.events.first() })
        assertNotNull(withTimeoutOrNull(100) { endings.events.first() })
        assertNull(withTimeoutOrNull(100) { endings.events.first() })
    }
}

private fun posted(body: String) =
    BusMessage(7, "m7", "humans", "h", "human-operator", body, "chat", null, "2030-01-01T00:00:00Z")

/** A stored enrollment whose credential the test can change or remove. */
private class HeldProfile : ProfileStore {
    var credential: String? = "made-up-credential-1"
    override fun isEnrolled() = credential != null
    override fun deviceInstanceId() = "instance"
    override fun enrollmentRequestId() = "enrollment"
    override fun updateBusIps(busIps: List<String>) = Unit
    override fun saveEnrollment(endpoint: String, credential: String, caDer: ByteArray, busIps: List<String>) {
        this.credential = credential
    }
    override fun loadSession() =
        StoredMobileSession("https://bus.invalid", checkNotNull(credential) { "Not enrolled." }, byteArrayOf(1), 0)
    override fun updateLastAcceptedSequence(sequence: Long) = Unit
    override fun flushLastAcceptedSequence() = Unit
    override fun clear() {
        credential = null
    }
}

/** A bus whose reads answer, or end the credential, as the test says. */
private class EndingReads : MobileService {
    var ended = false
    var failure: Throwable? = null
    var beforeAnswer: () -> Unit = {}
    val streamEnds = ArrayDeque<StreamEnd>()
    val streamMessages = mutableListOf<BusMessage>()
    val sent = mutableListOf<String>()

    private fun answer(session: StoredMobileSession) {
        sent += session.credential
        beforeAnswer()
        failure?.let { throw it }
        if (ended) throw CredentialEndedException("invalid mobile credential")
    }

    override suspend fun redeem(payload: EnrollmentPayload, requestId: String): EnrollmentResult = error("unused")
    override suspend fun status(session: StoredMobileSession): BusStatus = answer(session).let { BusStatus.READY }
    override suspend fun snapshot(session: StoredMobileSession): SnapshotResult =
        answer(session).let { SnapshotResult(0, emptyList(), emptyList(), emptyList()) }
    override suspend fun channels(session: StoredMobileSession): List<BusChannel> = answer(session).let { emptyList() }
    override suspend fun agents(session: StoredMobileSession): List<BusAgent> = answer(session).let { emptyList() }
    override suspend fun history(
        session: StoredMobileSession,
        channel: String?,
        agent: String?,
        before: Long?,
        limit: Int,
    ): List<BusMessage> = answer(session).let { emptyList() }
    override suspend fun search(session: StoredMobileSession, query: String, limit: Int): List<BusMessage> =
        answer(session).let { emptyList() }
    override suspend fun hostsStatus(session: StoredMobileSession) =
        answer(session).let { HostsStatus(Instant.EPOCH, emptyList()) }
    override suspend fun stream(
        session: StoredMobileSession,
        cursor: Long,
        channel: String?,
        onOpen: () -> Unit,
        onMessage: (BusMessage) -> Unit,
    ): StreamEnd {
        sent += session.credential
        streamMessages.forEach(onMessage)
        return streamEnds.removeFirst()
    }
}

/** The write routes, each answering or refusing as the test says. */
private class EndingWrites : MobileWriteService {
    var failure: Throwable? = null
    val sent = mutableListOf<String>()

    private fun answer(session: StoredMobileSession) {
        sent += session.credential
        failure?.let { throw it }
    }

    override suspend fun establishGrant(
        session: StoredMobileSession,
        requestId: String,
        operatorPassword: String,
        reason: String,
    ): WriteGrantResult = answer(session).let { WriteGrantResult("dev_phone", "made-up-grant") }

    override suspend fun requestConfirmation(
        session: StoredMobileSession,
        requestId: String,
        action: OperatorAction,
        targetId: String,
    ): ActionConfirmation = answer(session).let { error("unused") }

    override suspend fun performAction(
        session: StoredMobileSession,
        requestId: String,
        confirmation: ActionConfirmation,
        grantSecret: String,
        reason: String,
    ): OperatorActionResult = answer(session).let { error("unused") }

    override suspend fun postHumanMessage(
        session: StoredMobileSession,
        requestId: String,
        body: String,
        kind: HumanMessageKind,
        replyTo: Long?,
        grantSecret: String,
    ): BusMessage = answer(session).let { posted(body) }

    override suspend fun createEnrollment(
        session: StoredMobileSession,
        requestId: String,
        request: EnrollmentRequest,
        grantSecret: String,
    ) = answer(session).let { error("unused") }
}

private class HeldGrant : OperatorGrantStore {
    var secret: String? = "made-up-grant"
    override fun hasGrant() = secret != null
    override fun deviceId() = secret?.let { "dev_phone" }
    override fun save(deviceId: String, grantSecret: String) {
        secret = grantSecret
    }
    override fun createDecryptionCipher(): Cipher = Cipher.getInstance("AES/GCM/NoPadding")
    override fun decrypt(cipher: Cipher): String = checkNotNull(secret)
    override fun chatSecret(): String? = secret
    override fun clear() {
        secret = null
    }
}
