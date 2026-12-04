"""A6 / B4: external historical data in the research engine (synthetic fixtures only; no real market data).

Covers ``techi-thirdparty-bars/1`` with an approved clock rule, ``techi-research-costs/2`` (closed, canonical, the
modeled session spread; the bar spread column never a cost), the costs/1 golden job byte for byte, the data-gap
policy, OD-18 span refusals (U / V / H, warm-up and the validator's development path), the techi-strategy/2 engine
hooks (stubbed primitives) and the manifest-controlled resource limits of the broker and the validator.
"""

from __future__ import annotations

import json
import random
import subprocess
import sys
import types
from collections.abc import Callable, Collection, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from maq_api.factory.registry import read_file
from maq_api.factory.spec import StrategySpec
from maq_api.research import jobs
from maq_api.research.acquisition import clock
from research_engine import backtest, broker, engine, runner, validator

from .test_factory_evidence import export_bytes
from .test_research_engine_engine import FLAT, GOLD, UP, bars_from, simple_spec, warm
from .test_research_engine_runner import COSTS, inputs, strategy_bytes

REPO = Path(__file__).resolve().parents[3]
FMT = "%Y.%m.%d %H:%M:%S"
CONTRACT = {"point": 0.01, "tick_size": 0.01, "tick_value": 1.0, "volume_min": 0.01, "volume_step": 0.01,
            "contract_size": 100.0}  # fmt: skip


def _modeled(value: float, unit: str = "points") -> dict[str, Any]:
    return {
        "value": value,
        "unit": unit,
        "basis": "modeled",
        "assumption": "synthetic test assumption, not observed",
    }


#: a synthetic techi-cost-profile/3 body (the shape of the B4 draft; every value invented for the test)
PROFILE: dict[str, Any] = {
    "format": "techi-cost-profile/3", "name": "synthetic modeled profile",
    "account": {"broker": "Test", "server": "Test-Demo", "type": "raw", "currency": "USD", "leverage": None},
    "spread_by_session": {"london_new_york": _modeled(20), "london": _modeled(22), "new_york": _modeled(25),
                          "asia_london": _modeled(25), "asia": _modeled(35), "off_hours": _modeled(60)},
    "components": {"commission_per_lot_round_turn": _modeled(7.0, "USD"), "slippage_points": _modeled(5),
                   "latency_ms": _modeled(250, "ms"), "swap_long_points": {"value": None, "basis": "unavailable"},
                   "swap_short_points": {"value": None, "basis": "unavailable"}},
    "scenarios": {"combined_stress": {"spread_multiplier": 2.0, "slippage_add_points": 1.0,
                                      "commission_multiplier": 1.2}},
}  # fmt: skip
PROFILE_SHA = runner.sha256(runner.canonical(PROFILE))


def costs_v2(scenario: str = "base", rule: str = "gmt2_gmt3_us_dst", **contract: float) -> bytes:
    return runner.build_costs_v2(PROFILE, key="cp-0001", version=1, profile_sha256=PROFILE_SHA, scenario=scenario,
                                 timezone_rule=rule, contract={**CONTRACT, **contract})  # fmt: skip


def _open(utc: datetime) -> bool:
    return not any(
        a <= utc < b for a, b in engine._closed_intervals(utc, utc + timedelta(minutes=5))
    )


def thirdparty_bytes(start: datetime, n: int = 1500, *, minutes: int = 5, rule: str | None = clock.RULE,
                     basis: str = "utc_rule_normalized", spread: Any = 35, hole: tuple[int, int] | None = None,
                     drop: Sequence[str] = (), constant: bool = False, seed: int = 7,
                     skip: Collection[int] = ()) -> bytes:  # fmt: skip
    """``techi-thirdparty-bars/1`` bars (UTC) on open-market minutes only; ``hole`` = (after bar k, missing minutes)."""
    rng = random.Random(seed)
    times: list[datetime] = []
    t = start
    while len(times) < n:
        if _open(t):
            times.append(t)
        t += timedelta(minutes=minutes)
        if hole and len(times) == hole[0] + 1 and times[-1] + timedelta(minutes=minutes) == t:
            t += timedelta(minutes=hole[1])
    times = [when for k, when in enumerate(times) if k not in skip]  # missing source minutes
    n = len(times)
    rows, close = [], 2000.0
    for i, when in enumerate(times):
        if constant:
            o, h, lo, c = 2000.0, 2000.5, 1999.5, 2000.2
        else:
            o = close
            close = round(close + rng.uniform(-2, 2), 2)
            c = close
            h, lo = round(max(o, c) + rng.uniform(0, 1), 2), round(min(o, c) - rng.uniform(0, 1), 2)
        s = spread(i) if callable(spread) else spread
        rows.append(f"{when.strftime(FMT)},{o:.2f},{h:.2f},{lo:.2f},{c:.2f},12,{s},0,,,,")
    head = {"format": "techi-thirdparty-bars/1", "source": "synthetic", "source_kind": "third_party",
            "source_sha256": "a" * 64, "partition": "synthetic", "symbol": "XAUUSD",
            "timeframe": f"PERIOD_M{minutes}", "digits": "2", "point": "0.01", "time_basis": basis,
            "clock_rule": rule, "timezone_derivation": f"source-local times converted by {rule}: synthetic",
            "excluded_duplicate_rows": "0", "price_basis": "bid (from source ticks)",
            "spread_meaning": "bar MINIMUM source ask-bid in points: never an execution cost",
            "requested_from": times[0].strftime(FMT), "requested_to": times[-1].strftime(FMT),
            "first_bar": times[0].strftime(FMT), "last_bar": times[-1].strftime(FMT), "rows": str(n),
            "exporter": "synthetic-test"}  # fmt: skip
    lines = [f"# {k}={v}" for k, v in head.items() if k not in drop and v is not None]
    lines.append(",".join(("time", "open", "high", "low", "close", "tick_volume", "spread_points", "real_volume",
                           "mt5_ema20", "mt5_ema50", "mt5_rsi14", "mt5_atr14")))  # fmt: skip
    return ("\n".join(lines + rows) + "\n").encode()


START = datetime(
    2019, 2, 4, 0, 0, tzinfo=UTC
)  # a Monday inside the reserved D span xauusd-histdata-d
WINDOW = {"start": "2019-02-06T00:00:00+00:00", "end": "2019-02-08T12:00:00+00:00"}


def job_for(dataset: bytes, costs: bytes, window: dict[str, str] | None = None,
            spec: StrategySpec | None = None) -> dict[str, Any]:  # fmt: skip
    spec = spec or simple_spec()
    strategy = json.dumps(spec.model_dump(mode="json", exclude_none=True)).encode()
    job = {"format": "techi-research-job/1", "kind": "backtest", "strategy_version": spec.version_id(),
           "dataset": runner.sha256(dataset), "cost_model": runner.sha256(costs), "seed": 1,
           "window": window or WINDOW}  # fmt: skip
    return {"job": job, "strategy": strategy, "dataset": dataset, "costs": costs}


