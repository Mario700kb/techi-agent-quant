"""Research method 3 (OD-70): plan, looks, verdicts. Invented values only. It stays switched off."""

from __future__ import annotations

import importlib.util
import json
import math
import random
import statistics
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.research import confirmatory, knowledge, method3
from maq_api.research.method3 import parse, problems, select, shares
from maq_api.services import research_hypotheses as hyp

ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = ROOT / "docs/evidence/research-method-3"
TODAY = date(2027, 1, 2)


def _noise(n: int, mean: float, seed: int = 1, sd: float = 1.0, far: float = 1.9) -> list[float]:
    """Exactly this mean and spread, no session beyond ``far`` spreads."""
    rng = random.Random(seed)
    x = [max(-1.5, min(1.5, rng.gauss(0, 1))) for _ in range(n)]
    m, s = statistics.fmean(x), statistics.stdev(x)
    x = [(v - m) / s for v in x]
    assert max(map(abs, x)) < far
    return [v * sd + mean for v in x]


EXPLORED = _noise(1444, 0.3)
BODY: dict[str, Any] = {"method": method3.METHOD, "family": "new-idea", "claim": 2, "rules_sha256": "a" * 64, "code_sha256": "b" * 64, "costs_sha256": "c" * 64,
                        "unit": "R", "useful_effect": 0.03, "design_effect": 0.2, "explored": {"start": "2016-01-01", "end": "2021-12-01", "sessions": 1444},
                        "explored_mean": 0.3, "session_sd": 1.0, "worst_session": 2.0, "best_session": 3.0, "variants_tried": 10, "looks": [126, 252, 378, 504],
                        "first_new_day": "2027-01-04"}  # fmt: skip
HISTORY = {"start": "2014-01-01", "end": "2015-01-01", "sessions": 120, "released_by": "OD-99"}
PLAN = parse(BODY)
DAYS = [date(2027, 1, 4) + timedelta(days=d) for d in range(900)]


def _judge(
    x: list[float], stressed: list[float] | None = None, plan: method3.Plan = PLAN, **kw: Any
) -> dict[str, Any]:
    return method3.judge(
        plan, DAYS[: len(x)], x, x if stressed is None else stressed, _trades(x), **kw
    )


def _trades(x: list[float]) -> list[int]:
    return [int(v != 0) for v in x]


def _variant(x: list[float], **kw: Any) -> dict[str, Any]:
    return {"values": x, "trades": _trades(x), "best_session": 2.0} | kw


def test_it_is_off_and_its_text_is_frozen() -> None:
    assert method3.ACTIVATED is False
    assert (
        method3.PROTOCOL_SHA256
        == "c1522fa38720898f9e268c8197ff77e147e9d6775d6b31a7b13ba1ca613b49c4"
    )
    assert (
        method3.PROTOCOL_SHA256 in (ROOT / "docs/phase-3/SF_RESEARCH_METHODOLOGY_V3.md").read_text()
    )
    assert _judge([])["binding"] is False
    readers = [
        p.name
        for p in (ROOT / "packages/maq-api/src").rglob("*.py")
        if "method3" in p.read_text() and p.name != "method3.py"
    ]
    assert readers == ["research_hypotheses.py"]


@pytest.mark.parametrize("looks", range(1, 7))
def test_the_looks_share_one_level(looks: int) -> None:
    got = shares(looks)
    assert len(got) == looks and math.isclose(sum(got), 1) and list(got) == sorted(got)


def test_all_claims_together_stay_below_five_percent() -> None:
    assert sum(confirmatory.alpha_for_family(k) for k in range(1, 20000)) < 0.05


def test_the_verdicts() -> None:
    assert _judge(_noise(504, 0.3))["verdict"] == "GO"
    assert _judge(_noise(504, -0.25))["verdict"] == "NO_GO"
    found = _judge(_noise(504, 0.03))
    assert found["verdict"] == "INCONCLUSIVE" and len(found["looks"]) == 4
    part = _judge(_noise(504, 0.03)[:200])
    assert part["verdict"] == "OPEN" and part["next_look"] == 252 and len(part["looks"]) == 1


