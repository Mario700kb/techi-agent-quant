"""The Mac → Windows link against a fake gateway: the real maq-gateway app on a local socket,
backed by the simulated MT5 trade server.

Covers connection, broker symbol suffixes, specs, the login never reaching the
Mac, gateway loss (unavailable + backoff, not zeros), reconnection, the
endpoint policy and the step-by-step diagnostics.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import socket
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from maq_api.services.endpoint import check_gateway_url
from maq_api.services.market import MarketMonitor, resolve_symbol
from maq_brokers.gateway import Mt5GatewayBroker
from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from maq_mt5_gateway.app import create_app as create_gateway
from tests.fakes import mt5 as c
from tests.fakes.mt5_server import SimulatedTerminal

TOKEN = "fake-gateway-token-0123456789abcdef"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def make_terminal(trade_mode: int = c.ACCOUNT_TRADE_MODE_DEMO) -> SimulatedTerminal:
    sim = SimulatedTerminal(now=datetime.now(UTC).replace(microsecond=0))
    sim.add_symbol("XAUUSD.a", bid=2650.10, ask=2650.45, digits=2, point=0.01)
    sim.add_symbol("EURUSD", bid=1.08500, ask=1.08512)
    sim.account = {**sim.account, "trade_mode": trade_mode, "login": 99887766}
    return sim


@functools.cache
def warm_up() -> None:
    """Import, one thread at a time, everything that the gateway's thread and the polling client would otherwise import at the same
    moment for the first time: on GitHub that failed now and then inside the import system (KeyError 'uvicorn.protocols.http',
    'h11._connection', 'encodings.idna')."""

    async def main() -> None:
        broker = Mt5Broker(make_terminal(), clock=ManualClock(datetime.now(UTC)))
        await broker.connect()
        app = create_gateway(broker, token=TOKEN)
        uvicorn.Config(app).load()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://warm") as client:
            assert (await client.get("/health")).status_code == 200
        await broker.close()

    worker = threading.Thread(target=lambda: asyncio.run(main()))  # a test may already run a loop in this thread
    worker.start()
    worker.join()
    "x".encode("idna")
    with contextlib.suppress(httpx.HTTPError):
        httpx.get(f"http://127.0.0.1:{free_port()}/", timeout=0.5)  # nobody listens: it only loads the client's transport


class FakeGateway:
    """The real gateway app served by uvicorn in a background thread."""

    def __init__(self, sim: SimulatedTerminal, port: int, token: str = TOKEN) -> None:
        self.sim, self.port, self.token = sim, port, token
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> None:
        warm_up()
        ready = threading.Event()

        def run() -> None:
            async def main() -> None:
                broker = Mt5Broker(self.sim, clock=ManualClock(self.sim.now))
                await broker.connect()
                app = create_gateway(broker, token=self.token)
                config = uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning")
                self._server = uvicorn.Server(config)
                ready.set()
                await self._server.serve()
                await broker.close()

            asyncio.run(main())

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 60  # it returns as soon as the gateway answers; a busy CI machine may need long
        ready.wait(60)
        while time.monotonic() < deadline and self._thread.is_alive():  # a thread that died never answers
            try:
                if httpx.get(f"{self.url}/health", timeout=0.5).status_code == 200:
                    return
            except httpx.HTTPError:
                time.sleep(0.05)
        raise RuntimeError("fake gateway did not start")

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(5)


@pytest.fixture
def gateway() -> Iterator[FakeGateway]:
    fake = FakeGateway(make_terminal(), free_port())
    fake.start()
    yield fake
    fake.stop()


def poll(client: TestClient, force: bool = True) -> None:
    """Poll on one event loop per client, like the API's background task does."""
    monitor: MarketMonitor = client.app.state.context.monitor  # type: ignore[attr-defined]
    loop = getattr(client, "_poll_loop", None)
    if loop is None:
        loop = asyncio.new_event_loop()
        client._poll_loop = loop  # type: ignore[attr-defined]
    loop.run_until_complete(monitor.poll_once(force=force))


def connect(
    make_client: Callable[..., TestClient], gateway: FakeGateway, **extra: Any
) -> TestClient:
    client = make_client(gateway_url=gateway.url, gateway_token=TOKEN, gateway_timeout_seconds=2,
                         market_poll_seconds=2, **extra)  # fmt: skip
    poll(client)
    return client


