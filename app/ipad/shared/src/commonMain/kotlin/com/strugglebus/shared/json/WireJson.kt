package com.strugglebus.shared.json

import kotlinx.serialization.DeserializationStrategy
import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.KSerializer
import kotlinx.serialization.SerialInfo
import kotlinx.serialization.SerializationStrategy
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.builtins.nullable
import kotlinx.serialization.descriptors.PrimitiveKind
import kotlinx.serialization.descriptors.SerialDescriptor
import kotlinx.serialization.descriptors.StructureKind
import kotlinx.serialization.descriptors.buildClassSerialDescriptor
import kotlinx.serialization.encoding.AbstractDecoder
import kotlinx.serialization.encoding.AbstractEncoder
import kotlinx.serialization.encoding.CompositeDecoder
import kotlinx.serialization.encoding.CompositeEncoder
import kotlinx.serialization.encoding.Decoder
import kotlinx.serialization.encoding.Encoder
import kotlinx.serialization.modules.EmptySerializersModule
import kotlinx.serialization.modules.SerializersModule

/**
 * The Kotlin property name of a wire field, where it is not the camel case of its JSON name. Moshi
 * names the property in its error messages, so this keeps those messages the Android app's.
 */
@OptIn(ExperimentalSerializationApi::class)
@SerialInfo
@Target(AnnotationTarget.PROPERTY)
annotation class PropertyName(val name: String)

/**
 * The bus's JSON, read and written the way the Android app's Moshi (with KotlinJsonAdapterFactory)
 * does: unknown fields skipped (or refused, with [decode]'s `failOnUnknown`), a missing nullable
 * field read as null, a missing required field, a null required field and a repeated field refused,
 * numbers accepted for strings and quoted numbers for numbers, and nulls left out when writing.
 */
object WireJson {
    /** The document's value, or null when the document is JSON `null`. */
    fun <T : Any> decode(deserializer: DeserializationStrategy<T>, text: String, failOnUnknown: Boolean = false): T? {
        val reader = JsonReader(text)
        reader.failOnUnknown = failOnUnknown
        val result = if (reader.peek() == JsonToken.NULL) {
            reader.nextNull()
        } else {
            WireDecoder(reader).decodeSerializableValue(deserializer)
        }
        reader.failOnUnknown = false
        if (reader.peek() != JsonToken.END_DOCUMENT) throw JsonDataException("JSON document was not fully consumed.")
        return result
    }

    /** A list whose elements may be JSON `null`, which Moshi keeps as null elements. */
    fun <T : Any> decodeList(elementSerializer: KSerializer<T>, text: String): List<T?>? =
        decode(ListSerializer(elementSerializer.nullable), text)

    /**
     * The document as a plain tree, as Moshi reads `Any`: maps (insertion-ordered), lists, strings,
     * doubles, booleans and nulls.
     */
    fun decodeTree(text: String): Any? {
        val reader = JsonReader(text)
        val result = readAny(reader)
        if (reader.peek() != JsonToken.END_DOCUMENT) throw JsonDataException("JSON document was not fully consumed.")
        return result
    }

    fun <T> encode(serializer: SerializationStrategy<T>, value: T): String {
        val out = StringBuilder()
        WireEncoder(out).encodeSerializableValue(serializer, value)
        return out.toString()
    }

    internal fun readAny(reader: JsonReader): Any? = when (val token = reader.peek()) {
        JsonToken.BEGIN_ARRAY -> {
            val list = ArrayList<Any?>()
            reader.beginArray()
            while (reader.hasNext()) list.add(readAny(reader))
            reader.endArray()
            list
        }
        JsonToken.BEGIN_OBJECT -> readMap(reader)
        JsonToken.STRING -> reader.nextString()
        JsonToken.NUMBER -> reader.nextDouble()
        JsonToken.BOOLEAN -> reader.nextBoolean()
        JsonToken.NULL -> reader.nextNull()
        else -> throw IllegalStateException("Expected a value but was $token at path ${reader.path}")
    }

    internal fun readMap(reader: JsonReader): LinkedHashMap<String, Any?> {
        val result = LinkedHashMap<String, Any?>()
        reader.beginObject()
        while (reader.hasNext()) {
            reader.promoteNameToValue()
            val name = reader.nextString()
            val value = readAny(reader)
            val replaced = result.put(name, value)
            if (replaced != null) {
                throw JsonDataException(
                    "Map key '$name' has multiple values at path ${reader.path}: $replaced and $value",
                )
            }
        }
        reader.endObject()
        return result
    }
}

