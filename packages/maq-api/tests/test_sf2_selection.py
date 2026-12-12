"""SF2-07 / SF2-09: screening fitness, NSGA-II selection and conservative trial accounting (pure, no I/O)."""

from __future__ import annotations

import math
import random
from typing import Any

import pytest

from maq_api.evolution import accounting, fitness, selection
from maq_api.evolution.accounting import Ledger

KEYS2 = ("a", "b")


def _metrics(**over: Any) -> dict[str, Any]:
    m: dict[str, Any] = {
        "trades": 120, "net": 900.0, "gross": 1400.0, "profit_factor": 1.4, "max_drawdown": 300.0,
        "expectancy_r": 0.12, "win_rate": 0.5, "long": {"trades": 60, "net": 500.0},
        "short": {"trades": 60, "net": 400.0},
        "quarters": {"2024Q1": 100.0, "2024Q2": 300.0, "2024Q3": -50.0, "2024Q4": 550.0},
        "top5_share": 0.4, "daily": {},
    }  # fmt: skip
    m.update(over)
    return m


def _entry(status: str = "ok", **over: Any) -> dict[str, Any]:
    return {"spec_sha256": "x", "status": status, "error": None,
            "scenarios": {"base": _metrics(net=1200.0), "combined_stress": _metrics(**over)}}  # fmt: skip


def _m(
    ident: str, a: float, b: float, *, niche: str = "n", feasible: bool = True
) -> dict[str, Any]:
    return {"id": ident, "niche": niche, "feasible": feasible, "objectives": {"a": a, "b": b}}


# ---------------------------------------------------------------------------------------------------- fitness


