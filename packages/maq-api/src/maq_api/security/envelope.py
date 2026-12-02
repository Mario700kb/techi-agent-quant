"""Credential envelope: AES-256-GCM with AAD binding (ADR-0015 §9, SECURITY_AND_RISK §4.1).

* A fresh 96-bit nonce per record from ``os.urandom``.
* AAD = ``"techi/v1|" + id + "|" + kind + "|" + owner_type + "|" + owner_id``: ciphertext copied
  to another row, owner or kind does not decrypt (``credential_invalid``).
* Fingerprint = ``HMAC-SHA256(HKDF(KEK, "fingerprint"), plaintext)[:8]`` (hex), so the operator
  can recognise "the same value as before" without seeing it.
* A record whose key version is not loaded → ``credential_key_missing``; any AAD/tag failure →
  ``credential_invalid``. Decryption is never retried with another key.
* ``SecretStore.use()`` decrypts for one use into a ``bytearray`` that is zeroed best-effort.

Schema-free (M4): this module works on ``SealedSecret`` values. The ``credentials`` table and
its repository arrive with migration 0004 (M5).
"""

from __future__ import annotations

import hmac
import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from hashlib import sha256

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from maq_api.security.kek import KeyRing, derive

NONCE_BYTES = 12
KINDS = frozenset(
    {
        "totp_secret",
        "api_key",
        "api_secret",
        "token",
        "password",
        "ai_api_key",
        "mt5_password",
        "mt5_investor_password",
    }  # v03.7.x: an MT5 investor (read-only) password
)
OWNER_TYPES = frozenset({"operator", "trading_connection", "ai_account", "broker_account"})


class CredentialError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code  # credential_key_missing | credential_invalid | invalid_record


@dataclass(frozen=True)
class SealedSecret:
    id: str
    kind: str
    owner_type: str
    owner_id: str
    kek_provider: str
    key_version: int
    nonce: bytes
    ciphertext: bytes
    fingerprint: str

    def __repr__(self) -> str:  # never print ciphertext or nonce
        return (f"SealedSecret(id={self.id!r}, kind={self.kind!r}, owner={self.owner_type}:"
                f"{self.owner_id}, key_version={self.key_version})")  # fmt: skip


def aad(record_id: str, kind: str, owner_type: str, owner_id: str) -> bytes:
    for part in (record_id, kind, owner_type, owner_id):
        if not part or "|" in part:
            raise CredentialError(
                "invalid_record", "AAD fields must be non-empty and contain no '|'"
            )
    return f"techi/v1|{record_id}|{kind}|{owner_type}|{owner_id}".encode()


def fingerprint(ring: KeyRing, version: int, plaintext: bytes | bytearray) -> str:
    key = ring.key(version)
    if key is None:
        raise CredentialError("credential_key_missing", f"key version {version} is not loaded")
    return hmac.new(derive(key, "fingerprint"), bytes(plaintext), sha256).hexdigest()[:16]


class SecretStore:
    def __init__(self, ring: KeyRing) -> None:
        self.ring = ring

    def seal(
        self, plaintext: bytes | bytearray, *, kind: str, owner_type: str, owner_id: str,
        record_id: str | None = None,
    ) -> SealedSecret:  # fmt: skip
        if kind not in KINDS:
            raise CredentialError("invalid_record", f"unknown credential kind {kind!r}")
        if owner_type not in OWNER_TYPES:
            raise CredentialError("invalid_record", f"unknown owner type {owner_type!r}")
        if not plaintext:
            raise CredentialError("invalid_record", "an empty secret is not stored")
        record_id = record_id or str(uuid.uuid4())  # generated before encryption (AAD)
        version = self.ring.current_version
        nonce = os.urandom(NONCE_BYTES)
        ciphertext = AESGCM(bytes(self.ring.current)).encrypt(
            nonce, bytes(plaintext), aad(record_id, kind, owner_type, owner_id)
        )
        return SealedSecret(
            id=record_id, kind=kind, owner_type=owner_type, owner_id=owner_id,
            kek_provider=self.ring.provider, key_version=version, nonce=nonce,
            ciphertext=ciphertext, fingerprint=fingerprint(self.ring, version, plaintext),
        )  # fmt: skip

    def open(self, sealed: SealedSecret) -> bytearray:
        """Decrypt into a new ``bytearray``. Prefer ``use()``, which zeroes it afterwards."""
        if sealed.kek_provider != self.ring.provider:
            raise CredentialError("credential_key_missing", f"provider {sealed.kek_provider!r}")
        key = self.ring.key(sealed.key_version)
        if key is None:
            raise CredentialError(
                "credential_key_missing", f"key version {sealed.key_version} is not available"
            )
        if len(sealed.nonce) != NONCE_BYTES:
            raise CredentialError("credential_invalid", "bad nonce length")
        try:
            plaintext = AESGCM(bytes(key)).decrypt(
                sealed.nonce, sealed.ciphertext,
                aad(sealed.id, sealed.kind, sealed.owner_type, sealed.owner_id),
            )  # fmt: skip
        except InvalidTag as error:
            raise CredentialError("credential_invalid", "decryption or AAD check failed") from error
        return bytearray(plaintext)

    @contextmanager
    def use(self, sealed: SealedSecret) -> Iterator[bytearray]:
        value = self.open(sealed)
        try:
            yield value
        finally:
            for i in range(len(value)):
                value[i] = 0

    def reseal(self, sealed: SealedSecret, target: SecretStore) -> SealedSecret:
        """Re-encrypt under ``target``'s current key (rotation); same id, kind and owner."""
        with self.use(sealed) as value:
            fresh = target.seal(value, kind=sealed.kind, owner_type=sealed.owner_type,
                                owner_id=sealed.owner_id, record_id=sealed.id)  # fmt: skip
        return replace(fresh, id=sealed.id)
