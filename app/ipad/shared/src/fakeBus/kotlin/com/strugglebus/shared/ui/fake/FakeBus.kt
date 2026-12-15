package com.strugglebus.shared.ui.fake

// THE FAKE BUS, for the UI tests' screenshots only. This source set goes into the iOS app only when
// Gradle runs with -PstrugglebusFakeBus=true (the ipad workflow's build-for-testing step), and that
// build refuses a Release configuration (shared/build.gradle.kts). A release build has no copy of it.

import androidx.compose.foundation.layout.Box
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Modifier
import com.strugglebus.shared.CredentialStore
import com.strugglebus.shared.PinnedClientFactory
import com.strugglebus.shared.StoredSession
import com.strugglebus.shared.sha256
import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.ui.AppDependencies
import com.strugglebus.shared.ui.HumansCache
import com.strugglebus.shared.ui.HumansHistoryLogic
import com.strugglebus.shared.ui.HumansKeep
import com.strugglebus.shared.ui.MemoryHumansCacheStore
import com.strugglebus.shared.ui.MemorySettingsStore
import com.strugglebus.shared.ui.ThemeSettings
import com.strugglebus.shared.ui.QrScanner
import com.strugglebus.shared.GrantStore
import com.strugglebus.shared.network.MobileApi
import com.strugglebus.shared.ui.MobileBusGateway
import com.strugglebus.shared.StoredGrant
import io.ktor.client.HttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.MockRequestHandleScope
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.client.request.HttpResponseData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.content.ByteArrayContent
import io.ktor.http.content.TextContent
import io.ktor.http.headersOf
import io.ktor.utils.io.ByteChannel
import kotlinx.io.IOException
import kotlin.io.encoding.Base64
import kotlin.time.Clock
import kotlin.time.Duration
import kotlin.time.Duration.Companion.hours
import kotlin.time.Duration.Companion.minutes
import kotlin.time.Instant

/**
 * A bus that answers from fixtures, through the app's real [MobileBusGateway] and [MobileApi] on a Ktor [MockEngine],
 * so the screenshots show what the real calls parse. It holds nothing secret: every token, credential
 * and grant in it is a made-up placeholder, and it never touches the network or the Keychain.
 *
 * [offline] is an iPad enrolled before, with #humans cached two hours ago, that cannot reach the bus now:
 * every request fails as an unreachable network would.
 */
class FakeBus(private val clock: Clock = Clock.System, private val offline: Boolean = false) {
    private var sequence = 0L
    private val posted = mutableListOf<Fixture>()

    val scanner: QrScanner = object : QrScanner {
        override val isAvailable = true

        @Composable
        override fun Viewfinder(onCode: (String) -> Unit, onError: (String) -> Unit, modifier: Modifier) {
            Box(modifier) { Text("Fake camera") }
            LaunchedEffect(Unit) { onCode(payload()) }
        }
    }

    fun dependencies(appVersion: String, theme: ThemeSettings = ThemeSettings()): AppDependencies = AppDependencies(
        gateway = MobileBusGateway(
            MobileApi(
                PinnedClientFactory { _, _ ->
                    HttpClient(MockEngine { if (offline) throw IOException("The fake bus is offline.") else answer(it) })
                },
                clock,
            ),
        ),
        credentials = MemoryCredentials(if (offline) enrolled() else null),
        grants = MemoryGrants(),
        settings = MemorySettingsStore(theme),
        appVersion = "$appVersion (fake bus)",
        clock = clock,
        humansCache = MemoryHumansCacheStore(if (offline) cachedHumans() else null),
    )

    private fun enrolled() = StoredSession(ENDPOINT, "bus.example.test", "fake-credential", CA_DER, DEVICE_LABEL, deviceId = DEVICE_ID)

    /** The #humans the offline iPad kept, as the app writes its cache. */
    private fun cachedHumans(): String {
        val humans = fixtures().filter { it.channel == "humans" }.map {
            BusMessage(it.seq, "m-${it.seq}", it.channel, "id-${it.agent}", it.agent, it.body.replace("\\n", "\n"), it.kind, it.replyTo, it.createdAt.toString())
        }
        val enrolment = HumansHistoryLogic.key(enrolled())
        return HumansHistoryLogic.encode(
            HumansCache(enrolment, at(2.hours), HumansKeep.DEFAULT.days, humans.maxOf(BusMessage::sequence), humans),
        )
    }

    /** The QR code's text, as the bus's enrolment page would show it. */
    fun payload(): String =
        """{"version":1,"base_url":"$ENDPOINT","ca_der":"${Base64.Default.encode(CA_DER)}",""" +
            """"ca_sha256":"${sha256(CA_DER).joinToString("") { (it.toInt() and 0xff).toString(16).padStart(2, '0') }}",""" +
            """"device_label":"$DEVICE_LABEL","enrollment":"sbme1_fake-enrolment-token",""" +
            """"expires_at":"${clock.now() + 4.minutes}"}"""

