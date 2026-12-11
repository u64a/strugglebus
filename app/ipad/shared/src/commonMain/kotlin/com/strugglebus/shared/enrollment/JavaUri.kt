package com.strugglebus.shared.enrollment

import com.strugglebus.shared.text.Utf8

/** The parse failure java.net.URISyntaxException reports, with its message. */
class UriSyntaxException(val input: String, val reason: String, val index: Int = -1) :
    IllegalArgumentException(
        if (index > -1) "$reason at index $index: $input" else "$reason: $input",
    )

/**
 * A port of `java.net.URI(String)`'s parser (RFC 2396 with the JDK's deviations), giving the
 * components the enrollment parser checks exactly as the Android app reads them.
 */
internal class JavaUri private constructor(private val input: String) {
    var scheme: String? = null
        private set
    private var rawUserInfo: String? = null
    var host: String? = null
        private set
    var port: Int = -1
        private set
    private var rawPath: String? = null
    private var rawQuery: String? = null
    private var rawFragment: String? = null

    val userInfo: String? get() = rawUserInfo?.let(::decode)
    val path: String? get() = rawPath?.let(::decode)
    val query: String? get() = rawQuery?.let(::decode)
    val fragment: String? get() = rawFragment?.let(::decode)

    companion object {
        fun parse(input: String): JavaUri = JavaUri(input).also { it.parse() }

        private fun lowMask(chars: String): Long = chars.fold(0L) { mask, c -> if (c.code < 64) mask or (1L shl c.code) else mask }
        private fun highMask(chars: String): Long =
            chars.fold(0L) { mask, c -> if (c.code in 64..127) mask or (1L shl (c.code - 64)) else mask }

        private const val L_DIGIT = 0x3FF000000000000L
        private const val H_DIGIT = 0L
        private const val L_ALPHA = 0L
        private const val H_ALPHA = 0x7FFFFFEL or 0x7FFFFFE00000000L
        private const val L_ALPHANUM = L_DIGIT or L_ALPHA
        private const val H_ALPHANUM = H_DIGIT or H_ALPHA
        private const val L_HEX = L_DIGIT
        private const val H_HEX = 0x7E0000007EL
        private val L_MARK = lowMask("-_.!~*'()")
        private val H_MARK = highMask("-_.!~*'()")
        private val L_UNRESERVED = L_ALPHANUM or L_MARK
        private val H_UNRESERVED = H_ALPHANUM or H_MARK
        private val L_RESERVED = lowMask(";/?:@&=+$,[]")
        private val H_RESERVED = highMask(";/?:@&=+$,[]")
        private const val L_ESCAPED = 1L
        private const val H_ESCAPED = 0L
        private val L_URIC = L_RESERVED or L_UNRESERVED or L_ESCAPED
        private val H_URIC = H_RESERVED or H_UNRESERVED or H_ESCAPED
        private val L_PCHAR = L_UNRESERVED or L_ESCAPED or lowMask(":@&=+$,")
        private val H_PCHAR = H_UNRESERVED or H_ESCAPED or highMask(":@&=+$,")
        private val L_PATH = L_PCHAR or lowMask(";/")
        private val H_PATH = H_PCHAR or highMask(";/")
        private val L_DASH = lowMask("-")
        private val H_DASH = highMask("-")
        private val L_DOT = lowMask(".")
        private val H_DOT = highMask(".")
        private val L_USERINFO = L_UNRESERVED or L_ESCAPED or lowMask(";:&=+$,")
        private val H_USERINFO = H_UNRESERVED or H_ESCAPED or highMask(";:&=+$,")
        private val L_REG_NAME = L_UNRESERVED or L_ESCAPED or lowMask("$,;:@&=+")
        private val H_REG_NAME = H_UNRESERVED or H_ESCAPED or highMask("$,;:@&=+")
        private val L_SERVER = L_USERINFO or L_ALPHANUM or L_DASH or lowMask(".:@[]")
        private val H_SERVER = H_USERINFO or H_ALPHANUM or H_DASH or highMask(".:@[]")
        private val L_SERVER_PERCENT = L_SERVER or lowMask("%")
        private val H_SERVER_PERCENT = H_SERVER or highMask("%")
        private val L_SCHEME = L_ALPHA or L_DIGIT or lowMask("+-.")
        private val H_SCHEME = H_ALPHA or H_DIGIT or highMask("+-.")
        private val L_SCOPE_ID = L_ALPHANUM or lowMask("_.")
        private val H_SCOPE_ID = H_ALPHANUM or highMask("_.")

        private fun match(c: Char, lowMask: Long, highMask: Long): Boolean = when {
            c.code == 0 -> false
            c.code < 64 -> ((1L shl c.code) and lowMask) != 0L
            c.code < 128 -> ((1L shl (c.code - 64)) and highMask) != 0L
            else -> false
        }

        /** URI.decode: %XX sequences as UTF-8, malformed bytes replaced. */
        private fun decode(s: String): String {
            if (s.indexOf('%') < 0) return s
            val out = StringBuilder()
            var i = 0
            while (i < s.length) {
                if (s[i] != '%') {
                    out.append(s[i++])
                    continue
                }
                val bytes = ArrayList<Byte>()
                while (i < s.length && s[i] == '%') {
                    bytes.add(s.substring(i + 1, i + 3).toInt(16).toByte())
                    i += 3
                }
                out.append(Utf8.decode(bytes.toByteArray()))
            }
            return out.toString()
        }

        // Character.isSpaceChar: Unicode Zs, Zl and Zp.
        private fun isSpaceChar(c: Char): Boolean = when (c.category) {
            CharCategory.SPACE_SEPARATOR, CharCategory.LINE_SEPARATOR, CharCategory.PARAGRAPH_SEPARATOR -> true
            else -> false
        }

        private fun isIsoControl(c: Char): Boolean = c.code <= 0x1f || c.code in 0x7f..0x9f
    }

