"""SF2.1 (Research 009 / RC-0042): the version allocation of evolution campaigns.

RC-0042 (hybrid_evolution; limits max_generated 10, initial_generated 8, max_iterations 2, max_variants_per_round 1;
evolution finalists 5) generated its 8 initial AI versions, then the evolution's selection registered 3 finalists
without any capacity check: 11 of 10 versions, stop ``version_limit``, 0 of the 2 "guaranteed" improvement rounds.

These tests pin the fix: the finalists have explicit capacity (``allocation`` ``finalists``), a configuration that
cannot hold them is refused at creation (and by the wizard's validation), the registration guards
(``remaining_capacity`` / ``finalist_capacity``) never exceed ``max_generated`` nor consume the improvement reserve,
AI research reports exactly the earlier allocation, and campaigns recorded before the change are never re-interpreted.
"""

from __future__ import annotations

import copy
from typing import Any, ClassVar

import pytest

from maq_api.evolution import controller
from maq_api.research import campaigns
from maq_api.services import campaign_wizard
from maq_api.services import config_versions as cv

from .test_sf2_pilot_e2e import _body, _db, _drive, _start, pilot

__all__ = ["pilot"]

#: the recorded RC-0042 configuration (tasks/strategy-factory-v2/logs/rc0042_summary.json: limits, generation)
RC0042_LIMITS: dict[str, Any] = {"max_ai_usd": 5, "max_backtests": 40, "max_generated": 10, "max_iterations": 2,
                                 "initial_generated": 8, "max_duration_hours": 72, "max_variants_per_round": 1}  # fmt: skip
RC0042_GENERATION: dict[str, Any] = {
    "model": "claude-fable-5-2", "style": "intraday", "effort": None, "generator": "techi-generator/8",
    "research_mode": "hybrid_evolution", "templates": ["638d3b80" * 8],
    "objective": "Explore XAUUSD H1 intraday strategies using session ranges, EMA alignment, ADX and ATR indicators.",
    "evolution": {"patience": 4, "finalists": 5, "max_hours": 2, "min_trades": 40, "population": 40, "generations": 10,
                  "max_evaluations": 400}}  # fmt: skip
#: the allocation RC-0042 recorded in its outcome
RC0042_RECORDED_ALLOCATION = {"total": 10, "rounds": 2, "initial": 8, "per_round": 1, "rounds_possible": 2,
                              "rounds_guaranteed": 2, "reserved_for_improvement": 2}  # fmt: skip
SELECTED = ("53a4b7d1", "9e73212f", "af77fe72")  # the 3 finalists RC-0042's selection look selected


def _doc(limits: dict[str, Any], generation: dict[str, Any] | None, *, initial: int, marker: bool,
         status: str = "running", phase: str = "selection") -> dict[str, Any]:  # fmt: skip
    """A recorded campaign document after its initial generation (``initial`` AI versions, no parent)."""
    doc: dict[str, Any] = {"status": status, "mode": "generate", "limits": dict(limits),
                           "generation": copy.deepcopy(generation), "strategies": [], "iterations": [],
                           "generated": [{"version": f"ai-{i}", "parent": None} for i in range(initial)],
                           "allocation_policy": campaigns.ALLOCATION_POLICY}  # fmt: skip
    if generation and generation.get("research_mode") in controller.EVOLUTION_MODES:
        doc["population"] = {"phase": phase}
    if marker:
        doc["version_allocation"] = campaigns.VERSION_ALLOCATION
    return doc


def _register_finalists(
    doc: dict[str, Any], selected: tuple[str, ...]
) -> tuple[list[str], list[dict[str, Any]]]:
    """The registration loop of ``controller._finish_selection`` with the SF2.1 capacity check (re-read before every
    finalist, a refusal recorded as a look entry, never dropped)."""
    looks: list[dict[str, Any]] = []
    registered: list[str] = []
    for f in selected:
        if campaigns.finalist_capacity(doc) < 1:
            looks.append({"id": f, "version_id": f, "capacity_refused": True})
            continue
        doc["generated"].append(
            {"version": f"evo-{f}", "parent": None, "origin": controller.ORIGIN}
        )
        registered.append(f"evo-{f}")
    return registered, looks


def _improve(doc: dict[str, Any], rounds: int, per_round: int) -> int:
    """Improvement rounds registering through ``remaining_capacity`` (the tick's request size)."""
    made = 0
    doc["population"] = {"phase": "complete"}
    for r in range(rounds):
        for n in range(min(campaigns.remaining_capacity(doc, "improvement"), per_round)):
            doc["generated"].append({"version": f"imp-{r}-{n}", "parent": "ai-0"})
            made += 1
    return made


