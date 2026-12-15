package com.strugglebus.app.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.strugglebus.app.activity.HumansHistorySource
import com.strugglebus.app.activity.HumansPoster
import com.strugglebus.app.core.model.BusAgent
import com.strugglebus.app.core.model.BusMessage
import com.strugglebus.app.core.model.HumanChannel
import com.strugglebus.app.core.model.HumanMessageKind
import com.strugglebus.app.core.model.HumansHistory
import com.strugglebus.app.core.model.HumansRetention
import com.strugglebus.app.core.network.ApiException
import com.strugglebus.app.core.network.WriteOutcomeUnknownException
import com.strugglebus.app.core.settings.DismissedQuestionStore
import com.strugglebus.app.core.settings.MemoryDismissedQuestionStore
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.time.Instant
import java.util.UUID

enum class OutgoingStatus { SENDING, FAILED }

data class ReplyTarget(val sequence: Long, val author: String, val preview: String)

data class OutgoingPost(
    /** Fixed for the life of the post so every retry is idempotent on the server. */
    val requestId: String,
    val body: String,
    val kind: HumanMessageKind,
    val replyTo: ReplyTarget?,
    val status: OutgoingStatus,
    val error: String? = null,
    val retryable: Boolean = true,
)

data class HumansUiState(
    val grantConfigured: Boolean = false,
    val draft: String = "",
    val kind: HumanMessageKind = HumanMessageKind.CHAT,
    val replyTo: ReplyTarget? = null,
    val outbox: List<OutgoingPost> = emptyList(),
    val error: String? = null,
    /** Sequence numbers of "Waiting on you" questions dismissed on this phone. */
    val dismissed: Set<Long> = emptySet(),
    /** The last dismissal, while its UNDO is still offered. */
    val undo: DismissChange? = null,
    /** #humans for the chosen period, from the cache and the bus, oldest first. */
    val history: List<BusMessage> = emptyList(),
    /** When [history] was last read from the bus; null when it never has been for this enrolment. */
    val historySyncedAt: Instant? = null,
    val historyUpdating: Boolean = false,
    /** The last attempt to read #humans from the bus failed. */
    val historyFailed: Boolean = false,
    val retentionDays: Int = HumansRetention.DEFAULT.days,
)

