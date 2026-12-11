"""WS-A (Research Intelligence Master, 2026-12-11): campaign allocation and continuation defects D-1..D-5.

* D-1 style-aware evaluation resolution: a style picks a REGISTERED cost profile that provides its requirements (the
  default profile's financing derivative first) and adds its stress scenarios; the wizard's validation and creation use
  the same resolution; a body that does not meet the style is refused with a coded reason, never substituted.
* D-2 backend-authoritative capacity: backtests per version from the evaluation, the Python room at the first
  exploration opportunity with ``optimization_plan``'s own arithmetic, a coded refusal of a NEW hybrid campaign whose
  room is 0 naming the required ``max_backtests``.
* D-3 continuation parents: simulated on the draft before anything is recorded or paid; 422 ``ineligible_parent`` /
  409 ``no_eligible_parent``; a read-only GET route.
* D-4 continuation ``style``: accepted, must equal the continued campaign's.
* D-5 a hybrid continuation carries the continued versions' parameter spaces; the lineage's tried points stay tried.

SYNTHETIC data and fixtures only; mocked provider; no paid call, no network.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy import func, select

from maq_api import permissions
from maq_api.db.models import FactoryCampaign
from maq_api.factory import candidates as cands
from maq_api.research import campaigns
from maq_api.services import campaign_wizard, research_costs
from maq_api.services import config_versions as cv

from .test_factory_generator import FakeModel, answer
from .test_factory_mtf_campaign import _db
from .test_research_engine_external import PROFILE
from .test_research_evolution import (
    P85,
    P8901,
    RC0020,
    RC0020_SPECS,
    SPACE_8901,
    _ai_once,
    _hybrid_proposal,
    _Seq,
    rc0020,
)
from .test_research_factory_integration import (
    MODEL,
    _body,
    _drive,
    _limits,
    _start,
    _state,
    _synthetic_parent_sample,
    _tick,
    _variant,
    world,
)
from .test_research_h7_completion import _stage, financed_profile, swing, world_db

__all__ = [
    "_synthetic_parent_sample",
    "rc0020",
    "swing",
    "world",
    "world_db",
]  # fixtures re-used from their modules

BARE = {
    k: v for k, v in PROFILE.items() if k != "format"
}  # the synthetic profile, no financing (cp-0001-like)


def _other_financed() -> dict[str, Any]:
    """A financed profile that is NOT the default's derivative (another account type), registered before it."""
    other = json.loads(json.dumps(financed_profile()))
    other["account"]["type"] = "standard"
    other["name"] = "another financed profile"
    return other


# ---------------------------------------------------------------------------- D-1 style-aware evaluation resolution
def test_d1_swing_resolves_the_financing_derivative_of_the_default_profile(
    world_db: tuple[Any, str],
) -> None:
    session, actor = world_db
    with session() as db:
        assert (
            campaigns.evaluation_resolution(db, "swing")["code"] == "style_unsatisfiable"
        )  # nothing registered
        research_costs.create(db, actor, BARE)  # cp-0001: no swap
        refused = campaigns.evaluation_resolution(db, "swing")
        assert refused["status"] == "refused" and refused["code"] == "style_unsatisfiable"
        assert (
            "swap_financing" in refused["reason"] and refused["development"] is None
        )  # never substituted
        research_costs.create(db, actor, _other_financed())  # cp-0002: financed, another account
        research_costs.create(db, actor, financed_profile())  # cp-0003: cp-0001 + financing
        index = {"costs": {"a" * 64: {"profile": "cp-0003", "scenario": "base"},
                           "b" * 64: {"profile": "cp-0003", "scenario": "combined_stress"}}}  # fmt: skip
        found = campaigns.evaluation_resolution(db, "swing", index)
        default = campaigns.evaluation_resolution(db, None, index)
        intraday = campaigns.evaluation_resolution(db, "intraday")
    assert found["status"] == "resolved" and found["format"] == "techi-evaluation-resolution/1"
    assert found["development"] == {"cost_profile": "cp-0003", "gating_scenario": "base",
                                    "stress_scenarios": ["combined_stress", "swap_stress"]}  # fmt: skip
    relations = {c["profile"]: (c["relation"], c["satisfies"]) for c in found["candidates"]}
    assert relations == {
        "cp-0001": ("default", False),
        "cp-0002": ("other", True),
        "cp-0003": ("financing_derivative", True),
    }  # the derivative before a lower other key
    assert "financing derivative of the default profile cp-0001" in found["reason"]
    assert found["financing"]["swap_application"] == "constant_current_specification"
    assert found["financing"]["swap_historical_rates"] == "unavailable"
    assert found["limitations"][0]["code"] == "swap_constant_current_specification"
    assert found["staged"] == {"base": True, "combined_stress": True, "swap_stress": False}
    assert found["problems"] == ["cost profile cp-0003 has no staged scenario swap_stress"]
    assert found["development_backtests_per_version"] == 3
    assert default["development"] == {"cost_profile": "cp-0001", "gating_scenario": "base",
                                      "stress_scenarios": ["combined_stress"]} and default["status"] == "resolved"  # fmt: skip
    assert (
        intraday["development"]["cost_profile"] == "cp-0001"
    )  # no style capability beyond the default's
    assert campaigns.evaluation_resolution(None, "positional")["code"] == "invalid_style"  # type: ignore[arg-type]


