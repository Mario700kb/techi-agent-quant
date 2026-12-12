"""Strategy Factory 2.1 local end-to-end pilot (synthetic development data; no AI): a Local campaign with fitness
``techi-sf2-fitness/2`` runs its whole lifecycle in process: progressive screening jobs with the campaign's frozen seed
bank, /2 objectives on every member, the robust NSGA-II selection, frozen finalists, ONE selection look with the
confirmation bank and rule /2, registration and the EXISTING formal evaluation (G1-G5 unchanged)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from maq_api.db.models import EvolutionMember, ResearchJob
from maq_api.evolution import controller
from maq_api.evolution import fitness as fit
from maq_api.research import campaigns

from .test_sf2_pilot_e2e import _body, _db, _drive, _start, pilot

__all__ = ["pilot"]


def test_a_v2_local_campaign_runs_the_whole_lifecycle(pilot: dict[str, Any]) -> None:
    p = pilot
    key = _start(p, _body(p, fitness=fit.FITNESS_FORMAT_V2))
    state = _drive(p, key)
    assert state["status"] in campaigns.TERMINAL, state["status"]
    assert not state.get("ai")
    pop = state["population"]
    assert pop["config"]["fitness"] == fit.FITNESS_FORMAT_V2
    assert pop["selection_rule"] == controller.SELECTION_RULE_V2
    bank = pop["edge"]["bank"]
    tele = pop["edge"]["telemetry"]
    assert tele["jobs"] >= 2 and tele["benchmark_simulations"] > 0
    with _db(p["client"]).session() as db:
        screens = list(db.scalars(select(ResearchJob).where(ResearchJob.kind == "screen")))
        members = list(
            db.scalars(select(EvolutionMember).where(EvolutionMember.campaign_key == key))
        )
    mine = [j for j in screens if (j.spec.get("fitness") or {}).get("bank") == bank]
    assert mine and all(j.spec["fitness"]["engine"] == fit.EDGE_ENGINE for j in mine)
    assert all(
        j.spec["window"]["end"] <= "2025-01-01T00:00:00Z"
        for j in mine
        if j.spec["purpose"] == "search"
    )
    screened = [m for m in members if m.status == "screened"]
    assert screened and all(
        (m.objectives or {}).get("format") == fit.FITNESS_FORMAT_V2 for m in screened
    )
    assert all(
        set((m.objectives or {})["objectives"]) == set(fit.OBJECTIVE_KEYS_V2) for m in screened
    )
    for entry in pop["history"]:
        assert {"best_edge", "front_share", "front_niches"} <= set(entry)
    if pop.get("selection"):
        for look in pop["selection"]["looks"]:
            if "edge" in look:
                assert look["edge"]["level"] in (1, 3)
    # the trial ledger counts hypotheses only: random-strategy simulations never enter it
    ledger = pop["ledger"]["counters"]
    assert ledger["screened"] + ledger["screen_errors"] == len(members)
    assert "benchmark_simulations" not in ledger


def test_search_window_learning_reads_only_earlier_v2_search_members(pilot: dict[str, Any]) -> None:
    p = pilot
    first = _start(p, _body(p, fitness=fit.FITNESS_FORMAT_V2))
    _drive(p, first)
    legacy = _start(
        p, _body(p)
    )  # a /1 campaign of the same template: never a search-window learning source
    _drive(p, legacy)
    second = _start(p, _body(p, fitness=fit.FITNESS_FORMAT_V2, learning=controller.SEARCH_LEARNING))
    state = _drive(p, second)
    learning = state["population"]["learning"]
    assert (
        learning["format"] == controller.SEARCH_LEARNING_FORMAT and learning["status"] == "applied"
    )
    assert learning["campaigns"] == [first]
    assert all(0.25 <= w <= 1.0 for w in learning["family_weights"].values())
    signals = learning["signals"]
    assert sum(s["members"] for s in signals.values()) > 0
    assert {"benchmark_underperformance", "insufficient_sample", "weak_period_stability",
            "directional_concentration", "cost_sensitivity"} <= set(next(iter(signals.values())))  # fmt: skip
    assert "2024-01-15" in learning["provenance"] and "no selection look" in learning["provenance"]


def test_search_window_learning_needs_fitness_v2(pilot: dict[str, Any]) -> None:
    import pytest

    with pytest.raises(controller.EvolutionRefused):
        controller.validate_config({"research_mode": "local", "templates": ["t" * 64],
                                    "evolution": {"learning": controller.SEARCH_LEARNING}})  # fmt: skip


def test_a_v2_local_campaign_runs_the_deterministic_director(pilot: dict[str, Any]) -> None:
    """Research 010 configuration shape: local mode, fitness /2, the deterministic director (no AI round)."""
    p = pilot
    key = _start(p, _body(p, fitness=fit.FITNESS_FORMAT_V2, generations=4, director={"every": 1, "ai_rounds": 0}))
    state = _drive(p, key)
    assert state["status"] in campaigns.TERMINAL and not state.get("ai")
    rounds = state["population"]["director"]["rounds"]
    assert rounds and all("diagnosis" in r for r in rounds)
