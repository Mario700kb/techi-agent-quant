"""R1-R4: the preregistered scalping study on the existing research path (synthetic fixtures only; no market data).

The replay (``research_engine.scalp_replay``) reuses ``scalping.signals`` / ``scalping.risk`` / ``scalping.schedule``
unchanged; B0's decisions equal ``signals.evaluate`` on the same bars (parity); fills are bar based and conservative;
the hold-out, span and timeframe rules are the runner's; the grid is the frozen preregistration; the statistics are
deterministic and never force a candidate.
"""

from __future__ import annotations

import hashlib
import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.factory import mt5_export
from maq_api.research import evidence, jobs, scalp_stats, scalp_study
from maq_api.scalping import risk, schedule, signals
from maq_api.scalping.config import ScalpingConfig
from maq_api.scalping.risk import Candidate
from research_engine import backtest, broker, engine, runner, scalp_replay

from .test_research_engine_external import CONTRACT, _modeled, thirdparty_bytes

REPO = Path(__file__).resolve().parents[3]
#: a synthetic Raw techi-cost-profile/3 with the preregistered scenarios (every value invented for the test)
PROFILE: dict[str, Any] = {
    "format": "techi-cost-profile/3", "name": "synthetic raw profile",
    "account": {"broker": "Test", "server": "Test-Demo", "type": "raw", "currency": "USD", "leverage": None},
    "spread_by_session": {"london_new_york": _modeled(20), "london": _modeled(22), "new_york": _modeled(25),
                          "asia_london": _modeled(25), "asia": _modeled(30), "off_hours": _modeled(60)},
    "components": {"commission_per_lot_round_turn": _modeled(7.0, "USD"), "slippage_points": _modeled(10),
                   "latency_ms": _modeled(250, "ms"), "swap_long_points": {"value": None, "basis": "unavailable"},
                   "swap_short_points": {"value": None, "basis": "unavailable"}},
    "scenarios": {"spread_x1_5": {"spread_multiplier": 1.5}, "spread_x2": {"spread_multiplier": 2.0},
                  "slippage_x2": {"slippage_add_points": 10},
                  "combined_stress": {"spread_multiplier": 2.0, "slippage_add_points": 10}},
}  # fmt: skip
PROFILE_SHA = runner.sha256(runner.canonical(PROFILE))
START = datetime(2019, 2, 4, tzinfo=UTC)  # a Monday inside the reserved D span xauusd-histdata-d
WINDOW = {"start": "2019-02-05T00:00:00+00:00", "end": "2019-02-07T12:00:00+00:00"}


def costs(scenario: str = "base", profile: dict[str, Any] | None = None) -> bytes:
    body = profile or PROFILE
    return runner.build_costs_v2(body, key="cp-raw", version=1, profile_sha256=runner.sha256(runner.canonical(body)),
                                 scenario=scenario, timezone_rule="gmt2_gmt3_us_dst", contract=CONTRACT)  # fmt: skip


DATASET = thirdparty_bytes(START, n=4200, minutes=1)


def job(variant: str, dataset: bytes = DATASET, cost: bytes | None = None,
        window: dict[str, str] | None = None) -> dict[str, Any]:  # fmt: skip
    c = cost if cost is not None else costs()
    return {"job": {"format": "techi-research-job/1", "kind": "backtest",
                    "strategy_version": scalp_study.VERSION_IDS[variant], "dataset": runner.sha256(dataset),
                    "cost_model": runner.sha256(c), "window": window or WINDOW, "seed": 0},
            "strategy": scalp_study.canonical(scalp_study.BY_ID[variant]), "dataset": dataset, "costs": c}  # fmt: skip


def run(i: dict[str, Any]) -> dict[str, Any]:
    return runner.run_backtest(i["job"], i["strategy"], i["dataset"], i["costs"])


def refused(i: dict[str, Any]) -> str:
    with pytest.raises(runner.RunError) as error:
        run(i)
    return error.value.code


_RUNS: dict[tuple[str, str], dict[str, Any]] = {}


def _bars() -> list[engine.Bar]:
    return runner.third_party_bars(mt5_export.parse(DATASET, formats=(mt5_export.FORMAT_THIRD_PARTY,)))


def result(variant: str = "B0", scenario: str = "base") -> dict[str, Any]:
    key = (variant, scenario)
    if key not in _RUNS:
        _RUNS[key] = run(job(variant, cost=costs(scenario)))
    return _RUNS[key]


# ---------------------------------------------------------------------------- the frozen grid
def test_the_grid_is_the_frozen_preregistration() -> None:
    prereg = (REPO / scalp_study.PREREG_PATH).read_bytes()
    assert hashlib.sha256(prereg).hexdigest() == scalp_study.PREREG_SHA256
    hyp = json.loads(prereg)["scalping"]["hypotheses"]
    ids = [d["id"] for d in scalp_study.GRID]
    assert len(ids) == len(set(ids)) == 18 and ids[0] == "B0"
    by = lambda h: [d["params"] for d in scalp_study.GRID if d["hypothesis"] == h]  # noqa: E731
    assert sorted(p["stop"]["k"] for p in by("S2") if p["stop"]["basis"] == "atr_m1") == hyp["S2"]["stop_atr_m1"]
    assert sorted(p["stop"]["k"] for p in by("S2") if p["stop"]["basis"] == "atr_m5") == hyp["S2"]["stop_atr_m5"]
    assert by("S3")[0]["stop"]["bounds_atr_m1"] == hyp["S3"]["bounds_atr_m1"]
    assert [p["breakout_filter"]["close_beyond_atr_m1"] for p in by("S4")] == hyp["S4"]["breakout_close_beyond_atr_m1"]
    assert all(p["breakout_filter"]["max_bar_range_atr"] == hyp["S4"]["max_bar_range_atr"] for p in by("S4"))
    assert [p["entry"]["within_bars"] for p in by("S5")] == hyp["S5"]["retest_limit_at_level_within_bars"]
    assert [p["entry"]["retracement"] for p in by("S6")] == hyp["S6"]["pullback_limit_retracement"]
    assert all(p["entry"]["valid_bars"] == hyp["S6"]["valid_bars"] for p in by("S6"))
    assert by("S8")[0]["strategies"] == hyp["S8"]["strategies"]
    assert [p["regime"]["h1_trend_agreement"] for p in by("S9")] == hyp["S9"]["h1_trend_agreement"]
    assert all(p["regime"]["atr_m5_percentile_band"] == hyp["S9"]["atr_m5_percentile_band_20d"] for p in by("S9"))
    assert hyp["S7"]["status"] == "BLOCKED" and "S7" in scalp_study.BLOCKED
    assert "S7" not in {d["hypothesis"] for d in scalp_study.GRID}  # blocked: never simulated
    base = json.loads(prereg)["scalping"]["baseline"]
    assert (scalp_study.BASELINE["stop_atr"], scalp_study.BASELINE["target_r"]) == (signals.STOP_ATR, signals.TARGET_R)
    assert (base["STOP_ATR"], base["TARGET_R"], base["max_holding_seconds"]) == (1.5, 1.2, ScalpingConfig().max_holding_seconds)


