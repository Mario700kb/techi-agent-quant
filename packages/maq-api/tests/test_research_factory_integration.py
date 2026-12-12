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
from sqlalchemy import func, select

from maq_api.db.models import (
    FactoryCampaign,
    FactoryCandidate,
    FactoryGenerationRun,
    FactoryStrategyVersion,
    ResearchJob,
)
from maq_api.factory import campaign as fc
from maq_api.factory import generator, manager, registry, research_lab
from maq_api.research import campaigns, datasets, dev_lessons, firewall, importer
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


REAL_PARENT_SAMPLE = campaigns.parent_sample  # the development stage's G5 requirement (qualification.min_trades)


@pytest.fixture(autouse=True)
def _synthetic_parent_sample(monkeypatch: pytest.MonkeyPatch) -> None:
    """The small synthetic development data trade far fewer than the development stage's G5 sample (100): the loop
    tests read the development-lesson minimum as the parent sample (test only). The v03.9.7 tests of parent
    eligibility itself restore ``REAL_PARENT_SAMPLE``."""
    monkeypatch.setattr(campaigns, "parent_sample", lambda: int(dev_lessons.POLICY["min_trades"]))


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
            # WS-DE: these loop tests pin the earlier generator (techi-generator/6 / /7, what every recorded campaign
            # keeps); an explicit null opts out of the techi-generator/8 default (tests/test_ws_de_generator_v8.py)
            "generation": {"model": MODEL, "templates": [w["m15"]], "generator": None},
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
            pre["generator"]["version"] == "techi-generator/6" and pre["budget"]["max_calls"] == 1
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
    req, recovery = _state(w, key)["ai"]  # v03.9.8: one automatic compact recovery is queued, never more
    assert req["status"] == "failed" and "cut off" in req["error"] and req["cost_usd"] > 0  # paid, reported
    assert recovery["retry_of"] == req["id"] and recovery["recovery"]["format"] == campaigns.RECOVERY_FORMAT
    second = _ai(w, key, model)  # v03.9.9 (H5): the compact research layout fits the budget left: the recovery runs
    assert second["status"] == "failed" and "cut off" in second["error"] and model.calls == 2  # cut off again
    assert _ai(w, key, model).get("idle") is True and model.calls == 2  # a recovery is never retried
    state = _drive(w, key, model)
    assert state["status"] == "completed" and state["generated"] == []
    assert state["outcome"]["result"] == campaigns.INCONCLUSIVE  # never NO_QUALIFIED_CANDIDATE without an evaluation
    assert state["outcome"]["evaluation"] == "completed_with_technical_errors"
    failure, recovery_failure = [f for f in state["outcome"]["technical_failures"] if f["stage"] == "generation"]
    assert failure["code"] == "generation_failed" and "max_tokens" in failure["detail"]
    assert failure["request_kind"] == "generate" and "max_tokens" in recovery_failure["detail"]  # bounded: 2 calls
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


