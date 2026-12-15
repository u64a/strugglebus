package com.strugglebus.app.ui

import com.strugglebus.app.activity.HumansHistorySource
import com.strugglebus.app.activity.HumansPoster
import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.model.HumanChannel
import com.strugglebus.app.core.model.HumanMessageKind
import com.strugglebus.app.core.model.HumansCache
import com.strugglebus.app.core.model.HumansRetention
import com.strugglebus.app.core.network.ApiException
import com.strugglebus.app.core.network.WriteOutcomeUnknownException
import com.strugglebus.app.core.settings.MemoryDismissedQuestionStore
import java.time.Duration
import java.time.Instant
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.first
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

@OptIn(ExperimentalCoroutinesApi::class)
class HumansViewModelTest {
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
    fun sendPostsImmediatelyAndEmitsMessage() = runTest(dispatcher) {
        val poster = FakePoster()
        val viewModel = HumansViewModel(poster)

        viewModel.updateDraft("  Deploy looks good  ")
        viewModel.send()
        assertEquals("", viewModel.uiState.value.draft)
        assertEquals(OutgoingStatus.SENDING, viewModel.uiState.value.outbox.single().status)
        runCurrent()

        assertEquals("Deploy looks good", poster.calls.single().body)
        assertTrue(viewModel.uiState.value.outbox.isEmpty())
        assertEquals(99L, viewModel.posted.first().sequence)
    }

    @Test
    fun retryReusesTheSameRequestId() = runTest(dispatcher) {
        val poster = FakePoster(failures = mutableListOf(IllegalStateException("timeout")))
        val viewModel = HumansViewModel(poster)

        viewModel.updateDraft("hello")
        viewModel.send()
        runCurrent()
        val failed = viewModel.uiState.value.outbox.single()
        assertEquals(OutgoingStatus.FAILED, failed.status)
        assertEquals("timeout", failed.error)
        assertTrue(failed.retryable)

        viewModel.retry(failed.requestId)
        runCurrent()

        assertEquals(2, poster.calls.size)
        assertEquals(1, poster.calls.map { it.requestId }.distinct().size)
        assertTrue(viewModel.uiState.value.outbox.isEmpty())
    }

    @Test
    fun aPostWhoseAnswerWasLostSaysItMayBePostedAndRetriesWithTheSameRequestId() = runTest(dispatcher) {
        val poster = FakePoster(failures = mutableListOf(WriteOutcomeUnknownException(java.io.IOException("reset"))))
        val viewModel = HumansViewModel(poster)

        viewModel.updateDraft("hello")
        viewModel.send()
        runCurrent()
        val failed = viewModel.uiState.value.outbox.single()
        assertTrue(failed.error!!.contains("may already be posted"))
        assertTrue(failed.error!!.contains("same request ID"))
        assertTrue(failed.retryable)

        viewModel.retry(failed.requestId)
        runCurrent()

        assertEquals(1, poster.calls.map { it.requestId }.distinct().size)
        assertTrue(viewModel.uiState.value.outbox.isEmpty())
    }

    @Test
    fun messagelessFailureNamesTheExceptionType() = runTest(dispatcher) {
        val poster = FakePoster(failures = mutableListOf(IllegalStateException()))
        val viewModel = HumansViewModel(poster)

        viewModel.updateDraft("hello")
        viewModel.send()
        runCurrent()

        assertEquals(
            "Unable to reach StruggleBus (IllegalStateException).",
            viewModel.uiState.value.outbox.single().error,
        )
    }

    @Test
    fun conflictIsNotRetryable() = runTest(dispatcher) {
        val poster = FakePoster(failures = mutableListOf(ApiException("conflict", 409)))
        val viewModel = HumansViewModel(poster)

        viewModel.updateDraft("hello")
        viewModel.send()
        runCurrent()

        assertFalse(viewModel.uiState.value.outbox.single().retryable)
    }