def test_only_grid_documents_load_in_any_key_order() -> None:
    doc = scalp_study.BY_ID["S4-0.25"]
    shuffled = json.dumps(dict(reversed(list(doc.items())))).encode()
    assert scalp_study.load_variant(shuffled)[1].breakout_close_beyond_atr == 0.25
    for bad in ({**doc, "params": {"breakout_filter": {"close_beyond_atr_m1": 0.3, "max_bar_range_atr": 1.5}}},
                {**doc, "id": "S4-0.3"}, {**doc, "extra": 1}, {"format": "techi-strategy/1"}):  # fmt: skip
        with pytest.raises(scalp_study.VariantError):
            scalp_study.load_variant(json.dumps(bad).encode())
    i = job("B0")
    i["strategy"] = json.dumps({**scalp_study.BY_ID["B0"], "params": {"strategies": ["breakout"]}}).encode()
    assert refused(i) == "invalid_strategy"


def test_the_live_bar_count_is_the_one_the_engine_reads() -> None:
    from maq_api.services import scalping_bars

    assert scalp_replay.LIVE_BARS == scalping_bars.COUNT


def test_plan_names_every_variant_and_scenario_and_refuses_the_holdout() -> None:
    shas = {s: f"{k:064x}" for k, s in enumerate(scalp_study.SCENARIOS.values(), 1)}
    planned = scalp_study.plan("development", "f" * 64, shas)
    assert len(planned) == 18 * 5 and len({p.spec_sha256 for p in planned}) == 90
    assert {p.spec["window"]["end"] for p in planned} == {"2020-01-01T00:00:00Z"}
    with pytest.raises(scalp_study.VariantError):
        scalp_study.plan("development", "f" * 64, {"base": "0" * 64})
    with pytest.raises(scalp_study.VariantError):
        scalp_study.plan("holdout", "f" * 64, shas)
    with pytest.raises(jobs.JobError) as error:
        jobs.parse_spec({**planned[0].spec, "window": {"start": "2026-08-01T00:00:00Z", "end": "2026-08-11T00:00:00Z"}})
    assert error.value.code == "holdout_refused"


def test_experiment_trials_count_every_variant_and_mark_stress_runs() -> None:
    records = [{"evidence_id": f"{k:064x}", "variant": v, "scenario": s, "stage": "development"}
               for k, (v, s) in enumerate([("B0", "base"), ("B0", "combined_stress"), ("S3", "base"),
                                           ("S3", "spread_x2"), ("S8", "base")])]  # fmt: skip
    records.append({"evidence_id": "e" * 64, "variant": "S3", "scenario": "base", "stage": "robustness"})
    trials = {t["note"]: t for t in scalp_study.experiment_trials(records)}
    b0 = records[0]["evidence_id"]
    assert trials["techi-scalp-study/1 B0 base"]["kind"] == "independent_hypothesis"
    assert trials["techi-scalp-study/1 S3 base"] == {"evidence_id": records[2]["evidence_id"], "kind": "variant",
                                                     "parent": b0, "note": "techi-scalp-study/1 S3 base"}  # fmt: skip
    assert trials["techi-scalp-study/1 S3 spread_x2 development"]["kind"] == "stress_scenario"
    assert trials["techi-scalp-study/1 S3 spread_x2 development"]["parent"] == records[2]["evidence_id"]
    assert trials["techi-scalp-study/1 S3 base robustness"]["kind"] == "correlated"
    assert len(trials) == len(records)  # nothing dropped


# ---------------------------------------------------------------------------- parity with the live rules
def test_b0_decisions_equal_signals_evaluate_on_the_same_bars() -> None:
    i = job("B0")
    window = jobs.parse_spec(i["job"]).window  # type: ignore[union-attr]
    bars = [b for b in _bars() if b.time + timedelta(minutes=1) <= window.end]
    m5, _ = backtest.aggregate_m1(bars, "M5")
    h1, _ = backtest.aggregate_m1(bars, "H1")
    start = next(k for k, b in enumerate(bars) if b.time >= window.start)
    cost = runner.load_costing(i["costs"]).costs
    replay = scalp_replay.Replay(scalp_study.VARIANTS["B0"], bars, m5, h1, start, window, cost,
                                 runner.load_costing(i["costs"]).v2.contract())  # type: ignore[union-attr]
    replay.run()
    config, vpp = ScalpingConfig(), 100.0
    expected = []
    for k in range(start, len(bars)):
        now = bars[k].time + timedelta(minutes=1)
        if now + timedelta(seconds=900 + 60) > window.end or schedule.no_entry(now, 900) is not None:
            continue
        done = [b for b in m5 if b.time + timedelta(minutes=5) <= now][-120:]
        if not done or now - done[-1].time > timedelta(minutes=11):
            continue
        found = signals.evaluate(bars[max(0, k - 119) : k + 1], done, cost.spread_model.at(now)[0], vpp, config)  # type: ignore[union-attr]
        if len({c.side for c in found}) > 1:
            continue
        expected += [(c.bar_time, c.strategy, c.side, c.stop_distance, c.target_distance, None) for c in found]
    assert expected and replay.decisions == expected


