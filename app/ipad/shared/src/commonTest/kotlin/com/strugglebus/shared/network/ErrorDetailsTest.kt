package com.strugglebus.shared.network

import io.ktor.client.HttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.prepareGet
import io.ktor.http.HttpStatusCode
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals

class ErrorDetailsTest {
    private val details = ErrorDetails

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
    fun aResponseIsReadForItsBodyAndStatus() = runTest {
        val client = HttpClient(
            MockEngine { respond("""{"detail":"credential type not permitted"}""", HttpStatusCode.Forbidden) },
        )

        val detail = client.use { it.prepareGet("https://bus.example.test:8443/").execute { response -> details.of(response) } }

        assertEquals("credential type not permitted", detail)
    }
}
