"""F21: ``campaigns.effective_allocation`` derives ``mode`` from ``generation.research_mode`` (never ``ai_only`` for a
Local campaign); the new fields are additive and a record without ``research_mode`` reads exactly as before."""

from __future__ import annotations

from typing import Any

from maq_api.research import campaigns

#: the Research 011 option B body (local algorithmic research, SF2.1, external AI budget 0)
LOCAL = {
    "name": "Research 011B", "mode": "generate", "strategies": [],
    "generation": {"research_mode": "local", "templates": ["t"], "style": "swing",
                   "evolution": {"population": 40, "generations": 10, "max_evaluations": 400, "finalists": 5}},
    "development": {"dataset": "d" * 64, "cost_profile": "cp-0003", "gating_scenario": "base",
                    "stress_scenarios": ["combined_stress", "swap_stress"]},
    "robustness": {"enabled": True, "dataset": "e" * 64},
    "limits": {"max_generated": 10, "initial_generated": 1, "max_variants_per_round": 1, "max_iterations": 0,
               "max_backtests": 40, "max_duration_hours": 72, "max_ai_usd": 0},
}  # fmt: skip


def _with(generation: dict[str, Any] | None, **limits: Any) -> dict[str, Any]:
    out = {**LOCAL, "limits": {**LOCAL["limits"], "max_iterations": 1, "max_ai_usd": 5.0, **limits}}
    if generation is None:
        out.pop("generation")
    else:
        out["generation"] = generation
    return out


def test_local_research_is_reported_as_local_not_ai_only() -> None:
    found = campaigns.effective_allocation(LOCAL)
    assert found is not None
    assert found["mode"] == "local" and found["research_mode"] == "local"
    assert found["uses_ai"] is False and found["max_ai_usd"] == 0 and found["python_exploration"] is False
    assert found["initial_versions"] == 0 and found["ai_improvement_versions"] == 0
    assert found["finalist_versions"] == 5 and found["reserved_backtests"] == 0
    assert found["python_variants_first_opportunity"] == 0 and found["python_room_limited_by"] is None


def test_a_local_campaign_reports_no_ai_budget_even_when_the_limit_is_nonzero() -> None:
    found = campaigns.effective_allocation(_with({**LOCAL["generation"]}))
    assert found is not None and found["mode"] == "local" and found["max_ai_usd"] == 0


def test_hybrid_evolution_is_its_own_mode() -> None:
    found = campaigns.effective_allocation(_with({**LOCAL["generation"], "research_mode": "hybrid_evolution",
                                                  "model": "m"}, initial_generated=2))  # fmt: skip
    assert found is not None
    assert found["mode"] == "hybrid_evolution" and found["uses_ai"] is True and found["max_ai_usd"] == 5.0


def test_ai_and_python_hybrid_keep_their_earlier_modes() -> None:
    ai = campaigns.effective_allocation(_with({"model": "m", "templates": ["t"]}, initial_generated=3))
    assert ai is not None and ai["mode"] == "ai_only" and ai["research_mode"] == "ai"
    assert ai["uses_ai"] is True and ai["python_exploration"] is False
    hyb = campaigns.effective_allocation(_with({"model": "m", "templates": ["t"], "hybrid": True},
                                               initial_generated=3))  # fmt: skip
    assert hyb is not None and hyb["mode"] == "hybrid" and hyb["python_exploration"] is True


def test_legacy_records_without_research_mode_read_as_before() -> None:
    explicit = campaigns.effective_allocation(_with({"model": "m", "templates": ["t"], "research_mode": "ai"},
                                                    initial_generated=3))  # fmt: skip
    legacy = campaigns.effective_allocation(_with({"model": "m", "templates": ["t"]}, initial_generated=3))
    no_generation = campaigns.effective_allocation(_with(None, initial_generated=3))
    assert legacy == explicit and legacy is not None and legacy["mode"] == "ai_only"
    assert no_generation is not None and no_generation["mode"] == "ai_only"
    unknown = campaigns.effective_allocation(_with({"model": "m", "templates": ["t"], "research_mode": "x"},
                                                   initial_generated=3))  # fmt: skip
    assert unknown is not None and unknown["mode"] == "ai_only"


# ------------------------------------------------------------------------------ F25: the linked children read model
def test_linked_children_list_stage_and_cost_ceilings(monkeypatch: Any) -> None:
    from types import SimpleNamespace

    from maq_api.research import lifecycle_policy

    docs = {
        "rc-0001": {"name": "root", "status": "completed",
                    "events": [{"event": lifecycle_policy.EVENT, "step": "recovery", "created": "rc-0002"}]},
        "rc-0002": {"name": "Recovery of rc-0001: root", "status": "running", "recovery": {"of": "rc-0001"},
                    "limits": {"max_ai_usd": 0.0, "max_backtests": 12}},
        "rc-0003": {"name": "Continuation of rc-0001", "status": "draft", "continuation": {"of": "rc-0001"},
                    "limits": {"max_ai_usd": 5.0, "max_backtests": 60}},
        "rc-0004": {"name": "other", "status": "draft", "recovery": {"of": "rc-0009"}, "limits": {}},
    }
    monkeypatch.setattr(campaigns, "latest", lambda _s, k: (1, docs[k]))
    monkeypatch.setattr(lifecycle_policy.cv, "latest_rows",
                        lambda _s, _k: [SimpleNamespace(doc_key=k, content=v) for k, v in docs.items()])  # fmt: skip
    kids = lifecycle_policy.linked_children(None, "rc-0001")  # type: ignore[arg-type]
    assert [(k["key"], k["relation"], k["status"], k["automatic"], k["zero_ai"], k["max_backtests"])
            for k in kids] == [("rc-0002", "recovery", "running", True, True, 12),
                               ("rc-0003", "continuation", "draft", False, False, 60)]  # fmt: skip
    assert lifecycle_policy.linked_children(None, "rc-0004") == []  # type: ignore[arg-type]
