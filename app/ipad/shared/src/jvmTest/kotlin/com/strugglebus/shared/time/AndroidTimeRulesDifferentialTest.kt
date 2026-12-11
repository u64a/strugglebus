package com.strugglebus.shared.time

import com.strugglebus.shared.model.HostMachine
import com.strugglebus.shared.ui.HostsLogic
import com.strugglebus.shared.ui.formatActivityTime
import java.time.Duration
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.time.Instant
import kotlinx.datetime.TimeZone

/**
 * The screens' time rules, the port against Android's java.time code (copied here as the
 * reference), on random times around now in zones with odd offsets and daylight saving.
 */
class AndroidTimeRulesDifferentialTest {
    private val zones = listOf(
        "UTC", "Europe/London", "Australia/Sydney", "America/St_Johns", "Asia/Kathmandu", "Pacific/Chatham",
        "America/New_York", "Pacific/Kiritimati", "Pacific/Pago_Pago",
    )

    private fun java(instant: Instant): java.time.Instant =
        java.time.Instant.ofEpochSecond(instant.epochSeconds, instant.nanosecondsOfSecond.toLong())

    private fun port(instant: java.time.Instant): Instant = Instant.fromEpochSeconds(instant.epochSecond, instant.nano)

    // Android's ActivityTime.kt, with the phone's locale set to Locale.UK.
    private val fallbackFormat = DateTimeFormatter.ofPattern("dd MMM · HH:mm", Locale.UK)

    private fun androidActivityTime(createdAt: String, now: java.time.Instant, zoneId: ZoneId): String {
        val created = runCatching { java.time.Instant.parse(createdAt) }.getOrNull() ?: return createdAt
        val elapsed = Duration.between(created, now)
        if (elapsed.isNegative) {
            return if (elapsed.seconds >= -120) "JUST NOW" else created.atZone(zoneId).format(fallbackFormat).uppercase()
        }
        return when {
            elapsed.seconds < 60 -> "JUST NOW"
            elapsed.toMinutes() < 60 -> "${elapsed.toMinutes()}M AGO"
            elapsed.toHours() < 24 -> "${elapsed.toHours()}H AGO"
            elapsed.toDays() < 7 -> "${elapsed.toDays()}D AGO"
            else -> created.atZone(zoneId).format(fallbackFormat).uppercase()
        }
    }

    // Android's HostsLogic.since, seen and isReporting.
    private val time = DateTimeFormatter.ofPattern("HH:mm", Locale.UK)
    private val dayAndTime = DateTimeFormatter.ofPattern("d MMM HH:mm", Locale.UK)

    private fun androidSince(received: java.time.Instant, now: java.time.Instant, zone: ZoneId): String {
        val at = received.atZone(zone)
        return if (at.toLocalDate() == now.atZone(zone).toLocalDate()) time.format(at) else dayAndTime.format(at)
    }

    private fun androidSeen(receivedAt: java.time.Instant, now: java.time.Instant): String {
        val age = Duration.between(receivedAt, now)
        return when {
            age < Duration.ofSeconds(90) -> "reported less than a minute ago"
            age < Duration.ofHours(2) -> "last reported ${age.toMinutes()} minutes ago"
            age < Duration.ofDays(2) -> "last reported ${age.toHours()} hours ago"
            else -> "last reported ${age.toDays()} days ago"
        }
    }

    private val window = Duration.ofSeconds(150)

    private fun androidIsReporting(receivedAt: java.time.Instant, now: java.time.Instant): Boolean =
        !receivedAt.isAfter(now.plus(window)) && Duration.between(receivedAt, now) <= window

    private fun withNano(instant: java.time.Instant, random: Random): java.time.Instant =
        java.time.Instant.ofEpochSecond(instant.epochSecond, random.nextLong(0, 1_000_000_000L))

    private fun offset(random: Random): Long = when (random.nextInt(5)) {
        0 -> random.nextLong(-300, 300)
        1 -> random.nextLong(-7_200, 7_200)
        2 -> random.nextLong(-3 * 86_400L, 3 * 86_400L)
        3 -> random.nextLong(-30 * 86_400L, 30 * 86_400L)
        else -> listOf(-121L, -120L, -119L, 0L, 59L, 60L, 89L, 90L, 149L, 150L, 151L, 3_599L, 3_600L, 7_199L, 7_200L, 86_399L, 86_400L, 172_799L, 172_800L, 604_799L, 604_800L).random(random)
    }

    @Test
    fun activityTimeIsAndroids() {
        val random = Random(20261220)
        repeat(60_000) {
            val now = java.time.Instant.ofEpochSecond(random.nextLong(1_500_000_000L, 2_500_000_000L), random.nextLong(0, 1_000_000_000L))
            val created = now.minusSeconds(offset(random)).let { if (random.nextBoolean()) withNano(it, random) else it }
            val zone = zones.random(random)
            val text = when (random.nextInt(10)) {
                0 -> created.atOffset(java.time.ZoneOffset.ofHours(random.nextInt(-12, 13))).toString()
                1 -> created.toString().lowercase()
                else -> created.toString()
            }
            assertEquals(
                androidActivityTime(text, now, ZoneId.of(zone)),
                formatActivityTime(text, port(now), TimeZone.of(zone)),
                "$text at $now in $zone",
            )
        }
    }

    @Test
    fun hostTimesAreAndroids() {
        val random = Random(20261221)
        repeat(60_000) {
            val now = java.time.Instant.ofEpochSecond(random.nextLong(1_500_000_000L, 2_500_000_000L), random.nextLong(0, 1_000_000_000L))
            val received = now.minusSeconds(offset(random)).let { if (random.nextBoolean()) withNano(it, random) else it }
            val zone = zones.random(random)
            val context = "$received at $now in $zone"
            assertEquals(androidSince(received, now, ZoneId.of(zone)), HostsLogic.since(port(received), port(now), TimeZone.of(zone)), context)
            assertEquals(androidSeen(received, now), HostsLogic.seen(port(received), port(now)), context)
            assertEquals(androidIsReporting(received, now), HostsLogic.isReporting(port(received), port(now)), context)
        }
    }

    @Test
    fun machineFiguresAreAndroids() {
        val random = Random(20261222)
        repeat(20_000) {
            val ram = if (random.nextInt(5) == 0) null else random.nextDouble(0.0, 512.0)
            val disk = if (random.nextInt(5) == 0) null else (random.nextLong(0, 4_000_000) / 1000.0)
            val expected = listOfNotNull(
                ram?.let { "${String.format(Locale.ROOT, "%.1f", it)} GB memory free" },
                disk?.let { "${String.format(Locale.ROOT, "%.1f", it)} GB disk free" },
            ).joinToString("  ·  ")
            assertEquals(expected, HostsLogic.machineLine(HostMachine(ram, disk)), "$ram $disk")
        }
    }
}
