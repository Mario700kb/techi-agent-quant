"""Strategy Factory 2.2 (v03.18.0): structured mechanism controls, canonical classification, operator policy,
simultaneous-signal semantics, flat crowding, structural archive, learning cohorts and the London / New York session
ranges (audit F02, F04, F05, F06, F07, F13, F14, F19, F20). Synthetic data only."""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select

from maq_api.db.models import EvolutionMember
from maq_api.evolution import classify, controller, grammar, selection
from maq_api.evolution import fitness as fit
from maq_api.factory import candidates as cands
from maq_api.factory import indicators_ext
from maq_api.research import campaigns, native_interpreter

from .test_sf2_pilot_e2e import _body, _db, _drive, _start, pilot

__all__ = ["pilot"]
SF22 = controller.RESEARCH_SCHEMA_V22


def _gen(**evolution: Any) -> dict[str, Any]:
    return {"research_mode": "local", "templates": ["t" * 64], "evolution": evolution}


# --------------------------------------------------------------------------- configuration (F07)
def test_sf22_configuration_is_versioned_and_validated() -> None:
    cfg = controller.validate_config(_gen(fitness=fit.FITNESS_FORMAT_V2, research_schema=SF22))
    assert cfg is not None and cfg["research_schema"] == SF22
    assert cfg["mechanisms"] == {"families": list(controller.MECHANISM_FAMILIES), "preferences": {},
                                 "direction": "any", "session_ranges": True}  # fmt: skip
    cfg = controller.validate_config(_gen(fitness=fit.FITNESS_FORMAT_V2, research_schema=SF22,
                                          mechanisms={"families": ["pullback", "trend_following"],
                                                      "preferences": {"pullback": 2.0}, "direction": "long_only"}))
    assert cfg is not None and cfg["mechanisms"]["families"] == ["trend_following", "pullback"]
    bad = [
        {"research_schema": SF22},  # fitness /2 required
        {"fitness": fit.FITNESS_FORMAT_V2, "research_schema": "techi-sf22-research/9"},
        {"fitness": fit.FITNESS_FORMAT_V2, "mechanisms": {"families": ["breakout"]}},  # mechanisms need the schema
        {"fitness": fit.FITNESS_FORMAT_V2, "research_schema": SF22, "mechanisms": {"families": []}},
        {"fitness": fit.FITNESS_FORMAT_V2, "research_schema": SF22, "mechanisms": {"families": ["scalp"]}},
        {"fitness": fit.FITNESS_FORMAT_V2, "research_schema": SF22,
             "mechanisms": {"families": ["breakout"], "preferences": {"pullback": 2.0}}},
        {"fitness": fit.FITNESS_FORMAT_V2, "research_schema": SF22, "mechanisms": {"direction": "sideways"}},
        {"fitness": fit.FITNESS_FORMAT_V2, "research_schema": SF22, "learning": True},  # not window-clean
        {"fitness": fit.FITNESS_FORMAT_V2, "research_schema": SF22, "mutation_rate": 0.0, "crossover_rate": 0.0,
             "immigrants": 0.0},
    ]  # fmt: skip
    for evolution in bad:
        with pytest.raises(controller.EvolutionRefused):
            controller.validate_config(_gen(**evolution))
    # an earlier configuration is unchanged (no SF2.2 keys)
    legacy = controller.validate_config(_gen(fitness=fit.FITNESS_FORMAT_V2))
    assert legacy is not None and "research_schema" not in legacy and "mechanisms" not in legacy


