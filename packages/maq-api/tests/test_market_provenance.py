"""v03.4.8 F-02 / F-05 / F-06 / F-07: market data carry the broker account they were read under.

* the monitor stamps every quote (and its ``market_snapshots`` row) with the observed identity:
  server, broker company, account kind and the MASKED login (never the raw login);
* an observed account change discards quotes, symbol specs, the symbol list and deals of the
  previous account; a change during a poll keeps nothing of that poll;
* server-scoped consumers (SF-1 cost profile, C-07 gateway quotes, the PAPER equity curve, the
  quote history) count only rows of the requested/active server; NULL (legacy) rows never count;
* new PAPER rows and analysis provenance name the server; existing rows are never rewritten.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import (
    BrokerAccount,
    FactoryCostProfile,
    MarketSnapshot,
    SignalPaperTrade,
    SystemEvent,
)
from maq_api.factory import costs, evidence
from maq_api.factory.registry import register
from maq_api.market_provenance import AccountIdentity, active_server, identity_of, server_clause
from maq_api.services import signal_paper
from maq_api.services.market import MarketMonitor
from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from tests.fakes.mt5_server import SimulatedTerminal

from .test_factory_evidence import V02, export_bytes
from .test_phase25_analysis import build  # noqa: F401  (fixture)

RAW_LOGIN = 73_519_884  # distinctive: it must never reach a stored or served value


def terminal(**account: Any) -> SimulatedTerminal:
    sim = SimulatedTerminal(now=datetime.now(UTC).replace(microsecond=0))
    sim.add_symbol("EURUSD", bid=1.08500, ask=1.08512)
    sim.add_symbol("XAUUSD", bid=2650.10, ask=2650.45, digits=2, point=0.01)
    sim.account = {**sim.account, "login": RAW_LOGIN, **account}
    return sim


def monitor_of(client: TestClient) -> MarketMonitor:
    return client.app.state.context.monitor  # type: ignore[attr-defined, no-any-return]


def poll(client: TestClient) -> None:
    monitor = monitor_of(client)
    monitor._snapshot_written_at = None  # record every poll (the history keeps a 10 s pace)
    asyncio.run(monitor.poll_once(force=True))


def rows(client: TestClient) -> list[MarketSnapshot]:
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        found = list(db.scalars(select(MarketSnapshot).order_by(MarketSnapshot.id)))
        db.expunge_all()
        return found


# --------------------------------------------------------------------------- identity
def test_identity_key_is_server_and_masked_login_and_keeps_a_known_company() -> None:
    first = identity_of("A-Demo", "****123", "Broker Ltd", "demo")
    same = identity_of("A-Demo", "****123", None, "demo", previous=first)
    assert same.company == "Broker Ltd" and same.same_account(first)
    other = identity_of("B-Demo", "****123", None, "demo", previous=first)
    assert other.company is None and not other.same_account(first)
    assert not first.same_account(None)
    assert set(first.as_dict()) == {"broker_server", "broker_company", "account_kind",
                                    "account_login_masked"}  # fmt: skip


def test_quotes_are_recorded_with_the_observed_identity_and_never_the_raw_login(
    make_client: Callable[..., TestClient],
) -> None:
    sim = terminal()
    client = make_client(broker_factory=lambda: Mt5Broker(sim, clock=ManualClock(sim.now)))
    poll(client)
    snap = monitor_of(client).snapshot
    assert snap.identity == AccountIdentity("Sim-Demo", "*****884", "MetaQuotes Ltd.", "demo")
    assert all(q.identity == snap.identity for q in snap.quotes.values() if q.bid)
    recorded = rows(client)
    assert {r.instrument for r in recorded} == {"EURUSD", "XAUUSD"}
    for row in recorded:
        assert (row.broker_server, row.broker_company, row.account_kind,
                row.account_login_masked) == ("Sim-Demo", "MetaQuotes Ltd.", "demo", "*****884")  # fmt: skip
    history = client.get("/api/v1/market/EURUSD/history").json()
    assert history and history[-1]["broker_server"] == "Sim-Demo"
    assert str(RAW_LOGIN) not in client.get("/api/v1/market/EURUSD/history").text
    assert str(RAW_LOGIN) not in client.get("/api/v1/broker").text


def test_an_account_switch_discards_specs_quotes_symbols_and_deals_of_the_previous_account(
    make_client: Callable[..., TestClient],
) -> None:
    sim = terminal()
    sim.symbols["XAUUSD"]["trade_stops_level"] = 10
    client = make_client(broker_factory=lambda: Mt5Broker(sim, clock=ManualClock(sim.now)))
    poll(client)
    monitor = monitor_of(client)
    assert monitor.snapshot.specs["XAUUSD"]["stops_level"] == 10
    assert monitor.snapshot.deals == []
    # the terminal moves to another broker's DEMO account (other contract details)
    sim.account = {**sim.account, "server": "Other-Demo", "login": 40_000_777}
    sim.symbols["XAUUSD"]["trade_stops_level"] = 35
    poll(client)
    snap = monitor.snapshot
    assert snap.identity is not None and snap.identity.server == "Other-Demo"
    assert snap.specs["XAUUSD"]["stops_level"] == 35  # re-read, not the cached MetaQuotes spec
    assert all(q.identity == snap.identity for q in snap.quotes.values() if q.bid)
    assert snap.identity_changed_at is not None
    assert [r.broker_server for r in rows(client)] == ["Sim-Demo"] * 2 + ["Other-Demo"] * 2
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        event = db.scalars(select(SystemEvent).where(
            SystemEvent.code == "mt5_account_identity_changed")).one()  # fmt: skip
        assert event.details["previous"]["broker_server"] == "Sim-Demo"
        assert event.details["current"]["broker_server"] == "Other-Demo"
        assert event.details["current"]["account_login_masked"] == "*****777"
        assert "40000777" not in event.message and str(RAW_LOGIN) not in event.message
    poll(client)  # the same account again: nothing more is discarded or recorded
    with database.session() as db:
        assert len(list(db.scalars(select(SystemEvent).where(
            SystemEvent.code == "mt5_account_identity_changed")))) == 1  # fmt: skip


class SwitchingBroker(Mt5Broker):
    """The terminal is switched to another account while a poll is reading (after the ticks)."""

    def __init__(self, sim: SimulatedTerminal, plan: dict[str, Any]) -> None:
        super().__init__(sim, clock=ManualClock(sim.now))
        self.sim, self.plan = sim, plan

    async def tick(self, symbol: str) -> Any:
        tick = await super().tick(symbol)
        self.plan["ticks"] += 1
        if self.plan["switch"] and self.plan["ticks"] >= 2:
            self.sim.account = {**self.sim.account, "server": "Other-Demo", "login": 40_000_777}
        return tick


def test_a_switch_during_a_poll_keeps_nothing_of_that_poll(
    make_client: Callable[..., TestClient],
) -> None:
    sim = terminal()
    plan: dict[str, Any] = {"switch": False, "ticks": 0}
    client = make_client(broker_factory=lambda: SwitchingBroker(sim, plan))
    poll(client)
    assert len(rows(client)) == 2
    plan.update(switch=True, ticks=0)
    poll(client)
    snap = monitor_of(client).snapshot
    assert snap.state.value == "disconnected" and "changed while the poll" in (snap.detail or "")
    assert snap.quotes == {} and snap.specs == {} and snap.account is None
    assert len(rows(client)) == 2  # the quotes read during the switch were not recorded
    plan["switch"] = False
    poll(client)
    assert [r.broker_server for r in rows(client)][-2:] == ["Other-Demo"] * 2


# --------------------------------------------------------------------------- SF-1 cost profile
MONDAY = datetime(2026, 11, 23, 8, 0, tzinfo=UTC)


def add_quotes(db: Any, server: str | None, spread: float, n: int,
               start: datetime = MONDAY) -> None:  # fmt: skip
    for i in range(n):
        db.add(MarketSnapshot(instrument="XAUUSD", bid=2000.0, ask=2000.0 + spread,
                              quote_time=start + timedelta(seconds=10 * i),
                              observed_at=start + timedelta(seconds=10 * i), source="mt5-gateway",
                              data_origin="demo", broker_server=server))  # fmt: skip
    db.flush()


def test_the_cost_profile_counts_only_the_servers_own_quotes_and_never_unknown_rows(
    make_client: Callable[..., TestClient],
) -> None:
    client = make_client()
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        add_quotes(db, "A-Demo", 0.20, 4)
        add_quotes(db, "B-Demo", 0.90, 3, MONDAY + timedelta(hours=1))
        add_quotes(db, None, 5.00, 2, MONDAY + timedelta(hours=2))  # legacy: unknown provenance
        a = costs.profile(db, "XAUUSD", server="A-Demo")
        b = costs.profile(db, "XAUUSD", server="B-Demo")
        none = costs.profile(db, "XAUUSD", server=None)
        assert db.scalars(select(MarketSnapshot).where(server_clause(None))).all() == []
    assert (
        a["samples"] == 4 and a["overall"]["max"] == pytest.approx(0.20) and a["server"] == "A-Demo"
    )
    assert a["excluded"] == {"unknown_provenance": 2, "other_servers": 3}
    assert b["samples"] == 3 and b["overall"]["median"] == pytest.approx(0.90)
    assert none["samples"] == 0 and none["overall"] is None  # no server: no profile
    with database.session() as db, pytest.raises(ValueError, match="no broker server"):
        costs.store(db, "XAUUSD", "op", server=None)


def test_cost_profile_routes_default_to_the_active_account_and_accept_a_named_server(
    make_client: Callable[..., TestClient],
) -> None:
    client = make_client()
    database = client.app.state.context.database  # type: ignore[attr-defined]
    now = datetime.now(UTC)
    with database.session() as db:
        start = now - timedelta(days=now.weekday() + 7)
        add_quotes(db, "A-Demo", 0.20, 3, start)
        add_quotes(db, "B-Demo", 0.90, 3, start + timedelta(hours=1))
        add_quotes(db, None, 5.00, 3, start + timedelta(hours=2))
        # a profile stored before v03.4.8 (no server in its content) stays as it is
        db.add(FactoryCostProfile(id="0" * 64, instrument="XAUUSD", source="mt5-gateway",
                                  window_start=start, window_end=start, samples=9,
                                  profile={"representative": False}))  # fmt: skip
    none = client.get("/api/v1/factory/cost-profile").json()
    assert none["server"] is None and none["samples"] == 0 and none["server_basis"] is None
    assert (
        client.post("/api/v1/factory/cost-profiles", json={"instrument": "XAUUSD"}).status_code
        == 422
    )
    with database.session() as db:
        db.add(BrokerAccount(label="a", server="A-Demo", login="1000001", account_kind="demo",
                             is_active=True, status="connected"))  # fmt: skip
        assert active_server(db) == "A-Demo"
    live = client.get("/api/v1/factory/cost-profile").json()
    assert live["server"] == "A-Demo" and live["server_basis"] == "active account"
    assert live["samples"] == 3 and live["excluded"]["unknown_provenance"] == 3
    named = client.get("/api/v1/factory/cost-profile", params={"server": "B-Demo"}).json()
    assert named["server_basis"] == "requested" and named["samples"] == 3
    assert named["overall"]["median"] == pytest.approx(0.90)
    stored = client.post("/api/v1/factory/cost-profiles", json={"instrument": "XAUUSD"})
    assert stored.status_code == 201 and stored.json()["server"] == "A-Demo"
    other = client.post(
        "/api/v1/factory/cost-profiles", json={"instrument": "XAUUSD", "server": "B-Demo"}
    )
    assert other.status_code == 201 and other.json()["id"] != stored.json()["id"]
    listed = {p["id"]: p["server"] for p in client.get("/api/v1/factory/cost-profiles").json()}
    assert listed["0" * 64] is None  # the legacy profile: unknown provenance, unchanged
    assert sorted(v for v in listed.values() if v) == ["A-Demo", "B-Demo"]
    with database.session() as db:
        legacy = db.get(FactoryCostProfile, "0" * 64)
        assert legacy is not None and legacy.profile == {"representative": False}
    bad = client.get("/api/v1/factory/cost-profile", params={"server": "x;DROP"})
    assert bad.status_code == 422


# --------------------------------------------------------------------------- C-07 gateway quotes
def _version(client: TestClient, server: str) -> str:
    context = client.app.state.context  # type: ignore[attr-defined]
    with context.database.session() as db:
        row, _ = register(db, Path(context.settings.config_dir), V02, "op")
        db.add(BrokerAccount(label="gw", server=server, login="1000001", account_kind="demo",
                             is_active=True, status="connected"))  # fmt: skip
        return row.id


@pytest.mark.parametrize(("recorded_as", "verdict"), [("Test-Demo", "PASS"), (None, "INCONCLUSIVE"),
                                                      ("Other-Demo", "INCONCLUSIVE")])  # fmt: skip
def test_c07_uses_only_gateway_quotes_recorded_under_the_exports_server(
    make_client: Callable[..., TestClient], recorded_as: str | None, verdict: str
) -> None:
    """The active account is on the export's server, but only rows whose provenance IS that server
    count: legacy rows (NULL) and rows another account recorded never decide C-07."""
    client = make_client()
    version = _version(client, "Test-Demo")
    database = client.app.state.context.database  # type: ignore[attr-defined]
    data, quotes = export_bytes()
    with database.session() as db:
        for t, b, a in quotes:
            db.add(MarketSnapshot(instrument="XAUUSD", bid=b, ask=a, quote_time=t,
                                  source="mt5-gateway", data_origin="demo",
                                  broker_server=recorded_as))  # fmt: skip
        db.flush()
        result = evidence.mt5_evidence(db, version, data, "op")
    bid = result["bid_basis"]
    assert bid["verdict"] == verdict
    assert bid["quotes_source"] == "mt5-gateway" and bid["quotes_provenance"] == (
        "market_snapshots.broker_server"
    )


# --------------------------------------------------------------------------- PAPER (F-06)
def _trade(server: str | None, **extra: Any) -> SignalPaperTrade:
    details: dict[str, Any] = {"tick_size": 0.01, "tick_value_used": 1.0, **extra}
    if server is not None:
        details["quote_provenance"] = {"broker_server": server}
    return SignalPaperTrade(run_id=None, instrument="XAUUSD", broker_symbol="XAUUSD", side="BUY",
                            volume=1.0, entry_price=2000.0, stop_loss=1990.0, take_profit=2020.0,
                            risk_money=10.0, opened_at=MONDAY, expires_at=MONDAY + timedelta(hours=4),
                            status="open", data_origin="paper", engine="mt5", details=details)  # fmt: skip


def test_the_equity_curve_marks_a_position_with_its_own_servers_quotes_only(
    make_client: Callable[..., TestClient],
) -> None:
    client = make_client()
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        for server, bid in (("A-Demo", 2010.0), ("B-Demo", 1500.0), (None, 1000.0)):
            db.add(MarketSnapshot(instrument="XAUUSD", bid=bid, ask=bid + 0.2, source="mt5-gateway",
                                  quote_time=MONDAY + timedelta(minutes=30), data_origin="demo",
                                  observed_at=MONDAY + timedelta(minutes=30 + (bid == 1500.0)),
                                  broker_server=server))  # fmt: skip
        db.flush()
        now = MONDAY + timedelta(hours=1)
        signal_paper._CURVE_CACHE.clear()
        scoped, _ = signal_paper.equity_curve(db, [_trade("A-Demo")], now=now)
        signal_paper._CURVE_CACHE.clear()
        legacy, _ = signal_paper.equity_curve(db, [_trade(None)], now=now)
    initial = signal_paper.INITIAL_BALANCE
    assert scoped[-1]["equity"] == pytest.approx(initial + 10 * 100)  # A's 2010 bid, never B's
    assert legacy[-1]["equity"] != scoped[-1]["equity"]  # legacy rows: the instrument, as before


class _Monitor:
    def __init__(self, identity: AccountIdentity | None) -> None:
        from maq_api.services.market import BrokerSnapshot, QuoteState
        from maq_api.status import ConnectionState

        self.snapshot = BrokerSnapshot(state=ConnectionState.CONNECTED)
        self.snapshot.quotes["XAUUSD"] = QuoteState("XAUUSD", "XAUUSD", 2000.0, 2000.2, MONDAY,
                                                    MONDAY, None, identity)  # fmt: skip


def test_paper_exit_evidence_names_the_server_and_flags_a_change(
    make_client: Callable[..., TestClient],
) -> None:
    client = make_client()
    context = client.app.state.context  # type: ignore[attr-defined]
    other = AccountIdentity("B-Demo", "****777", "Other Ltd", "demo")
    with context.database.session() as db:
        trade = _trade("A-Demo", sizing_version=signal_paper.SIZING_VERSION)
        db.add(trade)
        db.flush()
        evidence_ = signal_paper._quote_evidence(_Monitor(other), "XAUUSD", MONDAY, 2000.0, 2000.2)
        assert evidence_["quote_provenance"]["broker_server"] == "B-Demo"
        assert signal_paper._close(db, context.recorder, trade, 2000.0, "expired", None, MONDAY,
                                   evidence_)  # fmt: skip
        exit_ = (trade.details or {})["exit_evidence"]
        assert (
            exit_["server_changed"] is True
            and exit_["quote_provenance"]["broker_server"] == "B-Demo"
        )
        assert trade.details["quote_provenance"] == {"broker_server": "A-Demo"}  # entry kept
    no_provenance = signal_paper._quote_evidence(_Monitor(None), "XAUUSD", MONDAY, 2000.0, 2000.2)
    assert "quote_provenance" not in no_provenance  # e.g. the crypto feed: nothing invented


def test_the_identity_names_the_account_company_not_the_terminal_company(
    make_client: Callable[..., TestClient],
) -> None:
    """v03.5.0 (6a): IC's terminal says "MetaQuotes Ltd." but the account is "Raw Trading Ltd"."""
    from maq_api.services.market import account_company

    sim = terminal(company="Raw Trading Ltd")
    client = make_client(broker_factory=lambda: Mt5Broker(sim, clock=ManualClock(sim.now)))
    poll(client)
    assert monitor_of(client).snapshot.identity == AccountIdentity(
        "Sim-Demo", "*****884", "Raw Trading Ltd", "demo"
    )
    assert {r.broker_company for r in rows(client)} == {"Raw Trading Ltd"}
    gateway = {"account_company": "Raw Trading Ltd", "terminal": {"company": "MetaQuotes Ltd."}}
    assert account_company(gateway) == "Raw Trading Ltd"
    assert (
        account_company({"terminal": {"company": "MetaQuotes Ltd."}}) == "MetaQuotes Ltd."
    )  # old gateway
    assert account_company({"account_company": None, "terminal": {}}) is None


# --------------------------------------------------------------------------- analysis (F-07)
def test_analysis_provenance_names_the_server_and_a_switch_during_the_read_is_refused(
    build: Callable[..., TestClient],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = build()
    service = client.app.state.context.analysis  # type: ignore[attr-defined]
    market = asyncio.run(service.market_context("EURUSD", "M15", "research"))
    assert market.provenance["broker_server"] == "Sim-Demo"
    assert market.provenance["broker_company"] == "MetaQuotes Ltd."
    assert market.provenance["account_login_masked"] == "*001"
    monitor = monitor_of(client)

    async def switched() -> AccountIdentity:
        return AccountIdentity("Other-Demo", "****777", None, "demo")

    monkeypatch.setattr(monitor, "read_identity", switched)
    from maq_api.services.analysis import AnalysisError

    with pytest.raises(AnalysisError, match="account changed or could not be confirmed"):
        asyncio.run(service.market_context("EURUSD", "M15", "research"))
    offline = asyncio.run(service.market_context("EURUSD", "M15", "offline_simulation"))
    assert offline.provenance.get("broker_server") is None  # synthetic, never attributed