class TestFitness:
    def test_objectives_shape_and_values(self) -> None:
        out = fitness.objectives(_entry(), complexity=7, min_trades=40)
        assert out["format"] == fitness.FITNESS_FORMAT and out["feasible"] is True
        obj = out["objectives"]
        assert tuple(obj) == fitness.OBJECTIVE_KEYS
        assert obj["stress_net"] == 900.0 and obj["expectancy_r"] == 0.12
        assert obj["neg_drawdown"] == -300.0 and obj["stability"] == -50.0
        assert obj["parsimony"] == -7.0 and obj["regime_balance"] == 0.75
        assert obj["side_balance"] == pytest.approx(400.0 / 900.0)
        assert obj["concentration"] == -0.4
        assert (
            out["diagnostics"]["drift_dependent"] is False and out["diagnostics"]["missing"] == []
        )

    def test_negative_drawdown_sign_convention(self) -> None:
        assert fitness.objectives(_entry(max_drawdown=-250.0), complexity=1, min_trades=1)["objectives"][
            "neg_drawdown"] == -250.0  # fmt: skip

    def test_feasibility(self) -> None:
        assert (
            fitness.objectives(_entry(trades=39), complexity=1, min_trades=40)["feasible"] is False
        )
        assert fitness.objectives(_entry("error"), complexity=1, min_trades=40)["feasible"] is False

    @pytest.mark.parametrize("entry", [
        {}, {"status": "ok"}, {"status": "ok", "scenarios": None}, {"status": "ok", "scenarios": {"base": {}}},
        {"status": "ok", "scenarios": {"combined_stress": {"net": None, "quarters": {"2024Q1": "x"},
                                                           "long": None, "short": {"net": float("nan")}}}},
        "not a mapping",
    ])  # fmt: skip
    def test_never_raises_on_missing_metrics(self, entry: Any) -> None:
        out = fitness.objectives(entry, complexity=3, min_trades=10)
        assert out["feasible"] is False
        for key in fitness.OBJECTIVE_KEYS:
            value = out["objectives"][key]
            assert math.isfinite(value)
            if key != "parsimony":
                assert value == fitness.WORST
        assert set(out["diagnostics"]["missing"]) == set(fitness.OBJECTIVE_KEYS) - {"parsimony"}

    def test_null_quarter_is_flat_and_null_top5_is_worst(self) -> None:
        out = fitness.objectives(_entry(quarters={"2024Q1": None, "2024Q2": 10.0}, top5_share=None),
                                 complexity=1, min_trades=1)  # fmt: skip
        assert out["objectives"]["stability"] == 0.0 and out["objectives"]["regime_balance"] == 0.5
        assert out["objectives"]["concentration"] == fitness.WORST

    def test_one_sided_penalty_and_drift_flag(self) -> None:
        both = fitness.objectives(_entry(), complexity=1, min_trades=1)
        one = fitness.objectives(_entry(long={"trades": 60, "net": 900.0}, short={"trades": 0, "net": 0.0}),
                                 complexity=1, min_trades=1)  # fmt: skip
        losing = fitness.objectives(_entry(long={"trades": 60, "net": 1200.0}, short={"trades": 60, "net": -300.0}),
                                    complexity=1, min_trades=1)  # fmt: skip
        assert both["objectives"]["side_balance"] > one["objectives"]["side_balance"] == 0.0
        assert losing["objectives"]["side_balance"] < 0.0
        assert (
            one["diagnostics"]["drift_dependent"] is True
            and one["diagnostics"]["dominant_side"] == "long"
        )
        assert losing["diagnostics"]["drift_dependent"] is True
        assert both["diagnostics"]["drift_dependent"] is False
        # never excluded: a one-sided candidate stays feasible
        assert one["feasible"] is True

    def test_short_side_drift(self) -> None:
        out = fitness.objectives(_entry(long={"trades": 5, "net": 50.0}, short={"trades": 90, "net": 850.0}),
                                 complexity=1, min_trades=1)  # fmt: skip
        assert (
            out["diagnostics"]["dominant_side"] == "short"
            and out["diagnostics"]["drift_dependent"] is True
        )

    def test_bad_caller_arguments(self) -> None:
        with pytest.raises(ValueError):
            fitness.objectives(_entry(), complexity=-1, min_trades=1)
        with pytest.raises(ValueError):
            fitness.objectives(_entry(), complexity=1, min_trades=-1)

    def test_no_gate_vocabulary(self) -> None:
        text = repr(fitness.objectives(_entry(), complexity=1, min_trades=1)).lower()
        for word in ("g1", "g2", "g3", "g4", "g5", "pass", "fail", "verdict"):
            assert word not in text


# ---------------------------------------------------------------------------------------------------- selection


class TestSorting:
    def test_fronts_hand_case(self) -> None:
        pts = [{"a": 3, "b": 1}, {"a": 1, "b": 3}, {"a": 2, "b": 2}, {"a": 1, "b": 1}, {"a": 0, "b": 0},
               {"a": 2, "b": 2}]  # fmt: skip
        assert selection.non_dominated_sort(pts, KEYS2) == [[0, 1, 2, 5], [3], [4]]

    def test_domination(self) -> None:
        assert selection.dominates((2, 2), (1, 2)) and not selection.dominates((2, 2), (2, 2))
        assert not selection.dominates((3, 1), (1, 3))

    def test_missing_value_is_worst(self) -> None:
        assert selection.non_dominated_sort([{"a": 1}, {"a": 1, "b": -5.0}], KEYS2) == [[1], [0]]

    def test_crowding_boundaries_infinite(self) -> None:
        pts = [{"a": 0, "b": 4}, {"a": 1, "b": 3}, {"a": 2, "b": 2}, {"a": 4, "b": 0}]
        crowd = selection.crowding_distance(pts, [0, 1, 2, 3], KEYS2)
        assert crowd[0] == math.inf and crowd[3] == math.inf
        assert crowd[1] == pytest.approx(2 * (2 / 4)) and crowd[2] == pytest.approx(2 * (3 / 4))
        assert selection.crowding_distance(pts, [1, 2], KEYS2) == {1: math.inf, 2: math.inf}


