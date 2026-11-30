package com.strugglebus.app.core.network

import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

/**
 * The app reads every bus response leniently: a field a newer bus adds must never stop it.
 * Required fields stay required. Shapes are the bus's own (routes/schemas.py, StruggleBus 0.2.76).
 */
class LenientResponseTest {
    private val moshi = Moshi.Builder().add(KotlinJsonAdapterFactory()).build()
    private val read = MobileApiClient(moshi)
    private val write = MobileWriteApiClient(moshi)

    @Test
    fun statusChannelsAndAgentsAcceptUnknownFields() {
        val status = read.statusAdapter.fromJson(
            """{"api_version":1,"server_time":"2030-01-01T00:00:00Z","state":"frozen","extra":true}""",
        )!!
        assertEquals("frozen", status.state)

        val channels = read.channelListAdapter.fromJson(
            """[{"id":"c","name":"humans","purpose":"People","created_at":"2030-01-01T00:00:00Z","created_by":null,"message_count":4}]""",
        )!!
        assertEquals("humans", channels.single().name)

        val agents = read.agentListAdapter.fromJson(
            """[{"id":"a","name":"example-agent","description":"","host":"h","created_at":"2030-01-01T00:00:00Z","last_seen_at":null,"credential_epoch":2,"state":"enabled"}]""",
        )!!
        assertEquals(2, agents.single().credentialEpoch)
    }

    @Test
    fun enrollmentResponseWithAnUnknownFieldStillYieldsTheOneTimeCredential() {
        val wire = read.enrollmentResponseAdapter.fromJson(
            """{"device_id":"d","device_label":"owner-phone","credential_id":"c","credential_secret":"s","guidance":"g","new":"x"}""",
        )!!
        assertEquals("s", wire.credentialSecret)
    }

    @Test
    fun writeResponsesAcceptUnknownFields() {
        assertEquals(
            "g",
            write.grantResponseAdapter.fromJson(
                """{"device_id":"d","grant_secret":"g","guidance":"x","new":1}""",
            )!!.grantSecret,
        )
        assertEquals(
            "global",
            write.confirmationResponseAdapter.fromJson(
                """{"confirmation_id":"c","action":"activate-freeze","target_kind":"system","target_id":"global","target_label":"agent access","expires_at":"2030-01-01T00:00:00Z","effect":"e","new":1}""",
            )!!.targetId,
        )
        assertEquals(
            true,
            write.actionResponseAdapter.fromJson(
                """{"action":"activate-freeze","target_id":"global","target_label":"agent access","applied":true,"detail":"d","new":1}""",
            )!!.applied,
        )
    }

    @Test
    fun missingRequiredFieldsAreStillRefused() {
        assertThrows(Exception::class.java) {
            read.statusAdapter.fromJson("""{"api_version":1,"server_time":"2030-01-01T00:00:00Z"}""")
        }
    }
}
