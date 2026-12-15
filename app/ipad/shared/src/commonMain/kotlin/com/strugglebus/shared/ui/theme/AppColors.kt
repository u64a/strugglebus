package com.strugglebus.shared.ui.theme


/**
 * The colours the screens draw with, from one of the App's palettes. Every text colour is pushed
 * toward the foreground until it reads at 4.5:1 on every surface text sits on ([backgrounds]), not
 * only the page, so each palette passes WCAG AA wherever the iPad shows text.
 */
data class AppColors(
    val isLight: Boolean,
    val background: Int,
    val surface: Int,
    val raised: Int,
    val selected: Int,
    val line: Int,
    val text: Int,
    val muted: Int,
    val accent: Int,
    val onAccent: Int,
    val accentText: Int,
    val okText: Int,
    val warnText: Int,
    val badText: Int,
    val ok: Int,
    val warn: Int,
    val bad: Int,
    val onBad: Int,
) {
    /** Every surface text is drawn on. */
    val backgrounds: List<Int> get() = listOf(background, surface, raised, selected)

    /** Every text colour drawn on [backgrounds]. */
    val texts: List<Int> get() = listOf(text, muted, accentText, okText, warnText, badText)

    /** The Hosts chart's lines, as the Windows App's: busy workers bright, CPU faint, and memory in use. */
    val chartWorkers: Int get() = accent
    val chartCpu: Int get() = muted
    val chartMemory: Int get() = okText

    companion object {
        const val MINIMUM_CONTRAST = 4.5

        fun from(palette: ThemePalette): AppColors {
            val derived = Themes.derive(palette)
            val backgrounds = listOf(derived.bg, derived.surface1, derived.surface2, derived.accentSoft)
            fun readable(start: Int): Int {
                var amount = 0.0
                while (amount <= 1.0) {
                    val candidate = Themes.mix(derived.fg, start, amount)
                    if (backgrounds.all { Themes.contrast(candidate, it) >= MINIMUM_CONTRAST }) return candidate
                    amount += 0.04
                }
                // The foreground itself falls short on a surface: black or white, whichever reads best.
                return listOf(derived.fg, 0x000000, 0xffffff).maxBy { c -> backgrounds.minOf { Themes.contrast(c, it) } }
            }
            return AppColors(
                isLight = palette.isLight,
                background = derived.bg,
                surface = derived.surface1,
                raised = derived.surface2,
                selected = derived.accentSoft,
                line = derived.line,
                text = readable(derived.fg),
                muted = readable(derived.muted),
                accent = derived.accent,
                onAccent = derived.onAccent,
                accentText = readable(derived.accentText),
                okText = readable(derived.okText),
                warnText = readable(palette.warn),
                badText = readable(derived.badText),
                ok = derived.ok,
                warn = derived.warn,
                bad = derived.bad,
                onBad = derived.onBad,
            )
        }
    }
}
