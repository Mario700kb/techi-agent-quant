"""The assistant's reads of whole periods: every position counted, nothing pooled, no price, bounded, read only. Synthetic data."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select

from maq_api.assistant import reads, tools
from maq_api.db.models import (
    AnalysisRun,
    AssistantTask,
    ConfigVersion,
    FusionDecision,
    ScalpEvent,
    ScalpPosition,
    SignalPaperTrade,
    SystemEvent,
)
from maq_api.research import campaigns, firewall, ledger_cache
from maq_api.scalping import period as sp
from maq_api.scalping import protocol
from maq_api.scalping.config import ScalpingConfig

from .scalping_support import activate
from .test_ai_diagnostics import add_trade

#: recognisable prices: none of them may appear in any answer
BID, ASK, STOP, TARGET, EXIT = 4111.17, 4111.37, 4099.19, 4133.91, 4122.73
PRICES = ("4111.", "4099.", "4133.", "4122.", "2400.0", "2390.0", "2420.0", "2410.0")
#: a key of an answer that would name a price, an account, a machine or a file
KEY = re.compile(r"entry_price|exit_price|stop_loss$|take_profit$|last_price|^bid$|^ask$|login|password|token|file_|url|host", re.I)
SESSION = date(2026, 11, 18)  # a Wednesday, New York winter time
NOON = datetime(2026, 11, 18, 17, 0, tzinfo=UTC)
PAGE_NONE = tools.NoArgs()


@pytest.fixture
def client(make_client: Callable[..., TestClient]) -> TestClient:
    return make_client(assistant=True)


@pytest.fixture
def ctx(client: TestClient) -> Any:
    return client.app.state.context  # type: ignore[attr-defined]


def _keys(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        for k, v in value.items():
            yield str(k)
            yield from _keys(v)
    elif isinstance(value, list):
        for v in value:
            yield from _keys(v)


def ask(ctx: Any, run: Callable[[tools.Call, Any], Any], args: BaseModel = PAGE_NONE) -> dict[str, Any]:
    """The answer as the chat gets it; every answer of these tests is searched for prices and names."""
    data = jsonable_encoder(run(tools.Call(ctx, "general", "chat", None), args))
    text = json.dumps(data, allow_nan=False)
    assert len(text.encode()) <= reads.MAX_BYTES
    assert not [p for p in PRICES if p in text], text
    assert not [k for k in _keys(data) if KEY.search(k)]
    assert tools._texts(data) == data  # no text for the last filter to repair
    firewall.check({"data": data}, "assistant")
    return dict(data)


def close(db: Any, experiment: str, n: int, *, at: datetime = NOON, net: float = -10.0, evidence: str | None = "reliable", strategy: str = "trend",
          side: str = "BUY", reason: str = "stop_loss", held: int = 60, status: str = "closed") -> None:  # fmt: skip
    up = 1 if side == "BUY" else -1
    opened = at - timedelta(seconds=held)
    db.add(ScalpPosition(
        id=f"pos-{n}", experiment_id=experiment, signal_id=f"sig-{n}", strategy=strategy, instrument="XAUUSD", side=side, status=status, slot=1,
        volume=0.1, stop_distance=12.0, target_distance=22.0, risk_money=20.0, reward_risk=1.8, money_per_price=10.0, margin=50.0, signal_bid=BID,
        signal_ask=ASK, signal_quote_time=opened, reserved_at=opened - timedelta(seconds=2), reserve_expires_at=opened + timedelta(seconds=10),
        entry_bid=BID, entry_ask=ASK, entry_quote_time=opened, entry_quote_age=0.4, entry_price=ASK if up > 0 else BID,
        stop_loss=STOP if up > 0 else TARGET, take_profit=TARGET if up > 0 else STOP, opened_at=opened, expires_at=opened + timedelta(hours=1),
        max_gap_seconds=1.5, exit_price=EXIT, closed_at=at, close_reason=reason, gross=net + 0.7, commission=0.7, net=net, evidence=evidence,
        details={"notes": ["late_exit", f"seen at {BID}"], "level": BID}))  # fmt: skip


def decide(db: Any, at: datetime, event: str = "refused", code: str | None = "spread", strategy: str = "trend", side: str = "BUY") -> None:
    db.add(ScalpEvent(at=at, kind="decision", event=event, code=code, details={"strategy": strategy, "side": side, "bid": BID, "note": f"at {ASK}"}))


def of(day: date | str, last: date | str | None = None, **more: Any) -> reads.PeriodArgs:
    return reads.PeriodArgs.model_validate({"from_session": str(day), "to_session": str(last or day), **more})


# ---------------------------------------------------------------- sessions
def test_a_session_is_the_brokers_day_in_new_york_time() -> None:
    assert sp.span(SESSION) == sp.Span(SESSION, datetime(2026, 11, 17, 22, tzinfo=UTC), datetime(2026, 11, 18, 22, tzinfo=UTC))
    assert sp.span(date(2026, 7, 1)).end == datetime(2026, 7, 1, 21, tzinfo=UTC)  # summer time
    # the clocks change on Sunday 2026-11-01 and on Sunday 2026-03-08: Monday's session holds the weekend and no moment is in two sessions
    assert sp.span(date(2026, 11, 2)) == sp.Span(date(2026, 11, 2), datetime(2026, 10, 30, 21, tzinfo=UTC), datetime(2026, 11, 2, 22, tzinfo=UTC))
    assert sp.span(date(2026, 3, 9)) == sp.Span(date(2026, 3, 9), datetime(2026, 3, 6, 22, tzinfo=UTC), datetime(2026, 3, 9, 21, tzinfo=UTC))
    for day in (SESSION, date(2026, 11, 2), date(2026, 3, 9), date(2026, 3, 6), date(2026, 7, 1)):
        s = sp.span(day)
        assert sp.session_of(s.start) == sp.session_of(s.end - timedelta(microseconds=1)) == day != sp.session_of(s.end)
    assert sp.latest_finished(datetime(2026, 11, 16, 12, tzinfo=UTC)) == date(2026, 11, 13)  # Monday noon: Friday's
    assert sp.latest_finished(datetime(2026, 11, 18, 22, tzinfo=UTC)) == SESSION


def test_positions_at_the_close_of_a_session_belong_to_the_right_one(ctx: Any) -> None:
    with ctx.database.session() as db:
        e = activate(db, at=NOON - timedelta(days=60)).experiment_id
        end = datetime(2026, 10, 30, 21, tzinfo=UTC)  # Friday's close in summer time, two days before the clocks change
        close(db, e, 1, at=end - timedelta(seconds=1))
        close(db, e, 2, at=end)
        close(db, e, 3, at=datetime(2026, 11, 2, 21, 59, tzinfo=UTC))
        close(db, e, 4, at=datetime(2026, 11, 2, 22, tzinfo=UTC))
    body = ask(ctx, reads.scalping_period, of("2026-10-30", "2026-11-03"))
    assert {r["session"]: r["n"] for r in body["by_session"]} == {"2026-10-30": 1, "2026-11-02": 2, "2026-11-03": 1}
    trades = ask(ctx, reads.scalping_trades, reads.TradesArgs(from_session=date(2026, 11, 2), to_session=date(2026, 11, 2)))
    assert [(t["id"], t["session"]) for t in trades["trades"]] == [("pos-3", "2026-11-02"), ("pos-2", "2026-11-02")]


# ---------------------------------------------------------------- whole periods
def test_every_loss_of_a_session_is_counted(ctx: Any) -> None:
    with ctx.database.session() as db:
        e = activate(db, at=NOON - timedelta(days=2)).experiment_id
        for n in range(120):
            close(db, e, n, at=NOON + timedelta(seconds=n))
        close(db, e, 900, net=25.0, reason="take_profit")
    body = ask(ctx, reads.scalping_period, reads.PeriodArgs())  # without dates: the latest session with activity
    assert body["period"]["from_session"] == SESSION.isoformat()
    [total] = body["totals"]
    assert (total["n"], total["won"], total["lost"], total["net"]) == (121, 1, 120, -1175.0)
    assert total["sum_r"] == pytest.approx(-58.75) and total["held_s_avg"] == 60.0
    slippage = 2 * float(ScalpingConfig().slippage_per_side) * 10.0 * 121
    assert total["costs"] == {"commission": 84.7, "spread": pytest.approx(242.0), "slippage": pytest.approx(slippage)}
    assert body["coverage"]["closed_in_period"] == body["coverage"]["included"] == 121 and not body["truncated"]
    assert "modelled assumption" in body["note"]

    lost = ask(ctx, reads.scalping_trades, reads.TradesArgs(outcome="lost", page=3))
    assert (lost["total"], lost["pages"], len(lost["trades"])) == (120, 3, 20)
    one = lost["trades"][0]
    assert one["entry_delay_s"] == 2.0 and one["r"] == -0.5 and one["exit_reason"] == "stop_loss" and one["notes"] == ["late_exit"]
    seen = {t["id"] for p in (1, 2, 3) for t in ask(ctx, reads.scalping_trades, reads.TradesArgs(outcome="lost", page=p))["trades"]}
    assert len(seen) == 120
    assert ask(ctx, reads.scalping_trades, reads.TradesArgs(outcome="won"))["total"] == 1


def test_a_fill_at_a_quote_from_before_the_decision_is_counted(ctx: Any) -> None:
    with ctx.database.session() as db:
        e = activate(db, at=NOON - timedelta(days=2)).experiment_id
        for n, (side, after, moved) in enumerate((("BUY", 1, 0.3), ("BUY", -2, 0.0), ("SELL", 2, -0.1), ("SELL", 3, 0.2))):  # whole seconds: SQLite keeps no more
            close(db, e, n, side=side, at=NOON + timedelta(seconds=n))
            db.flush()
            p = db.get(ScalpPosition, f"pos-{n}")
            p.entry_quote_time = p.reserved_at + timedelta(seconds=after)
            p.entry_bid, p.entry_ask = p.signal_bid + moved, p.signal_ask + moved
        close(db, e, 9, evidence="inconclusive")
    body = ask(ctx, reads.scalping_period, reads.PeriodArgs())
    first, second = sorted(body["entry_fills"], key=lambda r: -r["fills"])
    assert (first["evidence"], second["evidence"], second["fills"]) == ("reliable", "inconclusive", 1)
    assert (first["fills"], first["quote_before_decision"], first["earliest_quote_s"], first["quote_after_decision_s_avg"]) == (4, 1, -2.0, 1.0)
    assert first["moved_against"] == pytest.approx(10 * (0.3 + 0.0 + 0.1 - 0.2), abs=0.01)  # a SELL pays when the price falls before the fill


def test_protocols_experiments_and_evidence_classes_are_never_pooled(ctx: Any) -> None:
    with ctx.database.session() as db:
        first = activate(db, at=NOON - timedelta(hours=9), protocol_sha256=protocol.PROTOCOL_V5_SHA256).experiment_id
        second = activate(db, at=NOON - timedelta(hours=5), protocol_sha256=protocol.PROTOCOL_V5_SHA256).experiment_id
        third = activate(db, at=NOON - timedelta(hours=1), protocol_sha256=protocol.PROTOCOL_V6_SHA256).experiment_id
        for n, (e, q) in enumerate(((first, "reliable"), (second, "reliable"), (third, "reliable"), (third, "inconclusive"), (third, None))):
            close(db, e, n, evidence=q, net=n + 1.0)
        close(db, third, 9, strategy="reversal", side="SELL", net=-3.0)
    body = ask(ctx, reads.scalping_period, reads.PeriodArgs())
    found = {(t["experiment"], t["protocol"], t["evidence"]): (t["n"], t["net"]) for t in body["totals"]}
    assert found == {(first[:8], "P5", "reliable"): (1, 1.0), (second[:8], "P5", "reliable"): (1, 2.0), (third[:8], "P6", "reliable"): (2, 0.0),
                     (third[:8], "P6", "inconclusive"): (2, 9.0)}  # fmt: skip
    for part in ("totals", "by_exit", "by_session", "by_strategy_side", "rows"):
        assert all({"experiment", "protocol", "evidence"} <= set(r) for r in body[part])
        assert sum(r["n"] for r in body[part]) == 6
    assert not {"n", "net", "sum_r"} & set(body) and {e["protocol_key"] for e in body["experiments"]} == {protocol.EXPERIMENT_V5, protocol.EXPERIMENT_V6}
    only = ask(ctx, reads.scalping_period, reads.PeriodArgs(protocol=6, side="SELL"))
    assert [(t["protocol"], t["n"]) for t in only["totals"]] == [("P6", 1)]
    assert only["coverage"]["closed_in_period"] == 6 and only["coverage"]["included"] == 1
    assert ask(ctx, reads.scalping_trades, reads.TradesArgs(evidence="inconclusive"))["total"] == 2


def test_an_empty_period_says_so(ctx: Any) -> None:
    body = ask(ctx, reads.scalping_period, of("2026-11-16", "2026-11-18"))
    assert body["totals"] == body["rows"] == [] and body["coverage"]["included"] == 0
    assert [s["session"] for s in body["coverage"]["sessions_without_data"]] == ["2026-11-16", "2026-11-17", "2026-11-18"]
    assert ask(ctx, reads.scalping_trades, reads.TradesArgs())["trades"] == []
    signals = ask(ctx, reads.scalping_signals, reads.SignalsArgs())
    assert signals["totals"] == [] and signals["complete"]
    intraday = ask(ctx, reads.intraday_results, reads.IntradayArgs())
    assert intraday["results"]["n"] == 0 and intraday["results"]["expectancy_r"] is None and intraday["analyses"]["runs"] == 0


@pytest.mark.parametrize("bad", [
    {"from_session": "18/11/2026"}, {"from_session": "2026-11-18T10:00:00Z"}, {"from_session": 1763424000}, {"from_session": "1999-01-04"},
    {"protocol": 8}, {"strategy": "x'; drop"}, {"side": "BOTH"}, {"rows": 5}])  # fmt: skip
def test_arguments_are_closed(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        reads.PeriodArgs.model_validate(bad)


def test_periods_have_a_limit(ctx: Any) -> None:
    call = tools.Call(ctx, "general", "chat", None)
    for args in (of("2026-10-01", "2026-11-16"), of("2026-11-14", "2026-11-15"), of("2026-11-18", "2026-11-17"), of("2099-01-05")):
        with pytest.raises(tools.ToolRefused) as refused:
            reads.scalping_period(call, args)
        assert refused.value.code == "invalid_period"
    assert len(sp.spans(date(2026, 10, 5), date(2026, 11, 16))) == 31
    for low, high in (("2026-01-01", "2026-11-01"), ("2026-11-02", "2026-11-01")):
        with pytest.raises(tools.ToolRefused, match=r"92 days|before it begins"):
            reads.intraday_results(call, reads.IntradayArgs.model_validate({"from_date": low, "to_date": high}))
    for model in (reads.PeriodArgs, reads.TradesArgs, reads.IntradayArgs, reads.ReviewArgs, reads.FusionArgs, reads.DiagnosticsArgs, reads.ProtocolArgs):
        assert model.model_json_schema()["additionalProperties"] is False


# ---------------------------------------------------------------- signals
def test_signals_by_code_without_the_recorded_prices(ctx: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    with ctx.database.session() as db:
        old = activate(db, at=NOON - timedelta(days=1), protocol_sha256=protocol.PROTOCOL_V5_SHA256).experiment_id
        new = activate(db, at=NOON, protocol_sha256=protocol.PROTOCOL_V6_SHA256).experiment_id
        decide(db, NOON - timedelta(days=3))  # another session
        for n in range(40):
            decide(db, NOON - timedelta(minutes=50 - n))
        decide(db, NOON - timedelta(minutes=1), "accepted", None)
        for n in range(7):
            decide(db, NOON + timedelta(minutes=n), code="cooldown", side="SELL")
        close(db, new, 1, status="cancelled", reason="spread_at_fill")
    args = reads.SignalsArgs(from_session=SESSION, to_session=SESSION)  # an open end is today: more than 31 sessions one month later
    body = ask(ctx, reads.scalping_signals, args)
    assert {(t["experiment"], t["protocol"]): (t["accepted"], t["refused"]) for t in body["totals"]} == {(old[:8], "P5"): (1, 40), (new[:8], "P6"): (0, 7)}
    assert {(r["protocol"], r["code"]): r["n"] for r in body["refused_by_code"]} == {("P5", "spread"): 40, ("P6", "cooldown"): 7}
    assert [(r["code"], r["n"]) for r in body["not_filled"]] == [("spread_at_fill", 1)] and body["complete"] and "limit" not in body
    assert sum(r["n"] for r in ask(ctx, reads.scalping_signals, args.model_copy(update={"side": "SELL"}))["rows"]) == 7

    monkeypatch.setattr(sp, "MAX_DECISIONS", 10)
    cut = ask(ctx, reads.scalping_signals, args)
    assert not cut["complete"] and cut["limit"]["decisions_read"] == 10 and sum(r["n"] for r in cut["rows"]) == 10
    assert datetime.fromisoformat(cut["limit"]["counted_since"]) == NOON - timedelta(minutes=12)


# ---------------------------------------------------------------- the rules
def test_the_recorded_protocols(ctx: Any) -> None:
    with ctx.database.session() as db:
        activate(db, protocol_sha256=protocol.PROTOCOL_V5_SHA256)
    body = ask(ctx, reads.scalping_protocols, reads.ProtocolArgs())
    assert [p["version"] for p in body["protocols"]] == [1, 2, 3, 4, 5, 6, 7]
    assert [p["version"] for p in body["protocols"] if p["running"]] == [5]
    assert body["protocols"][5]["sha256"] == protocol.PROTOCOL_V6_SHA256 and "strategy" in body["protocols"][5]["changed_sections"]
    assert body["protocols"][0]["changed_sections"] == []
    for version in sp.PROTOCOLS:
        one = ask(ctx, reads.scalping_protocols, reads.ProtocolArgs(version=version))
        assert one["protocol"] == f"P{version}" and one["rules"] and set(one["replaced"]) <= set(one["changed_sections"])


# ---------------------------------------------------------------- now
def test_the_present_state_names_experiment_and_protocol(ctx: Any) -> None:
    now = datetime.now(UTC)
    with ctx.database.session() as db:
        first = activate(db, at=now - timedelta(days=1), protocol_sha256=protocol.PROTOCOL_V5_SHA256).experiment_id
        close(db, first, 1, at=now)
        second = activate(db, at=now - timedelta(seconds=30), protocol_sha256=protocol.PROTOCOL_V6_SHA256).experiment_id
        close(db, second, 2, at=now, net=4.0)
        close(db, second, 3, at=now, evidence="inconclusive")
        decide(db, now)
    body = ask(ctx, reads.scalping_status)
    assert {(r["experiment"], r["protocol"], r["evidence"], r["net"]) for r in body["today"]["closed"]} == {
        (first[:8], "P5", "reliable", -10.0), (second[:8], "P6", "reliable", 4.0), (second[:8], "P6", "inconclusive", -10.0)}  # fmt: skip
    assert not {"net", "n"} & set(body["today"])
    assert {(r["protocol_version"], r["evidence"]) for r in body["results"]} == {(5, "reliable"), (6, "reliable"), (6, "inconclusive")}
    assert all({"experiment", "experiment_id", "protocol_key"} <= set(r) for r in body["results"])
    assert body["followed_protocol"]["protocol_version"] == 6 and body["followed_protocol"]["running"]
    assert body["offered_protocol"]["protocol_key"] == protocol.offered(ctx.settings).key and len(body["offered_protocol"]["protocol_sha"]) == 12
    assert body["refusals_24h"] == [{"code": "spread", "n": 1}] and {r["protocol"] for r in body["recent"]} == {"P5", "P6"}
    assert "Synthetic-Demo" not in json.dumps(body) and "870" not in json.dumps(body["tick_stream"])


def test_the_tick_stream_without_source_or_machine(ctx: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    class Feed:
        def view(self) -> dict[str, Any]:
            return {"connected": False, "problem": "ConnectError: 10.20.30.40:9443 refused", "ticks": 9, "reconnections": 2, "longest_outage_s": 3.0,
                    "losses": {"buffer_full": 4}, "source": {"broker_server": "Broker-Demo"}, "gateway": "http://gw:9443",
                    "hour": {"ticks": 5, "gateway_to_api_ms": {"n": 5, "p50": 1.0, "p95": 2.0, "p99": 3.0, "max": 4.0, "raw": [BID]}}}  # fmt: skip

    monkeypatch.setattr(ctx, "tick_feed", Feed())
    body = reads._ticks(ctx, datetime.now(UTC))
    assert body["problem"] == "not shown" and body["losses"] == [{"reason": "buffer_full", "n": 4}] and body["this_hour"]["gateway_to_api_ms"]["p99"] == 3.0
    assert not re.search(r"10\.20|gw|Broker|4111", json.dumps(body))


# ---------------------------------------------------------------- intraday
VOTES: dict[str, str | None] = {"claude": "BUY", "gpt": "BUY", "gemini": "SELL", "deepseek": None}


def hold(db: Any, n: int, at: datetime) -> None:
    db.add(AnalysisRun(id=f"run-{n}", source_key=f"src-{n}", source="operator", data_origin="market", instrument="XAUUSD", timeframe="M15",
                       started_at=at, status="completed", simulated=False, provenance={}, mode="research"))  # fmt: skip
    db.add(FusionDecision(run_id=f"run-{n}", instrument="XAUUSD", action="HOLD", agreement_ratio=0.4, average_confidence=0.5, directional_score=0.1,
                          details={"levels": [BID]}))  # fmt: skip


def test_intraday_counts_the_whole_period(ctx: Any) -> None:
    now = datetime.now(UTC)
    with ctx.database.session() as db:
        for n in range(70):
            add_trade(db, n, opened=now - timedelta(days=2, minutes=n), side="BUY", votes=VOTES, profit=-50.0 if n else 200.0, reason="stop_loss" if n else "take_profit")
        add_trade(db, 200, opened=now - timedelta(days=30), side="BUY", votes=VOTES, profit=1.0, reason="expired")  # another period
        add_trade(db, 201, opened=now - timedelta(days=1), side="BUY", votes=VOTES, profit=1.0, reason="sizing_error")
        add_trade(db, 202, opened=now - timedelta(days=1), side="BUY", votes=VOTES, profit=1.0, reason="expired", engine="binance_spot")
        hold(db, 300, now - timedelta(days=1))
        run = db.get(AnalysisRun, "run-1")
        run.provenance = {"paper_trade": {"opened": True}}
        db.flush()
    body = ask(ctx, reads.intraday_results, reads.IntradayArgs())
    r = body["results"]
    assert (r["n"], r["won"], r["lost"], r["net"], r["sum_r"]) == (70, 1, 69, -3250.0, -32.5) and r["expectancy_r"] == pytest.approx(-0.4643, abs=1e-4)
    assert {x["exit_reason"]: x["n"] for x in body["by_exit"]} == {"stop_loss": 69, "take_profit": 1}
    assert body["coverage"]["excluded_sizing_error"] == 1 and body["coverage"]["complete"]
    assert (len(body["trades"]), body["pages"]) == (50, 2)
    assert len(ask(ctx, reads.intraday_results, reads.IntradayArgs(page=2))["trades"]) == 20
    assert {s["stage"] for s in body["analyses"]["by_stage"]} >= {"opened", "fusion_hold"} and body["analyses"]["holds"]
    assert not re.search(r"claude|gemini|deepseek|gpt", json.dumps(body))
    assert "never to one agent" in body["note"]


# ---------------------------------------------------------------- fusion
def test_fusion_gives_no_result_of_an_agent(ctx: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime.now(UTC)
    with ctx.database.session() as db:
        for n in range(5):
            add_trade(db, n, opened=now - timedelta(days=2, hours=n), side="BUY", votes=VOTES, profit=-50.0, reason="stop_loss")
    body = ask(ctx, reads.fusion_diagnostics, reads.FusionArgs())
    assert body["summary"]["trades"] == 5 and "agents" not in body and "agents" not in body["decisions"]
    assert {a["agent_id"] for a in body["agent_availability"]} == set(VOTES)
    for row in [*body["agent_availability"], *body["agreement_of_pairs"]]:
        assert not [k for k in row if re.search(r"profit|net|_r$|win|won|hit|result|precision|expectancy|score", k)], row

    def shadow(pairs: int) -> list[dict[str, Any]]:
        both = {"evaluable_pairs": pairs, "mean_difference_r": 0.77, "interval_95": [0.1, 1.4], "status": "x", "arms": {"a": 0.77}}
        return [{"key": "k", "kind": "shadow", "question": "q", "status": "collecting", "observation_start": None, "counts": {"pairs_evaluable": pairs},
                 "evidence": {"comparison": both, "five_agent_epoch": {"comparison": both}}, "entry_improvement": 0.77}]  # fmt: skip

    from maq_api.fusion2 import results
    from maq_api.fusion2 import shadow as report

    monkeypatch.setattr(report, "report", lambda *_: shadow(results.MIN_PAIRS - 1))
    assert "0.77" not in json.dumps(ask(ctx, reads.fusion_diagnostics, reads.FusionArgs())["experiments"])
    monkeypatch.setattr(report, "report", lambda *_: shadow(results.MIN_PAIRS))
    [shown] = ask(ctx, reads.fusion_diagnostics, reads.FusionArgs())["experiments"]
    assert shown["comparison"]["mean_difference_r"] == 0.77 and "arms" not in shown["comparison"]


def test_heavy_reads_wait_for_a_slot_before_a_connection(ctx: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    @contextmanager
    def full() -> Iterator[None]:
        raise ledger_cache.DisplayBusy
        yield

    def no_session() -> Any:
        raise AssertionError("a connection was taken without a slot")

    monkeypatch.setattr(ledger_cache, "heavy_turn", full)
    monkeypatch.setattr(ctx.database, "session", no_session)
    call = tools.Call(ctx, "general", "chat", None)
    heavy: list[tuple[Callable[..., Any], BaseModel]] = [
        (reads.scalping_period, reads.PeriodArgs()), (reads.scalping_signals, reads.SignalsArgs()), (reads.intraday_results, reads.IntradayArgs()),
        (reads.fusion_diagnostics, reads.FusionArgs()), (reads.session_review_pack, reads.ReviewArgs())]  # fmt: skip
    for run, args in heavy:
        with pytest.raises(tools.ToolRefused) as refused:
            run(call, args)
        assert refused.value.code == "busy"


# ---------------------------------------------------------------- diagnostics
@pytest.mark.parametrize("text", [
    "login 52641234 refused", "account 870", "connected to ICMarketsSC-Demo", "10.20.30.40 refused", "GET http://gateway/health", "gateway:9443 timed out",
    "no route to db.internal", "/srv/techi/state", "C:\\MT5\\terminal", "user *****870", "ops@example.com", "price 4111.17", "entry at 4,111.17",
    "password wrong", "token abcdefghijklmnopqrstuvwxyz0123", "hostname unknown", "fe80::1", "x" * 201, "line\nbreak", "", None, 5])  # fmt: skip
def test_an_unsafe_text_is_dropped(text: Any) -> None:
    assert reads.safe_text(text) is None


@pytest.mark.parametrize("text", ["scheduler stopped after 3 failures", "tick stream reconnected in 2.5 s", "daily limit reached (12 of 12)"])
def test_a_plain_text_stays(text: str) -> None:
    assert reads.safe_text(text) == text


def test_diagnostics_without_logins_and_with_failing_parts(ctx: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime.now(UTC)
    with ctx.database.session() as db:
        for n in range(3):
            db.add(SystemEvent(ts=now - timedelta(minutes=n), category="broker", severity="error", code="link_lost", source="broker_monitor",
                               message="login 52641234 at Broker-Demo", details={"login": "52641234", "bid": BID}))  # fmt: skip
        db.add(SystemEvent(ts=now, category="system", severity="warning", code="slow", source="api", message="wait was slow"))
        db.add(SystemEvent(ts=now - timedelta(hours=30), category="system", severity="critical", code="old", source="api", message="old"))
    body = ask(ctx, reads.diagnostics, reads.DiagnosticsArgs())
    events = {e["code"]: e for e in body["system_events"]["events"]}
    assert events["link_lost"]["n"] == 3 and events["link_lost"]["message"] is None and events["slow"]["message"] == "wait was slow" and "old" not in events
    assert "52641234" not in json.dumps(body) and "Broker-Demo" not in json.dumps(body)
    assert {"release", "tick_stream", "db_pool", "server_checks", "backup", "components", "terminals", "scheduler", "system_events"} <= set(body)
    assert not [k for k, v in body.items() if isinstance(v, dict) and "unavailable" in v]
    assert len(body["terminals"]) == 2 and body["scheduler"]["quota"] and body["release"]["started_at"]

    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("secret detail")

    monkeypatch.setattr(reads, "_scheduler", broken)
    monkeypatch.setattr(reads, "_backup", broken)
    failed = ask(ctx, reads.diagnostics, reads.DiagnosticsArgs(hours=168))
    assert failed["scheduler"] == failed["backup"] == {"unavailable": "read_failed"} and "secret detail" not in json.dumps(failed)
    assert "old" in {e["code"] for e in failed["system_events"]["events"]}


# ---------------------------------------------------------------- approvals
def test_what_waits_for_the_operator(ctx: Any) -> None:
    now = datetime.now(UTC)
    with ctx.database.session() as db:
        for n, (status, days) in enumerate((("awaiting_approval", 1), ("awaiting_approval", -1), ("rejected", 1))):
            db.add(AssistantTask(id=f"task-{n}", kind="approve_draft", title=f"Task {n}", summary="evidence body", params={"level": BID},
                                 params_sha256="0" * 64, status=status, created_at=now - timedelta(days=2), expires_at=now + timedelta(days=days),
                                 decided_by="operator-1"))  # fmt: skip
    body = ask(ctx, reads.pending_approvals)
    assert [t["title"] for t in body["assistant_tasks"]] == ["Task 0"] and body["waiting"] >= 1
    assert "evidence body" not in json.dumps(body) and "operator-1" not in json.dumps(body) and body["sources_not_read"] == []
    assert all(set(a) == {"kind", "gate", "title", "since", "page", "urgency", "done_by", "blocked"} for a in body["actions"])


# ---------------------------------------------------------------- one session
def test_the_review_pack_of_a_session(ctx: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    with ctx.database.session() as db:
        e = activate(db, at=NOON - timedelta(days=2)).experiment_id
        for n in range(40):
            close(db, e, n, at=NOON + timedelta(seconds=n))
        for n in range(20):
            decide(db, NOON, strategy=f"s{n}")
        add_trade(db, 1, opened=NOON, side="BUY", votes=VOTES, profit=-50.0, reason="stop_loss")
        add_trade(db, 2, opened=NOON - timedelta(days=1), side="BUY", votes=VOTES, profit=-50.0, reason="stop_loss")
        hold(db, 3, NOON)
        content = {"name": "Study", "status": "completed", "outcome": {"result": "NO_GO"}, "seen": BID}
        for version, at in ((1, NOON - timedelta(days=4)), (2, NOON)):
            db.add(ConfigVersion(kind=campaigns.KIND, doc_key="rc-0007", version=version, status="superseded" if version == 1 else "active", content=content, content_sha256="0" * 64, created_at=at))
        db.add(SystemEvent(ts=NOON, category="system", severity="warning", code="slow", source="api", message="slow"))
    args = reads.ReviewArgs(session=SESSION)
    body = ask(ctx, reads.session_review_pack, args)
    assert len(json.dumps(body).encode()) < 40_000
    assert body["session"]["finished"] and body["unavailable"] == []
    assert body["scalping"]["totals"][0]["n"] == 40 and body["scalping_signals"]["totals"][0]["refused"] == 20
    assert body["intraday"]["results"]["n"] == 1 and body["analyses"]["runs"] == 2
    assert {a["agent"]: (a["asked"], a["usable_answers"]) for a in body["agents"]["agents"]} == {**dict.fromkeys(("claude", "gpt", "gemini"), (1, 1)), "deepseek": (1, 0)}
    [campaign] = body["research"]["campaigns"]
    assert (campaign["key"], campaign["outcome"], campaign["finished"]) == ("rc-0007", "NO_GO", True)
    assert {i["part"]: i["n"] for i in body["insufficient"]} == {"intraday trades": 1, "analyses": 2}
    assert body["market"]["closes_at"].startswith("2026-11-18T22:00") and body["market"]["opens_at"].startswith("2026-11-17T23:00")

    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("x")

    monkeypatch.setattr(reads, "_intraday_trades", broken)
    monkeypatch.setattr(reads, "_signals", broken)
    partly = ask(ctx, reads.session_review_pack, args)
    assert {u["part"] for u in partly["unavailable"]} == {"intraday", "scalping_signals"} and partly["scalping"]["totals"][0]["n"] == 40
    empty = ask(ctx, reads.session_review_pack, reads.ReviewArgs(session=date(2026, 11, 13)))
    assert "scalping reliable" in {i["part"] for i in empty["insufficient"]}
    assert ask(ctx, reads.session_review_pack, reads.ReviewArgs())["session"]["finished"]
    with pytest.raises(tools.ToolRefused):
        reads.session_review_pack(tools.Call(ctx, "general", "chat", None), reads.ReviewArgs(session=date(2099, 1, 5)))


def test_a_crowded_answer_loses_rows_and_says_so(ctx: Any) -> None:
    with ctx.database.session() as db:
        runs = [activate(db, at=NOON - timedelta(days=20 - n)).experiment_id for n in range(4)]
        for n in range(1600):
            close(db, runs[n % 4], n, at=NOON - timedelta(days=n % 3), strategy=f"strategy-{n % 25}", side="BUY" if n % 2 else "SELL",
                  reason=("stop_loss", "take_profit", "time")[n % 7 % 3], evidence="reliable" if n % 5 else "inconclusive")  # fmt: skip
        for n in range(1500):
            decide(db, NOON, code=f"code_{n % 30}", strategy=f"strategy-{n % 25}")
    body = ask(ctx, reads.scalping_period, of("2026-11-16", "2026-11-18"))
    assert body["truncated"] and body["cut"]["rows"]["shown"] < body["cut"]["rows"]["of"]
    assert sum(t["n"] for t in body["totals"]) == 1600  # figures are never cut
    pack = ask(ctx, reads.session_review_pack, reads.ReviewArgs(session=SESSION))
    assert len(json.dumps(pack).encode()) < 40_000 and pack["scalping"]["truncated"] and pack["unavailable"] == []


def test_reading_changes_nothing(ctx: Any) -> None:
    with ctx.database.session() as db:
        close(db, activate(db, at=NOON - timedelta(days=2)).experiment_id, 1)
        add_trade(db, 1, opened=NOON, side="BUY", votes=VOTES, profit=-50.0, reason="stop_loss")

    def rows() -> list[int]:
        with ctx.database.session() as db:
            return [int(db.scalar(select(func.count()).select_from(m)) or 0) for m in (ScalpPosition, ScalpEvent, SignalPaperTrade, AnalysisRun, ConfigVersion, AssistantTask)]

    before = rows()
    every: list[tuple[Callable[..., Any], BaseModel]] = [
        (reads.scalping_status, PAGE_NONE), (reads.scalping_period, reads.PeriodArgs()), (reads.scalping_trades, reads.TradesArgs()),
        (reads.scalping_signals, reads.SignalsArgs()), (reads.scalping_protocols, reads.ProtocolArgs(version=6)),
        (reads.intraday_results, reads.IntradayArgs()), (reads.diagnostics, reads.DiagnosticsArgs()), (reads.fusion_diagnostics, reads.FusionArgs()),
        (reads.pending_approvals, PAGE_NONE), (reads.session_review_pack, reads.ReviewArgs(session=SESSION))]  # fmt: skip
    for run, args in every:
        ask(ctx, run, args)
    assert rows() == before
