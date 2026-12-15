@file:OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)

package com.strugglebus.shared.ui

import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ByteVar
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.addressOf
import kotlinx.cinterop.convert
import kotlinx.cinterop.readBytes
import kotlinx.cinterop.reinterpret
import kotlinx.cinterop.usePinned
import platform.Foundation.NSApplicationSupportDirectory
import platform.Foundation.NSData
import platform.Foundation.NSDataWritingAtomic
import platform.Foundation.NSDataWritingFileProtectionCompleteUntilFirstUserAuthentication
import platform.Foundation.NSFileManager
import platform.Foundation.NSFileProtectionCompleteUntilFirstUserAuthentication
import platform.Foundation.NSFileProtectionKey
import platform.Foundation.NSURL
import platform.Foundation.NSURLIsExcludedFromBackupKey
import platform.Foundation.NSUserDomainMask
import platform.Foundation.create
import platform.Foundation.dataWithContentsOfURL
import platform.Foundation.writeToURL

actual fun platformHumansCacheStore(): HumansCacheStore = FileHumansCacheStore(FileHumansCacheStore.applicationSupport())

/**
 * The #humans cache as one JSON file, `humans-history.json`, in [directory] (Application Support's
 * StruggleBus folder in the app). It is written atomically, protected until the iPad is first
 * unlocked after a restart, and excluded from iCloud and computer backups: it is only a cache of
 * #humans, which the bus has, and never holds a credential.
 */
class FileHumansCacheStore(private val directory: NSURL) : HumansCacheStore {
    private val files = NSFileManager.defaultManager
    val file: NSURL = directory.URLByAppendingPathComponent(FILE_NAME)!!

    override fun read(): String? {
        val data = NSData.dataWithContentsOfURL(file) ?: return null
        val length = data.length.toInt()
        if (length == 0) return ""
        val bytes = data.bytes ?: return null
        return bytes.reinterpret<ByteVar>().readBytes(length).decodeToString()
    }

    override fun write(text: String) {
        files.createDirectoryAtURL(
            directory,
            withIntermediateDirectories = true,
            attributes = mapOf<Any?, Any?>(NSFileProtectionKey to NSFileProtectionCompleteUntilFirstUserAuthentication),
            error = null,
        )
        excludeFromBackup(directory)
        val bytes = text.encodeToByteArray()
        val data = if (bytes.isEmpty()) {
            NSData()
        } else {
            bytes.usePinned { NSData.create(bytes = it.addressOf(0), length = bytes.size.convert()) }
        }
        val written = data.writeToURL(
            file,
            options = NSDataWritingAtomic or NSDataWritingFileProtectionCompleteUntilFirstUserAuthentication,
            error = null,
        )
        check(written) { "The #humans cache could not be written" }
        // An atomic write replaces the file, and with it the old file's resource values.
        excludeFromBackup(file)
    }

    override fun clear() {
        files.removeItemAtURL(file, error = null)
    }

    private fun excludeFromBackup(url: NSURL) {
        url.setResourceValue(true, forKey = NSURLIsExcludedFromBackupKey, error = null)
    }

    companion object {
        const val FILE_NAME = "humans-history.json"

        /** Application Support/StruggleBus, in the app's own container. */
        fun applicationSupport(): NSURL {
            val base = NSFileManager.defaultManager.URLsForDirectory(NSApplicationSupportDirectory, NSUserDomainMask).first() as NSURL
            return base.URLByAppendingPathComponent("StruggleBus", isDirectory = true)!!
        }
    }
}
