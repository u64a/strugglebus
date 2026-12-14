package com.strugglebus.shared.network

/** What a failed connection to the bus was, in plain words, and whether it can have sent anything. */
enum class ConnectionFailureKind(val text: String, val beforeSending: Boolean) {
    HOST_NOT_FOUND("Couldn't find the bus by name.", true),
    CANNOT_CONNECT("Couldn't connect to the bus.", true),
    CERTIFICATE_REFUSED("The bus's certificate wasn't accepted.", true),
    SECURE_CONNECTION_FAILED("Couldn't set up a secure connection to the bus.", true),
    OFFLINE("This iPad isn't connected to a network.", true),

    /** Before or after sending: [ConnectionFailure.neverSent] decides. */
    TIMED_OUT("Timed out connecting to the bus.", false),
    CONNECTION_LOST("The connection to the bus was lost.", false),
    UNKNOWN("The connection to the bus failed.", false),
}

/**
 * A connection failure as the platform reported it: its [kind] and the underlying error's [domain]
 * and [code] (e.g. `NSURLErrorDomain -1001`). Never the error's description, which can carry the URL.
 * [refusal] is why our certificate check refused the bus, when it did.
 */
data class ConnectionFailure(
    val kind: ConnectionFailureKind,
    val domain: String? = null,
    val code: Long? = null,
    val refusal: String? = null,
) {
    /** `NSURLErrorDomain -1001`, or null when the platform gave no error code. */
    val diagnostic: String? get() = if (domain != null && code != null) "$domain $code" else null

    /** The plain words for the failure, with the certificate check's reason when there is one. */
    val text: String get() = refusal?.let { "${kind.text.removeSuffix(".")}: $it." } ?: kind.text

    /**
     * Whether the request certainly never reached the bus. A timeout counts only when the client
     * had not yet accepted the bus's certificate ([trustAccepted] false): until then no request
     * can have been sent over it.
     */
    fun neverSent(trustAccepted: Boolean?): Boolean =
        if (kind == ConnectionFailureKind.TIMED_OUT) trustAccepted == false else kind.beforeSending
}

/** What the platform's HTTP engine says [failure] was; [ConnectionFailureKind.UNKNOWN] when it can't tell. */
expect fun classifyConnectionFailure(failure: Throwable): ConnectionFailure
