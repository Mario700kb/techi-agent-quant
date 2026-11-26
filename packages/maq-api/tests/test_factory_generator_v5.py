"""v03.4.10 ``techi-generator/5``: the validator's bounds in the contract and the prompt, and the earlier
calls' validation feedback (MOCKED provider only, SYNTHETIC data only; no network, no paid call).

Defect (Campaign-4, production 2026-11-25): techi-generator/4 declared the candidate filters as plain
``integer|null`` and the prompt said only "stricter than the template"; the model proposed 720 / 330 / 450 /
540 minutes and 4 of 5 candidates were refused (the maximum, 180, appeared nowhere in the request). Call 2 got
no word about the refusals.

* parity: every bound the validator enforces (``candidates.allowed_values``) is in the v5 schema (``enum``
  where structured outputs enforce it, ``minimum``/``maximum``/length keywords moved into descriptions by
  the SDK otherwise) and in the ALLOWED_VALUES prompt section; a value at each bound passes the validator,
  a value just outside is refused;
* the provider schema stays inside the documented structured-output limits (no unsupported keyword left,
  optional / union parameter counts equal to v4's and below 24 / 16);
* a fake client: inside the bounds accepted, outside refused; call 2 carries a FEEDBACK block (refused
  problems, accepted ids and rules) and call 1 none; Opus 5.5 and Fable 5.2 (xhigh) both work;
* D-1: v5 sees exactly the v4 research; FEEDBACK holds no out-of-sample, hold-out, trial or backtest datum;
* v2/v3/v4 bytes unchanged (v4 pins below, computed on a3c403e); budget accounting unchanged.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import FactoryCandidate, FactoryGenerationRun
from maq_api.factory import campaign as campaigns
from maq_api.factory import candidates as cands
from maq_api.factory import generator, research
from maq_api.factory.spec import Exits
from maq_api.services import api_agents

from .test_factory_generator import FakeModel, answer, proposal, run
from .test_factory_mtf_campaign import FORBIDDEN, ISO, _db, family_setup, snapshot
from .test_factory_mtf_campaign import prereg as prereg_mtf
from .test_factory_research_models import FABLE, PREMIUM, FableModel, _fake_anthropic

V4, V5 = "techi-generator/4", "techi-generator/5"
TEMPLATE = (
    Path(generator.__file__).resolve().parents[5] / "config/strategies/SF-XAU-M15-MOM-001.v0.4.yaml"
)
# techi-generator/4, computed on techi/v0349-premium a3c403e (the production v03.4.9 source) BEFORE v5
V4_SYSTEM_SHA = {"M5": "81d1d587c82fcba491a7641db61ace5849081909706084cfb107288848404cab",
                 "M15": "8c8f2994f7aec2f485339fb3c87dc27104d8ec0a0177300e3b0ce214daea1c03",  # Campaign-3/4
                 "H1": "c61158bf2ea8d5b0567fe4f8b0a4bf49f51e4c68642d40a9389900b211b4ed0f"}  # fmt: skip
V4_SCHEMA_SHA = "de87b6a44a1d815251b3f0e80fa64db6f64b1a7008c98e77bfaae1d880e8d15c"  # Campaign-3/4
V4_PROVIDER_SCHEMA_SHA = "df618bc87c8e9898737be9a06dbf7d7fa7de7534e98839ba78a2e6ce7f2dab64"
V4_PROMPT_SHA = "cc152521f18492695008896170e8c3719946ec31c95011b2878e6938cb1c7953"
# keywords the provider's structured outputs do not support (build-with-claude/structured-outputs)
UNSUPPORTED = ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "minLength",
               "maxLength", "maxItems", "oneOf", "not", "pattern")  # fmt: skip


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _template() -> dict[str, Any]:
    return dict(yaml.safe_load(TEMPLATE.read_text()))


def _allowed(template: dict[str, Any] | None = None) -> dict[str, Any]:
    bounds = campaigns.day_exit_bounds("M15").model_dump(mode="json")
    return cands.allowed_values(template or _template(), campaigns.PARITY_INDICATORS, bounds, 10)


def _pre(version: str, allowed: dict[str, Any] | None = None) -> dict[str, Any]:
    gen: dict[str, Any] = {"version": version, "timeframe": "M15"}
    if allowed is not None:
        gen["allowed_values"] = allowed
    return {"parity_indicators": campaigns.PARITY_INDICATORS,
            "exit_bounds": campaigns.day_exit_bounds("M15").model_dump(mode="json"),
            "budget": campaigns.Budget().model_dump(mode="json"), "research_snapshot": {"sha256": "0" * 64},
            "generator": gen}  # fmt: skip


def _walk(node: Any) -> Any:
    yield node
    if isinstance(node, dict):
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def _complexity(schema: dict[str, Any]) -> tuple[int, int]:
    """(optional parameters, parameters with a union type) as the provider counts them."""
    optional = union = 0
    for node in _walk(schema):
        if not isinstance(node, dict):
            continue
        if node.get("type") == "object" and "properties" in node:
            req = set(node.get("required") or [])
            optional += sum(1 for k in node["properties"] if k not in req)
            union += sum(
                1
                for v in node["properties"].values()
                if "anyOf" in v or isinstance(v.get("type"), list)
            )
    return optional, union


# --------------------------------------------------------------------------- byte identity (v2/v3: pins file)
def test_the_v4_contract_and_prompt_layout_are_byte_identical_to_v0349(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for tf, digest in V4_SYSTEM_SHA.items():
        assert _sha(generator.system_mtf(tf)) == digest
    assert generator.schema_sha256(V4) == V4_SCHEMA_SHA
    assert _sha(json.dumps(generator.provider_schema(V4), sort_keys=True)) == V4_PROVIDER_SCHEMA_SHA
    assert generator.GENERATOR_VERSION_MTF == V4 and generator.GENERATOR_VERSION_V5 == V5
    context = {"format": "techi-generation-context/3", "items": {"ds:x": 1.5}}
    monkeypatch.setattr(research, "build", lambda _s, _c: {"context": context, "refs": ["ds:x"]})
    monkeypatch.setattr(generator, "candidates_this_call", lambda _s, _c: 10)
    camp = SimpleNamespace(preregistration=_pre(V4), id=1, name="camp")
    prompt, _ctx, _refs = generator.build_prompt(None, camp)  # type: ignore[arg-type]
    assert (
        _sha(prompt) == V4_PROMPT_SHA
        and "ALLOWED_VALUES" not in prompt
        and "FEEDBACK" not in prompt
    )
    assert generator.generator_version(camp) == V4  # type: ignore[arg-type]
    assert _sha(generator.system_prompt(camp)) == V4_SYSTEM_SHA["M15"]  # type: ignore[arg-type]


# --------------------------------------------------------------------------- one source of truth
def test_the_allowed_values_are_the_validator_constants_and_the_template_windows() -> None:
    a = _allowed()
    assert a["filters"] == {"before_break_minutes": [30, 180], "after_open_minutes": [15, 180],
                            "weekend_close_buffer_minutes": [30, 600]}  # fmt: skip
    assert a["exits"] == {
        "stop_loss_atr": [0.5, 5.0],
        "take_profit_atr": [0.5, 10.0],
        "max_bars": [1, 96],
    }
    assert a["indicators"] == {"ids": ["atr14", "ema20", "ema50", "rsi14"], "required": ["atr14"],
                               "min_items": 1, "max_items": 4}  # fmt: skip
    assert a["operands"] == {
        "price": ["open", "high", "low", "close", "ema20", "ema50"],
        "oscillator": ["rsi14"],
    }
    assert a["entries"]["conditions"] == {"min_items": 1, "max_items": cands.MAX_CONDITIONS}
    assert a["price_band_factor"] == list(cands.SCALED_FACTOR) == [0.95, 1.05]
    assert a["candidates_per_answer"] == [1, 10] and a["families"] == list(cands.FAMILIES)
    # a template without a session window: those filters must stay null; no weekend buffer: from 1 minute
    bare = {**_template(), "filters": {"spread_gate": "above_hour_p95"}}
    assert _allowed(bare)["filters"] == {"before_break_minutes": None, "after_open_minutes": None,
                                         "weekend_close_buffer_minutes": [1, 600]}  # fmt: skip
    # the campaign default exit bounds lie inside the strategy format's own limits (assembly never refuses them)
    limits = Exits.model_json_schema()["properties"]
    assert a["exits"]["stop_loss_atr"][1] <= limits["stop_loss_atr"]["maximum"]
    assert a["exits"]["take_profit_atr"][1] <= limits["take_profit_atr"]["anyOf"][0]["maximum"]


def _assembled(c: dict[str, Any], template: dict[str, Any] | None = None) -> list[str]:
    """Every problem the validator reports for one proposal (parser, semantic rules, template assembly)."""
    try:
        cand = cands.AiCandidate.model_validate(c)
    except Exception as exc:  # a format refusal is a refusal
        return [f"format: {exc}"]
    bounds = campaigns.day_exit_bounds("M15").model_dump(mode="json")
    problems = cands.semantic_problems(cand, campaigns.PARITY_INDICATORS, bounds)
    if problems:
        return problems
    _spec, assembly = cands.assemble(template or _template(), cand, strategy_id="SF-XAU-M15-MOM-001-C01-01",
                                     parity=campaigns.PARITY_INDICATORS)  # fmt: skip
    return assembly


def _with(path: str, value: Any) -> dict[str, Any]:
    body = proposal(evidence_refs=["ds:trend_day_share"])
    if path.startswith("filters."):
        body["filters"] = {path.split(".", 1)[1]: value}
    elif path.startswith("exits."):
        body["exits"] = {**body["exits"], path.split(".", 1)[1]: value}
    return body


@pytest.mark.parametrize("path", ["filters.before_break_minutes", "filters.after_open_minutes",
                                  "filters.weekend_close_buffer_minutes", "exits.stop_loss_atr",
                                  "exits.take_profit_atr", "exits.max_bars"])  # fmt: skip
def test_each_numeric_bound_passes_at_its_edges_and_is_refused_just_outside(path: str) -> None:
    group, key = path.split(".")
    lo, hi = _allowed()[group][key]
    step = 1 if isinstance(lo, int) and isinstance(hi, int) else 0.01
    for value in (lo, hi):
        assert _assembled(_with(path, value)) == [], (path, value)
    for value in (lo - step, hi + step):
        assert _assembled(_with(path, value)), (path, value)


def test_every_condition_bound_and_operand_matches_the_validator() -> None:
    a = _allowed()

    def entry(*conds: dict[str, Any]) -> dict[str, Any]:
        return proposal(
            evidence_refs=["ds:trend_day_share"], entries=[{"side": "buy", "all": list(conds)}]
        )

    f_lo, f_hi = a["price_band_factor"]
    for factor, ok in ((f_lo, True), (f_hi, True), (f_lo - 0.01, False), (f_hi + 0.01, False)):
        c = {"op": "gt", "left": "close", "right": {"factor": factor, "of": "ema50"}}
        assert (_assembled(entry(c)) == []) is ok, factor
    r_lo, r_hi = a["rsi14_number_exclusive"]
    for value, ok in ((r_lo, False), (r_lo + 0.5, True), (r_hi - 0.5, True), (r_hi, False)):
        assert (_assembled(entry({"op": "lt", "left": "rsi14", "right": value})) == []) is ok, value
    b_lo, b_hi = a["rsi14_between_inclusive"]
    assert _assembled(entry({"op": "between", "left": "rsi14", "low": b_lo, "high": b_hi})) == []
    assert _assembled(entry({"op": "between", "left": "rsi14", "low": b_lo - 1, "high": b_hi}))
    # the left operands of the enum pass, anything else (atr14, an unknown id) is refused
    for left in a["operands"]["price"]:
        right = "ema50" if left != "ema50" else "close"
        assert _assembled(entry({"op": "gt", "left": left, "right": right})) == [], left
    for left in ("atr14", "vwap"):
        assert _assembled(entry({"op": "gt", "left": left, "right": "close"}))
    n = a["entries"]["conditions"]["max_items"]
    many = [
        {"op": "gt", "left": "close", "right": {"factor": 1 - i / 1000, "of": "ema50"}}
        for i in range(n + 1)
    ]
    assert _assembled(entry(*many[:n])) == [] and _assembled(entry(*many))
    ind = a["indicators"]
    assert _assembled(proposal(evidence_refs=["ds:x1"], indicators=[*ind["ids"], "atr14"]))  # 5 > 4
    assert any("atr14" in p for p in _assembled(proposal(indicators=["ema20", "ema50", "rsi14"])))
    for key, counts in a["text"].items():
        if "min_chars" in counts:
            assert _assembled({**proposal(), key: "x" * (counts["min_chars"] - 1)}), key
            assert _assembled({**proposal(), key: "x" * (counts["max_chars"] + 1)}), key
        else:
            assert _assembled({**proposal(), key: ["abc"] * (counts["max_items"] + 1)}), key


def test_a_template_without_a_session_window_refuses_any_value_and_its_schema_allows_only_null() -> (
    None
):
    bare = {**_template(), "filters": {"spread_gate": "above_hour_p95"}}
    assert _assembled(_with("filters.before_break_minutes", 60), bare)
    schema = cands.contract_v5(_allowed(bare))
    assert schema["$defs"]["AiFilters"]["properties"]["before_break_minutes"]["type"] == "null"


def test_the_v5_schema_and_prompt_carry_every_bound_the_validator_enforces(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a = _allowed()
    pre = _pre(V5, a)
    schema = generator.answer_schema(V5, pre)
    defs = schema["$defs"]
    cand, cond = defs["AiCandidateTf"]["properties"], defs["AiCondition"]["properties"]
    assert cand["indicators"]["items"]["enum"] == a["indicators"]["ids"]
    assert cond["left"]["enum"] == a["operands"]["price"] + a["operands"]["oscillator"]
    assert defs["AiScaled"]["properties"]["of"]["enum"] == a["operands"]["price"]
    assert cond["right"]["anyOf"][1]["enum"] == a["operands"]["price"]
    for key, (lo, hi) in a["filters"].items():
        assert defs["AiFilters"]["properties"][key]["anyOf"][0] == {
            "type": "integer",
            "minimum": lo,
            "maximum": hi,
        }
    ex = defs["AiExitsTf"]["properties"]
    assert (ex["stop_loss_atr"]["minimum"], ex["stop_loss_atr"]["maximum"]) == tuple(
        a["exits"]["stop_loss_atr"]
    )
    assert (
        ex["max_bars"]["anyOf"][0]["maximum"] == 96
        and ex["take_profit_atr"]["anyOf"][0]["maximum"] == 10.0
    )
    # the parser's own model never accepts more than the contract states (the contract only narrows v4's)
    v4 = generator.answer_schema(V4)
    assert set(schema["$defs"]) == set(v4["$defs"])
    for name in v4["$defs"]:
        assert set(defs[name]["properties"]) == set(v4["$defs"][name]["properties"]), name
        assert defs[name].get("required") == v4["$defs"][name].get("required"), name
    # the provider form: only supported keywords left; each moved bound written into a description
    ps = generator.provider_schema(V5, pre)
    for node in _walk(ps):
        if isinstance(node, dict) and "properties" not in node:
            assert not set(node) & set(UNSUPPORTED), node
    text = json.dumps(ps)
    for lo, hi in a["filters"].values():
        assert f"{{minimum: {lo}, maximum: {hi}}}" in text and f"{lo} to {hi}" in text
    for key, (lo, hi) in a["exits"].items():
        assert f"{{minimum: {lo}, maximum: {hi}}}" in text, key
    assert (
        "{exclusiveMinimum: 0, exclusiveMaximum: 100}" in text
        and "{minimum: 0.95, maximum: 1.05}" in text
    )
    assert "{maxItems: 8}" in text and "{maxItems: 4}" in text and "{maxItems: 10}" in text
    # the documented complexity limits (24 optional / 16 union parameters): v5 adds none to v4
    v4_counts = _complexity(generator.provider_schema(V4))
    assert _complexity(ps) == v4_counts and v4_counts[0] <= 24 and v4_counts[1] <= 16
    # the prompt section is rendered from the same record
    context = {"format": "techi-generation-context/3", "items": {"ds:x": 1.5}}
    monkeypatch.setattr(
        research, "build", lambda _s, _c: {"context": context, "refs": ["ds:x", "mr:y"]}
    )
    monkeypatch.setattr(generator, "candidates_this_call", lambda _s, _c: 10)
    monkeypatch.setattr(generator, "feedback", lambda _s, _c: None)
    camp = SimpleNamespace(preregistration=pre, id=1, name="camp")
    prompt, _ctx, _refs = generator.build_prompt(None, camp)  # type: ignore[arg-type]
    section = prompt.split("ALLOWED_VALUES", 1)[1].split("\nANSWER_JSON_SCHEMA = ", 1)[0]
    for key, (lo, hi) in a["filters"].items():
        assert f"- filters.{key}: integer {lo} to {hi} or null" in section
    for key, (lo, hi) in a["exits"].items():
        assert (
            f"- exits.{key}: " in section
            and f"{lo} to {hi}" in section.split(f"- exits.{key}: ", 1)[1]
        )
    for value in (*a["indicators"]["ids"], *a["operands"]["price"], *a["families"], "ds:x", "mr:y"):
        assert value in section, value
    assert (
        "0.95 to 1.05" in section
        and "strictly between 0 and 100" in section
        and "0 <= low < high <= 100" in section
    )
    assert (
        "1 to 8 conditions" in section
        and "1 to 4 of" in section
        and "1 to 10 per answer" in section
    )
    for key, c in a["text"].items():
        assert key in section and str(c.get("max_chars", c.get("max_items"))) in section
    assert (
        "ANSWER_JSON_SCHEMA = " + json.dumps(schema, sort_keys=True, separators=(",", ":"))
        in prompt
    )
    system = generator.system_prompt(camp)  # type: ignore[arg-type]
    assert (
        system == generator.system_v5("M15") and "ALLOWED_VALUES" in system and "FEEDBACK" in system
    )
    assert system.startswith(
        generator.system_mtf("M15").split('- "filters"', 1)[0]
    )  # v4's text first


# --------------------------------------------------------------------------- end to end (mocked provider)
def _v5_campaign(
    make_client: Callable[..., TestClient], **over: Any
) -> tuple[TestClient, dict[str, Any], str]:
    client, _m5, m15_version, data, _ = family_setup(make_client)
    snap = snapshot(client, m15_version, data, "M15")
    approve = over.pop("approve", None)
    with _db(client).session() as db:
        camp = campaigns.create(db, prereg_mtf(m15_version, snap, generator=V5, **over), "op",
                                approved_budget_usd=approve)  # fmt: skip
        g = camp.preregistration["generator"]
        assert g["version"] == V5 and g["allowed_values"] == _allowed()
        assert g["schema_sha256"] == generator.schema_sha256(V5, camp.preregistration)
        assert g["system_prompt_sha256"] == _sha(generator.system_v5("M15"))
    return client, snap, m15_version


OK = {"evidence_refs": ["mr:directional_balance", "ds:trend_day_share"],
      "filters": {"before_break_minutes": 180, "after_open_minutes": 15}}  # fmt: skip
OUTSIDE = {"evidence_refs": ["mr:cost_efficiency"], "filters": {"before_break_minutes": 720},
           "entries": [{"side": "sell", "all": [{"op": "lt", "left": "ema20", "right": "ema50"}]}]}  # fmt: skip


def _research_of(prompt: str) -> Any:
    return json.loads(json.loads(prompt.split("RESEARCH (quoted JSON data) = ", 1)[1]))


def _feedback_of(prompt: str) -> Any:
    marker = "FEEDBACK (quoted JSON data: the validation of this campaign's earlier calls) = "
    return (
        json.loads(json.loads(prompt.split(marker, 1)[1].split("\n", 1)[0]))
        if marker in prompt
        else None
    )


def _leak_free(system: str, prompt: str, snap: dict[str, Any]) -> None:
    decoded = json.dumps(_research_of(prompt), sort_keys=True)
    fb = _feedback_of(prompt)
    decoded += json.dumps(fb, sort_keys=True) if fb is not None else ""
    for marker in FORBIDDEN:
        assert marker not in system + "\n" + prompt + "\n" + decoded, marker
    stamps = ISO.findall(prompt + decoded)
    assert stamps and max(stamps) < snap["source"]["oos_from_utc"]


def test_v5_with_opus_accepts_inside_refuses_outside_and_feeds_the_refusals_back_to_call_2(
    make_client: Callable[..., TestClient],
) -> None:
    client, snap, _v = _v5_campaign(make_client)
    second = proposal(evidence_refs=["mr:horizons"], exits={"stop_loss_atr": 2.0, "take_profit_atr": 4.0},
                      entries=[{"side": "buy", "all": [{"op": "gt", "left": "close", "right": "ema50"}]}])  # fmt: skip
    model = FakeModel(answer(proposal(**OK), proposal(**OUTSIDE)), answer(second))
    out1 = run(client, "camp-3", model)
    assert [c["status"] for c in out1["candidates"]] == ["accepted", "refused"]
    assert out1["candidates"][1]["problems"] == [
        "filters.before_break_minutes: only a value from the template's 30 to 180"
    ]
    system1, prompt1 = model.prompts[0]
    assert system1 == generator.system_v5("M15") and _feedback_of(prompt1) is None
    assert "- filters.before_break_minutes: integer 30 to 180 or null" in prompt1
    _leak_free(system1, prompt1, snap)
    out2 = run(client, "camp-3", model)
    assert model.calls == 2 and [c["status"] for c in out2["candidates"]] == ["accepted"]
    system2, prompt2 = model.prompts[1]
    assert system2 == system1
    fb = _feedback_of(prompt2)
    assert fb["format"] == generator.FEEDBACK_FORMAT and fb["campaign"] == "camp-3"
    [call] = fb["calls"]
    assert (call["call"], call["outcome"], call["proposals"]) == (1, "completed", 2)
    assert call["refused"] == [
        {"position": 2, "family": "pullback", "problems": out1["candidates"][1]["problems"]}
    ]
    [acc] = call["accepted"]
    assert (
        acc["strategy_id"] == out1["candidates"][0]["strategy_id"] and acc["family"] == "pullback"
    )
    assert acc["rules"]["filters"] == OK["filters"] and acc["rules"]["indicators"] == [
        "atr14",
        "ema20",
        "ema50",
        "rsi14",
    ]
    assert acc["rules"]["exits"] == {"stop_loss_atr": 1.5, "take_profit_atr": 2.5, "max_bars": 24}
    _leak_free(system2, prompt2, snap)
    # the research block is the same in both calls; only the feedback line was added
    assert _research_of(prompt1) == _research_of(prompt2)
    lines2 = prompt2.split("\n")
    assert sum(1 for line in lines2 if line.startswith("FEEDBACK")) == 1
    assert "\n".join(line for line in lines2 if not line.startswith("FEEDBACK")) == prompt1
    with _db(client).session() as db:
        r1, r2 = db.scalars(select(FactoryGenerationRun).where(FactoryGenerationRun.kind == "reserved")
                            .order_by(FactoryGenerationRun.id)).all()  # fmt: skip
        assert r1.details["feedback"] is None and r1.details["feedback_sha256"] is None
        assert r2.details["feedback"] == fb and r2.details[
            "feedback_sha256"
        ] == campaigns.canonical_sha(fb)
        assert (
            r1.details["generator_version"] == V5
            and r1.details["binding"]["generator_version"] == V5
        )
        assert (
            r1.details["schema_sha256"] == r1.details["binding"]["schema_sha256"] != V4_SCHEMA_SHA
        )
        assert r1.details["context"]["format"] == "techi-generation-context/3"
        # budget accounting is unchanged: the estimate is the same formula over the (longer) request
        camp = campaigns.get(db, "camp-3")
        schema_chars = len(json.dumps(generator.provider_schema(V5, camp.preregistration)))
        assert r2.cost_usd == pytest.approx(generator.estimate_usd(
            camp.preregistration, len(system2) + len(prompt2) + schema_chars, 12_000))  # fmt: skip
        state = campaigns.budget_state(db, camp)
        assert (state["calls_used"], state["candidates_accepted"]) == (2, 2)
        assert state["usd_spent"] == pytest.approx(
            2 * (9000 * 4 + 3000 * 20) / 1e6
        )  # the legacy basis prices
        accepted = db.scalars(
            select(FactoryCandidate).where(FactoryCandidate.status == "accepted")
        ).all()
        assert {c.research["generator_version"] for c in accepted} == {V5}
    with pytest.raises(generator.GenerationError, match="generation calls"):
        run(
            client, "camp-3", model
        )  # MAX_CALLS unchanged: a third call is refused before any reservation


def test_v5_with_fable_xhigh_and_the_fake_anthropic_client_sends_the_v5_contract(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, snap, _v = _v5_campaign(
        make_client, model=FABLE, effort="xhigh", budget=PREMIUM, approve=6.0
    )
    with _db(client).session() as db:
        camp = campaigns.get(db, "camp-3")
        pv = generator.preview(db, camp)
        pre = camp.preregistration
        db.rollback()
    assert (
        pv["generator_version"] == V5
        and pv["effort"] == "xhigh"
        and pv["request"]["max_tokens"] == 64_000
    )
    schema = pv["request"]["output_config"]["format"]["schema"]
    assert schema == generator.provider_schema(
        V5, pre
    ) and "{minimum: 30, maximum: 180}" in json.dumps(schema)
    # the real call function on a fake Anthropic client: ONE streamed request, exactly the previewed one
    seen = _fake_anthropic(monkeypatch, FABLE)
    api_agents.claude_structured_completion("k", FABLE, 900, max_tokens=64_000, schema=schema, effort="xhigh",
                                            stream=True, usage_details=True)(pv["request"]["system"],
                                                                             pv["request"]["messages"][0]["content"])  # fmt: skip
    [kwargs] = seen["stream"]
    assert hashlib.sha256(generator.canonical_request(kwargs)).hexdigest() == pv["request_sha256"]
    model = FableModel(answer(proposal(**OK), proposal(**OUTSIDE)))
    out = generator.generate(_db(client).session, "camp-3", model, "op")
    assert [c["status"] for c in out["candidates"]] == ["accepted", "refused"]
    assert out["model_check"]["mismatch"] is False and out["model_check"]["effort"] == "xhigh"
    assert out["cost_usd"] == pytest.approx((9000 * 8 + 3000 * 40) / 1e6)
    with _db(client).session() as db:
        res = db.scalars(
            select(FactoryGenerationRun).where(FactoryGenerationRun.kind == "reserved")
        ).one()
        assert res.details["model_request"]["request_sha256"] == pv["request_sha256"]
        assert res.cost_usd <= 6.0 / 2 + 1e-9
        pv2 = generator.preview(db, campaigns.get(db, "camp-3"))
        db.rollback()
    fb = _feedback_of(pv2["request"]["messages"][0]["content"])
    assert fb["calls"][0]["refused"][0]["problems"] == [
        "filters.before_break_minutes: only a value from the template's 30 to 180"
    ]
    _leak_free(pv2["request"]["system"], pv2["request"]["messages"][0]["content"], snap)


def test_v5_sees_exactly_the_v4_research_and_its_feedback_reads_no_trial_or_result(
    make_client: Callable[..., TestClient],
) -> None:
    """D-1 for v5: the same IS-only research block as v4; the feedback is read from candidate and generation
    rows only, so a trial with out-of-sample results recorded between the calls never reaches the request."""
    from .test_factory_market_research import _ready_with_lessons
    from .test_factory_mtf_campaign import fake_campaign, ready_template

    client, m5_version, data, m5_base = _ready_with_lessons(
        make_client
    )  # records an M5 trial with OOS runs
    fake_campaign(client, m5_version, m5_base["dataset"], "camp-1", 60)
    fake_campaign(client, m5_version, m5_base["dataset"], "camp-2", 60)
    m15_version, _m15_base = ready_template(client, data)
    snap = snapshot(client, m15_version, data, "M15")
    with _db(client).session() as db:
        campaigns.create(db, prereg_mtf(m15_version, snap, name="camp-4x"), "op")
        campaigns.create(db, prereg_mtf(m15_version, snap, name="camp-5x", generator=V5), "op")
    with _db(client).session() as db:
        pv4 = generator.preview(db, campaigns.get(db, "camp-4x"))
        pv5 = generator.preview(db, campaigns.get(db, "camp-5x"))
        db.rollback()
    r4, r5 = (_research_of(p["request"]["messages"][0]["content"]) for p in (pv4, pv5))
    assert r5 == {**r4, "campaign": "camp-5x"}
    assert pv4["request"]["system"] == generator.system_mtf("M15") != pv5["request"]["system"]
    model = FakeModel(answer(proposal(**OK), proposal(**OUTSIDE)))
    run(client, "camp-5x", model)
    # an out-of-sample result recorded after call 1 (as a backtest of the accepted candidate would be)
    from .test_factory_trial_record import raw, record, trial_file

    recorded = record(client, m5_version, raw(trial_file(m5_version, m5_base, seed=7)))
    assert recorded  # a backtest trial row with out-of-sample runs now exists
    with _db(client).session() as db:
        pv = generator.preview(db, campaigns.get(db, "camp-5x"))
        db.rollback()
    prompt = pv["request"]["messages"][0]["content"]
    fb = _feedback_of(prompt)
    assert fb is not None and set(fb) == {"format", "campaign", "content", "calls"}
    text = json.dumps(fb)
    for word in (
        "out_of_sample",
        "oos",
        "holdout",
        "verdict",
        "trial",
        "sharpe",
        "dsr",
        "net",
        "drawdown",
    ):
        assert word not in text.lower().replace("no backtest result", ""), word
    assert not re.search(r"\b[0-9a-f]{64}\b", text) and not ISO.findall(text)
    _leak_free(pv["request"]["system"], prompt, snap)
    import inspect

    source = inspect.getsource(generator.feedback) + inspect.getsource(generator._rules)
    assert (
        "FactoryTrial" not in source
        and "campaign_results" not in source
        and "lifecycle." not in source
    )


def test_frozen_allowed_values_that_no_longer_match_the_validator_refuse_the_call(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _snap, _v = _v5_campaign(make_client)
    monkeypatch.setattr(
        cands, "FILTER_MAX_MINUTES", {**cands.FILTER_MAX_MINUTES, "before_break_minutes": 240}
    )
    model = FakeModel(answer(proposal(**OK)))
    with pytest.raises(generator.GenerationError, match="allowed_values differ"):
        run(client, "camp-3", model)
    assert model.calls == 0
    with _db(client).session() as db:
        assert (
            db.scalars(select(FactoryGenerationRun)).first() is None
        )  # nothing reserved, nothing paid


def test_a_v5_contract_without_frozen_allowed_values_is_refused() -> None:
    with pytest.raises(generator.GenerationError, match="allowed_values"):
        generator.answer_schema(V5, _pre(V5))
    broken = copy.deepcopy(_allowed())
    broken["format"] = "x"
    with pytest.raises(generator.GenerationError, match="allowed_values"):
        generator.answer_schema(V5, _pre(V5, broken))


def test_the_feedback_is_bounded() -> None:
    long = SimpleNamespace(position=1, status="refused", research={"family": "momentum"}, problems=["p" * 900] * 9,
                           strategy_id=None, spec=None)  # fmt: skip

    class Session:
        def scalars(self, query: Any) -> Any:
            text = str(query)
            if "factory_candidates" in text:
                return [long] * 10
            return [SimpleNamespace(id=1, kind="reserved", reservation_slot=1, reservation_id=None, details={}),
                    SimpleNamespace(id=2, kind="completed", reservation_slot=None, reservation_id=1,
                                    details={"proposals": 10})]  # fmt: skip

    camp = SimpleNamespace(preregistration=_pre(V5, _allowed()), id=1, name="camp")
    fb = generator.feedback(Session(), camp)  # type: ignore[arg-type]
    assert (
        fb is not None
        and len(json.dumps(fb, sort_keys=True, separators=(",", ":")))
        <= generator.MAX_FEEDBACK_BYTES
    )
    item = fb["calls"][0]["refused"][0]
    assert len(item["problems"]) <= generator.FEEDBACK_PROBLEMS and all(len(p) <= generator.FEEDBACK_TEXT
                                                                         for p in item["problems"])  # fmt: skip


def test_a_v4_campaign_keeps_its_body_and_gets_no_allowed_values_or_feedback(
    make_client: Callable[..., TestClient],
) -> None:
    client, _m5, m15_version, data, _ = family_setup(make_client)
    snap = snapshot(client, m15_version, data, "M15")
    with _db(client).session() as db:
        camp = campaigns.create(db, prereg_mtf(m15_version, snap), "op")
        assert set(camp.preregistration["generator"]) == {"version", "timeframe", "bar_minutes", "bars_basis",
                                                          "research_format", "strategy_format", "bars_sha256",
                                                          "system_prompt_sha256", "schema_sha256"}  # fmt: skip
        assert camp.preregistration["generator"]["schema_sha256"] == V4_SCHEMA_SHA
    model = FakeModel(answer(proposal(**OK)), answer(proposal(**OUTSIDE)))
    run(client, "camp-3", model)
    run(client, "camp-3", model)
    for _system, prompt in model.prompts:
        assert "FEEDBACK" not in prompt and "ALLOWED_VALUES" not in prompt
    with _db(client).session() as db:
        for r in db.scalars(
            select(FactoryGenerationRun).where(FactoryGenerationRun.kind == "reserved")
        ):
            assert "feedback" not in r.details and r.details["schema_sha256"] == V4_SCHEMA_SHA


def _jsonb_order(value: Any) -> Any:
    """PostgreSQL JSONB key order: shorter keys first, then bytewise (what a stored pre-registration returns)."""
    if isinstance(value, dict):
        return {
            k: _jsonb_order(value[k])
            for k in sorted(value, key=lambda k: (len(k.encode()), k.encode()))
        }
    if isinstance(value, list):
        return [_jsonb_order(v) for v in value]
    return value


def test_the_request_is_byte_identical_from_memory_and_from_a_jsonb_stored_pre_registration() -> (
    None
):
    # v03.4.11 (Campaign-5, 2026-11-26): campaign-preview (in memory) and generate (pre-registration read back
    # from PostgreSQL JSONB) rendered ALLOWED_VALUES lines in different orders, so the approved request sha
    # differed from the request about to be sent. allowed_of() now returns the record in canonical order.
    a = _allowed()
    memory, stored = _pre(V5, a), _jsonb_order(json.loads(json.dumps(_pre(V5, a))))
    assert list(stored["generator"]["allowed_values"]) != list(
        memory["generator"]["allowed_values"]
    )
    assert generator.allowed_of(memory) == generator.allowed_of(stored)
    assert json.dumps(generator.allowed_of(memory)) == json.dumps(generator.allowed_of(stored))
    refs = ["ds:a", "mr:b"]
    assert generator.allowed_values_section(generator.allowed_of(memory), refs) == \
        generator.allowed_values_section(generator.allowed_of(stored), refs)  # fmt: skip
    assert json.dumps(generator.provider_schema(V5, memory), sort_keys=False) == \
        json.dumps(generator.provider_schema(V5, stored), sort_keys=False)  # fmt: skip
