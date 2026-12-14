"""MI wizard (rc-0044 / rc-0045 review): Local research has no usable AI budget and no AI continuation by default.

* a NEW Local campaign records ``max_ai_usd`` 0 and none of the AI allocation limits (a hidden ``initial_generated`` /
  ``max_variants_per_round`` left over from another mode never refuses it); AI / Hybrid bodies are unchanged;
* a legacy Local record (``max_ai_usd`` 0.01) is never rewritten, but its budget view reads "not applicable" (0 usable,
  0 remaining);
* the lifecycle view of a finished Local campaign never offers Continue Research (a new AI model and budget) as the
  next step; AI research keeps its continuation gate;
* the campaign configuration route serves the market intelligence view of the feature registry.
"""

from __future__ import annotations

from typing import Any

from maq_api.features import registry as features
from maq_api.research import campaigns, lifecycle_policy
from maq_api.services import campaign_wizard

from .test_sf2_pilot_e2e import _body, _db, pilot

__all__ = ["pilot"]

LIMITS = {"max_generated": 6, "max_iterations": 0, "max_backtests": 40, "max_duration_hours": 24,
          "max_ai_usd": 0.01, "initial_generated": 99, "max_variants_per_round": 7}  # fmt: skip


def test_local_limits_zero_the_budget_and_drop_the_ai_allocation_fields() -> None:
    spec = {"generation": {"research_mode": "local"}, "limits": dict(LIMITS)}
    out = campaigns.local_limits(spec)
    assert out["limits"] == {"max_generated": 6, "max_iterations": 0, "max_backtests": 40, "max_duration_hours": 24,
                             "max_ai_usd": 0.0}  # fmt: skip
    assert spec["limits"] == LIMITS  # the caller's body is never mutated
    for generation in ({"research_mode": "hybrid_evolution", "model": "m"}, {"model": "m"}, None):
        other = {"generation": generation, "limits": dict(LIMITS)}
        assert (
            campaigns.local_limits(other) == other
        )  # AI / Hybrid: unchanged (their validation is unchanged)
    assert campaigns.usable_ai_usd(spec) == 0.0 and campaigns.ai_budget_applies(spec) is False
    assert campaigns.usable_ai_usd({"generation": {"model": "m"}, "limits": LIMITS}) == 0.01


def test_a_new_local_campaign_records_no_ai_budget_and_ignores_hidden_ai_fields(
    pilot: dict[str, Any],
) -> None:
    p = pilot
    body = _body(p)
    body["limits"] = {
        **body["limits"],
        "max_ai_usd": 0.01,
        "initial_generated": 99,
        "max_variants_per_round": 7,
    }
    with _db(p["client"]).session() as db:
        out = campaign_wizard.validate(db, p["actor"], body, suggest=False)
        db.rollback()
        assert out["valid"] is True, out["problems"]
        key = str(campaigns.create(db, p["actor"], body)["key"])
        content = campaigns.latest(db, key)[1]
        db.rollback()
    assert content["limits"]["max_ai_usd"] == 0.0
    assert (
        "initial_generated" not in content["limits"]
        and "max_variants_per_round" not in content["limits"]
    )
    alloc = campaigns.version_allocation(content)
    assert alloc["initial"] == 0 and alloc["finalists"] == alloc["finalists_requested"] >= 1


def test_hybrid_evolution_keeps_its_budget_and_allocation_fields(pilot: dict[str, Any]) -> None:
    p = pilot
    body = _body(p, "hybrid_evolution", finalists=5)
    body["limits"] = {**body["limits"], "max_ai_usd": 2.5, "initial_generated": 3, "max_iterations": 2,
                      "max_variants_per_round": 1}  # fmt: skip
    with _db(p["client"]).session() as db:
        key = str(campaigns.create(db, p["actor"], body)["key"])
        content = campaigns.latest(db, key)[1]
        db.rollback()
    assert content["limits"]["max_ai_usd"] == 2.5
    assert (
        content["limits"]["initial_generated"],
        content["limits"]["max_variants_per_round"],
    ) == (3, 1)


