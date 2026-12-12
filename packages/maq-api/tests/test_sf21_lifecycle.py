"""SF21-J1: the lifecycle view never recommends a continuation that would stop with no_eligible_parent (every
evaluated version below the G5 parent sample). Pure: no database."""

from __future__ import annotations

from typing import Any

from maq_api.research import campaigns, lifecycle_policy

SUMMARY = {
    "recoverable": 0,
    "recovered_by": None,
    "continued_by": None,
    "robustness_resumption": None,
}


def _evals(trades: int) -> dict[str, Any]:
    run = {"role": "gating", "job_state": "succeeded", "evidence": "e" * 64, "net": 10.0, "trades": trades,
           "benchmark_median": 1.0, "benchmark_p95": 20.0, "max_drawdown": 5.0}  # fmt: skip
    return {
        "v1": {
            "stages": {"development": {"status": "fail", "runs": [run, {**run, "role": "stress"}]}}
        }
    }


def _content(trades: int) -> dict[str, Any]:
    return {"status": "completed", "generation": {"templates": ["t"]}, "events": [], "strategies": [],
            "generated": [{"version": "v1"}], "outcome": {"evaluations": _evals(trades)},
            "lifecycle": {"automatic": True, "policy": lifecycle_policy.FORMAT}}  # fmt: skip


def test_no_continuation_is_recommended_below_the_parent_sample() -> None:
    view = lifecycle_policy.campaign_view(_content(campaigns.parent_sample() - 1), SUMMARY)
    assert view["next"]["kind"] == "none" and "no_eligible_parent" in view["next"]["detail"]


def test_a_version_at_the_parent_sample_keeps_the_continuation_gate() -> None:
    view = lifecycle_policy.campaign_view(_content(campaigns.parent_sample()), SUMMARY)
    assert view["next"] == {"kind": "gate", "step": "continuation", "gate": "operator_ai_budget",
                            "detail": "Continue Research needs a new model and AI budget"}  # fmt: skip
