package com.strugglebus.app.core.security

import java.io.ByteArrayOutputStream
import java.math.BigInteger
import java.security.KeyPairGenerator
import java.security.MessageDigest
import java.security.PrivateKey
import java.security.Signature
import java.time.Duration
import java.time.Instant
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.util.Base64

/**
 * Self-signed certificates made inside the tests, so no real certificate or key is ever stored.
 * The JDK has no public API that makes a certificate, so this writes the DER by hand: a version 3
 * certificate signed with SHA-256 and a throwaway RSA key.
 */
object TestCertificates {
    private val key by lazy {
        KeyPairGenerator.getInstance("RSA").apply { initialize(2048) }.generateKeyPair()
    }

    /**
     * [authority] null leaves out the basic-constraints extension; false includes it with cA unset.
     */
    fun der(
        authority: Boolean? = true,
        notBefore: Instant = Instant.now().minus(Duration.ofDays(1)),
        notAfter: Instant = Instant.now().plus(Duration.ofDays(365)),
        commonName: String = "StruggleBus test CA",
    ): ByteArray {
        val algorithm = sequence(oid(SHA256_WITH_RSA), byteArrayOf(0x05, 0x00))
        val name = sequence(set(sequence(oid(COMMON_NAME), tlv(0x0C, commonName.toByteArray()))))
        val extensions = authority?.let {
            val constraints = if (it) sequence(byteArrayOf(0x01, 0x01, 0xFF.toByte())) else sequence()
            explicit(3, sequence(sequence(oid(BASIC_CONSTRAINTS), byteArrayOf(0x01, 0x01, 0xFF.toByte()), tlv(0x04, constraints))))
        } ?: ByteArray(0)
        val tbs = sequence(
            explicit(0, integer(BigInteger.valueOf(2))),
            integer(BigInteger.valueOf(System.nanoTime()).abs().add(BigInteger.ONE)),
            algorithm,
            name,
            sequence(time(notBefore), time(notAfter)),
            name,
            key.public.encoded,
            extensions,
        )
        val signature = Signature.getInstance("SHA256withRSA").run {
            initSign(key.private)
            update(tbs)
            sign()
        }
        return sequence(tbs, algorithm, tlv(0x03, byteArrayOf(0) + signature))
    }

    /** A server certificate for [dnsName] (as its only subject alternative name), issued by [der]'s CA. */
    class Issued(val der: ByteArray, val privateKey: PrivateKey)

    fun serverCertificate(dnsName: String): Issued {
        val serverKey = KeyPairGenerator.getInstance("RSA").apply { initialize(2048) }.generateKeyPair()
        val algorithm = sequence(oid(SHA256_WITH_RSA), byteArrayOf(0x05, 0x00))
        val issuer = sequence(set(sequence(oid(COMMON_NAME), tlv(0x0C, "StruggleBus test CA".toByteArray()))))
        val subject = sequence(set(sequence(oid(COMMON_NAME), tlv(0x0C, dnsName.toByteArray()))))
        val altNames = sequence(tlv(0x82, dnsName.toByteArray()))
        val tbs = sequence(
            explicit(0, integer(BigInteger.valueOf(2))),
            integer(BigInteger.valueOf(System.nanoTime()).abs().add(BigInteger.ONE)),
            algorithm,
            issuer,
            sequence(time(Instant.now().minus(Duration.ofDays(1))), time(Instant.now().plus(Duration.ofDays(30)))),
            subject,
            serverKey.public.encoded,
            explicit(3, sequence(sequence(oid(SUBJECT_ALT_NAME), tlv(0x04, altNames)))),
        )
        val signature = Signature.getInstance("SHA256withRSA").run {
            initSign(key.private)
            update(tbs)
            sign()
        }
        return Issued(sequence(tbs, algorithm, tlv(0x03, byteArrayOf(0) + signature)), serverKey.private)
    }

    fun pem(der: ByteArray): String =
        "-----BEGIN CERTIFICATE-----\n" +
            Base64.getMimeEncoder(64, "\n".toByteArray()).encodeToString(der) +
            "\n-----END CERTIFICATE-----\n"

    /** The fingerprint in the form an enrollment payload carries it: 64 lowercase hex digits. */
    fun sha256(der: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(der).joinToString("") { "%02x".format(it) }

    private const val SHA256_WITH_RSA = "1.2.840.113549.1.1.11"
    private const val COMMON_NAME = "2.5.4.3"
    private const val BASIC_CONSTRAINTS = "2.5.29.19"
    private const val SUBJECT_ALT_NAME = "2.5.29.17"
    private val UTC_TIME = DateTimeFormatter.ofPattern("yyMMddHHmmss'Z'").withZone(ZoneOffset.UTC)

    private fun sequence(vararg parts: ByteArray) = tlv(0x30, concat(parts))
    private fun set(vararg parts: ByteArray) = tlv(0x31, concat(parts))
    private fun explicit(tag: Int, content: ByteArray) = tlv(0xA0 or tag, content)
    private fun integer(value: BigInteger) = tlv(0x02, value.toByteArray())
    private fun time(instant: Instant) = tlv(0x17, UTC_TIME.format(instant).toByteArray())

    private fun oid(dotted: String): ByteArray {
        val arcs = dotted.split('.').map(String::toLong)
        val body = ByteArrayOutputStream()
        body.write((arcs[0] * 40 + arcs[1]).toInt())
        for (arc in arcs.drop(2)) {
            val groups = generateSequence(arc) { it ushr 7 }.takeWhile { it > 0 }.toList().ifEmpty { listOf(0L) }
            groups.reversed().forEachIndexed { index, group ->
                val last = index == groups.size - 1
                body.write(((group and 0x7F) or if (last) 0 else 0x80).toInt())
            }
        }
        return tlv(0x06, body.toByteArray())
    }

    private fun tlv(tag: Int, content: ByteArray): ByteArray {
        val out = ByteArrayOutputStream()
        out.write(tag)
        val length = content.size
        if (length < 0x80) {
            out.write(length)
        } else {
            val bytes = BigInteger.valueOf(length.toLong()).toByteArray().dropWhile { it == 0.toByte() }
            out.write(0x80 or bytes.size)
            bytes.forEach { out.write(it.toInt()) }
        }
        out.write(content)
        return out.toByteArray()
    }

    private fun concat(parts: Array<out ByteArray>): ByteArray =
        parts.fold(ByteArray(0)) { all, part -> all + part }
}
