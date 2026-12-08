"""v03.4.4 dedicated market-only Strategy Research (R-1..R-6), SYNTHETIC data with independently known
values and MOCKED AI answers only (no real AI call, no backtest, no hold-out).

Covers: in-sample/out-of-sample/hold-out boundaries, forward-window leakage, legacy statistics and
out-of-sample trial leakage, account-data isolation, the complete provider request, DST session
boundaries, canonical numbers, deterministic hashes, duplicate rejection, the attested chain, DSR
accounting, the context byte limit, generator compatibility and the read-only API."""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import math
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from maq_api.db.models import FactoryGenerationRun, FactoryTrial
from maq_api.db.session import Database
from maq_api.factory import campaign as campaigns
from maq_api.factory import evidence, generator, mt5_export, research
from maq_api.factory import indicators as ind
from maq_api.factory import market_research as mr
from maq_api.factory.spec import load

from .test_factory_chain_attestation import ARTIFACT, _seed, attest, legacy_row
from .test_factory_generator import FakeModel, answer, proposal, run
from .test_factory_trial_record import RULE, SERVER, raw, ready_version, record, trial_file
from .test_migrations_roundtrip import POSTGRES_URL, postgres_guard, reset_postgres

REPO = Path(__file__).resolve().parents[3]
PROGRAM = "SF-XAU-M5-MOM-001"
SPEC = load(
    yaml.safe_load((REPO / "config" / "strategies" / "SF-XAU-M5-MOM-001.v0.3.1.yaml").read_text())
)
OFFSET = timedelta(hours=2)  # the synthetic server clock (rule fixed_+02)
OOS_ONLY_KEYS = (
    "out_of_sample",
    "G1_expectancy",
    "G2_benchmark",
    "benchmark",
    "trial_count",
    "dsr",
)


# --------------------------------------------------------------------------- synthetic inputs
def export_from(
    closes: list[float], times_utc: list[datetime], *, half_range: float = 0.5
) -> bytes:
    """A TechiFactoryExport file with the given closes at the given UTC bar times (open = previous
    close, high/low = close +/- half_range, so the true range is 2 x half_range when moves are small)."""
    opens = [closes[0], *closes[:-1]]
    highs = [max(o, c) + half_range for o, c in zip(opens, closes, strict=True)]
    lows = [min(o, c) - half_range for o, c in zip(opens, closes, strict=True)]
    e20, e50, r14 = ind.ema(closes, 20), ind.ema(closes, 50), ind.rsi(closes, 14)
    a14 = ind.atr(highs, lows, closes, 14)
    lines = ["# format=techi-mt5-export/1", "# company=Test Broker", f"# server={SERVER}", "# account_kind=demo",
             "# symbol=XAUUSD", "# timeframe=PERIOD_M5", "# digits=2", "# point=0.01", "# contract_size=100",
             "# tick_size=0.01", "# tick_value=1", "# volume_min=0.01", "# volume_step=0.01",
             "# currency_profit=USD", "# swap_mode=1", "# swap_long=-45.5", "# swap_short=12.25",
             "# swap_rollover3days=3", f"# server_minus_gmt_seconds_at_export={int(OFFSET.total_seconds())}",
             "# time_basis=broker_server_time", "# timezone_status=TIMEZONE_UNVERIFIED",
             "# requested_from=2024.01.01 00:00:00", "# requested_to=2024.02.01 00:00:00", "# terminal_build=4755",
             "# exporter=TechiFactoryExport 1.00", ",".join(mt5_export.COLUMNS)]  # fmt: skip

    def f(v: float | None) -> str:
        return "" if v is None else f"{v:.8f}"

    for i, t in enumerate(times_utc):
        server = (t + OFFSET).strftime("%Y.%m.%d %H:%M:%S")
        lines.append(f"{server},{opens[i]:.2f},{highs[i]:.2f},{lows[i]:.2f},{closes[i]:.2f},10,20,0,"
                     f"{f(e20[i])},{f(e50[i])},{f(r14[i])},{f(a14[i])}")  # fmt: skip
    return ("\n".join(lines) + "\n").encode()


def linear(n: int, *, step: float = 0.1, start: datetime = datetime(2024, 1, 8, tzinfo=UTC),
           drop: tuple[int, ...] = ()) -> tuple[list[float], list[datetime]]:  # fmt: skip
    """close_i = 3000 + step * i at continuous 5-minute bars; ``drop`` removes bars (a market closure)."""
    keep = [i for i in range(n) if i not in drop]
    return [round(3000 + step * i, 2) for i in keep], [
        start + timedelta(minutes=5 * i) for i in keep
    ]


def flat_profile(base: float = 0.20, stress: float = 0.30) -> dict[str, Any]:
    hours = {str(h): {"p50": base, "p95": stress} for h in range(24)}
    return {"row": 22, "row_hash": "a" * 64,
            "result": {"profile_sha256": "b" * 64, "profile": {
                "hours": hours, "break": {"close_minute": 1440, "open_minute": 0},
                "windows": {"pre_break": {"window_minutes": 0, "p95": 0.0}, "post_open": {"window_minutes": 0, "p95": 0.0}}}}}  # fmt: skip


