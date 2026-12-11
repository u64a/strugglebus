package com.strugglebus.shared.network

import com.strugglebus.shared.text.Utf8

/**
 * The bus's URLs, built as the Android app's OkHttp `HttpUrl` builds them, so both apps ask for
 * byte-identical requests. Only the shapes the app produces are handled: an `https://` origin
 * (as the enrollment parser accepts it) followed by fixed path segments and query parameters.
 */
internal class BusUrl private constructor(private val origin: String, private val path: String) {
    private val query = ArrayList<String>()

    fun addQueryParameter(name: String, value: String): BusUrl {
        query += canonicalizeQueryComponent(name) + "=" + canonicalizeQueryComponent(value)
        return this
    }

    fun addQueryParameterIfNotBlank(name: String, value: String?): BusUrl {
        if (!value.isNullOrBlank()) addQueryParameter(name, value)
        return this
    }

    override fun toString(): String =
        if (query.isEmpty()) "$origin$path" else "$origin$path?${query.joinToString("&")}"

    companion object {
        /** The bus route [path] under the enrolled [endpoint], as `endpoint.toHttpUrl().newBuilder().addPathSegments(path)`. */
        fun of(endpoint: String, path: String): BusUrl {
            val origin = parseOrigin(endpoint)
            return BusUrl(origin, endpointPath(endpoint) + path)
        }

        // Characters OkHttp keeps as they are in a path segment; anything else would need its encoding.
        private const val PLAIN_PATH_CHARS = "-._~!$&'()*+,;=:@"

        /**
         * The endpoint's own path, ending in "/", as OkHttp keeps it before `addPathSegments` (which
         * replaces a trailing empty segment). Enrollment only accepts "" or "/", so the app only ever
         * gets "/"; a path OkHttp would rewrite (a dot segment, an encoded or other character, a
         * query or fragment) is refused rather than sent differently.
         */
        private fun endpointPath(endpoint: String): String {
            val authorityStart = endpoint.indexOf("://") + 3
            val slash = endpoint.indexOf('/', authorityStart)
            require('?' !in endpoint.substring(authorityStart) && '#' !in endpoint.substring(authorityStart)) {
                "Endpoint must not contain a query or fragment."
            }
            if (slash < 0) return "/"
            val segments = endpoint.substring(slash + 1).split('/')
            val kept = if (segments.last().isEmpty()) segments.dropLast(1) else segments
            require(kept.none { it == "." || it == ".." }) { "Endpoint path is not supported." }
            require(kept.all { segment -> segment.all { it.isAsciiLetterOrDigit() || it in PLAIN_PATH_CHARS } }) {
                "Endpoint path is not supported."
            }
            return kept.joinToString("") { "/$it" } + "/"
        }

        private fun Char.isAsciiLetterOrDigit() = this in 'a'..'z' || this in 'A'..'Z' || this in '0'..'9'

        private const val QUERY_COMPONENT_ENCODE_SET = " !\"#$&'(),/:;<=>?@[]\\^`{|}~"
        private const val HEX = "0123456789ABCDEF"

        /** OkHttp's `canonicalize(encodeSet = QUERY_COMPONENT_ENCODE_SET, plusIsSpace = true)`. */
        internal fun canonicalizeQueryComponent(value: String): String {
            val out = StringBuilder()
            var i = 0
            while (i < value.length) {
                val c = value[i]
                val pairLength = if (c.isHighSurrogate() && i + 1 < value.length && value[i + 1].isLowSurrogate()) 2 else 1
                val unit = value.substring(i, i + pairLength)
                val code = c.code
                when {
                    c == '+' -> out.append("%2B")
                    pairLength == 2 || code < 0x20 || code >= 0x7f || c in QUERY_COMPONENT_ENCODE_SET || c == '%' -> {
                        for (byte in Utf8.encode(unit)) {
                            val b = byte.toInt() and 0xff
                            out.append('%').append(HEX[b shr 4]).append(HEX[b and 0xf])
                        }
                    }
                    else -> out.append(c)
                }
                i += pairLength
            }
            return out.toString()
        }

        // "scheme://host[:port]" with an optional "/": the only endpoints enrollment accepts.
        private fun parseOrigin(endpoint: String): String {
            val schemeEnd = endpoint.indexOf("://")
            require(schemeEnd > 0) { "Expected URL scheme 'http' or 'https' but no colon was found" }
            val scheme = endpoint.substring(0, schemeEnd).lowercase()
            require(scheme == "https" || scheme == "http") {
                "Expected URL scheme 'http' or 'https' but was '${endpoint.substring(0, schemeEnd)}'"
            }
            val authorityStart = schemeEnd + 3
            val authorityEnd = endpoint.indexOf('/', authorityStart).let { if (it < 0) endpoint.length else it }
            val authority = endpoint.substring(authorityStart, authorityEnd)
            val portColon = portColonOffset(authority)
            val rawHost = authority.substring(0, portColon)
            val host = canonicalHost(rawHost)
                ?: throw IllegalArgumentException("Invalid URL host: \"$rawHost\"")
            val defaultPort = if (scheme == "https") 443 else 80
            val port = if (portColon + 1 < authority.length) {
                val text = authority.substring(portColon + 1)
                text.toIntOrNull()?.takeIf { it in 1..65535 }
                    ?: throw IllegalArgumentException("Invalid URL port: \"$text\"")
            } else {
                defaultPort
            }
            val hostText = if (':' in host) "[$host]" else host
            return if (port == defaultPort) "$scheme://$hostText" else "$scheme://$hostText:$port"
        }

        private fun portColonOffset(authority: String): Int {
            var i = 0
            while (i < authority.length) {
                when (authority[i]) {
                    '[' -> {
                        while (++i < authority.length) {
                            if (authority[i] == ']') break
                        }
                    }
                    ':' -> return i
                }
                i++
            }
            return authority.length
        }

        private fun canonicalHost(host: String): String? {
            if (':' in host) {
                val inner = if (host.startsWith("[") && host.endsWith("]")) host.substring(1, host.length - 1) else host
                val address = decodeIpv6(inner) ?: return null
                val mapped = (0 until 10).all { address[it].toInt() == 0 } &&
                    address[10].toInt() == -1 && address[11].toInt() == -1
                return if (mapped) {
                    (12 until 16).joinToString(".") { (address[it].toInt() and 0xff).toString() }
                } else {
                    inet6AddressToAscii(address)
                }
            }
            // IDN.toASCII on the ASCII hosts enrollment accepts: each label at most 63 characters.
            val labels = host.removeSuffix(".").split('.')
            if (labels.any { it.length > 63 }) return null
            val result = host.lowercase()
            if (result.isEmpty()) return null
            if (result.any { it <= '\u001f' || it >= '\u007f' || it in " #%/:?@[\\]" }) return null
            return result
        }

        private fun decodeIpv6(input: String): ByteArray? {
            val address = ByteArray(16)
            var b = 0
            var compress = -1
            var groupOffset = -1
            var i = 0
            val limit = input.length
            while (i < limit) {
                if (b == address.size) return null
                if (i + 2 <= limit && input.startsWith("::", i)) {
                    if (compress != -1) return null
                    i += 2
                    b += 2
                    compress = b
                    if (i == limit) break
                } else if (b != 0) {
                    if (input.startsWith(":", i)) {
                        i++
                    } else if (input.startsWith(".", i)) {
                        if (!decodeIpv4Suffix(input, groupOffset, limit, address, b - 2)) return null
                        b += 2
                        break
                    } else {
                        return null
                    }
                }
                var value = 0
                groupOffset = i
                while (i < limit) {
                    val digit = input[i].digitToIntOrNull(16)?.takeIf { input[i].code < 128 } ?: break
                    value = (value shl 4) + digit
                    i++
                }
                val groupLength = i - groupOffset
                if (groupLength == 0 || groupLength > 4) return null
                address[b++] = ((value ushr 8) and 0xff).toByte()
                address[b++] = (value and 0xff).toByte()
            }
            if (b != address.size) {
                if (compress == -1) return null
                address.copyInto(address, address.size - (b - compress), compress, b)
                address.fill(0, compress, compress + (address.size - b))
            }
            return address
        }

        private fun decodeIpv4Suffix(input: String, pos: Int, limit: Int, address: ByteArray, addressOffset: Int): Boolean {
            var b = addressOffset
            var i = pos
            while (i < limit) {
                if (b == address.size) return false
                if (b != addressOffset) {
                    if (input[i] != '.') return false
                    i++
                }
                var value = 0
                val groupOffset = i
                while (i < limit) {
                    val c = input[i]
                    if (c < '0' || c > '9') break
                    if (value == 0 && groupOffset != i) return false
                    value = value * 10 + (c - '0')
                    if (value > 255) return false
                    i++
                }
                if (i - groupOffset == 0) return false
                address[b++] = value.toByte()
            }
            return b == addressOffset + 4
        }

        private fun inet6AddressToAscii(address: ByteArray): String {
            var longestRunOffset = -1
            var longestRunLength = 0
            var i = 0
            while (i < address.size) {
                val currentRunOffset = i
                while (i < 16 && address[i].toInt() == 0 && address[i + 1].toInt() == 0) i += 2
                val currentRunLength = i - currentRunOffset
                if (currentRunLength > longestRunLength && currentRunLength >= 4) {
                    longestRunOffset = currentRunOffset
                    longestRunLength = currentRunLength
                }
                i += 2
            }
            val result = StringBuilder()
            i = 0
            while (i < address.size) {
                if (i == longestRunOffset) {
                    result.append(':')
                    i += longestRunLength
                    if (i == 16) result.append(':')
                } else {
                    if (i > 0) result.append(':')
                    val group = ((address[i].toInt() and 0xff) shl 8) or (address[i + 1].toInt() and 0xff)
                    result.append(group.toString(16))
                    i += 2
                }
            }
            return result.toString()
        }
    }
}
