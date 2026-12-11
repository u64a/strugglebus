package com.strugglebus.shared.json

import com.squareup.moshi.JsonAdapter
import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import com.strugglebus.shared.json.MoshiRef as ref
import com.strugglebus.shared.network.ActionRequestWire
import com.strugglebus.shared.network.ActionResponseWire
import com.strugglebus.shared.network.AgentEnrollmentRequestWire
import com.strugglebus.shared.network.AgentEnrollmentResponseWire
import com.strugglebus.shared.network.AgentWire
import com.strugglebus.shared.network.ChannelWire
import com.strugglebus.shared.network.ConfirmationRequestWire
import com.strugglebus.shared.network.ConfirmationResponseWire
import com.strugglebus.shared.network.DeviceEnrollmentRequestWire
import com.strugglebus.shared.network.DeviceEnrollmentResponseWire
import com.strugglebus.shared.network.DeviceWire
import com.strugglebus.shared.network.EnrollmentRequestWire
import com.strugglebus.shared.network.EnrollmentResponseWire
import com.strugglebus.shared.network.ErrorWire
import com.strugglebus.shared.network.GrantRequestWire
import com.strugglebus.shared.network.GrantResponseWire
import com.strugglebus.shared.network.HealthWire
import com.strugglebus.shared.network.HumanPostRequestWire
import com.strugglebus.shared.network.MessageWire
import com.strugglebus.shared.network.ServicePrincipalRequestWire
import com.strugglebus.shared.network.ServicePrincipalResponseWire
import com.strugglebus.shared.network.SnapshotWire
import com.strugglebus.shared.network.StatusWire
import com.strugglebus.shared.text.Utf8
import kotlinx.serialization.KSerializer
import kotlinx.serialization.SerializationStrategy
import kotlinx.serialization.builtins.serializer
import okio.Buffer
import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue
import kotlin.test.fail

/**
 * WireJson against the Android app's Moshi (with KotlinJsonAdapterFactory), on the wire models:
 * decoding, strict (failOnUnknown) and lenient, gives the same values or fails the same way, and
 * encoding gives the same bytes.
 */
class WireJsonDifferentialTest {
    private val moshi = Moshi.Builder().add(KotlinJsonAdapterFactory()).build()

    private enum class Kind { STRING, NULLABLE_STRING, INT, LONG, NULLABLE_LONG, BOOLEAN, HEALTH, CHANNELS, AGENTS, MESSAGES, MAP }

    private class Model(
        val port: KSerializer<out Any>,
        val ref: Class<*>,
        val fields: List<Pair<String, Kind>>,
    )

    private val channelFields = listOf(
        "id" to Kind.STRING, "name" to Kind.STRING, "purpose" to Kind.STRING,
        "created_at" to Kind.STRING, "created_by" to Kind.NULLABLE_STRING,
    )
    private val agentFields = listOf(
        "id" to Kind.STRING, "name" to Kind.STRING, "description" to Kind.STRING, "host" to Kind.STRING,
        "created_at" to Kind.STRING, "last_seen_at" to Kind.NULLABLE_STRING, "credential_epoch" to Kind.INT,
    )
    private val messageFields = listOf(
        "seq" to Kind.LONG, "id" to Kind.STRING, "channel" to Kind.STRING, "agent_id" to Kind.STRING,
        "agent_name" to Kind.STRING, "body" to Kind.STRING, "kind" to Kind.STRING, "reply_to" to Kind.NULLABLE_LONG,
        "metadata" to Kind.MAP, "created_at" to Kind.STRING,
    )

