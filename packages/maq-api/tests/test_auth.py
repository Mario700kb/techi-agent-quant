"""Operator authentication (Phase 3.2a / M5; ADR-0015 §1-3; T-AUTH-17..20, T-LIVE-01).

Synthetic operators, passwords and TOTP secrets only.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api import cli
from maq_api.auth_readiness import auth_ready
from maq_api.db.models import ConfigAuditEvent, Operator, OperatorRecoveryCode, OperatorSession
from maq_api.permissions import ENROLMENT_ROUTES, PUBLIC_ROUTES, ROUTE_PERMISSIONS
from maq_api.security import passwords, totp
from maq_api.security.audit import verify_chain
from maq_api.security.auth import COOKIE, LOCK_BASE, LOCK_THRESHOLD, AuthService
from maq_api.settings import ApiSettings
from tests.auth_support import (
    LOOPBACK_CLIENT,
    PASSWORD,
    TEST_BASE_URL,
    TEST_ORIGIN,
    USERNAME,
    fresh_code,
)

API = "/api/v1"


def anonymous(make_client: Any, **overrides: Any) -> TestClient:
    return make_client(authenticated=False, **overrides)


def create_admin(client: TestClient, username: str = USERNAME, password: str = PASSWORD) -> None:
    context = client.app.state.context  # type: ignore[attr-defined]
    with context.database.session() as db:
        context.auth.create_admin(db, username, password)


def login(client: TestClient, password: str = PASSWORD, username: str = USERNAME) -> Any:
    return client.post(f"{API}/auth/login", json={"username": username, "password": password})


def fill(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "x", path)


def set_clock(client: TestClient, when: datetime) -> None:
    client.app.state.context.auth._clock = lambda: when  # type: ignore[attr-defined]


class TestTotpAlgorithm:
    SECRET = b"12345678901234567890"  # RFC 6238 Appendix B (SHA-1)

    @pytest.mark.parametrize(("t", "code"), [(59, "94287082"), (1111111109, "07081804"),
                                             (1234567890, "89005924"), (2000000000, "69279037")])  # fmt: skip
    def test_rfc6238_vectors(self, t: int, code: str) -> None:
        assert totp.code_at(self.SECRET, t // 30, digits=8) == code

    def test_window_and_replay(self) -> None:
        now = 1_700_000_000.0
        step = totp.current_step(now)
        for offset in (-1, 0, 1):
            code = totp.code_at(self.SECRET, step + offset)
            assert totp.verify(self.SECRET, code, last_step=None, now=now) == step + offset
        assert (
            totp.verify(self.SECRET, totp.code_at(self.SECRET, step + 2), last_step=None, now=now)
            is None
        )
        code = totp.code_at(self.SECRET, step)
        assert totp.verify(self.SECRET, code, last_step=step, now=now) is None  # replay
        assert (
            totp.verify(self.SECRET, totp.code_at(self.SECRET, step - 1), last_step=step, now=now)
            is None
        )
        for bad in ("", "12345", "1234567", "abcdef"):
            assert totp.verify(self.SECRET, bad, last_step=None, now=now) is None

    def test_provisioning_uri(self) -> None:
        uri = totp.provisioning_uri(self.SECRET, "ops")
        assert uri.startswith("otpauth://totp/TECHI%20Agent%20Quant%3Aops?secret=")
        assert "algorithm=SHA1" in uri and "digits=6" in uri and "period=30" in uri


class TestUnauthenticated:
    def test_every_protected_route_needs_a_session(self, make_client: Any) -> None:
        client = anonymous(make_client, enable_docs=True)
        create_admin(client)
        for (method, path), _ in ROUTE_PERMISSIONS.items():
            response = client.request(method, fill(path), json={})
            assert response.status_code == 401, (method, path, response.status_code)
            assert response.json() == {"error": "authentication_required"}
        for method, path in ENROLMENT_ROUTES:
            assert client.request(method, fill(path), json={}).status_code == 401, path

    def test_before_any_admin_exists(self, make_client: Any) -> None:
        client = anonymous(make_client)
        assert client.get(f"{API}/health").json() == {"error": "auth_not_configured"}
        assert login(client).json() == {"error": "auth_not_configured"}
        assert client.get(f"{API}/auth/status").json() == {
            "auth_configured": False,
            "stage": "none",
            "passkey_origin": None,  # no https public origin on a domain in this test
        }

    def test_livez_is_public_and_health_is_not(self, make_client: Any) -> None:
        """T-LIVE-01."""
        client = anonymous(make_client)
        create_admin(client)
        assert client.get(f"{API}/livez").json() == {"status": "ok"}
        assert client.get(f"{API}/health").status_code == 401

    def test_public_routes_are_exactly_six(self) -> None:
        """Four (ADR-0015) + the two passkey sign-in routes (OD-36 A amendment)."""
        assert len(PUBLIC_ROUTES) == 6


class TestSignIn:
    def test_full_flow_cookie_and_rotation(self, make_client: Any) -> None:
        """T-AUTH-18/19: password -> pre-auth (no cookie) -> TOTP -> a new full-session cookie."""
        client = make_client()  # enrolled through the real flow
        secret = client.operator.secret  # type: ignore[attr-defined]
        client.cookies.clear()
        client.headers.pop("X-CSRF-Token", None)
        first = login(client)
        assert first.status_code == 200 and first.json()["stage"] == "totp"
        assert "set-cookie" not in first.headers  # T-AUTH-18: no session before the 2nd factor
        pre_auth = first.json()["pre_auth_token"]
        # A pre-auth token is not a session: neither as a cookie nor as a header.
        client.cookies.set(COOKIE, pre_auth, domain="testserver")
        assert client.get(f"{API}/overview").status_code == 401
        client.cookies.clear()
        second = client.post(f"{API}/auth/totp", json={"pre_auth_token": pre_auth,
                                                      "code": fresh_code(client, secret)})  # fmt: skip
        assert second.status_code == 200 and second.json()["stage"] == "full"
        cookie = second.headers["set-cookie"]
        assert cookie.startswith(f"{COOKIE}=")
        attributes = {a.strip().lower() for a in cookie.split(";")[1:]}
        assert {"httponly", "secure", "samesite=strict", "path=/"} <= attributes
        assert not any(a.startswith("domain") for a in attributes)
        token = cookie.split(";")[0].split("=", 1)[1]
        assert token != pre_auth  # rotation at the TOTP step
        client.headers["X-CSRF-Token"] = second.json()["csrf_token"]
        assert client.get(f"{API}/overview").status_code == 200
        # The pre-auth token is single-use.
        again = client.post(f"{API}/auth/totp", json={"pre_auth_token": pre_auth, "code": "000000"})
        assert again.json() == {"error": "invalid_pre_auth"}

    def test_session_row_stores_only_a_hash(self, client: TestClient) -> None:
        token = client.cookies.get(COOKIE)
        assert token
        context = client.app.state.context  # type: ignore[attr-defined]
        with context.database.session() as db:
            rows = db.scalars(select(OperatorSession)).all()
        assert rows and all(token not in (r.token_hash, r.id) for r in rows)

    def test_generic_errors_and_dummy_hash(self, make_client: Any,
                                           monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
        client = anonymous(make_client)
        create_admin(client)
        calls: list[bool] = []
        original = passwords.verify_secret
        monkeypatch.setattr(passwords, "verify_secret",
                            lambda stored, value: calls.append(stored is None) or original(stored, value))  # fmt: skip
        wrong = login(client, "not-the-password")
        unknown = login(client, username="nobody-here")
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json() == unknown.json() == {"error": "invalid_credentials"}
        assert calls == [False, True]  # the unknown user is still verified (against a dummy)

    def test_pre_auth_attempts_are_limited(self, make_client: Any) -> None:
        client = make_client()
        client.cookies.clear()
        pre_auth = login(client).json()["pre_auth_token"]
        for _ in range(5):
            r = client.post(f"{API}/auth/totp", json={"pre_auth_token": pre_auth, "code": "000000"})
            assert r.status_code == 401
        good = fresh_code(client, client.operator.secret)  # type: ignore[attr-defined]
        r = client.post(f"{API}/auth/totp", json={"pre_auth_token": pre_auth, "code": good})
        assert r.json() == {"error": "invalid_pre_auth"}  # invalidated after 5 attempts

    def test_pre_auth_expires_after_five_minutes(self, make_client: Any) -> None:
        client = make_client()
        client.cookies.clear()
        pre_auth = login(client).json()["pre_auth_token"]
        set_clock(client, datetime.now(UTC) + timedelta(minutes=5, seconds=1))
        r = client.post(f"{API}/auth/totp", json={"pre_auth_token": pre_auth, "code": "000000"})
        assert r.json() == {"error": "invalid_pre_auth"}

    @pytest.mark.parametrize("race", ["revoked", "deleted"])
    def test_pre_auth_revoked_or_deleted_mid_request_is_401_not_500(
        self, make_client: Any, monkeypatch: pytest.MonkeyPatch, race: str
    ) -> None:
        """F-5a: a revoke or delete between resolving the pre-auth token and the attempt counter
        is refused as invalid_pre_auth (401), never an unhandled 500, and grants nothing."""
        client = make_client()
        client.cookies.clear()
        pre_auth = login(client).json()["pre_auth_token"]
        service = client.app.state.context.auth  # type: ignore[attr-defined]
        original = service.resolve

        def resolve_then_race(db: Any, token: Any, **kw: Any) -> Any:
            row = original(db, token, **kw)
            if row is not None and kw.get("stages") == ("pre_auth",):
                table = OperatorSession.__table__
                if race == "revoked":
                    db.execute(
                        table.update()
                        .where(table.c.id == row.id)
                        .values(revoked_at=datetime.now(UTC))
                    )
                else:
                    db.execute(table.delete().where(table.c.id == row.id))
            return row

        monkeypatch.setattr(service, "resolve", resolve_then_race)
        good = fresh_code(client, client.operator.secret)  # type: ignore[attr-defined]
        r = client.post(f"{API}/auth/totp", json={"pre_auth_token": pre_auth, "code": good})
        assert r.status_code == 401 and r.json() == {"error": "invalid_pre_auth"}
        assert COOKIE not in r.headers.get("set-cookie", "")

    def test_replayed_code_is_refused(self, make_client: Any) -> None:
        client = make_client()
        secret = client.operator.secret  # type: ignore[attr-defined]
        client.cookies.clear()
        code = fresh_code(client, secret)
        first = login(client).json()["pre_auth_token"]
        assert (
            client.post(
                f"{API}/auth/totp", json={"pre_auth_token": first, "code": code}
            ).status_code
            == 200
        )
        client.cookies.clear()
        second = login(client).json()["pre_auth_token"]
        r = client.post(f"{API}/auth/totp", json={"pre_auth_token": second, "code": code})
        assert r.json() == {"error": "invalid_code"}

    def test_two_concurrent_requests_cannot_both_accept_one_step(self, make_client: Any) -> None:
        """R3-3: both requests read the old totp_last_step before either commits; only the
        first conditional claim may win (a plain attribute write let both succeed)."""
        client = make_client()
        context = client.app.state.context  # type: ignore[attr-defined]
        auth = context.auth
        with context.database.session() as db:
            step = (db.scalars(select(Operator)).one().totp_last_step or 0) + 5
        with context.database.session() as first, context.database.session() as second:
            op_first = first.scalars(select(Operator)).one()
            op_second = second.scalars(select(Operator)).one()  # same stale view
            assert op_first.totp_last_step == op_second.totp_last_step < step
            assert auth._claim_step(first, op_first, step) is True
            first.commit()
            assert auth._claim_step(second, op_second, step) is False
            assert auth._claim_step(second, op_second, step - 1) is False  # older: refused too
        with context.database.session() as db:
            assert db.scalars(select(Operator)).one().totp_last_step == step

    def test_password_is_rehashed_when_parameters_change(self, make_client: Any) -> None:
        from argon2 import PasswordHasher

        client = make_client()
        context = client.app.state.context  # type: ignore[attr-defined]
        with context.database.session() as db:
            before = db.scalars(select(Operator)).one().password_hash
        passwords.set_hasher(PasswordHasher(time_cost=2, memory_cost=8, parallelism=1))
        client.cookies.clear()
        assert login(client).status_code == 200
        with context.database.session() as db:
            after = db.scalars(select(Operator)).one().password_hash
        assert after != before and "t=2" in after


class TestLockoutAndRateLimits:
    def test_threshold_failures_lock_the_operator(self, make_client: Any) -> None:
        client = make_client()
        client.cookies.clear()
        context = client.app.state.context  # type: ignore[attr-defined]
        context.auth.limiter._per_minute = 1000  # isolate the per-user lock from the IP limit
        for _ in range(LOCK_THRESHOLD - 1):
            assert login(client, "wrong-password-value").status_code == 401
        # below the threshold the right password still works
        assert login(client).status_code == 200
        client.cookies.clear()
        for _ in range(LOCK_THRESHOLD):
            assert login(client, "wrong-password-value").status_code == 401
        locked = login(client)  # the right password, but locked: same generic answer
        assert locked.status_code == 401 and locked.json() == {"error": "invalid_credentials"}
        with context.database.session() as db:
            op = db.scalars(select(Operator)).one()
            assert op.lockouts == 1 and op.locked_until is not None
            remaining = op.locked_until - datetime.now(UTC)
        assert LOCK_BASE - timedelta(seconds=5) < remaining <= LOCK_BASE
        set_clock(client, datetime.now(UTC) + LOCK_BASE + timedelta(seconds=1))
        assert login(client).status_code == 200  # the lock expires

    def test_lock_grows_exponentially_to_24_hours(self) -> None:
        durations = [min(LOCK_BASE * 2**n, timedelta(hours=24)) for n in range(10)]
        assert durations[0] == timedelta(minutes=15) and durations[1] == timedelta(minutes=30)
        assert durations[-1] == timedelta(hours=24)

    def test_ip_rate_limit_answers_429_with_retry_after(self, make_client: Any) -> None:
        client = anonymous(make_client)
        create_admin(client)
        codes = [login(client, "wrong-password-value").status_code for _ in range(11)]
        assert codes[:10] == [401] * 10 and codes[10] == 429
        limited = login(client)
        assert limited.status_code == 429 and int(limited.headers["retry-after"]) >= 1

    def test_limits_follow_the_proxy_supplied_client_ip(self, make_client: Any) -> None:
        """T-AUTH-20: the limit keys on the real client IP from the trusted proxy."""
        client = anonymous(make_client, trusted_proxies=("127.0.0.1",))
        create_admin(client)
        for _ in range(10):
            login_body = {"username": USERNAME, "password": "wrong-password-value"}
            client.post(
                f"{API}/auth/login", json=login_body, headers={"X-Forwarded-For": "198.51.100.7"}
            )
        blocked = client.post(f"{API}/auth/login", json={"username": "x", "password": "y"},
                              headers={"X-Forwarded-For": "198.51.100.7"})  # fmt: skip
        other = client.post(f"{API}/auth/login", json={"username": "x", "password": "y"},
                            headers={"X-Forwarded-For": "198.51.100.8"})  # fmt: skip
        assert blocked.status_code == 429 and other.status_code == 401


class TestCsrf:
    def test_non_get_needs_the_csrf_token(self, client: TestClient) -> None:
        token = client.headers.pop("X-CSRF-Token")
        assert client.post(f"{API}/ingest").json() == {"error": "csrf_failed"}
        bad = client.post(f"{API}/ingest", headers={"X-CSRF-Token": "0" * 64})
        assert bad.status_code == 403
        assert client.post(f"{API}/ingest", headers={"X-CSRF-Token": token}).status_code == 200

    def test_csrf_token_is_bound_to_the_session(self, make_client: Any) -> None:
        one, two = make_client(), make_client()
        assert one.headers["X-CSRF-Token"] != two.headers["X-CSRF-Token"]

    def test_session_endpoint_returns_the_token_but_no_secret(self, client: TestClient) -> None:
        body = client.get(f"{API}/auth/session").json()
        assert body["csrf_token"] == client.headers["X-CSRF-Token"]
        assert body["stage"] == "full" and body["credential_store"]["available"] is True
        assert body["recovery_codes_remaining"] == 10
        text = str(body)
        assert "password" not in text and "secret" not in text.replace("credential_store", "")


class TestEnrolment:
    def test_enrolment_only_session_can_reach_only_enrolment_routes(self, make_client: Any) -> None:
        client = anonymous(make_client)
        create_admin(client)
        first = login(client)
        assert first.json()["stage"] == "enrolment"
        client.headers["X-CSRF-Token"] = first.json()["csrf_token"]
        assert client.get(f"{API}/auth/session").status_code == 200
        assert client.get(f"{API}/overview").status_code == 401
        assert client.post(f"{API}/ingest").status_code == 401

    def test_enrolment_refused_from_outside_loopback_or_after_the_window(
        self, make_client: Any, settings: ApiSettings
    ) -> None:
        client = anonymous(make_client)
        create_admin(client)
        remote = TestClient(client.app, base_url=TEST_BASE_URL, client=("203.0.113.9", 4000),
                            headers={"Origin": TEST_ORIGIN})  # fmt: skip
        # Outside the admin network the refusal is the generic one (no password oracle, R3-2).
        assert login(remote).json() == {"error": "invalid_credentials"}
        set_clock(client, datetime.now(UTC) + timedelta(hours=24, seconds=1))
        assert login(client).json() == {"error": "enrolment_not_allowed"}

    def test_correct_password_from_outside_looks_like_a_wrong_one(self, make_client: Any) -> None:
        """R3-2: an un-enrolled admin's password must not be confirmable from the internet."""
        client = anonymous(make_client)
        create_admin(client)
        remote = TestClient(client.app, base_url=TEST_BASE_URL, client=("203.0.113.9", 4000),
                            headers={"Origin": TEST_ORIGIN})  # fmt: skip
        right, wrong = login(remote), login(remote, "wrong-password-value")
        assert (right.status_code, right.json()) == (wrong.status_code, wrong.json())
        assert (
            right.json() == {"error": "invalid_credentials"} and "set-cookie" not in right.headers
        )
        context = client.app.state.context  # type: ignore[attr-defined]
        with context.database.session() as db:
            refused = db.scalars(select(ConfigAuditEvent).where(
                ConfigAuditEvent.action == "auth.enrolment_refused")).one()  # fmt: skip
            assert refused.details == {"window_open": True, "admin_network": False}

    def test_admin_network_may_enrol(self, make_client: Any) -> None:
        client = anonymous(make_client, admin_networks=("10.77.0.0/24",))
        create_admin(client)
        peer = TestClient(client.app, base_url=TEST_BASE_URL, client=("10.77.0.5", 4000),
                          headers={"Origin": TEST_ORIGIN})  # fmt: skip
        assert login(peer).json()["stage"] == "enrolment"

    def test_wrong_confirmation_code_does_not_enrol(self, make_client: Any) -> None:
        client = anonymous(make_client)
        create_admin(client)
        csrf = login(client).json()["csrf_token"]
        client.headers["X-CSRF-Token"] = csrf
        assert client.post(f"{API}/auth/totp/enrol").status_code == 200
        bad = client.post(f"{API}/auth/totp/enrol/confirm", json={"code": "000000"})
        assert bad.json() == {"error": "invalid_code"}
        context = client.app.state.context  # type: ignore[attr-defined]
        with context.database.session() as db:
            assert db.scalars(select(Operator)).one().totp_enabled_at is None

    def test_store_unavailable_blocks_enrolment_and_admin_creation(self, make_client: Any,
                                                                   tmp_path: Any) -> None:  # fmt: skip
        client = anonymous(make_client, kek_file=tmp_path / "missing" / "kek_v1")
        context = client.app.state.context  # type: ignore[attr-defined]
        with (
            context.database.session() as db,
            pytest.raises(Exception, match="credential_store_unavailable"),
        ):
            context.auth.create_admin(db, USERNAME, PASSWORD)


