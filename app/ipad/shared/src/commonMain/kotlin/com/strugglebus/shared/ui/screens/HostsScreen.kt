package com.strugglebus.shared.ui.screens

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.TextUnit
import com.strugglebus.shared.ui.ChartPoint
import com.strugglebus.shared.ui.HostCard
import com.strugglebus.shared.ui.HostChart
import com.strugglebus.shared.ui.HostChartLogic
import com.strugglebus.shared.ui.HostFact
import com.strugglebus.shared.ui.HostHistoryState
import com.strugglebus.shared.ui.HostSort
import com.strugglebus.shared.ui.HostTone
import com.strugglebus.shared.ui.HostsLogic
import com.strugglebus.shared.ui.HostsModel
import com.strugglebus.shared.ui.theme.LocalAppColors
import com.strugglebus.shared.ui.theme.Metrics
import com.strugglebus.shared.ui.theme.toColor

private const val ABOUT =
    "What each PC that runs agent workers last told the bus about itself, refreshed every half minute. Whether a " +
        "host is reporting comes from the bus's own clock. Everything else is the host's own word."

private const val READ_ONLY =
    "Pause, resume, drain, update, tokens and sign-ins are on the Windows App: they need the owner's hardware key."

/**
 * Hosts, as the Windows App's Hosts page: the list of every host beside the one picked, with its workers, engines,
 * machine, release and facts. Read-only: nothing here sends a command.
 */
@Composable
fun HostsScreen(model: HostsModel) {
    val state by model.state.collectAsState()
    var showingDetail by remember { mutableStateOf(false) }
    ListDetail(
        showingDetail = showingDetail,
        onBack = { showingDetail = false },
        list = {
            LazyColumn(Modifier.fillMaxSize()) {
                item {
                    ScreenTitle("Hosts") {
                        TextButton(onClick = model::refresh, enabled = !state.loading) { Text(if (state.loading) "Reading…" else "Refresh") }
                    }
                    if (state.summary.isNotEmpty()) Note(state.summary)
                    state.message?.let { Note(it) }
                    Muted(ABOUT, Modifier.padding(horizontal = Metrics.screenEdge).padding(bottom = Metrics.sectionGap))
                    if (state.cards.isNotEmpty()) {
                        Row(Modifier.fillMaxWidth().padding(horizontal = Metrics.screenEdge), verticalAlignment = Alignment.CenterVertically) {
                            Label("All hosts", Modifier.weight(1f))
                            SortMenu(state.sort, model::sortBy)
                        }
                    }
                }
                items(state.cards, key = { it.agentId }) { card ->
                    ListRow(
                        selected = state.selectedCard?.agentId == card.agentId,
                        onClick = {
                            model.select(card.agentId)
                            showingDetail = true
                        },
                        accentBar = true,
                        padding = PaddingValues(horizontal = Metrics.screenEdge - Metrics.rowBarWidth, vertical = Metrics.hostRowPaddingV),
                    ) { HostLine(card) }
                }
            }
        },
        detail = {
            val card = state.selectedCard
            if (card == null) Note(state.message ?: "Pick a host to see it here.") else HostDetail(card, state.selectedHistory)
        },
    )
}

@Composable
private fun SortMenu(sort: HostSort, onSort: (HostSort) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        TextButton(onClick = { open = true }) { Text("Sort: ${sort.label}") }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            HostSort.entries.forEach { option ->
                DropdownMenuItem(
                    text = { Text(if (option == sort) "✓ ${option.label}" else option.label) },
                    onClick = {
                        onSort(option)
                        open = false
                    },
                )
            }
        }
    }
}

/** One line of the list, as the Windows App's "ALL HOSTS" table: name and state, then workers, memory and release. */
@Composable
private fun HostLine(card: HostCard) {
    val colors = LocalAppColors.current
    Row(verticalAlignment = Alignment.CenterVertically) {
        Mono(card.name, Metrics.hostNameSize, bold = true, modifier = Modifier.weight(1f))
        if (card.marker.isNotEmpty()) {
            Badge(card.marker, if (card.marker == "Problem") HostTone.OFF else HostTone.WARN)
            Spacer(Modifier.width(Metrics.factGap))
        }
        Badge(card.badge, card.tone)
    }
    Row(Modifier.padding(top = Metrics.hostLineGap), verticalAlignment = Alignment.CenterVertically) {
        WorkersBar(card.busyShare)
        Spacer(Modifier.width(Metrics.barGap))
        Mono(card.busyText, Metrics.hostFigureSize, modifier = Modifier.padding(end = Metrics.hostCellGap))
        if (card.memoryText.isNotEmpty()) Mono(card.memoryText, Metrics.hostFigureSize, modifier = Modifier.padding(end = Metrics.hostCellGap))
        Spacer(Modifier.weight(1f))
        Mono(card.versionText, Metrics.hostFigureSize, color = colors.muted)
    }
    Muted(card.seen, Modifier.padding(top = Metrics.hostLineGap))
}

