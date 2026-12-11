package com.strugglebus.shared.network

import com.squareup.moshi.Json
import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import okio.Buffer
import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.assertContentEquals

/** The grant body written from a CharArray is byte for byte what Android's Moshi sends for the same values. */
class GrantRequestBodyMoshiTest {
    // Android's GrantRequestWire, as its Moshi model declares it.
    internal data class MoshiGrantRequest(
        @Json(name = "request_id") val requestId: String,
        @Json(name = "operator_password") val operatorPassword: String,
        val reason: String,
    )

    private val adapter = Moshi.Builder().add(KotlinJsonAdapterFactory()).build().adapter(MoshiGrantRequest::class.java)

    private fun moshiBytes(requestId: String, password: String, reason: String): ByteArray {
        val buffer = Buffer()
        adapter.toJson(buffer, MoshiGrantRequest(requestId, password, reason))
        return buffer.readByteArray()
    }

    private fun Random.text(maxLength: Int): String {
        val length = nextInt(0, maxLength + 1)
        return buildString {
            repeat(length) {
                append(
                    when (nextInt(8)) {
                        0 -> nextInt(0, 0x20).toChar()
                        1 -> "\"\\/\u007f\u2028\u2029<>&'".random(this@text)
                        2 -> nextInt(0x80, 0x800).toChar()
                        3 -> nextInt(0xd800, 0xe000).toChar() // a surrogate, often unpaired
                        4 -> "\uD83D\uDE00"
                        5 -> nextInt(0xe000, 0x10000).toChar()
                        else -> nextInt(0x20, 0x7f).toChar()
                    },
                )
            }
        }
    }

    @Test
    fun randomPasswordsAreEncodedAsMoshiEncodesThem() {
        val random = Random(20261211)
        repeat(5_000) {
            val requestId = if (random.nextBoolean()) "0f0e0d0c-0b0a-4090-8070-605040302010" else random.text(12)
            val password = random.text(40)
            val reason = random.text(20)

            val ours = GrantRequestBody.encode(requestId, password.toCharArray(), reason)

            assertContentEquals(
                moshiBytes(requestId, password, reason),
                ours,
                "for ${password.map { it.code.toString(16) }} / ${reason.map { it.code.toString(16) }}",
            )
        }
    }
}