def run(i: dict[str, Any], **kw: Any) -> dict[str, Any]:
    return runner.run_backtest(i["job"], i["strategy"], i["dataset"], i["costs"], **kw)


def refused(i: dict[str, Any], **kw: Any) -> str:
    with pytest.raises(runner.RunError) as error:
        run(i, **kw)
    return error.value.code


SAME = ("result_digest", "trades_sha256", "trade_list", "trades", "net", "skipped", "bars")


# ---------------------------------------------------------------------------- third-party bars
def test_third_party_bars_with_an_approved_clock_rule_run_under_costs_v2() -> None:
    out = run(job_for(thirdparty_bytes(START), costs_v2()))
    assert out["format"] == runner.RESULT_FORMAT_V2 and out["trades"] > 0
    assert (
        out["dataset_provenance"]["clock_rule"] == clock.RULE
        and out["dataset_provenance"]["clock_verified"]
    )
    assert out["span"]["dataset"]["span_class"] == "D" and out["span"]["dataset"]["spans"] == [
        "xauusd-histdata-d"
    ]
    c = out["costs"]
    assert c["cost_profile"] == {"format": "techi-cost-profile/3", "key": "cp-0001", "version": 1,
                                 "sha256": PROFILE_SHA}  # fmt: skip
    assert (
        c["scenario"]["id"] == "base" and c["latency_simulated"] is False and c["latency_ms"] == 250
    )
    assert c["commission_status"] == "provisional" and c["swap_modelled"] is False
    assert (
        out["data_gaps"]["unsupported_gaps_read"] == 0 and out["data_gaps"]["entries_blocked"] == 0
    )


def test_two_runs_give_identical_bytes_in_process_and_through_main(tmp_path: Path) -> None:
    i = job_for(thirdparty_bytes(START), costs_v2())
    assert runner.canonical(run(i)) == runner.canonical(run(i))
    outputs = []
    for k in range(2):
        for name in ("strategy", "dataset", "costs"):
            (tmp_path / name).write_bytes(i[name])
        (tmp_path / "job").write_bytes(runner.canonical(i["job"]))
        target = tmp_path / f"out{k}.json"
        assert runner.main(["--job", str(tmp_path / "job"), "--strategy", str(tmp_path / "strategy"),
                            "--dataset", str(tmp_path / "dataset"), "--costs", str(tmp_path / "costs"),
                            "--out", str(target)]) == 0  # fmt: skip
        outputs.append(target.read_bytes())
    assert outputs[0] == outputs[1] and b'"result_sha256"' in outputs[0]


