@file:OptIn(ExperimentalForeignApi::class)

package com.strugglebus.shared

import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.UByteVar
import kotlinx.cinterop.addressOf
import kotlinx.cinterop.convert
import kotlinx.cinterop.reinterpret
import kotlinx.cinterop.usePinned
import platform.CoreCrypto.CC_SHA256
import platform.CoreCrypto.CC_SHA256_DIGEST_LENGTH

actual fun sha256(bytes: ByteArray): ByteArray {
    // CommonCrypto reads no bytes for a zero length, but the pinned address needs one element.
    val input = if (bytes.isEmpty()) ByteArray(1) else bytes
    val digest = ByteArray(CC_SHA256_DIGEST_LENGTH)
    input.usePinned { src ->
        digest.usePinned { out ->
            CC_SHA256(src.addressOf(0), bytes.size.convert(), out.addressOf(0).reinterpret<UByteVar>())
        }
    }
    return digest
}
