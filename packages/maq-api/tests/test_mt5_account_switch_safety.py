"""v03.4.8 MT5 account switch safety, end to end with the real gateway app and a simulated terminal.

* F-01: one account transition at a time, shared by the activation route and the reconciler;
  concurrency, the generation check, timeout, an interrupted switch, restart recovery.
* F-03: a failed activation is verified and rolled back (gateway and api side), else degraded:
  the market monitor and the analysis hold their data.
* F-04: the DEMO server allowlist and the target row are checked before the credential is read
  or decrypted; a refused credential never reaches the terminal; the read-only audit tool.

Synthetic accounts and passwords only.
"""

from __future__ import annotations

import asyncio
import io
import json
import threading
from collections.abc import Callable, Iterator
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import BrokerAccount, ConfigAuditEvent, Credential
from maq_api.security.envelope import SecretStore
from maq_api.services import mt5_accounts
from maq_api.services.account_transition import (
    AccountTransitions,
    TransitionBusy,
    TransitionState,
)
from maq_api.services.analysis import AnalysisError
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
A_PASS, B_PASS, REAL_PASS = "synthetic-a-pass", "synthetic-b-pass", "synthetic-real-pass"
SERVERS = frozenset({"Boot-Demo", "Mq-Demo", "Ic-Demo"})
REAL_SERVER = "Ic-Live-3"  # a live server: never on the allowlist


class Gateway:
    def __init__(self, sim: SimulatedTerminal, client: TestClient) -> None:
        self.sim, self.client = sim, client


@pytest.fixture
def gateway() -> Iterator[Gateway]:
    sim = SimulatedTerminal(now=T0)
    sim.add_symbol("EURUSD", bid=1.1, ask=1.1001)
    sim.account = {**sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_DEMO, "login": 10000001,
                   "server": "Boot-Demo"}  # fmt: skip
    sim.add_account(10000001, "boot-pass", "Boot-Demo")
    sim.add_account(20000002, A_PASS, "Mq-Demo")
    sim.add_account(30000003, B_PASS, "Ic-Demo")
    sim.add_account(40000004, REAL_PASS, REAL_SERVER, trade_mode=c.ACCOUNT_TRADE_MODE_REAL)
    # an allowlisted name whose account is REAL (a misconfigured allowlist): post-login check
    sim.add_account(50000005, REAL_PASS, "Lying-Demo", trade_mode=c.ACCOUNT_TRADE_MODE_REAL)
    broker = Mt5Broker(sim, clock=ManualClock(T0))
    asyncio.run(broker.connect())
    app = create_gateway(broker, token=TOKEN, admin_token=ADMIN,
                         demo_servers=SERVERS | {"Lying-Demo"},
                         bootstrap_account=(10000001, "boot-pass", "Boot-Demo"))  # fmt: skip
    with TestClient(app, base_url="http://gw") as client:
        yield Gateway(sim, client)


def wire(client: TestClient, gw: Gateway, *, api_servers: frozenset[str] = SERVERS) -> Any:
    def forward(request: httpx.Request) -> httpx.Response:  # api -> the gateway app in-process
        answer = gw.client.request(request.method, request.url.path,
                                   headers=dict(request.headers), content=request.content)  # fmt: skip
        return httpx.Response(answer.status_code, content=answer.content,
                              headers={"content-type": answer.headers.get("content-type", "")})  # fmt: skip

    context = client.app.state.context  # type: ignore[attr-defined]
    context.settings = replace(context.settings, mt5_demo_servers=api_servers)
    context.gateway_admin = GatewayAdmin(url="http://gw", admin_token=ADMIN, read_token=TOKEN,
                                         transport=httpx.MockTransport(forward))  # fmt: skip
    context.mt5_reconciler = Mt5Reconciler(context.database, context.gateway_admin,
                                           lambda: context.auth.store(),
                                           transitions=context.mt5_transitions,
                                           allowed=lambda: context.settings.mt5_demo_servers)  # fmt: skip
    return context