    private var requireServerAuthority = false
    private var ipv6ByteCount = 0

    private fun fail(reason: String): Nothing = throw UriSyntaxException(input, reason)
    private fun fail(reason: String, p: Int): Nothing = throw UriSyntaxException(input, reason, p)
    private fun failExpecting(expected: String, p: Int): Nothing = fail("Expected $expected", p)

    private fun at(start: Int, end: Int, c: Char): Boolean = start < end && input[start] == c
    private fun at(start: Int, end: Int, s: String): Boolean {
        if (s.length > end - start) return false
        return input.startsWith(s, start)
    }

    private fun scan(start: Int, end: Int, c: Char): Int = if (start < end && input[start] == c) start + 1 else start

    private fun scan(start: Int, end: Int, err: String, stop: String): Int {
        var p = start
        while (p < end) {
            val c = input[p]
            if (err.indexOf(c) >= 0) return -1
            if (stop.indexOf(c) >= 0) break
            p++
        }
        return p
    }

    private fun scan(start: Int, end: Int, stop: String): Int {
        var p = start
        while (p < end) {
            if (stop.indexOf(input[p]) >= 0) break
            p++
        }
        return p
    }

    private fun scanEscape(start: Int, n: Int, first: Char): Int {
        if (first == '%') {
            if (start + 3 <= n && match(input[start + 1], L_HEX, H_HEX) && match(input[start + 2], L_HEX, H_HEX)) {
                return start + 3
            }
            fail("Malformed escape pair", start)
        } else if (first.code > 128 && !isSpaceChar(first) && !isIsoControl(first)) {
            return start + 1
        }
        return start
    }

    private fun scan(start: Int, n: Int, lowMask: Long, highMask: Long): Int {
        var p = start
        while (p < n) {
            val c = input[p]
            if (match(c, lowMask, highMask)) {
                p++
                continue
            }
            if ((lowMask and L_ESCAPED) != 0L) {
                val q = scanEscape(p, n, c)
                if (q > p) {
                    p = q
                    continue
                }
            }
            break
        }
        return p
    }

    private fun checkChars(start: Int, end: Int, lowMask: Long, highMask: Long, what: String) {
        val p = scan(start, end, lowMask, highMask)
        if (p < end) fail("Illegal character in $what", p)
    }

    private fun checkChar(p: Int, lowMask: Long, highMask: Long, what: String) = checkChars(p, p + 1, lowMask, highMask, what)

    private fun parse() {
        val n = input.length
        var p = scan(0, n, "/?#", ":")
        if (p >= 0 && at(p, n, ':')) {
            if (p == 0) failExpecting("scheme name", 0)
            checkChar(0, L_ALPHA, H_ALPHA, "scheme name")
            checkChars(1, p, L_SCHEME, H_SCHEME, "scheme name")
            scheme = input.substring(0, p)
            p++
            if (at(p, n, '/')) {
                p = parseHierarchical(p, n)
            } else {
                val q = scan(p, n, "#")
                if (q <= p) failExpecting("scheme-specific part", p)
                checkChars(p, q, L_URIC, H_URIC, "opaque part")
                p = q
            }
        } else {
            p = parseHierarchical(0, n)
        }
        if (at(p, n, '#')) {
            checkChars(p + 1, n, L_URIC, H_URIC, "fragment")
            rawFragment = input.substring(p + 1, n)
            p = n
        }
        if (p < n) fail("end of URI", p)
    }

