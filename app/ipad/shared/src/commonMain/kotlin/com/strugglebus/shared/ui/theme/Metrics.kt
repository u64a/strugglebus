package com.strugglebus.shared.ui.theme

import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/**
 * Sizes taken from the Windows App (`app/windows/StruggleBusMonitor/Styles.xaml` and `MainWindow.xaml`), so the
 * iPad's shared pieces match it. Named here rather than written into a screen.
 */
object Metrics {
    // The navigation rail (MainWindow's rail column and the NavItem style).
    val railWidth = 76.dp
    val railPaddingV = 10.dp
    val railItemMarginH = 8.dp
    val railItemMarginV = 2.dp
    val railItemPaddingV = 9.dp
    val railItemRadius = 6.dp
    val railIconSize = 24.dp
    const val RAIL_ICON_STROKE = 1.8f
    val railLabelGap = 3.dp
    val railLabelSize = 11.sp

    // A selectable row's accent bar (RowItem), and the Monitor's agent row (AgentList's item template).
    val rowBarWidth = 2.dp
    val agentRowPaddingStart = 10.dp
    val agentRowPaddingEnd = 12.dp
    val agentRowPaddingV = 8.dp
    val agentMetaGap = 2.dp

    // The presence dot (PresenceDot): filled when active, a ring when idle, a thin ring when offline.
    val presenceDotSize = 8.dp
    val presenceDotGap = 10.dp
    val presenceIdleRing = 2.dp
    val presenceOfflineRing = 1.dp

    // Small and muted text (MutedText).
    val mutedTextSize = 12.sp

    // The theme picker's cards (ThemeCardButton): a ring when chosen, around a card painted in its palette. Windows
    // fits five across; an iPad in portrait has room for three, and smaller swatch dots than Windows' 18.
    const val THEME_COLUMNS = 3
    val themeRingWidth = 2.dp
    val themeRingRadius = 9.dp
    val themeRingPadding = 3.dp
    val themeCardRadius = 6.dp
    val themeCardPaddingH = 12.dp
    val themeCardPaddingV = 11.dp
    val themeSwatchDot = 10.dp
    val themeSwatchGap = 3.dp

    // Every screen's left and right edge on the iPad.
    val screenEdge = 20.dp

    // The Hosts screen (MainWindow's Hosts page; Styles.xaml's Label, KindBadge, HostNameCell, HostFigureCell,
    // HostStateText, BarTrack, BarFill, Card and HostFactTemplate; HostsListLogic's bar sizes).
    val hairline = 1.dp
    val hostRowPaddingV = 7.dp
    val hostLineGap = 4.dp
    val hostCellGap = 16.dp
    val hostNameSize = 13.sp
    val hostFigureSize = 12.sp
    val hostStateSize = 11.sp
    val hostHeadingSize = 15.sp
    val labelSize = 12.sp
    val badgeRadius = 3.dp
    val badgePaddingH = 6.dp
    val badgePaddingV = 1.dp
    val badgeGap = 10.dp
    val barLength = 56.dp
    val barHeight = 8.dp
    val barRadius = 2.dp
    val barFillRadius = 1.dp
    val barGap = 8.dp
    val cardRadius = 6.dp
    val cardPaddingH = 12.dp
    val cardPaddingV = 10.dp
    val detailPadding = 18.dp
    val sectionGap = 14.dp
    val workerPaddingV = 6.dp
    val factLabelWidth = 104.dp
    val factGap = 8.dp
    val factPaddingV = 2.dp

    /** The Hosts chart, as the Windows App's twelve-hour chart: its height, line weights and the legend's swatches. */
    val chartHeight = 120.dp
    val chartLine = 2.dp
    val chartFaintLine = 1.5.dp
    val chartDot = 2.dp
    val chartAxisSize = 11.sp
    val legendSwatch = 10.dp
    val legendSwatchHeight = 3.dp
    val workerNameSize = 14.sp

    /** The Hosts details split into two columns from this width: an iPad in landscape, not in portrait. */
    val hostDetailTwoColumnsFrom = 640.dp
}
