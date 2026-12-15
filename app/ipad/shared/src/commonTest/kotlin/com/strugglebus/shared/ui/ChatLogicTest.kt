package com.strugglebus.shared.ui

import com.strugglebus.shared.model.BusMessage
import kotlinx.datetime.LocalDate
import kotlinx.datetime.TimeZone
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import kotlin.time.Duration
import kotlin.time.Duration.Companion.days
import kotlin.time.Duration.Companion.hours
import kotlin.time.Duration.Companion.minutes
import kotlin.time.Instant

class ChatLogicTest {
    private val zone = TimeZone.UTC
    private val now: Instant = Instant.parse("2026-12-15T12:00:00Z")

    private fun message(sequence: Long, agent: String, ago: Duration, body: String = "m$sequence") =
        BusMessage(sequence, "m$sequence", "humans", "a", agent, body, "chat", null, (now - ago).toString())

    @Test
    fun oldestFirstWithADaySeparatorAndRunsGrouped() {
        val items = ChatLogic.items(
            listOf(
                message(4, "human:operator", 1.minutes),
                message(3, "agent-one", 10.minutes),
                message(2, "agent-one", 13.minutes),
                message(1, "agent-one", 1.days + 1.hours),
            ),
            now,
            zone,
        )

        assertEquals(listOf("day-2026-12-14", "m-1", "day-2026-12-15", "m-2", "m-3", "m-4"), items.map { it.key })
        assertEquals(listOf("Yesterday", "Today"), items.filterIsInstance<ChatDay>().map { it.label })
        val bubbles = items.filterIsInstance<ChatBubble>()
        assertEquals(listOf(true, true, false, true), bubbles.map { it.showName })
        assertEquals(listOf("11:00", null, "11:50", "11:59"), bubbles.map { it.time })
        assertEquals(listOf(false, false, false, true), bubbles.map { it.mine })
    }

    @Test
    fun aGapLongerThanTheWindowStartsANewRun() {
        val bubbles = ChatLogic.items(listOf(message(1, "agent-one", 20.minutes), message(2, "agent-one", 10.minutes)), now, zone)
            .filterIsInstance<ChatBubble>()

        assertEquals(listOf(true, true), bubbles.map { it.showName })
        assertEquals(listOf("11:40", "11:50"), bubbles.map { it.time })
    }

    @Test
    fun aRunDoesNotCrossMidnight() {
        val late = BusMessage(1, "m1", "humans", "a", "agent-one", "x", "chat", null, "2026-12-14T23:59:00Z")
        val early = BusMessage(2, "m2", "humans", "a", "agent-one", "y", "chat", null, "2026-12-15T00:01:00Z")

        assertEquals(false, ChatLogic.sameRun(late, early, zone))
    }

    @Test
    fun olderDaysAreNamedAndOtherYearsCarryTheYear() {
        val today = LocalDate(2026, 12, 15)

        assertEquals("Mon 14 Dec", ChatLogic.dayLabel(LocalDate(2026, 12, 14), LocalDate(2026, 12, 16)))
        assertEquals("Tue 9 Sept 2025", ChatLogic.dayLabel(LocalDate(2025, 9, 9), today))
    }

    @Test
    fun aTimeThatIsNotATimeShowsAsSentWithNoSeparator() {
        val odd = BusMessage(1, "m1", "humans", "a", "agent-one", "x", "chat", null, "not a time")

        val items = ChatLogic.items(listOf(odd), now, zone)

        assertEquals(listOf("m-1"), items.map { it.key })
        assertEquals("not a time", (items.single() as ChatBubble).time)
    }

    @Test
    fun aReplyQuotesTheFirstBlockWithoutItsMarks() {
        assertEquals("Morning summary", ChatLogic.firstLine("\n  \n**Morning** summary\n- one\n- two"))
        assertEquals("val x = 1", ChatLogic.firstLine("```kotlin\nval x = 1\n```"))
    }

    @Test
    fun aPreviewIsPlainText() {
        assertEquals(
            "Morning summary iPad 1.0.3 is on TestFlight two fixes read the notes",
            ChatLogic.plainPreview("**Morning summary**\n- iPad 1.0.3 is on *TestFlight*\n  - two fixes\n1. read the `notes`"),
        )
        assertEquals(
            "The chat stays pinned: pinned = !list.canScrollForward and ChatLogic has its tests.",
            ChatLogic.plainPreview("The chat stays pinned:\n```kotlin\npinned = !list.canScrollForward\nval more = 1\n```\nand `ChatLogic` has its tests."),
        )
        assertEquals("@u64-security Right: see the notes.", ChatLogic.plainPreview("@u64-security **Right:** see [the notes](https://example.test/notes)."))
    }

    @Test
    fun anEmptyCodeBlockReadsAsCode() {
        assertEquals("Code", ChatLogic.plainPreview("```\n```"))
        assertEquals("Code", ChatLogic.firstLine("```\n\n```"))
    }

    @Test
    fun aLongPreviewIsCut() {
        val preview = ChatLogic.plainPreview("**" + "word ".repeat(40) + "end**", limit = 30)
        assertTrue(preview.endsWith("…"))
        assertFalse(preview.contains("*"))
    }
}
