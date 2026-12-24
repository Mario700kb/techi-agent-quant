"""Protocol 5 (OD-49, operator 2026-12-23): the operator's own risk values limit the virtual scalping account, nothing else does.

Synthetic ticks only. Version 4's sessions, signals, fills and exits run again under version 5 in test_scalping_ticks.py."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from maq_api.db.models import ScalpDay
from maq_api.scalping import config as cfg
from maq_api.scalping import control, ledger, protocol, shadow, view
from maq_api.scalping.config import ScalpingConfig
from maq_api.scalping.risk import Approved, Limits, Portfolio, Refused, breaker_hit, decide
from maq_api.scalping.tick_engine import TickEngine
from maq_api.services.ai_accounts import ConfigError

from .scalping_support import NOW, SPEC, VALUE, activate, bind_terminal, candidate, market
from .test_fusion2_integration import reauth
from .test_scalping_ticks import TickRig, last

WIDE = ScalpingConfig(daily_drawdown_limit=0.5, risk_per_position=0.02, max_aggregate_risk=0.10)


def rig_of(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, version: str
) -> TickRig:
    monkeypatch.setitem(protocol.LIVE_V4, "ticks_in_window_min", 0)
    monkeypatch.setitem(protocol.LIVE_V4, "settled_s", 0)
    return TickRig(
        make_client(scalping_paper=True, scalping_tick_protocol=True, background_tasks=False),
        monkeypatch,
        version,
    )


def begin(rig: TickRig, config: ScalpingConfig) -> None:
    with rig.ctx.database.session() as db:
        bind_terminal(db)
        activate(db, config, rig.now, protocol_sha256=rig.version)
    rig.send(1000, run=False)
    rig.engine.tick(rig.now)


def after_a_loss(share: float) -> Portfolio:
    return Portfolio(
        balance=10_000.0 * (1 - share),
        peak_balance=10_000.0,
        baseline=10_000.0,
        breaker_tripped=False,
        exposures=(),
    )


def test_the_day_goes_on_past_three_percent_until_the_operators_own_limit(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The finding: from about 3 % on every signal of the rest of the session was refused (``daily_risk_exhausted``)."""
    rig = rig_of(make_client, monkeypatch, protocol.PROTOCOL_V5_SHA256)
    begin(rig, WIDE)
    own = rig.engine.limits()
    assert own is not None

    def ask(config: ScalpingConfig, limits: Limits, share: float) -> Approved | Refused:
        return decide(
            config, limits, after_a_loss(share), candidate("x"), market(1000, NOW), SPEC, VALUE, NOW
        )

    approved_profile, shared = (
        ScalpingConfig(),
        Limits(per_trade_risk=0.01, daily_loss=0.03, open_risk=0.03, positions=5, max_drawdown=0.5),
    )
    before = ask(approved_profile, shared, 0.0299)
    assert isinstance(before, Refused) and before.code == "daily_risk_exhausted"
    assert isinstance(
        ask(WIDE, shared, 0.04), Refused
    )  # the shared 3 % would have cut the operator's 50 % back
    for share in (0.04, 0.2, 0.45):
        assert isinstance(ask(WIDE, own, share), Approved), share
    assert not breaker_hit(WIDE, own, after_a_loss(0.49)) and breaker_hit(
        WIDE, own, after_a_loss(0.5)
    )
    stopped = ask(WIDE, own, 0.5)
    assert isinstance(stopped, Refused) and stopped.code == "daily_loss_breaker"


