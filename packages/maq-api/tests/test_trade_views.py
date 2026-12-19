"""CH-2: each chart page shows one portfolio from its own terminal, and no blinded experiment."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import ScalpPosition, ShadowExperiment, ShadowPosition, SignalPaperTrade
from maq_api.market_source import EA_SCALPING
from maq_api.scalping import control, ledger, protocol
from maq_api.services.trade_views import drawdown

from .scalping_support import CONFIG, activate, bind_terminal
from .test_scalping_engine import Rig

URL = "/api/v1/charts"


@pytest.fixture
def rig(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> Rig:
    return Rig(make_client(scalping_paper=True), monkeypatch)


def test_drawdown_counts_from_the_highest_value() -> None:
    assert drawdown([]) == {"current": None, "current_share": None, "max": None, "max_share": None}
    assert drawdown([100.0, 110.0, 99.0, 105.0]) == {"current": 5.0, "current_share": round(5 / 110, 6), "max": 11.0, "max_share": 0.1}
    assert drawdown([100.0, 120.0])["max"] == 0.0


def test_the_scalping_page_shows_levels_exits_and_evidence(rig: Rig) -> None:
    with rig.ctx.database.session() as db:
        bind_terminal(db)
    assert rig.client.get(f"{URL}/scalping").json()["account"]["balance"] is None  # never activated is not zero
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    rig.tick(1020, 60)  # beyond the target after a gap
    rig.signal("two", 1020)
    rig.tick(1020)
    body = rig.client.get(f"{URL}/scalping").json()
    assert body["source"] == {"terminal_id": EA_SCALPING, "broker_server": "Synthetic-Demo", "account_type": "raw_spread",
                              "account_login_masked": "*****870"}  # fmt: skip
    by = {p["strategy"]: p for p in body["positions"]}
    one, two = by["s-one"], by["s-two"]
    assert one["close_reason"] == "gap_unresolved" and one["evidence"] == "inconclusive" and one["notes"] and one["exit_price"] and one["net"] > 0
    assert two["status"] == "open" and two["stop_loss"] < two["entry_price"] < two["take_profit"] and two["evidence"] is None
    assert one["source"]["terminal_id"] == EA_SCALPING and one["held_seconds"] >= 60 and one["net_r"] > 0
    assert {(s["strategy"], s["accepted"]) for s in body["signals"]} == {("s-one", True), ("s-two", True)}
    assert body["account"]["closed"] == 1 and body["account"]["drawdown"]["max"] is not None


def test_the_intraday_page_never_shows_scalping_and_the_reverse(rig: Rig) -> None:
    at = datetime.now(UTC)
    with rig.ctx.database.session() as db:
        for key, changed in (("good", False), ("moved", True), ("old", None)):
            facts: dict[str, Any] = {} if changed is None else {
                "quote_provenance": {"broker_server": "Synthetic-Demo", "account_login_masked": "*****361"},
                "exit_evidence": {"server_changed": changed}}  # fmt: skip
            db.add(SignalPaperTrade(id=key, engine="mt5", instrument="XAUUSD", side="BUY", volume=0.1, entry_price=1000.0, stop_loss=990.0,
                                    take_profit=1020.0, risk_money=100.0, opened_at=at - timedelta(hours=2), closed_at=at - timedelta(hours=1),
                                    expires_at=at, status="closed", exit_price=990.0, close_reason="stop_loss", profit=-100.0,
                                    details={"sizing_version": 99, **facts}))  # fmt: skip
        db.add(SignalPaperTrade(id="euro", engine="mt5", instrument="EURUSD", side="BUY", volume=0.1, entry_price=1.0, stop_loss=0.9,
                                risk_money=100.0, opened_at=at, expires_at=at, status="closed", exit_price=1.0, closed_at=at, profit=0.0, details={}))  # fmt: skip
        db.add(ShadowExperiment(key="SQ-TEST", kind="exit_pair", protocol={}, protocol_sha256="0" * 64, status="running", observation_start=at,
                                data_use_reference="synthetic", created_at=at))  # fmt: skip
        db.flush()
        db.add(ShadowPosition(id="BLINDED-COPY", experiment_key="SQ-TEST", arm="P4", pair_id="p", instrument="XAUUSD", side="BUY", volume=0.1,
                              entry_price=1000.0, initial_stop=990, stop=995, initial_risk=100, money_per_price=10, opened_at=at,
                              expires_at=at, status="closed", state_version=2, breakeven_done=False, net=-12.5))  # fmt: skip
    rig.start()
    rig.signal("one", 1000)
    rig.tick(1000)
    intraday, scalping = (rig.client.get(f"{URL}/{p}").json() for p in ("intraday", "scalping"))
    assert {p["id"]: p["evidence"] for p in intraday["positions"]} == {"good": "recorded", "moved": "inconclusive", "old": "unknown"}
    assert intraday["source"]["terminal_id"] == "primary" and intraday["source"]["account_login_masked"] == "*****361"
    assert intraday["account"]["drawdown"]["max"] == 300.0 and intraday["positions"][0]["net_r"] == -1.0
    assert [p["strategy"] for p in scalping["positions"]] == ["s-one"]
    assert {p["source"]["terminal_id"] for p in intraday["positions"]} == {"primary"}  # also those without a recorded server
    for body in (intraday, scalping):
        assert "BLINDED" not in json.dumps(body) and "shadow" not in json.dumps(body).lower()


def test_every_position_and_signal_keeps_the_terminal_that_priced_it(rig: Rig) -> None:
    """Protocol 1 was priced by primary. It says so for ever, also where the older release recorded no terminal."""
    with rig.ctx.database.session() as db:
        bind_terminal(db)
        activate(db, CONFIG, rig.now, protocol_sha256=protocol.PROTOCOL_V1_SHA256)
    rig.tick(1000)
    rig.signal("one", 1000)
    rig.tick(1000)
    read = lambda: rig.client.get(f"{URL}/scalping").json()  # noqa: E731
    body = read()
    assert body["source"]["terminal_id"] == "primary" and [s["source"]["terminal_id"] for s in body["signals"]] == ["primary"]
    assert [(p["status"], p["source"]["terminal_id"], p["source"]["account_login_masked"]) for p in body["positions"]] == [("open", "primary", "*****361")]
    with rig.ctx.database.session() as db:
        for p in db.scalars(select(ScalpPosition)):  # as v03.26.x stored it
            p.details = {k: v for k, v in (p.details or {}).items() if k != "source"}
        control.stop(db, None, "synthetic", emergency=False)
    rig.tick(997)  # its stop, on its own terminal; not so far that the daily breaker ends the day
    rig.now += timedelta(minutes=5)
    with rig.ctx.database.session() as db:
        activate(db, CONFIG, rig.now)
    rig.tick(1000)
    rig.signal("two", 1000)
    rig.tick(1000)
    body = read()
    assert body["source"]["terminal_id"] == EA_SCALPING
    assert {p["strategy"]: p["source"]["terminal_id"] for p in body["positions"]} == {"s-one": "primary", "s-two": EA_SCALPING}
    assert {s["strategy"]: s["source"]["terminal_id"] for s in body["signals"]} == {"s-one": "primary", "s-two": EA_SCALPING}
    assert {s["strategy"]: s["source"]["account_login_masked"] for s in body["signals"]} == {"s-one": None, "s-two": "*****870"}  # the first one's login was never stored
    with rig.ctx.database.session() as db:
        ledger.event(db, rig.now, "decision", "refused", code="same_price_entry", details={"strategy": "s-refused", "side": "BUY"})
    assert {s["strategy"]: s["source"] for s in read()["signals"]}["s-refused"] == body["source"]  # the source its experiment is bound to
    with rig.ctx.database.session() as db:  # the clock was set back just after the second activation: the first one's signal looks later
        late = rig.now + timedelta(minutes=1)
        ledger.event(db, late, "decision", "accepted", details={"strategy": "s-late", "side": "BUY", "position": next(p["id"] for p in body["positions"] if p["strategy"] == "s-one")})
    assert {s["strategy"]: s["source"]["terminal_id"] for s in read()["signals"]}["s-late"] == "primary"
    rig.patch.setattr(protocol, "TERMINALS", {protocol.PROTOCOL_SHA256: EA_SCALPING})
    assert {p["strategy"]: p["source"]["terminal_id"] for p in read()["positions"]}["s-one"] is None  # a protocol this release does not know


def test_a_chart_names_its_terminal_and_never_gets_another_one(rig: Rig) -> None:
    assert rig.client.get("/api/v1/charts/other").status_code == 422
    for path in ("market/XAUUSD/bars", "market/ticks"):
        rig.patch.delitem(rig.ctx.terminal_markets, EA_SCALPING, raising=False)
        body = rig.client.get(f"/api/v1/{path}", params={"terminal": EA_SCALPING}).json()
        assert body["state"] == "not_configured" and not body.get("bars") and not body.get("ticks") and body["source"] is None
    assert rig.client.get("/api/v1/market/ticks", params={"terminal": "../x"}).status_code == 422