@pytest.fixture
def api(client: TestClient, gateway: Gateway) -> TestClient:
    wire(client, gateway)
    return client


def ctx(client: TestClient) -> Any:
    return client.app.state.context  # type: ignore[attr-defined]


def reauth(client: TestClient) -> dict[str, str]:
    return {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]


def add(client: TestClient, login: str, server: str, password: str, label: str) -> httpx.Response:
    return client.post(API, json={"label": label, "server": server, "login": login,
                                  "account_password": password, **reauth(client)})  # fmt: skip


def actions(client: TestClient) -> list[str]:
    with ctx(client).database.session() as db:
        return [
            r.action for r in db.scalars(select(ConfigAuditEvent).order_by(ConfigAuditEvent.id))
        ]


def store_legacy(client: TestClient, *, server: str, login: str, password: str,
                 label: str, kind: str | None = None) -> str:  # fmt: skip
    """A row stored before v03.4.8 (e.g. "ICMarkets real" on a live server), with its password."""
    context = ctx(client)
    with context.database.session() as db:
        account = mt5_accounts.create(db, None, context.auth.store()  # type: ignore[arg-type]
                                     , label=label,
                                      server=server, login=login, password=password,
                                      allowed=frozenset({server}))  # fmt: skip
        account.account_kind = kind
        return str(account.id)


