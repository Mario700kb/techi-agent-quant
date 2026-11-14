"""Phase 2 gateway rules: DEMO only, login never served, never public, writes still 403."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from maq_brokers import AccountNotAllowedError
from maq_brokers.gateway import Mt5GatewayBroker
from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from maq_mt5_gateway import cli
from maq_mt5_gateway.app import create_app, mask_login
from tests.fakes import mt5 as c
from tests.fakes.mt5_server import SimulatedTerminal

T0 = datetime(2026, 11, 14, 12, tzinfo=UTC)
TOKEN = "g" * 32
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def terminal(trade_mode: int = c.ACCOUNT_TRADE_MODE_DEMO) -> SimulatedTerminal:
    sim = SimulatedTerminal(now=T0)
    sim.add_symbol("EURUSD", bid=1.1, ask=1.1001)
    sim.add_symbol("XAUUSD.a", bid=2650.1, ask=2650.4, digits=2, point=0.01)
    sim.account = {**sim.account, "trade_mode": trade_mode, "login": 87654321}
    return sim


async def client_for(
    sim: SimulatedTerminal, **app_kwargs: Any
) -> tuple[httpx.AsyncClient, Mt5Broker]:
    broker = Mt5Broker(sim, clock=ManualClock(T0))
    await broker.connect()
    app = create_app(broker, token=TOKEN, **app_kwargs)
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://gw", headers=HEADERS
    )
    return client, broker


@pytest.fixture
async def demo() -> AsyncIterator[tuple[httpx.AsyncClient, SimulatedTerminal]]:
    sim = terminal()
    client, broker = await client_for(sim)
    yield client, sim
    await client.aclose()
    await broker.close()


class TestDemoGateway:
    async def test_account_never_carries_the_login(
        self, demo: tuple[httpx.AsyncClient, SimulatedTerminal]
    ) -> None:
        client, _ = demo
        account = (await client.get("/account")).json()
        assert account["login"] is None and account["kind"] == "demo"
        status = (await client.get("/status")).json()
        assert status["login_masked"] == "*****321"
        assert status["account_allowed"] is True and status["execution"] == "locked"
        assert "87654321" not in (await client.get("/status")).text

    async def test_symbols_list_and_suffix_search(
        self, demo: tuple[httpx.AsyncClient, SimulatedTerminal]
    ) -> None:
        client, _ = demo
        assert (await client.get("/symbols")).json()["symbols"] == ["EURUSD", "XAUUSD.a"]
        assert (await client.get("/symbols", params={"search": "xauusd"})).json()["symbols"] == [
            "XAUUSD.a"
        ]
        spec = (await client.get("/symbols/XAUUSD.a")).json()
        assert spec["digits"] == 2

    async def test_writes_are_still_403(
        self, demo: tuple[httpx.AsyncClient, SimulatedTerminal]
    ) -> None:
        client, sim = demo
        order = {
            "client_order_id": "maq-p2-1",
            "symbol": "EURUSD",
            "side": "BUY",
            "volume": 0.1,
            "sl": 1.09,
        }
        for response in (
            await client.post("/orders", json=order),
            await client.delete("/orders/maq-p2-1"),
            await client.post("/positions/1/close", json={"client_order_id": "x"}),
            await client.post("/positions/1/modify", json={"sl": 1.0}),
        ):
            assert response.status_code == 403
            assert response.json()["error"] == "execution_locked"
        assert sim.sent_requests == []


@pytest.mark.parametrize("mode", [c.ACCOUNT_TRADE_MODE_REAL, c.ACCOUNT_TRADE_MODE_CONTEST, 9])
async def test_non_demo_accounts_get_no_data(mode: int) -> None:
    sim = terminal(mode)
    client, broker = await client_for(sim)
    try:
        for path in (
            "/account",
            "/positions",
            "/ticks/EURUSD",
            "/symbols",
            "/trades/closed",
            "/symbols/EURUSD",
        ):
            response = await client.get(path)
            assert response.status_code == 423, path
            assert response.json()["error"] == "account_not_demo"
        status = (await client.get("/status")).json()
        assert status["account_allowed"] is False
        assert status["account_kind"] in ("real", "contest")  # unknown modes count as REAL
        order = {
            "client_order_id": "maq-p2-2",
            "symbol": "EURUSD",
            "side": "BUY",
            "volume": 0.1,
            "sl": 1.09,
        }
        assert (await client.post("/orders", json=order)).status_code == 403
        assert sim.sent_requests == []
    finally:
        await client.aclose()
        await broker.close()


async def test_an_account_switch_is_noticed() -> None:
    sim = terminal()
    client, broker = await client_for(sim, account_check_ttl=0.0)
    try:
        assert (await client.get("/positions")).status_code == 200
        sim.account = {**sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_REAL}
        assert (await client.get("/positions")).status_code == 423
    finally:
        await client.aclose()
        await broker.close()


async def test_the_client_raises_account_not_allowed() -> None:
    sim = terminal(c.ACCOUNT_TRADE_MODE_REAL)
    broker = Mt5Broker(sim, clock=ManualClock(T0))
    await broker.connect()
    app = create_app(broker, token=TOKEN)
    gateway = Mt5GatewayBroker(
        "http://gw", token=TOKEN, transport=httpx.ASGITransport(app=app), follow_events=False
    )
    try:
        with pytest.raises(AccountNotAllowedError) as raised:
            await gateway.connect()  # connect() reads /account
        assert raised.value.kind == "real"
    finally:
        await gateway.close()
        await broker.close()


async def test_the_client_reads_symbols_and_status(
    demo: tuple[httpx.AsyncClient, SimulatedTerminal],
) -> None:
    sim = terminal()
    broker = Mt5Broker(sim, clock=ManualClock(T0))
    await broker.connect()
    gateway = Mt5GatewayBroker(
        "http://gw", token=TOKEN, transport=httpx.ASGITransport(app=create_app(broker, token=TOKEN)),
        follow_events=False,
    )  # fmt: skip
    try:
        await gateway.connect()
        assert await gateway.available_symbols() == ["EURUSD", "XAUUSD.a"]
        assert (await gateway.status())["login_masked"] == "*****321"
        assert (await gateway.account()).login is None
    finally:
        await gateway.close()
        await broker.close()


@pytest.mark.parametrize(
    ("host", "ok"),
    [
        ("127.0.0.1", True), ("localhost", True), ("::1", True), ("192.168.1.20", True),
        ("10.0.0.5", True), ("172.16.4.2", True), ("100.101.102.103", True), ("fd12:3456::1", True),
        ("0.0.0.0", False), ("::", False), ("8.8.8.8", False), ("203.0.113.7", False),
        ("169.254.1.1", False), ("my-pc.local", False),
    ],
)  # fmt: skip
def test_bind_address_policy(host: str, ok: bool) -> None:
    assert (cli.bind_problem(host) is None) is ok


class TestCliStartup:
    @pytest.fixture(autouse=True)
    def token(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MAQ_GATEWAY_TOKEN", TOKEN)

    def test_refuses_a_public_bind(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert cli.main(["--host", "0.0.0.0"]) == 2
        assert "every interface" in capsys.readouterr().err

    def test_ssl_options_go_together(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert cli.main(["--ssl-certfile", "cert.pem"]) == 2

    def _patch_broker(self, monkeypatch: pytest.MonkeyPatch, sim: SimulatedTerminal) -> list[Any]:
        import uvicorn

        import maq_brokers.mt5 as mt5_module

        served: list[Any] = []
        real = mt5_module.Mt5Broker
        monkeypatch.setattr(mt5_module, "Mt5Broker", lambda **_: real(sim, clock=ManualClock(T0)))

        async def fake_serve(self: Any, sockets: Any = None) -> None:
            served.append(self.config)

        monkeypatch.setattr(uvicorn.Server, "serve", fake_serve)
        return served

    def test_refuses_a_real_account_with_exit_3(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        served = self._patch_broker(monkeypatch, terminal(c.ACCOUNT_TRADE_MODE_REAL))
        assert cli.main([]) == 3
        assert "REAL account" in capsys.readouterr().err
        assert served == []

    def test_serves_a_demo_account_and_logs_only_a_masked_login(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        served = self._patch_broker(monkeypatch, terminal())
        assert cli.main(["--host", "100.64.1.2"]) == 0
        out = capsys.readouterr().out
        assert "*****321" in out and "87654321" not in out
        assert served and served[0].host == "100.64.1.2" and served[0].access_log is False


def test_mask_login() -> None:
    assert mask_login(None) is None
    assert mask_login(12345) == "**345"