def test_no_data_is_never_a_no_go() -> None:
    assert _judge([])["verdict"] == "NOT_MEASURED"
    assert _judge([], blocked="no licence")["verdict"] == "BLOCKED"
    assert _judge(_noise(504, -1), void="wrong costs")["verdict"] == "VOID"
    with pytest.raises(ValueError, match="blocked"):
        _judge(_noise(504, -1), blocked="no licence")  # a result is not hidden behind a licence


@pytest.mark.parametrize("active", [0, 1, 99])
def test_too_few_sessions_with_a_result_say_nothing(active: int) -> None:
    for sign in (1, -1):
        x = [0.0] * 504
        for i in range(active):
            x[i * 5] = sign * 1.0
        found = _judge(x)
        assert found["verdict"] == "INCONCLUSIVE" and "fewer than 100" in found["reason"]
        assert method3.explore(0.03, {"a": _variant(x)})["verdict"] == (
            "INCONCLUSIVE" if active else "NOT_MEASURED"
        )
        assert select([_variant(x) | {"id": "a", "parameters": 1, "stressed": x}], 0.0001) is None


def test_significance_alone_is_not_enough() -> None:
    """A sure but useless effect, and one that higher costs remove, are no GO."""
    assert _judge(_noise(504, 0.01, sd=0.05))["verdict"] == "NO_GO"
    good = _noise(504, 0.3)
    assert _judge(good, [v - 0.4 for v in good])["verdict"] == "INCONCLUSIVE"


def test_a_loss_beyond_the_limit_ends_the_chance_of_a_go() -> None:
    x = _noise(504, 0.4)
    assert _judge(x)["verdict"] == "GO"
    x[3] = -2.1
    assert _judge(x)["verdict"] == "INCONCLUSIVE"


def test_a_no_go_needs_a_limit_on_the_gains() -> None:
    """A rare large win that has not come yet leaves no trace (plan 4)."""
    x = _noise(504, -0.25)
    assert _judge(x)["verdict"] == "NO_GO"
    for best in (None, 3.1):
        plan = parse(BODY | {"best_session": best})
        assert (
            _judge(x, plan=plan)["verdict"] == "INCONCLUSIVE"
            and not method3.describe(plan)["no_go_possible"]
        )
    x[3] = 3.05
    assert _judge(x)["verdict"] == "INCONCLUSIVE"


def test_sessions_count_by_their_closed_trades() -> None:
    x = _noise(504, -0.25)
    with pytest.raises(ValueError, match="trades"):
        method3.judge(PLAN, DAYS[:504], x, x, [0] * 504)  # results without a trade
    with pytest.raises(ValueError, match="trades"):
        method3.judge(PLAN, DAYS[:504], x, x, [1] * 503)
    flat = [0.0] * 504  # trades that ended at zero are results
    assert (
        method3.judge(PLAN, DAYS[:504], flat, flat, [1] * 504)["looks"][0]["with_a_closed_trade"]
        == 126
    )


def test_the_first_verdict_stands() -> None:
    found = _judge(_noise(126, 0.9) + _noise(378, -0.9, seed=2))
    assert found["verdict"] == "GO" and [v["sessions"] for v in found["looks"]] == [126]


def test_days_between_the_looks_are_not_evaluated() -> None:
    found = _judge(_noise(126, 0.0) + [5.0] * 100)
    assert found["verdict"] == "OPEN" and len(found["looks"]) == 1


@pytest.mark.parametrize(
    ("values", "stressed"),
    [([1.0], []), ([math.nan], [1.0]), ([1.0], [math.inf]), ([1e200], [1.0])],
)
def test_bad_values_are_refused(values: list[float], stressed: list[float]) -> None:
    with pytest.raises(ValueError):
        _judge(values, stressed)


