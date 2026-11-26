"""v03.4.8 gateway: no stale account snapshot authorizes anything, and the start-up is verified.

* Every data request reads the account fresh (no cached kind), within ``account_read_timeout``;
  an account that cannot be read in time refuses the request (502) and ``/status`` says so.
* A ``--login`` bootstrap the terminal does not report exactly never serves data: the CLI refuses
  to start (exit 2) or, with the admin route, starts ``degraded`` and never restores to it.

Synthetic accounts and passwords only; the terminal is ``tests.fakes.mt5_server``.
"""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from maq_mt5_gateway import app as gateway_app
from maq_mt5_gateway import cli
from maq_mt5_gateway.app import create_app
from tests.fakes import mt5 as c
from tests.fakes.mt5_server import SimulatedTerminal

T0 = datetime(2026, 11, 25, 12, tzinfo=UTC)
TOKEN = "g" * 32
ADMIN = "a" * 32
READ = {"Authorization": f"Bearer {TOKEN}"}
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN}"}
PASSWORD = "synthetic-demo-pass"


def terminal() -> SimulatedTerminal:
    sim = SimulatedTerminal(now=T0)
    sim.add_symbol("EURUSD", bid=1.1, ask=1.1001)
    sim.account = {**sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_DEMO, "login": 11111111,
                   "server": "MetaQuotes-Demo"}  # fmt: skip
    sim.add_account(11111111, "boot-pass", "MetaQuotes-Demo")
    sim.add_account(22222222, PASSWORD, "ICMarketsSC-Demo")
    return sim


async def make(sim: SimulatedTerminal, **kwargs: Any) -> tuple[httpx.AsyncClient, Mt5Broker]:
    broker = Mt5Broker(sim, clock=ManualClock(T0))
    await broker.connect()
    app = create_app(broker, token=TOKEN, **kwargs)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw",
                               headers=READ)  # fmt: skip
    return client, broker


class CountingAccountInfo:
    """Wraps ``account_info`` to count calls and optionally block them (a hung terminal)."""

    def __init__(self, sim: SimulatedTerminal) -> None:
        self.calls = 0
        self.block = threading.Event()
        self.release = threading.Event()
        self._original = sim.account_info
        sim.account_info = self  # type: ignore[method-assign]

    def __call__(self) -> Any:
        self.calls += 1
        if self.block.is_set():
            self.release.wait(10)
        return self._original()


class TestNoStaleAccountSnapshot:
    async def test_every_data_request_reads_the_account_fresh_by_default(self) -> None:
        sim = terminal()
        counter = CountingAccountInfo(sim)
        client, broker = await make(sim)  # default settings, as the CLI builds the app
        try:
            before = counter.calls
            for _ in range(3):
                assert (await client.get("/positions")).status_code == 200
            assert counter.calls - before >= 3  # one fresh read per request, never a cache
            sim.account = {**sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_REAL}
            refused = await client.get("/positions")  # the very next request, no 30 s window
            assert refused.status_code == 423 and refused.json()["error"] == "account_not_demo"
            assert (await client.get("/ticks/EURUSD")).status_code == 423
        finally:
            await client.aclose()
            await broker.close()

    async def test_an_account_that_cannot_be_read_in_time_refuses_data(self) -> None:
        sim = terminal()
        counter = CountingAccountInfo(sim)
        client, broker = await make(sim, account_read_timeout=0.2)
        try:
            assert (await client.get("/positions")).status_code == 200  # cached DEMO kind exists
            counter.block.set()  # the terminal stops answering account_info
            started = time.monotonic()
            refused = await client.get("/positions")
            assert time.monotonic() - started < 5  # bounded, never an indefinite wait
            assert refused.status_code == 502 and refused.json()["error"] == "broker_unavailable"
            assert "could not be read within 0.2s" in refused.json()["detail"]
            status = (await client.get("/status")).json()
            assert status["account_connected"] is False
            assert "could not be read" in status["detail"]
            counter.block.clear()
            counter.release.set()  # the terminal answers again: data is served again
            for _ in range(50):  # the queued reads drain on the single MT5 worker thread
                if (await client.get("/positions")).status_code == 200:
                    break
            assert (await client.get("/positions")).status_code == 200
        finally:
            counter.block.clear()
            counter.release.set()
            await client.aclose()
            await broker.close()

    def test_the_read_bound_must_be_sane(self) -> None:
        sim = terminal()
        for bad in (0, -1, 121):
            with pytest.raises(ValueError, match="account_read_timeout"):
                create_app(Mt5Broker(sim, clock=ManualClock(T0)), token=TOKEN,
                           account_read_timeout=bad)  # fmt: skip

    async def test_status_reports_whether_the_server_is_on_the_allowlist(self) -> None:
        sim = terminal()
        client, broker = await make(sim)
        try:
            status = (await client.get("/status")).json()
            assert status["server"] == "MetaQuotes-Demo" and status["server_allowed"] is True
            assert status["login_masked"] == "*****111" and status["account_kind"] == "demo"
            assert status["terminal"]["company"] == "MetaQuotes Ltd."  # api provenance source
            assert status["session"]["state"] == "idle"
            sim.account = {**sim.account, "server": "Other-Demo"}
            assert (await client.get("/status")).json()["server_allowed"] is False
        finally:
            await client.aclose()
            await broker.close()


