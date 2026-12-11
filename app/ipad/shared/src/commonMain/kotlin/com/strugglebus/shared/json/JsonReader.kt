/*
 * Ported from Moshi 1.15.1 (com.squareup.moshi.JsonUtf8Reader, JsonReader and JsonScope),
 * Copyright (C) 2010 Google Inc. and Square, Inc., licensed under the Apache License, Version 2.0.
 * Only the strict (non-lenient) paths the Android app uses are kept, with the same peek states,
 * path tracking and error messages, so that a document is accepted or refused here exactly as the
 * Android app's Moshi accepts or refuses it.
 */
package com.strugglebus.shared.json

import com.strugglebus.shared.text.Utf8
import kotlinx.io.EOFException
import kotlinx.io.IOException

/** Malformed JSON. Like Moshi's, it is an I/O failure, which the stream reader treats as a dropped connection. */
class JsonEncodingException(message: String) : IOException(message)

/** Well-formed JSON of the wrong shape: a missing, null, repeated or mistyped value. */
class JsonDataException(message: String) : RuntimeException(message)

internal enum class JsonToken {
    BEGIN_ARRAY,
    END_ARRAY,
    BEGIN_OBJECT,
    END_OBJECT,
    NAME,
    STRING,
    NUMBER,
    BOOLEAN,
    NULL,
    END_DOCUMENT,
}

/** A strict, Moshi-compatible pull reader over the UTF-8 bytes of one JSON document. */
internal class JsonReader(text: String) {
    private val bytes: ByteArray = Utf8.encode(text)
    private var pos = 0

    private var stackSize = 0
    private var scopes = IntArray(32)
    private var pathNames = arrayOfNulls<String>(32)
    private var pathIndices = IntArray(32)

    var failOnUnknown = false

    private var peeked = PEEKED_NONE
    private var peekedLong = 0L
    private var peekedNumberLength = 0
    private var peekedString: String? = null

    init {
        pushScope(EMPTY_DOCUMENT)
    }

    val path: String
        get() {
            val result = StringBuilder().append('$')
            for (i in 0 until stackSize) {
                when (scopes[i]) {
                    EMPTY_ARRAY, NONEMPTY_ARRAY -> result.append('[').append(pathIndices[i]).append(']')
                    EMPTY_OBJECT, DANGLING_NAME, NONEMPTY_OBJECT -> {
                        result.append('.')
                        pathNames[i]?.let { result.append(it) }
                    }
                }
            }
            return result.toString()
        }

    private fun pushScope(newTop: Int) {
        if (stackSize == scopes.size) {
            if (stackSize == 256) throw JsonDataException("Nesting too deep at $path")
            scopes = scopes.copyOf(scopes.size * 2)
            pathNames = pathNames.copyOf(pathNames.size * 2)
            pathIndices = pathIndices.copyOf(pathIndices.size * 2)
        }
        scopes[stackSize++] = newTop
    }

    private fun syntaxError(message: String): JsonEncodingException =
        JsonEncodingException("$message at path $path")

    private fun available(count: Int): Boolean = bytes.size - pos >= count

    private fun byteAt(offset: Int): Int = bytes[pos + offset].toInt()

    private fun readUtf8(count: Int): String {
        val result = Utf8.decode(bytes, pos, pos + count)
        pos += count
        return result
    }

    fun beginArray() {
        val p = if (peeked == PEEKED_NONE) doPeek() else peeked
        if (p == PEEKED_BEGIN_ARRAY) {
            pushScope(EMPTY_ARRAY)
            pathIndices[stackSize - 1] = 0
            peeked = PEEKED_NONE
        } else {
            throw JsonDataException("Expected BEGIN_ARRAY but was ${peek()} at path $path")
        }
    }