# ---------------------------------------------------------------------------- RC-0042 exactly
class TestRc0042:
    def test_the_recorded_document_reads_exactly_as_recorded(self) -> None:
        doc = _doc(RC0042_LIMITS, RC0042_GENERATION, initial=8, marker=False, status="completed")
        assert (
            campaigns.version_allocation(doc) == RC0042_RECORDED_ALLOCATION
        )  # never re-interpreted
        assert campaigns.allocation(RC0042_LIMITS, "generate") == RC0042_RECORDED_ALLOCATION

    @pytest.mark.parametrize("marker", [False, True], ids=["recorded_before", "version_allocation"])
    def test_three_selected_finalists_never_exceed_ten_nor_take_the_reserve(
        self, marker: bool
    ) -> None:
        doc = _doc(RC0042_LIMITS, RC0042_GENERATION, initial=8, marker=marker)
        assert campaigns.finalist_capacity(doc) == 0
        registered, looks = _register_finalists(doc, SELECTED)
        assert registered == [] and len(doc["generated"]) == 8 <= 10
        assert looks == [
            {"id": f, "version_id": f, "capacity_refused": True} for f in SELECTED
        ]  # explicit, all 3
        assert campaigns.remaining_capacity(doc, "improvement") == 2  # the reserve is intact
        assert (
            _improve(doc, rounds=2, per_round=1) == 2 and len(doc["generated"]) == 10
        )  # both rounds have room
        assert campaigns.remaining_capacity(doc, "improvement") == 0
        assert campaigns.finalist_capacity(doc) == 0

    def test_the_configuration_reports_no_room_for_finalists(self) -> None:
        a = campaigns.allocation(RC0042_LIMITS, "generate", RC0042_GENERATION)
        assert a["initial"] + a["finalists"] + a["reserved_for_improvement"] <= a["total"]
        assert (a["finalists"], a["finalists_requested"], a["reserved_for_improvement"]) == (
            0,
            5,
            2,
        )
        problem = campaigns.finalist_capacity_problem(RC0042_LIMITS, "generate", RC0042_GENERATION)
        assert (
            problem is not None
            and "5 finalist(s) do not fit" in problem
            and "at least 15" in problem
        )

    def test_without_a_check_the_defect_is_reproduced(self) -> None:
        """The pre-fix registration (no capacity check) gives exactly RC-0042's 11 of 10."""
        doc = _doc(RC0042_LIMITS, RC0042_GENERATION, initial=8, marker=False)
        doc["generated"] += [
            {"version": f"evo-{f}", "origin": controller.ORIGIN, "parent": None} for f in SELECTED
        ]
        stop = len(doc["generated"]) >= int(doc["limits"]["max_generated"])
        assert stop and len(doc["generated"]) == 11


# ---------------------------------------------------------------------------- the finalist-aware allocation
class TestAllocation:
    FITTING: ClassVar[dict[str, Any]] = {
        **RC0042_LIMITS,
        "initial_generated": 3,
    }  # 3 initial + 5 finalists + 2 x 1 improvement = 10

    def test_hybrid_evolution_reserves_explicit_finalist_capacity(self) -> None:
        a = campaigns.allocation(self.FITTING, "generate", RC0042_GENERATION)
        assert a == {"total": 10, "initial": 3, "reserved_for_improvement": 2, "rounds": 2, "per_round": 1,
                     "rounds_guaranteed": 2, "rounds_possible": 2, "finalists": 5, "finalists_requested": 5,
                     "unallocated": 0}  # fmt: skip
        assert (
            campaigns.finalist_capacity_problem(self.FITTING, "generate", RC0042_GENERATION) is None
        )

    def test_an_absent_initial_generated_leaves_the_finalists_and_rounds_their_capacity(
        self,
    ) -> None:
        limits = {k: v for k, v in RC0042_LIMITS.items() if k != "initial_generated"}
        a = campaigns.allocation(limits, "generate", RC0042_GENERATION)
        assert (a["initial"], a["finalists"], a["reserved_for_improvement"]) == (3, 5, 2)

    def test_local_research_has_no_initial_ai_versions_and_no_improvement_reserve(self) -> None:
        gen = {**RC0042_GENERATION, "research_mode": "local"}
        a = campaigns.allocation(
            {**RC0042_LIMITS, "max_iterations": 0, "initial_generated": 10}, "generate", gen
        )
        assert (a["initial"], a["finalists"], a["reserved_for_improvement"], a["unallocated"]) == (
            0,
            5,
            0,
            5,
        )
        assert a["rounds_guaranteed"] == a["rounds_possible"] == 0
        small = {**RC0042_LIMITS, "max_generated": 3, "initial_generated": 3, "max_iterations": 0}
        assert "do not fit" in str(campaigns.finalist_capacity_problem(small, "generate", gen))

    def test_ai_research_reports_exactly_the_earlier_allocation(self) -> None:
        gen = {
            k: v for k, v in RC0042_GENERATION.items() if k not in ("research_mode", "evolution")
        }
        assert campaigns.allocation(RC0042_LIMITS, "generate", gen) == RC0042_RECORDED_ALLOCATION
        assert campaigns.finalist_capacity_problem(RC0042_LIMITS, "generate", gen) is None

    def test_rounds_guaranteed_is_reserved_capacity_not_execution(self) -> None:
        """The key is kept (historical outcomes stay readable); it counts the rounds the reserve covers. Whether a round
        runs is the stop rules' answer (an eligible parent among them), reported as ``improvement_rounds``."""
        doc = _doc(
            self.FITTING,
            RC0042_GENERATION,
            initial=3,
            marker=True,
            status="completed",
            phase="complete",
        )
        assert campaigns.version_allocation(doc)["rounds_guaranteed"] == 2
        assert campaigns.generation_summary(doc)["improvement_rounds"] == 0
        assert "never a promise" in str(campaigns.allocation.__doc__)


