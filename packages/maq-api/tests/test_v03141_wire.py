"""v03.14.1 techi-wire-v8/1: the provider-facing techi-generator/8 contract (no optional field, no union once every $ref
is expanded) and its deterministic, non-repairing translation into the canonical AiCandidateV8."""

from __future__ import annotations

import copy
import json
from typing import Any

import anthropic
import pytest

from maq_api.factory import candidates as cands
from maq_api.factory import generator, wire_v8

from .test_factory_generator import FakeModel, answer
from .test_research_factory_integration import (
    _ai,
    _child_pre,
    _start,
    _state,
    _synthetic_parent_sample,
    _tick,
)
from .test_ws_de_generator_v8 import EXPLANATION, _new, v3_proposal, world
from .test_ws_de_learning import _allowed, _v8

__all__ = ["_synthetic_parent_sample", "world"]

OPERANDS = wire_v8.operands_of(_allowed())


def _expanded(schema: dict[str, Any]) -> dict[str, int]:
    defs = schema.get("$defs", {})
    found = {"optional": 0, "union": 0}

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "$ref" in node:
                walk(defs[node["$ref"].split("/")[-1]])
                return
            if "anyOf" in node or "oneOf" in node or isinstance(node.get("type"), list):
                found["union"] += 1
            if node.get("type") == "object" and "properties" in node:
                found["optional"] += len(set(node["properties"]) - set(node.get("required", [])))
            for key, value in node.items():
                if key not in ("$defs", "description", "title"):
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(schema)
    return found


def test_the_provider_schema_has_no_optional_field_and_no_union_once_expanded() -> None:
    allowed = _allowed()
    schema = anthropic.transform_schema(wire_v8.contract(allowed))
    assert _expanded(schema) == {"optional": 0, "union": 0}
    assert "oneOf" not in json.dumps(schema) and "anyOf" not in json.dumps(schema)
    cand = schema["$defs"]["WireCandidate"]["properties"]
    assert set(cand["indicators"]["items"]["enum"]) == set(allowed["indicators"]["ids"])
    assert {"bb20_lower", "zscore20", "adx14", "asia_high", "prev_day_low"} <= set(cand["indicators"]["items"]["enum"])
    # the canonical v8 contract is untouched (existing campaigns keep it)
    assert _expanded(anthropic.transform_schema(cands.contract_v8(allowed)))["union"] > 0


@pytest.mark.parametrize(("text", "expected"), [
    ("zscore20 lt -2", {"op": "lt", "left": "zscore20", "right": -2.0, "low": None, "high": None}),
    ("close gt bb20_upper", {"op": "gt", "left": "close", "right": "bb20_upper", "low": None, "high": None}),
    ("close ge 1.02*ema50", {"op": "ge", "left": "close", "right": {"factor": 1.02, "of": "ema50"}, "low": None,
                             "high": None}),
    ("rsi14 between 30 70.5", {"op": "between", "left": "rsi14", "right": None, "low": 30.0, "high": 70.5}),
    ("close cross_above bb20_mid", {"op": "cross_above", "left": "close", "right": "bb20_mid", "low": None,
                                    "high": None}),
    ("zscore20 cross_below 0.25", {"op": "cross_below", "left": "zscore20", "right": 0.25, "low": None, "high": None}),
    ("adx14 le 20", {"op": "le", "left": "adx14", "right": 20.0, "low": None, "high": None}),
    ("close lt asia_low", {"op": "lt", "left": "close", "right": "asia_low", "low": None, "high": None}),
])  # fmt: skip
def test_every_condition_form_translates_and_formats_back(text: str, expected: dict[str, Any]) -> None:
    assert wire_v8.parse_condition(text, OPERANDS, "c") == expected
    assert wire_v8.format_condition(expected) == text.replace("between 30 70.5", "between 30 70.5")
    cands.AiConditionV8.model_validate(expected)  # a canonical condition


@pytest.mark.parametrize("text", [
    "close above ema20",            # unknown operator
    "close gt ema99",               # unknown operand
    "nonsense gt ema20",            # unknown left operand
    "close gt 1.0*ema99",           # unknown scaled operand
    "close gt ema20 extra",         # trailing content
    " close gt ema20",              # leading content
    "close  gt ema20",              # double space
    "close gt 1e3",                 # exponent notation
    "close gt +1",                  # explicit plus
    "close gt nan",                 # not a number, not an operand
    "close gt inf",
    "close gt 1234567",             # too many digits
    "close gt 0.1234567",           # too many decimals
    "rsi14 between 30",             # incomplete
    "rsi14 between 30 70 80",       # trailing number
    "close gt ema20; rsi14 gt 1",   # a second expression
    "close gt __import__",          # never evaluated
    "x" * 65,                       # too long
])  # fmt: skip
def test_unknown_operators_operands_and_malformed_expressions_are_refused(text: str) -> None:
    with pytest.raises(wire_v8.WireError):
        wire_v8.parse_condition(text, OPERANDS, "c")


