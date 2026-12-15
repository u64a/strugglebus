package com.strugglebus.shared.ui

import kotlinx.cinterop.ExperimentalForeignApi
import platform.Foundation.NSFileManager
import platform.Foundation.NSNumber
import platform.Foundation.NSTemporaryDirectory
import platform.Foundation.NSURL
import platform.Foundation.NSURLIsExcludedFromBackupKey
import platform.Foundation.NSUUID
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

@OptIn(ExperimentalForeignApi::class)
class FileHumansCacheStoreTest {
    // Its own folder, so the test never touches the app's cache.
    private val directory = NSURL.fileURLWithPath(NSTemporaryDirectory())
        .URLByAppendingPathComponent("humans-cache-test-${NSUUID().UUIDString}", isDirectory = true)!!
    private val store = FileHumansCacheStore(directory)

    @AfterTest
    fun clean() {
        NSFileManager.defaultManager.removeItemAtURL(directory, error = null)
    }

    @Test
    fun roundTripsTheCacheAndReplacesIt() {
        assertNull(store.read())
        store.write("""{"messages":["first é"]}""")
        assertEquals("""{"messages":["first é"]}""", store.read())
        store.write("second")
        assertEquals("second", store.read())
    }

    @Test
    fun theFileAndItsFolderAreExcludedFromBackups() {
        store.write("cached")
        store.write("cached again")

        assertTrue(excludedFromBackup(store.file), "the file")
        assertTrue(excludedFromBackup(directory), "the folder")
    }

    @Test
    fun clearRemovesTheFile() {
        store.write("cached")
        store.clear()

        assertNull(store.read())
        store.clear()
    }

    private fun excludedFromBackup(url: NSURL): Boolean {
        // A fresh URL: an NSURL caches the resource values it has read.
        val fresh = NSURL.fileURLWithPath(url.path!!)
        return when (val value = fresh.resourceValuesForKeys(listOf(NSURLIsExcludedFromBackupKey), error = null)?.get(NSURLIsExcludedFromBackupKey)) {
            is Boolean -> value
            is NSNumber -> value.boolValue
            else -> false
        }
    }
}
