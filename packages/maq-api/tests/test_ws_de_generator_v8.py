"""WS-DE (2026-12-11) techi-generator/8 through the research campaign path (mocked provider only; no paid call).

New campaigns record ``generation.generator`` = techi-generator/8; an explicit null keeps the earlier generator. A v8
request carries the improvement-intelligence blocks; an improvement candidate without its structural explanation is
refused; a candidate with techi-strategy/3 features registers as a research-engine-only /3 version and is planned."""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy import select

from maq_api.db.models import FactoryCampaign, FactoryCandidate, FactoryStrategyVersion, ResearchJob
from maq_api.factory import campaign as fc
from maq_api.factory import generator, research_lab
from maq_api.research import campaigns, dev_lessons, firewall

from .test_factory_generator import FakeModel, answer, proposal
from .test_factory_mtf_campaign import _db
from .test_research_factory_integration import (
    MODEL,
    _ai,
    _body,
    _child_pre,
    _drive,
    _m15_strategy,
    _start,
    _state,
    _synthetic_parent_sample,
    _tick,
    world,
)

__all__ = ["_synthetic_parent_sample", "world"]  # pytest fixtures re-used from their module

EXPLANATION = {"observed_problem": "the parent's entries lose to costs on the development data in both scenarios",
               "structural_change": "replace the trend entry by a band fade below the lower Bollinger band",
               "mechanism_modified": "entry trigger",
               "expected_effect": "entries at stretched prices with a larger move left against the spread",
               "why_structural_not_parameter": "moving the EMA thresholds keeps the same late trend entries"}  # fmt: skip
MANAGEMENT = {"trailing_atr": 1.0, "trailing_activation_atr": 0.0, "breakeven_trigger_atr": 0.0,
              "breakeven_offset_atr": 0.0,
              "exit_when": [{"side": "buy", "all": [{"op": "cross_above", "left": "close", "right": "bb20_mid"}]}],
              "session_exit": []}  # fmt: skip


def _new(w: dict[str, Any]) -> dict[str, Any]:
    """A new campaign's generation block as the route sends it (no ``generator``: the server's default)."""
    return {"model": MODEL, "templates": [w["m15"]]}


def v3_proposal(**over: Any) -> dict[str, Any]:
    """A band-fade / z-score mean reversion with an ATR trailing stop and an MA exit (techi-strategy/3 features)."""
    body = proposal(family="mean_reversion", evidence_refs=["mr:directional_balance"],
                    hypothesis="A close below the lower band with a low z-score reverts towards the mid band.",
                    indicators=["atr14", "bb20_lower", "bb20_mid", "zscore20"],
                    entries=[{"side": "buy", "all": [{"op": "lt", "left": "close", "right": "bb20_lower"},
                                                     {"op": "lt", "left": "zscore20", "right": -1.5}]}],
                    exits={"stop_loss_atr": 1.5, "take_profit_atr": 2.0, "max_bars": 12, "management": MANAGEMENT})  # fmt: skip
    body.update(over)
    return body


def test_new_campaigns_record_generator_9_and_an_explicit_null_keeps_the_earlier_generator(
    world: dict[str, Any],
) -> None:
    w = world
    with _db(w["client"]).session() as db:
        new = campaigns.create(db, w["actor"], _body(w, generation=_new(w)))
        pinned = campaigns.create(db, w["actor"], _body(w, name="pinned", generation={
            "model": MODEL, "templates": [w["m15"]], "generator": "techi-generator/8"}))  # fmt: skip
        legacy = campaigns.create(db, w["actor"], _body(w, name="legacy", generation={
            "model": MODEL, "templates": [w["m15"]], "generator": None}))  # fmt: skip
        assert new["content"]["generation"]["generator"] == "techi-generator/9"
        assert pinned["content"]["generation"]["generator"] == "techi-generator/8"
        assert not campaigns.is_v9(pinned["content"]) and campaigns.classifier_of(pinned["content"]) == 1
        assert (
            "generator" not in legacy["content"]["generation"]
        )  # the earlier body: no field at all
        assert campaigns.is_v8(new["content"]) and not campaigns.is_v8(legacy["content"])
        with pytest.raises(Exception, match=r"generation\.generator"):
            campaigns.create(db, w["actor"], _body(w, name="other", generation={
                "model": MODEL, "templates": [w["m15"]], "generator": "techi-generator/7"}))  # fmt: skip


