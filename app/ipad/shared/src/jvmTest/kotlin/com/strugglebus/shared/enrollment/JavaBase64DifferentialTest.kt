package com.strugglebus.shared.enrollment

import java.util.Base64
import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.fail

/**
 * JavaBase64 against `java.util.Base64.getDecoder()`, the decoder the Android enrollment parser
 * reads `ca_der` with: the same bytes, or the same refusal.
 */
class JavaBase64DifferentialTest {
    private fun outcome(block: () -> ByteArray): String = try {
        "ok " + block().joinToString(",")
    } catch (e: Exception) {
        "fail ${e::class.simpleName}: ${e.message}"
    }

    private fun check(inputs: List<String>) {
        val mismatches = inputs.mapNotNull { input ->
            val expected = outcome { Base64.getDecoder().decode(input) }
            val actual = outcome { JavaBase64.decode(input) }
            if (expected == actual) null else "<$input>\n  jdk:  $expected\n  port: $actual"
        }
        if (mismatches.isNotEmpty()) {
            fail("${mismatches.size} of ${inputs.size} inputs differ from java.util.Base64:\n" + mismatches.take(15).joinToString("\n"))
        }
    }

    @Test
    fun edgeCasesDecodeAsTheJdkDoes() {
        check(
            listOf(
                "", "A", "AA", "AAA", "AAAA", "AA==", "AA=", "A=", "=", "==", "===", "====", "AAA=", "AAAA=", "AAAA==",
                "AA==AA==", "AA=A", "A===", "Y2E=", "Y2E", "Y2E==", "Y2F=", "Y2", "YQ", "YR==", "YQ==", "YQ=", "YQ===",
                "bWFkZS11cCB0ZXN0IGNh", "not base64!", "AAAA AAAA", "AAAA\nAAAA", "AAAA\r\n", " AAAA", "AAAA ",
                "-_-_", "+/+/", "AB-C", "AB_C", "AAAA\u0000", "\u00e9\u00e9\u00e9\u00e9", "\u0100AAA", "AAA\uD83D\uDE00",
                "AA\u00ff=", "\u00ffAAA", "AAAA====", "AAAAA", "AAAAAA", "AAAAAAA", "AA==\n", "QUJD\tREVG", "QUJDREVG",
                "QUJDREV", "QUJDRE", "QUJDR", "QUJD=", "QUJD=R", "Q===", "QQ", "QQ=", "QQ==", "QQ===", "QR", "QR==",
            ),
        )
    }

    @Test
    fun seededRandomInputsDecodeAsTheJdkDoes() {
        val random = Random(1211)
        val alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
        val noise = listOf('=', '=', '=', ' ', '\n', '\r', '-', '_', '.', '\u0000', '\u00e9', '\u00ff', '\u0100', '\u20ac', '\uD800')
        val inputs = mutableListOf<String>()
        repeat(20_000) {
            val text = when (random.nextInt(3)) {
                // A real encoding, sometimes with its padding dropped or changed.
                0 -> {
                    val encoded = Base64.getEncoder().encodeToString(random.nextBytes(random.nextInt(0, 20)))
                    when (random.nextInt(4)) {
                        0 -> encoded.trimEnd('=')
                        1 -> encoded + "="
                        else -> encoded
                    }
                }
                1 -> buildString { repeat(random.nextInt(0, 14)) { append(alphabet[random.nextInt(alphabet.length)]) } }
                else -> buildString {
                    repeat(random.nextInt(0, 14)) {
                        append(if (random.nextInt(4) == 0) noise.random(random) else alphabet[random.nextInt(alphabet.length)])
                    }
                }
            }
            val mutated = if (text.isNotEmpty() && random.nextInt(6) == 0) {
                val at = random.nextInt(text.length)
                text.replaceRange(at, at + 1, noise.random(random).toString())
            } else {
                text
            }
            inputs += mutated
        }
        check(inputs)
    }
}