def test_d1_validation_and_creation_use_the_same_resolution_and_never_substitute(
    swing: dict[str, Any],
) -> None:
    from .test_research_factory_integration import _body as body_of

    w = swing
    gen = {"model": MODEL, "templates": [w["h1"]], "style": "swing"}
    with _db(w["client"]).session() as db:
        research_costs.create(db, w["actor"], BARE)  # cp-0001
        with pytest.raises(cv.VersionError) as unsatisfiable:
            campaigns.create(db, w["actor"], body_of(w, generation=gen))
        assert (
            unsatisfiable.value.code == "style_unsatisfiable"
            and "swap_financing" in unsatisfiable.value.message
        )
        research_costs.create(db, w["actor"], financed_profile())  # cp-0002 = cp-0001 + financing
    _stage(w, financed_profile(), "cp-0002", ("base", "combined_stress", "swap_stress"))
    index = w["store"].index()
    plain = body_of(w, generation=gen, limits=_limits(max_generated=3, initial_generated=3))
    with _db(w["client"]).session() as db:
        checked = campaign_wizard.validate(db, w["actor"], plain, index=index)
        db.rollback()
    assert (
        checked["valid"] is False and checked["problems"][0]["error"] == "style_evaluation_mismatch"
    )
    resolved = checked["evaluation"]["development"]
    assert resolved == {"cost_profile": "cp-0002", "gating_scenario": "base",
                        "stress_scenarios": ["combined_stress", "swap_stress"]}  # fmt: skip
    assert checked["evaluation"]["staged"] == {
        "base": True,
        "combined_stress": True,
        "swap_stress": True,
    }
    assert (
        "cp-0002" in checked["problems"][0]["message"]
        and "never substituted" in checked["problems"][0]["message"]
    )
    with _db(
        w["client"]
    ).session() as db:  # creation reports exactly the same refusal (no silent substitution)
        with pytest.raises(cv.VersionError) as mismatch:
            campaigns.create(db, w["actor"], plain)
        assert mismatch.value.body() == checked["problems"][0]
        fixed = {**plain, "development": {**plain["development"], **resolved}}
        made = campaigns.create(db, w["actor"], fixed)
    record = made["content"]["style_resolution"]
    assert record["format"] == "techi-style-resolution/1" and record["matches"] is True
    assert record["resolved"] == resolved and "financing derivative" in record["reason"]
    with _db(w["client"]).session() as db:
        again = campaign_wizard.validate(db, w["actor"], fixed, index=index)
        db.rollback()
    assert again["valid"] is True and again["evaluation"]["development"] == resolved


