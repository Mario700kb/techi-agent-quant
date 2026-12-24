"""v03.24.1 (AI Fusion 2.1.1 corrective release): the protection rule as the frozen protocol states it (AF21-04), the PAPER
result of a decision (AF21-08), bounded reads with unchanged numbers (AF21-05, -06, -15). Synthetic data only."""

from __future__ import annotations

import bisect
import itertools
import random
from collections import Counter
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from maq_api.db.models import (
    AnalysisRequest,
    AnalysisRun,
    ConfigVersion,
    EvolutionMember,
    FusionDecision,
    MarketSnapshot,
    Signal,
    SignalPaperTrade,
)
from maq_api.fusion2 import activation, flags, management, s0, shadow
from maq_api.fusion2 import position_manager as pm
from maq_api.research import campaigns, ledger_cache, trial_ledger
from maq_api.routes import research_learning as rl
from maq_api.scheduling import settings as modes
from maq_api.scheduling.gate import Decision
from maq_api.services import config_versions as cv
from maq_api.services import paper_outcome, signal_paper

from .test_fusion2_engine import AGENTS, T0, parsed, position, quote, rec
from .test_fusion2_integration import Desk, desk, switch  # noqa: F401
from .test_fusion21 import advise, approve, arms, live, stages  # noqa: F401
from .test_signal_paper import XAUUSD, FakeMonitor
from .test_trial_accounting_v2 import _evidence, _factory

AT = T0 + timedelta(minutes=1)
EID = "e" * 63 + "1"
BE: dict[str, Any] = {"kind": "breakeven"}


def stop(price: float) -> dict[str, Any]:
    return {"kind": "stop", "price": price}


def trail(distance: float) -> dict[str, Any]:
    return {"kind": "trail", "distance": distance}


def judge(*given: Any, side: str = "BUY", **change: Any) -> management.Outcome:
    """One round: a protection proposal, an action name or None (no answer) per agent."""
    answers = {}
    for agent, item in zip(AGENTS, given, strict=True):
        if isinstance(item, dict):
            answers[agent] = rec("PROTECT", agent, protection=item, **change)
        elif item is not None:
            answers[agent] = rec(item, agent, **change)
    return management.aggregate(answers, AGENTS, position(side), AT)


# ================================================================ AF21-04: the frozen protection rule
def test_no_protocol_plan_or_experiment_identity_changed() -> None:
    """The values in production since 2026-12-15 15:30 UTC. Another value is another experiment."""
    assert {k: shadow.protocol_sha256(k)[:16] for k in shadow.PROTOCOLS} == {
        "SQ-XAU-EXIT-01": "459d5a9c79c61add", "SQ-XAU-PLAN-01": "03f87d272632e259", "SQ-XAU-A0-00": "5c216059fa78bc1d",
        "SQ-XAU-EXIT-02": "4026ae0ce8290ee1", "SQ-XAU-EXIT-03": "bf47ed773e1bfc5b", "SQ-XAU-ENTRY-01": "ba994d2a8eadf148",
        "SQ-XAU-SCALP-01": "cdedfc6e8cf11276"}  # fmt: skip
    assert activation.plan_sha256() == "5c435167861f14edeac22b7e5e3ccbce4073816a41ee5014297aecd32fa1fa8f"
    assert activation.plan()["experiments"][s0.EXPERIMENT][:16] == "fb6a14df4213daa0"
    text = shadow.PROTOCOLS[shadow.AI_EXPERIMENT]["recommendations"]["aggregation"]
    assert text.startswith(management.AGGREGATION) and "2 equal proposals to protect" in text
    assert (management.MIN_PROTECT, management.MIN_EXIT, management.MAX_DISSENT) == (2, 3, 1)