    private val models = listOf(
        Model(EnrollmentRequestWire.serializer(), ref.EnrollmentRequestWire::class.java, listOf("request_id" to Kind.STRING)),
        Model(
            EnrollmentResponseWire.serializer(), ref.EnrollmentResponseWire::class.java,
            listOf("device_id", "device_label", "credential_id", "credential_secret", "guidance").map { it to Kind.STRING },
        ),
        Model(DeviceWire.serializer(), ref.DeviceWire::class.java, listOf("id", "label", "status", "created_at").map { it to Kind.STRING }),
        Model(ErrorWire.serializer(), ref.ErrorWire::class.java, listOf("detail" to Kind.STRING)),
        Model(
            StatusWire.serializer(), ref.StatusWire::class.java,
            listOf("api_version" to Kind.INT, "server_time" to Kind.STRING, "state" to Kind.STRING),
        ),
        Model(
            SnapshotWire.serializer(), ref.SnapshotWire::class.java,
            listOf(
                "api_version" to Kind.INT, "server_time" to Kind.STRING, "latest_seq" to Kind.NULLABLE_LONG,
                "health" to Kind.HEALTH, "channels" to Kind.CHANNELS, "agents" to Kind.AGENTS, "messages" to Kind.MESSAGES,
            ),
        ),
        Model(HealthWire.serializer(), ref.HealthWire::class.java, listOf("status" to Kind.STRING)),
        Model(ChannelWire.serializer(), ref.ChannelWire::class.java, channelFields),
        Model(AgentWire.serializer(), ref.AgentWire::class.java, agentFields),
        Model(MessageWire.serializer(), ref.MessageWire::class.java, messageFields),
        Model(
            GrantRequestWire.serializer(), ref.GrantRequestWire::class.java,
            listOf("request_id", "operator_password", "reason").map { it to Kind.STRING },
        ),
        Model(GrantResponseWire.serializer(), ref.GrantResponseWire::class.java, listOf("device_id", "grant_secret", "guidance").map { it to Kind.STRING }),
        Model(ConfirmationRequestWire.serializer(), ref.ConfirmationRequestWire::class.java, listOf("request_id", "action", "target_id").map { it to Kind.STRING }),
        Model(
            ConfirmationResponseWire.serializer(), ref.ConfirmationResponseWire::class.java,
            listOf("confirmation_id", "action", "target_kind", "target_id", "target_label", "expires_at", "effect").map { it to Kind.STRING },
        ),
        Model(
            ActionRequestWire.serializer(), ref.ActionRequestWire::class.java,
            listOf("request_id", "confirmation_id", "action", "target_id", "grant_secret", "reason").map { it to Kind.STRING },
        ),
        Model(
            ActionResponseWire.serializer(), ref.ActionResponseWire::class.java,
            listOf("action" to Kind.STRING, "target_id" to Kind.STRING, "target_label" to Kind.STRING, "applied" to Kind.BOOLEAN, "detail" to Kind.STRING),
        ),
        Model(
            HumanPostRequestWire.serializer(), ref.HumanPostRequestWire::class.java,
            listOf("request_id" to Kind.STRING, "body" to Kind.STRING, "kind" to Kind.STRING, "reply_to" to Kind.NULLABLE_LONG, "grant_secret" to Kind.STRING),
        ),
        Model(
            AgentEnrollmentRequestWire.serializer(), ref.AgentEnrollmentRequestWire::class.java,
            listOf("request_id", "name", "description", "reason", "grant_secret").map { it to Kind.STRING },
        ),
        Model(
            AgentEnrollmentResponseWire.serializer(), ref.AgentEnrollmentResponseWire::class.java,
            listOf("enrollment_id", "agent_name", "expires_at", "package").map { it to Kind.STRING },
        ),
        Model(
            ServicePrincipalRequestWire.serializer(), ref.ServicePrincipalRequestWire::class.java,
            listOf("request_id", "name", "agent_name_prefix", "reason", "grant_secret").map { it to Kind.STRING },
        ),
        Model(
            ServicePrincipalResponseWire.serializer(), ref.ServicePrincipalResponseWire::class.java,
            listOf(
                "service_principal_id" to Kind.STRING, "name" to Kind.STRING, "agent_name_prefix" to Kind.STRING,
                "secret_issued" to Kind.BOOLEAN, "credential_secret" to Kind.NULLABLE_STRING,
            ),
        ),
        Model(
            DeviceEnrollmentRequestWire.serializer(), ref.DeviceEnrollmentRequestWire::class.java,
            listOf("request_id", "label", "reason", "grant_secret").map { it to Kind.STRING },
        ),
        Model(
            DeviceEnrollmentResponseWire.serializer(), ref.DeviceEnrollmentResponseWire::class.java,
            listOf("device_label", "expires_at", "payload").map { it to Kind.STRING },
        ),
    )