def test_the_days_are_those_of_the_plan() -> None:
    x = _noise(130, 0.1)
    for days in (DAYS[1:131][::-1], [DAYS[0]] * 130, [date(2026, 12, 31), *DAYS[:129]]):
        with pytest.raises(ValueError, match="days"):
            method3.judge(PLAN, days, x, x, _trades(x))
    plan = parse(BODY | {"history": HISTORY})
    past = [date(2014, 1, 1) + timedelta(days=d) for d in range(120)]
    assert method3.judge(plan, past + DAYS[:10], x, x, _trades(x))["verdict"] in ("OPEN", "NO_GO")
    with pytest.raises(ValueError, match="history"):
        method3.judge(plan, past[:119] + DAYS[:11], x, x, _trades(x))


@pytest.mark.parametrize(
    ("change", "word"),
    [({"looks": [252, 126]}, "looks"), ({"looks": [50]}, "looks"), ({"looks": [100, 200, 300, 400, 500, 600, 700]}, "looks"), ({"useful_effect": 0.0}, "useful_effect"),
     ({"claim": True}, "claim"), ({"extra": 1}, "extra"), ({"useful_effect": math.nan}, "useful_effect"), ({"rules_sha256": "x"}, "rules"),
     ({"first_new_day": "2021-01-01"}, "explored period"), ({"history": HISTORY | {"end": "2013-01-01"}}, "history"),
     ({"history": HISTORY | {"sessions": 200}}, "first one"), ({"history": HISTORY | {"end": "2014-01-03"}}, "weekdays"),
     ({"history": HISTORY | {"released_by": "me"}}, "released_by"), ({"history": HISTORY | {"start": "2016-01-01", "end": "2017-01-01"}}, "explored")],
)  # fmt: skip
def test_a_bad_plan_is_refused(change: dict[str, Any], word: str) -> None:
    with pytest.raises(ValueError, match=word):
        parse(BODY | change)


def _why(change: dict[str, Any] | None = None, **kw: Any) -> str:
    given = {"explored": EXPLORED, "claims_before": 1, "today": TODAY} | kw
    return " | ".join(
        problems(parse(BODY | (change or {})), **({"trades": _trades(given["explored"])} | given))
    )


def test_a_sound_plan_may_start() -> None:
    assert _why() == ""
    assert PLAN.sha256() != parse(BODY | {"rules_sha256": "d" * 64}).sha256()


def test_a_new_name_gives_no_larger_level() -> None:
    assert "claim: the next number" in _why({"family": "another-name", "claim": 1})
    assert "claim: the next number" in _why(claims_before=7)
    assert confirmatory.alpha_for_family(8) < confirmatory.alpha_for_family(2)


def test_what_stops_a_study() -> None:
    assert "power" in _why({"design_effect": 0.08}) and "sessions" in _why({"design_effect": 0.08})
    assert "luck" in _why({"variants_tried": 100_000})
    assert "smaller than the useful" in _why({"useful_effect": 0.25})
    assert "at most 2 spreads" in _why({"worst_session": 2.5})
    assert "lost more" in _why({"worst_session": 1.0})
    assert "gained more" in _why({"best_session": 1.0})
    assert "no sessions" in _why(explored=[])
    assert "not those of the values" in _why(
        {"session_sd": 0.95}
    ) and "not those of the values" in _why(explored=EXPLORED[1:])
    assert "after the plan is frozen" in _why(today=date(2027, 1, 4))
    rare = [v if i % 10 == 0 else 0.0 for i, v in enumerate(EXPLORED)]
    assert "explored pace" in _why(explored=rare)
    assert "ended tick-burst" in _why(closed=["tick-burst"])
    assert "ended tick-burst" in _why(
        {"new_information": "a new source of data"}, closed=["tick-burst"]
    )
    assert (
        _why(
            {"new_information": "a new source of data", "reopened_by": "OD-99"},
            closed=["tick-burst"],
        )
        == ""
    )