def lesson_trial(
    dataset: str, is_end: int, *, oos_net: float = 1234.5, row: int = 53
) -> dict[str, Any]:
    """A recorded trial (gather's shape) whose in-sample block is known and whose out-of-sample block
    holds a marker value that must never reach the snapshot."""
    runs = []
    for sc in ("profile_base", "profile_stress", "flat_0.25"):
        for slip in (0.0, 0.1, 0.3):
            runs.append({"scenario": sc, "slippage": slip, "gate": slip > 0, "verdict": "FAIL", "dsr": 0.0123,
                         "gates": {"G1_expectancy": False}, "benchmark": {"p95": 999.0}, "digest": "d" * 64,
                         "in_sample": {"net": -100.0 - slip * 100, "trades": 200, "days": 50, "expectancy": -0.5,
                                       "win_rate": 0.4, "max_drawdown": 0.05, "profit_factor": 0.9,
                                       "reasons": {"stop": 120, "target": 60, "time": 20},
                                       "series": {"costs": {"spread": 40.0, "slippage": 40.0, "commission": 0.0,
                                                            "swap": -5.0}}},
                         "out_of_sample": {"net": oos_net, "trades": 777, "daily_sharpe": 0.4242}})  # fmt: skip
    return {"row": row, "row_hash": "c" * 64, "version_id": "e" * 64, "strategy_id": f"{PROGRAM}-C01-06",
            "family": "pullback", "spec": {"indicators": {"ema20": {}, "atr14": {}}, "entries": [{"side": "buy"}],
                                           "exits": {"stop_loss_atr": 1.5}},
            "settings": {"trial_sha256": "f" * 64},
            "result": {"dataset": dataset, "split": {"is_end": is_end}, "verdict": "FAIL", "runs": runs}}  # fmt: skip


def build(
    data: bytes, trials: list[dict[str, Any]] | None = None, profile: dict[str, Any] | None = None
) -> dict[str, Any]:
    export = mt5_export.parse(data)
    return mr.build(export, RULE, server=SERVER, template_version_id="9" * 64, spec=SPEC,
                    profile_row=profile or flat_profile(), broker_costs_row=None, trials=trials or [])  # fmt: skip