class TestRecoveryCodes:
    def test_codes_are_50_bit_single_use_and_work_without_the_kek(self, make_client: Any) -> None:
        client = make_client()
        codes = client.operator.recovery_codes  # type: ignore[attr-defined]
        assert len(codes) == 10 and len(set(codes)) == 10
        assert all(re.fullmatch(r"[A-Z2-7]{5}-[A-Z2-7]{5}", c) for c in codes)
        context = client.app.state.context  # type: ignore[attr-defined]
        context.auth.close()
        context.auth._kek_file = None  # KEK unavailable from now on
        client.cookies.clear()
        pre = login(client).json()["pre_auth_token"]
        totp_attempt = client.post(
            f"{API}/auth/totp", json={"pre_auth_token": pre, "code": "123456"}
        )
        assert totp_attempt.status_code == 503  # TOTP fails closed, never skipped
        ok = client.post(f"{API}/auth/totp", json={"pre_auth_token": pre,
                                                  "recovery_code": codes[0].lower()})  # fmt: skip
        assert ok.status_code == 200 and ok.json()["recovery_codes_remaining"] == 9
        client.cookies.clear()
        pre = login(client).json()["pre_auth_token"]
        reused = client.post(
            f"{API}/auth/totp", json={"pre_auth_token": pre, "recovery_code": codes[0]}
        )
        assert reused.json() == {"error": "invalid_code"}
        with context.database.session() as db:
            events = db.scalars(select(ConfigAuditEvent).where(
                ConfigAuditEvent.action == "auth.recovery_code_used")).all()  # fmt: skip
            assert events and events[0].severity == "critical"

    def test_regeneration_needs_password_and_totp(self, client: TestClient) -> None:
        secret = client.operator.secret  # type: ignore[attr-defined]
        refused = client.post(f"{API}/auth/recovery-codes",
                              json={"password": "wrong-password-value", "code": "000000"})  # fmt: skip
        assert refused.status_code == 401
        fresh = client.post(f"{API}/auth/recovery-codes",
                            json={"password": PASSWORD, "code": fresh_code(client, secret)})  # fmt: skip
        assert fresh.status_code == 200 and len(fresh.json()["recovery_codes"]) == 10
        old = client.operator.recovery_codes  # type: ignore[attr-defined]
        assert not set(old) & set(fresh.json()["recovery_codes"])
        context = client.app.state.context  # type: ignore[attr-defined]
        with context.database.session() as db:
            assert len(db.scalars(select(OperatorRecoveryCode)).all()) == 10  # old set gone

    def test_reauth_hides_the_failed_factor_and_honours_the_lockout(
        self, client: TestClient
    ) -> None:
        """R3-1: with a stolen session, reauth is neither a password oracle nor lockout-free."""
        secret = client.operator.secret  # type: ignore[attr-defined]
        context = client.app.state.context  # type: ignore[attr-defined]
        context.auth.limiter._per_minute = 1000  # isolate the per-user lock from the IP limit
        context.auth.limiter._per_hour = 1000
        url = f"{API}/auth/recovery-codes"
        bad_password = client.post(url, json={"password": "wrong-password-value",
                                              "code": fresh_code(client, secret)})  # fmt: skip
        bad_code = client.post(url, json={"password": PASSWORD, "code": "000000"})
        assert bad_password.status_code == bad_code.status_code == 401
        assert bad_password.json() == bad_code.json() == {"error": "invalid_credentials"}
        for _ in range(LOCK_THRESHOLD - 2):  # LOCK_THRESHOLD failures in total lock the operator
            client.post(url, json={"password": "wrong-password-value", "code": "000000"})
        with context.database.session() as db:
            assert db.scalars(select(Operator)).one().locked_until is not None
        locked = client.post(url, json={"password": PASSWORD, "code": fresh_code(client, secret)})
        assert locked.status_code == 401 and locked.json() == {"error": "invalid_credentials"}
        with context.database.session() as db:
            assert len(db.scalars(select(OperatorRecoveryCode)).all()) == 10
            assert not db.scalars(select(OperatorRecoveryCode).where(
                OperatorRecoveryCode.used_at.is_not(None))).all()  # fmt: skip
        later = datetime.now(UTC) + LOCK_BASE + timedelta(seconds=1)
        set_clock(client, later)
        code = totp.code_at(secret, totp.current_step(later.timestamp()))
        unlocked = client.post(url, json={"password": PASSWORD, "code": code})
        assert unlocked.status_code == 200