@pytest.mark.parametrize(("given", "kind"), [
    ((BE, BE, trail(4), stop(995)), "breakeven"),  # two equal, two different
    ((BE, BE, BE, stop(995)), "breakeven"),  # three equal, one different (the round of 2026-12-16 09:00)
    ((BE, BE, BE, BE), "breakeven"),
    ((trail(4), trail(6), BE, None), "trail"),
    ((stop(995), stop(997), BE, "KEEP"), "stop"),
])  # fmt: skip
@pytest.mark.parametrize("order", [0, 1, 2, 3])
def test_the_largest_equal_group_decides_whatever_the_order(given: tuple[Any, ...], kind: str, order: int) -> None:
    out = judge(*given[order:], *given[:order])
    assert (out.action, out.code) == ("PROTECT", "consensus") and out.recommendation and out.recommendation.protection
    assert out.recommendation.protection.kind == kind
    assert out.record()["protect_rule"] == management.PROTECT_RULE


@pytest.mark.parametrize("given", [
    (BE, BE, stop(995), stop(996)),  # two groups of two (the round of 2026-12-16 09:15)
    (BE, BE, trail(4), trail(5)), (trail(4), trail(5), stop(995), stop(996)),
    (BE, trail(4), stop(995), None), (BE, trail(4), "KEEP", None),
])  # fmt: skip
def test_equal_groups_and_single_proposals_are_a_conflict(given: tuple[Any, ...]) -> None:
    out = judge(*given)
    assert (out.action, out.code, out.recommendation) == (None, "conflicting_protection", None)


def test_the_least_aggressive_proposal_of_the_group_is_used_on_both_sides() -> None:
    assert judge(stop(995), stop(997), BE, None).recommendation.protection.price == 995  # type: ignore[union-attr]
    assert judge(stop(1005), stop(1003), BE, None, side="SELL").recommendation.protection.price == 1005  # type: ignore[union-attr]
    assert judge(trail(4), trail(6), BE, None).recommendation.protection.distance == 6  # type: ignore[union-attr]
    # the agent outside the group has no influence on the level and is not named as agreeing
    out = judge(stop(995), stop(997), trail(0.5), None)
    assert out.recommendation and out.recommendation.reason.startswith("2 agreeing agents: claude, deepseek")


def test_stale_malformed_and_misaddressed_proposals_never_complete_a_group() -> None:
    late = rec("PROTECT", "deepseek", protection=BE, valid_until=T0 + timedelta(seconds=40))
    wrong = rec("PROTECT", "deepseek", protection=BE, position_id="other")
    old = rec("PROTECT", "deepseek", protection=BE, expected_state_version=2)
    broken = rec("PROTECT", "deepseek", protection={"kind": "breakeven", "price": 1.0, "extra": 1})
    for second in (late, wrong, old, broken, None):
        answers = {"claude": rec("PROTECT", "claude", protection=BE), "deepseek": second,
                   "gemini": rec("PROTECT", "gemini", protection=trail(4))}  # fmt: skip
        out = management.aggregate(answers, AGENTS, position(), AT)
        assert out.action is None and out.code == "conflicting_protection" and "deepseek" in out.refused


def _before_v03241(proposals: list[str], keep: int, out: int) -> str | None:
    """The earlier rule as written: every protection proposal of one kind."""
    if out:
        return None
    if len(proposals) >= 2 and keep <= len(proposals):
        return proposals[0] if len(set(proposals)) == 1 else None
    return None


def test_every_combination_only_adds_decisions_the_protocol_asks_for() -> None:
    """All 6^4 rounds: what the earlier rule decided stays the same; a new decision always has a group of at least two
    equal proposals that is larger than any other; CLOSE, INVALIDATE and KEEP are untouched."""
    items: dict[str, Any] = {"b": BE, "t": trail(4), "s": stop(995), "K": "KEEP", "C": "CLOSE", "-": None}
    kinds = {"b": "breakeven", "t": "trail", "s": "stop"}
    added = 0
    for letters in itertools.product(items, repeat=4):
        out = judge(*[items[x] for x in letters])
        proposals = [kinds[x] for x in letters if x in kinds]
        n_out = letters.count("C")
        before = _before_v03241(proposals, letters.count("K"), n_out)
        if before is not None:
            assert out.action == "PROTECT" and out.recommendation.protection.kind == before  # type: ignore[union-attr]
        elif out.action == "PROTECT":
            added += 1
            (kind, size), *rest = Counter(proposals).most_common()
            assert size >= 2 and all(n < size for _, n in rest) and not n_out
            assert out.recommendation.protection.kind == kind  # type: ignore[union-attr]
        if n_out >= 3:
            assert out.action == "CLOSE"
    assert added > 0


