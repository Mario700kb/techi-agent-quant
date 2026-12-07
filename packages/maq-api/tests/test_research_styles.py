"""v03.10.2 (C, H7): trading style profiles ``techi-style-profile/1``. Synthetic data, mocked provider, no paid call.

A profile is a capability / constraint set: availability is computed from the registered datasets, templates, cost
profiles and engine features; it only ever adds requirements."""

from __future__ import annotations

import json
from typing import Any

import pytest

from maq_api.research import campaigns, firewall, styles
from maq_api.services import config_versions as cv
from maq_api.services import research_costs

from .test_factory_generator import FakeModel, answer
from .test_research_engine_external import PROFILE
from .test_research_factory_integration import (  # noqa: F401
    _body,
    _child_pre,
    _db,
    _drive,
    _limits,
    _start,
    _state,
    _variant,
    world,
)


def _register_costs(w: dict[str, Any]) -> None:
    with _db(w["client"]).session() as db:
        research_costs.create(db, w["actor"], {k: v for k, v in PROFILE.items() if k != "format"})


def _gen(w: dict[str, Any], style: str | None = "intraday") -> dict[str, Any]:
    from .test_research_factory_integration import MODEL

    return {"model": MODEL, "templates": [w["m15"]], **({"style": style} if style else {})}


# ---------------------------------------------------------------------------- declarative bounds
def test_the_holding_bounds_become_max_bars_by_timeframe() -> None:
    assert styles.max_bars_range("scalping", "M5") == (1, 24) and styles.max_bars_range("scalping", "M1") == (5, 120)
    assert styles.max_bars_range("intraday", "M15") == (2, 48) and styles.max_bars_range("intraday", "H1") == (1, 12)
    assert styles.max_bars_range("swing", "H1") == (24, 168) and styles.max_bars_range("swing", "H4") == (6, 42)
    assert styles.max_bars_range("scalping", "M15") is None and styles.exit_bounds("scalping", "M15") is None
    assert styles.exit_bounds("intraday", "M15") == {"max_bars": [2, 48]}
    with pytest.raises(styles.StyleError):
        styles.profile("positional")


def test_a_specification_outside_the_style_is_reported_never_changed() -> None:
    spec = {"timeframe": "M15", "exits": {"stop_loss_atr": 1.0, "max_bars": 10}}
    assert styles.spec_problems("intraday", spec) == []
    assert "outside the intraday holding bounds 2..48" in styles.spec_problems("intraday", {**spec, "exits": {"max_bars": 60}})[0]
    assert "needs a time exit" in styles.spec_problems("scalping", {"timeframe": "M5", "exits": {"take_profit_atr": 1}})[0]
    assert styles.spec_problems("intraday", {"timeframe": "M15", "exits": {"at_time": "21:00"}}) == []  # explicit day exit
    assert "covers M1, M5" in styles.spec_problems("scalping", spec)[0]
    assert styles.spec_problems("nope", spec)[0].startswith("unknown trading style")
    assert spec == {"timeframe": "M15", "exits": {"stop_loss_atr": 1.0, "max_bars": 10}}


def test_the_style_block_is_firewall_safe_and_states_the_requirements() -> None:
    block = styles.block("scalping", "M5")
    firewall.check({"style": block}, "generator")
    assert block["holding"] == {"min_minutes": 5, "max_minutes": 120, "max_bars": [1, 24]}
    assert block["evaluated_with"]["stress_scenarios"] == ["combined_stress"] and block["diagnostics"] == {"trades_per_day_min": 3.0}
    assert "day_exit" in styles.block("intraday", "M15") and "day_exit" not in block
    with pytest.raises(styles.StyleError, match="does not cover M15"):
        styles.block("scalping", "M15")


def test_cost_requirements_only_add_to_the_campaign() -> None:
    ok = {"profile": "p", "registered": True, "spread_model": "session_buckets", "swap_modelled": False, "swap_basis": "unavailable",
          "scenarios": ["base", "combined_stress"]}  # fmt: skip
    assert styles.cost_problems("scalping", ok, ["combined_stress"]) == []
    assert styles.cost_problems("scalping", ok, ["spread_x2"])[0]["code"] == "missing_stress_scenario"
    swing = styles.cost_problems("swing", ok, ["combined_stress"])
    assert [r["capability"] for r in swing] == ["swap_financing", "swap_stress"] and "invented" in swing[0]["detail"]
    # H7 (2026-12-07): swing also needs the financing stress among the profile's (or the campaign's) scenarios
    assert [r["capability"] for r in styles.cost_problems("swing", {**ok, "swap_modelled": True}, None)] == ["swap_stress"]
    assert styles.cost_problems("swing", {**ok, "swap_modelled": True, "scenarios": [*ok["scenarios"], "swap_stress"]}, None) == []
    assert styles.cost_problems("scalping", {**ok, "spread_model": "unavailable"}, None)[0]["capability"] == "session_spread_model"
    assert styles.cost_problems("intraday", None)[0]["capability"] == "cost_profile"