    fun endArray() {
        val p = if (peeked == PEEKED_NONE) doPeek() else peeked
        if (p == PEEKED_END_ARRAY) {
            stackSize--
            pathIndices[stackSize - 1]++
            peeked = PEEKED_NONE
        } else {
            throw JsonDataException("Expected END_ARRAY but was ${peek()} at path $path")
        }
    }

    fun beginObject() {
        val p = if (peeked == PEEKED_NONE) doPeek() else peeked
        if (p == PEEKED_BEGIN_OBJECT) {
            pushScope(EMPTY_OBJECT)
            peeked = PEEKED_NONE
        } else {
            throw JsonDataException("Expected BEGIN_OBJECT but was ${peek()} at path $path")
        }
    }

    fun endObject() {
        val p = if (peeked == PEEKED_NONE) doPeek() else peeked
        if (p == PEEKED_END_OBJECT) {
            stackSize--
            pathNames[stackSize] = null
            pathIndices[stackSize - 1]++
            peeked = PEEKED_NONE
        } else {
            throw JsonDataException("Expected END_OBJECT but was ${peek()} at path $path")
        }
    }

    fun hasNext(): Boolean {
        val p = if (peeked == PEEKED_NONE) doPeek() else peeked
        return p != PEEKED_END_OBJECT && p != PEEKED_END_ARRAY && p != PEEKED_EOF
    }

    fun peek(): JsonToken {
        val p = if (peeked == PEEKED_NONE) doPeek() else peeked
        return when (p) {
            PEEKED_BEGIN_OBJECT -> JsonToken.BEGIN_OBJECT
            PEEKED_END_OBJECT -> JsonToken.END_OBJECT
            PEEKED_BEGIN_ARRAY -> JsonToken.BEGIN_ARRAY
            PEEKED_END_ARRAY -> JsonToken.END_ARRAY
            PEEKED_DOUBLE_QUOTED_NAME, PEEKED_BUFFERED_NAME -> JsonToken.NAME
            PEEKED_TRUE, PEEKED_FALSE -> JsonToken.BOOLEAN
            PEEKED_NULL -> JsonToken.NULL
            PEEKED_DOUBLE_QUOTED, PEEKED_BUFFERED -> JsonToken.STRING
            PEEKED_LONG, PEEKED_NUMBER -> JsonToken.NUMBER
            PEEKED_EOF -> JsonToken.END_DOCUMENT
            else -> throw AssertionError()
        }
    }

