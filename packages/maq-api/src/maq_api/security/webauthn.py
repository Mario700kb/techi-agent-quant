"""WebAuthn (passkeys) verification for operator sign-in (OD-36 A, ADR-0015 amendment "Passkeys").

Server-side checks of a registration (``webauthn.create``) and an assertion (``webauthn.get``):
client data type, challenge, exact origin, no cross-origin; RP ID hash; user present AND user
verified; the credential's COSE public key (ES256, EdDSA or RS256 >= 2048 bit); the assertion
signature over ``authenticatorData || SHA-256(clientDataJSON)``; the signature counter.

Attestation trust is "none": the server asks for no attestation and never relies on an attestation
statement (the registration is bound by the single-use challenge, the exact origin and a fresh
password + TOTP). A statement an authenticator sends anyway is ignored; the public key always comes
from the authenticator data.

Only ``cryptography`` (already a dependency) and a strict CBOR reader for the small subset WebAuthn
uses (definite lengths, integers, byte/text strings, arrays, maps, true/false/null): no new
dependency. Every error is a ``WebAuthnError`` with a stable code; nothing secret is in a message.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Final

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa

ES256: Final = -7
EDDSA: Final = -8
RS256: Final = -257
ALGORITHMS: Final = (ES256, EDDSA, RS256)  # offered in this order (pubKeyCredParams)

FLAG_UP: Final = 0x01  # user present
FLAG_UV: Final = 0x04  # user verified (biometric / device PIN)
FLAG_BE: Final = 0x08  # backup eligible (a synced passkey can be)
FLAG_BS: Final = 0x10  # backed up (synced now)
FLAG_AT: Final = 0x40  # attested credential data present
FLAG_ED: Final = 0x80  # extension data present

CHALLENGE_BYTES: Final = 32
CHALLENGE_TTL_S: Final = 120.0
MAX_PENDING: Final = 256
MAX_CREDENTIAL_ID: Final = 1023
MAX_CBOR_DEPTH: Final = 8
MAX_CLIENT_DATA: Final = 4096
MIN_RSA_BITS: Final = 2048


class WebAuthnError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# ---------------------------------------------------------------------------- base64url
def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def from_b64url(value: Any, *, limit: int = 65536) -> bytes:
    if not isinstance(value, str) or len(value) > limit * 2:
        raise WebAuthnError("malformed")
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (ValueError, TypeError) as error:
        raise WebAuthnError("malformed") from error


# ---------------------------------------------------------------------------- CBOR (subset)
def cbor_decode(data: bytes, offset: int = 0, depth: int = 0) -> tuple[Any, int]:
    """One item from ``data[offset:]`` -> (value, end offset). Refuses anything outside the subset."""
    if depth > MAX_CBOR_DEPTH or offset >= len(data):
        raise WebAuthnError("malformed")
    initial = data[offset]
    major, info = initial >> 5, initial & 0x1F
    offset += 1
    if info < 24:
        argument = info
    elif info in (24, 25, 26, 27):
        size = 1 << (info - 24)
        if offset + size > len(data):
            raise WebAuthnError("malformed")
        argument = int.from_bytes(data[offset : offset + size], "big")
        offset += size
    else:  # 28-30 reserved, 31 indefinite length: never valid in WebAuthn structures
        raise WebAuthnError("malformed")
    if major == 0:
        return argument, offset
    if major == 1:
        return -1 - argument, offset
    if major in (2, 3):
        end = offset + argument
        if end > len(data):
            raise WebAuthnError("malformed")
        raw = data[offset:end]
        if major == 2:
            return bytes(raw), end
        try:
            return raw.decode("utf-8"), end
        except UnicodeDecodeError as error:
            raise WebAuthnError("malformed") from error
    if major == 4:
        if argument > 64:
            raise WebAuthnError("malformed")
        items = []
        for _ in range(argument):
            item, offset = cbor_decode(data, offset, depth + 1)
            items.append(item)
        return items, offset
    if major == 5:
        if argument > 64:
            raise WebAuthnError("malformed")
        mapping: dict[Any, Any] = {}
        for _ in range(argument):
            key, offset = cbor_decode(data, offset, depth + 1)
            if not isinstance(key, int | str) or key in mapping:
                raise WebAuthnError("malformed")
            mapping[key], offset = cbor_decode(data, offset, depth + 1)
        return mapping, offset
    if major == 7 and info in (20, 21, 22):
        return {20: False, 21: True, 22: None}[info], offset
    raise WebAuthnError("malformed")  # tags, floats, undefined


def cbor_loads(data: bytes) -> Any:
    value, end = cbor_decode(data)
    if end != len(data):
        raise WebAuthnError("malformed")
    return value


# ---------------------------------------------------------------------------- COSE keys
def load_cose_key(cose: bytes) -> tuple[int, Any]:
    """-> (COSE algorithm, public key object). Only ES256 / EdDSA (Ed25519) / RS256 >= 2048 bit."""
    key = cbor_loads(cose)
    if not isinstance(key, dict):
        raise WebAuthnError("unsupported_key")
    kty, alg = key.get(1), key.get(3)
    try:
        if kty == 2 and alg == ES256 and key.get(-1) == 1:
            x, y = key.get(-2), key.get(-3)
            if not (isinstance(x, bytes) and isinstance(y, bytes) and len(x) == len(y) == 32):
                raise WebAuthnError("unsupported_key")
            numbers = ec.EllipticCurvePublicNumbers(
                int.from_bytes(x, "big"), int.from_bytes(y, "big"), ec.SECP256R1()
            )
            return ES256, numbers.public_key()
        if kty == 1 and alg == EDDSA and key.get(-1) == 6:
            x = key.get(-2)
            if not (isinstance(x, bytes) and len(x) == 32):
                raise WebAuthnError("unsupported_key")
            return EDDSA, ed25519.Ed25519PublicKey.from_public_bytes(x)
        if kty == 3 and alg == RS256:
            n, e = key.get(-1), key.get(-2)
            if not (isinstance(n, bytes) and isinstance(e, bytes)):
                raise WebAuthnError("unsupported_key")
            public = rsa.RSAPublicNumbers(int.from_bytes(e, "big"), int.from_bytes(n, "big"))
            loaded = public.public_key()
            if loaded.key_size < MIN_RSA_BITS:
                raise WebAuthnError("unsupported_key")
            return RS256, loaded
    except ValueError as error:  # a point not on the curve, a bad modulus
        raise WebAuthnError("unsupported_key") from error
    raise WebAuthnError("unsupported_key")


def verify_signature(cose: bytes, signature: bytes, signed: bytes) -> bool:
    alg, public = load_cose_key(cose)
    try:
        if alg == ES256:
            public.verify(signature, signed, ec.ECDSA(hashes.SHA256()))
        elif alg == EDDSA:
            public.verify(signature, signed)
        else:
            public.verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())
    except (InvalidSignature, ValueError):
        return False
    return True


# ---------------------------------------------------------------------------- authenticator data
@dataclass(frozen=True)
class AuthenticatorData:
    rp_id_hash: bytes
    flags: int
    sign_count: int
    aaguid: bytes | None = None
    credential_id: bytes | None = None
    public_key: bytes | None = None  # raw COSE bytes

    @property
    def user_verified(self) -> bool:
        return bool(self.flags & FLAG_UV)

    @property
    def backup_eligible(self) -> bool:
        return bool(self.flags & FLAG_BE)

    @property
    def backed_up(self) -> bool:
        return bool(self.flags & FLAG_BS)


def parse_authenticator_data(data: bytes) -> AuthenticatorData:
    if len(data) < 37:
        raise WebAuthnError("malformed")
    rp_id_hash, flags = data[:32], data[32]
    sign_count = int.from_bytes(data[33:37], "big")
    offset = 37
    aaguid = credential_id = public_key = None
    if flags & FLAG_AT:
        if len(data) < offset + 18:
            raise WebAuthnError("malformed")
        aaguid = data[offset : offset + 16]
        length = int.from_bytes(data[offset + 16 : offset + 18], "big")
        offset += 18
        if length == 0 or length > MAX_CREDENTIAL_ID or len(data) < offset + length:
            raise WebAuthnError("malformed")
        credential_id = data[offset : offset + length]
        offset += length
        _, end = cbor_decode(data, offset)
        public_key = data[offset:end]
        offset = end
    if flags & FLAG_ED:
        _, offset = cbor_decode(data, offset)  # extensions are read past and ignored
    if offset != len(data):
        raise WebAuthnError("malformed")
    return AuthenticatorData(rp_id_hash, flags, sign_count, aaguid, credential_id, public_key)


# ---------------------------------------------------------------------------- relying party
@dataclass(frozen=True)
class RelyingParty:
    rp_id: str
    origin: str
    name: str = "TECHI Agent Quant"

    @property
    def rp_id_hash(self) -> bytes:
        return hashlib.sha256(self.rp_id.encode("ascii")).digest()

    def _client_data(self, raw: bytes, kind: str, challenge: bytes) -> None:
        if len(raw) > MAX_CLIENT_DATA:
            raise WebAuthnError("malformed")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as error:
            raise WebAuthnError("malformed") from error
        if not isinstance(data, dict) or data.get("type") != kind:
            raise WebAuthnError("wrong_type")
        received = data.get("challenge")
        if not isinstance(received, str) or not hmac.compare_digest(received, b64url(challenge)):
            raise WebAuthnError("challenge_mismatch")
        if data.get("origin") != self.origin:
            raise WebAuthnError("origin_mismatch")
        if data.get("crossOrigin") is True or "topOrigin" in data:
            raise WebAuthnError("cross_origin")

    def _authenticator(self, raw: bytes) -> AuthenticatorData:
        parsed = parse_authenticator_data(raw)
        if not hmac.compare_digest(parsed.rp_id_hash, self.rp_id_hash):
            raise WebAuthnError("rp_id_mismatch")
        if not parsed.flags & FLAG_UP:
            raise WebAuthnError("user_not_present")
        if not parsed.flags & FLAG_UV:
            raise WebAuthnError("user_not_verified")
        return parsed

    def verify_registration(self, credential: Any, challenge: bytes) -> AuthenticatorData:
        """A ``PublicKeyCredential`` (JSON, base64url fields) from ``navigator.credentials.create``."""
        response = _response(credential)
        self._client_data(from_b64url(response.get("clientDataJSON")), "webauthn.create", challenge)
        attestation = cbor_loads(from_b64url(response.get("attestationObject")))
        if not isinstance(attestation, dict) or not isinstance(attestation.get("authData"), bytes):
            raise WebAuthnError("malformed")
        if not isinstance(attestation.get("fmt"), str):
            raise WebAuthnError("malformed")
        parsed = self._authenticator(attestation["authData"])
        if parsed.credential_id is None or parsed.public_key is None:
            raise WebAuthnError("malformed")
        if from_b64url(credential.get("rawId"), limit=MAX_CREDENTIAL_ID) != parsed.credential_id:
            raise WebAuthnError("credential_mismatch")
        load_cose_key(parsed.public_key)  # supported algorithm and a valid key, or refused
        return parsed

    def verify_assertion(self, credential: Any, challenge: bytes, public_key: bytes,
                         user_handle: bytes) -> AuthenticatorData:  # fmt: skip
        """A ``PublicKeyCredential`` from ``navigator.credentials.get`` for a stored credential."""
        response = _response(credential)
        client_data = from_b64url(response.get("clientDataJSON"))
        self._client_data(client_data, "webauthn.get", challenge)
        authenticator_raw = from_b64url(response.get("authenticatorData"))
        parsed = self._authenticator(authenticator_raw)
        handle = response.get("userHandle")
        # A discoverable credential always returns its user handle; it must name the owner.
        if not handle or not hmac.compare_digest(from_b64url(handle, limit=64), user_handle):
            raise WebAuthnError("credential_mismatch")
        signed = authenticator_raw + hashlib.sha256(client_data).digest()
        if not verify_signature(public_key, from_b64url(response.get("signature")), signed):
            raise WebAuthnError("bad_signature")
        return parsed


def _response(credential: Any) -> dict[str, Any]:
    if not isinstance(credential, dict) or credential.get("type") != "public-key":
        raise WebAuthnError("malformed")
    response = credential.get("response")
    if not isinstance(response, dict):
        raise WebAuthnError("malformed")
    return response


def counter_ok(stored: int, received: int) -> bool:
    """WebAuthn §6.1.1: a counter that does not grow (unless both are 0) signals a cloned key.

    Synced passkeys (iCloud Keychain, Google Password Manager) always report 0: accepted.
    """
    if stored == 0 and received == 0:
        return True
    return received > stored


# ---------------------------------------------------------------------------- challenges
@dataclass
class _Pending:
    kind: str
    binding: str
    challenge: bytes
    expires: float
    data: dict[str, Any] = field(default_factory=dict)


class ChallengeStore:
    """Single-use, short-lived challenges in process memory (``serve`` runs one worker).

    Each challenge is bound to a ceremony kind and to ``binding`` (the session for a registration,
    a random browser handle cookie for a sign-in). ``take`` removes it whatever the outcome, so a
    replayed response always meets a missing challenge.
    """

    def __init__(self, *, ttl: float = CHALLENGE_TTL_S, clock: Any = time.monotonic,
                 limit: int = MAX_PENDING) -> None:  # fmt: skip
        self._ttl, self._clock, self._limit = ttl, clock, limit
        self._items: dict[str, _Pending] = {}
        self._lock = threading.Lock()

    def issue(self, kind: str, binding: str, **data: Any) -> tuple[str, bytes]:
        handle, challenge = secrets.token_urlsafe(24), secrets.token_bytes(CHALLENGE_BYTES)
        with self._lock:
            now = self._clock()
            for key in [k for k, v in self._items.items() if v.expires <= now]:
                del self._items[key]
            while len(self._items) >= self._limit:  # bounded: the oldest pending one goes
                del self._items[next(iter(self._items))]
            self._items[handle] = _Pending(kind, binding, challenge, now + self._ttl, data)
        return handle, challenge

    def take(self, kind: str, handle: str | None, binding: str) -> _Pending | None:
        if not handle:
            return None
        with self._lock:
            item = self._items.pop(handle, None)
        if item is None or item.kind != kind or self._clock() >= item.expires:
            return None
        if not hmac.compare_digest(item.binding, binding):
            return None
        return item

    def __len__(self) -> int:
        return len(self._items)
