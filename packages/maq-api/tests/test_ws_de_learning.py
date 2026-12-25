"""WS-DE (2026-12-11) D2 learning integration: diagnostic lessons in improvement requests, mechanism guidance, the
anti-waste rule and the techi-generator/8 contract (SYNTHETIC fixtures only; no evidence store, no provider, no paid
call). The lineage reproduces the rc-0030..rc-0034 review: a 29-trade child of a 115-trade parent."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from maq_api.factory import campaign as fc
from maq_api.factory import candidates as cands
from maq_api.factory import generator
from maq_api.research import campaigns, dev_lessons, firewall, qualification

P, C, D, Q = "1" * 64, "2" * 64, "3" * 64, "4" * 64
WINDOW = (datetime(2024, 3, 6, tzinfo=UTC), datetime(2024, 3, 12, tzinfo=UTC))
EXITS = {"atr": "atr14", "stop_loss_atr": 1.5, "take_profit_atr": 2.5, "max_bars": 24}
IND = {"atr14": {"kind": "atr", "period": 14}, "hh20": {"kind": "highest", "period": 20, "source": "high"},
       "ema50": {"kind": "ema", "period": 50}, "ema200": {"kind": "ema", "period": 200}}  # fmt: skip
BREAKOUT = [
    {"op": "gt", "left": "close", "right": "hh20"},
    {"op": "gt", "left": "close", "right": "open"},
]


def _spec(sides: tuple[str, ...] = ("buy", "sell"), context: bool = False) -> dict[str, Any]:
    conds = [*BREAKOUT, *([{"op": "gt", "left": "ema50", "right": "ema200"}] if context else [])]
    return {"format": "techi-strategy/2", "strategy_id": "SF-T-M15", "instrument": "XAUUSD", "timeframe": "M15",
            "type": "breakout", "indicators": IND, "entries": [{"side": s, "all": conds} for s in sides],
            "exits": EXITS}  # fmt: skip


def _run(
    version: str, role: str, scenario: str, trades: int, net: float, median: float
) -> dict[str, Any]:
    return {"role": role, "scenario": scenario, "job_state": "succeeded", "evidence": f"{version[:4]}-{scenario}",
            "trades": trades, "net": net, "benchmark_median": median, "benchmark_p95": median + 400.0,
            "max_drawdown": 120.0, "expectancy_r": 0.05}  # fmt: skip


def _evaluation(
    version: str, trades: int, base: float, stress: float, median: float
) -> dict[str, Any]:
    runs = [_run(version, "gating", "base", trades, base, median),
            _run(version, "stress", "combined_stress", trades, stress, median)]  # fmt: skip
    return {
        "strategy_version": version,
        "stages": {"development": {"status": "fail", "runs": runs}},
    }


def _diag(trades: int, net: float, buy: int, sell: int) -> dict[str, Any]:
    def grp(k: int, n: float) -> dict[str, Any]:
        return {
            "trades": k,
            "net": n,
            "expectancy": n / k if k else None,
            "win_rate": 0.4,
            "mean_r": None,
        }

    return {"diagnostics_id": "f" * 64, "limitations": ["costs_in_fill_prices"],
            "summary": {"trades": trades, "gross": net + 30.0, "net": net, "max_drawdown": 120.0,
                        "longest_losing_run": 5},
            "sides": {"buy": grp(buy, net / 2), "sell": grp(sell, net / 2)}}  # fmt: skip


class _Session:
    """Answers ``session.get(ResearchEvidence, id)`` with a development-window row (synthetic)."""

    def get(self, _model: Any, evidence_id: str) -> Any:
        return SimpleNamespace(evidence_id=evidence_id, window_start=WINDOW[0], window_end=WINDOW[1],
                               learning_eligible=True)  # fmt: skip


@pytest.fixture
def lineage(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """P (115 trades, two-sided) -> C (29 trades, a long-only filter variant) and D (31 trades, another low-sample
    child), and an unrelated root Q (130 trades). Synthetic evidence views; the real parent sample (G5, 100)."""
    specs = {P: _spec(), C: _spec(("buy",), context=True), D: _spec(("buy",)), Q: _spec(("sell",))}
    trades = {P: (115, 60, 55), C: (29, 29, 0), D: (31, 31, 0), Q: (130, 10, 120)}
    nets = {
        P: (80.0, 40.0, 20.0),
        C: (-30.0, -60.0, 20.0),
        D: (-10.0, -40.0, 20.0),
        Q: (60.0, 30.0, 10.0),
    }
    evaluations = {v: _evaluation(v, trades[v][0], *nets[v]) for v in specs}
    views = {}
    for v in specs:
        n, buy, sell = trades[v]
        record = {"evidence_id": f"{v[:4]}-base", "strategy_version": v, "dataset_sha256": "d" * 64,
                  "source": "docker_engine", "window_start": WINDOW[0].isoformat(), "window_end": WINDOW[1].isoformat(),
                  "instrument": "XAUUSD", "timeframe": "M15", "data_authorization": "authorized_dev",
                  "engineering_verdict": "PASS", "learning_eligible": True}  # fmt: skip
        views[f"{v[:4]}-base"] = {
            "record": record,
            "diagnostics": _diag(n, nets[v][0], buy, sell),
            "lessons": [],
        }
        views[f"{v[:4]}-combined_stress"] = {
            **views[f"{v[:4]}-base"],
            "record": {**record, "evidence_id": f"{v[:4]}-combined_stress"},
        }
    monkeypatch.setattr(campaigns, "_spec_of", lambda _s, v: specs.get(v))
    monkeypatch.setattr(campaigns, "_diag", lambda _s, row: views.get(row.evidence_id))
    anc = {P: {"parent": None, "hypothesis": None, "order": 0, "evaluation": evaluations[P]},
           Q: {"parent": None, "hypothesis": None, "order": 1, "evaluation": evaluations[Q]},
           C: {"parent": P, "hypothesis": None, "order": 2, "evaluation": evaluations[C]},
           D: {"parent": P, "hypothesis": None, "order": 3, "evaluation": evaluations[D]}}  # fmt: skip
    content = {"name": "pilot", "generation": {"generator": campaigns.GENERATOR_V8, "templates": ["t" * 64]},
               "development": {"dataset": "d" * 64}}  # fmt: skip
    return {"anc": anc, "evaluations": evaluations, "content": content, "session": _Session()}


def test_the_29_trade_child_of_a_115_trade_parent_appears_in_the_next_improvement_request(
    lineage: dict[str, Any],
) -> None:
    w = lineage
    anc = {
        v: i for v, i in w["anc"].items() if v != D
    }  # the rc-0030 case: one 29-trade child (D: anti-waste only)
    evaluations = {v: e for v, e in w["evaluations"].items() if v != D}
    assert (
        campaigns.parent_sample() == qualification.G5_MIN_TRADES == 100
    )  # the real development sample
    block, learned = campaigns.improvement_intelligence(
        w["session"], w["content"], evaluations, P, anc, []
    )
    assert block is not None and block["format"] == generator.INTELLIGENCE_FORMAT
    lessons = campaigns.expand_lessons(
        block["diagnostic_lessons"]["lessons"], block["diagnostic_lessons"].get("shared")
    )
    child = [x for x in lessons if x["provenance"]["strategy_version"] == C]
    kinds = {x["kind"] for x in child}
    assert {"insufficient_sample", "excessive_filtering", "directional_concentration"} <= kinds
    filtering = next(x for x in child if x["kind"] == "excessive_filtering")
    assert filtering["facts"]["parent_trades"] == 115 and filtering["facts"]["trades"] == 29
    assert filtering["facts"]["retained_share"] == pytest.approx(29 / 115, abs=1e-6)
    sample = next(x for x in child if x["kind"] == "insufficient_sample")
    assert (
        sample["facts"]["development_sample_trades"] == 100
        and sample["facts"]["below_learning_minimum"] is True
    )
    assert all(x["tier"] == "diagnostic" and "operator" not in x for x in lessons)
    # parent evidence: scenarios, stress sensitivity, neutral random reference, side mix, attempts, failed mechanisms
    pe = block["parent_evidence"]
    assert [s["scenario"] for s in pe["scenarios"]] == ["base", "combined_stress"]
    assert pe["scenarios"][0]["trades"] == 115 and pe["scenarios"][0]["gross"] == 110.0
    assert pe["stress_sensitivity"]["net_change"] == -40.0
    assert pe["random_reference"]["net_above_random_median"] == 20.0 and "p95" not in json.dumps(pe)
    assert (
        pe["side_mix"]["trades_by_side"] == {"buy": 60, "sell": 55}
        and pe["side_mix"]["one_sided"] is False
    )
    attempts = {a["version"]: a for a in pe["attempts"]}
    assert (
        attempts[C]["sample_sufficient"] is False
        and attempts[C]["outcome"] == "did_not_beat_parent"
    )
    assert attempts[C]["relation"] == "filter_variant"
    # sample guidance: the neutral development number and the over-filtering observation
    sg = block["sample_guidance"]
    assert sg["development_sample_trades"] == 100 and sg["children_below_sample"] == 1
    assert sg["over_filtering_observed"] is True and C in sg["over_filtered_versions"]
    # everything generator-facing passes the firewall; the p95 stays in the operator-only learning record
    firewall.check({"intelligence": block}, "generator")
    assert learned["operator_only"]["random_p95_net"] == 420.0
    assert learned["by_tier"]["diagnostic"] == len(lessons)
    assert (
        learned["diagnostic"]["by_kind_built"]["insufficient_sample"] == 1
    )  # C only (P and Q traded enough)
    assert learned["diagnostic"]["bytes"] <= campaigns.MAX_DIAGNOSTIC_BYTES
    assert learned["diagnostic"]["retrieval"]["format"] == "techi-lesson-retrieval/1"


def test_repeated_mechanism_guidance_is_a_diversity_instruction_never_a_blacklist(
    lineage: dict[str, Any],
) -> None:
    w = lineage
    block, learned = campaigns.improvement_intelligence(
        w["session"], w["content"], w["evaluations"], P, w["anc"], []
    )
    assert block is not None
    guidance = block["mechanism_guidance"]
    [mech] = [
        m for m in guidance["mechanisms"] if m["key"] == "breakout_level+candle_structure|target"
    ]
    assert (
        mech["tries"] == 4 and mech["guidance"]["status"] == "repeated"
    )  # tried 4 times (repeat_after 3)
    assert (
        mech["guidance"]["retry_allowed"] is True and mech["guidance"]["priority"] > 0
    )  # never a blacklist
    assert guidance["parent"]["retry_allowed"] is True and guidance["parent"]["penalty"] < 1
    assert "never a gate, a blacklist" in guidance["rule"]
    assert learned["mechanisms"]["repeated"] == 1 and learned["mechanisms"]["tries"] == 4


def test_two_low_sample_children_trigger_the_anti_waste_selection(lineage: dict[str, Any]) -> None:
    w = lineage
    assert campaigns.low_sample_streak(w["anc"], w["evaluations"], P) == 2
    assert campaigns.low_sample_streak(w["anc"], w["evaluations"], Q) == 0
    rows = [{"version": P, "kind": "elite", "selectable": True}, {"version": Q, "kind": "root", "selectable": True},
            {"version": C, "kind": "ineligible", "selectable": False}]  # fmt: skip
    order = campaigns.anti_waste_order(rows, w["anc"], w["evaluations"])
    assert [r["version"] for r in order] == [Q, P]  # another parent is preferred
    assert order[0]["anti_waste"] == {
        "policy": "techi-anti-waste/1",
        "preferred_over": [{"version": P, "low_sample_children": 2}],
    }
    assert order[1]["anti_waste"]["structural_exploration"] is True
    # the only selectable parent: a structural exploration request, recorded with its reason (never a skipped round)
    [only] = campaigns.anti_waste_order(rows[:1], w["anc"], w["evaluations"])
    assert only["version"] == P and "structural exploration" in only["anti_waste"]["reason"]
    block, _ = campaigns.improvement_intelligence(w["session"], w["content"], w["evaluations"], P, w["anc"], [],
                                                  structural=True)  # fmt: skip
    assert (
        block is not None
        and block["sample_guidance"]["structural_exploration"]["requested"] is True
    )
    assert campaigns.ANTI_WASTE["low_sample_children"] == 2  # frozen


def test_one_eligible_child_resets_the_streak(lineage: dict[str, Any]) -> None:
    w = lineage
    e = _evaluation(D, 120, -10.0, -40.0, 20.0)  # D traded enough
    anc = {**w["anc"], D: {**w["anc"][D], "evaluation": e}}
    assert campaigns.low_sample_streak(anc, {**w["evaluations"], D: e}, P) == 0


def test_the_firewall_refuses_forbidden_keys_in_every_generator_facing_v8_block() -> None:
    good = {
        "format": generator.INTELLIGENCE_FORMAT,
        "sample_guidance": {"development_sample_trades": 100},
    }
    firewall.check({"intelligence": good}, "generator")
    leaks: tuple[dict[str, Any], ...] = (
        {"benchmark_p95": 1.0},
        {"verdict": "PASS"},
        {"g2_pass": True},
        {"random_median_excess": 0.3},
        {"dsr": 0.97},
        {"validation": {}},
        {"note": "seen on 2022-06-01"},
        {"note": "after 2026-08-11"},
    )
    for leak in leaks:
        bad = {**good, "parent_evidence": leak}
        with pytest.raises(firewall.FirewallRefused):
            firewall.check({"intelligence": bad}, "generator")
        with pytest.raises(generator.GenerationError, match="firewall"):
            generator.intelligence_lines({"intelligence": bad})
    assert generator.intelligence_lines({}) == []  # absent: no line
    with pytest.raises(generator.GenerationError):
        generator.intelligence_lines({"intelligence": {"format": "other"}})


# ---------------------------------------------------------------------------- the techi-generator/8 contract
def _allowed() -> dict[str, Any]:
    return cands.allowed_values_v8(
        {"timeframe": "M15"},
        fc.PARITY_INDICATORS,
        {"stop_loss_atr": [0.5, 5.0], "take_profit_atr": [0.5, 10.0], "max_bars": [1, 96]},
        4,
    )


EXPLANATION = {
    "observed_problem": "the parent's breakout keeps losing after a spread stress on two sides",
    "structural_change": "replace the breakout trigger by a band fade at the lower Bollinger band",
    "mechanism_modified": "entry trigger",
    "expected_effect": "fewer cost-dominated entries at stretched prices with the same frequency",
    "why_structural_not_parameter": "a wider breakout level only removes trades without changing the edge",
}


def _v8(**over: Any) -> dict[str, Any]:
    body = {"family": "mean_reversion", "hypothesis": "A close below the lower band reverts towards the mid band.",
            "rationale": "Development lessons show stretched entries lose to costs; the fade keeps the frequency.",
            "regime_assumptions": ["ranging"], "indicator_selection": "Bollinger 20 bands, z-score, ATR14 exits",
            "evidence_refs": ["mr:directional_balance"], "known_limitations": ["fails in strong trends"],
            "indicators": ["atr14", "bb20_lower", "bb20_mid", "zscore20"],
            "entries": [{"side": "buy", "all": [{"op": "lt", "left": "close", "right": "bb20_lower"},
                                                {"op": "lt", "left": "zscore20", "right": -2.0}]}],
            "exits": {"stop_loss_atr": 1.5, "take_profit_atr": None, "max_bars": None,
                      "management": {"trailing_atr": 1.0, "trailing_activation_atr": 0.5, "breakeven_trigger_atr": 0,
                                     "breakeven_offset_atr": 0,
                                     "exit_when": [{"side": "buy", "all": [{"op": "cross_above", "left": "close",
                                                                            "right": "bb20_mid"}]}],
                                     "session_exit": []}},
            "explanation": EXPLANATION}  # fmt: skip
    body.update(over)
    return body


def test_the_v8_contract_and_its_semantic_rules() -> None:
    allowed = _allowed()
    assert allowed["format"] == cands.ALLOWED_VALUES_FORMAT_V8
    catalog = allowed["indicator_definitions"]
    assert {"bb20_upper", "zscore20", "adx14", "asia_high", "prev_day_low"} <= set(catalog)
    schema = cands.contract_v8(allowed)
    cand = schema["$defs"]["AiCandidateV8"]["properties"]
    assert "explanation" in cand and "management" in schema["$defs"]["AiExitsV8"]["properties"]
    assert "cross_above" in schema["$defs"]["AiConditionV8"]["properties"]["op"]["enum"]
    assert (
        "AiCondition" not in schema["$defs"] and "AiExitsTf" not in schema["$defs"]
    )  # no alias left behind
    c = cands.AiCandidateV8.model_validate(_v8())
    assert cands.semantic_problems_v8(c, catalog, allowed["exits"]) == []
    assert cands.explanation_problems(c, improvement=True) == []
    assert cands.v3_used(c, catalog) == ["indicator bb20_lower", "indicator bb20_mid", "indicator zscore20",
                                         "exits.trailing_atr", "exits.exit_when"]  # fmt: skip
    missing = cands.AiCandidateV8.model_validate(_v8(explanation=None))
    assert cands.explanation_problems(missing, improvement=True) and not cands.explanation_problems(
        missing, False
    )
    same = cands.AiCandidateV8.model_validate(
        _v8(explanation=dict.fromkeys(EXPLANATION, EXPLANATION["observed_problem"]))
    )
    assert "identical" in cands.explanation_problems(same, True)[0]
    with pytest.raises(ValueError):  # a length bound of the model
        cands.AiCandidateV8.model_validate(
            _v8(explanation={**EXPLANATION, "structural_change": "short"})
        )
    bad = cands.AiCandidateV8.model_validate(_v8(indicators=["atr14", "bb20_lower", "zscore20", "adx14"], entries=[{"side": "buy", "all": [
        {"op": "gt", "left": "zscore20", "right": 7.5}, {"op": "gt", "left": "close", "right": 1999.0},
        {"op": "gt", "left": "adx14", "right": "atr14"}]}]))  # fmt: skip
    found = " | ".join(cands.semantic_problems_v8(bad, catalog, allowed["exits"]))
    assert "z-score" in found and "fixed number" in found and "another oscillator" in found
    no_close = _v8()
    no_close["exits"] = {
        "stop_loss_atr": 1.5,
        "take_profit_atr": None,
        "max_bars": None,
        "management": None,
    }
    problems = cands.semantic_problems_v8(
        cands.AiCandidateV8.model_validate(no_close), catalog, allowed["exits"]
    )
    assert any("closing exit" in p for p in problems)


def test_a_v8_candidate_with_3_features_assembles_a_research_engine_only_strategy_3_spec() -> None:
    template = {"format": "techi-strategy/1", "strategy_id": "SF-XAU-M15-MOM-001", "version": "0.4",
                "status": "RESEARCH", "instrument": "XAUUSD", "timeframe": "M15"}  # fmt: skip
    allowed = _allowed()
    c = cands.AiCandidateV8.model_validate(_v8())
    data = cands.management_spec(c)
    assert data["trailing_atr"] == {"multiple": 1.0, "activation_atr": 0.5}
    assert data["exit_when"] == {
        "buy": [{"op": "cross_above", "left": "close", "right": "bb20_mid"}]
    }
    assert "breakeven" not in data and "session_exit" not in data
    spec = {"format": "techi-strategy/3", "indicators": {k: allowed["indicator_definitions"][k] for k in c.indicators},
            "entries": [{"side": "buy", "all": [{"op": "lt", "left": "close", "right": "bb20_lower"},
                                                {"op": "lt", "left": "zscore20", "right": -2.0}]}],
            "exits": {"atr": "atr14", "stop_loss_atr": 1.5, **data}}  # fmt: skip
    mech = cands.mechanism_signature(spec)
    assert (
        mech["core"] == ["band_fade"] and mech["exit"] == "signal"
    )  # target -> signal -> trail -> session -> time
    assert "trailing_stop" in mech["context"] and mech["key"] == "band_fade|signal"
    adx = {
        "format": "techi-strategy/3",
        "indicators": {
            "adx14": {"kind": "adx", "period": 14},
            "pdi": {"kind": "plus_di", "period": 14},
            "mdi": {"kind": "minus_di", "period": 14},
        },
        "entries": [
            {
                "side": "buy",
                "all": [
                    {"op": "cross_above", "left": "pdi", "right": "mdi"},
                    {"op": "gt", "left": "adx14", "right": 25},
                ],
            }
        ],
        "exits": {
            "atr": "atr14",
            "stop_loss_atr": 1.5,
            "take_profit_atr": 2.0,
            "breakeven": {"trigger_atr": 1.0},
        },
    }
    m2 = cands.mechanism_signature(adx)
    assert (
        m2["core"] == ["di_cross"]
        and "trend_strength" in m2["context"]
        and "breakeven_stop" in m2["context"]
    )
    assert m2["exit"] == "target"
    assert cands.mql5_parity(spec, fc.PARITY_INDICATORS)["capability"] == "research_engine_only"
    assert template["format"] == "techi-strategy/1"


def test_earlier_mechanism_signatures_are_unchanged() -> None:
    """Every specification without a /3 element keeps its tags, key and signature (the v03.9.7 rule)."""
    old = _spec()
    m = cands.mechanism_signature(old)
    assert m["key"] == "breakout_level+candle_structure|target" and m["exit"] == "target"
    timed = {**old, "exits": {"atr": "atr14", "stop_loss_atr": 1.5, "max_bars": 24}}
    assert cands.mechanism_signature(timed)["exit"] == "time"
    # the pinned v03.9.7 key derivation: sha256(key)[:16]
    import hashlib

    assert m["signature"] == hashlib.sha256(m["key"].encode()).hexdigest()[:16]


def test_the_v8_system_prompt_extends_v7_and_v2_to_v7_stay_pinned() -> None:
    for tf in generator.GENERATOR_TIMEFRAMES_MTF:
        v7, v8 = generator.system_v7(tf), generator.system_v8(tf)
        assert v8.replace(generator.V8_SYSTEM_RULES, "") == v7
        assert "PARENT_EVIDENCE" in v8 and "PARENT_EVIDENCE" not in v7
        assert generator.system_for(generator.GENERATOR_VERSION_V7, tf) == v7
    assert generator.GENERATOR_VERSION_V8 in generator.V6_FAMILY
    assert generator.PARAMETER_SPACE_VERSIONS == ("techi-generator/7", "techi-generator/8", "techi-generator/9")
    assert dev_lessons.DIAGNOSTIC_POLICY["development_sample_trades"] == qualification.G5_MIN_TRADES