    private fun doPeek(): Int {
        val peekStack = scopes[stackSize - 1]
        when (peekStack) {
            EMPTY_ARRAY -> scopes[stackSize - 1] = NONEMPTY_ARRAY
            NONEMPTY_ARRAY -> {
                val c = nextNonWhitespace(true)
                pos++
                when (c) {
                    ']'.code -> return setPeeked(PEEKED_END_ARRAY)
                    ';'.code -> checkLenient()
                    ','.code -> Unit
                    else -> throw syntaxError("Unterminated array")
                }
            }
            EMPTY_OBJECT, NONEMPTY_OBJECT -> {
                scopes[stackSize - 1] = DANGLING_NAME
                if (peekStack == NONEMPTY_OBJECT) {
                    val c = nextNonWhitespace(true)
                    pos++
                    when (c) {
                        '}'.code -> return setPeeked(PEEKED_END_OBJECT)
                        ';'.code -> checkLenient()
                        ','.code -> Unit
                        else -> throw syntaxError("Unterminated object")
                    }
                }
                return when (nextNonWhitespace(true)) {
                    '"'.code -> {
                        pos++
                        setPeeked(PEEKED_DOUBLE_QUOTED_NAME)
                    }
                    '}'.code -> {
                        if (peekStack != NONEMPTY_OBJECT) {
                            pos++
                            setPeeked(PEEKED_END_OBJECT)
                        } else {
                            throw syntaxError("Expected name")
                        }
                    }
                    // A single-quoted or unquoted name is lenient-only.
                    else -> checkLenient()
                }
            }
            DANGLING_NAME -> {
                scopes[stackSize - 1] = NONEMPTY_OBJECT
                val c = nextNonWhitespace(true)
                pos++
                when (c) {
                    ':'.code -> Unit
                    '='.code -> checkLenient()
                    else -> throw syntaxError("Expected ':'")
                }
            }
            EMPTY_DOCUMENT -> scopes[stackSize - 1] = NONEMPTY_DOCUMENT
            NONEMPTY_DOCUMENT -> {
                val c = nextNonWhitespace(false)
                if (c == -1) return setPeeked(PEEKED_EOF) else checkLenient()
            }
        }

        when (val c = nextNonWhitespace(true)) {
            ']'.code, ';'.code, ','.code -> {
                if (c == ']'.code && peekStack == EMPTY_ARRAY) {
                    pos++
                    return setPeeked(PEEKED_END_ARRAY)
                }
                // In lenient mode only, an empty array element means null.
                if (peekStack == EMPTY_ARRAY || peekStack == NONEMPTY_ARRAY) checkLenient()
                throw syntaxError("Unexpected value")
            }
            '\''.code -> checkLenient()
            '"'.code -> {
                pos++
                return setPeeked(PEEKED_DOUBLE_QUOTED)
            }
            '['.code -> {
                pos++
                return setPeeked(PEEKED_BEGIN_ARRAY)
            }
            '{'.code -> {
                pos++
                return setPeeked(PEEKED_BEGIN_OBJECT)
            }
        }

        var result = peekKeyword()
        if (result != PEEKED_NONE) return result
        result = peekNumber()
        if (result != PEEKED_NONE) return result
        if (!isLiteral(byteAt(0))) throw syntaxError("Expected value")
        checkLenient()
    }

    private fun setPeeked(value: Int): Int {
        peeked = value
        return value
    }

    private fun peekKeyword(): Int {
        val keyword: String
        val keywordUpper: String
        val peeking: Int
        when (byteAt(0)) {
            't'.code, 'T'.code -> {
                keyword = "true"
                keywordUpper = "TRUE"
                peeking = PEEKED_TRUE
            }
            'f'.code, 'F'.code -> {
                keyword = "false"
                keywordUpper = "FALSE"
                peeking = PEEKED_FALSE
            }
            'n'.code, 'N'.code -> {
                keyword = "null"
                keywordUpper = "NULL"
                peeking = PEEKED_NULL
            }
            else -> return PEEKED_NONE
        }
        val length = keyword.length
        for (i in 1 until length) {
            if (!available(i + 1)) return PEEKED_NONE
            val b = byteAt(i)
            if (b != keyword[i].code && b != keywordUpper[i].code) return PEEKED_NONE
        }
        if (available(length + 1) && isLiteral(byteAt(length))) return PEEKED_NONE
        pos += length
        return setPeeked(peeking)
    }

