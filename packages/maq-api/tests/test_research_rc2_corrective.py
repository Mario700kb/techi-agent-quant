"""v03.9.3-rc2: B3 campaign rc-0002 corrective release (synthetic fixtures only; no market data, no paid call).

Covers the three root causes and their consequences: timeframe resolution (mixed-timeframe campaigns, M5 -> M15 /
M1 -> M5 / M15 / H1 aggregation and its provenance, refusal before scheduling), the documented IC Markets holiday
closures (scheduled closure vs genuine missing data, positions across a closure), campaign outcome semantics
(complete / completed with technical errors / incomplete; legacy outcomes re-read, never rewritten), the linked
recovery of failed jobs (successful evidence preserved, trial accounting V2) and technical failures kept out of
learning.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from maq_api.db.models import ResearchEvidence, ResearchJob
from maq_api.factory import mt5_export, registry
from maq_api.factory.spec import StrategySpec
from maq_api.factory.timezone import to_utc
from maq_api.research import campaigns, datasets, evidence, importer, jobs, resolution, trial_ledger
from maq_api.services import config_versions as cv
from maq_api.services import research_datasets
from maq_api.services import research_experiments as exps
from research_engine import broker, engine, holidays, runner
from tests.auth_support import PASSWORD, fresh_code

from . import test_research_campaigns as _rc
from .test_factory_evidence import export_bytes
from .test_research_campaigns import _ctx, _spec, _start, _state, _tick, _work
from .test_research_engine_engine import FLAT, GOLD, UP, bars_from, simple_spec, warm
from .test_research_engine_external import costs_v2, job_for, run, thirdparty_bytes

lab = _rc.lab  # the synthetic campaign fixture (two strategies, D datasets, staged cost documents)

NY = ZoneInfo("America/New_York")
MEMORIAL = (datetime(2024, 5, 27, 18, 30, tzinfo=UTC), datetime(2024, 5, 27, 22, 0, tzinfo=UTC))


def _m15(spec: StrategySpec | None = None) -> StrategySpec:
    data = (spec or simple_spec()).model_dump(mode="json", exclude_none=True)
    return StrategySpec.model_validate({**data, "timeframe": "M15"})


def _without(
    data: bytes, lo: datetime, hi: datetime, offset: timedelta = timedelta(hours=2)
) -> bytes:
    """Drop the export rows whose UTC open time lies in [lo, hi) (a closure or a genuine hole)."""
    keep = []
    for line in data.decode().splitlines():
        if line and line[0].isdigit():
            t = (
                datetime.strptime(line.split(",")[0], "%Y.%m.%d %H:%M:%S").replace(tzinfo=UTC)
                - offset
            )
            if lo <= t < hi:
                continue
        keep.append(line)
    return ("\n".join(keep) + "\n").encode()


# ---------------------------------------------------------------------------- 1. timeframe resolution
@pytest.mark.parametrize(("kind", "source", "target", "method"), [
    ("mt5_export", "PERIOD_M5", "M5", "native"),
    ("mt5_export", "PERIOD_M5", "M15", "techi-aggregate/1"),
    ("mt5_export", "PERIOD_M5", "H1", "techi-aggregate/1"),
    ("third_party", "PERIOD_M1", "M5", "techi-aggregate-m1/1"),
    ("third_party", "PERIOD_M1", "M15", "techi-aggregate-m1/1"),
    ("third_party", "PERIOD_M1", "H1", "techi-aggregate-m1/1"),
])  # fmt: skip
def test_supported_resolutions(kind: str, source: str, target: str, method: str) -> None:
    assert resolution.resolve(kind, source, target)["method"] == method


@pytest.mark.parametrize(("kind", "source", "target"), [
    ("mt5_export", "PERIOD_M15", "M5"),  # coarser than the strategy
    ("mt5_export", "PERIOD_M5", "M30"),  # no reviewed aggregation
    ("mt5_export", "PERIOD_M5", "H4"),  # broker-dependent H4 alignment
    ("mt5_export", "PERIOD_M1", "M5"),  # MT5 M1 exports are not a reviewed source
    ("third_party", "PERIOD_M5", "M15"),
])  # fmt: skip
def test_unsupported_resolutions_are_refused(kind: str, source: str, target: str) -> None:
    with pytest.raises(resolution.ResolutionError):
        resolution.resolve(kind, source, target)


def _icm(n: int = 1500, end: datetime = datetime(2024, 5, 30, 12, 0, tzinfo=UTC), server: str = "ICMarketsSC-Demo"
         ) -> bytes:  # fmt: skip
    """A synthetic MT5 M5 export (server = UTC + 2 h) whose header names its real interval (registrable)."""
    data = export_bytes(n=n, end_utc=end, server=server)[0].decode()
    rows = [line.split(",")[0] for line in data.splitlines() if line and line[0].isdigit()]
    data = data.replace("# requested_from=2026.11.20 00:00:00", f"# requested_from={rows[0]}")
    data = data.replace(
        "# requested_to=2026.11.23 12:00:00", f"# requested_to={rows[-1]}\n# last_bar={rows[-1]}"
    )
    return data.encode()


def test_an_m15_strategy_runs_on_an_m5_mt5_export_with_full_provenance() -> None:
    data = _icm()
    window = {"start": "2024-05-28T00:00:00+00:00", "end": "2024-05-30T00:00:00+00:00"}
    out = run(job_for(data, costs_v2(rule="fixed_+02"), window, spec=_m15()))
    agg = out["dataset_provenance"]["aggregation"]
    assert (
        agg["method"] == "techi-aggregate/1"
        and agg["target"] == "M15"
        and agg["broker_verified"] is False
    )
    assert agg["source"]["dataset_sha256"] == runner.sha256(data) and len(agg["bars_sha256"]) == 64
    assert (
        agg["resolution"]["mode"] == "aggregate"
        and agg["tick_volume_sum"]["buckets_unavailable"] == 0
    )
    assert out["bars"]["first"].endswith((":00:00Z", ":15:00Z", ":30:00Z", ":45:00Z"))
    assert (
        out["window"]["end"] == "2024-05-30T00:00:00Z"
        and out["bars"]["last"] < "2024-05-30T00:00:00Z"
    )
    same = run(job_for(data, costs_v2(rule="fixed_+02"), window, spec=_m15()))
    assert runner.canonical(out) == runner.canonical(same)  # deterministic


def test_aggregation_ohlc_volume_closed_candles_and_no_fabricated_bars() -> None:
    data = _icm(n=300)
    export = mt5_export.parse(data, formats=(mt5_export.FORMAT,))
    bars, prov = runner.aggregate_export(export, "fixed_+02", "M15")
    utc = [to_utc("fixed_+02", t) for t in export.time]
    first = next(i for i, t in enumerate(utc) if t.minute % 15 == 0)
    b = next(x for x in bars if x.time == utc[first])
    group = range(first, first + 3)
    assert (b.open, b.close) == (export.open[first], export.close[first + 2])
    assert b.high == max(export.high[i] for i in group) and b.low == min(
        export.low[i] for i in group
    )
    assert prov["completeness"].startswith("a bucket is emitted only")
    # one missing M5 bar: its bucket is dropped (never filled), the neighbours are unchanged
    hole = utc[first + 4]
    gapped = mt5_export.parse(
        _without(data, hole, hole + timedelta(minutes=5)), formats=(mt5_export.FORMAT,)
    )
    bars2, prov2 = runner.aggregate_export(gapped, "fixed_+02", "M15")
    assert len(bars2) == len(bars) - 1 and prov2["dropped_gap"] == prov["dropped_gap"] + 1
    assert all(x in bars for x in bars2)
    # closed candles only: a prefix gives the same complete buckets (later bars never change an earlier one)
    prefix = mt5_export.parse(_without(data, utc[first + 7], utc[-1] + timedelta(minutes=5)),
                              formats=(mt5_export.FORMAT,))  # fmt: skip
    bars3, _ = runner.aggregate_export(prefix, "fixed_+02", "M15")
    assert bars3 == [x for x in bars if x.time + timedelta(minutes=15) <= utc[first + 7]]


def test_m1_robustness_data_resolve_to_m5_m15_and_h1() -> None:
    data = thirdparty_bytes(datetime(2019, 2, 4, tzinfo=UTC), n=6000, minutes=1)
    window = {"start": "2019-02-06T00:00:00+00:00", "end": "2019-02-08T00:00:00+00:00"}
    for target in ("M5", "M15", "H1"):
        spec = StrategySpec.model_validate({**simple_spec().model_dump(mode="json", exclude_none=True),
                                            "timeframe": target})  # fmt: skip
        out = run(job_for(data, costs_v2(), window, spec=spec))
        agg = out["dataset_provenance"]["aggregation"]
        assert agg["method"] == "techi-aggregate-m1/1" and agg["target"] == target
        assert "holiday_calendar" not in out["data_gaps"]  # never applied to third-party data


def test_an_unresolvable_timeframe_is_refused_by_the_engine() -> None:
    data = _icm()
    window = {"start": "2024-05-28T00:00:00+00:00", "end": "2024-05-30T00:00:00+00:00"}
    spec = StrategySpec.model_validate({**simple_spec().model_dump(mode="json", exclude_none=True),
                                        "timeframe": "M30"})  # fmt: skip
    with pytest.raises(runner.RunError) as refused:
        run(job_for(data, costs_v2(rule="fixed_+02"), window, spec=spec))
    assert refused.value.code == "timeframe_mismatch"


def _register_icm(client: TestClient, actor: str, data: bytes) -> str:
    with _ctx(client).database.session() as db:
        manifest = datasets.build(
            data, source="synthetic", provenance="test", timezone_rule="fixed_+02"
        )
        research_datasets.register(db, actor, manifest)
        return str(manifest["sha256"])


def test_a_mixed_timeframe_campaign_is_validated_before_scheduling_and_runs(client: TestClient,
                                                                             lab: dict[str, Any]) -> None:  # fmt: skip
    data = _icm(n=1500, end=datetime(2024, 3, 8, 20, 0, tzinfo=UTC))
    dev = _register_icm(client, lab["actor"], data)
    (lab["store"].root / "datasets" / dev).write_bytes(data)
    with _ctx(client).database.session() as db:
        m15, _ = registry.register_spec(
            db, {**_spec("SF-T-M15"), "timeframe": "M15"}, "test", lab["actor"]
        )
        versions = [lab["versions"][0], m15.id]
    key = _start(client, lab, strategies=versions, roles={},
                 development={"dataset": dev, "cost_profile": "cp-0001", "gating_scenario": "base",
                              "stress_scenarios": ["combined_stress"]},
                 robustness={"enabled": False, "dataset": None})  # fmt: skip
    assert _tick(client, lab, key).submitted == 4  # both timeframes planned from ONE dataset
    for _ in range(6):
        _work(client, lab)
        _tick(client, lab, key)
        if _state(client, key)["status"] in campaigns.TERMINAL:
            break
    state = _state(client, key)
    assert state["status"] == "completed" and state["outcome"]["technical_failures"] == []
    runs = state["outcome"]["evaluations"][m15.id]["stages"]["development"]["runs"]
    assert all(r["evidence"] for r in runs) and state["outcome"]["evaluation"] == "complete"
    # the third-party M5 dataset cannot give M15: reported before anything is scheduled, never run
    with _ctx(client).database.session() as db:
        content = {
            **campaigns.latest(db, key)[1],
            "development": {**state["development"], "dataset": lab["dev"]},
        }
        planned, problems = campaigns.plan(db, content, lab["store"].index())
    assert {p.strategy_version for p in planned} == {lab["versions"][0]}
    assert [p["code"] for p in problems] == ["timeframe_mismatch"]


def test_planner_2_counts_an_indicators_own_timeframe_and_planner_1_is_unchanged() -> None:
    spec = {"timeframe": "M5", "indicators": {"ema": {"kind": "ema", "period": 50, "timeframe": "H1"},
                                              "atr": {"kind": "atr", "period": 14}}}  # fmt: skip
    assert (
        campaigns.warmup_minutes(spec, 1) == 50 * 5
    )  # v03.9.3-rc1 (recorded campaigns re-plan identically)
    assert campaigns.warmup_minutes(spec, 2) == 50 * 60
    first, last = datetime(2024, 1, 1, 23, tzinfo=UTC), datetime(2024, 3, 1, tzinfo=UTC)
    assert campaigns.window(first, last, spec, 1)[0] == datetime(2024, 1, 3, tzinfo=UTC)
    assert campaigns.window(first, last, spec, 2)[0] == datetime(2024, 1, 5, tzinfo=UTC)


# ---------------------------------------------------------------------------- 2. holiday closures
def test_the_holiday_calendar_matches_the_published_ic_markets_times() -> None:
    doc = holidays.document()
    assert (
        doc["format"] == "techi-xau-holiday-closures/4" and len(doc["entries"]) == 52
    )  # 18 (2019-2020) + 16 (2022-2023, version 4) + 18
    assert holidays.sha256() == holidays.sha256()
    for e in doc["entries"]:
        lo = datetime.fromisoformat(e["closed_from_utc"].replace("Z", "+00:00"))
        hi = datetime.fromisoformat(e["reopen_utc"].replace("Z", "+00:00"))
        assert (
            lo < hi and hi.astimezone(NY).time().hour == 18
        )  # the next normal open, 18:00 New York
        assert e["notice"].startswith("https://www.ic.com/blog/")
        if (
            e["kind"] == "early_close"
        ):  # the published platform time converts to closed_from by the server rule
            h, m = map(int, re.findall(r"(\d\d):(\d\d)", e["published"])[0])
            last_minute = 1 if m in (29, 59) else 0  # "21:29" / "19:59" name the last open minute
            close = h * 60 + m + last_minute - int(e["platform_offset"][-1]) * 60
            assert lo.hour * 60 + lo.minute == close, e
    assert holidays.applies_to("ICMarketsSC-Demo") and not holidays.applies_to("Test-Demo")
    assert holidays.closures(None) == [] and holidays.closures("HistData") == []


def test_calendar_v3_lists_the_documented_2019_2020_closures_only() -> None:
    """Versions 2-3 (H9 derivative 2019-01-10 .. 2020-12-01): the 2024-2025 entries are unchanged, every 2019-2020 entry
    cites its IC Markets notice; version 3 (operator decision 2026-12-08) adds 2020-01-20 at its PUBLISHED close."""
    step = timedelta(minutes=5)
    closures = holidays.closures("ICMarketsSC-Demo")
    dates = [e[0] for e in holidays.ENTRIES]
    assert len([d for d in dates if d.startswith(("2019", "2020"))]) == 18 and "2020-01-20" in dates
    assert [d for d in dates if d >= "2024"][:1] == ["2024-01-15"] and len(
        [d for d in dates if d >= "2024"]
    ) == 18
    assert holidays.COVERS == ("2019-01-10", "2020-12-01", "2022-01-03", "2023-12-31", "2024-01-01", "2025-09-30")
    # 2019-07-04 (a "Metals" group notice): the last bar opens at the published 20:00 close; reopen 18:00 New York
    last = datetime(2019, 7, 4, 17, 0, tzinfo=UTC)
    assert (
        engine.missing_open_minutes(last, datetime(2019, 7, 4, 22, 0, tzinfo=UTC), step, closures)
        == 0
    )
    # day after Thanksgiving 2019: an early close on Friday reopens at the weekly open
    fri = datetime(2019, 11, 29, 18, 40, tzinfo=UTC)
    assert (
        engine.missing_open_minutes(fri, datetime(2019, 12, 1, 23, 0, tzinfo=UTC), step, closures)
        == 0
    )
    # 2020-01-20 (v3): bars run to 20:10 server, notice says 20:00; listed at the published close -> no missing time
    mlk = datetime(2020, 1, 20, 18, 10, tzinfo=UTC)
    assert (
        engine.missing_open_minutes(mlk, datetime(2020, 1, 20, 23, 0, tzinfo=UTC), step, closures)
        == 0
    )
    assert engine.missing_open_minutes(mlk, datetime(2020, 1, 20, 23, 0, tzinfo=UTC), step) == 225
    # a hole before the documented close stays missing open-market data (fail closed); only 18:00-18:10 is closed time
    assert (
        engine.missing_open_minutes(datetime(2020, 1, 20, 16, 0, tzinfo=UTC), mlk, step, closures)
        == 115
    )
    assert all(
        "[metals group]" in e[3] or "XAUUSD" in e[3] for e in holidays.ENTRIES if e[0] < "2021"
    )
    # version 4 (2022-2023): every entry names the XAU/USD row of its notice
    assert all("XAU" in e[3] for e in holidays.ENTRIES if "2022" <= e[0] < "2024")


def test_a_documented_closure_is_closed_time_and_a_genuine_gap_is_not() -> None:
    step = timedelta(minutes=5)
    closures = holidays.closures("ICMarketsSC-Demo")
    last = MEMORIAL[0] - step  # the 18:25 bar
    assert (
        engine.missing_open_minutes(last, MEMORIAL[1], step) == 150
    )  # rc-0002: counted as missing data
    assert engine.missing_open_minutes(last, MEMORIAL[1], step, closures) == 0
    # data stopping earlier than the documented close: the extra 90 minutes stay missing open-market data
    early = datetime(2024, 5, 27, 16, 55, tzinfo=UTC)
    assert engine.missing_open_minutes(early, MEMORIAL[1], step, closures) == 90
    # a genuine hole on a normal day is unchanged by the calendar (fail closed)
    tue = datetime(2024, 5, 28, 14, 0, tzinfo=UTC)
    assert engine.missing_open_minutes(tue, tue + timedelta(hours=2), step, closures) == 115
    # overlapping closures (Good Friday + the weekend) are never double counted
    thu = datetime(2024, 3, 28, 20, 55, tzinfo=UTC)
    assert (
        engine.missing_open_minutes(thu, datetime(2024, 3, 31, 22, 0, tzinfo=UTC), step, closures)
        == 0
    )


def _memorial_bars(reopen_open: float) -> list[engine.Bar]:
    bars = bars_from(
        [*warm(), UP], start=MEMORIAL[0] - timedelta(minutes=25)
    )  # signal at the 18:20 bar
    bars += bars_from([FLAT], start=MEMORIAL[0] - timedelta(minutes=5))  # entry at the 18:25 open
    bars += bars_from(
        [(reopen_open, reopen_open + 0.5, reopen_open - 0.5, reopen_open)], start=MEMORIAL[1]
    )
    return bars


def test_a_position_across_a_scheduled_closure_reprices_at_the_reopen() -> None:
    spec = simple_spec(exits={"atr": "atr2", "stop_loss_atr": 1.0, "take_profit_atr": 1.0})
    closures = holidays.closures("ICMarketsSC-Demo")
    with pytest.raises(engine.GapRejected):  # without the calendar: the rc-0002 refusal
        engine.run(spec, _memorial_bars(97.0), GOLD, engine.Costs(), reject_unsupported_gaps=True)
    out = engine.run(spec, _memorial_bars(97.0), GOLD, engine.Costs(), reject_unsupported_gaps=True,
                     holiday_closures=closures)  # fmt: skip
    trade = out.trades[0]
    assert (
        trade.reason == "stop_gap" and trade.exit_price == 97.0
    )  # the open it gapped to, never the stop
    assert trade.exit_time == MEMORIAL[1].isoformat()
    held = engine.run(spec, _memorial_bars(100.0), GOLD, engine.Costs(), reject_unsupported_gaps=True,
                      holiday_closures=closures)  # fmt: skip
    assert held.trades[0].reason == "boundary"  # no fill was invented inside the closure


def test_the_runner_applies_the_calendar_to_ic_markets_exports_only() -> None:
    window = {"start": "2024-05-26T00:00:00+00:00", "end": "2024-05-30T00:00:00+00:00"}
    ic = run(job_for(_without(_icm(), *MEMORIAL), costs_v2(rule="fixed_+02"), window))
    cal = ic["data_gaps"]["holiday_calendar"]
    assert ic["data_gaps"]["unsupported_gaps_read"] == 0 and ic["trades"] > 0
    assert cal["sha256"] == holidays.sha256() and cal["entries_in_range"] == 1
    assert "documented holiday closures" in ic["data_gaps"]["closed_market"]
    # the same bytes from another broker's server: the calendar never applies (the rc-0002 refusal stays)
    with pytest.raises(runner.RunError) as other:
        run(
            job_for(
                _without(_icm(server="Test-Demo"), *MEMORIAL), costs_v2(rule="fixed_+02"), window
            )
        )
    assert other.value.code == "gap_open_position"
    # a genuine two-hour hole on a normal IC Markets day stays an unsupported gap (fail closed)
    hole = (datetime(2024, 5, 28, 14, 0, tzinfo=UTC), datetime(2024, 5, 28, 16, 0, tzinfo=UTC))
    try:
        genuine = run(job_for(_without(_icm(), *hole), costs_v2(rule="fixed_+02"), window))
        assert genuine["data_gaps"]["unsupported_gaps_read"] == 1
    except runner.RunError as error:
        assert error.code == "gap_open_position"


# ---------------------------------------------------------------------------- 3. outcome semantics
RC2_LIKE = {
    "result": "NO_QUALIFIED_CANDIDATE", "candidates": [],
    "rejected": [{"strategy_version": "c" * 64, "reasons": ["base: G1 fail"]}],
    "incomplete": [{"strategy_version": "d" * 64, "status": "incomplete",
                    "reasons": ["base: job timeframe_mismatch: timeframe_mismatch: PERIOD_M5 bars for a M15 strategy"]}],
    "problems": [], "evaluations": {
        "c" * 64: {"stages": {"development": {"status": "fail", "runs": [
            {"role": "gating", "scenario": "base", "job_state": "succeeded", "error": None, "evidence": "e" * 64}]}}},
        "d" * 64: {"stages": {"development": {"status": "incomplete", "runs": [
            {"role": "gating", "scenario": "base", "job_state": "failed",
             "error": "timeframe_mismatch: timeframe_mismatch: PERIOD_M5 bars for a M15 strategy", "evidence": None},
            {"role": "stress", "scenario": "combined_stress", "job_state": "failed",
             "error": "gap_open_position: gap_open_position: a position is open across an unsupported data gap",
             "evidence": None}]}}}},
}  # fmt: skip


def test_a_legacy_outcome_with_technical_failures_reads_inconclusive_and_is_not_rewritten() -> None:
    before = json.dumps(RC2_LIKE, sort_keys=True)
    view = campaigns.outcome_view(RC2_LIKE, "completed")
    assert json.dumps(RC2_LIKE, sort_keys=True) == before
    assert view is not None and view["result"] == campaigns.INCONCLUSIVE
    assert view["recorded_result"] == "NO_QUALIFIED_CANDIDATE" and view["derived_at_read"] is True
    assert (
        view["evaluation"] == "completed_with_technical_errors"
        and "no financial conclusion" in view["summary"]
    )
    codes = {t["code"]: t for t in view["technical_failures"]}
    assert set(codes) == {"timeframe_mismatch", "gap_open_position"}
    assert all(t["kind"] == "technical" and t["reason"] for t in codes.values())
    assert codes["timeframe_mismatch"]["detail"].startswith("PERIOD_M5 bars")


def test_completeness_distinguishes_the_four_outcomes() -> None:
    def ev(*states: str) -> dict[str, Any]:
        return {"v": {"stages": {"development": {"runs": [
            {"job_state": s, "error": "timeout" if s == "failed" else None} for s in states]}}}}  # fmt: skip

    assert campaigns.completeness(ev("succeeded", "succeeded"), []) == "complete"
    assert (
        campaigns.completeness(ev("succeeded", "failed"), []) == "completed_with_technical_errors"
    )
    assert campaigns.completeness(ev("succeeded", "not_submitted"), []) == "incomplete"
    assert campaigns.completeness(ev("succeeded"), [{"code": "timeframe_mismatch"}]) == "incomplete"
    assert campaigns.completeness(ev("succeeded"), [], limit_hit=True) == "incomplete"
    full = {
        **RC2_LIKE,
        "incomplete": [],
        "evaluations": {"c" * 64: RC2_LIKE["evaluations"]["c" * 64]},
    }
    view = campaigns.outcome_view(full, "completed")
    assert (
        view is not None and view["result"] == "NO_QUALIFIED_CANDIDATE"
    )  # only after a complete evaluation


# ---------------------------------------------------------------------------- 4. recovery and accounting
GAP_ERROR = ("gap_open_position: a position is open across an unsupported data gap 2024-03-05T18:25:00+00:00 -> "
             "2024-03-05T22:00:00+00:00 (150 open-market minutes missing)")  # fmt: skip


def _work_failing(client: TestClient, lab: dict[str, Any], fail: set[str]) -> None:
    """The in-process worker of ``_work``, except that the ``fail`` versions end with a NON-infrastructure engine
    error (as the B3 H1 jobs did): no automatic retry, no evidence."""
    while True:
        with _ctx(client).database.session() as db:
            leased = jobs.lease(db, "test-worker", kinds=("backtest",))
            if leased is None:
                return
            job_id, raw, spec = leased.id, dict(leased.spec), jobs.parse_spec(leased.spec)
            if spec.strategy_version in fail:
                jobs.fail(db, job_id, "test-worker", reason=GAP_ERROR)
                continue
        document = broker.execute(spec, lab["store"].root, image=None)
        with _ctx(client).database.session() as db:
            jobs.complete(db, job_id, "test-worker", result_sha256=document["result_sha256"],
                          result=document["result"])  # fmt: skip
            bundle = evidence.build_docker_bundle(raw, document, image=_rc.IMAGE, instrument="XAUUSD",
                                                  timeframe="M5", authorization="synthetic")  # fmt: skip
            importer.import_bundle(
                db, bundle, store=lab["ev"], ex5_allowlist=frozenset(), actor=None
            )


def _ledger(client: TestClient) -> dict[str, Any]:
    with _ctx(client).database.session() as db:
        ids = list(db.scalars(select(ResearchEvidence.evidence_id)))
        returns = {
            i: {date(2024, 3, d): 0.001 * d for d in range(4, 9)} for i in ids
        }  # all counted (test)
        return trial_ledger.accounting(db, returns, exps.reruns(db), exps.stress_scenarios(db))


def test_recovery_reruns_only_the_failed_jobs_preserves_evidence_and_counts_once(client: TestClient,
                                                                                  lab: dict[str, Any]) -> None:  # fmt: skip
    _good, bad = lab["versions"]
    key = _start(client, lab, robustness={"enabled": False, "dataset": None})
    for _ in range(6):
        _tick(client, lab, key)
        _work_failing(client, lab, {bad})
        if _state(client, key)["status"] in campaigns.TERMINAL:
            break
    parent = _state(client, key)
    assert (
        parent["status"] == "completed"
        and parent["outcome"]["evaluation"] == "completed_with_technical_errors"
    )
    assert parent["outcome"]["result"] in (campaigns.INCONCLUSIVE, "CANDIDATES")
    assert {t["code"] for t in parent["outcome"]["technical_failures"]} == {"gap_open_position"}
    with _ctx(client).database.session() as db:
        jobs_before = {
            j.id: (j.spec_sha256, j.state, j.error) for j in db.scalars(select(ResearchJob))
        }
        evidence_before = set(db.scalars(select(ResearchEvidence.evidence_id)))
    led_before = _ledger(client)
    assert (
        led_before["n_raw"] == 2 and led_before["n_sel"] == 1
    )  # the failed attempts count nothing

    with _ctx(client).database.session() as db:
        body = campaigns.recovery_body(db, key, lab["store"].index())
        assert body["strategies"] == [bad] and len(body["recovery"]["failed"]) == 2
        assert (
            body["recovery"]["attempt"] == 2
            and body["recovery"]["experiment"] == parent["experiment"]
        )
        assert body["roles"] == {
            bad: {"kind": "variant"}
        }  # its parent is not recovered: link dropped, kind kept
        rkey = str(campaigns.create_recovery(db, lab["actor"], key, lab["store"].index())["key"])
        with pytest.raises(cv.VersionError) as twice:
            campaigns.recovery_body(db, key, lab["store"].index())
        assert twice.value.code == "recovery_exists"
        campaigns.act(db, lab["actor"], rkey, "start")
    first = _tick(client, lab, rkey)
    assert first.submitted == 2  # only the two failed jobs; the successful ones are never re-run
    with _ctx(client).database.session() as db:
        new = [j for j in db.scalars(select(ResearchJob)) if j.id not in jobs_before]
        assert len(new) == 2 and all(
            j.spec["attempt"] == 2 and j.spec["strategy_version"] == bad for j in new
        )
        unchanged = {j.id: (j.spec_sha256, j.state, j.error) for j in db.scalars(select(ResearchJob))
                     if j.id in jobs_before}  # fmt: skip
        assert unchanged == jobs_before  # all original job records preserved, failures included
    for _ in range(4):
        _work(client, lab)
        _tick(client, lab, rkey)
        if _state(client, rkey)["status"] in campaigns.TERMINAL:
            break
    rec = _state(client, rkey)
    assert rec["status"] == "completed" and rec["outcome"]["evaluation"] == "complete"
    assert rec["experiment"] == parent["experiment"]
    with _ctx(client).database.session() as db:
        assert evidence_before <= set(db.scalars(select(ResearchEvidence.evidence_id)))
        assert (
            db.scalar(select(func.count()).select_from(ResearchEvidence))
            == len(evidence_before) + 2
        )
        exp = cv.get_version(db, exps.KIND, parent["experiment"],
                             cv.latest_version(db, exps.KIND, parent["experiment"])).content  # fmt: skip
    kinds = sorted(t["kind"] for t in exp["trials"])
    assert kinds == ["independent_hypothesis", "stress_scenario", "stress_scenario", "variant"]
    led_after = _ledger(client)
    assert (
        led_after["n_raw"] == led_before["n_raw"] + 2
        and led_after["n_sel"] == led_before["n_sel"] + 1
    )


def test_a_recovery_never_submits_a_changed_evaluation(
    client: TestClient, lab: dict[str, Any]
) -> None:
    job = {"format": "techi-research-job/1", "kind": "backtest", "strategy_version": lab["versions"][0],
           "dataset": lab["dev"], "cost_model": "f" * 64, "seed": 1,
           "window": {"start": "2024-03-06T00:00:00Z", "end": "2024-03-08T00:00:00Z"}}  # fmt: skip
    problems: list[dict[str, Any]] = []
    with _ctx(client).database.session() as db:
        failed = jobs.spec_sha256(jobs.parse_spec(job))
        rec = {"of": "rc-0001", "attempt": 2, "failed": [failed], "experiment": None, "note": "t"}
        assert campaigns._recovery_job(db, job, rec, problems, "v", "base") == {**job, "attempt": 2}
        changed = {**job, "seed": 2}  # another evaluation: never a "retry"
        assert campaigns._recovery_job(db, changed, rec, problems, "v", "base") is None
    assert problems[0]["code"] == "not_a_recovery"


def test_recovery_refusals(client: TestClient, lab: dict[str, Any]) -> None:
    key = _start(client, lab, robustness={"enabled": False, "dataset": None})
    with _ctx(client).database.session() as db, pytest.raises(cv.VersionError) as running:
        campaigns.recovery_body(db, key, lab["store"].index())
    assert running.value.code == "not_finished"
    for _ in range(6):
        _tick(client, lab, key)
        _work(client, lab)
        if _state(client, key)["status"] in campaigns.TERMINAL:
            break
    with _ctx(client).database.session() as db, pytest.raises(cv.VersionError) as clean:
        campaigns.recovery_body(db, key, lab["store"].index())
    assert clean.value.code == "nothing_to_recover"


def test_the_recovery_route_needs_reauth(client: TestClient, lab: dict[str, Any],
                                         monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from maq_api.routes import research as routes

    monkeypatch.setattr(routes._ApiStore, "index", lambda self: lab["store"].index())
    key = _start(client, lab, robustness={"enabled": False, "dataset": None})
    for _ in range(6):
        _tick(client, lab, key)
        _work_failing(client, lab, {lab["versions"][1]})
        if _state(client, key)["status"] in campaigns.TERMINAL:
            break
    detail = client.get(f"/api/v1/research/campaigns/{key}").json()
    assert detail["outcome_view"]["evaluation"] == "completed_with_technical_errors"
    assert detail["recoverable"] == 2 and detail["recovered_by"] is None
    url = f"/api/v1/research/campaigns/{key}/recovery"
    assert client.post(url, json={"password": "wrong", "code": "000000"}).status_code in (401, 403)
    code = fresh_code(client, client.operator.secret)  # type: ignore[attr-defined]
    made = client.post(url, json={"password": PASSWORD, "code": code})
    assert made.status_code == 201 and made.json()["content"]["recovery"]["of"] == key
    assert made.json()["content"]["status"] == "draft"  # nothing runs until the operator starts it
    listing = {c["key"]: c for c in client.get("/api/v1/research/campaigns").json()["campaigns"]}
    assert listing[made.json()["key"]]["recovery_of"] == key
    after = client.get(f"/api/v1/research/campaigns/{key}").json()
    assert (
        after["recoverable"] == 0 and after["recovered_by"] == made.json()["key"]
    )  # one open recovery at a time


# ---------------------------------------------------------------------------- 5. learning
def test_technical_failures_never_reach_the_learning_context(
    client: TestClient, lab: dict[str, Any]
) -> None:
    good, bad = lab["versions"]
    key = _start(client, lab, robustness={"enabled": False, "dataset": None})
    for _ in range(6):
        _tick(client, lab, key)
        _work_failing(client, lab, {bad})
        if _state(client, key)["status"] in campaigns.TERMINAL:
            break
    state = _state(client, key)
    with _ctx(client).database.session() as db:
        ctx_bad = campaigns.learning_context(db, state, state["outcome"]["evaluations"], bad)
        ctx_good = campaigns.learning_context(db, state, state["outcome"]["evaluations"], good)
    assert ctx_bad["development"] == [] and ctx_bad["technical_failures_excluded"] == 2
    text = json.dumps(ctx_bad) + json.dumps(ctx_good)
    assert "gap_open_position" not in text and "timeframe_mismatch" not in text
    for item in ctx_good[
        "development"
    ]:  # generator-visible projection only (Tier-G), never a tier-X lesson
        assert all(lesson.get("generator_visible") is True for lesson in item["lessons"])


# ---------------------------------------------------------------------------- job attempt field
def test_the_attempt_field_keeps_existing_hashes_and_marks_a_recovery() -> None:
    job = {"format": "techi-research-job/1", "kind": "backtest", "strategy_version": "a" * 64, "dataset": "b" * 64,
           "cost_model": "c" * 64, "seed": 1, "window": {"start": "2024-01-03T00:00:00Z", "end": "2024-02-01T00:00:00Z"}}  # fmt: skip
    legacy = jobs.spec_sha256(jobs.parse_spec(job))
    assert "attempt" not in jobs.canonical(jobs.parse_spec(job))  # rc1 specs hash exactly as before
    again = jobs.spec_sha256(jobs.parse_spec({**job, "attempt": 2}))
    assert again != legacy
    with pytest.raises(jobs.JobError):
        jobs.parse_spec({**job, "attempt": 1})
