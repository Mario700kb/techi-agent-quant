"""Market Intelligence completion: MI-01 paired arms (common initial price structures), MI-02 common eligibility
floor, and the cross-asset / FRED acceptance rules. Synthetic fixtures only (no data, no network, no AI)."""

from __future__ import annotations

import copy
import json
import random
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any

import pytest
import yaml

from maq_api.evolution import controller as ctl
from maq_api.evolution import grammar as gr
from maq_api.factory import indicators_regime as R
from maq_api.factory.campaign import day_exit_bounds
from maq_api.factory.spec import load
from maq_api.research import native_interpreter

ROOT = Path(__file__).resolve().parents[3]


@cache
def _template() -> dict[str, Any]:
    return dict(yaml.safe_load((ROOT / "config" / "strategies" / "SF-XAU-H1-MOM-001.v0.5.yaml").read_text()))


def _grammar(regimes: bool, floor: int | None) -> gr.Grammar:
    return gr.build_grammar(_template(), day_exit_bounds("H1").model_dump(mode="json"), regimes=regimes,
                            min_history_bars=floor)  # fmt: skip


def _bars(n: int = 1500, seed: int = 4) -> list[Any]:
    from research_engine import engine

    rng = random.Random(seed)
    t0 = datetime(2024, 1, 1, tzinfo=UTC)
    c = [2000.0]
    for i in range(1, n):
        c.append(c[-1] + rng.gauss(0.05 if (i // 200) % 2 == 0 else -0.05, 1.5))
    out = []
    for i in range(n):
        o = c[i - 1] if i else c[0]
        out.append(engine.Bar(time=t0 + timedelta(hours=i), open=o, high=max(o, c[i]) + 0.4, low=min(o, c[i]) - 0.4,
                              close=c[i], spread=0.2))  # fmt: skip
    return out


def _simple(d: dict[str, Any], **extra: Any) -> dict[str, Any]:
    d = copy.deepcopy(d)
    d.pop("filters", None)
    d["entries"] = [{"side": "buy", "all": [{"op": "gt", "left": "ema20", "right": "ema50"}]},
                    {"side": "sell", "all": [{"op": "lt", "left": "ema20", "right": "ema50"}]}]  # fmt: skip
    d.update(extra)
    return d


# --------------------------------------------------------------------------- MI-02 common eligibility
def test_the_floor_is_a_v4_element_and_refused_natively() -> None:
    with pytest.raises(ValueError, match="techi-strategy/4"):
        load(_simple(_template(), min_history_bars=780))
    spec = load(_simple(_template(), format="techi-strategy/4", min_history_bars=780))
    assert spec.v4_features() == ["min_history_bars"] and spec.feature_sets() == []
    assert native_interpreter.native_refusal(spec.model_dump(mode="json", exclude_none=True)) == "unsupported:format"


def test_common_floor_gives_identical_first_eligible_decisions_across_arms() -> None:
    from research_engine import engine

    bars = _bars()
    price = load(_simple(_template(), format="techi-strategy/4", min_history_bars=R.WARMUP_BARS))
    regime_no_filter = load(_simple(_template(), format="techi-strategy/4", min_history_bars=R.WARMUP_BARS,
                                    indicators={**_template()["indicators"],
                                                "rg_trend_up": {"kind": "regime", "period": 1, "feature": "trend_up"}}))  # fmt: skip
    plain = load(_simple(_template()))
    _, ready_plain = engine.compute_indicators(plain, bars)
    _, ready_a = engine.compute_indicators(price, bars)
    _, ready_b = engine.compute_indicators(regime_no_filter, bars)
    assert ready_plain < R.WARMUP_BARS  # without the floor a price strategy could trade before the regime warm-up
    assert ready_a == ready_b == R.WARMUP_BARS  # the same first eligible bar in both arms
    contract, costs = engine.Contract(0.01, 1, 0.01, 0.01, 0.01, 100), engine.Costs()
    first_a = min((t.signal_index for t in engine.run(price, bars, contract, costs).trades), default=None)
    assert first_a is None or first_a >= R.WARMUP_BARS


def test_the_floor_changes_eligibility_only_never_values_or_later_trades_by_future_data() -> None:
    from research_engine import engine

    bars = _bars()
    spec = load(_simple(_template(), format="techi-strategy/4", min_history_bars=R.WARMUP_BARS))
    contract, costs = engine.Contract(0.01, 1, 0.01, 0.01, 0.01, 100), engine.Costs()
    cut = 1200
    full = engine.run(spec, bars, contract, costs)
    prefix = engine.run(spec, bars[:cut], contract, costs)
    done = [(t.entry_index, t.exit_index, round(t.net, 9)) for t in full.trades if t.exit_index is not None and t.exit_index < cut - 1]
    assert done == [(t.entry_index, t.exit_index, round(t.net, 9)) for t in prefix.trades
                    if t.exit_index is not None and t.exit_index < cut - 1]  # fmt: skip


def test_grammar_stamps_the_floor_and_leaves_floorless_grammars_unchanged() -> None:
    plain = _grammar(False, None)
    assert "eligibility" not in gr.describe(plain)
    g = _grammar(False, 780)
    assert gr.describe(g)["eligibility"] == {"min_history_bars": 780}
    cand = gr.sample(random.Random(3), g)
    spec, problems = gr.to_spec(_template(), cand, g, strategy_id="SF-MI-F1")
    assert problems == [] and spec is not None and spec["min_history_bars"] == 780 and spec["format"] == "techi-strategy/4"


def test_eligibility_floor_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ctl, "released", lambda: True)
    gen = {"research_mode": "local", "templates": ["t"], "evolution": {
        "fitness": "techi-sf2-fitness/2", "research_schema": ctl.RESEARCH_SCHEMA_V22, "eligibility_floor": 780}}
    cfg = ctl.validate_config(gen)
    assert cfg is not None and cfg["min_history_bars"] == 780
    assert ctl.learning_cohort({"config": cfg}, {})["min_history_bars"] == 780
    for bad in (0, 6000, True, "780"):
        with pytest.raises(ctl.EvolutionRefused):
            ctl.validate_config({**gen, "evolution": {**gen["evolution"], "eligibility_floor": bad}})


# --------------------------------------------------------------------------- MI-01 paired arms
def _strip_regimes(cand: dict[str, Any]) -> str:
    c = copy.deepcopy(cand)
    for e in c["entries"]:
        e["all"] = [x for x in e["all"] if not str(x.get("left")).startswith(("rg_", "x_"))]
    return json.dumps({"entries": c["entries"], "exits": c["exits"], "family": c["family"],
                       "time_windows": c.get("time_windows")}, sort_keys=True)  # fmt: skip


def test_paired_seeds_draw_identical_initial_price_structures() -> None:
    """MI-01 (v03.19.2 investigation): the 30 of 200 differences of seed 12002 came from ONE re-sample (draw 170: the
    regime context added a 9th indicator above the limit, the structure was re-drawn and every later draw shifted).
    A structure failing only because of its added context now keeps its price structure: the arms stay paired."""
    bounds = day_exit_bounds("H1").model_dump(mode="json")
    arms = [gr.build_grammar(_template(), bounds, min_history_bars=780),
            gr.build_grammar(_template(), bounds, regimes=True, min_history_bars=780),
            gr.build_grammar(_template(), bounds, regimes=True, external=True, min_history_bars=780)]  # fmt: skip
    for seed in (12001, 12002, 12003):
        rngs = [random.Random(seed) for _ in arms]
        draws = [[gr.sample(r, g) for _ in range(200)] for r, g in zip(rngs, arms, strict=True)]
        keys = [[_strip_regimes(c) for c in d] for d in draws]
        assert keys[0] == keys[1] == keys[2], seed  # 200 of 200 identical price structures in all three arms
        assert sum(any(str(c["left"]).startswith("rg_") for e in x["entries"] for c in e["all"]) for x in draws[1]) > 60


# --------------------------------------------------------------------------- P2 external features end to end (engine)
def _ext_spec() -> dict[str, Any]:
    from maq_api.factory import candidates as cands

    d = _simple(_template(), format="techi-strategy/4", min_history_bars=R.WARMUP_BARS)
    d["indicators"] = {**d["indicators"], "x_usd_ret_z": dict(cands.EXTERNAL_INDICATORS_V4["x_usd_ret_z"])}
    d["entries"][0]["all"].append({"op": "lt", "left": "x_usd_ret_z", "right": -0.5})
    d["entries"][1]["all"].append({"op": "gt", "left": "x_usd_ret_z", "right": 0.5})
    return d


def _secondaries(bars: list[Any], seed: int = 9) -> dict[str, Any]:
    from maq_api.features import multiseries as ms

    rng = random.Random(seed)
    out = {}
    for sym, base in (("EURUSD", 1.1), ("USDJPY", 150.0), ("GBPUSD", 1.27), ("USDCHF", 0.9), ("XAGUSD", 23.0)):
        p, rows = base, []
        for b in bars:
            p *= 1 + rng.gauss(0, 0.002)
            rows.append((b.time, p, p * 1.001, p * 0.999, p))
        out[sym] = ms.Series(symbol=sym, timeframe_minutes=60, rows=tuple(rows), source={"server": "SIM"})
    return out


def _external_columns(bars: list[Any], sec: dict[str, Any]) -> dict[str, list[float | None]]:
    from maq_api.features import crossasset as ca
    from maq_api.features import multiseries as ms

    closes = [b.time + timedelta(hours=1) for b in bars]
    aligned = {s: ms.align(closes, sec[s], max_staleness=timedelta(hours=3)) for s in sec}
    feats = ca.compute(closes, [b.close for b in bars], aligned)
    return {"usd_ret_z": feats["usd_ret_z"], "xau_xag_corr_120": feats["xau_xag_corr_120"]}


def test_external_kind_is_v4_fail_closed_and_native_refused() -> None:
    from research_engine import engine

    spec = load(_ext_spec())
    assert spec.feature_sets() == ["techi-features-crossasset/1"]
    assert native_interpreter.native_refusal(_ext_spec()) == "unsupported:format"
    bad = _ext_spec()
    bad["indicators"]["x_usd_ret_z"]["feature"] = "trend_up"
    with pytest.raises(ValueError, match="belongs to the other kind"):
        load(bad)
    with pytest.raises(engine.UnsupportedFeature, match="no aligned values"):
        engine.compute_indicators(spec, _bars())  # no data supplied: refused, never guessed


def test_external_features_flow_from_aligned_series_into_trades_without_look_ahead() -> None:
    from research_engine import engine

    bars = _bars(1800)
    sec = _secondaries(bars)
    ext = _external_columns(bars, sec)
    spec = load(_ext_spec())
    contract, costs = engine.Contract(0.01, 1, 0.01, 0.01, 0.01, 100), engine.Costs()
    res = engine.run(spec, bars, contract, costs, external=ext)
    for t in res.trades:  # every entry was taken when its USD condition held at the signal bar
        z = ext["usd_ret_z"][t.signal_index]
        assert z is not None and (z < -0.5 if t.side == "buy" else z > 0.5)
    # future perturbation of the SECONDARY series after a cut never changes an earlier external value
    cut = 1500
    from maq_api.features import multiseries as ms

    shocked = {s: ms.Series(symbol=v.symbol, timeframe_minutes=60, source=v.source,
                            rows=tuple(r if i < cut else (r[0], r[1] * 1.3, r[2] * 1.3, r[3] * 1.3, r[4] * 1.3)
                                       for i, r in enumerate(v.rows))) for s, v in sec.items()}  # fmt: skip
    ext2 = _external_columns(bars, shocked)
    assert ext2["usd_ret_z"][:cut] == ext["usd_ret_z"][:cut]
    assert ext2["xau_xag_corr_120"][:cut] == ext["xau_xag_corr_120"][:cut]


def test_external_grammar_extension_is_additive() -> None:
    from maq_api.factory import candidates as cands

    plain = gr.build_grammar(_template(), day_exit_bounds("H1").model_dump(mode="json"), regimes=True)
    ext = gr.build_grammar(_template(), day_exit_bounds("H1").model_dump(mode="json"), regimes=True, external=True,
                           min_history_bars=780)  # fmt: skip
    assert "external" not in gr.describe(plain).get("extensions", {}) and set(cands.EXTERNAL_INDICATORS_V4) <= set(ext.catalog)
    rng, used = random.Random(21), 0
    for i in range(60):
        cand = gr.sample(rng, ext)
        if any(str(c["left"]).startswith("x_") for e in cand["entries"] for c in e["all"]):
            used += 1
            spec, problems = gr.to_spec(_template(), cand, ext, strategy_id=f"SF-MI-X{i}")
            assert problems == [] and spec is not None and spec["format"] == "techi-strategy/4"
            assert "techi-features-crossasset/1" in load(spec).feature_sets()
    # P(external) 0.5 per structure, then the condition limit (4) and the indicator limit (8) after a regime context:
    # about 8 of 60 draws carry one (recorded in the acceptance report)
    assert used >= 5
    buy = {"op": "lt", "left": "x_usd_ret_z", "right": -1.0}
    assert gr.mirror_condition(buy, ext) == {"op": "gt", "left": "x_usd_ret_z", "right": 1.0}
    corr = {"op": "gt", "left": "x_xau_xag_corr", "right": 0.5}
    assert gr.mirror_condition(corr, ext) == corr


# --------------------------------------------------------------------------- FRED point in time (key independent)
def test_fred_vintages_are_point_in_time_and_revision_aware() -> None:
    from datetime import date

    from maq_api.features import fred

    v1 = fred.parse_vintage_csv("DGS10", date(2024, 3, 4), "observation_date,DGS10_20240304\n2024-02-29,4.25\n2024-03-01,4.18\n")
    v2 = fred.parse_vintage_csv("DGS10", date(2024, 3, 5), "observation_date,DGS10_20240305\n2024-03-01,4.19\n2024-03-04,4.22\n2024-03-05,.\n")
    vs = [v1, v2]
    week = timedelta(days=7)
    assert fred.known_at(vs, datetime(2024, 3, 4, 22, tzinfo=UTC), staleness=week) is None  # before 23:00 UTC
    assert fred.known_at(vs, datetime(2024, 3, 4, 23, 30, tzinfo=UTC), staleness=week) == 4.18  # Friday's value
    assert fred.known_at(vs, datetime(2024, 3, 5, 23, 30, tzinfo=UTC), staleness=week) == 4.22  # the next vintage
    assert fred.revisions(v1, v2, start=date(2024, 1, 1), end=date(2024, 3, 5)) == [date(2024, 3, 1)]
    assert fred.known_at(vs, datetime(2024, 4, 30, tzinfo=UTC), staleness=week) is None  # stale: fail closed
    with pytest.raises(ValueError, match="is not"):
        fred.parse_vintage_csv("DGS10", date(2024, 3, 6), "observation_date,DGS10_20240305\n")