    private fun peekNumber(): Int {
        var value = 0L
        var negative = false
        var fitsInLong = true
        var last = NUMBER_CHAR_NONE
        var i = 0
        loop@ while (true) {
            if (!available(i + 1)) break
            when (val c = byteAt(i)) {
                '-'.code -> {
                    if (last == NUMBER_CHAR_NONE) {
                        negative = true
                        last = NUMBER_CHAR_SIGN
                    } else if (last == NUMBER_CHAR_EXP_E) {
                        last = NUMBER_CHAR_EXP_SIGN
                    } else {
                        return PEEKED_NONE
                    }
                }
                '+'.code -> {
                    if (last == NUMBER_CHAR_EXP_E) last = NUMBER_CHAR_EXP_SIGN else return PEEKED_NONE
                }
                'e'.code, 'E'.code -> {
                    if (last == NUMBER_CHAR_DIGIT || last == NUMBER_CHAR_FRACTION_DIGIT) {
                        last = NUMBER_CHAR_EXP_E
                    } else {
                        return PEEKED_NONE
                    }
                }
                '.'.code -> {
                    if (last == NUMBER_CHAR_DIGIT) last = NUMBER_CHAR_DECIMAL else return PEEKED_NONE
                }
                else -> {
                    if (c < '0'.code || c > '9'.code) {
                        if (!isLiteral(c)) break@loop
                        return PEEKED_NONE
                    }
                    when (last) {
                        NUMBER_CHAR_SIGN, NUMBER_CHAR_NONE -> {
                            value = -(c - '0'.code).toLong()
                            last = NUMBER_CHAR_DIGIT
                        }
                        NUMBER_CHAR_DIGIT -> {
                            if (value == 0L) return PEEKED_NONE // A leading 0 is not allowed.
                            val newValue = value * 10 - (c - '0'.code)
                            fitsInLong = fitsInLong &&
                                (value > MIN_INCOMPLETE_INTEGER ||
                                    (value == MIN_INCOMPLETE_INTEGER && newValue < value))
                            value = newValue
                        }
                        NUMBER_CHAR_DECIMAL -> last = NUMBER_CHAR_FRACTION_DIGIT
                        NUMBER_CHAR_EXP_E, NUMBER_CHAR_EXP_SIGN -> last = NUMBER_CHAR_EXP_DIGIT
                    }
                }
            }
            i++
        }
        return if (last == NUMBER_CHAR_DIGIT && fitsInLong && (value != Long.MIN_VALUE || negative) &&
            (value != 0L || !negative)
        ) {
            peekedLong = if (negative) value else -value
            pos += i
            setPeeked(PEEKED_LONG)
        } else if (last == NUMBER_CHAR_DIGIT || last == NUMBER_CHAR_FRACTION_DIGIT ||
            last == NUMBER_CHAR_EXP_DIGIT
        ) {
            peekedNumberLength = i
            setPeeked(PEEKED_NUMBER)
        } else {
            PEEKED_NONE
        }
    }

    private fun isLiteral(c: Int): Boolean = when (c) {
        '/'.code, '\\'.code, ';'.code, '#'.code, '='.code -> checkLenient()
        '{'.code, '}'.code, '['.code, ']'.code, ':'.code, ','.code, ' '.code, '\t'.code, 0x0c, '\r'.code,
        '\n'.code,
        -> false
        else -> true
    }

    fun nextName(): String {
        val p = if (peeked == PEEKED_NONE) doPeek() else peeked
        val result = when (p) {
            PEEKED_DOUBLE_QUOTED_NAME -> nextQuotedValue()
            PEEKED_BUFFERED_NAME -> peekedString!!.also { peekedString = null }
            else -> throw JsonDataException("Expected a name but was ${peek()} at path $path")
        }
        peeked = PEEKED_NONE
        pathNames[stackSize - 1] = result
        return result
    }

    /** The index of the next name in [names], consuming it; or -1, leaving it to be skipped or read. */
    fun selectName(names: List<String>): Int {
        val p = if (peeked == PEEKED_NONE) doPeek() else peeked
        if (p != PEEKED_DOUBLE_QUOTED_NAME && p != PEEKED_BUFFERED_NAME) return -1
        if (p == PEEKED_BUFFERED_NAME) return findName(peekedString!!, names)
        val lastPathName = pathNames[stackSize - 1]
        val nextName = nextName()
        val result = findName(nextName, names)
        if (result == -1) {
            peeked = PEEKED_BUFFERED_NAME
            peekedString = nextName
            pathNames[stackSize - 1] = lastPathName
        }
        return result
    }

    private fun findName(name: String, names: List<String>): Int {
        val index = names.indexOf(name)
        if (index >= 0) {
            peeked = PEEKED_NONE
            peekedString = null
            pathNames[stackSize - 1] = name
        }
        return index
    }

