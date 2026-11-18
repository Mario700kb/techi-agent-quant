"""ADR-0018 §5: POST /admin/session switches the terminal to a DEMO account, nothing else.

Synthetic accounts and passwords only.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from maq_mt5_gateway import cli
from maq_mt5_gateway.app import create_app
from tests.fakes import mt5 as c
from tests.fakes.mt5_server import SimulatedTerminal

T0 = datetime(2026, 11, 18, 12, tzinfo=UTC)
TOKEN = "g" * 32
ADMIN = "a" * 32
PASSWORD = "synthetic-demo-pass"


def terminal() -> SimulatedTerminal:
    sim = SimulatedTerminal(now=T0)
    sim.add_symbol("EURUSD", bid=1.1, ask=1.1001)
    sim.account = {**sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_DEMO, "login": 11111111,
                   "server": "Old-Demo"}  # fmt: skip
    sim.add_account(11111111, "old-pass", "Old-Demo")
    sim.add_account(22222222, PASSWORD, "New-Demo")
    sim.add_account(33333333, PASSWORD, "Real-Server", trade_mode=c.ACCOUNT_TRADE_MODE_REAL)
    return sim


async def make(
    sim: SimulatedTerminal, **kwargs: Any
) -> tuple[httpx.AsyncClient, Mt5Broker, list[int]]:
    broker = Mt5Broker(sim, clock=ManualClock(T0))
    await broker.connect()
    fatal: list[int] = []
    app = create_app(broker, token=TOKEN, admin_token=ADMIN, on_fatal=fatal.append, **kwargs)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw")
    return client, broker, fatal


def admin(login: int, server: str, password: str = PASSWORD) -> dict[str, Any]:
    return {"json": {"login": login, "password": password, "server": server},
            "headers": {"Authorization": f"Bearer {ADMIN}"}}  # fmt: skip


async def test_switches_to_a_demo_account_with_the_admin_token_only() -> None:
    sim = terminal()
    client, broker, fatal = await make(sim)
    read = {"Authorization": f"Bearer {TOKEN}"}
    refused = await client.post("/admin/session", json=admin(22222222, "New-Demo")["json"],
                                headers=read)  # fmt: skip
    assert refused.status_code == 401 and sim.login_calls == []  # the read token is not enough
    ok = await client.post("/admin/session", **admin(22222222, "New-Demo"))
    assert ok.status_code == 200, ok.text
    assert ok.json() == {"account_kind": "demo", "server": "New-Demo", "login_masked": "*****222",
                         "currency": "USD"}  # fmt: skip
    assert PASSWORD not in ok.text and "22222222" not in ok.text
    status = (await client.get("/status", headers=read)).json()
    assert status["login_masked"] == "*****222" and status["admin_session"] is True
    assert fatal == []
    await client.aclose()
    await broker.close()


async def test_a_wrong_password_is_reported_without_echo() -> None:
    sim = terminal()
    client, broker, _ = await make(sim)
    failed = await client.post("/admin/session", **admin(22222222, "New-Demo", "wrong-pass"))
    assert failed.status_code == 502 and failed.json()["error"] == "login_failed"
    assert "wrong-pass" not in failed.text
    await client.aclose()
    await broker.close()


async def test_a_real_account_is_undone_and_the_previous_demo_restored() -> None:
    sim = terminal()
    client, broker, fatal = await make(sim, bootstrap_account=(11111111, "old-pass", "Old-Demo"))
    refused = await client.post("/admin/session", **admin(33333333, "Real-Server"))
    assert refused.status_code == 423
    assert refused.json() == {"error": "account_not_demo", "account_kind": "real",
                              "restored_previous": True}  # fmt: skip
    assert sim.account is not None and sim.account["login"] == 11111111  # back on the DEMO account
    assert fatal == []
    await client.aclose()
    await broker.close()


async def test_a_real_account_without_a_previous_demo_stops_the_gateway() -> None:
    sim = terminal()
    client, broker, fatal = await make(sim)  # no bootstrap account to return to
    refused = await client.post("/admin/session", **admin(33333333, "Real-Server"))
    assert refused.status_code == 423 and refused.json()["restored_previous"] is False
    assert fatal == [3]  # exit 3: the supervisor writes the non-DEMO sentinel
    data = await client.get("/account", headers={"Authorization": f"Bearer {TOKEN}"})
    assert data.status_code == 423  # and no data is served for it meanwhile
    await client.aclose()
    await broker.close()


async def test_the_route_does_not_exist_without_an_admin_token() -> None:
    sim = terminal()
    broker = Mt5Broker(sim, clock=ManualClock(T0))
    await broker.connect()
    app = create_app(broker, token=TOKEN)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://gw"
    ) as client:
        assert (
            await client.post("/admin/session", **admin(22222222, "New-Demo"))
        ).status_code == 404
    await broker.close()


@pytest.mark.parametrize("admin_token", ["short", TOKEN])
def test_the_admin_token_must_be_long_and_separate(admin_token: str) -> None:
    sim = terminal()
    with pytest.raises(ValueError, match="admin token"):
        create_app(Mt5Broker(sim, clock=ManualClock(T0)), token=TOKEN, admin_token=admin_token)


def test_cli_refuses_an_admin_token_equal_to_the_read_token(monkeypatch: pytest.MonkeyPatch,
                                                            capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    monkeypatch.setenv("MAQ_GATEWAY_TOKEN", TOKEN)
    monkeypatch.setenv("MAQ_GATEWAY_ADMIN_TOKEN", TOKEN)
    assert cli.main([]) == 2
    assert "must be at least 16 characters and differ" in capsys.readouterr().err
