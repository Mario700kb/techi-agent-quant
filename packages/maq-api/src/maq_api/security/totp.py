"""RFC 6238 TOTP with the standard library (ADR-0015 §2; T-AUTH-17).

SHA-1, 6 digits, 30-second step, ±1 step accepted. A code is accepted only for a time step
strictly greater than the last accepted one (``operators.totp_last_step``): a replay of the
same code — or of any earlier code — is refused. SHA-1 is the RFC default and what
authenticator apps expect (accepted risk, ADR-0015 Consequences).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote, urlencode

STEP_SECONDS = 30
DIGITS = 6
WINDOW = 1
SECRET_BYTES = 20
ISSUER = "TECHI Agent Quant"


def new_secret() -> bytes:
    return secrets.token_bytes(SECRET_BYTES)


def b32(secret: bytes | bytearray) -> str:
    return base64.b32encode(bytes(secret)).decode().rstrip("=")


def code_at(secret: bytes | bytearray, step: int, digits: int = DIGITS) -> str:
    mac = hmac.new(bytes(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    value = struct.unpack(">I", mac[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**digits).zfill(digits)


def current_step(now: float | None = None) -> int:
    return int((time.time() if now is None else now) // STEP_SECONDS)


def verify(secret: bytes | bytearray, code: str, *, last_step: int | None,
           now: float | None = None) -> int | None:  # fmt: skip
    """The accepted time step, or None. Constant-time comparison per candidate step."""
    code = code.strip().replace(" ", "")
    if len(code) != DIGITS or not code.isdigit():
        return None
    step = current_step(now)
    accepted: int | None = None
    for candidate in range(step - WINDOW, step + WINDOW + 1):
        if hmac.compare_digest(code_at(secret, candidate), code) and accepted is None:
            accepted = candidate
    if accepted is None or (last_step is not None and accepted <= last_step):
        return None
    return accepted


def provisioning_uri(secret: bytes | bytearray, username: str) -> str:
    label = quote(f"{ISSUER}:{username}")
    query = urlencode({"secret": b32(secret), "issuer": ISSUER, "algorithm": "SHA1",
                       "digits": DIGITS, "period": STEP_SECONDS})  # fmt: skip
    return f"otpauth://totp/{label}?{query}"
