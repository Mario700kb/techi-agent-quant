"""The run page explains the fusion quorum (operator decision 2026-11-18)."""

from __future__ import annotations

from types import SimpleNamespace

from maq_api.explain import fusion_explanation


def _fusion(**details: object) -> SimpleNamespace:
    return SimpleNamespace(action="HOLD", agreement_ratio=0.25, directional_score=-0.25,
                           regime_ok=True, regime="volatile", details=details)  # fmt: skip


def test_quorum_not_met_and_abstaining_agents_are_explained() -> None:
    outputs = [SimpleNamespace(action="SELL"), SimpleNamespace(action=None),
               SimpleNamespace(action=None)]  # fmt: skip
    quorum = {"ok": False, "min_agreeing_agents": 2, "normalized_by": "configured_models",
              "configured_weight": 1.0}  # fmt: skip
    lines = fusion_explanation(_fusion(quorum=quorum), outputs, simulated=False)
    text = " ".join(lines)
    assert "count as abstaining" in text
    assert "Quorum not met: a BUY or SELL needs at least 2 agents voting for it" in text


def test_older_runs_without_a_quorum_record_say_nothing_about_it() -> None:
    lines = fusion_explanation(_fusion(), [SimpleNamespace(action="HOLD")], simulated=False)
    assert not any("Quorum" in line or "abstaining" in line for line in lines)
