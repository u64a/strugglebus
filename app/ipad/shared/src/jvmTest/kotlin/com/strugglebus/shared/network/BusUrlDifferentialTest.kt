package com.strugglebus.shared.network

import com.strugglebus.shared.enrollment.BusEndpoint
import io.ktor.http.Url
import java.net.URI
import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlin.test.fail
import okhttp3.HttpUrl.Companion.toHttpUrl

/**
 * BusUrl against OkHttp's HttpUrl, built as the Android app builds its requests:
 * `endpoint.toHttpUrl().newBuilder().addPathSegments(path)` then `addQueryParameter`. Endpoints
 * go through the port's enrollment rules ([BusEndpoint]) first; every endpoint they accept must be
 * one Android's java.net.URI checks accept too, and must give the one stored host to every reader:
 * java.net.URI, OkHttp and Ktor, on the raw endpoint and on the stored one.
 */
class BusUrlDifferentialTest {
    private val paths = listOf(
        "api/mobile/enrollments/redeem", "api/mobile/snapshot", "api/mobile/search", "api/mobile/stream",
        "api/mobile/hosts", "api/mobile/admin/workers",
    )

    // The Android EnrollmentPayloadParser.validateEndpoint: does it accept the endpoint?
    private fun androidAccepts(rawEndpoint: String): Boolean {
        if (rawEndpoint != rawEndpoint.trim()) return false
        val uri = runCatching { URI(rawEndpoint) }.getOrNull() ?: return false
        if (!uri.scheme.equals("https", ignoreCase = true)) return false
        if (uri.host.isNullOrBlank() || uri.userInfo != null) return false
        if (uri.query != null || uri.fragment != null) return false
        return uri.path.isNullOrEmpty() || uri.path == "/"
    }

    private class Enrolled(val endpoint: String, val host: String)

    /** The port's enrollment of [rawEndpoint], checked against every other reader, or null where it refuses. */
    private fun enrolled(rawEndpoint: String): Enrolled? {
        val accepted = runCatching { BusEndpoint.of(rawEndpoint) }.getOrNull() ?: return null
        assertTrue(androidAccepts(rawEndpoint), "<$rawEndpoint> is accepted here but refused on Android")
        val host = accepted.host
        fun normal(value: String?) = value?.lowercase()?.removeSuffix(".")
        assertEquals(host, normal(URI(rawEndpoint).host), "java.net.URI's host for <$rawEndpoint>")
        assertEquals(host, normal(rawEndpoint.toHttpUrl().host), "OkHttp's host for <$rawEndpoint>")
        assertEquals(host, URI(accepted.endpoint).host, "java.net.URI's host for the stored <${accepted.endpoint}>")
        assertEquals(host, accepted.endpoint.toHttpUrl().host, "OkHttp's host for the stored <${accepted.endpoint}>")
        assertEquals(host, Url(accepted.endpoint).host, "Ktor's host for the stored <${accepted.endpoint}>")
        assertEquals(rawEndpoint.toHttpUrl().port, accepted.endpoint.toHttpUrl().port, "port of <$rawEndpoint>")
        return Enrolled(accepted.endpoint, host)
    }

    private fun okhttp(endpoint: String, path: String, query: List<Pair<String, String>>): String = try {
        val builder = endpoint.toHttpUrl().newBuilder().addPathSegments(path).build().newBuilder()
        query.forEach { (name, value) -> builder.addQueryParameter(name, value) }
        "ok " + builder.build().toString()
    } catch (e: IllegalArgumentException) {
        "fail"
    }

    private fun port(endpoint: Enrolled, path: String, query: List<Pair<String, String>>): String = try {
        val url = BusUrl.of(endpoint.endpoint, endpoint.host, path)
        query.forEach { (name, value) -> url.addQueryParameter(name, value) }
        "ok $url"
    } catch (e: IllegalArgumentException) {
        "fail"
    }

    private class Case(val endpoint: Enrolled, val path: String, val query: List<Pair<String, String>>)

    private fun check(cases: List<Case>) {
        val mismatches = cases.mapNotNull { case ->
            val expected = okhttp(case.endpoint.endpoint, case.path, case.query)
            val actual = runCatching { port(case.endpoint, case.path, case.query) }.getOrElse { "threw $it" }
            if (expected == actual) null else "<${case.endpoint.endpoint}> ${case.path} ${case.query}\n  okhttp: $expected\n  port:   $actual"
        }
        if (mismatches.isNotEmpty()) {
            fail("${mismatches.size} of ${cases.size} URLs differ from OkHttp:\n" + mismatches.take(15).joinToString("\n"))
        }
    }