def test_spent_and_protected_days_are_refused() -> None:
    past = {"history": HISTORY}
    assert _why(past) == ""
    assert "spent" in _why(past, spent=[(date(2014, 12, 31), date(2017, 1, 1))])
    assert _why(past, spent=[(date(2015, 1, 1), date(2017, 1, 1))]) == ""
    assert "protected" in _why({"history": HISTORY | {"start": "2026-02-02", "end": "2026-08-11"}})
    assert _why({"history": HISTORY | {"start": "2026-02-02", "end": "2026-08-10"}}) == ""


def test_the_sessions_needed_reach_the_power() -> None:
    for claim, looks in ((1, 1), (2, 4), (9, 6)):
        n = method3.sessions_needed(0.1, 1.0, claim, looks)
        assert (
            method3.power(0.1, 1.0, n, claim, looks)
            >= 0.8
            > method3.power(0.1, 1.0, int(n * 0.97), claim, looks)
        )


def test_the_power_is_that_of_the_simulation() -> None:
    """Rates of a GO in docs/evidence/research-method-3/RESULTS.json; the formula may be at most three points too high."""
    found = json.loads((ROOT / "docs/evidence/research-method-3/RESULTS.json").read_text())[
        "scenarios"
    ]
    for name, ratio in (("4_sharpe_1.0", 1.0), ("5_sharpe_1.5", 1.5), ("6_sharpe_2.0", 2.0)):
        for route, sessions, looks in (("P", 504, 4), ("HP", 894, 5)):
            assert (
                -0.01
                < method3.power(ratio / math.sqrt(252), 1.0, sessions, 2, looks)
                - found[name][route]["GO"]
                < 0.03
            )


def _evidence(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, EVIDENCE / f"{name}.py")
    assert spec and spec.loader
    found = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(found)
    return found


WORDS = {1: "GO", -1: "NO_GO", 0: "INCONCLUSIVE"}


def test_it_is_the_rule_of_plan_1_inside_the_limits() -> None:
    np = pytest.importorskip("numpy")
    sim = _evidence("sim_v3")
    paths = [_noise(504, mean, seed) for seed in range(8) for mean in (-0.2, 0.0, 0.1, 0.2)]
    got, _ = sim.method3(np.array(paths), 2, tuple(PLAN.looks), useful=0.03 * sim.ROOT, stress=0.0)
    assert [WORDS[int(v)] for v in got] == [_judge(x)["verdict"] for x in paths] and set(got) == {
        1,
        0,
        -1,
    }


