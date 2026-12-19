"""Settings → MT5 accounts (ADR-0018 §5, plan F4), end to end with the real gateway app.

The api's ``GatewayAdmin`` talks to the gateway FastAPI app in-process (Starlette's test
transport); the gateway drives a simulated MT5 terminal. Synthetic accounts and passwords only.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import BrokerAccount, ConfigAuditEvent, Credential
from maq_api.services import mt5_accounts
from maq_api.services.mt5_accounts import GatewayAdmin, Mt5Reconciler
from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from maq_mt5_gateway.app import create_app as create_gateway
from tests.auth_support import PASSWORD, fresh_code
from tests.fakes import mt5 as c
from tests.fakes.mt5_server import SimulatedTerminal

API = "/api/v1/config/mt5-accounts"
TOKEN, ADMIN = "r" * 32, "a" * 32
T0 = datetime(2026, 11, 18, 12, tzinfo=UTC)
DEMO_PASS = "synthetic-demo-pass"
OTHER_PASS = "synthetic-other-pass"
SERVERS = frozenset({"Boot-Demo", "Mq-Demo", "Lying-Demo"})  # the DEMO allowlist of these tests


@pytest.fixture
def gateway() -> Iterator[tuple[SimulatedTerminal, TestClient]]:
    sim = SimulatedTerminal(now=T0)
    sim.add_symbol("EURUSD", bid=1.1, ask=1.1001)
    sim.account = {**sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_DEMO, "login": 10000001,
                   "server": "Boot-Demo"}  # fmt: skip
    sim.add_account(10000001, "boot-pass", "Boot-Demo")
    sim.add_account(20000002, DEMO_PASS, "Mq-Demo")
    sim.add_account(30000003, OTHER_PASS, "Mq-Demo")
    sim.add_account(40000004, DEMO_PASS, "Real-Srv", trade_mode=c.ACCOUNT_TRADE_MODE_REAL)
    # allowlisted by mistake, but the account is REAL: the post-login check must still refuse it
    sim.add_account(50000005, DEMO_PASS, "Lying-Demo", trade_mode=c.ACCOUNT_TRADE_MODE_REAL)
    broker = Mt5Broker(sim, clock=ManualClock(T0))
    asyncio.run(broker.connect())
    app = create_gateway(broker, token=TOKEN, admin_token=ADMIN, demo_servers=SERVERS,
                         bootstrap_account=(10000001, "boot-pass", "Boot-Demo"))  # fmt: skip
    with TestClient(app, base_url="http://gw") as client:
        yield sim, client


@pytest.fixture
def api(client: TestClient, gateway: tuple[SimulatedTerminal, TestClient]) -> TestClient:
    _, gw = gateway

    def forward(request: httpx.Request) -> httpx.Response:  # api -> the gateway app in-process
        answer = gw.request(request.method, request.url.path, headers=dict(request.headers),
                            content=request.content)  # fmt: skip
        return httpx.Response(answer.status_code, content=answer.content,
                              headers={"content-type": answer.headers.get("content-type", "")})  # fmt: skip

    context = client.app.state.context  # type: ignore[attr-defined]
    context.settings = replace(context.settings, mt5_demo_servers=SERVERS)
    context.gateway_admin = GatewayAdmin(url="http://gw", admin_token=ADMIN, read_token=TOKEN,
                                         transport=httpx.MockTransport(forward))  # fmt: skip
    context.mt5_reconciler = Mt5Reconciler(context.database, context.gateway_admin,
                                           lambda: context.auth.store(),
                                           transitions=context.mt5_transitions,
                                           allowed=lambda: SERVERS)  # fmt: skip
    return client


def reauth(client: TestClient) -> dict[str, str]:
    return {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]


def add(client: TestClient, login: str = "20000002", server: str = "Mq-Demo",
        password: str = DEMO_PASS, label: str = "Demo main") -> httpx.Response:  # fmt: skip
    return client.post(API, json={"label": label, "server": server, "login": login,
                                  "account_password": password, **reauth(client)})  # fmt: skip


def audit_dump(client: TestClient) -> str:
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        rows = db.scalars(select(ConfigAuditEvent)).all()
        return json.dumps([[r.action, r.summary, r.details] for r in rows])


class TestStore:
    def test_the_password_is_write_only_and_the_login_masked(self, api: TestClient) -> None:
        created = add(api)
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["login_masked"] == "*****002" and body["is_active"] is False
        assert body["status"] == "untested" and body["password"]["fingerprint"]
        texts = [created.text, api.get(API).text]
        for text in texts:
            assert DEMO_PASS not in text and "20000002" not in text
        dumped = audit_dump(api)
        assert DEMO_PASS not in dumped and "20000002" not in dumped
        assert "config.broker_account_created" in dumped and "credential.created" in dumped
        with api.app.state.context.database.session() as db:  # type: ignore[attr-defined]
            cred = db.scalars(select(Credential).where(Credential.kind == "mt5_password")).one()
            assert DEMO_PASS.encode() not in cred.ciphertext

    def test_writes_need_reauth_and_valid_values(self, api: TestClient) -> None:
        bare = api.post(API, json={"label": "x", "server": "Mq-Demo", "login": "20000002",
                                   "account_password": DEMO_PASS})  # fmt: skip
        assert bare.status_code == 403 and bare.json() == {"error": "reauth_required"}
        bad = api.post(API, json={"label": "x", "server": "Mq-Demo", "login": "12ab",
                                  "account_password": DEMO_PASS, **reauth(api)})  # fmt: skip
        assert bad.status_code == 422 and bad.json()["error"] == "invalid_login"
        assert add(api).status_code == 201
        assert add(api, label="again").json()["error"] == "account_exists"


class TestActivate:
    def test_activation_logs_the_gateway_into_the_demo_account(
        self, api: TestClient, gateway: tuple[SimulatedTerminal, TestClient]
    ) -> None:
        sim, _ = gateway
        first = add(api).json()
        second = add(api, login="30000003", password=OTHER_PASS, label="Demo two").json()
        on = api.post(f"{API}/{first['id']}/activate", json=reauth(api))
        assert on.status_code == 200, on.text
        assert on.json()["is_active"] is True and on.json()["status"] == "connected"
        assert on.json()["account_kind"] == "demo"
        assert sim.account is not None and sim.account["login"] == 20000002
        switched = api.post(f"{API}/{second['id']}/activate", json={})  # inside the 5-min window
        assert switched.status_code == 200 and switched.json()["is_active"] is True
        assert sim.account["login"] == 30000003
        accounts = {a["id"]: a for a in api.get(API).json()["accounts"]}
        assert accounts[first["id"]]["is_active"] is False  # one active account
        assert DEMO_PASS not in audit_dump(api) and OTHER_PASS not in audit_dump(api)

    def test_a_real_account_is_refused_and_never_active(
        self, api: TestClient, gateway: tuple[SimulatedTerminal, TestClient]
    ) -> None:
        sim, _ = gateway
        real = add(api, login="50000005", server="Lying-Demo", label="Real one").json()
        refused = api.post(f"{API}/{real['id']}/activate", json=reauth(api))
        assert refused.status_code == 409 and refused.json()["error"] == "login_rejected"
        assert refused.json()["is_active"] is False and refused.json()["status"] == "rejected"
        assert "DEMO only" in refused.json()["message"]
        assert sim.account is not None and sim.account["login"] == 10000001  # previous DEMO back
        with api.app.state.context.database.session() as db:  # type: ignore[attr-defined]
            assert mt5_accounts.active(db) is None
        assert "broker_account.refused" in audit_dump(api)

    def test_a_wrong_password_fails_without_echo(self, api: TestClient) -> None:
        wrong = add(api, password="not-the-password").json()
        failed = api.post(f"{API}/{wrong['id']}/activate", json=reauth(api))
        assert failed.status_code == 502 and failed.json()["error"] == "login_failed"
        assert failed.json()["is_active"] is False and "not-the-password" not in failed.text

    def test_without_the_admin_route_activation_is_refused(self, make_client: Any) -> None:
        client = make_client(mt5_demo_servers=SERVERS)
        created = add(client).json()
        refused = client.post(f"{API}/{created['id']}/activate", json=reauth(client))
        assert refused.status_code == 409 and refused.json()["error"] == "gateway_admin_unavailable"
        assert client.get(API).json()["gateway_admin"] is False

    def test_an_active_account_keeps_its_server_and_login(self, api: TestClient) -> None:
        account = add(api).json()
        active = api.post(f"{API}/{account['id']}/activate", json=reauth(api)).json()
        moved = api.put(f"{API}/{account['id']}", json={"version": active["version"],
                                                         "login": "30000003"})  # fmt: skip
        assert moved.status_code == 409 and moved.json()["error"] == "account_active"
        renamed = api.put(f"{API}/{account['id']}", json={"version": active["version"],
                                                           "label": "Renamed"})  # fmt: skip
        assert renamed.status_code == 200 and renamed.json()["label"] == "Renamed"
        stale = api.put(f"{API}/{account['id']}", json={"version": active["version"],
                                                         "label": "Again"})  # fmt: skip
        assert stale.status_code == 409 and stale.json()["error"] == "version_conflict"
        off = api.post(f"{API}/{account['id']}/deactivate", json={})
        assert off.json()["is_active"] is False
        gone = api.post(f"{API}/{account['id']}/delete", json={})
        assert gone.status_code == 200 and api.get(API).json()["accounts"] == []


    def test_the_account_type_is_declared_and_belongs_to_one_account(self, api: TestClient) -> None:
        """OD-47: MT5 does not report Standard or Raw Spread; the operator says it, and a changed login forgets it."""
        row = add(api).json()
        assert row["account_type"] is None

        def put(**change: Any) -> Any:
            answer = api.put(f"{API}/{row['id']}", json={"version": api.get(API).json()["accounts"][0]["version"], **reauth(api), **change})
            return answer if answer.status_code != 200 else answer.json()["account_type"]

        assert put(account_type="raw_spread") == "raw_spread" and put(label="Other name") == "raw_spread"
        assert put(account_type=None) is None and put(account_type="standard") == "standard"
        assert put(account_type="micro").status_code == 422
        assert put(login="30000009") is None


class TestReconcile:
    def test_the_active_account_is_restored_after_a_gateway_restart(
        self, api: TestClient, gateway: tuple[SimulatedTerminal, TestClient]
    ) -> None:
        sim, _ = gateway
        account = add(api).json()
        api.post(f"{API}/{account['id']}/activate", json=reauth(api))
        context = api.app.state.context  # type: ignore[attr-defined]
        now = [100.0]
        reconciler = Mt5Reconciler(context.database, context.gateway_admin,
                                   lambda: context.auth.store(), clock=lambda: now[0],
                                   transitions=context.mt5_transitions,
                                   allowed=lambda: SERVERS)  # fmt: skip
        assert reconciler.tick() == "ok"
        sim.login(10000001, "boot-pass", "Boot-Demo")  # a restart came back on another account
        assert reconciler.tick() == "connected"
        assert sim.account is not None and sim.account["login"] == 20000002
        assert reconciler.tick() == "ok"
        # A failing login backs off instead of retrying every tick.
        sim.accounts[20000002]["password"] = "changed-at-the-broker"
        sim.login(10000001, "boot-pass", "Boot-Demo")
        assert reconciler.tick() == "failed"
        assert reconciler.tick() == "waiting"
        now[0] += 61
        assert reconciler.tick() == "failed"
        now[0] += 61
        assert reconciler.tick() == "waiting"  # the wait doubled to 120 s
        logins = [call for call in sim.login_calls if call[0] == 20000002]
        assert len(logins) == 4  # activate, reconcile, two backed-off retries

    def test_a_row_left_failed_while_the_gateway_was_down_is_connected_again_once(
        self, api: TestClient, gateway: tuple[SimulatedTerminal, TestClient]
    ) -> None:
        """v03.4.9 (production, MT5 gateway restart): the reconcile failed while the gateway was
        unreachable, then the gateway came back ON the active account. The row must not stay
        "failed": it is connected again, with exactly one audit event and no login."""
        sim, _ = gateway
        account = add(api).json()
        api.post(f"{API}/{account['id']}/activate", json=reauth(api))
        context = api.app.state.context  # type: ignore[attr-defined]

        def down(_request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("gateway restarting")

        unreachable = GatewayAdmin(url="http://gw", admin_token=ADMIN, read_token=TOKEN,
                                   transport=httpx.MockTransport(down))  # fmt: skip
        reconciler = Mt5Reconciler(context.database, unreachable, lambda: context.auth.store(),
                                   transitions=context.mt5_transitions, allowed=lambda: SERVERS)  # fmt: skip
        assert reconciler.tick() == "unavailable"

        def row() -> BrokerAccount:
            with context.database.session() as db:
                found = db.get(BrokerAccount, account["id"])
                assert found is not None
                db.expunge(found)
                return found

        def reconnected() -> int:
            with context.database.session() as db:
                return len(db.scalars(select(ConfigAuditEvent).where(
                    ConfigAuditEvent.action == "broker_account.reconnected")).all())  # fmt: skip

        failed = row()
        assert (failed.status, failed.is_active) == ("failed", True) and failed.status_detail
        logins = len(sim.login_calls)
        reconciler._admin = context.gateway_admin  # the gateway is back, on the active account
        assert sim.account is not None and sim.account["login"] == 20000002
        assert reconciler.tick() == "ok"
        back = row()
        assert (back.status, back.status_detail, back.is_active) == ("connected", None, True)
        assert back.version == failed.version + 1 and back.last_success_at is not None
        assert back.last_checked_at is not None and back.last_checked_at >= failed.last_checked_at
        assert reconnected() == 1 and len(sim.login_calls) == logins  # no login was needed
        assert reconciler.tick() == "ok" and reconciler.tick() == "ok"
        assert reconnected() == 1 and row().version == back.version  # no event, no bump per tick
        assert api.get(API).json()["accounts"][0]["status"] == "connected"

    def test_no_active_account_means_nothing_to_do(self, api: TestClient) -> None:
        context = api.app.state.context  # type: ignore[attr-defined]
        assert context.mt5_reconciler.tick() == "idle"


def test_the_admin_token_must_differ_from_the_read_token(settings: Any, tmp_path: Any) -> None:
    from maq_api.settings import ApiSettings, SettingsError

    shared = tmp_path / "token"
    shared.write_text("x" * 32)
    with pytest.raises(SettingsError, match="ADMIN_TOKEN"):
        ApiSettings.from_env({"MAQ_GATEWAY_TOKEN_FILE": str(shared),
                              "MAQ_GATEWAY_ADMIN_TOKEN_FILE": str(shared)})  # fmt: skip


def test_an_active_row_must_be_demo_in_the_database(client: TestClient) -> None:
    """ck_broker_accounts_active_is_demo: even a direct write cannot store a REAL account as active."""
    from sqlalchemy.exc import IntegrityError

    context = client.app.state.context  # type: ignore[attr-defined]
    with pytest.raises(IntegrityError), context.database.session() as db:
        db.add(BrokerAccount(label="x", server="s", login="12345678", is_active=True,
                             account_kind="real", status="connected"))  # fmt: skip
        db.flush()


def test_the_broker_view_says_whether_the_terminal_is_managed(api: TestClient) -> None:

    context = api.app.state.context  # type: ignore[attr-defined]
    with context.database.session() as db:
        assert mt5_accounts.management(db, "*****002", "Mq-Demo") is None  # nothing stored yet
    first = add(api).json()
    second = add(api, login="30000003", password=OTHER_PASS, label="Demo two").json()
    with context.database.session() as db:
        state = mt5_accounts.management(db, "*****002", "Mq-Demo")
        assert state == {
            "state": "not_managed",
            "terminal_label": "Demo main",
            "active_label": None,
        }
    api.post(f"{API}/{second['id']}/activate", json=reauth(api))
    with context.database.session() as db:
        assert mt5_accounts.management(db, "*****003", "Mq-Demo")["state"] == "managed"  # type: ignore[index]
        moving = mt5_accounts.management(db, "*****002", "Mq-Demo")
        assert moving == {
            "state": "switching",
            "terminal_label": "Demo main",
            "active_label": "Demo two",
        }
        other = mt5_accounts.management(db, "*****999", "Elsewhere")
        assert other == {"state": "switching", "terminal_label": None, "active_label": "Demo two"}
    assert first["id"] != second["id"]
    assert "managed_account" in api.get("/api/v1/broker").json()
