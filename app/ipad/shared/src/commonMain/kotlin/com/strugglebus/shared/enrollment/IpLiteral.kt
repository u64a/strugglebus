package com.strugglebus.shared.enrollment

/**
 * A strict check for the IP address literals of an enrolment payload's `bus_ips` (B-130), written
 * here from RFC 4291 and the dotted-quad form; no platform resolver or JDK code takes part.
 *
 * - IPv4: exactly four decimal parts of 0 to 255, with no leading zeros, signs or spaces.
 * - IPv6: up to eight groups of one to four hex digits, at most one `::`, and optionally a final
 *   IPv4 dotted quad standing for the last two groups. No brackets, zone (`%`), prefix or port.
 *
 * Nothing else is accepted: no names, no ports, no surrounding space.
 */
object IpLiteral {
    const val MAX_BUS_IPS = 4

    fun isValid(text: String): Boolean = isIpv4(text) || isIpv6(text)

    /**
     * [values] as a payload's or a status answer's `bus_ips`: only the valid literals, kept as given
     * and in order, without repeats, at most [MAX_BUS_IPS]. Anything else is dropped, so the result
     * may be empty (B-130, as amended by u64-security's read: drop, don't refuse).
     */
    fun validBusIps(values: List<String?>): List<String> =
        values.filterNotNull().filter(::isValid).distinct().take(MAX_BUS_IPS)

    fun isIpv4(text: String): Boolean {
        val parts = text.split('.')
        return parts.size == 4 && parts.all(::isIpv4Part)
    }

    fun isIpv6(text: String): Boolean {
        if (text.isEmpty() || text.length > MAX_IPV6_LENGTH) return false
        val gap = text.indexOf("::")
        if (gap >= 0 && text.indexOf("::", gap + 1) >= 0) return false
        if (gap < 0) return groupCount(text) == 8
        val head = text.substring(0, gap)
        val tail = text.substring(gap + 2)
        // The IPv4 tail may only end the address, so it belongs to the tail when there is one.
        val headGroups = if (head.isEmpty()) 0 else groupCount(head, allowIpv4 = false)
        val tailGroups = if (tail.isEmpty()) 0 else groupCount(tail)
        if (headGroups < 0 || tailGroups < 0) return false
        // "::" stands for at least one group of zeros.
        return headGroups + tailGroups <= 7
    }

    /** How many 16-bit groups [text] holds, or -1 when it isn't a run of groups separated by single colons. */
    private fun groupCount(text: String, allowIpv4: Boolean = true): Int {
        val groups = text.split(':')
        var count = 0
        for ((index, group) in groups.withIndex()) {
            count += when {
                isHexGroup(group) -> 1
                allowIpv4 && index == groups.lastIndex && isIpv4(group) -> 2
                else -> return -1
            }
        }
        return count
    }

    private fun isHexGroup(group: String): Boolean =
        group.length in 1..4 && group.all { it in '0'..'9' || it in 'a'..'f' || it in 'A'..'F' }

    private fun isIpv4Part(part: String): Boolean {
        if (part.isEmpty() || part.length > 3 || !part.all { it in '0'..'9' }) return false
        if (part.length > 1 && part[0] == '0') return false
        return part.toInt() <= 255
    }

    // Six groups of four hex digits, six colons and a 15-character dotted quad.
    private const val MAX_IPV6_LENGTH = 45
}
