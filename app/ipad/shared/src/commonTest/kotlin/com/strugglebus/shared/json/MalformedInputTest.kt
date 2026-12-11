package com.strugglebus.shared.json

import com.strugglebus.shared.enrollment.EnrollmentPayloadParser
import com.strugglebus.shared.enrollment.FixedClock
import com.strugglebus.shared.enrollment.sha256Hex
import com.strugglebus.shared.network.MessageWire
import com.strugglebus.shared.network.StatusWire
import kotlinx.io.IOException
import kotlin.io.encoding.Base64
import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue
import kotlin.test.fail
import kotlin.time.Instant

/**
 * Malformed input through [WireJson.decode] and the enrollment parser. Whatever the input, the
 * only throwables are the reader's own, as Moshi's on Android ([JsonDataException], or an IOException:
 * [JsonEncodingException], or EOFException at the end of input) and, from the enrollment parser,
 * its [IllegalArgumentException] refusals: never a stack overflow, a number format error, an index
 * error or any other.
 */
class MalformedInputTest {
    private val status = """{"api_version":1,"server_time":"2030-01-01T00:00:00Z","state":"available"}"""

    private fun ownRefusal(input: String, block: () -> Unit): Throwable {
        val thrown = try {
            block()
            null
        } catch (e: Throwable) {
            e
        } ?: fail("<${input.take(80)}> was accepted")
        assertTrue(thrown is JsonDataException || thrown is IOException, "<${input.take(80)}> threw $thrown")
        return thrown
    }

    private fun refusedByWireJson(input: String): Throwable =
        ownRefusal(input) { WireJson.decode(StatusWire.serializer(), input) }

    @Test
    fun everyTruncationOfADocumentIsRefused() {
        val message = """{"seq":7,"id":"m7","channel":"announce","agent_id":"a1","agent_name":"example-agent",""" +
            """"body":"caf\u00e9 \ud83d\ude00 \"q\"","kind":"status","reply_to":null,"metadata":{"k":[1,{"x":null}]},""" +
            """"created_at":"2030-01-01T00:00:00Z"}"""
        WireJson.decode(MessageWire.serializer(), message)
        for (length in 0 until message.length) {
            val cut = message.substring(0, length)
            ownRefusal(cut) { WireJson.decode(MessageWire.serializer(), cut) }
            ownRefusal(cut) { WireJson.decodeTree(cut) }
        }
    }

    @Test
    fun nestingPastTwoHundredAndFiftySixIsRefused() {
        fun arrays(depth: Int) = "[".repeat(depth) + "]".repeat(depth)
        fun objects(depth: Int) = "{\"a\":".repeat(depth - 1) + "{}" + "}".repeat(depth - 1)
        WireJson.decodeTree(arrays(255))
        WireJson.decodeTree(objects(255))
        for (deep in listOf(arrays(257), objects(257), arrays(100_000), "[".repeat(100_000))) {
            val refusal = ownRefusal(deep.take(80)) { WireJson.decodeTree(deep) }
            assertTrue(refusal.message!!.startsWith("Nesting too deep"), refusal.message)
            // In a skipped unknown field, too.
            val skipped = status.dropLast(1) + ",\"extra\":$deep}"
            assertTrue(refusedByWireJson(skipped).message!!.startsWith("Nesting too deep"))
        }
    }

