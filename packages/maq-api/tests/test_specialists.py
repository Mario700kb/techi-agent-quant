"""Agents by function: recorded agreement, the view of each function, the simulation. Synthetic."""

from __future__ import annotations

from pathlib import Path

import pytest

from maq_api.intelligence import specialists as sp


def test_agreement_separates_copies_from_agents_that_only_share_hold() -> None:
    runs = [{"a": x, "b": x, "c": "HOLD", "d": None} for x in ["BUY", "SELL", "HOLD", "HOLD"] * 10]
    out = sp.agreement(runs)
    pair = {tuple(p["agents"]): p for p in out["pairs"]}
    assert pair[("a", "b")]["kappa"] == 1.0 and pair[("a", "b")]["direction_correlation"] == 1.0
    assert pair[("a", "c")]["agree"] == 0.5 and pair[("a", "c")]["kappa"] == 0.0  # HOLD together by chance is no agreement
    assert pair[("a", "c")]["direction_correlation"] is None and pair[("a", "d")]["kappa"] is None
    assert out["agents"]["a"] == {"asked": 40, "valid": 40, "calls": 20, "call_share": 0.5}
    assert out["agents"]["d"]["call_share"] is None
    assert out["two_or_more_on_one_side"]["runs"] == 20 and out["two_or_more_on_one_side"]["would_be_lost_without"]["a"] == 20
    assert sp.agreement([{"a": "BUY", "b": "BUY", "c": "SELL", "d": "SELL"}])["two_or_more_on_one_side"]["runs"] == 0
    three = sp.agreement([{"a": "BUY", "b": "BUY", "c": "BUY"}])["two_or_more_on_one_side"]
    assert three["with"]["a"] == 1 and three["would_be_lost_without"]["a"] == 0


def test_a_function_gets_its_part_and_no_other() -> None:
    snapshot = {"quote": {"bid": 1}, "rates": [1], "levels": {}, "recent_m5": [2], "account": {"positions": []}, "entry_rules": {"x": 1},
                "market_context": {"schema": "s", "as_of": "t", "trend": 1, "sessions": 2, "dollar": 3, "silver": 4, "events": 5}}  # fmt: skip
    structure, cross = sp.view_for("structure", snapshot), sp.view_for("cross_market", snapshot)
    assert structure["rates"] == [1] and set(structure["market_context"]) == {"schema", "as_of", "trend", "sessions"}
    assert "rates" not in cross and {"dollar", "silver"} <= set(cross["market_context"])
    assert all("account" not in v and v["entry_rules"] == {"x": 1} for v in (structure, cross))
    assert "market_context" not in sp.view_for("structure", {"quote": 1})
    for name in ("events", "costs"):
        with pytest.raises(ValueError, match="decided by code"):
            sp.view_for(name, snapshot)


def test_the_simulation_compares_at_the_same_number_of_decisions_and_can_go_both_ways() -> None:
    same = sp.simulate(0.1, 0.0, cases=6_000)
    assert all(abs(p["share"] - sp.CALL_SHARE) < 0.025 for p in same.values())
    # equal analysts that read everything as well as a specialist reads his part: five of them are better than two specialists
    assert same["five_equal"]["net_atr"] > same["two_functions"]["net_atr"]
    # reading everything at once costs them much, and the errors are common: the functions win
    hard = sp.simulate(0.7, 1.0, cases=6_000)
    assert hard["five_by_function"]["net_atr"] > hard["five_equal"]["net_atr"] + 2 * hard["five_equal"]["standard_error"]
    # no information, no result: only the cost is left
    none = sp.simulate(0.1, 0.0, {"structure": 0.0, "cross_market": 0.0}, cases=3_000)
    assert all(p["net_atr"] == pytest.approx(-sp.COST, abs=1e-9) for p in none.values())


def test_it_is_offline() -> None:
    root = Path(sp.__file__).parents[1]
    users = [p.name for p in root.rglob("*.py") if p.name != "specialists.py" and "specialists" in p.read_text() and "import specialists" in p.read_text()]
    assert set(users) <= {"cli.py"}