def test_a_v8_initial_generation_carries_the_blocks_and_a_3_candidate_registers_and_plans(
    world: dict[str, Any],
) -> None:
    w = world
    key = _start(w, generation={**_new(w), "generator": "techi-generator/8"})
    _tick(w, key)
    [req] = _state(w, key)["ai"]
    intel = req["intelligence"]
    assert intel["format"] == generator.INTELLIGENCE_FORMAT
    assert intel["sample_guidance"]["development_sample_trades"] == campaigns.parent_sample()
    assert intel["mechanism_guidance"]["format"] == "techi-mechanism-memory/1"
    assert (
        req["learning"]["format"] == campaigns.LEARNING_FORMAT and "diagnostic" in req["learning"]
    )
    firewall.check({"intelligence": intel}, "generator")
    model = FakeModel(answer(v3_proposal(), v3_proposal(indicators=["atr14", "adx14", "ema20"], entries=[
        {"side": "buy", "all": [{"op": "gt", "left": "adx14", "right": 25},
                                {"op": "gt", "left": "close", "right": "ema20"}]}],
        exits={"stop_loss_atr": 1.5, "take_profit_atr": 2.0, "max_bars": 12})))  # fmt: skip
    out = _ai(w, key, model)
    assert out["status"] == "done" and len(out["versions"]) == 2
    system, prompt = model.prompts[0]
    assert system == generator.system_v8("M15") and generator.V8_SYSTEM_RULES in system
    stable, dynamic = generator.split_prompt(prompt)  # type: ignore[misc]
    assert (
        "SAMPLE_GUIDANCE (" in dynamic
        and "MECHANISM_GUIDANCE (" in dynamic
        and "SAMPLE_GUIDANCE" not in stable
    )
    assert "PARENT_EVIDENCE (" not in prompt  # an initial generation has no parent
    assert "bb20_lower" in stable and "exits.management" in stable and "explanation" in stable
    pre = _child_pre(w, key)
    assert pre["generator"]["version"] == "techi-generator/8" and pre["intelligence"] == intel
    assert pre["generator"]["allowed_values"]["format"] == "techi-allowed-values/3"
    state = _state(w, key)
    entries = {g["version"]: g for g in state["generated"]}
    with _db(w["client"]).session() as db:
        specs = {v: db.get(FactoryStrategyVersion, v).spec for v in entries}
    formats = sorted(s["format"] for s in specs.values())
    assert formats == ["techi-strategy/3", "techi-strategy/3"]  # adx14 is a /3 indicator too
    for v in specs:
        assert entries[v]["execution"] == "research_engine_only"
    fade = next(v for v, s in specs.items() if "bb20_lower" in s["indicators"])
    assert specs[fade]["exits"]["trailing_atr"] == {"multiple": 1.0}
    assert specs[fade]["exits"]["exit_when"]["buy"][0]["op"] == "cross_above"
    assert (
        entries[fade]["mechanism"]["key"] == "band_fade|target"
    )  # the target gives the exit style
    assert {"trailing_stop", "signal_exit"} <= set(entries[fade]["mechanism"]["context"])
    _tick(
        w, key
    )  # the campaign plans and submits the new versions' development jobs (no AI, no gate change)
    with _db(w["client"]).session() as db:
        planned, problems = campaigns.plan(db, _state(w, key), w["store"].index())
        mine = [p for p in planned if p.strategy_version in entries]
        assert {p.strategy_version for p in mine} == set(entries) and not problems
        submitted = {j.spec_sha256 for j in db.scalars(select(ResearchJob))}
        assert {p.spec_sha256 for p in mine} <= submitted


def _existing(w: dict[str, Any], **generation: Any) -> str:
    lead = _m15_strategy(w)
    return _start(w, mode="existing", strategies=[lead], roles={lead: {"kind": "independent_hypothesis"}},
                  generation={"model": MODEL, "templates": [w["m15"]], "generator": "techi-generator/8", **generation},
                  limits={"max_generated": 2, "max_iterations": 1, "max_backtests": 40, "max_duration_hours": 24,
                          "max_ai_usd": 1.0})  # fmt: skip


