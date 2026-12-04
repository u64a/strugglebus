"""A security key's signatures, made in software, for the tests (twb-dev 33889; u64-security 33891).

`ssh-keygen -Y verify` accepts an sk-ssh-ed25519 signature whatever its authenticator flags, even 0x00 (no touch, no
PIN), so every verifier here checks the flags itself. To prove that, the tests need genuine security-key signatures
with chosen flags, which a real YubiKey can't be told to make. This makes them exactly as ssh-ed25519-sk.c verifies
them: an Ed25519 signature over sha256(application) || flags || counter || sha256(SSHSIG's signed data).

Pure Python (RFC 8032's reference arithmetic), so the tests need nothing beyond the standard library. Test use only:
slow, and not constant-time.
"""
from __future__ import annotations

import base64
import hashlib

SK_ED25519 = "sk-ssh-ed25519@openssh.com"
APPLICATION = b"ssh:"

# --- Ed25519 (RFC 8032, section 5.1) ------------------------------------------------------------------------------
_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _xrecover(y: int) -> int:
    xx = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P)
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P:
        x = x * _I % _P
    return _P - x if x % 2 else x


_BY = 4 * pow(5, _P - 2, _P) % _P
_BX = _xrecover(_BY)
_B = (_BX, _BY, 1, _BX * _BY % _P)


def _add(p1, p2):
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a, b = (y1 - x1) * (y2 - x2) % _P, (y1 + x1) * (y2 + x2) % _P
    c, d = t1 * 2 * _D * t2 % _P, z1 * 2 * z2 % _P
    e, f, g, h = b - a, d - c, d + c, b + a
    return e * f % _P, g * h % _P, f * g % _P, e * h % _P


def _mul(s: int, point):
    q = (0, 1, 1, 0)
    while s:
        if s & 1:
            q = _add(q, point)
        point, s = _add(point, point), s >> 1
    return q


def _encode(point) -> bytes:
    x, y, z, _ = point
    zi = pow(z, _P - 2, _P)
    x, y = x * zi % _P, y * zi % _P
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def _h(m: bytes) -> int:
    return int.from_bytes(hashlib.sha512(m).digest(), "little")


# --- SSH wire format ------------------------------------------------------------------------------------------------
def _s(b: bytes) -> bytes:
    return len(b).to_bytes(4, "big") + b


def _armour(blob: bytes) -> bytes:
    b64 = base64.b64encode(blob).decode("ascii")
    body = "\n".join(b64[i:i + 70] for i in range(0, len(b64), 70))
    return f"-----BEGIN SSH SIGNATURE-----\n{body}\n-----END SSH SIGNATURE-----\n".encode("ascii")


class SkKey:
    """A software sk-ssh-ed25519 key from a seed (any bytes; the same seed gives the same key)."""

    def __init__(self, seed: bytes):
        h = hashlib.sha512(hashlib.sha256(seed).digest()).digest()
        a = int.from_bytes(h[:32], "little")
        self._a = (a & ((1 << 254) - 8)) | (1 << 254)
        self._prefix = h[32:]
        self.public = _encode(_mul(self._a, _B))

    def _ed25519(self, m: bytes) -> bytes:
        r = _h(self._prefix + m) % _L
        big_r = _encode(_mul(r, _B))
        k = _h(big_r + self.public + m) % _L
        return big_r + ((r + k * self._a) % _L).to_bytes(32, "little")

    @property
    def blob(self) -> bytes:
        return _s(SK_ED25519.encode("ascii")) + _s(self.public) + _s(APPLICATION)

    def openssh(self) -> str:
        """Its public half as a .pub file shows it: type, then base64."""
        return f"{SK_ED25519} {base64.b64encode(self.blob).decode('ascii')}"

    def signer_line(self, principal: str, namespaces: str) -> str:
        """Its allowed_signers line."""
        return f'{principal} namespaces="{namespaces}" {SK_ED25519} {base64.b64encode(self.blob).decode("ascii")}'

    def sign(self, data: bytes, namespace: str, flags: int = 0x05, counter: int = 1) -> bytes:
        """An armoured SSHSIG over data, as `ssh-keygen -Y sign` with this key would write it, carrying these
        authenticator flags (0x01 touch, 0x04 PIN)."""
        signed = b"SSHSIG" + _s(namespace.encode("ascii")) + _s(b"") + _s(b"sha512") + _s(hashlib.sha512(data).digest())
        message = (hashlib.sha256(APPLICATION).digest() + bytes([flags]) + counter.to_bytes(4, "big")
                   + hashlib.sha256(signed).digest())
        sig = _s(SK_ED25519.encode("ascii")) + _s(self._ed25519(message)) + bytes([flags]) + counter.to_bytes(4, "big")
        return _armour(b"SSHSIG" + (1).to_bytes(4, "big") + _s(self.blob) + _s(namespace.encode("ascii")) + _s(b"")
                       + _s(b"sha512") + _s(sig))
