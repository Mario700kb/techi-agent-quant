"""Crypto plan phase 0 (operator approved 2026-11-22): the Binance engine is separate from MT5.

Own fusion / risk values (config/engines/binance_spot.yaml, capped by the hard limits), its own
analysis schedule, and its own kill switch; the global kill switch now stops both engines.
"""

from __future__ import annotations

import shutil
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import AnalysisRequest, ConfigAuditEvent, SignalPaperTrade, SystemEvent
from maq_api.services import signal_paper
from maq_api.services.engine_guard import engine_switch, global_switch, halted
from maq_api.services.engine_profile import load_profile
from maq_core.config import ConfigError
from maq_markets.binance.testing import FakeBinance
from maq_risk.models import KillSwitchMode
from tests.auth_support import PASSWORD, fresh_code
from tests.factories import research_signal

from .test_crypto_paper import NOW, FakeCrypto, btc_signal

REPO_CONFIG = Path(__file__).resolve().parents[3] / "config"
GATE = {"binance_enabled": True, "binance_reachability_passed": "2026-11-22"}


def reauth(client: TestClient) -> dict[str, str]:
    return {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]


# --------------------------------------------------------------------------- profiles
def test_the_crypto_profile_overrides_only_crypto(tmp_path: Path) -> None:
    crypto, mt5 = load_profile(REPO_CONFIG, "binance_spot"), load_profile(REPO_CONFIG, "mt5")
    assert crypto.risk["account_level"]["max_open_risk"] == 0.02
    assert mt5.risk["account_level"]["max_open_risk"] == 0.03  # MT5 exactly as the shared file
    assert crypto.fusion == mt5.fusion  # fusion unchanged until data justify a change
    assert crypto.paper.max_position_fraction == 0.5 and mt5.paper.max_position_fraction is None
    assert crypto.risk_model.trade_level.per_trade_risk == 0.01


def _config_with(tmp_path: Path, profile: dict[str, Any] | None) -> Path:
    target = tmp_path / "config"
    shutil.copytree(REPO_CONFIG, target)
    path = target / "engines" / "binance_spot.yaml"
    if profile is None:
        path.unlink()
    else:
        path.write_text(yaml.safe_dump(profile), encoding="utf-8")
    return target


def test_a_profile_can_never_loosen_the_hard_limits(tmp_path: Path) -> None:
    config = _config_with(tmp_path, {"risk": {"trade_level": {"per_trade_risk": 0.05}}})
    with pytest.raises(ConfigError, match="per_trade_risk"):
        load_profile(config, "binance_spot")


