package com.strugglebus.shared.ui

import com.strugglebus.shared.model.HostEngine
import com.strugglebus.shared.model.HostMachine
import com.strugglebus.shared.model.HostReport
import com.strugglebus.shared.model.HostSnapshot
import com.strugglebus.shared.model.HostWorker
import com.strugglebus.shared.model.HostsStatus
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import kotlin.time.Duration.Companion.days
import kotlin.time.Duration.Companion.seconds
import kotlin.time.Instant
import kotlinx.datetime.TimeZone

/**
 * Android has no HostsLogic test of its own: HostsViewModelTest checks the cards and summary it
 * shows (ported here without the view model's refresh loop), and HostReportsTest, under model,
 * checks whole cards. The other cases pin the rules the port rewrote without java.time.
 */
class HostsLogicTest {
    private val utc = TimeZone.UTC

    // From HostsViewModelTest.
    private val status = HostsStatus(
        now = Instant.parse("2026-11-27T04:00:30Z"),
        hosts = listOf(HostReport("a-1", "host-box1-host", Instant.parse("2026-11-27T04:00:00Z"), null)),
    )

    private fun snapshot(
        host: String = "box1",
        state: String = "online",
        busy: Int = 0,
        engines: List<HostEngine> = emptyList(),
        problemText: String = "",
        machine: HostMachine = HostMachine(null, null),
    ) = HostSnapshot(
        host = host,
        version = "1.2.3",
        state = state,
        engines = engines,
        busy = busy,
        max = 4,
        running = emptyList(),
        heldClones = 0,
        outbox = 0,
        problemText = problemText,
        busState = "ok",
        model = "",
        updateVersion = "",
        updateWhen = "",
        releaseSource = "fleet",
        machine = machine,
    )

    @Test
    fun aHostThatHasNotReportedNeedsAttention() {
        // HostsViewModelTest.refreshesWhenShownAndEveryHalfMinuteOnlyWhileShown, its first answer.
        val cards = HostsLogic.cards(status, utc)
        assertEquals("1 host, 1 needing attention.", HostsLogic.summary(cards))
        assertEquals("NO REPORT YET", cards.single().badge)
        assertEquals(HostTone.WARN, cards.single().tone)
        assertEquals("host-box1-host", cards.single().name)
        assertEquals("reported less than a minute ago", cards.single().seen)
    }

    @Test
    fun theUnsupportedAndEmptyWordsAreAndroids() {
        assertEquals("Worker host status needs StruggleBus 0.2.74 or later.", HostsLogic.UNSUPPORTED)
        assertEquals(HostsLogic.NONE, HostsLogic.summary(emptyList()))
        assertEquals(30_000L, HostsLogic.REFRESH_EVERY_MILLIS)
    }

    @Test
    fun reportingIsTwoAndAHalfMinutesEitherSideOfTheBusClock() {
        val now = Instant.parse("2026-11-27T04:00:00Z")
        assertTrue(HostsLogic.isReporting(now - 150.seconds, now))
        assertFalse(HostsLogic.isReporting(now - 151.seconds, now))
        assertTrue(HostsLogic.isReporting(now + 150.seconds, now))
        assertFalse(HostsLogic.isReporting(now + 151.seconds, now))
        assertFalse(HostsLogic.isReporting(null, now))
        assertFalse(HostsLogic.isReporting(Instant.fromEpochSeconds(now.epochSeconds - 150, -1), now))
    }

