package com.strugglebus.shared.ui

import com.strugglebus.shared.CredentialStore
import com.strugglebus.shared.StoredSession
import com.strugglebus.shared.enrollment.EnrollmentPayloadParser
import com.strugglebus.shared.GrantStore
import com.strugglebus.shared.ui.theme.ThemePalette
import com.strugglebus.shared.ui.theme.Themes
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.datetime.TimeZone
import kotlin.time.Clock

/** The sidebar's places, in order; the app opens on the first. */
enum class Destination(val label: String) {
    MONITOR("Monitor"),
    HUMANS("Humans"),
    HOSTS("Hosts"),
    STATUS("Status"),
    SETTINGS("Settings"),
}

enum class ThemeMode(val label: String) { DARK("Dark"), LIGHT("Light"), SYSTEM("System") }

/** The theme choice, as the Android app keeps it: a mode, plus the palette for dark and for light. */
data class ThemeSettings(
    val mode: ThemeMode = ThemeMode.SYSTEM,
    val darkThemeId: String = Themes.DEFAULT_DARK,
    val lightThemeId: String = Themes.DEFAULT_LIGHT,
) {
    fun resolve(systemPrefersLight: Boolean): ThemePalette {
        val light = when (mode) {
            ThemeMode.DARK -> false
            ThemeMode.LIGHT -> true
            ThemeMode.SYSTEM -> systemPrefersLight
        }
        return if (light) Themes.find(lightThemeId, true) else Themes.find(darkThemeId, false)
    }

    /** Picks [palette] for its side; a fixed mode follows it to that side, System stays System. */
    fun select(palette: ThemePalette): ThemeSettings {
        val chosen = if (palette.isLight) copy(lightThemeId = palette.id) else copy(darkThemeId = palette.id)
        return if (mode == ThemeMode.SYSTEM) chosen else chosen.copy(mode = if (palette.isLight) ThemeMode.LIGHT else ThemeMode.DARK)
    }
}

/** Where the theme and #humans period are kept (NSUserDefaults on iOS). It holds nothing secret. */
interface SettingsStore {
    fun loadTheme(): ThemeSettings
    fun saveTheme(settings: ThemeSettings)
    fun loadHumansKeep(): HumansKeep
    fun saveHumansKeep(keep: HumansKeep)
}

class MemorySettingsStore(
    private var theme: ThemeSettings = ThemeSettings(),
    private var humansKeep: HumansKeep = HumansKeep.DEFAULT,
) : SettingsStore {
    override fun loadTheme(): ThemeSettings = theme
    override fun saveTheme(settings: ThemeSettings) {
        theme = settings
    }

    override fun loadHumansKeep(): HumansKeep = humansKeep
    override fun saveHumansKeep(keep: HumansKeep) {
        humansKeep = keep
    }
}

/** What the app is built on; iOS and the tests each supply their own. */
class AppDependencies(
    val gateway: BusGateway,
    val credentials: CredentialStore,
    val grants: GrantStore,
    val settings: SettingsStore,
    val appVersion: String,
    /** The #humans cache: a file on iOS ([platformHumansCacheStore]), memory in tests. */
    val humansCache: HumansCacheStore = MemoryHumansCacheStore(),
    val clock: Clock = Clock.System,
    val zone: () -> TimeZone = { TimeZone.currentSystemDefault() },
    val newRequestId: () -> String = { kotlin.uuid.Uuid.random().toString() },
)

sealed interface AppScreen {
    /** Enrol; [canCancel] when it was opened from Settings over a working enrolment. */
    data class Enrol(val canCancel: Boolean) : AppScreen
    data class Main(val destination: Destination) : AppScreen
}

data class AppState(
    val screen: AppScreen = AppScreen.Enrol(canCancel = false),
    val deviceLabel: String? = null,
    val endpoint: String? = null,
    val theme: ThemeSettings = ThemeSettings(),
    val humansKeep: HumansKeep = HumansKeep.DEFAULT,
    /** Why the app came back to Enrol by itself, when it did. */
    val notice: String? = null,
)

/** The models of one enrolled session; they all end together when it does. */
class SessionModels(
    val feed: LiveFeed,
    val status: StatusModel,
    val humans: HumansModel,
    val history: HumansHistory,
    val hosts: HostsModel,
    val monitor: MonitorModel,
    private val session: BusSession,
    private val job: Job,
) {
    fun close() {
        history.close()
        feed.stop()
        hosts.stop()
        job.cancel()
        session.close()
    }
}

/**
 * The app's root: enrolled or not, the open sidebar place, the theme, and sign-out. It owns the
 * session's models and makes new ones when the iPad enrols again.
 */
