package com.strugglebus.app.core.settings

import com.squareup.moshi.Json
import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.model.HumanChannel
import com.strugglebus.app.core.model.HumansCache
import com.strugglebus.app.core.model.HumansHistory
import java.io.File
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.time.Instant

/** Where Humans keeps its #humans cache. Holds bus messages only: never a credential, grant or token. */
interface HumansCacheStore {
    /** The stored cache, or null when there is none or it can't be read. */
    fun load(): HumansCache?

    /** Stores [cache], unless [cache] no longer belongs to the enrolment [currentKey] names. */
    fun save(cache: HumansCache, currentKey: () -> String?)

    fun clear()
}

class MemoryHumansCacheStore(private var cache: HumansCache? = null) : HumansCacheStore {
    override fun load(): HumansCache? = cache

    @Synchronized
    override fun save(cache: HumansCache, currentKey: () -> String?) {
        if (cache.key == currentKey()) this.cache = cache
    }

    @Synchronized
    override fun clear() {
        cache = null
    }
}

/**
 * One JSON file in the app's no-backup directory, which Android never backs up or transfers.
 * It is rewritten whole through a temporary file and an atomic rename; a file that can't be read
 * is deleted, never trusted.
 */
class FileHumansCacheStore(private val file: File) : HumansCacheStore {
    private val lock = Any()

    override fun load(): HumansCache? {
        synchronized(lock) {
            if (!file.isFile) return null
            val cache = runCatching { HumansCacheCodec.decode(file.readText(Charsets.UTF_8)) }.getOrNull()
            if (cache == null) file.delete()
            return cache
        }
    }

    override fun save(cache: HumansCache, currentKey: () -> String?) {
        synchronized(lock) { write(cache, currentKey) }
    }

    private fun write(cache: HumansCache, currentKey: () -> String?) {
        // Checked under the lock clear() takes, so a load that ends after sign-out writes nothing.
        if (cache.key != currentKey()) return
        file.parentFile?.mkdirs()
        val temporary = File(file.parentFile, "${file.name}.tmp")
        try {
            temporary.writeText(HumansCacheCodec.encode(cache), Charsets.UTF_8)
            Files.move(
                temporary.toPath(),
                file.toPath(),
                StandardCopyOption.REPLACE_EXISTING,
                StandardCopyOption.ATOMIC_MOVE,
            )
        } finally {
            temporary.delete()
        }
    }

    override fun clear() {
        synchronized(lock) {
            file.delete()
            File(file.parentFile, "${file.name}.tmp").delete()
        }
    }
}

/** The cache file's format. Anything unexpected makes [decode] return null. */
object HumansCacheCodec {
    const val VERSION = 1

    private val adapter = Moshi.Builder()
        .add(KotlinJsonAdapterFactory())
        .build()
        .adapter(HumansCacheWire::class.java)

    fun encode(cache: HumansCache): String = adapter.toJson(
        HumansCacheWire(
            version = VERSION,
            key = cache.key,
            syncedAt = cache.syncedAt.toString(),
            syncedThrough = cache.syncedThrough,
            coveredSince = cache.coveredSince.toString(),
            messages = cache.messages.map {
                HumansCacheMessageWire(
                    sequence = it.sequence,
                    channel = it.channel,
                    author = it.agentName,
                    kind = it.kind,
                    body = it.body,
                    replyTo = it.replyTo,
                    createdAt = it.createdAt,
                )
            },
        ),
    )

    fun decode(text: String): HumansCache? = runCatching {
        val wire = requireNotNull(adapter.fromJson(text))
        require(wire.version == VERSION)
        require(wire.key.isNotBlank())
        require(wire.syncedThrough >= 0)
        require(wire.messages.size <= HumansHistory.HARD_CAP)
        val messages = wire.messages.map {
            require(it.channel == HumanChannel.NAME)
            require(it.sequence >= 0)
            BusMessage(
                sequence = it.sequence,
                id = "",
                channel = it.channel,
                agentId = "",
                agentName = it.author,
                body = it.body,
                kind = it.kind,
                replyTo = it.replyTo,
                createdAt = it.createdAt,
            )
        }
        require(messages.zipWithNext().all { (left, right) -> left.sequence < right.sequence })
        HumansCache(
            key = wire.key,
            syncedAt = Instant.parse(wire.syncedAt),
            syncedThrough = wire.syncedThrough,
            coveredSince = Instant.parse(wire.coveredSince),
            messages = messages,
        )
    }.getOrNull()
}

internal data class HumansCacheWire(
    val version: Int,
    val key: String,
    @Json(name = "synced_at") val syncedAt: String,
    @Json(name = "synced_through") val syncedThrough: Long,
    @Json(name = "covered_since") val coveredSince: String,
    val messages: List<HumansCacheMessageWire>,
)

internal data class HumansCacheMessageWire(
    val sequence: Long,
    val channel: String,
    val author: String,
    val kind: String,
    val body: String,
    @Json(name = "reply_to") val replyTo: Long? = null,
    @Json(name = "created_at") val createdAt: String,
)