    @Test
    fun rejectedGrantIsClearedAndBlocksFurtherPosts() = runTest(dispatcher) {
        val poster = FakePoster(failures = mutableListOf(ApiException("bad grant", 401)))
        val viewModel = HumansViewModel(poster)

        viewModel.updateDraft("hello")
        viewModel.send()
        runCurrent()

        assertTrue(poster.cleared)
        assertFalse(viewModel.uiState.value.grantConfigured)
        viewModel.updateDraft("again")
        viewModel.send()
        runCurrent()
        assertEquals(1, poster.calls.size)
    }

    @Test
    fun replyingToAQuestionDefaultsToAnswer() {
        val viewModel = HumansViewModel(FakePoster())

        viewModel.replyTo(
            BusMessage(7, "m7", HumanChannel.NAME, "a", "agent-a", "Which branch?", "question", null, "2026-10-05T00:00:00Z"),
        )

        assertEquals(7L, viewModel.uiState.value.replyTo?.sequence)
        assertEquals(HumanMessageKind.ANSWER, viewModel.uiState.value.kind)
    }

    @Test
    fun replyFromAHumansMessageIsLinkedAndOnlyFillsTheDraft() = runTest(dispatcher) {
        val poster = FakePoster()
        val viewModel = HumansViewModel(poster)

        viewModel.handOff(message(7, HumanChannel.NAME, "Which branch?"), quote = false)
        runCurrent()

        assertEquals(7L, viewModel.uiState.value.replyTo?.sequence)
        assertEquals("@agent-a ", viewModel.uiState.value.draft)
        assertTrue(poster.calls.isEmpty())
    }

    @Test
    fun replyToAnotherChannelIsNotLinkedButNamesTheMessage() = runTest(dispatcher) {
        val poster = FakePoster()
        val viewModel = HumansViewModel(poster)

        viewModel.handOff(message(12, "ops", "disk full"), quote = false)
        runCurrent()

        assertEquals(null, viewModel.uiState.value.replyTo)
        assertEquals("@agent-a about message 12 in #ops: ", viewModel.uiState.value.draft)
        assertTrue(poster.calls.isEmpty())
    }

    @Test
    fun quoteIsNeverLinkedAndKeepsWhatWasBeingWritten() = runTest(dispatcher) {
        val poster = FakePoster()
        val viewModel = HumansViewModel(poster)

        viewModel.updateDraft("first thought  ")
        viewModel.handOff(message(7, HumanChannel.NAME, "ask @agent-b"), quote = true)
        runCurrent()

        assertEquals(null, viewModel.uiState.value.replyTo)
        assertEquals(
            "first thought\n@agent-a wrote in #humans (message 7):\n> ask @​agent-b\n\n",
            viewModel.uiState.value.draft,
        )
        assertTrue(poster.calls.isEmpty())
    }

    @Test
    fun aHandOffThatWouldOverfillTheBoxChangesNothing() {
        val viewModel = HumansViewModel(FakePoster())
        val full = "x".repeat(HumanChannel.MAX_BODY_CHARS - 10)

        viewModel.updateDraft(full)
        viewModel.handOff(message(7, "ops", "hello"), quote = true)

        assertEquals(full, viewModel.uiState.value.draft)
        assertTrue(viewModel.uiState.value.error != null)
    }

    @Test
    fun dismissingHidesTheQuestionsSavesThemAndOffersUndo() {
        val store = MemoryDismissedQuestionStore().apply { save(setOf(3L)) }
        val viewModel = HumansViewModel(FakePoster(), store)
        assertEquals(setOf(3L), viewModel.uiState.value.dismissed)

        viewModel.dismiss(listOf(message(5, HumanChannel.NAME, "a"), message(3, HumanChannel.NAME, "b")))

        assertEquals(setOf(3L, 5L), viewModel.uiState.value.dismissed)
        assertEquals(setOf(3L, 5L), store.load())
        assertEquals(DismissChange(added = setOf(5L), evicted = emptySet()), viewModel.uiState.value.undo)
    }

