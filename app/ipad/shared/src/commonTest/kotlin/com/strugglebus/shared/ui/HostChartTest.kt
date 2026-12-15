package com.strugglebus.shared.ui

import com.strugglebus.shared.model.HostSample
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import kotlin.time.Duration.Companion.hours
import kotlin.time.Duration.Companion.minutes
import kotlin.time.Instant

/** The Hosts chart's line maths: the twelve-hour window, the scales, gaps for missing figures, and too few points. */
class HostChartTest {
    private val now = Instant.parse("2026-12-15T12:00:00Z")

    private fun sample(hoursAgo: Double, busy: Int, max: Int = 4, cpu: Double? = 50.0, memory: Double? = 25.0) =
        HostSample(now - (hoursAgo * 60).toInt().minutes, busy, max, cpu, memory)

    @Test
    fun timeRunsLeftToRightOverTheTwelveHoursBeforeTheBusesNow() {
        val line = HostChartLogic.line(
            listOf(
                now - 13.hours to 1.0, // before the window: left out
                now - 12.hours to 1.0,
                now - 6.hours to 2.0,
                now to 4.0,
                now + 1.minutes to 4.0, // after the bus's now: left out
            ),
            now,
            top = 4.0,
        )
        assertEquals(listOf(listOf(ChartPoint(0f, 0.25f), ChartPoint(0.5f, 0.5f), ChartPoint(1f, 1f))), line)
    }

    @Test
    fun workersAreScaledToTheMostSeenAndCpuAndMemoryToAHundred() {
        val chart = HostChartLogic.chart(
            listOf(sample(2.0, busy = 1, max = 2, cpu = 50.0, memory = 150.0), sample(1.0, busy = 3, max = 6, cpu = 100.0, memory = 0.0)),
            now,
        )
        assertEquals(6, chart.most)
        assertEquals(listOf((1.0 / 6).toFloat(), 0.5f), chart.workers.single().map { it.y })
        assertEquals(listOf(0.5f, 1f), chart.cpu.single().map { it.y })
        // A figure past the scale stays on the chart.
        assertEquals(listOf(1f, 0f), chart.memory.single().map { it.y })
        assertTrue(chart.hasHistory)
        assertEquals("Last 12 hours: workers busy of 6, and CPU and memory in use (0–100 %)", chart.label)

        // A host with no workers at all still has a scale of one.
        assertEquals(1, HostChartLogic.chart(listOf(sample(2.0, 0, 0), sample(1.0, 0, 0)), now).most)
        // Samples older than the window do not set the scale.
        assertEquals(2, HostChartLogic.chart(listOf(sample(13.0, 9, 9), sample(2.0, 1, 2), sample(1.0, 1, 2)), now).most)
    }

    @Test
    fun aMissingFigureIsAGapNotAZero() {
        val chart = HostChartLogic.chart(
            listOf(
                sample(4.0, 1, cpu = 10.0, memory = 20.0),
                sample(3.0, 1, cpu = 20.0, memory = null),
                sample(2.0, 1, cpu = null, memory = null),
                sample(1.0, 1, cpu = 40.0, memory = 30.0),
            ),
            now,
        )
        assertEquals(listOf(2, 1), chart.cpu.map { it.size })
        assertEquals(listOf(0.1f, 0.2f), chart.cpu[0].map { it.y })
        assertEquals(listOf(1, 1), chart.memory.map { it.size })
        assertEquals(listOf(4), chart.workers.map { it.size })
        // Nothing at all: no line.
        assertTrue(HostChartLogic.line(listOf(now to null), now, 100.0).isEmpty())
    }

    @Test
    fun fewerThanTwoPointsIsNoHistoryYet() {
        val none = HostChartLogic.chart(emptyList(), now)
        assertFalse(none.hasHistory)
        assertEquals(HostChartLogic.NO_HISTORY, none.label)
        assertFalse(HostChartLogic.chart(listOf(sample(1.0, 2)), now).hasHistory)
        assertFalse(HostChartLogic.chart(listOf(sample(13.0, 2), sample(1.0, 2)), now).hasHistory)
        assertTrue(HostChartLogic.chart(listOf(sample(2.0, 2), sample(1.0, 2)), now).hasHistory)
    }

    @Test
    fun aReadSinceTheLastSampleAddsOnlyNewerOnesAndDropsWhatLeftTheWindow() {
        val kept = listOf(sample(12.5, 1), sample(6.0, 2), sample(1.0, 3))
        val fresh = listOf(sample(1.0, 3), sample(0.5, 4))
        val merged = HostChartLogic.merge(kept, fresh, now)
        assertEquals(listOf(sample(6.0, 2), sample(1.0, 3), sample(0.5, 4)), merged)
        assertEquals(fresh, HostChartLogic.merge(emptyList(), fresh, now))
    }
}