class TestRankAndSurvivors:
    def test_infeasible_after_feasible(self) -> None:
        members = [_m("bad", 100, 100, feasible=False), _m("ok1", 1, 1), _m("ok2", 0, 0),
                   {"id": "nofeas", "objectives": {"a": 50, "b": 50}}]  # fmt: skip
        ranked = selection.rank(members, KEYS2)
        assert [m["id"] for m in ranked] == ["ok1", "ok2", "bad", "nofeas"]
        assert [m["front"] for m in ranked] == [0, 1, 2, 3]
        assert "front" not in members[0]  # input untouched

    def test_duplicate_or_missing_id_refused(self) -> None:
        with pytest.raises(ValueError):
            selection.rank([_m("x", 1, 1), _m("x", 2, 2)], KEYS2)
        with pytest.raises(ValueError):
            selection.rank([{"objectives": {"a": 1}}], KEYS2)

    def test_niche_cap_enforced(self) -> None:
        members = [_m(f"a{i}", 10 + i, 10 + i, niche="A") for i in range(10)]
        members += [_m(f"{n}{i}", i, -i, niche=n) for n in "BCDE" for i in range(2)]
        out = selection.select_survivors(members, 8, niche_cap=0.25, keys=KEYS2)
        niches = [m["niche"] for m in out]
        assert len(out) == 8 and niches.count("A") == 2  # ceil(0.25 * 8)
        assert all(niches.count(n) <= 2 for n in "ABCDE")
        assert {m["id"] for m in out if m["niche"] == "A"} == {"a9", "a8"}

    def test_niche_cap_filled_when_no_other_members(self) -> None:
        members = [_m(f"a{i}", i, i, niche="A") for i in range(6)] + [_m("b0", 0, 0, niche="B")]
        out = selection.select_survivors(members, 5, niche_cap=0.25, keys=KEYS2)
        assert len(out) == 5 and [m["niche"] for m in out].count("A") == 4
        assert {m["id"] for m in out} >= {"a5", "a4", "b0"}

    def test_niche_cap_never_promotes_infeasible(self) -> None:
        members = [_m(f"a{i}", i, i, niche="A") for i in range(4)] + [
            _m("z", 99, 99, niche="Z", feasible=False)
        ]
        out = selection.select_survivors(members, 4, niche_cap=0.25, keys=KEYS2)
        assert all(m["feasible"] for m in out)

    def test_determinism_under_shuffle(self) -> None:
        rng = random.Random(7)
        members = [_m(f"m{i:02d}", rng.choice([0, 1, 2, 3]), rng.choice([0, 1, 2, 3]), niche=rng.choice("ABC"),
                      feasible=rng.random() > 0.2) for i in range(40)]  # fmt: skip
        reference = [m["id"] for m in selection.select_survivors(members, 12, keys=KEYS2)]
        for seed in range(10):
            shuffled = list(members)
            random.Random(seed).shuffle(shuffled)
            assert [
                m["id"] for m in selection.select_survivors(shuffled, 12, keys=KEYS2)
            ] == reference

    def test_elitism_keeps_first_front(self) -> None:
        members = [_m("f1", 5, 0), _m("f2", 0, 5), _m("f3", 3, 3), _m("d1", 1, 1), _m("d2", 0, 0)]
        out = selection.select_survivors(members, 3, niche_cap=1.0, keys=KEYS2)
        assert {m["id"] for m in out} == {"f1", "f2", "f3"}

    def test_survivor_edge_sizes(self) -> None:
        members = [_m("a", 1, 1), _m("b", 2, 2)]
        assert selection.select_survivors(members, 0, keys=KEYS2) == []
        assert len(selection.select_survivors(members, 10, keys=KEYS2)) == 2
        with pytest.raises(ValueError):
            selection.select_survivors(members, 1, niche_cap=0.0, keys=KEYS2)

    def test_full_objective_vectors(self) -> None:
        good = fitness.objectives(_entry(), complexity=3, min_trades=40)
        bad = fitness.objectives(_entry(net=-100.0, expectancy_r=-0.1), complexity=9, min_trades=40)
        members = [{"id": "g", **good}, {"id": "b", **bad}]
        assert [m["id"] for m in selection.rank(members)] == ["g", "b"]


