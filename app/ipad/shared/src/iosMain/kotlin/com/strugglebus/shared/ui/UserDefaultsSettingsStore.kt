package com.strugglebus.shared.ui

import platform.Foundation.NSUserDefaults

/** The theme choice and the #humans period in NSUserDefaults. They hold nothing secret. */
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

    override fun loadHumansKeep(): HumansKeep = HumansKeep.of(defaults.stringForKey(HUMANS_KEEP)?.toIntOrNull())

    override fun saveHumansKeep(keep: HumansKeep) {
        defaults.setObject(keep.days.toString(), HUMANS_KEEP)
    }

    private companion object {
        const val MODE = "theme.mode"
        const val DARK = "theme.dark"
        const val LIGHT = "theme.light"
        const val HUMANS_KEEP = "humans.keepDays"
    }
}