@pytest.mark.parametrize("kind", ["daily", "sparse", "three"])
def test_it_is_the_complete_rule_of_plan_4(kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The strategies as they were drawn, nothing clipped: few sessions with a trade, slipped stops, both limits."""
    np = pytest.importorskip("numpy")
    monkeypatch.syspath_prepend(str(EVIDENCE))
    sim = _evidence("plan4")
    seen = set()
    for ratio in (-2.0, 0.0, 3.0):
        p = sim.win(kind, ratio)
        sd = sim.moments(kind, p)[1]
        x, on = sim.draw(np.random.default_rng(5), kind, p, 12, 504)
        plan = parse(
            BODY
            | {
                "useful_effect": sim.U * sd,
                "session_sd": sd,
                "worst_session": 1.5,
                "best_session": 3 * sd,
            }
        )
        for row, traded in zip(x, on, strict=True):
            go, no = sim.rule(row[None], traded[None], tuple(plan.looks), np.array([[sd]]), 1.5)
            want = WORDS[int(go) - int(no)]
            values = [float(v) for v in row]
            got = method3.judge(
                plan,
                DAYS[:504],
                values,
                [v - sim.ST * sd for v in values],
                [int(t) for t in traded],
            )
            assert got["verdict"] == want
            seen.add(want)
    assert seen == set(WORDS.values())


def test_the_complete_rule_kept_its_promises() -> None:
    found = json.loads((EVIDENCE / "RESULTS_4.json").read_text())
    for kind in ("daily", "sparse", "three"):
        none, some = found["part_A"][f"{kind}_0"], found["part_A"][f"{kind}_0.5"]
        for route in ("P", "HP"):
            assert (
                none[route]["GO"]["rate"] <= confirmatory.alpha_for_family(2)
                and some[route]["NO_GO"]["rate"] <= 0.05
            )
    passed = [float(c) for c, cells in found["part_B"].items() if cells["ok"]]
    assert max(passed) == method3.MAX_GAIN and all(
        v["ok"] for c, v in found["part_B"].items() if float(c) <= method3.MAX_GAIN
    )
    assert (
        max(v for k, v in found["confirmation_B_3"]["all"].items() if "active" in k)
        <= found["confirmation_B_3"]["all"]["limit"]
    )


def test_a_search_is_never_a_go() -> None:
    good, bad = _noise(1000, 0.5), _noise(1000, -0.3)
    assert method3.explore(0.03, {"a": _variant(good), "b": _variant(bad)}) == {
        "method": method3.METHOD,
        "verdict": "INCONCLUSIVE",
        "not_excluded": ["a"],
    }
    assert method3.explore(0.03, {"a": _variant(bad), "b": _variant(bad)})["verdict"] == "NO_GO"
    assert (
        method3.explore(0.03, {"a": _variant(bad), "b": _variant(bad, best_session=None)})[
            "verdict"
        ]
        == "INCONCLUSIVE"
    )
    assert method3.explore(0.03, {})["verdict"] == "NOT_MEASURED"


def test_the_plan_says_what_it_cannot_show() -> None:
    got = method3.describe(PLAN)
    assert (
        got["plan_sha256"] == PLAN.sha256()
        and got["power_at_design_effect"] >= 0.8 > 0.1 > got["power_at_useful_effect"]
    )
    assert got["sessions_for_the_useful_effect"] > 504 and got[
        "level_of_the_claim"
    ] == confirmatory.alpha_for_family(2)


def test_one_candidate_is_selected() -> None:
    a, b = _noise(200, 0.2), _noise(200, 0.4)
    rows = [
        {"id": "a", "parameters": 3, "values": a, "trades": _trades(a), "stressed": a},
        {"id": "b", "parameters": 3, "values": b, "trades": _trades(b), "stressed": b},
    ]
    assert select(rows, 0.03) == "b"
    assert select([rows[0], rows[1] | {"stressed": [v - 1 for v in b]}], 0.03) == "a"
    assert select([rows[1], rows[1] | {"id": "c", "parameters": 1}], 0.03) == "c"
    assert select(rows, 5.0) is None


def test_paper_only_takes_away() -> None:
    good, bad = _noise(60, 0.2), _noise(60, -0.1)
    assert method3.paper_check(PLAN, good, closed_trades=99, weeks=20)["keeps_go"] is None
    assert method3.paper_check(PLAN, good, closed_trades=100, weeks=7.9)["keeps_go"] is None
    assert method3.paper_check(PLAN, good, closed_trades=100, weeks=8)["keeps_go"] is True
    assert method3.paper_check(PLAN, bad, closed_trades=100, weeks=8)["keeps_go"] is False


def test_the_verdicts_have_a_word_in_the_register() -> None:
    assert set(method3.REGISTER_STATUS.values()) <= set(knowledge.STATUSES)


def test_a_hypothesis_cannot_use_it_yet(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(Exception, match="not active"):
        hyp._study({"criteria": "x", "plan": BODY})
    monkeypatch.setattr(method3, "ACTIVATED", True)
    hyp._study({"criteria": "x", "plan": BODY})
    with pytest.raises(Exception, match=r"study\.plan: looks"):
        hyp._study({"criteria": "x", "plan": BODY | {"looks": [1]}})
