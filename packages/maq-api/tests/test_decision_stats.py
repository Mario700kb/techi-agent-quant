"""Continuous decision statistics: versions, periods, samples. Synthetic rows."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.db.models import (
    AgentOutput,
    AnalysisRequest,
    AnalysisRun,
    FusionDecision,
    SignalPaperTrade,
)
from maq_api.db.session import Database
from maq_api.services import decision_stats as ds

NOW = datetime(2026, 12, 17, 15, tzinfo=UTC)  # a Thursday


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    ds._SEEN.clear()
    database = Database(f"sqlite:///{tmp_path / 's.db'}")
    database.upgrade()
    yield database
    database.engine.dispose()
    ds._SEEN.clear()


def run(s: Any, i: int, at: datetime, *, prompt: str = "p1aaaaaaaa", model: str = "m1", request: str | None = "entry-rules/2",
        fusion: str = "f1", patch: dict[str, Any] | None = None, simulated: bool = False, instrument: str = "XAUUSD", cost: float | None = 0.01, **answers: str | None) -> str:  # fmt: skip
    rid = f"run{i}"
    prov = {"decision_snapshot": {"prompt_sha256": dict.fromkeys(answers, prompt)}, "request_epoch": request,
            "config": {"fusion_config_sha256": fusion, "decision_epoch": "five"}, "ai_profile": {"fusion_patch": patch}}  # fmt: skip
    s.add(AnalysisRun(id=rid, source_key=rid, source="operator", data_origin="live", instrument=instrument, timeframe="M15", started_at=at,
                      completed_at=at, status="completed", simulated=simulated, provenance=prov))  # fmt: skip
    s.flush()
    for agent, action in answers.items():
        s.add(AgentOutput(run_id=rid, agent_id=agent, model=model if action else None, status="ok" if action else "timeout", action=action, confidence=0.6,
                          cost_usd=cost))  # fmt: skip
    s.add(FusionDecision(run_id=rid, instrument=instrument, action="BUY", average_confidence=0.6))
    s.flush()
    return rid


def trade(s: Any, i: int, rid: str, at: datetime, profit: float, side: str = "BUY", details: dict[str, Any] | None = None) -> None:
    s.add(SignalPaperTrade(id=f"t{i}", run_id=rid, engine="mt5", instrument="XAUUSD", side=side, status="closed", opened_at=at,
                           closed_at=at + timedelta(hours=1), expires_at=at + timedelta(hours=2), close_reason="take_profit", profit=profit,
                           risk_money=100.0, volume=0.1, entry_price=1.0, stop_loss=0.5, take_profit=2.0, confidence=0.6, details=details))  # fmt: skip
    s.flush()


def subject(view: dict[str, Any], period: str, name: str) -> dict[str, Any]:
    return next(r for r in view["periods"][period]["subjects"] if r["subject"] == name)


def test_every_change_starts_a_version_by_itself_and_nothing_is_frozen(db: Database) -> None:
    with db.session() as s:
        run(s, 1, NOW - timedelta(hours=5), gpt="BUY", claude="HOLD")
        run(s, 2, NOW - timedelta(hours=4), gpt="SELL", claude="HOLD", prompt="p2aaaaaaaa")
        run(s, 3, NOW - timedelta(hours=3), gpt="HOLD", claude="HOLD", model="m2")
        run(s, 4, NOW - timedelta(hours=2), gpt=None, claude="BUY", request="entry-rules/2+market-context/1", fusion="f2")
        view = ds.statistics(s, NOW)
    gpt, fusion = subject(view, "day", "gpt"), subject(view, "day", "fusion")
    assert (gpt["asked"], gpt["answers"], gpt["buy"], gpt["sell"], gpt["hold"], gpt["versions_seen"]) == (4, 3, 1, 1, 1, 4)
    assert gpt["valid_share"]["estimate"] == 0.75 and gpt["call_share"]["estimate"] == pytest.approx(2 / 3, abs=1e-5)
    assert gpt["call_share"]["ci_low"] is None and gpt["call_share"]["sessions"] == 1  # one day has no interval
    assert gpt["versions"][0]["request"] == "entry-rules/2+market-context/1"  # the newest first
    assert {(v["model"], v["prompt"]) for v in gpt["versions"]} == {("m1", "p1aaaaaa"), ("m1", "p2aaaaaa"), ("m2", "p1aaaaaa")}
    assert fusion["versions_seen"] == 2 and fusion["versions"][0]["fusion"] == "f2" and fusion["cost_usd"] is None  # its cost is not known here, never 0
    assert [r["subject"] for r in view["periods"]["day"]["subjects"]] == ["claude", "gpt", "fusion"]


def test_a_failed_call_belongs_to_the_version_in_force(db: Database) -> None:
    with db.session() as s:
        for i, (action, model) in enumerate([(None, "m1"), ("BUY", "m1"), (None, "m1"), ("SELL", "m2"), (None, "m2")]):
            run(s, i, NOW - timedelta(hours=5 - i), gpt=action, model=model)
        run(s, 9, NOW, nvidia=None)
        view = ds.statistics(s, NOW)
    gpt = subject(view, "day", "gpt")
    assert [(v["model"], v["answers"], v["asked"]) for v in gpt["versions"]] == [("m2", 1, 2), ("m1", 1, 3)]
    assert subject(view, "day", "nvidia")["versions"][0]["model"] == "not recorded"


def test_another_fusion_patch_is_another_version(db: Database) -> None:
    with db.session() as s:
        run(s, 1, NOW - timedelta(hours=2), gpt="BUY")
        run(s, 2, NOW - timedelta(hours=1), gpt="BUY", patch={"quorum": 3})
        named = [v["fusion"] for v in subject(ds.statistics(s, NOW), "day", "fusion")["versions"]]
    assert named[1] == "f1" and named[0].startswith("f1+") and len(named[0]) == 7


def test_a_share_stays_between_none_and_all(db: Database) -> None:
    with db.session() as s:
        for k in range(8):
            run(s, k, NOW - timedelta(days=k), gpt="BUY" if k == 3 else "HOLD")
        calls = subject(ds.statistics(s, NOW), "all", "gpt")["call_share"]
    assert calls["ci_low"] == 0.0 and calls["estimate"] == 0.125 < calls["ci_high"] <= 1.0


def test_periods_are_those_of_the_trading_session(db: Database) -> None:
    with db.session() as s:
        run(s, 1, datetime(2026, 12, 16, 21, 59, tzinfo=UTC), gpt="BUY")  # 16:59 New York: Wednesday's session
        run(s, 2, datetime(2026, 12, 16, 23, 1, tzinfo=UTC), gpt="BUY")  # Thursday's
        run(s, 3, datetime(2026, 12, 11, 15, tzinfo=UTC), gpt="BUY")  # last week
        run(s, 4, datetime(2026, 11, 30, 15, tzinfo=UTC), gpt="BUY")  # last month
        run(s, 5, NOW, gpt="BUY", simulated=True)
        run(s, 6, NOW, gpt="BUY", instrument="BTCUSDT")
        view = ds.statistics(s, NOW)
    assert [subject(view, p, "gpt")["asked"] for p in ds.PERIODS] == [1, 2, 3, 4] and view["runs"] == 4
    assert [view["periods"][p]["from"] for p in ds.PERIODS] == ["2026-12-17", "2026-12-14", "2026-12", "all"]
    assert [h["from"] for h in view["history"]["week"]] == ["2026-12-14", "2026-12-07", "2026-11-30"]
    assert [h["from"] for h in view["history"]["day"]][:2] == ["2026-12-17", "2026-12-16"]


def test_a_paper_result_belongs_to_the_fused_decision_and_never_to_one_agent(db: Database) -> None:
    with db.session() as s:
        for k in range(6):
            at = NOW - timedelta(days=k)
            rid = run(s, k, at, gpt="BUY", claude="SELL", gemini="HOLD", prompt="p2aaaaaaaa" if k < 2 else "p1aaaaaaaa")
            trade(s, k, rid, at, 50.0 if k % 2 else -100.0)
        view = ds.statistics(s, NOW)
    gpt = subject(view, "all", "gpt")
    assert gpt["paper_trades"] == 6 and [v["paper_trades"] for v in gpt["versions"]] == [2, 4]
    assert subject(view, "all", "claude")["paper_trades"] == 0 == subject(view, "all", "gemini")["paper_trades"]
    assert all(x["paper_r"] is None for a in ("gpt", "claude", "gemini") for x in (subject(view, "all", a), *subject(view, "all", a)["versions"]))
    fused = subject(view, "all", "fusion")["paper_r"]
    assert fused["n"] == 6 and fused["estimate"] == pytest.approx(-0.25) and fused["ci_low"] < -0.25 < fused["ci_high"]
    assert view["history"]["day"][0]["subjects"][-2]["total_r"] is None
    assert view["history"]["day"][0]["subjects"][-1] == {"subject": "fusion", "answers": 1, "calls": 1, "trades": 1, "total_r": -1.0}


def test_it_names_what_it_does_not_know_and_changes_nothing(db: Database) -> None:
    with db.session() as s:
        run(s, 1, NOW, gpt="BUY", request=None)
        view = ds.statistics(s, NOW)
        assert subject(view, "day", "gpt")["versions"][0]["request"] == "not recorded"
        assert view["price_after_a_call"] == {"available": False, "code": "od07_open"} and view["changes_anything"] is False
        assert "bid" not in json.dumps(view) and not s.new and not s.dirty
        # the large record of a finished run is read once
        s.get(AnalysisRun, "run1").provenance = {}
        s.flush()
        assert subject(ds.statistics(s, NOW), "day", "gpt")["versions"][0]["prompt"] == "p1aaaaaa"
    with db.session() as s:
        ds._SEEN.clear()
        assert ds.statistics(s, NOW + timedelta(days=60))["periods"]["day"]["subjects"] == []


def test_a_changed_request_is_another_version_of_the_fused_decision(db: Database) -> None:
    """The agents answered another question: the decisions made from the answers are not pooled."""
    with db.session() as s:
        for i, request in enumerate(("entry-rules/2", "entry-rules/2+market-context/2")):
            at = NOW - timedelta(hours=3 - i)
            trade(s, i, run(s, i, at, gpt="BUY", request=request), at, 100.0 if i else -100.0)
        fused = subject(ds.statistics(s, NOW), "day", "fusion")
    assert [(v["fusion"], v["request"], v["paper_r"]["estimate"]) for v in fused["versions"]] == [
        ("f1", "entry-rules/2+market-context/2", 1.0), ("f1", "entry-rules/2", -1.0)]  # fmt: skip


def test_an_unknown_cost_and_an_unknown_result_are_not_zero(db: Database) -> None:
    with db.session() as s:
        for i, details in enumerate((None, {"profit_unknown": "no tick value"})):
            at = NOW - timedelta(hours=3 - i)
            trade(s, i, run(s, i, at, gpt="BUY", cost=None if i else 0.02), at, 0.0 if details else 100.0, details=details)
        run(s, 8, NOW, nvidia="BUY", cost=None)
        view = ds.statistics(s, NOW)
    assert subject(view, "day", "nvidia")["cost_usd"] is None and subject(view, "day", "gpt")["cost_usd"] == 0.02
    fused = subject(view, "day", "fusion")
    assert (fused["paper_trades"], fused["paper_r"]["n"], fused["paper_r"]["estimate"]) == (1, 1, 1.0)


def test_latency_failures_and_absences_are_counted_apart_and_never_invented(db: Database) -> None:
    with db.session() as s:
        for i in range(20):
            rid = run(s, i, NOW - timedelta(minutes=30 * i), gpt=None if i == 0 else "BUY")
            out = s.query(AgentOutput).filter_by(run_id=rid, agent_id="gpt").one()
            out.latency_ms = None if i == 1 else 1000.0 * (i + 1)
        left = run(s, 50, NOW - timedelta(minutes=10), claude="BUY")
        s.add(AnalysisRequest(id="q", instrument="XAUUSD", timeframe="M15", mode="research", state="completed", agents={}, run_id=left,
                              provenance={"agents_left_out": {"gpt": "unavailable"}}))  # fmt: skip
        s.flush()
        view = ds.statistics(s, NOW)
    gpt, claude, fusion = (subject(view, "all", x) for x in ("gpt", "claude", "fusion"))
    assert (gpt["failed"], gpt["left_out"], gpt["validity_rate"]) == (1, 1, 1.0)
    assert gpt["availability_rate"] == round(19 / 21, 4)  # 19 answered of the 21 runs that wanted it
    assert (gpt["latency_p50_ms"], gpt["latency_p95_ms"]) == (11000.0, 20000.0)  # measured times, the failed call's own included
    assert claude["left_out"] == 0 and claude["latency_p50_ms"] is None
    assert gpt["versions"][0]["left_out"] is None and gpt["versions"][0]["availability_rate"] is None
    assert {fusion[k] for k in ds._OPERATION} == {None}


def test_an_agent_missing_from_every_run_of_the_day_is_shown_with_availability_zero(db: Database) -> None:
    with db.session() as s:
        rid = run(s, 1, NOW, claude="BUY")
        s.add(AnalysisRequest(id="q", instrument="XAUUSD", timeframe="M15", mode="research", state="completed", agents={}, run_id=rid,
                              provenance={"agents_left_out": {"gpt": "unavailable"}}))  # fmt: skip
        s.flush()
        gpt = subject(ds.statistics(s, NOW), "day", "gpt")
    assert (gpt["asked"], gpt["left_out"], gpt["availability_rate"], gpt["validity_rate"], gpt["versions"]) == (0, 1, 0.0, None, [])
