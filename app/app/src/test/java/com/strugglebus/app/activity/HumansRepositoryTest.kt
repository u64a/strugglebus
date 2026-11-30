package com.strugglebus.app.activity

import com.strugglebus.app.core.EnrollmentParser
import com.strugglebus.app.core.MobileWriteService
import com.strugglebus.app.core.model.ActionConfirmation
import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.model.EnrollmentPayload
import com.strugglebus.app.core.model.HumanMessageKind
import com.strugglebus.app.core.model.OperatorAction
import com.strugglebus.app.core.model.OperatorActionResult
import com.strugglebus.app.core.model.WriteGrantResult
import com.strugglebus.app.core.security.StoredMobileSession
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class HumansRepositoryTest {
    private val profileStore = RecordingProfileStore()
    private val grantStore = RecordingGrantStore()
    private val writeService = PostingWriteService()
    private val monitorRepository = MobileMonitorRepository(
        payloadParser = object : EnrollmentParser {
            override fun parse(rawPayload: String): EnrollmentPayload = error("unused")
        },
        profileStore = profileStore,
        apiClient = RecordingService(),
        operatorGrantStore = grantStore,
    )
    private val repository = HumansRepository(monitorRepository, writeService, grantStore)

    @Test
    fun canPostNeedsAGrantWithAChatCopy() {
        assertTrue(repository.canPost())

        grantStore.chat = null
        assertFalse("a grant from before chat support", repository.canPost())

        grantStore.granted = false
        grantStore.chat = "test-chat-grant"
        assertFalse("no grant at all", repository.canPost())
    }

    @Test
    fun aPostCarriesTheSessionTheChatGrantAndWhatWasWritten() = runBlocking {
        val sent = repository.post("3f0c3c8e-1a2b-4c5d-8e9f-0a1b2c3d4e5f", "on it", HumanMessageKind.ANSWER, 7L)

        assertSame(writeService.reply, sent)
        val post = requireNotNull(writeService.posted)
        assertSame(testSession, post.session)
        assertEquals("3f0c3c8e-1a2b-4c5d-8e9f-0a1b2c3d4e5f", post.requestId)
        assertEquals("on it", post.body)
        assertEquals(HumanMessageKind.ANSWER, post.kind)
        assertEquals(7L, post.replyTo)
        assertEquals("test-chat-grant", post.grantSecret)
    }

    @Test
    fun withoutAChatGrantNothingIsSent() {
        grantStore.chat = null

        // The failure is logged with android.util.Log, which throws in the JVM's Android stub, so
        // this cannot see which exception reaches the caller; it checks that nothing went out.
        assertThrows(RuntimeException::class.java) {
            runBlocking { repository.post("request", "hello", HumanMessageKind.CHAT, null) }
        }

        assertNull(writeService.posted)
        assertFalse(profileStore.calls.contains("loadSession"))
    }

    @Test
    fun clearGrantClearsTheStore() {
        repository.clearGrant()

        assertEquals(1, grantStore.cleared)
    }

    private class Post(
        val session: StoredMobileSession,
        val requestId: String,
        val body: String,
        val kind: HumanMessageKind,
        val replyTo: Long?,
        val grantSecret: String,
    )

    private class PostingWriteService : MobileWriteService {
        val reply = testMessage(100)
        var posted: Post? = null
        var failure: Throwable? = null

        override suspend fun postHumanMessage(
            session: StoredMobileSession,
            requestId: String,
            body: String,
            kind: HumanMessageKind,
            replyTo: Long?,
            grantSecret: String,
        ): BusMessage {
            failure?.let { throw it }
            posted = Post(session, requestId, body, kind, replyTo, grantSecret)
            return reply
        }

        override suspend fun establishGrant(
            session: StoredMobileSession,
            requestId: String,
            operatorPassword: String,
            reason: String,
        ): WriteGrantResult = error("unused")

        override suspend fun requestConfirmation(
            session: StoredMobileSession,
            requestId: String,
            action: OperatorAction,
            targetId: String,
        ): ActionConfirmation = error("unused")

        override suspend fun performAction(
            session: StoredMobileSession,
            requestId: String,
            confirmation: ActionConfirmation,
            grantSecret: String,
            reason: String,
        ): OperatorActionResult = error("unused")
    }
}