    fun skipName() {
        if (failOnUnknown) {
            val token = peek()
            nextName()
            throw JsonDataException("Cannot skip unexpected $token at $path")
        }
        val p = if (peeked == PEEKED_NONE) doPeek() else peeked
        when (p) {
            PEEKED_DOUBLE_QUOTED_NAME -> skipQuotedValue()
            PEEKED_BUFFERED_NAME -> peekedString = null
            else -> throw JsonDataException("Expected a name but was ${peek()} at path $path")
        }
        peeked = PEEKED_NONE
        pathNames[stackSize - 1] = "null"
    }

    fun nextString(): String {
        val p = if (peeked == PEEKED_NONE) doPeek() else peeked
        val result = when (p) {
            PEEKED_DOUBLE_QUOTED -> nextQuotedValue()
            PEEKED_BUFFERED -> peekedString!!.also { peekedString = null }
            PEEKED_LONG -> peekedLong.toString()
            PEEKED_NUMBER -> readUtf8(peekedNumberLength)
            else -> throw JsonDataException("Expected a string but was ${peek()} at path $path")
        }
        peeked = PEEKED_NONE
        pathIndices[stackSize - 1]++
        return result
    }

    fun nextBoolean(): Boolean {
        val p = if (peeked == PEEKED_NONE) doPeek() else peeked
        if (p == PEEKED_TRUE || p == PEEKED_FALSE) {
            peeked = PEEKED_NONE
            pathIndices[stackSize - 1]++
            return p == PEEKED_TRUE
        }
        throw JsonDataException("Expected a boolean but was ${peek()} at path $path")
    }

    fun nextNull(): Nothing? {
        val p = if (peeked == PEEKED_NONE) doPeek() else peeked
        if (p == PEEKED_NULL) {
            peeked = PEEKED_NONE
            pathIndices[stackSize - 1]++
            return null
        }
        throw JsonDataException("Expected null but was ${peek()} at path $path")
    }

    fun nextDouble(): Double {
        val p = if (peeked == PEEKED_NONE) doPeek() else peeked
        if (p == PEEKED_LONG) {
            peeked = PEEKED_NONE
            pathIndices[stackSize - 1]++
            return peekedLong.toDouble()
        }
        when (p) {
            PEEKED_NUMBER -> peekedString = readUtf8(peekedNumberLength)
            PEEKED_DOUBLE_QUOTED -> peekedString = nextQuotedValue()
            PEEKED_BUFFERED -> Unit
            else -> throw JsonDataException("Expected a double but was ${peek()} at path $path")
        }
        peeked = PEEKED_BUFFERED
        val text = peekedString!!
        val result = JavaNumbers.parseDouble(text)
            ?: throw JsonDataException("Expected a double but was $text at path $path")
        if (result.isNaN() || result.isInfinite()) {
            throw JsonEncodingException("JSON forbids NaN and infinities: $result at path $path")
        }
        peekedString = null
        peeked = PEEKED_NONE
        pathIndices[stackSize - 1]++
        return result
    }

    fun nextLong(): Long {
        val p = if (peeked == PEEKED_NONE) doPeek() else peeked
        if (p == PEEKED_LONG) {
            peeked = PEEKED_NONE
            pathIndices[stackSize - 1]++
            return peekedLong
        }
        when (p) {
            PEEKED_NUMBER -> peekedString = readUtf8(peekedNumberLength)
            PEEKED_DOUBLE_QUOTED -> {
                val quoted = nextQuotedValue()
                peekedString = quoted
                JavaNumbers.parseLong(quoted)?.let { parsed ->
                    peekedString = null
                    peeked = PEEKED_NONE
                    pathIndices[stackSize - 1]++
                    return parsed
                }
            }
            PEEKED_BUFFERED -> Unit
            else -> throw JsonDataException("Expected a long but was ${peek()} at path $path")
        }
        peeked = PEEKED_BUFFERED
        val text = peekedString!!
        val result = JavaNumbers.bigDecimalLongValueExact(text)
            ?: throw JsonDataException("Expected a long but was $text at path $path")
        peekedString = null
        peeked = PEEKED_NONE
        pathIndices[stackSize - 1]++
        return result
    }