def test_a_v8_improvement_round_carries_parent_evidence_and_refuses_a_candidate_without_explanation(
    world: dict[str, Any],
) -> None:
    w = world
    key = _existing(w)
    model = FakeModel(answer(v3_proposal(explanation=None), v3_proposal(explanation=EXPLANATION)))
    state = _drive(w, key, model)
    assert state["status"] == "completed"
    [req] = state["ai"]
    assert req["kind"] == "improve" and req["status"] == "done" and len(req["versions"]) == 1
    intel = req["intelligence"]
    pe = intel["parent_evidence"]
    assert pe["parent_version"] == req["source"] and {s["role"] for s in pe["scenarios"]} == {
        "gating",
        "stress",
    }
    assert "random_median_net" in pe["random_reference"] and "p95" not in json.dumps(intel)
    assert intel["directional_guidance"]["parent_side_mix"] == pe["side_mix"]
    assert req["learning"]["operator_only"]["random_p95_net"] is not None  # recorded, never sent
    assert req["learning"]["by_tier"]["statistical"] == len(req["improvement"]["lessons"])
    _system, prompt = model.prompts[0]
    for line in (
        "PARENT_EVIDENCE (",
        "DIAGNOSTIC_LESSONS (",
        "MECHANISM_GUIDANCE (",
        "SAMPLE_GUIDANCE (",
        "DIRECTIONAL_GUIDANCE (",
        generator.IMPROVEMENT_LINE,
    ):
        assert line in prompt
    with _db(w["client"]).session() as db:
        [child] = [
            c
            for c in db.scalars(select(FactoryCampaign))
            if c.preregistration.get("parent_campaign") == key
        ]
        rows = {
            c.position: c
            for c in db.scalars(
                select(FactoryCandidate).where(FactoryCandidate.campaign_id == child.id)
            )
        }
        assert rows[1].status == "refused" and any(
            "explanation: required" in p for p in rows[1].problems
        )
        assert rows[2].status == "accepted"
        assert rows[2].research["explanation"]["format"] == "techi-improvement-explanation/1"
        assert rows[2].research["explanation"]["status"].startswith("research hypothesis")
    assert state["outcome"]["learning"]["format"] == campaigns.LEARNING_FORMAT
    [it] = state["iterations"]
    assert it["selection"]["policy"] == "techi-evolution/2"


def test_a_legacy_campaign_keeps_its_generator_and_bytes(world: dict[str, Any]) -> None:
    w = world
    key = _existing(w, generator=None)
    model = FakeModel(answer(proposal(family="momentum", evidence_refs=["mr:directional_balance"])))
    state = _drive(w, key, model)
    [req] = state["ai"]
    assert (
        "intelligence" not in req and "learning" not in req and "learning" not in state["outcome"]
    )
    pre = _child_pre(w, key)
    assert pre["generator"]["version"] == "techi-generator/6" and "intelligence" not in pre
    system, prompt = model.prompts[0]
    assert system == generator.system_v6("M15") and "PARENT_EVIDENCE" not in prompt
    assert dev_lessons.POLICY["min_trades"] >= 20


def test_a_child_pre_registration_refuses_a_leaking_intelligence_block(
    world: dict[str, Any],
) -> None:
    w = world
    with _db(w["client"]).session() as db:
        key = str(campaigns.create(db, w["actor"], _body(w, generation=_new(w)))["key"])
        tpl = campaigns.ai_template(db, w["m15"])
        assert tpl is not None
        form = research_lab.LabForm(name="child-v8", template_version_id=w["m15"], server=tpl["server"],
                                    research_snapshot_sha256=tpl["snapshot"], model=MODEL, effort="high",
                                    max_candidates=1, max_calls=1, max_usd=0.5)  # fmt: skip
        plain = {**research_lab.compose(db, form), "parent_campaign": key, "generator": "techi-generator/8",
                 "prompt_layout": generator.PROMPT_LAYOUT_V2}  # fmt: skip
        ok = {
            "format": generator.INTELLIGENCE_FORMAT,
            "sample_guidance": {"development_sample_trades": 100},
        }
        row = fc.create(
            db, research_lab.raw_bytes({**plain, "intelligence": ok}), "op", preview=True
        )
        assert row.preregistration["intelligence"] == ok
        for leak in (
            {"parent_evidence": {"benchmark_p95": 1.0}},
            {"parent_evidence": {"verdict": "PASS"}},
            {"parent_evidence": {"note": "seen on 2026-09-01"}},
        ):
            with pytest.raises(fc.CampaignError, match="firewall"):
                fc.create(db, research_lab.raw_bytes({**plain, "name": "child-v8b",
                                                      "intelligence": {**ok, **leak}}), "op", preview=True)  # fmt: skip
        with pytest.raises(fc.CampaignError, match="techi-generator/8"):
            fc.create(db, research_lab.raw_bytes({**plain, "name": "child-v8c", "generator": "techi-generator/7",
                                                  "intelligence": ok}), "op", preview=True)  # fmt: skip
        plain_v7 = {**plain, "name": "child-v7", "generator": "techi-generator/7"}
        row7 = fc.create(db, research_lab.raw_bytes(plain_v7), "op", preview=True)
        assert "intelligence" not in row7.preregistration  # absent: the earlier body
        db.rollback()
