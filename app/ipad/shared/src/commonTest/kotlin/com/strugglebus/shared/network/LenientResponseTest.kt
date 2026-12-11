package com.strugglebus.shared.network

import com.strugglebus.shared.json.WireJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFails

/**
 * The app reads every bus response leniently: a field a newer bus adds must never stop it.
 * Required fields stay required. Shapes are the bus's own (routes/schemas.py, StruggleBus 0.2.76).
 *
 * Android reads with the clients' Moshi adapters; the iPad API reads the same wire models with
 * [WireJson], as here.
 */
class LenientResponseTest {
    @Test
    fun statusChannelsAndAgentsAcceptUnknownFields() {
        val status = WireJson.decode(
            StatusWire.serializer(),
            """{"api_version":1,"server_time":"2030-01-01T00:00:00Z","state":"frozen","extra":true}""",
        )!!
        assertEquals("frozen", status.state)

        val channels = WireJson.decodeList(
            ChannelWire.serializer(),
            """[{"id":"c","name":"humans","purpose":"People","created_at":"2030-01-01T00:00:00Z","created_by":null,"message_count":4}]""",
        )!!
        assertEquals("humans", channels.single()!!.name)

        val agents = WireJson.decodeList(
            AgentWire.serializer(),
            """[{"id":"a","name":"example-agent","description":"","host":"h","created_at":"2030-01-01T00:00:00Z","last_seen_at":null,"credential_epoch":2,"state":"enabled"}]""",
        )!!
        assertEquals(2, agents.single()!!.credentialEpoch)
    }

    @Test
    fun enrollmentResponseWithAnUnknownFieldStillYieldsTheOneTimeCredential() {
        val wire = WireJson.decode(
            EnrollmentResponseWire.serializer(),
            """{"device_id":"d","device_label":"owner-phone","credential_id":"c","credential_secret":"s","guidance":"g","new":"x"}""",
        )!!
        assertEquals("s", wire.credentialSecret)
    }

    @Test
    fun writeResponsesAcceptUnknownFields() {
        assertEquals(
            "g",
            WireJson.decode(
                GrantResponseWire.serializer(),
                """{"device_id":"d","grant_secret":"g","guidance":"x","new":1}""",
            )!!.grantSecret,
        )
        assertEquals(
            "global",
            WireJson.decode(
                ConfirmationResponseWire.serializer(),
                """{"confirmation_id":"c","action":"activate-freeze","target_kind":"system","target_id":"global","target_label":"agent access","expires_at":"2030-01-01T00:00:00Z","effect":"e","new":1}""",
            )!!.targetId,
        )
        assertEquals(
            true,
            WireJson.decode(
                ActionResponseWire.serializer(),
                """{"action":"activate-freeze","target_id":"global","target_label":"agent access","applied":true,"detail":"d","new":1}""",
            )!!.applied,
        )
    }

    @Test
    fun missingRequiredFieldsAreStillRefused() {
        assertFails {
            WireJson.decode(StatusWire.serializer(), """{"api_version":1,"server_time":"2030-01-01T00:00:00Z"}""")
        }
    }
}
