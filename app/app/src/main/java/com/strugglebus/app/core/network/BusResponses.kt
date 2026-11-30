package com.strugglebus.app.core.network

import com.squareup.moshi.Moshi
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Response

/**
 * What the user is told when the bus refuses a request: the bus's own `detail` when it sent a
 * readable one, otherwise the HTTP status. Both clients read error bodies through this one class.
 */
internal class ErrorDetails(moshi: Moshi) {
    private val errorAdapter = moshi.adapter(ErrorWire::class.java)

    fun of(response: Response): String = describe(response.body?.string(), response.code)

    /** [raw] is the error body as sent; a body that is missing, not JSON, or has no text detail falls back. */
    fun describe(raw: String?, statusCode: Int): String =
        readDetail(raw.orEmpty())?.takeIf { it.isNotBlank() } ?: "Request failed with HTTP $statusCode."

    // A 422 from the framework carries `detail` as a list, which does not read as text.
    private fun readDetail(raw: String): String? =
        runCatching { errorAdapter.fromJson(raw)?.detail }.getOrNull()
}

/** Reads a successful answer's body with [parser]; a missing or JSON-null body is an error. */
internal fun <T> parseBody(response: Response, parser: (String) -> T?): T {
    val raw = response.body?.string() ?: error("Response has no body.")
    return parser(raw) ?: error("Response body is empty.")
}

/** The bus route [path] under the enrolled [endpoint]. */
internal fun endpointUrl(endpoint: String, path: String): HttpUrl =
    endpoint.toHttpUrl().newBuilder().addPathSegments(path).build()
