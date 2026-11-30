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
