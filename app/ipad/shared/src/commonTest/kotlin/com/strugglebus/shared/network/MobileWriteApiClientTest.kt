package com.strugglebus.shared.network

import com.strugglebus.shared.PinnedClientFactory
import com.strugglebus.shared.json.WireJson
import com.strugglebus.shared.model.HumanMessageKind
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse

class MobileWriteApiClientTest {
    private val client = MobileApi(PinnedClientFactory { _, _ -> error("No request is sent.") })

    @Test
    fun humanPostUsesServerFieldNames() {
        val json = client.humanPostRequestJson(
            requestId = "0f0e0d0c-0b0a-4090-8070-605040302010",
            body = "Can you rebase?",
            kind = HumanMessageKind.ANSWER,
            replyTo = 42,
            grantSecret = "grant",
        )

        @Suppress("UNCHECKED_CAST")
        val fields = WireJson.decodeTree(json) as Map<String, Any?>
        assertEquals(
            setOf("request_id", "body", "kind", "reply_to", "grant_secret"),
            fields.keys,
        )
        assertEquals("answer", fields["kind"])
        assertEquals(42.0, fields["reply_to"])
    }

    @Test
    fun humanPostOmitsMissingReplyTarget() {
        val json = client.humanPostRequestJson(
            requestId = "0f0e0d0c-0b0a-4090-8070-605040302010",
            body = "hello",
            kind = HumanMessageKind.CHAT,
            replyTo = null,
            grantSecret = "grant",
        )

        assertFalse(json.contains("reply_to"))
    }
}
