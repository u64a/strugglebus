"""The site document store: the bus keeps signed bytes and returns them unchanged.

It never verifies or reads a document, so these tests are about three things:
the bytes come back exactly, a serial cannot go backwards, and only an operator
device holding its write grant can publish.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest

from strugglebus.store._humans import HUMAN_ONE_ID
from strugglebus.errors import ConfigurationError
from strugglebus.site_documents import (
    MAX_DOCUMENT_BYTES,
    MAX_SIGNATURE_CHARACTERS,
    decode_document,
    signature_blocks,
    signers_kind,
    validate_document_name,
)
from test_mobile_write_path import _auth, _grant, surface  # noqa: F401

REPO = Path(__file__).resolve().parents[2]
FLEET = "/api/mobile/site-documents/fleet"
SIGNATURE = (
    "-----BEGIN SSH SIGNATURE-----\n"
    "U1NIU0lHAAAAAQAAADMAAAALc3NoLWVkMjU1MTkAAAAg\n"
    "AAAAEXN0cnVnZ2xlYnVzLWZsZWV0AAAAAAAAAAZzaGE1MTI=\n"
    "-----END SSH SIGNATURE-----\n"
)
FINGERPRINT = "SHA256:" + "A" * 43
# Bytes a careless store would damage: CRLF, a trailing space, non-ASCII, no final newline.
BODY = "serial = 1\r\nowner = \"café\" \r\n[[host]]\nname = \"host-office1-host\"".encode("utf-8")


def _agent_key(agents, name: str) -> str:
    """A proved agent's key: what a worker host's own agent holds."""

    created = agents.create_agent(name)
    identity = agents.authorize(created.api_key)
    agents.prove(
        identity,
        request_id=str(uuid.uuid4()),
        expected_agent_id=identity.agent.id,
        expected_agent_name=identity.agent.name,
        expected_credential_epoch=identity.agent.credential_epoch,
        expected_credential_version=identity.credential.version,
    )
    return created.api_key


def _publish(client, secret, grant, *, serial=1, body=BODY, signature=SIGNATURE, path=FLEET, **extra):
    return client.post(
        path,
        json={
            "serial": serial, "body": base64.b64encode(body).decode("ascii"),
            "signature": signature, "signer_fingerprint": FINGERPRINT,
            "reason": "add a host", "grant_secret": grant, **extra,
        },
        headers=_auth(secret),
    )


def test_a_published_document_comes_back_byte_for_byte(surface) -> None:
    client, secret, agents, store = surface
    grant = _grant(client, secret)
    assert client.get(FLEET, headers=_auth(secret)).status_code == 404

    published = _publish(client, secret, grant)
    assert published.status_code == 201, published.text
    stored = published.json()
    assert (stored["name"], stored["serial"], stored["signer_fingerprint"]) == ("fleet", 1, FINGERPRINT)
    assert base64.b64decode(stored["body"]) == BODY
    assert stored["signature"] == SIGNATURE

    # The operator's device and an enrolled agent read the same thing.
    assert client.get(FLEET, headers=_auth(secret)).json() == stored
    agent_key = _agent_key(agents, "host-office1-host")
    read = client.get("/api/site-documents/fleet", headers=_auth(agent_key))
    assert read.status_code == 200, read.text
    assert read.json() == stored

    with sqlite3.connect(store.database_path) as connection:
        audit = connection.execute(
            "SELECT name, serial, body_sha256, signer_fingerprint, actor_id, reason FROM site_document_audit",
        ).fetchall()
    assert audit == [("fleet", 1, hashlib.sha256(BODY).hexdigest(), FINGERPRINT, f"device:phone-one;human:{HUMAN_ONE_ID}", "add a host")]


def test_a_serial_must_rise(surface) -> None:
    client, secret, _agents, _store = surface
    grant = _grant(client, secret)
    assert _publish(client, secret, grant, serial=5).status_code == 201

    for stale in (5, 4, 1):
        refused = _publish(client, secret, grant, serial=stale, body=b"older")
        assert refused.status_code == 409 and "serial 5" in refused.json()["detail"]
    assert base64.b64decode(client.get(FLEET, headers=_auth(secret)).json()["body"]) == BODY

    assert _publish(client, secret, grant, serial=6, body=b"newer").status_code == 201
    current = client.get(FLEET, headers=_auth(secret)).json()
    assert (current["serial"], base64.b64decode(current["body"])) == (6, b"newer")


def test_the_database_itself_refuses_a_serial_that_does_not_rise_or_a_delete(surface) -> None:
    client, secret, _agents, store = surface
    assert _publish(client, secret, _grant(client, secret), serial=3).status_code == 201
    with sqlite3.connect(store.database_path) as connection:
        for statement in (
            "UPDATE site_documents SET serial = 3",
            "UPDATE site_documents SET serial = 2",
            "DELETE FROM site_documents",
            "DELETE FROM site_document_audit",
            "UPDATE site_document_audit SET reason = 'rewritten'",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(statement)


def test_publishing_needs_the_device_and_its_write_grant(surface) -> None:
    client, secret, agents, _store = surface
    grant = _grant(client, secret)
    agent_key = _agent_key(agents, "curious-agent")

    assert _publish(client, secret, "wrong-grant").status_code == 401
    assert _publish(client, agent_key, grant).status_code in {401, 403}
    assert client.post(FLEET, json={}).status_code == 401
    assert client.get(FLEET).status_code == 401
    assert client.get("/api/site-documents/fleet").status_code == 401
    # An agent cannot use the device's read route, nor a device the agent's.
    assert client.get(FLEET, headers=_auth(agent_key)).status_code in {401, 403}
    assert client.get("/api/site-documents/fleet", headers=_auth(secret)).status_code in {401, 403}
    assert client.get(FLEET, headers=_auth(secret)).status_code == 404


@pytest.mark.parametrize("change", [
    {"signature": "not a signature"},
    {"signature": SIGNATURE.replace("BEGIN SSH SIGNATURE", "BEGIN PGP SIGNATURE")},
    {"signature": SIGNATURE + "trailing"},
    {"signer_fingerprint": "MD5:00:11"},
    {"body": "not base64 !!"},
    {"serial": 0},
    {"serial": 2**60},
    {"reason": " padded "},
])
def test_what_is_not_a_document_is_refused(surface, change) -> None:
    client, secret, _agents, _store = surface
    grant = _grant(client, secret)
    body = {
        "serial": 1, "body": base64.b64encode(BODY).decode("ascii"), "signature": SIGNATURE,
        "signer_fingerprint": FINGERPRINT, "reason": "add a host", "grant_secret": grant, **change,
    }
    assert client.post(FLEET, json=body, headers=_auth(secret)).status_code == 422
    assert client.get(FLEET, headers=_auth(secret)).status_code == 404


def test_only_the_fleet_document_exists_and_it_has_a_size_limit(surface) -> None:
    client, secret, agents, _store = surface
    grant = _grant(client, secret)
    other = "/api/mobile/site-documents/secrets"
    payload = {
        "serial": 1, "body": base64.b64encode(BODY).decode("ascii"), "signature": SIGNATURE,
        "signer_fingerprint": "", "reason": "x", "grant_secret": grant,
    }
    assert client.post(other, json=payload, headers=_auth(secret)).status_code == 422
    assert client.get(other, headers=_auth(secret)).status_code == 404
    agent_key = _agent_key(agents, "host-lab2-host")
    assert client.get("/api/site-documents/secrets", headers=_auth(agent_key)).status_code == 404
    assert client.get("/api/site-documents/fleet", headers=_auth(agent_key)).status_code == 404

    assert _publish(client, secret, grant, body=b"x" * MAX_DOCUMENT_BYTES, signer_fingerprint="").status_code == 201
    too_big = _publish(client, secret, grant, serial=2, body=b"x" * (MAX_DOCUMENT_BYTES + 1))
    assert too_big.status_code == 422


def test_a_signature_with_windows_line_endings_is_stored_with_unix_ones(surface) -> None:
    client, secret, _agents, _store = surface
    published = _publish(client, secret, _grant(client, secret), signature=SIGNATURE.replace("\n", "\r\n"))
    assert published.status_code == 201, published.text
    assert published.json()["signature"] == SIGNATURE


def test_a_fleet_can_be_published_and_read_by_the_operator_while_frozen(surface) -> None:
    client, secret, agents, store = surface
    grant = _grant(client, secret)
    agent_key = _agent_key(agents, "host-office1-host")
    store.set_access_freeze(frozen=True, reason="incident", changed_at=datetime.now(UTC))

    assert _publish(client, secret, grant, serial=9).status_code == 201
    assert client.get(FLEET, headers=_auth(secret)).json()["serial"] == 9
    # The agent plane is frozen, so a host keeps the last copy it accepted.
    assert client.get("/api/site-documents/fleet", headers=_auth(agent_key)).status_code in {401, 403, 503}


def test_the_validators_stand_alone() -> None:
    assert validate_document_name("fleet") == "fleet"
    for name in ("", "Fleet", "fleet2", "../fleet"):
        with pytest.raises(ConfigurationError):
            validate_document_name(name)
    assert decode_document(base64.b64encode(b"\x00\xff").decode()) == b"\x00\xff"
    for bad in ("", "====", base64.b64encode(b"").decode()):
        with pytest.raises(ConfigurationError):
            decode_document(bad)


def test_the_operators_log_names_the_host_and_the_document(surface) -> None:
    client, secret, _agents, _store = surface
    grant = _grant(client, secret)
    minted = client.post(
        "/api/mobile/enrollments/hosts",
        json={
            "request_id": str(uuid.uuid4()), "host_prefix": "host-office1",
            "reason": "new worker host", "grant_secret": grant,
        },
        headers=_auth(secret),
    )
    assert minted.status_code == 201, minted.text
    assert _publish(client, secret, grant, serial=7).status_code == 201

    entries = client.get("/api/mobile/admin/logs", headers=_auth(secret)).json()["entries"]
    by_event = {entry["event"]: entry for entry in entries}
    assert by_event["host-code-minted"]["subject"] == "host-office1"
    assert by_event["host-code-minted"]["detail"] == "host enrollments"
    assert by_event["site-document-stored"]["subject"] == "fleet serial 7"
    assert minted.json()["code"] not in json.dumps(entries)


# ---- the tools document: stored and served exactly as the fleet ------------------------------

TOOLS = "/api/mobile/site-documents/tools"
TOOLS_BODY = b'serial = 1\r\n[[tool]]\nkind = "psgallery"\nname = "Pester"\nversion = "5.7.1"'


def _audit(store) -> list[tuple[str, int, str]]:
    with sqlite3.connect(store.database_path) as connection:
        return connection.execute("SELECT name, serial, body_sha256 FROM site_document_audit ORDER BY seq").fetchall()


def test_a_published_tool_list_comes_back_byte_for_byte_to_the_operator_and_an_agent(surface) -> None:  # noqa: F811
    client, secret, agents, store = surface
    grant = _grant(client, secret)
    agent_key = _agent_key(agents, "host-office1-host")
    assert client.get(TOOLS, headers=_auth(secret)).status_code == 404
    assert client.get("/api/site-documents/tools", headers=_auth(agent_key)).status_code == 404

    published = _publish(client, secret, grant, path=TOOLS, body=TOOLS_BODY)
    assert published.status_code == 201, published.text
    stored = published.json()
    assert (stored["name"], stored["serial"], stored["signature"]) == ("tools", 1, SIGNATURE)
    assert base64.b64decode(stored["body"]) == TOOLS_BODY
    assert client.get(TOOLS, headers=_auth(secret)).json() == stored
    assert client.get("/api/site-documents/tools", headers=_auth(agent_key)).json() == stored
    assert _audit(store) == [("tools", 1, hashlib.sha256(TOOLS_BODY).hexdigest())]


def test_a_tool_list_serial_must_rise_and_its_limits_are_the_fleets(surface) -> None:  # noqa: F811
    client, secret, _agents, _store = surface
    grant = _grant(client, secret)
    assert _publish(client, secret, grant, path=TOOLS, serial=5, body=TOOLS_BODY).status_code == 201
    for stale in (5, 4):
        refused = _publish(client, secret, grant, path=TOOLS, serial=stale, body=b"older")
        assert refused.status_code == 409 and "serial 5" in refused.json()["detail"]

    assert _publish(client, secret, grant, path=TOOLS, serial=6, body=b"x" * MAX_DOCUMENT_BYTES).status_code == 201
    for change in (
        {"body": b"x" * (MAX_DOCUMENT_BYTES + 1)},
        {"body": b""},
        {"signature": "not a signature"},
        {"signature": "-----BEGIN SSH SIGNATURE-----\n" + "A" * MAX_SIGNATURE_CHARACTERS + "\n-----END SSH SIGNATURE-----\n"},
        {"serial": 2**60},
        {"signer_fingerprint": "MD5:00:11"},
    ):
        assert _publish(client, secret, grant, path=TOOLS, **{"serial": 7, **change}).status_code == 422, change
    current = client.get(TOOLS, headers=_auth(secret)).json()
    assert (current["serial"], len(base64.b64decode(current["body"]))) == (6, MAX_DOCUMENT_BYTES)


def test_publishing_a_tool_list_needs_the_device_and_its_write_grant(surface) -> None:  # noqa: F811
    client, secret, agents, _store = surface
    grant = _grant(client, secret)
    agent_key = _agent_key(agents, "curious-agent")

    assert _publish(client, secret, "wrong-grant", path=TOOLS).status_code == 401
    assert _publish(client, agent_key, grant, path=TOOLS).status_code in {401, 403}
    assert client.get(TOOLS).status_code == 401
    assert client.get("/api/site-documents/tools").status_code == 401
    assert client.get("/api/site-documents/tools", headers=_auth(secret)).status_code in {401, 403}
    assert client.get(TOOLS, headers=_auth(secret)).status_code == 404


def test_the_tool_list_and_the_fleet_do_not_touch_each_other(surface) -> None:  # noqa: F811
    client, secret, _agents, store = surface
    grant = _grant(client, secret)
    empty = store.retire_protections().sha256

    assert _publish(client, secret, grant, path=TOOLS, serial=3, body=TOOLS_BODY).status_code == 201
    assert client.get(FLEET, headers=_auth(secret)).status_code == 404
    # The fleet is what protects coordinators from a bulk retire; a tool list is not.
    assert store.retire_protections().sha256 == empty
    assert store.retire_protections().fleet_body is None

    # Each has its own serial: a fleet at 1 is fine below the tool list's 3, and the reverse.
    assert _publish(client, secret, grant, serial=1).status_code == 201
    fleet = client.get(FLEET, headers=_auth(secret)).json()
    tools = client.get(TOOLS, headers=_auth(secret)).json()
    assert (fleet["serial"], base64.b64decode(fleet["body"])) == (1, BODY)
    assert (tools["serial"], base64.b64decode(tools["body"])) == (3, TOOLS_BODY)
    assert store.retire_protections().fleet_body == BODY

    assert _publish(client, secret, grant, path=TOOLS, serial=4, body=b"newer tools").status_code == 201
    assert client.get(FLEET, headers=_auth(secret)).json() == fleet
    assert store.retire_protections().fleet_body == BODY
    assert [(name, serial) for name, serial, _ in _audit(store)] == [("tools", 3), ("fleet", 1), ("tools", 4)]


def test_only_the_fleet_and_the_tool_list_are_known_names() -> None:
    assert validate_document_name("tools") == "tools"
    for name in ("tool", "Tools", "tools2", "../tools", "tools "):
        with pytest.raises(ConfigurationError):
            validate_document_name(name)


# ---- the signers document (B-121 phase 3): stored and served as the fleet, signed by several ----


SIGNERS = "/api/mobile/site-documents/signers"
SIGNERS_BODY = (
    b'kind = "signers"\nserial = 7\n[[signer]]\nhuman = "operator"\n'
    b'key = "sk-ssh-ed25519@openssh.com AAAAGnNrLXNzaC1lZDI1NTE5QG9wZW5zc2guY29t"\n'
    b'namespaces = ["strugglebus-fleet", "strugglebus-host-command", "strugglebus-signers"]\n'
)
CANCEL_BODY = b'kind = "cancel"\nserial = 8\ncancels_serial = 7\ncancels_sha256 = "' + b"0" * 64 + b'"\n'


def _string(data: bytes) -> bytes:
    return len(data).to_bytes(4, "big") + data


def _sk_block(n: int) -> str:
    """One armored SSHSIG block shaped as a hardware key's (sk-ssh-ed25519, flags 0x05)."""
    key_type = b"sk-ssh-ed25519@openssh.com"
    key = _string(key_type) + _string(bytes([n]) * 32) + _string(b"ssh:")
    signature = _string(key_type) + _string(bytes([n]) * 64) + b"\x05" + (n).to_bytes(4, "big")
    blob = (
        b"SSHSIG" + (1).to_bytes(4, "big") + _string(key) + _string(b"strugglebus-signers")
        + _string(b"") + _string(b"sha512") + _string(signature)
    )
    text = base64.b64encode(blob).decode("ascii")
    lines = "\n".join(text[i:i + 70] for i in range(0, len(text), 70))
    return f"-----BEGIN SSH SIGNATURE-----\n{lines}\n-----END SSH SIGNATURE-----\n"


