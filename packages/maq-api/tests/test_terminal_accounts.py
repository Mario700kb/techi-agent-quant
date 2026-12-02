"""Multi-terminal account management through the existing MT5 account workflow (SYNTHETIC accounts only).

Two real gateway apps run in process: primary and ea-scalping, each with its own simulated terminal and admin token.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import BrokerAccount, Credential, TerminalAccountBinding, TradingTerminal
from maq_api.services.mt5_accounts import GatewayAdmin
from maq_api.services.terminal_accounts import TerminalAccounts
from maq_api.terminal_gateways import TerminalGatewayConfig
from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from maq_mt5_gateway.app import create_app as create_gateway
from tests.fakes import mt5 as c
from tests.fakes.mt5_server import SimulatedTerminal

from .test_mt5_accounts import API, DEMO_PASS, OTHER_PASS, SERVERS, T0, add, api, gateway, reauth  # noqa: F401

EA = "ea-scalping"
EA_TOKEN, EA_ADMIN = "e" * 32, "f" * 32
INVESTOR_PASS = "synthetic-investor-pass"


def forwarder(gw: TestClient) -> httpx.MockTransport:
    def forward(request: httpx.Request) -> httpx.Response:
        answer = gw.request(
            request.method, request.url.path, headers=dict(request.headers), content=request.content
        )
        return httpx.Response(answer.status_code, content=answer.content,
                              headers={"content-type": answer.headers.get("content-type", "")})  # fmt: skip

    return httpx.MockTransport(forward)


@pytest.fixture
def ea_gateway() -> Iterator[tuple[SimulatedTerminal, TestClient]]:
    sim = SimulatedTerminal(now=T0)
    sim.add_symbol("XAUUSD", bid=2650.1, ask=2650.4)
    sim.account = {
        **sim.account,
        "trade_mode": c.ACCOUNT_TRADE_MODE_DEMO,
        "login": 60000006,
        "server": "Mq-Demo",
    }
    sim.add_account(60000006, "ea-boot-pass", "Mq-Demo")
    sim.add_account(30000003, INVESTOR_PASS, "Mq-Demo")
    broker = Mt5Broker(sim, clock=ManualClock(T0))
    asyncio.run(broker.connect())
    app = create_gateway(broker, token=EA_TOKEN, admin_token=EA_ADMIN, demo_servers=SERVERS,
                         bootstrap_account=(60000006, "ea-boot-pass", "Mq-Demo"))  # fmt: skip
    with TestClient(app, base_url="http://gw-ea") as client:
        yield sim, client


@pytest.fixture
def multi(api: TestClient, ea_gateway: tuple[SimulatedTerminal, TestClient]) -> TestClient:  # noqa: F811
    _, gw = ea_gateway
    context = api.app.state.context  # type: ignore[attr-defined]
    with context.database.session() as db:
        db.add(
            TradingTerminal(
                id=EA, role="ea_scalping", label="EA (test)", environment="demo", installed=True
            )
        )
    config = TerminalGatewayConfig(EA, "http://gw-ea", EA_TOKEN, admin_token=EA_ADMIN)
    admin = GatewayAdmin(
        url="http://gw-ea", admin_token=EA_ADMIN, read_token=EA_TOKEN, transport=forwarder(gw)
    )
    context.terminal_accounts = TerminalAccounts({EA: config}, {EA: admin}, {EA: threading.Lock()})
    return api


def terminal(client: TestClient, action: str, body: dict[str, Any]) -> httpx.Response:
    return client.post(f"/api/v1/terminals/{EA}/{action}", json=body)


def test_investor_password_is_marked_rotatable_and_never_returned(multi: TestClient) -> None:
    created = multi.post(API, json={"label": "EA demo", "server": "Mq-Demo", "login": "30000003",
                                    "account_password": INVESTOR_PASS, "investor": True, **reauth(multi)})  # fmt: skip
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["password"]["mode"] == "investor" and body["terminal"] is None
    rotated = multi.put(f"{API}/{body['id']}/password", json={"account_password": OTHER_PASS, "investor": False,
                                                              **reauth(multi)})  # fmt: skip
    assert rotated.status_code == 200 and rotated.json()["password"]["mode"] == "master"
    for text in (created.text, rotated.text, multi.get(API).text):
        assert INVESTOR_PASS not in text and OTHER_PASS not in text
    with multi.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        kinds = sorted(
            r.kind
            for r in db.scalars(select(Credential).where(Credential.owner_type == "broker_account"))
        )
        assert kinds == [
            "mt5_investor_password",
            "mt5_password",
        ]  # the old one kept (deleted_at), never edited


def test_a_terminal_account_is_bound_and_logged_in_only_through_its_own_gateway(
    multi: TestClient,
    gateway: tuple[SimulatedTerminal, TestClient],  # noqa: F811
    ea_gateway: tuple[SimulatedTerminal, TestClient],
) -> None:
    primary_sim, _ = gateway
    ea_sim, _ = ea_gateway
    account = multi.post(API, json={"label": "EA demo", "server": "Mq-Demo", "login": "30000003",
                                    "account_password": INVESTOR_PASS, "investor": True, **reauth(multi)}).json()  # fmt: skip
    assert terminal(multi, "connect", reauth(multi)).json()["error"] == "account_not_bound"
    bound = terminal(
        multi, "account", {"account_id": account["id"], "reason": "D-1 ea account", **reauth(multi)}
    )
    assert bound.status_code == 200, bound.text
    assert (
        next(a for a in multi.get(API).json()["accounts"] if a["id"] == account["id"])["terminal"]
        == EA
    )
    # primary's activation refuses an account bound to another terminal: its password never reaches primary
    refused = multi.post(f"{API}/{account['id']}/activate", json=reauth(multi))
    assert refused.status_code == 409 and refused.json()["error"] == "account_bound_elsewhere"
    connected = terminal(multi, "connect", reauth(multi))
    assert connected.status_code == 200, connected.text
    assert (
        connected.json()["state"] == "connected"
        and "never authorizes trading" in connected.json()["trading"]
    )
    assert ea_sim.account["login"] == 30000003  # the ea terminal switched
    assert primary_sim.account["login"] == 10000001  # primary untouched
    with multi.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        row = db.get(BrokerAccount, account["id"])
        assert (
            row.is_active is False and row.status == "connected"
        )  # never primary's active account
    detail = multi.get(f"/api/v1/terminals/{EA}").json()
    assert (
        detail["account_management"]["mode"] == "binding"
        and detail["account_management"]["admin_route"] is True
    )
    assert not any(
        detail["permissions"]["effective"].values()
    )  # connection is not a trading permission
    gone = terminal(multi, "disconnect", {"reason": "rotate the account"})
    assert gone.status_code == 200 and gone.json()["unbound"] == account["id"]
    assert terminal(multi, "connect", reauth(multi)).json()["error"] == "account_not_bound"


def test_cross_terminal_real_and_primary_refusals(multi: TestClient) -> None:
    primary = add(multi).json()  # 20000002, activated on primary below
    assert multi.post(f"{API}/{primary['id']}/activate", json=reauth(multi)).status_code == 200
    shared = terminal(
        multi, "account", {"account_id": primary["id"], "reason": "share it", **reauth(multi)}
    )
    assert shared.status_code == 409 and shared.json()["error"] == "account_active_on_primary"
    real = multi.post(API, json={"label": "Real", "server": "Real-Srv", "login": "40000004",
                                 "account_password": DEMO_PASS, **reauth(multi)})  # fmt: skip
    assert real.status_code in (409, 422)  # the server is not on the DEMO allowlist: never stored
    to_primary = multi.post("/api/v1/terminals/primary/account",
                            json={"account_id": primary["id"], "reason": "x" * 5, **reauth(multi)})  # fmt: skip
    assert to_primary.status_code == 409 and to_primary.json()["error"] == "primary_uses_activation"


def test_without_an_admin_route_or_reauth_nothing_logs_in(multi: TestClient) -> None:
    context = multi.app.state.context  # type: ignore[attr-defined]
    account = multi.post(API, json={"label": "EA demo", "server": "Mq-Demo", "login": "30000003",
                                    "account_password": INVESTOR_PASS, "investor": True, **reauth(multi)}).json()  # fmt: skip
    assert (
        terminal(
            multi, "account", {"account_id": account["id"], "reason": "bind", **reauth(multi)}
        ).status_code
        == 200
    )
    context.terminal_accounts.admins[EA] = GatewayAdmin(
        url="http://gw-ea", admin_token=None, read_token=EA_TOKEN
    )
    no_admin = terminal(multi, "connect", reauth(multi))
    assert no_admin.status_code == 409 and no_admin.json()["error"] == "gateway_admin_unavailable"
    with context.database.session() as db:
        assert db.scalars(
            select(TerminalAccountBinding).where(TerminalAccountBinding.unbound_at.is_(None))
        ).one()
    wrong = terminal(multi, "connect", {"password": "wrong-password-xx", "code": "000000"})
    assert wrong.status_code in (401, 403)


def test_recovery_from_an_invalid_account_by_rotating_the_password(
    multi: TestClient,
    gateway: tuple[SimulatedTerminal, TestClient],  # noqa: F811
    ea_gateway: tuple[SimulatedTerminal, TestClient],
) -> None:
    from datetime import timedelta

    primary_sim, _ = gateway
    ea_sim, _ = ea_gateway
    clock = {"now": T0}
    context = multi.app.state.context  # type: ignore[attr-defined]
    context.terminal_accounts.clock = lambda: clock["now"]
    account = multi.post(API, json={"label": "EA demo", "server": "Mq-Demo", "login": "30000003",
                                    "account_password": "wrong-investor-pw", "investor": True, **reauth(multi)}).json()  # fmt: skip
    assert (
        terminal(
            multi, "account", {"account_id": account["id"], "reason": "D-1 ea", **reauth(multi)}
        ).status_code
        == 200
    )
    failed = terminal(multi, "connect", reauth(multi))
    assert failed.status_code == 502 and failed.json()["state"] == "failed"
    assert "30000003" not in failed.text and "wrong-investor-pw" not in failed.text
    assert (
        ea_sim.account["login"] == 60000006 and primary_sim.account["login"] == 10000001
    )  # nothing switched
    again = terminal(multi, "connect", reauth(multi))  # no uncontrolled retry
    assert again.status_code == 429 and again.json()["error"] == "login_cooldown"
    detail = multi.get(f"/api/v1/terminals/{EA}").json()["account_management"]
    assert detail["last_login"]["state"] == "failed" and detail["retry_after"]
    rotated = multi.put(f"{API}/{account['id']}/password", json={"account_password": INVESTOR_PASS, "investor": True,
                                                                 **reauth(multi)})  # fmt: skip
    assert rotated.status_code == 200 and rotated.json()["password"]["mode"] == "investor"
    clock["now"] = T0 + timedelta(seconds=61)
    ok = terminal(multi, "connect", reauth(multi))
    assert ok.status_code == 200 and ok.json()["state"] == "connected"
    assert ea_sim.account["login"] == 30000003 and primary_sim.account["login"] == 10000001
    # disconnecting ea never touches primary
    assert terminal(multi, "disconnect", {"reason": "maintenance"}).status_code == 200
    assert primary_sim.account["login"] == 10000001


def test_one_connect_routes_each_terminal_to_its_own_gateway(
    multi: TestClient,
    gateway: tuple[SimulatedTerminal, TestClient],  # noqa: F811
    ea_gateway: tuple[SimulatedTerminal, TestClient],
    tmp_path: Any,
) -> None:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    from maq_api.services.terminal_lifecycle import TerminalLifecycle

    primary_sim, _ = gateway
    ea_sim, _ = ea_gateway
    context = multi.app.state.context  # type: ignore[attr-defined]
    primary_account = add(multi).json()
    ea_account = multi.post(API, json={"label": "EA demo", "server": "Mq-Demo", "login": "30000003",
                                       "account_password": INVESTOR_PASS, "investor": True, **reauth(multi)}).json()  # fmt: skip
    # primary: the existing activation, through the single connect
    p = multi.post(
        f"{API}/{primary_account['id']}/connect", json={"terminal_id": "primary", **reauth(multi)}
    )
    assert (
        p.status_code == 200
        and primary_sim.account["login"] == 20000002
        and ea_sim.account["login"] == 60000006
    )
    # ea-scalping: bound automatically and logged in through ITS gateway (no lifecycle configured here)
    e = multi.post(f"{API}/{ea_account['id']}/connect", json={"terminal_id": EA, **reauth(multi)})
    assert (
        e.status_code == 200
        and e.json()["step"] == "gateway_login"
        and e.json()["state"] == "connected"
    )
    assert ea_sim.account["login"] == 30000003 and primary_sim.account["login"] == 20000002
    assert (
        next(a for a in multi.get(API).json()["accounts"] if a["id"] == ea_account["id"])[
            "terminal"
        ]
        == EA
    )
    # primary's active account can never be connected to ea-scalping
    shared = multi.post(
        f"{API}/{primary_account['id']}/connect", json={"terminal_id": EA, **reauth(multi)}
    )
    assert shared.status_code == 409 and shared.json()["error"] == "account_active_on_primary"
    # a stopped terminal: the same connect asks the host for the first login, sealed for the host
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    pub = tmp_path / "host.pub"
    pub.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM,
                                                 serialization.PublicFormat.SubjectPublicKeyInfo))  # fmt: skip
    context.terminal_lifecycle = TerminalLifecycle(str(tmp_path / "lc"), (EA,), public_key=str(pub))
    boot = multi.post(
        f"{API}/{ea_account['id']}/connect", json={"terminal_id": EA, **reauth(multi)}
    )
    assert boot.status_code == 202 and boot.json()["step"] == "first_login_requested", boot.text
    raw = (tmp_path / "lc" / f"{EA}.bootstrap").read_bytes()
    assert INVESTOR_PASS.encode() not in raw and b"30000003" not in raw
    # v03.7.3: a second click while the first login runs is refused (it would spend another broker authentication)
    again = multi.post(
        f"{API}/{ea_account['id']}/connect", json={"terminal_id": EA, **reauth(multi)}
    )
    assert again.status_code == 409 and again.json()["error"] == "connection_in_progress", (
        again.text
    )
    detail = multi.get(f"/api/v1/terminals/{EA}").json()
    assert (
        detail["connection"]["phase"] == "authenticating"
        and detail["connection"]["in_progress"] is True
    )
    assert detail["lifecycle"]["pending_action"] == "bootstrap"
    restart = terminal(multi, "restart", reauth(multi))
    assert restart.status_code == 409 and restart.json()["error"] == "connection_in_progress"


def test_a_verified_terminal_reconciles_its_accounts_last_login(
    multi: TestClient, ea_gateway: tuple[SimulatedTerminal, TestClient]
) -> None:
    """v03.7.3: a terminal logged in by the host showed "not logged in yet / never" while it was verified."""
    from datetime import timedelta

    from maq_api import terminals
    from maq_api.services.terminal_accounts import sync_observed_logins
    from maq_api.services.terminal_monitor import TerminalHealth

    context = multi.app.state.context  # type: ignore[attr-defined]
    account = multi.post(API, json={"label": "EA demo", "server": "Mq-Demo", "login": "30000003",
                                    "account_password": INVESTOR_PASS, "investor": True, **reauth(multi)}).json()  # fmt: skip
    assert (
        terminal(
            multi, "account", {"account_id": account["id"], "reason": "test bind", **reauth(multi)}
        ).status_code
        == 200
    )
    with context.database.session() as db:
        bound = terminals.binding(db, EA)
        assert bound is not None and db.get(BrokerAccount, account["id"]).status == "untested"
    now = T0 + timedelta(hours=1)
    health = TerminalHealth(EA, True, "terminal_monitor", state="connected", last_heartbeat_at=now,
                            identity={"server": "Mq-Demo", "login_masked": bound.login_masked,
                                      "company": "Synthetic Broker Ltd", "account_kind": "demo"})  # fmt: skip

    class Monitors:
        def __init__(self, h: TerminalHealth) -> None:
            self.h = h

        def configured(self) -> list[str]:
            return ["primary", EA]

        def health(self, terminal_id: str) -> TerminalHealth:
            if terminal_id == "primary":  # no active account here: primary's binding is left alone
                return TerminalHealth("primary", True, "market_monitor", state="disconnected")
            return self.h

    stale = TerminalHealth(EA, True, "terminal_monitor", state="connected", last_heartbeat_at=now - timedelta(hours=1),
                           identity=health.identity)  # fmt: skip
    assert sync_observed_logins(context.database, Monitors(stale), now=now) == {
        "primary": "no_active_account",
        EA: "stale",
    }
    other = TerminalHealth(EA, True, "terminal_monitor", state="connected", last_heartbeat_at=now,
                           identity={**(health.identity or {}), "login_masked": "*****999"})  # fmt: skip
    assert sync_observed_logins(context.database, Monitors(other), now=now)[EA] != "recorded"
    with context.database.session() as db:
        assert (
            db.get(BrokerAccount, account["id"]).status == "untested"
        )  # fail closed: nothing written
    assert sync_observed_logins(context.database, Monitors(health), now=now) == {
        "primary": "no_active_account",
        EA: "recorded",
    }
    assert sync_observed_logins(
        context.database, Monitors(health), now=now + timedelta(minutes=1)
    ) == {"primary": "no_active_account", EA: "unchanged"}
    health.last_heartbeat_at = now + timedelta(minutes=6)  # a fresh heartbeat 6 minutes later
    assert sync_observed_logins(
        context.database, Monitors(health), now=now + timedelta(minutes=6)
    ) == {"primary": "no_active_account", EA: "refreshed"}
    view = next(a for a in multi.get(API).json()["accounts"] if a["id"] == account["id"])
    assert (
        view["status"] == "connected" and view["account_kind"] == "demo" and view["last_success_at"]
    )
    assert view["status_detail"] == f"logged in on Mq-Demo (terminal {EA})"
    with context.database.session() as db:
        assert db.get(BrokerAccount, account["id"]).broker_company == "Synthetic Broker Ltd"


def test_primarys_binding_follows_its_activation_once_observed(
    multi: TestClient,
    gateway: tuple[SimulatedTerminal, TestClient],  # noqa: F811
) -> None:
    """v03.7.3: primary showed "no account bound" while its active DEMO account was live (operator request)."""
    from datetime import UTC, datetime, timedelta

    from maq_api import execution_ledger as ledger
    from maq_api.redaction import mask_login
    from maq_api.services.terminal_accounts import sync_observed_logins
    from maq_api.services.terminal_monitor import TerminalHealth

    context = multi.app.state.context  # type: ignore[attr-defined]
    account = add(multi).json()
    assert (
        multi.post(
            f"{API}/{account['id']}/connect", json={"terminal_id": "primary", **reauth(multi)}
        ).status_code
        == 200
    )
    now = datetime.now(UTC) + timedelta(minutes=1)
    seen = {"server": "Mq-Demo", "login_masked": mask_login("20000002"), "account_kind": "demo"}

    class Monitors:
        def __init__(self, identity: dict[str, str] | None, heartbeat: datetime) -> None:
            self.h = TerminalHealth("primary", True, "market_monitor", state="connected",
                                    last_heartbeat_at=heartbeat, identity=identity)  # fmt: skip

        def configured(self) -> list[str]:
            return ["primary"]

        def health(self, terminal_id: str) -> TerminalHealth:
            return self.h

    def live() -> str | None:
        with context.database.session() as db:
            row = ledger.live_binding(db, "primary")
            return None if row is None else row.account_id

    # not observed (another account, or a stale heartbeat): nothing is recorded
    assert sync_observed_logins(
        context.database, Monitors({**seen, "login_masked": "*****999"}, now), now=now
    ) == {"primary": "unverified"}
    assert sync_observed_logins(
        context.database, Monitors(seen, now - timedelta(hours=1)), now=now
    ) == {"primary": "unverified"}
    assert live() is None
    # observed live: the active account becomes primary's binding, and its status is reconciled like ea's
    assert sync_observed_logins(context.database, Monitors(seen, now), now=now)["primary"] in (
        "recorded",
        "refreshed",
        "unchanged",  # the activation itself has just recorded a successful login
    )
    assert live() == account["id"]
    view = next(a for a in multi.get(API).json()["accounts"] if a["id"] == account["id"])
    assert view["terminal"] == "primary" and view["status"] == "connected"
    detail = multi.get("/api/v1/terminals/primary").json()
    assert detail["binding"]["account_id"] == account["id"]
    # the same account on ea-scalping stays refused (one live terminal per account)
    shared = multi.post(f"{API}/{account['id']}/connect", json={"terminal_id": EA, **reauth(multi)})
    assert shared.status_code == 409
    # activation ended: the binding is closed (the terminal itself stays logged in)
    assert multi.post(f"{API}/{account['id']}/deactivate", json=reauth(multi)).status_code == 200
    later = now + timedelta(minutes=2)
    assert sync_observed_logins(context.database, Monitors(seen, later), now=later) == {
        "primary": "unbound"
    }
    assert live() is None