    @Test
    fun dismissingOnlyWhatIsAlreadyDismissedChangesNothing() {
        val store = MemoryDismissedQuestionStore().apply { save(setOf(3L)) }
        val viewModel = HumansViewModel(FakePoster(), store)

        viewModel.dismiss(listOf(message(3, HumanChannel.NAME, "a")))

        assertEquals(null, viewModel.uiState.value.undo)
    }

    @Test
    fun undoPutsBackExactlyWhatTheLastDismissalHid() {
        val store = MemoryDismissedQuestionStore().apply { save(setOf(1L)) }
        val viewModel = HumansViewModel(FakePoster(), store)
        viewModel.dismiss(listOf(message(2, HumanChannel.NAME, "a")))
        viewModel.dismiss(listOf(message(4, HumanChannel.NAME, "b"), message(6, HumanChannel.NAME, "c")))

        viewModel.undoDismiss()

        assertEquals(setOf(1L, 2L), viewModel.uiState.value.dismissed)
        assertEquals(setOf(1L, 2L), store.load())
        assertEquals(null, viewModel.uiState.value.undo)
        viewModel.undoDismiss()
        assertEquals(setOf(1L, 2L), viewModel.uiState.value.dismissed)
    }

    @Test
    fun anExpiredUndoIsForgottenButNotANewerOne() {
        val viewModel = HumansViewModel(FakePoster())
        viewModel.dismiss(listOf(message(2, HumanChannel.NAME, "a")))
        val first = viewModel.uiState.value.undo!!
        viewModel.dismiss(listOf(message(4, HumanChannel.NAME, "b")))

        viewModel.forgetUndo(first)
        assertEquals(setOf(4L), viewModel.uiState.value.undo!!.added)

        viewModel.forgetUndo(viewModel.uiState.value.undo!!)
        assertEquals(null, viewModel.uiState.value.undo)
        assertEquals(setOf(2L, 4L), viewModel.uiState.value.dismissed)
    }

    @Test
    fun reloadingReadsTheCurrentProfilesSet() {
        val store = MemoryDismissedQuestionStore()
        val viewModel = HumansViewModel(FakePoster(), store)
        viewModel.dismiss(listOf(message(2, HumanChannel.NAME, "a")))

        viewModel.reloadDismissed()
        assertEquals(setOf(2L), viewModel.uiState.value.undo!!.added)

        store.save(setOf(9L))
        viewModel.reloadDismissed()
        assertEquals(setOf(9L), viewModel.uiState.value.dismissed)
        assertEquals(null, viewModel.uiState.value.undo)
    }

    @Test
    fun theCacheShowsAtOnceAndALoadAddsToItKeepingLiveMessages() = runTest(dispatcher) {
        val source = FakeHistory(cache = cache(syncedThrough = 10, 4L, 10L))
        val viewModel = HumansViewModel(FakePoster(), historySource = source)
        runCurrent()
        assertEquals(listOf(4L, 10L), viewModel.uiState.value.history.map(BusMessage::sequence))
        assertEquals(source.cache!!.syncedAt, viewModel.uiState.value.historySyncedAt)
        assertEquals(7, viewModel.uiState.value.retentionDays)

        source.next = cache(syncedThrough = 12, 4L, 10L, 12L)
        viewModel.refreshHistory()
        assertTrue(viewModel.uiState.value.historyUpdating)
        viewModel.rememberLive(listOf(recent(14), recent(15, channel = "worker-hosts")))
        runCurrent()

        assertEquals(listOf(4L, 10L, 12L, 14L), viewModel.uiState.value.history.map(BusMessage::sequence))
        assertFalse(viewModel.uiState.value.historyUpdating)
        assertEquals(listOf(14L), source.remembered.map(BusMessage::sequence))
    }