class TestSessions:
    def test_logout_deletes_the_session(self, client: TestClient) -> None:
        assert client.post(f"{API}/auth/logout").status_code == 200
        assert client.get(f"{API}/overview").status_code == 401

    def test_sign_out_everywhere(self, make_client: Any) -> None:
        client = make_client()
        other = TestClient(client.app, base_url=TEST_BASE_URL, client=LOOPBACK_CLIENT,
                           headers={"Origin": TEST_ORIGIN})  # fmt: skip
        other.cookies = client.cookies
        assert client.post(f"{API}/auth/logout-all").json()["revoked"] >= 1
        assert other.get(f"{API}/overview").status_code == 401

    def test_idle_and_absolute_expiry(self, client: TestClient) -> None:
        now = datetime.now(UTC)
        set_clock(client, now + timedelta(minutes=29))
        assert client.get(f"{API}/overview").status_code == 200  # moves the idle expiry
        set_clock(client, now + timedelta(minutes=29 + 31))
        assert client.get(f"{API}/overview").status_code == 401

    def test_session_touch_is_throttled(self, client: TestClient) -> None:
        """AQ #16 / A2-06: the session row is written at most once per TOUCH_INTERVAL."""
        from sqlalchemy import select

        from maq_api.db.models import OperatorSession
        from maq_api.security.auth import TOUCH_INTERVAL

        database = client.app.state.context.database  # type: ignore[attr-defined]

        def seen() -> datetime:
            with database.session() as s:
                row = s.scalars(
                    select(OperatorSession)
                    .where(OperatorSession.stage == "full")
                    .order_by(OperatorSession.created_at.desc())
                ).first()
                assert row is not None
                return row.last_seen_at

        start = seen()
        base = datetime.now(UTC)
        set_clock(client, base + TOUCH_INTERVAL / 2)
        assert client.get(f"{API}/overview").status_code == 200
        assert seen() == start  # inside the interval: no write
        later = base + TOUCH_INTERVAL + timedelta(seconds=30)
        set_clock(client, later)
        assert client.get(f"{API}/overview").status_code == 200
        assert seen() == later  # past the interval: one write
        with database.session() as s:
            row = s.scalars(
                select(OperatorSession)
                .where(OperatorSession.stage == "full")
                .order_by(OperatorSession.created_at.desc())
            ).first()
            assert row is not None
            assert row.expires_at == min(later + timedelta(minutes=30), row.absolute_expires_at)
        set_clock(client, later + timedelta(seconds=5))
        assert client.get(f"{API}/overview").status_code == 200
        assert seen() == later

    def test_concurrent_touch_writes_once(self, client: TestClient) -> None:
        """AQ #16 QA: a request holding a stale copy of the row gets rowcount 0 and still a valid row."""
        from sqlalchemy import select

        from maq_api.db.models import OperatorSession
        from maq_api.security.auth import TOUCH_INTERVAL

        context = client.app.state.context  # type: ignore[attr-defined]
        token = client.cookies.get(COOKIE)
        later = datetime.now(UTC) + TOUCH_INTERVAL + timedelta(seconds=5)
        context.auth._clock = lambda: later
        with context.database.session() as stale, context.database.session() as first:
            stale_row = stale.scalars(
                select(OperatorSession).where(OperatorSession.stage == "full")
            ).first()
            assert stale_row is not None
            assert context.auth.resolve(first, token) is not None  # writes and commits below
            first.commit()
            again = context.auth.resolve(stale, token)
            assert again is not None and again.id == stale_row.id
        with context.database.session() as check:
            row = check.get(OperatorSession, stale_row.id)
            assert row is not None and row.last_seen_at == later

    def test_absolute_expiry_even_when_active(self, client: TestClient) -> None:
        now = datetime.now(UTC)
        for minutes in range(25, 12 * 60, 25):
            set_clock(client, now + timedelta(minutes=minutes))
            assert client.get(f"{API}/version").status_code == 200
        set_clock(client, now + timedelta(hours=12, seconds=1))
        assert client.get(f"{API}/version").status_code == 401

    def test_sessions_list(self, client: TestClient) -> None:
        sessions = client.get(f"{API}/auth/sessions").json()
        assert any(s["current"] for s in sessions) and all(len(s["id"]) == 8 for s in sessions)