def walk_keys(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [*value, *(k for v in value.values() for k in walk_keys(v))]
    if isinstance(value, list):
        return [k for v in value for k in walk_keys(v)]
    return []


# --------------------------------------------------------------------------- R-1: the module
def test_session_buckets_follow_the_local_trading_hours_through_dst() -> None:
    at = lambda *a: mr.session_bucket(datetime(*a, tzinfo=UTC))  # noqa: E731
    # winter (GMT / EST): London 08-17 UTC, New York 13-22 UTC, Tokyo 00-09 UTC
    assert at(2024, 1, 15, 8, 0) == "asia_london" and at(2024, 1, 15, 9, 0) == "london"
    assert at(2024, 1, 15, 12, 55) == "london" and at(2024, 1, 15, 13, 0) == "london_new_york"
    assert at(2024, 1, 15, 17, 0) == "new_york" and at(2024, 1, 15, 22, 0) == "off_hours"
    # summer (BST / EDT): London 07-16 UTC, New York 12-21 UTC
    assert at(2024, 7, 15, 7, 0) == "asia_london" and at(2024, 7, 15, 12, 0) == "london_new_york"
    assert at(2024, 7, 15, 16, 0) == "new_york" and at(2024, 7, 15, 21, 0) == "off_hours"
    # between the US (2024-03-10) and the EU (2024-03-31) switch: New York on EDT, London still on GMT
    assert at(2024, 3, 8, 12, 0) == "london" and at(2024, 3, 11, 12, 0) == "london_new_york"
    assert at(2024, 3, 11, 7, 0) == "asia"  # London opens at 08:00 UTC until 2024-03-31
    assert at(2024, 4, 2, 7, 0) == "asia_london"
    # the switch instants themselves: EU 2024-10-27 01:00 UTC, US 2024-11-03 06:00 UTC
    assert mr._eu_summer(datetime(2024, 10, 27, 0, 59, tzinfo=UTC)) and not mr._eu_summer(
        datetime(2024, 10, 27, 1, 0, tzinfo=UTC)
    )
    assert mr._us_summer(datetime(2024, 11, 3, 5, 59, tzinfo=UTC)) and not mr._us_summer(
        datetime(2024, 11, 3, 6, 0, tzinfo=UTC)
    )
    assert at(2024, 1, 13, 12, 0) == "off_hours"  # Saturday


def test_dst_boundaries_once_per_year_equal_the_per_call_computation() -> None:
    """AQ #30: the per-year memoized boundaries give exactly the per-call result of the former implementation at every
    hour of 2018-2027 and around every transition (one second / minute either side of each switch instant)."""
    from datetime import timezone

    from maq_api.factory.timezone import _last_sunday, _nth_sunday

    def eu_reference(utc: datetime) -> bool:  # the former per-call implementation, verbatim
        start, end = _last_sunday(utc.year, 3), _last_sunday(utc.year, 10)
        lo = datetime(start.year, start.month, start.day, 1, tzinfo=UTC)
        hi = datetime(end.year, end.month, end.day, 1, tzinfo=UTC)
        return lo <= utc < hi

    def us_reference(utc: datetime) -> bool:
        start, end = _nth_sunday(utc.year, 3, 2), _nth_sunday(utc.year, 11, 1)
        lo = datetime(start.year, start.month, start.day, 7, tzinfo=UTC)
        hi = datetime(end.year, end.month, end.day, 6, tzinfo=UTC)
        return lo <= utc < hi

    def bucket_reference(utc: datetime) -> str:
        def within(local: datetime, a: int, b: int) -> bool:
            return local.weekday() < 5 and a <= local.hour < b

        tokyo = within(utc + timedelta(hours=9), 9, 18)
        london = within(utc + timedelta(hours=1 if eu_reference(utc) else 0), 8, 17)
        new_york = within(utc - timedelta(hours=4 if us_reference(utc) else 5), 8, 17)
        return ("london_new_york" if london and new_york else "asia_london" if tokyo and london else "london"
                if london else "new_york" if new_york else "asia" if tokyo else "off_hours")  # fmt: skip

    instants = []
    t, end = datetime(2018, 1, 1, tzinfo=UTC), datetime(2028, 1, 1, tzinfo=UTC)
    while t < end:
        instants.append(t)
        t += timedelta(hours=1)
    for year in range(2018, 2028):
        for lo, hi in (mr._eu_summer_bounds(year), mr._us_summer_bounds(year)):
            for edge in (lo, hi):
                instants += [edge + timedelta(seconds=s) for s in (-60, -1, 0, 1, 60)]
    assert len(instants) > 87_000
    flips = 0
    for utc in instants:
        assert mr._eu_summer(utc) is eu_reference(utc), utc
        assert mr._us_summer(utc) is us_reference(utc), utc
        assert mr.session_bucket(utc) == bucket_reference(utc), utc
        flips += mr._eu_summer(utc) != mr._eu_summer(utc - timedelta(hours=1))
    assert flips >= 2 * 10  # both EU transitions of every year were crossed
    # an offset-aware instant outside UTC compares as the same instant (the year is still read from the value)
    plus2 = datetime(2024, 10, 27, 0, 59, tzinfo=UTC).astimezone(timezone(timedelta(hours=2)))
    assert mr._eu_summer(plus2) is eu_reference(plus2)
    assert mr._eu_summer_bounds.cache_info().currsize <= 256


def test_horizon_statistics_match_independent_values_and_never_cross_a_closure() -> None:
    n = 1000
    closes, times = linear(n)
    snap = build(export_from(closes, times))
    is_end = mr.split(n).is_end  # 600
    assert (
        snap["source"]["is_bars"] == is_end
        and snap["source"]["oos_from_utc"] == times[is_end].isoformat()
    )
    by = snap["sections"]["horizons"]["by_horizon"]
    for minutes in mr.HORIZONS_MINUTES:
        k = minutes // 5
        h = by[f"{minutes}m"]
        assert (
            h["samples"] == is_end - k - mr.WARMUP_BARS
        )  # starts 200 .. is_end-k-1: never past the boundary
        assert (
            h["up_share"] == 1.0
            and h["abs_move_usd_quantiles_p25_p50_p75_p90"] == [round(0.1 * k, 4)] * 4
        )
        # true range = high - low = (close + 0.5) - (previous close - 0.5) = 1.1: ATR14 = 1.1
        assert h["abs_move_atr_quantiles_p50_p90"] == [round(0.1 * k / 1.1, 4)] * 2
        # round trip = 0.20 spread + 2 x 0.10 slippage = 0.40: only moves of k > 4 bars exceed it
        assert h["share_abs_move_above_round_trip"] == (1.0 if 0.1 * k > 0.4 + 1e-9 else 0.0)
        assert h["independent_blocks"] == math.ceil((is_end - k - mr.WARMUP_BARS) / k)
    # a 15-minute closure inside the window removes exactly the k windows spanning it
    closes2, times2 = linear(n + 3, drop=(400, 401, 402))
    by2 = build(export_from(closes2, times2))["sections"]["horizons"]["by_horizon"]
    is_end2 = mr.split(n).is_end
    for minutes in mr.HORIZONS_MINUTES:
        k = minutes // 5
        assert by2[f"{minutes}m"]["samples"] == (is_end2 - k - mr.WARMUP_BARS) - k


def test_cost_efficiency_uses_the_engine_conventions_without_double_counting() -> None:
    closes, times = linear(1000)
    cost = build(export_from(closes, times))["sections"]["cost_efficiency"]
    rt = cost["round_trip_usd_per_oz_median"]
    # spread once + slippage on entry and on the (non-target) exit; commission 0 (standard account)
    assert rt["profile_base_s0.10"] == 0.4 and rt["profile_stress_s0.10"] == 0.5
    assert (
        rt["flat_0.25_s0.10"] == 0.45
        and rt["flat_0.25_s0.30"] == 0.85
        and rt["profile_base_s0.30"] == 0.8
    )
    assert cost["round_trip_atr_median"]["profile_base_s0.10"] == round(0.4 / 1.1, 4)  # ATR14 = 1.1
    assert cost["target_exit_saving_usd_per_oz"] == 0.1 and cost["label"] == "modeled"
    assert "price units = USD per ounce" in cost["conventions"]["units"]
    with_commission = mr._Costs(flat_profile()["result"], [s for s in SPEC.costs.execution_spread.scenarios
                                                          if s.name == "profile_base"], RULE, 7.0, 100.0)  # fmt: skip
    assert with_commission.round_trip("profile_base", 0.1, times[0]) == pytest.approx(
        0.20 + 0.2 + 0.07
    )
    assert with_commission.round_trip(
        "profile_base", 0.1, times[0], target_exit=True
    ) == pytest.approx(0.20 + 0.1 + 0.07)


def test_nothing_after_the_in_sample_boundary_changes_the_snapshot() -> None:
    """Prices of out-of-sample and hold-out bars, and every out-of-sample trial number, are invisible."""
    n = 1000
    closes, times = linear(n)
    is_end = mr.split(n).is_end
    a = build(export_from(closes, times))
    wild = [
        c if i < is_end else c * 1.7 + (50 if i % 7 == 0 else -30) for i, c in enumerate(closes)
    ]
    b = build(export_from(wild, times))
    # forward windows, rolling statistics and days stop at is_end: only the file identity differs
    assert a["sections"] == b["sections"] and a["limitations"] == b["limitations"]
    assert {k: v for k, v in a["source"].items() if k != "dataset_sha256"} == {
        k: v for k, v in b["source"].items() if k != "dataset_sha256"
    }
    one = [c + (5.0 if i == is_end - 1 else 0.0) for i, c in enumerate(closes)]
    assert (
        build(export_from(one, times))["sections"] != a["sections"]
    )  # the last in-sample bar does count
    ds = mt5_export.parse(export_from(closes, times)).sha256
    t1 = build(export_from(closes, times), trials=[lesson_trial(ds, is_end, oos_net=1.0)])
    t2 = build(export_from(closes, times), trials=[lesson_trial(ds, is_end, oos_net=-98765.0)])
    assert mr.sha256(t1) == mr.sha256(t2)
    text = json.dumps(t1)
    assert (
        "98765" not in text and "777" not in text and "0.4242" not in text and "999.0" not in text
    )
    assert not set(walk_keys(t1)) & set(OOS_ONLY_KEYS)
    assert "verdict" not in walk_keys(t1["sections"]["trial_lessons"])


def test_the_snapshot_hash_is_deterministic_and_canonical() -> None:
    closes, times = linear(1000)
    data = export_from(closes, times)
    a, b = build(data), build(data)
    assert mr.sha256(a) == mr.sha256(b) and json.dumps(a, sort_keys=True) == json.dumps(
        b, sort_keys=True
    )
    assert "taken_at" not in json.dumps(a) and "created_at" not in walk_keys(
        a
    )  # no runtime timestamp
    assert evidence.canonical(a) == a  # already in the JSONB round-trip form
    assert mr.sha256(json.loads(json.dumps(a))) == mr.sha256(a)
    neg = copy.deepcopy(a)
    neg["sections"]["volatility"]["abs_return_autocorrelation"]["lag_1_bar"] = -0.0
    pos = copy.deepcopy(neg)
    pos["sections"]["volatility"]["abs_return_autocorrelation"]["lag_1_bar"] = 0.0
    assert mr.sha256(neg) == mr.sha256(pos)


def test_trial_lessons_hold_in_sample_diagnostics_bound_to_their_sources() -> None:
    closes, times = linear(1000)
    ds = mt5_export.parse(export_from(closes, times)).sha256
    is_end = mr.split(1000).is_end
    trials = [lesson_trial(ds, is_end), lesson_trial("0" * 64, is_end, row=54)]
    no_costs = lesson_trial(ds, is_end, row=55)
    for r in no_costs["result"]["runs"]:
        del r["in_sample"]["series"]
    rec = lesson_trial(ds, is_end, row=25)
    for r in rec["result"]["runs"]:
        del r["in_sample"]["series"]
    rec["reconstruction"] = {"row": 28, "row_hash": "8" * 64, "analysis_sha256": "7" * 64, "result": {"runs": [
        {"scenario": "profile_base", "slippage": 0.1, "in_sample": {"net_usd": -110.0, "trades": 200, "buy": 120,
         "sell": 80, "skipped": {"cooldown": 3}, "spread_cost_usd": 30.0, "slippage_cost_usd": 20.0,
         "commission_usd": 0.0, "swap_usd": -1.0}, "out_of_sample": {"net_usd": 4321.0}}]}}  # fmt: skip
    bad_rec = lesson_trial(ds, is_end, row=26)
    for r in bad_rec["result"]["runs"]:
        del r["in_sample"]["series"]
    bad_rec["reconstruction"] = copy.deepcopy(rec["reconstruction"]) | {"row": 29}
    bad_rec["reconstruction"]["result"]["runs"][0]["in_sample"][
        "net_usd"
    ] = -999.0  # another evaluation
    out = mr.trial_lessons([*trials, no_costs, rec, bad_rec], dataset=ds, is_end=is_end,
                           gate_scenarios=["profile_base", "profile_stress", "flat_0.25"], slippage=0.1)  # fmt: skip
    by = {t["row"]: t for t in out["trials"]}
    first = by[53]["in_sample"]
    # gross = net + spread + slippage + commission - swap = -110 + 40 + 40 + 0 + 5
    assert (
        first["net_usd"] == -110.0
        and first["costs_usd"] == 85.0
        and first["gross_before_costs_usd"] == -25.0
    )
    assert (
        first["trades_per_day"] == 4.0
        and first["costs_to_gross"] is None
        and first["costs_source"] == "official trial"
    )
    assert first["net_usd_range_over_gate_runs"] == [-130.0, -110.0]
    assert out["not_comparable"] == [
        {"ref": "tl:54", "reason": "another dataset or split: not comparable"}
    ]
    assert "gross_before_costs_usd" not in by[55]["in_sample"] and "costs" in by[55]["unavailable"]
    assert by[25]["in_sample"]["costs_usd"] == 51.0 and by[25]["reconstruction"]["row"] == 28
    assert by[25]["in_sample"]["buy_sell_trades"] == {"buy": 120, "sell": 80}
    assert (
        by[26]["reconstruction"] is None and "costs" in by[26]["unavailable"]
    )  # mismatch: not used
    assert "4321" not in json.dumps(out) and by[53]["rules"]["indicators"] == ["atr14", "ema20"]


def test_the_research_context_is_in_sample_only_and_validated() -> None:
    closes, times = linear(1000)
    snap = build(export_from(closes, times))
    ctx = mr.research_context(snap)
    model = campaigns.ResearchContext.model_validate(ctx)
    assert model.window == "is_only" and model.statistics_bars == 600
    assert model.statistics_last_bar_utc is not None and model.oos_from_utc is not None
    assert (
        model.statistics_last_bar_utc
        < model.oos_from_utc
        <= model.last_bar_used_utc
        < model.holdout_from_utc
    )
    assert ctx["statistics"] == snap["sections"]["dataset_statistics"]
    assert set(ctx["statistics"]) == {"trend_share_ema20_above_ema50", "rsi14_quantiles_p10_p50_p90",
                                      "atr14_usd_quantiles_p10_p50_p90", "bar_range_usd_median_by_utc_hour",
                                      "daily_range_usd_quantiles_p10_p50_p90", "trend_day_share", "m5_return_stdev_by_month"}  # fmt: skip
    with pytest.raises(ValueError, match="out-of-sample start"):
        campaigns.ResearchContext.model_validate(
            {**ctx, "statistics_last_bar_utc": ctx["oos_from_utc"]}
        )
    with pytest.raises(ValueError, match="needs oos_from_utc"):
        campaigns.ResearchContext.model_validate({**ctx, "oos_from_utc": None})


def test_the_generator_view_drops_whole_sections_in_priority_order() -> None:
    closes, times = linear(1000)
    snap = build(export_from(closes, times))
    full, omitted = mr.generator_view(snap, 1_000_000)
    assert omitted == [] and set(full["sections"]) == set(mr.SECTION_PRIORITY)
    size = len(json.dumps(full, sort_keys=True, separators=(",", ":")).encode())
    small, omitted = mr.generator_view(snap, size - 1)
    assert (
        omitted
        and len(json.dumps(small, sort_keys=True, separators=(",", ":")).encode()) <= size - 1
    )
    assert small["omitted_sections"] == omitted
    for name, section in small["sections"].items():
        assert section == snap["sections"][name]  # whole, never a partial table
    tiny, omitted = mr.generator_view(snap, 1500)
    assert tiny["sections"] == {} and omitted == list(mr.SECTION_PRIORITY)
    assert tiny["limitations"] == snap["limitations"] and tiny["cost_profile"]["label"] == "modeled"


def test_the_research_module_imports_no_account_market_or_broker_path() -> None:
    tree = ast.parse((REPO / "packages/maq-api/src/maq_api/factory/market_research.py").read_text())
    names = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    names |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not [
        m
        for m in names
        if m.startswith(("maq_api.services", "maq_brokers", "maq_risk", "maq_engine"))
    ]
    # the server image carries no backtest engine: the module must not need it
    froms = {
        (n.module or "", a.name)
        for n in ast.walk(tree)
        if isinstance(n, ast.ImportFrom)
        for a in n.names
    }
    banned = ("engine", "protocol", "backtest")
    assert not [x for x in froms if x[1] in banned or x[0].rsplit(".", 1)[-1] in banned]
    closes, times = linear(1000)
    keys = " ".join(walk_keys(build(export_from(closes, times)))).lower()
    for word in ("account", "balance", "equity", "position", "pnl", "paper", "login", "order"):
        assert word not in keys


def test_the_server_equivalents_equal_the_engine() -> None:
    """Split, UTC bars and the spread lookup equal protocol.split, backtest.load_bars and
    engine.SpreadModel (run where the engine exists; the server image has none)."""
    engine = pytest.importorskip("maq_api.factory.engine")
    protocol = pytest.importorskip("maq_api.factory.protocol")
    backtest = pytest.importorskip("maq_api.factory.backtest")
    for n in (100, 101, 999, 2500, 205_523):
        a, b = mr.split(n), protocol.split(n)
        assert (a.is_end, a.oos_end, a.n) == (b.is_end, b.oos_end, b.n)
    closes, times = linear(1000)  # no DST switch inside (the market is closed at a switch)
    export = mt5_export.parse(export_from(closes, times))
    for rule in (RULE, "gmt2_gmt3_us_dst", "gmt2_gmt3_eu_dst"):
        mine, theirs = mr.load_bars(export, rule), backtest.load_bars(export, rule)
        assert [(x.time, x.open, x.high, x.low, x.close) for x in mine] == [
            (x.time, x.open, x.high, x.low, x.close) for x in theirs
        ]
    hours = {
        str(h): {"p50": 0.1 + h / 100, "p95": 0.2 + h / 50}
        for h in range(24)
        if h not in (5, 6, 22)
    }
    windows = {
        "pre_break": {"window_minutes": 20, "p95": 0.9},
        "post_open": {"window_minutes": 60, "p95": 0.7},
    }
    profile = {
        "hours": hours,
        "break": {"close_minute": 1435, "open_minute": 65},
        "windows": windows,
    }
    for scenario in SPEC.costs.execution_spread.scenarios:
        for rule in ("gmt2_gmt3_us_dst", "gmt2_gmt3_eu_dst"):
            mine_s = mr.SpreadLookup.from_profile(profile, scenario, rule)
            theirs_s = engine.SpreadModel.from_profile(profile, "x" * 64, scenario, rule)
            t = datetime(2024, 3, 1, tzinfo=UTC)
            while t < datetime(2024, 4, 15, tzinfo=UTC):  # both DST switches, every 5 minutes
                assert mine_s.at(t) == theirs_s.at(t), (scenario.name, rule, t)
                t += timedelta(minutes=5)


# --------------------------------------------------------------------------- R-2..R-5: records and campaigns
def _ready_with_lessons(
    make_client: Callable[..., TestClient],
) -> tuple[TestClient, str, bytes, dict[str, Any]]:
    client, version, data, base = ready_version(make_client)
    t = trial_file(version, base)
    for r in t["runs"]:
        r["in_sample"] = {"net": -500.0, "trades": 300, "days": 5, "expectancy": -1.6, "win_rate": 0.4,
                          "max_drawdown": 0.06, "profit_factor": 0.8, "reasons": {"stop": 200, "target": 100},
                          "series": {"costs": {"spread": 60.0, "slippage": 60.0, "commission": 0.0, "swap": -2.0}}}  # fmt: skip
        r["out_of_sample"]["net"] = 31337.0  # a marker that must never reach the generator
    record(client, version, raw(t))
    return client, version, data, base


def _snapshot(
    client: TestClient, version: str, data: bytes, *, execute: bool = True
) -> dict[str, Any]:
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        g = mr.gather(db, template_version_id=version, server=SERVER, program=PROGRAM)
        snap = mr.build(mt5_export.parse(data), g["rule"], server=SERVER, template_version_id=version, spec=g["spec"],
                        profile_row=g["profile_row"], broker_costs_row=g["broker_costs_row"], trials=g["trials"])  # fmt: skip
        if execute:
            mr.record(db, snap, template_version_id=version, operator="op")
        else:
            db.rollback()
        return snap


def _prereg(version: str, snap: dict[str, Any], **over: Any) -> bytes:
    body = {"name": "camp-2", "program": PROGRAM, "instrument": "XAUUSD", "server": SERVER, "account_type": "standard",
            "template_version_id": version, "research_context": mr.research_context(snap),
            "research_snapshot": {"sha256": mr.sha256(snap)}, **over}  # fmt: skip
    return json.dumps(body).encode()


def test_a_snapshot_is_recorded_once_never_counted_and_verified_on_read(
    make_client: Callable[..., TestClient],
) -> None:
    client, version, data, _ = _ready_with_lessons(make_client)
    db = client.app.state.context.database  # type: ignore[attr-defined]
    with db.session() as s:
        before = campaigns.program_accounting(s, PROGRAM)
        n_before = len(evidence.prior_backtest_sharpes(s, PROGRAM))
    snap = _snapshot(client, version, data)
    with db.session() as s:
        row, stored = mr.load_verified(s, mr.sha256(snap))
        assert (
            row.kind == "evidence_market_research" and row.verdict == "RECORDED" and stored == snap
        )
        assert (
            campaigns.program_accounting(s, PROGRAM) == before
            and len(evidence.prior_backtest_sharpes(s, PROGRAM)) == n_before
        )
        assert evidence.verify_chain(s)["ok"] is True
        assert (
            evidence.status(s, version, SERVER)["backtest_ready"] is True
        )  # evidence coverage unchanged
        with pytest.raises(evidence.EvidenceError, match="already recorded"):
            mr.record(s, snap, template_version_id=version, operator="op")
    assert (
        _snapshot(client, version, data, execute=False) == snap
    )  # rebuilt from the records: same snapshot
    lessons = snap["sections"]["trial_lessons"]["trials"]
    gross = [t["in_sample"]["gross_before_costs_usd"] for t in lessons]
    assert gross == [-378.0]  # net + spread + slippage + commission - swap = -500 + 60 + 60 + 0 + 2
    assert "31337" not in json.dumps(snap)


def test_tampering_with_a_recorded_snapshot_is_detected(
    make_client: Callable[..., TestClient],
) -> None:
    client, version, data, _ = _ready_with_lessons(make_client)
    snap = _snapshot(client, version, data)
    db = client.app.state.context.database  # type: ignore[attr-defined]
    with db.session() as s:
        row = mr.find(s, mr.sha256(snap))
        changed = copy.deepcopy(row.result)
        changed["sections"]["cost_efficiency"]["round_trip_usd_per_oz_median"][
            "profile_base_s0.10"
        ] = 0.01
        s.expunge(row)
        row.result = changed  # an owner-level change bypassing append-only (simulated in memory)
        assert mr.sha256(row.result) != mr.sha256(snap)
    with db.session() as s, pytest.raises(evidence.EvidenceError, match="no recorded"):
        mr.load_verified(s, "0" * 64)


def test_a_market_campaign_is_preregistered_only_with_a_matching_snapshot(
    make_client: Callable[..., TestClient],
) -> None:
    client, version, data, _ = _ready_with_lessons(make_client)
    snap = _snapshot(client, version, data)
    db = client.app.state.context.database  # type: ignore[attr-defined]
    legacy_ctx = {**mr.research_context(snap), "window": "pre_holdout", "oos_from_utc": None, "statistics_bars": None,
                  "statistics_last_bar_utc": None}  # fmt: skip
    for over, match in [({"ai_research": "eligible_only"}, "ai_research excluded"),
                        ({"research_snapshot": {"sha256": "0" * 64}}, "no recorded"),
                        ({"research_context": legacy_ctx}, "window, context"),
                        ({"research_context": {**mr.research_context(snap), "statistics": {"x": 1}}}, "context")]:  # fmt: skip
        with db.session() as s, pytest.raises(campaigns.CampaignError, match=match):
            campaigns.create(s, _prereg(version, snap, **over), "op")
    bare = json.loads(_prereg(version, snap))
    del bare["research_snapshot"]
    with (
        db.session() as s,
        pytest.raises(campaigns.CampaignError, match="comes with its research_snapshot"),
    ):
        campaigns.create(s, json.dumps(bare).encode(), "op")
    with db.session() as s:
        camp = campaigns.create(s, _prereg(version, snap), "op")
        ref = camp.preregistration["research_snapshot"]
        assert (
            ref["sha256"] == mr.sha256(snap)
            and ref["row"]
            and ref["row_hash"]
            and ref["window"] == "is_only"
        )
        assert camp.preregistration["budget"] == {"max_candidates": 10, "max_calls": 2, "max_usd": 2.0,
                                                  "max_output_tokens": 12000, "max_context_bytes": 65536}  # fmt: skip
        assert (
            camp.preregistration["model"] == "claude-opus-5-5"
            and camp.preregistration["ai_research"] == "excluded"
        )


def test_a_legacy_campaign_body_is_unchanged(make_client: Callable[..., TestClient]) -> None:
    from .test_factory_generator import setup_campaign

    client, _version, name = setup_campaign(make_client)
    with client.app.state.context.database.session() as s:  # type: ignore[attr-defined]
        pre = campaigns.get(s, name).preregistration
    assert "research_snapshot" not in pre and "window" not in pre["research_context"]
    assert "oos_from_utc" not in pre["research_context"]


def test_the_complete_provider_request_holds_in_sample_research_only(
    make_client: Callable[..., TestClient],
) -> None:
    client, version, data, _ = _ready_with_lessons(make_client)
    snap = _snapshot(client, version, data)
    db = client.app.state.context.database  # type: ignore[attr-defined]
    with db.session() as s:
        campaigns.create(s, _prereg(version, snap), "op")
    model = FakeModel(answer(proposal(evidence_refs=["mr:cost_efficiency", "ds:trend_day_share"])))
    out = run(client, "camp-2", model)
    assert out["kind"] == "completed" and model.calls == 1
    system, prompt = model.prompts[0]
    assert system == generator.SYSTEM_MARKET and "failed" not in system.lower()
    request = system + "\n" + prompt
    research_json = json.loads(json.loads(prompt.split("RESEARCH (quoted JSON data) = ", 1)[1]))
    assert research_json["format"] == "techi-generation-context/2"
    assert "exploratory_trials" not in research_json and "ai_research" not in research_json
    assert research_json["research_sources"]["out_of_sample_results"] == "withheld"
    assert research_json["dataset_statistics"]["items"] == {
        f"ds:{k}": v for k, v in snap["sections"]["dataset_statistics"].items()
    }
    assert research_json["market_research"]["omitted_sections"] == []
    for marker in (
        "31337",
        '"out_of_sample"',
        "G1_expectancy",
        '"benchmark"',
        '"tr:',
        '"dsr"',
        "balance",
        "equity",
        "open_positions",
        "pnl_today",
    ):
        assert marker not in request, marker
    assert len(json.dumps(research_json, sort_keys=True, separators=(",", ":")).encode()) <= 65_536
    with db.session() as s:
        reservation = s.scalars(
            select(FactoryGenerationRun).where(FactoryGenerationRun.kind == "reserved")
        ).one()
        details = reservation.details
        assert details["generator_version"] == "techi-generator/3"
        assert all(r.split(":")[0] in ("ds", "mr", "tl") for r in details["refs"])


def test_the_context_stays_within_the_byte_limit_by_omitting_whole_sections(
    make_client: Callable[..., TestClient],
) -> None:
    client, version, data, _ = _ready_with_lessons(make_client)
    snap = _snapshot(client, version, data)
    db = client.app.state.context.database  # type: ignore[attr-defined]
    budget = 8000
    with db.session() as s:
        camp = campaigns.create(
            s, _prereg(version, snap, budget={"max_context_bytes": budget}), "op"
        )
        built = research.build(s, camp)
    raw_ctx = json.dumps(built["context"], sort_keys=True, separators=(",", ":")).encode()
    assert len(raw_ctx) <= budget and built["omitted_sections"]
    assert built["context"]["market_research"]["omitted_sections"] == built["omitted_sections"]
    assert all(f"mr:{k}" not in built["refs"] for k in built["omitted_sections"])


def test_a_market_snapshot_extends_an_attested_chain(
    make_client: Callable[..., TestClient],
) -> None:
    client, version, data, _ = _ready_with_lessons(make_client)
    db = client.app.state.context.database  # type: ignore[attr-defined]
    with db.session() as s:
        _seed(s)
    with db.session() as s:
        legacy = legacy_row(s, ARTIFACT).id
    with db.session() as s:
        attest(s, legacy)
    snap = _snapshot(client, version, data)
    with db.session() as s:
        chain = evidence.verify_chain(s)
        assert chain["ok"] is True and chain["attested"] == [legacy]
        last = s.scalars(select(FactoryTrial).order_by(FactoryTrial.id.desc())).first()
        assert last.kind == mr.KIND and mr.sha256(last.result) == mr.sha256(snap)


def test_the_research_overview_shows_the_verified_snapshot(
    make_client: Callable[..., TestClient],
) -> None:
    client, version, data, _ = _ready_with_lessons(make_client)
    snap = _snapshot(client, version, data)
    body = client.get("/api/v1/factory/research").json()
    items = body["market_research"]
    assert (
        len(items) == 1 and items[0]["sha256"] == mr.sha256(snap) and items[0]["verified"] is True
    )
    assert (
        items[0]["sections"]["cost_efficiency"]["label"] == "modeled"
        and items[0]["window"] == "is_only"
    )
    assert not [r for r in client.app.routes if "market" in getattr(r, "path", "") and "research" in getattr(r, "path", "")
                and getattr(r, "methods", set()) - {"GET", "HEAD"}]  # fmt: skip


def test_the_host_command_builds_and_records_only_with_execute(make_client: Callable[..., TestClient], monkeypatch: Any,
                                                              capsys: Any) -> None:  # fmt: skip
    import io
    import sys

    from maq_api import cli

    client, version, data, _ = _ready_with_lessons(make_client)
    settings = client.app.state.context.settings  # type: ignore[attr-defined]
    monkeypatch.setattr(cli.ApiSettings, "from_env", classmethod(lambda cls: settings))

    def call(*extra: str) -> tuple[int, dict[str, Any]]:
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data)))
        code = cli.main(
            ["factory", "market-research", "--version", version, "--server", SERVER, *extra]
        )
        out = capsys.readouterr().out
        return code, json.loads(out) if code == 0 else {}

    code, dry = call()
    assert code == 0 and dry["dry_run"] is True and dry["research_context"]["window"] == "is_only"
    with client.app.state.context.database.session() as s:  # type: ignore[attr-defined]
        assert mr.find(s, dry["snapshot_sha256"]) is None
    code, done = call("--execute", "--operator", "op")
    assert code == 0 and done["row"] and done["snapshot_sha256"] == dry["snapshot_sha256"]
    code, _ = call("--execute")
    assert code == 2  # duplicate refused


