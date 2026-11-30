package com.strugglebus.app.core.network

import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Test

class ErrorDetailsTest {
    private val details = ErrorDetails(Moshi.Builder().add(KotlinJsonAdapterFactory()).build())

    @Test
    fun theBusesOwnDetailIsShown() {
        assertEquals("unknown channel", details.describe("""{"detail":"unknown channel"}""", 404))
    }

    @Test
    fun anExtraFieldBesideTheDetailIsIgnored() {
        assertEquals("frozen", details.describe("""{"detail":"frozen","code":7}""", 503))
    }

    @Test
    fun aBlankDetailFallsBackToTheStatus() {
        assertEquals("Request failed with HTTP 409.", details.describe("""{"detail":"  "}""", 409))
    }

    @Test
    fun aValidationErrorWhoseDetailIsAListFallsBackToTheStatus() {
        val body = """{"detail":[{"loc":["query","limit"],"msg":"too big","type":"value_error"}]}"""
        assertEquals("Request failed with HTTP 422.", details.describe(body, 422))
    }

    @Test
    fun aBodyThatIsNotJsonFallsBackToTheStatus() {
        assertEquals("Request failed with HTTP 502.", details.describe("<html>Bad gateway</html>", 502))
    }

    @Test
    fun anEmptyOrMissingBodyFallsBackToTheStatus() {
        assertEquals("Request failed with HTTP 500.", details.describe("", 500))
        assertEquals("Request failed with HTTP 500.", details.describe(null, 500))
        assertEquals("Request failed with HTTP 401.", details.describe("null", 401))
    }

    @Test
    fun aResponseIsReadForItsBodyAndStatus() {
        val response = Response.Builder()
            .request(Request.Builder().url("https://bus.example.internal/").build())
            .protocol(Protocol.HTTP_1_1)
            .code(403)
            .message("Forbidden")
            .body("""{"detail":"credential type not permitted"}""".toResponseBody())
            .build()

        assertEquals("credential type not permitted", details.of(response))
    }
}
