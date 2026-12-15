package com.strugglebus.shared.model

import com.strugglebus.shared.json.WireJson
import com.strugglebus.shared.testing.CONTRACTS_DIR
import com.strugglebus.shared.testing.contract
import com.strugglebus.shared.ui.HostCard
import com.strugglebus.shared.ui.HostTone
import com.strugglebus.shared.ui.HostsLogic
import kotlinx.datetime.TimeZone
import kotlinx.io.files.Path
import kotlinx.io.files.SystemFileSystem
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

/**
 * Every example under `contracts/host-status/`, read as the bus hands it to a device: each is a
 * snapshot a host may send, so each must be accepted, and none may show an operator-only field.
 */
class HostStatusContractsTest {
    private val snapshots = listOf(
        "snapshot-v2.json",
        "snapshot-v2-device.json",
        "snapshot-v2-command-seq.json",
        "snapshot-v2-limits.json",
        "snapshot-v2-copilot-signin.json",
        "snapshot-v2-running-tasks.json",
        "snapshot-v2-tools.json",
    )

    private fun read(name: String): HostsStatus = HostReports.read(
        WireJson.decodeTree(
            """{"now":"2026-11-27T04:00:30Z","hosts":[{"agent_id":"a-1","agent":"host-box1-host",
               "marked_at":"2026-11-01T00:00:00Z","received_at":"2026-11-27T04:00:00Z",
               "snapshot":${contract("host-status/$name")}}]}""",
        ),
    )

    private fun texts(card: HostCard): List<String> =
        listOf(card.name, card.badge, card.seen, card.since, card.marker, card.state, card.workers, card.memory, card.version) +
            card.alerts + card.workerRows.flatMap { listOf(it.name, it.engine, it.running) } + card.tasks + card.machineNow +
            card.engineRows.flatMap { listOf(it.name, it.version, it.signIn) } +
            (card.machine + card.release + card.facts).flatMap { listOf(it.label, it.value) }

    @Test
    fun everyExampleInTheFolderIsCovered() {
        val inFolder = SystemFileSystem.list(Path(CONTRACTS_DIR, "host-status"))
            .map { it.name }
            .filter { it.endsWith(".json") }
            .toSet()
        assertEquals((snapshots + "sample-v2.json").toSet(), inFolder)
    }

    @Test
    fun everySnapshotIsAcceptedAndReadAsTheHostSentIt() {
        for (name in snapshots) {
            val report = read(name).hosts.single()
            val snapshot = assertNotNull(report.snapshot, name)
            assertEquals("box1", snapshot.host, name)
            assertEquals("2026.11.24.2", snapshot.version, name)
            assertEquals("online", snapshot.state, name)
            assertEquals(listOf(HostEngine("ghcp", "1.0.114", null), HostEngine("claude", "", true)), snapshot.engines, name)
            assertEquals(12, snapshot.max, name)
            assertEquals(HostWorker("w01", "ghcp", "claude-opus-5.5", 42), snapshot.running.first().copy(worker = ""), name)
            assertEquals(HostMachine(ramFreeGb = 21.0, diskFreeGb = 812.6, cpuPct = 37.2, commitPct = 48.0), snapshot.machine, name)
            assertEquals("ok", snapshot.busState, name)
            assertEquals("claude-opus-5.5", snapshot.model, name)
            assertEquals(1 to 0, snapshot.heldClones to snapshot.outbox, name)
            assertEquals("2026.11.28" to "03:00", snapshot.updateVersion to snapshot.updateWhen, name)
            assertEquals("https://github.com/acme/mono#worker-host", snapshot.releaseSource, name)
        }
    }

    @Test
    fun theRunningTasksExampleShowsEachWorkersNameButNoneOfTheOperatorsTaskFields() {
        val snapshot = read("snapshot-v2-running-tasks.json").hosts.single().snapshot!!
        assertEquals(3, snapshot.busy)
        assertEquals(
            listOf(
                HostWorker("w01", "ghcp", "claude-opus-5.5", 42, worker = "w01"),
                HostWorker("w02", "claude", "claude-sonnet-5.5", 7, worker = "Worker_7"),
                HostWorker("w03", "claude", "claude-sonnet-5.5", 1),
            ),
            snapshot.running,
        )
        val card = HostsLogic.cards(read("snapshot-v2-running-tasks.json"), TimeZone.UTC).single()
        assertEquals(listOf("w01", "Worker_7", "w03"), card.workerRows.map { it.name })
    }

    @Test
    fun theDevicesSnapshotGivesEachWorkersNameAsItsTitle() {
        val raw = contract("host-status/snapshot-v2-device.json")
        assertFalse("task_id" in raw || "launched_at" in raw, "the device's snapshot must carry no operator task fields")
        val snapshot = read("snapshot-v2-device.json").hosts.single().snapshot!!
        assertEquals(listOf("acme-dev1", "acme-dev2"), snapshot.running.map { it.worker })
        val card = HostsLogic.cards(read("snapshot-v2-device.json"), TimeZone.UTC).single()
        assertEquals(listOf("acme-dev1", "acme-dev2"), card.workerRows.map { it.name })
    }

    @Test
    fun aWorkersNameIsShownOnlyWhollyInItsForm() {
        val odd = listOf("bad name", "x".repeat(65), "", "w1/../x", "w\u00e9")
        for (name in odd) {
            val running = HostReports.snapshot(mapOf("workers" to mapOf("running" to listOf(mapOf("slot" to "w09", "worker" to name)))))
                .running.single()
            assertEquals("", running.worker, name)
        }
        val number = HostReports.snapshot(mapOf("workers" to mapOf("running" to listOf(mapOf("slot" to "w09", "worker" to 7.0)))))
        assertEquals("", number.running.single().worker)
    }

    @Test
    fun everySnapshotMakesAPlainCardWithoutTheOperatorsFields() {
        // A worker's name may show (B-149a); its task and when it started never do.
        val operatorOnly = listOf(
            "sbworker", "worker-hosts", "isolation", "dedicated", "coord-main", "00000000-0000-4000",
            "a001", "a002", "1795749480", "1795751580", "copilot_auth", "limits", "tools", "command_seq",
        )
        for (name in snapshots) {
            val card = HostsLogic.cards(read(name), TimeZone.UTC).single()
            assertEquals("box1", card.name, name)
            assertEquals("Running" to HostTone.OK, card.badge to card.tone, name)
            assertEquals("Running", card.state, name)
            assertTrue(card.alerts.isEmpty(), name)
            val all = texts(card).joinToString("\n")
            operatorOnly.forEach { assertFalse(all.contains(it), "$name shows $it") }
            listOf("{", "}", "[", "]", "=").forEach { assertFalse(all.contains(it), "$name shows $it") }
        }
    }

    @Test
    fun theHistorySampleIsReadAsASnapshotWithoutAName() {
        val snapshot = read("sample-v2.json").hosts.single().snapshot!!
        assertEquals("", snapshot.host)
        assertEquals("online", snapshot.state)
        assertEquals(2 to 12, snapshot.busy to snapshot.max)
        assertEquals(HostMachine(ramFreeGb = 21.0, diskFreeGb = 812.6, cpuPct = 37.2, commitPct = 48.0), snapshot.machine)
        assertEquals(1 to 0, snapshot.heldClones to snapshot.outbox)
        assertTrue(snapshot.engines.isEmpty() && snapshot.running.isEmpty())

        val card = HostsLogic.cards(read("sample-v2.json"), TimeZone.UTC).single()
        assertEquals("host-box1-host", card.name)
        assertEquals("2 of 12 workers busy", card.workers)
    }
}