# --------------------------------------------------------------------------- classification (F04 / F05)
def _cand(buy: list[dict[str, Any]], sell: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    entries = [{"side": "buy", "all": buy}] + ([{"side": "sell", "all": sell}] if sell is not None else [])
    return {"entries": entries, "exits": {"stop_loss_atr": 1.5, "take_profit_atr": 2.0}}


def _c(op: str, left: str, right: Any) -> dict[str, Any]:
    return {"op": op, "left": left, "right": right}


@pytest.fixture(scope="module")
def g() -> Any:
    tpl = {"timeframe": "H1", "instrument": "XAUUSD", "indicators": {}}
    try:
        return grammar.build_grammar(tpl, {"stop_loss_atr": [0.5, 5], "take_profit_atr": [0.5, 10],
                                           "max_bars": [1, 12]}, session_ranges=True)  # fmt: skip
    except Exception:  # pragma: no cover - a template-dependent catalog
        pytest.skip("grammar needs a full template")


@pytest.mark.parametrize("conds,family,trigger", [
    ([_c("cross_above", "rsi14", 55.0)], "momentum", "rsi_momentum"),
    ([_c("cross_above", "rsi14", 30.0)], "mean_reversion", "rsi_reversion"),
    ([_c("cross_above", "ema20", "ema50")], "trend_following", "ma_cross"),
    ([_c("cross_above", "plus_di14", "minus_di14")], "trend_following", "di_cross"),
    ([_c("cross_above", "close", "hh20")], "breakout", "channel_breakout"),  # never ma_cross (audit F05)
    ([_c("gt", "close", "london_high")], "breakout", "session_breakout"),
    ([_c("gt", "close", "bb20_upper")], "momentum", "band_break"),
    ([_c("lt", "close", "bb20_lower")], "mean_reversion", "band_fade"),
    ([_c("lt", "low", "ema20"), _c("gt", "ema20", "ema50")], "pullback", "pullback"),
    ([_c("gt", "close", "hh20"), {"op": "lt", "left": "atr14", "right": {"factor": 0.8, "of": "atr14_sma50"}}],
     "volatility_filtered", "channel_breakout"),
    ([_c("gt", "close", "open"), {"op": "gt", "left": "atr14", "right": {"factor": 1.2, "of": "atr14_sma50"}}],
     "volatility_filtered", "candle"),
])  # fmt: skip
def test_classification_reads_the_rules(g: Any, conds: list[dict[str, Any]], family: str, trigger: str) -> None:
    cls = classify.classify(_cand(conds), g)
    assert cls["primary"] == family and trigger in cls["triggers"], cls


def test_a_sell_side_is_read_mirrored_and_a_pullback_needs_its_trend(g: Any) -> None:
    cls = classify.classify(_cand([_c("cross_above", "close", "hh20")], [_c("cross_below", "close", "ll20")]), g)
    assert cls["primary"] == "breakout" and not cls["ambiguous"] and cls["sides"] == ["buy", "sell"]
    bare = classify.classify(_cand([_c("lt", "low", "ema20")]), g)  # no trend stack: not a pullback mechanism
    assert bare["primary"] == classify.UNCLASSIFIED
    assert controller.structure_problem(bare, {"families": list(controller.MECHANISM_FAMILIES)}) == \
        "no_recognised_entry_trigger"  # fmt: skip


def test_identical_sides_are_refused_and_constraints_apply(g: Any) -> None:
    same = [_c("cross_above", "close", "hh20")]
    cls = classify.classify(_cand(same, copy.deepcopy(same)), g)
    assert cls["identical_sides"]
    assert controller.structure_problem(cls, {}) == "identical_buy_sell_rules"
    trend = classify.classify(_cand([_c("cross_above", "ema20", "ema50")]), g)
    assert controller.structure_problem(trend, {"families": ["breakout"]}) == "family_outside_selection"
    assert controller.structure_problem(trend, {"families": ["trend_following"], "direction": "short_only"}) == \
        "direction_policy"  # fmt: skip
    assert controller.structure_problem(trend, {"families": ["trend_following"], "direction": "long_only"}) is None


def test_mechanism_signature_v2_classifies_operands_before_the_cross_fallback() -> None:
    base = {"indicators": {}, "exits": {"take_profit_atr": 2.0}}
    rsi = dict(base, entries=[{"side": "buy", "all": [_c("cross_above", "rsi14", 30)]}])
    chan = dict(base, entries=[{"side": "buy", "all": [_c("cross_above", "close", "hh20")]}])
    assert cands.mechanism_signature(rsi)["core"] == ["ma_cross"]  # v1: the recorded (historical) key, unchanged
    assert cands.mechanism_signature(rsi, 2)["core"] == ["oscillator"]
    assert cands.mechanism_signature(chan, 2)["core"] == ["breakout_level"]


# --------------------------------------------------------------------------- crowding (F20)
def test_a_flat_objective_never_decides_crowding() -> None:
    pts = [{"objectives": {"edge": 1.0, "x": float(i)}} for i in range(5)]
    legacy = selection.crowding_distance(pts, range(5), ["edge"], robust=True)
    assert legacy[0] == legacy[4] == float("inf")  # the audit reproduction (id order decided)
    assert set(selection.crowding_distance(pts, range(5), ["edge"], robust=2).values()) == {0.0}
    perm = list(reversed(range(5)))
    a = selection.crowding_distance(pts, range(5), ["edge", "x"], robust=2)
    b = selection.crowding_distance(pts, perm, ["edge", "x"], robust=2)
    assert a == b  # the flat axis has no effect, whatever the order


# --------------------------------------------------------------------------- session ranges (F14)
def _hours(start: datetime, n: int) -> list[datetime]:
    return [start + timedelta(hours=i) for i in range(n)]


@pytest.mark.parametrize("name,day", [("london_high", datetime(2024, 3, 29, tzinfo=UTC)),
                                      ("london_high", datetime(2024, 4, 2, tzinfo=UTC)),
                                      ("ny_high", datetime(2024, 3, 8, tzinfo=UTC)),
                                      ("ny_high", datetime(2024, 3, 12, tzinfo=UTC))])  # fmt: skip
def test_session_ranges_are_frozen_completed_windows_across_dst(name: str, day: datetime) -> None:
    d = grammar.SESSION_RANGES_V22[name]
    times = _hours(day, 48)
    high = [100.0 + (i % 24) for i in range(48)]
    low = [h - 1 for h in high]
    hi, _ = indicators_ext.session_extremes(times, high, low, d["clock"], d["start"], d["end"], "utc", 60)
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Europe/London" if d["clock"] == "london" else "America/New_York")
    window = [i for i, t in enumerate(times[:24]) if d["start"] <= t.astimezone(tz).strftime("%H:%M") < d["end"]]
    assert len(window) == 3  # whole local hours, DST-aware (the UTC hours move with the clock change)
    done = window[-1]  # the last window bar: its CLOSE is the window end (values are known at a bar's close)
    assert all(hi[i] is None for i in range(done))  # no value before the first window completes
    assert hi[done] == max(high[i] for i in window)  # frozen once complete
    assert all(hi[i] == hi[done] for i in range(done, 24))  # unchanged for the rest of the day
    # no look-ahead: changing every later bar leaves every earlier value unchanged
    for cut in (done, done + 5, 30):
        later = high[:cut] + [500.0] * (48 - cut)
        hi2, _ = indicators_ext.session_extremes(times, later, [h - 1 for h in later], d["clock"], d["start"],
                                                  d["end"], "utc", 60)  # fmt: skip
        assert hi2[:cut] == hi[:cut]


def test_session_ranges_are_an_sf22_grammar_extension_only() -> None:
    tpl = {"timeframe": "H1", "instrument": "XAUUSD", "indicators": {}}
    bounds = {"stop_loss_atr": [0.5, 5], "take_profit_atr": [0.5, 10], "max_bars": [1, 12]}
    plain = grammar.build_grammar(tpl, bounds)
    ext = grammar.build_grammar(tpl, bounds, session_ranges=True)
    assert "london_high" not in plain.catalog and "london_high" in ext.catalog
    assert "extensions" not in grammar.describe(plain)  # every earlier grammar sha is unchanged
    assert grammar.grammar_sha256(plain) != grammar.grammar_sha256(ext)
    assert grammar.mirror_condition(_c("gt", "close", "london_high"), ext)["right"] == "london_low"


# --------------------------------------------------------------------------- end to end (synthetic pilot)
def _sf22(p: dict[str, Any], **mech: Any) -> dict[str, Any]:
    extra = {k: mech.pop(k) for k in ("learning", "mutation_rate", "crossover_rate", "immigrants",
                                       "generations") if k in mech}  # fmt: skip
    return _body(p, fitness=fit.FITNESS_FORMAT_V2, research_schema=SF22, mechanisms=mech, **extra)


def _rows(p: dict[str, Any], key: str) -> list[Any]:
    with _db(p["client"]).session() as db:
        return list(db.scalars(select(EvolutionMember).where(EvolutionMember.campaign_key == key)
                               .order_by(EvolutionMember.id)))  # fmt: skip


def test_hard_family_allow_lists_produce_disjoint_verified_families(pilot: dict[str, Any]) -> None:
    """F07 acceptance: contrasting hard allow-lists give disjoint, rule-derived families through all generations."""
    p = pilot
    seen: list[set[str]] = []
    for families in (["trend_following", "momentum"], ["mean_reversion", "breakout"]):
        key = _start(p, {**_sf22(p, families=families), "name": f"sf22 {'+'.join(families)}"})
        state = _drive(p, key)
        assert state["status"] in campaigns.TERMINAL
        pop = state["population"]
        assert pop["sf22"]["schema"] == SF22 and pop["sf22"]["entry_conflict"] == "abstain"
        rows = _rows(p, key)
        assert rows
        fams = {str(r.objectives["classification"]["primary"]) for r in rows if r.objectives}
        assert fams <= set(families), fams
        for r in rows:
            spec = r.spec
            assert spec["entry_conflict"] == "abstain" and spec["format"] != "techi-strategy/1"
            assert native_interpreter.unsupported(spec)  # never natively executable
            assert cands.mql5_parity(spec, grammar.PARITY_INDICATORS)["capability"] == "research_engine_only"
            assert r.niche == classify.niche({**r.objectives["classification"]})
        seen.append(fams)
    assert not seen[0] & seen[1]


def test_zero_mutation_means_no_mutation(pilot: dict[str, Any]) -> None:
    """F06: mutation_rate 0 -> no mutated offspring; the rest is crossover, immigrants or reproduction."""
    p = pilot
    key = _start(p, {**_sf22(p, mutation_rate=0.0, crossover_rate=0.3, immigrants=0.2), "name": "sf22 no mut"})
    state = _drive(p, key)
    assert state["status"] in campaigns.TERMINAL
    rows = _rows(p, key)
    assert rows and not any(r.origin == "mutation" for r in rows)
    ledger = state["population"]["ledger"]["counters"]
    assert ledger["mutations"] == 0
    ops: dict[str, int] = {}
    for h in state["population"]["history"]:
        for k, v in ((h.get("draws") or {}).get("operators") or {}).items():
            ops[k] = ops.get(k, 0) + v
    assert set(ops) <= {"crossover", "reproduction"}


def test_learning_reads_only_an_aligned_cohort(pilot: dict[str, Any]) -> None:
    """F19: equal cohort -> learns; another cohort (other session-range setting) or an SF2.1 campaign -> nothing."""
    p = pilot
    first = _start(p, {**_sf22(p), "name": "sf22 cohort a"})
    _drive(p, first)
    legacy = _start(p, {**_body(p, fitness=fit.FITNESS_FORMAT_V2), "name": "sf21 same template"})
    _drive(p, legacy)
    same = _start(p, {**_sf22(p, learning=controller.SEARCH_LEARNING), "name": "sf22 cohort b"})
    learning = _drive(p, same)["population"]["learning"]
    assert learning["campaigns"] == [first] and "cohort" in learning
    other = _start(p, {**_sf22(p, session_ranges=False, learning=controller.SEARCH_LEARNING),
                       "name": "sf22 cohort c"})  # fmt: skip
    learning = _drive(p, other)["population"]["learning"]
    assert learning["campaigns"] == [] and learning["status"] == "no_memory"


def test_an_earlier_campaign_body_keeps_its_semantics(pilot: dict[str, Any]) -> None:
    p = pilot
    key = _start(p, {**_body(p, fitness=fit.FITNESS_FORMAT_V2), "name": "sf21 legacy semantics"})
    state = _drive(p, key)
    assert "sf22" not in state["population"]
    assert all("entry_conflict" not in r.spec for r in _rows(p, key))


def test_an_impossible_family_selection_is_refused_before_creation(pilot: dict[str, Any],
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """F07: a selection the template cannot generate is a 400 at creation (actionable message), never a stopped run.
    (Every family exists on the synthetic template, so the template's grammar is made to lack the selected one.)"""
    p = pilot
    real = grammar.family_of
    monkeypatch.setattr(grammar, "family_of", lambda a: "other" if real(a) == "pullback" else real(a))
    body = {**_sf22(p, families=["pullback"]), "name": "sf22 impossible"}
    with _db(p["client"]).session() as db, pytest.raises(campaigns.cv.VersionError, match="available"):
        campaigns.create(db, p["actor"], body)


def _template_spec(p: dict[str, Any]) -> dict[str, Any]:
    from maq_api.db.models import FactoryStrategyVersion

    with _db(p["client"]).session() as db:
        return dict(db.get(FactoryStrategyVersion, p["m15"]).spec)
