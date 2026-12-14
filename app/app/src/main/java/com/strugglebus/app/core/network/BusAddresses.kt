package com.strugglebus.app.core.network

import com.strugglebus.app.core.security.StoredMobileSession
import okhttp3.Call
import okhttp3.Dns
import okhttp3.EventListener
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import java.net.ConnectException
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.NoRouteToHostException
import java.net.Proxy
import java.net.SocketTimeoutException
import java.net.URI
import java.net.UnknownHostException
import java.security.cert.CertPathValidatorException
import java.security.cert.CertificateException
import javax.net.ssl.SSLPeerUnverifiedException

/**
 * The bus's own IP addresses (`bus_ips`, enrollment version 2), saved for when the phone can't
 * resolve the bus's name (Private DNS, a VPN). Only IP literals: never a name, a port or a zone.
 */
object BusIps {
    const val MAX = 4

    private val IPV4 = Regex("""(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(\.(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}""")
    private val IPV6_TEXT = Regex("[0-9A-Fa-f:][0-9A-Fa-f:.]*")

    /** The address [text] spells, or null when it is not an IP literal. Never looks a name up. */
    fun literal(text: String): InetAddress? = when {
        IPV4.matches(text) -> InetAddress.getByAddress(text.split('.').map { it.toInt().toByte() }.toByteArray())
        ':' in text && IPV6_TEXT.matches(text) && "https://[$text]/".toHttpUrlOrNull() != null ->
            runCatching { InetAddress.getByName(text) }.getOrNull()
        else -> null
    }

    /**
     * The entries of [ips] worth keeping: the valid IP literals, first [MAX] of them. Anything
     * else is dropped, never refused; none left simply means no fallback.
     */
    fun usable(ips: List<String>): List<String> = ips.filter { literal(it) != null }.distinct().take(MAX)
}

/** The addresses the fallback answered with; its type tells them apart from the system's answer. */
class SavedAddressList(private val addresses: List<InetAddress>) : List<InetAddress> by addresses {
    override fun equals(other: Any?): Boolean = addresses == other
    override fun hashCode(): Int = addresses.hashCode()
    override fun toString(): String = addresses.toString()
}

/** The saved addresses for one bus, used only for [host], the name in the bus's endpoint. */
class SavedBusIps(host: String, ips: List<String>) {
    val host: String = host.lowercase()
    val addresses: List<InetAddress> = SavedAddressList(BusIps.usable(ips).mapNotNull(BusIps::literal))

    companion object {
        /** The saved addresses for [endpoint]'s host, or null when there are none to fall back to. */
        fun forEndpoint(endpoint: String, ips: List<String>): SavedBusIps? {
            if (ips.isEmpty()) return null
            val host = runCatching { URI(endpoint).host }.getOrNull() ?: return null
            return SavedBusIps(host, ips).takeIf { it.addresses.isNotEmpty() }
        }
    }
}

/**
 * Resolves names as the system does. Only when the system can't find the bus's own name does it
 * answer with the bus's saved addresses; any other name gets the system's answer alone. TLS is
 * not touched: the connection still checks the certificate against the bus's name, so an address
 * now held by something else is refused, and a TLS failure never leads here.
 */
class BusFallbackDns(private val system: Dns = Dns.SYSTEM) : Dns {
    @Volatile
    var saved: SavedBusIps? = null

    override fun lookup(hostname: String): List<InetAddress> {
        val fallback = saved?.takeIf { it.host == hostname.lowercase() }
            ?: return system.lookup(hostname)
        val resolved = try {
            system.lookup(hostname)
        } catch (_: UnknownHostException) {
            return fallback.addresses
        }
        return resolved.ifEmpty { fallback.addresses }
    }
}

/**
 * Logs each connection made by a saved address, with the host name and the address (nothing
 * secret), so that a DNS outage shows in the log. One listener per call.
 */
class SavedAddressConnectLog(private val log: (String) -> Unit) : EventListener() {
    @Volatile
    private var bySavedAddress = false

    override fun dnsEnd(call: Call, domainName: String, inetAddressList: List<InetAddress>) {
        bySavedAddress = inetAddressList is SavedAddressList
    }

    override fun connectStart(call: Call, inetSocketAddress: InetSocketAddress, proxy: Proxy) {
        if (bySavedAddress) {
            log("${call.request().url.host} did not resolve; connecting by saved address ${inetSocketAddress.address.hostAddress}")
        }
    }
}

/** The saved addresses this session may fall back to, for its endpoint's host name only. */
fun StoredMobileSession.savedIps(): SavedBusIps? = SavedBusIps.forEndpoint(endpoint, busIps)

/** Why a connection to the bus failed, in the three ways the user is told apart. */
enum class ConnectionFailure {
    NAME_NOT_FOUND,
    UNREACHABLE,
    CERTIFICATE_REFUSED,
    ;

    companion object {
        /**
         * Which of the three [failure] is, or null when it is none of them. OkHttp throws the
         * last route's failure with the earlier routes' attached as suppressed; every attempt
         * counts. A refused certificate on any of them wins; otherwise, if any attempt reached
         * the bus and was then dropped, it is a plain interruption (null), as it always was.
         */
        fun of(failure: Throwable): ConnectionFailure? {
            val attempts = (listOf(failure) + failure.suppressed).map(::ofAttempt)
            return when {
                CERTIFICATE_REFUSED in attempts -> CERTIFICATE_REFUSED
                null in attempts -> null
                NAME_NOT_FOUND in attempts -> NAME_NOT_FOUND
                else -> UNREACHABLE
            }
        }

        private fun ofAttempt(failure: Throwable): ConnectionFailure? {
            val chain = generateSequence(failure) { it.cause }.take(MAX_CAUSES).toList()
            return when {
                chain.any { it is SSLPeerUnverifiedException || it is CertificateException || it is CertPathValidatorException } ->
                    CERTIFICATE_REFUSED
                chain.any { it is UnknownHostException } -> NAME_NOT_FOUND
                chain.any { it is ConnectException || it is NoRouteToHostException || it is SocketTimeoutException } ->
                    UNREACHABLE
                else -> null
            }
        }

        private const val MAX_CAUSES = 10
    }
}
