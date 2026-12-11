package com.strugglebus.shared.network

import com.strugglebus.shared.json.WireJson
import com.strugglebus.shared.text.Utf8
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.readRawBytes
import io.ktor.http.HttpHeaders

/**
 * What the user is told when the bus refuses a request: the bus's own `detail` when it sent a
 * readable one, otherwise the HTTP status. Both kinds of call read error bodies through this.
 */
internal object ErrorDetails {
    suspend fun of(response: HttpResponse): String = describe(response.bodyText(), response.status.value)

    /** The exception for a refused request, which says when the refusal ends this device's credential. */
    suspend fun failure(response: HttpResponse): ApiException {
        val detail = of(response)
        val code = response.status.value
        return if (endsCredential(code, response.lastHeader(HttpHeaders.WWWAuthenticate))) {
            CredentialEndedException(detail)
        } else {
            ApiException(detail, code)
        }
    }

    /** [raw] is the error body as sent; a body that is missing, not JSON, or has no text detail falls back. */
    fun describe(raw: String?, statusCode: Int): String =
        readDetail(raw.orEmpty())?.takeIf { it.isNotBlank() } ?: "Request failed with HTTP $statusCode."

    // A 422 from the framework carries `detail` as a list, which does not read as text.
    private fun readDetail(raw: String): String? =
        runCatching { WireJson.decode(ErrorWire.serializer(), raw)?.detail }.getOrNull()
}

/**
 * True when a refusal means the bus has ended this device's credential: a 401 with the bus's Bearer
 * challenge. A refused write grant or operator password is a 401 without the challenge, and is not
 * this.
 */
internal fun endsCredential(statusCode: Int, challenge: String?): Boolean =
    statusCode == 401 && challenge?.trim()?.startsWith("Bearer", ignoreCase = true) == true

/** Reads a successful answer's body with [parser]; a JSON-null body is an error. */
internal suspend fun <T> parseBody(response: HttpResponse, parser: (String) -> T?): T {
    val raw = response.bodyText()
    return parser(raw) ?: error("Response body is empty.")
}

/** The bus route [path] under the enrolled [endpoint]. */
internal fun endpointUrl(endpoint: String, host: String, path: String): BusUrl = BusUrl.of(endpoint, host, path)

/** A header as OkHttp's `Response.header(name)` reads it: the last value sent under that name. */
internal fun HttpResponse.lastHeader(name: String): String? = headers.getAll(name)?.lastOrNull()

/** The body as OkHttp's `ResponseBody.string()` decodes it. */
internal suspend fun HttpResponse.bodyText(): String =
    Utf8.decodeBody(readRawBytes(), lastHeader(HttpHeaders.ContentType))
