"""A7: AI diagnostics are read only, computed from recorded PAPER outcomes, and respect the hold-out."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.db.models import AgentOutput, AnalysisRun, FusionDecision, SignalPaperTrade
from maq_api.services import ai_diagnostics as diag

URL = "/api/v1/ai-diagnostics"
POST = datetime(2026, 11, 20, 10, tzinfo=UTC)  # inside the protected window
PRE = datetime(2026, 7, 1, 10, tzinfo=UTC)  # before the OD-06 boundary
PROVENANCE = {
    "code": {"release": "v03.5.0-ui1-ops1-rc1"},
    "config": {"fusion_config_sha256": "abcdef0123456789"},
    "ai_profile": {"key": "current", "version": 1},
}


def add_trade(
    session: Any, n: int, *, opened: datetime, side: str, votes: dict[str, str | None],
    profit: float, reason: str, simulated: bool = False, engine: str = "mt5",
    confidence: float = 0.72, agreement: float = 0.75, risk: float = 100.0,
    held: int = 60, ttl: int = 240,
) -> None:  # fmt: skip
    run = AnalysisRun(
        id=f"run-{n}", source_key=f"src-{n}", source="operator", data_origin="market",
        instrument="XAUUSD", timeframe="M15", started_at=opened, status="completed",
        simulated=simulated, provenance=PROVENANCE, mode="research",
    )  # fmt: skip
    session.add(run)
    for agent, action in votes.items():
        session.add(AgentOutput(
            run_id=run.id, agent_id=agent, model=f"{agent}-model",
            status="ok" if action else "error", action=action,
            confidence=0.8 if action else None, latency_ms=1000.0, cost_usd=0.01,
        ))  # fmt: skip
    session.add(FusionDecision(run_id=run.id, instrument="XAUUSD", action=side,
                               agreement_ratio=agreement, average_confidence=confidence,
                               directional_score=0.5))  # fmt: skip
    session.add(SignalPaperTrade(
        id=f"trade-{n}", run_id=run.id, instrument="XAUUSD", side=side, volume=0.1,
        entry_price=2400.0, stop_loss=2390.0, take_profit=2420.0, risk_money=risk,
        confidence=confidence, opened_at=opened, expires_at=opened + timedelta(minutes=ttl),
        status="closed", exit_price=2410.0, closed_at=opened + timedelta(minutes=held),
        close_reason=reason, profit=profit, data_origin="paper", engine=engine,
        details={"sizing_version": 2, "stop_loss_pips": 100, "reward_risk": 2.0, "risk_pct": 0.01,
                 "spread_at_entry": 0.3, "used_sl_distance": 10.0, "exit_slippage": 0.05},
    ))  # fmt: skip


def seed(client: TestClient) -> None:
    db = client.app.state.context.database  # type: ignore[attr-defined]
    four = {"claude": "BUY", "gpt": "BUY", "gemini": "SELL", "deepseek": "HOLD"}
    with db.session() as s:
        add_trade(s, 1, opened=POST, side="BUY", votes=four, profit=200.0, reason="take_profit")
        add_trade(
            s,
            2,
            opened=POST + timedelta(hours=1),
            side="BUY",
            votes=four,
            profit=-100.0,
            reason="stop_loss",
            held=30,
        )  # an early stop (30 of 240 minutes)
        add_trade(
            s,
            3,
            opened=POST + timedelta(hours=2),
            side="SELL",
            votes={"claude": "SELL", "gpt": "SELL", "gemini": "SELL", "deepseek": None},
            profit=40.0,
            reason="expired",
            agreement=1.0,
            confidence=0.85,
            held=240,
        )
        add_trade(
            s,
            4,
            opened=PRE,
            side="BUY",
            votes=four,
            profit=-50.0,
            reason="expired",
            held=240,
            confidence=0.55,
        )
        # never counted: a simulated run, another ledger, an excluded close
        add_trade(
            s,
            5,
            opened=POST,
            side="BUY",
            votes=four,
            profit=999.0,
            reason="take_profit",
            simulated=True,
        )
        add_trade(
            s,
            6,
            opened=POST,
            side="BUY",
            votes=four,
            profit=999.0,
            reason="take_profit",
            engine="binance_spot",
        )
        add_trade(s, 7, opened=POST, side="BUY", votes=four, profit=999.0, reason="sizing_error")


def test_requires_authentication(make_client: Any) -> None:
    client = make_client(authenticated=False)
    assert client.get(URL).status_code == 401
    assert client.get(f"{URL}/evidence").status_code == 401


def test_empty_install(client: TestClient) -> None:
    body = client.get(URL).json()
    assert body["schema"] == diag.SCHEMA and body["summary"]["trades"] == 0
    assert body["summary"]["win_rate"] is None and body["agents"] == []


def test_outcomes_attribution_and_consensus(client: TestClient) -> None:
    seed(client)
    response = client.get(URL)
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    s = body["summary"]
    # trades 1-4 only; 5 simulated, 6 another ledger, 7 sizing_error
    assert s["trades"] == 4 and s["wins"] == 2 and s["profit"] == 90.0
    assert s["avg_r"] == round((2.0 - 1.0 + 0.4 - 0.5) / 4, 4) and s["sample_ok"] is False
    assert s["profit_factor"] == round(240 / 150, 4)

    agents = {a["agent_id"]: a for a in body["agents"]}
    # gemini voted against trades 1, 2, 4 (BUY) and with trade 3 (SELL win):
    # right on 2 (loss) and 4 (loss) and 3 (win) -> 3 of 4
    assert agents["gemini"]["opposed"] == 3 and agents["gemini"]["aligned"] == 1
    assert agents["gemini"]["directional_hit_rate"] == 0.75
    # claude backed every trade: wins 1 and 3 of 4
    assert agents["claude"]["aligned"] == 4 and agents["claude"]["directional_hit_rate"] == 0.5
    assert agents["deepseek"]["hold"] == 3 and agents["deepseek"]["failed"] == 1
    assert agents["deepseek"]["directional_hit_rate"] is None  # abstentions are never scored

    c = body["consensus"]
    assert c["contested"]["trades"] == 3 and c["uncontested"]["trades"] == 1
    assert {r["aligned_agents"]: r["trades"] for r in c["by_aligned_agents"]} == {2: 3, 3: 1}
    pairs = {tuple(p["agents"]): p for p in body["pairwise"]}
    assert pairs[("claude", "gpt")]["agreement_rate"] == 1.0
    assert pairs[("claude", "gemini")]["same_side"] == 1  # simulated run 5 never counted


def test_plan_effectiveness_and_calibration(client: TestClient) -> None:
    seed(client)
    body = client.get(URL).json()
    plan = body["plan"]
    assert plan["stop"]["hits"] == 1 and plan["stop"]["early_hits"] == 1
    assert plan["stop"]["avg_r"] == -1.0
    assert plan["target"]["avg_r"] == 2.0 and plan["target"]["avg_planned_reward_risk"] == 2.0
    assert plan["expiry"]["expired"] == 2 and plan["expiry"]["in_profit"] == 1
    assert plan["entry"]["median_spread_to_stop"] == 0.03
    reasons = {e["reason"]: e for e in plan["exits"]}
    assert reasons["expired"]["share"] == 0.5 and reasons["stop_loss"]["avg_held_fraction"] == 0.125
    buckets = {b["bucket"]: b["trades"] for b in body["calibration"]}
    assert buckets["0.0-0.6"] == 1 and buckets["0.8-1.0"] == 1 and buckets["0.7-0.8"] == 2


def test_epochs_and_holdout_policy(client: TestClient) -> None:
    seed(client)
    body = client.get(URL).json()
    assert [e["trades"] for e in body["epochs"]] == [4]
    assert body["epochs"][0]["epoch"] == (
        "v03.5.0-ui1-ops1-rc1 · fusion abcdef01 · profile current@1"
    )
    policy = body["policy"]
    assert policy["trades_in_protected_window"] == 3 and policy["learning_eligible_trades"] == 1
    assert policy["holdout_boundary"] == "2026-08-10T00:00:00+00:00"
    assert "UNTOUCHED" not in policy["holdout_status"].replace("NOT UNTOUCHED", "")
    since = client.get(URL, params={"since": "2026-11-20T11:00:00Z"}).json()
    assert since["summary"]["trades"] == 2


def test_evidence_has_no_price_levels_and_flags_the_protected_window(client: TestClient) -> None:
    seed(client)
    body = client.get(f"{URL}/evidence").json()
    assert body["schema"] == diag.EVIDENCE_SCHEMA and len(body["records"]) == 4

    def keys(value: Any) -> set[str]:
        if isinstance(value, dict):
            return set(value) | {k for v in value.values() for k in keys(v)}
        return {k for v in value for k in keys(v)} if isinstance(value, list) else set()

    found = keys(body["records"])
    assert not found & {
        "entry_price",
        "stop_loss",
        "take_profit",
        "exit_price",
        "last_price",
        "exit_level",
        "price",
    }
    flags = {
        r["trade_id"]: (r["protected_window"], r["learning_eligible"]) for r in body["records"]
    }
    assert flags["trade-4"] == (False, True) and flags["trade-1"] == (True, False)
    one = next(r for r in body["records"] if r["trade_id"] == "trade-1")
    assert one["outcome"]["r_multiple"] == 2.0
    assert {v["stance"] for v in one["decision"]["votes"]} == {"aligned", "opposed", "hold"}


def test_read_only(client: TestClient) -> None:
    seed(client)
    db = client.app.state.context.database  # type: ignore[attr-defined]

    def snapshot() -> list[tuple[Any, ...]]:
        with db.session() as s:
            return [(t.id, t.status, t.profit, t.close_reason, json.dumps(t.details, sort_keys=True))
                    for t in s.query(SignalPaperTrade).order_by(SignalPaperTrade.id)]  # fmt: skip

    before = snapshot()
    client.get(URL)
    client.get(f"{URL}/evidence")
    assert snapshot() == before
    assert client.post(URL).status_code in (403, 404, 405)


def add_untraded_run(session: Any, n: int, *, action: str, votes: dict[str, str | None],
                     details: dict[str, Any], regime_ok: bool | None = True) -> None:  # fmt: skip
    run = AnalysisRun(
        id=f"run-{n}", source_key=f"src-{n}", source="operator", data_origin="market",
        instrument="XAUUSD", timeframe="M15", started_at=POST, status="completed",
        simulated=False, provenance=PROVENANCE, mode="research",
    )  # fmt: skip
    session.add(run)
    for agent, act in votes.items():
        session.add(AgentOutput(run_id=run.id, agent_id=agent, status="ok" if act else "error",
                                action=act, confidence=0.5 if act else None))  # fmt: skip
    session.add(FusionDecision(run_id=run.id, instrument="XAUUSD", action=action,
                               regime_ok=regime_ok, details=details))  # fmt: skip


def test_frequency_covers_runs_without_trades_and_explains_fused_holds(client: TestClient) -> None:
    seed(client)
    db = client.app.state.context.database  # type: ignore[attr-defined]
    quiet = {"claude": "HOLD", "gpt": "HOLD", "gemini": "HOLD", "deepseek": "HOLD"}
    with db.session() as s:
        add_untraded_run(
            s,
            20,
            action="HOLD",
            votes=quiet,
            details={"counts": {"BUY": 0, "SELL": 0, "HOLD": 4}, "quorum": {"ok": True}},
        )
        add_untraded_run(
            s,
            21,
            action="HOLD",
            votes={"claude": "BUY", "gpt": "HOLD", "gemini": "HOLD", "deepseek": "HOLD"},
            details={"counts": {"BUY": 1, "SELL": 0, "HOLD": 3}, "quorum": {"ok": False}},
        )
        add_untraded_run(s, 22, action="HOLD", votes=quiet, details={}, regime_ok=False)
        add_untraded_run(
            s,
            23,
            action="BUY",
            votes={"claude": "BUY", "gpt": "BUY", "gemini": "HOLD", "deepseek": "HOLD"},
            details={"counts": {"BUY": 2, "SELL": 0, "HOLD": 2}, "quorum": {"ok": True}},
        )
    f = client.get(URL).json()["frequency"]
    # every real run counts, whatever happened after the decision: runs 1-4, 6 (another ledger),
    # 7 (sizing_error) and the 4 untraded runs; only the simulated run 5 is never counted
    assert f["fused"] == {"runs": 10, "buy": 6, "sell": 1, "hold": 3, "hold_share": 0.3}
    assert f["hold_reasons"] == {
        "all_agents_hold": 1,
        "quorum_not_met": 1,
        "regime_disagreement": 1,
    }
    assert f["directional_decisions"] == 7 and f["opened_paper"] == 6  # run 23 opened nothing
    assert f["conversion_rate"] == round(6 / 7, 4)
    agents = {a["agent_id"]: a for a in f["agents"]}
    assert agents["deepseek"]["failed"] == 1 and agents["gemini"]["hold"] == 4


@pytest.mark.parametrize(("regime_ok", "votes", "quorum", "score", "reason"), [
    (False, (0, 0), True, 0.0, "all_agents_hold"),  # differing labels blocked nothing
    (False, (1, 0), True, 0.2, "below_threshold"),  # nor here: the score asked for no trade
    (False, (1, 1), True, 0.0, "below_threshold"),
    (False, (2, 0), True, 0.4, "regime_disagreement"),
    (False, (0, 2), True, -0.35, "regime_disagreement"),  # a score on the threshold passed it
    (False, (2, 0), True, None, "regime_disagreement"),  # an old row without a score
    (False, (1, 0), False, 0.4, "quorum_not_met"),
    (True, (1, 0), False, 0.4, "quorum_not_met"),
    (True, (1, 1), True, 0.0, "below_threshold"),
])  # fmt: skip
def test_the_hold_reason_names_the_rule_that_decided(regime_ok: bool, votes: tuple[int, int], quorum: bool,
                                                     score: float | None, reason: str) -> None:  # fmt: skip
    counts = {"BUY": votes[0], "SELL": votes[1], "HOLD": 4 - sum(votes)}
    row = FusionDecision(action="HOLD", regime_ok=regime_ok, directional_score=score,
                         details={"counts": counts, "quorum": {"ok": quorum}, "thresholds": {"buy": 0.35, "sell": -0.35}})  # fmt: skip
    assert diag.fused_hold_reason(row) == reason


def exp_report(**over: Any) -> dict[str, Any]:
    block = {"decisions": {"HOLD": 18, "BUY": 2}, "trade_rate": 0.1, "hold_reasons": {"below_threshold": 18},
             "trades": {"60": {"evaluated": 2, "win_rate": 0.5, "avg_net_r": -0.3}},
             "holds": {"60": {"missed": 7, "measurable": 18}}, "avoided_losses": {"60": {"count": 0}}}  # fmt: skip
    body = {"schema": "techi-a7-exp1-results/1", "authorization_ref": "OP-1", "calls": 160,
            "spent_usd": 2.66, "restrictions": {"independent_validation": False, "prompt_tuning": False,
                                                "learning": False},
            "fusion": {"A": block, "B": {**block, "decisions": {"HOLD": 20}}},
            "agents": {"V1:gpt": {"decisions": {"HOLD": 19}, "hold_rate": 0.95,
                                  "trades_by_horizon": {"60": {"avg_net_r": -1.0}}}},
            "fusion_per_case": [{"id": "S01", "A": {"action": "HOLD"}}], "snapshot": {"rates": [1]}}  # fmt: skip
    return {**body, **over}


def test_experiments_are_recorded_by_the_host_and_listed_read_only(client: TestClient) -> None:
    import pytest

    from maq_api.services import a7_experiments
    from maq_api.services.config_versions import VersionError

    assert client.get(f"{URL}/experiments").json() == {"experiments": []}
    db = client.app.state.context.database  # type: ignore[attr-defined]
    with db.session() as s:
        a7_experiments.record(s, "operator", "exp1", exp_report())
        with pytest.raises(VersionError):
            a7_experiments.record(s, "operator", "bad", exp_report(restrictions={}))
    [doc] = client.get(f"{URL}/experiments").json()["experiments"]
    content = doc["content"]
    assert doc["key"] == "exp1" and doc["kind"] == "a7_experiment" and len(doc["sha256"]) == 64
    assert content["arms"]["A"]["by_horizon"]["60"]["avg_net_r"] == -0.3
    assert content["arms"]["A"]["by_horizon"]["60"]["missed"] == 7
    assert content["agents"]["V1:gpt"]["hold_rate"] == 0.95
    assert "snapshot" not in content and "fusion_per_case" not in content  # metrics only
    assert client.post(f"{URL}/experiments").status_code in (403, 404, 405)


def add_recorded_run(session: Any, n: int, *, fused: str, votes: dict[str, str]) -> None:
    from maq_api.services import decision_snapshot as ds

    snap = {"timestamp": POST.isoformat(), "rates": [{"time": POST.isoformat(), "open": 1.0, "high": 1.1,
            "low": 0.9, "close": 1.0, "tick_volume": 5}] * 3, "tick": {"bid": 1.0, "ask": 1.1}}  # fmt: skip
    prov = {
        **PROVENANCE,
        "decision_snapshot": ds.record(snap, prompts=dict.fromkeys(votes, "p"), schema={}),
    }
    run = AnalysisRun(id=f"rec-{n}", source_key=f"rec-{n}", source="operator", data_origin="market",
                      instrument="XAUUSD", timeframe="M15", started_at=POST, status="completed",
                      simulated=False, provenance=prov, mode="research")  # fmt: skip
    session.add(run)
    for agent, action in votes.items():
        session.add(AgentOutput(
            run_id=run.id, agent_id=agent, model=f"{agent}-m", status="ok", action=action, confidence=0.7,
            tokens_in=8000, tokens_out=900, cost_usd=0.02,
            payload={"model": agent, "action": action, "confidence": 0.7, "context": {"regime": "trending_up"},
                     "provider_meta": {"reasoning_tokens": 300, "cached_tokens": 1000}},
        ))  # fmt: skip
    session.add(FusionDecision(run_id=run.id, instrument="XAUUSD", action=fused, details={}))


def test_costs_snapshots_replay_and_savings(client: TestClient) -> None:
    db = client.app.state.context.database  # type: ignore[attr-defined]
    with db.session() as s:
        add_recorded_run(
            s,
            1,
            fused="BUY",
            votes={"claude": "BUY", "gpt": "BUY", "gemini": "BUY", "deepseek": "BUY"},
        )
        add_recorded_run(
            s,
            2,
            fused="HOLD",
            votes={"claude": "HOLD", "gpt": "HOLD", "gemini": "BUY", "deepseek": "HOLD"},
        )
    body = client.get(URL).json()
    costs = body["costs"]
    assert costs["analyses"] == 2 and costs["actionable_signals"] == 1
    assert costs["cost_per_analysis"] == 0.08 and costs["cost_per_actionable_signal"] == 0.16
    claude = next(p for p in costs["providers"] if p["agent_id"] == "claude")
    assert claude["avg_reasoning_tokens"] == 300 and claude["avg_cached_tokens"] == 1000
    assert body["snapshots"] == {"runs": 2, "with_snapshot": 2, "coverage": 1.0, "protected_window": 2,
                                 "learning_eligible": 0, "prompt_versions": body["snapshots"]["prompt_versions"]}  # fmt: skip
    replay = client.get(f"{URL}/replay").json()
    assert replay["ai_calls"] == 0 and replay["runs_with_snapshot"] == 2
    assert replay["integrity"]["v1_live_reproduces_recorded"] == 1.0  # the record is consistent
    assert "incompatible" in replay["compatibility"]["V2 role fusion / V3"]
    savings = client.get(f"{URL}/cost-optimization").json()
    assert savings["runs"] == 2 and savings["live_requests_changed"] is False
    assert 0 < savings["input_reduction"] < 1


def test_ai_usage_telemetry_projection_and_budget_warnings(client: TestClient) -> None:
    from maq_api.services import ai_usage

    db = client.app.state.context.database  # type: ignore[attr-defined]
    now = datetime.now(UTC)
    with db.session() as s:
        add_recorded_run(
            s,
            1,
            fused="BUY",
            votes={"claude": "BUY", "gpt": "BUY", "gemini": "BUY", "deepseek": "BUY"},
        )
        for run in s.query(AnalysisRun).all():
            run.started_at = now  # today also in the first minutes after midnight UTC
    body = client.get("/api/v1/ai-usage").json()
    assert body["today"] == {"usd": 0.08, "calls": 4}
    assert body["month"]["usd"] == 0.08 and body["month"]["cost_per_actionable_signal"] == 0.08
    assert (
        body["by_day"][-1]["reasoning_tokens"] == 1200
        and body["by_day"][-1]["cached_reported"] == 4
    )
    assert body["month"]["projected_usd"] >= 0.08 and len(body["by_day"]) == 30
    assert body["budget"]["daily"]["level"] == "unset"
    assert body["budget"]["enforcement"] == {"active": False, "scheduler_affected": False,
                                             "note": body["budget"]["enforcement"]["note"]}  # fmt: skip
    set_ = client.put("/api/v1/settings/ai-budget", json={"daily_usd": 0.09, "monthly_usd": 0.05})
    assert set_.status_code == 200
    budget = set_.json()["budget"]
    assert budget["daily"]["level"] == "warn" and budget["monthly"]["level"] == "over"
    refused = client.put(
        "/api/v1/settings/ai-budget", json={"daily_usd": 1, "limit_mode": "block_new_paid_runs"}
    )
    assert refused.status_code == 409  # prepared, not active
    assert client.put("/api/v1/settings/ai-budget", json={"daily_usd": -1}).status_code == 422
    with db.session() as s:
        assert ai_usage.would_exceed(s, 0.5) == {
            "exceeds": True,
            "reasons": ["daily", "monthly"],
            "active": False,
        }
    assert client.get("/api/v1/ai-usage").status_code == 200


def test_snapshot_status_and_strict_learning_gate(client: TestClient) -> None:
    from maq_api.intelligence import learning

    db = client.app.state.context.database  # type: ignore[attr-defined]
    with db.session() as s:
        add_recorded_run(s, 1, fused="BUY", votes={"claude": "BUY", "gpt": "BUY"})
    status = client.get(f"{URL}/snapshots").json()
    assert status["integrity"] == {"verified": 1} and status["retention"]["recorded"] == 1
    assert status["replay"]["integrity"]["v1_live_reproduces_recorded"] == 1.0
    seed(
        client
    )  # trade-4 opened before the boundary (eligible), trades 1-3 in the protected window
    gate = client.get(f"{URL}/learning-evidence").json()
    assert (
        gate["records_in"] == 4
        and gate["accepted"] == 1
        and gate["excluded"] == {"flagged_not_eligible": 3}
    )
    assert gate["records"][0]["trade_id"] == "trade-4"
    # a forged flag on a protected record is still refused (eligibility is re-derived)
    forged = {"schema": learning.EVIDENCE_SCHEMA, "records": [
        {**gate["records"][0], "trade_id": "x", "opened_at": "2026-11-20T10:00:00+00:00",
         "closed_at": "2026-11-20T11:00:00+00:00", "learning_eligible": True},
        {**gate["records"][0], "trade_id": "y", "entry_price": 2400.0}]}  # fmt: skip
    assert learning.ingest(forged)["excluded"] == {"protected_window": 1, "price_level_present": 1}


def test_a_close_without_a_known_result_and_a_call_without_a_known_cost_are_not_zero(client: TestClient) -> None:
    """The ledger stores 0.0 with ``profit_unknown`` when it had no tick value: no loss, no 0 R, and it is counted."""
    seed(client)
    before = client.get(URL).json()
    db = client.app.state.context.database  # type: ignore[attr-defined]
    with db.session() as s:
        add_trade(s, 8, opened=POST, side="BUY", votes={"nvidia": "BUY"}, profit=0.0, reason="expired")
        s.flush()
        lost = s.get(SignalPaperTrade, "trade-8")
        lost.details = {**lost.details, "profit_unknown": "no tick value"}
        s.get(AnalysisRun, "run-8")
        for out in s.query(AgentOutput).filter_by(agent_id="nvidia"):
            out.cost_usd = None
    after = client.get(URL).json()
    assert after["summary"] == before["summary"] and after["window"]["trades"] == 4
    assert (before["window"]["result_unknown"], after["window"]["result_unknown"]) == (0, 1)
    assert "trade-8" not in {r["trade_id"] for r in client.get(f"{URL}/evidence").json()["records"]}
    cost = {a["agent_id"]: a["cost_usd"] for a in after["activity"]}
    assert cost["nvidia"] is None and cost["gpt"] > 0
    assert next(p for p in after["costs"]["providers"] if p["agent_id"] == "nvidia")["cost_usd"] is None
    assert after["costs"]["total_cost_usd"] > 0
    with db.session() as s:
        s.query(AgentOutput).update({"cost_usd": None})
    costs = client.get(URL).json()["costs"]
    assert costs["analyses"] > 0 and {costs[k] for k in costs if "cost" in k} == {None}
