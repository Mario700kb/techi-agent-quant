"""OD-36 A: passkey (WebAuthn) sign-in, registration and revocation, against a software authenticator.

The authenticator below is synthetic (an EC P-256 or Ed25519 key in memory): it builds
``clientDataJSON``, ``authenticatorData`` and the attestation object exactly as a browser and an
authenticator do, so every server-side check runs on real bytes. No real device is involved.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import ConfigAuditEvent as AuditEvent
from maq_api.db.models import Operator, OperatorPasskey
from maq_api.security import webauthn
from maq_api.security.auth import LOCK_THRESHOLD, MAX_PASSKEYS
from maq_api.security.webauthn import b64url
from tests.auth_support import (
    LOOPBACK_CLIENT,
    PASSWORD,
    TEST_BASE_URL,
    TEST_ORIGIN,
    fresh_code,
)

API = "/api/v1"
RP_ID = "testserver"


# ---------------------------------------------------------------------------- CBOR encoder (tests)
def cbor(value: Any) -> bytes:
    def head(major: int, n: int) -> bytes:
        if n < 24:
            return bytes([major << 5 | n])
        for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
            if n < 1 << (8 * size):
                return bytes([major << 5 | info]) + n.to_bytes(size, "big")
        raise ValueError(n)

    if value is True or value is False:
        return bytes([0xF5 if value else 0xF4])
    if isinstance(value, int):
        return head(0, value) if value >= 0 else head(1, -1 - value)
    if isinstance(value, bytes):
        return head(2, len(value)) + value
    if isinstance(value, str):
        raw = value.encode()
        return head(3, len(raw)) + raw
    if isinstance(value, list):
        return head(4, len(value)) + b"".join(cbor(v) for v in value)
    if isinstance(value, dict):
        return head(5, len(value)) + b"".join(cbor(k) + cbor(v) for k, v in value.items())
    raise TypeError(type(value))


class SoftAuthenticator:
    """One passkey. ``synced`` keys report counter 0 forever (iCloud Keychain / Google)."""

    def __init__(self, *, kind: str = "es256", synced: bool = True) -> None:
        self.kind, self.synced = kind, synced
        self.credential_id = os.urandom(32)
        self.counter = 0
        if kind == "es256":
            self.key: Any = ec.generate_private_key(ec.SECP256R1())
            numbers = self.key.public_key().public_numbers()
            self.cose = cbor({1: 2, 3: -7, -1: 1, -2: numbers.x.to_bytes(32, "big"),
                              -3: numbers.y.to_bytes(32, "big")})  # fmt: skip
        elif kind == "ed25519":
            self.key = ed25519.Ed25519PrivateKey.generate()
            raw = self.key.public_key().public_bytes(
                serialization.Encoding.Raw, serialization.PublicFormat.Raw
            )
            self.cose = cbor({1: 1, 3: -8, -1: 6, -2: raw})
        else:
            bits = 1024 if kind == "rsa1024" else 2048
            self.key = rsa.generate_private_key(public_exponent=65537, key_size=bits)
            numbers = self.key.public_key().public_numbers()
            self.cose = cbor({1: 3, 3: -257, -1: numbers.n.to_bytes(bits // 8, "big"),
                              -2: numbers.e.to_bytes(3, "big")})  # fmt: skip

    def _flags(self, *, up: bool, uv: bool, attested: bool) -> int:
        flags = (webauthn.FLAG_UP if up else 0) | (webauthn.FLAG_UV if uv else 0)
        if self.synced:
            flags |= webauthn.FLAG_BE | webauthn.FLAG_BS
        return flags | (webauthn.FLAG_AT if attested else 0)

    def _sign(self, data: bytes) -> bytes:
        if self.kind == "es256":
            return bytes(self.key.sign(data, ec.ECDSA(hashes.SHA256())))
        if self.kind == "ed25519":
            return bytes(self.key.sign(data))
        from cryptography.hazmat.primitives.asymmetric import padding

        return bytes(self.key.sign(data, padding.PKCS1v15(), hashes.SHA256()))

    def create(self, options: dict[str, Any], *, origin: str = TEST_ORIGIN, rp_id: str = RP_ID,
               uv: bool = True, up: bool = True, challenge: str | None = None,
               kind: str = "webauthn.create", fmt: str = "none") -> dict[str, Any]:  # fmt: skip
        client_data = json.dumps({"type": kind, "challenge": challenge or options["challenge"],
                                  "origin": origin, "crossOrigin": False}).encode()  # fmt: skip
        auth_data = (hashlib.sha256(rp_id.encode()).digest()
                     + bytes([self._flags(up=up, uv=uv, attested=True)])
                     + self.counter.to_bytes(4, "big") + bytes(16)
                     + len(self.credential_id).to_bytes(2, "big") + self.credential_id + self.cose)  # fmt: skip
        attestation = cbor({"fmt": fmt, "attStmt": {}, "authData": auth_data})
        return {"id": b64url(self.credential_id), "rawId": b64url(self.credential_id),
                "type": "public-key",
                "response": {"clientDataJSON": b64url(client_data),
                             "attestationObject": b64url(attestation),
                             "transports": ["internal", "hybrid", "bogus"]}}  # fmt: skip

    def get(self, options: dict[str, Any], user_handle: bytes, *, origin: str = TEST_ORIGIN,
            rp_id: str = RP_ID, uv: bool = True, up: bool = True, challenge: str | None = None,
            counter: int | None = None, tamper: bool = False) -> dict[str, Any]:  # fmt: skip
        if counter is not None:
            self.counter = counter
        elif not self.synced:
            self.counter += 1
        client_data = json.dumps({"type": "webauthn.get", "challenge": challenge or options["challenge"],
                                  "origin": origin, "crossOrigin": False}).encode()  # fmt: skip
        auth_data = (hashlib.sha256(rp_id.encode()).digest()
                     + bytes([self._flags(up=up, uv=uv, attested=False)])
                     + self.counter.to_bytes(4, "big"))  # fmt: skip
        signature = self._sign(auth_data + hashlib.sha256(client_data).digest())
        if tamper:
            signature = signature[:-1] + bytes([signature[-1] ^ 1])
        return {"id": b64url(self.credential_id), "rawId": b64url(self.credential_id),
                "type": "public-key",
                "response": {"clientDataJSON": b64url(client_data), "authenticatorData": b64url(auth_data),
                             "signature": b64url(signature), "userHandle": b64url(user_handle)}}  # fmt: skip


# ---------------------------------------------------------------------------- helpers
POSTGRES_URL = os.environ.get("MAQ_TEST_POSTGRES_URL", "")


@pytest.fixture(params=["sqlite", "postgresql"])
def pk_client(request: pytest.FixtureRequest, make_client: Callable[..., TestClient]) -> TestClient:
    """Every passkey test also runs on PostgreSQL 18.7 when MAQ_TEST_POSTGRES_URL names a *_test database."""
    if request.param == "sqlite":
        return make_client(public_origin=TEST_ORIGIN)
    if not POSTGRES_URL:
        pytest.skip("set MAQ_TEST_POSTGRES_URL (database name *_test) to run on PostgreSQL")
    from sqlalchemy import text
    from sqlalchemy.engine import make_url

    from maq_api.db.session import Database

    assert (make_url(POSTGRES_URL).database or "").endswith("_test"), (
        "refusing to reset a non-test database"
    )
    db = Database(POSTGRES_URL)
    try:
        with db.engine.begin() as connection:
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
    finally:
        db.dispose()
    return make_client(public_origin=TEST_ORIGIN, database_url=POSTGRES_URL)


def operator_id(client: TestClient) -> bytes:
    context = client.app.state.context  # type: ignore[attr-defined]
    with context.database.session() as db:
        return db.scalars(select(Operator.id)).one().encode()


def reauth(client: TestClient) -> dict[str, str]:
    return {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]


def register(
    client: TestClient, device: SoftAuthenticator, label: str = "iPhone"
) -> dict[str, Any]:
    options = client.post(f"{API}/auth/passkeys/register/options", json=reauth(client))
    assert options.status_code == 200, options.text
    body = options.json()
    created = client.post(f"{API}/auth/passkeys/register", json={
        "handle": body["handle"], "label": label, "credential": device.create(body["publicKey"])})  # fmt: skip
    assert created.status_code == 201, created.text
    return dict(created.json())


def browser(client: TestClient) -> TestClient:
    """A second, signed-out browser on the same app (its own cookie jar)."""
    other = TestClient(client.app, base_url=TEST_BASE_URL, client=LOOPBACK_CLIENT,
                       headers={"Origin": TEST_ORIGIN})  # fmt: skip
    return other


def passkey_sign_in(
    other: TestClient, device: SoftAuthenticator, handle: bytes, **kwargs: Any
) -> Any:
    options = other.post(f"{API}/auth/passkey/options")
    assert options.status_code == 200, options.text
    return other.post(f"{API}/auth/passkey/verify",
                      json={"credential": device.get(options.json()["publicKey"], handle, **kwargs)})  # fmt: skip


def actions(client: TestClient, prefix: str) -> list[str]:
    context = client.app.state.context  # type: ignore[attr-defined]
    with context.database.session() as db:
        rows = db.scalars(
            select(AuditEvent.action).where(AuditEvent.action.like(f"{prefix}%"))
        ).all()
        return list(rows)


# ---------------------------------------------------------------------------- availability
def test_passkeys_need_an_https_domain_origin(make_client: Callable[..., TestClient]) -> None:
    from dataclasses import replace

    plain = make_client()
    assert plain.get(f"{API}/auth/status").json()["passkey_origin"] is None
    assert plain.post(f"{API}/auth/passkey/options").status_code == 404
    settings = plain.app.state.context.settings  # type: ignore[attr-defined]
    for origin, expected in (("https://quant.techi.com.al", ("quant.techi.com.al", "https://quant.techi.com.al")),
                             ("https://10.5.50.215:8443", None), ("http://quant.techi.com.al", None),
                             ("http://localhost:5173", ("localhost", "http://localhost:5173")),
                             ("http://127.0.0.1:5173", None)):  # fmt: skip
        assert replace(settings, public_origin=origin).passkey_rp == expected
    assert (
        replace(
            settings, public_origin="https://quant.techi.com.al", passkeys_enabled=False
        ).passkey_rp
        is None
    )


def test_status_names_the_passkey_origin(pk_client: TestClient) -> None:
    assert pk_client.get(f"{API}/auth/status").json()["passkey_origin"] == TEST_ORIGIN


# ---------------------------------------------------------------------------- registration
def test_register_list_rename_and_sign_in(pk_client: TestClient) -> None:
    device = SoftAuthenticator()
    view = register(pk_client, device)
    assert view["label"] == "iPhone" and view["synced"] is True and view["last_used_at"] is None
    assert view["transports"] == ["hybrid", "internal"]  # unknown transports dropped
    listed = pk_client.get(f"{API}/auth/passkeys").json()
    assert [p["id"] for p in listed["passkeys"]] == [view["id"]] and listed["rp_id"] == RP_ID
    renamed = pk_client.put(f"{API}/auth/passkeys/{view['id']}", json={"label": " MacBook\x00 "})
    assert renamed.status_code == 200 and renamed.json()["label"] == "MacBook"

    other = browser(pk_client)
    with other:
        signed = passkey_sign_in(other, device, operator_id(pk_client))
        assert signed.status_code == 200, signed.text
        assert signed.json()["stage"] == "full" and signed.json()["csrf_token"]
        assert other.cookies.get("__Host-techi_session")
        assert "__Host-techi_passkey" not in other.cookies  # the challenge cookie is cleared
        assert other.get(f"{API}/overview").status_code == 200  # a full session
    after = pk_client.get(f"{API}/auth/passkeys").json()["passkeys"][0]
    assert after["last_used_at"] is not None
    assert {"auth.passkey_registered", "auth.passkey_renamed"} <= set(
        actions(pk_client, "auth.passkey")
    )
    with pk_client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        event = db.scalars(select(AuditEvent).where(AuditEvent.action == "auth.login_succeeded")
                           .order_by(AuditEvent.id.desc())).first()  # fmt: skip
        assert event is not None and event.details["factor"] == "passkey"


@pytest.mark.parametrize("kind", ["ed25519", "rs256"])
def test_windows_hello_and_eddsa_keys(pk_client: TestClient, kind: str) -> None:
    device = SoftAuthenticator(kind=kind, synced=False)
    register(pk_client, device)
    with browser(pk_client) as other:
        assert passkey_sign_in(other, device, operator_id(pk_client)).status_code == 200


def test_registration_needs_a_fresh_password_and_code(pk_client: TestClient) -> None:
    url = f"{API}/auth/passkeys/register/options"
    assert pk_client.post(url, json={}).status_code == 422
    wrong = pk_client.post(url, json={"password": "wrong-password-value", "code": "000000"})
    assert wrong.status_code == 401 and wrong.json() == {"error": "invalid_credentials"}
    # the 5-minute reauth window of other settings never counts here
    ok = pk_client.post(url, json=reauth(pk_client))
    assert ok.status_code == 200
    assert pk_client.post(url, json={"password": PASSWORD}).status_code == 422


def test_unauthorized_enrollment_is_refused(pk_client: TestClient) -> None:
    device = SoftAuthenticator()
    with browser(pk_client) as anonymous:  # no session at all
        assert (
            anonymous.post(
                f"{API}/auth/passkeys/register/options", json=reauth(pk_client)
            ).status_code
            == 401
        )
        assert anonymous.post(f"{API}/auth/passkeys/register",
                              json={"handle": "x", "credential": {}}).status_code == 401  # fmt: skip
    # another session cannot complete a challenge issued to this one
    options = pk_client.post(f"{API}/auth/passkeys/register/options", json=reauth(pk_client)).json()
    from tests.auth_support import sign_in_again

    with browser(pk_client) as second:
        sign_in_again(second)
        stolen = second.post(f"{API}/auth/passkeys/register", json={
            "handle": options["handle"], "credential": device.create(options["publicKey"])})  # fmt: skip
        assert stolen.status_code == 400 and stolen.json() == {"error": "passkey_challenge_expired"}
    # without CSRF a signed-in browser is refused before anything runs
    del pk_client.headers["X-CSRF-Token"]
    assert pk_client.post(f"{API}/auth/passkeys/register", json={
        "handle": options["handle"], "credential": {}}).status_code == 403  # fmt: skip


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"origin": "https://evil.example"}, "origin_mismatch"),
        ({"origin": "https://10.5.50.215:8443"}, "origin_mismatch"),
        ({"rp_id": "evil.example"}, "rp_id_mismatch"),
        ({"uv": False}, "user_not_verified"),
        ({"up": False}, "user_not_present"),
        ({"challenge": b64url(b"x" * 32)}, "challenge_mismatch"),
        ({"kind": "webauthn.get"}, "wrong_type"),
    ],
)
def test_registration_checks(pk_client: TestClient, change: dict[str, Any], reason: str) -> None:
    device = SoftAuthenticator()
    options = pk_client.post(f"{API}/auth/passkeys/register/options", json=reauth(pk_client)).json()
    refused = pk_client.post(f"{API}/auth/passkeys/register", json={
        "handle": options["handle"], "credential": device.create(options["publicKey"], **change)})  # fmt: skip
    assert refused.status_code == 400 and refused.json() == {"error": "passkey_rejected"}
    with pk_client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        event = db.scalars(
            select(AuditEvent).where(AuditEvent.action == "auth.passkey_registration_failed")
        ).one()
        assert event.details == {"reason": reason}
        assert db.scalars(select(OperatorPasskey)).first() is None


def test_weak_rsa_keys_and_duplicates_are_refused(pk_client: TestClient) -> None:
    weak = SoftAuthenticator(kind="rsa1024")
    options = pk_client.post(f"{API}/auth/passkeys/register/options", json=reauth(pk_client)).json()
    assert pk_client.post(f"{API}/auth/passkeys/register", json={
        "handle": options["handle"], "credential": weak.create(options["publicKey"])}).status_code == 400  # fmt: skip
    device = SoftAuthenticator()
    register(pk_client, device)
    options = pk_client.post(f"{API}/auth/passkeys/register/options", json=reauth(pk_client)).json()
    assert options["publicKey"]["excludeCredentials"][0]["id"] == b64url(device.credential_id)
    again = pk_client.post(f"{API}/auth/passkeys/register", json={
        "handle": options["handle"], "credential": device.create(options["publicKey"])})  # fmt: skip
    assert again.status_code == 409 and again.json() == {"error": "passkey_exists"}


def test_at_most_five_passkeys(pk_client: TestClient) -> None:
    for i in range(MAX_PASSKEYS):
        register(pk_client, SoftAuthenticator(), label=f"key {i}")
    full = pk_client.post(f"{API}/auth/passkeys/register/options", json=reauth(pk_client))
    assert full.status_code == 409 and full.json() == {"error": "passkey_limit"}


def test_a_registration_challenge_is_single_use_and_expires(pk_client: TestClient) -> None:
    device = SoftAuthenticator()
    options = pk_client.post(f"{API}/auth/passkeys/register/options", json=reauth(pk_client)).json()
    body = {"handle": options["handle"], "credential": device.create(options["publicKey"])}
    assert pk_client.post(f"{API}/auth/passkeys/register", json=body).status_code == 201
    assert pk_client.post(f"{API}/auth/passkeys/register", json=body).json() == {
        "error": "passkey_challenge_expired"
    }
    store = pk_client.app.state.context.auth.passkey_challenges  # type: ignore[attr-defined]
    now = [1000.0]
    store._clock = lambda: now[0]
    options = pk_client.post(f"{API}/auth/passkeys/register/options", json=reauth(pk_client)).json()
    now[0] += webauthn.CHALLENGE_TTL_S + 1
    late = pk_client.post(f"{API}/auth/passkeys/register", json={
        "handle": options["handle"], "credential": SoftAuthenticator().create(options["publicKey"])})  # fmt: skip
    assert late.json() == {"error": "passkey_challenge_expired"}


# ---------------------------------------------------------------------------- sign-in
@pytest.mark.parametrize(
    "change",
    [
        {"origin": "https://evil.example"},
        {"rp_id": "evil.example"},
        {"uv": False},
        {"up": False},
        {"challenge": b64url(b"y" * 32)},
        {"tamper": True},
    ],
)
def test_sign_in_checks(pk_client: TestClient, change: dict[str, Any]) -> None:
    device = SoftAuthenticator()
    register(pk_client, device)
    with browser(pk_client) as other:
        refused = passkey_sign_in(other, device, operator_id(pk_client), **change)
        assert refused.status_code == 401 and refused.json() == {"error": "invalid_credentials"}
        assert "__Host-techi_session" not in other.cookies
    with pk_client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        assert db.scalars(select(Operator)).one().failed_logins == 1  # counts towards the lockout


def test_the_user_handle_must_name_the_owner(pk_client: TestClient) -> None:
    device = SoftAuthenticator()
    register(pk_client, device)
    with browser(pk_client) as other:
        assert passkey_sign_in(other, device, b"someone-else").status_code == 401


def test_replay_and_a_missing_challenge_cookie_are_refused(pk_client: TestClient) -> None:
    device = SoftAuthenticator()
    register(pk_client, device)
    handle = operator_id(pk_client)
    with browser(pk_client) as other:
        options = other.post(f"{API}/auth/passkey/options").json()["publicKey"]
        cookie = other.cookies.get("__Host-techi_passkey")
        credential = device.get(options, handle)
        assert (
            other.post(f"{API}/auth/passkey/verify", json={"credential": credential}).status_code
            == 200
        )
        other.cookies.set("__Host-techi_passkey", cookie)  # the same response sent again
        replay = other.post(f"{API}/auth/passkey/verify", json={"credential": credential})
        assert replay.status_code == 401 and replay.json() == {"error": "passkey_challenge_expired"}
    with browser(pk_client) as third:  # a response without the browser's challenge cookie
        options = pk_client.post(f"{API}/auth/passkey/options").json()["publicKey"]
        foreign = third.post(
            f"{API}/auth/passkey/verify", json={"credential": device.get(options, handle)}
        )
        assert foreign.json() == {"error": "passkey_challenge_expired"}


def test_an_expired_sign_in_challenge_is_refused(pk_client: TestClient) -> None:
    device = SoftAuthenticator()
    register(pk_client, device)
    store = pk_client.app.state.context.auth.passkey_challenges  # type: ignore[attr-defined]
    now = [5000.0]
    store._clock = lambda: now[0]
    with browser(pk_client) as other:
        options = other.post(f"{API}/auth/passkey/options").json()["publicKey"]
        now[0] += webauthn.CHALLENGE_TTL_S + 1
        late = other.post(f"{API}/auth/passkey/verify",
                          json={"credential": device.get(options, operator_id(pk_client))})  # fmt: skip
        assert late.json() == {"error": "passkey_challenge_expired"}


def test_counters_device_bound_must_grow_synced_stay_zero(pk_client: TestClient) -> None:
    limiter = pk_client.app.state.context.auth.limiter  # type: ignore[attr-defined]
    limiter._per_minute = limiter._per_hour = 1000  # isolate the counter checks from the IP limit
    bound = SoftAuthenticator(synced=False)
    register(pk_client, bound)
    handle = operator_id(pk_client)
    with browser(pk_client) as other:
        assert passkey_sign_in(other, bound, handle).status_code == 200  # counter 1
        assert passkey_sign_in(other, bound, handle).status_code == 200  # counter 2
        cloned = passkey_sign_in(other, bound, handle, counter=2)  # did not grow: a cloned key
        assert cloned.status_code == 401
    assert "auth.passkey_clone_suspected" in actions(pk_client, "auth.passkey")
    synced = SoftAuthenticator(synced=True)
    register(pk_client, synced, label="iCloud")
    with browser(pk_client) as other:
        for _ in range(3):
            assert passkey_sign_in(other, synced, handle).status_code == 200


def test_unknown_and_revoked_credentials_are_refused(pk_client: TestClient) -> None:
    with browser(pk_client) as other:
        assert (
            passkey_sign_in(other, SoftAuthenticator(), operator_id(pk_client)).status_code == 401
        )
    device = SoftAuthenticator()
    view = register(pk_client, device)
    wrong = pk_client.post(f"{API}/auth/passkeys/{view['id']}/revoke",
                           json={"password": "wrong-password-value", "code": "000000"})  # fmt: skip
    assert wrong.status_code == 401
    assert (
        pk_client.post(
            f"{API}/auth/passkeys/{view['id']}/revoke", json=reauth(pk_client)
        ).status_code
        == 200
    )
    assert pk_client.get(f"{API}/auth/passkeys").json()["passkeys"] == []
    assert (
        pk_client.post(
            f"{API}/auth/passkeys/{view['id']}/revoke", json=reauth(pk_client)
        ).status_code
        == 404
    )
    with browser(pk_client) as other:
        assert passkey_sign_in(other, device, operator_id(pk_client)).status_code == 401
    assert "auth.passkey_revoked" in actions(pk_client, "auth.passkey")


def test_a_passkey_signs_in_during_a_lockout_and_ends_it(pk_client: TestClient) -> None:
    """Safe recovery: wrong passwords typed by anyone lock the guessable factors, not the passkey."""
    device = SoftAuthenticator()
    register(pk_client, device)
    context = pk_client.app.state.context  # type: ignore[attr-defined]
    context.auth.limiter._per_minute = context.auth.limiter._per_hour = 1000
    with browser(pk_client) as attacker:
        for _ in range(LOCK_THRESHOLD):
            attacker.post(
                f"{API}/auth/login", json={"username": "operator", "password": "wrong-password-x"}
            )
    with context.database.session() as db:
        assert db.scalars(select(Operator)).one().locked_until is not None
    with browser(pk_client) as other:
        locked_password = other.post(
            f"{API}/auth/login", json={"username": "operator", "password": PASSWORD}
        )
        assert locked_password.status_code == 401  # the password path stays locked
        assert passkey_sign_in(other, device, operator_id(pk_client)).status_code == 200
    with context.database.session() as db:
        op = db.scalars(select(Operator)).one()
        assert op.locked_until is None and op.failed_logins == 0 and op.lockouts == 0


def test_reset_mfa_revokes_passkeys_and_host_commands(pk_client: TestClient) -> None:
    device = SoftAuthenticator()
    register(pk_client, device)
    context = pk_client.app.state.context  # type: ignore[attr-defined]
    with context.database.session() as db:
        op = db.scalars(select(Operator)).one()
        op.locked_until, op.lockouts, op.failed_logins = (
            datetime.now(UTC) + timedelta(hours=1),
            2,
            3,
        )
    with context.database.session() as db:
        context.auth.unlock(db, "operator")
    with context.database.session() as db:
        op = db.scalars(select(Operator)).one()
        assert (op.locked_until, op.lockouts, op.failed_logins) == (None, 0, 0)
        assert context.auth.revoke_passkeys_host(db, "operator") == 1
    register(pk_client, SoftAuthenticator(), label="second")
    with context.database.session() as db:
        context.auth.reset_mfa(db, "operator")
    with context.database.session() as db:
        assert context.auth.active_passkeys(db, operator_id(pk_client).decode()) == []
    assert {"operator.unlocked"} <= set(actions(pk_client, "operator."))
    assert actions(pk_client, "auth.passkeys_revoked")


def test_password_and_totp_still_work_alongside_passkeys(pk_client: TestClient) -> None:
    from tests.auth_support import sign_in_again

    register(pk_client, SoftAuthenticator())
    with browser(pk_client) as other:
        sign_in_again(other)
        assert other.get(f"{API}/overview").status_code == 200


def test_disabled_operator_cannot_use_a_passkey(pk_client: TestClient) -> None:
    device = SoftAuthenticator()
    register(pk_client, device)
    context = pk_client.app.state.context  # type: ignore[attr-defined]
    with context.database.session() as db:
        db.scalars(select(Operator)).one().disabled_at = datetime.now(UTC)
    with browser(pk_client) as other:
        assert passkey_sign_in(other, device, operator_id(pk_client)).status_code == 401


# ---------------------------------------------------------------------------- parser hardening
@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\x1f",
        b"\x5f\x41\x00\xff",
        b"\xc1\x00",
        b"\xfb" + bytes(8),
        b"\x81" * 20 + b"\x00",
        b"\xa2\x01\x01\x01\x02",
    ],
)
def test_cbor_reader_refuses_out_of_subset_input(data: bytes) -> None:
    with pytest.raises(webauthn.WebAuthnError):
        webauthn.cbor_loads(data)


def test_challenge_store_is_bounded() -> None:
    store = webauthn.ChallengeStore(limit=3)
    handles = [store.issue("login", "browser")[0] for _ in range(5)]
    assert len(store) == 3 and store.take("login", handles[0], "browser") is None
    assert store.take("register", handles[-1], "browser") is None  # wrong kind: consumed, refused
    assert store.take("login", handles[-1], "browser") is None
