"""The scheduled analyses' daily maximum chosen in the dashboard (operator, 2026-12-21): 1 to 100, kept in the
database, applied by the next tick, the day's count unchanged; every chosen agent's account and model budget are
checked before saving with ONE rule (``analysis_schedule.quota_problems``; the dashboard applies the same rule,
``lib/scheduleQuota.ts``). SYNTHETIC accounts and costs only; no provider is called."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.db.models import AnalysisRequest
from maq_api.services import analysis_schedule

from .test_analysis_schedule import URL, _limits, paid, reauth  # noqa: F401 (fixture)


def _facts(**agents: dict[str, Any]) -> dict[str, dict[str, Any]]:
    base = {"account": True, "daily_call_limit": 100, "calls_today": 0, "model": "m", "daily_budget_usd": None,
            "per_call_usd": None, "priced_calls": 0}  # fmt: skip
    return {name: {**base, **change} for name, change in agents.items()}


def test_the_rule() -> None:
    rule = analysis_schedule.quota_problems
    assert rule(_facts(gpt={}), ["gpt"], 100) == {}
    assert rule(_facts(gpt={"daily_call_limit": 48}), ["gpt"], 54)["gpt"]["code"] == "agent_limit_too_low"
    assert rule(_facts(gpt={"daily_call_limit": 54}), ["gpt"], 54) == {}
    priced = {"daily_budget_usd": 1.0, "per_call_usd": 0.02}
    assert rule(_facts(gpt=priced), ["gpt"], 50) == {}  # 1.00 USD for 50 x 0.02
    found = rule(_facts(gpt=priced), ["gpt"], 51)["gpt"]
    assert found["code"] == "agent_budget_too_low" and "covers about 50 run(s)" in found["message"]
    assert rule(_facts(gpt={"daily_budget_usd": 0.01}), ["gpt"], 100) == {}  # no estimate yet: never refused on a guess
    assert rule({}, ["nvidia"], 10)["nvidia"]["code"] == "agent_not_ready"
    assert rule({}, ["gpt"], 10) == {}  # the original agents keep their other transports
    assert rule(_facts(gpt={"daily_call_limit": 1}), ["claude"], 10) == {}  # only the chosen agents count


def test_the_cap_is_100_and_the_hourly_maximum_is_unchanged(paid: TestClient) -> None:  # noqa: F811
    seen = paid.get(URL).json()
    assert seen["limits"] == {"min_interval": 15, "max_interval": 240, "max_runs_cap": 100, "max_per_hour": 3,
                              "reachable_per_day": 69}  # fmt: skip
    for refused in (0, 101):
        answer = paid.put(URL, json={"max_runs_per_day": refused, **reauth(paid)})
        assert answer.status_code == 422 and answer.json()["error"] == "invalid_max_runs"
    for chosen in (1, 30, 58, 100):
        answer = paid.put(URL, json={"max_runs_per_day": chosen, **reauth(paid)})
        assert answer.status_code == 200 and answer.json()["config"]["max_runs_per_day"] == chosen


def test_a_change_keeps_the_days_count_and_takes_effect_without_a_restart(paid: TestClient) -> None:  # noqa: F811
    database = paid.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        for n in range(3):
            db.add(AnalysisRequest(instrument="XAUUSD", timeframe="M15", mode="research", agents={"ids": ["gpt"]},
                                   paid_calls=1, state="completed", idempotency_key=f"sched-test-{n}"))  # fmt: skip
    assert paid.put(URL, json={"max_runs_per_day": 58, **reauth(paid)}).status_code == 200
    seen = paid.get(URL).json()
    assert seen["runs_today"] == 3 and seen["config"]["max_runs_per_day"] == 58
    with database.session() as db:  # what the next tick reads: the stored value, no restart
        assert analysis_schedule.load(db)["max_runs_per_day"] == 58
        assert analysis_schedule.runs_today(db) == 3


def test_every_chosen_agent_is_checked_before_saving(paid: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    _limits(paid, monkeypatch, {"acct-gpt": 0, "acct-deepseek": 0}, limit=40)
    assert paid.put(URL, json={"agents": ["gpt", "deepseek"], "max_runs_per_day": 40, **reauth(paid)}).status_code == 200
    refused = paid.put(URL, json={"max_runs_per_day": 41, **reauth(paid)})
    body = refused.json()
    assert refused.status_code == 409 and body["error"] == "agent_limit_too_low" and body["field"] == "max_runs_per_day"
    assert "gpt" in body["message"] and "deepseek" in body["message"]
    assert paid.get(URL).json()["config"]["max_runs_per_day"] == 40  # nothing was saved
    seen = paid.get(URL).json()
    assert seen["agent_quotas"]["gpt"]["daily_call_limit"] == 40 and seen["quota_problems"] == {}
    assert set(seen["agent_quotas"]) >= {"gpt", "deepseek", "claude", "gemini", "nvidia"}


def test_the_budget_is_checked_from_the_measured_cost(paid: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    service = paid.app.state.context.analysis  # type: ignore[attr-defined]
    monkeypatch.setattr(service, "schedule_quotas", lambda session, agents: _facts(
        **{a: {"daily_budget_usd": 1.0, "per_call_usd": 0.05} for a in agents}))  # fmt: skip
    assert paid.put(URL, json={"agents": ["gpt"], "max_runs_per_day": 20, **reauth(paid)}).status_code == 200
    refused = paid.put(URL, json={"max_runs_per_day": 21, **reauth(paid)})
    assert refused.status_code == 409 and refused.json()["error"] == "agent_budget_too_low"