    @Test
    fun aSilentHostSaysSinceWhenOnTheBusClock() {
        val now = Instant.parse("2026-09-27T04:00:30Z")
        val today = HostReport("a-1", "agent-one", Instant.parse("2026-09-27T03:00:00Z"), snapshot())
        val earlier = HostReport("a-2", "agent-two", Instant.parse("2026-09-05T07:05:00Z"), snapshot(host = "box2"))

        assertEquals("NOT REPORTING SINCE 03:00" to HostTone.OFF, HostsLogic.badge(today, now, utc))
        assertEquals("NOT REPORTING SINCE 5 Sept 07:05" to HostTone.OFF, HostsLogic.badge(earlier, now, utc))
        // The day is the bus clock's day in the zone given.
        val received = Instant.parse("2026-09-27T00:30:00Z")
        val later = Instant.parse("2026-09-27T14:30:00Z")
        assertEquals("00:30", HostsLogic.since(received, later, utc))
        assertEquals("27 Sept 10:30", HostsLogic.since(received, later, TimeZone.of("Australia/Sydney")))
        val card = HostsLogic.card(today, now, utc)
        assertEquals("When it last reported: Idle", card.state)
    }

    @Test
    fun seenCountsWholeUnitsFromTheBusClock() {
        val now = Instant.parse("2026-11-27T04:00:00Z")
        assertEquals("It has not reported to the bus yet.", HostsLogic.seen(null, now))
        assertEquals("reported less than a minute ago", HostsLogic.seen(now - 89.seconds, now))
        assertEquals("last reported 1 minutes ago", HostsLogic.seen(now - 90.seconds, now))
        assertEquals("last reported 119 minutes ago", HostsLogic.seen(now - 7_199.seconds, now))
        assertEquals("last reported 2 hours ago", HostsLogic.seen(now - 7_200.seconds, now))
        assertEquals("last reported 47 hours ago", HostsLogic.seen(now - 2.days + 1.seconds, now))
        assertEquals("last reported 2 days ago", HostsLogic.seen(now - 2.days, now))
        assertEquals("reported less than a minute ago", HostsLogic.seen(now + 600.seconds, now))
    }

    @Test
    fun cardsPutSilentHostsFirstThenProblemsThenTheRest() {
        val now = Instant.parse("2026-11-27T04:00:00Z")
        val recent = now - 30.seconds
        val status = HostsStatus(
            now,
            listOf(
                HostReport("a-1", "agent-one", recent, snapshot(host = "Alpha")),
                HostReport("a-2", "agent-two", recent, snapshot(host = "beta", problemText = "disk full")),
                HostReport("a-3", "agent-three", now - 1.days, snapshot(host = "gamma")),
                HostReport("a-4", "agent-four", recent, snapshot(host = "delta", engines = listOf(HostEngine("claude", "2.0", false)))),
            ),
        )
        val cards = HostsLogic.cards(status, utc)
        assertEquals(listOf("gamma", "beta", "delta", "Alpha"), cards.map { it.name })
        assertEquals(listOf("Problem: disk full"), cards[1].alerts)
        assertEquals(listOf("Warning: an agent program needs signing in again."), cards[2].alerts)
        assertEquals("claude 2.0, needs sign-in", cards[2].engines)
        assertEquals("4 hosts, 1 not reporting, 2 needing attention.", HostsLogic.summary(cards))
    }

    @Test
    fun linesAreJoinedFromWhatTheHostSaid() {
        assertEquals(
            "12.3 GB memory free  ·  3.0 GB disk free",
            HostsLogic.machineLine(HostMachine(12.25, 3.0)),
        )
        assertEquals("0.1 GB disk free", HostsLogic.machineLine(HostMachine(null, 0.05)))
        assertEquals("", HostsLogic.machineLine(HostMachine(null, null)))
        assertEquals("w01  ·  claude  ·  opus  ·  1 h 5 min", HostsLogic.workerLine(HostWorker("w01", "claude", "opus", 65)))
        assertEquals("59 min", HostsLogic.durationWords(59))
        assertEquals("codex", HostsLogic.engineLabel(HostEngine("codex", "", null)))
        assertEquals("codex 1, signed in", HostsLogic.engineLabel(HostEngine("codex", "1", true)))
        assertEquals("Running", HostsLogic.stateWords("online", 1))
    }
}
