package com.strugglebus.shared.enrollment

import java.net.URI
import java.net.URISyntaxException
import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.fail

/**
 * JavaUri against `java.net.URI(String)`, which the Android enrollment parser checks the endpoint
 * with: the same scheme, user info, host, port, path, query and fragment, or the same refusal.
 */
class JavaUriDifferentialTest {
    private fun jdk(input: String): String = try {
        val uri = URI(input)
        "ok scheme=${uri.scheme} userInfo=${uri.userInfo} host=${uri.host} port=${uri.port} path=${uri.path} " +
            "query=${uri.query} fragment=${uri.fragment}"
    } catch (e: URISyntaxException) {
        "fail ${e.reason} @${e.index}: ${e.message}"
    }

    private fun port(input: String): String = try {
        val uri = JavaUri.parse(input)
        "ok scheme=${uri.scheme} userInfo=${uri.userInfo} host=${uri.host} port=${uri.port} path=${uri.path} " +
            "query=${uri.query} fragment=${uri.fragment}"
    } catch (e: UriSyntaxException) {
        "fail ${e.reason} @${e.index}: ${e.message}"
    }

    private fun check(inputs: List<String>) {
        val mismatches = inputs.mapNotNull { input ->
            val expected = runCatching { jdk(input) }.getOrElse { "threw ${it::class.simpleName}" }
            val actual = runCatching { port(input) }.getOrElse { "threw ${it::class.simpleName}" }
            if (expected == actual) null else "<$input>\n  jdk:  $expected\n  port: $actual"
        }
        if (mismatches.isNotEmpty()) {
            fail("${mismatches.size} of ${inputs.size} inputs differ from java.net.URI:\n" + mismatches.take(15).joinToString("\n"))
        }
    }

    private val schemes = listOf("https", "HTTPS", "Https", "http", "h-t+t.p", "1https", "-x", "", "ht tp", "https:", "é")
    private val separators = listOf("://", ":", ":/", ":///", "//", ":////", "")
    private val userInfos = listOf("", "user@", "user:pass@", "@", "u%20s@", "u%2@", "u s@", "ü@", "a@b@", "[x]@", "u;x@")
    private val hosts = listOf(
        "bus.test", "BUS.Test", "10.0.2.2", "10.0.2.256", "1.2.3", "1.2.3.4.5", "010.0.0.1", "localhost", "bus", "bus.",
        "bus..test", ".bus", "-bus.test", "bus-.test", "b-us.test", "bus_test", "bus.test1", "bus.1test", "bus.123",
        "xn--bcher-kva.example", "bücher.example", "bus%41.test", "bus test", "", "[::1]", "[::]", "[fe80::1%25eth0]",
        "[fe80::1%eth0]", "[2001:db8::1]", "[2001:db8:0:0:0:0:2:1]", "[::ffff:10.0.2.2]", "[::1", "::1]", "[:::1]",
        "[1:2:3:4:5:6:7:8:9]", "[g::1]", "[1::2::3]", "[::1.2.3.4]", "[::1.2.3]", "a".repeat(64) + ".test",
        "a".repeat(63) + ".test", "999.1.1.1", "1.1.1.01", "bus.test\u0000", "bus\u00a0test", "bus,test", "bus;x", "b*s",
    )
    private val ports = listOf("", ":", ":443", ":8443", ":0", ":65535", ":65536", ":99999", ":2147483648", ":x", ":-1", ":4 43", "::443", ":+1")
    private val paths = listOf("", "/", "//", "/api", "/a%20b", "/a%2", "/%zz", "/ä", "/a b", "/a/../b", "/;x", "/a:b", "/\\", "/%E2%82%AC", "/%FF")
    private val suffixes = listOf("", "?", "?x=1", "?x=%20", "?x y", "#", "#top", "#a#b", "?x#y", "#%41", "?%", "?\u00e9", "#\uD83D\uDE00")

    @Test
    fun edgeCasesParseAsTheJdkDoes() {
        val inputs = mutableListOf(
            "", " ", "https://bus.test", "https://bus.test/", "https://bus.test ", " https://bus.test", "https://bus test",
            "https:///", "https://", "https:", "https://user@bus.test", "https://bus.test?x=1", "https://bus.test#top",
            "https://bus.test/api", "http://bus.test", "https://10.0.2.2:8443", "mailto:a@b", "urn:x:y", "/relative",
            "relative", "?q", "#f", "https://[::1]:8443/", "https://[fe80::1%25eth0]", "https://bus.test:/",
            "https://bus.test:99999", "HTTPS://BUS.TEST", "https://bus.test/%", "https://bus.test%",
            "https://bus.test\\", "https:\\\\bus.test", "https://bus.test\t", "https://b\u00fcs.test", "https://bus.test/\u00e9",
            "https://:443", "https://@bus.test", "https://bus.test@", "https://a:b:c@bus.test", "https://bus.test:443:443",
            "https://[]", "https://[v1.x]", "x:", ":x", "1:x", "a+b.c-d:x", "https://bus.test/?#",
        )
        for (scheme in schemes) for (separator in separators) inputs += "$scheme${separator}bus.test"
        for (userInfo in userInfos) for (host in hosts) inputs += "https://$userInfo$host"
        for (host in hosts) for (port in ports) inputs += "https://$host$port"
        for (path in paths) for (suffix in suffixes) inputs += "https://bus.test$path$suffix"
        check(inputs)
    }

    @Test
    fun seededRandomInputsParseAsTheJdkDoes() {
        val random = Random(4096)
        val inputs = mutableListOf<String>()
        val noise = "aZ09-._~!$&'()*+,;=:@/?#[]% \"<>\\^`{|}\u00e9\u0000\u00a0\u2028\uD800\uD83D\uDE00"
        repeat(12_000) {
            val parts = buildString {
                append(schemes.random(random))
                append(separators.random(random))
                append(userInfos.random(random))
                append(hosts.random(random))
                append(ports.random(random))
                append(paths.random(random))
                append(suffixes.random(random))
            }
            val text = when (random.nextInt(4)) {
                0 -> buildString { repeat(random.nextInt(0, 16)) { append(noise[random.nextInt(noise.length)]) } }
                1 -> {
                    val at = random.nextInt(parts.length + 1)
                    parts.substring(0, at) + noise[random.nextInt(noise.length)] + parts.substring(at)
                }
                else -> parts
            }
            inputs += text
        }
        check(inputs)
    }
}
