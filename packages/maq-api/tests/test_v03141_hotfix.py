"""v03.14.1 hotfix (rc-0035): the operands stay enforced by the canonical validators, an unconfirmed reservation is
never shown as confirmed spending, and a campaign whose generation produced no version is neither reported as
"1 of 0 runs" nor recommended for a continuation. The provider contract itself: test_v03141_wire.py."""

from __future__ import annotations

from typing import Any

from maq_api.factory import candidates as cands
from maq_api.research import campaigns, lifecycle_policy

from .test_ws_de_learning import _allowed, _v8


def test_operands_outside_the_candidate_or_of_another_class_are_still_refused() -> None:
    allowed = _allowed()
    catalog = allowed["indicator_definitions"]
    ok = cands.AiCandidateV8.model_validate(_v8())
    assert cands.semantic_problems_v8(ok, catalog, allowed["exits"]) == []
    cases = [
        ({"op": "lt", "left": "not_an_operand", "right": "bb20_lower"}, "not an allowed operand"),
        ({"op": "lt", "left": "close", "right": "adx14"}, "compared only with another price operand"),  # not listed
        ({"op": "lt", "left": "close", "right": "zscore20"}, "compared only with another price operand"),  # class
        ({"op": "lt", "left": "close", "right": {"factor": 1.0, "of": "zscore20"}}, "scaled operand"),
        ({"op": "lt", "left": "asia_high", "right": "close"}, "not an allowed operand"),  # not in indicators
    ]
    for cond, expected in cases:
        bad = cands.AiCandidateV8.model_validate(_v8(entries=[{"side": "buy", "all": [cond]}]))
        found = " | ".join(cands.semantic_problems_v8(bad, catalog, allowed["exits"]))
        assert expected in found, (cond, found)
    exit_bad = _v8()
    exit_bad["exits"]["management"]["exit_when"] = [{"side": "buy", "all": [{"op": "cross_above", "left": "bogus",
                                                                             "right": "bb20_mid"}]}]  # fmt: skip
    found = " | ".join(cands.semantic_problems_v8(cands.AiCandidateV8.model_validate(exit_bad), catalog,
                                                  allowed["exits"]))  # fmt: skip
    assert "not an allowed operand" in found


FAILED_400 = {"id": "e8c4", "kind": "generate", "child": "rc-0035-ai01", "status": "failed", "cost_usd": 0.86694,
              "error": "BadRequestError: Error code: 400 - compiled grammar is too large",
              "usage": {"input_tokens": None, "output_tokens": None, "cost_usd": 0.86694}}  # fmt: skip
BILLED = {"id": "a1", "kind": "generate", "status": "done", "cost_usd": 0.31,
          "usage": {"input_tokens": 9000, "output_tokens": 12000, "cost_usd": 0.31}}  # fmt: skip


def test_a_reservation_without_provider_usage_is_reported_as_unconfirmed_and_still_counted() -> None:
    assert campaigns.cost_basis(FAILED_400) == campaigns.RESERVED_ESTIMATE
    assert campaigns.cost_basis(BILLED) == campaigns.PROVIDER_USAGE
    assert campaigns.cost_basis({"status": "done", "cost_usd": 0.2}) == campaigns.NOT_RECORDED
    assert campaigns.cost_basis({**BILLED, "status": "interrupted"}) == campaigns.RESERVED_ESTIMATE
    summary = campaigns.generation_summary({"ai": [FAILED_400, BILLED]})
    assert summary["cost_usd"] == round(0.86694 + 0.31, 6)  # the budget keeps the conservative total
    assert summary["confirmed_cost_usd"] == 0.31
    assert summary["unconfirmed_cost_usd"] == 0.86694 and summary["unconfirmed_requests"] == 1


def _rc0035_outcome() -> dict[str, Any]:
    failure = campaigns.generation_failed_failure(FAILED_400, FAILED_400["error"])
    return {"result": campaigns.INCONCLUSIVE, "evaluation": "completed_with_technical_errors", "evaluations": {},
            "candidates": [], "rejected": [], "incomplete": [], "technical_failures": [failure]}  # fmt: skip


def test_a_generation_failure_without_runs_is_never_reported_as_1_of_0_runs() -> None:
    view = campaigns.outcome_view(_rc0035_outcome(), "completed", None, [FAILED_400])
    assert view is not None and view["runs"] == 0 and view["result"] == campaigns.INCONCLUSIVE
    assert " of 0 evaluation runs" not in view["summary"]
    assert view["summary"].startswith("Inconclusive: 1 AI generation request(s) failed and produced no strategy version")
    assert view["ai_requests"]["unconfirmed_cost_usd"] == 0.86694


def test_no_continuation_is_recommended_without_an_evaluated_version() -> None:
    content = {"status": "completed", "generation": {"templates": ["t"]}, "strategies": [], "generated": [],
               "outcome": _rc0035_outcome(), "lifecycle": {"automatic": True, "policy": lifecycle_policy.FORMAT}}  # fmt: skip
    view = lifecycle_policy.campaign_view(content, {"evaluations": {}})
    assert view["next"]["kind"] == "none" and view["next"]["step"] is None
    assert campaigns.next_action("rc-0035", content, {"lifecycle_view": view}) is None
    # an outcome recorded before it carried evaluations keeps the earlier behaviour (a continuation gate)
    legacy = {**content, "outcome": {"result": campaigns.NO_CANDIDATE}}
    assert lifecycle_policy.campaign_view(legacy, {})["next"]["step"] == "continuation"


OFF = {"trailing_atr": 0, "trailing_activation_atr": 0, "breakeven_trigger_atr": 0, "breakeven_offset_atr": 0,
       "exit_when": [], "session_exit": []}  # fmt: skip


def test_an_all_off_management_object_and_explicit_nulls_mean_exactly_what_null_meant() -> None:
    allowed = _allowed()
    catalog = allowed["indicator_definitions"]
    entries = [{"side": "buy", "all": [{"op": "lt", "left": "close", "right": "bb20_lower", "low": None, "high": None},
                                       {"op": "between", "left": "zscore20", "right": None, "low": -3.0, "high": -2.0}]}]  # fmt: skip
    exits = {"stop_loss_atr": 1.5, "take_profit_atr": 2.0, "max_bars": None}
    with_null = cands.AiCandidateV8.model_validate(_v8(entries=entries, exits={**exits, "management": None}))
    all_off = cands.AiCandidateV8.model_validate(_v8(entries=entries, exits={**exits, "management": OFF}))
    for cand in (with_null, all_off):
        assert cands.semantic_problems_v8(cand, catalog, allowed["exits"]) == []
    assert cands.management_spec(all_off) == cands.management_spec(with_null) == {}
    assert cands.v3_used(all_off, catalog) == cands.v3_used(with_null, catalog)
    no_close = cands.AiCandidateV8.model_validate(_v8(exits={"stop_loss_atr": 1.5, "take_profit_atr": None,
                                                             "max_bars": None, "management": OFF}))  # fmt: skip
    assert "an exit needs a take profit" in " | ".join(cands.semantic_problems_v8(no_close, catalog, allowed["exits"]))