def test_a_b0_fill_is_the_next_bar_open_plus_the_modeled_spread_and_slippage() -> None:
    out = result()
    assert out["trades"] > 0 and out["format"] == runner.RESULT_FORMAT_V2
    t, ext = out["trade_list"][0], out["scalping"]["trades"][0]
    signal_bar = datetime.fromisoformat(ext["signal_bar"].replace("Z", "+00:00"))
    fill = datetime.fromisoformat(t["entry_time"].replace("Z", "+00:00"))
    assert fill == signal_bar + timedelta(minutes=1)
    open_ = next(b.open for b in _bars() if b.time == fill)
    spread = runner.load_costing(costs()).costs.spread_model.at(fill)[0]  # type: ignore[union-attr]
    expected = open_ + spread + 0.10 if t["side"] == "buy" else open_ - 0.10
    assert t["entry_price"] == pytest.approx(expected)
    # planned loss = the live sizing (risk.py): volume x ((stop + slippage) x value per price + commission)
    assert ext["risk_money"] == pytest.approx(t["volume"] * ((ext["stop_distance"] + 0.10) * 100.0 + 7.0), abs=1e-6)
    assert risk.net_reward_risk(ScalpingConfig(), ext["stop_distance"], ext["target_distance"], 100.0) == pytest.approx(1.2)


# ---------------------------------------------------------------------------- the fill model
def _position(replay: scalp_replay.Replay, side: str = "BUY", entry: float = 2000.0, stop: float = 2.0,
              target: float = 2.5) -> scalp_replay.Position:  # fmt: skip
    sign = 1.0 if side == "BUY" else -1.0
    at = datetime(2019, 2, 5, 14, 0, tzinfo=UTC)
    c = Candidate("x", "breakout", side, stop, target, 1.5, at)  # type: ignore[arg-type]
    p = scalp_replay.Position(seq=1, candidate=c, side=side, fill_index=0, fill_time=at, entry=entry,
                              stop_level=entry - sign * stop, target_level=entry + sign * target, volume=0.1,
                              risk_money=21.0, expires_at=at + timedelta(seconds=900), spread=0.2, limit=False,
                              facts={}, best=entry, worst=entry)  # fmt: skip
    replay.book.open.append(p)
    return p


def _replay() -> scalp_replay.Replay:
    at = datetime(2019, 2, 5, 14, 0, tzinfo=UTC)
    bars = [engine.Bar(at, 2000, 2000.5, 1999.5, 2000, 0.0)]
    costing = runner.load_costing(costs())
    window = jobs.Window(start=at, end=at + timedelta(days=1))
    return scalp_replay.Replay(scalp_study.VARIANTS["B0"], bars, [], [], 0, window, costing.costs,
                               costing.v2.contract())  # type: ignore[union-attr]


def test_a_bar_touching_stop_and_target_is_a_stop() -> None:
    r = _replay()
    p = _position(r)
    bar = engine.Bar(p.fill_time + timedelta(minutes=1), 2000.0, 2003.0, 1997.0, 2000.0, 0.0)
    r.inside(p, 1, bar, stop_only=False)
    (closed,) = r.book.closed
    assert closed.reason == "stop_loss" and closed.exit_price == pytest.approx(1998.0 - 0.10)


def test_a_gap_beyond_the_stop_fills_at_the_open_and_a_target_gap_after_a_missing_minute_is_unresolved() -> None:
    r = _replay()
    p = _position(r)
    r.at_open(p, 1, engine.Bar(p.fill_time + timedelta(minutes=1), 1996.0, 1996.5, 1995.0, 1996.0, 0.0), False)
    assert r.book.closed[-1].exit_price == pytest.approx(1996.0 - 0.10)  # worse than the stop
    q = _position(r)
    r.at_open(q, 1, engine.Bar(q.fill_time + timedelta(minutes=3), 2004.0, 2004.5, 2003.5, 2004.0, 0.0), True)
    last = r.book.closed[-1]
    assert last.reason == "gap_unresolved" and last.exit_price == pytest.approx(2002.5 - 0.10) and last.inconclusive


def test_the_time_limit_closes_at_the_open_where_900_seconds_are_reached() -> None:
    r = _replay()
    p = _position(r, side="SELL")
    assert not r.at_open(p, 14, engine.Bar(p.fill_time + timedelta(minutes=14), 2000.1, 2000.2, 1999.9, 2000.0, 0.0),
                         False)  # fmt: skip
    assert r.at_open(p, 15, engine.Bar(p.fill_time + timedelta(minutes=15), 2000.1, 2000.2, 1999.9, 2000.0, 0.0), False)
    closed = r.book.closed[-1]
    spread = r.spread(p.fill_time + timedelta(minutes=15))
    assert closed.reason == "time_limit" and closed.exit_price == pytest.approx(2000.1 + spread + 0.10)


def test_a_limit_fills_only_when_a_bar_trades_through_it_by_one_spread() -> None:
    v = scalp_study.VARIANTS["S6-0.5"]
    assert (v.entry, v.limit_bars, v.retracement, v.fill_through_spreads) == ("pullback_limit", 3, 0.5, 1.0)
    out = result("S6-0.5")
    bars = {b.time: b for b in _bars()}
    model = runner.load_costing(costs()).costs.spread_model
    assert out["trades"] > 0 and out["skipped"].get("limit_unfilled", 0) > 0
    for t, ext in zip(out["trade_list"], out["scalping"]["trades"], strict=True):
        assert ext["entry"] == "limit"
        fill = datetime.fromisoformat(t["entry_time"].replace("Z", "+00:00"))
        bar, spread = bars[fill], model.at(fill)[0]  # type: ignore[union-attr]
        if t["side"] == "buy":
            limit = t["entry_price"] - 0.10
            assert bar.low + spread <= limit - spread + 1e-9
        else:
            limit = t["entry_price"] + 0.10
            assert bar.high >= limit + spread - 1e-9


# ---------------------------------------------------------------------------- variants
def _candidates() -> tuple[list[engine.Bar], list[Candidate]]:
    rng = random.Random(3)
    at, price, bars = datetime(2019, 2, 5, 14, tzinfo=UTC), 2000.0, []
    for k in range(120):
        o = price
        price += rng.uniform(-0.6, 0.6)
        bars.append(engine.Bar(at + timedelta(minutes=k), o, max(o, price) + 0.3, min(o, price) - 0.3, price, 0.0))
    last = bars[-1]
    c = [Candidate("a", "breakout", "BUY", 1.5 * 1.0, 3.0, 1.0, last.time),  # type: ignore[arg-type]
         Candidate("b", "pullback", "BUY", 1.5 * 1.0, 3.0, 1.0, last.time)]  # type: ignore[arg-type]
    return bars, c