def test_a_legacy_local_record_reads_its_budget_as_not_applicable(pilot: dict[str, Any]) -> None:
    p = pilot
    with _db(p["client"]).session() as db:
        key = str(campaigns.create(db, p["actor"], _body(p))["key"])
        version, content = campaigns.latest(db, key)
        legacy = {
            **content,
            "limits": {**content["limits"], "max_ai_usd": 0.01},
        }  # as rc-0044 / rc-0045 recorded it
        campaigns._write(db, p["actor"], key, legacy, "legacy local budget", version)
        view = campaigns.summary(db, key, p["store"].index())
        stored = campaigns.latest(db, key)[1]
        db.rollback()
    assert stored["limits"]["max_ai_usd"] == 0.01  # the record is never rewritten
    budget = view["budget"]
    assert budget["applicable"] is False and budget["recorded_max_ai_usd"] == 0.01
    assert (
        budget["max_ai_usd"] == 0.0
        and budget["remaining_usd"] == 0.0
        and budget["next_call"] is None
    )
    assert (
        view["effective_allocation"]["max_ai_usd"] == 0
        and view["effective_allocation"]["uses_ai"] is False
    )


SUMMARY = {
    "recoverable": 0,
    "recovered_by": None,
    "continued_by": None,
    "robustness_resumption": None,
}


def _finished(generation: dict[str, Any]) -> dict[str, Any]:
    run = {"role": "gating", "job_state": "succeeded", "evidence": "e" * 64, "net": 10.0,
           "trades": campaigns.parent_sample(), "benchmark_median": 1.0, "benchmark_p95": 20.0, "max_drawdown": 5.0}  # fmt: skip
    evals = {
        "v1": {
            "stages": {"development": {"status": "fail", "runs": [run, {**run, "role": "stress"}]}}
        }
    }
    return {"status": "completed", "generation": generation, "events": [], "strategies": [],
            "generated": [{"version": "v1"}], "outcome": {"result": "NO_QUALIFIED_CANDIDATE", "evaluations": evals},
            "lifecycle": {"automatic": True, "policy": lifecycle_policy.FORMAT}}  # fmt: skip


def test_a_finished_local_campaign_is_not_offered_an_ai_continuation() -> None:
    local = lifecycle_policy.campaign_view(
        _finished({"research_mode": "local", "templates": ["t"]}), SUMMARY
    )
    assert local["next"] == {
        "kind": "none",
        "step": None,
        "gate": None,
        "detail": lifecycle_policy.LOCAL_REVIEW,
    }
    assert campaigns.next_action("rc-0044", _finished({"research_mode": "local", "templates": ["t"]}),
                                 {"lifecycle_view": local}) is None  # fmt: skip
    ai = lifecycle_policy.campaign_view(_finished({"templates": ["t"], "model": "m"}), SUMMARY)
    assert ai["next"]["step"] == "continuation" and ai["next"]["gate"] == "operator_ai_budget"
    hybrid = lifecycle_policy.campaign_view(_finished({"research_mode": "hybrid_evolution", "templates": ["t"],
                                                       "model": "m"}), SUMMARY)  # fmt: skip
    assert hybrid["next"]["step"] == "continuation"


def test_the_config_route_serves_the_market_intelligence_view(pilot: dict[str, Any]) -> None:
    response = pilot["client"].get("/api/v1/research/campaigns/config")
    assert response.status_code == 200, response.text
    view = response.json()["market_intelligence"]
    # v03.19.2: the route evaluates availability against its research store (no feature file staged in the pilot)
    assert view == features.market_intelligence_view({})
    assert view["options"][0]["id"] == "price_only"
    assert {o["id"]: o["available"] for o in view["options"]}["price_regimes_external"] is False