# ---------------------------------------------------------------------------- registration guards per origin
class TestRemainingCapacity:
    def test_new_policy_finalists_stay_within_their_slot_and_the_total(self) -> None:
        doc = _doc(TestAllocation.FITTING, RC0042_GENERATION, initial=3, marker=True)
        assert campaigns.finalist_capacity(doc) == 5
        while_owed = campaigns.remaining_capacity(doc, "improvement")
        assert while_owed == 2  # the evolution has not finished: its 5 finalist versions are owed
        registered, looks = _register_finalists(
            doc, tuple(f"f{i}" for i in range(7))
        )  # more than the slot
        assert len(registered) == 5 and [x["capacity_refused"] for x in looks] == [True, True]
        assert _improve(doc, rounds=2, per_round=1) == 2 and len(doc["generated"]) == 10
        for origin in campaigns.CAPACITY_ORIGINS:
            assert campaigns.remaining_capacity(doc, origin) == 0

    def test_ai_research_never_registers_beyond_the_initial_allocation_or_the_total(self) -> None:
        gen = {
            k: v for k, v in RC0042_GENERATION.items() if k not in ("research_mode", "evolution")
        }
        doc = _doc(RC0042_LIMITS, gen, initial=8, marker=True)
        assert campaigns.remaining_capacity(doc, "initial") == 0
        assert campaigns.remaining_capacity(doc, "finalist") == 0  # AI research has no finalists
        assert campaigns.remaining_capacity(doc, "improvement") == 2
        assert _improve(doc, rounds=3, per_round=1) == 2 and len(doc["generated"]) == 10

    def test_python_variants_never_take_owed_finalist_versions(self) -> None:
        gen = {**RC0042_GENERATION, "hybrid": True}
        doc = _doc(TestAllocation.FITTING, gen, initial=3, marker=True)
        assert campaigns.remaining_capacity(doc, "variant") == 2
        doc["population"] = {"phase": "complete"}
        assert campaigns.remaining_capacity(doc, "variant") == 7

    def test_local_research_recorded_before_is_bounded_by_the_hard_limit(self) -> None:
        gen = {**RC0042_GENERATION, "research_mode": "local", "evolution": {"finalists": 3}}
        doc = _doc({**RC0042_LIMITS, "max_generated": 2, "max_iterations": 0, "initial_generated": 2}, gen,
                   initial=0, marker=False)  # fmt: skip
        registered, looks = _register_finalists(doc, ("a", "b", "c"))
        assert (
            len(registered) == 2
            and len(doc["generated"]) == 2
            and looks[0]["capacity_refused"] is True
        )

    def test_an_unknown_origin_is_refused(self) -> None:
        with pytest.raises(ValueError, match="origin"):
            campaigns.remaining_capacity(_doc(RC0042_LIMITS, None, initial=0, marker=True), "other")


