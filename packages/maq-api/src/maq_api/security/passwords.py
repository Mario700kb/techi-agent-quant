"""Argon2id password and recovery-code hashing (ADR-0015 §1-2; argon2-cffi, D-45 P3).

* Passwords: Argon2id with the library's current defaults; rehashed at login when the
  parameters change.
* Unknown usernames are verified against a dummy hash so timing does not reveal existence.
* Recovery codes: 10 single-use codes, each 50 bits (10 base32 characters, shown as
  ``XXXXX-XXXXX``), Argon2id-hashed and shown once.
"""

from __future__ import annotations

import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 256
RECOVERY_CODES = 10
_B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"

_hasher = PasswordHasher()  # Argon2id
_dummy: str | None = None


def set_hasher(hasher: PasswordHasher) -> None:
    """Tests use cheaper parameters; production keeps the library defaults."""
    global _hasher, _dummy
    _hasher, _dummy = hasher, None


def hash_secret(value: str) -> str:
    return _hasher.hash(value)


def verify_secret(stored: str | None, value: str) -> bool:
    """Constant-work verification; an absent hash is checked against a dummy hash."""
    global _dummy
    if stored is None:
        if _dummy is None:
            _dummy = _hasher.hash(secrets.token_urlsafe(16))
        stored, value = _dummy, value + "\0never"
    try:
        return bool(_hasher.verify(stored, value))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(stored: str) -> bool:
    try:
        return bool(_hasher.check_needs_rehash(stored))
    except InvalidHashError:
        return True


def check_password_policy(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"the password must have at least {MIN_PASSWORD_LENGTH} characters")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError("the password is too long")


def new_recovery_code() -> str:
    raw = "".join(secrets.choice(_B32) for _ in range(10))  # 10 x 5 bits = 50 bits
    return f"{raw[:5]}-{raw[5:]}"


def normalize_recovery_code(value: str) -> str:
    cleaned = value.strip().upper().replace(" ", "").replace("-", "")
    return f"{cleaned[:5]}-{cleaned[5:]}" if len(cleaned) == 10 else cleaned
