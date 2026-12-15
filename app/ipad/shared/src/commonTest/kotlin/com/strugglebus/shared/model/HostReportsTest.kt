package com.strugglebus.shared.model

import com.strugglebus.shared.json.WireJson
import com.strugglebus.shared.testing.contract
import com.strugglebus.shared.ui.HostCard
import com.strugglebus.shared.ui.HostEngineRow
import com.strugglebus.shared.ui.HostFact
import com.strugglebus.shared.ui.HostTone
import com.strugglebus.shared.ui.HostWorkerRow
import com.strugglebus.shared.ui.HostsLogic
import kotlinx.datetime.TimeZone
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlin.time.Instant

/**
 * Reading `GET /api/mobile/hosts/status` and showing it. The snapshots are the hosts' shared
 * examples, read unchanged from `contracts/host-status/`.
 */
class HostReportsTest {
    private val utc = TimeZone.UTC

    private fun resource(name: String): String = contract("host-status/$name")

    /** The bus's answer around one snapshot, with the bus's own clock and receipt time. */
    private fun answer(snapshot: String?, now: String, receivedAt: String?): HostsStatus {
        val received = receivedAt?.let { "\"$it\"" } ?: "null"
        return HostReports.read(
            WireJson.decodeTree(
                """{"now":"$now","hosts":[{"agent_id":"a-1","agent":"host-box1-host","marked_at":"2026-11-01T00:00:00Z",
                   "received_at":$received,"snapshot":${snapshot ?: "null"}}]}""",
            ),
        )
    }

    private fun card(snapshot: String?, now: String, receivedAt: String? = "2026-11-27T04:00:00Z"): HostCard =
        HostsLogic.cards(answer(snapshot, now, receivedAt), utc).single()

    private fun texts(card: HostCard): List<String> =
        listOf(card.name, card.badge, card.seen, card.since, card.marker, card.state, card.workers, card.memory, card.version) +
            card.alerts + card.workerRows.flatMap { listOf(it.name, it.engine, it.running) } +
            listOf(card.tasks, card.machineNow) +
            card.engineRows.flatMap { listOf(it.name, it.version, it.signIn) } +
            (card.machine + card.release + card.facts).flatMap { listOf(it.label, it.value) }

    @Test
    fun theDeviceExampleReadsAsTheHostSentIt() {
        val snapshot = answer(resource("snapshot-v2-device.json"), "2026-11-27T04:00:30Z", "2026-11-27T04:00:00Z")
            .hosts.single().snapshot!!
        assertEquals("box1", snapshot.host)
        assertEquals("2026.11.24.2", snapshot.version)
        assertEquals("online", snapshot.state)
        assertEquals(listOf(HostEngine("ghcp", "1.0.114", null), HostEngine("claude", "", true)), snapshot.engines)
        assertEquals(2 to 12, snapshot.busy to snapshot.max)
        assertEquals(
            listOf(HostWorker("w01", "ghcp", "claude-opus-5.5", 42, "acme-dev1"), HostWorker("w02", "claude", "claude-sonnet-5.5", 7, "acme-dev2")),
            snapshot.running,
        )
        assertEquals(HostMachine(ramFreeGb = 21.0, diskFreeGb = 812.6, cpuPct = 37.2, commitPct = 48.0), snapshot.machine)
        assertEquals(
            listOf(
                "finished" to 17, "failed" to 2, "timed-out" to 1, "interrupted" to 0,
                "refused" to 3, "yielded" to 0, "cancelled" to 0,
            ),
            snapshot.tasks,
        )
        assertEquals("", snapshot.problemText)
        assertEquals("2026.11.28" to "03:00", snapshot.updateVersion to snapshot.updateWhen)
        assertEquals("https://github.com/acme/mono#worker-host", snapshot.releaseSource)
    }