    private fun portDecode(model: Model, text: String, strict: Boolean): String = outcome {
        WireJson.decode(model.port, text, failOnUnknown = strict).toString()
    }

    private fun moshiDecode(model: Model, text: String, strict: Boolean): String = outcome {
        val adapter: JsonAdapter<*> = moshi.adapter(model.ref).let { if (strict) it.failOnUnknown() else it }
        adapter.fromJson(text).toString()
    }

    private fun outcome(block: () -> String): String = try {
        "ok " + block()
    } catch (e: Exception) {
        "fail ${e::class.simpleName}: ${e.message}"
    }

    private fun checkDecode(model: Model, text: String, mismatches: MutableList<String>) {
        for (strict in listOf(false, true)) {
            val expected = moshiDecode(model, text, strict)
            val actual = portDecode(model, text, strict)
            if (expected != actual) {
                mismatches += "${model.ref.simpleName} strict=$strict on <$text>\n  moshi: $expected\n  port:  $actual"
            }
        }
    }

    private fun report(mismatches: List<String>, cases: Int) {
        if (mismatches.isNotEmpty()) {
            fail("${mismatches.size} of $cases cases differ from Moshi:\n" + mismatches.take(15).joinToString("\n"))
        }
    }

    // ---- Fixed edge cases ----

    private val numbers = listOf(
        "0", "1", "-1", "-0", "1.0", "1.5", "-1.5", "1e2", "1E+2", "1e-2", "0.0", "-0.0", "2147483647", "2147483648",
        "-2147483648", "-2147483649", "9223372036854775807", "9223372036854775808", "-9223372036854775808",
        "-9223372036854775809", "9223372036854775807.0", "9.223372036854775807E18", "1e19", "1e400", "-1e400", "4.9e-324",
        "9007199254740993", "1.0000000000000001", "123456789012345678901234567890", "1e2147483648",
        "\"7\"", "\"-7\"", "\"7.0\"", "\"7.5\"", "\"1e3\"", "\" 7\"", "\"7 \"", "\"0x10\"", "\"NaN\"", "\"Infinity\"",
        "\"-Infinity\"", "\"\"", "\"9223372036854775808\"", "\"2147483648\"", "\"1_000\"", "\"+7\"",         "\"07\"",
                "\"٣\"", "\"\\u0037\"",
        "01", "-", "1.", ".5", "+1", "1e", "1e+", "--1", "0x10", "NaN", "Infinity", "-Infinity", "1.5e", "00",
        "true", "false", "null", "\"true\"", "[]", "{}", "[1]",
    )

    private val strings = listOf(
        "\"\"", "\"plain\"", "\"caf\u00e9 \u263a \uD83D\uDE00\"", "\"\\u263a\"", "\"\\uD83D\\uDE00\"", "\"\\uD800\"",
        "\"\\uDC00x\"", "\"\\n\\r\\t\\b\\f\\/\\\\\\\"\"", "\"\\x\"", "\"\\u12\"", "\"\\u12G4\"", "\"\\U0041\"", "\"a\u0000b\"",
        "\"tab\there\"", "\"line\nbreak\"", "\"\u2028\u2029\"", "\"\uD800\"", "\"unterminated", "'single'", "unquoted",
        "1", "1.5", "-0", "9223372036854775808", "1e400", "true", "false", "null", "[]", "{}", "[\"x\"]", "{\"a\":1}",
    )

