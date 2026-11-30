package com.strugglebus.app.activity

import com.strugglebus.app.core.OperatorGrantStore
import com.strugglebus.app.core.ProfileStore
import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.security.StoredMobileSession
import javax.crypto.Cipher

/** Made-up values only: none of these is a real credential or grant. */
internal val testSession = StoredMobileSession(
    endpoint = "https://bus.example.invalid",
    credential = "test-credential",
    caDer = byteArrayOf(1, 2, 3),
    lastAcceptedSequence = 41,
)

internal fun testMessage(sequence: Long) = BusMessage(
    sequence = sequence,
    id = "msg_$sequence",
    channel = "general",
    agentId = "agent_1",
    agentName = "test-agent",
    body = "message $sequence",
    kind = "chat",
    replyTo = null,
    createdAt = "2026-11-30T10:00:00Z",
)

/** Records what the repositories ask of the profile store. */
internal class RecordingProfileStore(var session: StoredMobileSession = testSession) : ProfileStore {
    val calls = mutableListOf<String>()
    val sequences = mutableListOf<Long>()
    var saved: Triple<String, String, ByteArray>? = null

    override fun isEnrolled(): Boolean = true.also { calls += "isEnrolled" }
    override fun deviceInstanceId(): String = "test-instance"
    override fun enrollmentRequestId(): String = "test-enrollment-request"
    override fun saveEnrollment(endpoint: String, credential: String, caDer: ByteArray) {
        calls += "saveEnrollment"
        saved = Triple(endpoint, credential, caDer)
    }
    override fun loadSession(): StoredMobileSession = session.also { calls += "loadSession" }
    override fun updateLastAcceptedSequence(sequence: Long) {
        sequences += sequence
    }
    override fun flushLastAcceptedSequence() {
        calls += "flush"
    }
    override fun clear() {
        calls += "clear"
    }
}

internal class RecordingGrantStore(
    var granted: Boolean = true,
    var chat: String? = "test-chat-grant",
) : OperatorGrantStore {
    var cleared = 0
    var chatReads = 0

    override fun hasGrant(): Boolean = granted
    override fun deviceId(): String? = if (granted) "dev_test" else null
    override fun save(deviceId: String, grantSecret: String) = error("unused")
    override fun createDecryptionCipher(): Cipher = error("unused")
    override fun decrypt(cipher: Cipher): String = error("unused")
    override fun chatSecret(): String? = chat.also { chatReads += 1 }
    override fun clear() {
        cleared += 1
    }
}
