"""AD-05 FS-1 market factor discovery (``research_engine.factors``): SYNTHETIC bars only (never market data).

A planted effect is detected, a random walk gives no study-wide discovery, the frozen classification rules hold, and
the sandbox path (a screening job with ``purpose: factor_study``) refuses anything but D data of an MT5 export under
the frozen catalog identity."""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maq_api.research import jobs
from research_engine import engine, factors, runner, screening
from research_engine.runner import RunError

from .test_research_engine_external import costs_v2
from .ws_c_synthetic import mt5_bytes, schedule_times

PROTOCOL = {**factors.PROTOCOL_DEFAULTS, "bootstrap": {**factors.PROTOCOL_DEFAULTS["bootstrap"], "draws": 400}}
ZERO = {"base": factors.CostModel(lambda b: 0.0, 0.0, 0.0), "combined_stress": factors.CostModel(lambda b: 0.0, 0.0, 0.0)}


def h1_bars(n: int, *, seed: int = 1, shock_every: int = 0, start: datetime = datetime(2024, 1, 2, tzinfo=UTC)
            ) -> list[engine.Bar]:  # fmt: skip
    """SYNTHETIC H1 bid bars, weekdays only; optional planted shock (+6) every ``shock_every`` bars followed by a
    reversal of -1.2 per bar over the next four bars."""
    rng = random.Random(seed)
    bars, t, price, k = [], start, 2000.0, 0
    reversal = 0
    while len(bars) < n:
        if t.weekday() < 5:
            o = price
            step = rng.gauss(0.0, 1.0)
            if shock_every and k % shock_every == shock_every - 1:
                step, reversal = 6.0, 4
            elif reversal:
                step, reversal = step - 1.2, reversal - 1
            c = o + step
            bars.append(engine.Bar(t, round(o, 2), round(max(o, c) + abs(rng.gauss(0, 0.3)), 2),
                                   round(min(o, c) - abs(rng.gauss(0, 0.3)), 2), round(c, 2), 0.2))  # fmt: skip
            price, k = c, k + 1
        t += timedelta(hours=1)
    return bars


def export(times: list[datetime], seed: int = 7) -> bytes:
    """``ws_c_synthetic.mt5_bytes`` with the full symbol specification (the costs/2 contract is checked against it)."""
    raw = mt5_bytes(times, seed=seed).decode()
    return raw.replace("# tick_value=1\n", "# tick_value=1\n# volume_min=0.01\n# volume_step=0.01\n").encode()


def run_study(bars: list[engine.Bar]) -> dict[str, Any]:
    return factors.study(bars, window_start=bars[1100].time, window_end=bars[-1].time, cost=ZERO, protocol=PROTOCOL)


def test_a_planted_shock_reversion_is_detected_and_the_study_is_deterministic() -> None:
    bars = h1_bars(9000, shock_every=40)
    first, again = run_study(bars), run_study(bars)
    assert first == again
    row = next(r for r in first["rows"] if r["factor"] == "F07_shock_reversion" and r["h"] == 4)
    assert row["n_events"] >= 60 and row["edge"] > 1.0 and row["p"] < 0.01 and row["folds_positive"] == 4
    assert row["short"]["n"] >= 60 and row["short"]["n"] > 5 * row["long"]["n"]  # planted shocks are up: fade = short
    assert len(first["rows"]) == len(factors.FACTORS) * len(factors.HORIZONS) == 36


def test_a_random_walk_gives_no_study_wide_discovery() -> None:
    spans = {"a": run_study(h1_bars(4000, seed=11))["rows"], "b": run_study(h1_bars(4000, seed=12))["rows"]}
    out = factors.classify(spans, PROTOCOL)
    assert out["rows_tested"] == 72
    assert all(f["class"] != "PROMISING_EXPLORATORY" for f in out["factors"].values())
    assert sum(f["bh_discoveries"] for f in out["factors"].values()) == 0


