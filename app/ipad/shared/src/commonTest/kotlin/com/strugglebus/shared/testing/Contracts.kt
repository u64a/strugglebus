package com.strugglebus.shared.testing

import kotlinx.io.buffered
import kotlinx.io.files.Path
import kotlinx.io.files.SystemFileSystem
import kotlinx.io.readByteArray

/** The bytes of a fixture under the repository's `contracts/` folder, e.g. `contractBytes("themes/palettes.json")`. */
internal fun contractBytes(relative: String): ByteArray =
    SystemFileSystem.source(Path(CONTRACTS_DIR, relative)).buffered().use { it.readByteArray() }

/** A fixture under `contracts/` as UTF-8 text. */
internal fun contract(relative: String): String = contractBytes(relative).decodeToString()
