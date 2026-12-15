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
import com.strugglebus.shared.ui.AppDependencies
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
 */
class FakeBus(private val clock: Clock = Clock.System) {
    private var sequence = 0L
    private val posted = mutableListOf<String>()

    val scanner: QrScanner = object : QrScanner {
        override val isAvailable = true

        @Composable
        override fun Viewfinder(onCode: (String) -> Unit, onError: (String) -> Unit, modifier: Modifier) {
            Box(modifier) { Text("Fake camera") }
            LaunchedEffect(Unit) { onCode(payload()) }
        }
    }

    fun dependencies(appVersion: String, theme: ThemeSettings = ThemeSettings()): AppDependencies = AppDependencies(
        gateway = MobileBusGateway(MobileApi(PinnedClientFactory { _, _ -> HttpClient(MockEngine { answer(it) }) }, clock)),
        credentials = MemoryCredentials(),
        grants = MemoryGrants(),
        settings = MemorySettingsStore(theme),
        appVersion = "$appVersion (fake bus)",
        clock = clock,
    )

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
            path == "api/mobile/snapshot" -> json("[" + messages().joinToString(",") + "]")
            path == "api/mobile/channels" -> json(
                """[{"id":"ch-1","name":"humans","purpose":"Talk to the operator","created_at":"${at(720.hours)}","created_by":null},""" +
                    """{"id":"ch-2","name":"general","purpose":"Everything else","created_at":"${at(720.hours)}","created_by":null}]""",
            )
            path == "api/mobile/agents" -> json("[" + AGENTS.joinToString(",") { agent(it.first, it.second) } + "]")
            path == "api/mobile/hosts/status" -> json(hosts())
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
                val message = message(100 + ++sequence, "humans", "human:operator", text, "chat", reply?.toLong(), Duration.ZERO)
                posted += message
                json(message, HttpStatusCode.Created)
            }
            else -> json("""{"detail":"The fake bus has no ${request.method.value} ${request.url}."}""", HttpStatusCode.NotFound)
        }
    }

    private fun MockRequestHandleScope.json(body: String, status: HttpStatusCode = HttpStatusCode.OK) =
        respond(body, status, headersOf(HttpHeaders.ContentType, "application/json"))

    private fun at(ago: Duration): Instant = clock.now() - ago

    // Bodies are JSON string contents: "\\n" is a line break on the wire. The chat screenshots need a day
    // separator, a reply, a run from one sender, a code block, lists and a bold line, the last few near the bottom.
    private fun messages(): List<String> = listOf(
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
    ) + posted

    private fun message(seq: Long, channel: String, agent: String, body: String, kind: String, replyTo: Long?, ago: Duration) =
        """{"seq":$seq,"id":"m-$seq","channel":"$channel","agent_id":"id-$agent","agent_name":"$agent",""" +
            """"body":"$body","kind":"$kind","reply_to":${replyTo ?: "null"},"metadata":{},"created_at":"${at(ago)}"}"""

    private fun agent(name: String, seen: Duration?) =
        """{"id":"id-$name","name":"$name","description":"","host":"devbox2","created_at":"${at(720.hours)}",""" +
            """"last_seen_at":${seen?.let { "\"${at(it)}\"" } ?: "null"},"credential_epoch":1}"""

    private fun busStatus() =
        """{"version":"0.2.95","release_id":"0.2.95","started_at":"${at(26.hours)}","schema":31,"access":"available",""" +
            """"updates":{"automatic":true,"state":"idle","last_check_at":"${at(5.hours)}","last_check_result":"up-to-date",""" +
            """"available_version":null,"operation":null,"window":{"days":["daily"],"start":"02:00","timezone":"Australia/Brisbane"}},""" +
            """"updates_unavailable":null}"""

    private fun hosts() =
        """{"now":"${clock.now()}","hosts":[""" +
            host("id-host-devbox2", "host-devbox2", "devbox2", "online", 3, 4, "2026.12.11") + "," +
            host("id-host-buildbox", "host-buildbox", "buildbox", "paused", 0, 2, "2026.12.04") +
            "]}"

    private fun host(id: String, agent: String, name: String, state: String, busy: Int, max: Int, version: String): String {
        val running = (1..busy).joinToString(",") {
            """{"slot":"busdev-app$it","engine":"copilot","model":"claude-opus","minutes":${it * 12}}"""
        }
        return """{"agent_id":"$id","agent":"$agent","received_at":"${at(1.minutes)}","snapshot":{""" +
            """"host":"$name","version":"$version","state":"$state","model":"claude-opus",""" +
            """"engines":[{"name":"copilot","version":"1.0.124","signed_in":true},{"name":"codex","version":"0.80.0","signed_in":true}],""" +
            """"workers":{"busy":$busy,"max":$max,"running":[$running]},"held_clones":${busy + 1},"outbox":0,""" +
            """"bus":{"state":"up"},"release":{"source":"fleet"},"machine":{"ram_free_gb":${if (busy > 0) 9.5 else 21.0},"disk_free_gb":112.4}}}"""
    }

    private class MemoryCredentials : CredentialStore {
        private var session: StoredSession? = null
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
