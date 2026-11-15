"""Test support: sign a TestClient in through the real operator flow (D-03: fixtures log in).

``authenticate`` does what an operator does on a fresh install: the admin is created on the
"host" (directly through the service), then the client signs in from loopback, enrols TOTP
and confirms a code. There is no shortcut: every call goes through the real routes, the
Origin/CSRF checks and the credential store. Synthetic credentials only.
"""

from __future__ import annotations

import base64
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from argon2 import PasswordHasher

from maq_api.security import passwords, totp

USERNAME = "operator"
PASSWORD = "synthetic-test-password-0001"  # gitleaks:allow (synthetic test credential)
TEST_ORIGIN = "https://testserver"
TEST_BASE_URL = "https://testserver"
LOOPBACK_CLIENT = ("127.0.0.1", 50000)


def fast_hashing() -> None:
    """Cheap Argon2id parameters for tests only (production keeps the library defaults)."""
    passwords.set_hasher(PasswordHasher(time_cost=1, memory_cost=8, parallelism=1))


def make_kek(directory: Path, name: str = "kek_v1") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(os.urandom(32))
    path.chmod(0o600)
    return path


@dataclass
class Operator:
    secret: bytes
    recovery_codes: list[str]
    csrf_token: str
    password: str = PASSWORD
    username: str = USERNAME


def b32decode(value: str) -> bytes:
    return base64.b32decode(value + "=" * (-len(value) % 8))


def authenticate(client: Any, *, username: str = USERNAME, password: str = PASSWORD) -> Operator:
    context = client.app.state.context
    with context.database.session() as db:
        exists = context.auth.configured(db)
        if not exists:
            context.auth.create_admin(db, username, password)
    if exists:
        return sign_in_again(client, username=username, password=password)
    login = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200, login.text
    assert login.json()["stage"] == "enrolment"
    csrf = login.json()["csrf_token"]
    enrol = client.post("/api/v1/auth/totp/enrol", headers={"X-CSRF-Token": csrf})
    assert enrol.status_code == 200, enrol.text
    secret = b32decode(enrol.json()["secret"])
    code = totp.code_at(secret, totp.current_step())
    confirm = client.post("/api/v1/auth/totp/enrol/confirm", json={"code": code},
                          headers={"X-CSRF-Token": csrf})  # fmt: skip
    assert confirm.status_code == 200, confirm.text
    body = confirm.json()
    client.headers["X-CSRF-Token"] = body["csrf_token"]
    return Operator(secret, body["recovery_codes"], body["csrf_token"], password, username)


def client_settings(settings: Any, kek_dir: Path) -> Any:
    """Settings a TestClient can use: host "testserver", its origin, a KEK, no background jobs."""
    from dataclasses import replace

    return replace(settings, background_tasks=False, static_dir=None,
                   allowed_hosts=(*settings.allowed_hosts, "testserver"),
                   dev_origins=(*settings.dev_origins, TEST_ORIGIN),
                   kek_file=make_kek(kek_dir))  # fmt: skip


@contextmanager
def signed_in_client(app: Any) -> Iterator[Any]:
    """A started TestClient for ``app`` that has completed the real sign-in flow."""
    from fastapi.testclient import TestClient

    fast_hashing()
    with TestClient(app, base_url=TEST_BASE_URL, client=LOOPBACK_CLIENT,
                    headers={"Origin": TEST_ORIGIN}) as client:  # fmt: skip
        authenticate(client)
        yield client


def stored_totp_secret(client: Any, username: str = USERNAME) -> bytes:
    """Host-level access (as a host administrator would have): decrypt the stored TOTP secret."""
    from sqlalchemy import select

    from maq_api.db.models import Operator as OperatorRow
    from maq_api.security.rotation import sealed_of

    context = client.app.state.context
    with context.database.session() as db:
        operator = db.scalars(select(OperatorRow).where(OperatorRow.username == username)).one()
        row = context.auth._totp_row(db, operator.id)
        store = context.auth.store()
        assert row is not None and store is not None
        with store.use(sealed_of(row)) as value:
            return bytes(value)


def fresh_code(client: Any, secret: bytes, username: str = USERNAME) -> str:
    """A code for a time step after the last accepted one (tests sign in several times a step).

    Test-only: when the current step was already used, the stored replay marker is moved back
    one step directly in the database (host-level access), never through an API.
    """
    from sqlalchemy import select

    from maq_api.db.models import Operator as OperatorRow

    context = client.app.state.context
    step = totp.current_step()
    with context.database.session() as db:
        operator = db.scalars(select(OperatorRow).where(OperatorRow.username == username)).one()
        if operator.totp_last_step is not None and operator.totp_last_step >= step:
            operator.totp_last_step = step - 1
    return totp.code_at(secret, step)


def sign_in_again(client: Any, *, username: str = USERNAME, password: str = PASSWORD) -> Operator:
    secret = stored_totp_secret(client, username)
    login = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert login.status_code == 200 and login.json()["stage"] == "totp", login.text
    second = client.post("/api/v1/auth/totp", json={
        "pre_auth_token": login.json()["pre_auth_token"], "code": fresh_code(client, secret, username)})  # fmt: skip
    assert second.status_code == 200, second.text
    client.headers["X-CSRF-Token"] = second.json()["csrf_token"]
    return Operator(secret, [], second.json()["csrf_token"], password, username)