@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_an_agreed_protection_never_widens_the_stop_or_the_risk(side: str) -> None:
    sign = 1 if side == "BUY" else -1
    rng = random.Random(211)
    for _ in range(400):
        held = position(side, stop=1000 - sign * rng.uniform(0, 10))
        now = quote(1000 + sign * rng.uniform(-5, 25), side)
        level = 1000 + sign * rng.uniform(-15, 25)
        given = rng.choice([(BE, BE, trail(3), stop(level)), (stop(level), stop(level + sign), BE, None),
                            (trail(rng.uniform(0.1, 20)), trail(3), BE, "KEEP")])  # fmt: skip
        answers = {a: rec("PROTECT" if isinstance(g, dict) else g, a, **({"protection": g} if isinstance(g, dict) else {}))
                   for a, g in zip(AGENTS, given, strict=True) if g is not None}  # fmt: skip
        out = management.aggregate(answers, AGENTS, held, AT)
        step = pm.step(held, now, policy="P-AI", recommendation=out.recommendation)
        if step.close_reason is None:
            assert sign * (step.position.stop - held.stop) >= -pm.EPS
            assert step.position.volume == held.volume and step.position.side == side
            if step.stop_moved:
                gap = sign * (now.exit_price(side) - step.position.stop)
                assert gap >= pm.MIN_PROPOSED_DISTANCE_R * 10 - 1e-6  # 1 R = 10: never a close in disguise


@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_boundaries_of_breakeven_and_trailing_proposals(side: str) -> None:
    sign = 1 if side == "BUY" else -1

    def after(price: float, protection: dict[str, Any], **extra: Any) -> pm.Step:
        return pm.step(position(side, **extra), quote(1000 + sign * price, side), policy="P-AI",
                       recommendation=parsed(action="PROTECT", protection=protection))  # fmt: skip

    assert after(2.5, BE).position.stop == 1000.0  # exactly 0.25 R away
    assert "protection_refused:proposed_stop_too_close" in after(2.49, BE).notes
    assert after(12, BE, breakeven_done=True).stop_moved is None  # once
    assert after(5, trail(2.5)).position.stop == pytest.approx(1000 + sign * 2.5)
    assert after(5, trail(2.49)).stop_moved is None
    assert after(5, trail(15)).stop_moved is None  # at the present stop: nothing to tighten


@pytest.mark.parametrize(("price", "reason"), [(980.0, "stop_loss"), (1031.0, "take_profit")])
def test_stop_or_target_and_an_agreed_protection_at_the_same_quote(desk: Desk, price: float, reason: str) -> None:  # noqa: F811
    switch(desk.client, flags.POSITION_INTELLIGENCE)
    desk.start(shadow.AI_EXPERIMENT)
    trade_id = desk.open()
    desk.poll(1006.0)
    assert advise(desk, "PROTECT", protection=BE)["code"] == "consensus"
    desk.poll(price)
    desk.poll(price)
    both = arms(desk, shadow.AI_EXPERIMENT)
    assert {a: r.close_reason for a, r in both.items()} == {"A0": reason, "P-AI": reason}
    trade = next(t for t in desk.rows(SignalPaperTrade) if t.id == trade_id)
    assert trade.status == "closed" and trade.close_reason == reason and len(desk.rows(SignalPaperTrade)) == 1


# ================================================================ AF21-08: the PAPER result
REFUSED = "reward/risk 0.69 below the minimum 1: take profit 12 and stop 17.4846 from the entry 1000"


