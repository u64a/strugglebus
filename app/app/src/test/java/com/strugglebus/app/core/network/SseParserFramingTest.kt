package com.strugglebus.app.core.network

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

/** How raw SSE bytes become frames: line endings, fields, and what ends an event. */
class SseParserFramingTest {
    private val frames = mutableListOf<SseFrame>()
    private val parser = SseParser(frames::add)

    @Test
    fun crlfLineEndingsAreAcceptedLikeLf() {
        parser.feed("id: 5\r\nevent: message\r\ndata: x\r\n\r\n".toByteArray())

        assertEquals(listOf(SseFrame("5", "message", "x")), frames)
    }

    @Test
    fun severalDataLinesAreJoinedWithNewlines() {
        parser.feed("data: one\ndata: two\n\n".toByteArray())

        assertEquals("one\ntwo", frames.single().data)
    }

    @Test
    fun onlyOneLeadingSpaceIsRemovedFromAValue() {
        parser.feed("data:  two spaces\ndata:none\n\n".toByteArray())

        assertEquals(" two spaces\nnone", frames.single().data)
    }

    @Test
    fun aFieldWithoutAColonHasAnEmptyValue() {
        parser.feed("event\ndata\n\n".toByteArray())

        assertEquals(listOf(SseFrame(null, "", "")), frames)
    }

    @Test
    fun anIdContainingNulIsIgnored() {
        parser.feed("id: 1\u0000\ndata: x\n\n".toByteArray())

        assertEquals(null, frames.single().id)
    }

    @Test
    fun unknownFieldsAreIgnored() {
        parser.feed("retry: 10\ncolour: red\ndata: x\n\n".toByteArray())

        assertEquals(listOf(SseFrame(null, null, "x")), frames)
    }

    @Test
    fun anEventWithoutDataIsNotDispatchedAndItsFieldsDoNotLeakIntoTheNext() {
        parser.feed("id: 1\nevent: message\n\ndata: x\n\n".toByteArray())

        assertEquals(listOf(SseFrame(null, null, "x")), frames)
    }

    @Test
    fun feedReadsOnlyTheGivenLength() {
        parser.feed("data: x\n\ndata: ignored\n\n".toByteArray(), length = 9)

        assertEquals(listOf(SseFrame(null, null, "x")), frames)
    }

    @Test
    fun finishDispatchesAnEventTheStreamDidNotEndWithABlankLine() {
        parser.feed("event: message\ndata: last".toByteArray())
        assertEquals(emptyList<SseFrame>(), frames)

        parser.finish()

        assertEquals(listOf(SseFrame(null, "message", "last")), frames)
    }

    @Test
    fun finishAfterACompleteEventDispatchesNothingMore() {
        parser.feed("data: x\n\n".toByteArray())
        parser.finish()

        assertEquals(1, frames.size)
    }

    @Test
    fun finishWithAnUnfinishedEventWithoutDataDispatchesNothing() {
        parser.feed("event: message".toByteArray())
        parser.finish()

        assertEquals(emptyList<SseFrame>(), frames)
    }

    @Test
    fun aLineLongerThanTheSafetyLimitIsRefused() {
        val tooLong = ByteArray(8 * 1_024 * 1_024 + 1) { 'x'.code.toByte() }

        val refusal = assertThrows(ProtocolException::class.java) { parser.feed(tooLong) }
        assertEquals("SSE line exceeds the 8 MiB safety limit.", refusal.message)
    }

    @Test
    fun aLengthOutsideTheBufferIsRejected() {
        assertThrows(IllegalArgumentException::class.java) { parser.feed(ByteArray(2), length = 3) }
    }
}
