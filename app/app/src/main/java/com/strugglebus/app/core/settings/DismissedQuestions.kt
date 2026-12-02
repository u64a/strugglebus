package com.strugglebus.app.core.settings

import android.content.Context
import com.strugglebus.app.ui.WaitingDismissals

/** The "Waiting on you" questions dismissed for the current bus profile. */
interface DismissedQuestionStore {
    fun load(): Set<Long>
    fun save(dismissed: Set<Long>)
}

/** Kept only while the app runs. */
class MemoryDismissedQuestionStore : DismissedQuestionStore {
    private var dismissed: Set<Long> = emptySet()
    override fun load(): Set<Long> = dismissed
    override fun save(dismissed: Set<Long>) {
        this.dismissed = dismissed
    }
}

/**
 * Kept in the app's private preferences, one entry per bus profile. [profileEndpoint] names the
 * current profile; with none enrolled nothing is read or kept. Nothing here is sensitive.
 */
class AndroidDismissedQuestionStore(
    context: Context,
    private val profileEndpoint: () -> String?,
) : DismissedQuestionStore {
    private val preferences = context.getSharedPreferences(PREFERENCES, Context.MODE_PRIVATE)

    override fun load(): Set<Long> {
        val key = currentKey() ?: return emptySet()
        return WaitingDismissals.decode(preferences.getString(key, null))
    }

    override fun save(dismissed: Set<Long>) {
        val key = currentKey() ?: return
        preferences.edit().putString(key, WaitingDismissals.encode(WaitingDismissals.trim(dismissed))).apply()
    }

    private fun currentKey(): String? = profileEndpoint()?.let(WaitingDismissals::profileKey)

    private companion object {
        const val PREFERENCES = "waiting_dismissed"
    }
}