    fun nextInt(): Int {
        val p = if (peeked == PEEKED_NONE) doPeek() else peeked
        if (p == PEEKED_LONG) {
            val result = peekedLong.toInt()
            if (peekedLong != result.toLong()) {
                throw JsonDataException("Expected an int but was $peekedLong at path $path")
            }
            peeked = PEEKED_NONE
            pathIndices[stackSize - 1]++
            return result
        }
        when (p) {
            PEEKED_NUMBER -> peekedString = readUtf8(peekedNumberLength)
            PEEKED_DOUBLE_QUOTED -> {
                val quoted = nextQuotedValue()
                peekedString = quoted
                JavaNumbers.parseInt(quoted)?.let { parsed ->
                    peekedString = null
                    peeked = PEEKED_NONE
                    pathIndices[stackSize - 1]++
                    return parsed
                }
            }
            PEEKED_BUFFERED -> Unit
            else -> throw JsonDataException("Expected an int but was ${peek()} at path $path")
        }
        peeked = PEEKED_BUFFERED
        val text = peekedString!!
        val asDouble = JavaNumbers.parseDouble(text)
            ?: throw JsonDataException("Expected an int but was $text at path $path")
        val result = asDouble.toInt()
        if (result.toDouble() != asDouble) {
            throw JsonDataException("Expected an int but was $text at path $path")
        }
        peekedString = null
        peeked = PEEKED_NONE
        pathIndices[stackSize - 1]++
        return result
    }

    private fun indexOfQuoteOrBackslash(): Int {
        for (i in pos until bytes.size) {
            val b = bytes[i].toInt()
            if (b == '"'.code || b == '\\'.code) return i - pos
        }
        return -1
    }

    private fun nextQuotedValue(): String {
        var builder: StringBuilder? = null
        while (true) {
            val index = indexOfQuoteOrBackslash()
            if (index == -1) throw syntaxError("Unterminated string")
            if (byteAt(index) == '\\'.code) {
                if (builder == null) builder = StringBuilder()
                builder.append(readUtf8(index))
                pos++
                builder.append(readEscapeCharacter())
                continue
            }
            val tail = readUtf8(index)
            pos++
            return if (builder == null) tail else builder.append(tail).toString()
        }
    }

    private fun skipQuotedValue() {
        while (true) {
            val index = indexOfQuoteOrBackslash()
            if (index == -1) throw syntaxError("Unterminated string")
            pos += index + 1
            if (bytes[pos - 1].toInt() == '\\'.code) readEscapeCharacter() else return
        }
    }

    fun skipValue() {
        if (failOnUnknown) throw JsonDataException("Cannot skip unexpected ${peek()} at $path")
        var count = 0
        do {
            when (if (peeked == PEEKED_NONE) doPeek() else peeked) {
                PEEKED_BEGIN_ARRAY -> {
                    pushScope(EMPTY_ARRAY)
                    count++
                }
                PEEKED_BEGIN_OBJECT -> {
                    pushScope(EMPTY_OBJECT)
                    count++
                }
                PEEKED_END_ARRAY, PEEKED_END_OBJECT -> {
                    count--
                    if (count < 0) throw JsonDataException("Expected a value but was ${peek()} at path $path")
                    stackSize--
                }
                PEEKED_DOUBLE_QUOTED, PEEKED_DOUBLE_QUOTED_NAME -> skipQuotedValue()
                PEEKED_NUMBER -> pos += peekedNumberLength
                PEEKED_EOF -> throw JsonDataException("Expected a value but was ${peek()} at path $path")
            }
            peeked = PEEKED_NONE
        } while (count != 0)
        pathIndices[stackSize - 1]++
        pathNames[stackSize - 1] = "null"
    }