/** A JSON object read into a plain map, as Moshi reads `Map<String, Any?>`. Read-only. */
object JsonObjectMapSerializer : KSerializer<Map<String, Any?>> {
    @OptIn(ExperimentalSerializationApi::class)
    override val descriptor: SerialDescriptor = buildClassSerialDescriptor("com.strugglebus.shared.json.JsonObjectMap")

    override fun deserialize(decoder: Decoder): Map<String, Any?> =
        WireJson.readMap((decoder as WireDecoder).reader)

    override fun serialize(encoder: Encoder, value: Map<String, Any?>) {
        throw UnsupportedOperationException("Metadata is never written.")
    }
}

@OptIn(ExperimentalSerializationApi::class)
internal open class WireDecoder(val reader: JsonReader) : AbstractDecoder() {
    override val serializersModule: SerializersModule = EmptySerializersModule()

    override fun decodeElementIndex(descriptor: SerialDescriptor): Int =
        throw IllegalStateException("A bare value has no elements.")

    override fun beginStructure(descriptor: SerialDescriptor): CompositeDecoder = when (descriptor.kind) {
        StructureKind.CLASS -> {
            reader.beginObject()
            ClassDecoder(reader, descriptor)
        }
        StructureKind.LIST -> {
            reader.beginArray()
            ListDecoder(reader)
        }
        else -> throw IllegalArgumentException("Unsupported wire shape ${descriptor.kind}.")
    }

    override fun decodeNotNullMark(): Boolean = reader.peek() != JsonToken.NULL
    override fun decodeNull(): Nothing? = reader.nextNull()
    override fun decodeString(): String = reader.nextString()
    override fun decodeLong(): Long = reader.nextLong()
    override fun decodeInt(): Int = reader.nextInt()
    override fun decodeBoolean(): Boolean = reader.nextBoolean()
    override fun decodeDouble(): Double = reader.nextDouble()
}

@OptIn(ExperimentalSerializationApi::class)
private class ListDecoder(reader: JsonReader) : WireDecoder(reader) {
    private var index = 0

    override fun decodeElementIndex(descriptor: SerialDescriptor): Int =
        if (reader.hasNext()) index++ else CompositeDecoder.DECODE_DONE

    override fun endStructure(descriptor: SerialDescriptor) {
        reader.endArray()
    }
}

/** One wire object, decoded as Moshi's KotlinJsonAdapter decodes a Kotlin class. */
@OptIn(ExperimentalSerializationApi::class)
private class ClassDecoder(reader: JsonReader, private val descriptor: SerialDescriptor) : WireDecoder(reader) {
    private val names = List(descriptor.elementsCount) { descriptor.getElementName(it) }
    private val seen = BooleanArray(descriptor.elementsCount)
    private var ended = false
    private var absentNull = false

    private var currentIndex = -1

    override fun decodeElementIndex(descriptor: SerialDescriptor): Int {
        val index = nextElementIndex(descriptor)
        currentIndex = index
        return index
    }

    private fun nextElementIndex(descriptor: SerialDescriptor): Int {
        absentNull = false
        if (!ended) {
            while (reader.hasNext()) {
                val index = reader.selectName(names)
                if (index == -1) {
                    reader.skipName()
                    reader.skipValue()
                    continue
                }
                if (seen[index]) {
                    throw JsonDataException("Multiple values for '${propertyName(index)}' at ${reader.path}")
                }
                seen[index] = true
                return index
            }
            reader.endObject()
            ended = true
        }
        // After the object, as Moshi does: an absent field takes its default, or null when nullable.
        for (index in names.indices) {
            if (seen[index]) continue
            seen[index] = true
            if (descriptor.isElementOptional(index)) continue
            if (descriptor.getElementDescriptor(index).isNullable) {
                absentNull = true
                return index
            }
            throw JsonDataException(propertyMessage("Required value", index, "missing"))
        }
        return CompositeDecoder.DECODE_DONE
    }

    override fun endStructure(descriptor: SerialDescriptor) = Unit

    override fun decodeNotNullMark(): Boolean = !absentNull && super.decodeNotNullMark()

    override fun decodeNull(): Nothing? = if (absentNull) null else super.decodeNull()

