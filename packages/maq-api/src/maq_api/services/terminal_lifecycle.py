"""v03.7.1: a narrowly scoped, authenticated lifecycle request for further MT5 terminals (recover a stopped terminal).

The api has NO Docker socket and runs no host command. It writes ONE request file per terminal into a dedicated
directory of its own state volume. The host service ``deploy/host/techi-terminal-lifecycle`` (root, systemd path
unit) decides alone:
- the terminal is on the host's own allowlist, which maps it to one compose service;
- the action is ``restart`` (the only action);
- the file is a small regular file owned by the api user, not a symlink;
- the rate limits hold.

It then runs one FIXED command (``docker compose ... up -d --no-deps --no-build --pull never --force-recreate
<service>``). Nothing from the request is ever interpolated into it. The result is written back as
``<terminal>.result``.

Primary is never on the allowlist: its lifecycle stays manual. A restart changes no account, credential, lock or
permission.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from maq_api.services.ai_accounts import ConfigError

ACTION: Final = "restart"
BOOTSTRAP: Final = (
    "bootstrap"  # one-time first login through MT5's start config (never through IPC)
)
API_MIN_INTERVAL: Final = timedelta(minutes=5)  # the host enforces its own limits as well
NONCE: Final = re.compile(r"^[0-9a-f]{32}$")
MAX_FILE: Final = 4096


class TerminalLifecycle:
    def __init__(self, directory: str | None, terminals: tuple[str, ...], clock: Any = None,
                 public_key: str | None = None) -> None:  # fmt: skip
        self.directory = Path(directory) if directory else None
        self.public_key = Path(public_key) if public_key else None
        self.terminals = frozenset(t for t in terminals if t and t != "primary")
        self._clock = clock

    def _now(self) -> datetime:
        now: datetime = self._clock() if self._clock is not None else datetime.now(UTC)
        return now

    def available(self, terminal_id: str) -> bool:
        return self.directory is not None and terminal_id in self.terminals

    def _read(self, path: Path) -> dict[str, Any] | None:
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except OSError:
            return None
        try:
            data = os.read(fd, MAX_FILE + 1)
        finally:
            os.close(fd)
        if len(data) > MAX_FILE:
            return None
        try:
            value = json.loads(data)
        except ValueError:
            return None
        return value if isinstance(value, dict) else None

    def status(self, terminal_id: str) -> dict[str, Any]:
        if not self.available(terminal_id):
            return {
                "available": False,
                "reason": "no host lifecycle service is configured for this terminal",
            }
        assert self.directory is not None
        restart = self._read(self.directory / f"{terminal_id}.request")
        first_login = (
            None if restart is not None else self._read(self.directory / f"{terminal_id}.bootstrap")
        )
        request = restart or first_login
        result = self._read(self.directory / f"{terminal_id}.result")
        allowed = {"nonce", "status", "detail", "at", "action"}
        clean = {k: str(v)[:300] for k, v in (result or {}).items() if k in allowed}
        return {"available": True, "pending": request is not None,
                "pending_action": None if request is None else (ACTION if restart is not None else BOOTSTRAP),
                "pending_since": (request or {}).get("requested_at"), "last_result": clean or None}  # fmt: skip

    def request(self, terminal_id: str, actor: str | None) -> dict[str, Any]:
        if terminal_id == "primary":
            raise ConfigError(409, "primary_lifecycle_manual", "primary's lifecycle is a host administration task",
                              "terminal")  # fmt: skip
        if not self.available(terminal_id):
            raise ConfigError(409, "lifecycle_unavailable", "no host lifecycle service is configured for this "
                              "terminal", "terminal")  # fmt: skip
        assert self.directory is not None
        now = self._now()
        state = self.status(terminal_id)
        if state["pending"]:
            raise ConfigError(409, "lifecycle_pending", "a restart request is already waiting for the host",
                              "terminal")  # fmt: skip
        last = (state.get("last_result") or {}).get("at")
        try:
            if last and now - datetime.fromisoformat(last) < API_MIN_INTERVAL:
                raise ConfigError(429, "lifecycle_rate_limited", f"one restart per {API_MIN_INTERVAL} per terminal",
                                  "terminal")  # fmt: skip
        except ValueError:
            pass
        nonce = uuid.uuid4().hex
        body = {"terminal_id": terminal_id, "action": ACTION, "nonce": nonce, "requested_at": now.isoformat(),
                "requested_by": actor}  # fmt: skip
        self.directory.mkdir(mode=0o750, parents=True, exist_ok=True)
        tmp = self.directory / f".{terminal_id}.{nonce}.tmp"
        fd = os.open(
            tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o640
        )
        try:
            os.write(fd, json.dumps(body).encode())
        finally:
            os.close(fd)
        os.replace(tmp, self.directory / f"{terminal_id}.request")
        return {"terminal_id": terminal_id, "action": ACTION, "nonce": nonce, "status": "requested"}

    def bootstrap(
        self, terminal_id: str, actor: str | None, *, login: int, server: str, password: bytes
    ) -> dict[str, Any]:
        """Ask the host for a one-time first login of this terminal (its bound account), encrypted end to end.

        The credential is sealed with the host's RSA-OAEP (SHA-256) public key before it touches the disk; only the
        host service holds the private key. The request file never contains a readable password."""
        if terminal_id == "primary":
            raise ConfigError(409, "primary_lifecycle_manual", "primary's lifecycle is a host administration task",
                              "terminal")  # fmt: skip
        if not self.available(terminal_id) or self.public_key is None:
            raise ConfigError(409, "lifecycle_unavailable", "no host bootstrap service is configured for this "
                              "terminal", "terminal")  # fmt: skip
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding, rsa

        key = serialization.load_pem_public_key(self.public_key.read_bytes())
        if not isinstance(key, rsa.RSAPublicKey) or key.key_size < 3072:
            raise ConfigError(
                503, "lifecycle_key_invalid", "the host key must be RSA >= 3072 bits", "terminal"
            )
        assert self.directory is not None
        if (
            self.status(terminal_id)["pending"]
            or (self.directory / f"{terminal_id}.bootstrap").exists()
        ):
            raise ConfigError(
                409, "lifecycle_pending", "a request is already waiting for the host", "terminal"
            )
        nonce = uuid.uuid4().hex
        secret = bytearray(json.dumps({"nonce": nonce, "login": int(login), "server": server,
                                       "password": password.decode()}).encode())  # fmt: skip
        if len(secret) > 318:  # RSA-3072 OAEP-SHA256 limit
            raise ConfigError(
                422,
                "credential_too_long",
                "the credential does not fit the host envelope",
                "password",
            )
        try:
            sealed = key.encrypt(bytes(secret), padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),
                                                             algorithm=hashes.SHA256(), label=None))  # fmt: skip
        finally:
            for i in range(len(secret)):
                secret[i] = 0
        import base64

        body = {"terminal_id": terminal_id, "action": BOOTSTRAP, "nonce": nonce, "requested_at": self._now().isoformat(),
                "requested_by": actor, "sealed": base64.b64encode(sealed).decode()}  # fmt: skip
        self.directory.mkdir(mode=0o750, parents=True, exist_ok=True)
        tmp = self.directory / f".{terminal_id}.{nonce}.tmp"
        fd = os.open(
            tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600
        )
        try:
            os.write(fd, json.dumps(body).encode())
        finally:
            os.close(fd)
        os.replace(tmp, self.directory / f"{terminal_id}.bootstrap")
        return {
            "terminal_id": terminal_id,
            "action": BOOTSTRAP,
            "nonce": nonce,
            "status": "requested",
        }


# --------------------------------------------------------------------------- v03.7.3 connection phases
#: A host action newer than this still counts as an attempt in progress (a fresh terminal needs minutes to answer).
SETTLE: Final = timedelta(minutes=12)
#: Phases during which another connect, first login or restart would conflict with the running attempt.
IN_PROGRESS: Final = frozenset({"starting_terminal", "authenticating", "broker_authorized", "ipc_initializing",
                                "gateway_connecting", "waiting_for_heartbeat"})  # fmt: skip


def _parse(value: Any) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)


def connection_phase(*, bound: bool, identity: dict[str, Any] | None, monitor: dict[str, Any] | None,
                     lifecycle: dict[str, Any] | None, now: datetime) -> dict[str, Any]:  # fmt: skip
    """One distinct phase of a terminal's connection, from what the api observes itself (never a guess):

    starting_terminal, authenticating (host request pending), broker_authorized (the host's first login was authorized,
    the gateway does not answer yet), ipc_initializing (the gateway answers, the terminal is not logged in yet),
    gateway_connecting, waiting_for_heartbeat (an account is read but not yet verified), connected (identity verified
    AND a fresh heartbeat; the only phase shown as connected), failed (sanitized reason), not_connected."""
    from maq_api.redaction import mask_account_numbers

    ident, mon, life = identity or {}, monitor or {}, lifecycle or {}
    status, state = ident.get("status"), mon.get("state")
    result = life.get("last_result") or {}
    at = _parse(result.get("at"))
    recent = at is not None and timedelta(0) <= now - at < SETTLE

    def phase(name: str, detail: Any = None) -> dict[str, Any]:
        text = None if detail in (None, "") else mask_account_numbers(str(detail))[:200]
        return {"phase": name, "detail": text, "in_progress": name in IN_PROGRESS,
                "since": result.get("at") if name in ("broker_authorized", "failed") else None}  # fmt: skip

    if status == "verified":
        return phase("connected")
    if life.get("pending"):
        if life.get("pending_action") == BOOTSTRAP:
            return phase("authenticating", "the host is performing the first login")
        return phase("starting_terminal", "the host is recreating the terminal")
    if not bound:
        return phase("not_connected", "no account is bound to this terminal")
    if status in ("mismatch", "rejected"):
        return phase("failed", ident.get("detail") or "the terminal reports another account")
    if recent and result.get("status") not in (None, "authorized", "done"):
        return phase("failed", result.get("detail") or result.get("status"))
    if state in ("connected", "stale"):
        return phase(
            "waiting_for_heartbeat",
            "the gateway reads an account; its identity is not verified yet",
        )
    if mon.get("gateway_reachable"):
        if recent or state == "disconnected":
            return phase(
                "ipc_initializing", "the gateway answers; the terminal is not logged in yet"
            )
    elif recent:
        if result.get("status") == "authorized":
            return phase(
                "broker_authorized",
                "the broker authorized the login; the terminal and its gateway start",
            )
        return phase(
            "gateway_connecting", mon.get("detail") or "waiting for the terminal's gateway"
        )
    return phase("not_connected", mon.get("detail") or ident.get("detail"))


def primary_phase(*, active: dict[str, Any] | None, monitor: dict[str, Any] | None, transition: str | None,
                  now: datetime) -> tuple[dict[str, Any], dict[str, str]]:  # fmt: skip
    """Primary is managed by ACTIVATION (the active DEMO account), not by a 0021 binding: its phase and the
    activation check compare the active account with the identity its monitor observes (never inferred)."""
    mon = monitor or {}
    ident = mon.get("identity") or {}

    def phase(name: str, detail: str | None = None) -> dict[str, Any]:
        return {"phase": name, "detail": detail, "in_progress": name in IN_PROGRESS, "since": None}

    if transition in ("activating", "reconciling", "verifying", "rolling_back"):
        return phase("authenticating", "the account switch is running"), {
            "status": "unobserved",
            "detail": "account switch in progress",
        }
    if active is None:
        return phase("not_connected", "no account is active on primary"), {
            "status": "unobserved",
            "detail": "no active account",
        }
    if transition == "degraded":
        return phase("failed", "the account state is degraded: no DEMO account verified"), {
            "status": "mismatch",
            "detail": "degraded",
        }
    if mon.get("state") != "connected" or not ident:
        return phase(
            "gateway_connecting" if mon.get("state") == "unavailable" else "not_connected",
            mon.get("detail") or "the gateway reports no account",
        ), {"status": "unobserved", "detail": "no live identity"}
    same = ident.get("server") == active.get("server") and ident.get("login_masked") == active.get(
        "login_masked"
    )
    if not same:
        return phase("failed", "the terminal reports another account than the active one"), {
            "status": "mismatch",
            "detail": "the terminal reports another account",
        }
    age = mon.get("heartbeat_age_seconds")
    limit = mon.get("heartbeat_max_age_seconds") or 60
    if age is None or age > limit:
        return phase("waiting_for_heartbeat", "the heartbeat is missing or too old"), {
            "status": "stale",
            "detail": "stale heartbeat",
        }
    return phase("connected"), {"status": "verified", "detail": "the active account, observed live"}