# ---------------------------------------------------------------------------- availability
def test_availability_is_computed_and_swing_is_unavailable_for_the_missing_swap(world: dict[str, Any]) -> None:  # noqa: F811
    _register_costs(world)
    with _db(world["client"]).session() as db:
        listing = styles.availability(db, index=world["store"].index())
    by = {p["id"]: p for p in listing["profiles"]}
    assert listing["format"] == styles.LISTING_FORMAT and set(by) == {"scalping", "intraday", "swing"}
    intraday = by["intraday"]
    assert intraday["status"] == "available" and intraday["reasons"] == [] and intraday["cost_profiles"] == ["cp-0001"]
    assert intraday["timeframe_status"]["M15"]["available"] and intraday["timeframe_status"]["M15"]["exit_bounds"] == {"max_bars": [2, 48]}
    assert intraday["timeframe_status"]["M15"]["templates"] == [world["m15"]]
    assert not intraday["timeframe_status"]["M5"]["available"]  # no generator-ready M5 template here
    swing = by["swing"]
    assert swing["status"] == "unavailable"
    assert any(r["capability"] == "swap_financing" and r["code"] == "missing_swap_financing" for r in swing["reasons"])
    codes = {(t, r["code"]) for t, ts in swing["timeframe_status"].items() for r in ts["reasons"]}
    assert ("H4", "generator_timeframe") in codes and ("H4", "no_dataset") in codes and ("H1", "no_template") in codes
    scalping = by["scalping"]
    assert scalping["status"] == "unavailable" and {r["code"] for r in scalping["reasons"]} >= {"no_template", "no_dataset"}


def test_a_swap_is_available_only_when_a_cost_profile_really_models_it(world: dict[str, Any]) -> None:  # noqa: F811
    from .test_research_h7_completion import financed_profile

    swapped = json.loads(json.dumps({k: v for k, v in PROFILE.items() if k != "format"}))
    modeled = {"value": -5.0, "unit": "points", "basis": "modeled", "assumption": "an assumed financing, for the test only"}
    swapped["components"]["swap_long_points"] = modeled
    swapped["components"]["swap_short_points"] = {**modeled, "value": 2.0}
    with _db(world["client"]).session() as db:
        # H7 (2026-12-07): a bare assumption invents financing: refused; only a documented specification models it
        with pytest.raises(cv.VersionError, match="documented broker symbol specification"):
            research_costs.create(db, world["actor"], swapped)
        research_costs.create(db, world["actor"], financed_profile())
        facts = campaigns.cost_facts(db, "cp-0001")
        assert facts["swap_modelled"] is True and facts["swap_basis"] == "modeled"
        swing = next(p for p in styles.availability(db)["profiles"] if p["id"] == "swing")
    assert not any(r["capability"] in ("swap_financing", "swap_stress") for r in swing["reasons"])  # no longer the reason
    assert swing["status"] == "unavailable" and all(r["code"] in ("no_template", "no_dataset", "generator_timeframe") for r in swing["reasons"])
    assert swing["limitations"][0]["code"] == "swap_constant_current_specification"


# ---------------------------------------------------------------------------- campaign creation and generation
def test_a_campaign_style_is_validated_at_creation(world: dict[str, Any]) -> None:  # noqa: F811
    _register_costs(world)
    with _db(world["client"]).session() as db:
        for style, text in (("scalping", "covers M1, M5"), ("swing", "swap_financing"), ("positional", "generation.style")):
            with pytest.raises(cv.VersionError, match=text):
                campaigns.create(db, world["actor"], _body(world, generation=_gen(world, style)))
        ok = campaigns.create(db, world["actor"], _body(world, generation=_gen(world, "intraday")))
        assert ok["content"]["generation"]["style"] == "intraday"
        none = campaigns.create(db, world["actor"], _body(world, name="legacy", generation=_gen(world, None)))
        assert "style" not in none["content"]["generation"]


