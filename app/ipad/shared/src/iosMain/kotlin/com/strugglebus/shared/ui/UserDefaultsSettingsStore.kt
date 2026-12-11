package com.strugglebus.shared.ui

import platform.Foundation.NSUserDefaults

/** The theme choice in NSUserDefaults. It holds nothing secret. */
class UserDefaultsSettingsStore(private val defaults: NSUserDefaults = NSUserDefaults.standardUserDefaults) : SettingsStore {
    override fun loadTheme(): ThemeSettings {
        val fallback = ThemeSettings()
        return ThemeSettings(
            mode = defaults.stringForKey(MODE)?.let { name -> ThemeMode.entries.firstOrNull { it.name == name } } ?: fallback.mode,
            darkThemeId = defaults.stringForKey(DARK) ?: fallback.darkThemeId,
            lightThemeId = defaults.stringForKey(LIGHT) ?: fallback.lightThemeId,
        )
    }

    override fun saveTheme(settings: ThemeSettings) {
        defaults.setObject(settings.mode.name, MODE)
        defaults.setObject(settings.darkThemeId, DARK)
        defaults.setObject(settings.lightThemeId, LIGHT)
    }

    private companion object {
        const val MODE = "theme.mode"
        const val DARK = "theme.dark"
        const val LIGHT = "theme.light"
    }
}
