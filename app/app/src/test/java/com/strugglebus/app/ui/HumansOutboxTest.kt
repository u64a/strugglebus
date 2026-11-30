package com.strugglebus.app.ui

import com.strugglebus.app.activity.HumansPoster
import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.model.HumanChannel
import com.strugglebus.app.core.model.HumanMessageKind
import com.strugglebus.app.core.network.ApiException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/** What the operator can do with a post that is still in the outbox. */
@OptIn(ExperimentalCoroutinesApi::class)
class HumansOutboxTest {
    private val dispatcher = StandardTestDispatcher()

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    @Test
    fun discardRemovesAFailedPost() = runTest(dispatcher) {
        val viewModel = HumansViewModel(OutboxPoster(failure = ApiException("Conflict", 409)))
        viewModel.updateDraft("hello")
        viewModel.send()
        runCurrent()
        val failed = viewModel.uiState.value.outbox.single()
        assertEquals(OutgoingStatus.FAILED, failed.status)

        viewModel.discard(failed.requestId)

        assertTrue(viewModel.uiState.value.outbox.isEmpty())
    }

    @Test
    fun discardLeavesAPostThatIsStillSending() = runTest(dispatcher) {
        val poster = OutboxPoster(hold = CompletableDeferred())
        val viewModel = HumansViewModel(poster)
        viewModel.updateDraft("hello")
        viewModel.send()
        runCurrent()
        val sending = viewModel.uiState.value.outbox.single()

        viewModel.discard(sending.requestId)

        assertEquals(listOf(sending), viewModel.uiState.value.outbox)
        poster.hold?.complete(Unit)
        runCurrent()
    }

    @Test
    fun discardLeavesOtherFailedPosts() = runTest(dispatcher) {
        val viewModel = HumansViewModel(OutboxPoster(failure = IllegalStateException("timeout")))
        viewModel.updateDraft("first")
        viewModel.send()
        viewModel.updateDraft("second")
        viewModel.send()
        runCurrent()
        val (first, second) = viewModel.uiState.value.outbox

        viewModel.discard(first.requestId)

        assertEquals(listOf(second.requestId), viewModel.uiState.value.outbox.map(OutgoingPost::requestId))
    }

    @Test
    fun aRefusedPostShowsTheServersReasonAndCannotBeRetried() = runTest(dispatcher) {
        val viewModel = HumansViewModel(OutboxPoster(failure = ApiException("Reply target is not in #humans.", 400)))
        viewModel.updateDraft("hello")
        viewModel.send()
        runCurrent()

        val failed = viewModel.uiState.value.outbox.single()
        assertEquals("Reply target is not in #humans.", failed.error)
        assertFalse(failed.retryable)
    }

    @Test
    fun aRefusedPostWithoutAReasonSaysTheServerRefusedIt() = runTest(dispatcher) {
        val viewModel = HumansViewModel(OutboxPoster(failure = ApiException(" ", 400)))
        viewModel.updateDraft("hello")
        viewModel.send()
        runCurrent()

        val failed = viewModel.uiState.value.outbox.single()
        assertEquals("The server refused this post.", failed.error)
        assertFalse(failed.retryable)
    }

    @Test
    fun selectKindAndCancelReplyChangeOnlyTheDraftsFraming() {
        val viewModel = HumansViewModel(OutboxPoster())

        viewModel.selectKind(HumanMessageKind.QUESTION)
        viewModel.replyTo(BusMessage(5, "m5", HumanChannel.NAME, "a", "agent-a", "hi", "chat", null, "2026-11-30T00:00:00Z"))
        viewModel.cancelReply()

        assertEquals(HumanMessageKind.QUESTION, viewModel.uiState.value.kind)
        assertEquals(null, viewModel.uiState.value.replyTo)
    }

    @Test
    fun refreshGrantPicksUpAGrantSetUpOnTheAdminPage() {
        val poster = OutboxPoster(granted = false)
        val viewModel = HumansViewModel(poster)
        assertFalse(viewModel.uiState.value.grantConfigured)

        poster.granted = true
        viewModel.refreshGrant()

        assertTrue(viewModel.uiState.value.grantConfigured)
    }

    private class OutboxPoster(
        private val failure: Throwable? = null,
        val hold: CompletableDeferred<Unit>? = null,
        var granted: Boolean = true,
    ) : HumansPoster {
        override fun canPost() = granted

        override suspend fun post(
            requestId: String,
            body: String,
            kind: HumanMessageKind,
            replyTo: Long?,
        ): BusMessage {
            hold?.await()
            failure?.let { throw it }
            return BusMessage(1, "m1", HumanChannel.NAME, "h", HumanChannel.OPERATOR_AUTHOR, body, kind.wireName, replyTo, "2026-11-30T00:00:00Z")
        }

        override fun clearGrant() {
            granted = false
        }
    }
}