class HumansViewModel(
    private val poster: HumansPoster,
    private val dismissedStore: DismissedQuestionStore = MemoryDismissedQuestionStore(),
    private val historySource: HumansHistorySource? = null,
) : ViewModel() {
    private val _uiState = MutableStateFlow(
        HumansUiState(
            grantConfigured = poster.canPost(),
            dismissed = dismissedStore.load(),
            retentionDays = historySource?.retention()?.days ?: HumansRetention.DEFAULT.days,
        ),
    )
    val uiState: StateFlow<HumansUiState> = _uiState.asStateFlow()
    private val postedMessages = Channel<BusMessage>(Channel.UNLIMITED)
    private var refreshJob: Job? = null

    /** Accepted posts, so the feed can show them before the live stream delivers them. */
    val posted: Flow<BusMessage> = postedMessages.receiveAsFlow()

    init {
        reloadHistory()
    }

    /** Shows what this enrolment has cached, at once; nothing when the phone isn't enrolled. */
    fun reloadHistory() {
        val source = historySource ?: return
        refreshJob?.cancel()
        refreshJob = null
        viewModelScope.launch {
            val cache = runCatching { source.cached() }.getOrNull()
            _uiState.update {
                it.copy(
                    history = cache?.messages.orEmpty(),
                    historySyncedAt = cache?.syncedAt,
                    historyUpdating = false,
                    historyFailed = false,
                    retentionDays = source.retention().days,
                )
            }
        }
    }

    /** Reads #humans newer than the cache from the bus, and older when the period grew. */
    fun refreshHistory() {
        val source = historySource ?: return
        if (refreshJob?.isActive == true) return
        _uiState.update { it.copy(historyUpdating = true, retentionDays = source.retention().days) }
        refreshJob = viewModelScope.launch {
            try {
                val cache = source.refresh()
                _uiState.update {
                    it.copy(
                        // Live messages that arrived during the load are kept.
                        history = HumansHistory.merge(cache.messages, it.history.filter { m ->
                            m.sequence > cache.syncedThrough
                        }),
                        historySyncedAt = cache.syncedAt,
                        historyUpdating = false,
                        historyFailed = false,
                    )
                }
            } catch (failure: CancellationException) {
                _uiState.update { it.copy(historyUpdating = false) }
                throw failure
            } catch (_: Throwable) {
                _uiState.update { it.copy(historyUpdating = false, historyFailed = true) }
            }
        }
    }

    /** Keeps the live feed's #humans messages, so they stay when the feed's window moves on. */
    fun rememberLive(messages: List<BusMessage>) {
        val known = _uiState.value.history.mapTo(HashSet(), BusMessage::sequence)
        val fresh = messages.filter { it.channel == HumanChannel.NAME && it.sequence !in known }
        if (fresh.isEmpty()) return
        _uiState.update { it.copy(history = HumansHistory.merge(it.history, fresh)) }
        val source = historySource ?: return
        viewModelScope.launch { runCatching { source.remember(fresh) } }
    }

    /** The period changed: a shorter one trims at once; a longer one is filled at the next load. */
    fun applyRetention() {
        val source = historySource ?: return
        viewModelScope.launch {
            val retention = source.retention()
            val cutoff = HumansHistory.cutoff(Instant.now(), retention)
            runCatching { source.trim() }
            _uiState.update {
                it.copy(
                    history = it.history.filter { m -> HumansHistory.isWithin(m, cutoff) },
                    retentionDays = retention.days,
                )
            }
        }
    }

    fun refreshGrant() {
        _uiState.update { it.copy(grantConfigured = poster.canPost()) }
    }

    /** Reads the dismissed set again, in case the phone now follows a different bus profile. */
    fun reloadDismissed() {
        val stored = dismissedStore.load()
        _uiState.update { if (it.dismissed == stored) it else it.copy(dismissed = stored, undo = null) }
    }

    /** Hides [questions] from "Waiting on you", for good, with UNDO offered. */
    fun dismiss(questions: List<BusMessage>) {
        val state = _uiState.value
        val (kept, change) = WaitingDismissals.dismiss(state.dismissed, questions.map(BusMessage::sequence))
        if (change.added.isEmpty()) return
        dismissedStore.save(kept)
        _uiState.update { it.copy(dismissed = kept, undo = change) }
    }

    /** Puts back what the last dismissal hid. */
    fun undoDismiss() {
        val undo = _uiState.value.undo ?: return
        val restored = WaitingDismissals.undo(_uiState.value.dismissed, undo)
        dismissedStore.save(restored)
        _uiState.update { it.copy(dismissed = restored, undo = null) }
    }

    /** UNDO for [undo] is no longer offered. A newer dismissal keeps its own. */
    fun forgetUndo(undo: DismissChange) {
        _uiState.update { if (it.undo == undo) it.copy(undo = null) else it }
    }

    fun updateDraft(text: String) {
        if (text.length > HumanChannel.MAX_BODY_CHARS) return
        _uiState.update { it.copy(draft = text, error = null) }
    }

    fun selectKind(kind: HumanMessageKind) {
        _uiState.update { it.copy(kind = kind) }
    }

    fun replyTo(message: BusMessage) {
        if (message.channel != HumanChannel.NAME) return
        _uiState.update {
            it.copy(
                replyTo = ReplyTarget(
                    sequence = message.sequence,
                    author = message.agentName,
                    preview = MessagePreview.summarise(message.body).preview,
                ),
                kind = if (message.kind == HumanMessageKind.QUESTION.wireName) {
                    HumanMessageKind.ANSWER
                } else {
                    it.kind
                },
            )
        }
    }

    /**
     * Starts a draft about [message], from a long press on Humans or Monitor. Nothing is sent: the
     * draft waits in the box until the operator sends it. What was already in the box is kept.
     * A reply to a #humans message is also linked by the bus; quoted text is only ever plain text.
     */
    fun handOff(message: BusMessage, quote: Boolean) {
        val addition = if (quote) ReplyHandOff.quoteDraft(message) else ReplyHandOff.replyDraft(message)
        val merged = ReplyHandOff.merge(_uiState.value.draft, addition)
        if (merged.length > HumanChannel.MAX_BODY_CHARS) {
            _uiState.update { it.copy(error = "The draft is too long to add that message. Shorten it first.") }
            return
        }
        // The bus links a reply only to a message in the same channel, and the operator posts in #humans.
        if (!quote && ReplyHandOff.canLink(message)) replyTo(message)
        _uiState.update { it.copy(draft = merged, error = null) }
    }

    fun cancelReply() {
        _uiState.update { it.copy(replyTo = null) }
    }

    /** [agents] is the current roster, used to turn "@everyone" into the active agents' names. */
    fun send(agents: List<BusAgent> = emptyList(), now: Instant = Instant.now()) {
        val state = _uiState.value
        if (!state.grantConfigured) {
            _uiState.update { it.copy(error = GRANT_MISSING) }
            return
        }
        val body = HumanChannel.normalizeBody(FeedLogic.expandEveryone(state.draft, agents, now)) ?: run {
            _uiState.update {
                it.copy(
                    error = if (state.draft.isBlank()) "Write a message first."
                    else "That message is too long once @everyone is expanded.",
                )
            }
            return
        }
        val post = OutgoingPost(
            requestId = UUID.randomUUID().toString(),
            body = body,
            kind = state.kind,
            replyTo = state.replyTo,
            status = OutgoingStatus.SENDING,
        )
        _uiState.update {
            it.copy(
                draft = "",
                kind = HumanMessageKind.CHAT,
                replyTo = null,
                outbox = it.outbox + post,
                error = null,
            )
        }
        deliver(post)
    }

    fun retry(requestId: String) {
        val state = _uiState.value
        val post = state.outbox.firstOrNull { it.requestId == requestId } ?: return
        if (!post.retryable || post.status != OutgoingStatus.FAILED) return
        if (!state.grantConfigured) {
            _uiState.update { it.copy(error = GRANT_MISSING) }
            return
        }
        updatePost(requestId) { it.copy(status = OutgoingStatus.SENDING, error = null) }
        _uiState.update { it.copy(error = null) }
        deliver(post)
    }

    fun discard(requestId: String) {
        _uiState.update { state ->
            state.copy(outbox = state.outbox.filterNot {
                it.requestId == requestId && it.status == OutgoingStatus.FAILED
            })
        }
    }

    private fun deliver(post: OutgoingPost) {
        val requestId = post.requestId
        viewModelScope.launch {
            try {
                val message = poster.post(
                    requestId = post.requestId,
                    body = post.body,
                    kind = post.kind,
                    replyTo = post.replyTo?.sequence,
                )
                _uiState.update { state ->
                    state.copy(outbox = state.outbox.filterNot { it.requestId == requestId })
                }
                postedMessages.trySend(message)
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
            poster.clearGrant()
            _uiState.update { it.copy(grantConfigured = false) }
        }
        val (detail, retryable) = failureOutcome(status, failure)
        updatePost(requestId) {
            it.copy(status = OutgoingStatus.FAILED, error = detail, retryable = retryable)
        }
    }

    /** What to tell the operator about a failed post, and whether sending it again could work. */
    private fun failureOutcome(status: Int?, failure: Throwable): Pair<String, Boolean> = when (status) {
        null -> unansweredDetail(failure) to true
        401 -> GRANT_REJECTED to true
        409 -> "The server already holds a different post with this ID. Discard it and write it again." to false
        413 -> "The message is too long for the server." to false
        400 -> refusalDetail(failure) to false
        else -> unreachableDetail(failure) to true
    }

    /** The server's own reason for refusing the post, when it gave one. */
    private fun refusalDetail(failure: Throwable): String =
        failure.message?.takeIf(String::isNotBlank) ?: "The server refused this post."

    /**
     * No answer from the bus. When the post may have reached it, say so: a retry is safe, because
     * it is sent with the same request ID and the bus will not post it twice.
     */
    private fun unansweredDetail(failure: Throwable): String =
        if (failure is WriteOutcomeUnknownException) MAY_BE_POSTED else unreachableDetail(failure)

    /** The failure's message, unless it only repeats its cause, which says nothing to the operator. */
    private fun unreachableDetail(failure: Throwable): String =
        failure.message?.takeIf(String::isNotBlank)
            ?.let { if (it == failure.cause?.toString()) null else it }
            ?: "Unable to reach StruggleBus (${failure::class.java.simpleName})."

    private fun updatePost(requestId: String, transform: (OutgoingPost) -> OutgoingPost) {
        _uiState.update { state ->
            state.copy(outbox = state.outbox.map { if (it.requestId == requestId) transform(it) else it })
        }
    }

    private companion object {
        const val GRANT_MISSING =
            "Set up operator access on the ADMIN page before posting to #humans. " +
                "If you set it up before this update, set it up once more to enable chat."
        const val MAY_BE_POSTED =
            "The connection failed before the server answered, so this may already be posted. " +
                "Retry sends it with the same request ID, so it will not be posted twice."
        const val GRANT_REJECTED =
            "Operator access was revoked or replaced. Set it up again on the ADMIN page, then retry."
    }
}
