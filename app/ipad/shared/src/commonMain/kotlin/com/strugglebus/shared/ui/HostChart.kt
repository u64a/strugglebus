package com.strugglebus.shared.ui

import com.strugglebus.shared.model.HostSample
import kotlin.time.Duration
import kotlin.time.Duration.Companion.hours
import kotlin.time.Instant

/** A point on the chart, each part from 0 to 1: [x] from the left (twelve hours ago) to now, [y] from the bottom. */
data class ChartPoint(val x: Float, val y: Float)

/**
 * A host's last twelve hours, ready to draw, as the Windows App's chart: busy workers scaled to [most],
 * CPU and memory in use on one 0–100 % scale. Each line is a list of runs: a sample without the figure
 * ends a run, so a missing figure is a gap, never a zero.
 */
data class HostChart(
    val workers: List<List<ChartPoint>>,
    val cpu: List<List<ChartPoint>>,
    val memory: List<List<ChartPoint>>,
    /** The top of the workers scale: the most workers seen in the window, at least 1. */
    val most: Int,
    val hasHistory: Boolean,
    /** Over the chart, as Windows' HistoryLabel, or [HostChartLogic.NO_HISTORY]. */
    val label: String,
)

/** The line maths of the Hosts chart, apart from the drawing so it can be tested. A port of the Windows HostsPageLogic.Line. */
object HostChartLogic {
    val WINDOW: Duration = 12.hours
    const val NO_HISTORY = "No history yet"
    const val LEGEND_WORKERS = "Workers"
    const val LEGEND_CPU = "CPU"
    const val LEGEND_MEMORY = "Memory"

    /**
     * One figure's line over the twelve hours before [now]: x by time, y from 0 to [top]. Samples outside
     * the window are left out; one without the figure breaks the line there.
     */
    fun line(samples: List<Pair<Instant, Double?>>, now: Instant, top: Double): List<List<ChartPoint>> {
        val start = now - WINDOW
        val scale = if (top > 0) top else 1.0
        val runs = mutableListOf<List<ChartPoint>>()
        var run = mutableListOf<ChartPoint>()
        for ((at, value) in samples) {
            if (at < start || at > now) continue
            if (value == null) {
                if (run.isNotEmpty()) runs += run
                run = mutableListOf()
                continue
            }
            val x = ((at - start) / WINDOW).toFloat()
            val y = (value / scale).coerceIn(0.0, 1.0).toFloat()
            run += ChartPoint(x, y)
        }
        if (run.isNotEmpty()) runs += run
        return runs
    }

    fun chart(samples: List<HostSample>, now: Instant): HostChart {
        val start = now - WINDOW
        val shown = samples.filter { it.at in start..now }
        val most = maxOf(1, shown.maxOfOrNull { maxOf(it.max, it.busy) } ?: 1)
        val workers = line(shown.map { it.at to it.busy.toDouble() }, now, most.toDouble())
        val hasHistory = workers.sumOf { it.size } >= 2
        return HostChart(
            workers = workers,
            cpu = line(shown.map { it.at to it.cpuPct }, now, 100.0),
            memory = line(shown.map { it.at to it.commitPct }, now, 100.0),
            most = most,
            hasHistory = hasHistory,
            label = if (hasHistory) "Last 12 hours: workers busy of $most, and CPU and memory in use (0–100 %)" else NO_HISTORY,
        )
    }

    /**
     * The samples kept for one host after a read [since] the last: the new ones after the last kept,
     * and nothing older than twelve hours before [now].
     */
    fun merge(kept: List<HostSample>, fresh: List<HostSample>, now: Instant): List<HostSample> {
        val last = kept.lastOrNull()?.at
        val added = fresh.filter { last == null || it.at > last }
        return (kept + added).filter { it.at >= now - WINDOW }
    }
}
