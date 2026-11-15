"""Passphrase-wrapped KEK recovery files (ADR-0015 §10, CLOUD_SECURITY §4.3; T-KEK-04).

scrypt (N=2^17, r=8, p=1) derives a 256-bit wrapping key from the passphrase; AES-256-GCM
wraps the 32-byte KEK with AAD binding the format, version and key id. A wrong passphrase or
a modified file fails the GCM tag check. The file is JSON (base64 fields) and contains no
plaintext key. The operator stores it offline, separate from the database backups.
"""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

FORMAT = "techi-kek-recovery/v1"
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**17, 8, 1
MIN_PASSPHRASE = 16


class RecoveryError(ValueError):
    pass


@dataclass(frozen=True)
class RecoveredKey:
    key_version: int
    key_id: str
    key: bytearray


def _aad(version: int, key_id: str) -> bytes:
    return f"{FORMAT}|{version}|{key_id}".encode()


def _kdf(passphrase: str, salt: bytes, n: int = SCRYPT_N) -> bytes:
    return Scrypt(salt=salt, length=32, n=n, r=SCRYPT_R, p=SCRYPT_P).derive(passphrase.encode())


def check_passphrase(passphrase: str) -> None:
    if len(passphrase) < MIN_PASSPHRASE:
        raise RecoveryError(f"the passphrase must have at least {MIN_PASSPHRASE} characters")


def wrap(key: bytes | bytearray, version: int, key_id: str, passphrase: str, *,
         n: int | None = None) -> dict[str, Any]:  # fmt: skip
    n = SCRYPT_N if n is None else n
    check_passphrase(passphrase)
    if len(key) != 32:
        raise RecoveryError("the KEK must be 32 bytes")
    salt, nonce = os.urandom(16), os.urandom(12)
    ciphertext = AESGCM(_kdf(passphrase, salt, n)).encrypt(nonce, bytes(key), _aad(version, key_id))
    b64 = base64.b64encode
    return {
        "format": FORMAT, "key_version": version, "key_id": key_id,
        "kdf": {"name": "scrypt", "n": n, "r": SCRYPT_R, "p": SCRYPT_P,
                "salt": b64(salt).decode()},
        "cipher": "AES-256-GCM", "nonce": b64(nonce).decode(),
        "ciphertext": b64(ciphertext).decode(),
    }  # fmt: skip


def unwrap(
    document: dict[str, Any], passphrase: str, *, allow_weak_kdf: bool = False
) -> RecoveredKey:
    try:
        if document["format"] != FORMAT or document["cipher"] != "AES-256-GCM":
            raise RecoveryError("unknown recovery file format")
        kdf = document["kdf"]
        n = int(kdf["n"])
        if kdf["name"] != "scrypt" or int(kdf["r"]) != SCRYPT_R or int(kdf["p"]) != SCRYPT_P:
            raise RecoveryError("unsupported KDF parameters")
        if n != SCRYPT_N and not allow_weak_kdf:
            raise RecoveryError("unsupported scrypt cost")
        salt = base64.b64decode(kdf["salt"], validate=True)
        nonce = base64.b64decode(document["nonce"], validate=True)
        ciphertext = base64.b64decode(document["ciphertext"], validate=True)
        version, key_id = int(document["key_version"]), str(document["key_id"])
    except (KeyError, TypeError, ValueError) as error:
        if isinstance(error, RecoveryError):
            raise
        raise RecoveryError("malformed recovery file") from error
    try:
        key = AESGCM(_kdf(passphrase, salt, n)).decrypt(nonce, ciphertext, _aad(version, key_id))
    except InvalidTag as error:
        raise RecoveryError("wrong passphrase or modified recovery file") from error
    return RecoveredKey(version, key_id, bytearray(key))


def dumps(document: dict[str, Any]) -> str:
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def loads(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except ValueError as error:
        raise RecoveryError("the recovery file is not JSON") from error
    if not isinstance(data, dict):
        raise RecoveryError("malformed recovery file")
    return data
