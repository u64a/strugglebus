package com.strugglebus.shared.ui

import com.strugglebus.shared.model.HumanChannel
import com.strugglebus.shared.model.HumanMessageKind
import com.strugglebus.shared.network.ApiException
import com.strugglebus.shared.StoredGrant
import com.strugglebus.shared.network.WriteOutcomeUnknownException
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertSame
import kotlin.test.assertTrue
import kotlin.time.Duration.Companion.seconds

@OptIn(ExperimentalCoroutinesApi::class)
class HumansModelTest {
    private val password = "correct horse battery staple"

    private class Setup(
        val session: FakeSession,
        val grants: MemoryGrantStore,
        val feed: LiveFeed,
        val model: HumansModel,
        val history: HumansHistory,
    )

    private fun TestScope.setup(grant: StoredGrant? = null, configure: FakeSession.() -> Unit = {}): Setup {
        val session = FakeSession().apply(configure)
        val grants = MemoryGrantStore(grant)
        val feed = LiveFeed(session, backgroundScope) {}
        feed.start()
        runCurrent()
        val history = HumansHistory(session, MemoryHumansCacheStore(), "key", FixedClock(), backgroundScope, HumansKeep.DEFAULT)
        val model = HumansModel(session, feed, history, grants, backgroundScope, FixedClock(), requestIds())
        runCurrent()
        return Setup(session, grants, feed, model, history)
    }

    @Test
    fun humansShowsTheKeptHistoryWithTheLiveFeed() = runTest {
        val s = setup {
            humansHistory = listOf(message(1, "older question", kind = "question"), message(2, "older chat"))
            snapshot = snapshot.copy(latestSequence = 3, messages = listOf(message(3, "live reply", replyTo = 1)))
        }
        s.history.refresh()
        runCurrent()

        val state = s.model.state.value
        assertEquals(listOf(1L, 2L, 3L), state.shown.map { it.sequence })
        assertEquals(listOf(1L, 2L, 3L), state.humans.map { it.sequence })
        assertEquals(listOf(1L, 2L), state.threads.map { it.key })
        assertEquals(listOf(1L, 3L), state.threads.first().messages.map { it.sequence })
        assertTrue(state.history.synced)
    }

    @Test
    fun theFirstReplyAsksForThePasswordOnceThenSendsWithTheGrant() = runTest {
        val s = setup()
        s.model.updateDraft("On my way")
        s.model.send()
        runCurrent()
        assertNotNull(s.model.state.value.prompt)
        assertTrue(s.session.posts.isEmpty())

        s.model.submitPassword(password)
        runCurrent()

        val state = s.model.state.value
        assertNull(state.prompt)
        assertTrue(state.grantConfigured)
        assertEquals(StoredGrant("device-1", "grant-secret-1"), s.grants.grant)
        assertEquals("grant-secret-1", s.session.posts.single().grantSecret)
        assertEquals("On my way", s.session.posts.single().body)
        assertEquals("", state.draft)
        assertTrue(state.outbox.isEmpty())
        assertTrue(s.feed.state.value.messages.any { it.body == "On my way" })

        s.model.updateDraft("Second")
        s.model.send()
        runCurrent()
        assertNull(s.model.state.value.prompt)
        assertEquals(2, s.session.posts.size)
        assertEquals(1, s.session.grantRequests.size)
    }

    @Test
    fun thePasswordIsNeverKeptInStateOrInTheGrant() = runTest {
        val s = setup()
        s.model.updateDraft("Hello")
        s.model.send()
        s.model.submitPassword(password)
        runCurrent()
        assertFalse(s.model.state.value.toString().contains(password))
        assertFalse(s.grants.grant.toString().contains(password))
    }

    @Test
    fun aPasswordOfTheWrongLengthIsRefusedBeforeAsking() = runTest {
        val s = setup()
        s.model.updateDraft("Hello")
        s.model.send()
        s.model.submitPassword("too short")
        runCurrent()
        assertEquals(HumansModel.PASSWORD_LENGTH_WORDS, s.model.state.value.prompt?.error)
        assertTrue(s.session.grantRequests.isEmpty())
    }

    @Test
    fun aRefusedPasswordStaysInThePromptWithTheBussWords() = runTest {
        val s = setup { grantAnswer = { throw ApiException("Operator password is not correct.", 401) } }
        s.model.updateDraft("Hello")
        s.model.send()
        s.model.submitPassword(password)
        runCurrent()
        assertEquals("Operator password is not correct.", s.model.state.value.prompt?.error)
        assertNull(s.grants.grant)
        assertTrue(s.session.posts.isEmpty())
        assertEquals("Hello", s.model.state.value.draft)
    }

    @Test
    fun cancellingThePromptKeepsTheDraftAndSendsNothing() = runTest {
        val s = setup()
        s.model.updateDraft("Hello")
        s.model.send()
        s.model.cancelPassword()
        runCurrent()
        assertNull(s.model.state.value.prompt)
        assertEquals("Hello", s.model.state.value.draft)
        assertTrue(s.session.posts.isEmpty())
    }

    @Test
    fun aRejectedGrantIsForgottenAndRetryAsksAgainWithTheSameRequest() = runTest {
        var refuse = true
        val s = setup(StoredGrant("device-1", "old-secret")) {
            val normal = postAnswer
            postAnswer = { post -> if (refuse) throw ApiException("Grant is not active.", 401) else normal(post) }
        }
        s.model.updateDraft("Hello")
        s.model.send()
        runCurrent()
        val failed = s.model.state.value.outbox.single()
        assertEquals(OutgoingStatus.FAILED, failed.status)
        assertEquals(HumansModel.GRANT_REJECTED, failed.error)
        assertTrue(failed.retryable)
        assertNull(s.grants.grant)
        assertFalse(s.model.state.value.grantConfigured)

        refuse = false
        s.model.retry(failed.requestId)
        runCurrent()
        assertNotNull(s.model.state.value.prompt)
        s.model.submitPassword(password)
        runCurrent()
        assertTrue(s.model.state.value.outbox.isEmpty())
        assertEquals(listOf(failed.requestId, failed.requestId), s.session.posts.map(Post::requestId))
        assertEquals("grant-secret-1", s.session.posts.last().grantSecret)
    }