    @Test
    fun aFailedLoadKeepsTheCacheAndSaysSo() = runTest(dispatcher) {
        val source = FakeHistory(cache = cache(syncedThrough = 10, 10L))
        val viewModel = HumansViewModel(FakePoster(), historySource = source)
        runCurrent()

        viewModel.refreshHistory()
        runCurrent()

        assertTrue(viewModel.uiState.value.historyFailed)
        assertEquals(listOf(10L), viewModel.uiState.value.history.map(BusMessage::sequence))
        assertEquals(1, source.refreshes)
    }

    @Test
    fun aShorterPeriodDropsOlderMessagesAtOnce() = runTest(dispatcher) {
        val old = recent(3).copy(createdAt = Instant.now().minus(Duration.ofDays(5)).toString())
        val source = FakeHistory(cache = HumansCache("k", Instant.now(), 4, Instant.EPOCH, listOf(old, recent(4))))
        val viewModel = HumansViewModel(FakePoster(), historySource = source)
        runCurrent()

        source.retention = HumansRetention.DAYS_3
        viewModel.applyRetention()
        runCurrent()

        assertEquals(listOf(4L), viewModel.uiState.value.history.map(BusMessage::sequence))
        assertEquals(3, viewModel.uiState.value.retentionDays)
        assertEquals(1, source.trims)
    }

    @Test
    fun reloadingAfterSignOutShowsNothingCached() = runTest(dispatcher) {
        val source = FakeHistory(cache = cache(syncedThrough = 10, 10L))
        val viewModel = HumansViewModel(FakePoster(), historySource = source)
        runCurrent()

        source.cache = null
        viewModel.reloadHistory()
        runCurrent()

        assertTrue(viewModel.uiState.value.history.isEmpty())
        assertEquals(null, viewModel.uiState.value.historySyncedAt)
    }

    private fun recent(sequence: Long, channel: String = HumanChannel.NAME) =
        BusMessage(sequence, "m$sequence", channel, "a", "agent-a", "b", "chat", null, Instant.now().toString())

    private fun cache(syncedThrough: Long, vararg sequences: Long) =
        HumansCache("k", Instant.parse("2026-12-15T09:00:00Z"), syncedThrough, Instant.EPOCH, sequences.map { recent(it) })

    private class FakeHistory(var cache: HumansCache?) : HumansHistorySource {
        var retention = HumansRetention.DAYS_7
        var next: HumansCache? = null
        var refreshes = 0
        var trims = 0
        val remembered = mutableListOf<BusMessage>()

        override fun retention() = retention
        override suspend fun cached() = cache
        override suspend fun refresh(): HumansCache {
            refreshes++
            return next ?: error("bus unreachable")
        }
        override suspend fun remember(live: List<BusMessage>): HumansCache? {
            remembered += live
            return cache
        }
        override suspend fun trim(): HumansCache? {
            trims++
            return cache
        }
    }

    private fun message(sequence: Long, channel: String, body: String) =
        BusMessage(sequence, "m$sequence", channel, "a", "agent-a", body, "chat", null, "2026-10-05T00:00:00Z")

    private data class Call(val requestId: String, val body: String, val kind: HumanMessageKind, val replyTo: Long?)

    private class FakePoster(
        private val failures: MutableList<Throwable> = mutableListOf(),
    ) : HumansPoster {
        val calls = mutableListOf<Call>()
        var cleared = false
        private var grant = true

        override fun canPost() = grant
        override suspend fun post(
            requestId: String,
            body: String,
            kind: HumanMessageKind,
            replyTo: Long?,
        ): BusMessage {
            calls += Call(requestId, body, kind, replyTo)
            failures.removeFirstOrNull()?.let { throw it }
            return BusMessage(99, "m99", HumanChannel.NAME, "h", HumanChannel.OPERATOR_AUTHOR, body, kind.wireName, replyTo, "2026-10-05T00:00:00Z")
        }
        override fun clearGrant() {
            cleared = true
            grant = false
        }
    }
}