    /**
     * The one known difference: a quoted number with a Java type suffix ("1d", "1f"), which
     * Double.parseDouble takes and Moshi then accepts. The port reads plain decimal numbers only.
     */
    @Test
    fun aQuotedNumberWithAJavaTypeSuffixIsRefused() {
        val model = models.first { it.ref == ref.StatusWire::class.java }
        for (suffixed in listOf("\"1d\"", "\"1f\"", "\"1D\"", "\"1F\"")) {
            val text = "{\"api_version\":$suffixed,\"server_time\":\"t\",\"state\":\"available\"}"
            assertTrue(moshiDecode(model, text, true).startsWith("ok"), suffixed)
            assertTrue(portDecode(model, text, true).startsWith("fail JsonDataException"), suffixed)
        }
    }

    @Test
    fun everyModelDecodesTheEdgeCasesAsMoshiDoes() {
        val mismatches = mutableListOf<String>()
        var cases = 0
        for (model in models) {
            val valid = model.fields.associate { (name, kind) -> name to validValue(kind, Random(1)) }
            val documents = mutableListOf<String>()
            documents += objectOf(valid.toList())
            documents += listOf(
                "", " ", "null", " null ", "nul", "null x", "{}", "[]", "1", "\"x\"", "true", "{", "}", "{,}", "[{}]",
                objectOf(valid.toList()) + " ", objectOf(valid.toList()) + " x", objectOf(valid.toList()) + "{}",
                objectOf(valid.toList()) + "\u0000", "\uFEFF" + objectOf(valid.toList()),
                objectOf(valid.toList()).replaceFirst("\"", "'").replaceFirst("\"", "'"),
                objectOf(valid.toList()).dropLast(1) + ",}", objectOf(valid.toList()).dropLast(1),
                objectOf(valid.toList()).replace(":", "="), objectOf(valid.toList()).replace(",", ";"),
                objectOf(valid.toList()).replace(":", "=>"), "/* c */" + objectOf(valid.toList()),
                "# c\n" + objectOf(valid.toList()), objectOf(valid.toList()).replaceFirst("{\"", "{"),
                objectOf(valid.toList() + ("extra" to "1")), objectOf(listOf("extra" to "null") + valid.toList()),
                objectOf(valid.toList() + ("extra" to "{\"deep\":[1,{\"x\":null}]}")),
                objectOf(valid.toList() + ("extra" to "NaN")), objectOf(valid.toList() + ("extra" to "'x'")),
                objectOf(valid.toList() + ("extra" to "[1,]")), objectOf(valid.toList() + ("extra" to "unquoted")),
                objectOf(valid.toList() + ("" to "1")), objectOf(valid.toList() + ("\u00e9" to "1")),
                objectOf(valid.toList() + valid.toList().first()),
                objectOf(listOf(valid.toList().first()) + valid.toList()),
            )
            for ((name, kind) in model.fields) {
                documents += objectOf(valid.filterKeys { it != name }.toList())
                documents += objectOf(valid.toList().map { if (it.first == name) name to "null" else it })
                val replacements = when (kind) {
                    Kind.INT, Kind.LONG, Kind.NULLABLE_LONG, Kind.BOOLEAN -> numbers
                    Kind.STRING, Kind.NULLABLE_STRING -> strings
                    else -> listOf("1", "\"x\"", "true", "[]", "{}", "[null]", "[1]", "{\"status\":1}", "[{}]", "{\"a\":1,\"a\":2}", "{\"a\":{\"b\":1,\"b\":1}}")
                }
                for (value in replacements) {
                    documents += objectOf(valid.toList().map { if (it.first == name) name to value else it })
                }
            }
            for (document in documents) {
                cases++
                checkDecode(model, document, mismatches)
            }
        }
        report(mismatches, cases)
    }

    @Test
    fun everyModelDecodesSeededRandomDocumentsAsMoshiDoes() {
        val random = Random(20261211)
        val mismatches = mutableListOf<String>()
        var cases = 0
        repeat(6_000) {
            val model = models[random.nextInt(models.size)]
            val document = randomDocument(model.fields, random)
            cases++
            checkDecode(model, document, mismatches)
        }
        report(mismatches, cases)
    }