def test_scalping_needs_the_combined_stress_among_the_campaign_scenarios() -> None:
    from maq_api.research import styles as s

    facts = {"profile": "p", "registered": True, "spread_model": "session_buckets", "scenarios": ["base", "combined_stress"]}
    assert s.cost_problems("scalping", facts, ["base", "spread_x2"])[0]["capability"] == "combined_stress"


def test_a_styled_generation_narrows_the_exit_bounds_records_the_style_and_refuses_what_is_outside(
        world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811  # fmt: skip
    from maq_api.factory import generator as fgen

    w = world
    _register_costs(w)
    key = _start(w, generation=_gen(w, "intraday"), limits=_limits(max_generated=3, initial_generated=3))
    inside = _variant(0)
    long_hold = {**_variant(9), "exits": {**_variant(9)["exits"], "max_bars": 90}}  # 90 x 15 min = 22.5 h: not intraday
    model = FakeModel(answer(inside, long_hold))
    state = _drive(w, key, model)
    pre = _child_pre(w, key)
    assert pre["exit_bounds"]["max_bars"] == [2, 48] and pre["style"]["id"] == "intraday"
    stable, dynamic = fgen.split_prompt(model.prompts[0][1])  # type: ignore[misc]
    assert fgen.STYLE_LINE in stable and fgen.STYLE_LINE not in dynamic and "max_bars outside the campaign" not in stable
    assert len(state["generated"]) == 1  # the 90-bar candidate is refused by the validator (the narrowed bounds)
    [entry] = state["generated"]
    assert entry["style"] == "intraday"
    with _db(w["client"]).session() as db:
        view = campaigns.summary(db, key, w["store"].index())
    assert view["style"]["id"] == "intraday" and view["style"]["unmet"] == []
    assert view["style"]["versions"] == {entry["version"]: {"style": "intraday", "problems": []}}
    assert view["generation"]["style"] == "intraday"
    # the same generation without a style: the earlier bounds, no block, no style on the entry
    key2 = _start(w, name="plain", generation=_gen(w, None), limits=_limits(max_generated=3, initial_generated=3))
    model2 = FakeModel(answer(_variant(1), {**_variant(8), "exits": {**_variant(8)["exits"], "max_bars": 90}}))
    state2 = _drive(w, key2, model2)
    pre2 = _child_pre(w, key2)
    assert "style" not in pre2 and pre2["exit_bounds"]["max_bars"] != [2, 48] and fgen.STYLE_LINE not in model2.prompts[0][1]
    assert len(state2["generated"]) == 2 and all("style" not in g for g in state2["generated"])
    assert _state(w, key)["status"] in campaigns.TERMINAL


def test_the_optimizer_stays_inside_the_style_bounds(world: dict[str, Any]) -> None:  # noqa: F811
    w = world
    _register_costs(w)
    with _db(w["client"]).session() as db:
        content = campaigns.create(db, w["actor"], _body(
            w, generation={**_gen(w, "intraday"), "hybrid": True},
            limits=_limits(max_generated=4, initial_generated=2, max_iterations=1, max_variants_per_round=1)))["content"]
        spec = {"timeframe": "M15", "exits": {"stop_loss_atr": 1.0, "max_bars": 10}, "strategy_id": "SF-T"}
        assert campaigns.variant_problems(db, content, spec) == []
        found = campaigns.variant_problems(db, content, {**spec, "exits": {"stop_loss_atr": 1.0, "max_bars": 100}})
        assert found and "intraday holding bounds 2..48" in found[0]
    space = [{"path": "exits.max_bars", "values": [10, 40, 100]}]
    points = campaigns.select_points(space, {"exits.max_bars": 10.0}, [], 5, "s",
                                     lambda p: not styles.spec_problems("intraday", campaigns.apply_parameters(spec, p)))
    assert [p["exits.max_bars"] for p in points] == [40.0]


def test_the_styles_route_lists_the_profiles_read_only(world: dict[str, Any]) -> None:  # noqa: F811
    _register_costs(world)
    client = world["client"]
    reply = client.get("/api/v1/research/styles")
    assert reply.status_code == 200
    body = reply.json()
    assert [p["id"] for p in body["profiles"]] == ["scalping", "intraday", "swing"] and body["engine"]["swap_financing"] is True
    assert next(p for p in body["profiles"] if p["id"] == "swing")["status"] == "unavailable"
    listed = client.get("/api/v1/research/campaigns").json()
    assert listed["styles"]["format"] == styles.LISTING_FORMAT
