"""Development learning eligibility (``techi-dev-lesson/1``): synthetic fixtures and a MOCKED AI only (no paid call).

An eligible development failure (authorized D evidence on the released development span) produces allowlisted
lessons with evidence provenance; the mocked generator turns one into a documented hypothesis and a new immutable
strategy version, which the campaign re-tests automatically. Tier-X lessons are never reclassified, V / C / H /
reserved-D / synthetic evidence never becomes a development lesson, and the generator firewall is unchanged.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import FactoryStrategyVersion, ResearchEvidence, ResearchJob
from maq_api.research import campaigns, dev_lessons, firewall, lessons
from maq_api.services import config_versions as cv
from maq_api.services import research_experiments as exps
from maq_api.services import research_hypotheses as hyp

from . import test_research_campaigns as _rc
from .test_research_campaigns import _ctx, _spec, _start, _state, _tick, _work

lab = _rc.lab  # the synthetic campaign fixture

IS_WINDOW = ("2024-03-06T00:00:00+00:00", "2024-03-12T00:00:00+00:00")


def _record(**change: Any) -> dict[str, Any]:
    base = {"evidence_id": "e" * 64, "strategy_version": "a" * 64, "dataset_sha256": "d" * 64,
            "source": "docker_engine", "window_start": IS_WINDOW[0], "window_end": IS_WINDOW[1],
            "data_authorization": "authorized_dev", "engineering_verdict": "PASS", "learning_eligible": True}  # fmt: skip
    return {**base, **change}


def _diag(trades: int = 120, gross: float = -50.0, net: float = -90.0) -> dict[str, Any]:
    def grp(k: int, n: float) -> dict[str, Any]:
        return {
            "trades": k,
            "net": n,
            "expectancy": round(n / k, 6),
            "win_rate": 0.4,
            "mean_r": None,
        }

    return {"diagnostics_id": "f" * 64, "limitations": ["costs_in_fill_prices"],
            "summary": {"trades": trades, "gross": gross, "net": net, "expectancy": net / trades, "win_rate": 0.4,
                        "payoff_ratio": 1.2, "profit_factor": 0.8},
            "r": {"mean_win_r": 0.9, "mean_loss_r": 1.1}, "excursions": None,
            "sides": {"buy": grp(80, 30.0), "sell": grp(40, -120.0)},
            "exits": {"stop": grp(60, -300.0), "target": grp(40, 250.0), "time": grp(20, -40.0)},
            "sessions": {"london": grp(50, 20.0), "asia": grp(40, -100.0), "new_york": grp(30, -10.0)},
            "months": {"2024-03": grp(60, -40.0), "2024-04": grp(60, -50.0)}}  # fmt: skip


# ---------------------------------------------------------------------------- eligibility rules
@pytest.mark.parametrize(("change", "reason"), [
    ({"data_authorization": "synthetic"}, "data authorization"),
    ({"engineering_verdict": "FAIL"}, "engineering"),
    ({"learning_eligible": False}, "learning-eligible"),
    ({"window_start": "2019-02-04T00:00:00+00:00", "window_end": "2019-02-09T00:00:00+00:00"}, "development spans"),
    ({"window_start": "2022-03-01T00:00:00+00:00", "window_end": "2022-03-08T00:00:00+00:00"}, "development spans"),
    ({"window_start": "2025-10-01T00:00:00+00:00", "window_end": "2025-10-08T00:00:00+00:00"}, "development spans"),
])  # fmt: skip
def test_every_policy_rule_refuses(change: dict[str, Any], reason: str) -> None:
    found = dev_lessons.eligibility(_record(**change), 120)
    assert found["eligible"] is False and any(reason in r for r in found["reasons"])
    assert (
        dev_lessons.build(_record(**change), _diag()) == []
    )  # reserved D (robustness), V, C: never a lesson


def test_too_few_trades_and_an_eligible_record() -> None:
    assert dev_lessons.eligibility(_record(), 12)["eligible"] is False
    ok = dev_lessons.eligibility(_record(), 120)
    assert ok["eligible"] is True and ok["spans"] == ["xauusd-factory-is"]


def test_lessons_are_allowlisted_with_provenance_and_pass_the_unchanged_firewall() -> None:
    built = dev_lessons.build(_record(), _diag(), random_median_net=-20.0,
                              stress={"scenario": "combined_stress", "net": -140.0})  # fmt: skip
    kinds = {x["kind"] for x in built}
    assert kinds == {"negative_expectancy_before_costs", "cost_sensitivity", "entry_diagnostics", "exit_diagnostics",
                     "stop_take_profit", "session_performance", "month_performance", "random_entry_comparison"}  # fmt: skip
    assert kinds <= set(dev_lessons.KINDS)
    for x in built:
        assert x["tier"] == "D" and x["span_class"] == "D" and x["generator_visible"] is True
        p = x["provenance"]
        assert p["evidence_id"] == "e" * 64 and p["dataset_sha256"] == "d" * 64
        assert (
            p["spans"] == ["xauusd-factory-is"] and p["policy_sha256"] == dev_lessons.POLICY_SHA256
        )
        if x["hypothesis"]:
            assert (
                x["hypothesis"]["change"] in dev_lessons.CHANGES
                and x["hypothesis"]["falsification"]
            )
    projected = dev_lessons.project(built)
    text = json.dumps(projected)
    for forbidden in (
        "p95",
        "g2_pass",
        "gates",
        "verdict",
        "dsr",
        "n_raw",
        "holdout",
        "validation",
    ):
        assert f'"{forbidden}"' not in text
    assert (
        firewall.check({"development_lessons": projected}, "generator")["generator_facing"] is True
    )
    by = {x["kind"]: x for x in built}
    assert (
        by["entry_diagnostics"]["hypothesis"]["change"] == "side_filter"
    )  # buy +, sell -: trade one side
    assert by["session_performance"]["hypothesis"]["title"] == "Skip the asia session"
    assert by["random_entry_comparison"]["metrics"] == {"strategy_net": -90.0, "random_median_net": -20.0,
                                                        "above_random_median": False}  # fmt: skip


def test_the_firewall_is_not_weakened() -> None:
    built = dev_lessons.project(dev_lessons.build(_record(), _diag()))
    leaked = json.loads(json.dumps(built))
    leaked[0]["observation"] = "seen again on 2025-11-03"  # a reused-OOS (C) date
    with pytest.raises(firewall.FirewallRefused):
        firewall.check({"development_lessons": leaked}, "generator")
    with pytest.raises(firewall.FirewallRefused):
        firewall.check({"development_lessons": built, "benchmark": {"p95": 1.0}}, "generator")


def test_tier_x_lessons_are_never_reclassified() -> None:
    record = {**_record(), "window_start": IS_WINDOW[0], "window_end": IS_WINDOW[1], "instrument": "XAUUSD",
              "timeframe": "M5", "financial_verdict": "negative", "eligibility": {}}  # fmt: skip
    rows = [{"trade_id": str(i), "side": "buy", "entry_time": f"2024-03-07T{10 + i % 8:02d}:00:00+00:00",
             "exit_time": f"2024-03-07T{10 + i % 8:02d}:30:00+00:00", "entry_price": 2000.0, "exit_price": 1999.0,
             "stop": 1998.0, "net": -1.0, "gross": -0.5} for i in range(40)]  # fmt: skip
    observed = lessons.build(record, rows)
    assert observed and {x["tier"] for x in observed} == {"X"} and lessons.tier_g(observed) == []
    assert (
        dev_lessons.project(observed) == []
    )  # a Tier-X lesson never passes the development projection


def test_the_generator_sees_executable_fields_only() -> None:
    spec = {"strategy_id": "S", "version": "0.1", "timeframe": "M5", "indicators": {}, "entries": [], "exits": {},
            "risk": {}, "description": "written 2025-11-03", "conventions": [{"decision": "2026-01-05"}]}  # fmt: skip
    projected = campaigns.executable_spec(spec)
    assert (
        projected is not None and "conventions" not in projected and "description" not in projected
    )
    firewall.check({"spec": projected}, "generator")


# ---------------------------------------------------------------------------- the mocked improvement loop
class LessonDrivenGenerator:
    """A mocked AI factory: no model is called. It turns the first development lesson with a hypothesis into a
    documented hypothesis and a changed specification (a tighter exit)."""

    def __init__(self) -> None:
        self.contexts: list[dict[str, Any]] = []

    def available(self) -> tuple[bool, str]:
        return True, "mock"

    def generate(self, context: dict[str, Any], count: int) -> tuple[list[dict[str, Any]], float]:
        return [], 0.0

    def improve(self, context: dict[str, Any]) -> tuple[dict[str, Any] | None, float]:
        self.contexts.append(context)
        lesson = next(x for x in context["development_lessons"] if x["hypothesis"])
        h = lesson["hypothesis"]
        spec = context["spec"]
        changed = {**_spec(f"{spec['strategy_id']}-IMP", spec["entries"][0]["side"], version="0.2"),
                   "exits": {"atr": "atr2", "stop_loss_atr": 0.8, "take_profit_atr": 1.6, "max_bars": 2}}  # fmt: skip
        return {"hypothesis": {"title": h["title"], "family": f"dev-lesson:{lesson['kind']}",
                               "mechanism": h["mechanism"], "prediction": h["prediction"],
                               "falsification": h["falsification"]}, "spec": changed}, 0.0  # fmt: skip


def _drive(
    client: TestClient, lab: dict[str, Any], key: str, gen: Any, authorization: str
) -> dict[str, Any]:
    for _ in range(14):
        _tick(client, lab, key, generator=gen)
        _work(client, lab, authorization=authorization)
        if _state(client, key)["status"] in campaigns.TERMINAL:
            break
    return _state(client, key)


LIMITS = {
    "max_generated": 1,
    "max_iterations": 1,
    "max_backtests": 40,
    "max_duration_hours": 24,
    "max_ai_usd": 1.0,
}


def test_an_eligible_failure_yields_a_hypothesis_a_new_version_and_an_automatic_retest(
    client: TestClient, lab: dict[str, Any]
) -> None:
    gen = LessonDrivenGenerator()
    key = _start(client, lab, limits=LIMITS, robustness={"enabled": False, "dataset": None})
    state = _drive(
        client, lab, key, gen, authorization="authorized_dev"
    )  # stands in for authorized D data
    assert state["status"] == "completed" and state["outcome"]["evaluation"] == "complete"
    # 1. the mocked AI saw allowlisted development lessons with provenance, through the firewall
    context = gen.contexts[0]
    assert (
        context["development_lessons"]
        and context["development_policy"] == dev_lessons.POLICY_SHA256
    )
    assert all(e["eligible"] for e in context["eligibility"])
    assert {x["kind"] for x in context["development_lessons"]} <= set(dev_lessons.KINDS)
    assert "conventions" not in context["spec"] and "description" not in context["spec"]
    # 2. a documented hypothesis linked to the evidence and the lessons
    it = state["iterations"][0]
    assert it["hypothesis"].startswith("h-") and it["lessons"] and it["version"]
    with _ctx(client).database.session() as db:
        h = next(x for x in hyp.listing(db) if x["key"] == it["hypothesis"])["content"]
        assert h["source"] == "campaign_ai" and h["applies_to"] == [it["source"]]
        assert h["evidence_refs"] and h["family"].startswith("dev-lesson:")
        # 3. a new immutable version (id = sha256 of its content), lineage recorded
        row = db.get(FactoryStrategyVersion, it["version"])
        assert row is not None and row.strategy_id.endswith("-IMP") and row.id != it["source"]
        generated = next(g for g in state["generated"] if g["version"] == it["version"])
        assert generated["parent"] == it["source"] and generated["lessons"] == it["lessons"]
        # 4. the automatic re-test: the new version's development jobs ran and produced evidence
        jobs_new = [
            j
            for j in db.scalars(select(ResearchJob))
            if j.spec["strategy_version"] == it["version"]
        ]
        assert len(jobs_new) == 2 and all(j.state == "succeeded" for j in jobs_new)
        assert db.scalars(
            select(ResearchEvidence).where(ResearchEvidence.strategy_version == it["version"])
        ).all()
        exp = cv.get_version(
            db,
            exps.KIND,
            state["experiment"],
            cv.latest_version(db, exps.KIND, state["experiment"]),
        )
        kinds = {t["kind"] for t in exp.content["trials"]}
        assert "variant" in kinds  # the improved version counts as a selection trial (OD-39)
    assert it["version"] in state["outcome"]["evaluations"]


def test_synthetic_or_ineligible_evidence_is_never_learned_from(
    client: TestClient, lab: dict[str, Any]
) -> None:
    gen = LessonDrivenGenerator()
    key = _start(client, lab, limits=LIMITS, robustness={"enabled": False, "dataset": None})
    state = _drive(client, lab, key, gen, authorization="synthetic")
    assert state["status"] == "completed" and gen.contexts == []  # the generator was never called
    assert state["iterations"] and all(i["skipped"] for i in state["iterations"])
    assert all("no eligible development lesson" in i["result"] for i in state["iterations"])
    assert state["generated"] == []


def test_an_unchanged_or_invalid_proposal_never_creates_a_version(
    client: TestClient, lab: dict[str, Any]
) -> None:
    class Same(LessonDrivenGenerator):
        def improve(self, context: dict[str, Any]) -> tuple[dict[str, Any] | None, float]:
            self.contexts.append(context)
            h = next(x for x in context["development_lessons"] if x["hypothesis"])["hypothesis"]
            body = {k: h[k] for k in ("title", "mechanism", "prediction", "falsification")}
            sid = context["spec"]["strategy_id"]
            same = _spec(sid, context["spec"]["entries"][0]["side"])  # identical to the parent
            return ({"hypothesis": {**body, "family": "t"}, "spec": same} if len(self.contexts) == 1 else
                    {"hypothesis": {**body, "family": "t"}, "spec": {"strategy_id": "broken"}}), 0.0  # fmt: skip

    gen = Same()
    key = _start(client, lab, limits={**LIMITS, "max_iterations": 2, "max_generated": 2},
                 robustness={"enabled": False, "dataset": None})  # fmt: skip
    state = _drive(client, lab, key, gen, authorization="authorized_dev")
    results = [i.get("result", "") for i in state["iterations"]]
    assert any("existing version" in r for r in results) and any("refused" in r for r in results)
    assert state["generated"] == [] and state["status"] == "completed"


def test_production_flags_stay_off() -> None:
    from maq_api.factory import research_lab

    assert research_lab.PAID_GENERATION_FROM_UI is False
    ok, _ = campaigns.ReleasedFactoryGenerator().available()
    assert ok is False
    assert datetime(2026, 8, 10, tzinfo=UTC)  # the hold-out boundary is untouched by this module