class AppModel(private val deps: AppDependencies, private val scope: CoroutineScope) {
    val appVersion: String get() = deps.appVersion
    val clock: Clock get() = deps.clock
    fun zone(): TimeZone = deps.zone()

    private val _state = MutableStateFlow(AppState(theme = deps.settings.loadTheme(), humansKeep = deps.settings.loadHumansKeep()))
    val state: StateFlow<AppState> = _state.asStateFlow()
    private val _session = MutableStateFlow<SessionModels?>(null)
    val session: StateFlow<SessionModels?> = _session.asStateFlow()

    val enrol = EnrolModel(
        gateway = deps.gateway,
        credentials = deps.credentials,
        grants = deps.grants,
        scope = scope,
        parser = EnrollmentPayloadParser(deps.clock),
        onEnrolled = { stored ->
            // A new enrolment starts with no #humans cache, even on the same bus.
            closeSession()
            clearHumansCache()
            open(stored)
        },
    )

    init {
        val stored = runCatching { deps.credentials.load() }.getOrNull()
        if (stored != null) open(stored)
    }

    fun navigate(destination: Destination) {
        if (_session.value == null) return
        _state.update { it.copy(screen = AppScreen.Main(destination), notice = null) }
    }

    /** Opens Enrol from Settings; the current enrolment stays until a new one succeeds. */
    fun enrolAgain() {
        enrol.reset()
        _state.update { it.copy(screen = AppScreen.Enrol(canCancel = _session.value != null)) }
    }

    fun cancelEnrol() {
        if (_session.value == null) return
        enrol.reset()
        _state.update { it.copy(screen = AppScreen.Main(Destination.SETTINGS)) }
    }

    /** Forgets this iPad's enrolment and write grant (the Keychain) and its #humans cache, and returns to Enrol. */
    fun signOut() {
        closeSession()
        clearHumansCache()
        deps.credentials.clear()
        deps.grants.clear()
        enrol.reset()
        _state.update {
            it.copy(screen = AppScreen.Enrol(canCancel = false), deviceLabel = null, endpoint = null, notice = null)
        }
    }

    fun selectTheme(palette: ThemePalette) = saveTheme(_state.value.theme.select(palette))

    fun selectMode(mode: ThemeMode) = saveTheme(_state.value.theme.copy(mode = mode))

    /** How many days of #humans to keep; a shorter period trims the cache at once. */
    fun selectHumansKeep(keep: HumansKeep) {
        deps.settings.saveHumansKeep(keep)
        _state.update { it.copy(humansKeep = keep) }
        _session.value?.history?.setKeep(keep)
    }

    private fun saveTheme(theme: ThemeSettings) {
        deps.settings.saveTheme(theme)
        _state.update { it.copy(theme = theme) }
    }

    private fun open(stored: StoredSession) {
        closeSession()
        val job = SupervisorJob(scope.coroutineContext[Job])
        val sessionScope = CoroutineScope(scope.coroutineContext + job)
        val session = deps.gateway.open(stored)
        val ended: (String) -> Unit = { detail -> scope.launch { credentialEnded(detail) } }
        val feed = LiveFeed(session, sessionScope, ended)
        val history = HumansHistory(
            session, deps.humansCache, HumansHistoryLogic.key(stored), deps.clock, sessionScope, _state.value.humansKeep,
        )
        val models = SessionModels(
            feed = feed,
            status = StatusModel(session, feed, sessionScope, deps.clock, deps.zone, ended),
            humans = HumansModel(session, feed, history, deps.grants, sessionScope, deps.clock, deps.newRequestId),
            history = history,
            hosts = HostsModel(session, sessionScope, deps.zone, ended),
            monitor = MonitorModel(feed, sessionScope, deps.clock),
            session = session,
            job = job,
        )
        _session.value = models
        _state.update {
            it.copy(
                screen = AppScreen.Main(Destination.MONITOR),
                deviceLabel = stored.deviceLabel,
                endpoint = stored.endpoint,
                notice = null,
            )
        }
        feed.start()
        history.follow(feed.state)
        history.refresh()
        models.status.refresh()
        models.hosts.start()
    }

    private fun credentialEnded(detail: String) {
        if (_session.value == null) return
        closeSession()
        clearHumansCache()
        deps.credentials.clear()
        deps.grants.clear()
        enrol.reset()
        _state.update {
            it.copy(screen = AppScreen.Enrol(canCancel = false), deviceLabel = null, endpoint = null, notice = detail)
        }
    }

    private fun clearHumansCache() {
        runCatching { deps.humansCache.clear() }
    }

    private fun closeSession() {
        _session.value?.close()
        _session.value = null
    }

    fun close() {
        closeSession()
        scope.cancel()
    }
}
