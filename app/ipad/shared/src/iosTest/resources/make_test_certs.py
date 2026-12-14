"""Generates the TEST-ONLY certificates for iosTest's trust-check tests.

Two throwaway RSA CAs, each with one server certificate for bus.test, and an ECDSA root, issuing CA
and server certificate shaped like the live bus's chain. The private keys live only in this
process's memory and are never written anywhere: the tests need only the public certificates.

Writes the DER files beside this script and TestCertificates.kt (the same bytes, base64) into
src/iosTest/kotlin, because Kotlin/Native simulator tests can't read bundle resources.

Run from app/ipad/shared:  python src/iosTest/resources/make_test_certs.py

With --e2e DIR it instead writes, into DIR only, live-shaped chains valid from now for the ipad
workflow's end-to-end TLS test (TlsEndToEndTest): the root (root.der) and, as PEM, three servers'
presented chains (leaf + issuing CA) and their throwaway keys: bus (bus.example.test), wrong_name
(a leaf for other.example.test from the same CA) and other_ca (bus.example.test from another root).

Run:  python make_test_certs.py --e2e "$RUNNER_TEMP/tls-e2e"
"""

import argparse
import base64
import datetime
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

HERE = Path(__file__).resolve().parent
KOTLIN = HERE.parent / "kotlin" / "com" / "strugglebus" / "shared" / "TestCertificates.kt"

# Fixed dates: the tests evaluate trust at 2027-06-01, so they don't depend on the clock.
# The server certificates stay within Apple's 825-day limit for TLS server certificates.
CA_FROM = datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc)
CA_UNTIL = datetime.datetime(2046, 12, 1, tzinfo=datetime.timezone.utc)
LEAF_FROM = datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc)
LEAF_UNTIL = datetime.datetime(2028, 11, 30, tzinfo=datetime.timezone.utc)
HOST = "bus.test"
# The live-shaped ECDSA chain's leaf lives 24 hours, as the bus's does; the tests evaluate it at noon.
ECDSA_LEAF_FROM = datetime.datetime(2027, 6, 1, tzinfo=datetime.timezone.utc)
ECDSA_HOST = "bus.example.test"


def _name(common_name):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


