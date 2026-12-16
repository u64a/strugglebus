package com.strugglebus.shared.ui

import com.strugglebus.shared.model.BusAgent
import com.strugglebus.shared.model.BusMessage
import com.strugglebus.shared.model.HumanChannel
import com.strugglebus.shared.model.HumanMessageKind
import com.strugglebus.shared.network.ApiException
import com.strugglebus.shared.GrantStore
import com.strugglebus.shared.StoredGrant
import com.strugglebus.shared.network.WriteOutcomeUnknownException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlin.time.Clock

enum class OutgoingStatus { SENDING, FAILED }

data class ReplyTarget(val sequence: Long, val author: String, val preview: String)

data class OutgoingPost(
    /** Fixed for the life of the post so every retry is idempotent on the bus. */
    val requestId: String,
    val body: String,
    val kind: HumanMessageKind,
    val replyTo: ReplyTarget?,
    val status: OutgoingStatus,
    val error: String? = null,
    val retryable: Boolean = true,
)

/** A #humans conversation: a message and every reply under it, oldest first. */
data class HumanThread(val root: BusMessage, val messages: List<BusMessage>, val waiting: Boolean) {
    val key: Long get() = root.sequence
    val latest: BusMessage get() = messages.last()
}

/** Asking for the device owner's password. The password itself is never part of any state. */
data class PasswordPrompt(val busy: Boolean = false, val error: String? = null)

data class HumansUiState(
    val grantConfigured: Boolean = false,
    val draft: String = "",
    /** Bumped when the model sets [draft] itself (a quote, a send), so the composer takes it. */
    val draftVersion: Int = 0,
    val kind: HumanMessageKind = HumanMessageKind.CHAT,
    val replyTo: ReplyTarget? = null,
    val outbox: List<OutgoingPost> = emptyList(),
    val error: String? = null,
    val prompt: PasswordPrompt? = null,
    /** The conversation open in the detail pane; null shows the whole channel. */
    val selected: Long? = null,
    val threads: List<HumanThread> = emptyList(),
    /** What the detail pane shows, oldest first. */
    val shown: List<BusMessage> = emptyList(),
    val waiting: List<BusMessage> = emptyList(),
    val agents: List<BusAgent> = emptyList(),
    /** Every #humans message known, live and kept, oldest first. */
    val humans: List<BusMessage> = emptyList(),
    /** The kept #humans history: its period, when it is as of, and whether it is updating. */
    val history: HumansHistoryState = HumansHistoryState(),
)

object HumansLogic {
    private const val MAX_DEPTH = 64

    /** #humans grouped by conversation, the most recently active first. */
    fun threads(messages: List<BusMessage>): List<HumanThread> {
        val humans = HumanChannel.conversation(messages)
        val bySequence = humans.associateBy(BusMessage::sequence)
        val waiting = FeedLogic.waitingOnOperator(messages).map(BusMessage::sequence).toSet()
        fun rootOf(message: BusMessage): BusMessage {
            var current = message
            repeat(MAX_DEPTH) {
                current = current.replyTo?.let(bySequence::get) ?: return current
            }
            return current
        }
        return humans.groupBy { rootOf(it).sequence }
            .map { (root, list) -> HumanThread(bySequence.getValue(root), list, list.any { it.sequence in waiting }) }
            .sortedByDescending { it.latest.sequence }
    }
}

/**
 * Humans: #humans live, with the last few days kept on the iPad ([HumansHistory]), and replying in
 * it (v1's only write). A port of the Android app's
 * HumansViewModel. Where Android sends the operator to its ADMIN page for a grant, the iPad asks
 * for the device owner's password once, exchanges it for a grant and keeps only the grant.
 */