def test_stop_variants_keep_a_net_reward_risk_of_1_2_and_the_live_bounds() -> None:
    bars, found = _candidates()
    config, cost = ScalpingConfig(), risk.costs_in_price(ScalpingConfig(), 100.0)
    book = scalp_replay.Book(balance=10_000.0, peak=10_000.0)
    for vid in ("S2-m1-1.0", "S2-m1-2.5", "S2-m5-0.5", "S3"):
        out = scalp_replay.transform(scalp_study.VARIANTS[vid], found, bars, bars[-60:], 0.2, cost, config, {}, book)
        for c, limit in out:
            assert limit is None and c.stop_distance >= 5 * 0.2 - 1e-9 and c.stop_distance <= 4.0 * c.atr + 1e-9
            assert risk.net_reward_risk(config, c.stop_distance, c.target_distance, 100.0) == pytest.approx(1.2)
    (c, _), _ = scalp_replay.transform(scalp_study.VARIANTS["S2-m1-2.5"], found, bars, bars, 0.2, cost, config, {}, book)
    assert c.stop_distance == pytest.approx(2.5)
    b0 = scalp_replay.transform(scalp_study.VARIANTS["B0"], found, bars, bars, 0.2, cost, config, {}, book)
    assert [c for c, _ in b0] == found  # B0 changes nothing


def test_filters_and_regimes_only_remove_candidates() -> None:
    bars, found = _candidates()
    config, cost = ScalpingConfig(), risk.costs_in_price(ScalpingConfig(), 100.0)
    book = scalp_replay.Book(balance=10_000.0, peak=10_000.0)
    only = scalp_replay.transform(scalp_study.VARIANTS["S8"], found, bars, bars, 0.2, cost, config, {}, book)
    assert [c.strategy for c, _ in only] == ["pullback"]
    regime = scalp_study.VARIANTS["S9-h1-on"]
    assert scalp_replay.transform(regime, found, bars, bars, 0.2, cost, config, {"atr_m5_percentile": None}, book) == []
    assert scalp_replay.transform(regime, found, bars, bars, 0.2, cost, config,
                                  {"atr_m5_percentile": 0.9, "h1_trend": 1}, book) == []  # fmt: skip
    kept = scalp_replay.transform(regime, found, bars, bars, 0.2, cost, config, {"atr_m5_percentile": 0.5,
                                                                                 "h1_trend": 1}, book)  # fmt: skip
    assert len(kept) == 2
    assert scalp_replay.transform(regime, found, bars, bars, 0.2, cost, config,
                                  {"atr_m5_percentile": 0.5, "h1_trend": -1}, book) == []  # fmt: skip
    strict = scalp_replay.transform(scalp_study.VARIANTS["S4-0.25"], found, bars, bars, 0.2, cost, config, {}, book)
    level = max(b.high for b in bars[-21:-1])
    keeps_breakout = bars[-1].close - level >= 0.25 and bars[-1].high - bars[-1].low <= 1.5
    assert [c.strategy for c, _ in strict] == (["breakout", "pullback"] if keeps_breakout else ["pullback"])
    assert book.skipped["variant_strategy_disabled"] == 1 and book.skipped["regime_history_short"] == 2


# ---------------------------------------------------------------------------- the job: hold-out, spans, identity
def test_a_scalp_job_is_reproducible_and_bound_to_its_inputs() -> None:
    out = result()
    assert runner.canonical(run(job("B0"))) == runner.canonical(out)
    assert out["strategy_version"] == scalp_study.VERSION_IDS["B0"] and out["scalping"]["variant"] == "B0"
    assert out["engine_sha256"] != runner.engine_source_sha256() and len(out["engine_sha256"]) == 64
    assert out["span"]["read"]["span_class"] == "D"
    agg = out["dataset_provenance"]["aggregation"]
    assert agg["M5"]["method"] == backtest.M1_METHOD and agg["H1"]["method"] == backtest.M1_METHOD
    assert out["dataset_provenance"]["resolution"]["M1"]["mode"] == "native"
    window = jobs.parse_spec(job("B0")["job"]).window  # type: ignore[union-attr]
    for t in out["trade_list"]:
        assert window.start <= datetime.fromisoformat(t["entry_time"].replace("Z", "+00:00"))
        assert datetime.fromisoformat(t["exit_time"].replace("Z", "+00:00")) <= window.end
    ext = out["scalping"]["trades"][0]
    assert set(ext["excursions"]) == {"until_exit", "horizon_15", "s11"}
    assert set(ext["excursions"]["s11"]) == {"5", "10", "15", "30"}
    assert ext["money_r"] == pytest.approx(ext["net"] / ext["risk_money"], abs=1e-6)
    assert ext["session"] in ("asia", "europe", "america")


def test_the_holdout_non_d_data_and_foreign_timeframes_are_refused() -> None:
    late = thirdparty_bytes(datetime(2026, 8, 3, tzinfo=UTC), n=10000, minutes=1)
    assert refused(job("B0", dataset=late, window={"start": "2026-08-04T00:00:00+00:00",
                                                   "end": "2026-08-05T00:00:00+00:00"})) == "holdout_refused"  # fmt: skip
    c_span = thirdparty_bytes(datetime(2025, 10, 6, tzinfo=UTC), n=3000, minutes=1)
    assert refused(job("B0", dataset=c_span, window={"start": "2025-10-07T00:00:00+00:00",
                                                     "end": "2025-10-08T00:00:00+00:00"})) == "span_refused"  # fmt: skip
    m5 = thirdparty_bytes(START, n=1500, minutes=5)
    assert refused(job("B0", dataset=m5)) == "timeframe_mismatch"


def test_the_base_scenario_must_be_the_frozen_live_costs() -> None:
    cheap = {**PROFILE, "components": {**PROFILE["components"], "slippage_points": _modeled(5)}}
    assert refused(job("B0", cost=costs(profile=cheap))) == "cost_model_mismatch"