def test_a_paid_ai_step_re_checks_the_campaign_datasets(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """H1-D1 G3: before anything is paid, ``ai_step`` re-checks the planned datasets against the span register (a
    campaign recorded before the creation check, or a register change); a refusal pays nothing and builds no child."""
    w = world
    key = _start(w)
    _tick(w, key)
    model = FakeModel(answer(proposal(**OK)))
    problem = "development dataset abc is refused: validation_span_refused (OD-18, H1-D1)"
    monkeypatch.setattr(campaigns, "protected_dataset_problem", lambda session, content: problem)
    out = _ai(w, key, model)
    assert model.calls == 0 and out.get("status") != "done"
    [req] = _state(w, key)["ai"]
    assert req["status"] != "done" and "validation_span_refused" in json.dumps(req)
    with _db(w["client"]).session() as db:
        assert not [c for c in db.scalars(select(FactoryCampaign))
                    if c.preregistration.get("parent_campaign") == key]  # fmt: skip


# ---------------------------------------------------------------------------- v03.9.5 research intelligence
def _v6(family: str, indicators: list[str], entries: list[dict[str, Any]], **over: Any) -> dict[str, Any]:
    return proposal(family=family, indicators=indicators, entries=entries,
                    hypothesis=f"A {family} mechanism with its own executable rule set, tested on development data.",
                    evidence_refs=["mr:directional_balance"], **over)  # fmt: skip


#: four genuinely different supported mechanisms + one parity-only candidate + one unsupported (fail closed)
BREAKOUT = _v6("breakout", ["atr14", "hh20", "ll20"],
               [{"side": "buy", "all": [{"op": "gt", "left": "close", "right": "hh20"}]},
                {"side": "sell", "all": [{"op": "lt", "left": "close", "right": "ll20"}]}])  # fmt: skip
EXPANSION = _v6("volatility_filtered", ["atr14", "atr14_sma50", "ema20"],
                [{"side": "buy", "all": [{"op": "gt", "left": "atr14", "right": {"factor": 1.2, "of": "atr14_sma50"}},
                                         {"op": "gt", "left": "close", "right": "ema20"}]}])  # fmt: skip
HTF_PULLBACK = _v6("pullback", ["atr14", "ema20", "ema50_h1"],
                   [{"side": "buy", "all": [{"op": "gt", "left": "close", "right": "ema50_h1"},
                                            {"op": "le", "left": "low", "right": "ema20"},
                                            {"op": "gt", "left": "close", "right": "ema20"}]}])  # fmt: skip
SESSION = _v6("momentum", ["atr14", "ema20", "rsi14"],
              [{"side": "buy", "all": [{"op": "gt", "left": "close", "right": "ema20"},
                                       {"op": "gt", "left": "rsi14", "right": 55}]}],
              time_windows=[{"clock": "london", "start": "08:00", "end": "11:00"}])  # fmt: skip
PARITY_ONLY = _v6("trend_following", ["atr14", "ema20", "ema50"],
                  [{"side": "sell", "all": [{"op": "lt", "left": "ema20", "right": "ema50"},
                                            {"op": "lt", "left": "close", "right": "ema20"}]}])  # fmt: skip
UNSUPPORTED = _v6("breakout", ["atr14", "hh20"],
                  [{"side": "buy", "all": [{"op": "gt", "left": "atr14", "right": "hh20"}]}])  # volatility vs price


def test_generator_6_accepts_distinct_supported_mechanisms_that_execute_and_research_only_never_reach_the_ea(
    world: dict[str, Any],
) -> None:
    from maq_api.ea import service as ea_service
    from maq_api.factory import candidates as cands

    w = world
    key = _start(w, limits={"max_generated": 6, "max_iterations": 0, "max_backtests": 40, "max_duration_hours": 24,
                            "max_ai_usd": 1.0})  # fmt: skip
    _tick(w, key)
    model = FakeModel(answer(BREAKOUT, EXPANSION, HTF_PULLBACK, SESSION, PARITY_ONLY, UNSUPPORTED))
    out = _ai(w, key, model)
    assert out["status"] == "done" and len(out["versions"]) == 5 and model.calls == 1
    system, prompt = model.prompts[0]
    assert generator.V6_SYSTEM_RULES in system and "atr14_sma50" in prompt  # the catalog is advertised
    with _db(w["client"]).session() as db:
        [child] = [c for c in db.scalars(select(FactoryCampaign)) if c.preregistration.get("parent_campaign") == key]
        refused = [c for c in db.scalars(select(FactoryCandidate).where(FactoryCandidate.campaign_id == child.id))
                   if c.status == "refused"]  # fmt: skip
        assert len(refused) == 1 and any("compared only with another volatility" in p for p in refused[0].problems)
        specs = {v: db.get(FactoryStrategyVersion, v).spec for v in out["versions"]}  # type: ignore[union-attr]
        compat = {v: manager.ea_compatible(db, v) for v in out["versions"]}
        with pytest.raises(ea_service.EaError) as refused_ea:
            ea_service._version(db, next(v for v, s in specs.items() if s.get("format") == "techi-strategy/2"))
        assert refused_ea.value.code == "no_mql5_parity"
    state = _state(w, key)
    gen = {g["version"]: g for g in state["generated"]}
    # v03.9.7 (D3): 5 distinct executable rule sets; the mechanism is the entry trigger + exit, so versions that differ
    # only in contextual filters are filter variants of one mechanism (never a false novelty)
    variants = {cands.mechanism_signature(specs[v])["variant_signature"] for v in gen}
    mechanisms = {g["mechanism"]["signature"] for g in gen.values()}
    assert len(variants) == 5 and 1 < len(mechanisms) <= 5
    assert {g["lineage"] for g in gen.values()} <= {"new_mechanism", "filter_variant"}
    assert sum(1 for g in gen.values() if g["lineage"] == "new_mechanism") == len(mechanisms)
    parity = [v for v, g in gen.items() if g["execution"] == "mql5_verified"]
    assert len(parity) == 1 and specs[parity[0]]["format"] == "techi-strategy/1"
    assert all(g["execution"] == "research_engine_only" for v, g in gen.items() if v not in parity)
    assert {s["format"] for s in specs.values()} == {"techi-strategy/1", "techi-strategy/2"}  # HTF / window -> v2
    for v, c in compat.items():  # research-only versions never bypass MQL5 parity
        assert c["compatible"] is (v in parity) or "research-engine-only" in str(c["reason"])
    tags = {t for v in gen for t in cands.mechanism_signature(specs[v])["tags"]}
    assert {"breakout_level", "volatility_expansion", "higher_timeframe_trend", "pullback_touch",
            "session_window"} <= tags  # fmt: skip
    assert cands.mechanism_signature(specs[parity[0]])["sides"] == "short_only"
    state = _drive(w, key, model)
    assert state["status"] == "completed"
    for v in out["versions"]:  # every generated definition executes through the existing research engine
        runs = state["outcome"]["evaluations"][v]["stages"]["development"]["runs"]
        assert runs and all(r["evidence"] for r in runs), (v, runs)


def test_improvement_selects_by_merit_and_learns_from_every_evaluated_version(world: dict[str, Any]) -> None:
    w = world
    with _db(w["client"]).session() as db:
        a, _ = registry.register_spec(db, {**_rc._spec("SF-T-M15-A", side="buy"), "timeframe": "M15"}, "test",
                                      w["actor"])  # fmt: skip
        b, _ = registry.register_spec(db, {**_rc._spec("SF-T-M15-B", side="sell"), "timeframe": "M15"}, "test",
                                      w["actor"])  # fmt: skip
        ids = [str(a.id), str(b.id)]
    key = _start(w, mode="existing", strategies=ids, roles={v: {"kind": "independent_hypothesis"} for v in ids},
                 limits={"max_generated": 1, "max_iterations": 1, "max_backtests": 40, "max_duration_hours": 24,
                         "max_ai_usd": 1.0})  # fmt: skip
    model = FakeModel(answer(proposal(**OK)))
    state = _drive(w, key, model)
    assert state["status"] == "completed"
    [it] = [i for i in state["iterations"] if not i.get("skipped")]
    with _db(w["client"]).session() as db:
        order = campaigns.improvement_order(db, {**state, "iterations": []}, state["outcome"]["evaluations"])
    assert order[0]["version"] == it["source"]  # merit order, recorded with the round
    assert it["selection"]["policy"] == "techi-evolution/2" and it["selection"]["rank"] == 1
    assert it["selection"]["merit_order"] == "techi-improvement-selection/2"
    assert it["selection"]["kind"] == "elite" and it["selection"]["elite_version"] == it["source"]  # the best root
    best = max(order, key=lambda r: (r["random_median_excess"], r["stress_net"]))
    assert it["source"] == best["version"]  # not the version-id order
    [req] = state["ai"]
    sources = {x["provenance"]["strategy_version"] for x in req["improvement"]["lessons"]}
    assert sources == set(ids) and set(it["lesson_sources"]) == set(ids)  # campaign-wide lessons, exact provenance
    assert req["improvement"]["lessons"][0]["provenance"]["strategy_version"] == it["source"]  # the parent's first
    assert len(req["improvement"]["lessons"]) <= 30


def test_an_initial_generation_retrieves_relevant_lessons_of_earlier_campaigns(world: dict[str, Any]) -> None:
    from maq_api.db.models import ResearchEvidence

    w = world
    lead = _m15_strategy(w)
    first = _start(w, mode="existing", strategies=[lead], roles={lead: {"kind": "independent_hypothesis"}},
                   limits={"max_generated": 0, "max_iterations": 0, "max_backtests": 40, "max_duration_hours": 24,
                           "max_ai_usd": 0.0})  # fmt: skip
    done = _drive(w, first, FakeModel())
    assert done["status"] == "completed"
    with _db(w["client"]).session() as db:
        before = (cv.latest_version(db, campaigns.KIND, first),
                  sorted(e.evidence_id for e in db.scalars(select(ResearchEvidence))))  # fmt: skip
    key = _start(w)
    _tick(w, key)
    [req] = _state(w, key)["ai"]
    history = req["history"]
    assert history["format"] == "techi-history/1" and history["retrieval"]["campaigns"] == [first]
    assert {x["provenance"]["strategy_version"] for x in history["lessons"]} == {lead}
    assert history["retrieval"]["instrument"] == "XAUUSD" and history["retrieval"]["timeframe"] == "M15"
    assert history["tested_mechanisms"] and history["tested_mechanisms"][0]["versions"] == 1
    assert all(x["kind"] != "negative_expectancy_before_costs" for x in history["lessons"])  # policy 2 semantics
    model = FakeModel(answer(BREAKOUT))
    out = _ai(w, key, model)
    assert out["status"] == "done"
    _system, prompt = model.prompts[0]
    assert generator.HISTORY_LINE in prompt and history["lesson_ids"][0] in prompt
    with _db(w["client"]).session() as db:
        [child] = [c for c in db.scalars(select(FactoryCampaign)) if c.preregistration.get("parent_campaign") == key]
        assert child.preregistration["history"]["lesson_ids"] == history["lesson_ids"]
        after = (cv.latest_version(db, campaigns.KIND, first),
                 sorted(e.evidence_id for e in db.scalars(select(ResearchEvidence))))  # fmt: skip
        assert after == before  # historical records unchanged (no new evidence, no new version of the first campaign)
    # the context firewall stays enforced: a history block carrying a gate key is refused (the same check runs in the
    # pre-registration validator and again before every call)
    bad = {**history, "lessons": [{**history["lessons"][0], "verdict": "PASS"}]}
    with pytest.raises(firewall.FirewallRefused):
        firewall.check({"history": bad}, "generator")



def test_mechanism_signature_separates_variants_from_new_mechanisms_and_unknown_capabilities_fail_closed() -> None:
    from maq_api.factory import candidates as cands

    def spec(entries: list[dict[str, Any]], indicators: dict[str, Any], **filters: Any) -> dict[str, Any]:
        return {"format": "techi-strategy/1", "indicators": indicators, "entries": entries,
                "exits": {"atr": "atr14", "stop_loss_atr": 2.0, "take_profit_atr": 4.0}, "filters": filters}  # fmt: skip

    ind = {"atr14": fc.PARITY_INDICATORS["atr14"], "ema20": fc.PARITY_INDICATORS["ema20"],
           "ema50": fc.PARITY_INDICATORS["ema50"]}  # fmt: skip
    a = spec([{"side": "buy", "all": [{"op": "gt", "left": "ema20", "right": {"factor": 1.001, "of": "ema50"}}]}], ind)
    b = spec([{"side": "buy", "all": [{"op": "gt", "left": "ema20", "right": {"factor": 1.004, "of": "ema50"}}]}], ind)
    c = spec([{"side": "buy", "all": [{"op": "gt", "left": "close", "right": "hh20"}]}],
             {**ind, "hh20": cands.RESEARCH_INDICATORS["hh20"]})  # fmt: skip
    sig = cands.mechanism_signature
    assert sig(a)["signature"] == sig(b)["signature"]  # a parameter variant
    assert sig(a)["signature"] != sig(c)["signature"]  # a new mechanism
    assert cands.mql5_parity(a, fc.PARITY_INDICATORS)["verified"] is True
    assert cands.mql5_parity(c, fc.PARITY_INDICATORS)["capability"] == "research_engine_only"
    allowed = cands.allowed_values_v6({"timeframe": "M15"}, fc.PARITY_INDICATORS,
                                      {"stop_loss_atr": [0.5, 5.0], "take_profit_atr": [0.5, 10.0], "max_bars": [1, 96]}, 4)  # fmt: skip
    catalog = allowed["indicator_definitions"]
    unknown = cands.AiCandidateV6.model_validate({**proposal(), "indicators": ["atr14", "vwap"]})
    assert any("outside the research catalog" in p for p in cands.semantic_problems_v6(unknown, catalog, allowed["exits"]))
    h1 = cands.allowed_values_v6({"timeframe": "H1"}, fc.PARITY_INDICATORS, allowed["exits"], 4)
    assert "ema50_h1" not in h1["indicator_definitions"]  # an H1 template gets no H1 indicator (grammar rule)


# ---------------------------------------------------------------------------- v03.9.5-rc2 adaptive output budget
def _limits(**over: Any) -> dict[str, Any]:
    return {"max_generated": 2, "max_iterations": 0, "max_backtests": 40, "max_duration_hours": 24,
            "max_ai_usd": 8.0, **over}  # fmt: skip


def _child_pre(w: dict[str, Any], key: str) -> dict[str, Any]:
    with _db(w["client"]).session() as db:
        rows = [c for c in db.scalars(select(FactoryCampaign).order_by(FactoryCampaign.id))
                if c.preregistration.get("parent_campaign") == key]  # fmt: skip
        return dict(rows[-1].preregistration)


@pytest.mark.parametrize(("model", "effort", "tokens"), [
    ("claude-fable-5-2", "high", 48_000), ("claude-fable-5-2", "xhigh", 64_000), ("claude-opus-5-5", "medium", 24_000),
    ("claude-opus-5-5", None, 24_000), ("claude-fable-5-2", None, 48_000)])  # fmt: skip
def test_the_output_budget_follows_the_model_and_effort_and_reserves_every_output_token(
    world: dict[str, Any], model: str, effort: str | None, tokens: int
) -> None:
    from maq_api.factory import research_models as rm

    w = world
    gen = {"model": model, "templates": [w["m15"]], **({"effort": effort} if effort else {})}
    key = _start(w, generation=gen, limits=_limits())
    _tick(w, key)
    fake = FakeModel(answer(proposal(**OK)))
    out = _ai(w, key, fake)
    assert out["status"] == "done" and fake.calls == 1
    pre = _child_pre(w, key)
    assert pre["budget"]["max_output_tokens"] == tokens  # never the earlier fixed 12 000 for these efforts
    assert pre["budget"]["operator_override"]["max_output_tokens"] == tokens  # above 32 000: explicit override
    assert generator.call_options(pre)["stream"] is True  # above 21 333 output tokens: streamed
    with _db(w["client"]).session() as db:
        child = next(c for c in db.scalars(select(FactoryCampaign)) if c.preregistration.get("parent_campaign") == key)
        [res] = [g for g in db.scalars(select(FactoryGenerationRun).where(FactoryGenerationRun.campaign_id == child.id))
                 if g.kind == "reserved"]  # fmt: skip
    price = rm.require_verified(model).pricing.output_per_mtok  # type: ignore[union-attr]
    assert res.cost_usd >= tokens * price / 1_000_000  # the reservation counts every output token, thinking included


def test_an_unsupported_effort_is_refused_and_a_small_budget_never_reaches_the_provider(world: dict[str, Any]) -> None:
    w = world
    with _db(w["client"]).session() as db, pytest.raises(cv.VersionError, match=r"generation\.effort"):
        campaigns.create(db, w["actor"], _body(w, generation={"model": "claude-fable-5-2", "effort": "max",
                                                                "templates": [w["m15"]]}))  # fmt: skip
    key = _start(w, generation={"model": "claude-fable-5-2", "effort": "xhigh", "templates": [w["m15"]]},
                 limits=_limits(max_ai_usd=1.0))  # fmt: skip
    _tick(w, key)
    fake = FakeModel(answer(proposal(**OK)))
    out = _ai(w, key, fake)
    assert out["status"] == "refused" and fake.calls == 0  # rejected before any paid request
    assert "64000 output tokens" in out["error"] and "lower effort" in out["error"]
    with _db(w["client"]).session() as db:
        assert campaigns.ai_spent(db, key) == 0.0


class _CutOff:
    """A mocked provider answer that stopped at max_tokens (incomplete JSON), then, if asked again, a valid one."""

    def __init__(self, then: str | None = None) -> None:
        self.calls, self.then = 0, then

    def __call__(self, system: str, prompt: str) -> Any:
        from maq_api.factory.generator import ApiCall

        self.calls += 1
        if self.calls == 1 or self.then is None:
            return ApiCall('{"candidates": [{"family": "pullback"', "claude-opus-5-5",
                           {"prompt_tokens": 40000, "completion_tokens": 24000}, {"finish_reason": "max_tokens"})  # fmt: skip
        from .test_factory_generator import _as_wire  # v03.14.1: a wire request gets the wire form

        return ApiCall(_as_wire(self.then, prompt), "claude-opus-5-5", {"prompt_tokens": 40000, "completion_tokens": 9000},
                       {"finish_reason": "end_turn"})  # fmt: skip


def test_a_cut_off_answer_is_never_parsed_and_retries_once_only_when_permitted(world: dict[str, Any]) -> None:
    w = world
    # without the opt-in (v03.9.8): ONE automatic compact recovery (lower effort, fewer versions, same limit)
    key = _start(w, limits=_limits())
    _tick(w, key)
    model = _CutOff()  # every answer cut off
    out = _ai(w, key, model)
    assert out["status"] == "failed" and "max_tokens" in out["error"] and model.calls == 1
    req, recovery = _state(w, key)["ai"]
    assert req["cost_usd"] > 0 and req["retry"]["queued"] is True and req["retry"]["mode"] == "compact"
    assert recovery["effort"] == "low" and recovery["max_output_tokens"] == 24_000  # Opus medium -> low
    state = _drive(w, key, model)
    assert state["outcome"]["result"] == campaigns.INCONCLUSIVE and model.calls == 2  # bounded: never a third call
    # with permission: one retry at twice the limit, the recovered failure keeps its cost and reason
    key2 = _start(w, name="pilot with retry", generation={"model": MODEL, "templates": [w["m15"]],
                                                         "retry_on_truncation": True}, limits=_limits())  # fmt: skip
    _tick(w, key2)
    model2 = _CutOff(then=answer(proposal(**OK)))
    first = _ai(w, key2, model2)
    assert first["status"] == "failed"
    failed, retry = _state(w, key2)["ai"]
    assert failed["retry"]["queued"] is True and retry["retry_of"] == failed["id"]
    assert retry["max_output_tokens"] == 48_000  # 2 x the Opus medium budget of 24 000, inside the 64 000 ceiling
    second = _ai(w, key2, model2)
    assert second["status"] == "done" and len(second["versions"]) == 1 and model2.calls == 2
    assert _child_pre(w, key2)["budget"]["max_output_tokens"] == 48_000
    assert _ai(w, key2, model2).get("idle") is True and model2.calls == 2  # at most one retry
    state2 = _drive(w, key2, model2)
    assert state2["status"] == "completed" and model2.calls == 2
    assert not any(f.get("stage") == "generation" for f in state2["outcome"]["technical_failures"])  # recovered
    assert next(r for r in state2["ai"] if r["id"] == failed["id"])["cost_usd"] > 0  # the failed call's cost stays


# ---------------------------------------------------------------------------- v03.9.6 continuation and allocation
def _variant(i: int) -> dict[str, Any]:
    """Distinct, active executable proposals (different exits; both sides): never a duplicate of each other, and enough
    trades on the synthetic development data for eligible development lessons (>= 30)."""
    return proposal(family="momentum", indicators=["atr14", "ema20"], evidence_refs=["mr:directional_balance"],
                    entries=[{"side": "buy", "all": [{"op": "gt", "left": "close", "right": "ema20"}]},
                             {"side": "sell", "all": [{"op": "lt", "left": "close", "right": "ema20"}]}],
                    exits={"stop_loss_atr": 0.5 + 0.05 * i, "take_profit_atr": 0.6 + 0.05 * i, "max_bars": 2})


def _finished_generation(w: dict[str, Any], **limits: Any) -> str:
    key = _start(w, limits=_limits(max_generated=2, initial_generated=2, max_iterations=0, **limits))
    state = _drive(w, key, FakeModel(answer(_variant(0), _variant(9))))
    assert state["status"] == "completed" and len(state["generated"]) == 2
    return key


def test_the_initial_generation_preserves_the_improvement_reserve(world: dict[str, Any],
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setitem(dev_lessons.POLICY, "min_trades", 20)  # the small synthetic dataset (test only)
    w = world
    with _db(w["client"]).session() as db:
        for bad in ({"initial_generated": 5}, {"initial_generated": 4, "max_iterations": 1}):
            with pytest.raises(cv.VersionError, match="limits"):
                campaigns.create(db, w["actor"], _body(w, limits=_limits(max_generated=4, **bad)))
    key = _start(w, limits=_limits(max_generated=4, initial_generated=2, max_iterations=2, max_variants_per_round=1))
    _tick(w, key)
    [first] = _state(w, key)["ai"]
    assert first["kind"] == "generate" and first["candidates"] == 2  # never the 2 versions reserved for improvement
    model = FakeModel(answer(_variant(0), BREAKOUT), *(answer(_variant(i)) for i in range(1, 6)))
    state = _drive(w, key, model, rounds=30)
    improve = [r for r in state["ai"] if r["kind"] == "improve"]
    assert improve and all(r["candidates"] == 1 for r in improve)  # max_variants_per_round
    assert len(state["generated"]) <= 4 and state["outcome"]["allocation"] == {
        "total": 4, "initial": 2, "reserved_for_improvement": 2, "rounds": 2, "per_round": 1,
        "rounds_guaranteed": 2, "rounds_possible": 2}  # v03.9.9 (H2)
    assert state["outcome"]["stop"]["reason"] in campaigns.STOP_RULES or state["outcome"]["stop"]["reason"] == "evaluation_complete"


def test_a_continuation_improves_previously_improved_candidates_over_three_generations(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import maq_core.safety as safety

    monkeypatch.setattr(campaigns, "STAGNATION_ROUNDS", 4)  # the mocked children need not beat their parents here
    monkeypatch.setitem(dev_lessons.POLICY, "min_trades", 20)  # the small synthetic dataset (test only)
    w = world
    first = _finished_generation(w)
    with _db(w["client"]).session() as db:
        before = (cv.latest_version(db, campaigns.KIND, first), campaigns.latest(db, first)[1])
        jobs_before = db.scalar(select(func.count()).select_from(ResearchJob))
        start = before[1]["generated"][0]["version"]
        made = campaigns.create_continuation(db, w["actor"], first, w["store"].index(), model=MODEL, max_ai_usd=8.0,
                                             max_generated=3, max_iterations=3, max_variants_per_round=1, parent=start)  # fmt: skip
        key = str(made["key"])
        campaigns.act(db, w["actor"], key, "start")
    content = _state(w, key)
    assert content["continuation"]["of"] == first and content["experiment"] == before[1]["experiment"]
    assert content["strategies"][0] == start and content["limits"]["initial_generated"] == 0
    with _db(w["client"]).session() as db:  # v03.9.9 (H3): plus the lineage's elite and Pareto front (evidence reused)
        anc = campaigns.ancestry(db, before[1], before[1]["outcome"]["evaluations"])
        carried = {r["version"] for r in campaigns.pareto_front(anc)} | {(campaigns.elite(anc) or {}).get("version")}
    assert set(content["strategies"][1:]) <= carried
    model = FakeModel(*(answer(_variant(i)) for i in range(1, 8)))
    state = _drive(w, key, model, rounds=40)
    assert state["status"] == "completed"
    rounds = [i for i in state["iterations"] if not i.get("skipped")]
    assert len(rounds) == 3 and rounds[0]["source"] == start and rounds[0]["selection"]["manual"] is True
    gens = {x["version"]: x for x in state["outcome"]["lineage"]}
    # v03.9.7 (D2): every later parent is the elite, an improved child or the bounded elite retry; never an inferior
    # variant; a generated parent beat its own parent (it became the elite or an improved child)
    kinds = [r["selection"]["kind"] for r in rounds]
    assert kinds[0] == "manual" and set(kinds[1:]) <= {"elite", "improved_child", "elite_retry", "pareto", "root"}, kinds
    assert sum(1 for k in kinds if k == "elite_retry") <= campaigns.ELITE_RETRIES * len({r["source"] for r in rounds})
    for r in rounds[1:]:  # v03.9.9 (H3): or a Pareto research candidate (one attempt; never a qualification)
        if r["source"] in gens:
            assert gens[r["source"]]["improved"] is True or r["selection"]["kind"] == "pareto", (r["source"], r["selection"])
    assert sum(1 for r in rounds if r["selection"]["kind"] == "pareto") <= campaigns.PARETO_MAX
    assert len({r["source"] for r in rounds if r["selection"]["kind"] == "pareto"}) == sum(
        1 for r in rounds if r["selection"]["kind"] == "pareto")  # one successful attempt per Pareto candidate
    assert max(x["generation"] for x in gens.values()) >= 2
    assert [r["generation"] for r in rounds] == [1 + (gens[r["source"]]["generation"] if r["source"] in gens else 0)
                                                  for r in rounds]  # fmt: skip
    assert all(x["child_merit"] for x in gens.values())  # every child was screened (base + mandatory stress)
    assert state["outcome"]["stop"]["reason"] in ("iteration_limit", "version_limit")
    with _db(w["client"]).session() as db:
        after = (cv.latest_version(db, campaigns.KIND, first), campaigns.latest(db, first)[1])
        assert after == before  # the earlier campaign is never reopened or changed
        runs_then = before[1]["outcome"]["evaluations"][start]["stages"]["development"]["runs"]
        runs_now = state["outcome"]["evaluations"][start]["stages"]["development"]["runs"]
        assert [r["evidence"] for r in runs_now] == [r["evidence"] for r in runs_then]  # reused, never re-run
        new_jobs = db.scalar(select(func.count()).select_from(ResearchJob)) - jobs_before
        assert new_jobs == 3 * 2  # only the three new versions were backtested (base + stress)
        calls, jobs = model.calls, db.scalar(select(func.count()).select_from(ResearchJob))
    _tick(w, key)  # a restart: nothing is asked or backtested twice
    _ai(w, key, model)
    with _db(w["client"]).session() as db:
        assert model.calls == calls and db.scalar(select(func.count()).select_from(ResearchJob)) == jobs
    assert safety.BROKER_WRITES_LOCKED is True and safety.AUTO_DEMO_WRITES_ENABLED is False


def test_duplicates_and_an_insufficient_budget_stop_the_loop_safely(world: dict[str, Any],
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setitem(dev_lessons.POLICY, "min_trades", 20)  # the small synthetic dataset (test only)
    w = world
    first = _finished_generation(w)
    with _db(w["client"]).session() as db:
        start = campaigns.latest(db, first)[1]["generated"][0]["version"]
        assert start  # merit selection over every evaluated version of the first campaign (no manual parent)
        dup = campaigns.create_continuation(db, w["actor"], first, w["store"].index(), model=MODEL, max_ai_usd=8.0,
                                            max_generated=5, max_iterations=5, max_variants_per_round=1)  # fmt: skip
        campaigns.act(db, w["actor"], str(dup["key"]), "start")
    same = answer(_variant(3))
    state = _drive(w, str(dup["key"]), FakeModel(same, same, same, same, same), rounds=40)
    assert state["outcome"]["stop"]["reason"] in ("duplicates", "stagnation")  # never endless re-proposals
    assert len([r for r in state["ai"] if r["kind"] == "improve"]) <= 3
    with _db(w["client"]).session() as db:
        poor = campaigns.create_continuation(db, w["actor"], first, w["store"].index(), model=MODEL, max_ai_usd=0.3,
                                             max_generated=2, max_iterations=2, max_variants_per_round=1)  # fmt: skip
        campaigns.act(db, w["actor"], str(poor["key"]), "start")
    model = FakeModel(answer(_variant(5)))
    state = _drive(w, str(poor["key"]), model)
    assert state["status"] == "completed" and model.calls == 0 and not state.get("ai")  # nothing asked, nothing spent
    assert state["outcome"]["stop"]["reason"] == "budget_exhausted" and "24000 tokens" in state["outcome"]["stop"]["detail"]


def test_the_continuation_route_needs_reauth_and_matches_the_campaign_rules(world: dict[str, Any],
                                                                           monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from tests.auth_support import PASSWORD, fresh_code

    # WS-A D-3: a continuation whose first round could select no parent is refused before it is created; the small
    # synthetic dataset (test only) needs the lower lesson minimum its sibling continuation tests use
    monkeypatch.setitem(dev_lessons.POLICY, "min_trades", 20)
    w = world
    first = _finished_generation(w)
    client = w["client"]
    url = f"/api/v1/research/campaigns/{first}/continuation"
    body = {"model": MODEL, "max_ai_usd": 6.0, "max_generated": 3, "max_iterations": 2, "max_variants_per_round": 1}
    assert client.post(url, json={**body, "password": "wrong", "code": "000000"}).status_code in (401, 403)
    too_much = client.post(url, json={**body, "max_ai_usd": campaigns.CAMPAIGN_MAX_AI_USD + 1, "password": PASSWORD,
                                      "code": fresh_code(client, client.operator.secret)})  # type: ignore[attr-defined]
    assert too_much.status_code == 422, too_much.text  # the server-side ceiling (CAMPAIGN_MAX_AI_USD)
    made = client.post(url, json={**body, "password": PASSWORD, "code": fresh_code(client, client.operator.secret)})  # type: ignore[attr-defined]
    assert made.status_code == 201 and made.json()["content"]["status"] == "draft"
    detail = client.get(f"/api/v1/research/campaigns/{made.json()['key']}").json()
    assert detail["allocation"]["initial"] == 0 and detail["allocation"]["reserved_for_improvement"] == 3
    assert detail["budget"]["ceiling_usd"] == campaigns.CAMPAIGN_MAX_AI_USD and detail["budget"]["remaining_usd"] == 6.0
    assert detail["budget"]["next_call"]["output_tokens"] == 24_000
    assert client.get(f"/api/v1/research/campaigns/{first}").json()["continued_by"] == made.json()["key"]
    again = client.post(url, json={**body, "password": PASSWORD, "code": fresh_code(client, client.operator.secret)})  # type: ignore[attr-defined]
    assert again.status_code == 409  # one open continuation at a time


def test_the_campaign_ceiling_is_25_usd_and_every_call_stays_within_the_8_usd_per_call_ceiling(
    world: dict[str, Any],
) -> None:
    w = world
    assert campaigns.CAMPAIGN_MAX_AI_USD == 25.0 and campaigns.HARD_LIMITS["max_ai_usd"] == 25.0
    assert fc.ABSOLUTE_MAX_USD == 8.0  # the per-call ceiling is unchanged
    with _db(w["client"]).session() as db, pytest.raises(cv.VersionError, match="max_ai_usd"):
        campaigns.create(db, w["actor"], _body(w, limits=_limits(max_ai_usd=25.01)))
    assert w["client"].get("/api/v1/research/campaigns").json()["limits_max"]["max_ai_usd"] == 25.0  # the dashboard bound
    key = _start(w, limits=_limits(max_ai_usd=20.0))  # an explicitly configured budget above the earlier 8 USD
    _tick(w, key)
    model = FakeModel(answer(proposal(**OK)))
    assert _ai(w, key, model)["status"] == "done"
    pre = _child_pre(w, key)
    assert pre["budget"]["max_usd"] == 8.0  # one call never reserves more than the per-call ceiling
    with _db(w["client"]).session() as db:
        assert campaigns.ai_spent(db, key) <= 8.0 and fc.parent_budget(db, key)["remaining_usd"] >= 12.0


def test_the_batched_template_list_equals_the_per_version_reading(world: dict[str, Any]) -> None:
    """GET /research/campaigns reads the generator-ready templates once (``campaigns.ai_templates``: one query for the
    versions, one for the market-research snapshots); the list is exactly ``ai_template`` over every version."""
    with _db(world["client"]).session() as db:
        each = [t for v in db.scalars(select(FactoryStrategyVersion).order_by(FactoryStrategyVersion.registered_at))
                if (t := campaigns.ai_template(db, v.id)) is not None]  # fmt: skip
        batched = campaigns.ai_templates(db)
    assert each and json.dumps(batched, sort_keys=True) == json.dumps(each, sort_keys=True)
    assert any(t["template"] == world["m15"] for t in batched)