    private val hosts = listOf(
        "bus.test", "BUS.Test", "Bus.TEST.", "10.0.2.2", "010.0.2.2", "10.0.2.256", "1.2.3", "localhost", "bus",
        "bus..test", ".bus", "-bus.test", "bus-.test", "bus_test", "xn--bcher-kva.example", "XN--BCHER-KVA.example",
        "bus%41.test", "[::1]", "[::]", "[0:0:0:0:0:0:0:1]", "[2001:DB8::1]", "[2001:db8:0:0:1:0:0:1]",
        "[2001:0db8:0000:0000:0000:0000:0002:0001]", "[::ffff:10.0.2.2]", "[::ffff:a00:202]", "[1:2:3:4:5:6:7:8]",
        "[1:2:3:4:5:6:7::]", "[::2:3:4:5:6:7:8]", "[1::8]", "[fe80::1%25eth0]", "[::1.2.3.4]", "[1:0:0:1:0:0:0:1]",
        "a".repeat(63) + ".test", "a".repeat(64) + ".test", "999.1.1.1", "bus.123", "123", "0x7f.1", "b*s", "b!s",
        "bus~test", "bus\$test", "bus=test", "bus'test", "bus(test)", "bus+test", "a.b.c.d.e.f", "1.2.3.4.5",
        "127.1", "2130706433", "bus.test.", "x".repeat(254),
    )
    private val ports = listOf("", ":", ":443", ":8443", ":80", ":0", ":1", ":65535", ":65536", ":08443", ":+443", ":2147483648")
    private val schemes = listOf("https", "HTTPS", "Https")
    private val values = listOf(
        "", "1", "50", "abc", "a b", "a+b", "a%b", "%41", "100%", "\u00e9", "\u20ac", "\uD83D\uDE00", "\uD800", "\uDC00",
        "a\uD800b", "\uDBFF", "x\u0000y", "\t\n\r", "\u007F", "\u0080", "\u00A0", "!\"#$&'()*,/:;<=>?@[\\]^`{|}~",
        "-._", "=&", "naïve query", "\uFEFF", "\u202E", "123456789012345678901234567890",
    )

    @Test
    fun anEndpointWithAPathIsRefused() {
        for (path in listOf("/bus", "/bus/", "//", "/./", "/a/../", "/%41/", "/?x=1", "/#f")) {
            assertNull(enrolled("https://bus.test:8443$path"), path)
        }
    }

    @Test
    fun theOddHostsAndPortsThatAreAcceptedGiveOneHost() {
        val accepted = mutableListOf<String>()
        for (scheme in schemes) for (host in hosts) for (port in ports) for (slash in listOf("", "/")) {
            val raw = "$scheme://$host$port$slash"
            if (enrolled(raw) != null) accepted += raw
        }
        assertTrue("https://bus.test:8443/" in accepted && "HTTPS://BUS.Test" in accepted && "https://10.0.2.2" in accepted)
        assertTrue("https://Bus.TEST.:8443" in accepted, "a trailing dot is dropped, not refused")
        assertTrue(accepted.none { '[' in it || '%' in it || '_' in it || "010." in it }, accepted.toString())
    }

    @Test
    fun enrolledEndpointsBuildTheUrlsOkHttpBuilds() {
        val cases = mutableListOf<Case>()
        for (scheme in schemes) for (host in hosts) for (port in ports) for (slash in listOf("", "/")) {
            val endpoint = enrolled("$scheme://$host$port$slash") ?: continue
            cases += Case(endpoint, paths[cases.size % paths.size], listOf("limit" to "50"))
        }
        check(cases)
    }

    @Test
    fun queryParametersAreEncodedAsOkHttpEncodesThem() {
        val cases = mutableListOf<Case>()
        val bus = enrolled("https://bus.test")!!
        val busPort = enrolled("https://bus.test:8443")!!
        for (name in values) for (value in values) cases += Case(bus, "api/mobile/search", listOf(name to value))
        cases += Case(bus, "api/mobile/snapshot", listOf("limit" to "200", "since" to "17"))
        cases += Case(busPort, "api/mobile/stream", listOf("channel" to "#ops", "since" to "0"))
        check(cases)
    }

    @Test
    fun seededRandomEndpointsAndQueriesMatchOkHttp() {
        val random = Random(8443)
        val hostChars = "abcxyzABC0189-._%[]:*!~"
        val cases = mutableListOf<Case>()
        var tried = 0
        while (cases.size < 6_000 && tried < 200_000) {
            tried++
            val host = when (random.nextInt(3)) {
                0 -> hosts.random(random)
                1 -> buildString { repeat(random.nextInt(1, 12)) { append(hostChars[random.nextInt(hostChars.length)]) } }
                else -> (1..random.nextInt(1, 6)).joinToString(".") { random.nextInt(0, 300).toString() }
            }
            val raw = "${schemes.random(random)}://$host${ports.random(random)}${if (random.nextBoolean()) "/" else ""}"
            val endpoint = enrolled(raw) ?: continue
            val query = List(random.nextInt(0, 4)) {
                val name = listOf("limit", "query", "since", "channel").random(random)
                val value = buildString {
                    repeat(random.nextInt(0, 10)) {
                        when (random.nextInt(4)) {
                            0 -> appendCodePoint(random.nextInt(0, Character.MAX_CODE_POINT + 1))
                            1 -> append(random.nextInt(0, 0x10000).toChar())
                            2 -> append(random.nextInt(0x20, 0x7F).toChar())
                            else -> append(values.random(random))
                        }
                    }
                }
                name to value
            }
            cases += Case(endpoint, paths.random(random), query)
        }
        check(cases)
    }
}