def test_a_scalp_run_is_sealed_as_valid_research_evidence(tmp_path: Path) -> None:
    i = job("B0")
    store = tmp_path / "store"
    (store / "strategies").mkdir(parents=True)
    (store / "strategies" / f"{scalp_study.VERSION_IDS['B0']}.json").write_bytes(i["strategy"])
    out = result()
    document = {"result": out, "result_sha256": runner.result_sha256(out)}
    bundle = broker.write_evidence(i["job"], document, store, "sha256:" + "a" * 64, tmp_path / "ev", "synthetic")
    manifest = evidence.validate(bundle.read_bytes())
    assert manifest.dataset.timeframe == "M1" and manifest.metrics.trades == out["trades"]
    assert manifest.metrics.mfe_mean is not None and manifest.benchmark is not None


# ---------------------------------------------------------------------------- statistics
def test_holm_and_the_block_bootstrap_are_deterministic_and_conservative() -> None:
    assert scalp_stats.holm({"a": 0.01, "b": 0.04, "c": 0.03}) == {"a": 0.03, "c": 0.06, "b": 0.06}
    rows = [(f"2019-02-{d:02d}", r) for d in range(1, 29) for r in (0.5, -0.2)]
    base = [(f"2019-02-{d:02d}", -0.1) for d in range(1, 29)]
    first = scalp_stats.block_bootstrap(rows, base, resamples=500, seed="t")
    assert first == scalp_stats.block_bootstrap(rows, base, resamples=500, seed="t")
    assert first["estimate"] == pytest.approx(0.25) and first["ci_low"] > 0 and first["p_le_zero"] < 0.01
    # one session holds all the gain: blocks keep its trades together, the interval is wide
    lumpy = [("2019-02-01", 5.0)] * 20 + [(f"2019-02-{d:02d}", -0.1) for d in range(2, 29)]
    assert scalp_stats.block_bootstrap(lumpy, resamples=500, seed="t")["ci_low"] < 0


def test_the_report_keeps_failed_variants_and_never_forces_a_candidate() -> None:
    scenarios = list(scalp_study.SCENARIOS.values())
    results = {v: {s: result(v, s) for s in scenarios} for v in ("B0", "S8")}
    results["S2-m1-1.5"] = {"base": result("S2-m1-1.5")}
    report = scalp_stats.evaluate("development", results, resamples=200)
    assert set(report["variants"]) == {d["id"] for d in scalp_study.GRID}
    assert report["variants"]["S3"]["status"] == "missing" and report["variants"]["S3"]["holm_p"] == 1.0
    s8 = report["variants"]["S8"]
    assert s8["scenario_problems"] == [] and not s8["acceptance"]["development_candidate"]
    assert s8["acceptance"]["failed"] and "delta_vs_b0" in s8 and set(s8["stress"]) == set(scalp_study.STRESS)
    assert "missing scenario spread_x2" in report["variants"]["S2-m1-1.5"]["scenario_problems"]
    assert report["checks"]["s2_m1_1_5_reproduces_b0"] is True  # the same rules give the same trades
    assert report["development_candidates"] == [] and report["blocked"] == scalp_study.BLOCKED
    d = s8["diagnostics"]
    assert set(d) >= {"S1", "S10_by_side", "S11_by_stop_width", "S12_by_session", "excursions"}
    go = scalp_stats.recommendation(report, None)
    assert go["S8"]["decision"] == "NO-GO" and go["S7"]["decision"] == "NO-GO" and go["S3"]["decision"] == "NO-GO"


def test_acceptance_needs_every_frozen_rule() -> None:
    good = {"scenario_problems": [], "holm_p": 0.001,
            "base": {"trades": 150, "gates": dict.fromkeys(("G1", "G2", "G3", "G5"), "pass")},
            "stress": {s: {"mean_r": 0.05, "gates": dict.fromkeys(("G1", "G2", "G3", "G5"), "pass")}
                       for s in scalp_study.STRESS},
            "delta_vs_b0": {"available": True, "estimate": 0.12, "ci_low": 0.01}}  # fmt: skip
    assert scalp_stats.acceptance(good)["development_candidate"]
    for broken, rule in (({"holm_p": 0.03}, "holm"), ({"delta_vs_b0": {"available": True, "estimate": 0.09,
                                                                        "ci_low": 0.01}}, "delta_vs_b0_min"),
                         ({"delta_vs_b0": {"available": True, "estimate": 0.2, "ci_low": -0.01}}, "delta_ci_low_positive"),
                         ({"base": {**good["base"], "trades": 99}}, "min_trades"),
                         ({"scenario_problems": ["x"]}, "scenarios_preregistered")):  # fmt: skip
        assert scalp_stats.acceptance({**good, **broken})["failed"] == [rule]
    stressed = {**good["stress"], "combined_stress": {"mean_r": -0.01, "gates": {"G1": "fail", "G2": "pass", "G3": "pass",
                                                                         "G5": "pass"}}}
    assert scalp_stats.acceptance({**good, "stress": stressed})["failed"] == ["combined_stress_mean_r_positive",
                                                                              "stress_gates"]  # fmt: skip
    development = {"development_candidates": ["S3"], "variants": {"S3": {"acceptance": {"development_candidate": True}}}}
    robust = scalp_stats.evaluate_robustness(development, {"B0": {}, "S8": {}}, resamples=10)
    assert robust["protocol_violations"] == ["S8"] and robust["candidates"]["S3"]["robustness_pass"] is False


# ---------------------------------------------------------------------------- the host command and the worker path
def test_grid_and_plan_are_offline(capsys: pytest.CaptureFixture[str]) -> None:
    from argparse import Namespace

    from maq_api import cli
    from maq_api.research import scalp_cli

    assert cli.main(["research-scalp", "grid"]) == 0
    grid = json.loads(capsys.readouterr().out)
    assert [v["id"] for v in grid["variants"]] == [d["id"] for d in scalp_study.GRID] and "S7" in grid["blocked"]
    shas = [f"{s}={k:064x}" for k, s in enumerate(scalp_study.SCENARIOS.values(), 1)]
    assert scalp_cli.run(Namespace(action="plan", stage="robustness", dataset="f" * 64, costs=shas), None, None) == 0
    assert len(json.loads(capsys.readouterr().out)) == 90
    assert scalp_cli.run(Namespace(action="plan", stage="development", dataset="f" * 64, costs=shas[:2]), None, None) == 2


