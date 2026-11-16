"""R5-D P1-3: privileged enrolment never depends on a forwarded client address.

1. Behind the proxy a loopback client address can only have come from a forwarded header
   (X-Forwarded-For built from a spoofable X-Real-IP), so it never counts as the admin network.
2. Host TOTP enrolment (``maq-api admin enrol-totp``) needs no client address at all. It is
   prepared but NOT activated (``HOST_TOTP_ENROLMENT_ACTIVATED = False``); these tests turn it
   on only through monkeypatch, the way ``simulated_broker_writes`` handles the trading lock.
Synthetic operators, passwords and secrets only.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select

from maq_api.app import create_app
from maq_api.db.models import ConfigAuditEvent, Operator, OperatorRecoveryCode, OperatorSession
from maq_api.security import admin_cli, totp
from maq_api.security.auth import AuthError, AuthService
from maq_api.settings import ApiSettings
from tests.auth_support import PASSWORD, USERNAME, b32decode

API = "/api/v1"


def run_admin(settings: ApiSettings, *argv: str, answers: list[str], tty: bool = True,
              lines: list[str] | None = None) -> int:  # fmt: skip
    parser = argparse.ArgumentParser()
    admin_cli.add_parser(parser.add_subparsers(dest="command"))
    queue = list(answers)
    out = lines if lines is not None else []
    return admin_cli.run(parser.parse_args(["admin", *argv]), settings,
                         prompt=lambda _: queue.pop(0), out=out.append,
                         isatty=lambda: tty)  # fmt: skip


@pytest.fixture
def activated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(admin_cli, "HOST_TOTP_ENROLMENT_ACTIVATED", True)


@pytest.fixture
def admin(make_client: Any, settings: ApiSettings) -> Any:
    """A migrated database with one admin inside its enrolment window (not enrolled)."""
    client = make_client(authenticated=False)
    context = client.app.state.context
    with context.database.session() as db:
        context.auth.create_admin(db, USERNAME, PASSWORD)
    return client


def operator(client: Any) -> Operator:
    context = client.app.state.context
    with context.database.session() as db:
        return db.scalars(select(Operator).where(Operator.username == USERNAME)).one()


def code_from(lines: list[str]) -> Callable[[], str]:
    secret = b32decode(next(line.split(": ", 1)[1] for line in lines if "secret:" in line))
    return lambda: totp.code_at(secret, totp.current_step())


class TestActivationGate:
    def test_shipped_value_is_not_activated(self) -> None:
        assert admin_cli.HOST_TOTP_ENROLMENT_ACTIVATED is False

    def test_blocked_command_changes_nothing(self, admin: Any, settings: ApiSettings,
                                             capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
        assert run_admin(settings, "enrol-totp", "--username", USERNAME, answers=[]) == 3
        assert "BLOCKED" in capsys.readouterr().err
        assert operator(admin).totp_enabled_at is None

    def test_non_interactive_use_is_refused(self, activated: None, admin: Any,
                                            settings: ApiSettings) -> None:  # fmt: skip
        assert run_admin(settings, "enrol-totp", "--username", USERNAME,
                         answers=[PASSWORD, "000000"], tty=False) == 2  # fmt: skip
        assert operator(admin).totp_enabled_at is None


class TestHostEnrolment:
    def test_full_flow_enables_totp_revokes_sessions_and_audits(
        self, activated: None, admin: Any, settings: ApiSettings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        context = admin.app.state.context
        # a web enrolment session from loopback exists before (the old path)
        response = admin.post(f"{API}/auth/login",
                              json={"username": USERNAME, "password": PASSWORD})  # fmt: skip
        assert response.json()["stage"] == "enrolment"
        lines: list[str] = []
        answers = [PASSWORD]

        used: list[str] = []

        def prompt(question: str) -> str:
            if answers:
                return answers.pop(0)
            used.append(code_from(lines)())
            return used[-1]

        parser = argparse.ArgumentParser()
        admin_cli.add_parser(parser.add_subparsers(dest="command"))
        code = admin_cli.run(parser.parse_args(["admin", "enrol-totp", "--username", USERNAME]),
                             settings, prompt=prompt, out=lines.append, isatty=lambda: True)  # fmt: skip
        assert code == 0, lines
        op = operator(admin)
        assert op.totp_enabled_at is not None and op.enrolment_expires_at is None
        assert any(line.startswith("  otpauth://totp/") for line in lines)
        with context.database.session() as db:
            assert db.scalars(select(OperatorSession)).all() == []  # every session revoked
            assert len(db.scalars(select(OperatorRecoveryCode)).all()) > 0
            events = db.scalars(select(ConfigAuditEvent).where(
                ConfigAuditEvent.action.in_(("auth.totp_enrolment_started",
                                             "auth.totp_enrolled")))).all()  # fmt: skip
            assert {e.action for e in events} == {"auth.totp_enrolment_started",
                                                  "auth.totp_enrolled"}  # fmt: skip
            assert all((e.details or {}).get("channel") == "host_cli" for e in events)
        # the same code cannot be replayed to sign in
        pre = admin.post(f"{API}/auth/login", json={"username": USERNAME, "password": PASSWORD})
        assert pre.json()["stage"] == "totp"
        replay = admin.post(f"{API}/auth/totp", json={
            "pre_auth_token": pre.json()["pre_auth_token"], "code": used[-1]})  # fmt: skip
        assert replay.status_code == 401

    def test_wrong_password_counts_as_a_failure_and_stores_nothing(
        self, activated: None, admin: Any, settings: ApiSettings
    ) -> None:
        assert run_admin(settings, "enrol-totp", "--username", USERNAME,
                         answers=["wrong-password-000"]) == 2  # fmt: skip
        op = operator(admin)
        assert op.failed_logins == 1 and op.totp_enabled_at is None
        context = admin.app.state.context
        with context.database.session() as db:
            assert context.auth._totp_row(db, op.id) is None

    def test_unknown_user_gives_the_same_answer(self, activated: None, admin: Any,
                                                settings: ApiSettings,
                                                capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
        assert run_admin(settings, "enrol-totp", "--username", "nobody",
                         answers=[PASSWORD]) == 2  # fmt: skip
        assert "invalid_credentials" in capsys.readouterr().err

    def test_wrong_code_does_not_enrol(self, activated: None, admin: Any,
                                       settings: ApiSettings) -> None:  # fmt: skip
        assert run_admin(settings, "enrol-totp", "--username", USERNAME,
                         answers=[PASSWORD, "000000"]) == 2  # fmt: skip
        op = operator(admin)
        assert op.totp_enabled_at is None and op.failed_logins == 1

    def test_already_enrolled_or_window_closed_is_refused(self, activated: None, admin: Any,
                                                          settings: ApiSettings) -> None:  # fmt: skip
        context = admin.app.state.context
        with context.database.session() as db:
            op = db.scalars(select(Operator)).one()
            op.enrolment_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        assert run_admin(settings, "enrol-totp", "--username", USERNAME,
                         answers=[PASSWORD]) == 2  # fmt: skip
        with context.database.session() as db:
            op = db.scalars(select(Operator)).one()
            op.enrolment_expires_at, op.totp_enabled_at = None, datetime.now(UTC)
        with context.database.session() as db, pytest.raises(AuthError) as error:
            context.auth.enrol_host_start(db, USERNAME, PASSWORD)
        assert error.value.code == "already_enrolled"

    def test_locked_operator_is_refused(self, activated: None, admin: Any,
                                        settings: ApiSettings) -> None:  # fmt: skip
        context = admin.app.state.context
        with context.database.session() as db:
            db.scalars(select(Operator)).one().locked_until = datetime.now(UTC) + timedelta(hours=1)
        assert run_admin(settings, "enrol-totp", "--username", USERNAME,
                         answers=[PASSWORD]) == 2  # fmt: skip
        assert operator(admin).totp_enabled_at is None


class TestForwardedLoopback:
    def test_loopback_is_not_admin_behind_the_proxy(self, settings: ApiSettings) -> None:
        local = AuthService(kek_file=settings.kek_file, session_key=b"k" * 32)
        proxied = AuthService(kek_file=settings.kek_file, session_key=b"k" * 32,
                              admin_networks=("10.9.0.0/24",), loopback_is_local=False)  # fmt: skip
        assert local._admin_network("127.0.0.1") and local._admin_network("::1")
        assert not proxied._admin_network("127.0.0.1") and not proxied._admin_network("::1")
        assert proxied._admin_network("10.9.0.7")  # configured networks are unchanged
        local.close()
        proxied.close()

    def test_create_app_behind_proxy_wires_it(self, settings: ApiSettings) -> None:
        assert create_app(settings, behind_proxy=False).state.context.auth._loopback_is_local
        assert not create_app(settings, behind_proxy=True).state.context.auth._loopback_is_local

    def test_forwarded_loopback_cannot_open_a_web_enrolment(self, settings: ApiSettings) -> None:
        """The exploit path found in R5-D: X-Real-IP: 127.0.0.1 through an edge that trusts it
        turns into X-Forwarded-For: …, 127.0.0.1 from the trusted proxy."""
        from fastapi.testclient import TestClient

        from tests.auth_support import TEST_ORIGIN

        proxy = "10.20.0.5"
        proxied = replace(settings, trusted_proxies=(proxy,),
                          public_origin=TEST_ORIGIN)  # fmt: skip
        app = create_app(proxied, behind_proxy=True)
        with TestClient(app, base_url="https://testserver", client=(proxy, 40000),
                        headers={"Origin": TEST_ORIGIN}) as client:  # fmt: skip
            context = client.app.state.context
            with context.database.session() as db:
                context.auth.create_admin(db, USERNAME, PASSWORD)
            response = client.post(f"{API}/auth/login",
                                   json={"username": USERNAME, "password": PASSWORD},
                                   headers={"X-Forwarded-For": "127.0.0.1",
                                            "X-Forwarded-Proto": "https"})  # fmt: skip
            assert response.status_code == 401
            assert response.json() == {"error": "invalid_credentials"}  # no password oracle
            with context.database.session() as db:
                event = db.scalars(select(ConfigAuditEvent).where(
                    ConfigAuditEvent.action == "auth.enrolment_refused")).one()  # fmt: skip
                assert event.actor_ip == "127.0.0.1"
                assert (event.details or {}).get("admin_network") is False
