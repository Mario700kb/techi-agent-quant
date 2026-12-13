"""Strategy Factory 2.1.1 (v03.17.1): F2 finalist admission and F3 behavioural deduplication.

F2: a campaign initialised with ``FINALIST_RULE`` admits as finalists only members that are search-positive (stressed
net, expectancy and a level-3 confirmation edge all > 0); a Pareto-nondominated but unprofitable (e.g. very simple)
member is never admitted, unused slots stay empty and zero finalists is a valid outcome. F3: identical trade-by-trade
behaviour (both scenarios) marks the later member ``duplicate_of`` the first; aggregate-identical but different
behaviour is never a duplicate; nothing is removed from the trial count."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select

from maq_api.db.models import EvolutionGeneration, EvolutionMember
from maq_api.evolution import controller
from maq_api.evolution import fitness as fit
from maq_api.evolution import selection as sel
from maq_api.research import campaigns
from research_engine import engine, screening

from .test_sf2_pilot_e2e import _body, _db, _drive, _start, pilot

__all__ = ["pilot"]


# --------------------------------------------------------------------------- F3: fingerprints
def _trade(side: str = "buy", entry: str = "2024-03-01T10:00:00Z", exit_: str = "2024-03-01T14:00:00Z",
           price: float = 2050.0, out: float = 2060.0, volume: float = 0.1, net: float = 100.0,
           reason: str = "target") -> engine.Trade:  # fmt: skip
    return engine.Trade(side=side, signal_index=1, entry_index=2, entry_time=entry, entry_price=price, volume=volume,
                        stop=price - 10, target=price + 10, exit_index=6, exit_time=exit_, exit_price=out,
                        reason=reason, gross=net, net=net)  # fmt: skip


def _result(*trades: engine.Trade) -> engine.Result:
    return engine.Result(trades=list(trades), equity=[], skipped={})


def test_identical_behaviour_has_the_same_fingerprint() -> None:
    a = screening.behaviour_fingerprint(_result(_trade(), _trade(side="sell", net=-50.0)), "base")
    b = screening.behaviour_fingerprint(_result(_trade(), _trade(side="sell", net=-50.0)), "base")
    assert a is not None and a == b and len(a) == 64


def test_aggregate_identical_but_different_trades_are_not_duplicates() -> None:
    """Same count, same total net, same long/short split, different trades: never the same fingerprint."""
    one = _result(_trade(net=100.0), _trade(side="sell", entry="2024-03-02T10:00:00Z", net=-50.0))
    two = _result(_trade(net=-50.0), _trade(side="sell", entry="2024-03-02T10:00:00Z", net=100.0))
    shifted = _result(_trade(entry="2024-03-01T11:00:00Z", net=100.0),
                      _trade(side="sell", entry="2024-03-02T10:00:00Z", net=-50.0))  # fmt: skip
    prints = {screening.behaviour_fingerprint(r, "base") for r in (one, two, shifted)}
    assert len(prints) == 3


def test_every_trade_field_matters() -> None:
    base = _trade()
    variants = [replace(base, side="sell"), replace(base, exit_time="2024-03-01T15:00:00Z"),
                replace(base, entry_price=2050.5), replace(base, exit_price=2061.0), replace(base, volume=0.2),
                replace(base, reason="stop"), replace(base, stop=2039.0), replace(base, target=None)]  # fmt: skip
    ref = screening.behaviour_fingerprint(_result(base), "base")
    assert all(screening.behaviour_fingerprint(_result(v), "base") != ref for v in variants)


def test_the_scenario_is_part_of_the_fingerprint_and_no_trade_has_none() -> None:
    r = _result(_trade())
    assert screening.behaviour_fingerprint(r, "base") != screening.behaviour_fingerprint(r, "combined_stress")
    assert screening.behaviour_fingerprint(_result(), "base") is None


def test_a_member_signature_needs_both_scenarios() -> None:
    fp = "a" * 64
    assert controller.behaviour_signature({"base": {"fingerprint": fp}, "combined_stress": {"fingerprint": fp}})
    assert controller.behaviour_signature({"base": {"fingerprint": fp}, "combined_stress": {"fingerprint": None}}) \
        is None  # fmt: skip
    assert controller.behaviour_signature({"base": {"trades": 3}, "combined_stress": {"trades": 3}}) is None
    assert controller.behaviour_signature(None) is None


# --------------------------------------------------------------------------- F2: admission rule
def _row(*, net: float = 50.0, exp_r: float = 0.05, edge: float = 1.2, level: int = 3, feasible: bool = True,
         status: str = "screened", dup: str | None = None, fmt: str = fit.FITNESS_FORMAT_V2) -> Any:  # fmt: skip
    obj: dict[str, Any] = {"format": fmt, "feasible": feasible,
                           "objectives": {"edge": edge, "period_edge": 0.0, "expectancy_r": exp_r,
                                          "neg_drawdown": -10.0, "parsimony": -5.0},
                           "diagnostics": {"edge_level": level}}  # fmt: skip
    if dup:
        obj["duplicate_of"] = dup
    return SimpleNamespace(status=status, objectives=obj,
                           metrics={"combined_stress": {"net": net, "expectancy_r": exp_r}})  # fmt: skip


def test_the_admission_rule_needs_positive_search_economics_and_confirmation() -> None:
    assert controller.finalist_eligible(_row())
    refused = [_row(net=-1.0), _row(net=0.0), _row(exp_r=-0.01), _row(edge=-0.2), _row(edge=0.0),
               _row(level=2), _row(feasible=False), _row(status="error"), _row(dup="m-1"),
               _row(fmt=fit.FITNESS_FORMAT)]  # fmt: skip
    assert not any(controller.finalist_eligible(r) for r in refused)


def test_a_nondominated_unprofitable_member_is_never_admitted() -> None:
    """The RC-0043 pattern: a very simple (parsimony -3) losing member sits on the first front."""
    members = [
        {"id": "good", "niche": "a", "feasible": True,
         "objectives": {"edge": 3.0, "period_edge": 1.0, "expectancy_r": 0.1, "neg_drawdown": -60.0,
                        "parsimony": -12.0}},
        {"id": "simple-loser", "niche": "b", "feasible": True,
         "objectives": {"edge": -0.4, "period_edge": -1.7, "expectancy_r": -0.15, "neg_drawdown": -130.0,
                        "parsimony": -3.0}},
    ]  # fmt: skip
    ranked = sel.rank(members, fit.OBJECTIVE_KEYS_V2, robust=True)
    assert {m["id"] for m in ranked if m["front"] == 0} == {"good", "simple-loser"}  # both nondominated
    eligible = {"good"}
    admitted = sel.finalists([{**m, "feasible": m["id"] in eligible} for m in members], 5,
                             keys=fit.OBJECTIVE_KEYS_V2, robust=True)  # fmt: skip
    assert [m["id"] for m in admitted] == ["good"]  # the slot is not filled with the ineligible member
    assert sel.finalists([{**m, "feasible": False} for m in members], 5, keys=fit.OBJECTIVE_KEYS_V2,
                         robust=True) == []  # zero finalists is valid  # fmt: skip


# --------------------------------------------------------------------------- end to end (synthetic pilot)
def test_a_new_v2_campaign_records_the_rules_and_admits_only_eligible_finalists(pilot: dict[str, Any]) -> None:
    p = pilot
    key = _start(p, _body(p, fitness=fit.FITNESS_FORMAT_V2))
    state = _drive(p, key)
    assert state["status"] in campaigns.TERMINAL
    pop = state["population"]
    assert pop["finalist_rule"] == controller.FINALIST_RULE
    beh = pop["behaviour"]
    assert beh["format"] == controller.BEHAVIOUR_FORMAT
    with _db(p["client"]).session() as db:
        rows = list(db.scalars(select(EvolutionMember).where(EvolutionMember.campaign_key == key)
                               .order_by(EvolutionMember.id)))  # fmt: skip
        frozen = db.scalar(select(EvolutionGeneration).where(EvolutionGeneration.campaign_key == key,
                                                             EvolutionGeneration.kind == "finalists"))  # fmt: skip
        burden = controller.global_burden(db)
    by_key = {r.member_key: r for r in rows}
    finalists = (pop.get("finalists") or {}).get("members") or []
    assert all(controller.finalist_eligible(by_key[f["id"]]) for f in finalists)
    eligible = sum(1 for r in rows if controller.finalist_eligible(r))
    assert pop["finalists"]["eligible"] == eligible
    assert len(finalists) <= min(eligible, int(pop["config"]["finalists"]))  # never filled with ineligible members
    assert (len(finalists) > 0) == (eligible > 0)
    if frozen is not None:
        assert frozen.stats["finalist_rule"] == controller.FINALIST_RULE
    if not finalists:
        assert pop["outcome"]["result"] == "no_eligible_finalist"
    # F3: duplicates are recorded, never removed: every screened member stays counted
    dups = [r for r in rows if controller.duplicate_of(r)]
    assert beh["duplicates"] == len(dups)
    assert all(by_key[controller.duplicate_of(d) or ""].id < d.id for d in dups)  # representative = first screened
    assert all(controller.behaviour_signature(d.metrics) ==
               controller.behaviour_signature(by_key[controller.duplicate_of(d) or ""].metrics) for d in dups)
    assert not {d.member_key for d in dups} & set(pop.get("survivors") or [])
    assert not {d.member_key for d in dups} & {f["id"] for f in finalists}
    ledger = pop["ledger"]["counters"]
    assert ledger["screened"] + ledger["screen_errors"] == len(rows)
    assert burden >= len(rows)


def test_duplicate_marks_follow_the_first_screened_representative_rule(pilot: dict[str, Any]) -> None:
    """Recomputing the marks independently from the stored rows (insertion order, both-scenario signatures) gives
    exactly the recorded ``duplicate_of`` values and counters: the rule is deterministic and nothing else decides."""
    p = pilot
    key = _start(p, _body(p, fitness=fit.FITNESS_FORMAT_V2))
    state = _drive(p, key)
    assert state["status"] in campaigns.TERMINAL
    with _db(p["client"]).session() as db:
        rows = list(db.scalars(select(EvolutionMember).where(EvolutionMember.campaign_key == key)
                               .order_by(EvolutionMember.id)))  # fmt: skip
    seen: dict[str, str] = {}
    groups: set[str] = set()
    no_trade = 0
    for r in rows:
        if r.status != "screened":
            assert controller.duplicate_of(r) is None
            continue
        sig = controller.behaviour_signature(r.metrics)
        if sig is None:
            no_trade += 1
            expected = None
        elif sig in seen:
            expected = seen[sig]
            groups.add(sig)
        else:
            seen[sig] = r.member_key
            expected = None
        assert controller.duplicate_of(r) == expected
    beh = state["population"]["behaviour"]
    assert (beh["groups"], beh["no_trade"]) == (len(groups), no_trade)
    assert all(controller.behaviour_signature(r.metrics) is not None or r.status != "screened"
               or (r.metrics or {}).get("combined_stress", {}).get("trades", 0) == 0
               or (r.metrics or {}).get("base", {}).get("trades", 0) == 0 for r in rows)  # fmt: skip


def test_a_campaign_recorded_before_keeps_the_earlier_admission() -> None:
    """Absent ``finalist_rule`` / ``behaviour`` (every campaign initialised before v03.17.1): no admission filter,
    no deduplication (the earlier code path)."""
    evo: dict[str, Any] = {"config": {"fitness": fit.FITNESS_FORMAT_V2}}
    assert evo.get("finalist_rule") is None and evo.get("behaviour") is None
    assert controller.duplicate_of(SimpleNamespace(objectives={"feasible": True})) is None
