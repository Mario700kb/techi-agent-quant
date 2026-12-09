"""F10 (wave 4): the unified PAPER / DEMO read model ``GET /paper-demo/ledger`` (synthetic rows only)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api import messages, permissions
from maq_api.db.models import (
    BrokerAccount,
    ConfigVersion,
    EaPortfolio,
    EaTrade,
    ExecutionDeal,
    SignalPaperTrade,
    TradingTerminal,
)
from maq_api.research import exploratory_paper as xp
from maq_api.services import paper_demo_ledger as ledger

ROUTE = "/api/v1/paper-demo/ledger"
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
V_XP, V_EXP, V_QUAL, V_AI, V_DEMO = ("a" * 64, "b" * 64, "c" * 64, "d" * 64, "e" * 64)
TERM = "ea-demo-2"


def _xp(
    db: Any, key: str, version: int, closed: list[tuple[int, float]], open_at: int | None = None
) -> None:
    trades = [{"side": "BUY", "entry_time": (NOW - timedelta(hours=h + 1)).isoformat(), "entry_price": 2650.0,
               "stop": 2640.0, "target": 2670.0, "volume": 0.1, "exit_time": (NOW - timedelta(hours=h)).isoformat(),
               "exit_price": 2660.0, "reason": "target", "net": net} for h, net in closed]  # fmt: skip
    position = None
    if open_at is not None:
        position = {"side": "SELL", "entry_time": (NOW - timedelta(minutes=open_at)).isoformat(), "volume": 0.2,
                    "exit_time": None, "unrealized_net": 7.5, "reason": None}  # fmt: skip
    content = {"format": xp.FORMAT, "label": xp.LABEL, "strategy_version": V_XP, "campaign": None,
               "cost_model": "f" * 64, "symbol": "XAUUSD", "timeframe": "M15", "enrolled_at": NOW.isoformat(),
               "limits": {"max_drawdown": 0.1}, "status": "active", "reason": "x", "broker_orders": False,
               "state": {"status": "live", "closed_trades": trades, "open_position": position,
                         "net_closed": round(sum(n for _, n in closed), 2)}}  # fmt: skip
    db.add(ConfigVersion(kind=xp.KIND, doc_key=key, version=version, status="published", content=content,
                         content_sha256=f"{key}{version}".ljust(64, "0"), created_at=NOW))  # fmt: skip


def _portfolio(db: Any, pid: str, kind: str, currency: str = "USD") -> None:
    db.add(
        EaPortfolio(
            id=pid, name=pid, kind=kind, initial_capital=10000.0, currency=currency, created_by=None
        )
    )
    db.flush()


def _ea(db: Any, pid: str, seq: int, version: str, net: float, gross: float, hours: int,
        terminal: str | None = None) -> None:  # fmt: skip
    t = NOW - timedelta(hours=hours)
    db.add(EaTrade(portfolio_id=pid, trade_seq=seq, ticket=f"T{seq}", side="buy", volume=0.05, entry_price=2650.0,
                   entry_time=t - timedelta(minutes=30), exit_price=2655.0, exit_time=t, exit_reason="tp",
                   gross=gross, commission=-0.5, swap=0.0, slippage_cost=0.0, net=net, balance_after=10000.0 + net,
                   manifest_id="m1", version_id=version, bar_open_time=t, raw={"symbol": "XAUUSD"},
                   terminal_id=terminal))  # fmt: skip


def _ai(
    db: Any, engine: str, *, closed: bool, profit: float | None, hours: int, unknown: bool = False
) -> None:
    opened = NOW - timedelta(hours=hours)
    db.add(SignalPaperTrade(instrument="XAUUSD", side="SELL", volume=0.02, entry_price=2650.0, stop_loss=2660.0,
                            take_profit=2630.0, opened_at=opened, expires_at=opened + timedelta(hours=4),
                            status="closed" if closed else "open", closed_at=opened + timedelta(minutes=20)
                            if closed else None, profit=profit, engine=engine, data_origin="paper",
                            strategy_version_id=V_AI, details={"profit_unknown": "no tick value"} if unknown
                            else {}))  # fmt: skip


def _deal(
    db: Any, ticket: int, entry: str, profit: str, hours: int, environment: str = "demo"
) -> None:
    db.add(ExecutionDeal(terminal_id=TERM, account_id="acc-demo", ticket=ticket, symbol="XAUUSD", side="buy",
                         entry=entry, volume=Decimal("0.10"), price=Decimal("2650.5"), profit=Decimal(profit),
                         commission=Decimal("-0.35"), swap=Decimal("-0.10"), strategy_version_id=V_DEMO,
                         environment=environment, time_utc=NOW - timedelta(hours=hours), raw={}))  # fmt: skip


@pytest.fixture
def loaded(client: TestClient) -> TestClient:
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        if db.get(TradingTerminal, TERM) is None:
            db.add(
                TradingTerminal(id=TERM, role="ea_scalping", label="EA demo", environment="demo")
            )
        db.add(
            BrokerAccount(
                id="acc-demo",
                label="demo",
                server="Test-Demo",
                login="10000361",
                account_kind="demo",
            )
        )
        db.flush()
        _xp(
            db, "xp-0001", 1, [(30, 99.0)]
        )  # an earlier version: superseded by the full replay below
        _xp(db, "xp-0001", 2, [(30, 10.0), (20, -4.25)], open_at=15)
        _portfolio(db, "exp-1", "experimental_paper")
        _portfolio(db, "qual-1", "qualified_paper", currency="EUR")
        _portfolio(db, "demo-1", "demo")
        _ea(db, "exp-1", 1, V_EXP, 12.5, 13.0, 10, terminal=None)
        _ea(db, "exp-1", 2, V_EXP, -3.0, -2.5, 9, terminal=TERM)
        _ea(db, "qual-1", 1, V_QUAL, 7.0, 7.5, 8)
        _ea(db, "demo-1", 1, V_QUAL, 1000.0, 1000.0, 7)  # an EA DEMO portfolio: never a row here
        _ai(db, "mt5", closed=True, profit=20.0, hours=6)
        _ai(db, "mt5", closed=True, profit=0.0, hours=5, unknown=True)
        _ai(db, "mt5", closed=False, profit=None, hours=1)
        _ai(db, "binance_spot", closed=True, profit=555.0, hours=4)  # crypto: excluded
        _deal(db, 101, "in", "0", 3)
        _deal(db, 102, "out", "25.40", 2)
        _deal(db, 103, "out", "1.00", 2, environment="lab")  # lab: excluded
    return client


def _all(client: TestClient, **params: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    cursor = None
    for _ in range(50):
        body = client.get(ROUTE, params={**params, **({"cursor": cursor} if cursor else {})}).json()
        rows += body["rows"]
        cursor = body["next_cursor"]
        if cursor is None:
            return rows
    raise AssertionError("pagination did not end")


def test_the_route_is_classified_read_only_and_an_empty_install_is_empty(
    client: TestClient,
) -> None:
    assert permissions.permission_for("GET", ROUTE) == permissions.Permission.READ
    body = client.get(ROUTE).json()
    assert body["format"] == ledger.FORMAT and body["rows"] == [] and body["next_cursor"] is None
    assert set(body["totals"]) == set(ledger.MODES)
    assert all(t["rows"] == 0 and t["amounts"] == [] for t in body["totals"].values())
    assert body["notice_msg"]["code"] == "ledger.notice"


def test_every_source_contributes_rows_tagged_with_mode_and_source(loaded: TestClient) -> None:
    rows = _all(loaded)
    by_mode: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_mode.setdefault(r["mode"], []).append(r)
    assert {m: len(v) for m, v in by_mode.items()} == {
        "exploratory_paper": 3, "ea_experimental_paper": 2, "ea_qualified_paper": 1, "ai_signal_paper": 3, "demo": 2,
    }  # fmt: skip
    sources = {r["mode"]: r["source"] for r in rows}
    assert sources == {"exploratory_paper": "config_versions:exploratory_paper", "ea_experimental_paper": "ea_trades",
                       "ea_qualified_paper": "ea_trades", "ai_signal_paper": "signal_paper_trades",
                       "demo": "execution_deals"}  # fmt: skip
    assert {r["basis"] for r in by_mode["demo"]} == {"broker"}
    assert {r["basis"] for m, v in by_mode.items() if m != "demo" for r in v} == {"simulated"}
    # exploratory: the LATEST version only (never the superseded 99.0), the open position without a net
    xp_rows = by_mode["exploratory_paper"]
    assert sorted(r["net"] for r in xp_rows if r["status"] == "closed") == [-4.25, 10.0]
    opened = [r for r in xp_rows if r["status"] == "open"]
    assert len(opened) == 1 and opened[0]["net"] is None and opened[0]["closed_at"] is None
    assert all(r["gross"] is None and r["terminal"] is None for r in xp_rows)
    # EA: side normalized, net and gross as recorded, currency from the portfolio
    ea = next(r for r in by_mode["ea_qualified_paper"])
    assert (ea["side"], ea["net"], ea["gross"], ea["currency"], ea["portfolio"]) == (
        "BUY",
        7.0,
        7.5,
        "EUR",
        "qual-1",
    )
    assert {r["portfolio"] for r in rows} >= {"exp-1", "qual-1"} and "demo-1" not in {
        r["portfolio"] for r in rows
    }
    # AI-signal PAPER: an unknown profit (stored 0.0, "no tick value") is null, never estimated; open = null
    ai = sorted(by_mode["ai_signal_paper"], key=lambda r: r["opened_at"])
    assert [r["net"] for r in ai] == [20.0, None, None] and [r["status"] for r in ai] == [
        "closed",
        "closed",
        "open",
    ]
    assert all(r["gross"] is None and r["currency"] is None for r in ai)
    # DEMO deals: gross = profit, net = profit + commission + swap; never an account id or login
    out = next(r for r in by_mode["demo"] if r["deal_entry"] == "out")
    assert (out["gross"], out["net"], out["terminal"], out["closed_at"] is not None) == (
        25.4,
        24.95,
        TERM,
        True,
    )
    assert all("account" not in k for r in rows for k in r)
    assert "10000361" not in loaded.get(ROUTE).text


def test_totals_per_mode_equal_the_source_sums(loaded: TestClient) -> None:
    totals = loaded.get(ROUTE).json()["totals"]
    assert totals["exploratory_paper"] | {"amounts": None} == {
        "mode": "exploratory_paper",
        "basis": "simulated",
        "rows": 3,
        "open": 1,
        "closed": 2,
        "unknown": 0,
        "amounts": None,
    }
    assert totals["exploratory_paper"]["amounts"] == [
        {"currency": None, "net": 5.75, "gross": None}
    ]
    assert totals["ea_experimental_paper"]["amounts"] == [
        {"currency": "USD", "net": 9.5, "gross": 10.5}
    ]
    assert totals["ea_qualified_paper"]["amounts"] == [
        {"currency": "EUR", "net": 7.0, "gross": 7.5}
    ]
    assert (totals["ai_signal_paper"]["rows"], totals["ai_signal_paper"]["open"]) == (3, 1)
    assert (totals["ai_signal_paper"]["closed"], totals["ai_signal_paper"]["unknown"]) == (2, 1)
    assert totals["ai_signal_paper"]["amounts"] == [{"currency": None, "net": 20.0, "gross": None}]
    # deals: 0 - 0.45 and 25.40 - 0.45
    assert totals["demo"]["amounts"] == [{"currency": None, "net": 24.5, "gross": 25.4}]
    assert (totals["demo"]["rows"], totals["demo"]["closed"]) == (2, 1)
    # the per-mode total equals the sum of that mode's rows over all pages
    rows = _all(loaded, limit=2)
    for mode, total in totals.items():
        nets = [
            r["net"]
            for r in rows
            if r["mode"] == mode and r["net"] is not None and r["status"] != "open"
        ]
        assert round(sum(nets), 2) == sum(a["net"] for a in total["amounts"]), mode


def test_simulated_and_broker_amounts_are_never_summed(loaded: TestClient) -> None:
    body = loaded.get(ROUTE).json()
    simulated = sum(
        a["net"] for t in body["totals"].values() if t["basis"] == "simulated" for a in t["amounts"]
    )
    broker = sum(
        a["net"] for t in body["totals"].values() if t["basis"] == "broker" for a in t["amounts"]
    )
    combined = round(simulated + broker, 2)

    def numbers(value: Any) -> list[float]:
        if isinstance(value, dict):
            return [n for v in value.values() for n in numbers(v)]
        if isinstance(value, list):
            return [n for v in value for n in numbers(v)]
        return (
            [round(float(value), 2)]
            if isinstance(value, int | float) and not isinstance(value, bool)
            else []
        )

    assert combined not in numbers(body["totals"]) and combined not in numbers({k: v for k, v in body.items()
                                                                                  if k != "rows"})  # fmt: skip
    assert set(body) == {
        "format",
        "filters",
        "limit",
        "modes",
        "rows",
        "next_cursor",
        "totals",
        "excluded_sources",
        "notice",
        "notice_msg",
    }  # no grand total field
    for total in body["totals"].values():  # each mode has exactly one basis
        assert total["basis"] == ledger.BASIS[total["mode"]]


def test_excluded_sources_are_labelled_and_their_rows_never_appear(loaded: TestClient) -> None:
    body = loaded.get(ROUTE).json()
    excluded = {e["source"]: e for e in body["excluded_sources"]}
    assert set(excluded) == {"paper_orders, paper_fills, paper_equity_points", "signal_paper_trades:binance_spot",
                             "signal_paper_trades:binance_rule", "signal_paper_trades:binance_veto",
                             "ea_trades:demo", "execution_deals:lab"}  # fmt: skip
    assert excluded["signal_paper_trades:binance_spot"]["decision"] == "D8"
    for e in body["excluded_sources"]:
        assert e["label"] == messages.render(e["label_msg"])
    rows = _all(loaded)
    assert 555.0 not in [r["net"] for r in rows] and 1000.0 not in [r["net"] for r in rows]
    assert all(r["source"] != "execution_deals" or r["net"] != 0.55 for r in rows)


def test_filters_mode_strategy_and_terminal(loaded: TestClient) -> None:
    only = loaded.get(ROUTE, params={"mode": "ea_experimental_paper"}).json()
    assert {r["mode"] for r in only["rows"]} == {"ea_experimental_paper"} and len(only["rows"]) == 2
    assert set(only["totals"]) == {"ea_experimental_paper"}
    by_version = _all(loaded, strategy_version=V_QUAL)
    assert [r["mode"] for r in by_version] == ["ea_qualified_paper"]
    by_terminal = _all(loaded, terminal=TERM)
    assert sorted(r["mode"] for r in by_terminal) == ["demo", "demo", "ea_experimental_paper"]
    totals = loaded.get(ROUTE, params={"terminal": TERM}).json()["totals"]
    assert totals["exploratory_paper"]["rows"] == 0 and totals["ai_signal_paper"]["rows"] == 0
    assert totals["ea_experimental_paper"]["amounts"] == [
        {"currency": "USD", "net": -3.0, "gross": -2.5}
    ]
    assert loaded.get(ROUTE, params={"mode": "paper_legacy"}).status_code == 422
    assert loaded.get(ROUTE, params={"mode": "real"}).status_code == 422


def test_pagination_is_bounded_complete_and_ordered(loaded: TestClient) -> None:
    assert loaded.get(ROUTE, params={"limit": 0}).status_code == 422
    assert loaded.get(ROUTE, params={"limit": 201}).status_code == 422
    first = loaded.get(ROUTE, params={"limit": 3}).json()
    assert len(first["rows"]) == 3 and first["next_cursor"] and first["limit"] == 3
    pages = _all(loaded, limit=3)
    every = loaded.get(ROUTE, params={"limit": 200}).json()
    assert every["next_cursor"] is None
    assert [r["id"] for r in pages] == [r["id"] for r in every["rows"]]
    assert len({r["id"] for r in pages}) == len(pages) == 11
    stamps = [r["closed_at"] or r["opened_at"] for r in pages]
    assert stamps == sorted(stamps, reverse=True)
    bad = loaded.get(ROUTE, params={"cursor": "not-a-cursor"})
    assert (
        bad.status_code == 422
        and bad.json()["detail"]["message_msg"]["code"] == "ledger.invalid_cursor"
    )
    forged = ledger.Cursor(NOW, "paper_orders", "1")
    assert loaded.get(ROUTE, params={"cursor": forged.encode()}).status_code == 422


def test_rows_with_equal_times_across_sources_are_neither_lost_nor_repeated(
    client: TestClient,
) -> None:
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        _portfolio(db, "exp-2", "experimental_paper")
        for seq in range(1, 6):
            _ea(db, "exp-2", seq, V_EXP, 1.0, 1.0, 5)  # five trades at the same exit time
    rows = _all(client, limit=2)
    assert len(rows) == 5 and len({r["id"] for r in rows}) == 5


def test_the_get_writes_nothing(loaded: TestClient) -> None:
    database = loaded.app.state.context.database  # type: ignore[attr-defined]
    tables = (ConfigVersion, EaTrade, SignalPaperTrade, ExecutionDeal)
    with database.session() as db:
        before = [db.query(t).count() for t in tables]
    _all(loaded, limit=2)
    with database.session() as db:
        assert [db.query(t).count() for t in tables] == before


def test_numeric_ids_at_one_time_page_without_loss_or_repeat_across_a_digit_boundary(
    client: TestClient,
) -> None:
    """QA F1: ids 1..12 at the same exit time; "9" vs "10" must order as numbers in SQL and in the merge alike."""
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        _portfolio(db, "exp-12", "experimental_paper")
        for seq in range(1, 13):
            _ea(db, "exp-12", seq, V_EXP, 1.0, 1.0, 5)
    for limit in (1, 2, 3, 5):
        rows = _all(client, limit=limit)
        ids = [r["id"] for r in rows]
        assert len(ids) == len(set(ids)) == 12, (limit, ids)
        numbers = [int(i.rsplit("/", 1)[1]) for i in ids]
        assert numbers == sorted(numbers, reverse=True), (limit, ids)


def test_ai_signal_net_excludes_unknown_profits_and_is_null_when_all_are_unknown(
    client: TestClient,
) -> None:
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        _ai(db, "mt5", closed=True, profit=0.0, hours=3, unknown=True)
        _ai(db, "mt5", closed=True, profit=0.0, hours=2, unknown=True)
    total = client.get(ROUTE, params={"mode": "ai_signal_paper"}).json()["totals"][
        "ai_signal_paper"
    ]
    assert (total["closed"], total["unknown"]) == (2, 2)
    assert total["amounts"] == [{"currency": None, "net": None, "gross": None}]
    with database.session() as db:
        _ai(db, "mt5", closed=True, profit=-3.5, hours=1)
    total = client.get(ROUTE, params={"mode": "ai_signal_paper"}).json()["totals"][
        "ai_signal_paper"
    ]
    assert (total["closed"], total["unknown"]) == (3, 2)
    assert total["amounts"] == [{"currency": None, "net": -3.5, "gross": None}]


def test_string_ids_merge_in_code_point_order(client: TestClient) -> None:
    """QA N3: signal_paper_trades ids are strings; equal times page in the same order as the in-memory merge."""
    database = client.app.state.context.database  # type: ignore[attr-defined]
    opened = NOW - timedelta(hours=2)
    with database.session() as db:
        for ident in ("B1", "a1", "_1", "A1", "b1", "10", "9"):
            db.add(SignalPaperTrade(id=ident, instrument="XAUUSD", side="BUY", volume=0.01, entry_price=1.0,
                                    stop_loss=0.9, opened_at=opened, expires_at=opened + timedelta(hours=1),
                                    status="open", engine="mt5", data_origin="paper"))  # fmt: skip
    for limit in (1, 2, 3):
        ids = [r["id"].rsplit("/", 1)[1] for r in _all(client, limit=limit)]
        assert ids == sorted(ids, reverse=True) and len(ids) == 7, (limit, ids)