    @Test
    fun treesAreReadAsMoshiReadsAny() {
        val random = Random(77)
        val adapter = moshi.adapter(Any::class.java)
        val documents = mutableListOf(
            "{}", "[]", "null", "1", "-0", "1e400", "\"x\"", "true", "{\"a\":1,\"a\":2}", "{\"a\":{\"b\":[1,2,{\"c\":null}]}}",
            "{\"now\":\"2026-11-27T04:00:30Z\",\"hosts\":[{\"agent_id\":\"a\",\"snapshot\":{\"workers\":{\"max\":1e30}}}]}",
            "[1,]", "{\"a\":1,}", "{'a':1}", "[NaN]", "{\"a\" 1}", "[1 2]", "", "[", "{\"a\":1} x", "[\"\\uD800\"]",
            "{\"\":1}", "{\"a\":null,\"a\":null}", "[9223372036854775808, 1.0, -0.0, 4.9e-324]",
        )
        repeat(2_000) { documents += randomValue(random, depth = 0) }
        val mismatches = mutableListOf<String>()
        for (document in documents) {
            val expected = outcome { describeTree(adapter.fromJson(document)) }
            val actual = outcome { describeTree(WireJson.decodeTree(document)) }
            if (expected != actual) mismatches += "<$document>\n  moshi: $expected\n  port:  $actual"
        }
        report(mismatches, documents.size)
    }

    /** A tree's values and the kind of each, so a Long can never pass for a Double. */
    private fun describeTree(value: Any?): String = when (value) {
        null -> "null"
        is Map<*, *> -> value.entries.joinToString(",", "{", "}") { "${it.key}:${describeTree(it.value)}" }
        is List<*> -> value.joinToString(",", "[", "]") { describeTree(it) }
        else -> "${value::class.simpleName}($value)"
    }

    // ---- Encoding ----

    private fun moshiBytes(value: Any): ByteArray {
        @Suppress("UNCHECKED_CAST")
        val adapter = moshi.adapter(value.javaClass) as JsonAdapter<Any>
        val buffer = Buffer()
        adapter.toJson(buffer, value)
        return buffer.readByteArray()
    }

    private fun <T> portBytes(serializer: SerializationStrategy<T>, value: T): ByteArray =
        Utf8.encode(WireJson.encode(serializer, value))