def seed(client: TestClient, *, action: str = "SELL", risk: str = "approved", paper: Any = None, trade: str | None = None,
         simulated: bool = False, request: str | None = None) -> str:  # fmt: skip
    now = datetime.now(UTC)
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        run = AnalysisRun(source_key=f"k{random.random()}", source="operator", data_origin="demo", instrument="XAUUSD",
                          timeframe="M15", started_at=now, completed_at=now, status="completed", agents_ok=4, agents_failed=0,
                          simulated=simulated, provenance={"paper_trade": paper} if paper is not None else {})  # fmt: skip
        if request is not None:
            row = AnalysisRequest(instrument="XAUUSD", timeframe="M15", mode="research", agents={"ids": ["gpt"]},
                                  state=request, paid_calls=1)  # fmt: skip
            db.add(row)
            db.flush()
            run.request_id = row.id
        db.add(run)
        db.flush()
        db.add(FusionDecision(run_id=run.id, instrument="XAUUSD", action=action, agreement_ratio=1.0, regime_ok=True,
                              details={"counts": {"BUY": 0, "SELL": 0, "HOLD": 4}}))  # fmt: skip
        signal = Signal(run_id=run.id, instrument="XAUUSD", research_action=action,
                        final_action=action if risk == "approved" else "HOLD", risk_outcome=risk, data_origin="demo",
                        warnings={"items": ["max_trades"]} if risk == "rejected" else None, created_at=now)  # fmt: skip
        db.add(signal)
        if trade is not None:
            db.add(SignalPaperTrade(run_id=run.id, engine=trade, instrument="XAUUSD", side=action, volume=0.1, entry_price=1000,
                                    stop_loss=1010, take_profit=985, risk_money=100, status="open", opened_at=now,
                                    expires_at=now + timedelta(hours=1),
                                    details={"proposed_sl_distance": 8, "used_sl_distance": 10, "reward_risk": 1.5}))  # fmt: skip
        db.flush()
        return str(signal.id)


CASES: list[tuple[dict[str, Any], str, str, str]] = [
    ({"trade": "mt5"}, "EXECUTED", "opened", "passed"),
    ({"trade": "mt5", "paper": {"opened": True, "trade_id": "x"}}, "EXECUTED", "opened", "passed"),
    ({"paper": {"opened": False, "reason": REFUSED}}, "REJECTED", "reward_risk_below_minimum", "stopped"),
    ({"paper": {"opened": False, "reason": "insufficient_margin: 1", "reason_code": "insufficient_margin"}}, "REJECTED",
     "insufficient_margin", "stopped"),
    ({"paper": {"opened": False, "reason": "some older text"}}, "REJECTED", "entry_refused", "stopped"),
    ({"paper": {"opened": False, "reason": "a PAPER SELL XAUUSD position is already open"}}, "NOT_EXECUTED",
     "position_already_open", "passed"),
    ({"risk": "rejected"}, "REJECTED", "risk_rejected", "not_reached"),
    ({"action": "HOLD", "risk": "not_applicable"}, "NOT_EXECUTED", "all_agents_hold", "not_reached"),
    ({"simulated": True}, "NOT_EXECUTED", "simulated", "not_reached"),
    ({"request": "running"}, "PENDING", "pending", "waiting"),
    ({"request": "completed"}, "UNKNOWN", "not_recorded", "unknown"),
    ({}, "UNKNOWN", "not_recorded", "unknown"),
    ({"trade": "binance_veto"}, "UNKNOWN", "not_recorded", "unknown"),  # another ledger is never the baseline result
]  # fmt: skip


@pytest.mark.parametrize(("facts", "status", "code", "entry"), CASES)
def test_every_signal_names_its_paper_result_and_never_guesses(
    client: TestClient, facts: dict[str, Any], status: str, code: str, entry: str
) -> None:
    signal = seed(client, **facts)
    one = client.get(f"/api/v1/signals/{signal}").json()
    listed = client.get("/api/v1/signals").json()["items"][0]
    assert one["paper_execution"] == listed["paper_execution"]
    found = one["paper_execution"]
    assert (found["status"], found["code"], found["ledger"]) == (status, code, "baseline_paper")
    assert [s["key"] for s in found["steps"]] == ["fusion", "risk", "entry", "paper"]
    assert found["steps"][2]["state"] == entry
    assert (found["steps"][3]["state"] == "passed") == (status == "EXECUTED")  # an approval alone is never an execution
    assert one["execution_permitted"] is False