def _signed_by(count: int) -> str:
    return "".join(_sk_block(n) for n in range(1, count + 1))


def _security_events(store) -> list[tuple[str, str, str, dict]]:
    with sqlite3.connect(store.database_path) as connection:
        rows = connection.execute(
            "SELECT type, level, subject, fields FROM bus_events WHERE type LIKE 'signers-%' ORDER BY rowid",
        ).fetchall()
    return [(kind, level, subject, json.loads(fields)) for kind, level, subject, fields in rows]


def test_a_signers_document_and_a_cancel_are_stored_and_served_like_the_fleet(surface) -> None:  # noqa: F811
    client, secret, agents, store = surface
    grant = _grant(client, secret)
    agent_key = _agent_key(agents, "host-office1-host")
    assert client.get(SIGNERS, headers=_auth(secret)).status_code == 404
    assert client.get("/api/site-documents/signers", headers=_auth(agent_key)).status_code == 404

    for serial, body, signature in ((7, SIGNERS_BODY, _signed_by(1)), (8, CANCEL_BODY, _signed_by(2))):
        published = _publish(client, secret, grant, path=SIGNERS, serial=serial, body=body, signature=signature)
        assert published.status_code == 201, published.text
        stored = published.json()
        assert (stored["name"], stored["serial"], stored["signature"]) == ("signers", serial, signature)
        assert base64.b64decode(stored["body"]) == body
        assert client.get(SIGNERS, headers=_auth(secret)).json() == stored
        assert client.get("/api/site-documents/signers", headers=_auth(agent_key)).json() == stored

    assert [(name, serial) for name, serial, _ in _audit(store)] == [("signers", 7), ("signers", 8)]
    assert client.get(FLEET, headers=_auth(secret)).status_code == 404
    # Each is raised once, at L10, by the device's human via the App.
    assert _security_events(store) == [
        ("signers-published", "warning", "signers",
         {"serial": 7, "kind": "signers", "signer_count": 1, "by": "operator", "via": "app"}),
        ("signers-published", "warning", "signers",
         {"serial": 8, "kind": "cancel", "signer_count": 2, "by": "operator", "via": "app"}),
    ]


