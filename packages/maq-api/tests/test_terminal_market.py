"""MD-1 (OD-47): each terminal's prices come from its own monitor, through its own gateway; there is no second choice.

Both gateways are the real gateway app on local sockets with simulated DEMO terminals. Synthetic prices and accounts only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api import market_source
from maq_api.db.models import BrokerAccount, BrokerStatus, Fusion2Event, MarketSnapshot, SystemEvent
from maq_api.market_source import EA_SCALPING, PRIMARY, SourceUnavailable
from maq_api.services.feed_meter import FeedMeter
from maq_api.settings import ApiSettings, SettingsError

from .scalping_support import bind_terminal
from .test_api_gateway_link import TOKEN, FakeGateway, free_port, make_terminal

RAW = {"server": "Sim-Demo", "login": 99990870}


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    event_loop = asyncio.new_event_loop()
    yield event_loop
    event_loop.close()


@pytest.fixture
def own() -> Iterator[FakeGateway]:
    sim = make_terminal()
    sim.account = {**sim.account, **RAW}
    sim.add_symbol("XAUUSD.a", bid=1000.0, ask=1000.1, digits=2, point=0.01)
    gateway = FakeGateway(sim, free_port())
    gateway.start()
    yield gateway
    gateway.stop()


def app(make_client: Callable[..., TestClient], tmp_path: Path, own: FakeGateway, **kw: Any) -> Any:
    token = tmp_path / "ea-token"
    token.write_text(TOKEN)
    token.chmod(0o600)
    file = tmp_path / "gw.json"
    file.write_text(json.dumps({"terminals": [{"terminal_id": EA_SCALPING, "url": own.url, "token_file": str(token)}]}))
    return make_client(terminal_gateways_file=str(file), terminal_market_data=(EA_SCALPING,), **kw).app.state.context  # type: ignore[attr-defined]


def test_the_setting_is_off_by_default_and_names_configured_terminals_only(make_client: Callable[..., TestClient]) -> None:
    assert ApiSettings.from_env({}).terminal_market_data == ()
    assert ApiSettings.from_env({"MAQ_API_TERMINAL_MARKET_DATA": " ea-scalping, "}).terminal_market_data == ("ea-scalping",)
    for wrong in (PRIMARY, "ea-scalping"):  # primary has its monitor already; the other has no gateway here
        with pytest.raises(SettingsError, match="not a configured further terminal"):
            make_client(terminal_market_data=(wrong,))
    with pytest.raises(SourceUnavailable):
        make_client().app.state.context.markets.monitor(EA_SCALPING)  # type: ignore[attr-defined]


def test_a_terminal_serves_prices_only_on_its_bound_account(
    make_client: Callable[..., TestClient], tmp_path: Path, own: FakeGateway, loop: asyncio.AbstractEventLoop
) -> None:
    ctx = app(make_client, tmp_path, own)
    monitor = ctx.markets.monitor(EA_SCALPING)
    poll = lambda: loop.run_until_complete(monitor.poll_once(force=True))  # noqa: E731
    poll()
    assert "no account is bound" in monitor.snapshot.detail and not monitor.snapshot.quotes
    with ctx.database.session() as db:
        account = bind_terminal(db, server="Sim-Demo").id
    poll()
    ctx.markets.refresh_types(ctx.database)
    quote = ctx.markets.quote(EA_SCALPING, "XAUUSD")
    assert quote.source.as_dict() == {"terminal_id": EA_SCALPING, "broker_server": "Sim-Demo", "account_type": "raw_spread",
                                      "account_login_masked": "*****870"}  # fmt: skip
    assert (quote.bid, quote.ask, quote.broker_symbol) == (1000.0, 1000.1, "XAUUSD.a") and quote.specification and quote.quote_time and quote.observed_at
    assert quote.quality in ("fresh", "stale", "market_closed") and set(monitor.snapshot.quotes) == {"XAUUSD"}
    assert monitor.snapshot.positions is None and monitor.snapshot.deals is None  # prices only
    with ctx.database.session() as db:
        db.get(BrokerAccount, account).login = "55550999"
    poll()
    assert "not on its bound account" in monitor.snapshot.detail and not monitor.verdict("XAUUSD").current
    assert ctx.monitor.snapshot.quotes == {}  # primary is another monitor: it got nothing from this one
    loop.run_until_complete(monitor.close())


def test_its_quotes_never_enter_primarys_history(
    make_client: Callable[..., TestClient], tmp_path: Path, own: FakeGateway, loop: asyncio.AbstractEventLoop
) -> None:
    """``market_snapshots`` feeds cost profiles and C-07 by server name: a Raw quote there would be taken for a Standard one."""
    ctx = app(make_client, tmp_path, own)
    with ctx.database.session() as db:
        bind_terminal(db, server="Sim-Demo")
    monitor = ctx.markets.monitor(EA_SCALPING)
    loop.run_until_complete(monitor.poll_once(force=True))
    own.sim.account = {**own.sim.account, "login": 12345678}
    loop.run_until_complete(monitor.poll_once(force=True))
    with ctx.database.session() as db:
        assert db.scalars(select(MarketSnapshot)).all() == [] and db.scalars(select(BrokerStatus)).all() == []
        events = db.scalars(select(SystemEvent.code)).all()
    assert "broker_connected" not in events
    loop.run_until_complete(monitor.close())


def test_a_login_on_the_terminal_holds_its_prices(
    make_client: Callable[..., TestClient], tmp_path: Path, own: FakeGateway, loop: asyncio.AbstractEventLoop
) -> None:
    ctx = app(make_client, tmp_path, own)
    with ctx.database.session() as db:
        bind_terminal(db, server="Sim-Demo")
    monitor = ctx.markets.monitor(EA_SCALPING)
    loop.run_until_complete(monitor.poll_once(force=True))
    assert monitor.held() is None
    with ctx.terminal_accounts.locks[EA_SCALPING]:
        assert not monitor.verdict("XAUUSD").current and "login is running" in (monitor.held() or "")
        assert "fresh" not in {t["freshness"] for t in _ticks(make_client, ctx)}
    loop.run_until_complete(monitor.close())


def _ticks(_: Any, ctx: Any) -> list[dict[str, str]]:
    return [{"freshness": ctx.markets.monitor(EA_SCALPING).verdict("XAUUSD").state.value}]


def test_the_meter_names_its_source_or_counts_for_nothing(make_client: Callable[..., TestClient], tmp_path: Path, own: FakeGateway) -> None:
    from types import SimpleNamespace

    from maq_api.market_provenance import AccountIdentity

    ctx = app(make_client, tmp_path, own)
    with ctx.database.session() as db:
        bind_terminal(db, server="Sim-Demo")
    start = datetime(2031, 3, 5, 10, 30, tzinfo=UTC)
    identity = AccountIdentity("Sim-Demo", "*****870", None, "demo")
    snapshot: Any = SimpleNamespace(quotes={}, identity=identity)
    real = ctx.terminal_markets[EA_SCALPING]
    ctx.terminal_markets[EA_SCALPING] = SimpleNamespace(close=real.close, snapshot=snapshot, verdict=lambda i, now=None: SimpleNamespace(
        current=True, session=SimpleNamespace(state="open")))  # fmt: skip
    meter = FeedMeter(ctx, EA_SCALPING)

    def hour(first: datetime, other: AccountIdentity | None = None) -> None:
        for n in range(1801):
            now = first + timedelta(seconds=2 * n)
            snapshot.identity = other if other is not None and n == 450 else identity
            snapshot.quotes["XAUUSD"] = SimpleNamespace(bid=1000.0, ask=1000.1, quote_time=now)
            meter.tick(now)

    hour(start)
    hour(start + timedelta(hours=1), AccountIdentity("Sim-Demo", "*****111", None, "demo"))
    with ctx.database.session() as db:
        rows = {e.entity_id: e.details for e in db.scalars(select(Fusion2Event).where(Fusion2Event.event == "feed_hour"))}
        assert db.scalar(select(Fusion2Event).where(Fusion2Event.event == "s0_hour")) is None  # S0 stays primary's own
        kind = market_source.account_type(db, "Sim-Demo", "*****870", EA_SCALPING)
    first, second = rows["feed:ea-scalping:20310305T10"], rows["feed:ea-scalping:20310305T11"]
    assert kind == "raw_spread" and first["source"]["account_type"] == "raw_spread" and first["polls"] == 900
    assert first["schema"] == "techi-feed-hour/1" and "1000" not in json.dumps(first["spread_bps_by_session"])
    assert second["source"] is None  # the account changed within the hour


def test_each_chart_request_reads_the_terminal_it_names(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from maq_api.market_provenance import AccountIdentity
    from maq_api.services.market import ConnectionState
    from maq_brokers.gateway import HistoryUnsupported
    from maq_core.domain import Bar, Tick

    from .test_fusion2_integration import Monitor

    client = make_client()
    ctx: Any = client.app.state.context  # type: ignore[attr-defined]
    now = datetime.now(UTC)

    class Feed(Monitor):
        instruments = ("XAUUSD",)

        def __init__(self, price: float, login: str) -> None:
            super().__init__(ctx.monitor)
            self.price, self.old = price, False
            self.snapshot.identity = AccountIdentity("Sim-Demo", login, None, "demo")
            self.snapshot.state, self.snapshot.detail = ConnectionState.CONNECTED, None
            self.snapshot.origin, self.snapshot.account.kind = SimpleNamespace(value="demo"), SimpleNamespace(value="demo")
            self.quote(price, price + 1, now)
            self._broker = self

        held = server_offset_hours = lambda self: None
        threshold = lambda self, name: 60.0  # noqa: E731

        async def read_identity(self) -> AccountIdentity:
            return self.snapshot.identity  # type: ignore[no-any-return]

        async def tick(self, symbol: str) -> Tick:
            return Tick(symbol=symbol, bid=self.price, ask=self.price + 1, time=now)

        async def bars(self, symbol: str, timeframe: Any, count: int) -> list[Bar]:
            return [Bar(time=now - timedelta(hours=3), open=self.price, high=self.price, low=self.price, close=self.price, tick_volume=1)]

        async def bars_before(self, symbol: str, timeframe: Any, before: datetime, count: int) -> dict[str, Any]:
            if self.old:
                raise HistoryUnsupported("404")
            return {"bars": await self.bars(symbol, timeframe, count)}

    monkeypatch.setattr(ctx, "monitor", Feed(5000.0, "*****361"))
    ctx.terminal_markets[EA_SCALPING] = Feed(1000.0, "*****870")
    for query, price, login in (("", 5000.0, "*****361"), ("terminal=primary", 5000.0, "*****361"), ("terminal=ea-scalping", 1000.0, "*****870")):
        for older in ("", "&before=2031-01-01T00:00:00Z"):
            bars = client.get(f"/api/v1/market/XAUUSD/bars?timeframe=H1&{query}{older}").json()
            assert bars["bars"][0]["open"] == price and bars["source"]["account_login_masked"] == login, bars
        ticks = client.get(f"/api/v1/market/ticks?{query}").json()
        assert ticks["ticks"][0]["bid"] == price and ticks["source"]["account_login_masked"] == login
    for wrong in ("0001-01-01T00:00:00Z", "2027-01-01T00:00:00"):
        assert client.get("/api/v1/market/XAUUSD/bars", params={"before": wrong}).json()["detail"] == "before needs a time zone and a usual year"
    ctx.terminal_markets[EA_SCALPING].old = True
    body = client.get("/api/v1/market/XAUUSD/bars?terminal=ea-scalping&before=2031-01-01T00:00:00Z").json()
    assert body["available"] is False and body["detail"] == "older candles need a newer MT5 gateway"


def test_a_declared_type_belongs_to_one_login(make_client: Callable[..., TestClient]) -> None:
    from types import SimpleNamespace

    from maq_api.services import mt5_accounts

    ctx: Any = make_client().app.state.context  # type: ignore[attr-defined]
    seen = SimpleNamespace(snapshot=SimpleNamespace(identity=SimpleNamespace(server="ICMarketsSC-Demo", login_masked="*****870")))
    markets = market_source.MarketSources(lambda t: seen if t == EA_SCALPING else None)
    with ctx.database.session() as db:
        account = bind_terminal(db, server="ICMarketsSC-Demo").id
    markets.refresh_types(ctx.database)
    assert markets.kept_type(EA_SCALPING, "ICMarketsSC-Demo", "*****870") == "raw_spread"
    for server, login in (("ICMarketsSC-Demo", "*****999"), ("Other-Demo", "*****870"), (None, None)):  # kept in memory for up to 30 s
        assert markets.kept_type(EA_SCALPING, server, login) is None
    with ctx.database.session() as db:
        mt5_accounts.update(db, None, account, version=1, changes={"login": "99990999"})
    with ctx.database.session() as db:
        assert db.get(BrokerAccount, account).account_type is None  # it was declared for the other login


def test_every_reader_of_primary_is_known() -> None:
    """A new module that reads ``ctx.monitor`` must decide which terminal it belongs to; scalping may never read primary directly."""
    root = Path(market_source.__file__).parent
    users = {str(p.relative_to(root)) for p in root.rglob("*.py") if any(
        name in p.read_text(encoding="utf-8") for name in ("ctx.monitor", "context.monitor", "service.monitor"))}  # fmt: skip
    assert not {u for u in users if u.startswith("scalping/") or ("scalping" in u.rsplit("/", 1)[-1] and u != "routes/scalping.py")}
    assert users == INTRADAY, f"new or gone: {users ^ INTRADAY}"


#: modules of the Intraday side, the dashboard and the host tools: they read primary by design
#: (assistant/reads.py lists both terminals: primary from here, the other one from its own monitor)
INTRADAY = {"app.py", "assistant/reads.py", "assistant/tools.py", "context.py", "fusion2/overview.py", "fusion2/shadow.py", "routes/config_center.py", "routes/control_state.py", "routes/crypto.py", "routes/factory.py", "routes/operator.py", "routes/strategy_router.py", "routes/system.py", "routes/terminals.py", "routes/trading.py", "scheduling/runtime.py", "services/mt5_candles.py", "services/trade_views.py", "views.py"}  # fmt: skip