    // Moshi reads a String, object, list or map field null-safely and then refuses the null; a
    // primitive Int, Long or Boolean field is read directly and refuses the null itself.
    override fun decodeString(): String {
        refuseNull(currentIndex)
        return reader.nextString()
    }

    override fun <T> decodeSerializableElement(
        descriptor: SerialDescriptor,
        index: Int,
        deserializer: DeserializationStrategy<T>,
        previousValue: T?,
    ): T {
        if (deserializer.descriptor.kind !is PrimitiveKind) refuseNull(index)
        return decodeSerializableValue(deserializer)
    }

    private fun refuseNull(index: Int) {
        if (reader.peek() == JsonToken.NULL) {
            reader.nextNull()
            throw JsonDataException(propertyMessage("Non-null value", index, "was null"))
        }
    }

    private fun propertyMessage(prefix: String, index: Int, suffix: String): String {
        val property = propertyName(index)
        val jsonName = names[index]
        return if (property == jsonName) {
            "$prefix '$property' $suffix at ${reader.path}"
        } else {
            "$prefix '$property' (JSON name '$jsonName') $suffix at ${reader.path}"
        }
    }

    private fun propertyName(index: Int): String =
        descriptor.getElementAnnotations(index).filterIsInstance<PropertyName>().firstOrNull()?.name
            ?: camelCase(names[index])

    private fun camelCase(jsonName: String): String {
        val parts = jsonName.split('_')
        return parts.first() + parts.drop(1).joinToString("") { part -> part.replaceFirstChar { it.uppercaseChar() } }
    }
}

/** Writes compact JSON as Moshi's JsonUtf8Writer does, leaving out a field whose value is null. */
@OptIn(ExperimentalSerializationApi::class)
private class WireEncoder(private val out: StringBuilder) : AbstractEncoder() {
    override val serializersModule: SerializersModule = EmptySerializersModule()
    private val needsComma = ArrayList<Boolean>()
    private var pendingName: String? = null

    override fun encodeElement(descriptor: SerialDescriptor, index: Int): Boolean {
        if (descriptor.kind == StructureKind.CLASS) pendingName = descriptor.getElementName(index)
        return true
    }

    override fun shouldEncodeElementDefault(descriptor: SerialDescriptor, index: Int): Boolean = true

    private fun beforeValue() {
        if (needsComma.isNotEmpty()) {
            if (needsComma.last()) out.append(',')
            needsComma[needsComma.size - 1] = true
        }
        pendingName?.let {
            writeString(it)
            out.append(':')
        }
        pendingName = null
    }

    override fun beginStructure(descriptor: SerialDescriptor): CompositeEncoder {
        beforeValue()
        out.append(if (descriptor.kind == StructureKind.LIST) '[' else '{')
        needsComma.add(false)
        return this
    }

    override fun endStructure(descriptor: SerialDescriptor) {
        needsComma.removeAt(needsComma.size - 1)
        out.append(if (descriptor.kind == StructureKind.LIST) ']' else '}')
    }

    override fun encodeNull() {
        if (pendingName != null) {
            pendingName = null
            return
        }
        beforeValue()
        out.append("null")
    }

    override fun encodeString(value: String) {
        beforeValue()
        writeString(value)
    }

    override fun encodeLong(value: Long) {
        beforeValue()
        out.append(value)
    }

    override fun encodeInt(value: Int) {
        beforeValue()
        out.append(value)
    }

    override fun encodeBoolean(value: Boolean) {
        beforeValue()
        out.append(value)
    }

    private fun writeString(value: String) {
        out.append('"')
        for (c in value) {
            when {
                c == '"' -> out.append("\\\"")
                c == '\\' -> out.append("\\\\")
                c == '\t' -> out.append("\\t")
                c == '\b' -> out.append("\\b")
                c == '\n' -> out.append("\\n")
                c == '\r' -> out.append("\\r")
                c == '\u000c' -> out.append("\\f")
                c.code < 0x20 -> out.append("\\u00").append(HEX[c.code shr 4]).append(HEX[c.code and 0xf])
                c == '\u2028' -> out.append("\\u2028")
                c == '\u2029' -> out.append("\\u2029")
                else -> out.append(c)
            }
        }
        out.append('"')
    }

    private companion object {
        const val HEX = "0123456789abcdef"
    }
}