    @Test
    fun theDeviceExampleMakesACard() {
        val card = card(resource("snapshot-v2-device.json"), "2026-11-27T04:00:30Z")
        assertEquals("box1", card.name)
        assertEquals("Running" to HostTone.OK, card.badge to card.tone)
        assertEquals("reported less than a minute ago", card.seen)
        assertEquals("Running", card.state)
        assertEquals("2 of 12 workers busy", card.workers)
        assertEquals("2 / 12", card.busyText)
        assertEquals(
            listOf(
                HostWorkerRow("acme-dev1", "ghcp · claude-opus-5.5", "running 42 min"),
                HostWorkerRow("acme-dev2", "claude · claude-sonnet-5.5", "running 7 min"),
            ),
            card.workerRows,
        )
        assertEquals("Since it started: 17 finished, 2 failed, 1 timed out, 3 refused", card.tasks)
        assertEquals(
            listOf(
                HostFact("Release", "2026.11.24.2"),
                HostFact("Update ready", "2026.11.28 (03:00)"),
                HostFact("Updates from", "https://github.com/acme/mono#worker-host"),
            ),
            card.release,
        )
        assertEquals(listOf(HostEngineRow("ghcp", "1.0.114", null), HostEngineRow("claude", "", true)), card.engineRows)
        assertEquals(
            listOf(
                HostFact("CPU", "37%"),
                HostFact("Memory in use", "48%"),
                HostFact("Memory free", "21.0 GB"),
                HostFact("Disk free", "812.6 GB"),
            ),
            card.machine,
        )
        assertEquals("CPU 37%  ·  Memory 48% in use  ·  21.0 GB free  ·  Disk 812.6 GB free", card.machineNow)
        assertEquals("21.0 GB free", card.memoryText)
        assertEquals(
            listOf(HostFact("Default model", "claude-opus-5.5"), HostFact("Kept for unsaved work", "1 worker folder")),
            card.facts,
        )
        assertTrue(card.alerts.isEmpty())
    }

    @Test
    fun theAdministratorsFieldsNeverShowEvenIfTheBusSentThem() {
        val card = card(resource("snapshot-v2.json"), "2026-11-27T04:00:30Z")
        val all = texts(card).joinToString("\n")
        listOf("sbworker", "worker-hosts", "isolation", "dedicated").forEach { assertFalse(all.contains(it), it) }
    }

    @Test
    fun reportingIsWorkedOutFromTheBusClockOnly() {
        // The host claims to have just started and to report every second; the bus last heard from it long ago.
        val fresh = """{"host":"box1","state":"online","started_at":"2026-11-27T05:00:00Z","interval_s":1,
            "received_at":"2026-11-27T05:00:00Z","now":"2026-11-27T05:00:00Z"}"""
        assertEquals("Idle", card(fresh, "2026-11-27T04:02:30Z").badge)
        val silent = card(fresh, "2026-11-27T04:02:31Z")
        assertEquals("Not reporting" to HostTone.OFF, silent.badge to silent.tone)
        assertEquals("Not reporting since 04:00", silent.since)
        assertEquals("last reported 2 minutes ago", silent.seen)
        assertEquals("When it last reported: Idle", silent.state)
        assertEquals("n/a", silent.busyText)
        assertEquals("Not reporting since 26 Nov 04:00", card(fresh, "2026-11-28T00:00:00Z", "2026-11-26T04:00:00Z").since)
        assertTrue(HostsLogic.isReporting(Instant.parse("2026-11-27T04:00:00Z"), Instant.parse("2026-11-27T04:02:30Z")))
        assertFalse(HostsLogic.isReporting(null, Instant.parse("2026-11-27T04:00:00Z")))
    }

    @Test
    fun aHostThatHasNotReportedSaysSo() {
        val card = card(null, "2026-11-27T04:00:30Z", receivedAt = null)
        assertEquals("No report yet" to HostTone.WARN, card.badge to card.tone)
        assertFalse(card.hasReport)
        assertEquals("host-box1-host", card.name)
        assertEquals("It has not reported to the bus yet.", card.seen)
    }

    @Test
    fun eachStateInWords() {
        assertEquals("Idle", HostsLogic.stateWords("online", 0))
        assertEquals("Running", HostsLogic.stateWords("online", 3))
        assertEquals("Paused: takes no new work", HostsLogic.stateWords("paused", 0))
        assertEquals("Draining: finishing its work, then stopping", HostsLogic.stateWords("draining", 1))
        assertEquals("Updating", HostsLogic.stateWords("updating", 0))
        assertEquals("Needs sign-in", HostsLogic.stateWords("needs-sign-in", 0))
        assertEquals("Not in the fleet yet: takes no work", HostsLogic.stateWords("needs-fleet", 0))
        assertEquals("In error", HostsLogic.stateWords("error", 0))
        assertEquals("State not known", HostsLogic.stateWords("unknown", 0))
        // A state the app does not know is read as unknown, not shown as the host wrote it.
        assertEquals("unknown", answer("""{"state":"<b>pwned</b>"}""", "2026-11-27T04:00:30Z", "2026-11-27T04:00:00Z").hosts.single().snapshot!!.state)
    }

