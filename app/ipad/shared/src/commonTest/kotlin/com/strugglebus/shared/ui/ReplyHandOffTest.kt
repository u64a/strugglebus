package com.strugglebus.shared.ui

import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.model.HumanChannel
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import kotlin.time.Instant

/**
 * The draft Humans opens with when a message is replied to or quoted. The cases follow the
 * Windows app's ReplyHandOffTests, so both apps write the same drafts.
 */
class ReplyHandOffTest {
    private val Z = ReplyHandOff.ZERO_WIDTH_SPACE

    private fun message(channel: String = "ops", agent: String = "agent-one", body: String = "hello") =
        BusMessage(42, "m42", channel, "a", agent, body, "chat", null, "2030-01-01T00:00:00Z")

    @Test
    fun onlyAMessageInHumansCanBeLinked() {
        assertTrue(ReplyHandOff.canLink(message("humans")))
        assertFalse(ReplyHandOff.canLink(message("ops")))
    }

    @Test
    fun theAuthorIsMentionedOnlyWhenTheBusWouldAcceptTheName() {
        assertEquals("@agent-one ", ReplyHandOff.address(message(agent = "agent-one")))
        assertEquals("", ReplyHandOff.address(message(agent = "human:operator")))
        assertEquals("", ReplyHandOff.address(message(agent = "nohyphen")))
        assertEquals("", ReplyHandOff.address(message(agent = "")))
    }

    @Test
    fun aReplyInHumansIsOnlyTheAuthorsName() {
        assertEquals("@agent-one ", ReplyHandOff.replyDraft(message("humans")))
    }

    @Test
    fun aReplyNamesTheMessageWhenItCannotBeLinked() {
        assertEquals("@agent-one about message 42 in #ops: ", ReplyHandOff.replyDraft(message("ops")))
        assertEquals("about message 42 in #ops: ", ReplyHandOff.replyDraft(message("ops", "human:operator")))
    }

    @Test
    fun aQuoteMarksEveryLineAndSaysWhoseItIs() {
        val draft = ReplyHandOff.quoteDraft(message(body = "  first line\r\nsecond line\n\nfourth  "))

        assertEquals("@agent-one wrote in #ops (message 42):\n> first line\n> second line\n> \n> fourth\n\n", draft)
    }

    @Test
    fun aShortMessageIsQuotedWhole() {
        val body = "x".repeat(ReplyHandOff.MAX_QUOTE)

        assertEquals("@agent-one wrote in #ops (message 42):\n> $body\n\n", ReplyHandOff.quoteDraft(message(body = body)))
    }

    @Test
    fun aLongMessageIsQuotedInPartAndTheDraftStaysWellInsideTheLimit() {
        val draft = ReplyHandOff.quoteDraft(message(body = "x".repeat(5000)))

        assertTrue(draft.contains("> " + "x".repeat(ReplyHandOff.MAX_QUOTE) + " […]"))
        assertFalse(draft.contains("x".repeat(ReplyHandOff.MAX_QUOTE + 1)))
        assertTrue(draft.length < HumanChannel.MAX_BODY_CHARS / 2)
    }

    @Test
    fun aQuoteJustOverTheLimitIsCutAtTheLimit() {
        val draft = ReplyHandOff.quoteDraft(message(body = "x".repeat(ReplyHandOff.MAX_QUOTE) + "yz"))

        assertEquals(
            "@agent-one wrote in #ops (message 42):\n> ${"x".repeat(ReplyHandOff.MAX_QUOTE)} […]\n\n",
            draft,
        )
    }

    @Test
    fun anEmptyMessageIsQuotedAsOneEmptyLine() {
        assertEquals("@agent-one wrote in #ops (message 42):\n> \n\n", ReplyHandOff.quoteDraft(message(body = "")))
        assertEquals("@agent-one wrote in #ops (message 42):\n> \n\n", ReplyHandOff.quoteDraft(message(body = " \r\n ")))
    }

    @Test
    fun oddCharactersArePassedThroughAsPlainText() {
        val body = "<b>&amp;</b>\ttab \"quotes\" é 日本 🚌 ‮right-to-left \\n {braces} \$dollar"

        assertEquals("@agent-one wrote in #ops (message 42):\n> $body\n\n", ReplyHandOff.quoteDraft(message(body = body)))
    }

    @Test
    fun anEmojiAtTheCutIsLeftWholeOrNotAtAll() {
        val draft = ReplyHandOff.quoteDraft(message(body = "x".repeat(ReplyHandOff.MAX_QUOTE - 1) + "🚌 and more"))

        assertTrue(draft.contains("> " + "x".repeat(ReplyHandOff.MAX_QUOTE - 1) + " […]"))
        assertFalse(draft.any { it.isSurrogate() })
    }

    @Test
    fun aMentionInsideAQuoteIsDefusedButTheAuthorIsStillAddressed() {
        // The phone differs from the Windows app here on purpose; the Windows app is to follow.
        val draft = ReplyHandOff.quoteDraft(message(body = "ask @agent-two\n@everyone look"))

        assertEquals("@agent-one wrote in #ops (message 42):\n> ask @${Z}agent-two\n> @${Z}everyone look\n\n", draft)
        assertEquals(listOf("agent-one"), mentionsTheBusWouldRead(draft))
        assertEquals(draft, FeedLogic.expandEveryone(draft, emptyList(), Instant.fromEpochSeconds(0)))
    }

    @Test
    fun defusingPutsAZeroWidthSpaceAfterEveryAt() {
        assertEquals("@${Z}agent-two", ReplyHandOff.defuseMentions("@agent-two"))
        assertEquals("@${Z}everyone", ReplyHandOff.defuseMentions("@everyone"))
        assertEquals("@${Z}agent-two and @${Z}agent-three, @${Z}build-bot", ReplyHandOff.defuseMentions("@agent-two and @agent-three, @build-bot"))
        assertEquals("ends with @$Z", ReplyHandOff.defuseMentions("ends with @"))
        assertEquals("mail a@${Z}b.example", ReplyHandOff.defuseMentions("mail a@b.example"))
        assertEquals("nothing to change here", ReplyHandOff.defuseMentions("nothing to change here"))
    }

    @Test
    fun theLimitIsCountedBeforeDefusing() {
        val body = "@".repeat(ReplyHandOff.MAX_QUOTE) + "more"
        val draft = ReplyHandOff.quoteDraft(message(body = body))

        assertEquals(
            "@agent-one wrote in #ops (message 42):\n> ${"@$Z".repeat(ReplyHandOff.MAX_QUOTE)} […]\n\n",
            draft,
        )
    }

    /** The names the bus would take as mentions, by the server's pattern (strugglebus service.py). */
    private fun mentionsTheBusWouldRead(body: String): List<String> =
        Regex("(?<![A-Za-z0-9._%+-])@([a-z0-9]+(?:-[a-z0-9]+)+)(?![A-Za-z0-9-]|\\.[A-Za-z0-9])", RegexOption.IGNORE_CASE)
            .findAll(body).map { it.groupValues[1] }.toList()

    @Test
    fun whatWasBeingWrittenIsKept() {
        assertEquals("draft", ReplyHandOff.merge("", "draft"))
        assertEquals("draft", ReplyHandOff.merge("   ", "draft"))
        assertEquals("already here\ndraft", ReplyHandOff.merge("already here  \n", "draft"))
    }
}