# ---------------------------------------------------------------------------- the wizard computes the same numbers
class TestWizard:
    def test_capacity_and_checks_report_the_finalists(self) -> None:
        fields = {"mode": "generate", "limits": RC0042_LIMITS, "generation": RC0042_GENERATION}
        cap = campaign_wizard.capacity(fields)
        assert (
            cap == campaigns.allocation(RC0042_LIMITS, "generate", RC0042_GENERATION)
            and cap["finalists"] == 0
        )

    @pytest.mark.parametrize("mode", ["hybrid_evolution", "local"])
    @pytest.mark.parametrize("size", [1, 5, 10, 20])
    def test_auto_allocation_holds_the_finalists(self, mode: str, size: int) -> None:
        gen = {**RC0042_GENERATION, "research_mode": mode}
        rounds = 0 if mode == "local" else 2
        out = campaign_wizard.auto_allocation(size, rounds, hybrid=False, generation=gen)
        limits = {**RC0042_LIMITS, **out["limits"]}
        assert out["valid"] is True and out["finalists"] == 5, out
        assert campaigns.finalist_capacity_problem(limits, "generate", gen) is None
        assert campaigns.round_capacity_problem(limits, "generate") is None


# ---------------------------------------------------------------------------- create / validate (and history)
def test_create_and_validate_refuse_the_rc0042_configuration(pilot: dict[str, Any]) -> None:
    p = pilot
    body = _body(p, "hybrid_evolution", finalists=5)
    body["limits"] = {**body["limits"], "max_generated": 10, "initial_generated": 8, "max_iterations": 2,
                      "max_variants_per_round": 1}  # fmt: skip
    with _db(p["client"]).session() as db:
        with pytest.raises(cv.VersionError) as refused:
            campaigns.create(db, p["actor"], body)
        db.rollback()
        assert (
            refused.value.field == "limits" and "5 finalist(s) do not fit" in refused.value.message
        )
        out = campaign_wizard.validate(db, p["actor"], body, suggest=False)
        db.rollback()
    assert out["valid"] is False and "5 finalist(s) do not fit" in out["problems"][0]["message"]
    assert out["capacity"]["finalists"] == 0 and out["capacity"]["reserved_for_improvement"] == 2
    suggested = out["suggestions"]["allocation"]
    assert suggested["valid"] is True and suggested["limits"]["initial_generated"] == 3


def test_a_new_campaign_records_the_marker_and_a_fitting_one_is_created(
    pilot: dict[str, Any],
) -> None:
    p = pilot
    body = _body(p, "hybrid_evolution", finalists=5)
    body["limits"] = {**body["limits"], "max_generated": 10, "initial_generated": 3, "max_iterations": 2,
                      "max_variants_per_round": 1}  # fmt: skip
    with _db(p["client"]).session() as db:
        key = str(campaigns.create(db, p["actor"], body)["key"])
        content = campaigns.latest(db, key)[1]
        db.rollback()
    assert content["version_allocation"] == campaigns.VERSION_ALLOCATION
    a = campaigns.version_allocation(content)
    assert (a["initial"], a["finalists"], a["reserved_for_improvement"]) == (3, 5, 2)


def test_a_recorded_document_without_the_marker_stays_valid_and_an_unknown_marker_is_refused(
    pilot: dict[str, Any],
) -> None:
    p = pilot
    with _db(p["client"]).session() as db:
        key = str(campaigns.create(db, p["actor"], _body(p))["key"])
        _version, content = campaigns.latest(db, key)
        legacy = {
            k: v for k, v in content.items() if k != "version_allocation"
        }  # a campaign recorded before
        assert campaigns._validate(dict(legacy), db) is not None
        with pytest.raises(cv.VersionError, match="version_allocation"):
            campaigns._validate({**legacy, "version_allocation": "techi-version-allocation/9"}, db)
        db.rollback()


def test_the_evolution_never_registers_finalists_beyond_the_allocation(
    pilot: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End to end (local research, selection forced open as in the SF2 pilot): a campaign whose 3 requested finalists
    do not fit its 1 version (created without the create-time check, as a campaign recorded before the change) registers
    at most 1; every other selected finalist is recorded as ``capacity_refused`` in the selection looks."""
    p = pilot
    monkeypatch.setattr(
        controller, "selection_passes", lambda entry, floor: entry.get("status") == "ok"
    )
    monkeypatch.setattr(
        campaigns, "finalist_capacity_problem", lambda *a: None
    )  # recorded before the change
    body = _body(p, generations=2, max_evaluations=24)
    body["limits"] = {**body["limits"], "max_generated": 1}
    key = _start(p, body)
    state = _drive(p, key)
    pop = state["population"]
    assert pop["phase"] == "complete" and pop["selection"]["selected"] >= 2, pop.get("selection")
    assert len(state["generated"]) <= 1
    refused = [x for x in pop["selection"]["looks"] if x.get("capacity_refused")]
    assert len(refused) == pop["selection"]["selected"] - len(pop["selection"]["registered"]) >= 1
