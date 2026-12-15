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
 * checks whole cards. The other cases pin the rules the port rewrote without java.time, and the
 * Windows App's Hosts page that the screen now follows.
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
        max: Int = 4,
        engines: List<HostEngine> = emptyList(),
        running: List<HostWorker> = emptyList(),
        problemText: String = "",
        machine: HostMachine = HostMachine(null, null),
        model: String = "",
        heldClones: Int = 0,
        outbox: Int = 0,
    ) = HostSnapshot(
        host = host,
        version = "1.2.3",
        state = state,
        engines = engines,
        busy = busy,
        max = max,
        running = running,
        heldClones = heldClones,
        outbox = outbox,
        problemText = problemText,
        busState = "ok",
        model = model,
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
        assertEquals("No report yet", cards.single().badge)
        assertEquals(HostTone.WARN, cards.single().tone)
        assertEquals("host-box1-host", cards.single().name)
        assertEquals("reported less than a minute ago", cards.single().seen)
        assertEquals("n/a", cards.single().busyText)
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
    fun theStateIsThePillInTheWindowsAppsWordsAndColours() {
        val now = Instant.parse("2026-11-27T04:00:00Z")
        fun pill(snapshot: HostSnapshot?, received: Instant? = now - 30.seconds) =
            HostsLogic.badge(HostReport("a-1", "agent-one", received, snapshot), now)

        assertEquals("Running" to HostTone.OK, pill(snapshot(busy = 1)))
        assertEquals("Idle" to HostTone.QUIET, pill(snapshot(busy = 0)))
        assertEquals("Paused" to HostTone.WARN, pill(snapshot(state = "paused", busy = 2)))
        assertEquals("Draining" to HostTone.WARN, pill(snapshot(state = "draining")))
        assertEquals("Updating" to HostTone.WARN, pill(snapshot(state = "updating")))
        assertEquals("Needs sign-in" to HostTone.WARN, pill(snapshot(state = "needs-sign-in")))
        assertEquals("Not in the fleet yet" to HostTone.WARN, pill(snapshot(state = "needs-fleet")))
        assertEquals("In error" to HostTone.WARN, pill(snapshot(state = "error")))
        assertEquals("Unknown state" to HostTone.WARN, pill(snapshot(state = "unknown")))
        assertEquals("No report yet" to HostTone.WARN, pill(null))
        // Silence on the bus's clock wins over whatever the host last said, running or paused.
        assertEquals("Not reporting" to HostTone.OFF, pill(snapshot(busy = 3), now - 151.seconds))
        assertEquals("Not reporting" to HostTone.OFF, pill(snapshot(state = "paused"), now - 1.days))

        // A problem is marked beside the pill, and a warning too; neither changes the pill.
        val problem = HostsLogic.card(HostReport("a-1", "agent-one", now, snapshot(busy = 1, problemText = "disk full")), now, utc)
        assertEquals("Running" to "Problem", problem.badge to problem.marker)
        assertEquals(listOf("Problem: disk full"), problem.alerts)
        val warning = HostsLogic.card(
            HostReport("a-1", "agent-one", now, snapshot(engines = listOf(HostEngine("claude", "2.0", false)))),
            now,
            utc,
        )
        assertEquals("Idle" to "Warning", warning.badge to warning.marker)
        assertEquals("", HostsLogic.card(HostReport("a-1", "agent-one", now, snapshot()), now, utc).marker)
    }

    @Test
    fun aSilentHostSaysSinceWhenOnTheBusClock() {
        val now = Instant.parse("2026-09-27T04:00:30Z")
        val today = HostReport("a-1", "agent-one", Instant.parse("2026-09-27T03:00:00Z"), snapshot())
        val earlier = HostReport("a-2", "agent-two", Instant.parse("2026-09-05T07:05:00Z"), snapshot(host = "box2"))

        assertEquals("Not reporting since 03:00", HostsLogic.card(today, now, utc).since)
        assertEquals("Not reporting since 5 Sept 07:05", HostsLogic.card(earlier, now, utc).since)
        // The day is the bus clock's day in the zone given.
        val received = Instant.parse("2026-09-27T00:30:00Z")
        val later = Instant.parse("2026-09-27T14:30:00Z")
        assertEquals("00:30", HostsLogic.since(received, later, utc))
        assertEquals("27 Sept 10:30", HostsLogic.since(received, later, TimeZone.of("Australia/Sydney")))
        val card = HostsLogic.card(today, now, utc)
        assertEquals("When it last reported: Idle", card.state)
        assertEquals("When it last reported: 0 of 4 workers busy", card.workers)
        assertEquals("", HostsLogic.card(HostReport("a-3", "agent-three", now, snapshot()), now, utc).since)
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
    fun cardsPutSilentHostsFirstThenProblemsThenByName() {
        val now = Instant.parse("2026-11-27T04:00:00Z")
        val recent = now - 30.seconds
        val status = HostsStatus(
            now,
            listOf(
                HostReport("a-1", "agent-one", recent, snapshot(host = "Alpha")),
                HostReport("a-2", "agent-two", recent, snapshot(host = "beta", problemText = "disk full")),
                HostReport("a-3", "agent-three", now - 1.days, snapshot(host = "gamma")),
                HostReport("a-4", "agent-four", recent, snapshot(host = "delta", engines = listOf(HostEngine("claude", "2.0", false)))),
                // Paused is as the owner told it: it does not need a look, so it sorts by name with the rest.
                HostReport("a-5", "agent-five", recent, snapshot(host = "Echo", state = "paused")),
            ),
        )
        val cards = HostsLogic.cards(status, utc)
        assertEquals(listOf("gamma", "beta", "delta", "Alpha", "Echo"), cards.map { it.name })
        assertEquals(listOf("Warning: an agent program needs signing in again."), cards[2].alerts)
        assertEquals("5 hosts, 1 not reporting, 2 needing attention.", HostsLogic.summary(cards))
    }

    @Test
    fun theListSortsByStateWorkersOrName() {
        val now = Instant.parse("2026-11-27T04:00:00Z")
        val recent = now - 30.seconds
        val cards = HostsLogic.cards(
            HostsStatus(
                now,
                listOf(
                    HostReport("a-1", "agent-one", recent, snapshot(host = "alpha", busy = 1)),
                    HostReport("a-2", "agent-two", recent, snapshot(host = "bravo", busy = 3)),
                    HostReport("a-3", "agent-three", now - 1.days, snapshot(host = "charlie", busy = 4)),
                    HostReport("a-4", "agent-four", recent, snapshot(host = "delta", state = "paused")),
                    HostReport("a-5", "agent-five", recent, snapshot(host = "echo")),
                ),
            ),
            utc,
        )
        fun names(sort: HostSort) = HostsLogic.sorted(cards, sort).map { it.name }
        assertEquals(listOf("charlie", "alpha", "bravo", "delta", "echo"), names(HostSort.ATTENTION))
        assertEquals(listOf("charlie", "delta", "alpha", "bravo", "echo"), names(HostSort.STATE))
        // A silent host's last figures are not current, so it goes last by workers.
        assertEquals(listOf("bravo", "alpha", "delta", "echo", "charlie"), names(HostSort.WORKERS))
        assertEquals(listOf("alpha", "bravo", "charlie", "delta", "echo"), names(HostSort.NAME))
    }

    @Test
    fun workerRowsSayTheSlotEngineModelAndHowLong() {
        val now = Instant.parse("2026-11-27T04:00:00Z")
        val busy = HostsLogic.card(
            HostReport(
                "a-1",
                "agent-one",
                now,
                snapshot(busy = 2, running = listOf(HostWorker("w01", "claude", "opus", 65), HostWorker("w02", "", "", 23))),
            ),
            now,
            utc,
        )
        assertEquals("2 of 4 workers busy", busy.workers)
        assertEquals("2 / 4", busy.busyText)
        assertEquals(0.5f, busy.busyShare)
        assertEquals(
            listOf(HostWorkerRow("w01", "claude · opus", "running 1 h 5 min"), HostWorkerRow("w02", "", "running 23 min")),
            busy.workerRows,
        )
        val idle = HostsLogic.card(HostReport("a-1", "agent-one", now, snapshot()), now, utc)
        assertTrue(idle.workerRows.isEmpty())
        assertEquals("No workers running.", HostsLogic.NO_WORKERS)
        assertEquals("59 min", HostsLogic.durationWords(59))
        // The worker's name, when the host says it, is the row's title.
        assertEquals(
            HostWorkerRow("busdev-app1", "copilot · claude-opus", "running 1 h 23 min"),
            HostsLogic.workerRow(HostWorker("w03", "copilot", "claude-opus", 83, worker = "busdev-app1")),
        )
    }

    @Test
    fun theTasksLineSaysHowTasksEndedSinceTheHostStarted() {
        assertEquals("", HostsLogic.tasksLine(emptyList()))
        assertEquals("No tasks have ended since it started.", HostsLogic.tasksLine(listOf("finished" to 0, "failed" to 0)))
        assertEquals(
            "Since it started: 12 finished, 1 timed out",
            HostsLogic.tasksLine(listOf("finished" to 12, "failed" to 0, "timed-out" to 1)),
        )
    }

    @Test
    fun engineRowsSaySignedInOrNot() {
        assertEquals("Signed in", HostsLogic.engineRow(HostEngine("copilot", "1.0.124", true)).signIn)
        assertEquals("Not signed in", HostsLogic.engineRow(HostEngine("claude", "2.0", false)).signIn)
        // A host that does not say gets no pill rather than a guess.
        assertEquals("", HostsLogic.engineRow(HostEngine("codex", "", null)).signIn)
        assertEquals(HostEngineRow("codex", "0.80.0", true), HostsLogic.engineRow(HostEngine("codex", "0.80.0", true)))
    }

    @Test
    fun factsAreInPlainWordsAndLeaveOutWhatIsNotThere() {
        assertEquals(
            listOf(
                HostFact("Default model", "claude-opus"),
                HostFact("Kept for unsaved work", "1 worker folder"),
                HostFact("Messages waiting to send", "3"),
            ),
            HostsLogic.facts(snapshot(model = "claude-opus", heldClones = 1, outbox = 3)),
        )
        assertEquals(
            listOf(HostFact("Kept for unsaved work", "2 worker folders")),
            HostsLogic.facts(snapshot(heldClones = 2)),
        )
        // Nothing kept and nothing waiting: neither is shown.
        assertEquals(listOf(HostFact("Default model", "claude-opus")), HostsLogic.facts(snapshot(model = "claude-opus")))
    }

    @Test
    fun releaseAndMachineAreFigures() {
        val base = snapshot()
        assertEquals(listOf(HostFact("Release", "1.2.3")), HostsLogic.releaseFacts(base))
        assertEquals(
            listOf(HostFact("Release", "1.2.3"), HostFact("Update ready", "1.2.4 (03:00)")),
            HostsLogic.releaseFacts(base.copy(updateVersion = "1.2.4", updateWhen = "03:00")),
        )
        assertEquals(
            listOf(HostFact("Release", "1.2.3"), HostFact("Update ready", "1.2.4"), HostFact("Updates from", "acme/mono")),
            HostsLogic.releaseFacts(base.copy(updateVersion = "1.2.4", releaseSource = "acme/mono")),
        )
        assertEquals(
            listOf(HostFact("Memory free", "12.3 GB"), HostFact("Disk free", "3.0 GB")),
            HostsLogic.machineFacts(HostMachine(12.25, 3.0)),
        )
        assertEquals(listOf(HostFact("Disk free", "0.1 GB")), HostsLogic.machineFacts(HostMachine(null, 0.05)))
        assertEquals(
            listOf(HostFact("CPU", "64%"), HostFact("Memory in use", "35%"), HostFact("Memory free", "88.0 GB"), HostFact("Disk free", "1.7 TB")),
            HostsLogic.machineFacts(HostMachine(88.0, 1712.0, cpuPct = 63.6, commitPct = 35.0)),
        )
        assertEquals(
            "CPU 64%  ·  Memory 35% in use  ·  88.0 GB free  ·  Disk 1.7 TB free",
            HostsLogic.machineNow(HostMachine(88.0, 1712.0, cpuPct = 63.6, commitPct = 35.0)),
        )
        // Without the share in use, the memory figure still says what it is.
        assertEquals("Memory 4.2 GB free", HostsLogic.machineNow(HostMachine(4.2, null)))
        assertEquals("", HostsLogic.machineNow(HostMachine(null, null)))
        assertEquals("12.3 GB memory free  ·  3.0 GB disk free", HostsLogic.machineLine(HostMachine(12.25, 3.0)))
        assertEquals("Running", HostsLogic.stateWords("online", 1))
    }
}