def test_benjamini_hochberg_and_the_frozen_classes() -> None:
    assert factors.benjamini_hochberg([0.001, 0.02, 0.03, 0.5], 0.10) == [True, True, True, False]
    assert factors.benjamini_hochberg([0.2, 0.5], 0.10) == [False, False]
    good = {"factor": "F02_x", "h": 4, "p": 0.0001, "edge": 0.2, "edge_ci_low": 0.05, "net_combined_stress": 0.1,
            "folds_positive": 4, "n_eff": 300}  # fmt: skip
    fillers = [{"factor": "F12_y", "h": h, "p": 0.9, "edge": -0.1, "edge_ci_low": -0.3, "net_combined_stress": -0.2,
                "folds_positive": 1, "n_eff": 300} for h in (1, 4, 8)]  # fmt: skip
    both = factors.classify({"d1": [dict(good), *[dict(x) for x in fillers]],
                             "d2": [dict(good), *[dict(x) for x in fillers]]}, PROTOCOL)  # fmt: skip
    assert both["factors"]["F02_x"]["class"] == "PROMISING_EXPLORATORY"
    assert both["factors"]["F12_y"]["class"] == "REJECTED"
    one = factors.classify({"d1": [dict(good), *[dict(x) for x in fillers]],
                            "d2": [{**good, "p": 0.04, "edge_ci_low": -0.01}, *[dict(x) for x in fillers]]}, PROTOCOL)  # fmt: skip
    assert one["factors"]["F02_x"]["class"] == "WEAK"  # promising in one span only
    thin = factors.classify({"d1": [{**fillers[0], "n_eff": 20}]}, PROTOCOL)
    assert thin["factors"]["F12_y"]["class"] == "INCONCLUSIVE"
    missing = factors.classify({"d1": [dict(good)], "d2": [dict(x) for x in fillers]}, PROTOCOL)
    assert missing["factors"]["F02_x"]["class"] == "WEAK"  # a span without the row is never "both spans"


def test_costs_lower_the_net_and_never_the_edge() -> None:
    bars = h1_bars(3000, seed=3)
    costly = {"base": factors.CostModel(lambda b: 0.3, 0.05, 0.07),
              "combined_stress": factors.CostModel(lambda b: 0.6, 0.1, 0.07)}  # fmt: skip
    a = factors.study(bars, window_start=bars[1100].time, window_end=bars[-1].time, cost=ZERO, protocol=PROTOCOL)
    b = factors.study(bars, window_start=bars[1100].time, window_end=bars[-1].time, cost=costly, protocol=PROTOCOL)
    for ra, rb in zip(a["rows"], b["rows"], strict=True):
        assert ra["edge"] == rb["edge"] and ra["gross"] == rb["gross"]
        if rb["n_events"]:
            assert rb["net_combined_stress"] < rb["net_base"] < ra["net_base"] + 1e-9


# ---------------------------------------------------------------------------- the sandbox path
START = datetime(2024, 6, 3, 0, 0, tzinfo=UTC)  # inside the D span xauusd-factory-is


def batch(**over: Any) -> bytes:
    body = {"format": factors.BATCH_FORMAT, "protocol": PROTOCOL, "catalog_sha256": factors.catalog_sha256(), **over}
    return json.dumps(body, sort_keys=True).encode()


def job_for(data: bytes, b: bytes, base: bytes, stress: bytes, start: datetime, end: datetime) -> dict[str, Any]:
    return {"format": "techi-research-job/1", "kind": "screen", "batch": runner.sha256(b),
            "dataset": runner.sha256(data), "costs": {"base": runner.sha256(base), "combined_stress": runner.sha256(stress)},
            "window": {"start": start.isoformat(), "end": end.isoformat()}, "purpose": "factor_study", "seed": 1,
            "limits": {"max_specs": 1, "max_seconds": 600}}  # fmt: skip


def test_a_factor_study_job_runs_in_the_screening_sandbox_on_d_data() -> None:
    times = schedule_times(START, 30000)  # ~ 21 weeks of M5 bars
    data = export(times)
    base, stress = costs_v2("base"), costs_v2("combined_stress")
    b = batch()
    job = job_for(data, b, base, stress, times[13000], times[-1])
    result = screening.run_screen(job, b, data, {"base": base, "combined_stress": stress})
    fs = result["factor_study"]
    assert result["format"] == screening.RESULT_FORMAT and result["purpose"] == "factor_study"
    assert result["job_sha256"] == jobs.spec_sha256(jobs.parse_spec(job))
    assert fs["catalog_sha256"] == factors.catalog_sha256() and fs["span"]["span_class"] == "D"
    assert len(fs["rows"]) == 36 and fs["h1_bars"] > 500
    assert all(r["net_combined_stress"] is None or r["net_combined_stress"] <= r["gross"] for r in fs["rows"])


def test_a_changed_catalog_or_a_non_d_window_is_refused() -> None:
    times = schedule_times(START, 30000)
    data = export(times)
    base, stress = costs_v2("base"), costs_v2("combined_stress")
    stale = batch(catalog_sha256="0" * 64)
    with pytest.raises(RunError) as changed:
        screening.run_screen(job_for(data, stale, base, stress, times[13000], times[-1]), stale, data,
                             {"base": base, "combined_stress": stress})  # fmt: skip
    assert changed.value.code == "catalog_changed"
    late = [START.replace(year=2025, month=10, day=6) + (t - START) for t in times]  # the C span (factory OOS)
    late_data = export(late)
    b = batch()
    with pytest.raises(RunError):
        screening.run_screen(job_for(late_data, b, base, stress, late[13000], late[-1]), b, late_data,
                             {"base": base, "combined_stress": stress})  # fmt: skip