def test_d1_campaigns_without_a_style_record_nothing_new(world: dict[str, Any]) -> None:
    with _db(world["client"]).session() as db:
        made = campaigns.create(db, world["actor"], _body(world))
        key = str(made["key"])
        view = campaigns.summary(db, key, world["store"].index())
    assert "style_resolution" not in made["content"] and "inherited_spaces" not in made["content"]
    assert (
        "style_resolution" not in view and "inherited_spaces" not in view
    )  # additive view keys only when recorded


# ---------------------------------------------------------------------------- D-2 capacity
def _rc0032(**limits: Any) -> dict[str, Any]:
    """The rc-0032 shape: hybrid, two stress scenarios, robustness enabled, 3 initial versions, 1 AI round."""
    return {"name": "rc-0032 like", "mode": "generate",
            "generation": {"model": MODEL, "templates": ["t"], "hybrid": True},
            "development": {"dataset": "d" * 64, "cost_profile": "cp-0001", "gating_scenario": "base",
                            "stress_scenarios": ["combined_stress", "spread_x2"]},
            "robustness": {"enabled": True, "dataset": "e" * 64},
            "limits": {"max_generated": 8, "initial_generated": 3, "max_iterations": 1, "max_variants_per_round": 1,
                       "max_backtests": 20, "max_duration_hours": 24, "max_ai_usd": 5.0, **limits}}  # fmt: skip


def test_d2_the_rc0032_python_room_is_zero_and_the_helper_names_the_required_backtests() -> None:
    found = campaigns.effective_allocation(_rc0032())
    assert found is not None and found["format"] == "techi-effective-allocation/1"
    assert (
        found["backtests_per_version"] == 6 and found["development_backtests_per_version"] == 3
    )  # never 4
    assert found["initial_versions"] == 3 and found["ai_improvement_versions"] == 1
    assert found["first_opportunity_planned_backtests"] == 9
    assert found["first_opportunity"]["left_backtests"] == (20 - 9) // 6 - 1 == 0
    assert (
        found["python_variants_first_opportunity"] == 0
        and found["python_room_limited_by"] == "backtests"
    )
    assert found["min_max_backtests"] == 21 and found["default_max_backtests"] == 48
    assert (
        found["reserved_backtests"] == 6
        and found["robustness_backtests"] == found["development_backtests"] == 12
    )
    ok = campaigns.effective_allocation(_rc0032(max_backtests=21))
    assert ok is not None and ok["python_variants_first_opportunity"] == 1
    default = campaigns.effective_allocation(_rc0032(max_backtests=48))
    assert (
        default is not None and default["python_variants_first_opportunity"] == 4
    )  # the versions are the limit
    assert default["python_room_limited_by"] == "versions"
    assert (
        campaigns.effective_allocation({"limits": "x"}) is None
    )  # unreadable: the validation says why
    plain = campaigns.effective_allocation(
        {**_rc0032(), "generation": {"model": MODEL, "templates": ["t"]}}
    )
    assert (
        plain is not None
        and plain["python_variants_first_opportunity"] == 0
        and plain["first_opportunity"] is None
    )


def test_d2_the_helper_is_optimization_plans_own_arithmetic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        campaigns, "improvement_stop", lambda *a, **k: None
    )  # the AI reserve is held
    monkeypatch.setattr(campaigns, "storage_ok", lambda: (True, "ok"))
    for max_backtests, room in ((20, 0), (21, 1)):
        content = {
            **_rc0032(max_backtests=max_backtests),
            "generated": [{"version": c * 64, "parent": None} for c in "abc"],
            "ai": [],
            "iterations": [],
        }
        plan = campaigns.optimization_plan(None, content, {}, 9)  # type: ignore[arg-type]  # after the initial screen
        found = campaigns.effective_allocation(content)
        assert found is not None and found["python_variants_first_opportunity"] == room
        if room == 0:
            assert plan == {"none": "the backtest limit is reached"}
        else:  # the capacity passes; only the (absent) parameter spaces stop it
            assert plan == {"none": "no parent-eligible version has an untried parameter space"}