    private fun MockRequestHandleScope.answer(request: HttpRequestData): HttpResponseData {
        val path = request.url.encodedPath.removePrefix("/")
        return when {
            request.method == HttpMethod.Post && path == "api/mobile/enrollments/redeem" -> json(
                """{"device_id":"device-fake","device_label":"$DEVICE_LABEL","credential_id":"cred-fake",""" +
                    """"credential_secret":"fake-credential","guidance":"Keep this secret."}""",
                HttpStatusCode.Created,
            )
            path == "api/mobile/status" -> json("""{"api_version":1,"server_time":"${clock.now()}","state":"available"}""")
            path == "api/mobile/admin/bus-status" -> json(busStatus())
            path == "api/mobile/snapshot" -> {
                val channel = request.url.parameters["channel"]
                val before = request.url.parameters["before"]?.toLongOrNull()
                val limit = request.url.parameters["limit"]?.toIntOrNull() ?: Int.MAX_VALUE
                val page = messages()
                    .filter { (channel == null || it.channel == channel) && (before == null || it.seq < before) }
                    .takeLast(limit)
                json("[" + page.joinToString(",") { it.json } + "]")
            }
            path == "api/mobile/channels" -> json(
                """[{"id":"ch-1","name":"humans","purpose":"Talk to the operator","created_at":"${at(720.hours)}","created_by":null},""" +
                    """{"id":"ch-2","name":"general","purpose":"Everything else","created_at":"${at(720.hours)}","created_by":null}]""",
            )
            path == "api/mobile/agents" -> json("[" + AGENTS.joinToString(",") { agent(it.first, it.second) } + "]")
            path == "api/mobile/hosts/status" -> json(hosts())
            HISTORY_PATH.matches(path) -> {
                val agentId = HISTORY_PATH.find(path)!!.groupValues[1]
                val since = request.url.parameters["since"]?.let(Instant::parse)
                history(agentId, since)?.let { json(it) }
                    ?: json("""{"detail":"not a worker host"}""", HttpStatusCode.NotFound)
            }
            path == "api/mobile/stream" -> respond(
                ByteChannel(),
                HttpStatusCode.OK,
                headersOf(HttpHeaders.ContentType, "text/event-stream"),
            )
            request.method == HttpMethod.Post && path == "api/mobile/grants" -> json(
                """{"device_id":"device-fake","grant_secret":"fake-grant","guidance":"Keep this secret."}""",
                HttpStatusCode.Created,
            )
            request.method == HttpMethod.Post && path == "api/mobile/humans/messages" -> {
                val body = when (val content = request.body) {
                    is TextContent -> content.text
                    is ByteArrayContent -> content.bytes().decodeToString()
                    else -> ""
                }
                val text = Regex("\"body\":\"((?:[^\"\\\\]|\\\\.)*)\"").find(body)?.groupValues?.get(1).orEmpty()
                val reply = Regex("\"reply_to\":(\\d+)").find(body)?.groupValues?.get(1)
                val message = Fixture(100 + ++sequence, "humans", "human:operator", text, "chat", reply?.toLong(), Duration.ZERO)
                posted += message
                json(message.json, HttpStatusCode.Created)
            }
            else -> json("""{"detail":"The fake bus has no ${request.method.value} ${request.url}."}""", HttpStatusCode.NotFound)
        }
    }

    private fun MockRequestHandleScope.json(body: String, status: HttpStatusCode = HttpStatusCode.OK) =
        respond(body, status, headersOf(HttpHeaders.ContentType, "application/json"))

    private fun at(ago: Duration): Instant = clock.now() - ago

    // Bodies are JSON string contents: "\\n" is a line break on the wire. The chat screenshots need a day
    // separator, a reply, a run from one sender, a code block, lists and a bold line, the last few near the bottom.
    private fun messages(): List<Fixture> = fixtures() + posted