class TestOverTheWire:
    def test_demo_account_quotes_with_broker_suffix_and_specs(
        self, make_client: Callable[..., TestClient], gateway: FakeGateway
    ) -> None:
        client = connect(make_client, gateway)
        broker = client.get("/api/v1/broker").json()
        assert broker["state"] == "connected", broker["detail"]
        assert broker["account"]["kind"] == "demo" and broker["account"]["origin"] == "demo"
        assert broker["account"]["login_masked"] == "*****766"
        assert broker["gateway_execution"] == "locked" and broker["gateway_reachable"] is True
        assert broker["endpoint_transport"] == "loopback"
        assert broker["endpoint_security"] == {"transport": "loopback", "encryption": "loopback",
                                               "certificate_check": None, "certificate_verified": None}  # fmt: skip
        assert broker["available_symbols"] == 2
        # terminal status from the gateway's /status (F1: shown on the MT5 page)
        assert broker["terminal_connected"] is True and broker["terminal_build"] == 6323
        assert (
            broker["terminal_ping_ms"] == 37.0 and broker["terminal_company"] == "MetaQuotes Ltd."
        )
        quotes = {q["instrument"]: q for q in client.get("/api/v1/market").json()["instruments"]}
        assert quotes["XAUUSD"]["broker_symbol"] == "XAUUSD.a"
        assert quotes["XAUUSD"]["bid"] == 2650.10 and quotes["XAUUSD"]["freshness"] == "fresh"
        assert quotes["GBPUSD"]["freshness"] == "unavailable"
        assert quotes["GBPUSD"]["error"] == "not offered by this broker"
        specs = {s["instrument"]: s for s in client.get("/api/v1/market/specs").json()}
        assert specs["XAUUSD"]["available"] and specs["XAUUSD"]["digits"] == 2
        assert (
            specs["XAUUSD"]["broker_symbol"] == "XAUUSD.a" and specs["XAUUSD"]["origin"] == "demo"
        )
        assert specs["GBPUSD"]["available"] is False
        for path in ("/api/v1/broker", "/api/v1/overview", "/api/v1/health", "/api/v1/events"):
            body = client.get(path).text
            assert "99887766" not in body and TOKEN not in body
        assert gateway.sim.sent_requests == []

    def test_bars_are_read_through_the_gateway_and_never_invented(
        self, make_client: Callable[..., TestClient], gateway: FakeGateway
    ) -> None:
        closes = [1.08 + i * 0.0001 for i in range(40)]
        gateway.sim.set_rates("EURUSD", closes)
        # the real gateway client over HTTP, opened on the app's own event loop (as in production,
        # where the monitor and the routes share uvicorn's loop)
        client = make_client(broker_factory=lambda: Mt5GatewayBroker(
            gateway.url, token=TOKEN, follow_events=False, timeout=2.0))  # fmt: skip
        client.post("/api/v1/gateway/diagnostics")
        body = client.get(
            "/api/v1/market/EURUSD/bars", params={"timeframe": "M15", "count": 20}
        ).json()
        assert body["available"] is True and body["detail"] is None, body["detail"]
        assert body["origin"] == "demo" and body["broker_symbol"] == "EURUSD"
        assert len(body["bars"]) == 20
        # completed bars only: the adapter leaves out the forming (last) bar
        assert body["bars"][-1]["close"] == pytest.approx(closes[-2])
        assert all(b["low"] <= min(b["open"], b["close"]) <= max(b["open"], b["close"]) <= b["high"]
                   for b in body["bars"])  # fmt: skip
        # not offered by the broker: unavailable with the reason, not an empty "chart"
        gbp = client.get("/api/v1/market/GBPUSD/bars").json()
        assert gbp["available"] is False and gbp["bars"] == [] and "not offered" in gbp["detail"]
        assert gbp["origin"] == "unavailable"
        # no rates on the terminal: the gateway's error is passed on, nothing is made up
        xau = client.get("/api/v1/market/XAUUSD/bars").json()
        assert xau["available"] is False and xau["bars"] == []
        assert (
            client.get("/api/v1/market/EURUSD/bars", params={"timeframe": "W1"}).status_code == 422
        )
        assert client.get("/api/v1/market/EURUSD/bars", params={"count": 5000}).status_code == 422
        # old history: no forming bar is invented
        assert body["forming"] is None
        # live ticks, read from the terminal at request time
        live = client.get("/api/v1/market/ticks").json()
        assert live["origin"] == "demo" and live["state"] == "connected"
        ticks = {t["instrument"]: t for t in live["ticks"]}
        assert ticks["EURUSD"]["available"] and ticks["EURUSD"]["bid"] == pytest.approx(1.085)
        assert ticks["XAUUSD"]["broker_symbol"] == "XAUUSD.a" and ticks["XAUUSD"]["ask"] == 2650.45
        assert ticks["GBPUSD"]["available"] is False and ticks["GBPUSD"]["bid"] is None
        assert ticks["GBPUSD"]["freshness"] == "unavailable"
        # MT-1: the chart names its source; nothing about the account type is guessed
        source = live["source"]
        assert source == body["source"] and source["terminal_id"] == "primary" and source["broker_server"]
        assert source["account_type"] is None and source["account_login_masked"].startswith("*****")
        assert gbp["source"] is None

    def test_an_old_tick_is_available_but_never_fresh(
        self, make_client: Callable[..., TestClient], gateway: FakeGateway, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from maq_api.routes import trading

        client = connect(make_client, gateway)
        real, noon = trading.classify, datetime(2031, 3, 5, 12, tzinfo=UTC)  # a weekday noon, whatever day it is today

        def states(age: timedelta) -> set[str]:
            monkeypatch.setattr(trading, "classify", lambda name, _, **kw: real(name, noon - age, now=noon, **kw))
            ticks = client.get("/api/v1/market/ticks").json()["ticks"]
            return {t["freshness"] for t in ticks if t["available"]}

        assert states(timedelta(seconds=3)) == {"fresh"} and states(timedelta(hours=2)) == {"stale"}

    def test_older_bars_come_before_the_shown_ones(self, make_client: Callable[..., TestClient], gateway: FakeGateway) -> None:
        gateway.sim.set_rates("EURUSD", [1.08 + 0.0001 * n for n in range(60)])
        client = make_client(broker_factory=lambda: Mt5GatewayBroker(
            gateway.url, token=TOKEN, follow_events=False, timeout=2.0))  # fmt: skip
        client.post("/api/v1/gateway/diagnostics")
        url, params = "/api/v1/market/EURUSD/bars", {"timeframe": "M15", "count": 10}
        newest = client.get(url, params=params).json()
        older = client.get(url, params={**params, "before": newest["bars"][0]["time"]}).json()
        assert older["available"] and len(older["bars"]) == 10 and older["forming"] is None and older["source"] == newest["source"]
        assert older["bars"][-1]["time"] < newest["bars"][0]["time"]
        assert client.get(url, params={**params, "before": "2031-01-01T00:00:00"}).json()["available"] is False

    def test_bars_of_a_switched_account_are_refused(self, make_client: Callable[..., TestClient], gateway: FakeGateway) -> None:
        """The terminal is asked after the reads: the monitor's own snapshot would still name the old account."""
        gateway.sim.set_rates("EURUSD", [1.08 + 0.0001 * n for n in range(60)])
        client = make_client(broker_factory=lambda: Mt5GatewayBroker(
            gateway.url, token=TOKEN, follow_events=False, timeout=2.0))  # fmt: skip
        client.post("/api/v1/gateway/diagnostics")  # opens the link on the app's own event loop
        url, params = "/api/v1/market/EURUSD/bars", {"timeframe": "M15", "count": 20}
        assert client.get(url, params=params).json()["available"] is True
        monitor = client.app.state.context.monitor  # type: ignore[attr-defined]
        gateway.sim.account = {**gateway.sim.account, "login": 11223344, "server": "Other-Demo"}
        body = client.get(url, params=params).json()
        assert body["available"] is False and body["source"] is None
        monitor.transition_hold = lambda: "an account switch is running"
        assert client.get(url, params=params).json()["detail"] == "an account switch is running"
        ticks = client.get("/api/v1/market/ticks").json()["ticks"]
        assert "fresh" not in {t["freshness"] for t in ticks}

    def test_the_account_gate_never_runs_on_the_event_loop(
        self, make_client: Callable[..., TestClient], gateway: FakeGateway
    ) -> None:
        """AQ #16: it reads the database; a busy pool must not cost a poll or block the loop."""
        import asyncio

        client = connect(make_client, gateway)
        monitor, seen = client.app.state.context.monitor, []  # type: ignore[attr-defined]

        def gate(server: str | None, login: str | None) -> None:
            with pytest.raises(RuntimeError):
                asyncio.get_running_loop()
            seen.append(server)

        monitor.account_gate = gate
        poll(client)
        assert len(seen) == 1 and monitor.snapshot.state.value in ("connected", "stale")
        assert gateway.sim.sent_requests == []

    def test_gateway_loss_is_unavailable_then_recovers(
        self, make_client: Callable[..., TestClient], gateway: FakeGateway
    ) -> None:
        client = connect(make_client, gateway)
        assert client.get("/api/v1/broker").json()["state"] == "connected"
        gateway.stop()
        poll(client)
        broker = client.get("/api/v1/broker").json()
        assert broker["state"] == "disconnected"
        assert broker["account"] is None or broker["account"]["age_seconds"] is not None
        assert broker["consecutive_failures"] == 1 and broker["next_retry_at"] is not None
        assert broker["last_ok_at"] is not None
        assert client.get("/api/v1/trading/positions").json()["available"] is False
        quotes = {q["instrument"]: q for q in client.get("/api/v1/market").json()["instruments"]}
        assert quotes["XAUUSD"]["freshness"] == "stale"  # kept from before, never presented as live
        poll(client)
        assert client.get("/api/v1/broker").json()["consecutive_failures"] == 2
        restarted = FakeGateway(make_terminal(), gateway.port)
        restarted.start()
        try:
            poll(client)
            broker = client.get("/api/v1/broker").json()
            assert broker["state"] == "connected" and broker["consecutive_failures"] == 0
            assert broker["next_retry_at"] is None
        finally:
            restarted.stop()

    def test_diagnostics_pass_against_a_demo_gateway(
        self, make_client: Callable[..., TestClient], gateway: FakeGateway
    ) -> None:
        client = connect(make_client, gateway)
        report = client.post("/api/v1/gateway/diagnostics").json()
        steps = {s["name"]: s for s in report["steps"]}
        assert report["passed"] is True, report
        assert steps["execution lock"]["ok"] is True
        assert steps["account type"]["detail"].startswith("DEMO")
        assert "XAUUSD → XAUUSD.a" in steps["market data"]["detail"]
        assert TOKEN not in str(report) and "99887766" not in str(report)

    def test_a_real_account_is_rejected_over_the_wire(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        fake = FakeGateway(make_terminal(c.ACCOUNT_TRADE_MODE_REAL), free_port())
        fake.start()
        try:
            client = connect(make_client, fake)
            broker = client.get("/api/v1/broker").json()
            assert broker["state"] == "rejected" and broker["account"] is None
            assert broker["rejected_account_kind"] == "real"
            report = client.post("/api/v1/gateway/diagnostics").json()
            assert report["passed"] is False
            assert "only DEMO" in {s["name"]: s for s in report["steps"]}["account type"]["detail"]
        finally:
            fake.stop()


def test_wrong_token_and_unreachable_gateway(
    make_client: Callable[..., TestClient], gateway: FakeGateway
) -> None:
    wrong = make_client(gateway_url=gateway.url, gateway_token="x" * 32, gateway_timeout_seconds=2)
    poll(wrong)
    assert wrong.get("/api/v1/broker").json()["state"] == "error"
    steps = {s["name"]: s for s in wrong.post("/api/v1/gateway/diagnostics").json()["steps"]}
    assert steps["authentication"]["ok"] is False
    down = make_client(gateway_url=f"http://127.0.0.1:{free_port()}", gateway_token=TOKEN,
                       gateway_timeout_seconds=1)  # fmt: skip
    steps = {s["name"]: s for s in down.post("/api/v1/gateway/diagnostics").json()["steps"]}
    assert steps["reachability"]["ok"] is False


def test_backoff_skips_polls_until_the_retry_time(make_client: Callable[..., TestClient]) -> None:
    client = make_client(gateway_url=f"http://127.0.0.1:{free_port()}", gateway_token=TOKEN,
                         gateway_timeout_seconds=1, market_poll_seconds=10)  # fmt: skip
    poll(client)
    first = client.get("/api/v1/broker").json()
    assert first["consecutive_failures"] == 1
    retry = datetime.fromisoformat(first["next_retry_at"].replace("Z", "+00:00"))
    failed = datetime.fromisoformat(first["last_error_at"].replace("Z", "+00:00"))
    # Measured from the recorded failure, not from "now": a refused connection takes ~2 s to
    # fail on Windows, so the wall-clock remainder depends on the OS.
    assert retry - failed == timedelta(seconds=10)
    assert retry > datetime.now(UTC)
    poll(client, force=False)  # inside the backoff window: no new attempt
    assert client.get("/api/v1/broker").json()["consecutive_failures"] == 1


@pytest.mark.parametrize(
    ("url", "ok", "transport"),
    [
        ("http://127.0.0.1:8765", True, "loopback"),
        ("http://localhost:8765", True, "loopback"),
        ("http://192.168.1.50:8765", True, "private_http"),
        ("http://100.90.1.2:8765", True, "tailscale"),
        ("http://win-mt5.tail1234.ts.net:8765", True, "tailscale"),
        ("https://10.0.0.8:8765", True, "https"),
        ("https://gateway.internal:8765", True, "https"),
        ("http://gateway.example.com:8765", False, "refused"),
        ("http://8.8.8.8:8765", False, "refused"),
        ("https://8.8.8.8:8765", False, "refused"),
        ("http://user:pw@127.0.0.1:8765", False, "refused"),
        ("ftp://127.0.0.1", False, "refused"),
        (None, False, "refused"),
    ],
)
def test_endpoint_policy(url: str | None, ok: bool, transport: str) -> None:
    check = check_gateway_url(url)
    assert (check.ok, check.transport) == (ok, transport)
    if transport == "private_http":
        assert check.warning and "unencrypted" in check.warning


def test_a_refused_endpoint_is_never_contacted(make_client: Callable[..., TestClient]) -> None:
    calls: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={})

    client = make_client(gateway_url="http://gateway.example.com:8765", gateway_token=TOKEN)
    client.app.state.context.monitor._transport = httpx.MockTransport(record)  # type: ignore[attr-defined]
    poll(client)
    broker = client.get("/api/v1/broker").json()
    assert broker["state"] == "error" and "refused" in broker["detail"]
    assert calls == []


@pytest.mark.parametrize(
    ("instrument", "available", "expected"),
    [
        ("XAUUSD", ["EURUSD", "XAUUSD.a", "XAUUSD.pro"], "XAUUSD.a"),
        ("XAUUSD", ["XAUUSDm", "XAUUSD.a"], "XAUUSDm"),  # shortest wins; override to change
        ("eurusd", ["EURUSD", "EURUSD.a"], "EURUSD"),
        ("GBPUSD", ["EURUSD"], None),
        ("GBPUSD", None, "GBPUSD"),
    ],
)
def test_resolve_symbol(instrument: str, available: list[str] | None, expected: str | None) -> None:
    assert resolve_symbol(instrument, available) == expected


def test_operator_symbol_map_wins() -> None:
    from maq_api.settings import ApiSettings

    settings = ApiSettings.from_env(
        {"MAQ_API_SYMBOL_MAP": "xauusd=XAUUSD.a, EURUSD=EURUSD.pro,broken"}
    )
    assert settings.symbol_map == {"XAUUSD": "XAUUSD.a", "EURUSD": "EURUSD.pro"}
    assert resolve_symbol("XAUUSD", ["XAUUSDm", "XAUUSD.a"], settings.symbol_map) == "XAUUSD.a"


# P-02 (2026-11-25): the label follows the real transport; TLS verification is shown only once proven.
@pytest.mark.parametrize(
    ("url", "ca", "reachable", "expected"),
    [
        ("https://mt5:8765", None, True, ("tls", "system_trust", True)),
        ("https://mt5:8765", "/run/secrets/ca.pem", True, ("tls", "ca_bundle", True)),
        (
            "https://mt5:8765",
            None,
            None,
            ("tls", "system_trust", None),
        ),  # not yet reached: not claimed
        (
            "https://mt5:8765",
            None,
            False,
            ("tls", "system_trust", None),
        ),  # failure: never "verified"
        ("http://192.168.1.20:8765", None, True, ("none", None, None)),
        ("http://100.101.102.103:8765", None, True, ("wireguard", None, None)),
        ("http://127.0.0.1:8765", None, True, ("loopback", None, None)),
    ],
)
def test_endpoint_security(url: str, ca: str | None, reachable: bool | None,
                           expected: tuple[str, str | None, bool | None]) -> None:  # fmt: skip
    from maq_api.services.endpoint import endpoint_security

    sec = endpoint_security(check_gateway_url(url), ca_bundle=ca, reachable=reachable)
    assert sec is not None
    assert (sec["encryption"], sec["certificate_check"], sec["certificate_verified"]) == expected


def test_endpoint_security_unknown_or_refused() -> None:
    from maq_api.services.endpoint import endpoint_security

    assert endpoint_security(None, ca_bundle=None, reachable=None) is None
    assert (
        endpoint_security(
            check_gateway_url("http://example.com:8765"), ca_bundle=None, reachable=None
        )
        is None
    )
