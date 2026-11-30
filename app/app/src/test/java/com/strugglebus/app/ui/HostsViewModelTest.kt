package com.strugglebus.app.ui

import com.strugglebus.app.core.model.HostReport
import com.strugglebus.app.core.model.HostsStatus
import com.strugglebus.app.core.network.ApiException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Before
import org.junit.Test
import java.time.Instant
import java.time.ZoneOffset

@OptIn(ExperimentalCoroutinesApi::class)
class HostsViewModelTest {
    private val dispatcher = StandardTestDispatcher()

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    private val status = HostsStatus(
        now = Instant.parse("2026-11-27T04:00:30Z"),
        hosts = listOf(HostReport("a-1", "host-box1-host", Instant.parse("2026-11-27T04:00:00Z"), null)),
    )

    @Test
    fun refreshesWhenShownAndEveryHalfMinuteOnlyWhileShown() = runTest(dispatcher) {
        var calls = 0
        val viewModel = HostsViewModel({ calls++; status }, { ZoneOffset.UTC })

        viewModel.startRefreshing()
        runCurrent()
        assertEquals(1, calls)
        assertEquals("1 host, 1 needing attention.", viewModel.uiState.value.summary)
        assertEquals("NO REPORT YET", viewModel.uiState.value.cards!!.single().badge)

        viewModel.startRefreshing() // shown again: no second loop
        advanceTimeBy(HostsLogic.REFRESH_EVERY_MILLIS - 1)
        runCurrent()
        assertEquals(1, calls)
        advanceTimeBy(2)
        runCurrent()
        assertEquals(2, calls)

        viewModel.stopRefreshing() // hidden, or the app went to the background
        advanceTimeBy(HostsLogic.REFRESH_EVERY_MILLIS * 10)
        runCurrent()
        assertEquals(2, calls)

        viewModel.refreshNow()
        runCurrent()
        assertEquals(3, calls)
    }

    @Test
    fun anOlderBusSaysWhichReleaseItNeeds() = runTest(dispatcher) {
        val viewModel = HostsViewModel({ throw ApiException("Not Found", 404) })
        viewModel.refreshNow()
        runCurrent()
        assertEquals("Worker host status needs StruggleBus 0.2.74 or later.", viewModel.uiState.value.error)
        assertNull(viewModel.uiState.value.cards)
        assertEquals(HostsLogic.UNSUPPORTED, HostsViewModel.failureText(UnsupportedOperationException()))
    }

    @Test
    fun aFailedRefreshKeepsTheCardsItHad() = runTest(dispatcher) {
        var fail = false
        val viewModel = HostsViewModel({ if (fail) throw java.io.IOException("down") else status }, { ZoneOffset.UTC })
        viewModel.refreshNow()
        runCurrent()
        fail = true
        viewModel.refreshNow()
        runCurrent()
        assertEquals(1, viewModel.uiState.value.cards!!.size)
        assertEquals("Could not reach the bus for worker host status. It will try again.", viewModel.uiState.value.error)
        assertEquals(false, viewModel.uiState.value.loading)
    }
}
