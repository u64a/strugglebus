package com.strugglebus.app.ui

import com.strugglebus.app.activity.MonitorRepository
import com.strugglebus.app.core.model.BusAgent
import com.strugglebus.app.core.model.BusChannel
import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.model.BusStatus
import com.strugglebus.app.core.model.SnapshotResult
import com.strugglebus.app.core.network.StreamEnd
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/** The early returns and the cancellation paths of BusMonitorViewModel that the other tests do not reach. */
@OptIn(ExperimentalCoroutinesApi::class)
class BusMonitorViewModelGuardsTest {
    private val dispatcher = StandardTestDispatcher()
    private val repository = GatedMonitorRepository()

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    @Test
    fun choosingTheChannelAlreadyChosenChangesNothing() = runTest(dispatcher) {
        val viewModel = BusMonitorViewModel(repository)
        viewModel.onBackground()
        runCurrent()
        val paused = viewModel.uiState.value.detail

        viewModel.selectChannel(null)
        assertEquals("the detail is kept", paused, viewModel.uiState.value.detail)

        viewModel.selectChannel("ops")
        assertEquals("ops", viewModel.uiState.value.selectedChannel)
        assertNull("a new channel clears the detail", viewModel.uiState.value.detail)
    }

    @Test
    fun aQueryLongerThanTwoHundredCharactersIsIgnored() = runTest(dispatcher) {
        val viewModel = BusMonitorViewModel(repository)

        viewModel.setQuery("a".repeat(200))
        assertEquals(200, viewModel.uiState.value.query.length)

        viewModel.setQuery("b".repeat(201))
        assertEquals("a".repeat(200), viewModel.uiState.value.query)
    }

    @Test
    fun searchingWithNoWordsAsksTheBusNothing() = runTest(dispatcher) {
        val viewModel = BusMonitorViewModel(repository)

        viewModel.setQuery("from:test-agent   ")
        viewModel.searchBus()
        runCurrent()

        assertEquals(0, repository.searches)
        assertEquals(false, viewModel.uiState.value.historyBusy)
    }

    @Test
    fun aSecondSearchOrPageWhileOneIsRunningIsIgnored() = runTest(dispatcher) {
        val viewModel = BusMonitorViewModel(repository)
        repository.gate = CompletableDeferred()
        viewModel.setQuery("from:test-agent disk")

        viewModel.searchBus()
        runCurrent()
        assertTrue(viewModel.uiState.value.historyBusy)
        viewModel.searchBus()
        viewModel.loadOlder()
        runCurrent()
        assertEquals(1, repository.searches)
        assertEquals(0, repository.pages)

        repository.gate?.complete(Unit)
        runCurrent()
        assertEquals(false, viewModel.uiState.value.historyBusy)
        assertEquals(listOf(9L), viewModel.uiState.value.searchResults?.map(BusMessage::sequence))
        assertNull("hits leave no note", viewModel.uiState.value.historyNote)
    }

    @Test
    fun aCancelledSearchIsNotReportedAsAFailure() = runTest(dispatcher) {
        val viewModel = BusMonitorViewModel(repository)
        repository.searchFailure = CancellationException("cancelled")
        viewModel.setQuery("disk")

        viewModel.searchBus()
        runCurrent()

        assertNull(viewModel.uiState.value.historyNote)
        assertNull(viewModel.uiState.value.searchResults)
        assertTrue("nothing clears busy after a cancellation", viewModel.uiState.value.historyBusy)
    }

    @Test
    fun aCancelledChannelRefreshEndsTheRefreshButNotTheStream() = runTest(dispatcher) {
        val viewModel = BusMonitorViewModel(repository)
        viewModel.onForeground()
        runCurrent()
        repository.channelFailure = CancellationException("cancelled")

        advance(15_000)
        advance(15_000)

        assertEquals("the second refresh never runs", 1, repository.channelCalls)
        assertEquals(0, repository.agentCalls)
        assertEquals(ConnectionState.CONNECTED, viewModel.uiState.value.connectionState)
        assertEquals(1, repository.streams)
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun aCancelledAgentRefreshEndsTheRefreshButNotTheStream() = runTest(dispatcher) {
        val viewModel = BusMonitorViewModel(repository)
        viewModel.onForeground()
        runCurrent()
        repository.agentFailure = CancellationException("cancelled")

        advance(15_000)
        advance(15_000)

        assertEquals(1, repository.channelCalls)
        assertEquals(1, repository.agentCalls)
        assertEquals(ConnectionState.CONNECTED, viewModel.uiState.value.connectionState)
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun aCancelledStatusPollEndsThePollButNotTheStream() = runTest(dispatcher) {
        val viewModel = BusMonitorViewModel(repository)
        viewModel.onForeground()
        runCurrent()
        val afterSnapshot = repository.statusCalls
        repository.statusFailure = CancellationException("cancelled")

        advance(5_000)
        advance(5_000)

        assertEquals("one poll, then no more", afterSnapshot + 1, repository.statusCalls)
        assertEquals(ConnectionState.CONNECTED, viewModel.uiState.value.connectionState)
        viewModel.onBackground()
        runCurrent()
    }

    private fun TestScope.advance(millis: Long) {
        testScheduler.advanceTimeBy(millis)
        runCurrent()
    }
}

private class GatedMonitorRepository : MonitorRepository {
    var gate: CompletableDeferred<Unit>? = null
    var searchFailure: Throwable? = null
    var channelFailure: Throwable? = null
    var agentFailure: Throwable? = null
    var statusFailure: Throwable? = null
    var searches = 0
    var pages = 0
    var channelCalls = 0
    var agentCalls = 0
    var statusCalls = 0
    var streams = 0

    private fun message(sequence: Long) =
        BusMessage(sequence, "m$sequence", "ops", "a", "test-agent", "disk", "chat", null, "2026-11-30T00:00:00Z")

    override fun isEnrolled() = true
    override suspend fun enroll(rawPayload: String) = Unit

    override suspend fun status(): BusStatus {
        statusCalls += 1
        statusFailure?.let { throw it }
        return BusStatus.READY
    }

    override suspend fun snapshot() = SnapshotResult(4, listOf(BusChannel("ops", "ops", "ops")), emptyList(), emptyList())

    override suspend fun channels(): List<BusChannel> {
        channelCalls += 1
        channelFailure?.let { throw it }
        return listOf(BusChannel("ops", "ops", "ops"))
    }

    override suspend fun agents(): List<BusAgent> {
        agentCalls += 1
        agentFailure?.let { throw it }
        return emptyList()
    }

    override suspend fun search(query: String, limit: Int): List<BusMessage> {
        searches += 1
        searchFailure?.let { throw it }
        gate?.await()
        return listOf(message(9))
    }

    override suspend fun history(channel: String?, agent: String?, before: Long?, limit: Int): List<BusMessage> {
        pages += 1
        return emptyList()
    }

    override fun lastAcceptedSequence() = 0L

    override suspend fun stream(
        cursor: Long,
        channel: String?,
        onOpen: () -> Unit,
        onMessage: (BusMessage) -> Unit,
    ): StreamEnd {
        streams += 1
        onOpen()
        awaitCancellation()
    }

    override fun flushCursor() = Unit
    override fun clearEnrollment() = Unit
}