    private fun fixtures(): List<Fixture> = listOf(
        message(1, "humans", "bus-dev", "Nightly: every check green, nothing waiting on you.", "status", null, 26.hours),
        message(2, "general", "busdev-app1", "Shared module: MobileApi and the SSE parser are in; tests green on jvm.", "chat", null, 3.hours),
        message(3, "humans", "bus-dev", "@chris B-144 is moving: the iPad shell is up and the screens are in review. Anything you want first?", "question", null, 2.hours),
        message(4, "humans", "human:operator", "Humans and Status first, please. I'll mostly read.", "answer", 3, 110.minutes),
        message(5, "general", "busdev-app2", "macOS CI: build-for-testing green on the iPad Pro 11-inch simulator.", "chat", null, 90.minutes),
        message(6, "humans", "busdev-app4", "Screens are up for review. The screenshots are in the PR.", "chat", null, 40.minutes),
        message(
            7, "humans", "busdev-app4",
            "The chat stays pinned to the newest with one line:\\n```kotlin\\npinned = !list.canScrollForward\\n```\\nand `ChatLogic` has its tests.",
            "chat", null, 38.minutes,
        ),
        message(8, "humans", "u64-security", "Reading the grant flow now; the password is never kept, right?", "question", null, 25.minutes),
        message(
            9, "humans", "busdev-app4",
            "@u64-security **Right:** it goes to the bus once and is dropped. Only the grant is kept, in the *Keychain*.",
            "answer", 8, 20.minutes,
        ),
        message(
            10, "humans", "bus-dev",
            "**Morning summary**\\n- iPad 1.0.3 is on TestFlight\\n- Windows 1.7.33 shipped\\n  - two fixes for the tray\\n" +
                "1. read the notes\\n2. reply here with anything that looks off",
            "status", null, 12.minutes,
        ),
        message(11, "general", "host-devbox2", "Weekly engine window at 02:00 went fine; no engines updated.", "chat", null, 10.minutes),
    )

    private fun message(seq: Long, channel: String, agent: String, body: String, kind: String, replyTo: Long?, ago: Duration) =
        Fixture(seq, channel, agent, body, kind, replyTo, ago)

    /** A message on the bus; [body] is JSON string contents. */
    private inner class Fixture(
        val seq: Long,
        val channel: String,
        val agent: String,
        val body: String,
        val kind: String,
        val replyTo: Long?,
        ago: Duration,
    ) {
        val createdAt: Instant = at(ago)
        val json: String
            get() = """{"seq":$seq,"id":"m-$seq","channel":"$channel","agent_id":"id-$agent","agent_name":"$agent",""" +
                """"body":"$body","kind":"$kind","reply_to":${replyTo ?: "null"},"metadata":{},"created_at":"$createdAt"}"""
    }

    private fun agent(name: String, seen: Duration?) =
        """{"id":"id-$name","name":"$name","description":"","host":"devbox2","created_at":"${at(720.hours)}",""" +
            """"last_seen_at":${seen?.let { "\"${at(it)}\"" } ?: "null"},"credential_epoch":1}"""

    private fun busStatus() =
        """{"version":"0.2.95","release_id":"0.2.95","started_at":"${at(26.hours)}","schema":31,"access":"available",""" +
            """"updates":{"automatic":true,"state":"idle","last_check_at":"${at(5.hours)}","last_check_result":"up-to-date",""" +
            """"available_version":null,"operation":null,"window":{"days":["daily"],"start":"02:00","timezone":"Australia/Brisbane"}},""" +
            """"updates_unavailable":null}"""

    /** Three hosts for the Hosts screenshots: one running three workers, one paused with an update ready, one silent with a problem. */
    private fun hosts() =
        """{"now":"${clock.now()}","hosts":[""" +
            host(
                "devbox2", "online", max = 4, version = "2026.12.11", seen = 1.minutes,
                running = listOf(
                    worker("w01", "busdev-app1", "copilot", "claude-opus", 23),
                    worker("w02", "busdev-app2", "copilot", "gpt-6-sol", 41),
                    worker("w03", "busdev-app3", "claude", "claude-sonnet", 7),
                ),
                engines = listOf(engine("copilot", "1.0.124", true), engine("claude", "2.1.3", true)),
                ramFree = 88.0, diskFree = 1712.0, cpu = 64.0, commit = 35.0,
                tasks = """{"finished":12,"failed":1}""",
            ) + "," +
            host(
                "buildbox", "paused", max = 2, version = "2026.12.04", seen = 1.minutes,
                engines = listOf(engine("copilot", "1.0.122", true), engine("codex", "0.80.0", true)),
                heldClones = 1, update = """{"version":"2026.12.11","when":"03:00"}""",
                ramFree = 21.0, diskFree = 340.8, cpu = 3.0, commit = 22.0,
            ) + "," +
            host(
                "labbox", "online", max = 2, version = "2026.12.04", seen = 3.hours,
                running = listOf(worker("w01", "lab-worker", "claude", "claude-opus", 95)),
                engines = listOf(engine("claude", "2.1.1", false)),
                outbox = 2, problem = "Disk nearly full: 2.1 GB free on C:",
                ramFree = 4.2, diskFree = 2.1, cpu = 91.0, commit = 87.0,
            ) +
            "]}"

