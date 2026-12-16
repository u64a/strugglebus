package com.strugglebus.shared.ui

import com.strugglebus.shared.model.BusDetails
import com.strugglebus.shared.model.BusStatus
import com.strugglebus.shared.network.StreamEnd
import com.strugglebus.shared.sha256
import com.strugglebus.shared.network.ApiException
import com.strugglebus.shared.network.CredentialEndedException
import com.strugglebus.shared.enrollment.EnrollmentPayloadParser
import com.strugglebus.shared.network.EnrollmentStrandedException
import com.strugglebus.shared.model.HostHistory
import com.strugglebus.shared.model.HostReport
import com.strugglebus.shared.model.HostSample
import com.strugglebus.shared.model.HostsStatus
import com.strugglebus.shared.StoredGrant
import com.strugglebus.shared.ui.theme.Themes
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.datetime.TimeZone
import kotlin.io.encoding.Base64
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlin.time.Duration.Companion.minutes
import kotlin.time.Instant

private val UTC = { TimeZone.UTC }

private fun hex(bytes: ByteArray): String =
    bytes.joinToString("") { (it.toInt() and 0xff).toString(16).padStart(2, '0') }

private val CA = byteArrayOf(0x30, 0x03, 0x02, 0x01, 0x01)

fun payload(label: String = "chris-ipad", token: String = "sbme1_token-for-test"): String =
    """{"version":1,"base_url":"https://bus.example.test","ca_der":"${Base64.Default.encode(CA)}",""" +
        """"ca_sha256":"${hex(sha256(CA))}","device_label":"$label","enrollment":"$token",""" +
        """"expires_at":"${NOW + 4.minutes}"}"""

@OptIn(ExperimentalCoroutinesApi::class)
class EnrolModelTest {
    private fun TestScope.model(
        gateway: FakeGateway = FakeGateway(),
        credentials: MemoryCredentialStore = MemoryCredentialStore(),
        grants: MemoryGrantStore = MemoryGrantStore(),
        enrolled: MutableList<com.strugglebus.shared.StoredSession> = mutableListOf(),
    ) = EnrolModel(gateway, credentials, grants, backgroundScope, EnrollmentPayloadParser(FixedClock()), enrolled::add)

    @Test
    fun aPastedPayloadShowsTheLabelBusAndFingerprintEnds() = runTest {
        val model = model()
        model.updatePasted(payload())
        model.reviewPasted()
        val preview = assertNotNull(model.state.value.preview)
        val sha = hex(sha256(CA))
        assertEquals("chris-ipad", preview.deviceLabel)
        assertEquals("https://bus.example.test", preview.endpoint)
        assertEquals("${sha.take(8)}…${sha.takeLast(8)}", preview.caFingerprint)
        assertFalse(model.state.value.copy(pasted = "").toString().contains("sbme1_"))
    }

    @Test
    fun aScannedCodeIsCheckedTheSameWay() = runTest {
        val model = model()
        model.startScan()
        model.scanned(payload(label = "scanned"))
        assertFalse(model.state.value.scanning)
        assertEquals("scanned", model.state.value.preview?.deviceLabel)
    }

    @Test
    fun aBadPayloadSaysWhy() = runTest {
        val model = model()
        model.updatePasted("""{"version":2}""")
        model.reviewPasted()
        assertNull(model.state.value.preview)
        assertNotNull(model.state.value.error)
    }

    @Test
    fun enrollingKeepsTheSessionDropsAnyOldGrantAndOpensIt() = runTest {
        val credentials = MemoryCredentialStore()
        val grants = MemoryGrantStore(StoredGrant("old", "old"))
        val enrolled = mutableListOf<com.strugglebus.shared.StoredSession>()
        val model = model(credentials = credentials, grants = grants, enrolled = enrolled)
        model.updatePasted(payload())
        model.reviewPasted()
        model.enrol()
        runCurrent()
        assertEquals("chris-ipad", credentials.session?.deviceLabel)
        assertNull(grants.grant)
        assertEquals(1, enrolled.size)
        assertEquals(EnrolUiState(pastedVersion = 1), model.state.value)
    }