    @Test
    fun encodingGivesMoshisBytes() {
        val random = Random(4242)
        val fixed = listOf(
            "", "plain", "\"quoted\"", "back\\slash", "\u0000\u0001\u001f\u007f", "\t\b\n\r\u000c", "\u2028\u2029",
            "caf\u00e9", "\uD83D\uDE00", "\uD800", "\uDC00", "x\uD800y", "\uDBFF\uDFFF", "\uFFFF", "</script>", "&<>='",
            "a/b", "\u0085", "\u00a0",
        )
        var cases = 0
        val mismatches = mutableListOf<String>()
        fun check(label: String, expected: ByteArray, actual: ByteArray) {
            cases++
            if (!expected.contentEquals(actual)) {
                mismatches += "$label\n  moshi: ${expected.decodeToString()}\n  port:  ${actual.decodeToString()}"
            }
        }
        val texts = fixed + List(1_500) { randomText(random) }
        val longs = listOf<Long?>(null, 0, 1, -1, Long.MAX_VALUE, Long.MIN_VALUE) + List(50) { random.nextLong() }
        for ((i, s) in texts.withIndex()) {
            val t = texts[(i * 7 + 3) % texts.size]
            val l = longs[i % longs.size]
            val n = random.nextInt()
            val b = random.nextBoolean()
            check("EnrollmentRequestWire($s)", moshiBytes(ref.EnrollmentRequestWire(s)), portBytes(EnrollmentRequestWire.serializer(), EnrollmentRequestWire(s)))
            check("GrantRequestWire", moshiBytes(ref.GrantRequestWire(s, t, s)), portBytes(GrantRequestWire.serializer(), GrantRequestWire(s, t, s)))
            check(
                "ConfirmationRequestWire",
                moshiBytes(ref.ConfirmationRequestWire(s, t, s)),
                portBytes(ConfirmationRequestWire.serializer(), ConfirmationRequestWire(s, t, s)),
            )
            check(
                "ActionRequestWire",
                moshiBytes(ref.ActionRequestWire(s, t, s, t, s, t)),
                portBytes(ActionRequestWire.serializer(), ActionRequestWire(s, t, s, t, s, t)),
            )
            check(
                "HumanPostRequestWire($l)",
                moshiBytes(ref.HumanPostRequestWire(s, t, "chat", l, s)),
                portBytes(HumanPostRequestWire.serializer(), HumanPostRequestWire(s, t, "chat", l, s)),
            )
            check(
                "AgentEnrollmentRequestWire",
                moshiBytes(ref.AgentEnrollmentRequestWire(s, t, s, t, s)),
                portBytes(AgentEnrollmentRequestWire.serializer(), AgentEnrollmentRequestWire(s, t, s, t, s)),
            )
            check(
                "ServicePrincipalRequestWire",
                moshiBytes(ref.ServicePrincipalRequestWire(s, t, s, t, s)),
                portBytes(ServicePrincipalRequestWire.serializer(), ServicePrincipalRequestWire(s, t, s, t, s)),
            )
            check(
                "DeviceEnrollmentRequestWire",
                moshiBytes(ref.DeviceEnrollmentRequestWire(s, t, s, t)),
                portBytes(DeviceEnrollmentRequestWire.serializer(), DeviceEnrollmentRequestWire(s, t, s, t)),
            )
            check("StatusWire($n)", moshiBytes(ref.StatusWire(n, s, t)), portBytes(StatusWire.serializer(), StatusWire(n, s, t)))
            check(
                "ActionResponseWire($b)",
                moshiBytes(ref.ActionResponseWire(s, t, s, b, t)),
                portBytes(ActionResponseWire.serializer(), ActionResponseWire(s, t, s, b, t)),
            )
            val secret = if (b) t else null
            check(
                "ServicePrincipalResponseWire",
                moshiBytes(ref.ServicePrincipalResponseWire(s, t, s, b, secret)),
                portBytes(ServicePrincipalResponseWire.serializer(), ServicePrincipalResponseWire(s, t, s, b, secret)),
            )
        }
        report(mismatches, cases)
        assertTrue(cases > 10_000)
    }

    @Test
    fun aStringEncodedAloneMatchesMoshi() {
        val random = Random(9)
        val adapter = moshi.adapter(String::class.java)
        repeat(3_000) {
            val s = randomText(random)
            val buffer = Buffer()
            adapter.toJson(buffer, s)
            assertEquals(buffer.readByteArray().toList(), portBytes(String.serializer(), s).toList(), s)
        }
    }

    // ---- Random generation ----

    private fun objectOf(fields: List<Pair<String, String>>): String =
        fields.joinToString(",", "{", "}") { (name, value) -> "\"$name\":$value" }

    private fun quote(text: String): String {
        val out = StringBuilder("\"")
        for (c in text) {
            when {
                c == '"' -> out.append("\\\"")
                c == '\\' -> out.append("\\\\")
                c.code < 0x20 -> out.append("\\u").append(c.code.toString(16).padStart(4, '0'))
                else -> out.append(c)
            }
        }
        return out.append('"').toString()
    }

