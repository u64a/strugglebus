"""A store for a site's signed documents. The bus keeps and returns them; it never reads them.

Hosts verify a document against keys an administrator pinned on each host, and
refuse a serial that goes backwards. So a compromised bus can withhold a
document, but cannot forge one or roll one back.
"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Callable
from datetime import datetime

from strugglebus.bus_events import bus_event
from strugglebus.errors import ConfigurationError
from strugglebus.models import LifecycleActor
from strugglebus.store import SQLiteStore, _audit_text, utc_now
from strugglebus.store._site_documents import SiteDocument

#: The documents a site may publish: the fleet, the tools its hosts install
#: (`worker-host/docs/host-tools.md`), and the site's signers (B-121 phase 3,
#: including its `kind = "cancel"` documents). Each is stored and served the same way.
DOCUMENT_NAMES = frozenset({"fleet", "tools", "signers"})
MAX_DOCUMENT_BYTES = 64 * 1024
MAX_SIGNATURE_CHARACTERS = 4096
#: SSHSIG blocks a document's signature may hold. A signers document may be signed
#: by several humans' keys, back to back; one hardware-key block is about 375
#: characters, so four fit in MAX_SIGNATURE_CHARACTERS.
MAX_SIGNATURE_BLOCKS = {"signers": 4}
MAX_SERIAL = 2**53 - 1
_BLOCK = r"-----BEGIN SSH SIGNATURE-----\n[A-Za-z0-9+/=\n]+\n-----END SSH SIGNATURE-----"
_SIGNATURE = re.compile(rf"\A{_BLOCK}\n?\Z")
#: Several blocks, with nothing but whitespace between or around them, as the hosts read them.
_SIGNATURES = re.compile(rf"\A[ \t\r\n]*(?:{_BLOCK}[ \t\r\n]*)+\Z")
_BLOCK_START = "-----BEGIN SSH SIGNATURE-----"
#: The one line of a signers document the bus looks at, for its event only.
_SIGNERS_KIND = re.compile(rb'^kind = "(signers|cancel)"\r?$', re.MULTILINE)
#: An OpenSSH key fingerprint, as `ssh-keygen -l` prints it. Recorded for the
#: audit trail only: the bus does not check that it matches the signature.
_FINGERPRINT = re.compile(r"\ASHA256:[A-Za-z0-9+/]{43}\Z")


def validate_document_name(name: str) -> str:
    if name not in DOCUMENT_NAMES:
        raise ConfigurationError("unknown site document")
    return name


def decode_document(encoded: str) -> bytes:
    """The exact bytes that were signed, from their base64 form."""

    try:
        body = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise ConfigurationError("the document is not valid base64") from None
    if not 1 <= len(body) <= MAX_DOCUMENT_BYTES:
        raise ConfigurationError(
            f"a document is 1 to {MAX_DOCUMENT_BYTES} bytes"
        )
    return body


def _validate_signature(signature: str, name: str) -> str:
    normalized = signature.replace("\r\n", "\n") if isinstance(signature, str) else ""
    if (
        len(normalized) > MAX_SIGNATURE_CHARACTERS
        or (_SIGNATURES if name in MAX_SIGNATURE_BLOCKS else _SIGNATURE).fullmatch(normalized) is None
    ):
        raise ConfigurationError("the signature is not an armored SSH signature")
    most = MAX_SIGNATURE_BLOCKS.get(name, 1)
    if signature_blocks(normalized) > most:
        raise ConfigurationError(f"a {name} signature holds at most {most} SSH signature blocks")
    return normalized


def signature_blocks(signature: str) -> int:
    """How many armored SSHSIG blocks a stored signature holds. None is checked here."""
    return signature.count(_BLOCK_START)


def signers_kind(body: bytes) -> str | None:
    """
    A signers document's kind, `signers` or `cancel`, for its event only: the first line
    that is exactly `kind = "signers"` or `kind = "cancel"`. The bus parses nothing else
    and refuses nothing on it; each host verifies the document itself.
    """
    found = _SIGNERS_KIND.search(body)
    return None if found is None else found.group(1).decode("ascii")


def _validate_fingerprint(fingerprint: str) -> str:
    if fingerprint and _FINGERPRINT.fullmatch(fingerprint) is None:
        raise ConfigurationError("the signer fingerprint is not an SSH SHA256 fingerprint")
    return fingerprint


def _validate_serial(serial: int) -> int:
    if type(serial) is not int or not 1 <= serial <= MAX_SERIAL:
        raise ConfigurationError("a document serial is a whole number from 1")
    return serial


class SiteDocumentService:
    def __init__(
        self, store: SQLiteStore, *, clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.store = store
        self._clock = clock

    def publish(
        self,
        *,
        name: str,
        serial: int,
        body: bytes,
        signature: str,
        signer_fingerprint: str,
        reason: str,
        actor: LifecycleActor,
        by: str | None = None,
    ) -> SiteDocument:
        """
        Stores a document. A signers document is also recorded as `signers-published`,
        in the same transaction, by the human `by` via the App.
        """
        name = validate_document_name(name)
        serial = _validate_serial(serial)
        signature = _validate_signature(signature, name)
        event = None
        if name == "signers":
            event = bus_event(
                "security", "signers-published", "signers", serial=serial,
                kind=signers_kind(body), signer_count=signature_blocks(signature),
                by=by, via="app",
            )
        return self.store.store_site_document(
            name=name,
            serial=serial,
            body=body,
            signature=signature,
            signer_fingerprint=_validate_fingerprint(signer_fingerprint),
            reason=_audit_text(reason),
            actor=actor,
            stored_at=self._clock(),
            event=event,
        )

    def read(self, name: str) -> SiteDocument | None:
        return self.store.get_site_document(validate_document_name(name))