    private fun parseHierarchical(start: Int, n: Int): Int {
        var p = start
        if (at(p, n, '/') && at(p + 1, n, '/')) {
            p += 2
            val q = scan(p, n, "/?#")
            if (q > p) {
                p = parseAuthority(p, q)
            } else if (q >= n) {
                failExpecting("authority", p)
            }
        }
        var q = scan(p, n, "?#")
        checkChars(p, q, L_PATH, H_PATH, "path")
        rawPath = input.substring(p, q)
        p = q
        if (at(p, n, '?')) {
            p++
            q = scan(p, n, "#")
            checkChars(p, q, L_URIC, H_URIC, "query")
            rawQuery = input.substring(p, q)
            p = q
        }
        return p
    }

    private fun parseAuthority(start: Int, n: Int): Int {
        val p = start
        var q = p
        var ex: UriSyntaxException? = null
        val serverChars = if (scan(p, n, "]") > p) {
            scan(p, n, L_SERVER_PERCENT, H_SERVER_PERCENT) == n
        } else {
            scan(p, n, L_SERVER, H_SERVER) == n
        }
        val regChars = scan(p, n, L_REG_NAME, H_REG_NAME) == n
        if (regChars && !serverChars) return n

        val skipParseException = !requireServerAuthority && regChars
        if (serverChars) {
            try {
                q = parseServer(p, n, skipParseException)
                if (q < n) {
                    if (skipParseException) {
                        rawUserInfo = null
                        host = null
                        port = -1
                        q = p
                    } else {
                        failExpecting("end of authority", q)
                    }
                }
            } catch (x: UriSyntaxException) {
                rawUserInfo = null
                host = null
                port = -1
                if (requireServerAuthority) throw x
                ex = x
                q = p
            }
        }
        if (q < n) {
            if (regChars) {
                // A registry-based authority, which has no host.
            } else if (ex != null) {
                throw ex
            } else {
                fail("Illegal character in authority", q)
            }
        }
        return n
    }

    private fun parseServer(start: Int, n: Int, skipParseException: Boolean): Int {
        var p = start
        var q = scan(p, n, "/?#", "@")
        if (q >= p && at(q, n, '@')) {
            checkChars(p, q, L_USERINFO, H_USERINFO, "user info")
            rawUserInfo = input.substring(p, q)
            p = q + 1
        }
        if (at(p, n, '[')) {
            p++
            q = scan(p, n, "/?#", "]")
            if (q > p && at(q, n, ']')) {
                val r = scan(p, q, "%")
                if (r > p) {
                    parseIpv6Reference(p, r)
                    if (r + 1 == q) fail("scope id expected")
                    checkChars(r + 1, q, L_SCOPE_ID, H_SCOPE_ID, "scope id")
                } else {
                    parseIpv6Reference(p, q)
                }
                host = input.substring(p - 1, q + 1)
                p = q + 1
            } else {
                failExpecting("closing bracket for IPv6 address", q)
            }
        } else {
            q = parseIpv4Address(p, n)
            if (q <= p) q = parseHostname(p, n, skipParseException)
            p = q
        }
        if (at(p, n, ':')) {
            p++
            q = scan(p, n, "/")
            if (q > p) {
                checkChars(p, q, L_DIGIT, H_DIGIT, "port number")
                port = input.substring(p, q).toIntOrNull() ?: fail("Malformed port number", p)
                p = q
            }
        } else if (p < n && skipParseException) {
            return p
        }
        if (p < n) failExpecting("port number", p)
        return p
    }

    private fun scanByte(start: Int, n: Int): Int {
        val q = scan(start, n, L_DIGIT, H_DIGIT)
        if (q <= start) return q
        val value = input.substring(start, q).toIntOrNull() ?: throw NumberFormatException()
        return if (value > 255) start else q
    }