class TestStartDegraded:
    async def test_nothing_is_served_until_a_verified_demo_login(self) -> None:
        sim = terminal()
        client, broker = await make(sim, admin_token=ADMIN,
                                    start_degraded="the bootstrap account was not verified")  # fmt: skip
        try:
            status = (await client.get("/status")).json()
            assert status["session"]["state"] == "degraded"
            for path in ("/account", "/positions", "/ticks/EURUSD", "/events"):
                refused = await client.get(path)
                assert refused.status_code == 423, path
                assert refused.json()["error"] == "account_degraded"
            ok = await client.post("/admin/session", headers=ADMIN_HEADERS,
                                   json={"login": 22222222, "password": PASSWORD,
                                         "server": "ICMarketsSC-Demo"})  # fmt: skip
            assert ok.status_code == 200, ok.text
            assert (await client.get("/status")).json()["session"]["state"] == "idle"
            assert (await client.get("/positions")).status_code == 200
        finally:
            await client.aclose()
            await broker.close()


class TestVerifiedBootstrap:
    @pytest.fixture
    def served(self, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
        import uvicorn

        import maq_brokers.mt5 as mt5_module

        self.sim = terminal()
        real = mt5_module.Mt5Broker
        monkeypatch.setattr(mt5_module, "Mt5Broker",
                            lambda **_: real(self.sim, clock=ManualClock(T0)))  # fmt: skip
        built: list[dict[str, Any]] = []
        original = gateway_app.create_app

        def spy(*args: Any, **kwargs: Any) -> Any:
            built.append(kwargs)
            return original(*args, **kwargs)

        monkeypatch.setattr(gateway_app, "create_app", spy)

        async def fake_serve(self: Any, sockets: Any = None) -> None:
            return None

        monkeypatch.setattr(uvicorn.Server, "serve", fake_serve)
        monkeypatch.setenv("MAQ_GATEWAY_TOKEN", TOKEN)
        monkeypatch.setenv("MAQ_MT5_PASSWORD", "boot-pass")
        monkeypatch.delenv("MAQ_GATEWAY_ADMIN_TOKEN", raising=False)
        return built

    def test_the_reported_bootstrap_account_is_kept_for_restores(
        self, served: list[dict[str, Any]]
    ) -> None:
        assert cli.main(["--login", "11111111", "--server", "MetaQuotes-Demo"]) == 0
        assert served[0]["start_degraded"] is None
        assert served[0]["bootstrap_account"] == (11111111, "boot-pass", "MetaQuotes-Demo")

    def test_another_account_without_the_admin_route_refuses_to_start(
        self, served: list[dict[str, Any]], capsys: pytest.CaptureFixture[str]
    ) -> None:
        # The terminal stayed on another DEMO account (e.g. MT5 kept its last login).
        self.sim.account = {**self.sim.account, "login": 55555555, "server": "ICMarketsSC-Demo"}
        assert cli.main(["--login", "11111111", "--server", "MetaQuotes-Demo"]) == 2
        err = capsys.readouterr().err
        assert "does not report the --login account" in err and "11111111" not in err
        assert served == []  # no app, nothing served

    def test_another_account_with_the_admin_route_starts_degraded(
        self, served: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:  # fmt: skip
        monkeypatch.setenv("MAQ_GATEWAY_ADMIN_TOKEN", ADMIN)
        self.sim.account = {**self.sim.account, "login": 55555555, "server": "ICMarketsSC-Demo"}
        assert cli.main(["--login", "11111111", "--server", "MetaQuotes-Demo"]) == 0
        assert "starts degraded" in capsys.readouterr().err
        assert served[0]["start_degraded"] is not None
        assert served[0]["bootstrap_account"] is None  # never restored to an unverified account

    def test_no_login_flag_keeps_the_terminal_account(self, served: list[dict[str, Any]]) -> None:
        assert cli.main([]) == 0
        assert served[0]["start_degraded"] is None and served[0]["bootstrap_account"] is None

    def test_a_real_account_still_exits_3(self, served: list[dict[str, Any]]) -> None:
        self.sim.account = {**self.sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_REAL}
        assert cli.main(["--login", "11111111", "--server", "MetaQuotes-Demo"]) == 3
        assert served == []
