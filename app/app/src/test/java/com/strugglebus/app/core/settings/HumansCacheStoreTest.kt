package com.strugglebus.app.core.settings

import com.strugglebus.app.core.model.HumansCache
import com.strugglebus.app.core.model.posted
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.time.Duration
import java.time.Instant

class HumansCacheStoreTest {
    @get:Rule
    val folder = TemporaryFolder()

    private val cache = HumansCache(
        key = "enrolment-key",
        syncedAt = Instant.parse("2026-12-15T03:05:00Z"),
        syncedThrough = 42,
        coveredSince = Instant.parse("2026-11-15T03:05:00Z"),
        messages = listOf(posted(7, Duration.ofDays(2)), posted(9, Duration.ofHours(1), replyTo = 7)),
    )

    private fun file() = File(folder.root, "no_backup/humans-history.json")

    @Test
    fun whatIsSavedIsReadBackWithOnlyTheFieldsTheCacheKeeps() {
        val store = FileHumansCacheStore(file())

        store.save(cache) { "enrolment-key" }
        val read = store.load()!!

        assertEquals(cache.syncedAt, read.syncedAt)
        assertEquals(42L, read.syncedThrough)
        assertEquals(cache.coveredSince, read.coveredSince)
        assertEquals(cache.messages.map { it.copy(id = "", agentId = "") }, read.messages)
        assertEquals(7L, read.messages.last().replyTo)
        assertFalse(File(folder.root, "no_backup/humans-history.json.tmp").exists())
    }

    @Test
    fun aCorruptFileIsDiscarded() {
        file().parentFile!!.mkdirs()
        file().writeText("{\"version\":1,\"key\":")
        val store = FileHumansCacheStore(file())

        assertNull(store.load())
        assertFalse(file().exists())
    }

    @Test
    fun aFileHoldingAnotherChannelOrAnUnknownVersionIsDiscarded() {
        val text = HumansCacheCodec.encode(cache)

        assertNull(HumansCacheCodec.decode(text.replace("\"channel\":\"humans\"", "\"channel\":\"worker-hosts\"")))
        assertNull(HumansCacheCodec.decode(text.replace("\"version\":1", "\"version\":2")))
        assertNull(HumansCacheCodec.decode(text.replace("\"synced_at\":\"2026-12-15T03:05:00Z\"", "\"synced_at\":\"soon\"")))
        assertNull(HumansCacheCodec.decode("[]"))
        assertEquals(cache.syncedThrough, HumansCacheCodec.decode(text)?.syncedThrough)
    }

    @Test
    fun aCacheForAnotherEnrolmentIsNotSaved() {
        val store = FileHumansCacheStore(file())

        store.save(cache) { "someone-else" }
        assertFalse(file().exists())
        store.save(cache) { null }
        assertFalse(file().exists())
    }

    @Test
    fun clearingRemovesTheFile() {
        val store = FileHumansCacheStore(file())
        store.save(cache) { "enrolment-key" }
        assertTrue(file().exists())

        store.clear()

        assertFalse(file().exists())
        assertNull(store.load())
    }
}