    private fun validValue(kind: Kind, random: Random): String = when (kind) {
        Kind.STRING, Kind.NULLABLE_STRING -> quote(randomText(random))
        Kind.INT -> random.nextInt(-5, 5000).toString()
        Kind.LONG, Kind.NULLABLE_LONG -> random.nextLong(-5, Long.MAX_VALUE).toString()
        Kind.BOOLEAN -> random.nextBoolean().toString()
        Kind.HEALTH -> objectOf(listOf("status" to quote("ok")))
        Kind.CHANNELS -> List(random.nextInt(3)) { objectOf(channelFields.map { (n, k) -> n to validValue(k, random) }) }.joinToString(",", "[", "]")
        Kind.AGENTS -> List(random.nextInt(3)) { objectOf(agentFields.map { (n, k) -> n to validValue(k, random) }) }.joinToString(",", "[", "]")
        Kind.MESSAGES -> List(random.nextInt(3)) {
            objectOf(messageFields.filter { it.second != Kind.MAP }.map { (n, k) -> n to validValue(k, random) })
        }.joinToString(",", "[", "]")
        Kind.MAP -> randomObject(random, 1)
    }

    private fun randomDocument(fields: List<Pair<String, Kind>>, random: Random): String {
        val entries = mutableListOf<Pair<String, String>>()
        for ((name, kind) in fields) {
            when (random.nextInt(20)) {
                0 -> Unit
                1 -> entries += name to "null"
                2, 3 -> entries += name to randomValue(random, 1)
                4 -> entries += name to (if (kind == Kind.STRING || kind == Kind.NULLABLE_STRING) numbers else strings).random(random)
                5 -> entries += name to numbers.random(random)
                6 -> {
                    entries += name to validValue(kind, random)
                    entries += name to validValue(kind, random)
                }
                else -> entries += name to validValue(kind, random)
            }
        }
        if (random.nextInt(4) == 0) entries.add(random.nextInt(entries.size + 1), randomName(random) to randomValue(random, 1))
        if (random.nextInt(3) == 0) entries.shuffle(random)
        val whitespace = listOf("", " ", "\n", "\t", "\r\n ")
        var text = entries.joinToString(",", "{", "}") { (n, v) ->
            whitespace.random(random) + quote(n) + whitespace.random(random) + ":" + whitespace.random(random) + v + whitespace.random(random)
        }
        if (random.nextInt(25) == 0) text = text.substring(0, random.nextInt(text.length + 1))
        if (random.nextInt(25) == 0) text = text.replaceRange(random.nextInt(text.length).let { it..it }, listOf("'", ",", ":", "]", "}", "\\", "x", "/").random(random))
        if (random.nextInt(30) == 0) text = whitespace.random(random) + text + whitespace.random(random)
        return text
    }

    private fun randomName(random: Random): String =
        listOf("extra", "new_field", "code", "seq ", "Id", "id\u0000", "", "\u00e9", "metadata", "api_version").random(random)

    private fun randomObject(random: Random, depth: Int): String =
        List(random.nextInt(4)) { quote(randomName(random)) + ":" + randomValue(random, depth + 1) }.joinToString(",", "{", "}")

    private fun randomValue(random: Random, depth: Int): String = when (random.nextInt(if (depth > 3) 6 else 8)) {
        0 -> "null"
        1 -> numbers.random(random)
        2 -> quote(randomText(random))
        3 -> strings.random(random)
        4 -> random.nextBoolean().toString()
        5 -> random.nextDouble(-1e6, 1e6).toString()
        6 -> randomObject(random, depth)
        else -> List(random.nextInt(4)) { randomValue(random, depth + 1) }.joinToString(",", "[", "]")
    }

    private val textPieces = listOf(
        "a", "Z", "0", " ", "\"", "\\", "/", "\u0000", "\u0001", "\u001f", "\u007f", "\u0080", "\u00e9", "\u2028",
        "\u2029", "\uD83D\uDE00", "\uD800", "\uDC00", "\uFFFF", "\uFEFF", "\t", "\n", "\r", "\b", "\u000c", "<", "&",
        "'", "=", "\u263a", "\u0085", "\u200b",
    )

    private fun randomText(random: Random): String =
        buildString { repeat(random.nextInt(12)) { append(textPieces.random(random)) } }
}
