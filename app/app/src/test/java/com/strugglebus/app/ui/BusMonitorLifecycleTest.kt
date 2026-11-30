package com.strugglebus.app.ui

import com.strugglebus.app.activity.MonitorRepository
import com.strugglebus.app.core.model.BusAgent
import com.strugglebus.app.core.model.BusChannel
import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.model.BusStatus
import com.strugglebus.app.core.model.SnapshotResult
import com.strugglebus.app.core.network.EnrollmentStrandedException
import com.strugglebus.app.core.network.StreamEnd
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
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/** The monitor from snapshot to stream, how it reconnects, and when it stops. */
@OptIn(ExperimentalCoroutinesApi::class)
class BusMonitorLifecycleTest {
    private val dispatcher = StandardTestDispatcher()
    private val repository = ScriptedMonitorRepository()

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    @Test
    fun theFirstStartLoadsTheSnapshotAndStreamsFromItsLatestSequence() = runTest(dispatcher) {
        repository.status = BusStatus.FROZEN
        repository.snapshot = SnapshotResult(
            latestSequence = 40,
            channels = listOf(channel("help")),
            agents = listOf(agent("agent-a")),
            messages = listOf(message(38), message(40), message(39)),
        )
        val viewModel = BusMonitorViewModel(repository)

        viewModel.onForeground()
        runCurrent()

        val state = viewModel.uiState.value
        assertEquals(ConnectionState.CONNECTED, state.connectionState)
        assertTrue(state.isFrozen)
        assertEquals(listOf(40L, 39L, 38L), state.messages.map(BusMessage::sequence))
        assertEquals(listOf("help"), state.channels.map(BusChannel::name))
        assertEquals(listOf("agent-a"), state.agents.map(BusAgent::name))
        assertEquals(listOf(40L), repository.streamCursors)
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun aLaterStartSkipsTheSnapshotAndResumesFromTheSavedCursor() = runTest(dispatcher) {
        repository.lastAccepted = 77
        val viewModel = BusMonitorViewModel(repository)

        viewModel.onForeground()
        runCurrent()
        viewModel.onBackground()
        viewModel.onForeground()
        runCurrent()

        assertEquals(1, repository.snapshotCalls)
        assertEquals(listOf(4L, 77L), repository.streamCursors)
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun recoverAlwaysTakesAFreshSnapshot() = runTest(dispatcher) {
        val viewModel = BusMonitorViewModel(repository)

        viewModel.onForeground()
        runCurrent()
        viewModel.recover()
        runCurrent()

        assertEquals(2, repository.snapshotCalls)
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun aSnapshotSelectionOfAVanishedChannelIsCleared() = runTest(dispatcher) {
        val viewModel = BusMonitorViewModel(repository)
        viewModel.selectChannel("gone")

        viewModel.onForeground()
        runCurrent()

        assertNull(viewModel.uiState.value.selectedChannel)
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun aFailedSnapshotStopsWithItsReason() = runTest(dispatcher) {
        repository.snapshotFailure = IllegalStateException("snapshot refused")
        val viewModel = BusMonitorViewModel(repository)

        viewModel.onForeground()
        runCurrent()

        assertEquals(ConnectionState.STOPPED, viewModel.uiState.value.connectionState)
        assertEquals("snapshot refused", viewModel.uiState.value.detail)
        assertEquals(0, repository.streamCursors.size)
    }

    @Test
    fun anInterruptedStreamSaysSoAndReconnectsAfterTheBackOffFromTheLastMessage() = runTest(dispatcher) {
        repository.script += StreamScript(listOf(message(10), message(9)), StreamEnd.RetryableFailure("offline"))
        val viewModel = BusMonitorViewModel(repository)

        viewModel.onForeground()
        runCurrent()

        assertEquals(ConnectionState.RECONNECTING, viewModel.uiState.value.connectionState)
        assertEquals("Connection interrupted; retrying.", viewModel.uiState.value.detail)
        assertEquals(listOf(10L, 9L), viewModel.uiState.value.messages.map(BusMessage::sequence))
        advanceTimeBy(1_999)
        assertEquals(1, repository.streamCursors.size)
        advanceTimeBy(2)
        assertEquals(listOf(4L, 10L), repository.streamCursors)
        assertEquals(ConnectionState.CONNECTED, viewModel.uiState.value.connectionState)
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun aRoutineClosureReconnectsWithoutAMessage() = runTest(dispatcher) {
        repository.script += StreamScript(emptyList(), StreamEnd.RoutineClosure)
        val viewModel = BusMonitorViewModel(repository)

        viewModel.onForeground()
        runCurrent()

        assertEquals(ConnectionState.RECONNECTING, viewModel.uiState.value.connectionState)
        assertNull(viewModel.uiState.value.detail)
        advanceTimeBy(1_001)
        assertEquals(2, repository.streamCursors.size)
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun aFreezeKeepsMonitoringAndTriesAgainAfterFiveSeconds() = runTest(dispatcher) {
        repository.script += StreamScript(emptyList(), StreamEnd.Terminal("agent_access_frozen", "frozen"))
        val viewModel = BusMonitorViewModel(repository)

        viewModel.onForeground()
        runCurrent()

        assertTrue(viewModel.uiState.value.isFrozen)
        assertEquals(1, repository.streamCursors.size)
        advanceTimeBy(5_001)
        assertEquals(2, repository.streamCursors.size)
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun aRevokedCredentialStopsMonitoringAndSavesTheCursor() = runTest(dispatcher) {
        repository.script += StreamScript(emptyList(), StreamEnd.Unauthorized("credential revoked"))
        val viewModel = BusMonitorViewModel(repository)

        viewModel.onForeground()
        runCurrent()
        advanceTimeBy(60_000)

        assertEquals(ConnectionState.REVOKED, viewModel.uiState.value.connectionState)
        assertEquals("credential revoked", viewModel.uiState.value.detail)
        assertFalse(viewModel.uiState.value.isFrozen)
        assertEquals(1, repository.streamCursors.size)
        assertEquals(1, repository.flushCalls)
    }

    @Test
    fun aProtocolFailureStopsMonitoringAndKeepsAKnownFreeze() = runTest(dispatcher) {
        repository.status = BusStatus.FROZEN
        repository.script += StreamScript(emptyList(), StreamEnd.ProtocolFailure("bad frame"))
        val viewModel = BusMonitorViewModel(repository)

        viewModel.onForeground()
        runCurrent()

        assertEquals(ConnectionState.STOPPED, viewModel.uiState.value.connectionState)
        assertEquals("bad frame", viewModel.uiState.value.detail)
        assertTrue(viewModel.uiState.value.isFrozen)
    }

    @Test
    fun whileStreamingTheChannelsAndAgentsRefreshEveryFifteenSeconds() = runTest(dispatcher) {
        val viewModel = BusMonitorViewModel(repository)
        viewModel.onForeground()
        runCurrent()
        viewModel.selectChannel("help")
        repository.channels = listOf(channel("ops"))
        repository.agents = listOf(agent("agent-b"))

        advanceTimeBy(15_001)

        assertEquals(listOf("ops"), viewModel.uiState.value.channels.map(BusChannel::name))
        assertNull(viewModel.uiState.value.selectedChannel)
        assertEquals(listOf("agent-b"), viewModel.uiState.value.agents.map(BusAgent::name))
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun aFailedRefreshKeepsWhatWasShown() = runTest(dispatcher) {
        repository.snapshot = SnapshotResult(4, listOf(channel("help")), listOf(agent("agent-a")), emptyList())
        val viewModel = BusMonitorViewModel(repository)
        viewModel.onForeground()
        runCurrent()
        repository.refreshFailure = IllegalStateException("offline")

        advanceTimeBy(15_001)

        assertEquals(listOf("help"), viewModel.uiState.value.channels.map(BusChannel::name))
        assertEquals(listOf("agent-a"), viewModel.uiState.value.agents.map(BusAgent::name))
        assertEquals(ConnectionState.CONNECTED, viewModel.uiState.value.connectionState)
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun whileStreamingAFreezeShowsWithinFiveSecondsAndAFailedPollKeepsIt() = runTest(dispatcher) {
        val viewModel = BusMonitorViewModel(repository)
        viewModel.onForeground()
        runCurrent()
        repository.status = BusStatus.FROZEN

        advanceTimeBy(5_001)
        assertTrue(viewModel.uiState.value.isFrozen)

        repository.statusFailure = IllegalStateException("offline")
        advanceTimeBy(5_000)
        assertTrue(viewModel.uiState.value.isFrozen)
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun enrollingRedeemsThePayloadThenMonitors() = runTest(dispatcher) {
        val viewModel = BusMonitorViewModel(repository)

        viewModel.enroll("{payload}")
        runCurrent()

        assertEquals(listOf("{payload}"), repository.enrolled)
        assertEquals(ConnectionState.CONNECTED, viewModel.uiState.value.connectionState)
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun aStrandedEnrollmentIsClearedAndExplained() = runTest(dispatcher) {
        repository.enrollFailure = EnrollmentStrandedException("Enrollment was used but not saved.", null)
        val viewModel = BusMonitorViewModel(repository)

        viewModel.enroll("{payload}")
        runCurrent()

        assertEquals(ConnectionState.ENROLLMENT_STRANDED, viewModel.uiState.value.connectionState)
        assertEquals("Enrollment was used but not saved.", viewModel.uiState.value.detail)
        assertEquals(1, repository.clearCalls)
    }

    @Test
    fun aRefusedEnrollmentLeavesThePhoneUnenrolledWithTheReason() = runTest(dispatcher) {
        repository.enrollFailure = IllegalArgumentException("Enrollment payload has expired.")
        val viewModel = BusMonitorViewModel(repository)

        viewModel.enroll("{payload}")
        runCurrent()

        assertEquals(ConnectionState.NOT_ENROLLED, viewModel.uiState.value.connectionState)
        assertEquals("Enrollment payload has expired.", viewModel.uiState.value.detail)
        assertEquals(0, repository.clearCalls)
    }

    @Test
    fun removingTheEnrollmentResetsTheMonitor() = runTest(dispatcher) {
        val viewModel = BusMonitorViewModel(repository)
        viewModel.onForeground()
        runCurrent()

        viewModel.removeEnrollment()
        runCurrent()

        assertEquals(BusMonitorUiState(), viewModel.uiState.value)
        assertEquals(1, repository.clearCalls)
        viewModel.onForeground()
        runCurrent()
        assertEquals(2, repository.snapshotCalls)
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun aFailedRemovalStopsWithTheReasonOrAPlainMessage() = runTest(dispatcher) {
        repository.clearFailure = IllegalStateException(" ")
        val viewModel = BusMonitorViewModel(repository)

        viewModel.removeEnrollment()
        runCurrent()

        assertEquals(ConnectionState.STOPPED, viewModel.uiState.value.connectionState)
        assertEquals("Unable to connect to StruggleBus.", viewModel.uiState.value.detail)
    }

    @Test
    fun anUnenrolledPhoneDoesNotStartMonitoring() = runTest(dispatcher) {
        repository.enrolledNow = false
        val viewModel = BusMonitorViewModel(repository)

        viewModel.onForeground()
        runCurrent()

        assertEquals(ConnectionState.NOT_ENROLLED, viewModel.uiState.value.connectionState)
        assertEquals(0, repository.snapshotCalls)
    }

    @Test
    fun anAcceptedPostShowsAtOnceAndIsNotDoubledByTheStream() = runTest(dispatcher) {
        val viewModel = BusMonitorViewModel(repository)
        viewModel.onForeground()
        runCurrent()

        viewModel.acceptPostedMessage(message(12))
        assertEquals(listOf(12L), viewModel.uiState.value.messages.map(BusMessage::sequence))
        repository.deliver(message(12))

        assertEquals(listOf(12L), viewModel.uiState.value.messages.map(BusMessage::sequence))
        viewModel.onBackground()
        runCurrent()
    }

    @Test
    fun aHistoryFailureOtherThanAnOldBusIsShownAndClearSearchRemovesIt() = runTest(dispatcher) {
        repository.searchFailure = IllegalStateException("timeout")
        val viewModel = BusMonitorViewModel(repository)

        viewModel.setQuery("disk")
        viewModel.searchBus()
        runCurrent()
        assertEquals("timeout", viewModel.uiState.value.historyNote)
        assertFalse(viewModel.uiState.value.historyBusy)

        viewModel.clearSearch()
        assertNull(viewModel.uiState.value.historyNote)
    }

    private fun TestScope.advanceTimeBy(millis: Long) {
        testScheduler.advanceTimeBy(millis)
        runCurrent()
    }
}

private data class StreamScript(val messages: List<BusMessage>, val end: StreamEnd)

private fun channel(name: String) = BusChannel(name, name, name)

private fun agent(name: String) = BusAgent(name, name, "", "host", "active", "online", "2026-11-30T00:00:00Z")

private fun message(sequence: Long) =
    BusMessage(sequence, "m$sequence", "help", "a", "agent-a", "body $sequence", "chat", null, "2026-11-30T00:00:00Z")

/** A bus that answers as each test sets it, and ends each stream as [script] says, in order. */
private class ScriptedMonitorRepository : MonitorRepository {
    var enrolledNow = true
    var status = BusStatus.READY
    var statusFailure: Throwable? = null
    var snapshot = SnapshotResult(4, listOf(channel("help")), emptyList(), emptyList())
    var snapshotFailure: Throwable? = null
    var channels = listOf(channel("help"))
    var agents = emptyList<BusAgent>()
    var refreshFailure: Throwable? = null
    var searchFailure: Throwable? = null
    var enrollFailure: Throwable? = null
    var clearFailure: Throwable? = null
    var lastAccepted = 0L
    val script = ArrayDeque<StreamScript>()

    val enrolled = mutableListOf<String>()
    val streamCursors = mutableListOf<Long>()
    var snapshotCalls = 0
    var flushCalls = 0
    var clearCalls = 0
    private var liveMessages: (BusMessage) -> Unit = {}

    /** A message arriving on the stream that is open now. */
    fun deliver(message: BusMessage) = liveMessages(message)

    override fun isEnrolled() = enrolledNow

    override suspend fun enroll(rawPayload: String) {
        enrollFailure?.let { throw it }
        enrolled += rawPayload
    }

    override suspend fun status(): BusStatus {
        statusFailure?.let { throw it }
        return status
    }

    override suspend fun snapshot(): SnapshotResult {
        snapshotCalls += 1
        snapshotFailure?.let { throw it }
        return snapshot
    }

    override suspend fun channels(): List<BusChannel> {
        refreshFailure?.let { throw it }
        return channels
    }

    override suspend fun agents(): List<BusAgent> {
        refreshFailure?.let { throw it }
        return agents
    }

    override suspend fun search(query: String, limit: Int): List<BusMessage> {
        searchFailure?.let { throw it }
        return emptyList()
    }

    override fun lastAcceptedSequence() = lastAccepted

    override suspend fun stream(
        cursor: Long,
        channel: String?,
        onOpen: () -> Unit,
        onMessage: (BusMessage) -> Unit,
    ): StreamEnd {
        streamCursors += cursor
        liveMessages = onMessage
        onOpen()
        val next = script.removeFirstOrNull() ?: awaitCancellation()
        next.messages.forEach(onMessage)
        return next.end
    }

    override fun flushCursor() {
        flushCalls += 1
    }

    override fun clearEnrollment() {
        clearCalls += 1
        clearFailure?.let { throw it }
    }
}
