package com.strugglebus.app.ui

import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.model.HumanChannel

/**
 * The draft Humans opens with when the operator replies to, or quotes, a message. A port of the
 * Windows app's `ReplyHandOff` (HumansLogic.cs): the rules and their wording are the same.
 * A quoted message is someone else's text: it is marked as a quote and nothing in it is acted on.
 */
object ReplyHandOff {
    /** The most of a message that is quoted. The rest is left behind with a mark. */
    const val MAX_QUOTE = 600

    /** The bus links a reply only within one channel, and the operator posts only in #humans. */
    fun canLink(message: BusMessage): Boolean = message.channel == HumanChannel.NAME

    /** "@name " when the bus would accept the author as a mention; otherwise nothing. */
    fun address(message: BusMessage): String =
        if (FeedLogic.isMentionable(message.agentName)) "@${message.agentName} " else ""

    /**
     * A reply to a #humans message is linked by the bus, so the draft is only the author's name.
     * A reply to a message anywhere else cannot be linked, so the draft says which message it is about.
     */
    fun replyDraft(message: BusMessage): String =
        if (canLink(message)) address(message)
        else "${address(message)}about message ${message.sequence} in #${message.channel}: "

    fun quoteDraft(message: BusMessage): String {
        val body = message.body.trim()
        val kept = if (body.length <= MAX_QUOTE) body else cut(body).trimEnd() + " […]"
        val quoted = kept.replace("\r", "").split('\n').joinToString("\n") { "> $it" }
        return "${address(message)}wrote in #${message.channel} (message ${message.sequence}):\n$quoted\n\n"
    }

    /** What was already being written is kept, with the new draft after it. */
    fun merge(existing: String, draft: String): String =
        if (existing.isBlank()) draft else existing.trimEnd() + "\n" + draft

    /** The first [MAX_QUOTE] characters, without splitting an emoji or other two-part character. */
    private fun cut(body: String): String {
        val end = if (body[MAX_QUOTE - 1].isHighSurrogate()) MAX_QUOTE - 1 else MAX_QUOTE
        return body.substring(0, end)
    }
}