    /** Makes the next name readable as a string value, the way a map's key adapter reads it. */
    fun promoteNameToValue() {
        if (hasNext()) {
            peekedString = nextName()
            peeked = PEEKED_BUFFERED
        }
    }

    private fun nextNonWhitespace(throwOnEof: Boolean): Int {
        var p = 0
        while (available(p + 1)) {
            val c = byteAt(p++)
            if (c == '\n'.code || c == ' '.code || c == '\r'.code || c == '\t'.code) continue
            pos += p - 1
            // Comments are lenient-only; a lone trailing '/' is left for the caller to refuse.
            if ((c == '/'.code && available(2)) || c == '#'.code) checkLenient()
            return c
        }
        if (throwOnEof) throw EOFException("End of input")
        return -1
    }

    private fun checkLenient(): Nothing =
        throw syntaxError("Use JsonReader.setLenient(true) to accept malformed JSON")

    private fun readEscapeCharacter(): Char {
        if (!available(1)) throw syntaxError("Unterminated escape sequence")
        return when (val escaped = bytes[pos++].toInt()) {
            'u'.code -> {
                if (!available(4)) throw EOFException("Unterminated escape sequence at path $path")
                var result = 0
                for (i in 0 until 4) {
                    val c = byteAt(i)
                    result = (result shl 4) + when (c) {
                        in '0'.code..'9'.code -> c - '0'.code
                        in 'a'.code..'f'.code -> c - 'a'.code + 10
                        in 'A'.code..'F'.code -> c - 'A'.code + 10
                        else -> throw syntaxError("\\u" + readUtf8(4))
                    }
                }
                pos += 4
                result.toChar()
            }
            't'.code -> '\t'
            'b'.code -> '\b'
            'n'.code -> '\n'
            'r'.code -> '\r'
            'f'.code -> '\u000c'
            '\n'.code, '\''.code, '"'.code, '\\'.code, '/'.code -> escaped.toChar()
            // A Java (char) of a signed byte: a non-ASCII byte widens to 0xFFxx.
            else -> throw syntaxError("Invalid escape sequence: \\" + (escaped and 0xffff).toChar())
        }
    }

    private companion object {
        const val MIN_INCOMPLETE_INTEGER = Long.MIN_VALUE / 10

        const val PEEKED_NONE = 0
        const val PEEKED_BEGIN_OBJECT = 1
        const val PEEKED_END_OBJECT = 2
        const val PEEKED_BEGIN_ARRAY = 3
        const val PEEKED_END_ARRAY = 4
        const val PEEKED_TRUE = 5
        const val PEEKED_FALSE = 6
        const val PEEKED_NULL = 7
        const val PEEKED_DOUBLE_QUOTED = 9
        const val PEEKED_BUFFERED = 11
        const val PEEKED_DOUBLE_QUOTED_NAME = 13
        const val PEEKED_BUFFERED_NAME = 15
        const val PEEKED_LONG = 16
        const val PEEKED_NUMBER = 17
        const val PEEKED_EOF = 18

        const val NUMBER_CHAR_NONE = 0
        const val NUMBER_CHAR_SIGN = 1
        const val NUMBER_CHAR_DIGIT = 2
        const val NUMBER_CHAR_DECIMAL = 3
        const val NUMBER_CHAR_FRACTION_DIGIT = 4
        const val NUMBER_CHAR_EXP_E = 5
        const val NUMBER_CHAR_EXP_SIGN = 6
        const val NUMBER_CHAR_EXP_DIGIT = 7

        const val EMPTY_ARRAY = 1
        const val NONEMPTY_ARRAY = 2
        const val EMPTY_OBJECT = 3
        const val DANGLING_NAME = 4
        const val NONEMPTY_OBJECT = 5
        const val EMPTY_DOCUMENT = 6
        const val NONEMPTY_DOCUMENT = 7
    }
}
