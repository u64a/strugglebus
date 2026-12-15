package com.strugglebus.app.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant
import java.time.ZoneOffset

class HumansHistoryTextTest {
    private val now = Instant.parse("2026-12-15T12:00:00Z")
    private val utc = ZoneOffset.UTC

    private fun status(syncedAt: Instant?, updating: Boolean = false, connected: Boolean = true, failed: Boolean = false) =
        HumansHistoryText.statusLine(syncedAt, updating, connected, failed, now, utc)

    @Test
    fun theLineSaysHowFreshTheCacheIs() {
        val earlier = Instant.parse("2026-12-15T09:05:00Z")

        assertEquals("As of 09:05 · not connected", status(earlier, connected = false))
        assertEquals("As of 09:05 · updating…", status(earlier, updating = true))
        assertEquals("As of 09:05 · couldn't update", status(earlier, failed = true))
        assertNull(status(earlier))
        assertEquals("Updating…", status(null, updating = true))
        assertEquals("Not connected", status(null, connected = false))
        assertNull(status(null))
    }

    @Test
    fun anOlderReadNamesTheDay() {
        val line = status(Instant.parse("2026-12-13T21:30:00Z"), connected = false)!!

        assertTrue(line, line.startsWith("As of 13 ") && line.endsWith(" 21:30 · not connected"))
    }

    @Test
    fun anEmptyHumansSaysWhy() {
        assertEquals("No #humans messages in the last 30 days", HumansHistoryText.emptyText(now, false, true, false, 30))
        assertEquals("Loading the last 7 days of #humans…", HumansHistoryText.emptyText(null, true, true, false, 7))
        assertEquals("Not connected; nothing cached yet", HumansHistoryText.emptyText(null, false, false, false, 7))
        assertEquals(
            "Couldn't read #humans from the bus; nothing cached yet",
            HumansHistoryText.emptyText(null, false, true, true, 7),
        )
    }
}
