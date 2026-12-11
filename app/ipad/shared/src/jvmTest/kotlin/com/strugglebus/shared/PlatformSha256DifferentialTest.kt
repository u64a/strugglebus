package com.strugglebus.shared

import java.security.MessageDigest
import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.assertContentEquals

/** The platform sha256 against `MessageDigest.getInstance("SHA-256")`, which Android pins with. */
class PlatformSha256DifferentialTest {
    @Test
    fun sha256MatchesMessageDigest() {
        val random = Random(256)
        val inputs = mutableListOf(ByteArray(0), byteArrayOf(0), ByteArray(55), ByteArray(56), ByteArray(63), ByteArray(64), ByteArray(65))
        repeat(2_000) { inputs += random.nextBytes(random.nextInt(0, 300)) }
        inputs += random.nextBytes(100_000)
        for (input in inputs) {
            assertContentEquals(MessageDigest.getInstance("SHA-256").digest(input), sha256(input), "sha256 of ${input.size} bytes")
        }
    }
}
