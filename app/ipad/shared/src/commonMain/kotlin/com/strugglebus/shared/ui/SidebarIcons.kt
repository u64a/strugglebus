package com.strugglebus.shared.ui

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.PathBuilder
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.unit.dp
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

    /** A pulse line. */
    val Monitor: ImageVector by lazy {
        icon("Monitor") {
            moveTo(2f, 12f)
            horizontalLineTo(6f)
            lineTo(9f, 5f)
            lineTo(15f, 19f)
            lineTo(18f, 12f)
            horizontalLineTo(22f)
        }
    }

    /** A chat bubble. */
    val Humans: ImageVector by lazy {
        icon("Humans") {
            moveTo(6f, 4f)
            horizontalLineTo(18f)
            quadTo(20f, 4f, 20f, 6f)
            verticalLineTo(14f)
            quadTo(20f, 16f, 18f, 16f)
            horizontalLineTo(10f)
            lineTo(6f, 20f)
            verticalLineTo(16f)
            quadTo(4f, 16f, 4f, 14f)
            verticalLineTo(6f)
            quadTo(4f, 4f, 6f, 4f)
            close()
        }
    }

    /** Two stacked servers, each with a light. */
    val Hosts: ImageVector by lazy {
        icon("Hosts") {
            for (top in listOf(4f, 14f)) {
                moveTo(5f, top)
                horizontalLineTo(19f)
                quadTo(20f, top, 20f, top + 1f)
                verticalLineTo(top + 5f)
                quadTo(20f, top + 6f, 19f, top + 6f)
                horizontalLineTo(5f)
                quadTo(4f, top + 6f, 4f, top + 5f)
                verticalLineTo(top + 1f)
                quadTo(4f, top, 5f, top)
                close()
                // A dot: a zero-length line drawn with a round cap.
                moveTo(8f, top + 3f)
                lineTo(8.01f, top + 3f)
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
                strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
                pathBuilder = draw,
            )
            .build()
}