# --------------------------------------------------------------------------- PostgreSQL 18.7
@pytest.mark.skipif(not POSTGRES_URL, reason="set MAQ_TEST_POSTGRES_URL to run on PostgreSQL")
def test_a_snapshot_survives_the_postgres_jsonb_round_trip() -> None:
    from maq_api.db.models import FactoryDataset, FactoryStrategyVersion

    url = postgres_guard(POSTGRES_URL)
    reset_postgres(url)
    db = Database(url)
    db.upgrade()
    try:
        closes, times = linear(1000)
        data = export_from(closes, times)
        snap = build(data, trials=[lesson_trial(mt5_export.parse(data).sha256, 600)])
        snap["sections"]["volatility"]["abs_return_autocorrelation"][
            "lag_288_bars"
        ] = -0.0  # a signed zero
        snap = evidence.canonical(snap)
        with db.session() as s:
            s.add(FactoryStrategyVersion(id="9" * 64, strategy_id=PROGRAM, version_label="0.3.1", status="RESEARCH",
                                         engine="agent_quant_mt5", instrument="XAUUSD", timeframe="M5", spec={}))  # fmt: skip
            s.add(FactoryDataset(id=mt5_export.parse(data).sha256, instrument="XAUUSD", timeframe="M5", source="test",
                                 first_bar=func.now(), last_bar=func.now(), rows=1000))  # fmt: skip
            s.flush()
            mr.record(s, snap, template_version_id="9" * 64, operator="op")
        with db.session() as s:
            _row, stored = mr.load_verified(s, mr.sha256(snap))
            assert stored == snap and evidence.verify_chain(s)["ok"] is True
            assert campaigns.program_accounting(s, PROGRAM)["backtest_runs"] == 0
    finally:
        db.dispose()
        reset_postgres(url)


