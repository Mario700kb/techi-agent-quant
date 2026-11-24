"""v03.4.2 generator contract (operator decision 2026-11-24), MOCKED provider only, SYNTHETIC fixtures.

The first real call of campaign-1 returned five candidates whose "entries" was not a list: the prompt
never described the contract. These tests prove the complete contract locally before another paid
request: the JSON Schema is generated from the parser's own models and sent with the request; a
complete synthetic answer validates against the schema AND the parser; every kind of violation is
refused with its reason; the original response and every raw proposal are kept (also when parsing
fails); a generator change is an explicit recorded event; the structured-output call sends the schema.

Every candidate here is a SYNTHETIC TEST FIXTURE: it lives only in the test database and is never a
production research candidate."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import jsonschema
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import FactoryCandidate, FactoryCandidateEvent, FactoryGenerationRun
from maq_api.factory import campaign as campaigns
from maq_api.factory import campaign_results as cr
from maq_api.factory import candidates as cands
from maq_api.factory import dynamic_registry, generator
from maq_api.services import api_agents
from maq_api.services.api_agents import ApiCall

from .test_factory_generator import FakeModel, run, setup_campaign

SYN = "SYNTHETIC TEST FIXTURE"
PARITY = {"ema20": {}, "ema50": {}, "rsi14": {}, "atr14": {}}
BOUNDS = {"stop_loss_atr": (0.5, 5.0), "take_profit_atr": (0.5, 10.0), "max_bars": (1, 288)}
REF = "ds:trend_share_ema20_above_ema50"


def cond(op: str, left: str, right: Any = None, **kw: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"op": op, "left": left}
    if right is not None:
        out["right"] = right
    out.update(kw)
    return out


def synthetic(
    family: str, entries: list[dict[str, Any]], exits: dict[str, Any], **over: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "family": family,
        "hypothesis": f"{SYN}: {family} hypothesis used only to test the response contract.",
        "rationale": f"{SYN}: rationale text that only exercises the parser and the validation rules.",
        "regime_assumptions": ["synthetic regime"], "indicator_selection": f"{SYN}: indicator selection",
        "evidence_refs": [REF], "known_limitations": ["synthetic only"],
        "indicators": ["ema20", "ema50", "rsi14", "atr14"], "entries": entries, "exits": exits,
    }  # fmt: skip
    body.update(over)
    return body


def complete_answer() -> dict[str, Any]:
    """Five SYNTHETIC candidates that together use every part of the grammar."""
    return {"candidates": [
        # BUY only, several conditions, a scaled band, ge
        synthetic("trend_following", [{"side": "buy", "all": [
            cond("gt", "ema20", "ema50"), cond("ge", "close", {"factor": 1.001, "of": "ema20"}),
            cond("gt", "rsi14", 55)]}], {"stop_loss_atr": 1.5, "take_profit_atr": 3.0, "max_bars": 48}),
        # SELL only, le, lt against a number, take profit null with a time limit, filters
        synthetic("momentum", [{"side": "sell", "all": [
            cond("lt", "ema20", "ema50"), cond("le", "close", "ema20"), cond("lt", "rsi14", 40)]}],
            {"stop_loss_atr": 2.0, "take_profit_atr": None, "max_bars": 24},
            filters={"before_break_minutes": 60, "after_open_minutes": 30, "weekend_close_buffer_minutes": 120}),
        # BUY and SELL (one entry per side), between
        synthetic("mean_reversion", [
            {"side": "buy", "all": [cond("between", "rsi14", low=20, high=30), cond("gt", "close", "ema50")]},
            {"side": "sell", "all": [cond("between", "rsi14", low=70, high=80), cond("lt", "close", "ema50")]}],
            {"stop_loss_atr": 1.0, "take_profit_atr": 1.5, "max_bars": 12}),
        # volatility through a price band (high against a factor of low), eight conditions
        synthetic("volatility_filtered", [{"side": "buy", "all": [
            cond("gt", "high", {"factor": 1.002, "of": "low"}), cond("gt", "close", "open"),
            cond("gt", "ema20", "ema50"), cond("gt", "close", "ema20"), cond("gt", "rsi14", 50),
            cond("lt", "rsi14", 75), cond("gt", "low", {"factor": 0.995, "of": "ema50"}),
            cond("ge", "high", "ema20")]}], {"stop_loss_atr": 2.5, "take_profit_atr": 5.0, "max_bars": None}),
        # a smaller indicator set (ema50 + atr14), breakout through a band
        synthetic("breakout", [{"side": "sell", "all": [
            cond("lt", "close", {"factor": 0.998, "of": "ema50"}), cond("lt", "high", "open")]}],
            {"stop_loss_atr": 3.0, "take_profit_atr": 6.0, "max_bars": 96}, indicators=["ema50", "atr14"]),
    ]}  # fmt: skip


def answer_text(answer: dict[str, Any]) -> str:
    return json.dumps(answer)


# --------------------------------------------------------------------------- the schema
def _objects(node: Any) -> list[dict[str, Any]]:
    out = []
    if isinstance(node, dict):
        if node.get("type") == "object":
            out.append(node)
        for v in node.values():
            out += _objects(v)
    elif isinstance(node, list):
        for v in node:
            out += _objects(v)
    return out


def test_the_schema_is_generated_from_the_parser_models() -> None:
    schema = generator.answer_schema()
    assert schema == cands.AiAnswerContract.model_json_schema()  # no handwritten copy
    one = cands.AiCandidate.model_json_schema()
    defs = schema["$defs"]
    assert (
        defs["AiCandidate"]["properties"] == one["properties"]
        and defs["AiCandidate"]["required"] == one["required"]
    )
    assert set(schema["properties"]) == set(cands.AiAnswer.model_fields) == {"candidates"}
    assert all(
        o.get("additionalProperties") is False for o in _objects(schema)
    )  # unknown fields rejected
    assert defs["AiCandidate"]["properties"]["entries"]["type"] == "array"
    assert defs["AiEntry"]["required"] == ["side", "all"]
    assert defs["AiEntry"]["properties"]["side"]["enum"] == ["buy", "sell"]
    assert defs["AiCondition"]["properties"]["op"]["enum"] == ["gt", "lt", "ge", "le", "between"]
    assert generator.schema_sha256() == campaigns.canonical_sha(schema)
    provider = generator.provider_schema()
    assert all(o.get("additionalProperties") is False for o in _objects(provider))
    unsupported = {
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "multipleOf",
        "maxItems",
        "default",
    }
    assert not [
        k
        for o in _objects(provider)
        for p in o.get("properties", {}).values()
        for k in p
        if k in unsupported
    ]


def test_a_complete_synthetic_answer_validates_against_the_schema_and_the_parser() -> None:
    answer = complete_answer()
    jsonschema.validate(answer, generator.answer_schema())
    jsonschema.validate(answer, generator.provider_schema())
    proposals = generator.parse(answer_text(answer))
    assert len(proposals) == 5
    sides = []
    for p in proposals:
        c = cands.AiCandidate.model_validate(p)
        assert cands.semantic_problems(c, PARITY, BOUNDS) == [], c.family
        sides.append(tuple(e.side for e in c.entries))
    assert ("buy",) in sides and ("sell",) in sides and ("buy", "sell") in sides
    used: set[str] = set()
    for p in proposals:
        for e in p["entries"]:
            for y in e["all"]:
                x = cands.AiCondition.model_validate(y)
                used.add(x.left)
                if isinstance(x.right, str):
                    used.add(x.right)
                elif isinstance(x.right, cands.AiScaled):
                    used.add(x.right.of)
    assert {"ema20", "ema50", "rsi14", "open", "high", "low", "close"} <= used


BASE = complete_answer()["candidates"][0]


def _mutated(change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    c = copy.deepcopy(BASE)
    change(c)
    return c


CASES = [
    ("missing required field", lambda c: c.pop("rationale"), "format: rationale"),
    ("invalid field type", lambda c: c["exits"].update(stop_loss_atr="two"), "format: exits.stop_loss_atr"),
    ("unknown candidate field", lambda c: c.update(risk={"risk_per_trade": 0.02}), "format: risk"),
    ("unknown nested field", lambda c: c["exits"].update(trailing=True), "format: exits.trailing"),
    ("unknown condition field", lambda c: c["entries"][0]["all"][0].update(note="x"), "format: entries.0.all.0"),
    ("invalid operator", lambda c: c["entries"][0]["all"][0].update(op="eq"), "format: entries.0.all.0.op"),
    ("entries as an object (the first real answer)", lambda c: c.update(entries={"buy": {"all": c["entries"][0]["all"]}}),
     "format: entries: Input should be a valid list"),
    ("entry without side", lambda c: c["entries"][0].pop("side"), "format: entries.0.side"),
    ("invalid family", lambda c: c.update(family="arbitrage"), "format: family"),
]  # fmt: skip


@pytest.mark.parametrize(("label", "change", "expected"), CASES, ids=[c[0] for c in CASES])
def test_every_contract_violation_is_refused_by_schema_and_parser(
    label: str, change: Any, expected: str
) -> None:
    bad = _mutated(change)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"candidates": [bad]}, generator.answer_schema())
    with pytest.raises(Exception) as excinfo:
        cands.AiCandidate.model_validate(bad)
    problems = [
        f"format: {'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in excinfo.value.errors()
    ]  # type: ignore[attr-defined]
    assert any(p.startswith(expected) for p in problems), (label, problems)


def test_semantic_rules_the_schema_cannot_express_are_refused_by_the_parser() -> None:
    def problems(change: Callable[[dict[str, Any]], None]) -> list[str]:
        return cands.semantic_problems(
            cands.AiCandidate.model_validate(_mutated(change)), PARITY, BOUNDS
        )

    assert any("between is allowed only on rsi14" in p for p in problems(
        lambda c: c["entries"][0]["all"].__setitem__(0, cond("between", "ema20", low=1, high=2))))  # fmt: skip
    assert any(
        "absolute levels" in p
        for p in problems(lambda c: c["entries"][0]["all"][0].update(right=3500))
    )
    assert any(
        "parity allow-list" in p
        for p in problems(lambda c: c.update(indicators=["ema20", "atr14", "sma50"]))
    )
    assert any(
        "stop_loss_atr outside" in p
        for p in problems(lambda c: c["exits"].update(stop_loss_atr=9.0))
    )


@pytest.mark.parametrize("text", ["not json {", '{"candidates": [}', '{"candidates": []}', '{"answer": []}',
                                  json.dumps({"candidates": [BASE] * 11}), '[{"candidates": []}]'])  # fmt: skip
def test_a_malformed_answer_is_refused_as_a_whole(text: str) -> None:
    with pytest.raises(generator.GenerationError):
        generator.parse(text)


# --------------------------------------------------------------------------- end to end (mocked)
def _rows(client: TestClient, model: Any) -> list[Any]:
    with client.app.state.context.database.session() as s:  # type: ignore[attr-defined]
        out = list(s.scalars(select(model).order_by(model.id)))
        s.expunge_all()
        return out


def test_the_mocked_workflow_runs_from_the_serialized_request_to_the_freeze(
    make_client: Callable[..., TestClient],
) -> None:
    client, _version, name = setup_campaign(make_client)  # ai_research: excluded
    answer = complete_answer()
    dup = copy.deepcopy(answer["candidates"][0])  # exact duplicate of candidate 1
    same_rules = copy.deepcopy(
        answer["candidates"][0]
    )  # same rules, other words: semantic duplicate
    same_rules["hypothesis"] = f"{SYN}: the same rules described with other words."
    frozen = _mutated(
        lambda c: c.update(entries=[{"side": "buy", "all": [cond("lt", "rsi14", 30)]}])
    )
    frozen["exits"] = {
        "stop_loss_atr": 1.2,
        "take_profit_atr": 2.4,
        "max_bars": 10,
        "risk_per_trade": 0.05,
    }
    answer["candidates"] = [*answer["candidates"][:3], dup, same_rules, frozen]
    text = answer_text(answer)
    model = FakeModel(text)
    out = run(client, name, model)
    system, prompt = model.prompts[0]
    assert (
        "ANSWER_JSON_SCHEMA = "
        + json.dumps(generator.answer_schema(), sort_keys=True, separators=(",", ":"))
        in prompt
    )
    assert (
        '"entries" is a LIST of entry objects' in system
        and "MAX_CANDIDATES_THIS_CALL = 8" in prompt
    )
    statuses = [c["status"] for c in out["candidates"]]
    assert statuses == ["accepted", "accepted", "accepted", "refused", "refused", "refused"]
    assert any("equivalent" in p for p in out["candidates"][3]["problems"])
    assert any("equivalent" in p for p in out["candidates"][4]["problems"])
    assert any("exits.risk_per_trade" in p for p in out["candidates"][5]["problems"])
    gens = _rows(client, FactoryGenerationRun)
    reservation, outcome = gens[0], gens[1]
    assert reservation.details["generator_version"] == generator.GENERATOR_VERSION
    assert reservation.details["schema_sha256"] == generator.schema_sha256()
    assert (
        reservation.details["structured_output"] is True
        and reservation.details["candidates_this_call"] == 8
    )
    d = outcome.details
    assert (
        d["response_text"] == text and d["response_truncated"] is False
    )  # the complete original response
    assert (
        d["parse_outcome"] == "parsed 6 proposal(s)"
        and d["generator_version"] == generator.GENERATOR_VERSION
    )
    assert (
        d["schema_sha256"] == generator.schema_sha256()
        and d["prompt_sha256"] == reservation.details["prompt_sha256"]
    )
    rows = _rows(client, FactoryCandidate)
    assert [r.research["proposal"] for r in rows] == answer[
        "candidates"
    ]  # every proposal, refused ones too
    assert all(SYN in r.research["proposal"]["hypothesis"] for r in rows)
    db = client.app.state.context.database  # type: ignore[attr-defined]
    with db.session() as s:
        dynamic_registry.register_campaign(s, name, "op")
        campaigns.freeze(s, campaigns.get(s, name), "op")
        cr.take_snapshot(s, name, "enginetest0000", "op")
        snap = cr.snapshot_of(s, name)["snapshot"]
    ctx = snap["research_sources"]["generation_contexts"][0]
    assert (
        ctx["generator_version"] == generator.GENERATOR_VERSION
        and ctx["schema_sha256"] == generator.schema_sha256()
    )
    assert ctx["structured_output"] is True and len(snap["candidates"]) == 3
    assert (
        snap["research_sources"]["ai_research"] == "excluded"
        and snap["research_sources"]["ai_research_refs"] == []
    )
    body = client.get("/api/v1/factory/research").json()
    refused = [c for c in body["candidates"] if c["status"] == "refused"]
    assert all(
        c["hypothesis"] and SYN in c["hypothesis"] for c in refused
    )  # a refused proposal stays reviewable
    assert "response_text" not in json.dumps(
        body
    )  # the raw response is never served by the research API


# --------------------------------------------------------------------------- raw response persistence
@pytest.mark.parametrize(("text", "meta", "expected"), [
    ("not json {", {"finish_reason": "end_turn"}, "failed: the answer is not one JSON object"),
    ('{"candidates": [{"family": "trend', {"finish_reason": "max_tokens"}, "failed: the answer was cut off"),
    ("", {"finish_reason": "refusal"}, "failed: the model declined"),
])  # fmt: skip
def test_the_original_response_is_kept_when_parsing_fails(
    make_client: Callable[..., TestClient], text: str, meta: dict[str, Any], expected: str
) -> None:
    client, _version, name = setup_campaign(make_client)

    def provider(system: str, prompt: str) -> ApiCall:
        return ApiCall(text, "claude-opus-5-5", {"prompt_tokens": 9000, "completion_tokens": 3000},
                       {**meta, "response_id": "msg_synthetic", "request_id": "req_synthetic"})  # fmt: skip

    out = run(client, name, provider)  # type: ignore[arg-type]
    assert out["kind"] == "failed" and out["candidates"] == []
    outcome = _rows(client, FactoryGenerationRun)[1]
    assert outcome.details["response_text"] == text and outcome.details["parse_outcome"].startswith(
        expected
    )
    assert (
        outcome.details["response_id"] == "msg_synthetic"
        and outcome.details["request_id"] == "req_synthetic"
    )
    assert outcome.cost_usd == pytest.approx(
        (9000 * 4 + 3000 * 20) / 1e6
    )  # actual usage, not the estimate


def test_the_response_survives_a_failure_while_recording(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _version, name = setup_campaign(make_client)
    text = answer_text(complete_answer())

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("database went away")

    monkeypatch.setattr(generator, "record", broken)
    with pytest.raises(generator.GenerationError, match="response is kept"):
        run(client, name, FakeModel(text))
    gens = _rows(client, FactoryGenerationRun)
    assert [g.kind for g in gens] == ["reserved", "failed"] and gens[1].details[
        "response_text"
    ] == text
    with client.app.state.context.database.session() as s:  # type: ignore[attr-defined]
        assert campaigns.budget_state(s, campaigns.get(s, name))["pending_reservations"] == []


# --------------------------------------------------------------------------- generator change
def test_a_new_generator_version_needs_an_explicit_recorded_change(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _version, name = setup_campaign(make_client)
    monkeypatch.setattr(generator, "GENERATOR_VERSION", generator.LEGACY_GENERATOR_VERSION)
    bad = complete_answer()
    bad["candidates"][0]["entries"] = {"buy": bad["candidates"][0]["entries"][0]}
    run(
        client, name, FakeModel(answer_text({"candidates": [bad["candidates"][0]]}))
    )  # call 1, old contract
    monkeypatch.undo()
    before = [(g.id, g.kind, g.details) for g in _rows(client, FactoryGenerationRun)]
    second = FakeModel(answer_text(complete_answer()))
    with pytest.raises(generator.GenerationError, match="record the change"):
        run(client, name, second)
    assert second.calls == 0  # nothing was sent
    db = client.app.state.context.database  # type: ignore[attr-defined]
    with db.session() as s:
        with pytest.raises(generator.GenerationError, match="reason"):
            generator.record_generator_change(s, campaigns.get(s, name), "short", "op")
        ev = generator.record_generator_change(
            s, campaigns.get(s, name), "the prompt did not describe the contract", "op"
        )
    assert (
        ev["from"] == [generator.LEGACY_GENERATOR_VERSION]
        and ev["to"] == generator.GENERATOR_VERSION
    )
    assert ev["earlier_calls"][0]["prompt_sha256"] == before[0][2]["prompt_sha256"]
    out = run(client, name, second)
    assert second.calls == 1 and [c["status"] for c in out["candidates"]].count("accepted") == 5
    after = [(g.id, g.kind, g.details) for g in _rows(client, FactoryGenerationRun)]
    assert after[:2] == before  # the first call is untouched
    with db.session() as s:
        evs = list(
            s.scalars(
                select(FactoryCandidateEvent).where(
                    FactoryCandidateEvent.event == "generator_change"
                )
            )
        )
        assert len(evs) == 1
        with pytest.raises(generator.GenerationError, match="2 generation calls"):
            generator.reserve(s, campaigns.get(s, name))  # no third call
    body = client.get("/api/v1/factory/research").json()
    gen = body["campaigns"][0]["generator"]
    assert [c["version"] for c in gen["calls"]] == ["techi-generator/1", "techi-generator/2"]
    assert gen["change"]["to"] == "techi-generator/2"


# --------------------------------------------------------------------------- provider call and instructions
def test_the_structured_call_sends_the_contract_and_keeps_the_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    class FakeMessages:
        def create(self, **kwargs: Any) -> Any:
            seen.update(kwargs)
            return SimpleNamespace(id="msg_1", _request_id="req_1", stop_reason="max_tokens", model="claude-opus-5-5",
                                   content=[SimpleNamespace(type="text", text='{"candidates": [')],
                                   usage=SimpleNamespace(input_tokens=10, output_tokens=20))  # fmt: skip

    class FakeClient:
        def __init__(self, **kwargs: Any) -> None:
            seen["client"] = kwargs
            self.messages = FakeMessages()

    import anthropic

    monkeypatch.setattr(anthropic, "Anthropic", FakeClient)
    schema = generator.provider_schema()
    call = api_agents.claude_structured_completion(
        "k", "claude-opus-5-5", 300, max_tokens=12000, schema=schema
    )("s", "p")
    assert seen["output_config"] == {"format": {"type": "json_schema", "schema": schema}}
    assert seen["client"]["max_retries"] == 0 and seen["max_tokens"] == 12000
    assert call.meta == {
        "finish_reason": "max_tokens",
        "response_id": "msg_1",
        "request_id": "req_1",
        "structured_output": True,
    }
    assert call.text == '{"candidates": ['  # a cut-off answer is returned, never dropped


def test_the_instructions_are_cost_aware_and_the_estimate_conservative() -> None:
    system = generator.SYSTEM
    for phrase in ("cost-aware", "selective entries", "unnecessary turnover", "no minimum or maximum number of trades",
                   "against spread and slippage", "across market regimes", "XAUUSD on M5 bars (scalping and intraday)"):  # fmt: skip
        assert phrase in system, phrase
    assert "Diversity:" in system and "never force a family" in system
    assert set(campaigns.PARITY_INDICATORS) == {
        "ema20",
        "ema50",
        "rsi14",
        "atr14",
    }  # no new indicator
    # measured on the real request: 9 829 input tokens with the schema for 14 313 + 5 564 characters
    assert generator.estimate_usd("claude-opus-5-5", 14_313 + 5_564, 0) >= 9_829 * 4 / 1e6
    assert generator.TOKENS_PER_CANDIDATE * 8 <= 12_000 < generator.TOKENS_PER_CANDIDATE * 9