/** Styles.xaml's BarTrack and BarFill: how many of its workers a host is using. Decorative: the figure beside it says it. */
@Composable
private fun WorkersBar(share: Float) {
    val colors = LocalAppColors.current
    Box(
        Modifier
            .width(Metrics.barLength)
            .height(Metrics.barHeight)
            .background(colors.raised.toColor(), RoundedCornerShape(Metrics.barRadius))
            .border(Metrics.hairline, colors.line.toColor(), RoundedCornerShape(Metrics.barRadius)),
    ) {
        if (share > 0f) {
            Box(
                Modifier
                    .fillMaxHeight()
                    .fillMaxWidth(share)
                    .background(colors.accent.toColor(), RoundedCornerShape(Metrics.barFillRadius)),
            )
        }
    }
}

@Composable
private fun HostDetail(card: HostCard, history: HostHistoryState?) {
    val colors = LocalAppColors.current
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(Metrics.detailPadding)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Mono(
                card.name,
                Metrics.hostHeadingSize,
                bold = true,
                color = colors.accentText,
                maxLines = 2,
                modifier = Modifier.weight(1f, fill = false).semantics { heading() },
            )
            Spacer(Modifier.width(Metrics.badgeGap))
            Badge(card.badge, card.tone)
        }
        Muted(card.seen, Modifier.padding(top = Metrics.factGap))
        if (card.since.isNotEmpty()) Muted(card.since, Modifier.padding(top = Metrics.factPaddingV))
        if (card.state.isNotEmpty() && card.state != card.badge) Muted(card.state, Modifier.padding(top = Metrics.factPaddingV))
        if (card.alerts.isNotEmpty()) AlertBox(card.alerts)
        if (!card.hasReport) {
            Muted("It has not reported yet, so there is nothing more to show.", Modifier.padding(top = Metrics.sectionGap))
        } else {
            WorkersSection(card)
            ChartSection(card, history)
            BoxWithConstraints(Modifier.fillMaxWidth()) {
                if (maxWidth >= Metrics.hostDetailTwoColumnsFrom) {
                    Row(Modifier.fillMaxWidth()) {
                        Column(Modifier.weight(1f)) { EnginesSection(card); MachineSection(card) }
                        Spacer(Modifier.width(Metrics.detailPadding * 2))
                        Column(Modifier.weight(1f)) { ReleaseSection(card); FactsSection(card) }
                    }
                } else {
                    Column {
                        EnginesSection(card)
                        MachineSection(card)
                        ReleaseSection(card)
                        FactsSection(card)
                    }
                }
            }
        }
        Muted(READ_ONLY, Modifier.padding(top = Metrics.sectionGap * 2))
    }
}

/** The host's problems and warnings, in a box at the top as the Windows App puts them under the heading. */
@Composable
private fun AlertBox(alerts: List<String>) {
    val colors = LocalAppColors.current
    val problem = alerts.any { it.startsWith("Problem") }
    val (edge, words) = if (problem) colors.bad to colors.badText else colors.warn to colors.warnText
    Column(
        Modifier
            .padding(top = Metrics.sectionGap)
            .fillMaxWidth()
            .background(colors.raised.toColor(), RoundedCornerShape(Metrics.cardRadius))
            .border(Metrics.hairline, edge.toColor(), RoundedCornerShape(Metrics.cardRadius))
            .padding(horizontal = Metrics.cardPaddingH, vertical = Metrics.cardPaddingV),
    ) {
        alerts.forEach {
            Text(it, style = MaterialTheme.typography.bodyMedium, color = words.toColor(), modifier = Modifier.padding(vertical = Metrics.factPaddingV))
        }
    }
}

@Composable
private fun Section(label: String, content: @Composable ColumnScope.() -> Unit) {
    Column(Modifier.fillMaxWidth().padding(top = Metrics.sectionGap)) {
        Label(label)
        Column(Modifier.padding(top = Metrics.hostLineGap)) { content() }
    }
}

