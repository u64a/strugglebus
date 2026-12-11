package com.strugglebus.shared.enrollment

import com.strugglebus.shared.network.BusUrl
import io.ktor.http.URLProtocol
import io.ktor.http.Url
import io.ktor.http.parseUrl

/**
 * The bus's endpoint as enrollment accepts it: "https://" [host], an optional port, nothing else.
 * [host] is worked out once, here, in lower case and without a trailing dot; it is what the
 * session keeps, what the pinned client is made for, and what every request is built from.
 */
internal data class BusEndpoint(val endpoint: String, val host: String) {
    companion object {
        /**
         * Android's endpoint rules, in its order, on Ktor's [Url], then the single host. The
         * endpoint is refused unless Ktor's reading, the raw text's authority and the request
         * URLs built from it all give that same host. Refusals are [IllegalArgumentException]s.
         */
        fun of(rawEndpoint: String): BusEndpoint {
            require(rawEndpoint == rawEndpoint.trim()) { "Endpoint is malformed." }
            val scheme = SCHEME.find(rawEndpoint)?.groupValues?.get(1)
            require(scheme != null && rawEndpoint.all(::isUriChar)) { "Endpoint is not a valid HTTPS URL." }
            require(scheme.equals("https", ignoreCase = true)) { "Endpoint must use HTTPS." }

            val afterScheme = rawEndpoint.substring(scheme.length + 1)
            require(afterScheme.startsWith("//")) { "Endpoint authority is invalid." }
            val rest = afterScheme.substring(2)
            val authorityEnd = rest.indexOfAny(charArrayOf('/', '?', '#')).let { if (it < 0) rest.length else it }
            val authority = rest.substring(0, authorityEnd)
            val rawHost = authority.substringBefore(':')
            require(rawHost.isNotEmpty()) { "Endpoint authority is invalid." }
            // An IPv6 literal: refused before its colons can be read as a port.
            require(!authority.startsWith('[')) { "Endpoint host is not supported." }
            val url = parseUrl(rawEndpoint)?.takeIf { it.protocol == URLProtocol.HTTPS }
                ?: throw IllegalArgumentException("Endpoint is not a valid HTTPS URL.")
            require(
                rawHost.isNotEmpty() && '@' !in authority && url.user == null && url.password == null &&
                    url.host.isNotBlank(),
            ) { "Endpoint authority is invalid." }

            val tail = rest.substring(authorityEnd)
            require('?' !in tail && '#' !in tail && url.encodedQuery.isEmpty() && url.encodedFragment.isEmpty()) {
                "Endpoint must not contain a query or fragment."
            }
            require((tail.isEmpty() || tail == "/") && url.encodedPath in setOf("", "/")) {
                "Endpoint must not contain a path."
            }

            val port = if (':' in authority) portOf(authority.substringAfter(':')) else null
            require(port == null || port == url.port) { "Endpoint authority is invalid." }

            val host = rawHost.lowercase().removeSuffix(".")
            require(isPlainHost(host)) { "Endpoint host is not supported." }
            val endpoint = "https://$host" + if (port == null || port == HTTPS_PORT) "" else ":$port"
            require(readersAgree(url, endpoint, host)) { "Endpoint host is not supported." }
            return BusEndpoint(endpoint, host)
        }

        private const val HTTPS_PORT = 443
        private val SCHEME = Regex("^([A-Za-z][A-Za-z0-9+.-]*):")

        // RFC 3986's unreserved, reserved and '%' characters; a space, a backslash, a control
        // character or anything outside ASCII makes the endpoint not a URL at all.
        private const val URI_PUNCTUATION = "-._~:/?#[]@!$&'()*+,;=%"

        private fun isUriChar(c: Char): Boolean =
            c in 'a'..'z' || c in 'A'..'Z' || c in '0'..'9' || c in URI_PUNCTUATION

        /** "1" to "65535" in decimal digits only; anything else is refused. */
        private fun portOf(text: String): Int {
            val port = text.takeIf { it.length in 1..5 && it.all { c -> c in '0'..'9' } }?.toInt()
            require(port != null && port in 1..65535) { "Endpoint authority is invalid." }
            return port
        }

        /**
         * A DNS name of letters, digits and hyphens (so no IDN, no '%', no underscore), or a
         * dotted-quad IPv4 address with no leading zeros. IPv6 literals are refused: their
         * bracketed and bare forms differ between readers.
         */
        internal fun isPlainHost(host: String): Boolean {
            if (host.isEmpty() || host.length > 253) return false
            val labels = host.split('.')
            // As in RFC 2396 (java.net.URI), a name's last label starts with a letter; otherwise it is an address.
            if (labels.last().firstOrNull() in '0'..'9') return isDottedQuad(labels)
            return labels.all { label ->
                label.length in 1..63 && !label.startsWith('-') && !label.endsWith('-') &&
                    label.all { it in 'a'..'z' || it in '0'..'9' || it == '-' }
            }
        }

        private fun isDottedQuad(labels: List<String>): Boolean = labels.size == 4 && labels.all { label ->
            label.length in 1..3 && label.all { it in '0'..'9' } && (label == "0" || !label.startsWith('0')) &&
                label.toInt() <= 255
        }

        /** Ktor's host for the raw and the stored endpoint, and for a request URL built from it, are all [host]. */
        private fun readersAgree(url: Url, endpoint: String, host: String): Boolean {
            fun normal(value: String?) = value?.lowercase()?.removeSuffix(".")
            val request = runCatching { BusUrl.of(endpoint, host, "api/mobile/status").toString() }.getOrNull()
                ?: return false
            return normal(url.host) == host &&
                parseUrl(endpoint)?.host == host &&
                parseUrl(request)?.host == host
        }
    }
}