def test_a_signers_serial_must_rise_across_documents_and_cancels(surface) -> None:  # noqa: F811
    client, secret, _agents, store = surface
    grant = _grant(client, secret)
    assert _publish(client, secret, grant, path=SIGNERS, serial=7, body=SIGNERS_BODY).status_code == 201
    for stale, body in ((7, CANCEL_BODY), (6, SIGNERS_BODY), (1, CANCEL_BODY)):
        refused = _publish(client, secret, grant, path=SIGNERS, serial=stale, body=body)
        assert refused.status_code == 409 and "serial 7" in refused.json()["detail"]
    assert base64.b64decode(client.get(SIGNERS, headers=_auth(secret)).json()["body"]) == SIGNERS_BODY
    # A refused document raises no event.
    assert [fields["serial"] for *_, fields in _security_events(store)] == [7]


def test_a_signers_signature_may_hold_four_blocks_and_never_five(surface) -> None:  # noqa: F811
    client, secret, _agents, store = surface
    grant = _grant(client, secret)
    four = _signed_by(4)
    assert len(four) <= MAX_SIGNATURE_CHARACTERS
    assert _publish(client, secret, grant, path=SIGNERS, serial=1, signature=four).status_code == 201

    five = _publish(client, secret, grant, path=SIGNERS, serial=2, signature=_signed_by(5))
    assert five.status_code == 422 and "at most 4" in five.json()["detail"]
    assert client.get(SIGNERS, headers=_auth(secret)).json()["signature"] == four
    assert [fields["signer_count"] for *_, fields in _security_events(store)] == [4]

    # The fleet and the tool list keep their one block.
    for path in (FLEET, TOOLS):
        assert _publish(client, secret, grant, path=path, signature=_signed_by(2)).status_code == 422
        assert _publish(client, secret, grant, path=path, signature=_signed_by(1)).status_code == 201