class TestHostAdministration:
    def run_admin(self, settings: ApiSettings, *argv: str, answers: list[str]) -> int:
        import argparse

        from maq_api.security import admin_cli

        parser = argparse.ArgumentParser()
        admin_cli.add_parser(parser.add_subparsers(dest="command"))
        queue = list(answers)
        return admin_cli.run(parser.parse_args(["admin", *argv]), settings,
                             prompt=lambda _: queue.pop(0), out=lambda _: None)  # fmt: skip

    def test_reset_mfa_revokes_and_reopens_enrolment(
        self, make_client: Any, settings: ApiSettings
    ) -> None:
        client = make_client()
        assert self.run_admin(settings, "reset-mfa", "--username", USERNAME, answers=[]) == 0
        assert client.get(f"{API}/overview").status_code == 401  # every session revoked
        client.cookies.clear()
        assert login(client).json()["stage"] == "enrolment"
        context = client.app.state.context  # type: ignore[attr-defined]
        with context.database.session() as db:
            assert db.scalars(select(OperatorRecoveryCode)).all() == []
            event = db.scalars(select(ConfigAuditEvent).where(
                ConfigAuditEvent.action == "operator.mfa_reset")).one()  # fmt: skip
            assert event.severity == "critical"

    def test_admin_create_rules(
        self, make_client: Any, settings: ApiSettings, tmp_path: Any
    ) -> None:
        make_client(authenticated=False)  # migrates the database
        assert (
            self.run_admin(settings, "create", "--username", "ops", answers=["short", "short"]) == 2
        )
        assert (
            self.run_admin(
                settings, "create", "--username", "ops", answers=[PASSWORD, PASSWORD + "x"]
            )
            == 2
        )  # mismatch
        assert (
            self.run_admin(settings, "create", "--username", "ops", answers=[PASSWORD, PASSWORD])
            == 0
        )
        assert (
            self.run_admin(settings, "create", "--username", "OPS", answers=[PASSWORD, PASSWORD])
            == 2
        )
        no_kek = replace(settings, kek_file=tmp_path / "none" / "kek_v1")
        assert (
            self.run_admin(no_kek, "create", "--username", "two", answers=[PASSWORD, PASSWORD]) == 2
        )

    def test_reset_password_revokes_sessions(self, make_client: Any, settings: ApiSettings) -> None:
        client = make_client()
        new = "another-synthetic-password-02"
        assert (
            self.run_admin(settings, "reset-password", "--username", USERNAME, answers=[new, new])
            == 0
        )
        assert client.get(f"{API}/overview").status_code == 401
        client.cookies.clear()
        assert login(client).status_code == 401 and login(client, new).status_code == 200


