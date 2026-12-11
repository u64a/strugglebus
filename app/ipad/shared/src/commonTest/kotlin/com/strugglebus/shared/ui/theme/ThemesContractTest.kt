package com.strugglebus.shared.ui.theme

import com.strugglebus.shared.testing.contract
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

/** The palettes are the contract's `themes/palettes.json` `palettes`, in its order (B-139). */
class ThemesContractTest {
    private fun hex(rgb: Int): String = "#" + rgb.toString(16).padStart(6, '0')

    private fun palettesFromContract(): List<Map<String, Any>> {
        val root = Json.parseToJsonElement(contract("themes/palettes.json")).jsonObject
        return root.getValue("palettes").jsonArray.map { element ->
            val palette = element.jsonObject
            assertEquals(
                setOf("id", "name", "light", "background", "foreground", "accent", "ok", "warn", "bad"),
                palette.keys,
            )
            palette.mapValues { (key, value) ->
                if (key == "light") value.jsonPrimitive.boolean else value.jsonPrimitive.content
            }
        }
    }

    private fun ThemePalette.asContract(): Map<String, Any> = mapOf(
        "id" to id,
        "name" to name,
        "light" to isLight,
        "background" to hex(background),
        "foreground" to hex(foreground),
        "accent" to hex(accent),
        "ok" to hex(ok),
        "warn" to hex(warn),
        "bad" to hex(bad),
    )

    @Test
    fun thePalettesAreTheContractsInItsOrder() {
        val expected = palettesFromContract()
        assertEquals(19, expected.size)
        assertEquals(expected, Themes.all.map { it.asContract() })
    }

    @Test
    fun theDefaultsAreContractPalettes() {
        val expected = palettesFromContract()
        assertEquals(false, expected.single { it["id"] == Themes.DEFAULT_DARK }["light"])
        assertEquals(true, expected.single { it["id"] == Themes.DEFAULT_LIGHT }["light"])
    }
}