/** The workers come first and largest: who is at work, on what, and for how long. */
@Composable
private fun WorkersSection(card: HostCard) = Section("Workers") {
    val colors = LocalAppColors.current
    Text(card.workers, style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.SemiBold, color = colors.text.toColor())
    if (card.workerRows.isEmpty()) Muted(HostsLogic.NO_WORKERS, Modifier.padding(top = Metrics.hostLineGap))
    card.workerRows.forEach { worker ->
        Column(Modifier.fillMaxWidth().padding(vertical = Metrics.workerPaddingV)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Mono(worker.name, Metrics.workerNameSize, bold = true, modifier = Modifier.weight(1f).padding(end = Metrics.hostCellGap))
                Mono(worker.running, Metrics.workerNameSize, bold = true, color = colors.text)
            }
            Muted(worker.engine, Modifier.padding(top = Metrics.factPaddingV))
        }
        HorizontalDivider(color = colors.line.toColor())
    }
    if (card.tasks.isNotEmpty()) Muted(card.tasks, Modifier.padding(top = Metrics.hostLineGap))
    if (card.workerRows.isNotEmpty()) Muted(HostsLogic.TASKS_ON_WINDOWS, Modifier.padding(top = Metrics.factPaddingV))
}

/** Windows' twelve-hour chart: busy workers bright, scaled to the most seen; CPU faint and memory in use, 0–100 %. */
@Composable
private fun ChartSection(card: HostCard, history: HostHistoryState?) = Section("Last 12 hours") {
    val colors = LocalAppColors.current
    val chart = history?.chart
    when {
        chart == null && history?.message != null -> Muted(history.message)
        chart == null -> Muted("Reading…")
        !chart.hasHistory -> Muted(chart.label)
        else -> {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Legend(HostChartLogic.LEGEND_WORKERS, colors.chartWorkers)
                Legend(HostChartLogic.LEGEND_CPU, colors.chartCpu)
                Legend(HostChartLogic.LEGEND_MEMORY, colors.chartMemory)
            }
            Row(Modifier.fillMaxWidth().padding(top = Metrics.hostLineGap)) {
                Axis("${chart.most} workers", colors.accentText, Modifier.weight(1f))
                Axis("100 %", colors.muted)
            }
            Chart(chart)
            Row(Modifier.fillMaxWidth()) {
                Axis("12 h ago", colors.muted, Modifier.weight(1f))
                Axis("now", colors.muted)
            }
            history.message?.let { Muted(it, Modifier.padding(top = Metrics.factPaddingV)) }
        }
    }
    if (card.machineNow.isNotEmpty()) Mono(card.machineNow, Metrics.hostFigureSize, maxLines = 2, modifier = Modifier.padding(top = Metrics.hostLineGap))
}

@Composable
private fun Chart(chart: HostChart) {
    val colors = LocalAppColors.current
    val line = colors.line.toColor()
    val workers = colors.chartWorkers.toColor()
    val cpu = colors.chartCpu.toColor()
    val memory = colors.chartMemory.toColor()
    Canvas(
        Modifier
            .fillMaxWidth()
            .height(Metrics.chartHeight)
            .background(colors.raised.toColor(), RoundedCornerShape(Metrics.badgeRadius))
            .border(Metrics.hairline, line, RoundedCornerShape(Metrics.badgeRadius))
            .semantics { contentDescription = chart.label },
    ) {
        val hairline = Metrics.hairline.toPx()
        drawLine(line, Offset(0f, size.height / 2), Offset(size.width, size.height / 2), hairline)
        drawRuns(chart.cpu, cpu, Metrics.chartFaintLine.toPx())
        drawRuns(chart.memory, memory, Metrics.chartFaintLine.toPx())
        drawRuns(chart.workers, workers, Metrics.chartLine.toPx())
    }
}

/** Each run as a line; a run of one sample, with gaps on both sides, as a dot. */
private fun DrawScope.drawRuns(runs: List<List<ChartPoint>>, color: Color, width: Float) {
    fun at(point: ChartPoint) = Offset(point.x * size.width, (1f - point.y) * size.height)
    runs.forEach { run ->
        if (run.size == 1) {
            drawCircle(color, Metrics.chartDot.toPx(), at(run.first()))
        } else {
            val path = Path().apply {
                moveTo(at(run.first()).x, at(run.first()).y)
                run.drop(1).forEach { lineTo(at(it).x, at(it).y) }
            }
            drawPath(path, color, style = Stroke(width = width, join = StrokeJoin.Round))
        }
    }
}

@Composable
private fun Legend(text: String, color: Int) {
    Row(Modifier.padding(end = Metrics.hostCellGap), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.width(Metrics.legendSwatch).height(Metrics.legendSwatchHeight).background(color.toColor()))
        Spacer(Modifier.width(Metrics.hostLineGap))
        Muted(text)
    }
}

