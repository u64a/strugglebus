package com.strugglebus.shared.network

import com.strugglebus.shared.text.Utf8

/**
 * The bus's URLs, built as the Android app's OkHttp `HttpUrl` builds them, so both apps ask for
 * byte-identical requests: the enrolled origin, a fixed route and query parameters. The host is
 * the one enrollment worked out and the session keeps; the endpoint is never parsed for it again.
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
        /** The bus route [path] ("api/mobile/…") at the enrolled [host], on the port the [endpoint] names. */
        fun of(endpoint: String, host: String, path: String): BusUrl = BusUrl(origin(endpoint, host), "/$path")

        /**
         * "https://[host]" and the endpoint's port unless it is 443. The endpoint must be exactly
         * that origin (as enrollment stores it, perhaps with a "/"); anything else is refused.
         */
        private fun origin(endpoint: String, host: String): String {
            val prefix = "https://$host"
            require(host.isNotEmpty() && endpoint.startsWith(prefix)) { "Endpoint does not match the enrolled host." }
            val port = endpoint.substring(prefix.length).removeSuffix("/")
            if (port.isEmpty()) return prefix
            val number = port.takeIf { it.length in 2..6 && it[0] == ':' }?.substring(1)
                ?.takeIf { digits -> digits.all { it in '0'..'9' } }?.toInt()
            require(number != null && number in 1..65535) { "Endpoint does not match the enrolled host." }
            return if (number == 443) prefix else "$prefix:$number"
        }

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
    }
}