@pytest.fixture
def decrypts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every MT5 password decryption (``SecretStore.use``) is recorded here."""
    seen: list[str] = []
    real = SecretStore.use

    def spy(self: SecretStore, sealed: Any) -> Any:
        if sealed.kind == mt5_accounts.KIND:  # MT5 passwords only (reauth decrypts TOTP)
            seen.append(sealed.owner_id)
        return real(self, sealed)

    monkeypatch.setattr(SecretStore, "use", spy)
    return seen


# =========================================================================== F-04
class TestCredentialBoundary:
    def test_a_server_off_the_allowlist_cannot_be_stored(self, api: TestClient) -> None:
        refused = add(api, "40000004", REAL_SERVER, REAL_PASS, "ICMarkets real")
        assert refused.status_code == 422 and refused.json()["error"] == "server_not_allowed"
        assert REAL_PASS not in refused.text
        with ctx(api).database.session() as db:
            assert (
                db.scalars(select(Credential).where(Credential.kind == "mt5_password")).all() == []
            )
            assert db.scalars(select(BrokerAccount)).all() == []
        updated = add(api, "20000002", "Mq-Demo", A_PASS, "Demo").json()
        moved = api.put(f"{API}/{updated['id']}", json={"version": updated["version"],
                                                        "server": REAL_SERVER})  # fmt: skip
        assert moved.status_code == 422 and moved.json()["error"] == "server_not_allowed"

    def test_a_stored_real_row_is_refused_before_the_password_is_read(
        self, api: TestClient, gateway: Gateway, decrypts: list[str]
    ) -> None:
        real = store_legacy(api, server=REAL_SERVER, login="40000004", password=REAL_PASS,
                            label="ICMarkets real")  # fmt: skip
        refused = api.post(f"{API}/{real}/activate", json=reauth(api))
        assert refused.status_code == 409 and refused.json()["error"] == "server_not_allowed"
        assert gateway.sim.login_calls == []  # the terminal never saw it
        assert decrypts == []  # and it was never decrypted
        with ctx(api).database.session() as db:
            row = db.get(BrokerAccount, real)
            assert row is not None and row.is_active is False
            cred = db.get(Credential, row.credential_id)
            assert cred is not None and cred.last_used_at is None  # not even looked up
        assert "broker_account.login_refused" in actions(api)
        assert ctx(api).mt5_transitions.state is TransitionState.IDLE  # nothing was touched
        assert "40000004" not in json.dumps(actions(api)) and REAL_PASS not in refused.text

    def test_a_row_reported_real_once_is_never_decrypted_again(
        self, api: TestClient, gateway: Gateway, decrypts: list[str]
    ) -> None:
        row = store_legacy(api, server="Ic-Demo", login="30000003", password=B_PASS,
                           label="Was real", kind="real")  # fmt: skip
        refused = api.post(f"{API}/{row}/activate", json=reauth(api))
        assert refused.status_code == 409 and refused.json()["error"] == "account_not_demo"
        assert gateway.sim.login_calls == [] and decrypts == []

    def test_run_login_rechecks_the_allowlist_before_decrypting(self) -> None:
        used: list[object] = []
        store = SimpleNamespace(use=lambda sealed: used.append(sealed))
        admin = SimpleNamespace(configured=True, login=lambda *a: pytest.fail("sent"))
        request = mt5_accounts.LoginRequest("x", 40000004, REAL_SERVER, object())  # type: ignore[arg-type]
        outcome = mt5_accounts.run_login(admin, store, request, SERVERS)  # type: ignore[arg-type]
        assert outcome.state == "refused" and used == []

    def test_the_gateway_refuses_a_server_the_api_was_misconfigured_to_allow(
        self, client: TestClient, gateway: Gateway, decrypts: list[str]
    ) -> None:
        wire(client, gateway, api_servers=SERVERS | {REAL_SERVER})  # the api's list is wrong
        real = add(client, "40000004", REAL_SERVER, REAL_PASS, "ICMarkets real").json()
        refused = client.post(f"{API}/{real['id']}/activate", json=reauth(client))
        assert refused.status_code == 409 and refused.json()["error"] == "login_refused"
        assert gateway.sim.login_calls == []  # the gateway's own allowlist held
        assert decrypts == [real["id"]]  # (the spy works: the api's wrong list let it decrypt)
        assert REAL_PASS not in refused.text
        assert gateway.sim.account is not None and gateway.sim.account["login"] == 10000001

    def test_the_reconciler_never_logs_in_an_active_row_off_the_allowlist(
        self, api: TestClient, gateway: Gateway, decrypts: list[str]
    ) -> None:
        account = add(api, "20000002", "Mq-Demo", A_PASS, "Demo main").json()
        assert api.post(f"{API}/{account['id']}/activate", json=reauth(api)).status_code == 200
        context = ctx(api)
        context.settings = replace(context.settings, mt5_demo_servers=frozenset({"Ic-Demo"}))
        gateway.sim.login(10000001, "boot-pass", "Boot-Demo")  # the terminal moved meanwhile
        calls, seen = len(gateway.sim.login_calls), len(decrypts)
        assert context.mt5_reconciler.tick() == "refused"
        assert len(gateway.sim.login_calls) == calls and len(decrypts) == seen
        assert context.mt5_transitions.state is TransitionState.DEGRADED
        assert "broker_account.degraded" in actions(api)

    def test_the_audit_tool_lists_rows_off_the_allowlist_masked(self, api: TestClient) -> None:
        from maq_api import cli

        real = store_legacy(api, server=REAL_SERVER, login="40000004", password=REAL_PASS,
                            label="ICMarkets real")  # fmt: skip
        add(api, "20000002", "Mq-Demo", A_PASS, "Demo main")
        args = SimpleNamespace(action="audit-servers", json=True)
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli._mt5(args, ctx(api).settings)  # type: ignore[arg-type]
        text = out.getvalue()
        assert code == 1  # a live row off the allowlist
        report = json.loads(text)
        assert [r["id"] for r in report["off_allowlist"]] == [real]
        assert report["off_allowlist"][0]["login_masked"] == "*****004"
        assert report["off_allowlist"][0]["credential_stored"] is True
        assert "40000004" not in text and REAL_PASS not in text and "ciphertext" not in text
        # the operator deletes it through the supported Settings workflow ...
        assert api.post(f"{API}/{real}/delete", json=reauth(api)).status_code == 200
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli._mt5(SimpleNamespace(action="audit-servers", json=True), ctx(api).settings)  # type: ignore[arg-type]
        after = json.loads(out.getvalue())["off_allowlist"]
        assert code == 0 and after[0]["deleted"] is True and after[0]["credential_stored"] is False

    def test_the_list_marks_rows_off_the_allowlist(self, api: TestClient) -> None:
        store_legacy(api, server=REAL_SERVER, login="40000004", password=REAL_PASS,
                     label="ICMarkets real")  # fmt: skip
        body = api.get(API).json()
        assert body["demo_servers"] == sorted(SERVERS)
        assert [a["server_allowed"] for a in body["accounts"]] == [False]
        assert body["transition"]["state"] == "idle"


# =========================================================================== F-01
class TestOneTransitionAtATime:
    def test_the_reconciler_waits_and_a_second_activation_is_refused(
        self, api: TestClient, gateway: Gateway
    ) -> None:
        sim = gateway.sim
        a = add(api, "20000002", "Mq-Demo", A_PASS, "Demo main").json()
        b = add(api, "30000003", "Ic-Demo", B_PASS, "IC demo").json()
        assert api.post(f"{API}/{a['id']}/activate", json=reauth(api)).status_code == 200
        entered, release = threading.Event(), threading.Event()
        real_login = sim.login

        def slow_login(login: int, *args: Any, **kwargs: Any) -> bool:
            if login == 30000003:
                entered.set()
                release.wait(10)
            return real_login(login, *args, **kwargs)

        sim.login = slow_login  # type: ignore[method-assign]
        answers: list[httpx.Response] = []
        first = threading.Thread(target=lambda: answers.append(
            api.post(f"{API}/{b['id']}/activate", json={})))  # fmt: skip
        first.start()
        assert entered.wait(10)
        context = ctx(api)
        assert context.mt5_transitions.state is TransitionState.ACTIVATING
        # the audit's race: the reconciler would have logged the OLD account in here
        assert context.mt5_reconciler.tick() == "busy"
        second = api.post(f"{API}/{a['id']}/activate", json={})
        assert second.status_code == 409 and second.json()["error"] == "account_transition_busy"
        assert second.json()["transition"]["state"] == "activating"
        broker = api.get("/api/v1/broker").json()
        assert broker["account_transition"]["state"] == "activating"
        assert context.monitor.held() is not None  # analysis and PAPER see no live data now
        release.set()
        first.join(10)
        assert answers and answers[0].status_code == 200, answers[0].text if answers else None
        assert context.mt5_reconciler.tick() == "ok"  # the switch is not undone
        assert sim.account is not None and sim.account["login"] == 30000003
        assert [call for call in sim.login_calls if call[0] == 20000002] == [(20000002, "Mq-Demo")]
        with context.database.session() as db:
            assert mt5_accounts.active(db).id == b["id"]  # type: ignore[union-attr]
        assert context.mt5_transitions.state is TransitionState.IDLE

    def test_a_reconcile_that_looked_before_an_activation_ended_does_not_log_in(
        self, api: TestClient, gateway: Gateway
    ) -> None:
        a = add(api, "20000002", "Mq-Demo", A_PASS, "Demo main").json()
        assert api.post(f"{API}/{a['id']}/activate", json=reauth(api)).status_code == 200
        context = ctx(api)
        gateway.sim.login(10000001, "boot-pass", "Boot-Demo")
        real_status = context.gateway_admin.status

        def status_then_an_activation_ends() -> Any:
            answer = real_status()
            ticket = context.mt5_transitions.begin("activation", a["id"], "Demo main")
            ticket.finish(True)  # a whole activation ran between the look and the login
            return answer

        context.gateway_admin.status = status_then_an_activation_ends
        calls = len(gateway.sim.login_calls)
        assert context.mt5_reconciler.tick() == "busy"
        assert len(gateway.sim.login_calls) == calls

    def test_a_switch_that_never_finishes_times_out_degraded(self) -> None:
        now = [0.0]
        transitions = AccountTransitions(clock=lambda: now[0], timeout=420)
        ticket = transitions.begin("activation", "x", "X")
        with pytest.raises(TransitionBusy):
            transitions.begin("reconcile", "x", "X")
        now[0] = 421
        assert transitions.state is TransitionState.DEGRADED
        assert "did not finish within 420s" in str(transitions.hold_reason())
        assert ticket.finish(True) is None  # the lost op cannot claim success afterwards
        assert transitions.state is TransitionState.DEGRADED
        again = transitions.begin("reconcile", "x", "X")  # recovery is possible
        assert again.finish(True) is TransitionState.DEGRADED
        assert transitions.state is TransitionState.IDLE

    def test_an_interrupted_switch_ends_degraded_and_the_reconciler_recovers(
        self, api: TestClient, gateway: Gateway
    ) -> None:
        a = add(api, "20000002", "Mq-Demo", A_PASS, "Demo main").json()
        b = add(api, "30000003", "Ic-Demo", B_PASS, "IC demo").json()
        assert api.post(f"{API}/{a['id']}/activate", json=reauth(api)).status_code == 200
        context = ctx(api)
        good = context.gateway_admin

        class Boom(GatewayAdmin):
            def login(self, request: Any, password: str) -> Any:
                raise RuntimeError("worker cancelled")  # e.g. a cancelled thread, a bug

        context.gateway_admin = Boom(url="http://gw", admin_token=ADMIN, read_token=TOKEN)
        with context.database.session() as db:
            request = mt5_accounts.login_request(db, b["id"], SERVERS)
        ticket = context.mt5_transitions.begin("activation", b["id"], "IC demo")
        with pytest.raises(RuntimeError):
            mt5_accounts.switch_account(context.database, context.gateway_admin,
                                        context.auth.store(), SERVERS, ticket, request,
                                        label="IC demo", actor=None)  # fmt: skip
        assert context.mt5_transitions.state is TransitionState.DEGRADED  # never stuck
        assert "interrupted" in str(context.mt5_transitions.hold_reason())
        context.gateway_admin = good
        context.mt5_reconciler._admin = good
        assert context.mt5_reconciler.tick() == "ok"  # the terminal never left A
        assert context.mt5_transitions.state is TransitionState.IDLE
        assert "broker_account.recovered" in actions(api)

    def test_after_a_restart_data_is_held_until_the_terminal_is_on_the_active_row(
        self, api: TestClient, gateway: Gateway
    ) -> None:
        a = add(api, "20000002", "Mq-Demo", A_PASS, "Demo main").json()
        assert api.post(f"{API}/{a['id']}/activate", json=reauth(api)).status_code == 200
        gateway.sim.login(10000001, "boot-pass", "Boot-Demo")  # a gateway restart: bootstrap
        context = ctx(api)
        restarted = AccountTransitions()  # a new api process: the state starts idle ...
        context.mt5_transitions = restarted
        context.monitor.transition_hold = restarted.hold_reason
        reconciler = Mt5Reconciler(context.database, context.gateway_admin,
                                   lambda: context.auth.store(), transitions=restarted,
                                   allowed=lambda: SERVERS)  # fmt: skip
        # ... but the terminal is not on the database's active DEMO row: held
        assert context.account_hold("Boot-Demo", "*****001") == (
            "the terminal is not on the active DEMO account"
        )
        assert reconciler.tick() == "connected"  # reconciled to the DB's active DEMO row
        assert gateway.sim.account is not None and gateway.sim.account["login"] == 20000002
        assert context.account_hold("Mq-Demo", "*****002") is None


# =========================================================================== F-03
class TestFailedActivationRecovery:
    def test_a_failed_login_is_verified_back_on_the_previous_active_row(
        self, api: TestClient, gateway: Gateway
    ) -> None:
        gateway.sim.login_failure_disconnects = True  # like MT5: the old account logs out first
        a = add(api, "20000002", "Mq-Demo", A_PASS, "Demo main").json()
        b = add(api, "30000003", "Ic-Demo", "not-the-password", "IC demo").json()
        assert api.post(f"{API}/{a['id']}/activate", json=reauth(api)).status_code == 200
        failed = api.post(f"{API}/{b['id']}/activate", json={})
        assert failed.status_code == 502 and failed.json()["error"] == "login_failed"
        assert failed.json()["rollback"] == "verified"  # the gateway restored A; api verified it
        assert failed.json()["transition"]["state"] == "idle"
        assert gateway.sim.account is not None and gateway.sim.account["login"] == 20000002
        with ctx(api).database.session() as db:
            assert mt5_accounts.active(db).id == a["id"]  # type: ignore[union-attr]
        assert "broker_account.switch_rolled_back" in actions(api)
        assert "not-the-password" not in failed.text

    def test_the_api_restores_the_active_row_when_the_gateway_restored_another(
        self, api: TestClient, gateway: Gateway
    ) -> None:
        context = ctx(api)
        a = add(api, "20000002", "Mq-Demo", A_PASS, "Demo main").json()
        with context.database.session() as db:  # A active in the database; the gateway's
            row = db.get(BrokerAccount, a["id"])  # last good login is still its bootstrap
            assert row is not None
            row.account_kind, row.status, row.is_active = "demo", "connected", True
        b = add(api, "30000003", "Ic-Demo", "not-the-password", "IC demo").json()
        failed = api.post(f"{API}/{b['id']}/activate", json=reauth(api))
        assert failed.status_code == 502 and failed.json()["rollback"] == "restored"
        assert gateway.sim.account is not None and gateway.sim.account["login"] == 20000002
        assert context.mt5_transitions.state is TransitionState.IDLE

    def test_a_failed_rollback_degrades_and_holds_the_data_until_recovered(
        self, api: TestClient, gateway: Gateway
    ) -> None:
        sim = gateway.sim
        sim.login_failure_disconnects = True
        a = add(api, "20000002", "Mq-Demo", A_PASS, "Demo main").json()
        b = add(api, "30000003", "Ic-Demo", "not-the-password", "IC demo").json()
        assert api.post(f"{API}/{a['id']}/activate", json=reauth(api)).status_code == 200
        sim.accounts[20000002]["password"] = "changed-at-the-broker"  # A cannot come back
        failed = api.post(f"{API}/{b['id']}/activate", json={})
        assert failed.status_code == 502 and failed.json()["rollback"] == "failed"
        assert failed.json()["transition"]["state"] == "degraded"
        context = ctx(api)
        reason = context.mt5_transitions.hold_reason()
        assert reason is not None and "could not be restored" in reason
        assert context.monitor.held() == reason
        assert "broker_account.degraded" in actions(api)
        assert (
            gateway.client.get("/account", headers={"Authorization": f"Bearer {TOKEN}"}).status_code
            == 423
        )  # the gateway fails closed too
        with context.database.session() as db:  # A stays the active row; B never became it
            assert mt5_accounts.active(db).id == a["id"]  # type: ignore[union-attr]
        # the operator fixes the password at the broker; the reconciler recovers
        sim.accounts[20000002]["password"] = A_PASS
        assert context.mt5_reconciler.tick() == "connected"
        assert context.mt5_transitions.state is TransitionState.IDLE
        assert context.monitor.held() is None
        assert "broker_account.recovered" in actions(api)

    def test_a_real_answer_is_rolled_back_to_the_previous_active_row(
        self, client: TestClient, gateway: Gateway
    ) -> None:
        wire(client, gateway, api_servers=SERVERS | {"Lying-Demo"})  # both lists are wrong
        a = add(client, "20000002", "Mq-Demo", A_PASS, "Demo main").json()
        lying = add(client, "50000005", "Lying-Demo", REAL_PASS, "Lying").json()
        assert client.post(f"{API}/{a['id']}/activate", json=reauth(client)).status_code == 200
        refused = client.post(f"{API}/{lying['id']}/activate", json={})
        assert refused.status_code == 409 and refused.json()["error"] == "login_rejected"
        assert refused.json()["rollback"] == "verified"  # the post-login check + restore held
        assert gateway.sim.account is not None and gateway.sim.account["login"] == 20000002
        assert ctx(client).mt5_transitions.state is TransitionState.IDLE
        with ctx(client).database.session() as db:
            row = db.get(BrokerAccount, lying["id"])
            assert row is not None and row.account_kind == "real" and not row.is_active
        again = client.post(f"{API}/{lying['id']}/activate", json={})  # never decrypted again
        assert again.status_code == 409 and again.json()["error"] == "account_not_demo"


# =========================================================================== hold surfaces
class TestDataIsHeld:
    def test_the_monitor_holds_a_terminal_that_is_not_on_the_active_row(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        sim = SimulatedTerminal(now=datetime.now(UTC).replace(microsecond=0))
        sim.add_symbol("EURUSD", bid=1.08500, ask=1.08512)
        client = make_client(broker_factory=lambda: Mt5Broker(sim, clock=ManualClock(sim.now)))
        context = ctx(client)
        monitor = context.monitor
        asyncio.run(monitor.poll_once())
        assert monitor.snapshot.state.value == "connected"
        assert monitor.verdict("EURUSD").current
        with context.database.session() as db:
            db.add(BrokerAccount(label="Other", server="Sim-Demo", login="99999999",
                                 is_active=True, account_kind="demo", status="connected"))  # fmt: skip
        asyncio.run(monitor.poll_once())
        snap = monitor.snapshot
        assert snap.state.value == "disconnected"
        assert snap.detail == "the terminal is not on the active DEMO account"
        assert snap.positions is None and snap.specs == {} and snap.next_retry_at is None
        assert not monitor.verdict("EURUSD").current
        with context.database.session() as db:
            row = db.scalars(select(BrokerAccount)).one()
            row.login = "5001"  # the terminal's own account (Sim-Demo, login 5001)
        asyncio.run(monitor.poll_once())
        assert monitor.snapshot.state.value == "connected"

    def test_a_degraded_state_stops_paid_analysis_and_paper_quotes(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        sim = SimulatedTerminal(now=datetime.now(UTC).replace(microsecond=0))
        sim.add_symbol("EURUSD", bid=1.08500, ask=1.08512)
        client = make_client(broker_factory=lambda: Mt5Broker(sim, clock=ManualClock(sim.now)))
        context = ctx(client)
        asyncio.run(context.monitor.poll_once())
        assert context.monitor.verdict("EURUSD").current
        context.mt5_transitions.degrade("the terminal does not report the expected DEMO account")
        assert not context.monitor.verdict("EURUSD").current  # before the next poll already
        from maq_api.services.signal_paper import _fresh_quote

        assert _fresh_quote(context.monitor, "EURUSD") is None  # no PAPER price
        with pytest.raises(AnalysisError, match="degraded"):
            asyncio.run(context.analysis.market_context("EURUSD", "M15", "research"))
        asyncio.run(context.monitor.poll_once())
        assert context.monitor.snapshot.state.value == "disconnected"
        assert context.mt5_transitions.recover()
        asyncio.run(context.monitor.poll_once())
        assert context.monitor.snapshot.state.value == "connected"


def test_the_api_allowlist_setting_fails_closed(tmp_path: Any) -> None:
    from maq_api.settings import ApiSettings, SettingsError

    base = {"MAQ_HOME": str(tmp_path)}
    assert ApiSettings.from_env(base).mt5_demo_servers == frozenset(
        {"MetaQuotes-Demo", "ICMarketsSC-Demo"}
    )
    custom = ApiSettings.from_env({**base, "MAQ_MT5_DEMO_SERVERS": "MetaQuotes-Demo"})
    assert custom.mt5_demo_servers == frozenset({"MetaQuotes-Demo"})
    with pytest.raises(SettingsError, match="MAQ_MT5_DEMO_SERVERS"):
        ApiSettings.from_env({**base, "MAQ_MT5_DEMO_SERVERS": ""})