def _queue(tmp_path: Path) -> tuple[Any, str, Path, Any]:
    from argparse import Namespace

    from maq_api.db.session import Database

    store = tmp_path / "store"
    for folder in ("datasets", "costs"):
        (store / folder).mkdir(parents=True)
    dataset = thirdparty_bytes(START, n=1800, minutes=1)
    (store / "datasets" / runner.sha256(dataset)).write_bytes(dataset)
    pairs = []
    for scenario in scalp_study.SCENARIOS.values():
        raw = costs(scenario)
        (store / "costs" / runner.sha256(raw)).write_bytes(raw)
        pairs.append(f"{scenario}={runner.sha256(raw)}")
    url = f"sqlite:///{tmp_path / 'q.db'}"
    db = Database(url)
    db.upgrade()
    args = Namespace(action="submit", stage="development", dataset=runner.sha256(dataset), costs=pairs,
                     development_dataset=None, execute=False, operator=None)  # fmt: skip
    return db, url, store, args


def test_jobs_queue_run_on_the_worker_path_and_are_evaluated(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from argparse import Namespace

    from sqlalchemy import update

    from maq_api.db.models import ResearchJob
    from maq_api.research import scalp_cli

    db, url, store, args = _queue(tmp_path)
    assert scalp_cli.run(args, url, store) == 0 and json.loads(capsys.readouterr().out)["dry_run"] is True
    assert not (store / "strategies").exists()
    args.execute = True
    assert scalp_cli.run(args, url, store) == 0
    assert json.loads(capsys.readouterr().out)["queued"] == 90
    assert len(list((store / "strategies").glob("*.json"))) == 18
    assert scalp_cli.run(args, url, store) == 0  # idempotent: the same specifications, no second job
    assert json.loads(capsys.readouterr().out)["variant_files_written"] == []
    with db.session() as s:
        assert s.query(ResearchJob).count() == 90
    for _ in range(2):  # the existing broker leases and runs them (in process here; the worker uses the sandbox)
        assert broker.run_next(db, store, "engine-1", image=None, execute_now=True, out=lambda _: None) == 0
    with db.session() as s:
        done = [j for j in s.query(ResearchJob).all() if j.state == "succeeded"]
        assert len(done) == 2 and all(j.result["scalping"]["format"] == "techi-scalp-replay/1" for j in done)
        sample = dict(done[0].result)
    args.action = "evaluate"
    assert scalp_cli.run(args, url, store) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["jobs"] == {"succeeded": 2, "queued": 88}
    assert body["report"]["development_candidates"] == [] and body["recommendation"]["S7"]["decision"] == "NO-GO"
    robust = Namespace(**{**vars(args), "action": "submit", "stage": "robustness", "execute": False})
    assert scalp_cli.run(robust, url, store) == 2  # 88 development jobs have not succeeded: robustness waits
    assert "robustness waits" in capsys.readouterr().err
    with db.session() as s:  # every development job ended (stand-in results: no variant is a candidate)
        s.execute(update(ResearchJob).values(state="succeeded", result=sample, result_sha256="0" * 64))
        s.commit()
    assert scalp_cli.run(robust, url, store) == 0
    assert json.loads(capsys.readouterr().out)["variants"] == ["B0"]  # no development candidate: B0 only
    db.dispose()


def test_imported_study_evidence_is_linked_to_one_experiment_with_the_planned_trial_kinds(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    from maq_api.db.models import Operator, ResearchJob
    from maq_api.research import importer, scalp_cli
    from maq_api.services import config_versions as cv
    from maq_api.services import research_experiments as exps

    db, url, store, args = _queue(tmp_path)
    args.execute = True
    assert scalp_cli.run(args, url, store) == 0
    capsys.readouterr()
    for _ in range(2):  # B0 base, B0 spread_x1_5 (the oldest jobs first)
        assert broker.run_next(db, store, "engine-1", image=None, execute_now=True, out=lambda _: None) == 0
    evidence_store = importer.EvidenceStore(tmp_path / "evidence")
    with db.session() as s:
        for j in s.query(ResearchJob).filter(ResearchJob.state == "succeeded").all():
            document = {"result": j.result, "result_sha256": j.result_sha256}
            bundle = broker.write_evidence(dict(j.spec), document, store, "sha256:" + "a" * 64, tmp_path / "out",
                                           "synthetic")  # fmt: skip
            importer.import_bundle(s, bundle.read_bytes(), store=evidence_store, ex5_allowlist=frozenset())
        s.add(Operator(username="ops", password_hash="x", totp_enabled_at=datetime.now(UTC)))
        s.commit()
    args.action, args.execute = "register-evidence", False
    assert scalp_cli.run(args, url, store) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["experiment"] is None and [t["kind"] for t in plan["to_link"]] == ["independent_hypothesis",
                                                                                   "stress_scenario"]  # fmt: skip
    assert plan["to_link"][1]["parent"] == plan["to_link"][0]["evidence_id"]
    args.execute = True
    assert scalp_cli.run(args, url, store) == 2  # an experiment is written in an operator's name
    assert "--operator" in capsys.readouterr().err
    args.operator = "ops"
    assert scalp_cli.run(args, url, store) == 0
    linked = json.loads(capsys.readouterr().out)
    assert linked["linked"] == 2 and linked["experiment"]
    assert scalp_cli.run(args, url, store) == 0  # idempotent: nothing new, no new version
    again = json.loads(capsys.readouterr().out)
    assert again["to_link"] == [] and again["already_linked"] == 2 and "linked" not in again
    with db.session() as s:
        assert exps.stress_scenarios(s) == {plan["to_link"][1]["evidence_id"]}
        (doc,) = cv.documents(s, exps.KIND)
        assert doc["latest_version"] == 1
    db.dispose()


def test_linkable_waits_for_every_parent() -> None:
    from maq_api.research import scalp_cli

    rec = lambda v, s, st, e: {"evidence_id": e * 64, "variant": v, "scenario": s, "stage": st}  # noqa: E731
    trials, pending = scalp_cli.linkable([rec("S3", "base", "development", "a")])
    assert trials == [] and pending == ["S3 base development"]  # B0's base first
    trials, pending = scalp_cli.linkable([rec("B0", "base", "development", "b"), rec("S3", "spread_x2", "development", "c"),
                                          rec("S3", "base", "robustness", "d")])  # fmt: skip
    assert [t["kind"] for t in trials] == ["independent_hypothesis"]
    assert pending == ["S3 base robustness", "S3 spread_x2 development"]


# ---------------------------------------------------------------------------- review fixes: stress, look-ahead, variants
def test_a_cost_scenario_reprices_the_same_trades() -> None:
    base = result("B0")
    def path(r: dict[str, Any]) -> list[tuple[Any, ...]]:
        return [(t["entry_time"], t["side"], t["exit_time"], t["exit_reason"], t["volume"], t["stop"], t["target"])
                for t in r["trade_list"]]  # fmt: skip
    for scenario in scalp_study.STRESS:
        stressed = result("B0", scenario)
        assert path(stressed) == path(base) and stressed["skipped"] == base["skipped"]
        assert stressed["net"] < base["net"]
        r_base = [t["money_r"] for t in base["scalping"]["trades"]]
        r_stress = [t["money_r"] for t in stressed["scalping"]["trades"]]
        assert all(b >= s for b, s in zip(r_base, r_stress, strict=True)) and r_base != r_stress
    slip = result("B0", "slippage_x2")
    for b, s in zip(base["trade_list"], slip["trade_list"], strict=True):
        assert s["entry_price"] - b["entry_price"] == pytest.approx(0.10 if b["side"] == "buy" else -0.10)
        assert s["commission"] == pytest.approx(b["commission"])
    wide = result("B0", "spread_x2")
    model = runner.load_costing(costs()).costs.spread_model
    for b, s in zip(base["trade_list"], wide["trade_list"], strict=True):
        fill = datetime.fromisoformat(b["entry_time"].replace("Z", "+00:00"))
        extra = model.at(fill)[0] if b["side"] == "buy" else 0.0  # type: ignore[union-attr]
        assert s["entry_price"] - b["entry_price"] == pytest.approx(extra)


_LONG: list[engine.Bar] = []


def _long_bars() -> list[engine.Bar]:
    if not _LONG:
        raw = thirdparty_bytes(datetime(2019, 1, 7, tzinfo=UTC), n=33000, minutes=1)
        _LONG.extend(runner.third_party_bars(mt5_export.parse(raw, formats=(mt5_export.FORMAT_THIRD_PARTY,))))
    return _LONG


def _path_run(bars: list[engine.Bar], variant: str) -> scalp_replay.Replay:
    window = jobs.parse_spec(job(variant)["job"]).window  # type: ignore[union-attr]
    used = [b for b in bars if b.time + timedelta(minutes=1) <= window.end]
    start = next(k for k, b in enumerate(used) if b.time >= window.start)
    costing = runner.load_costing(costs())
    replay = scalp_replay.Replay(scalp_study.VARIANTS[variant], used, backtest.aggregate_m1(used, "M5")[0],
                                 backtest.aggregate_m1(used, "H1")[0], start, window,
                                 scalp_replay.base_costs(costing.v2), costing.v2.contract())  # type: ignore[arg-type,union-attr]
    replay.run()
    return replay


@pytest.mark.parametrize("variant", ["B0", "S2-m5-0.75", "S3", "S4-0.1", "S5-5", "S6-0.3", "S8", "S9-h1-off"])
def test_no_look_ahead_changing_every_bar_after_a_cut_changes_nothing_before_it(variant: str) -> None:
    bars = _bars() if variant != "S9-h1-off" else _long_bars()  # S9 needs its 20-day ATR(M5) history
    cut = next(k for k, b in enumerate(bars) if b.time >= datetime(2019, 2, 6, 18, tzinfo=UTC))  # inside the window
    rng = random.Random(11)
    changed = bars[:cut] + [engine.Bar(b.time, b.open + 7, b.high + 7 + rng.random(), b.low + 7 - rng.random(),
                                       b.close + 7, 0.0) for b in bars[cut:]]  # fmt: skip
    one, two = _path_run(bars, variant), _path_run(changed, variant)
    t_cut = bars[cut].time

    def before(r: scalp_replay.Replay) -> tuple[list[Any], list[Any]]:
        decisions = [d for d in r.decisions if d[0] < t_cut]
        closed = [(c.position.fill_time, c.position.side, c.exit_time, c.reason, c.exit_price, c.net)
                  for c in r.book.closed if c.exit_index < cut - 1]  # fmt: skip
        return decisions, closed

    assert before(one) == before(two) and before(one)[0]
    assert one.decisions != two.decisions or one.book.closed != two.book.closed  # the cut did change the rest


def test_the_s3_fractal_is_the_newest_confirmed_swing() -> None:
    at = datetime(2019, 2, 5, 14, tzinfo=UTC)
    lows = [5, 4, 3, 4, 5, 6, 2.5, 6, 7, 8]  # a confirmed low at index 6 (two higher bars on each side), then 2 more
    bars = [engine.Bar(at + timedelta(minutes=k), 10, 12, lo, 11, 0.0) for k, lo in enumerate(lows)]
    assert scalp_replay._fractal(bars, "BUY", 5) == 2.5
    assert scalp_replay._fractal(bars[:8], "BUY", 5) == 3  # index 6 is not confirmed yet: the older swing
    highs = [5, 6, 9, 6, 5, 4, 3]
    bars = [engine.Bar(at + timedelta(minutes=k), 4, h, 1, 2, 0.0) for k, h in enumerate(highs)]
    assert scalp_replay._fractal(bars, "SELL", 5) == 9
    flat = [engine.Bar(at + timedelta(minutes=k), 1, 2, 0, 1, 0.0) for k in range(9)]
    assert scalp_replay._fractal(flat, "BUY", 5) is None  # equal lows are no swing (strict)
    # the S3 stop: close + spread - (swing - one spread) bounded by [1, 4] x ATR(M1), floor five spreads
    cfg, cost = ScalpingConfig(), risk.costs_in_price(ScalpingConfig(), 100.0)
    m1 = [engine.Bar(at + timedelta(minutes=k), 100, 100.5, 99.5, 100, 0.0) for k in range(10)]
    m1[6] = engine.Bar(m1[6].time, 100, 100.5, 98.0, 100, 0.0)
    c = Candidate("x", "pullback", "BUY", 1.5, 3.0, 1.0, m1[-1].time)  # type: ignore[arg-type]
    book = scalp_replay.Book(balance=10_000.0, peak=10_000.0)
    ((out, _),) = scalp_replay.transform(scalp_study.VARIANTS["S3"], [c], m1, m1, 0.1, cost, cfg, {}, book)
    assert out.stop_distance == pytest.approx(100 + 0.1 - (98.0 - 0.1))


def test_the_s5_retest_limit_sits_at_the_broken_level_and_fills_through_it() -> None:
    at = datetime(2019, 2, 5, 14, tzinfo=UTC)
    m1 = [engine.Bar(at + timedelta(minutes=k), 100, 101, 99, 100, 0.0) for k in range(21)]
    m1.append(engine.Bar(at + timedelta(minutes=21), 100.5, 102.2, 100.4, 102.0, 0.0))  # closes above the 20-bar high
    c = Candidate("x", "breakout", "BUY", 1.5, 3.0, 1.0, m1[-1].time)  # type: ignore[arg-type]
    p = Candidate("y", "pullback", "BUY", 1.5, 3.0, 1.0, m1[-1].time)  # type: ignore[arg-type]
    book = scalp_replay.Book(balance=10_000.0, peak=10_000.0)
    cfg, cost = ScalpingConfig(), risk.costs_in_price(ScalpingConfig(), 100.0)
    out = scalp_replay.transform(scalp_study.VARIANTS["S5-3"], [c, p], m1, m1, 0.2, cost, cfg, {}, book)
    assert [(x.strategy, limit) for x, limit in out] == [("breakout", 101), ("pullback", None)]
    # a BUY limit at 101 fills only when the ask trades through it by one spread: bid low + 0.2 <= 101 - 0.2
    r = _replay()
    order = scalp_replay.Order(c, 101.0, at + timedelta(minutes=30), {"signal_index": 0, "signal_bar": at})
    r.orders.append(order)
    spread = r.spread(at + timedelta(minutes=22))
    near = engine.Bar(at + timedelta(minutes=22), 101.5, 101.6, 101.0 - 2 * spread + 0.01, 101.4, 0.0)
    r.bars = [near]
    r.run()
    assert r.book.closed == [] and r.book.open == [] and r.orders == [order]


def test_the_s9_percentile_is_the_rank_among_the_last_20_days_of_atr_m5() -> None:
    at = datetime(2019, 1, 1, tzinfo=UTC)
    widths = [1.0 + (k % 10) * 0.1 for k in range(21 * 288)]
    m5 = []
    for k, w in enumerate(widths):  # constant range bars: ATR(14) of M5 = the bar range (no gaps between closes)
        m5.append(engine.Bar(at + timedelta(minutes=5 * k), 100, 100 + w / 2, 100 - w / 2, 100, 0.0))
    regime = scalp_replay.Regime(m5, [], days=20)
    now = m5[-1].time + timedelta(minutes=5)
    regime.advance(now)
    current = regime.queue[-1][1]
    inside = [v for t, v in regime.queue]
    assert all(t >= now - timedelta(days=20) for t, _ in regime.queue)
    assert regime.atr_percentile(now) == pytest.approx(sum(1 for v in inside if v < current) / len(inside))
    early = scalp_replay.Regime(m5, [], days=20)
    early.advance(m5[100].time)
    assert early.atr_percentile(m5[100].time) is None  # less than 20 days of history: no percentile


def test_stress_runs_need_every_development_gate_and_sensitivity_lines_are_reported() -> None:
    good = {"scenario_problems": [], "holm_p": 0.001,
            "base": {"trades": 150, "gates": dict.fromkeys(("G1", "G2", "G3", "G5"), "pass")},
            "stress": {s: {"mean_r": 0.05, "gates": dict.fromkeys(("G1", "G2", "G3", "G5"), "pass")}
                       for s in scalp_study.STRESS},
            "delta_vs_b0": {"available": True, "estimate": 0.12, "ci_low": 0.01}}  # fmt: skip
    assert scalp_stats.acceptance(good)["development_candidate"]
    no_g2 = {**good["stress"], "spread_x2": {"mean_r": 0.05, "gates": {"G1": "pass", "G2": "fail", "G3": "pass",
                                                                       "G5": "pass"}}}  # fmt: skip
    assert scalp_stats.acceptance({**good, "stress": no_g2})["failed"] == ["stress_gates"]
    results = {v: {s: result(v, s) for s in scalp_study.SCENARIOS.values()} for v in ("B0", "S9-h1-off")}
    report = scalp_stats.evaluate("development", results, resamples=100)
    sens = report["variants"]["S9-h1-off"]["sensitivity"]
    assert set(sens) == {"reliable_only", "s9_eligible_sessions"}
    assert sens["reliable_only"]["trades"] <= report["variants"]["S9-h1-off"]["base"]["trades"]
    assert any("P4 broker schedule" in x for x in report["limitations"])
    assert any("engine identity" in x for x in report["limitations"])


def test_combined_stress_must_be_exactly_the_preregistered_definition() -> None:
    """Re-review 2026-12-21: combined_stress = spread x2 AND slippage x2, commission unchanged; anything harsher or
    milder is not the preregistered scenario."""
    from maq_api.research import scalp_stats

    def run(sid: str, spread: float, slip: float, com: float) -> dict[str, Any]:
        return {"strategy_version": "v", "dataset": "d", "window": "w", "costs": {"cost_profile": "cp"},
                "scalping": {"execution": {"spread_multiplier": spread, "slippage": slip, "commission_per_lot": com}}}

    good = {"base": run("base", 1, 0.10, 7.0), "spread_x1_5": run("x", 1.5, 0.10, 7.0),
            "spread_x2": run("x", 2.0, 0.10, 7.0), "slippage_x2": run("x", 1, 0.20, 7.0),
            "combined_stress": run("x", 2.0, 0.20, 7.0)}
    assert scalp_stats.scenario_problems(good) == []
    for bad in (run("x", 3.0, 0.20, 7.0), run("x", 2.0, 0.30, 7.0), run("x", 2.0, 0.20, 8.4)):
        assert any("combined_stress" in p for p in scalp_stats.scenario_problems({**good, "combined_stress": bad}))