class HumansModel(
    private val session: BusSession,
    private val feed: LiveFeed,
    private val history: HumansHistory,
    private val grants: GrantStore,
    private val scope: CoroutineScope,
    private val clock: Clock,
    private val newRequestId: () -> String,
) {
    private val form = MutableStateFlow(HumansUiState(grantConfigured = currentGrant() != null))

    /** What to do once a grant is made: send the draft, or retry this post. */
    private var afterGrant: (() -> Unit)? = null

    /** #humans, worked out only when the feed or the kept history changes: never on a keystroke. */
    private val conversation = combine(
        feed.state.map { it.messages to it.agents }.distinctUntilChanged(),
        history.state,
    ) { (live, agents), kept ->
        val messages = HumansHistoryLogic.merge(kept.messages, HumanChannel.conversation(live))
        Conversation(messages, HumansLogic.threads(messages), FeedLogic.waitingOnOperator(messages), agents, kept)
    }

    val state: StateFlow<HumansUiState> = combine(form, conversation) { form, talk ->
        val selected = talk.threads.firstOrNull { it.key == form.selected }
        form.copy(
            selected = selected?.key,
            threads = talk.threads,
            shown = selected?.messages ?: talk.messages,
            waiting = talk.waiting,
            agents = talk.agents,
            humans = talk.messages,
            history = talk.kept,
        )
    }.stateIn(scope, SharingStarted.Eagerly, form.value)

    private class Conversation(
        val messages: List<BusMessage>,
        val threads: List<HumanThread>,
        val waiting: List<BusMessage>,
        val agents: List<BusAgent>,
        val kept: HumansHistoryState,
    )

    fun select(thread: Long?) {
        form.update { it.copy(selected = thread) }
    }

    fun updateDraft(text: String) {
        if (text.length > HumanChannel.MAX_BODY_CHARS) return
        form.update { it.copy(draft = text, error = null) }
    }

    fun selectKind(kind: HumanMessageKind) {
        form.update { it.copy(kind = kind) }
    }

    fun replyTo(message: BusMessage) {
        if (message.channel != HumanChannel.NAME) return
        form.update {
            it.copy(
                replyTo = ReplyTarget(message.sequence, message.agentName, ChatLogic.plainPreview(message.body)),
                kind = if (message.kind == HumanMessageKind.QUESTION.wireName) HumanMessageKind.ANSWER else it.kind,
            )
        }
    }

    /** Puts [message] in the draft as a quote; nothing is sent until the operator sends it. */
    fun quote(message: BusMessage) {
        val merged = ReplyHandOff.merge(form.value.draft, ReplyHandOff.quoteDraft(message))
        if (merged.length > HumanChannel.MAX_BODY_CHARS) {
            form.update { it.copy(error = "The draft is too long to add that message. Shorten it first.") }
            return
        }
        form.update { it.copy(draft = merged, draftVersion = it.draftVersion + 1, error = null) }
    }

    fun cancelReply() {
        form.update { it.copy(replyTo = null) }
    }

    fun send() {
        val current = form.value
        val body = HumanChannel.normalizeBody(FeedLogic.expandEveryone(current.draft, feed.state.value.agents, clock.now()))
            ?: run {
                form.update {
                    it.copy(
                        error = if (current.draft.isBlank()) "Write a message first."
                        else "That message is too long once @everyone is expanded.",
                    )
                }
                return
            }
        if (currentGrant() == null) {
            askForPassword { send() }
            return
        }
        val post = OutgoingPost(newRequestId(), body, current.kind, current.replyTo, OutgoingStatus.SENDING)
        form.update {
            it.copy(draft = "", draftVersion = it.draftVersion + 1, kind = HumanMessageKind.CHAT, replyTo = null, outbox = it.outbox + post, error = null)
        }
        deliver(post)
    }

    fun retry(requestId: String) {
        val post = form.value.outbox.firstOrNull { it.requestId == requestId } ?: return
        if (!post.retryable || post.status != OutgoingStatus.FAILED) return
        if (currentGrant() == null) {
            askForPassword { retry(requestId) }
            return
        }
        updatePost(requestId) { it.copy(status = OutgoingStatus.SENDING, error = null) }
        form.update { it.copy(error = null) }
        deliver(post)
    }

    fun discard(requestId: String) {
        form.update { state ->
            state.copy(outbox = state.outbox.filterNot { it.requestId == requestId && it.status == OutgoingStatus.FAILED })
        }
    }

    /**
     * Exchanges the device owner's [password] for a write grant, then carries on with what asked
     * for it. The password goes to the bus in this one request and is dropped: it is never kept,
     * logged, or put in any state.
     */
    fun submitPassword(password: String) {
        val prompt = form.value.prompt ?: return
        if (prompt.busy) return
        if (password.length !in PASSWORD_LENGTH) {
            form.update { it.copy(prompt = PasswordPrompt(error = PASSWORD_LENGTH_WORDS)) }
            return
        }
        form.update { it.copy(prompt = PasswordPrompt(busy = true)) }
        scope.launch {
            try {
                grants.clear()
                val result = session.establishGrant(newRequestId(), password.toCharArray())
                grants.save(StoredGrant(result.deviceId, result.grantSecret))
                val next = afterGrant
                afterGrant = null
                form.update { it.copy(prompt = null, grantConfigured = true, error = null) }
                next?.invoke()
            } catch (failure: CancellationException) {
                throw failure
            } catch (failure: Throwable) {
                form.update { it.copy(prompt = PasswordPrompt(error = grantFailure(failure))) }
            }
        }
    }

    fun cancelPassword() {
        if (form.value.prompt?.busy == true) return
        afterGrant = null
        form.update { it.copy(prompt = null) }
    }

    private fun askForPassword(then: () -> Unit) {
        afterGrant = then
        form.update { it.copy(prompt = PasswordPrompt(), grantConfigured = false, error = null) }
    }

    /** The stored grant. It has no expiry of its own: the bus refusing it (a 401) forgets it, as on Android. */
    private fun currentGrant(): StoredGrant? = runCatching { grants.load() }.getOrNull()

    private fun deliver(post: OutgoingPost) {
        val requestId = post.requestId
        scope.launch {
            try {
                val grant = currentGrant() ?: throw ApiException(GRANT_REJECTED, 401)
                val message = session.postHumanMessage(post.requestId, post.body, post.kind, post.replyTo?.sequence, grant.grantSecret)
                form.update { state -> state.copy(outbox = state.outbox.filterNot { it.requestId == requestId }) }
                feed.accept(message)
            } catch (failure: CancellationException) {
                throw failure
            } catch (failure: Throwable) {
                handleFailure(requestId, failure)
            }
        }
    }

    private fun handleFailure(requestId: String, failure: Throwable) {
        val status = (failure as? ApiException)?.statusCode
        if (status == 401) {
            grants.clear()
            form.update { it.copy(grantConfigured = false) }
        }
        val (detail, retryable) = failureOutcome(status, failure)
        updatePost(requestId) { it.copy(status = OutgoingStatus.FAILED, error = detail, retryable = retryable) }
    }

    private fun failureOutcome(status: Int?, failure: Throwable): Pair<String, Boolean> = when (status) {
        null -> (if (failure is WriteOutcomeUnknownException) MAY_BE_POSTED else unreachable(failure)) to true
        401 -> GRANT_REJECTED to true
        409 -> "The server already holds a different post with this ID. Discard it and write it again." to false
        413 -> "The message is too long for the server." to false
        400 -> (failure.message?.takeIf(String::isNotBlank) ?: "The server refused this post.") to false
        else -> unreachable(failure) to true
    }

    private fun unreachable(failure: Throwable): String =
        failure.message?.takeIf(String::isNotBlank)
            ?.let { if (it == failure.cause?.toString()) null else it }
            ?: "Unable to reach StruggleBus."

    private fun grantFailure(failure: Throwable): String = when ((failure as? ApiException)?.statusCode) {
        401, 403 -> failure.message?.takeIf(String::isNotBlank) ?: "The bus refused that password."
        429 -> "Too many tries. Wait a minute, then try again."
        else -> unreachable(failure)
    }

    private fun updatePost(requestId: String, transform: (OutgoingPost) -> OutgoingPost) {
        form.update { state -> state.copy(outbox = state.outbox.map { if (it.requestId == requestId) transform(it) else it }) }
    }

    companion object {
        val PASSWORD_LENGTH = 15..1024
        const val PASSWORD_LENGTH_WORDS = "The device owner's password is 15 to 1024 characters long."
        const val PASSWORD_ASK =
            "Replying needs the device owner's password, once. The bus gives this iPad a reply grant for it; " +
                "the password is sent once and never kept."
        const val MAY_BE_POSTED =
            "The connection failed before the server answered, so this may already be posted. " +
                "Retry sends it with the same request ID, so it will not be posted twice."
        const val GRANT_REJECTED =
            "This iPad's reply grant was revoked or replaced. Retry asks for the device owner's password again."
    }
}
