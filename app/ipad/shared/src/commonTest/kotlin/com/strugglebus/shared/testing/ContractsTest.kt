package com.strugglebus.shared.testing

import kotlin.test.Test
import kotlin.test.assertTrue

class ContractsTest {
    @Test
    fun readsAFixture() {
        assertTrue(contract("themes/palettes.json").contains("\"palettes\""))
    }
}