    private fun scanIpv4Address(start: Int, n: Int, strict: Boolean): Int {
        var p = start
        var q = 0
        val m = scan(p, n, L_DIGIT or L_DOT, H_DIGIT or H_DOT)
        if (m <= p || (strict && m != n)) return -1
        run {
            q = scanByte(p, m); if (q <= p) return@run; p = q
            q = scan(p, m, '.'); if (q <= p) return@run; p = q
            q = scanByte(p, m); if (q <= p) return@run; p = q
            q = scan(p, m, '.'); if (q <= p) return@run; p = q
            q = scanByte(p, m); if (q <= p) return@run; p = q
            q = scan(p, m, '.'); if (q <= p) return@run; p = q
            q = scanByte(p, m); if (q <= p) return@run; p = q
            if (q < m) return@run
            return q
        }
        fail("Malformed IPv4 address", q)
    }

    private fun takeIpv4Address(start: Int, n: Int, expected: String): Int {
        val p = scanIpv4Address(start, n, true)
        if (p <= start) failExpecting(expected, start)
        return p
    }

    private fun parseIpv4Address(start: Int, n: Int): Int {
        var p = try {
            scanIpv4Address(start, n, false)
        } catch (_: UriSyntaxException) {
            return -1
        } catch (_: NumberFormatException) {
            return -1
        }
        if (p > start && p < n && input[p] != ':') p = -1
        if (p > start) host = input.substring(start, p)
        return p
    }

    private fun parseHostname(start: Int, n: Int, skipParseException: Boolean): Int {
        var p = start
        var q: Int
        var l = -1
        do {
            q = scan(p, n, L_ALPHANUM, H_ALPHANUM)
            if (q <= p) break
            l = p
            p = q
            q = scan(p, n, L_ALPHANUM or L_DASH, H_ALPHANUM or H_DASH)
            if (q > p) {
                if (input[q - 1] == '-') fail("Illegal character in hostname", q - 1)
                p = q
            }
            q = scan(p, n, '.')
            if (q <= p) break
            p = q
        } while (p < n)

        if (p < n && !at(p, n, ':')) {
            if (skipParseException) return p
            fail("Illegal character in hostname", p)
        }
        if (l < 0) failExpecting("hostname", start)
        if (l > start && !match(input[l], L_ALPHA, H_ALPHA)) fail("Illegal character in hostname", l)
        host = input.substring(start, p)
        return p
    }

    private fun parseIpv6Reference(start: Int, n: Int): Int {
        var p = start
        var compressedZeros = false
        val q = scanHexSeq(p, n)
        if (q > p) {
            p = q
            if (at(p, n, "::")) {
                compressedZeros = true
                p = scanHexPost(p + 2, n)
            } else if (at(p, n, ':')) {
                p = takeIpv4Address(p + 1, n, "IPv4 address")
                ipv6ByteCount += 4
            }
        } else if (at(p, n, "::")) {
            compressedZeros = true
            p = scanHexPost(p + 2, n)
        }
        if (p < n) fail("Malformed IPv6 address", start)
        if (ipv6ByteCount > 16) fail("IPv6 address too long", start)
        if (!compressedZeros && ipv6ByteCount < 16) fail("IPv6 address too short", start)
        if (compressedZeros && ipv6ByteCount == 16) fail("Malformed IPv6 address", start)
        return p
    }

    private fun scanHexPost(start: Int, n: Int): Int {
        var p = start
        if (p == n) return p
        val q = scanHexSeq(p, n)
        if (q > p) {
            p = q
            if (at(p, n, ':')) {
                p++
                p = takeIpv4Address(p, n, "hex digits or IPv4 address")
                ipv6ByteCount += 4
            }
        } else {
            p = takeIpv4Address(p, n, "hex digits or IPv4 address")
            ipv6ByteCount += 4
        }
        return p
    }

    private fun scanHexSeq(start: Int, n: Int): Int {
        var p = start
        var q = scan(p, n, L_HEX, H_HEX)
        if (q <= p) return -1
        if (at(q, n, '.')) return -1
        if (q > p + 4) fail("IPv6 hexadecimal digit sequence too long", p)
        ipv6ByteCount += 2
        p = q
        while (p < n) {
            if (!at(p, n, ':')) break
            if (at(p + 1, n, ':')) break
            p++
            q = scan(p, n, L_HEX, H_HEX)
            if (q <= p) failExpecting("digits for an IPv6 address", p)
            if (at(q, n, '.')) {
                p--
                break
            }
            if (q > p + 4) fail("IPv6 hexadecimal digit sequence too long", p)
            ipv6ByteCount += 2
            p = q
        }
        return p
    }
}