    @Test
    fun theHistoryIsReadWithGapsForMissingFigures() {
        val history = HostReports.history(
            WireJson.decodeTree(
                """{"now":"2026-11-27T04:00:30Z","agent_id":"a-1","samples":[
                {"received_at":"2026-11-27T03:59:00Z","workers":{"busy":3,"max":4},"machine":{"cpu_pct":64,"commit_pct":35}},
                {"received_at":"2026-11-27T03:58:00Z","workers":{"busy":"x"},"machine":{"cpu_pct":null}},
                {"workers":{"busy":1,"max":4}},
                "junk"]}""",
            ),
        )
        assertEquals(Instant.parse("2026-11-27T04:00:30Z"), history.now)
        assertEquals(
            listOf(
                HostSample(Instant.parse("2026-11-27T03:58:00Z"), 0, 0, null, null),
                HostSample(Instant.parse("2026-11-27T03:59:00Z"), 3, 4, 64.0, 35.0),
            ),
            history.samples,
        )
    }

    @Test
    fun oddUnknownAndMissingFieldsNeverFailAndNeverShowRawStructure() {
        val odd = """{"host":{"a":1},"version":["x","y"],"state":5,"engines":"ghcp","model":true,
            "workers":{"busy":"2","max":1e30,"running":[{"slot":7,"minutes":-4},"junk",null,[1]]},
            "machine":{"ram_free_gb":"lots","disk_free_gb":NaN_NOT_JSON},"problem":"text","bus":["down"],
            "release":null,"update":7,"tasks":{"finished":"many"},"brand_new":{"deep":[{"x":1}]}}"""
            .replace("NaN_NOT_JSON", "null")
        val card = card(odd, "2026-11-27T04:00:30Z")
        assertEquals("host-box1-host", card.name)
        assertEquals("State not known", card.state)
        assertEquals("Unknown state", card.badge)
        assertEquals("0 of 999 workers busy", card.workers)
        // Only the one entry that is an object counts as a worker; its odd fields read as empty.
        assertEquals(listOf(HostWorkerRow("worker", "", "running 0 min")), card.workerRows)
        texts(card).forEach { text ->
            listOf("{", "}", "[", "]", "=").forEach { assertFalse(text.contains(it), "\"$text\" shows $it") }
        }

        val empty = card("{}", "2026-11-27T04:00:30Z")
        assertEquals("Unknown state", empty.badge)
        assertEquals("0 of 0 workers busy", empty.workers)
        assertTrue(empty.workerRows.isEmpty() && empty.alerts.isEmpty())
    }

    @Test
    fun textsAreBoundedAndPlain() {
        val long = "x".repeat(500)
        val card = card(
            """{"host":"$long","problem":{"code":"disk-low","text":"Disk\nlow‮txt.exe\u0000 <a href=x>now</a>"}}""",
            "2026-11-27T04:00:30Z",
        )
        assertEquals("x".repeat(HostReports.MAX_TEXT) + "…", card.name)
        assertEquals(listOf("Problem: Disklowtxt.exe <a href=x>now</a>"), card.alerts)
        assertEquals("", HostReports.clean(42))
        assertEquals("", HostReports.clean(mapOf("a" to 1)))
    }

    @Test
    fun problemsAndWarningsComeFirstAndHostsNeedingALookLead() {
        val status = HostReports.read(
            WireJson.decodeTree(
                """{"now":"2026-11-27T04:10:00Z","hosts":[
                {"agent_id":"a","agent":"host-a","received_at":"2026-11-27T04:09:50Z","snapshot":{"host":"alpha","state":"online"}},
                {"agent_id":"b","agent":"host-b","received_at":"2026-11-27T04:09:50Z",
                 "snapshot":{"host":"bravo","state":"online","bus":{"state":"down"},"engines":[{"name":"claude","signed_in":false}]}},
                {"agent_id":"c","agent":"host-c","received_at":"2026-11-27T03:00:00Z","snapshot":{"host":"charlie"}},
                {"agent_id":"c","agent":"duplicate","received_at":null,"snapshot":null},
                {"agent":"no id"}]}""",
            ),
        )
        val cards = HostsLogic.cards(status, utc)
        assertEquals(listOf("charlie", "bravo", "alpha"), cards.map(HostCard::name))
        assertEquals(
            listOf("Problem: the host says it cannot reach the bus.", "Warning: an agent program needs signing in again."),
            cards[1].alerts,
        )
        assertEquals("3 hosts, 1 not reporting, 1 needing attention.", HostsLogic.summary(cards))
        assertEquals(HostsLogic.NONE, HostsLogic.summary(emptyList()))
    }

    @Test
    fun anAnswerWithoutTheBusClockIsRefused() {
        assertFailsWith<IllegalStateException> { HostReports.read(WireJson.decodeTree("""{"hosts":[]}""")) }
        assertFailsWith<IllegalStateException> { HostReports.read(WireJson.decodeTree("[]")) }
        assertNull(answer(null, "2026-11-27T04:00:30Z", "yesterday").hosts.single().receivedAt)
    }
}
