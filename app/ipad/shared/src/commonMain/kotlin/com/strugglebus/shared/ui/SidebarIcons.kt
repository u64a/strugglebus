package com.strugglebus.shared.ui

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.PathBuilder
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.unit.dp
import com.strugglebus.shared.ui.theme.Metrics
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin

/**
 * The sidebar's icons, drawn in the app as 24-unit line drawings (no icon font, nothing downloaded).
 * They are drawn in black and tinted by the rail, so they follow the theme like its labels.
 */
object SidebarIcons {
    fun of(destination: Destination): ImageVector = when (destination) {
        Destination.MONITOR -> Monitor
        Destination.HUMANS -> Humans
        Destination.HOSTS -> Hosts
        Destination.STATUS -> Status
        Destination.SETTINGS -> Settings
    }

    /** A pulse line: the Windows App's IconMonitor. */
    val Monitor: ImageVector by lazy {
        icon("Monitor") {
            moveTo(3f, 12f)
            horizontalLineToRelative(4f)
            lineToRelative(3f, -8f)
            lineToRelative(4f, 16f)
            lineToRelative(3f, -8f)
            horizontalLineToRelative(4f)
        }
    }

    /** A chat bubble: the Windows App's IconHumans. */
    val Humans: ImageVector by lazy {
        icon("Humans") {
            moveTo(4f, 5f)
            horizontalLineToRelative(16f)
            verticalLineToRelative(11f)
            horizontalLineToRelative(-11f)
            lineToRelative(-5f, 4f)
            close()
        }
    }

    /** Two stacked servers, each with a light: the Windows App's IconHosts. */
    val Hosts: ImageVector by lazy {
        icon("Hosts") {
            for (top in listOf(5f, 13f)) {
                moveTo(4f, top)
                horizontalLineToRelative(16f)
                verticalLineToRelative(6f)
                horizontalLineToRelative(-16f)
                close()
                moveTo(7f, top + 3f)
                horizontalLineToRelative(2f)
            }
        }
    }

    /** An info badge: "i" in a circle. */
    val Status: ImageVector by lazy {
        icon("Status") {
            circle(12f, 12f, 9f)
            moveTo(12f, 11f)
            verticalLineTo(16.5f)
            moveTo(12f, 7.5f)
            lineTo(12.01f, 7.5f)
        }
    }

    /** A cog: eight teeth around a hub. */
    val Settings: ImageVector by lazy {
        icon("Settings") {
            val teeth = 8
            val step = 2 * PI / teeth
            for (i in 0 until teeth) {
                val centre = i * step
                // Each tooth: up the flank to the outer radius, across, and back down to the root.
                val points = listOf(
                    centre - step * 0.5 to 7.0,
                    centre - step * 0.22 to 7.0,
                    centre - step * 0.16 to 10.0,
                    centre + step * 0.16 to 10.0,
                    centre + step * 0.22 to 7.0,
                )
                points.forEachIndexed { index, (angle, radius) ->
                    val x = (12 + radius * cos(angle)).toFloat()
                    val y = (12 + radius * sin(angle)).toFloat()
                    if (i == 0 && index == 0) moveTo(x, y) else lineTo(x, y)
                }
            }
            close()
            circle(12f, 12f, 3f)
        }
    }

    private fun PathBuilder.circle(cx: Float, cy: Float, r: Float) {
        moveTo(cx - r, cy)
        arcTo(r, r, 0f, isMoreThanHalf = true, isPositiveArc = true, x1 = cx + r, y1 = cy)
        arcTo(r, r, 0f, isMoreThanHalf = true, isPositiveArc = true, x1 = cx - r, y1 = cy)
        close()
    }

    private fun icon(name: String, draw: PathBuilder.() -> Unit): ImageVector =
        ImageVector.Builder(name, 24.dp, 24.dp, 24f, 24f)
            .path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = Metrics.RAIL_ICON_STROKE,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
                pathBuilder = draw,
            )
            .build()
}
