"""A7 offline intelligence: counterfactual engine, V2 prompts/roles, shadow A/B. Synthetic data only."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api import cli
from maq_api.intelligence import counterfactual as cf
from maq_api.intelligence import prompts_v2, shadow

ROOT = Path(__file__).resolve().parents[3]
T0 = datetime(2026, 3, 2, 10, tzinfo=UTC)  # synthetic; before the protected boundary
COSTS = cf.Costs(spread=0.2, slippage=0.05, commission=0.1)


def flat_then(
    path: list[tuple[float, float]], minutes: int = 240, start: float = 100.0
) -> list[cf.Bar]:
    """M1 bid bars: (high offset, low offset) per minute for the given steps, flat afterwards."""
    bars = []
    for i in range(minutes):
        hi, lo = path[i] if i < len(path) else (0.0, 0.0)
        bars.append(cf.Bar(T0 + timedelta(minutes=i), start, start + hi, start + lo, start))
    return bars


# --------------------------------------------------------------------------- counterfactual
def test_target_first_net_of_costs_and_excursions() -> None:
    bars = flat_then([(0.0, -0.5), (3.0, 0.0)])  # dips 0.5, then reaches +3.0 at minute 1
    ev = cf.evaluate("BUY", T0, 100.0, bars, COSTS, cf.Plan(stop=1.0, target=2.0))
    h = ev.at(5)
    assert ev.entry == 100.25  # ask + slippage
    assert h.exit == "target" and not h.ambiguous and h.minutes_to_exit == 2.0
    assert h.gross == 2.0 and h.net == pytest.approx(1.9) and h.net_r == pytest.approx(1.9)
    assert h.mae == pytest.approx(0.75)  # bid low 99.5 against the 100.25 fill
    assert all(r.exit == "target" for r in ev.horizons)


def test_ambiguous_bar_is_resolved_stop_first() -> None:
    bars = flat_then([(5.0, -5.0)])  # one bar touches both
    h = cf.evaluate("BUY", T0, 100.0, bars, COSTS, cf.Plan(stop=1.0, target=2.0)).at(15)
    assert h.exit == "stop" and h.ambiguous
    assert h.net_r == pytest.approx(-(1.0 + 0.05 + 0.1))  # stop, exit slippage, commission


def test_sell_pays_the_spread_on_exit_and_horizon_close() -> None:
    bars = flat_then([(0.0, -0.4)])
    ev = cf.evaluate("SELL", T0, 100.0, bars, COSTS, cf.Plan(stop=2.0, target=3.0))
    h = ev.at(30)
    assert ev.entry == 99.95 and h.exit == "horizon"
    # closes by buying at the ask (100 + 0.2) + slippage: -0.3 gross, -0.4 net
    assert h.gross == pytest.approx(-0.3) and h.net == pytest.approx(-0.4)


def test_insufficient_bars_are_never_scored() -> None:
    bars = flat_then([], minutes=20)
    ev = cf.evaluate("BUY", T0, 100.0, bars, COSTS, cf.Plan(stop=1.0))
    assert ev.at(15).status == "ok" and ev.at(30).status == "insufficient_data"
    assert cf.summarize(ev.horizons)["insufficient_data"] == 4


def test_missed_opportunity_needs_one_side_only() -> None:
    up = flat_then([(0.0, 0.0)] * 3 + [(4.0, 0.0)])
    missed = {m.horizon: m for m in cf.missed_opportunities(T0, 100.0, up, COSTS, atr=1.0)}
    assert missed[5].missed and missed[5].side == "BUY" and (missed[5].net_r or 0) > 0
    whipsaw = flat_then([(4.0, -4.0)])
    assert not any(m.missed for m in cf.missed_opportunities(T0, 100.0, whipsaw, COSTS, atr=1.0))


def test_data_gate() -> None:
    late = datetime(2026, 11, 20, tzinfo=UTC)
    cf.check_data_access(source="synthetic", instrument="XAUUSD", start=late, end=late)
    with pytest.raises(cf.DataGateClosed, match="OD-07"):
        cf.check_data_access(source="authorized_dev", instrument="XAUUSD", start=late, end=late,
                             authorization_ref="ticket-1")  # fmt: skip
    with pytest.raises(cf.DataGateClosed, match="authorization"):
        cf.check_data_access(source="authorized_dev", instrument="XAUUSD", start=T0, end=T0)
    cf.check_data_access(source="authorized_dev", instrument="XAUUSD", start=T0,
                         end=T0 + timedelta(hours=4), authorization_ref="ticket-1")  # fmt: skip
    with pytest.raises(cf.DataGateClosed):
        cf.check_data_access(source="production_db", instrument="XAUUSD", start=T0, end=T0)
    assert cf.FORWARD_DATA_POLICY is None  # OD-07 open


# --------------------------------------------------------------------------- V2 prompts
def v2(role: str, action: str = "HOLD", **extra: Any) -> dict[str, Any]:
    body = {"role": role, "action": action, "confidence": 0.7, "horizon_minutes": 60,
            "rationale": "synthetic", "hold_reason": "no_setup" if action == "HOLD" else None}  # fmt: skip
    return {**body, **extra}


def test_v2_validation() -> None:
    ok = v2("trend", "BUY", setup_type="pullback_continuation", entry={"type": "market"},
            invalidation=99.0, target=102.0, expiry_minutes=60)  # fmt: skip
    assert prompts_v2.validate(ok, reference_bid=100.0, spread=0.2) == []
    assert prompts_v2.validate(v2("trend", hold_reason=None), reference_bid=100, spread=0.2)
    wrong_side = {**ok, "invalidation": 101.0}
    assert "losing side" in " ".join(prompts_v2.validate(wrong_side, reference_bid=100, spread=0.2))
    bad_stop_entry = {**ok, "entry": {"type": "stop", "trigger": 99.5, "valid_minutes": 30}}
    assert "wrong side" in " ".join(
        prompts_v2.validate(bad_stop_entry, reference_bid=100, spread=0.2)
    )
    assert prompts_v2.validate(
        {**ok, "role": "risk", "setup_type": None}, reference_bid=100, spread=0.2
    )
    assert prompts_v2.validate({**ok, "setup_type": "range_fade"}, reference_bid=100, spread=0.2)


def test_v2_prompts_answer_the_hold_causes_and_stay_out_of_the_live_path() -> None:
    text = prompts_v2.system_prompt("breakout")
    for needed in ("horizon_minutes", "invalidation", "valid_minutes", "hold_reason", "expiry_minutes",
                   "range_breakout"):  # fmt: skip
        assert needed in text
    assert "If uncertain, return" not in text and "volume" not in json.dumps(
        prompts_v2.output_schema("trend")
    )
    assert prompts_v2.fingerprint() == prompts_v2.fingerprint()
    # the live analysis path never imports the experimental package
    live = (ROOT / "packages/maq-api/src/maq_api/services").glob("*.py")
    assert not [p.name for p in live if "intelligence" in p.read_text(encoding="utf-8")
                and p.name != "ai_diagnostics.py"]  # fmt: skip
    assert "maq_api.intelligence" not in (ROOT / "fusion/fusion_engine.py").read_text()


# --------------------------------------------------------------------------- shadow A/B
def bars_rows(bars: list[cf.Bar]) -> list[list[Any]]:
    return [[b.time.isoformat(), b.open, b.high, b.low, b.close] for b in bars]


def current(action: str, model: str, sl: int = 10, tp: int = 20) -> dict[str, Any]:
    return {"model": model, "action": action, "confidence": 0.7,
            "risk": {"stop_loss_pips": sl, "take_profit_pips": tp},
            "context": {"regime": "trending_up"}}  # fmt: skip


def dataset() -> dict[str, Any]:
    rally = bars_rows(flat_then([(0.0, -0.3)] * 10 + [(1.5, 0.0)] + [(3.5, 1.0)]))
    case_1 = {
        "id": "c1", "instrument": "XAUUSD", "t0": T0.isoformat(), "bid0": 100.0, "spread": 0.2,
        "atr": 1.0, "bars": rally,
        # current prompts: one BUY among HOLDs -> the live fusion says HOLD
        "current": [current("BUY", "claude"), current("HOLD", "gpt"), current("HOLD", "gemini"),
                    current("HOLD", "deepseek")],
        "v2": [v2("trend", "BUY", setup_type="pullback_continuation",
                  entry={"type": "stop", "trigger": 100.8, "valid_minutes": 30},
                  invalidation=99.5, target=103.0, expiry_minutes=60),
               v2("mean_reversion"), v2("breakout"), v2("risk")],
    }  # fmt: skip
    case_2 = {
        "id": "c2", "instrument": "XAUUSD", "t0": T0.isoformat(), "bid0": 100.0, "spread": 0.2,
        "atr": 1.0, "bars": rally,
        "current": [current("BUY", m) for m in ("claude", "gpt", "gemini", "deepseek")],
        "v2": [v2("trend", "BUY", setup_type="trend_resumption", entry={"type": "market"},
                  invalidation=99.0, target=102.0, expiry_minutes=60),
               v2("risk", hold_reason="costs_too_high")],
    }  # fmt: skip
    return {"source": "synthetic", "pip_size": 0.1, "costs": {"slippage": 0.0, "commission": 0.0},
            "cases": [case_1, case_2]}  # fmt: skip


def test_shadow_compare_with_the_live_fusion() -> None:
    fuse, sha = shadow.live_fusion(str(ROOT), str(ROOT / "config/fusion_config.yaml"))
    report = shadow.shadow_compare(dataset(), fuse, fusion_sha256=sha)
    assert report["schema"] == shadow.REPORT_SCHEMA and report["cases"] == 2
    assert report["arms"]["A"]["fusion_config_sha256"] == hashlib.sha256(
        (ROOT / "config/fusion_config.yaml").read_bytes()).hexdigest()  # fmt: skip
    a, b = report["summary"]["A"], report["summary"]["B"]
    # one BUY among three HOLDs scores 0.25, below the live 0.35 threshold
    assert a["decisions"] == {"HOLD": 1, "BUY": 1} and a["hold_reasons"] == {"below_threshold": 1}
    assert b["decisions"] == {"BUY": 1, "HOLD": 1} and b["hold_reasons"] == {
        "risk_veto:costs_too_high": 1
    }
    case_1 = report["per_case"][0]
    assert case_1["A"]["action"] == "HOLD" and case_1["B"]["action"] == "BUY"
    assert (
        case_1["B"]["net_r"]["60"] > 0
    )  # the stop entry filled at minute 10 and reached the target
    assert a["holds"]["15"]["missed"] == 1  # the live HOLD missed the rally (reference plan)
    assert "no provider call" in report["isolation"]


def test_shadow_refuses_protected_data() -> None:
    data = dataset()
    data.update(source="authorized_dev", authorization_ref="ticket-1")
    late = datetime(2026, 11, 20, 10, tzinfo=UTC)
    for case in data["cases"]:
        case["t0"] = late.isoformat()
    with pytest.raises(cf.DataGateClosed):
        shadow.shadow_compare(data, lambda signals: {"action": "HOLD"})


# --------------------------------------------------------------------------- CLI
def test_cli_counterfactual_prompts_and_blocked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bars = bars_rows(flat_then([(0.0, 0.0)] * 3 + [(4.0, 0.0)]))
    data = {"source": "synthetic", "costs": {"spread": 0.2},
            "signals": [{"id": "h1", "instrument": "XAUUSD", "t0": T0.isoformat(), "bid0": 100.0,
                         "atr": 1.0, "action": "HOLD", "bars": bars},
                        {"id": "b1", "instrument": "XAUUSD", "t0": T0.isoformat(), "bid0": 100.0,
                         "action": "BUY", "stop_distance": 1.0, "target_distance": 2.0, "bars": bars}]}  # fmt: skip
    path = tmp_path / "signals.json"
    path.write_text(json.dumps(data))
    assert cli.main(["a7", "counterfactual", "--input", str(path)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["frequency"]["HOLD"]["share"] == 0.5 and report["holds"]["5"]["missed"] == 1
    assert report["signals"]["240"]["targets"] == 1
    assert cli.main(["a7", "prompts"]) == 0
    assert json.loads(capsys.readouterr().out)["live"] is False
    data["source"] = "authorized_dev"
    path.write_text(json.dumps(data))
    assert cli.main(["a7", "counterfactual", "--input", str(path)]) == 3
    assert "BLOCKED" in capsys.readouterr().err


# --------------------------------------------------------------------------- shadow metrics
def test_shadow_reports_accuracy_avoided_losses_and_calibration() -> None:
    fuse, sha = shadow.live_fusion(str(ROOT), str(ROOT / "config/fusion_config.yaml"))
    report = shadow.shadow_compare(dataset(), fuse, fusion_sha256=sha)
    a, b = report["summary"]["A"], report["summary"]["B"]
    # directional accuracy is plan-independent (horizon close, net of costs): the synthetic rally
    # touched 103.5 but every bar closes at 100, so arm A's BUY was not right on a close basis even
    # though its plan reached the target (net R > 0): the two measures are kept apart on purpose.
    acc = a["directional_accuracy"]["240"]
    assert acc["calls"] == 1 and acc["right"] == 0
    assert report["per_case"][1]["A"]["net_r"]["240"] > 0
    assert b["calibration"]["60"]["n"] == 1 and b["calibration"]["60"]["brier"] is not None
    assert set(a["avoided_losses"]["60"]) == {"count", "r_avoided"}


# --------------------------------------------------------------------------- experiment
from maq_api.intelligence import experiment  # noqa: E402

PER_CALL = {"claude": {"avg": 0.02643, "p90": 0.03028, "model": "claude-sonnet-5-5"},
            "deepseek": {"avg": 0.00534, "p90": 0.00863, "model": "deepseek-flash"},
            "gemini": {"avg": 0.03485, "p90": 0.04070, "model": "gemini-4-hydrogen"},
            "gpt": {"avg": 0.00112, "p90": 0.00128, "model": "gpt-6-luna"}}  # fmt: skip


def m1_rows(days: int = 3, start: datetime = datetime(2026, 3, 2, tzinfo=UTC)) -> list[list[Any]]:
    import math

    rows = []
    for i in range(days * 24 * 60):
        t = start + timedelta(minutes=i)
        mid = 2000 + 5 * math.sin(i / 90) + (i % 7) * 0.05
        rows.append([t.isoformat(), mid, mid + 0.6, mid - 0.6, mid + 0.1, 10])
    return rows


def manifest(**over: Any) -> dict[str, Any]:
    body = {"schema": experiment.AUTHORIZATION_SCHEMA, "ref": "OP-2026-12-01-A7", "instrument": "XAUUSD",
            "from": "2026-03-01T00:00:00Z", "to": "2026-03-10T00:00:00Z",
            "purpose": "A7 V1/V2 shadow", "approved_by": "operator", "approved_at": "2026-12-01T09:00:00Z",
            "restrictions": {"independent_validation": False, "prompt_tuning": False, "learning": False}}  # fmt: skip
    return {**body, **over}


def test_experiment_plan_identical_snapshots_cost_and_gates() -> None:
    data = {"source": "synthetic", "instrument": "XAUUSD", "spread": 0.25, "m1": m1_rows(),
            "spec": {"digits": 2, "point": 0.01},
        "stratified": False,}  # fmt: skip
    plan = experiment.plan(data, PER_CALL)
    assert len(plan["scenarios"]) == 20 and len({s["t0"] for s in plan["scenarios"]}) == 20
    again = experiment.plan(data, PER_CALL)
    assert [s["snapshot_sha256"] for s in plan["scenarios"]] == [
        s["snapshot_sha256"] for s in again["scenarios"]
    ]
    est = plan["estimate"]
    assert est["calls"] == {"v1": 80, "v2": 80, "total": 160}
    assert est["usd_expected"] == round(2 * 20 * (0.02643 + 0.00534 + 0.03485 + 0.00112), 2)
    assert est["usd_cap"] == round(2 * 20 * (0.03028 + 0.00863 + 0.04070 + 0.00128) * 1.25, 2)
    assert "snapshot_meta only" in plan["v1_reuse"] and not plan["gates"]["ready"]


def test_snapshot_has_the_live_fields_and_no_future_bars() -> None:
    m1 = experiment.load_m1(m1_rows(days=2))
    m5, m15 = experiment.aggregate(m1, 5), experiment.aggregate(m1, 15)
    t0 = m15[60].time + timedelta(minutes=experiment.FORMING_OFFSET)
    snap = experiment.build_snapshot("XAUUSD", t0, m1, m15, m5, 0.25, {"digits": 2, "point": 0.01})
    for key in (
        "rates",
        "stop_units",
        "forming_bar",
        "recent_m5",
        "quote",
        "levels",
        "account",
        "tick",
    ):
        assert key in snap
    assert len(snap["rates"]) == 50 and snap["rates"][-1]["time"] < snap["timestamp"]
    assert snap["forming_bar"]["complete"] is False


def test_authorization_records_exact_boundaries() -> None:
    lo, hi = datetime(2026, 3, 2, tzinfo=UTC), datetime(2026, 3, 3, tzinfo=UTC)
    assert experiment.check_authorization(manifest(), "XAUUSD", lo, hi) == "OP-2026-12-01-A7"
    with pytest.raises(cf.DataGateClosed, match="outside the authorized window"):
        experiment.check_authorization(manifest(to="2026-03-02T12:00:00Z"), "XAUUSD", lo, hi)
    with pytest.raises(cf.DataGateClosed, match="forbid"):
        experiment.check_authorization(manifest(restrictions={}), "XAUUSD", lo, hi)
    late = datetime(2026, 11, 20, tzinfo=UTC)
    with pytest.raises(cf.DataGateClosed, match="OD-07"):
        experiment.check_authorization(manifest(to="2026-12-01T00:00:00Z"), "XAUUSD", late,
                                       late + timedelta(hours=4))  # fmt: skip
    gates = experiment.gates(source="authorized_dev", authorization=manifest(to="2026-12-01T00:00:00Z"),
                             paid_approval={"calls": 160, "usd": 5.0},
                             estimate={"calls": {"total": 160}, "usd_cap": 4.05})  # fmt: skip
    assert gates["blockers"] == [
        "the authorized window reaches the protected hold-out: OD-07 not approved"
    ]
    ok = experiment.gates(source="authorized_dev", authorization=manifest(),
                          paid_approval={"calls": 160, "usd": 5.0},
                          estimate={"calls": {"total": 160}, "usd_cap": 4.05})  # fmt: skip
    assert ok["ready"] is True


def test_the_data_gate_also_applies_the_span_register() -> None:
    """H1-D1 G5: an operator-written authorization can never send validation (V) or unclassified (U) gold data to the
    AI analysts; development (D) and burned (C) windows keep passing; synthetic data always pass."""
    v0, v1 = datetime(2022, 6, 1, tzinfo=UTC), datetime(2022, 6, 2, tzinfo=UTC)
    for instrument, start, end in (("XAUUSD", v0, v1), ("XAUUSD.a", v0, v1),
                                   ("XAUUSD", datetime(2021, 12, 31, 12, tzinfo=UTC), datetime(2022, 1, 2, tzinfo=UTC)),
                                   ("XAUUSD", datetime(2023, 12, 31, 12, tzinfo=UTC), datetime(2024, 1, 3, tzinfo=UTC))):  # fmt: skip
        with pytest.raises(cf.DataGateClosed, match="span register"):
            cf.check_data_access(source="authorized_dev", instrument=instrument, start=start, end=end,
                                 authorization_ref="ticket-1")  # fmt: skip
    cf.check_data_access(source="synthetic", instrument="XAUUSD", start=v0, end=v1)
    cf.check_data_access(source="authorized_dev", instrument="XAUUSD", start=datetime(2024, 5, 1, tzinfo=UTC),
                         end=datetime(2024, 5, 2, tzinfo=UTC), authorization_ref="ticket-1")  # fmt: skip
    with pytest.raises(cf.DataGateClosed, match="span register"):
        experiment.check_authorization(manifest(**{"from": "2022-06-01T00:00:00Z", "to": "2022-07-01T00:00:00Z"}),
                                       "XAUUSD", v0, v1)  # fmt: skip
    gates = experiment.gates(source="authorized_dev",
                             authorization=manifest(**{"from": "2023-11-01T00:00:00Z", "to": "2024-02-01T00:00:00Z"}),
                             paid_approval={"calls": 160, "usd": 5.0},
                             estimate={"calls": {"total": 160}, "usd_cap": 4.05})  # fmt: skip
    assert not gates["ready"] and "not development data" in gates["blockers"][0]


def test_mask_keeps_r_and_sessions_and_m5_bars_score() -> None:
    bars = flat_then([(0.0, -0.5), (3.0, 0.0)], minutes=300)
    m5 = experiment.aggregate(
        [experiment.M1(b.time, b.open, b.high, b.low, b.close) for b in bars], 5
    )
    masked = experiment.mask(m5)
    assert (
        masked[0].time.weekday() == m5[0].time.weekday() and masked[0].time.hour == m5[0].time.hour
    )
    plain = cf.evaluate("BUY", T0, 100.0, [cf.Bar(b.time, b.open, b.high, b.low, b.close) for b in m5],
                        COSTS, cf.Plan(1.0, 2.0), bar_minutes=5)  # fmt: skip
    k = experiment.MASK_SCALE
    scaled = cf.Costs(COSTS.spread * k, COSTS.slippage * k, COSTS.commission * k)
    hidden = cf.evaluate("BUY", masked[0].time, 100.0 * k,
                         [cf.Bar(b.time, b.open, b.high, b.low, b.close) for b in masked],
                         scaled, cf.Plan(1.0 * k, 2.0 * k), bar_minutes=5)  # fmt: skip
    assert [h.net_r for h in plain.horizons] == pytest.approx([h.net_r for h in hidden.horizons])


def test_regime_rule_is_backward_looking_and_ordered() -> None:
    f = {"atr": 1.0, "slope50": 5.0, "recent": 1.0, "prior": 1.0}
    assert experiment.classify(f, atr_p90=2.0) == "bullish"
    assert experiment.classify({**f, "atr": 2.0}, atr_p90=2.0) == "high_volatility"
    assert experiment.classify({**f, "prior": 3.0, "recent": -2.0}, atr_p90=2.0) == "reversal"
    assert experiment.classify({**f, "slope50": -4.5}, atr_p90=2.0) == "bearish"
    assert experiment.classify({**f, "slope50": 0.5, "recent": 0.2}, atr_p90=2.0) == "ranging"
    assert experiment.classify({**f, "slope50": 2.5}, atr_p90=2.0) is None


# --------------------------------------------------------------------------- V3: data and fusion
from maq_api.intelligence import fusion_v3  # noqa: E402


def snapshot_at(base_minutes: int = 1) -> dict[str, Any]:
    m1 = experiment.load_m1(m1_rows(days=2))
    base = m1 if base_minutes == 1 else experiment.aggregate(m1, 5)
    m5, m15 = experiment.aggregate(m1, 5), experiment.aggregate(m1, 15)
    t0 = m15[60].time + timedelta(minutes=7 if base_minutes == 1 else 5)
    return experiment.build_snapshot("XAUUSD", t0, base, m15, m5, 0.25, {"digits": 2, "point": 0.01},
                                     base_minutes=base_minutes)  # fmt: skip


def test_m1_forming_bar_is_point_in_time() -> None:
    m1 = experiment.load_m1(m1_rows(days=2))
    m5, m15 = experiment.aggregate(m1, 5), experiment.aggregate(m1, 15)
    t0 = m15[60].time + timedelta(minutes=7)
    snap = experiment.build_snapshot("XAUUSD", t0, m1, m15, m5, 0.25, {"digits": 2, "point": 0.01})
    assert snap["forming_bar"]["complete"] is False and snap["forming_bar"]["minutes_elapsed"] == 7
    assert snap["data_provenance"]["forming_bar"] == "point_in_time_from_m1"
    future = [b if b.time < t0 else experiment.M1(b.time, 1.0, 9e9, 0.5, 1.0) for b in m1]
    again = experiment.build_snapshot(
        "XAUUSD", t0, future, m15, m5, 0.25, {"digits": 2, "point": 0.01}
    )
    assert experiment.snapshot_sha256(again) == experiment.snapshot_sha256(snap)  # no leakage


def test_missing_dataset_bars_are_not_a_market_condition() -> None:
    snap = snapshot_at(base_minutes=5)
    notes = snap["context_notes"]
    assert experiment.FORMING_NOTE in notes and not any(
        n.startswith("no forming bar") for n in notes
    )
    assert snap["data_provenance"]["forming_bar"] == "not_in_dataset"
    vetoes, facts = fusion_v3.hard_checks(snap)
    assert vetoes == [] and facts["data_ok"]
    d = fusion_v3.decide({"risk": v2("risk", hold_reason="data_quality")}, snap)
    assert d.vetoes == [] and d.advisories == ["risk_role_data_quality_unconfirmed"]


def call(
    role: str, side: str, conf: float, horizon: int = 60, bid: float = 0.0, **extra: Any
) -> dict[str, Any]:
    d = 1 if side == "BUY" else -1
    body = v2(role, side, confidence=conf, horizon_minutes=horizon, entry={"type": "market"},
              setup_type=prompts_v2.SETUPS[role][0], invalidation=bid - d * 2.0, target=bid + d * 4.0,
              expiry_minutes=horizon, hold_reason=None)  # fmt: skip
    return {**body, **extra}


def test_v3_categories_specialists_and_vetoes(monkeypatch: pytest.MonkeyPatch) -> None:
    snap = snapshot_at()
    bid = snap["tick"]["bid"]
    monkeypatch.setattr(fusion_v3, "regime_of", lambda s: "bullish")
    # a well-fitted specialist decides alone; a weak contrary call does not need to agree
    d = fusion_v3.decide({"trend": call("trend", "BUY", 0.6, bid=bid),
                          "mean_reversion": call("mean_reversion", "SELL", 0.6, bid=bid),
                          "breakout": None, "risk": v2("risk")}, snap)  # fmt: skip
    assert (d.action, d.kind, d.role, d.bucket) == ("BUY", "market", "trend", "medium")
    cats = {c.role: c.category for c in d.contributions}
    assert cats == {"trend": "DIRECTIONAL", "mean_reversion": "DIRECTIONAL", "breakout": "ABSTAIN",
                    "risk": "RISK"}  # fmt: skip
    # a hard veto is never bypassed, however strong the calls
    stale = {**snap, "quote": {**snap["quote"], "age_seconds": 999}}
    v = fusion_v3.decide({"trend": call("trend", "BUY", 0.9, bid=bid)}, stale)
    assert (v.action, v.kind, v.vetoes) == ("HOLD", "veto", ["data_not_current"])
    e = fusion_v3.decide(
        {"trend": call("trend", "BUY", 0.9, bid=bid), "risk": v2("risk", hold_reason="event_risk")},
        snap,
    )
    assert e.kind == "veto" and e.vetoes == ["risk_role_event_risk"]
    poor = call("trend", "BUY", 0.9, bid=bid, target=bid + 1.0)
    assert fusion_v3.decide({"trend": poor}, snap).vetoes == ["reward_risk_below_1"]


def test_v3_disagreement_horizons_and_conditional(monkeypatch: pytest.MonkeyPatch) -> None:
    snap = snapshot_at()
    bid = snap["tick"]["bid"]
    monkeypatch.setattr(fusion_v3, "regime_of", lambda s: "ranging")
    split = fusion_v3.decide({"mean_reversion": call("mean_reversion", "SELL", 0.6, bid=bid),
                              "breakout": call("breakout", "BUY", 0.8, bid=bid)}, snap)  # fmt: skip
    assert (split.action, split.kind) == ("HOLD", "disagreement")
    # different horizons never mix: the short SELL and the long BUY are judged apart
    apart = fusion_v3.decide({"mean_reversion": call("mean_reversion", "SELL", 0.7, horizon=15, bid=bid),
                              "breakout": call("breakout", "BUY", 0.8, horizon=240, bid=bid)}, snap)  # fmt: skip
    assert apart.action == "SELL" and apart.bucket == "short"
    pending = call("mean_reversion", "SELL", 0.7, bid=bid,
                   entry={"type": "limit", "trigger": bid + 0.5, "valid_minutes": 30},
                   invalidation=bid + 2.5, target=bid - 3.5)  # fmt: skip
    cond = fusion_v3.decide({"mean_reversion": pending}, snap)
    assert (cond.action, cond.kind) == ("SELL", "conditional")
    holds = fusion_v3.decide(
        {"trend": v2("trend"), "breakout": v2("breakout", hold_reason="data_quality")}, snap
    )
    assert holds.kind == "hold" and {
        c.category for c in holds.contributions if c.role != "risk"
    } == {"HOLD", "ABSTAIN"}


def test_shadow_runs_arm_c_when_snapshots_are_present(monkeypatch: pytest.MonkeyPatch) -> None:
    data = dataset()
    snap = snapshot_at()
    for case in data["cases"]:
        case["snapshot"] = {**snap, "tick": {**snap["tick"], "bid": 100.0, "ask": 100.2}}
    monkeypatch.setattr(fusion_v3, "regime_of", lambda s: "bullish")
    fuse, sha = shadow.live_fusion(str(ROOT), str(ROOT / "config/fusion_config.yaml"))
    report = shadow.shadow_compare(data, fuse, fusion_sha256=sha)
    assert report["arms"]["C"]["fusion_version"] == fusion_v3.FUSION_VERSION
    c = report["summary"]["C"]
    assert (
        c["decisions"].get("BUY", 0) >= 1
    )  # the stop-entry trend call of case 1 is a valid solo call
    assert report["delta_avg_net_r_c_minus_a"] is not None


def test_cached_answers_replay_through_fusion_variants_without_calls() -> None:
    rep = shadow.replay_variants(dataset(), str(ROOT), str(ROOT / "config/fusion_config.yaml"))
    assert rep["ai_calls"] == 0 and set(shadow.V1_VARIANTS) <= set(rep["variants"])
    assert rep["variants"]["V1-live"]["outside_live_bounds"] is False
    assert rep["variants"]["V1-quorum1"]["outside_live_bounds"] is True
    assert "V2-role-fusion" in rep["variants"]


def test_compact_context_keeps_every_value_and_the_live_message_is_pinned() -> None:
    import sys

    from maq_api.intelligence import cost_opt

    snap = snapshot_at()
    assert cost_opt.expand(json.loads(json.dumps(cost_opt.compact_snapshot(snap)))) == json.loads(
        json.dumps(snap)
    )
    sys.path.insert(0, str(ROOT))
    from agents.prompt_builder import build_prompt
    from agents.prompt_loader import load_output_schema, load_system_prompt

    schema, system = load_output_schema(), load_system_prompt()
    assert cost_opt.live_user_message(snap, schema) == build_prompt(snap, schema)
    est = cost_opt.estimate(snap, system, schema,
                            {"claude": {"input_tokens": 8000, "output_tokens": 900, "model": "m"}},
                            {"m": (3.0, 15.0)})  # fmt: skip
    p = est["providers"]["claude"]
    assert est["input_reduction"] > 0.25 and p["input_tokens_compact"] < 8000
    assert p["cost_per_call_compact_cached"] <= p["cost_per_call_compact"] < p["cost_per_call_now"]


# --------------------------------------------------------------------------- experimental request formats
def test_request_formats_off_by_default_and_semantically_equal_when_on() -> None:
    import sys

    from maq_api.services import ai_context
    from maq_api.settings import ApiSettings

    sys.path.insert(0, str(ROOT))
    from agents.prompt_builder import build_prompt
    from agents.prompt_loader import load_output_schema, load_system_prompt

    settings = ApiSettings.from_env({"MAQ_API_PROJECT_ROOT": str(ROOT)})
    assert settings.ai_compact_context is False and settings.ai_prompt_cache is False
    schema, system = load_output_schema(), load_system_prompt()
    snap = snapshot_at()
    sys_std, user_std = ai_context.build(system, schema)
    assert sys_std == system and user_std(snap) == build_prompt(snap, schema)  # off: byte-identical
    sys_c, user_c = ai_context.build(system, schema, ai_context.RequestFormat(compact_context=True))
    body = json.loads(user_c(snap).split("\n", 1)[1])
    assert ai_context.expand(body) == json.loads(json.dumps(snap))  # every market value kept
    assert len(sys_c) + len(user_c(snap)) < 0.7 * (len(sys_std) + len(user_std(snap)))


def test_cache_prefix_is_static_and_isolated() -> None:
    from maq_api.services import ai_context

    schema = {"type": "object"}
    a, b = snapshot_at(), snapshot_at(base_minutes=5)
    prefix = ai_context.cacheable_system("You are an analyst.", schema)
    assert (
        ai_context.build("You are an analyst.", schema, ai_context.RequestFormat(True, True))[0]
        == prefix
    )
    for snap in (a, b):  # no market value, time or account in the cached prefix
        for value in (str(snap["tick"]["bid"]), snap["timestamp"], str(snap["rates"][-1]["close"])):
            assert value not in prefix
    assert (
        ai_context.cacheable_system("You are another agent.", schema) != prefix
    )  # per-agent prefixes


def test_claude_cache_marker_only_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types

    from maq_api.services import api_agents

    sent: list[dict[str, Any]] = []

    class Usage:
        input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens = (
            100,
            10,
            80,
            None,
        )

    class Response:
        usage, stop_reason, model = Usage(), "end_turn", "claude-x"
        content = (types.SimpleNamespace(type="text", text='{"action": "HOLD"}'),)

    class Client:
        def __init__(self, **_: Any) -> None:
            self.messages = types.SimpleNamespace(create=lambda **kw: sent.append(kw) or Response())

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=Client))
    account = api_agents.ResolvedAccount("id", "claude", "claude-x", 30, "k")
    api_agents.completion_for(account, None)("SYS", "USER")
    call = api_agents.completion_for(account, None, prompt_cache=True)("SYS", "USER")
    assert sent[0]["system"] == "SYS"  # off: exactly as before
    assert sent[1]["system"] == [
        {"type": "text", "text": "SYS", "cache_control": {"type": "ephemeral"}}
    ]
    assert call.meta == {"finish_reason": "end_turn", "cached_tokens": 80}