    /**
     * Twelve hours of five-minute samples for each fake host, made up but steady from run to run: devbox2 busy through
     * the day with a gap in its machine figures, buildbox idle since it was paused, and labbox silent for three hours.
     */
    private fun history(agentId: String, since: Instant?): String? {
        val (max, silentFor) = when (agentId) {
            "id-host-devbox2" -> 4 to Duration.ZERO
            "id-host-buildbox" -> 2 to Duration.ZERO
            "id-host-labbox" -> 2 to 3.hours
            else -> return null
        }
        val shape = listOf(1, 2, 2, 3, 4, 3, 3, 2, 1, 1, 2, 3)
        val samples = (0 until 144).mapNotNull { step ->
            val ago = 5.minutes * (143 - step)
            val at = at(ago)
            if (ago < silentFor || (since != null && at <= since)) return@mapNotNull null
            val busy = when (agentId) {
                "id-host-buildbox" -> if (step > 100) 0 else shape[(step / 12) % 12] % 3
                else -> shape[(step / 12) % 12].coerceAtMost(max)
            }
            val gap = agentId == "id-host-devbox2" && step in 60..65
            val cpu = if (gap) "null" else "${20 + (step * 7) % 30 + busy * 10}"
            val commit = if (gap) "null" else "${25 + busy * 6 + step % 8}"
            """{"received_at":"$at","state":"online","workers":{"busy":$busy,"max":$max},""" +
                """"machine":{"cpu_pct":$cpu,"commit_pct":$commit,"ram_free_gb":20.0,"disk_free_gb":100.0},""" +
                """"outbox":0,"held_clones":0,"tasks":{}}"""
        }
        return """{"now":"${clock.now()}","agent_id":"$agentId","samples":[${samples.joinToString(",")}]}"""
    }

    /** A running row as the bus gives a device from 0.2.92 (B-149a): the worker's name, but never its task or start. */
    private fun worker(slot: String, name: String, engine: String, model: String, minutes: Int) =
        """{"slot":"$slot","worker":"$name","engine":"$engine","model":"$model","minutes":$minutes}"""

    private fun engine(name: String, version: String, signedIn: Boolean) =
        """{"name":"$name","version":"$version","signed_in":$signedIn}"""

    private fun host(
        name: String,
        state: String,
        max: Int,
        version: String,
        seen: Duration,
        running: List<String> = emptyList(),
        engines: List<String>,
        heldClones: Int = 0,
        outbox: Int = 0,
        update: String = "null",
        problem: String? = null,
        ramFree: Double,
        diskFree: Double,
        cpu: Double,
        commit: Double,
        tasks: String = """{}""",
    ): String =
        """{"agent_id":"id-host-$name","agent":"host-$name","received_at":"${at(seen)}","snapshot":{""" +
            """"host":"$name","version":"$version","state":"$state","model":"claude-opus",""" +
            """"engines":[${engines.joinToString(",")}],""" +
            """"workers":{"busy":${running.size},"max":$max,"running":[${running.joinToString(",")}]},""" +
            """"held_clones":$heldClones,"outbox":$outbox,"update":$update,"tasks":$tasks,""" +
            (problem?.let { """"problem":{"code":"disk-low","text":"$it"},""" } ?: "") +
            """"bus":{"state":"ok"},"release":{"source":"fleet"},""" +
            """"machine":{"cpu_pct":$cpu,"ram_free_gb":$ramFree,"disk_free_gb":$diskFree,"commit_pct":$commit}}}"""

    private class MemoryCredentials(private var session: StoredSession?) : CredentialStore {
        override fun save(session: StoredSession) { this.session = session }
        override fun load(): StoredSession? = session
        override fun clear() { session = null }
    }

    private class MemoryGrants : GrantStore {
        private var grant: StoredGrant? = null
        override fun save(grant: StoredGrant) { this.grant = grant }
        override fun load(): StoredGrant? = grant
        override fun clear() { grant = null }
    }

    companion object {
        const val ENDPOINT = "https://bus.example.test"
        const val DEVICE_LABEL = "chris-ipad"
        const val DEVICE_ID = "device-fake"
        private val HISTORY_PATH = Regex("api/mobile/hosts/([A-Za-z0-9_-]+)/status/history")

        /** Placeholder bytes, not a certificate: the mock engine pins nothing. */
        private val CA_DER = "strugglebus fake bus, not a certificate".encodeToByteArray()

        private val AGENTS = listOf(
            "bus-dev" to 2.minutes,
            "busdev-app1" to 5.minutes,
            "busdev-app2" to 8.minutes,
            "busdev-app4" to 1.minutes,
            "u64-security" to 20.minutes,
            "host-devbox2" to 1.minutes,
            "old-worker" to null,
        )
    }
}
