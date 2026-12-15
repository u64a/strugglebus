package com.strugglebus.shared.ui.fake

import com.strugglebus.shared.ui.AppModel
import com.strugglebus.shared.ui.AppScreen
import com.strugglebus.shared.ui.Destination
import com.strugglebus.shared.ui.StatusUiState
import com.strugglebus.shared.ui.ConnectionState
import com.strugglebus.shared.ui.HumansHistoryLogic
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.datetime.TimeZone
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue
import kotlin.time.Clock

/** The UI tests' fake bus, through the real gateway: every screen they photograph has its data. */
class FakeBusTest {
    private suspend fun <T> StateFlow<T>.await(condition: (T) -> Boolean): T = withTimeout(10_000) { first(condition) }

    @Test
    fun everyScreenHasItsData() = runBlocking {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        try {
            val bus = FakeBus()
            val app = AppModel(bus.dependencies("1.0 (1)"), scope)
            assertEquals(AppScreen.Enrol(canCancel = false), app.state.value.screen)

            app.enrol.scanned(bus.payload())
            assertEquals(FakeBus.DEVICE_LABEL, app.enrol.state.value.preview?.deviceLabel)
            app.enrol.enrol()
            runCatching { app.state.await { it.screen == AppScreen.Main(Destination.MONITOR) } }
                .onFailure { throw AssertionError("Enrol did not finish: ${app.enrol.state.value}", it) }
            val session = app.session.await { it != null }!!

            val status = session.status.state.await { it.read.view != null && it.connection == ConnectionState.CONNECTED }
            assertEquals(StatusUiState.AVAILABLE, status.busAccess)
            assertTrue(status.read.view!!.about.any { "0.2.95" in it.value })

            val humans = session.humans.state.await { it.threads.isNotEmpty() }
            assertEquals(listOf(10L, 8L, 7L, 6L, 3L, 1L), humans.threads.map { it.key })
            val chat = humans.shown.joinToString("\n") { it.body }
            assertTrue("```kotlin\n" in chat && "**Morning summary**\n- iPad" in chat, chat)
            assertTrue(humans.shown.any { it.replyTo != null })

            val hosts = session.hosts.state.await { it.cards.isNotEmpty() }
            // Not reporting first, then by name; the paused host does not need a look.
            assertEquals(listOf("labbox", "buildbox", "devbox2"), hosts.cards.map { it.name })
            assertEquals(listOf("Not reporting", "Paused", "Running"), hosts.cards.map { it.badge })
            assertEquals(3, hosts.cards.last().workerRows.size)

            val monitor = session.monitor.state.await { it.messages.size == 11 }
            assertTrue(monitor.roster.isNotEmpty())
            assertEquals(monitor.roster.size, monitor.agents.matches.size)

            session.humans.updateDraft("Looks good")
            session.humans.send()
            session.humans.state.await { it.prompt != null }
            session.humans.submitPassword("a long enough device password")
            session.humans.state.await { it.prompt == null && it.outbox.isEmpty() && it.grantConfigured }
            session.feed.state.await { state -> state.messages.any { it.body == "Looks good" } }

            app.signOut()
            assertEquals(AppScreen.Enrol(canCancel = false), app.state.value.screen)
        } finally {
            scope.cancel()
        }
    }

    @Test
    fun offlineHumansShowsTheCacheAndHowOldItIs() = runBlocking {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        try {
            val bus = FakeBus(offline = true)
            val app = AppModel(bus.dependencies("1.0 (1)"), scope)
            assertEquals(AppScreen.Main(Destination.MONITOR), app.state.value.screen)
            val session = app.session.value!!

            val humans = session.humans.state.await { it.history.failed }
            assertEquals(listOf(10L, 8L, 7L, 6L, 3L, 1L), humans.threads.map { it.key })
            assertTrue(humans.shown.any { "Windows 1.7.33 shipped" in it.body })
            val line = HumansHistoryLogic.statusLine(humans.history, session.feed.state.value.connection, Clock.System.now(), TimeZone.UTC)
            assertTrue(line!!.startsWith("As of ") && line.endsWith(" · not connected"), line)
        } finally {
            scope.cancel()
        }
    }
}