@pytest.mark.parametrize("vector,stored", [
    ("four-blocks", True), ("whitespace-between-blocks", True),
    ("five-blocks", False), ("garbage-between-blocks", False),
])
def test_the_signers_format_vectors_are_carried_or_refused_as_the_hosts_read_them(
    surface, vector, stored  # noqa: F811
) -> None:
    client, secret, _agents, _store = surface
    grant = _grant(client, secret)
    signature = (REPO / "contracts" / "signers" / f"{vector}.toml.sig").read_bytes().decode()
    body = (REPO / "contracts" / "signers" / f"{vector}.toml").read_bytes()
    published = _publish(client, secret, grant, path=SIGNERS, body=body, signature=signature)
    assert published.status_code == (201 if stored else 422)


def test_the_signers_event_carries_no_key_fingerprint_or_name_from_the_document(surface) -> None:  # noqa: F811
    client, secret, _agents, store = surface
    grant = _grant(client, secret)
    assert _publish(
        client, secret, grant, path=SIGNERS, serial=3, body=SIGNERS_BODY, signature=_signed_by(3),
    ).status_code == 201
    # The bus reads nothing else: a document without a kind line is still stored, the kind left out.
    assert _publish(client, secret, grant, path=SIGNERS, serial=4, body=b"anything").status_code == 201

    events = _security_events(store)
    assert [fields for *_, fields in events] == [
        {"serial": 3, "kind": "signers", "signer_count": 3, "by": "operator", "via": "app"},
        {"serial": 4, "signer_count": 1, "by": "operator", "via": "app"},
    ]
    with sqlite3.connect(store.database_path) as connection:
        stored = json.dumps(connection.execute("SELECT * FROM bus_events").fetchall())
    for secretish in ("AAAAGnNr", "sk-ssh-ed25519", FINGERPRINT, "strugglebus-fleet", "SSH SIGNATURE"):
        assert secretish not in stored
    # The fleet and the tool list raise no signers event.
    assert _publish(client, secret, grant, serial=1).status_code == 201
    assert _publish(client, secret, grant, path=TOOLS, serial=1, body=TOOLS_BODY).status_code == 201
    assert len(_security_events(store)) == 2