class TestTournamentAndFinalists:
    def test_tournament(self) -> None:
        ranked = selection.rank([_m("a", 3, 3), _m("b", 1, 1), _m("c", 0, 0)], KEYS2)
        rng = random.Random(1)
        winners = [selection.tournament(rng, ranked, k=3)["id"] for _ in range(50)]
        assert set(winners) <= {"a", "b", "c"} and winners.count("a") > winners.count("c")
        assert selection.tournament(random.Random(1), ranked, k=50)["id"] == "a"
        again = [
            selection.tournament(r, ranked)["id"] for r in [random.Random(1)] for _ in range(50)
        ]
        assert again == winners
        with pytest.raises(ValueError):
            selection.tournament(rng, [], k=3)

    def test_tournament_tie_breaks(self) -> None:
        ranked = [{"id": "b", "front": 0, "crowding": 1.0}, {"id": "a", "front": 0, "crowding": 1.0},
                  {"id": "c", "front": 0, "crowding": 2.0}]  # fmt: skip
        assert selection.tournament(random.Random(0), ranked, k=200)["id"] == "c"
        assert selection.tournament(random.Random(0), ranked[:2], k=200)["id"] == "a"

    def test_finalists_limit(self) -> None:
        members = [_m(f"m{i:02d}", i, 30 - i, niche=f"n{i % 6}") for i in range(30)]
        members += [_m("inf", 999, 999, feasible=False)]
        out = selection.finalists(members, keys=KEYS2)
        assert len(out) == 10 and all(m["feasible"] for m in out)
        assert max([m["niche"] for m in out].count(n) for n in {m["niche"] for m in out}) <= 3
        assert [m["front"] for m in out] == sorted(m["front"] for m in out)
        with pytest.raises(ValueError):
            selection.finalists(members, 11, keys=KEYS2)
        assert len(selection.finalists(members, 4, keys=KEYS2)) == 4
        assert selection.finalists([_m("x", 1, 1, feasible=False)], keys=KEYS2) == []


class TestStagnation:
    def _h(self, net: float, exp: float, size: int) -> dict[str, float]:
        return {"best_stress_net": net, "best_expectancy_r": exp, "front_size": size}

    def test_detection(self) -> None:
        improving = [self._h(1, 0.1, 2), self._h(2, 0.1, 2), self._h(2, 0.2, 2), self._h(2, 0.2, 3)]
        assert selection.stagnated(improving, 2) is False
        flat = [*improving, self._h(2, 0.2, 3), self._h(1.5, 0.15, 2)]
        assert selection.stagnated(flat, 2) is True
        assert selection.stagnated(flat, 3) is False
        assert selection.stagnated(flat[:2], 2) is False
        # a regression followed by a recovery to the old best is not an improvement
        assert (
            selection.stagnated([self._h(5, 1, 4), self._h(1, 0, 1), self._h(5, 1, 4)], 2) is True
        )

    def test_missing_values_and_bad_patience(self) -> None:
        assert selection.stagnated([{}, {}, {}], 2) is True
        with pytest.raises(ValueError):
            selection.stagnated([], 0)

    def test_generation_summary(self) -> None:
        ranked = selection.rank([{"id": "a", "feasible": True, "objectives": {"stress_net": 5, "expectancy_r": 0.1}},
                                 {"id": "b", "feasible": True, "objectives": {"stress_net": 1, "expectancy_r": 0.3}},
                                 {"id": "c", "feasible": False, "objectives": {"stress_net": 99}}])  # fmt: skip
        assert selection.generation_summary(ranked) == {"best_stress_net": 5.0, "best_expectancy_r": 0.3,
                                                        "front_size": 2}  # fmt: skip


# ---------------------------------------------------------------------------------------------------- accounting