def _canonical(**over: Any) -> dict[str, Any]:
    return cands.AiCandidateV8.model_validate(_v8(**over)).model_dump(mode="json")


CASES = {
    "trailing_and_signal_exit": {},
    "explanation_and_breakeven": {"explanation": EXPLANATION, "exits": {
        "stop_loss_atr": 1.5, "take_profit_atr": 2.0, "max_bars": 24,
        "management": {"trailing_atr": 0.0, "trailing_activation_atr": 0.0, "breakeven_trigger_atr": 1.0,
                       "breakeven_offset_atr": 0.2, "exit_when": [], "session_exit": []}}},
    "session_exit_scaled_between": {
        "indicators": ["atr14", "ema50", "rsi14", "adx14", "asia_high"],
        "entries": [{"side": "sell", "all": [{"op": "lt", "left": "close", "right": {"factor": 0.98, "of": "ema50"}},
                                             {"op": "between", "left": "rsi14", "low": 55.0, "high": 70.0},
                                             {"op": "cross_below", "left": "close", "right": "asia_high"},
                                             {"op": "gt", "left": "adx14", "right": 25.0}]}],
        "exits": {"stop_loss_atr": 2.0, "take_profit_atr": None, "max_bars": None,
                  "management": {"trailing_atr": 0.0, "trailing_activation_atr": 0.0, "breakeven_trigger_atr": 0.0,
                                 "breakeven_offset_atr": 0.0, "exit_when": [],
                                 "session_exit": [{"clock": "london", "start": "07:00", "end": "16:00"}]}}},
    "no_management_windows_filters_space": {
        "exits": {"stop_loss_atr": 1.5, "take_profit_atr": 2.5, "max_bars": 12, "management": None},
        "filters": {"after_open_minutes": 30},
        "time_windows": [{"clock": "london", "start": "08:00", "end": "12:00"}],
        "parameter_space": [{"path": "exits.stop_loss_atr", "values": [1.0, 2.0]},
                            {"path": "entries.0.all.1.value", "values": [-2.5, -1.5]}]},
}  # fmt: skip


@pytest.mark.parametrize("case", sorted(CASES))
def test_canonical_to_wire_to_canonical_is_identical(case: str) -> None:
    original = _canonical(**CASES[case])
    wire = wire_v8.to_wire(original)
    wire_v8.WireCandidate.model_validate(wire)  # a valid wire candidate
    back = cands.AiCandidateV8.model_validate(wire_v8.to_canonical(json.loads(json.dumps(wire)), OPERANDS))
    assert back.model_dump(mode="json") == original
    assert cands.management_spec(back) == cands.management_spec(cands.AiCandidateV8.model_validate(original))
    assert back.parameter_space == cands.AiCandidateV8.model_validate(original).parameter_space


def _wire(**over: Any) -> dict[str, Any]:
    return wire_v8.to_wire(_canonical(**over))


def _set(data: dict[str, Any], path: str, value: Any) -> dict[str, Any]:
    out = copy.deepcopy(data)
    node: Any = out
    keys = path.split(".")
    for key in keys[:-1]:
        node = node[int(key)] if isinstance(node, list) else node[key]
    node[int(keys[-1]) if isinstance(node, list) else keys[-1]] = value
    return out


@pytest.mark.parametrize(("path", "value", "fragment"), [
    ("exits.take_profit_atr", {"enabled": False, "value": 2.0}, "disabled, so its value must be 0"),
    ("exits.max_bars", {"enabled": False, "value": 12}, "disabled, so its value must be 0"),
    ("filters.after_open_minutes", {"enabled": False, "value": 30}, "disabled, so its value must be 0"),
    ("exits.management.enabled", False, "disabled, so every number must be 0"),
    ("time_windows", {"enabled": False, "windows": [{"clock": "utc", "start": "01:00", "end": "02:00"}]},
     "time_windows: disabled"),
    ("time_windows", {"enabled": True, "windows": []}, "enabled without a window"),
    ("parameter_space", {"enabled": True, "parameters": []}, "enabled without a parameter"),
    ("explanation", {"provided": False, **dict.fromkeys(wire_v8.EXPLANATION_FIELDS, ""), "expected_effect": "x"},
     "not provided"),
    ("exits.stop_loss_atr", "1.5", "not techi-wire-v8/1"),          # never coerced
    ("exits.max_bars", {"enabled": True, "value": 12.0}, "not techi-wire-v8/1"),
    ("exits.stop_loss_atr", float("nan"), "not techi-wire-v8/1"),     # non-finite
    ("exits.stop_loss_atr", float("inf"), "not techi-wire-v8/1"),
    ("family", "grid", "not techi-wire-v8/1"),
    ("entries.0.all.0", "close gt ema99", "unknown operand"),
    ("exits.management.exit_when.0.all.0", "close crosses bb20_mid", "malformed condition"),
])  # fmt: skip
def test_inconsistent_sentinels_and_invalid_values_refuse_the_candidate(path: str, value: Any, fragment: str) -> None:
    with pytest.raises(wire_v8.WireError, match=fragment):
        wire_v8.to_canonical(_set(_wire(), path, value), OPERANDS)