@Composable
private fun Axis(text: String, color: Int, modifier: Modifier = Modifier) {
    Text(
        text,
        style = MaterialTheme.typography.labelSmall.copy(fontSize = Metrics.chartAxisSize),
        fontFamily = FontFamily.Monospace,
        color = color.toColor(),
        modifier = modifier,
    )
}

@Composable
private fun EnginesSection(card: HostCard) = Section("Engines") {
    val colors = LocalAppColors.current
    if (card.engineRows.isEmpty()) Muted("No engines reported.")
    card.engineRows.forEach { engine ->
        Row(Modifier.fillMaxWidth().padding(vertical = Metrics.workerPaddingV), verticalAlignment = Alignment.CenterVertically) {
            Mono(engine.name, Metrics.hostFigureSize, bold = true, modifier = Modifier.padding(end = Metrics.factGap))
            Muted(engine.version, Modifier.weight(1f))
            if (engine.signIn.isNotEmpty()) Badge(engine.signIn, if (engine.signedIn == true) HostTone.OK else HostTone.WARN)
        }
        HorizontalDivider(color = colors.line.toColor())
    }
}

@Composable
private fun MachineSection(card: HostCard) = Section("Machine") {
    if (card.machine.isEmpty()) Muted("No figures reported.")
    card.machine.forEach { FactRow(it) }
}

@Composable
private fun ReleaseSection(card: HostCard) = Section("Release") {
    if (card.release.isEmpty()) Muted("No release reported.")
    card.release.forEach { FactRow(it) }
}

@Composable
private fun FactsSection(card: HostCard) {
    if (card.facts.isNotEmpty()) Section("Facts") { card.facts.forEach { FactRow(it) } }
}

/** Styles.xaml's HostFactTemplate: the label in a fixed column, the value beside it. */
@Composable
private fun FactRow(fact: HostFact) {
    val colors = LocalAppColors.current
    Row(Modifier.fillMaxWidth().padding(vertical = Metrics.factPaddingV)) {
        Muted(fact.label, Modifier.width(Metrics.factLabelWidth).padding(end = Metrics.factGap))
        Text(
            fact.value,
            style = MaterialTheme.typography.bodySmall.copy(fontSize = Metrics.hostFigureSize),
            color = colors.text.toColor(),
            modifier = Modifier.weight(1f),
        )
    }
}

/** Styles.xaml's Label: muted, monospaced, bold and upper case. */
@Composable
private fun Label(text: String, modifier: Modifier = Modifier) {
    Text(
        text.uppercase(),
        style = MaterialTheme.typography.labelSmall.copy(fontSize = Metrics.labelSize),
        fontFamily = FontFamily.Monospace,
        fontWeight = FontWeight.Bold,
        color = LocalAppColors.current.muted.toColor(),
        modifier = modifier.semantics { heading() },
    )
}

/** Styles.xaml's KindBadge holding HostStateText: a thin outlined box, its words in the state's colour. */
@Composable
private fun Badge(text: String, tone: HostTone) {
    val colors = LocalAppColors.current
    val words = when (tone) {
        HostTone.OK -> colors.okText
        HostTone.WARN -> colors.warnText
        HostTone.OFF -> colors.badText
        HostTone.QUIET -> colors.muted
    }
    Text(
        text,
        style = MaterialTheme.typography.labelSmall.copy(fontSize = Metrics.hostStateSize),
        fontFamily = FontFamily.Monospace,
        fontWeight = FontWeight.SemiBold,
        color = words.toColor(),
        maxLines = 1,
        modifier = Modifier
            .border(Metrics.hairline, colors.line.toColor(), RoundedCornerShape(Metrics.badgeRadius))
            .padding(horizontal = Metrics.badgePaddingH, vertical = Metrics.badgePaddingV)
            .semantics { contentDescription = "State: $text" },
    )
}

@Composable
private fun Mono(
    text: String,
    size: TextUnit,
    modifier: Modifier = Modifier,
    bold: Boolean = false,
    color: Int = LocalAppColors.current.text,
    maxLines: Int = 1,
) {
    Text(
        text,
        style = MaterialTheme.typography.bodyMedium.copy(fontSize = size),
        fontFamily = FontFamily.Monospace,
        fontWeight = if (bold) FontWeight.SemiBold else FontWeight.Normal,
        color = color.toColor(),
        maxLines = maxLines,
        overflow = TextOverflow.Ellipsis,
        modifier = modifier,
    )
}

/** Styles.xaml's MutedText. */
@Composable
private fun Muted(text: String, modifier: Modifier = Modifier) {
    Text(
        text,
        style = MaterialTheme.typography.bodySmall.copy(fontSize = Metrics.mutedTextSize),
        color = LocalAppColors.current.muted.toColor(),
        modifier = modifier,
    )
}
