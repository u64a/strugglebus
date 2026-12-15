package com.strugglebus.app.core.settings

import android.content.Context
import android.content.ContextWrapper
import android.content.SharedPreferences
import com.strugglebus.app.core.model.HumansRetention
import com.strugglebus.app.ui.theme.Themes
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AppSettingsTest {
    private val darkPalette = Themes.all.first { !it.isLight && it.id != Themes.DEFAULT_DARK }
    private val lightPalette = Themes.all.first { it.isLight && it.id != Themes.DEFAULT_LIGHT }

    @Test
    fun nothingStoredGivesTheDefaults() {
        val settings = AppSettings(FakeContext())

        assertEquals(ThemeSettings(), settings.theme.value)
        assertEquals(ThemeMode.DARK, settings.theme.value.mode)
    }

    @Test
    fun storedChoicesAreReadBack() {
        val context = FakeContext(
            mapOf("mode" to "SYSTEM", "dark_theme" to darkPalette.id, "light_theme" to lightPalette.id),
        )

        assertEquals(
            ThemeSettings(ThemeMode.SYSTEM, darkPalette.id, lightPalette.id),
            AppSettings(context).theme.value,
        )
        assertEquals("appearance", context.requestedName)
        assertEquals(Context.MODE_PRIVATE, context.requestedMode)
    }

    @Test
    fun aModeTheAppDoesNotKnowFallsBackToDark() {
        val settings = AppSettings(FakeContext(mapOf("mode" to "sepia")))

        assertEquals(ThemeMode.DARK, settings.theme.value.mode)
    }

    @Test
    fun settingTheModeIsKeptAndSaved() {
        val context = FakeContext()
        val settings = AppSettings(context)

        settings.setMode(ThemeMode.LIGHT)

        assertEquals(ThemeMode.LIGHT, settings.theme.value.mode)
        assertEquals(
            mapOf("mode" to "LIGHT", "dark_theme" to Themes.DEFAULT_DARK, "light_theme" to Themes.DEFAULT_LIGHT),
            context.preferences.values,
        )
        assertEquals(ThemeMode.LIGHT, AppSettings(context).theme.value.mode)
    }

    @Test
    fun pickingALightThemeSwitchesToLight() {
        val context = FakeContext()
        val settings = AppSettings(context)

        settings.selectTheme(lightPalette)

        assertEquals(ThemeSettings(ThemeMode.LIGHT, Themes.DEFAULT_DARK, lightPalette.id), settings.theme.value)
        assertEquals(lightPalette.id, context.preferences.values["light_theme"])
        assertEquals("LIGHT", context.preferences.values["mode"])
    }

    @Test
    fun pickingADarkThemeSwitchesToDark() {
        val settings = AppSettings(FakeContext(mapOf("mode" to "LIGHT")))

        settings.selectTheme(darkPalette)

        assertEquals(ThemeSettings(ThemeMode.DARK, darkPalette.id, Themes.DEFAULT_LIGHT), settings.theme.value)
    }

    @Test
    fun pickingAThemeWhileFollowingThePhoneKeepsFollowingIt() {
        val settings = AppSettings(FakeContext(mapOf("mode" to "SYSTEM")))

        settings.selectTheme(lightPalette)
        settings.selectTheme(darkPalette)

        assertEquals(ThemeSettings(ThemeMode.SYSTEM, darkPalette.id, lightPalette.id), settings.theme.value)
    }

    @Test
    fun resolveGivesTheThemeForTheMode() {
        val chosen = ThemeSettings(ThemeMode.DARK, darkPalette.id, lightPalette.id)

        assertEquals(darkPalette.id, chosen.resolve(systemPrefersLight = true).id)
        assertEquals(lightPalette.id, chosen.copy(mode = ThemeMode.LIGHT).resolve(systemPrefersLight = false).id)
        assertEquals(lightPalette.id, chosen.copy(mode = ThemeMode.SYSTEM).resolve(systemPrefersLight = true).id)
        assertEquals(darkPalette.id, chosen.copy(mode = ThemeMode.SYSTEM).resolve(systemPrefersLight = false).id)
    }

    @Test
    fun resolveNeverGivesADarkThemeForLight() {
        // A dark id stored as the light choice must not make the light mode dark.
        val mixed = ThemeSettings(ThemeMode.LIGHT, darkPalette.id, darkPalette.id)

        assertTrue(mixed.resolve(systemPrefersLight = false).isLight)
        assertFalse(mixed.copy(mode = ThemeMode.DARK).resolve(systemPrefersLight = true).isLight)
    }

    @Test
    fun humansKeepsThirtyDaysUntilAnotherPeriodIsChosen() {
        val context = FakeContext()
        val settings = AppSettings(context)
        assertEquals(HumansRetention.DAYS_30, settings.humansRetention.value)

        settings.setHumansRetention(HumansRetention.DAYS_7)

        assertEquals(HumansRetention.DAYS_7, settings.humansRetention.value)
        assertEquals(HumansRetention.DAYS_7, AppSettings(context).humansRetention.value)
    }

    @Test
    fun aStoredPeriodTheAppDoesNotOfferFallsBackToThirtyDays() {
        val settings = AppSettings(FakeContext(mapOf("humans_days" to "5")))

        assertEquals(HumansRetention.DAYS_30, settings.humansRetention.value)
    }

    /** Only what AppSettings uses; anything else would throw from the Android stub. */
    private class FakeContext(stored: Map<String, String> = emptyMap()) : ContextWrapper(null) {
        val preferences = FakePreferences(stored.toMutableMap())
        var requestedName: String? = null
        var requestedMode: Int? = null

        override fun getSharedPreferences(name: String, mode: Int): SharedPreferences {
            requestedName = name
            requestedMode = mode
            return preferences
        }
    }

    private class FakePreferences(val values: MutableMap<String, String>) : SharedPreferences {
        override fun getString(key: String, defValue: String?): String? = values[key] ?: defValue
        override fun edit(): SharedPreferences.Editor = Editor()
        override fun getAll(): Map<String, *> = values
        override fun getStringSet(key: String, defValues: Set<String>?): Set<String>? = defValues
        override fun getInt(key: String, defValue: Int): Int = values[key]?.toInt() ?: defValue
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
            override fun putInt(key: String, value: Int): SharedPreferences.Editor = apply {
                pending[key] = value.toString()
            }
            override fun putLong(key: String, value: Long): SharedPreferences.Editor = this
            override fun putFloat(key: String, value: Float): SharedPreferences.Editor = this
            override fun putBoolean(key: String, value: Boolean): SharedPreferences.Editor = this
            override fun remove(key: String): SharedPreferences.Editor = this
            override fun clear(): SharedPreferences.Editor = this
        }
    }
}