    @Test
    fun anUnansweredPostSaysItMayBePostedAndCanBeRetried() = runTest {
        val s = setup(StoredGrant("device-1", "secret")) {
            postAnswer = { throw WriteOutcomeUnknownException(kotlinx.io.IOException("reset")) }
        }
        s.model.updateDraft("Hello")
        s.model.send()
        runCurrent()
        val failed = s.model.state.value.outbox.single()
        assertEquals(HumansModel.MAY_BE_POSTED, failed.error)
        assertTrue(failed.retryable)
    }

    @Test
    fun aConflictCannotBeRetried() = runTest {
        val s = setup(StoredGrant("device-1", "secret")) { postAnswer = { throw ApiException("conflict", 409) } }
        s.model.updateDraft("Hello")
        s.model.send()
        runCurrent()
        assertFalse(s.model.state.value.outbox.single().retryable)
    }

    @Test
    fun replyingToAQuestionAnswersItAndLinksIt() = runTest {
        val question = message(7, "Merge it?", kind = "question")
        val s = setup(StoredGrant("device-1", "secret")) {
            snapshot = snapshot.copy(latestSequence = 7, messages = listOf(question))
        }
        s.model.replyTo(question)
        runCurrent()
        assertEquals(HumanMessageKind.ANSWER, s.model.state.value.kind)
        s.model.updateDraft("Yes")
        s.model.send()
        runCurrent()
        assertEquals(7L, s.session.posts.single().replyTo)
        assertEquals(HumanMessageKind.ANSWER, s.session.posts.single().kind)
        assertNull(s.model.state.value.replyTo)
    }

    @Test
    fun replyingLeavesTheComposerEmptyAndShowsThePlainMessage() = runTest {
        val answer = message(9, "@u64-security **Right:** it goes to the bus once.\n- see [the notes](https://example.test/n)")
        val s = setup(StoredGrant("device-1", "secret")) {
            snapshot = snapshot.copy(latestSequence = 9, messages = listOf(answer))
        }
        s.model.replyTo(answer)
        runCurrent()
        assertEquals("", s.model.state.value.draft)
        assertEquals("@u64-security Right: it goes to the bus once. see the notes", s.model.state.value.replyTo?.preview)
    }

    @Test
    fun aBlankDraftIsNotSent() = runTest {
        val s = setup(StoredGrant("device-1", "secret"))
        s.model.updateDraft("   ")
        s.model.send()
        runCurrent()
        assertEquals("Write a message first.", s.model.state.value.error)
        assertNull(s.model.state.value.prompt)
    }

    @Test
    fun typingNeverSetsTheComposerButAQuoteAndASendDo() = runTest {
        val s = setup(StoredGrant("device-1", "secret"))
        val threads = s.model.state.value.threads
        s.model.updateDraft("Thanks")
        runCurrent()
        assertEquals("Thanks", s.model.state.value.draft)
        assertEquals(0, s.model.state.value.draftVersion)
        // A keystroke doesn't work #humans out again.
        assertSame(threads, s.model.state.value.threads)

        s.model.quote(message(4, "Ship it"))
        runCurrent()
        val quoted = s.model.state.value
        assertTrue(quoted.draft.startsWith("Thanks"))
        assertTrue("Ship it" in quoted.draft)
        assertEquals(1, quoted.draftVersion)

        s.model.send()
        runCurrent()
        assertEquals("", s.model.state.value.draft)
        assertEquals(2, s.model.state.value.draftVersion)
    }

    @Test
    fun aDraftPastTheLimitIsRefusedAndLeavesTheComposerAlone() = runTest {
        val s = setup()
        val full = "x".repeat(HumanChannel.MAX_BODY_CHARS)
        s.model.updateDraft(full)
        s.model.updateDraft(full + "y")
        runCurrent()
        assertEquals(full, s.model.state.value.draft)

        s.model.quote(message(4, "Ship it"))
        runCurrent()
        assertEquals(full, s.model.state.value.draft)
        assertEquals(0, s.model.state.value.draftVersion)
        assertEquals("The draft is too long to add that message. Shorten it first.", s.model.state.value.error)
    }

    @Test
    fun conversationsGroupRepliesUnderTheirFirstMessageNewestFirst() = runTest {
        val s = setup {
            snapshot = snapshot.copy(
                latestSequence = 5,
                messages = listOf(
                    message(1, "Is the release ready?", kind = "question"),
                    message(2, "Checking", agent = "human:operator", replyTo = 1),
                    message(3, "Build done"),
                    message(4, "Yes", agent = "agent-b", replyTo = 2),
                    message(5, "elsewhere", channel = "general"),
                ),
            )
        }
        val threads = s.model.state.value.threads
        assertEquals(listOf(1L, 3L), threads.map { it.key })
        assertEquals(listOf(1L, 2L, 4L), threads.first().messages.map { it.sequence })

        s.model.select(3)
        runCurrent()
        assertEquals(listOf(3L), s.model.state.value.shown.map { it.sequence })
        s.model.select(null)
        runCurrent()
        assertEquals(listOf(1L, 2L, 3L, 4L), s.model.state.value.shown.map { it.sequence })
    }
}