def test_the_recorded_distances_are_shown(client: TestClient) -> None:
    refused = client.get(f"/api/v1/signals/{seed(client, paper={'opened': False, 'reason': REFUSED})}").json()
    assert refused["paper_execution"]["facts"] == {"reward_risk": 0.69, "min_reward_risk": 1.0, "target_distance": 12.0,
                                                   "effective_stop_distance": 17.4846}  # fmt: skip
    opened = client.get(f"/api/v1/signals/{seed(client, trade='mt5')}").json()["paper_execution"]
    assert opened["facts"] == {"proposed_stop_distance": 8, "effective_stop_distance": 10, "target_distance": 15, "reward_risk": 1.5}
    assert opened["trade_status"] == "open"


def _sized(**change: Any) -> Any:
    monitor = FakeMonitor()
    monitor.snapshot.specs["XAUUSD"] = dict(XAUUSD)
    monitor.quote(1000.0, 1000.2, "XAUUSD")
    args: dict[str, Any] = {
        "side": "SELL", "instrument": "XAUUSD", "final_signal": {"risk": {"stop_loss_pips": 600, "take_profit_pips": 1200}},
        "per_trade_risk": 0.01, "atr_value": 8.0, "checks": dict(signal_paper.DEFAULT_ENTRY_CHECKS), "now": AT,
        "account_balance": 10_000.0, "structure_cfg": {"enabled": True, "max_stop_atr": 3.0, "lookback_bars": 20,
                                                       "buffer_atr": 0.1, "buffer_spread": 2.0}}  # fmt: skip
    return signal_paper.sized_entry(SimpleNamespace(), monitor, **{**args, **change})  # type: ignore[arg-type]


