"""v03.9.4 C1 (OD-45): research campaigns drive the EXISTING factory generator (MOCKED provider, synthetic data only).

The whole lifecycle with one orchestrator: a research campaign queues an AI request, the api answers it through a
child factory campaign (techi-generator/5, the template's genuine evidence and snapshot, a reservation committed
before the one call, the parent's campaign-wide budget enforced under a lock), the accepted candidates are registered
as immutable versions (``factory.dynamic_registry``) and backtested, stressed, ranked and learned from automatically;
an improvement round carries the development lessons as the backward-compatible ``improvement`` block. Restarts never
repeat a paid call; closed gates leave the request open; preregistered predictions are enforced (stricter only); the
Strategy Manager shows the research result.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import (
    FactoryCampaign,
    FactoryGenerationRun,
    FactoryStrategyVersion,
    ResearchJob,
)
from maq_api.factory import campaign as fc
from maq_api.factory import generator, manager, registry, research_lab
from maq_api.research import campaigns, datasets, dev_lessons, importer
from maq_api.services import config_versions as cv
from maq_api.services import research_datasets
from maq_api.services import research_experiments as exps
from maq_api.services import research_hypotheses as hyp
from research_engine import runner

from . import test_research_campaigns as _rc
from .test_factory_generator import FakeModel, answer, proposal
from .test_factory_generator_v5 import OK, OUTSIDE
from .test_factory_mtf_campaign import _db, family_setup, snapshot
from .test_research_engine_external import CONTRACT, PROFILE, PROFILE_SHA
from .test_research_rc2_corrective import _icm

MODEL = "claude-opus-5-5"


@pytest.fixture
def world(
    make_client: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    """A generator-ready M15 factory template (recorded evidence + techi-market-research/2 snapshot), a registered D
    development dataset (MT5 M5 export) with staged cost documents, and paid generation RELEASED for the test only."""
    client, _m5, m15, data, _ = family_setup(make_client)
    snapshot(client, m15, data, "M15")
    actor = _rc._actor(client)
    store = _rc.Store(tmp_path / "store")
    dev = _icm(n=1500, end=datetime(2024, 3, 8, 20, 0, tzinfo=UTC))
    with _db(client).session() as db:
        manifest = datasets.build(
            dev, source="synthetic", provenance="test", timezone_rule="fixed_+02"
        )
        research_datasets.register(db, actor, manifest)
    (store.root / "datasets" / manifest["sha256"]).write_bytes(dev)
    for scenario in ("base", "combined_stress"):
        doc = runner.build_costs_v2(PROFILE, key="cp-0001", version=1, profile_sha256=PROFILE_SHA, scenario=scenario,
                                    timezone_rule="fixed_+02", contract=CONTRACT)  # fmt: skip
        sha = runner.sha256(doc)
        (store.root / "costs" / sha).write_bytes(doc)
        store.data["costs"][sha] = {"profile": "cp-0001", "scenario": scenario}
    monkeypatch.setattr(research_lab, "PAID_GENERATION_FROM_UI", True)
    return {"client": client, "m15": m15, "actor": actor, "store": store, "dev": manifest["sha256"],
            "ev": importer.EvidenceStore(tmp_path / "evidence")}  # fmt: skip


def _body(w: dict[str, Any], **change: Any) -> dict[str, Any]:
    body = {"name": "autonomous pilot", "mode": "generate", "strategies": [], "roles": {},
            "generation": {"model": MODEL, "templates": [w["m15"]]},
            "development": {"dataset": w["dev"], "cost_profile": "cp-0001", "gating_scenario": "base",
                            "stress_scenarios": ["combined_stress"]},
            "robustness": {"enabled": False, "dataset": None},
            "limits": {"max_generated": 2, "max_iterations": 0, "max_backtests": 40, "max_duration_hours": 24,
                       "max_ai_usd": 1.0},
            "exploratory_paper": {"auto_enroll": False, "max_strategies": 0}, "seed": 1, "note": None}  # fmt: skip
    body.update(change)
    return body


def _start(w: dict[str, Any], **change: Any) -> str:
    with _db(w["client"]).session() as db:
        key = str(campaigns.create(db, w["actor"], _body(w, **change))["key"])
        campaigns.act(db, w["actor"], key, "start")
    return key


def _state(w: dict[str, Any], key: str) -> dict[str, Any]:
    with _db(w["client"]).session() as db:
        return campaigns.latest(db, key)[1]


def _tick(w: dict[str, Any], key: str) -> campaigns.TickResult:
    with _db(w["client"]).session() as db:
        return campaigns.tick(db, key, store=w["store"])


def _ai(w: dict[str, Any], key: str, model: Any) -> dict[str, Any]:
    return campaigns.ai_step(_db(w["client"]).session, key, lambda name: model)


def _drive(w: dict[str, Any], key: str, model: Any, authorization: str = "authorized_dev",
           rounds: int = 16) -> dict[str, Any]:  # fmt: skip
    lab = {"store": w["store"], "ev": w["ev"]}
    for _ in range(rounds):
        _tick(w, key)
        _ai(w, key, model)
        _rc._work(w["client"], lab, authorization=authorization)
        if _state(w, key)["status"] in campaigns.TERMINAL:
            break
    return _state(w, key)


# ---------------------------------------------------------------------------- generation through the factory
def test_a_campaign_generates_through_the_factory_and_tests_the_new_versions_automatically(
    world: dict[str, Any],
) -> None:
    w = world
    key = _start(w)
    _tick(w, key)
    [req] = _state(w, key)["ai"]
    assert req["kind"] == "generate" and req["status"] == "pending" and req["candidates"] == 2
    with _db(w["client"]).session() as db:
        assert db.scalars(select(ResearchJob)).all() == []  # nothing runs before the AI answer
    model = FakeModel(answer(proposal(**OK), proposal(**OUTSIDE)))
    out = _ai(w, key, model)
    assert out["status"] == "done" and len(out["versions"]) == 1 and model.calls == 1
    assert _ai(w, key, model).get("idle") is True and model.calls == 1  # answered once, never again
    with _db(w["client"]).session() as db:
        [child] = [
            c
            for c in db.scalars(select(FactoryCampaign))
            if c.preregistration.get("parent_campaign") == key
        ]
        pre = child.preregistration
        assert (
            pre["generator"]["version"] == "techi-generator/5" and pre["budget"]["max_calls"] == 1
        )
        assert pre["budget"]["max_usd"] <= 1.0 and "improvement" not in pre
        v = db.get(FactoryStrategyVersion, out["versions"][0])
        assert v is not None and (v.source_file or "").startswith(
            "generated:"
        )  # an immutable registered version
        spent = campaigns.ai_spent(db, key)
        assert spent == pytest.approx(fc.budget_state(db, child)["usd_spent"]) and spent > 0
    state = _drive(w, key, model)
    assert state["status"] == "completed" and state["outcome"]["evaluation"] == "complete"
    assert state["generated"][0]["factory_campaign"] == child.name
    runs = state["outcome"]["evaluations"][out["versions"][0]]["stages"]["development"]["runs"]
    assert len(runs) == 2 and all(
        r["evidence"] for r in runs
    )  # base + mandatory stress, automatically
    assert state["outcome"]["ai"]["spent_usd"] == pytest.approx(spent)
    with _db(w["client"]).session() as db:
        exp = cv.get_version(
            db,
            exps.KIND,
            state["experiment"],
            cv.latest_version(db, exps.KIND, state["experiment"]),
        )
        assert {t["kind"] for t in exp.content["trials"]} == {"variant", "stress_scenario"}
        row = manager.research_results(db, only=out["versions"][0])[out["versions"][0]]
        assert row["campaigns"] == [key] and row["evidence"] == 2  # visible in the Strategy Manager


def test_a_cut_off_generation_answer_is_a_failed_request_and_an_inconclusive_campaign(world: dict[str, Any]) -> None:
    """v03.9.4-rc5 (production rc-0012): the provider's answer stopped at max_tokens. The factory ledger recorded the
    call as failed, but the campaign marked the request done and ended NO_QUALIFIED_CANDIDATE / complete."""
    from maq_api.factory.generator import ApiCall

    class CutOff:
        calls = 0

        def __call__(self, system: str, prompt: str) -> ApiCall:
            self.calls += 1
            return ApiCall('{"candidates": [{"name": "x"', "claude-opus-5-5",
                           {"prompt_tokens": 41573, "completion_tokens": 12000}, {"finish_reason": "max_tokens"})  # fmt: skip

    w = world
    key = _start(w)
    _tick(w, key)
    model = CutOff()
    out = _ai(w, key, model)
    assert out["status"] == "failed" and model.calls == 1
    [req] = _state(w, key)["ai"]
    assert req["status"] == "failed" and "cut off" in req["error"] and req["cost_usd"] > 0  # paid, reported
    assert _ai(w, key, model).get("idle") is True and model.calls == 1  # never retried
    state = _drive(w, key, model)
    assert state["status"] == "completed" and state["generated"] == []
    assert state["outcome"]["result"] == campaigns.INCONCLUSIVE  # never NO_QUALIFIED_CANDIDATE without an evaluation
    assert state["outcome"]["evaluation"] == "completed_with_technical_errors"
    [failure] = [f for f in state["outcome"]["technical_failures"] if f["stage"] == "generation"]
    assert failure["code"] == "generation_failed" and "max_tokens" in failure["detail"]
    # a campaign recorded before rc5 (request "done", outcome NO_QUALIFIED_CANDIDATE / complete) is re-read from the
    # factory ledger, never rewritten
    with _db(w["client"]).session() as db:
        old = {**state, "ai": [{**req, "status": "done", "error": None, "versions": []}],
               "outcome": {**state["outcome"], "result": campaigns.NO_CANDIDATE, "evaluation": "complete",
                           "technical_failures": []}}  # fmt: skip
        view = campaigns.outcome_view(old["outcome"], "completed", campaigns.ai_failures(db, old))
    assert view is not None and view["result"] == campaigns.INCONCLUSIVE and view["recorded_result"] == campaigns.NO_CANDIDATE
    assert view["derived_at_read"] is True and [f["code"] for f in view["technical_failures"]] == ["generation_failed"]


def test_the_campaign_budget_is_enforced_across_children_by_the_reservations(
    world: dict[str, Any],
) -> None:
    w = world
    with _db(w["client"]).session() as db:
        key = str(
            campaigns.create(
                db, w["actor"], _body(w, limits={**_body(w)["limits"], "max_ai_usd": 0.60})
            )["key"]
        )
        tpl = campaigns.ai_template(db, w["m15"])
        assert tpl is not None
        for name in (
            "child-a",
            "child-b",
        ):  # each created within what the parent has left (0.60 each, before spend)
            form = research_lab.LabForm(name=name, template_version_id=w["m15"], server=tpl["server"],
                                        research_snapshot_sha256=tpl["snapshot"], model=MODEL, effort="high",
                                        max_candidates=1, max_calls=1, max_usd=0.60)  # fmt: skip
            pre = research_lab.compose(db, form)
            pre["parent_campaign"] = key
            fc.create(db, research_lab.raw_bytes(pre), "op")
        too_much = {**research_lab.compose(db, form.model_copy(update={"name": "child-c", "max_usd": 0.61})),
                    "parent_campaign": key}  # fmt: skip
        with pytest.raises(fc.CampaignError, match="left in"):
            fc.create(db, research_lab.raw_bytes(too_much), "op")
    db_session = _db(w["client"]).session
    generator.generate(
        db_session, "child-a", FakeModel(answer(proposal(**OK)), usage=(40_000, 12_000)), "op"
    )
    second = FakeModel(answer(proposal(**OK)))
    with pytest.raises(generator.GenerationError, match="AI budget is left"):
        generator.generate(
            db_session, "child-b", second, "op"
        )  # the parent's remainder no longer fits one call
    assert second.calls == 0  # refused before any paid call
    with _db(w["client"]).session() as db:
        assert campaigns.ai_spent(db, key) <= 0.60 + 1e-9


def test_a_closed_gate_leaves_the_request_open_and_a_restart_never_repeats_a_call(
    world: dict[str, Any],
) -> None:
    w = world
    key = _start(w)
    _tick(w, key)

    def closed(name: str) -> Any:
        raise generator.GenerationError("the panel's paid-analysis switch is off")

    blocked = campaigns.ai_step(_db(w["client"]).session, key, closed)
    assert "switch is off" in blocked["blocked"]
    with _db(w["client"]).session() as db:
        assert (
            db.scalars(select(FactoryGenerationRun)).all() == []
        )  # nothing reserved, nothing called

    class Crash(FakeModel):
        def __call__(self, system: str, prompt: str) -> Any:
            self.calls += 1
            raise KeyboardInterrupt  # the process dies after the reservation, before any outcome

    crash = Crash()
    with pytest.raises(KeyboardInterrupt):
        _ai(w, key, crash)
    again = FakeModel(answer(proposal(**OK)))
    out = _ai(w, key, again)  # the restart
    assert out["status"] == "interrupted" and again.calls == 0 and crash.calls == 1
    with _db(w["client"]).session() as db:
        assert campaigns.ai_spent(db, key) > 0  # counted at its reserved estimate
    state = _drive(w, key, again)
    assert (
        state["status"] == "completed"
        and state["outcome"]["evaluation"] == "completed_with_technical_errors"
    )
    assert state["outcome"]["result"] == campaigns.INCONCLUSIVE


# ---------------------------------------------------------------------------- improvement from development lessons
def _m15_strategy(w: dict[str, Any]) -> str:
    with _db(w["client"]).session() as db:
        row, _ = registry.register_spec(
            db, {**_rc._spec("SF-T-M15-LEAD"), "timeframe": "M15"}, "test", w["actor"]
        )
        return str(row.id)


def test_an_eligible_failure_is_improved_through_the_factory_and_retested(
    world: dict[str, Any],
) -> None:
    w = world
    lead = _m15_strategy(w)
    key = _start(w, mode="existing", strategies=[lead], roles={lead: {"kind": "independent_hypothesis"}},
                 limits={"max_generated": 2, "max_iterations": 1, "max_backtests": 40, "max_duration_hours": 24,
                         "max_ai_usd": 1.0})  # fmt: skip
    model = FakeModel(answer(proposal(**OK)))
    state = _drive(w, key, model)
    assert state["status"] == "completed"
    [req] = state["ai"]
    assert req["kind"] == "improve" and req["source"] == lead and req["status"] == "done"
    _system, prompt = model.prompts[0]
    assert generator.IMPROVEMENT_LINE in prompt and req["improvement"]["lesson_ids"][0] in prompt
    assert req["improvement"]["policy_sha256"] == dev_lessons.POLICY_SHA256
    [it] = state["iterations"]
    new = it["version"]
    assert (
        new
        and it["hypothesis"].startswith("h-")
        and it["lessons"] == req["improvement"]["lesson_ids"]
    )
    gen = next(g for g in state["generated"] if g["version"] == new)
    assert gen["parent"] == lead and gen["lessons"] == it["lessons"]
    with _db(w["client"]).session() as db:
        h = next(x for x in hyp.listing(db) if x["key"] == it["hypothesis"])["content"]
        assert h["applies_to"] == [lead] and h["evidence_refs"] and h["source"] == "campaign_ai"
        [child] = [
            c
            for c in db.scalars(select(FactoryCampaign))
            if c.preregistration.get("parent_campaign") == key
        ]
        assert child.preregistration["improvement"]["parent_version"] == lead
    runs = state["outcome"]["evaluations"][new]["stages"]["development"]["runs"]
    assert all(r["evidence"] for r in runs)  # the improved version was re-tested automatically


def test_synthetic_evidence_never_starts_an_improvement_round(world: dict[str, Any]) -> None:
    w = world
    lead = _m15_strategy(w)
    key = _start(w, mode="existing", strategies=[lead], roles={},
                 limits={"max_generated": 2, "max_iterations": 1, "max_backtests": 40, "max_duration_hours": 24,
                         "max_ai_usd": 1.0})  # fmt: skip
    model = FakeModel(answer(proposal(**OK)))
    state = _drive(w, key, model, authorization="synthetic")
    assert state["status"] == "completed" and model.calls == 0 and not state.get("ai")
    assert all(
        i["skipped"] and "no eligible development lesson" in i["result"]
        for i in state["iterations"]
    )


def test_the_improvement_block_is_firewall_checked_and_absent_bodies_are_unchanged(
    world: dict[str, Any],
) -> None:
    w = world
    with _db(w["client"]).session() as db:
        key = str(campaigns.create(db, w["actor"], _body(w))["key"])
        tpl = campaigns.ai_template(db, w["m15"])
        assert tpl is not None
        form = research_lab.LabForm(name="child-x", template_version_id=w["m15"], server=tpl["server"],
                                    research_snapshot_sha256=tpl["snapshot"], model=MODEL, effort="high",
                                    max_candidates=1, max_calls=1, max_usd=0.5)  # fmt: skip
        plain = research_lab.compose(db, form)
        leak = {"format": "techi-improvement/1", "parent_version": w["m15"], "parent_spec": {},
                "lessons": [{"observation": "seen again on 2025-11-03"}], "lesson_ids": ["a" * 64],
                "policy_sha256": "b" * 64}  # fmt: skip
        with pytest.raises(fc.CampaignError, match="firewall"):
            fc.create(
                db,
                research_lab.raw_bytes({**plain, "parent_campaign": key, "improvement": leak}),
                "op",
            )
        row = fc.create(db, research_lab.raw_bytes(plain), "op", preview=True)
        assert (
            "parent_campaign" not in row.preregistration
            and "improvement" not in row.preregistration
        )
        db.rollback()


# ---------------------------------------------------------------------------- preregistered criteria (B3 G1 discrepancy)
def test_a_preregistered_prediction_is_enforced_stricter_only(
    client: TestClient, lab: dict[str, Any]
) -> None:
    with _rc._ctx(client).database.session() as db:
        for direction, size in (
            ("at_least", 10.0),
            ("increase", 0.0),
        ):  # a relative prediction is never a criterion
            hyp.create(db, lab["actor"], {"title": f"Preregistered {direction}", "family": "test",
                                          "mechanism": "synthetic test mechanism for the prediction",
                                          "prediction": {"metric": "r.mean", "direction": direction, "size": size},
                                          "falsification": "rejected if r.mean is below the size on the D span",
                                          "applies_to": [lab["versions"][0]], "source": "external_research"})  # fmt: skip
    key = _rc._start(client, lab, robustness={"enabled": False, "dataset": None})
    for _ in range(8):
        _rc._tick(client, lab, key)
        _rc._work(client, lab, authorization="authorized_dev")
        if _rc._state(client, key)["status"] in campaigns.TERMINAL:
            break
    state = _rc._state(client, key)
    dev = state["outcome"]["evaluations"][lab["versions"][0]]["stages"]["development"]
    assert dev["status"] == "fail"
    assert any("preregistered r.mean at_least 10.0 fail" in r for r in dev["reasons"])
    gating = next(r for r in dev["runs"] if r["role"] == "gating")
    assert [p["direction"] for p in gating["preregistered"]] == [
        "at_least"
    ]  # the relative one is not enforced
    with _rc._ctx(client).database.session() as db:
        row = manager.research_results(db)[lab["versions"][0]]
        assert row["development"] == "fail" and row["preregistered"][0]["result"] == "fail"
        assert row["campaigns"] == [key]
    other = state["outcome"]["evaluations"][lab["versions"][1]]["stages"]["development"]
    assert not any(
        "preregistered" in r for r in other["reasons"]
    )  # never applied to another version


lab = _rc.lab  # the synthetic campaign fixture (for the preregistered-criteria test)


def test_generation_needs_released_paid_generation_and_a_ready_template(world: dict[str, Any],
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    w = world
    monkeypatch.setattr(research_lab, "PAID_GENERATION_FROM_UI", False)
    key = _start(w)
    _tick(w, key)
    state = _state(w, key)
    assert (
        state["status"] == "completed" and "PAID_GENERATION_FROM_UI" in state["outcome"]["reason"]
    )
    # v03.9.4-rc4: nothing was generated or evaluated: a technical INCONCLUSIVE, never NO_QUALIFIED_CANDIDATE
    assert state["outcome"]["result"] == campaigns.INCONCLUSIVE and state["outcome"]["evaluation"] == "incomplete"
    assert [f["code"] for f in state["outcome"]["technical_failures"]] == ["generation_unavailable"]
    # an outcome recorded before rc4 (production rc-0010) is re-read, never rewritten
    old = {"reason": "paid AI generation is not released (factory.research_lab.PAID_GENERATION_FROM_UI = False)",
           "result": campaigns.NO_CANDIDATE, "rejected": [], "candidates": [], "incomplete": []}
    view = campaigns.outcome_view(old)
    assert view is not None and view["result"] == campaigns.INCONCLUSIVE and view["recorded_result"] == campaigns.NO_CANDIDATE
    assert view["evaluation"] == "incomplete" and view["technical_failures"][0]["code"] == "generation_unavailable"
    assert campaigns.ai_step(_db(w["client"]).session, key, lambda n: None).get("blocked")
    assert json.dumps(state).count("child") == 0