    @Test
    fun aStrandedEnrolmentCannotBeTriedAgain() = runTest {
        val gateway = FakeGateway().apply { enrolAnswer = { throw EnrollmentStrandedException("Already used.", null) } }
        val credentials = MemoryCredentialStore()
        val model = model(gateway = gateway, credentials = credentials)
        model.updatePasted(payload())
        model.reviewPasted()
        model.enrol()
        runCurrent()
        assertEquals("Already used.", model.state.value.error)
        assertNull(model.state.value.preview)
        assertNull(credentials.session)
        // The payload box is cleared, which it takes from the version.
        assertEquals("", model.state.value.pasted)
        assertEquals(1, model.state.value.pastedVersion)
    }

    @Test
    fun theFingerprintShowsTheFirstAndLastEight() {
        assertEquals("01234567…89abcdef", EnrolModel.fingerprint("0123456700000000000000000000000000000000000000000000000089ABCDEF"))
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class StatusModelTest {
    private val report = BusDetails("0.2.95", "r-1", NOW - 90.minutes, 41, "available", null, "timeout")

    @Test
    fun showsTheBussRowsAndTheConnection() = runTest {
        val session = FakeSession().apply { report = { this@StatusModelTest.report } }
        val feed = LiveFeed(session, backgroundScope) {}
        val model = StatusModel(session, feed, backgroundScope, FixedClock(), UTC) {}
        feed.start()
        model.refresh()
        runCurrent()
        val state = model.state.value
        val view = assertNotNull(state.read.view)
        assertEquals(BusStatusRow(BusStatusLogic.VERSION, BusStatusLogic.versionText("0.2.95", "r-1")), view.about.first())
        assertEquals(BusStatusLogic.updatesUnavailableText("timeout"), view.updatesUnavailable)
        assertEquals("Read at 10:00:00", state.read.readAt)
        assertEquals(com.strugglebus.shared.ui.ConnectionState.CONNECTED, state.connection)
        assertEquals("Connected", state.connectionText)
        assertEquals(StatusUiState.AVAILABLE, state.busAccess)
    }

    @Test
    fun anOlderBusSaysItNeedsANewerOne() = runTest {
        val session = FakeSession().apply { report = { throw ApiException("Not found.", 404) } }
        val model = StatusModel(session, LiveFeed(session, backgroundScope) {}, backgroundScope, FixedClock(), UTC) {}
        model.refresh()
        runCurrent()
        assertEquals(BusStatusLogic.TOO_OLD, model.state.value.read.unavailable)
        assertNull(model.state.value.read.view)
    }

    @Test
    fun aFrozenBusShowsAsFrozen() = runTest {
        val session = FakeSession().apply {
            status = BusStatus.FROZEN
            report = { this@StatusModelTest.report }
        }
        val feed = LiveFeed(session, backgroundScope) {}
        val model = StatusModel(session, feed, backgroundScope, FixedClock(), UTC) {}
        feed.start()
        runCurrent()
        assertEquals(StatusUiState.FROZEN, model.state.value.busAccess)
    }

    @Test
    fun anEndedCredentialIsReported() = runTest {
        var ended: String? = null
        val session = FakeSession().apply { report = { throw CredentialEndedException("ended") } }
        val model = StatusModel(session, LiveFeed(session, backgroundScope) {}, backgroundScope, FixedClock(), UTC) { ended = it }
        model.refresh()
        runCurrent()
        assertEquals(LiveFeed.CREDENTIAL_ENDED, ended)
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class HostsModelTest {
    @Test
    fun readsTheHostsAndPicksTheFirst() = runTest {
        val session = FakeSession().apply {
            hosts = { HostsStatus(NOW, listOf(HostReport("id-1", "host-a", NOW, null), HostReport("id-2", "host-b", NOW, null))) }
        }
        val model = HostsModel(session, backgroundScope, UTC) {}
        model.start()
        runCurrent()
        assertEquals(listOf("id-1", "id-2"), model.state.value.cards.map { it.agentId })
        assertEquals("id-1", model.state.value.selectedCard?.agentId)
        model.select("id-2")
        assertEquals("id-2", model.state.value.selectedCard?.agentId)
        assertNull(model.state.value.message)
    }

    @Test
    fun aPickedSortHoldsAcrossRefreshes() = runTest {
        val session = FakeSession().apply {
            hosts = { HostsStatus(NOW, listOf(HostReport("id-2", "host-b", NOW, null), HostReport("id-1", "host-a", NOW, null))) }
        }
        val model = HostsModel(session, backgroundScope, UTC) {}
        model.refresh()
        runCurrent()
        model.sortBy(HostSort.NAME)
        assertEquals(listOf("host-a", "host-b"), model.state.value.cards.map { it.name })
        model.refresh()
        runCurrent()
        assertEquals(HostSort.NAME, model.state.value.sort)
        assertEquals(listOf("host-a", "host-b"), model.state.value.cards.map { it.name })
    }

    @Test
    fun readsTheShownHostsHistoryThenOnlyWhatCameSince() = runTest {
        val first = HostSample(NOW - 10.minutes, 1, 4, 10.0, 20.0)
        val second = HostSample(NOW - 5.minutes, 2, 4, 30.0, null)
        var answer = listOf(first)
        val session = FakeSession().apply {
            hosts = { HostsStatus(NOW, listOf(HostReport("id-1", "host-a", NOW, null), HostReport("id-2", "host-b", NOW, null))) }
            history = { id, _ -> HostHistory(NOW, id, answer) }
        }
        val model = HostsModel(session, backgroundScope, UTC) {}
        model.start()
        runCurrent()
        assertEquals(listOf<Pair<String, Instant?>>("id-1" to null), session.historyAsks)
        assertEquals(listOf(first), model.state.value.selectedHistory?.samples)

        answer = listOf(second)
        advanceTimeBy(HostsLogic.REFRESH_EVERY_MILLIS)
        runCurrent()
        assertEquals("id-1" to first.at, session.historyAsks.last())
        assertEquals(listOf(first, second), model.state.value.selectedHistory?.samples)
        assertEquals(2, model.state.value.selectedHistory?.chart?.workers?.single()?.size)

        // Another host: all twelve hours afresh, and only that host's.
        model.select("id-2")
        runCurrent()
        assertEquals("id-2" to null, session.historyAsks.last())
        assertEquals("id-2", model.state.value.selectedHistory?.agentId)
        assertEquals(listOf(second), model.state.value.selectedHistory?.samples)
        // Picking the shown host again reads nothing more.
        val asks = session.historyAsks.size
        model.select("id-2")
        runCurrent()
        assertEquals(asks, session.historyAsks.size)
        model.stop()
    }

    @Test
    fun saysWhenTheBusKeepsNoHistoryAndKeepsTheHosts() = runTest {
        var failure: Throwable = ApiException("Not found.", 404)
        val session = FakeSession().apply {
            hosts = { HostsStatus(NOW, listOf(HostReport("id-1", "host-a", NOW, null))) }
            history = { _, _ -> throw failure }
        }
        val model = HostsModel(session, backgroundScope, UTC) {}
        model.refresh()
        runCurrent()
        assertEquals(HostsModel.HISTORY_UNSUPPORTED, model.state.value.selectedHistory?.message)
        assertNull(model.state.value.selectedHistory?.chart)
        assertEquals(listOf("id-1"), model.state.value.cards.map { it.agentId })
        assertNull(model.state.value.message)

        failure = ApiException("Busy.", 503)
        model.refresh()
        runCurrent()
        assertEquals(HostsModel.HISTORY_FAILED, model.state.value.selectedHistory?.message)
    }

    @Test
    fun readsAgainEveryThirtySeconds() = runTest {
        var reads = 0
        val session = FakeSession().apply { hosts = { reads += 1; HostsStatus(NOW, emptyList()) } }
        val model = HostsModel(session, backgroundScope, UTC) {}
        model.start()
        runCurrent()
        advanceTimeBy(HostsLogic.REFRESH_EVERY_MILLIS)
        runCurrent()
        assertEquals(2, reads)
        model.stop()
        advanceTimeBy(HostsLogic.REFRESH_EVERY_MILLIS * 2)
        assertEquals(2, reads)
    }

    @Test
    fun saysWhenThereAreNoHostsOrTheBusIsTooOld() = runTest {
        var answer: () -> HostsStatus = { HostsStatus(NOW, emptyList()) }
        val session = FakeSession().apply { hosts = { answer() } }
        val model = HostsModel(session, backgroundScope, UTC) {}
        model.refresh()
        runCurrent()
        assertEquals(HostsLogic.NONE, model.state.value.message)
        answer = { throw ApiException("Not found.", 404) }
        model.refresh()
        runCurrent()
        assertEquals(HostsLogic.UNSUPPORTED, model.state.value.message)
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class MonitorModelTest {
    @Test
    fun filtersTheFeedByAgentAndWords() = runTest {
        val session = FakeSession().apply {
            snapshot = snapshot.copy(
                latestSequence = 3,
                agents = listOf(agent("agent-a"), agent("agent-b")),
                messages = listOf(
                    message(1, "build green", agent = "agent-a", channel = "general"),
                    message(2, "deploy done", agent = "agent-b", channel = "general"),
                    message(3, "build red", agent = "agent-b"),
                ),
            )
        }
        val feed = LiveFeed(session, backgroundScope) {}
        feed.start()
        val model = MonitorModel(feed, backgroundScope, FixedClock())
        runCurrent()
        assertEquals(listOf(3L, 2L, 1L), model.state.value.messages.map { it.sequence })

        model.toggleAgent("agent-b")
        runCurrent()
        assertEquals("agent-b", model.state.value.query.agent)
        assertEquals(listOf(3L, 2L), model.state.value.messages.map { it.sequence })
        // Picking an agent sets the search box's text; typing in it does not set it back.
        assertEquals(1, model.state.value.queryVersion)

        model.updateQuery(model.state.value.queryText + " build")
        runCurrent()
        assertEquals(listOf(3L), model.state.value.messages.map { it.sequence })
        assertEquals(1, model.state.value.queryVersion)

        model.clearQuery()
        model.toggleAgent("agent-a")
        model.toggleAgent("agent-a")
        runCurrent()
        assertNull(model.state.value.query.agent)
        assertEquals(3, model.state.value.messages.size)
        assertEquals(4, model.state.value.queryVersion)
    }

    @Test
    fun listsEveryAgentUntilTheSearchNarrowsIt() = runTest {
        val session = FakeSession().apply {
            snapshot = snapshot.copy(
                agents = listOf(agent("beta", lastSeen = "2025-12-20T09:00:00Z"), agent("alpha"), agent("gamma", lastSeen = "")),
            )
        }
        val feed = LiveFeed(session, backgroundScope) {}
        feed.start()
        val model = MonitorModel(feed, backgroundScope, FixedClock())
        runCurrent()
        assertEquals(listOf("alpha", "beta", "gamma"), model.state.value.agents.matches.map { it.name })
        model.updateAgentSearch("bet")
        runCurrent()
        assertEquals(listOf("beta"), model.state.value.agents.matches.map { it.name })
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class AppModelTest {
    private fun TestScope.app(
        credentials: MemoryCredentialStore = MemoryCredentialStore(),
        grants: MemoryGrantStore = MemoryGrantStore(),
        gateway: FakeGateway = FakeGateway(),
        settings: MemorySettingsStore = MemorySettingsStore(),
        humansCache: MemoryHumansCacheStore = MemoryHumansCacheStore(),
    ) = AppModel(
        AppDependencies(
            gateway, credentials, grants, settings, appVersion = "1.0 (7)", clock = FixedClock(), zone = UTC,
            newRequestId = requestIds(), humansCache = humansCache,
        ),
        backgroundScope,
    )

    @Test
    fun withoutACredentialItOpensOnEnrol() = runTest {
        val app = app()
        assertEquals(AppScreen.Enrol(canCancel = false), app.state.value.screen)
        assertNull(app.session.value)
        app.navigate(Destination.HUMANS)
        assertEquals(AppScreen.Enrol(canCancel = false), app.state.value.screen)
    }

    @Test
    fun withACredentialItOpensOnMonitorAndNavigates() = runTest {
        val gateway = FakeGateway()
        val app = app(credentials = MemoryCredentialStore(SESSION), gateway = gateway)
        runCurrent()
        assertEquals(AppScreen.Main(Destination.MONITOR), app.state.value.screen)
        assertEquals(Destination.MONITOR, Destination.entries.first())
        assertEquals("chris-ipad", app.state.value.deviceLabel)
        assertEquals(listOf(SESSION), gateway.opened)
        app.navigate(Destination.HOSTS)
        assertEquals(AppScreen.Main(Destination.HOSTS), app.state.value.screen)
    }

    @Test
    fun enrollingFromEnrolOpensTheSession() = runTest {
        val credentials = MemoryCredentialStore()
        val app = app(credentials = credentials)
        app.enrol.updatePasted(payload())
        app.enrol.reviewPasted()
        app.enrol.enrol()
        runCurrent()
        assertEquals(AppScreen.Main(Destination.MONITOR), app.state.value.screen)
        assertNotNull(credentials.session)
    }

    @Test
    fun aNewEnrolmentStartsWithNoHumansCache() = runTest {
        val kept = HumansCache(HumansHistoryLogic.key(SESSION), NOW, 30, 1, listOf(message(1, "from the last enrolment")))
        val cache = MemoryHumansCacheStore(HumansHistoryLogic.encode(kept))
        val app = app(humansCache = cache)
        app.enrol.updatePasted(payload())
        app.enrol.reviewPasted()
        app.enrol.enrol()
        runCurrent()
        assertTrue(app.session.value!!.humans.state.value.humans.isEmpty())
        assertFalse("from the last enrolment" in cache.text.orEmpty())
    }

    @Test
    fun theSessionKeepsHumansHistoryInTheCache() = runTest {
        val cache = MemoryHumansCacheStore()
        val gateway = FakeGateway().apply { session.humansHistory = listOf(message(1, "kept question", kind = "question")) }
        val app = app(credentials = MemoryCredentialStore(SESSION), gateway = gateway, humansCache = cache)
        runCurrent()
        assertTrue("kept question" in cache.text.orEmpty())
        assertEquals(listOf(1L), app.session.value!!.humans.state.value.humans.map { it.sequence })
    }

    @Test
    fun signingOutClearsTheKeychainAndReturnsToEnrol() = runTest {
        val credentials = MemoryCredentialStore(SESSION)
        val grants = MemoryGrantStore(StoredGrant("device-1", "secret"))
        val gateway = FakeGateway().apply { session.humansHistory = listOf(message(1)) }
        val humansCache = MemoryHumansCacheStore()
        val app = app(credentials, grants, gateway, humansCache = humansCache)
        runCurrent()
        assertNotNull(humansCache.text)
        app.signOut()
        assertNull(credentials.session)
        assertNull(grants.grant)
        assertNull(humansCache.text)
        assertTrue(gateway.session.closed)
        assertNull(app.session.value)
        assertEquals(AppScreen.Enrol(canCancel = false), app.state.value.screen)
    }

    @Test
    fun enrollingAgainFromSettingsCanBeCancelled() = runTest {
        val app = app(credentials = MemoryCredentialStore(SESSION))
        runCurrent()
        app.enrolAgain()
        assertEquals(AppScreen.Enrol(canCancel = true), app.state.value.screen)
        app.cancelEnrol()
        assertEquals(AppScreen.Main(Destination.SETTINGS), app.state.value.screen)
        assertNotNull(app.session.value)
    }

    @Test
    fun anEndedCredentialReturnsToEnrolAndSaysWhy() = runTest {
        val credentials = MemoryCredentialStore(SESSION)
        val gateway = FakeGateway().apply { session.streamEnd = StreamEnd.Unauthorized("Credential revoked.") }
        val humansCache = MemoryHumansCacheStore("cached")
        val app = app(credentials = credentials, gateway = gateway, humansCache = humansCache)
        runCurrent()
        assertEquals(AppScreen.Enrol(canCancel = false), app.state.value.screen)
        assertEquals(LiveFeed.CREDENTIAL_ENDED, app.state.value.notice)
        assertNull(credentials.session)
        assertNull(humansCache.text)
    }

    @Test
    fun theThemeIsKept() = runTest {
        val settings = MemorySettingsStore()
        val app = app(settings = settings)
        app.selectMode(ThemeMode.LIGHT)
        val light = Themes.all.first { it.isLight && it.id != Themes.DEFAULT_LIGHT }
        app.selectTheme(light)
        assertEquals(ThemeSettings(ThemeMode.LIGHT, Themes.DEFAULT_DARK, light.id), settings.loadTheme())
        assertEquals(light, app.state.value.theme.resolve(systemPrefersLight = false))
    }

    @Test
    fun theHumansPeriodIsKeptAndAppliesToTheSession() = runTest {
        val settings = MemorySettingsStore()
        val app = app(credentials = MemoryCredentialStore(SESSION), settings = settings)
        runCurrent()
        app.selectHumansKeep(HumansKeep.DAYS_7)
        assertEquals(HumansKeep.DAYS_7, settings.loadHumansKeep())
        assertEquals(HumansKeep.DAYS_7, app.state.value.humansKeep)
        assertEquals(HumansKeep.DAYS_7, app.session.value!!.history.state.value.keep)
        assertEquals(HumansKeep.DAYS_7, app(settings = settings).state.value.humansKeep)
    }
}

class ThemeSettingsTest {
    @Test
    fun systemFollowsTheIpadAndAFixedModeDoesNot() {
        val settings = ThemeSettings()
        assertTrue(settings.resolve(systemPrefersLight = true).isLight)
        assertFalse(settings.resolve(systemPrefersLight = false).isLight)
        assertFalse(settings.copy(mode = ThemeMode.DARK).resolve(systemPrefersLight = true).isLight)
    }

    @Test
    fun pickingAPaletteMovesAFixedModeToItsSide() {
        val dark = Themes.all.first { !it.isLight }
        val chosen = ThemeSettings(mode = ThemeMode.LIGHT).select(dark)
        assertEquals(ThemeMode.DARK, chosen.mode)
        assertEquals(dark.id, chosen.darkThemeId)
        assertEquals(ThemeMode.SYSTEM, ThemeSettings().select(dark).mode)
    }
}

class AppColorsTest {
    @Test
    fun everyTextColourReadsAtFourAndAHalfToOneOnEverySurfaceInEveryPalette() {
        for (palette in Themes.all) {
            val colors = com.strugglebus.shared.ui.theme.AppColors.from(palette)
            for (text in colors.texts) {
                for (background in colors.backgrounds) {
                    val ratio = Themes.contrast(text, background)
                    assertTrue(ratio >= 4.5, "${palette.id}: ${text.toString(16)} on ${background.toString(16)} is $ratio")
                }
            }
            assertTrue(Themes.contrast(colors.onAccent, colors.accent) >= 4.5, "${palette.id}: on accent")
            assertTrue(Themes.contrast(colors.onBad, colors.bad) >= 4.5, "${palette.id}: on bad")
        }
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class LiveFeedTest {
    @Test
    fun aFreezeKeepsMonitoringAndShowsFrozen() = runTest {
        val session = FakeSession().apply { streamEnd = StreamEnd.Terminal("agent_access_frozen", "Frozen by the operator.") }
        val feed = LiveFeed(session, backgroundScope) {}
        feed.start()
        runCurrent()
        assertEquals(com.strugglebus.shared.ui.ConnectionState.FROZEN, feed.state.value.connection)
        assertTrue(feed.state.value.isFrozen)
    }

    @Test
    fun acceptedPostsAreShownOnceEvenWhenTheStreamRepeatsThem() = runTest {
        val session = FakeSession()
        val feed = LiveFeed(session, backgroundScope) {}
        feed.start()
        runCurrent()
        feed.accept(message(9))
        feed.accept(message(9))
        assertEquals(1, feed.state.value.messages.size)
        assertIs<com.strugglebus.shared.model.BusMessage>(feed.state.value.messages.single())
    }
}