def test_the_engine_sizes_with_the_configuration_alone(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = rig_of(make_client, monkeypatch, protocol.PROTOCOL_V5_SHA256)
    begin(rig, WIDE)
    rig.open()
    assert 150 < last(rig).risk_money <= 200  # 2 % of 10 000: above the shared 1 % per trade
    with rig.ctx.database.session() as db:
        body = view.view(db, rig.ctx, rig.now)
    assert body["risk"]["day_limit"] == pytest.approx(0.5 * body["risk"]["day_baseline"], abs=0.02)
    assert body["protocol"]["key"] == "SQ-XAU-SCALP-PAPER-06"  # offered; version 5 is the one that runs
    assert body["experiment"]["protocol_sha256"] == protocol.PROTOCOL_V5_SHA256
    assert body["config"]["bounds"]["daily_drawdown_limit"] == {
        "min": 0,
        "max": 1.0,
        "default": 0.03,
    }


def test_version_4_keeps_the_shared_limits(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = rig_of(make_client, monkeypatch, protocol.PROTOCOL_V4_SHA256)
    begin(rig, ScalpingConfig())
    engine, found = rig.engine, rig.engine.limits()
    assert isinstance(engine, TickEngine) and not engine.own_limits
    assert found is not None and (found.daily_loss, found.per_trade_risk, found.open_risk) == (
        0.03,
        0.01,
        0.03,
    )
    with rig.ctx.database.session() as db:
        body = view.view(db, rig.ctx, rig.now)
    assert body["risk"]["day_limit"] == pytest.approx(0.03 * body["risk"]["day_baseline"], abs=0.02)


def test_the_kill_switch_and_an_unreadable_risk_file_still_block(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = rig_of(make_client, monkeypatch, protocol.PROTOCOL_V5_SHA256)
    begin(rig, WIDE)
    monkeypatch.setattr(rig.engine, "_kill_switch", lambda: SimpleNamespace(flatten=False))
    rig.send(1000, 40, run=False)
    rig.offer("halted", 1000.0)
    assert "reserved" not in rig.statuses() and "kill_switch" in rig.engine.blockers
    monkeypatch.setattr(rig.engine, "_kill_switch", lambda: None)
    monkeypatch.setattr(rig.ctx, "config", lambda: None)
    assert rig.engine.limits() is None
    rig.send(1000, 40, run=False)
    rig.offer("unread", 1000.0)
    assert "reserved" not in rig.statuses() and "risk_config_unavailable" in rig.engine.blockers


def test_a_protocol_with_the_earlier_limits_refuses_wider_values(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert cfg.outside(ScalpingConfig(), cfg.APPROVED_BOUNDS) == []
    assert set(cfg.outside(WIDE, cfg.APPROVED_BOUNDS)) == {
        "daily_drawdown_limit",
        "risk_per_position",
        "max_aggregate_risk",
    }
    assert cfg.outside(WIDE, protocol.PROTOCOL_V5["hard_limits"]) == []
    client = make_client(scalping_paper=True, background_tasks=False)  # offers protocol 2
    ctx = client.app.state.context  # type: ignore[attr-defined]
    monkeypatch.setattr(protocol, "gates", lambda *a, **k: [])
    monkeypatch.setattr(cfg, "stored", lambda _db: WIDE)
    with ctx.database.session() as db, pytest.raises(ConfigError) as refused:
        control.activate(
            db,
            ctx,
            actor="op",
            protocol_sha256=protocol.PROTOCOL_SHA256,
            config_sha256=cfg.sha256(WIDE),
            data_use_reference="x",
        )
    assert refused.value.code == "config_outside_protocol"


def test_the_shadow_stays_silent_while_version_5_runs(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = rig_of(make_client, monkeypatch, protocol.PROTOCOL_V5_SHA256)
    assert not shadow.official_v4_running(rig.ctx)
    begin(rig, WIDE)
    assert shadow.official_v4_running(rig.ctx)


def test_the_operator_saves_wide_values_from_the_page(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = rig_of(make_client, monkeypatch, protocol.PROTOCOL_V5_SHA256)
    url, values = (
        "/api/v1/scalping/config",
        {"daily_drawdown_limit": 0.25, "risk_per_position": 0.01, "max_aggregate_risk": 0.05},
    )
    saved = rig.client.put(url, json={"values": values, "base_version": 0, **reauth(rig.client)})
    assert saved.status_code == 200 and saved.json()["sha256"] == cfg.sha256(
        ScalpingConfig(**values)
    )  # type: ignore[arg-type]
    refused = rig.client.put(
        url,
        json={
            "values": {**values, "commission_per_lot": 1.0},
            "base_version": 1,
            **reauth(rig.client),
        },
    )
    assert refused.status_code == 422  # the cost floors stay


def test_a_cooldown_longer_than_an_hour_is_kept(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = rig_of(make_client, monkeypatch, protocol.PROTOCOL_V5_SHA256)
    slow = ScalpingConfig(strategy_loss_cooldown_seconds=14_400, entry_cooldown_seconds=14_400)
    begin(rig, slow)
    rig.open()
    rig.send(990, 1)  # through the stop
    lost = last(rig)
    assert lost.status == "closed" and (lost.net or 0) < 0
    for hours, kept in ((2, True), (3.9, True), (4.1, False)):
        with rig.ctx.database.session() as db:
            row = ledger.account(db)
            assert row is not None
            at = rig.now + timedelta(hours=hours)
            state = ledger.portfolio(db, row, [], None, slow, at)
        assert state is not None
        assert (lost.strategy in state.strategy_losses, bool(state.entries)) == (kept, kept), hours


def test_a_used_up_account_halts_with_a_reason_and_never_fails(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = rig_of(make_client, monkeypatch, protocol.PROTOCOL_V5_SHA256)
    begin(rig, WIDE)
    rig.open()
    with rig.ctx.database.session() as db:
        days = db.query(ScalpDay).count()
        row = ledger.account(db)
        assert row is not None
        empty = Portfolio(
            balance=-5.0,
            peak_balance=10_000.0,
            baseline=None,
            breaker_tripped=False,
            exposures=(),
        )
        found = ledger.ensure_day(db, empty, rig.now + timedelta(days=1), day="S2099-01-01")
        assert found.baseline is None and db.query(ScalpDay).count() == days
    monkeypatch.setattr(ledger, "verify", lambda *a, **k: None)  # the balance is set by hand here
    with rig.ctx.database.session() as db:
        row = ledger.lock(db)
        assert row is not None
        row.balance = -5.0
    rig.send(1000, 0.2, run=False)
    rig.force()  # a quiet tick alone starts no pass
    with rig.ctx.database.session() as db:
        row = ledger.account(db)
        assert row is not None
        assert (row.status, row.status_reason) == ("halted", "the virtual account is used up")
    # the same pass still protects: the loss is beyond the day's limit, so the breaker closes what is open
    assert (last(rig).status, last(rig).close_reason) == ("closed", "daily_breaker")


def test_missing_hours_refuse_no_activation_but_are_recorded(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = rig_of(make_client, monkeypatch, protocol.PROTOCOL_V5_SHA256)
    with rig.ctx.database.session() as db:
        bind_terminal(db)
    rig.ctx.markets.refresh_types(rig.ctx.database)
    rig.send(1000, 0, run=False)
    with rig.ctx.database.session() as db:
        found = {g["key"]: g["ok"] for g in protocol.gates(db, rig.ctx, rig.now)}
        assert "quote_coverage" not in found and {"source", "tick_stream", "kill_switch"} <= set(
            found
        )
        monkeypatch.setattr(protocol, "gates", lambda *a, **k: [])
        monkeypatch.setattr(control, "_audit", lambda *a, **k: None)
        made = control.activate(
            db,
            rig.ctx,
            actor="op",
            protocol_sha256=protocol.PROTOCOL_V6_SHA256,
            config_sha256=cfg.sha256(cfg.stored(db)),
            data_use_reference="synthetic",
            now=rig.now,
        )
        assert made.eligibility["coverage"]["ok"] is False