def test_refusals_keep_their_text_and_name_a_code_and_the_distances(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("maq_api.services.bar_context.nearest_level", lambda *_a: {"price": 1016.66, "time": "t"})
    widened = _sized(structure_bars=[{"x": 1}])
    assert widened == "reward/risk 0.69 below the minimum 1: take profit 12 and stop 17.46 from the entry 1000"
    assert widened.code == "reward_risk_below_minimum"
    assert widened.facts == pytest.approx({"proposed_stop_distance": 6.0, "effective_stop_distance": 17.46,
                                           "target_distance": 12.0, "reward_risk": 12 / 17.46, "min_reward_risk": 1.0})  # fmt: skip
    tight = _sized(final_signal={"risk": {"stop_loss_pips": 100, "take_profit_pips": 1200}})
    assert tight.startswith("stop too tight: 1 from the entry, minimum 4 ") and tight.code == "stop_too_tight"
    far = _sized(final_signal={"risk": {"stop_loss_pips": 3000, "take_profit_pips": 9000}})
    assert far.startswith("stop too far: 30 from the entry") and far.code == "stop_too_far"
    for text in (widened, tight, far):  # a record of the text alone gives the same code
        assert paper_outcome.classify(str(text))[0] == text.code


# ================================================================ AF21-05 / -06 / -15: bounded reads, same numbers
def test_the_learning_reads_hold_the_trades_of_one_record_only(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    trades = [{"trade_id": "1", "entry_time": "2024-03-04T10:00:00Z", "exit_time": "2024-03-04T11:00:00Z", "side": "buy",
               "net": "5", "gross": "6"}]  # fmt: skip
    monkeypatch.setattr(rl, "_rows", lambda _db, key: calls.append(key) or [dict(t) for t in trades])
    window = {"window_start": datetime(2024, 3, 4, tzinfo=UTC), "window_end": datetime(2024, 3, 9, tzinfo=UTC)}
    reads = rl._Reads(None)
    rows = [SimpleNamespace(evidence_id=k, **window) for k in "abc"]
    first = [reads.returns(r) for r in rows]
    assert reads._latest is not None and reads._latest[0] == "c"  # a and b are already released
    assert [reads.returns(r) for r in rows] == first and calls == ["a", "b", "c"]  # derived once, kept
    trades[0]["entry_time"] = "2026-09-01T10:00:00Z"  # the protected window: refused, remembered, no trades kept alive
    bad = SimpleNamespace(evidence_id="x", **window)
    for _ in range(2):
        with pytest.raises(rl.diagnostics.DiagnosticsError) as refused:
            reads.returns(bad)
        assert refused.value.code == "protected_window" and "protected" in str(refused.value)
    assert calls == ["a", "b", "c", "x"] and reads._refused["x"].__traceback__ is None


def test_the_document_list_reads_no_content(client: TestClient) -> None:
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        for v, status in ((1, "superseded"), (2, "active"), (3, "pending")):
            db.add(ConfigVersion(kind="research_campaign", doc_key="rc-0001", version=v, status=status, content={"v": v},
                                 content_sha256=f"{v:064d}"))  # fmt: skip
    seen: list[str] = []
    with database.session() as db:
        listen = lambda *a: seen.append(a[2])  # noqa: E731
        event.listen(database.engine, "before_cursor_execute", listen)
        try:
            found = cv.documents(db, "research_campaign")
        finally:
            event.remove(database.engine, "before_cursor_execute", listen)
    assert (found[0]["versions"], found[0]["latest_version"], found[0]["active_version"], found[0]["pending_versions"]) == (3, 3, 2, [3])
    assert len(seen) == 1 and "content" not in seen[0]


def test_the_pages_share_one_ledger_computation_until_an_input_changes(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        _factory(db)
    ledger_cache.clear(force=True)
    campaigns._TRIAL_MEMO.clear()
    runs: list[int] = []
    real = trial_ledger.accounting
    monkeypatch.setattr(trial_ledger, "accounting", lambda *a, **k: runs.append(1) or real(*a, **k))
    try:
        with database.session() as db:
            page = ledger_cache.get(db)
            header = campaigns.trial_view_memo(db)
            assert len(runs) == 1 and (header["n_raw"], header["n_sel"]) == (page["n_raw"], page["n_sel"])
            assert {k: v for k, v in page.items() if k != "cache"} == ledger_cache.compute(db)
        before = len(runs)
        with database.session() as db:
            _evidence(db, EID, "0" * 64)
        with database.session() as db:
            assert campaigns.trial_view_memo(db)["n_raw"] == header["n_raw"] + 1
            assert len(runs) == before  # v03.34.2: the header counts, it never computes the ledger's statistics
            assert ledger_cache.shared(db)["n_raw"] == header["n_raw"] + 1 and len(runs) == before + 1
        # a count that cannot be read is never kept
        monkeypatch.setattr(trial_ledger, "_factor_looks", lambda _s: None)
        ledger_cache.clear(force=True)
        with database.session() as db:
            ledger_cache.shared(db)
            ledger_cache.shared(db)
        assert len(runs) == before + 3 and ledger_cache._last is None
    finally:
        ledger_cache.clear()
        campaigns._TRIAL_MEMO.clear()


def _earlier_marks(quotes: list[tuple[datetime, float, float, str | None]], trade: SignalPaperTrade, at: float) -> float | None:
    """The mark as the earlier curve found it: every quote in memory, the last one at or before the point."""
    server = ((trade.details or {}).get("quote_provenance") or {}).get("broker_server")
    rows = sorted((q for q in quotes if server is None or q[3] == server), key=lambda q: q[0])
    index = bisect.bisect_right([q[0].timestamp() for q in rows], at) - 1
    return None if index < 0 else (rows[index][1] if trade.side == "BUY" else rows[index][2])


def test_the_balance_curve_is_the_one_from_all_quotes(client: TestClient) -> None:
    rng = random.Random(6)
    start, now = datetime(2026, 1, 5, tzinfo=UTC), datetime(2026, 1, 9, tzinfo=UTC)
    quotes, at = [], start - timedelta(minutes=3)
    while at < now:
        at += timedelta(seconds=rng.choice([7, 31, 600, 5400]), microseconds=rng.randrange(1_000_000))
        quotes.append((at, 1000 + rng.random() * 20, 1000.5 + rng.random() * 20, rng.choice(["A-Demo", "B-Demo", None])))
    trades = []
    for i in range(12):
        opened = start + timedelta(hours=7 * i, seconds=rng.randrange(60))
        closed = None if i == 11 else opened + timedelta(minutes=rng.randrange(5, 400))
        details: dict[str, Any] = {"tick_size": 0.01, "tick_value_used": 1.0}
        if i % 3:
            details["quote_provenance"] = {"broker_server": "A-Demo" if i % 2 else "B-Demo"}
        trades.append(SignalPaperTrade(
            id=f"t{i}", run_id=None, engine="mt5", instrument="XAUUSD", side="BUY" if i % 2 else "SELL", volume=0.1,
            entry_price=1010.0, stop_loss=900, take_profit=None, status="open" if closed is None else "closed", opened_at=opened,
            expires_at=opened + timedelta(days=9), closed_at=closed, profit=None if closed is None else rng.uniform(-50, 50),
            close_reason=None if closed is None else "expired", details=details))  # fmt: skip
    # a close exactly at a quote: that quote is the last one at or before it
    quotes.append((trades[2].closed_at, 1003.0, 1003.5, "B-Demo"))
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        db.add_all(MarketSnapshot(instrument="XAUUSD", bid=b, ask=a, quote_time=t, observed_at=t, source="x", data_origin="demo",
                                  broker_server=s) for t, b, a, s in quotes)  # fmt: skip
        db.flush()
        signal_paper._CURVE_CACHE.clear()
        statements: list[str] = []
        listen = lambda *a: statements.append(a[2])  # noqa: E731
        event.listen(database.engine, "before_cursor_execute", listen)
        try:
            curve, marks = signal_paper.equity_curve(db, trades, now=now)
        finally:
            event.remove(database.engine, "before_cursor_execute", listen)
        signal_paper._CURVE_CACHE.clear()
    assert len(marks) == 11 and len(curve) > 250 and len(statements) <= 6
    differs = 0
    for point in curve:
        when = datetime.fromisoformat(point["ts"])
        realized = 10_000 + sum(t.profit or 0 for t in trades if t.closed_at and t.closed_at <= when)
        floating = 0.0
        for t in trades:
            if t.opened_at <= when and (t.closed_at is None or t.closed_at > when):
                mark = _earlier_marks(quotes, t, when.timestamp())
                if mark is not None:
                    floating += (mark - 1010.0) * (1 if t.side == "BUY" else -1) / 0.01 * 0.1
        assert point["balance"] == pytest.approx(realized, abs=0.011)
        assert point["equity"] == pytest.approx(realized + floating, abs=0.011)
        differs += point["equity"] != point["balance"]
    assert differs > 20


def _screenings(db: Any, n: int = 7) -> None:
    daily = {f"2024-03-{d:02d}": float(d % 5 - 2) for d in range(4, 30)}
    for k in range(n):  # 5 distinct hypotheses at most
        db.add(EvolutionMember(campaign_key=f"ev-{k // 5}", member_key=f"{k % 5:064x}", version_id=f"{k:064x}", generation=k,
                               origin="random", niche="n", parents=[], spec={}, status="screened",
                               metrics={"base": {"daily": daily}}))  # fmt: skip


def test_screenings_are_counted_and_reduced_in_portions(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """The portion is a memory limit, never a result: one record at a time gives the same ledger."""
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        _factory(db)
        _evidence(db, EID, "0" * 64)
        _screenings(db)
    with database.session() as db:
        found = trial_ledger._evolution_detail(db)
        assert found is not None and (found["n"], found["executions"], len(found["units"])) == (5, 7, 5)
        whole = ledger_cache.compute(db)
        monkeypatch.setattr(trial_ledger, "READ_PORTION", 1)
        assert ledger_cache.compute(db) == whole


@pytest.fixture
def shared_ledger(client: TestClient) -> Iterator[Any]:
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        _factory(db)
        _screenings(db)
    ledger_cache.clear(force=True)
    campaigns._TRIAL_MEMO.clear()
    yield database
    ledger_cache.clear()
    campaigns._TRIAL_MEMO.clear()


def test_a_ledger_from_earlier_reads_is_never_kept_for_a_later_state(shared_ledger: Any) -> None:
    """Review M1: evidence committed between a page's reads and its ledger; the old returns must not become the new state."""
    with shared_ledger.session() as db:
        read_at = ledger_cache.inputs(db)
        old = ledger_cache.compute(db)
    with shared_ledger.session() as db:
        _evidence(db, EID, "0" * 64)
    with shared_ledger.session() as db:
        truth = ledger_cache.compute(db)
        assert truth["n_raw"] == old["n_raw"] + 1
        assert ledger_cache.shared(db, lambda _s: old, read_at) == truth  # the state moved: read again
        assert ledger_cache.shared(db) == truth and campaigns.trial_view_memo(db)["n_raw"] == truth["n_raw"]
        ledger_cache.clear(force=True)
        assert ledger_cache.shared(db, lambda _s: truth, ledger_cache.inputs(db)) is not None  # unchanged: reused


@pytest.mark.parametrize("failing", ["_evolution_detail", "_validation_looks_complete", "_holdout_looks", "_factor_looks"])
def test_one_failed_read_is_never_kept(shared_ledger: Any, monkeypatch: pytest.MonkeyPatch, failing: str) -> None:
    """Review M2: the page shows ``incomplete`` once; the next read is complete again."""
    with shared_ledger.session() as db:
        with monkeypatch.context() as broken:
            broken.setattr(trial_ledger, failing, lambda _s: None)
            if failing == "_evolution_detail":  # the header's reading of the same tables
                broken.setattr(trial_ledger, "_evolution_counts", lambda _s: None)
            assert ledger_cache.shared(db)["status"] == "incomplete"
            campaigns.trial_view_memo(db)
            assert ledger_cache._last is None and campaigns._TRIAL_MEMO.entry is None
        good = ledger_cache.shared(db)
        assert good["status"] == "complete" and ledger_cache._last is not None
        assert campaigns.trial_view_memo(db)["n_raw"] == good["n_raw"]


# ================================================================ AF21-10: the scheduler only measures
def test_without_the_ceiling_the_scheduler_measures_and_can_never_act(live: Desk, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """The host leaves ``state_scheduler`` out of the ceiling: every gate met, the stored switch even on, and still the
    schedule's own decision stands while the comparison goes on."""
    approve(live)
    live.open()
    only = frozenset(flags.BY_NAME) - {flags.STATE_SCHEDULER}
    monkeypatch.setattr(live.ctx, "settings", live.ctx.settings.model_copy(update={"fusion2_capabilities": only})
                        if hasattr(live.ctx.settings, "model_copy") else replace(live.ctx.settings, fusion2_capabilities=only))  # fmt: skip
    start = Decision("start", "start", {"kind": "context_expired", "key": "context_expired|M15"})
    state: dict[str, Any] = {}

    def refine() -> str:
        with live.ctx.database.session() as db:
            return str(live.ctx.scheduler.modes._refine(db, "XAUUSD", start, [live.clock - timedelta(minutes=20)], state,
                                                        {"periodic_context_minutes": 60}, live.clock)[1].code)  # fmt: skip

    assert refine() == "start" and state["state_measure"]["would_skip"] == {"state_position_new": 1}
    with live.ctx.database.session() as db:
        stored = activation.load(db)
        for key in ("parallel_ai", "intelligence"):
            stored["stages"][key]["state"] = "passed"
        modes.put_state(db, state_measure={"since": "x", "gate_starts": 45, "would_skip": {}, "would_ask": {}})
        activation._save(db, stored)
    assert stages(live, live.clock + timedelta(days=3))["scheduler"] == ("active", "measurement_only")
    with live.ctx.database.session() as db:
        assert flags.STATE_SCHEDULER not in flags.switched_on(db)
        flags._store(db, None, {**dict.fromkeys(flags.BY_NAME, False), **dict.fromkeys(flags.switched_on(db), True),
                                flags.STATE_SCHEDULER: True}, "test", "test", "info")  # fmt: skip
        assert flags.STATE_SCHEDULER not in flags.active(only, db)
    assert refine() == "start"
    monkeypatch.setattr(live.ctx, "settings", SimpleNamespace(fusion2_capabilities=frozenset()))
    before = dict(state["state_measure"])
    assert refine() == "start" and state["state_measure"] == before  # an empty ceiling reads and measures nothing
