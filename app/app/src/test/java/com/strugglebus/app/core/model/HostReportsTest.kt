package com.strugglebus.app.core.model

import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import com.strugglebus.app.core.network.MobileApiClient
import com.strugglebus.app.ui.HostCard
import com.strugglebus.app.ui.HostTone
import com.strugglebus.app.ui.HostsLogic
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant
import java.time.ZoneOffset

/**
 * Reading `GET /api/mobile/hosts/status` and showing it. The snapshots are the hosts' shared
 * examples, copied unchanged from `contracts/host-status/` into the test resources.
 */
class HostReportsTest {
    private val adapter = MobileApiClient(Moshi.Builder().add(KotlinJsonAdapterFactory()).build()).hostsAdapter
    private val utc = ZoneOffset.UTC

    private fun resource(name: String): String =
        requireNotNull(javaClass.getResource("/host-status/$name")) { "missing $name" }.readText()

    /** The bus's answer around one snapshot, with the bus's own clock and receipt time. */
    private fun answer(snapshot: String?, now: String, receivedAt: String?): HostsStatus {
        val received = receivedAt?.let { "\"$it\"" } ?: "null"
        return HostReports.read(
            adapter.fromJson(
                """{"now":"$now","hosts":[{"agent_id":"a-1","agent":"host-box1-host","marked_at":"2026-11-01T00:00:00Z",
                   "received_at":$received,"snapshot":${snapshot ?: "null"}}]}""",
            ),
        )
    }

    private fun card(snapshot: String?, now: String, receivedAt: String? = "2026-11-27T04:00:00Z"): HostCard =
        HostsLogic.cards(answer(snapshot, now, receivedAt), utc).single()

    private fun texts(card: HostCard): List<String> =
        listOf(card.name, card.badge, card.seen, card.state, card.workers, card.release, card.engines, card.machine, card.details) +
            card.alerts + card.running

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
            listOf(HostWorker("w01", "ghcp", "claude-opus-5.5", 42), HostWorker("w02", "claude", "claude-sonnet-5.5", 7)),
            snapshot.running,
        )
        assertEquals(HostMachine(ramFreeGb = 21.0, diskFreeGb = 812.6), snapshot.machine)
        assertEquals("", snapshot.problemText)
        assertEquals("2026.11.28" to "03:00", snapshot.updateVersion to snapshot.updateWhen)
        assertEquals("https://github.com/acme/mono#worker-host", snapshot.releaseSource)
    }

    @Test
    fun theDeviceExampleMakesACard() {
        val card = card(resource("snapshot-v2-device.json"), "2026-11-27T04:00:30Z")
        assertEquals("box1", card.name)
        assertEquals("ONLINE" to HostTone.OK, card.badge to card.tone)
        assertEquals("reported less than a minute ago", card.seen)
        assertEquals("Running", card.state)
        assertEquals("2 of 12 workers in use", card.workers)
        assertEquals(listOf("w01  ·  ghcp  ·  claude-opus-5.5  ·  42 min", "w02  ·  claude  ·  claude-sonnet-5.5  ·  7 min"), card.running)
        assertEquals(
            "release 2026.11.24.2  ·  update to 2026.11.28 at 03:00  ·  updates from https://github.com/acme/mono#worker-host",
            card.release,
        )
        assertEquals("ghcp 1.0.114, claude, signed in", card.engines)
        assertEquals("21.0 GB memory free  ·  812.6 GB disk free", card.machine)
        assertTrue(card.alerts.isEmpty())
    }

    @Test
    fun theAdministratorsFieldsNeverShowEvenIfTheBusSentThem() {
        val card = card(resource("snapshot-v2.json"), "2026-11-27T04:00:30Z")
        val all = texts(card).joinToString("\n")
        listOf("sbworker", "worker-hosts", "isolation", "dedicated").forEach { assertFalse(it, all.contains(it)) }
    }

    @Test
    fun reportingIsWorkedOutFromTheBusClockOnly() {
        // The host claims to have just started and to report every second; the bus last heard from it long ago.
        val fresh = """{"host":"box1","state":"online","started_at":"2026-11-27T05:00:00Z","interval_s":1,
            "received_at":"2026-11-27T05:00:00Z","now":"2026-11-27T05:00:00Z"}"""
        assertEquals("ONLINE", card(fresh, "2026-11-27T04:02:30Z").badge)
        val silent = card(fresh, "2026-11-27T04:02:31Z")
        assertEquals("NOT REPORTING SINCE 04:00" to HostTone.OFF, silent.badge to silent.tone)
        assertEquals("last reported 2 minutes ago", silent.seen)
        assertEquals("When it last reported: Idle", silent.state)
        assertEquals("NOT REPORTING SINCE 26 Nov 04:00", card(fresh, "2026-11-28T00:00:00Z", "2026-11-26T04:00:00Z").badge)
        assertTrue(HostsLogic.isReporting(Instant.parse("2026-11-27T04:00:00Z"), Instant.parse("2026-11-27T04:02:30Z")))
        assertFalse(HostsLogic.isReporting(null, Instant.parse("2026-11-27T04:00:00Z")))
    }

    @Test
    fun aHostThatHasNotReportedSaysSo() {
        val card = card(null, "2026-11-27T04:00:30Z", receivedAt = null)
        assertEquals("NO REPORT YET" to HostTone.WARN, card.badge to card.tone)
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
    fun oddUnknownAndMissingFieldsNeverFailAndNeverShowRawStructure() {
        val odd = """{"host":{"a":1},"version":["x","y"],"state":5,"engines":"ghcp","model":true,
            "workers":{"busy":"2","max":1e30,"running":[{"slot":7,"minutes":-4},"junk",null,[1]]},
            "machine":{"ram_free_gb":"lots","disk_free_gb":NaN_NOT_JSON},"problem":"text","bus":["down"],
            "release":null,"update":7,"tasks":{"finished":"many"},"brand_new":{"deep":[{"x":1}]}}"""
            .replace("NaN_NOT_JSON", "null")
        val card = card(odd, "2026-11-27T04:00:30Z")
        assertEquals("host-box1-host", card.name)
        assertEquals("State not known", card.state)
        assertEquals("0 of 999 workers in use", card.workers)
        // Only the one entry that is an object counts as a worker; its odd fields read as empty.
        assertEquals(listOf("0 min"), card.running)
        texts(card).forEach { text ->
            listOf("{", "}", "[", "]", "=").forEach { assertFalse("\"$text\" shows $it", text.contains(it)) }
        }

        val empty = card("{}", "2026-11-27T04:00:30Z")
        assertEquals("ONLINE", empty.badge)
        assertEquals("0 of 0 workers in use", empty.workers)
        assertTrue(empty.running.isEmpty() && empty.alerts.isEmpty())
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
            adapter.fromJson(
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
        assertThrows(IllegalStateException::class.java) { HostReports.read(adapter.fromJson("""{"hosts":[]}""")) }
        assertThrows(IllegalStateException::class.java) { HostReports.read(adapter.fromJson("[]")) }
        assertNull(answer(null, "2026-11-27T04:00:30Z", "yesterday").hosts.single().receivedAt)
    }
}