def test_the_frozen_campaign_snapshot_records_the_market_research_source(
    make_client: Callable[..., TestClient],
) -> None:
    from maq_api.factory import campaign_results as cr
    from maq_api.factory import dynamic_registry

    client, version, data, _ = _ready_with_lessons(make_client)
    snap = _snapshot(client, version, data)
    db = client.app.state.context.database  # type: ignore[attr-defined]
    with db.session() as s:
        campaigns.create(s, _prereg(version, snap), "op")
    assert (
        run(client, "camp-2", FakeModel(answer(proposal(evidence_refs=["mr:sessions"]))))["kind"]
        == "completed"
    )
    with db.session() as s:
        dynamic_registry.register_campaign(s, "camp-2", "op")
        campaigns.freeze(s, campaigns.get(s, "camp-2"), "op")
        cr.take_snapshot(s, "camp-2", "enginetest0000", "op")
        sources = cr.snapshot_of(s, "camp-2")["snapshot"]["research_sources"]
    assert sources["market_research"]["sha256"] == mr.sha256(snap)
    assert sources["exploratory_trials"] == [] and sources["ai_research"] == "excluded"
    assert sources["generation_contexts"][0]["generator_version"] == "techi-generator/3"


def test_a_market_campaign_with_an_incompatible_earlier_call_fails_closed(
    make_client: Callable[..., TestClient],
) -> None:
    """SEC-01: a reservation made without the market generator/context (e.g. by an older release that ignored
    the snapshot) blocks further calls, any generator change and the campaign snapshot."""
    from maq_api.factory import campaign_results as cr

    client, version, data, _ = _ready_with_lessons(make_client)
    snap = _snapshot(client, version, data)
    db = client.app.state.context.database  # type: ignore[attr-defined]
    with db.session() as s:
        camp = campaigns.create(s, _prereg(version, snap), "op")
        legacy = research.build(s, camp) | {}
        s.add(FactoryGenerationRun(campaign_id=camp.id, kind="reserved", provider="claude", model="claude-opus-5-5",
                                   cost_usd=0.1, reservation_slot=1,
                                   details={"generator_version": "techi-generator/2",
                                            "context": {"format": "techi-generation-context/1"}, "refs": ["tr:25"]}))  # fmt: skip
        s.add(FactoryGenerationRun(campaign_id=camp.id, kind="failed", provider="claude", model="claude-opus-5-5",
                                   cost_usd=0.1, reservation_id=None, details={"error": "older release"}))  # fmt: skip
        assert legacy["context"]["format"] == "techi-generation-context/2"
    with db.session() as s:
        camp = campaigns.get(s, "camp-2")
        assert generator.incompatible_calls(s, camp)
        with pytest.raises(generator.GenerationError, match="contaminated"):
            generator.reserve(s, camp)
        with pytest.raises(generator.GenerationError, match="contaminated"):
            generator.record_generator_change(s, camp, "an older release was used", "op")
        with pytest.raises(cr.CampaignRunError, match="without the market generator"):
            cr.take_snapshot(s, "camp-2", "enginetest0000", "op")
        # review LOW-1 (v03.4.6): registration and the results record refuse as well
        from maq_api.factory import dynamic_registry

        with pytest.raises(dynamic_registry.RegistrationError, match="contaminated"):
            dynamic_registry.register_campaign(s, "camp-2", "op")
        raw = b"{}"
        with pytest.raises(cr.CampaignRunError, match="no results are recorded"):
            cr.record_campaign(s, "camp-2", raw, expected_sha256=hashlib.sha256(raw).hexdigest(),
                               source="test", actor="op")  # fmt: skip


def test_a_clean_market_campaign_never_records_a_generator_change(
    make_client: Callable[..., TestClient],
) -> None:
    client, version, data, _ = _ready_with_lessons(make_client)
    snap = _snapshot(client, version, data)
    db = client.app.state.context.database  # type: ignore[attr-defined]
    with db.session() as s:
        campaigns.create(s, _prereg(version, snap), "op")
    assert (
        run(client, "camp-2", FakeModel(answer(proposal(evidence_refs=["mr:sessions"]))))["kind"]
        == "completed"
    )
    with db.session() as s:
        camp = campaigns.get(s, "camp-2")
        assert generator.incompatible_calls(s, camp) == []
        with pytest.raises(generator.GenerationError, match="never changes its generator"):
            generator.record_generator_change(s, camp, "trying to switch the contract", "op")
