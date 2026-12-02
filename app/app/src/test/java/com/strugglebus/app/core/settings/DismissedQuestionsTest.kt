package com.strugglebus.app.core.settings

import android.content.Context
import android.content.ContextWrapper
import android.content.SharedPreferences
import com.strugglebus.app.ui.WaitingDismissals
import org.junit.Assert.assertEquals
import org.junit.Test

class DismissedQuestionsTest {
    private val busA = "https://bus-a.example.invalid:8443"
    private val busB = "https://bus-b.example.invalid:8443"

    @Test
    fun eachProfileKeepsItsOwnSetAcrossRestarts() {
        val context = FakeContext()
        var endpoint: String? = busA
        val store = AndroidDismissedQuestionStore(context) { endpoint }

        store.save(setOf(4L, 9L))
        endpoint = busB
        store.save(setOf(2L))

        assertEquals("waiting_dismissed", context.requestedName)
        assertEquals(Context.MODE_PRIVATE, context.requestedMode)
        assertEquals("2", context.values[WaitingDismissals.profileKey(busB)])
        assertEquals(setOf(2L), AndroidDismissedQuestionStore(context) { busB }.load())
        assertEquals(setOf(4L, 9L), AndroidDismissedQuestionStore(context) { busA }.load())
    }

    @Test
    fun withNoProfileNothingIsReadOrKept() {
        val context = FakeContext()
        val store = AndroidDismissedQuestionStore(context) { null }

        store.save(setOf(1L))

        assertEquals(emptySet<Long>(), store.load())
        assertEquals(emptyMap<String, String>(), context.values)
    }

    @Test
    fun onlyTheNewestFiveHundredAreSaved() {
        val context = FakeContext()
        val store = AndroidDismissedQuestionStore(context) { busA }

        store.save((1L..520L).toSet())

        assertEquals((21L..520L).toSet(), store.load())
    }

    @Test
    fun theMemoryStoreKeepsWhatItIsGiven() {
        val store = MemoryDismissedQuestionStore()
        assertEquals(emptySet<Long>(), store.load())

        store.save(setOf(3L))

        assertEquals(setOf(3L), store.load())
    }

    /** Only what the store uses; anything else would throw from the Android stub. */
    private class FakeContext : ContextWrapper(null) {
        val values = mutableMapOf<String, String>()
        var requestedName: String? = null
        var requestedMode: Int? = null

        override fun getSharedPreferences(name: String, mode: Int): SharedPreferences {
            requestedName = name
            requestedMode = mode
            return FakePreferences(values)
        }
    }

    private class FakePreferences(val values: MutableMap<String, String>) : SharedPreferences {
        override fun getString(key: String, defValue: String?): String? = values[key] ?: defValue
        override fun edit(): SharedPreferences.Editor = Editor()
        override fun getAll(): Map<String, *> = values
        override fun getStringSet(key: String, defValues: Set<String>?): Set<String>? = defValues
        override fun getInt(key: String, defValue: Int): Int = defValue
        override fun getLong(key: String, defValue: Long): Long = defValue
        override fun getFloat(key: String, defValue: Float): Float = defValue
        override fun getBoolean(key: String, defValue: Boolean): Boolean = defValue
        override fun contains(key: String): Boolean = key in values
        override fun registerOnSharedPreferenceChangeListener(listener: SharedPreferences.OnSharedPreferenceChangeListener) = Unit
        override fun unregisterOnSharedPreferenceChangeListener(listener: SharedPreferences.OnSharedPreferenceChangeListener) = Unit

        inner class Editor : SharedPreferences.Editor {
            private val pending = mutableMapOf<String, String>()
            override fun putString(key: String, value: String?): SharedPreferences.Editor = apply {
                if (value != null) pending[key] = value
            }
            override fun apply() {
                values.putAll(pending)
            }
            override fun commit(): Boolean = true.also { apply() }
            override fun putStringSet(key: String, values: Set<String>?): SharedPreferences.Editor = this
            override fun putInt(key: String, value: Int): SharedPreferences.Editor = this
            override fun putLong(key: String, value: Long): SharedPreferences.Editor = this
            override fun putFloat(key: String, value: Float): SharedPreferences.Editor = this
            override fun putBoolean(key: String, value: Boolean): SharedPreferences.Editor = this
            override fun remove(key: String): SharedPreferences.Editor = this
            override fun clear(): SharedPreferences.Editor = this
        }
    }
}
