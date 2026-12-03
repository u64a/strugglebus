package com.strugglebus.app.ui

import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.model.HumanChannel
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class WaitingDismissalsTest {
    private fun question(sequence: Long) =
        BusMessage(sequence, "m$sequence", HumanChannel.NAME, "a", "agent-a", "ready?", "question", null, "2026-12-02T00:00:00Z")

    @Test
    fun dismissedQuestionsLeaveTheStripAndNewOnesStillShow() {
        val waiting = listOf(question(2), question(5), question(8))

        assertEquals(listOf(2L, 8L), WaitingDismissals.visible(waiting, setOf(5L, 99L)).map(BusMessage::sequence))
        assertEquals(waiting, WaitingDismissals.visible(waiting, emptySet()))
    }

    @Test
    fun dismissingAddsOnlyWhatIsNew() {
        val (kept, change) = WaitingDismissals.dismiss(setOf(1L, 2L), listOf(2L, 3L))

        assertEquals(setOf(1L, 2L, 3L), kept)
        assertEquals(DismissChange(added = setOf(3L), evicted = emptySet()), change)
    }

    @Test
    fun theOldestNumbersGoWhenTheLimitIsPassed() {
        val (kept, change) = WaitingDismissals.dismiss(setOf(10L, 20L, 30L), listOf(40L, 5L), limit = 3)

        assertEquals(setOf(20L, 30L, 40L), kept)
        assertEquals(setOf(40L, 5L), change.added)
        assertEquals(setOf(10L), change.evicted)
    }

    @Test
    fun atMostFiveHundredAreKept() {
        val many = (1L..600L).toSet()

        val trimmed = WaitingDismissals.trim(many)

        assertEquals(WaitingDismissals.MAX_REMEMBERED, trimmed.size)
        assertEquals((101L..600L).toSet(), trimmed)
        assertEquals(setOf(1L, 2L), WaitingDismissals.trim(setOf(1L, 2L)))
    }

    @Test
    fun undoRestoresExactlyWhatWasThereBefore() {
        val before = setOf(10L, 20L, 30L)
        val (kept, change) = WaitingDismissals.dismiss(before, listOf(20L, 40L, 50L), limit = 3)

        assertEquals(setOf(30L, 40L, 50L), kept)
        assertEquals(before, WaitingDismissals.undo(kept, change))
    }

    @Test
    fun undoingAClearAllBringsEveryQuestionBack() {
        val waiting = listOf(question(2), question(5), question(8), question(9))
        val (kept, change) = WaitingDismissals.dismiss(emptySet(), waiting.map(BusMessage::sequence))

        assertTrue(WaitingDismissals.visible(waiting, kept).isEmpty())
        assertEquals(waiting, WaitingDismissals.visible(waiting, WaitingDismissals.undo(kept, change)))
    }

    @Test
    fun eachProfileHasItsOwnKey() {
        val first = WaitingDismissals.profileKey("https://bus.example.invalid:8443")

        assertTrue(first.startsWith("dismissed."))
        assertTrue(!first.contains("example"))
        assertEquals(first, WaitingDismissals.profileKey(" https://BUS.example.invalid:8443/ "))
        assertNotEquals(first, WaitingDismissals.profileKey("https://other.example.invalid:8443"))
    }

    @Test
    fun theSetIsWrittenAndReadBack() {
        val dismissed = setOf(30L, 4L, 12L)

        assertEquals("4,12,30", WaitingDismissals.encode(dismissed))
        assertEquals(dismissed, WaitingDismissals.decode(WaitingDismissals.encode(dismissed)))
        assertEquals(setOf(4L, 7L), WaitingDismissals.decode("4, x,,7"))
        assertEquals(emptySet<Long>(), WaitingDismissals.decode(null))
        assertEquals(WaitingDismissals.MAX_REMEMBERED, WaitingDismissals.decode((1..700).joinToString(",")).size)
    }
}