def test_unknown_profile_keys_are_refused_and_a_missing_file_means_shared(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_profile(_config_with(tmp_path / "a", {"leverage": 3}), "binance_spot")
    shared = load_profile(_config_with(tmp_path / "b", None), "binance_spot")
    assert shared.risk["account_level"]["max_open_risk"] == 0.03 and shared.source == "shared"


@pytest.fixture
def env(client: TestClient) -> tuple[Any, Any, FakeCrypto]:
    context = client.app.state.context  # type: ignore[attr-defined]
    market = FakeCrypto()
    market.quote(60_000.00, 60_000.01)
    return context.database, context.recorder, market


def test_one_position_never_takes_more_than_half_the_ledger(env: Any) -> None:
    database, recorder, market = env
    with database.session() as session:  # a 100 USDT stop at 1 % would buy 1 BTC (60 000 USDT)
        trade = signal_paper.open_from_signal(
            session, recorder, market, run_id=None, request_id="r1", instrument="BTCUSDT",
            final_signal=btc_signal(sl_price=100.0, tp_price=1000.0), per_trade_risk=0.01,
            atr_value=120.0, now=NOW, engine=signal_paper.BINANCE_SPOT,
            max_position_fraction=0.5)  # fmt: skip
        assert not isinstance(trade, str), trade
        assert trade.volume * trade.entry_price <= 5_000.0 + 1e-6
        assert (trade.details or {})["max_position_fraction"] == 0.5


# --------------------------------------------------------------------------- kill switches
def test_engine_switch_stops_only_crypto_and_the_global_one_stops_both(client: TestClient) -> None:
    assert halted("binance_spot") is None and halted("mt5") is None
    engine_switch("binance_spot").engage(KillSwitchMode.HALT_NEW, "test", by="test")
    crypto = halted("binance_spot")
    assert crypto is not None and crypto.scope == "binance_spot" and halted("mt5") is None
    global_switch().engage(KillSwitchMode.HALT_NEW, "all", by="test")
    assert halted("mt5") is not None and halted("binance_spot").scope == "global"  # type: ignore[union-attr]
    global_switch().release()
    engine_switch("binance_spot").release()
    assert halted("binance_spot") is None


def test_flatten_closes_only_the_crypto_ledger(env: Any) -> None:
    database, recorder, market = env
    with database.session() as session:
        signal_paper.open_from_signal(
            session, recorder, market, run_id=None, request_id="r1", instrument="BTCUSDT",
            final_signal=btc_signal(sl_price=900.0, tp_price=2000.0), per_trade_risk=0.01,
            atr_value=600.0, now=NOW, engine=signal_paper.BINANCE_SPOT)  # fmt: skip
        session.add(SignalPaperTrade(instrument="EURUSD", side="BUY", volume=0.1, entry_price=1.1,
                                     stop_loss=1.09, take_profit=1.12, opened_at=NOW,
                                     expires_at=NOW + timedelta(hours=1), status="open",
                                     data_origin="paper"))  # fmt: skip
    with database.session() as session:
        assert (
            signal_paper.flatten(session, recorder, market, engine=signal_paper.BINANCE_SPOT) == 1
        )
    with database.session() as session:
        rows = {
            t.instrument: (t.status, t.close_reason)
            for t in session.scalars(select(SignalPaperTrade))
        }
    assert rows == {"BTCUSDT": ("closed", "kill_switch"), "EURUSD": ("open", None)}


@pytest.fixture
def crypto_client(make_client: Any, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    fake = FakeBinance(lambda: int(time.time() * 1000))
    client = make_client(paid_analysis_enabled=True, binance_transport=fake.transport(), **GATE)
    context = client.app.state.context  # type: ignore[attr-defined]
    client.portal.call(context.binance.poll_once)  # type: ignore[union-attr]
    service = context.analysis

    class Agent:
        def __init__(self, name: str) -> None:
            self.name, self.model, self.last_usage = name, f"fake-{name}", None

        def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
            return research_signal(model=self.name, action="HOLD", context={"regime": "ranging"})

    service._factory = lambda mode, ids: [Agent(i) for i in ids]
    monkeypatch.setattr(service, "selectable_agents", lambda *_a, **_k: dict.fromkeys(("gpt", "deepseek")))
    return client


def _request(client: TestClient, instrument: str) -> Any:
    return client.post("/api/v1/analysis/requests", json={
        "instrument": instrument, "timeframe": "H1", "mode": "research", "agents": ["gpt", "deepseek"]})  # fmt: skip


def test_a_stopped_crypto_engine_refuses_paid_crypto_requests(crypto_client: TestClient) -> None:
    engine_switch("binance_spot").engage(KillSwitchMode.HALT_NEW, "operator test", by="test")
    try:
        refused = _request(crypto_client, "BTCUSDT")
        assert refused.status_code == 409 and refused.json()["detail"]["error"] == "halted"
        assert "binance_spot kill switch" in refused.json()["detail"]["message"]
    finally:
        engine_switch("binance_spot").release()
    assert _request(crypto_client, "BTCUSDT").status_code == 201


def test_the_halt_route_stops_freely_and_resumes_only_with_reauth(
    crypto_client: TestClient,
) -> None:
    url = "/api/v1/config/crypto-halt"
    stopped = crypto_client.put(url, json={"halted": True, "mode": "flatten", "reason": "news"})
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["halt"]["crypto"]["mode"] == "flatten" and halted("binance_spot")
    assert halted("mt5") is None  # MT5 untouched
    assert crypto_client.put(url, json={"halted": False}).status_code == 403  # reauth required
    assert halted("binance_spot") is not None
    resumed = crypto_client.put(url, json={"halted": False, **reauth(crypto_client)})
    assert resumed.status_code == 200 and resumed.json()["halt"]["halted"] is False
    database = crypto_client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        actions = [e.action for e in db.scalars(select(ConfigAuditEvent))]
        codes = [e.code for e in db.scalars(select(SystemEvent))]
    assert "config.crypto_halt" in actions and "config.crypto_resume" in actions
    assert "crypto_engine_halted" in codes and "crypto_engine_resumed" in codes
    assert crypto_client.put(url, json={"halted": True, "mode": "liquidate"}).status_code == 422


# --------------------------------------------------------------------------- schedules
SCHEDULE = "/api/v1/config/analysis-schedule"


def test_the_two_schedules_are_separate(crypto_client: TestClient) -> None:
    mt5 = crypto_client.get(SCHEDULE).json()
    crypto = crypto_client.get(SCHEDULE, params={"profile": "binance_spot"}).json()
    assert mt5["profile"] == "mt5" and crypto["profile"] == "binance_spot"
    assert crypto["instruments"] == ["BTCUSDT", "ETHUSDT"] and "BTCUSDT" not in mt5["instruments"]
    body = {"instruments": ["BTCUSDT", "ETHUSDT"], "timeframe": "H1", "interval_minutes": 60,
            "agents": ["gpt", "deepseek"], **reauth(crypto_client)}  # fmt: skip
    saved = crypto_client.put(SCHEDULE, params={"profile": "binance_spot"}, json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["config"]["timeframe"] == "H1"
    assert crypto_client.get(SCHEDULE).json()["config"]["instruments"] == []  # MT5 untouched
    wrong = crypto_client.put(SCHEDULE, json={"instruments": ["BTCUSDT"], **reauth(crypto_client)})
    assert wrong.status_code == 422  # the MT5 schedule takes MT5 instruments only
    wrong = crypto_client.put(SCHEDULE, params={"profile": "binance_spot"},
                              json={"instruments": ["EURUSD"], **reauth(crypto_client)})  # fmt: skip
    assert wrong.status_code == 422


def test_the_crypto_schedule_runs_with_its_own_prefix_and_stops_on_its_switch(
    crypto_client: TestClient,
) -> None:
    body = {"instruments": ["BTCUSDT"], "timeframe": "H1", "interval_minutes": 60,
            "agents": ["gpt", "deepseek"], "enabled": True, **reauth(crypto_client)}  # fmt: skip
    assert (
        crypto_client.put(SCHEDULE, params={"profile": "binance_spot"}, json=body).status_code
        == 200
    )
    context = crypto_client.app.state.context  # type: ignore[attr-defined]
    scheduler = context.scheduler
    engine_switch("binance_spot").engage(KillSwitchMode.HALT_NEW, "pause", by="test")
    try:
        assert crypto_client.portal.call(scheduler.tick_profile, "binance_spot") == "halted"  # type: ignore[union-attr]
    finally:
        engine_switch("binance_spot").release()
    assert crypto_client.portal.call(scheduler.tick_profile, "binance_spot") == "started"  # type: ignore[union-attr]
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with context.database.session() as db:
            if context.analysis.active(db) is None:
                break
        time.sleep(0.05)
    with context.database.session() as db:
        keys = [r.idempotency_key for r in db.scalars(select(AnalysisRequest))]
        from maq_api.services import analysis_schedule

        assert analysis_schedule.runs_today(db, profile=analysis_schedule.CRYPTO_PROFILE) == 1
        assert analysis_schedule.runs_today(db) == 0  # the MT5 profile's count is separate
    assert len(keys) == 1 and keys[0].startswith("schedc-")


def test_a_crypto_symbol_saved_in_the_mt5_schedule_before_the_split_is_dropped(
    crypto_client: TestClient,
) -> None:
    """Found live 2026-11-22: the MT5 schedule kept BTCUSDT from before phase 0, the card hid it but
    sent it back on every save, and the server refused ("unknown: BTCUSDT")."""
    from maq_api.db.models import DashboardSetting
    from maq_api.services import analysis_schedule

    context = crypto_client.app.state.context  # type: ignore[attr-defined]
    with context.database.session() as db:
        db.add(DashboardSetting(key="analysis_schedule", value={
            **analysis_schedule.DEFAULTS, "instruments": ["BTCUSDT"], "timeframe": "H1",
            "agents": ["gpt", "deepseek"]}))  # fmt: skip
    view = crypto_client.get(SCHEDULE).json()
    assert view["config"]["instruments"] == [] and view["dropped_instruments"] == ["BTCUSDT"]
    saved = crypto_client.put(SCHEDULE, json={"instruments": ["EURUSD"], "interval_minutes": 30,
                                              **reauth(crypto_client)})  # fmt: skip
    assert saved.status_code == 200, saved.text
    assert saved.json()["config"]["instruments"] == ["EURUSD"]
    with context.database.session() as db:
        stored = db.get(DashboardSetting, "analysis_schedule").value
    assert stored["instruments"] == ["EURUSD"]  # the stale crypto symbol is gone for good


def test_the_mt5_schedule_never_runs_a_crypto_symbol(crypto_client: TestClient) -> None:
    from maq_api.db.models import DashboardSetting
    from maq_api.services import analysis_schedule

    context = crypto_client.app.state.context  # type: ignore[attr-defined]
    with context.database.session() as db:  # a stale config, enabled
        db.add(DashboardSetting(key="analysis_schedule", value={
            **analysis_schedule.DEFAULTS, "enabled": True, "instruments": ["BTCUSDT"],
            "timeframe": "H1", "agents": ["gpt", "deepseek"]}))  # fmt: skip
    result = crypto_client.portal.call(context.scheduler.tick_profile, "mt5")  # type: ignore[union-attr]
    assert result == "no_instrument"
    with context.database.session() as db:
        assert list(db.scalars(select(AnalysisRequest))) == []