def test_publishing_signers_needs_the_device_and_its_write_grant(surface) -> None:  # noqa: F811
    client, secret, agents, store = surface
    grant = _grant(client, secret)
    agent_key = _agent_key(agents, "curious-agent")

    assert _publish(client, secret, "wrong-grant", path=SIGNERS).status_code == 401
    assert _publish(client, agent_key, grant, path=SIGNERS).status_code in {401, 403}
    assert client.get(SIGNERS).status_code == 401
    assert client.get("/api/site-documents/signers").status_code == 401
    assert client.get("/api/site-documents/signers", headers=_auth(secret)).status_code in {401, 403}
    assert client.get(SIGNERS, headers=_auth(agent_key)).status_code in {401, 403}
    assert client.get(SIGNERS, headers=_auth(secret)).status_code == 404
    assert _security_events(store) == []


def test_signers_uses_the_existing_routes_capabilities_and_headers(surface) -> None:  # noqa: F811
    from strugglebus import capabilities

    client, secret, _agents, _store = surface
    grant = _grant(client, secret)
    routes = capabilities.ROUTE_CAPABILITIES
    assert routes[("GET", "/api/site-documents/{name}")] == capabilities.AGENT_OPERATIONAL
    assert routes[("GET", "/api/mobile/site-documents/{name}")] == capabilities.MOBILE_READ
    assert routes[("POST", "/api/mobile/site-documents/{name}")] == capabilities.MOBILE_WRITE
    assert not [route for route in routes if "signers" in route[1]]

    _publish(client, secret, grant, serial=1)
    _publish(client, secret, grant, path=SIGNERS, serial=1)
    fleet, signers = (client.get(path, headers=_auth(secret)) for path in (FLEET, SIGNERS))
    ignore = {"content-length", "date", "x-request-id"}
    assert {k: v for k, v in fleet.headers.items() if k not in ignore} == {
        k: v for k, v in signers.headers.items() if k not in ignore
    }


def test_the_signers_kind_line_is_the_only_thing_read() -> None:
    assert signers_kind(SIGNERS_BODY) == "signers"
    assert signers_kind(CANCEL_BODY) == "cancel"
    assert signers_kind(b'serial = 1\r\nkind = "cancel"\r\n') == "cancel"
    for body in (b"", b'kind="cancel"\n', b'kind = "other"\n', b'# kind = "cancel"\n', b'xkind = "signers"\n'):
        assert signers_kind(body) is None
    assert validate_document_name("signers") == "signers"
    assert signature_blocks(_signed_by(4)) == 4
