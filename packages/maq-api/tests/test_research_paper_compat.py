"""C3 (OD-45) PAPER compatibility: isolated, synthetic, no broker, no recording, no paid call.

* The exploratory research PAPER replay runs the SAME execution semantics as the backtest evidence (same engine, same
  costs, same gap policy, the same timeframe resolution and ``techi-aggregate/1`` buckets): on identical data both give
  identical trades, for an M5 and for an M15 strategy; an H1 strategy is now replayable from the recorded M5 candles.
* The MT5 EA (experimental / qualified PAPER) runs only ``agent_quant_mt5`` ``techi-strategy/1`` versions: a factory-
  generated candidate is compatible, a B3 (``gold_bot``) version is not, and the Strategy Manager says why.
* The Strategy Manager shows the path research candidate -> exploratory PAPER -> EA PAPER -> formal PAPER -> DEMO.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.factory import manager, mt5_export, registry
from maq_api.factory.spec import StrategySpec
from maq_api.factory.timezone import to_utc
from maq_api.research import campaigns, exploratory_paper, qualification
from research_engine import exploratory, runner

from . import test_research_campaigns as _rc
from .test_research_campaigns import _ctx, _spec
from .test_research_engine_engine import simple_spec
from .test_research_engine_external import costs_v2, job_for
from .test_research_rc2_corrective import _icm

lab = _rc.lab


def _same_data(timeframe: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The backtest (runner on an MT5 M5 export) and the exploratory replay (closed M5 candles = the same rows in UTC)
    over the same window, the same costs and the same strategy."""
    data = _icm(n=1500, end=datetime(2024, 5, 30, 12, tzinfo=UTC), server="Test-Demo")
    export = mt5_export.parse(data, formats=(mt5_export.FORMAT,))
    candles = [(to_utc("fixed_+02", t), export.open[i], export.high[i], export.low[i], export.close[i])
               for i, t in enumerate(export.time)]  # fmt: skip
    spec = StrategySpec.model_validate(
        {**simple_spec().model_dump(mode="json", exclude_none=True), "timeframe": timeframe}
    )
    costs = costs_v2(rule="fixed_+02")
    enrolled = datetime(2024, 5, 28, tzinfo=UTC)
    last = candles[-1][0] + timedelta(minutes=5)
    step = {"M5": 5, "M15": 15, "H1": 60}[timeframe]
    end = last - timedelta(minutes=(last.minute % step))  # the last complete bucket's close
    window = {"start": enrolled.isoformat(), "end": end.isoformat()}
    backtest = _job(job_for(data, costs, window, spec=spec))
    replay = exploratory.replay(spec.model_dump(mode="json", exclude_none=True), [c for c in candles if c[0] < end],
                                costs, enrolled, end + timedelta(minutes=1))  # fmt: skip
    return backtest, replay


def _job(i: dict[str, Any]) -> dict[str, Any]:
    return runner.run_backtest(i["job"], i["strategy"], i["dataset"], i["costs"])


@pytest.mark.parametrize("timeframe", ["M5", "M15", "H1"])
def test_the_exploratory_replay_has_the_backtest_semantics(timeframe: str) -> None:
    backtest, replay = _same_data(timeframe)
    assert replay["status"] in ("live", "stale"), replay
    replayed = [
        (t["entry_time"], t["exit_time"], t["reason"], t["net"]) for t in replay["closed_trades"]
    ]
    tested = [(t["entry_time"], t["exit_time"], t["exit_reason"], t["net"]) for t in backtest["trade_list"]
              if t["exit_reason"] != "boundary"]  # fmt: skip
    assert len(tested) > 0 and len(replayed) == len(tested)
    for (e1, x1, r1, n1), (e2, x2, r2, n2) in zip(replayed, tested, strict=True):
        assert (e1, x1, r1) == (e2, x2, r2)  # identical decisions and fills
        assert (
            abs(n1 - n2) <= 0.005 + 1e-9
        )  # identical costs (the replay shows cents, the evidence 6 decimals)
    boundary = [t for t in backtest["trade_list"] if t["exit_reason"] == "boundary"]
    assert bool(replay["open_position"]) == bool(
        boundary
    )  # an open position is reported open, never closed
    if timeframe != "M5":
        assert backtest["dataset_provenance"]["aggregation"]["method"] == "techi-aggregate/1"


def test_an_unsupported_timeframe_is_a_state_never_a_guess() -> None:
    bars = exploratory.resolve_bars(
        "M30", [(datetime(2024, 5, 28, tzinfo=UTC), 1.0, 1.0, 1.0, 1.0)]
    )
    assert isinstance(bars, dict) and bars["status"] == "unsupported_timeframe"


def test_one_exploratory_eligibility_rule() -> None:
    assert qualification.exploratory_paper_eligible("pass", "pass") is True
    for dev, rob in (("pass", "fail"), ("fail", "pass"), ("pass", None), ("incomplete", "pass")):
        assert qualification.exploratory_paper_eligible(dev, rob) is False
    assert (
        campaigns.qualification.exploratory_paper_eligible
        is qualification.exploratory_paper_eligible
    )


def test_ea_compatibility_and_the_path_in_the_strategy_manager(client: TestClient, lab: dict[str, Any],
                                                                monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    with _ctx(client).database.session() as db:
        generated, _ = registry.register_spec(
            db, {**_spec("SF-T-GEN-EA"), "engine": "agent_quant_mt5"}, "test", lab["actor"]
        )
        b3, _ = registry.register_spec(
            db, {**_spec("SF-T-B3-LIKE"), "engine": "gold_bot"}, "test", lab["actor"]
        )
        assert manager.ea_compatible(db, generated.id) == {"compatible": True, "reason": None}
        refused = manager.ea_compatible(db, b3.id)
        assert refused["compatible"] is False and "agent_quant_mt5" in str(refused["reason"])
        monkeypatch.setattr(exploratory_paper, "EXPLORATORY_PAPER_RELEASED", True)
        cost = next(sha for sha, c in lab["store"].data["costs"].items() if c["scenario"] == "base")
        exploratory_paper.enroll(db, lab["actor"], strategy_version=generated.id, campaign=None, cost_model=cost,
                                 symbol="XAUUSD", timeframe="M5", eligible=True)  # fmt: skip
        path = manager.research_results(db, only=generated.id)[generated.id]["paper"]
        assert (
            path["exploratory"]["status"] == "active"
            and path["ea_compatible"]["compatible"] is True
        )
        assert path["ea"] == []  # no EA portfolio: nothing runs, nothing is promoted
        assert manager.research_results(db, only=b3.id).get(b3.id) is None or \
            manager.research_results(db, only=b3.id)[b3.id]["paper"]["ea_compatible"]["compatible"] is False  # fmt: skip