def _ca(common_name):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    cert = (
        x509.CertificateBuilder()
        .subject_name(_name(common_name))
        .issuer_name(_name(common_name))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(CA_FROM)
        .not_valid_after(CA_UNTIL)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=True, crl_sign=True,
                encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    return key, cert


def _leaf(ca_key, ca_cert):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return (
        x509.CertificateBuilder()
        .subject_name(_name(HOST))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(LEAF_FROM)
        .not_valid_after(LEAF_UNTIL)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )


def _key_usage(*, digital_signature=False, cert_sign=False):
    return x509.KeyUsage(
        digital_signature=digital_signature, content_commitment=False, key_encipherment=False,
        data_encipherment=False, key_agreement=False, key_cert_sign=cert_sign, crl_sign=cert_sign,
        encipher_only=False, decipher_only=False,
    )


def _ecdsa_root(common_name="StruggleBus TEST Root CA", ca_from=CA_FROM):
    root_key = ec.generate_private_key(ec.SECP384R1())
    root = (
        x509.CertificateBuilder()
        .subject_name(_name(common_name))
        .issuer_name(_name(common_name))
        .public_key(root_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(ca_from)
        .not_valid_after(ca_from + (CA_UNTIL - CA_FROM))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(_key_usage(cert_sign=True), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(root_key.public_key()), critical=False)
        .sign(root_key, hashes.SHA384())
    )
    return root_key, root


def _ecdsa_issuing(root_key, root, common_name="StruggleBus TEST Issuing CA", ca_from=CA_FROM):
    issuing_key = ec.generate_private_key(ec.SECP384R1())
    issuing = (
        x509.CertificateBuilder()
        .subject_name(_name(common_name))
        .issuer_name(root.subject)
        .public_key(issuing_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(ca_from)
        .not_valid_after(ca_from + (CA_UNTIL - CA_FROM))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(_key_usage(cert_sign=True), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(issuing_key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()), critical=False)
        .sign(root_key, hashes.SHA384())
    )
    return issuing_key, issuing


def _ecdsa_leaf(issuing_key, issuing, host=ECDSA_HOST, leaf_from=ECDSA_LEAF_FROM):
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    leaf = (
        x509.CertificateBuilder()
        .subject_name(_name(host))
        .issuer_name(issuing.subject)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(leaf_from)
        .not_valid_after(leaf_from + datetime.timedelta(hours=24))
        .add_extension(_key_usage(digital_signature=True), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuing_key.public_key()), critical=False)
        .sign(issuing_key, hashes.SHA384())
    )
    return leaf_key, leaf


def _ecdsa_chain():
    """The live bus's chain shape: a P-384 root, a P-384 issuing CA (pathlen 0, no EKU), a P-256
    24-hour leaf, all signed ecdsa-with-SHA384. The server presents the leaf and the issuing CA."""
    root_key, root = _ecdsa_root()
    issuing_key, issuing = _ecdsa_issuing(root_key, root)
    _, leaf = _ecdsa_leaf(issuing_key, issuing)
    return root, issuing, leaf


def write_e2e(out):
    """Live-shaped chains valid from an hour ago, for a TLS server on the CI runner. TEST-ONLY keys."""
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0) - datetime.timedelta(hours=1)
    out.mkdir(parents=True, exist_ok=True)
    root_key, root = _ecdsa_root(ca_from=now)
    issuing_key, issuing = _ecdsa_issuing(root_key, root, ca_from=now)
    other_root_key, other_root = _ecdsa_root("StruggleBus TEST other Root CA", ca_from=now)
    other_issuing_key, other_issuing = _ecdsa_issuing(
        other_root_key, other_root, "StruggleBus TEST other Issuing CA", ca_from=now,
    )
    servers = {
        "bus": (issuing_key, issuing, ECDSA_HOST),
        "wrong_name": (issuing_key, issuing, "other.example.test"),
        "other_ca": (other_issuing_key, other_issuing, ECDSA_HOST),
    }
    (out / "root.der").write_bytes(root.public_bytes(serialization.Encoding.DER))
    for name, (ca_key, ca, host) in servers.items():
        key, leaf = _ecdsa_leaf(ca_key, ca, host, leaf_from=now)
        (out / f"{name}.pem").write_bytes(
            leaf.public_bytes(serialization.Encoding.PEM) + ca.public_bytes(serialization.Encoding.PEM),
        )
        (out / f"{name}.key").write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
            ),
        )


def main():
    enrolled_key, enrolled_ca = _ca("StruggleBus TEST enrolled CA")
    other_key, other_ca = _ca("StruggleBus TEST other CA")
    ecdsa_root, ecdsa_issuing, ecdsa_server = _ecdsa_chain()
    certs = {
        "enrolled_ca": enrolled_ca,
        "server_from_enrolled_ca": _leaf(enrolled_key, enrolled_ca),
        "other_ca": other_ca,
        "server_from_other_ca": _leaf(other_key, other_ca),
        "ecdsa_root_ca": ecdsa_root,
        "ecdsa_issuing_ca": ecdsa_issuing,
        "ecdsa_server": ecdsa_server,
    }
    lines = [
        "// Generated by src/iosTest/resources/make_test_certs.py. TEST-ONLY certificates; no key exists.",
        "package com.strugglebus.shared",
        "",
        "internal object TestCertificates {",
        f'    const val HOST = "{HOST}"',
        f'    const val ECDSA_HOST = "{ECDSA_HOST}"',
    ]
    for name, cert in certs.items():
        der = cert.public_bytes(serialization.Encoding.DER)
        (HERE / f"{name}.der").write_bytes(der)
        camel = name.split("_")[0] + "".join(p.capitalize() for p in name.split("_")[1:])
        lines.append(f'    const val {camel} = "{base64.b64encode(der).decode()}"')
    lines.append("}")
    KOTLIN.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--e2e", type=Path, help="write the end-to-end test's chains and keys here instead")
    e2e = parser.parse_args().e2e
    if e2e:
        write_e2e(e2e)
    else:
        main()