    @Test
    fun aVeryLongStringIsReadWholeAndAnUnterminatedOneIsRefused() {
        val long = "x".repeat(2_000_000)
        val text = """{"api_version":1,"server_time":"$long","state":"available"}"""
        assertEquals(long, WireJson.decode(StatusWire.serializer(), text)!!.serverTime)
        refusedByWireJson("""{"api_version":1,"server_time":"$long""")
        refusedByWireJson("""{"api_version":1,"server_time":"$long\""")
    }

    @Test
    fun hugeAndOddNumbersAreRefusedOrReadExactly() {
        val digits400 = "9".repeat(400)
        for (number in listOf("1e999999", "-1e999999", digits400, "-$digits400", "1e2147483648", "1.5")) {
            refusedByWireJson(status.replace("\"api_version\":1", "\"api_version\":$number"))
            refusedByWireJson(status.replace("\"api_version\":1", "\"api_version\":\"$number\""))
        }
        // As a double (a tree's numbers), an infinity is refused; JSON has none.
        for (number in listOf("1e999999", digits400, "-1e999999")) {
            assertTrue(ownRefusal(number) { WireJson.decodeTree("[$number]") } is JsonEncodingException)
        }
        assertEquals(1, WireJson.decode(StatusWire.serializer(), status.replace("\"api_version\":1", "\"api_version\":1e0"))!!.apiVersion)
        assertEquals(1, WireJson.decode(StatusWire.serializer(), status.replace("\"api_version\":1", "\"api_version\":1.0"))!!.apiVersion)
        // 0.999...9 (400 digits) is the double 1.0, which Moshi reads as the int 1; so does the port.
        val nearlyOne = status.replace("\"api_version\":1", "\"api_version\":0.$digits400")
        assertEquals(1, WireJson.decode(StatusWire.serializer(), nearlyOne)!!.apiVersion)
        // -0 is a number like any other: 0 as an int, -0.0 as a double.
        val negativeZero = status.replace("\"api_version\":1", "\"api_version\":-0")
        assertEquals(0, WireJson.decode(StatusWire.serializer(), negativeZero)!!.apiVersion)
        val tree = (WireJson.decodeTree("[-0]") as List<*>).single()
        assertTrue(tree is Double && tree == 0.0 && 1.0 / tree < 0, "$tree")
        for (bad in listOf("01", "-", "1.", ".5", "+1", "1e", "--1", "0x10", "NaN", "Infinity", "1_000")) {
            refusedByWireJson(status.replace("\"api_version\":1", "\"api_version\":$bad"))
        }
    }

    @Test
    fun loneSurrogatesAreKeptAsMoshiKeepsThemAndBadEscapesAreRefused() {
        for (escape in listOf("\\ud800", "\\udc00", "a\\ud800b", "\\udbff\\u0041")) {
            val text = """{"api_version":1,"server_time":"$escape","state":"available"}"""
            val time = WireJson.decode(StatusWire.serializer(), text)!!.serverTime
            assertTrue(time.any { it.isSurrogate() }, escape)
        }
        // A lone surrogate in the text itself is written to UTF-8 as '?', as Java's encoder writes it.
        val raw = status.replace("2030-01-01T00:00:00Z", "a\ud800b")
        assertEquals("a?b", WireJson.decode(StatusWire.serializer(), raw)!!.serverTime)
        for (escape in listOf("\\u", "\\ud8", "\\uZZZZ", "\\u12G4", "\\x", "\\U0041", "\\")) {
            refusedByWireJson("""{"api_version":1,"server_time":"$escape","state":"available"}""")
        }
    }

    @Test
    fun aRepeatedFieldIsRefusedAsOnAndroid() {
        // Moshi's KotlinJsonAdapter refuses a field it has already read: neither copy wins.
        val repeated = status.dropLast(1) + ",\"state\":\"frozen\"}"
        val refusal = refusedByWireJson(repeated)
        assertTrue(refusal is JsonDataException && refusal.message!!.startsWith("Multiple values for 'state'"), refusal.message)
        // In a map (a message's metadata, a tree) Moshi's MapJsonAdapter refuses it too, except
        // that a key whose first value was null is replaced: there the last one wins.
        val refusedTree = ownRefusal("tree") { WireJson.decodeTree("""{"a":1,"a":2}""") }
        assertTrue(refusedTree.message!!.startsWith("Map key 'a' has multiple values"), refusedTree.message)
        assertEquals(mapOf("a" to 2.0), WireJson.decodeTree("""{"a":null,"a":2}"""))
    }

    @Test
    fun trailingDataAfterTheValueIsRefused() {
        for (tail in listOf(" x", "{}", "[]", ",", "]", "}", "\u0000", " null", "1", "\"x\"", " /* c */")) {
            refusedByWireJson(status + tail)
            ownRefusal(status + tail) { WireJson.decodeTree(status + tail) }
        }
        WireJson.decode(StatusWire.serializer(), "$status \n\t\r")
    }

    // ---- The enrollment parser ----

    private val caBytes = "made-up test ca".encodeToByteArray()
    private val parser = EnrollmentPayloadParser(FixedClock(Instant.parse("2030-01-01T00:00:00Z")))
    private val payload = """{"version":1,"base_url":"https://bus.test","ca_der":"${Base64.encode(caBytes)}",""" +
        """"ca_sha256":"${sha256Hex(caBytes)}","device_label":"operator-phone","enrollment":"sbme1_token",""" +
        """"expires_at":"2030-01-01T00:05:00Z"}"""

    private fun enrollmentRefusal(input: String): Throwable {
        val thrown = try {
            parser.parse(input)
            null
        } catch (e: Throwable) {
            e
        } ?: fail("<${input.take(80)}> was accepted")
        assertTrue(
            thrown is IllegalArgumentException || thrown is JsonDataException || thrown is IOException,
            "<${input.take(80)}> threw $thrown",
        )
        return thrown
    }

    @Test
    fun theEnrollmentParserRefusesMalformedPayloadsWithItsOwnExceptions() {
        parser.parse(payload)
        for (length in 0 until payload.length) enrollmentRefusal(payload.substring(0, length))
        enrollmentRefusal("[".repeat(257) + "]".repeat(257))
        enrollmentRefusal(payload.dropLast(1) + ",\"extra\":" + "[".repeat(300) + "]".repeat(300) + "}")
        enrollmentRefusal(payload.replace("operator-phone", "x".repeat(2_000_000)).dropLast(3))
        for (number in listOf("1e999999", "-0", "9".repeat(400), "1.5", "\"1d\"")) {
            enrollmentRefusal(payload.replace("\"version\":1", "\"version\":$number"))
        }
        enrollmentRefusal(payload.replace("https://bus.test", "https://bus\\ud800.test"))
        enrollmentRefusal(payload.replace("sbme1_token", "sbme1_\\uZZZZ"))
        val repeated = enrollmentRefusal(payload.dropLast(1) + ",\"base_url\":\"https://evil.test\"}")
        assertTrue(repeated is JsonDataException && repeated.message!!.startsWith("Multiple values for 'endpoint'"), repeated.message)
        enrollmentRefusal("$payload x")
        enrollmentRefusal("$payload$payload")
    }

    @Test
    fun seededRandomDamageToAPayloadOnlyEverEndsInTheParsersOwnExceptions() {
        val random = Random(40871)
        val alphabet = "{}[]\":,\\u0123456789abcdefe+-.Ex ntrul\u0000\ud800\u00e9"
        repeat(20_000) {
            val chars = StringBuilder(payload)
            repeat(random.nextInt(1, 6)) {
                val at = random.nextInt(chars.length + 1)
                when (random.nextInt(3)) {
                    0 -> chars.insert(at, alphabet[random.nextInt(alphabet.length)])
                    1 -> if (at < chars.length) chars.deleteAt(at)
                    else -> if (at < chars.length) chars.setCharAt(at, alphabet[random.nextInt(alphabet.length)])
                }
            }
            val input = chars.toString()
            try {
                parser.parse(input)
            } catch (e: Throwable) {
                assertTrue(
                    e is IllegalArgumentException || e is JsonDataException || e is IOException,
                    "<$input> threw $e",
                )
            }
        }
    }
}