def test_an_extra_key_or_an_enabled_but_empty_management_is_refused() -> None:
    with pytest.raises(wire_v8.WireError, match="not techi-wire-v8/1"):
        wire_v8.to_canonical({**_wire(), "id": "x"}, OPERANDS)
    off = {"enabled": True, **dict.fromkeys(wire_v8.MANAGEMENT_NUMBERS, 0), "exit_when": [], "session_exit": []}
    with pytest.raises(wire_v8.WireError, match="enabled without any"):
        wire_v8.to_canonical(_set(_wire(), "exits.management", off), OPERANDS)


def test_semantic_rules_still_decide_after_translation() -> None:
    allowed = _allowed()
    wire = _set(_wire(), "entries.0.all.1", "zscore20 lt -7.5")  # a z-score outside [-5, 5]: valid grammar
    cand = cands.AiCandidateV8.model_validate(wire_v8.to_canonical(wire, OPERANDS))
    found = " | ".join(cands.semantic_problems_v8(cand, allowed["indicator_definitions"], allowed["exits"]))
    assert "z-score" in found
    wire = _set(_wire(), "entries.0.all.0", "close lt zscore20")  # another class: refused downstream
    cand = cands.AiCandidateV8.model_validate(wire_v8.to_canonical(wire, OPERANDS))
    assert cands.semantic_problems_v8(cand, allowed["indicator_definitions"], allowed["exits"])


def test_an_existing_v8_pre_registration_keeps_its_canonical_contract_and_prompt() -> None:
    allowed = json.loads(json.dumps(_allowed(), sort_keys=True))
    old = {"generator": {"version": "techi-generator/8", "allowed_values": allowed}}
    new = {"generator": {**old["generator"], "response_contract": wire_v8.WIRE_FORMAT}}
    assert generator.answer_schema("techi-generator/8", old) == cands.contract_v8(allowed)
    assert generator.answer_schema("techi-generator/8", new) == wire_v8.contract(allowed)
    assert generator.schema_sha256("techi-generator/8", old) != generator.schema_sha256("techi-generator/8", new)
    with pytest.raises(generator.GenerationError, match="unknown response contract"):
        generator.answer_schema("techi-generator/8", {"generator": {**old["generator"], "response_contract": "x"}})


def test_a_new_v8_campaign_pre_registers_the_wire_contract_and_registers_the_translated_strategy(
    world: dict[str, Any],
) -> None:
    w = world
    key = _start(w, generation={**_new(w), "generator": "techi-generator/8"})
    _tick(w, key)
    proposals = [wire_v8.to_wire(cands.AiCandidateV8.model_validate(v3_proposal()).model_dump(mode="json")),
                 {**wire_v8.to_wire(cands.AiCandidateV8.model_validate(v3_proposal()).model_dump(mode="json")),
                  "entries": [{"side": "buy", "all": ["close gt ema99"]}]}]  # fmt: skip
    model = FakeModel(answer(*proposals))
    out = _ai(w, key, model)
    pre = _child_pre(w, key)
    assert pre["generator"]["response_contract"] == wire_v8.WIRE_FORMAT
    assert pre["generator"]["schema_sha256"] == generator.schema_sha256("techi-generator/8", pre)
    _, prompt = model.prompts[0]
    assert f"RESPONSE_FORMAT = {wire_v8.WIRE_FORMAT}" in prompt
    assert out["status"] == "done" and len(out["versions"]) == 1  # the unknown operand is refused, never repaired
    entry = _state(w, key)["generated"][0]
    assert entry["execution"] == "research_engine_only"
    from sqlalchemy import select

    from maq_api.db.models import FactoryCandidate, FactoryStrategyVersion

    from .test_factory_mtf_campaign import _db

    with _db(w["client"]).session() as db:
        spec = db.get(FactoryStrategyVersion, entry["version"]).spec
        rows = list(db.scalars(select(FactoryCandidate).order_by(FactoryCandidate.id)))
    assert spec["format"] == "techi-strategy/3" and spec["exits"]["trailing_atr"] == {"multiple": 1.0}
    assert spec["exits"]["exit_when"]["buy"][0] == {"op": "cross_above", "left": "close", "right": "bb20_mid"}
    refused = [r for r in rows if r.status == "refused"][-1]
    assert any(p.startswith("wire: entries[0].all[0]: unknown operand") for p in refused.problems)
    assert refused.research["response_contract"] == wire_v8.WIRE_FORMAT
    assert refused.research["proposal"]["entries"] == [{"side": "buy", "all": ["close gt ema99"]}]  # kept as sent