def test_d2_a_new_hybrid_campaign_without_backtests_for_python_is_refused_with_the_required_value(
    world: dict[str, Any],
) -> None:
    w = world  # one stress scenario, robustness disabled: 2 backtests per version
    gen = {"model": MODEL, "templates": [w["m15"]], "hybrid": True}
    tight = _limits(
        max_generated=8,
        initial_generated=3,
        max_iterations=1,
        max_variants_per_round=1,
        max_backtests=8,
    )
    with _db(w["client"]).session() as db:
        before = cv.document_count(db, campaigns.KIND)
        with pytest.raises(cv.VersionError) as refused:
            campaigns.create(db, w["actor"], _body(w, generation=gen, limits=tight))
        assert (
            refused.value.code == "hybrid_backtests_insufficient"
            and refused.value.field == "limits"
        )
        assert "raise max_backtests to at least 10" in refused.value.message
        assert cv.document_count(db, campaigns.KIND) == before
        made = campaigns.create(
            db, w["actor"], _body(w, generation=gen, limits={**tight, "max_backtests": 10})
        )
        view = campaigns.summary(db, str(made["key"]), w["store"].index())
    assert view["effective_allocation"]["python_variants_first_opportunity"] == 1
    assert view["effective_allocation"]["backtests_per_version"] == 2


def test_d2_the_validation_returns_the_default_max_backtests_and_the_defaults_derive_the_plan_size(
    world: dict[str, Any],
) -> None:
    w = world
    body = _body(w, generation={"model": MODEL, "templates": [w["m15"]], "hybrid": True},
                 limits=_limits(max_generated=8, initial_generated=3, max_iterations=1, max_variants_per_round=1,
                                max_backtests=8))  # fmt: skip
    answer_ = w["client"].post("/api/v1/research/campaigns/validate", json=body)
    assert answer_.status_code == 200, answer_.text
    out = answer_.json()
    assert out["valid"] is False and out["problems"][0]["error"] == "hybrid_backtests_insufficient"
    alloc = out["effective_allocation"]
    assert alloc["default_max_backtests"] == 16 and alloc["min_max_backtests"] == 10
    assert (
        out["evaluation"]["development"]["cost_profile"] == "cp-0001"
    )  # no style: the OD-42 default
    # the route reads the configured research store (none here): staging is reported, never assumed
    assert out["evaluation"]["staged"] == {"base": False, "combined_stress": False}
    assert out["evaluation"]["problems"] == ["cost profile cp-0001 is not registered",
                                             "cost profile cp-0001 has no staged scenario base, combined_stress"]  # fmt: skip
    fixed = w["client"].post("/api/v1/research/campaigns/validate",
                             json={**body, "limits": {**body["limits"], "max_backtests": alloc["default_max_backtests"]}})  # fmt: skip
    assert fixed.json()["valid"] is True, fixed.text
    index = {"datasets": {}, "costs": {}}
    assert (
        campaigns.resolved_defaults(index)["limits"]["backtests_per_version"] == 2
    )  # no robustness resolvable
    malformed = w["client"].post("/api/v1/research/campaigns/validate", json={"name": ""}).json()
    assert (
        malformed["evaluation"] is None and malformed["effective_allocation"] is None
    )  # the same shape


# ---------------------------------------------------------------------------- D-3 continuation parents
def _finished(w: dict[str, Any]) -> str:
    key = _start(
        w,
        limits=_limits(max_generated=2, initial_generated=2, max_iterations=0),
        allocation_policy=None,
    )
    state = _drive(w, key, FakeModel(answer(_variant(0), _variant(9))))
    assert state["status"] == "completed" and len(state["generated"]) == 2
    return key


def _children(w: dict[str, Any], key: str) -> int:
    with _db(w["client"]).session() as db:
        return sum(
            1
            for c in db.scalars(select(FactoryCampaign))
            if (c.preregistration or {}).get("parent_campaign") == key
        )