class TestAccounting:
    def test_add_merge_sums(self) -> None:
        a = Ledger().add(generated=10, screened=6, screen_errors=1, duplicate=2, invalid=1)
        b = Ledger().add(generated=5, screened=4, mutations=3)
        merged = a.merge(b)
        assert merged.generated == 15 and merged.screened == 10 and merged.mutations == 3
        assert a.generated == 10  # immutable
        assert merged == b.merge(a)

    def test_add_validation(self) -> None:
        with pytest.raises(ValueError):
            Ledger().add(screened=-1)
        with pytest.raises(ValueError):
            Ledger().add(unknown=1)
        with pytest.raises(TypeError):
            Ledger().add(screened=True)
        with pytest.raises(ValueError):
            Ledger(screened=-2)

    def test_round_trip(self) -> None:
        ledger = Ledger().add(**{name: i + 1 for i, name in enumerate(accounting.COUNTERS)})
        doc = ledger.to_dict()
        assert (
            doc["format"] == "techi-sf2-trial-ledger/1"
            and tuple(doc["counters"]) == accounting.COUNTERS
        )
        assert Ledger.from_dict(doc) == ledger
        assert Ledger.from_dict({"format": accounting.LEDGER_FORMAT, "counters": {}}) == Ledger()
        for bad in ({"format": "x", "counters": {}}, {"format": accounting.LEDGER_FORMAT, "counters": {"z": 1}},
                    {"format": accounting.LEDGER_FORMAT, "counters": {"screened": -1}},
                    {"format": accounting.LEDGER_FORMAT}):  # fmt: skip
            with pytest.raises(ValueError):
                Ledger.from_dict(bad)

    def test_burden_definition(self) -> None:
        ledger = Ledger().add(screened=100, screen_errors=3, finalists=10, formally_evaluated=14,
                              parameter_variants=2, selection_evaluated=20, duplicate=40)  # fmt: skip
        assert accounting.selection_burden([ledger]) == 103 + 4
        # unscreened formal variants counted by the larger of the two records
        assert (
            accounting.selection_burden(
                [Ledger(parameter_variants=5, finalists=10, formally_evaluated=3)]
            )
            == 15
        )

    def test_burden_never_decreases_with_dedup(self) -> None:
        base = Ledger().add(generated=50, screened=40)
        assert accounting.selection_burden(
            [base.add(duplicate=30, invalid=5)]
        ) == accounting.selection_burden([base])
        assert accounting.selection_burden([base.add(screened=1)]) > accounting.selection_burden(
            [base]
        )

    def test_burden_never_decreases_with_splitting(self) -> None:
        rng = random.Random(3)
        for _ in range(200):
            parts = [
                Ledger(**{n: rng.randrange(0, 20) for n in accounting.COUNTERS}) for _ in range(3)
            ]
            whole = parts[0].merge(parts[1]).merge(parts[2])
            assert accounting.selection_burden(parts) >= accounting.selection_burden([whole])
            assert accounting.selection_burden([whole]) >= whole.screened + whole.screen_errors

    def test_dsr_trial_count_monotone(self) -> None:
        assert accounting.dsr_trial_count(270, 0) == 270
        assert accounting.dsr_trial_count(270, 150) == 420
        values = [accounting.dsr_trial_count(n, b) for n in range(0, 5) for b in range(0, 5)]
        assert all(v >= 0 for v in values)
        for n in range(5):
            for b in range(4):
                assert accounting.dsr_trial_count(n, b + 1) > accounting.dsr_trial_count(n, b)
                assert accounting.dsr_trial_count(n + 1, b) > accounting.dsr_trial_count(n, b)
                assert accounting.dsr_trial_count(n, b) >= max(n, b)
        with pytest.raises(ValueError):
            accounting.dsr_trial_count(-1, 5)
        with pytest.raises(TypeError):
            accounting.dsr_trial_count(1, 2.5)  # type: ignore[arg-type]
