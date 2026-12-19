"""OD-47: Intraday PAPER has an emergency stop of its own. Scalping, crypto and the global kill switch are separate."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import ConfigAuditEvent, ScalpPosition, SignalPaperTrade, SystemEvent
from maq_api.services.engine_guard import SCALPING, engine_switch, global_switch, halted
from maq_risk.models import KillSwitchMode

from .test_crypto_phase0 import reauth
from .test_scalping_engine import Rig

URL = "/api/v1/config/intraday-halt"


@pytest.fixture(autouse=True)
def released() -> Iterator[None]:
    yield
    engine_switch("mt5").release()
    global_switch().release()


def test_it_stops_freely_resumes_with_reauth_and_is_recorded(client: TestClient) -> None:
    stopped = client.put(URL, json={"halted": True, "mode": "flatten", "reason": "news"})
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["halted"] and stopped.json()["own"]["mode"] == "flatten" and stopped.json()["global"] is None
    halt = halted("mt5")
    assert halt is not None and halt.flatten and "mt5 kill switch" in halt.reason()
    assert client.put(URL, json={"halted": False}).status_code == 403 and halted("mt5") is not None
    resumed = client.put(URL, json={"halted": False, **reauth(client)})
    assert resumed.status_code == 200 and resumed.json() == {"halted": False, "own": None, "global": None}
    assert client.put(URL, json={"halted": True, "mode": "liquidate"}).status_code == 422 and halted("mt5") is None
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        audited = [(e.action, e.target_id) for e in db.scalars(select(ConfigAuditEvent))]
        codes = [e.code for e in db.scalars(select(SystemEvent))]
    assert ("config.intraday_halt", "mt5") in audited and ("config.intraday_resume", "mt5") in audited
    assert "intraday_engine_halted" in codes and "intraday_engine_resumed" in codes


def test_nobody_without_a_session_can_use_it(make_client: Any) -> None:
    assert make_client(authenticated=False).put(URL, json={"halted": True}).status_code in (401, 403)
    assert halted("mt5") is None


def test_the_engines_are_independent_and_the_global_switch_stops_all(client: TestClient) -> None:
    client.put(URL, json={"halted": True})
    assert halted("mt5") is not None and halted(SCALPING) is None and halted("binance_spot") is None and global_switch().state() is None
    page = client.get("/api/v1/charts/intraday").json()
    assert page["status"] == "halted" and page["status_reason"] == "Intraday PAPER is stopped by the operator"
    assert page["halt"]["own"]["mode"] == "halt_new" and page["halt"]["global"] is None
    engine_switch("mt5").release()
    engine_switch("binance_spot").engage(KillSwitchMode.HALT_NEW, "test", by="test")
    try:
        assert halted("mt5") is None and halted(SCALPING) is None
    finally:
        engine_switch("binance_spot").release()
    global_switch().engage(KillSwitchMode.HALT_NEW, "test", by="test")
    assert halted("mt5") is not None and halted(SCALPING) is not None
    client.put(URL, json={"halted": False, **reauth(client)})  # releasing Intraday never releases the global switch
    page = client.get("/api/v1/charts/intraday").json()
    assert halted("mt5") is not None and page["status"] == "halted" and page["halt"]["own"] is None and page["halt"]["global"] is not None


def test_an_unreadable_file_stops_intraday_only(client: TestClient) -> None:
    path = engine_switch("mt5").path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken", encoding="utf-8")
    assert halted("mt5") is not None and halted(SCALPING) is None
    assert client.get("/api/v1/charts/intraday").json()["status"] == "halted"


def test_a_stopped_intraday_engine_makes_no_paid_request(make_client: Any) -> None:
    client = make_client(paid_analysis_enabled=True)
    client.put(URL, json={"halted": True})
    refused = client.post("/api/v1/analysis/requests", json={"instrument": "XAUUSD", "timeframe": "M15", "mode": "research",
                                                             "agents": ["gpt", "deepseek"]})  # fmt: skip
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "halted"


def _open_intraday(rig: Rig) -> None:
    """An Intraday position priced by primary, as in the app (the rig's helper uses the scalping feed)."""
    scalping, rig.monitor = rig.monitor, rig.primary
    try:
        rig.intraday()
    finally:
        rig.monitor = scalping


def test_an_emergency_stop_closes_intraday_and_scalping_goes_on(make_client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Both engines hold a position. Intraday's is closed at its own terminal's quote; Scalping keeps its own and opens another."""
    rig = Rig(make_client(scalping_paper=True, background_tasks=False), monkeypatch)
    rig.start()
    _open_intraday(rig)
    rig.signal("one", 1000)
    rig.tick(1000)
    engine_switch("mt5").engage(KillSwitchMode.FLATTEN, "test", by="test")
    rig.ctx.paper_tick()
    rig.tick(1000)
    with rig.ctx.database.session() as db:
        trade = db.scalars(select(SignalPaperTrade)).one()
        assert trade.status == "closed" and trade.close_reason == "kill_switch" and trade.exit_price is not None and trade.exit_price > 4000
        assert [p.status for p in db.scalars(select(ScalpPosition))] == ["open"]
    assert "kill_switch" not in rig.engine.blockers and rig.engine.running
    rig.signal("two", 1001.5)
    rig.tick(1001.5)
    assert rig.statuses() == ["open", "open"]


def test_stopping_scalping_leaves_intraday_running(make_client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(make_client(scalping_paper=True, background_tasks=False), monkeypatch)
    rig.start()
    _open_intraday(rig)
    assert rig.client.post("/api/v1/scalping/emergency-stop", json={"reason": "synthetic"}).status_code == 200
    rig.ctx.paper_tick()
    assert halted("mt5") is None and rig.client.get("/api/v1/charts/intraday").json()["status"] == "running"
    with rig.ctx.database.session() as db:
        assert db.scalars(select(SignalPaperTrade)).one().status == "open"


@pytest.mark.parametrize("unreadable", [False, True])
def test_a_global_halt_never_hides_the_emergency_stop(make_client: Any, monkeypatch: pytest.MonkeyPatch, unreadable: bool) -> None:
    """The global switch only stops new entries here; Intraday's own emergency stop still closes its position."""
    rig = Rig(make_client(scalping_paper=True, background_tasks=False), monkeypatch)
    rig.start()
    _open_intraday(rig)
    global_switch().engage(KillSwitchMode.HALT_NEW, "test", by="test")
    if unreadable:
        global_switch().path.write_text("{broken", encoding="utf-8")
    rig.ctx.paper_tick()
    with rig.ctx.database.session() as db:
        assert db.scalars(select(SignalPaperTrade)).one().status == "open"
    assert rig.client.put(URL, json={"halted": True, "mode": "flatten"}).status_code == 200
    assert rig.client.put(URL, json={"halted": True, "mode": "halt_new"}).json()["own"]["mode"] == "flatten"  # never taken back
    halt = halted("mt5")
    assert halt is not None and halt.scope == "global" and halt.flatten and not halted(SCALPING).flatten  # type: ignore[union-attr]
    rig.ctx.paper_tick()
    with rig.ctx.database.session() as db:
        assert db.scalars(select(SignalPaperTrade)).one().close_reason == "kill_switch"


@pytest.mark.parametrize("engine", ["mt5", "binance_spot"])
def test_the_shadow_copies_follow_the_intraday_stop_and_not_the_crypto_one(make_client: Any, monkeypatch: pytest.MonkeyPatch, engine: str) -> None:
    from maq_api.fusion2 import shadow
    from maq_api.services import signal_paper

    ctx = make_client(background_tasks=False).app.state.context
    monkeypatch.setattr(shadow.Runner, "possible", property(lambda _: True))
    monkeypatch.setattr(shadow.Runner, "quote", lambda *_: None)
    monkeypatch.setattr(signal_paper, "CRYPTO_LEDGERS", ())
    monkeypatch.setattr(ctx.analysis, "crypto", SimpleNamespace(feed=SimpleNamespace(active=True)))
    switch = engine_switch(engine)
    switch.engage(KillSwitchMode.FLATTEN, "test", by="test")
    try:
        ctx.paper_tick()
    finally:
        switch.release()
    poll = ctx._shadow_polls[-1]
    assert (poll.flatten, poll.halted) == ((True, True) if engine == "mt5" else (False, False))


def test_the_ribbon_names_the_global_switch_only(client: TestClient) -> None:
    client.put(URL, json={"halted": True})
    assert client.get("/api/v1/control-state").json()["kill_switch_engaged"] is False
    global_switch().engage(KillSwitchMode.HALT_NEW, "test", by="test")
    assert client.get("/api/v1/control-state").json()["kill_switch_engaged"] is True