@pytest.mark.parametrize(("change", "code"), [
    ({"rule": "techi-histdata-clock/0"}, "clock_unapproved"),
    ({"rule": None}, "clock_unapproved"),
    ({"basis": "utc_source_declared", "rule": None}, "clock_unverified"),
    ({"drop": ("excluded_duplicate_rows",)}, "provenance_incomplete"),
    ({"drop": ("timezone_derivation",)}, "provenance_incomplete"),
])  # fmt: skip
def test_unapproved_or_unverified_clocks_are_refused_before_any_row_is_parsed(
    change: dict[str, Any], code: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_parse(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("the rows were parsed before the clock provenance was checked")

    monkeypatch.setattr("research_engine.runner.mt5_export.parse", no_parse)
    assert refused(job_for(thirdparty_bytes(START, **change), costs_v2())) == code


def test_third_party_bars_need_costs_v2_a_matching_timeframe_and_no_bar_spread_filter() -> None:
    data = thirdparty_bytes(START)
    assert refused(job_for(data, COSTS)) == "modeled_spread_required"
    m15 = spec_on("M15")  # M5 source bars are never aggregated here: only third-party M1
    assert refused(job_for(data, costs_v2(), spec=m15)) == "timeframe_mismatch"
    v03 = read_file(
        REPO / "config", "SF-XAU-M5-MOM-001.v0.3.yaml"
    )  # its spread gate reads the bar column
    assert refused(job_for(data, costs_v2(), spec=v03)) == "bar_spread_unsupported"
    assert refused(job_for(data, costs_v2(point=0.1))) == "contract_mismatch"


# ---------------------------------------------------------------------------- cost isolation
def test_the_third_party_spread_column_is_never_read() -> None:
    base = run(job_for(thirdparty_bytes(START, spread=35), costs_v2()))
    rng = random.Random(3)
    noisy = run(
        job_for(thirdparty_bytes(START, spread=lambda _i: rng.randint(0, 5000)), costs_v2())
    )
    assert all(base[k] == noisy[k] for k in SAME)
    assert base["dataset"] != noisy["dataset"]  # only the dataset identity differs


def test_fills_pay_the_modeled_session_spread_and_the_scenario_stress() -> None:
    from maq_api.factory.market_research import session_bucket

    data = thirdparty_bytes(START)
    opens = {}
    for line in data.decode().splitlines():
        if line[:1].isdigit():
            f = line.split(",")
            opens[datetime.strptime(f[0], FMT).replace(tzinfo=UTC).isoformat()] = float(f[1])
    buckets = {k: v["value"] for k, v in PROFILE["spread_by_session"].items()}
    for scenario, mult, slip in (("base", 1.0, 5), ("combined_stress", 2.0, 6)):
        out = run(job_for(data, costs_v2(scenario)))
        buys = [t for t in out["trade_list"] if t["side"] == "buy"]
        assert buys
        for t in buys:
            when = datetime.fromisoformat(t["entry_time"])
            want = (
                opens[t["entry_time"]] + buckets[session_bucket(when)] * 0.01 * mult + slip * 0.01
            )
            assert t["entry_price"] == pytest.approx(want, abs=1e-9)
        assert all(t["commission"] == pytest.approx(7.0 * (1.2 if mult == 2.0 else 1.0) * t["volume"])
                   for t in out["trade_list"])  # fmt: skip


def test_an_mt5_export_under_costs_v2_always_pays_the_modeled_spread() -> None:
    data, _ = export_bytes(n=1500, end_utc=datetime(2026, 8, 7, 20, 0, tzinfo=UTC))
    window = {"start": "2026-08-05T00:00:00+00:00", "end": "2026-08-07T12:00:00+00:00"}
    costs = costs_v2(rule="fixed_+02")
    a = run(job_for(data, costs, window))
    b = run(job_for(data.replace(b",10,23,0,", b",10,977,0,"), costs, window))
    assert a["format"] == runner.RESULT_FORMAT_V2 and a["trades"] > 0
    assert all(a[k] == b[k] for k in SAME)  # the bar column never changes a fill under costs/2
    assert a["dataset_provenance"]["timezone_rule"] == "fixed_+02"
    assert (
        refused(job_for(data, costs_v2(rule="fixed_+02", contract_size=1.0), window))
        == "contract_mismatch"
    )


# ---------------------------------------------------------------------------- techi-research-costs/2
def _leaves(obj: Any, path: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    if isinstance(obj, dict):
        return [p for k in obj for p in _leaves(obj[k], (*path, k))]
    return [path]


def _bump(value: Any) -> Any:
    if isinstance(value, bool):
        return not value
    if isinstance(value, int | float):
        return value * 2 + 1
    if value is None:
        return 1
    return f"{value}x"


def test_the_costs_v2_hash_covers_every_field() -> None:
    raw = costs_v2()
    doc = json.loads(raw)
    paths = _leaves(doc)
    assert {p[0] for p in paths} == set(runner.V2_KEYS)
    assert (
        len(paths) >= 30
    )  # spread buckets, execution, swap, scenario, profile, contract, rule, format
    for path in paths:
        changed = json.loads(raw)
        node = changed
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = _bump(node[path[-1]])
        assert runner.sha256(runner.canonical(changed)) != runner.sha256(raw), path
    i = job_for(thirdparty_bytes(START), raw)
    i["costs"] = costs_v2("combined_stress")  # another scenario, the same job: refused
    assert refused(i) == "cost_model_mismatch"


STANDARD: dict[str, Any] = {
    **PROFILE, "name": "synthetic modeled Standard profile",
    "account": {**PROFILE["account"], "type": "standard"},
    "components": {**PROFILE["components"], "commission_per_lot_round_turn": _modeled(0.0, "USD")},
}  # fmt: skip


def _standard(scenario: str = "base") -> bytes:
    return runner.build_costs_v2(STANDARD, key="cp-0002", version=1, profile_sha256=runner.sha256(runner.canonical(
        STANDARD)), scenario=scenario, timezone_rule="gmt2_gmt3_us_dst", contract=CONTRACT)  # fmt: skip


def test_a_standard_profile_declares_its_zero_commission_and_runs() -> None:
    """OD-33 C: a modeled Standard account has no separate commission (its cost is the spread markup)."""
    raw = _standard()
    com = json.loads(raw)["execution"]["commission_per_lot_round_turn"]
    assert com == {"value": 0.0, "unit": "USD", "basis": "modeled", "status": "provisional",
                   "zero_reason": runner.STANDARD_ZERO_REASON}  # fmt: skip
    out = run(job_for(thirdparty_bytes(START), raw))
    assert out["costs"]["commission_zero_reason"] == runner.STANDARD_ZERO_REASON
    assert all(t["commission"] == 0 for t in out["trade_list"])
    assert (
        runner.load_costs_v2(_standard("combined_stress")).doc["scenario"]["commission_multiplier"]
        == 1.2
    )


def test_a_zero_commission_without_the_standard_declaration_stays_refused() -> None:
    raw_profile_zero = {**PROFILE, "components": {**PROFILE["components"],
                                                  "commission_per_lot_round_turn": _modeled(0.0, "USD")}}  # fmt: skip
    with pytest.raises(
        runner.RunError, match="never zero"
    ):  # a Raw (or unnamed) account: zero refused
        runner.build_costs_v2(raw_profile_zero, key="cp-0001", version=1,
                              profile_sha256=runner.sha256(runner.canonical(raw_profile_zero)), scenario="base",
                              timezone_rule="fixed_utc", contract=CONTRACT)  # fmt: skip
    doc = json.loads(_standard())
    for mutate in (lambda c: c.pop("zero_reason"), lambda c: c.update(zero_reason="cheap"),
                   lambda c: c.update(value=3.5), lambda c: c.update(basis="observed", status="verified")):  # fmt: skip
        bad = json.loads(runner.canonical(doc))
        mutate(bad["execution"]["commission_per_lot_round_turn"])
        with pytest.raises(runner.RunError) as error:
            runner.load_costs_v2(runner.canonical(bad))
        assert error.value.code == "invalid_costs"


def test_raw_costs_v2_bytes_are_unchanged_by_the_standard_rule() -> None:
    com = json.loads(costs_v2())["execution"]["commission_per_lot_round_turn"]
    assert "zero_reason" not in com and com["value"] == 7.0


def test_costs_v2_is_closed_canonical_and_never_lowers_a_cost() -> None:
    raw = costs_v2()
    doc = json.loads(raw)
    with pytest.raises(runner.RunError, match="canonical"):
        runner.load_costs_v2(json.dumps(doc, indent=1).encode())
    assert runner.load_costs_v2(raw).sha256 == runner.sha256(raw)
    mutations: list[Callable[[dict[str, Any]], Any]] = [
        lambda d: d.update(extra=1), lambda d: d.pop("swap"),
        lambda d: d["scenario"].update(spread_multiplier=0.5),
        lambda d: d["execution"]["commission_per_lot_round_turn"].update(value=0),
        lambda d: d["execution"]["latency_ms"].update(simulated=True),
        lambda d: d["spread_model"]["buckets"].pop("asia"),
        lambda d: d["cost_profile"].update(sha256="x"), lambda d: d.update(timezone_rule="mars"),
    ]  # fmt: skip
    for mutate in mutations:
        bad = json.loads(raw)
        mutate(bad)
        with pytest.raises(runner.RunError) as error:
            runner.load_costs_v2(runner.canonical(bad))
        assert error.value.code == "invalid_costs"
    unavailable = json.loads(raw)
    unavailable["spread_model"]["buckets"]["asia"] = {"value": None, "basis": "unavailable"}
    with pytest.raises(runner.RunError, match="spread_bucket_unavailable"):
        runner.load_costs_v2(runner.canonical(unavailable))
    with pytest.raises(runner.RunError, match="cost_profile_mismatch"):
        runner.build_costs_v2(PROFILE, key="cp-0001", version=1, profile_sha256="0" * 64, scenario="base",
                              timezone_rule="fixed_utc", contract=CONTRACT)  # fmt: skip
    gap = {**PROFILE, "spread_by_session": {**PROFILE["spread_by_session"],
                                            "asia": {"value": None, "basis": "unavailable"}}}  # fmt: skip
    with pytest.raises(runner.RunError, match="spread_bucket_unavailable"):
        runner.build_costs_v2(gap, key="cp-0001", version=1, profile_sha256=runner.sha256(runner.canonical(gap)),
                              scenario="base", timezone_rule="fixed_utc", contract=CONTRACT)  # fmt: skip
    stressed = runner.load_costs_v2(costs_v2("combined_stress")).engine_costs()
    assert stressed.slippage == pytest.approx(
        0.06
    ) and stressed.commission_per_lot == pytest.approx(8.4)
    assert stressed.spread_model is not None and stressed.spread_model.sessions[
        "asia"
    ] == pytest.approx(0.70)


# ---------------------------------------------------------------------------- costs/1 byte for byte
#: the costs/1 results computed BEFORE the external-data change (2026-12-03): result sha256 without engine_sha256
GOLDEN_V1: dict[str, tuple[dict[str, Any], str]] = {
    "simple": ({"simple": True}, "277518f17be9de4c860f8e63e16d24dc45984453cd0f2a3e6eea8b98581af3a1"),
    "v0.3": ({}, "8824e23e12812ae1801bbaad0a7b31e8bf675c95ba4753db5125978edcd4e6ed"),
    "window": ({"simple": True, "window": {"start": "2026-08-05T00:00:00+00:00",
                                           "end": "2026-08-07T12:00:00+00:00"}},
               "23c1e70efb2435579be4094dd9925a84aeaeba37804a22b2d2ee40eef59d2ba0"),
}  # fmt: skip
V1_KEYS = {"format", "job_sha256", "kind", "strategy_version", "dataset", "cost_model", "window", "holdout_boundary",
           "bars", "trades", "net", "skipped", "result_digest", "engine_sha256", "trades_sha256", "trade_list"}  # fmt: skip


@pytest.mark.parametrize("case", sorted(GOLDEN_V1))
def test_costs_v1_results_are_byte_identical_to_the_earlier_engine(case: str) -> None:
    kw, want = GOLDEN_V1[case]
    i = inputs(**kw)
    out = runner.run_backtest(i["job"], i["strategy"], i["dataset"], i["costs"])
    assert set(out) == V1_KEYS and out["format"] == runner.RESULT_FORMAT
    out.pop("engine_sha256")
    assert runner.result_sha256(out) == want


def test_the_validator_still_reproduces_a_costs_v1_and_a_costs_v2_record() -> None:
    for i in (inputs(simple=True), job_for(thirdparty_bytes(START), costs_v2())):
        result = run(i)
        files = {"job.json": runner.canonical(i["job"]), "strategy.json": i["strategy"], "dataset.csv": i["dataset"],
                 "costs.json": i["costs"],
                 "expected.json": runner.canonical({"result": result, "result_sha256": runner.result_sha256(result)})}  # fmt: skip
        assert validator.validate(files, apply_limits=False)["verdict"] == "reproduced"


# ---------------------------------------------------------------------------- data gaps
NY_MONDAY_10 = datetime(2019, 2, 4, 15, 0, tzinfo=UTC)  # 10:00 New York (EST)


def test_unsupported_gaps_exclude_the_daily_break_and_the_weekend() -> None:
    step = timedelta(minutes=5)
    break_lo = datetime(
        2019, 2, 4, 21, 55, tzinfo=UTC
    )  # 16:55 New York, the last bar before the break
    assert engine.missing_open_minutes(break_lo, break_lo + timedelta(minutes=65), step) == 0
    friday = datetime(2019, 2, 8, 21, 55, tzinfo=UTC)  # Friday 16:55 New York -> Sunday 18:00
    assert engine.missing_open_minutes(friday, datetime(2019, 2, 10, 23, 0, tzinfo=UTC), step) == 0
    summer = datetime(2019, 7, 1, 20, 55, tzinfo=UTC)  # 16:55 New York in EDT
    assert engine.missing_open_minutes(summer, summer + timedelta(minutes=65), step) == 0
    assert (
        engine.missing_open_minutes(NY_MONDAY_10, NY_MONDAY_10 + timedelta(minutes=35), step) == 30
    )
    assert (
        engine.missing_open_minutes(NY_MONDAY_10, NY_MONDAY_10 + timedelta(minutes=30), step) == 25
    )
    early = datetime(2019, 2, 4, 21, 25, tzinfo=UTC)  # 16:25 New York: the break taken 30 min early
    assert engine.missing_open_minutes(early, early + timedelta(minutes=95), step) == 30
    assert engine.UNSUPPORTED_GAP_MINUTES == 30


def _gapped(
    ohlc: list[tuple[float, float, float, float]], after: int, minutes: int
) -> list[engine.Bar]:
    bars = bars_from(ohlc, start=NY_MONDAY_10)
    shift = timedelta(minutes=minutes)
    return [b if k <= after else engine.Bar(b.time + shift, b.open, b.high, b.low, b.close, b.spread)
            for k, b in enumerate(bars)]  # fmt: skip


def test_no_entry_across_an_unsupported_gap() -> None:
    bars = _gapped(
        [*warm(), UP, FLAT, FLAT], after=3, minutes=60
    )  # signal at bar 3, fill bar 4 after the gap
    legacy = engine.run(simple_spec(), bars, GOLD, engine.Costs())
    assert len(legacy.trades) == 1  # the legacy path (costs/1) is unchanged
    out = engine.run(simple_spec(), bars, GOLD, engine.Costs(), reject_unsupported_gaps=True)
    assert out.trades == [] and out.skipped["gap_blocked_entries"] == 1
    short = _gapped([*warm(), UP, FLAT, FLAT], after=3, minutes=25)  # 25 open minutes: supported
    assert (
        len(
            engine.run(
                simple_spec(), short, GOLD, engine.Costs(), reject_unsupported_gaps=True
            ).trades
        )
        == 1
    )


def test_an_open_position_across_an_unsupported_gap_rejects_the_simulation() -> None:
    bars = _gapped(
        [*warm(), UP, FLAT, FLAT, FLAT], after=4, minutes=60
    )  # entry at bar 4, the gap follows it
    with pytest.raises(engine.GapRejected) as rejected:
        engine.run(simple_spec(), bars, GOLD, engine.Costs(), reject_unsupported_gaps=True)
    assert rejected.value.open_minutes == 60
    weekend = bars_from([*warm(), UP, FLAT], start=datetime(2019, 2, 8, 21, 40, tzinfo=UTC))
    weekend += bars_from([FLAT], start=datetime(2019, 2, 10, 23, 0, tzinfo=UTC))
    held = engine.run(simple_spec(exits={"atr": "atr2", "stop_loss_atr": 1.0, "take_profit_atr": 1.0}), weekend,
                      GOLD, engine.Costs(), reject_unsupported_gaps=True)  # fmt: skip
    assert (
        held.trades and held.trades[0].reason == "boundary"
    )  # the weekend closure is not a data gap


def test_the_runner_records_gaps_rejects_open_positions_and_never_fabricates_a_fill() -> None:
    outcomes = set()
    for k in range(400, 404):  # the gap after bar k; a 3-bar holding cycle covers every phase
        data = thirdparty_bytes(START, constant=True, hole=(k, 120))
        i = job_for(
            data,
            costs_v2(),
            {"start": "2019-02-04T12:00:00+00:00", "end": "2019-02-08T12:00:00+00:00"},
        )
        try:
            out = run(i)
        except runner.RunError as error:
            assert error.code == "gap_open_position"
            outcomes.add("rejected")
            continue
        assert out["data_gaps"]["unsupported_gaps_in_window"] == 1
        gap_at = out["data_gaps"]["first_in_window"][0]
        for t in out["trade_list"]:  # no trade spans the gap
            assert (t["exit_time"] < gap_at) or (t["entry_time"] >= gap_at)
        outcomes.add("blocked" if out["data_gaps"]["entries_blocked"] else "clean")
    assert {"rejected", "blocked"} <= outcomes


# ---------------------------------------------------------------------------- OD-18 spans
@pytest.mark.parametrize(("start", "window", "code"), [
    (datetime(2017, 11, 6, tzinfo=UTC), {"start": "2017-11-08T00:00:00+00:00", "end": "2017-11-10T00:00:00+00:00"},
     "unclassified_refused"),
    (datetime(2021, 12, 29, tzinfo=UTC), {"start": "2021-12-30T00:00:00+00:00", "end": "2021-12-30T20:00:00+00:00"},
     "unclassified_refused"),  # the window is D, the dataset runs into the D/V embargo (U)
    (datetime(2022, 2, 7, tzinfo=UTC), {"start": "2022-02-09T00:00:00+00:00", "end": "2022-02-11T00:00:00+00:00"},
     "validation_span_refused"),
    (datetime(2023, 12, 26, tzinfo=UTC), {"start": "2024-01-02T00:00:00+00:00", "end": "2024-01-04T00:00:00+00:00"},
     "validation_span_refused"),  # the window is D (factory IS) but the warm-up is V
])  # fmt: skip
def test_datasets_touching_u_or_v_are_refused_as_a_whole(start: datetime, window: dict[str, str], code: str,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    def never(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("a refused dataset reached the engine")

    monkeypatch.setattr(engine, "run", never)
    assert refused(job_for(thirdparty_bytes(start, n=600), costs_v2(), window)) == code


def test_the_costs_v1_path_is_span_checked_too() -> None:
    data, _ = export_bytes(n=600, end_utc=datetime(2017, 6, 2, 20, 0, tzinfo=UTC))
    strategy, version = strategy_bytes(simple=True)
    job = {"format": "techi-research-job/1", "kind": "backtest", "strategy_version": version,
           "dataset": runner.sha256(data), "cost_model": runner.sha256(COSTS), "seed": 1,
           "window": {"start": "2017-06-02T00:00:00+00:00", "end": "2017-06-02T12:00:00+00:00"}}  # fmt: skip
    assert (
        refused({"job": job, "strategy": strategy, "dataset": data, "costs": COSTS})
        == "unclassified_refused"
    )
    hold = inputs(end=datetime(2026, 8, 10, 0, 30, tzinfo=UTC),
                  window={"start": "2026-08-08T00:00:00+00:00", "end": "2026-08-09T00:00:00+00:00"})  # fmt: skip
    assert refused(hold) == "holdout_refused"


def test_the_validator_development_path_never_reads_v_even_as_warm_up() -> None:
    i = job_for(thirdparty_bytes(datetime(2023, 12, 26, tzinfo=UTC)), costs_v2(),
                {"start": "2024-01-02T00:00:00+00:00", "end": "2024-01-04T00:00:00+00:00"})  # fmt: skip
    files = {"job.json": runner.canonical(i["job"]), "strategy.json": i["strategy"], "dataset.csv": i["dataset"],
             "costs.json": i["costs"], "expected.json": b'{"result":{},"result_sha256":"x"}'}  # fmt: skip
    body = validator.validate(files, apply_limits=False)
    assert body["span"]["span_class"] == "D"  # the window alone looks like development data ...
    assert (
        body["verdict"] == "refused" and body["detail"] == "validation_span_refused"
    )  # ... the warm-up is V
    assert (
        refused(i, purpose="validation") == "validation_not_eligible"
    )  # the V candidate is reserved
    assert refused(i, purpose="other") == "invalid_purpose"


# ---------------------------------------------------------------------------- techi-strategy/2 hooks (stubs)
@pytest.fixture
def primitives(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    module = types.ModuleType("maq_api.factory.primitives")
    module.calls = []  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "maq_api.factory.primitives", module)
    import maq_api.factory

    monkeypatch.setattr(maq_api.factory, "primitives", module, raising=False)
    return module


def _spec_with(base: StrategySpec, **parts: Any) -> Any:
    fields = {k: getattr(base, k) for k in ("indicators", "entries", "exits", "risk", "filters", "costs",
                                            "timeframe")}  # fmt: skip
    return SimpleNamespace(**{**fields, **parts})


def test_v1_specifications_never_import_the_primitives(monkeypatch: pytest.MonkeyPatch) -> None:
    bars = bars_from([*warm(), UP, FLAT, FLAT, FLAT, UP, FLAT, FLAT, FLAT])
    before = engine.run(simple_spec(), bars, GOLD, engine.Costs()).digest()
    monkeypatch.setitem(sys.modules, "maq_api.factory.primitives", None)  # any import would fail
    after = engine.run(simple_spec(), bars, GOLD, engine.Costs())
    assert after.trades and after.digest() == before


def test_unknown_indicator_kinds_delegate_to_the_primitives(primitives: types.ModuleType) -> None:
    def compute_indicator(
        ind: Any, times: Any, prices: Any, values: Any, rule: str, **kw: Any
    ) -> tuple[list[float], int]:
        primitives.calls.append(
            (ind.kind, len(times), sorted(prices), sorted(values), rule, kw["bar_minutes"])
        )
        return [p - 100.0 for p in prices["close"]], 3

    primitives.compute_indicator = compute_indicator  # type: ignore[attr-defined]
    base = simple_spec()
    cond = SimpleNamespace(op="gt", left="d1", right=0.1, low=None, high=None, bounds=None)
    spec = _spec_with(base, indicators={**base.indicators, "d1": SimpleNamespace(kind="diff", source="atr2")},
                      entries=[SimpleNamespace(side="buy", all=[cond])])  # fmt: skip
    bars = bars_from([*warm(), UP, FLAT, FLAT, FLAT])
    out = engine.run(spec, bars, GOLD, engine.Costs(timezone_rule="fixed_+02"))
    assert primitives.calls == [
        ("diff", 7, ["close", "high", "low", "open"], ["atr2"], "fixed_+02", 5)
    ]
    assert len(out.trades) == 1 and out.trades[0].signal_index == 3


def test_a_closed_time_window_blocks_entries(primitives: types.ModuleType) -> None:
    seen: list[datetime] = []

    def time_window_open(window: Any, utc: datetime, rule: str) -> bool:
        seen.append(utc)
        return bool(window.open)

    primitives.time_window_open = time_window_open  # type: ignore[attr-defined]
    base = simple_spec()
    bars = bars_from([*warm(), UP, FLAT, FLAT, FLAT])
    filters = SimpleNamespace(time_window=SimpleNamespace(open=False), rollover=None,
                              weekend_close_buffer_minutes=None, spread_gate=None)  # fmt: skip
    closed = engine.run(_spec_with(base, filters=filters), bars, GOLD, engine.Costs())
    assert closed.trades == [] and closed.skipped["time_window"] == 1 and seen == [bars[4].time]
    filters.time_window = SimpleNamespace(open=True)
    opened = engine.run(_spec_with(base, filters=filters), bars, GOLD, engine.Costs())
    assert opened.digest() == engine.run(base, bars, GOLD, engine.Costs()).digest()


def test_an_at_time_exit_closes_at_the_next_bar_open(primitives: types.ModuleType) -> None:
    def at_time_exit_due(exit_at: Any, entry: datetime, utc: datetime, rule: str) -> bool:
        return utc >= entry + timedelta(minutes=exit_at.after_minutes)

    primitives.at_time_exit_due = at_time_exit_due  # type: ignore[attr-defined]
    base = simple_spec()
    exits = SimpleNamespace(atr="atr2", stop_loss_atr=1.0, take_profit_atr=1.0, max_bars=None,
                            at_time=SimpleNamespace(after_minutes=10))  # fmt: skip
    bars = bars_from([*warm(), UP, FLAT, FLAT, FLAT, FLAT])
    out = engine.run(_spec_with(base, exits=exits), bars, GOLD, engine.Costs())
    (trade,) = out.trades
    assert trade.reason == "at_time" and trade.exit_index == trade.entry_index + 2
    assert trade.exit_price == bars[trade.exit_index].open


def test_a_session_clock_strategy_needs_a_verified_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(StrategySpec, "requires_session_clock", lambda self: True, raising=False)
    i = job_for(thirdparty_bytes(START), costs_v2())
    assert run(i)["trades"] > 0  # an approved clock rule is a verified clock
    real = runner.check_third_party_clock
    monkeypatch.setattr(
        runner, "check_third_party_clock", lambda meta: {**real(meta), "clock_verified": False}
    )
    assert refused(i) == "clock_unverified"


# ---------------------------------------------------------------------------- resource limits
def test_broker_limits_default_to_the_development_job_and_are_bounded() -> None:
    assert broker.limits_from_manifest(None) == broker.Limits(1.0, 2048, 64, 900, 900)
    custom = broker.limits_from_manifest({"format": "techi-research-limits/1", "cpus": 2, "memory_mb": 3072,
                                          "wall_seconds": 1200})  # fmt: skip
    assert custom == broker.Limits(2.0, 3072, 64, 1200, 900)
    for bad, code in (({"cpus": 4}, "limit_above_bound"), ({"pids": 1000}, "limit_above_bound"),
                      ({"wall_seconds": 7200}, "limit_above_bound"), ({"memory_mb": 0}, "invalid_limits"),
                      ({"cpu_seconds": 1.5}, "invalid_limits"), ({"network": "host"}, "invalid_limits")):  # fmt: skip
        with pytest.raises(broker.BrokerError, match=code):
            broker.limits_from_manifest({"format": "techi-research-limits/1", **bad})
    with pytest.raises(broker.BrokerError, match="invalid_limits"):
        broker.limits_from_manifest({"cpus": 1})
    command = broker.container_command(
        "sha256:" + "e" * 64, Path("/i"), Path("/o"), limits=custom, name="n1"
    )
    text = " ".join(command)
    assert (
        "--cpus 2 --memory 3072m --memory-swap 3072m --pids-limit 64 --ulimit cpu=900:900" in text
    )
    assert "--name n1" in text and "--network none" in text
    default = " ".join(broker.container_command("sha256:" + "e" * 64, Path("/i"), Path("/o")))
    assert (
        "--cpus 1 --memory 2048m --memory-swap 2048m --pids-limit 64 --ulimit cpu=900:900"
        in default
    )


def test_the_broker_subprocess_timeout_matches_the_wall_limit(tmp_path: Path,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from .test_research_engine_runner import store_for

    i = inputs(simple=True)
    spec = jobs.parse_spec(i["job"])
    assert isinstance(spec, jobs.BacktestJob)
    store = store_for(tmp_path, i)
    calls: list[tuple[list[str], Any]] = []

    def fake(args: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        calls.append((list(args), kw.get("timeout")))
        if args[:2] == ["docker", "kill"]:
            return subprocess.CompletedProcess(args, 0, "", "")
        if "slow" in calls[0][0][calls[0][0].index("--name") + 1] or len(calls) > 99:
            raise subprocess.TimeoutExpired(args, kw["timeout"])
        out = next(a for a in args if a.endswith(":/out:rw")).split(":")[0]
        Path(out, "result.json").write_bytes(runner.canonical({"error": "x", "detail": "stub"}))
        return subprocess.CompletedProcess(args, runner.EXIT_REFUSED, "", "")

    monkeypatch.setattr("research_engine.broker.subprocess.run", fake)
    limits = broker.limits_from_manifest({"format": "techi-research-limits/1", "wall_seconds": 600})
    assert broker.execute(spec, store, image="sha256:" + "e" * 64, limits=limits)["error"] == "x"
    assert calls[0][1] == 600 and "--ulimit" in calls[0][0]
    calls.clear()
    monkeypatch.setattr("research_engine.broker.secrets.token_hex", lambda _n: "slow")
    with pytest.raises(broker.BrokerError, match="timeout"):
        broker.execute(spec, store, image="sha256:" + "e" * 64)
    assert calls[0][1] == 900 and calls[1][0][:2] == ["docker", "kill"]
    assert calls[1][0][2] == calls[0][0][calls[0][0].index("--name") + 1]


def test_validator_limits_are_bounded() -> None:
    files = dict.fromkeys(validator.INPUTS, b"{}")
    body = validator.validate(files, apply_limits=False, limits={"memory_bytes": 8 * 1024**3})
    assert body["verdict"] == "refused" and body["detail"] == "limit_above_bound"
    assert validator.DEFAULT_LIMITS == {
        "wall_seconds": 900,
        "cpu_seconds": 900,
        "memory_bytes": 2 * 1024**3,
    }


# ---------------------------------------------------------------------------- techi-strategy/2 (real primitives)
def v2_spec(**extra: Any) -> StrategySpec:
    """A techi-strategy/2 version: BUY when close - open > 0 (diff), entries 08:00-16:00 London, exit 16:30 London."""
    data = simple_spec().model_dump(mode="json", exclude_none=True)
    data["format"] = "techi-strategy/2"
    data["indicators"]["co"] = {
        "kind": "diff",
        "period": 1,
        "source": "close",
        "subtrahend": "open",
    }
    data["entries"] = [{"side": "buy", "all": [{"op": "gt", "left": "co", "right": 0.0}]}]
    data["exits"] = {"atr": "atr2", "stop_loss_atr": 3.0, "take_profit_atr": 3.0,
                     "at_time": {"clock": "london", "time": "16:30"}}  # fmt: skip
    data["filters"] = {"time_window": [{"clock": "london", "start": "08:00", "end": "16:00"}]}
    for key, value in extra.items():
        data[key] = {**data[key], **value}
    return StrategySpec.model_validate(data)


def test_a_techi_strategy_2_version_runs_through_the_hooks_with_the_real_primitives() -> None:
    spec = v2_spec()
    assert spec.requires_session_clock() and spec.v2_features()
    out = run(job_for(thirdparty_bytes(START), costs_v2(), spec=spec))
    assert out["trades"] > 0 and out["skipped"].get("time_window", 0) > 0
    for t in out["trade_list"]:
        entry = datetime.fromisoformat(t["entry_time"])
        assert 8 * 60 <= entry.hour * 60 + entry.minute < 16 * 60  # London = UTC in February
        assert t["exit_reason"] in ("stop", "target", "stop_gap", "time", "at_time", "boundary")
    timed = [t for t in out["trade_list"] if t["exit_reason"] == "at_time"]
    assert timed and all(t["exit_time"][11:16] == "16:30" for t in timed)
    v1_like = run(job_for(thirdparty_bytes(START), costs_v2()))
    assert v1_like["result_digest"] != out["result_digest"]


def test_an_element_the_engine_does_not_know_is_refused_before_any_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = v2_spec()
    monkeypatch.setattr(StrategySpec, "v2_features", lambda self: ["exits.trailing_atr"])

    def no_parse(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("the dataset was parsed for an unsupported strategy")

    monkeypatch.setattr("research_engine.runner.mt5_export.parse", no_parse)
    assert refused(job_for(thirdparty_bytes(START), costs_v2(), spec=spec)) == (
        "unsupported_strategy_feature"
    )
    with pytest.raises(engine.UnsupportedFeature, match="trailing_atr"):
        engine.run(spec, bars_from([*warm(), UP, FLAT]), GOLD, engine.Costs())


def bracket_spec(**exits: Any) -> StrategySpec:
    data = simple_spec().model_dump(mode="json", exclude_none=True)
    data["format"] = "techi-strategy/2"
    data["indicators"]["lo3"] = {"kind": "lowest", "period": 3, "source": "low"}
    data["indicators"]["hi3"] = {"kind": "highest", "period": 3, "source": "high"}
    data["exits"] = {"atr": "atr2", "stop_loss_atr": 0.1, "stop_level": {"buy": "lo3"},
                     "take_profit_r": 2.0, "max_bars": 3, **exits}  # fmt: skip
    return StrategySpec.model_validate(data)


BRACKET_BARS = [
    *warm(),
    UP,
    FLAT,
    FLAT,
    FLAT,
]  # signal at bar 3 (ATR 1.0, lo3 99.5); fill 100.2 at bar 4


def test_a_structural_stop_and_an_r_target_come_from_the_bracket() -> None:
    (trade,) = engine.run(bracket_spec(), bars_from(BRACKET_BARS), GOLD, engine.Costs()).trades
    assert trade.entry_price == pytest.approx(100.2)
    assert trade.stop == pytest.approx(99.4)  # lo3 - 0.1 x ATR
    assert trade.target == pytest.approx(100.2 + 2.0 * 0.8)  # 2 R of the 0.8 stop distance
    assert trade.volume == pytest.approx(1.25)  # risk sized on the bracket distance


@pytest.mark.parametrize(("exits", "reason"), [
    ({"min_stop_distance": 1.0}, "stop_below_floor"),
    ({"max_stop_distance": {"factor": 0.5, "of": "atr2"}}, "stop_above_cap"),
    ({"stop_level": {"buy": "hi3"}}, "stop_wrong_side"),
])  # fmt: skip
def test_a_stop_outside_the_floor_or_cap_skips_the_trade_never_resizes(
    exits: dict[str, Any], reason: str
) -> None:
    out = engine.run(bracket_spec(**exits), bars_from(BRACKET_BARS), GOLD, engine.Costs())
    assert out.trades == [] and out.skipped == {reason: 1}
    ok = engine.run(
        bracket_spec(min_stop_distance=0.5), bars_from(BRACKET_BARS), GOLD, engine.Costs()
    )
    assert len(ok.trades) == 1


B3 = REPO / "docs" / "phase-3" / "b3" / "strategies"
B3_FILES = sorted(p.name for p in B3.glob("*.yaml"))
B3_WINDOW = {"start": "2019-02-11T00:00:00+00:00", "end": "2019-02-15T00:00:00+00:00"}


@pytest.fixture(scope="module")
def b3_m1() -> bytes:
    """Five synthetic weeks of M1 bars (the H1 EMA50 of H3 needs about 500 H1 buckets of warm-up)."""
    return thirdparty_bytes(datetime(2019, 1, 7, tzinfo=UTC), n=50_000, minutes=1)


def _b3(name: str) -> StrategySpec:
    import yaml

    from maq_api.factory.spec import load

    return load(yaml.safe_load((B3 / name).read_text()))


def test_the_frozen_b3_files_are_all_present() -> None:
    assert len(B3_FILES) == 6 and {n.split("-")[3] for n in B3_FILES} == {"H1", "H3", "H5"}


@pytest.mark.parametrize("name", B3_FILES)
def test_every_frozen_b3_spec_loads_and_executes_on_synthetic_bars(name: str, b3_m1: bytes) -> None:
    """Execution only (synthetic random-walk bars): no market data, no performance claim."""
    spec = _b3(name)
    i = job_for(b3_m1, costs_v2(), B3_WINDOW, spec=spec)
    out = run(i)
    assert out["format"] == runner.RESULT_FORMAT_V2
    assert out["dataset_provenance"]["aggregation"]["target"] == spec.timeframe
    assert runner.canonical(run(i)) == runner.canonical(out)
    if spec.format == "techi-strategy/2":
        assert out["trades"] > 0  # the strategy/2 elements were exercised


def test_once_per_allows_one_entry_per_leg_anchor(b3_m1: bytes) -> None:
    from maq_api.factory import primitives

    spec = _b3("SF-XAU-B3-H3-SPB.v0.1.yaml")
    export = runner.mt5_export.parse(b3_m1, formats=(runner.mt5_export.FORMAT_THIRD_PARTY,))  # type: ignore[attr-defined]
    bars, _ = backtest.aggregate_m1(runner.third_party_bars(export), "M5")
    costs = runner.load_costs_v2(costs_v2()).engine_costs()
    contract = runner.load_costs_v2(costs_v2()).contract()
    out = engine.run(spec, bars, contract, costs, start=len(bars) // 2)
    prices = {f: [getattr(b, f) for b in bars] for f in engine.PRICE_FIELDS}
    for entry in spec.entries:
        assert entry.once_per is not None
        anchors = primitives.leg_anchors(spec.indicators[entry.once_per], prices)
        used = [anchors[t.signal_index] for t in out.trades if t.side == entry.side]
        assert None not in used and len(used) == len(set(used))
    assert out.skipped.get("once_per", 0) >= 1
    free = spec.model_copy(
        update={"entries": [e.model_copy(update={"once_per": None}) for e in spec.entries]}
    )
    without = engine.run(free, bars, contract, costs, start=len(bars) // 2)
    assert without.digest() != out.digest() and "once_per" not in without.skipped


# ---------------------------------------------------------------------------- M1 -> M5 / M15 / H1 aggregation
def spec_on(timeframe: str) -> StrategySpec:
    data = simple_spec().model_dump(mode="json", exclude_none=True)
    return StrategySpec.model_validate({**data, "timeframe": timeframe})


def m1_bars(start: datetime, n: int, skip: Collection[int] = ()) -> list[engine.Bar]:
    out = []
    for k in range(n):
        if k not in skip:
            o = 2000.0 + k
            out.append(
                engine.Bar(
                    start + timedelta(minutes=k), o, o + 0.5 + k % 3, o - 0.25 - k % 2, o + 0.1, 0.0
                )
            )
    return out


def test_a_complete_bucket_takes_first_open_extremes_and_last_close() -> None:
    bars = m1_bars(NY_MONDAY_10, 15)
    out, prov = backtest.aggregate_m1(bars, "M5")
    assert [b.time for b in out] == [NY_MONDAY_10 + timedelta(minutes=5 * k) for k in range(3)]
    first = out[0]
    assert (first.open, first.close) == (bars[0].open, bars[4].close)
    assert first.high == max(b.high for b in bars[:5]) and first.low == min(b.low for b in bars[:5])
    assert prov["method"] == backtest.M1_METHOD and prov["source_timeframe"] == "M1"
    assert prov["complete_buckets"] == 3 and prov["dropped_incomplete"] == 0
    (h15,), _ = backtest.aggregate_m1(bars, "M15")
    assert (h15.open, h15.close, h15.high) == (
        bars[0].open,
        bars[-1].close,
        max(b.high for b in bars),
    )
    with pytest.raises(backtest.BacktestError):
        backtest.aggregate_m1(bars, "M30")


def test_a_partial_bucket_is_dropped_never_filled() -> None:
    out, prov = backtest.aggregate_m1(m1_bars(NY_MONDAY_10, 15, skip={7}), "M5")
    assert [b.time.minute for b in out] == [0, 10]  # the 15:05 bucket lacks 15:07: dropped
    assert prov["dropped_incomplete"] == 1
    assert prov["first_dropped"] == [
        {"bucket_utc": "2019-02-04T15:05:00+00:00", "m1_bars": 4, "needed": 5}
    ]
    late = m1_bars(NY_MONDAY_10 + timedelta(minutes=2), 13)  # starts and ends inside a bucket
    assert [b.time.minute for b in backtest.aggregate_m1(late, "M5")[0]] == [5, 10]


def test_aggregation_never_looks_ahead() -> None:
    full, _ = backtest.aggregate_m1(m1_bars(NY_MONDAY_10, 600), "M15")
    for cut in (1, 14, 15, 16, 299, 300, 451):
        prefix, _ = backtest.aggregate_m1(m1_bars(NY_MONDAY_10, cut), "M15")
        assert (
            prefix == full[: cut // 15]
        )  # a bucket is emitted only once complete, and never changes later


def test_dropped_buckets_feed_the_gap_rule() -> None:
    step = timedelta(minutes=5)
    one, _ = backtest.aggregate_m1(m1_bars(NY_MONDAY_10, 60, skip={12}), "M5")
    assert (
        engine.unsupported_gaps(one, step) == {}
    )  # one dropped M5 bucket: 5 minutes missing, supported
    six, _ = backtest.aggregate_m1(m1_bars(NY_MONDAY_10, 60, skip={7, 12, 17, 22, 27, 32}), "M5")
    assert list(engine.unsupported_gaps(six, step).values()) == [
        30
    ]  # six dropped buckets: unsupported


def test_third_party_m1_runs_m5_and_m15_strategies_deterministically() -> None:
    data = thirdparty_bytes(START, n=7000, minutes=1)
    for timeframe, minutes in (("M5", 5), ("M15", 15)):
        i = job_for(data, costs_v2(), spec=spec_on(timeframe))
        a, b = run(i), run(i)
        assert runner.canonical(a) == runner.canonical(b) and a["trades"] > 0
        agg = a["dataset_provenance"]["aggregation"]
        assert (agg["method"], agg["source_timeframe"], agg["target"]) == (
            backtest.M1_METHOD,
            "M1",
            timeframe,
        )
        assert agg["source_bars_read"] == 7000
        assert agg["dropped_incomplete"] == int(
            7000 % minutes != 0
        )  # only a trailing, unfinished bucket
        assert all(
            datetime.fromisoformat(t["entry_time"]).minute % minutes == 0 for t in a["trade_list"]
        )
    m5_direct = run(job_for(thirdparty_bytes(START), costs_v2()))
    assert m5_direct["dataset_provenance"]["aggregation"] is None


def test_m1_gaps_reach_the_engine_as_missing_time_and_spans_are_checked_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = {"start": "2019-02-04T12:00:00+00:00", "end": "2019-02-08T12:00:00+00:00"}
    holes = {
        k for k in range(3000, 3060) if k % 5 == 2
    }  # one minute missing in 12 consecutive M5 buckets
    outcome = []
    for shift in range(4):
        data = thirdparty_bytes(
            START, n=7000, minutes=1, constant=True, skip={k + 5 * shift for k in holes}
        )
        try:
            out = run(job_for(data, costs_v2(), window))
        except runner.RunError as error:
            assert error.code == "gap_open_position"
            outcome.append("rejected")
            continue
        assert out["dataset_provenance"]["aggregation"]["dropped_incomplete"] == 12
        assert out["data_gaps"]["unsupported_gaps_in_window"] == 1
        outcome.append("blocked" if out["data_gaps"]["entries_blocked"] else "clean")
    assert "rejected" in outcome and ("blocked" in outcome or "clean" in outcome)

    def never(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("aggregation ran before the span check")

    monkeypatch.setattr(backtest, "aggregate_m1", never)
    early = thirdparty_bytes(datetime(2017, 11, 6, tzinfo=UTC), n=7000, minutes=1)
    u_window = {"start": "2017-11-08T00:00:00+00:00", "end": "2017-11-09T00:00:00+00:00"}
    assert refused(job_for(early, costs_v2(), u_window)) == "unclassified_refused"
