"""v03.10.2 (B): dataset-aware research intelligence. Synthetic data, mocked provider, no paid call.

The ONE rule stays ``StrategySpec.bar_spread_readers`` -> ``resolution.compatibility``; these tests exercise the
capability view, the creation refusal, the generator block, the candidate refusal, the optimizer filter and the summary."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.factory import candidates as cands
from maq_api.factory import generator as fgen
from maq_api.research import campaigns, firewall, resolution
from maq_api.services import config_versions as cv

from .test_factory_generator import FakeModel
from .test_research_campaigns import _body, _ctx, lab  # noqa: F401
from .test_research_factory_integration import _child_pre, _db, _drive, _start, _variant, world  # noqa: F401
from .test_research_h9 import _ack, _gated


# ---------------------------------------------------------------------------- the view of one dataset
def test_a_dataset_view_lists_capabilities_and_the_timeframes_that_resolve() -> None:
    mt5 = resolution.view("mt5_export", "PERIOD_M5")
    assert mt5["capabilities"] == ["broker_bar_spread"] and mt5["strategy_timeframes"] == ["M5", "M15", "H1"]
    third = resolution.view("third_party", "M1")
    assert third["capabilities"] == [] and third["strategy_timeframes"] == ["M1", "M5", "M15", "H1"]
    assert resolution.view("mt5_export", "M1")["strategy_timeframes"] == ["M1"]  # an MT5 M1 export aggregates nowhere
    assert resolution.view("unknown", None)["strategy_timeframes"] == [] and resolution.view("unknown", "M5")["capabilities"] == []


# ---------------------------------------------------------------------------- creation
def _gated_strategy(client: TestClient, lab: dict[str, Any]) -> str:  # noqa: F811
    from maq_api.factory import registry

    with _ctx(client).database.session() as db:
        row, _ = registry.register_spec(db, {**_gated(spread_gate="above_hour_p95"), "strategy_id": "SF-T-GATED"}, "test",
                                        lab["actor"])
        return str(row.id)


def test_a_new_campaign_that_cannot_run_a_planned_stage_is_refused_with_the_reason(
        client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811  # fmt: skip
    gated = _gated_strategy(client, lab)
    with _ctx(client).database.session() as db, pytest.raises(cv.VersionError) as refused:
        # the development dataset is third-party too: never acknowledgeable
        campaigns.create(db, lab["actor"], _body(lab, strategies=[gated], roles={gated: {"kind": "independent_hypothesis"}},
                                                 robustness=_ack(lab)))  # fmt: skip
    assert refused.value.status == 422
    text = refused.value.message
    assert "development dataset" in text and "broker_bar_spread" in text and "filters.spread_gate" in text
    assert "never changed" in text


def test_the_robustness_stage_needs_an_explicit_development_only_intent(
        client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811  # fmt: skip
    from maq_api.research import resolution as res

    real = campaigns._compatibility

    def only_robustness(manifest: Any, spec: Any) -> Any:  # the development dataset is a broker export in this test
        if manifest.get("sha256") == lab["rob"]:
            return real({**manifest, "source_kind": "third_party"}, _with_gate(spec))
        return None

    def _with_gate(spec: Any) -> Any:
        return {**spec, "filters": {"spread_gate": "above_hour_p95"}, "costs": {**spec["costs"], "spread_statistics": {"trailing_days": 20}}}

    monkeypatch.setattr(campaigns, "_compatibility", only_robustness)
    assert res.CAPABILITIES["third_party"] == frozenset()
    with _ctx(client).database.session() as db:
        with pytest.raises(cv.VersionError, match=r"robustness dataset .* cannot run strategy .*development-only intent"):
            campaigns.create(db, lab["actor"], _body(lab))  # robustness enabled, nothing declared
        disabled = campaigns.create(db, lab["actor"], _body(lab, robustness={"enabled": False, "dataset": None}))
        acknowledged = campaigns.create(db, lab["actor"], _body(lab, name="ack", robustness=_ack(lab)))
    assert [d["stage"] for d in disabled["content"]["dataset_capabilities"]["datasets"]] == ["development"]
    rec = acknowledged["content"]["dataset_capabilities"]
    rob = next(d for d in rec["datasets"] if d["stage"] == "robustness")
    assert rob["acknowledged_unavailable"] == "operator" and rob["capabilities"] == []
    assert {u["stage"] for u in rec["unavailable"]} == {"robustness"}
    assert all(u["acknowledged"] == "operator" and u["capability"] == "broker_bar_spread" for u in rec["unavailable"])
    # the acknowledgement is a bool and never a way to hide the development stage
    with _ctx(client).database.session() as db, pytest.raises(cv.VersionError, match="robustness"):
        campaigns.create(db, lab["actor"], _body(lab, robustness={**_ack(lab), "acknowledge_unavailable": "yes"}))


def test_a_compatible_campaign_records_its_capabilities_and_the_summary_exposes_the_view(
        client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811  # fmt: skip
    with _ctx(client).database.session() as db:
        made = campaigns.create(db, lab["actor"], _body(lab))
        key = str(made["key"])
        view = campaigns.summary(db, key, lab["store"].index())
    rec = made["content"]["dataset_capabilities"]
    assert rec["format"] == campaigns.CAPABILITIES_FORMAT and rec["unavailable"] == []
    assert [d["stage"] for d in rec["datasets"]] == ["development", "robustness"]
    assert all(d["source_kind"] == "third_party" and d["registered"] for d in rec["datasets"])
    cv_ = view["capability_view"]
    assert view["dataset_capabilities"] == rec and view["style"] is None
    assert set(cv_) == {"format", "rule", "datasets", "cost_model", "strategies", "unavailable", "refused_at_creation"}
    assert {s["strategy_id"] for s in cv_["strategies"]} == {"SF-T-A", "SF-T-B"}
    assert all(s["reads_bar_spread"] == [] and s["stages"] == {"development": "ok", "robustness": "ok"}
               for s in cv_["strategies"])  # fmt: skip
    cost = cv_["cost_model"]
    assert cost["registered"] is False  # the lab's profile document is staged, not registered (never invented)


def test_the_cost_facts_come_from_the_registered_profile_and_never_invent_a_swap(
        client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811  # fmt: skip
    from maq_api.services import research_costs

    from .test_research_engine_external import PROFILE

    with _ctx(client).database.session() as db:
        research_costs.create(db, lab["actor"], {k: v for k, v in PROFILE.items() if k != "format"})
        facts = campaigns.cost_facts(db, "cp-0001", lab["store"].index())
    assert facts["registered"] and facts["swap_modelled"] is False and facts["swap_basis"] == "unavailable"
    assert facts["spread_model"] == "session_buckets" and facts["scenarios"] == ["base", "combined_stress"]
    assert facts["staged_scenarios"] == ["base", "combined_stress"] and facts["latency_simulated"] is False
    assert campaigns.cost_facts(_db_of(client), "cp-9999") == {"profile": "cp-9999", "registered": False, "staged_scenarios": []}


def _db_of(client: TestClient) -> Any:
    return _ctx(client).database.session().__enter__()


# ---------------------------------------------------------------------------- the generator block
def test_the_block_is_the_recorded_capabilities_and_passes_the_firewall(
        client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811  # fmt: skip
    with _ctx(client).database.session() as db:
        content = campaigns.create(db, lab["actor"], _body(lab))["content"]
    block = campaigns.capability_block(content)
    assert block is not None and [d["stage"] for d in block["datasets"]] == ["development", "robustness"]
    assert all(set(d) <= {"stage", "source_kind", "timeframe", "capabilities", "strategy_timeframes",
                          "acknowledged_unavailable"} for d in block["datasets"])  # no dataset hash, no date
    firewall.check({"dataset_capabilities": block}, "generator")
    legacy = {k: v for k, v in content.items() if k != "dataset_capabilities"}
    assert campaigns.capability_block(legacy) is None  # an earlier campaign has no block


def _layout(pre: dict[str, Any]) -> str:
    return fgen._layout_v2(pre, fgen.GENERATOR_VERSION_V6, ["TIMEFRAME = \"M15\""], ["atr14"], ["ALLOWED"],
                           {"campaign": "c", "snapshot": {"x": 1}}, ["ds:1"], None, None, None, None, 3)  # fmt: skip


def test_the_prompt_changes_only_when_the_pre_registration_carries_the_blocks() -> None:
    base = {"exit_bounds": {"max_bars": [1, 24]}}
    plain = _layout(base)
    assert "DATASET_CAPABILITIES" not in plain and "TRADING_STYLE" not in plain
    assert _layout({**base, "dataset_capabilities": None, "style": None}) == plain  # absent == null: byte for byte
    block = {"format": campaigns.CAPABILITIES_FORMAT, "datasets": [{"stage": "development", "capabilities": []}], "rule": "r"}
    with_block = _layout({**base, "dataset_capabilities": block})
    stable, dynamic = fgen.split_prompt(with_block)  # type: ignore[misc]
    assert fgen.CAPABILITIES_LINE in stable and fgen.CAPABILITIES_LINE not in dynamic  # the stable part ONLY
    assert fgen.split_prompt(plain)[1] == dynamic  # type: ignore[index]  # the per-call part is unchanged
    assert with_block.replace(fgen.CAPABILITIES_LINE + json.dumps(block, sort_keys=True, separators=(",", ":")) + "\n", "") == plain


def test_a_new_research_request_carries_the_recorded_block_and_an_earlier_one_does_not(
        world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811  # fmt: skip
    from .test_factory_generator import answer

    w = world
    key = _start(w, name="with caps")
    model = FakeModel(answer(_variant(0), _variant(9)))
    _drive(w, key, model)
    pre = _child_pre(w, key)
    block = pre["dataset_capabilities"]
    assert block["datasets"][0]["source_kind"] == "mt5_export" and block["datasets"][0]["capabilities"] == ["broker_bar_spread"]
    assert [d["stage"] for d in block["datasets"]] == ["development"] and "style" not in pre
    assert fgen.CAPABILITIES_LINE in model.prompts[0][1].split(fgen.DYNAMIC_MARKER)[0]
    # a campaign recorded without the field (older) renders the earlier request, byte for byte
    monkeypatch.setattr(campaigns, "recorded_capabilities", lambda *a, **k: (_ for _ in ()).throw(ValueError("old")))
    key2 = _start(w, name="old campaign")
    model2 = FakeModel(answer(_variant(1), _variant(8)))
    _drive(w, key2, model2)
    assert "dataset_capabilities" not in _child_pre(w, key2) and fgen.CAPABILITIES_LINE not in model2.prompts[0][1]


# ---------------------------------------------------------------------------- the candidate
def test_a_candidate_reading_the_bar_spread_is_refused_where_a_dataset_lacks_it() -> None:
    lacking = {"datasets": [{"stage": "development", "source_kind": "mt5_export", "capabilities": ["broker_bar_spread"]},
                            {"stage": "robustness", "source_kind": "third_party", "capabilities": []}]}  # fmt: skip
    found = cands.dataset_problems(["filters.spread_gate"], lacking)
    assert len(found) == 1 and "robustness (third_party)" in found[0] and "broker_bar_spread" in found[0]
    assert cands.dataset_problems([], lacking) == [] and cands.dataset_problems(["filters.spread_gate"], None) == []
    ack = {"datasets": [lacking["datasets"][0], {**lacking["datasets"][1], "acknowledged_unavailable": "operator"}]}
    assert cands.dataset_problems(["filters.spread_gate"], ack) == []  # the operator accepted the missing stage
    ok = {"datasets": [lacking["datasets"][0]]}
    assert cands.dataset_problems(["filters.spread_gate", "costs.spread_stress"], ok) == []


def test_the_candidate_grammar_cannot_choose_a_bar_spread_element() -> None:
    """What the v6 / v7 grammar lets the AI choose: indicators, entries, exits, time windows and ONLY the lengthening of
    the template's session rollover / weekend windows. The spread gate, the hourly-median rollover and the spread stress
    are template-copied (TEMPLATE_KEYS: filters base, costs), never a candidate field."""
    fields = set(cands.AiCandidateV7.model_fields)
    assert not any("spread" in f for f in fields)
    assert set(cands.AiFilters.model_fields) == {"before_break_minutes", "after_open_minutes", "weekend_close_buffer_minutes"}
    assert "costs" in cands.TEMPLATE_KEYS and "spread_gate" not in " ".join(cands.AiFilters.model_fields)


# ---------------------------------------------------------------------------- the optimizer
def test_the_optimizer_only_explores_points_the_planned_datasets_can_evaluate(
        client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811  # fmt: skip
    with _ctx(client).database.session() as db:
        content = campaigns.create(db, lab["actor"], _body(lab))["content"]
        plain = campaigns._spec_of(db, lab["versions"][0]) or {}
        gated = {**_gated(spread_gate="above_hour_p95"), "strategy_id": "SF-T-G"}
        assert campaigns.variant_problems(db, content, plain) == []
        found = campaigns.variant_problems(db, content, gated)
        assert found and found[0].startswith("development dataset") and "filters.spread_gate" in found[0]
        # a robustness stage that cannot run blocks a variant unless the operator acknowledged it
        real = campaigns._compatibility
        monkeypatch.setattr(campaigns, "_compatibility", lambda m, s: (
            {"code": "dataset_incompatible", "detail": "synthetic"} if m.get("sha256") == lab["rob"] else real(m, s)))
        assert campaigns.variant_problems(db, content, plain) == ["robustness dataset: synthetic"]
        ack = {**content, "robustness": {**content["robustness"], "acknowledge_unavailable": True}}
        assert campaigns.variant_problems(db, ack, plain) == []
    space = [{"path": "exits.max_bars", "values": [4, 8, 12]}, {"path": "exits.stop_loss_atr", "values": [1.0, 2.0]}]
    parent = {"exits.max_bars": 4.0, "exits.stop_loss_atr": 1.0}
    free = campaigns.select_points(space, parent, [], 8, "seed")
    kept = campaigns.select_points(space, parent, [], 8, "seed", lambda p: p["exits.max_bars"] <= 8)
    assert len(free) == 5 and all(p["exits.max_bars"] <= 8 for p in kept) and len(kept) == 3
    assert [p for p in free if p["exits.max_bars"] <= 8] == [p for p in free if p in kept]  # same deterministic order
    assert campaigns.select_points(space, parent, [], 2, "seed") == free[:2]  # no filter: the earlier selection


def test_optimization_cycle_records_a_point_the_datasets_cannot_evaluate_as_skipped(
        client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811  # fmt: skip
    from datetime import UTC, datetime

    with _ctx(client).database.session() as db:
        key = str(campaigns.create(db, lab["actor"], _body(lab))["key"])
        _, content = campaigns.latest(db, key)
        parent = lab["versions"][0]
        monkeypatch.setattr(campaigns, "variant_problems", lambda *a: ["development dataset: synthetic"])
        spec = campaigns._spec_of(db, parent) or {}
        plan = {"parent": parent, "space_root": parent, "seed": "s", "parent_point": {"exits.stop_loss_atr": spec["exits"]["stop_loss_atr"]},
                "space": [{"path": "exits.stop_loss_atr", "values": [1.0, 2.0]}], "points": [{"exits.stop_loss_atr": 1.7}]}
        versions = campaigns.optimization_cycle(db, key, content, plan, lab["actor"], datetime.now(UTC))
    assert versions == [] and content["optimization"]["cycles"][0]["skipped"][0]["reason"].startswith("not explorable")


# ---------------------------------------------------------------------------- D: infrastructure versus strategy failure
def _dev(net: float | None, technical: bool = False) -> dict[str, Any]:
    if net is None:
        return {"stages": {"development": {"status": "incomplete", "runs": [], "technical": [{"code": "launcher"}] if technical else []}}}
    runs = [{"role": role, "job_state": "succeeded", "evidence": "e", "net": net, "benchmark_median": 0.0,
             "benchmark_p95": 1.0, "trades": 60, "max_drawdown": 1.0} for role in ("gating", "stress")]  # fmt: skip
    return {"stages": {"development": {"status": "pass", "runs": runs}}}


def test_a_technically_failed_variant_is_reported_and_never_hides_the_strategy_verdict_of_the_cycle(
        monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setattr(campaigns, "ancestry", lambda *a: {})
    monkeypatch.setattr(campaigns, "pareto_front", lambda *a: [])
    cycle = {"at": "2026-01-02T00:00:00Z", "parent": "p", "space_root": "p", "versions": ["a", "b"]}
    content = {"optimization": {"cycles": [cycle]}, "ai": []}
    state = campaigns.optimization_state(None, content, {"p": _dev(5.0), "a": _dev(None, technical=True), "b": _dev(1.0)})  # type: ignore[arg-type]
    [c] = state["cycles"]
    assert c["technical"] == ["a"] and c["improved"] is False and c["progress"] is False and state["stagnation"] == 1
    # a variant that is still running (no technical failure yet) keeps the cycle undecided, as before
    pending = campaigns.optimization_state(None, content, {"p": _dev(5.0), "a": _dev(None), "b": _dev(1.0)})["cycles"][0]  # type: ignore[arg-type]
    assert pending["technical"] == [] and pending["improved"] is None
    # an evaluated improving variant still counts as progress next to a technical failure
    better = campaigns.optimization_state(None, content, {"p": _dev(5.0), "a": _dev(None, technical=True), "b": _dev(9.0)})["cycles"][0]  # type: ignore[arg-type]
    assert better["improved"] is True and better["progress"] is True
    both = campaigns.optimization_state(None, content, {"p": _dev(5.0), "a": _dev(None, technical=True), "b": _dev(None, technical=True)})["cycles"][0]  # type: ignore[arg-type]
    assert both["improved"] is None and both["technical"] == ["a", "b"]  # nothing evaluated: undecided, never stagnation


def test_a_caller_can_never_declare_a_linked_body_or_a_non_string_style(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    """Review finding (2026-12-07): a forged robustness.substitution / recovery / continuation must not skip the
    capability check or claim an "inherited" acknowledgement; only the server's linked actions build them."""
    sub = {"of": "rc-0001", "from": lab["rob"], "to": lab["rob"], "reason": ["x"], "versions": [], "dataset": {},
           "experiment": None, "note": "forged"}  # fmt: skip
    with _ctx(client).database.session() as db:
        for extra in ({"robustness": {"enabled": True, "dataset": lab["rob"], "substitution": sub}},
                      {"continuation": {"of": "rc-0001"}}, {"recovery": {"of": "rc-0001"}}):  # fmt: skip
            with pytest.raises(cv.VersionError, match="set only by the server"):
                campaigns.create(db, lab["actor"], {**_body(lab), **extra})
        with pytest.raises(cv.VersionError, match=r"generation\.style"):
            campaigns.create(db, lab["actor"], _body(lab, robustness={"enabled": False, "dataset": None},
                                                     generation={"model": "m", "templates": [], "style": ["x"]}))