def test_d3_an_ineligible_parent_is_refused_before_anything_is_recorded(world: dict[str, Any],
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    w = world
    first = _finished(w)
    index = w["store"].index()
    with _db(w["client"]).session() as db:
        start = campaigns.latest(db, first)[1]["generated"][0]["version"]
        count = cv.document_count(db, campaigns.KIND)
    children = _children(w, first)  # the initial generation's child factory campaign
    monkeypatch.setattr(
        campaigns, "parent_sample", lambda: 10**6
    )  # every version below the sample (C184 / C185)
    with _db(w["client"]).session() as db:
        view = campaigns.continuation_parents(db, first, index)
        assert view["format"] == "techi-continuation-parents/1" and view["continuable"] is True
        assert {v["version"]: (v["eligible"], v["kind"]) for v in view["versions"]} == {
            v["version"]: (False, "ineligible") for v in view["versions"]} and len(view["versions"]) == 2  # fmt: skip
        assert "below the development stage's G5 sample" in view["versions"][0]["reason"]
        assert view["merit"]["eligible"] is False and view["merit"]["code"] == "no_eligible_parent"
        with pytest.raises(cv.VersionError) as manual:
            campaigns.create_continuation(db, w["actor"], first, index, model=MODEL, max_ai_usd=5.0, max_generated=2,
                                          max_iterations=1, max_variants_per_round=1, parent=start)  # fmt: skip
        assert (manual.value.status, manual.value.code, manual.value.field) == (
            422,
            "ineligible_parent",
            "parent",
        )
        assert "ineligible" in manual.value.message and "G5 sample" in manual.value.message
        with pytest.raises(cv.VersionError) as merit:
            campaigns.create_continuation(db, w["actor"], first, index, model=MODEL, max_ai_usd=5.0, max_generated=2,
                                          max_iterations=1, max_variants_per_round=1)  # fmt: skip
        assert (merit.value.status, merit.value.code) == (409, "no_eligible_parent")
        assert cv.document_count(db, campaigns.KIND) == count  # no draft
    assert _children(w, first) == children  # no reservation, no paid call
    monkeypatch.setattr(campaigns, "parent_sample", lambda: 1)
    with _db(w["client"]).session() as db:
        view = campaigns.continuation_parents(db, first, index)
        assert all(v["eligible"] and v["kind"] == "manual" for v in view["versions"])
        assert view["merit"]["eligible"] is True and view["merit"]["would_select"]["version"] in {
            v["version"] for v in view["versions"]}  # fmt: skip
        made = campaigns.create_continuation(db, w["actor"], first, index, model=MODEL, max_ai_usd=5.0,
                                             max_generated=2, max_iterations=1, max_variants_per_round=1, parent=start)  # fmt: skip
        assert made["content"]["continuation"]["parent"] == start
        busy = campaigns.continuation_parents(db, first, index)
    assert busy["continuable"] is False and busy["refusal"]["code"] == "continuation_exists"


def test_d3_the_route_is_read_only_classified_and_the_post_refuses_with_the_code(world: dict[str, Any],
                                                                                 monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from tests.auth_support import PASSWORD, fresh_code

    w = world
    client = w["client"]
    route = "/api/v1/research/campaigns/{key}/continuation-parents"
    assert permissions.permission_for("GET", route) == permissions.Permission.READ
    first = _finished(w)
    monkeypatch.setattr(campaigns, "parent_sample", lambda: 10**6)
    got = client.get(f"/api/v1/research/campaigns/{first}/continuation-parents")
    assert got.status_code == 200 and got.headers["cache-control"] == "no-store"
    body = got.json()
    assert (
        set(body)
        == {
            "format",
            "key",
            "parent_sample",
            "policy",
            "continuable",
            "refusal",
            "versions",
            "merit",
            "ai_only_refusal",  # WS-G: additive (an AI-only continuation refused, e.g. development_candidate)
        }
    )
    assert set(body["versions"][0]) == {"version", "eligible", "kind", "reason", "trades_min", "elite", "pareto_front",
                                        "merit_kind", "merit_selectable"}  # fmt: skip
    assert client.get("/api/v1/research/campaigns/rc-9999/continuation-parents").status_code == 404
    running = _start(w, name="still running")
    unfinished = client.get(f"/api/v1/research/campaigns/{running}/continuation-parents").json()
    assert unfinished["continuable"] is False and unfinished["refusal"]["code"] == "not_finished"
    start = body["versions"][0]["version"]
    url = f"/api/v1/research/campaigns/{first}/continuation"
    choice = {
        "model": MODEL,
        "max_ai_usd": 5.0,
        "max_generated": 2,
        "max_iterations": 1,
        "max_variants_per_round": 1,
    }
    refused = client.post(
        url,
        json={
            **choice,
            "parent": start,
            "password": PASSWORD,
            "code": fresh_code(client, client.operator.secret),
        },
    )  # type: ignore[attr-defined]
    assert refused.status_code == 422 and refused.json()["error"] == "ineligible_parent"
    merit = client.post(
        url,
        json={**choice, "password": PASSWORD, "code": fresh_code(client, client.operator.secret)},
    )  # type: ignore[attr-defined]
    assert merit.status_code == 409 and merit.json()["error"] == "no_eligible_parent"


# ---------------------------------------------------------------------------- D-4 continuation style
def test_d4_the_continuation_accepts_the_campaign_style_and_refuses_another(world: dict[str, Any],
                                                                           monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from tests.auth_support import PASSWORD, fresh_code

    from .test_research_styles import _register_costs

    monkeypatch.setattr(campaigns, "parent_sample", lambda: 1)
    w = world
    first = _finished(w)  # no style
    client = w["client"]
    url = f"/api/v1/research/campaigns/{first}/continuation"
    choice = {
        "model": MODEL,
        "max_ai_usd": 5.0,
        "max_generated": 2,
        "max_iterations": 1,
        "max_variants_per_round": 1,
    }
    other = client.post(
        url,
        json={
            **choice,
            "style": "swing",
            "password": PASSWORD,
            "code": fresh_code(client, client.operator.secret),
        },
    )  # type: ignore[attr-defined]
    assert other.status_code == 422 and other.json()["error"] == "style_change_refused", (
        other.text
    )  # not "extra field"
    _register_costs(w)  # the intraday style needs the registered session spread model
    styled = _start(w, name="intraday pilot", generation={"model": MODEL, "templates": [w["m15"]], "style": "intraday"},
                    limits=_limits(max_generated=2, initial_generated=2, max_iterations=0), allocation_policy=None)  # fmt: skip
    state = _drive(
        w, styled, FakeModel(answer(_variant(3), _variant(5)))
    )  # never duplicates of the first campaign
    assert state["status"] == "completed" and state["generated"], state.get("outcome")
    with _db(w["client"]).session() as db:
        body = campaigns.continuation_body(db, styled, w["store"].index(), model=MODEL, max_ai_usd=5.0, max_generated=2,
                                           max_iterations=1, max_variants_per_round=1, style="intraday")  # fmt: skip
        assert body["generation"]["style"] == "intraday"
        with pytest.raises(cv.VersionError) as refused:
            campaigns.continuation_body(db, styled, w["store"].index(), model=MODEL, max_ai_usd=5.0, max_generated=2,
                                        max_iterations=1, max_variants_per_round=1, style="scalping")  # fmt: skip
        assert (refused.value.status, refused.value.code) == (422, "style_change_refused")
        kept = campaigns.continuation_body(db, styled, w["store"].index(), model=MODEL, max_ai_usd=5.0,
                                           max_generated=2, max_iterations=1, max_variants_per_round=1)  # fmt: skip
        assert kept["generation"]["style"] == "intraday"  # absent: the continued campaign's style


# ---------------------------------------------------------------------------- D-5 inherited parameter spaces
def _continuation20(
    prev_cycles: list[dict[str, Any]], inherited: bool = True
) -> tuple[dict[str, Any], dict[str, Any]]:
    """A hybrid continuation of an rc-0020-like campaign whose AI version C89-01 declared a parameter space."""
    space = {"format": cands.PARAMETER_SPACE_FORMAT, "parameters": SPACE_8901}
    prev = {"name": "rc-0020 like", "strategies": [P85], "generated": [{"version": P8901, "parent": P85,
                                                                       "parameter_space": space}],
            "optimization": {"cycles": prev_cycles}}  # fmt: skip
    content = {"name": "continuation", "mode": "existing", "strategies": [P85, P8901], "generated": [],
               "generation": {"hybrid": True, "templates": ["t"], "model": MODEL},
               "development": {"stress_scenarios": ["combined_stress"]}, "robustness": {"enabled": False},
               "limits": {"max_generated": 6, "max_backtests": 300, "max_iterations": 0, "max_ai_usd": 5.0},
               "continuation": {"of": "rc-0020", "parent": None}}  # fmt: skip
    if inherited:
        content["inherited_spaces"] = {P8901: {"parameters": SPACE_8901, "space_root": P8901, "origin": None,
                                               "parent": P85, "campaign": "rc-0020"}}  # fmt: skip
    return content, prev


def test_d5_python_explores_an_inherited_parent_and_never_repeats_a_lineage_point(rc0020: None,
                                                                                  monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setattr(campaigns, "storage_ok", lambda: (True, "ok"))
    evals = {P85: RC0020[P85], P8901: RC0020[P8901]}
    fresh, prev = _continuation20([])
    monkeypatch.setattr(
        campaigns, "_chain", lambda _s, c: [c, prev] if c.get("continuation") else [c]
    )
    plan = campaigns.optimization_plan(None, fresh, evals, 4)  # type: ignore[arg-type]
    assert plan["parent"] == P8901 and plan["space_root"] == P8901 and len(plan["points"]) == 4
    parent_point = {
        p["path"]: float(campaigns._get_path(RC0020_SPECS[P8901], p["path"])) for p in SPACE_8901
    }
    tried = campaigns.select_points(SPACE_8901, parent_point, [], 6, "earlier campaign")
    content, prev = _continuation20([{"at": "t", "parent": P8901, "space_root": P8901, "seed": "s",
                                      "points": tried[:4], "versions": ["9" * 64] * 4,
                                      "skipped": [{"point": tried[4], "reason": "duplicate"}]}])  # fmt: skip
    plan2 = campaigns.optimization_plan(None, content, evals, 4)  # type: ignore[arg-type]
    keys = {campaigns._point_key(p) for p in plan2["points"]}
    assert plan2["parent"] == P8901 and not keys & {campaigns._point_key(p) for p in tried[:5]}
    assert (
        plan2["points"] != plan["points"]
    )  # the lineage's registered AND skipped points count as tried
    legacy, _ = _continuation20(
        [], inherited=False
    )  # absent the field: the earlier behaviour (no space visible)
    assert campaigns.optimization_plan(None, legacy, evals, 4) == {  # type: ignore[arg-type]
        "none": "no parent-eligible version has an untried parameter space"
    }


def test_d5_an_inherited_python_variant_still_explores_only_as_elite_front_or_improved_child(
    rc0020: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from .test_research_evolution import P8902

    monkeypatch.setattr(campaigns, "storage_ok", lambda: (True, "ok"))
    evals = {P85: RC0020[P85], P8902: RC0020[P8902]}
    content, prev = _continuation20([])
    content["strategies"] = [P85, P8902]
    content["inherited_spaces"] = {P8902: {"parameters": SPACE_8901, "space_root": P8901,
                                           "origin": campaigns.OPTIMIZATION_ORIGIN, "parent": P85}}  # fmt: skip
    prev["generated"].append(
        {"version": P8902, "parent": P85, "origin": campaigns.OPTIMIZATION_ORIGIN}
    )
    monkeypatch.setattr(
        campaigns, "_chain", lambda _s, c: [c, prev] if c.get("continuation") else [c]
    )
    assert "parent" not in campaigns.optimization_plan(None, content, evals, 4)  # type: ignore[arg-type]  # inferior


def test_d5_the_inherited_spaces_are_validated_and_only_the_server_sets_them(
    world: dict[str, Any],
) -> None:
    w = world
    body = _body(w, inherited_spaces={"a" * 64: {"parameters": SPACE_8901, "space_root": "a" * 64}})
    with _db(w["client"]).session() as db, pytest.raises(cv.VersionError, match="inherited_spaces"):
        campaigns.create(db, w["actor"], body)
    content = {"strategies": [P85], "continuation": {"of": "rc-0001"},
               "inherited_spaces": {P85: {"parameters": SPACE_8901, "space_root": P85}}}  # fmt: skip
    assert campaigns._inherited_spaces_problem(content) is None
    assert campaigns._inherited_spaces_problem(
        {**content, "inherited_spaces": {P8901: content["inherited_spaces"][P85]}}
    )
    assert campaigns._inherited_spaces_problem(
        {**content, "inherited_spaces": {P85: {"parameters": []}}}
    )
    assert campaigns._inherited_spaces_problem(
        {k: v for k, v in content.items() if k != "continuation"}
    )


def test_d5_a_hybrid_continuation_plans_a_python_cycle_for_the_inherited_parent(world: dict[str, Any],
                                                                               monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    """Integration: a hybrid campaign's AI version declared a space; its hybrid continuation carries the space and the
    first tick explores the inherited parent in Python (no AI call, the continued evidence reused)."""
    monkeypatch.setattr(campaigns, "storage_ok", lambda: (True, "ok"))
    monkeypatch.setattr(campaigns, "parent_sample", lambda: 1)
    w = world
    first = _start(w, name="hybrid parent", generation={"model": MODEL, "templates": [w["m15"]], "hybrid": True},
                   limits=_limits(max_generated=3, initial_generated=2, max_iterations=0, max_ai_usd=5.0,
                                  optimization_variants_per_parent=1, max_optimization_variants=1),
                   allocation_policy=None)  # fmt: skip
    model = _Seq(answer(_hybrid_proposal(1), _hybrid_proposal(12)))
    from .test_research_campaigns import _work

    for _ in range(20):
        _tick(w, first)
        _ai_once(w, first, model)
        _work(w["client"], {"store": w["store"], "ev": w["ev"]}, authorization="authorized_dev")
        if _state(w, first)["status"] in campaigns.TERMINAL:
            break
    prev = _state(w, first)
    assert prev["status"] == "completed" and all(
        g.get("parameter_space") for g in prev["generated"]
    )
    [earlier] = prev["optimization"][
        "cycles"
    ]  # the first campaign explored one point of one AI version
    start = earlier["parent"]
    ai_entry = next(g for g in prev["generated"] if g["version"] == start)
    with _db(w["client"]).session() as db:
        plain = campaigns.continuation_body(db, first, w["store"].index(), model=MODEL, max_ai_usd=5.0,
                                            max_generated=4, max_iterations=1, max_variants_per_round=1, parent=start)  # fmt: skip
        assert "inherited_spaces" not in plain  # an AI-only continuation: the earlier body
        made = campaigns.create_continuation(db, w["actor"], first, w["store"].index(), model=MODEL, max_ai_usd=5.0,
                                             max_generated=4, max_iterations=1, max_variants_per_round=1, parent=start,
                                             hybrid=True, optimization_variants_per_parent=2)  # fmt: skip
        key = str(made["key"])
        campaigns.act(db, w["actor"], key, "start")
    content = _state(w, key)
    inherited = content["inherited_spaces"][start]
    assert inherited["space_root"] == start and inherited["campaign"] == first
    assert inherited["parameters"] == ai_entry["parameter_space"]["parameters"]
    calls = model.calls
    for _ in range(3):
        _tick(w, key)
        if (_state(w, key).get("optimization") or {}).get("cycles"):
            break
    cycles = _state(w, key)["optimization"]["cycles"]
    assert (
        cycles[0]["parent"] == start and cycles[0]["space_root"] == start and cycles[0]["versions"]
    )
    assert model.calls == calls  # Python first: no AI call
    before = {
        campaigns._point_key(p)
        for p in [*earlier["points"], *(x["point"] for x in earlier.get("skipped") or [])]
    }
    assert before and not before & {
        campaigns._point_key(p) for p in cycles[0]["points"]
    }  # never re-run
    with _db(w["client"]).session() as db:
        assert db.scalar(select(func.count()).select_from(FactoryCampaign)) >= 1