class TestAuditAndExposure:
    def test_audit_chain_is_intact_and_holds_no_secrets(self, make_client: Any) -> None:
        client = make_client()
        client.cookies.clear()
        login(client, "wrong-password-value")
        context = client.app.state.context  # type: ignore[attr-defined]
        codes = client.operator.recovery_codes  # type: ignore[attr-defined]
        secret = totp.b32(client.operator.secret)  # type: ignore[attr-defined]
        with context.database.session() as db:
            report = verify_chain(db)
            text = " ".join(
                f"{e.summary} {e.details}" for e in db.scalars(select(ConfigAuditEvent))
            )
        assert report.ok and report.events >= 4
        for value in (PASSWORD, "wrong-password-value", secret, *codes):
            assert value not in text

    def test_audit_rows_cannot_be_changed(self, client: TestClient) -> None:
        context = client.app.state.context  # type: ignore[attr-defined]
        with pytest.raises(RuntimeError, match="append-only"), context.database.session() as db:
            db.scalars(select(ConfigAuditEvent)).first().summary = "edited"  # type: ignore[union-attr]
            db.flush()

    def test_failure_storm_delay_runs_after_the_commit(self, client: TestClient,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
        # R3 A-4: the 1 s global failure delay used to sleep inside the DB transaction (on
        # SQLite that holds the write lock). Now the failure is committed first.
        import time

        context = client.app.state.context  # type: ignore[attr-defined]
        monkeypatch.setattr(context.auth.limiter, "failure", lambda: (1.0, False))
        seen: list[tuple[float, int]] = []

        def sleep(seconds: float) -> None:
            with context.database.session() as db:  # a separate session sees the failure
                rows = db.scalars(select(ConfigAuditEvent).where(
                    ConfigAuditEvent.action == "auth.login_failed")).all()  # fmt: skip
            seen.append((seconds, len(rows)))

        monkeypatch.setattr(time, "sleep", sleep)
        response = login(client, "wrong-password-value")
        assert response.status_code == 401 and response.json() == {"error": "invalid_credentials"}
        assert seen == [(1.0, 1)]

    def test_raw_sql_cannot_change_or_delete_audit_rows(self, client: TestClient) -> None:
        # Migration 0004a (A-1): the database refuses it, not only the ORM listeners.
        from sqlalchemy import text
        from sqlalchemy.exc import DatabaseError

        context = client.app.state.context  # type: ignore[attr-defined]
        for statement in ("UPDATE config_audit_events SET summary = 'x' WHERE id = 1",
                          "DELETE FROM config_audit_events WHERE id = 1"):  # fmt: skip
            with (
                pytest.raises(DatabaseError, match="append-only"),
                context.database.engine.begin() as connection,
            ):
                connection.execute(text(statement))
        with context.database.session() as db:
            assert verify_chain(db).ok

    def test_tampering_is_detected(self, client: TestClient) -> None:
        # The table owner can drop the triggers; the hash chain still shows the edit.
        from sqlalchemy import text

        context = client.app.state.context  # type: ignore[attr-defined]
        with context.database.engine.begin() as connection:
            if connection.dialect.name == "postgresql":
                connection.execute(text("ALTER TABLE config_audit_events DISABLE TRIGGER USER"))
            else:
                connection.execute(text("DROP TRIGGER config_audit_events_no_update"))
            connection.execute(text("UPDATE config_audit_events SET summary = 'x' WHERE id = 1"))
        with context.database.session() as db:
            report = verify_chain(db)
        assert not report.ok and report.first_bad_id == 1

    def test_no_schema_exposes_ciphertext_or_secrets(self, make_client: Any) -> None:
        spec = str(make_client(enable_docs=True).get(f"{API}/openapi.json").json()).lower()
        for word in ("ciphertext", "nonce", "password_hash", "code_hash", "token_hash", "kek"):
            assert word not in spec, word

    def test_get_handlers_have_no_side_effects(self, client: TestClient) -> None:
        context = client.app.state.context  # type: ignore[attr-defined]
        with context.database.session() as db:
            before = db.scalars(select(ConfigAuditEvent)).all()
        for (method, path), _ in ROUTE_PERMISSIONS.items():
            if (
                method == "GET"
                and "stream" not in path
                and "docs" not in path
                and "openapi" not in path
            ):
                client.get(fill(path))
        with context.database.session() as db:
            assert len(db.scalars(select(ConfigAuditEvent)).all()) == len(before)


class TestBehindProxyReadiness:
    def test_ready_needs_an_admin_and_a_kek(self, make_client: Any, settings: ApiSettings) -> None:
        client = anonymous(make_client)
        none = auth_ready(settings)
        assert none[0] is False and "enrolment window" in none[1]
        create_admin(client)  # not enrolled yet, but inside the 24 h window: the bootstrap case
        assert auth_ready(settings) == (True, "ready")
        assert auth_ready(replace(settings, kek_file=None))[0] is False
        context = client.app.state.context  # type: ignore[attr-defined]
        with context.database.session() as db:  # the window lapses without enrolment
            db.scalars(select(Operator)).one().enrolment_expires_at = datetime.now(UTC) - timedelta(
                seconds=1
            )
        assert auth_ready(settings)[0] is False

    def test_serve_refusals_pass_when_everything_is_configured(self, make_client: Any,
                                                               settings: ApiSettings) -> None:  # fmt: skip
        make_client()
        proxied = replace(settings, allowed_hosts=("techi.example.org",), allowed_hosts_configured=True,
                          trusted_proxies=("10.77.1.2",), public_origin="https://techi.example.org",
                          secret_sources={}, session_key="k" * 32,
                          database_url_configured=True)  # fmt: skip
        reasons = cli.serve_refusals(proxied, host="0.0.0.0", behind_proxy=True, workers=1)
        # R5-B2: the test database is SQLite, and behind the proxy only PostgreSQL is allowed.
        # Everything else is configured, so that is the one remaining refusal (exact list).
        windows = "the KEK file mode cannot be checked on Windows (ADR-0015 §10)"
        assert [r for r in reasons if r != windows] == [
            "the database must be PostgreSQL behind the proxy (got sqlite)"
        ]
        assert any("SESSION_KEY" in r for r in cli.serve_refusals(
            replace(proxied, session_key=None), host="0.0.0.0", behind_proxy=True, workers=1))  # fmt: skip


def test_auth_service_never_accepts_a_bypass_flag() -> None:
    import inspect

    from maq_api.security import auth as module

    source = inspect.getsource(module).lower()
    for word in ("bypass", "disable_totp", "skip_totp", "no_mfa"):
        assert word not in source.replace("no bypass flag exists", "")
    assert "MAQ_API_DISABLE" not in inspect.getsource(AuthService)


def test_rate_limiter_memory_is_bounded_under_a_distributed_attack() -> None:
    from maq_api.security import ratelimit

    now = [0.0]
    limiter = ratelimit.RateLimiter(clock=lambda: now[0])
    for i in range(ratelimit.MAX_TRACKED_IPS * 3):
        now[0] += 0.001
        limiter.check(f"10.{i // 65536}.{(i // 256) % 256}.{i % 256}")
    assert len(limiter._attempts) <= ratelimit.MAX_TRACKED_IPS + 1
    for _ in range(10):  # the most recent attacker IP is still limited
        limiter.check("203.0.113.1")
    assert limiter.check("203.0.113.1") is not None


def test_concurrent_failures_are_all_counted(make_client: Any) -> None:
    """Review finding (v03.4.5): two failures computed from the same stale operator row must both count.
    The counter used to be a read-modify-write, so concurrent wrong passwords lost increments and the
    lockout threshold could be passed many times over."""
    from maq_api.db.models import Operator

    client = make_client(authenticated=False)
    ctx = client.app.state.context
    with ctx.database.session() as db:
        ctx.auth.create_admin(db, "racer", "synthetic-test-password-0001")
    db_a, db_b = ctx.database.session(), ctx.database.session()
    with db_a as a, db_b as b:
        op_a = a.scalars(select(Operator).where(Operator.username == "racer")).one()
        op_b = b.scalars(select(Operator).where(Operator.username == "racer")).one()
        assert op_a.failed_logins == op_b.failed_logins == 0  # both hold the same stale value
        ctx.auth._fail(a, op_a, "127.0.0.1", "auth.login_failed", reason="bad password")
        a.commit()
        ctx.auth._fail(b, op_b, "127.0.0.1", "auth.login_failed", reason="bad password")
        b.commit()
    with ctx.database.session() as db:
        assert (
            db.scalars(select(Operator).where(Operator.username == "racer")).one().failed_logins
            == 2
        )
