"""v03.4.9 research-model registry: configurable generator models (MOCKED provider only; no network).

* the registry (``factory/research_models.yaml``): validated, fail closed, the frozen legacy basis pinned;
* the pre-registration: the model must be a verified entry (not a name pattern), effort optional and bounded,
  the hard budget ceilings never raised, a ``model_profile`` snapshot that later registry edits never change;
* byte identity: bodies without the new fields are exactly the 4efead0 bodies (pinned shas computed on the
  extracted 4efead0 tree), requests without effort exactly the earlier request;
* the request: effort only when pre-registered, never thinking / sampling / tools / tool_choice / prefill;
  a fake Anthropic client proves the call (create or stream) is ONE request with max_retries 0;
* budget and accounting from the snapshot (estimate, reservation, single-call worst case, cache tokens,
  thinking tokens, the served model checked against the pre-registered one);
* independence from the live AI scheduler (its models and ``services.ai_costs`` prices).
"""

from __future__ import annotations

import ast
import hashlib
import io
import json
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from maq_api.db.models import FactoryCampaign, FactoryGenerationRun
from maq_api.factory import campaign as campaigns
from maq_api.factory import campaign_results, evidence, generator
from maq_api.factory import research_models as rm
from maq_api.services import ai_costs, api_agents, providers
from maq_api.services.api_agents import ApiCall

from .test_factory_generator import answer, prereg, proposal, rows, setup_campaign
from .test_factory_mtf_campaign import _db, family_setup, snapshot
from .test_factory_mtf_campaign import prereg as prereg_v4

SRC = Path(generator.__file__).resolve().parent
FABLE = "claude-fable-5-2"
OPUS = "claude-opus-5-5"
# computed with the extracted 4efead0 tree (work/premium-v0349/byte_identity_proof.py, synthetic case
# "m5-legacy-defaults"): the stored body of a default pre-registration before the registry existed
LEGACY_M5_BODY_SHA = "1afc5e4840e910f4a2bcdff9625ac52cc91e94d25c52c6b1d8bd0b8238ba25b9"
# Campaign-3 (work/campaign3-iso, frozen): system 5 551 + prompt 61 309 + schema 5 594 characters
C3_CHARS = 5551 + 61309 + 5594
LEGACY_KEYS = {"account_type", "ai_research", "budget", "exit_bounds", "format", "gates", "holdout_selection",
               "instrument", "model", "name", "parity_indicators", "planned_runs_max", "prior_runs_at_creation",
               "program", "provider", "research_context", "server", "template_version_id", "trial_count_method"}  # fmt: skip


# --------------------------------------------------------------------------- helpers
class _Result:
    def __init__(self) -> None:
        self.items: list[Any] = []

    def first(self) -> Any:
        return None

    def __iter__(self) -> Any:
        return iter(self.items)


class FakeSession:
    """Answers ``campaign.create``'s queries without a database (as byte_identity_proof.py does)."""

    def __init__(self, program: str, timeframe: str = "M5") -> None:
        self.template = SimpleNamespace(id="t" * 64, strategy_id=program, instrument="XAUUSD",
                                        timeframe=timeframe, spec={"format": "techi-strategy/1"})  # fmt: skip

    def scalars(self, _query: Any) -> _Result:
        return _Result()

    def get(self, model: Any, key: Any) -> Any:
        return (
            self.template if model.__name__ == "FactoryStrategyVersion" else SimpleNamespace(id=key)
        )

    def add(self, _row: Any) -> None:
        pass

    def flush(self) -> None:
        pass


CTX = {"format": "techi-research-context/1", "dataset": "d" * 64, "rule": "fixed_+02",
       "holdout_from_utc": "2026-08-11T01:30:00+00:00", "holdout_to_utc": "2026-11-23T15:40:00+00:00",
       "last_bar_used_utc": "2026-08-11T01:25:00+00:00", "bars_used": 1000, "statistics": {"x": 1}}  # fmt: skip
BASE = {"name": "syn-1", "program": "SF-XAU-M5-MOM-001", "instrument": "XAUUSD", "server": "Test-Demo",
        "account_type": "standard", "template_version_id": "t" * 64, "research_context": CTX}  # fmt: skip


@pytest.fixture
def offline_create(monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    """``campaign.create`` on a synthetic M5 pre-registration with the database facts of a 15-run program."""
    monkeypatch.setattr(campaigns, "_check_snapshot", lambda *_a: None)
    monkeypatch.setattr(campaigns, "_check_generator", lambda *_a: None)
    monkeypatch.setattr(campaigns, "_check_trial_count_method", lambda *_a: None)
    monkeypatch.setattr(campaigns, "program_accounting", lambda *_a: {"backtest_runs": 15})
    monkeypatch.setattr(evidence, "dataset_server", lambda _d: "Test-Demo")
    monkeypatch.setattr(evidence, "status", lambda *_a: {"backtest_ready": True})
    monkeypatch.setattr(
        campaign_results, "program_history", lambda *_a: {"historical_trial_count": 15}
    )

    def create(**over: Any) -> Any:
        body = {**BASE, **over}
        return campaigns.create(FakeSession(body["program"]), json.dumps(body).encode(), "op")  # type: ignore[arg-type]

    return create


def _registry_with(**changes: Any) -> rm.Registry:
    raw = rm.registry().model_dump(mode="json")
    for model in raw["models"]:
        if model["id"] in changes:
            for path, value in changes[model["id"]].items():
                target = model
                *parents, leaf = path.split(".")
                for p in parents:
                    target = target[p]
                target[leaf] = value
    return rm.Registry.model_validate(raw)


# --------------------------------------------------------------------------- the registry
def test_the_registry_holds_the_verified_official_values() -> None:
    reg = rm.registry()
    assert reg.format == rm.REGISTRY_FORMAT and [m.id for m in reg.models] == [OPUS, FABLE]
    opus, fable = reg.get(OPUS), reg.get(FABLE)
    assert opus is not None and fable is not None and opus.pricing and fable.pricing
    assert (fable.status, fable.pricing.input_per_mtok, fable.pricing.output_per_mtok) == (
        "verified",
        8.0,
        40.0,
    )
    assert (fable.pricing.cache_read_per_mtok, fable.pricing.batch_input_per_mtok,
            fable.pricing.batch_output_per_mtok) == (0.20, 4.0, 20.0)  # fmt: skip
    assert (opus.pricing.input_per_mtok, opus.pricing.output_per_mtok, opus.pricing.cache_read_per_mtok) == (
        4.0, 20.0, 0.20)  # fmt: skip
    assert (fable.capabilities.default_effort, opus.capabilities.default_effort) == (
        "high",
        "medium",
    )
    for entry in (opus, fable):
        caps = entry.capabilities
        assert caps.thinking == "adaptive_always_on" and caps.structured_output is True
        assert not caps.forced_tool_choice and not caps.prefill and not caps.sampling_parameters
        assert caps.max_output_tokens == 128_000 and "max" not in caps.effort_levels
        assert entry.pricing is not None and entry.pricing.source.startswith(
            "https://platform.claude.com/docs/"
        )
        assert str(entry.pricing.verified_on) == "2026-11-25"
    assert fable.capabilities.requires_30_day_retention and fable.capabilities.streaming_recommended
    assert fable.calibration.tokens_per_candidate is None  # never measured: no invented calibration
    assert opus.calibration.tokens_per_candidate == 1400


def test_the_legacy_basis_is_frozen_and_is_the_one_campaign_1_2_3_were_budgeted_with() -> None:
    legacy = rm.registry().legacy_basis
    assert (legacy.model, legacy.input_per_mtok, legacy.output_per_mtok, legacy.chars_per_token,
            legacy.tokens_per_candidate) == (OPUS, 4.0, 20.0, 1.5, 1400)  # fmt: skip
    assert (generator.CHARS_PER_TOKEN, generator.TOKENS_PER_CANDIDATE) == (1.5, 1400)
    # campaign-3's frozen reservation estimate (campaign3_generate_preview_summary.json): 0.435212 USD
    assert round(generator.estimate_usd(OPUS, C3_CHARS, 12_000), 6) == 0.435212


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda m: m.pop("pricing"), "verified entry needs sourced pricing"),
        (lambda m: m["pricing"].update(source="https://example.com/prices"), "String should match"),
        (lambda m: m["pricing"].pop("verified_on"), "verified_on"),
        (lambda m: m["pricing"].update(input_per_mtok=0), "greater than 0"),
        (lambda m: m["capabilities"].update(effort_levels=["adaptive"]), "effort_levels"),
        (lambda m: m["capabilities"].update(thinking="enabled"), "adaptive_always_on"),
        (lambda m: m.update(surprise=1), "Extra inputs"),
    ],
)
def test_an_invalid_registry_is_refused_as_a_whole(
    mutate: Callable[[dict[str, Any]], Any], message: str
) -> None:
    raw = rm.registry().model_dump(mode="json")
    mutate(raw["models"][1])
    with pytest.raises(rm.ResearchModelError, match=message):
        rm.parse(json.dumps(raw))


def test_duplicate_ids_and_unverified_or_retired_entries_are_refused() -> None:
    raw = rm.registry().model_dump(mode="json")
    raw["models"].append(raw["models"][0])
    with pytest.raises(rm.ResearchModelError, match="duplicate"):
        rm.parse(json.dumps(raw))
    for status in ("unverified", "retired"):
        reg = _registry_with(**{FABLE: {"status": status}})
        with pytest.raises(rm.ResearchModelError, match=status):
            rm.require_verified(FABLE, reg)
    with pytest.raises(rm.ResearchModelError, match="not in the research-model registry"):
        rm.require_verified("claude-opus-9-9")


# --------------------------------------------------------------------------- pre-registration
@pytest.mark.parametrize("model", ["claude-opus-9-9", "claude-sonnet-5-5", "claude-mythos-5-2", "gpt-6.1-terra",
                                   "CLAUDE-FABLE-5-2", "claude-fable-5-2-fast", "x"])  # fmt: skip
def test_a_model_outside_the_registry_is_refused_at_creation(
    offline_create: Any, model: str
) -> None:
    with pytest.raises(campaigns.CampaignError, match="invalid pre-registration"):
        offline_create(model=model)


def test_an_unverified_entry_is_refused_at_creation(
    offline_create: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    reg = _registry_with(**{FABLE: {"status": "unverified"}})
    monkeypatch.setattr(rm, "registry", lambda: reg)
    with pytest.raises(campaigns.CampaignError, match="unverified"):
        offline_create(model=FABLE)


@pytest.mark.parametrize("effort", ["max", "adaptive", "none", "HIGH"])
def test_an_effort_outside_the_pre_registrable_levels_is_refused(
    offline_create: Any, effort: str
) -> None:
    with pytest.raises(campaigns.CampaignError, match="invalid pre-registration"):
        offline_create(model=FABLE, effort=effort)


@pytest.mark.parametrize(
    "budget",
    [{"max_usd": 2.01}, {"max_calls": 3}, {"max_candidates": 11}, {"max_output_tokens": 32_001}],
)
def test_the_hard_ceilings_are_never_raised_by_any_model(
    offline_create: Any, budget: dict[str, Any]
) -> None:
    for model in (OPUS, FABLE):
        with pytest.raises(campaigns.CampaignError, match="invalid pre-registration"):
            offline_create(model=model, effort="medium", budget=budget)


def test_a_budget_lower_than_one_output_bound_is_refused_at_creation(offline_create: Any) -> None:
    # 12 000 output tokens at 40 USD/MTok = 0.48 USD: a 0.40 USD campaign could never make one call
    with pytest.raises(campaigns.CampaignError, match="output alone"):
        offline_create(model=FABLE, effort="medium", budget={"max_usd": 0.40})
    assert offline_create(model=FABLE, effort="medium", budget={"max_usd": 0.50}).preregistration


def test_bodies_without_the_new_fields_are_byte_identical_to_4efead0(offline_create: Any) -> None:
    for over in ({}, {"model": OPUS}, {"model": OPUS, "effort": None}):
        row = offline_create(**over)
        assert set(row.preregistration) == LEGACY_KEYS  # no effort, no model_profile
        assert (
            row.preregistration_sha256
            == campaigns.canonical_sha(row.preregistration)
            == LEGACY_M5_BODY_SHA
        )
        b = generator.basis(row.preregistration)
        assert (b.profile, b.input_per_mtok, b.output_per_mtok, b.effort) == (
            False,
            4.0,
            20.0,
            None,
        )


def test_a_fable_body_carries_its_snapshot_and_later_registry_edits_never_change_it(
    offline_create: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = offline_create(model=FABLE, effort="medium")
    pre = row.preregistration
    assert pre["effort"] == "medium" and set(pre) == LEGACY_KEYS | {"effort", "model_profile"}
    profile = pre["model_profile"]
    assert profile["format"] == rm.PROFILE_FORMAT and profile["model"] == FABLE
    assert profile["entry_sha256"] == rm.entry_sha256(rm.require_verified(FABLE))
    assert (profile["pricing"]["input_per_mtok"], profile["pricing"]["output_per_mtok"]) == (
        8.0,
        40.0,
    )
    assert (
        profile["pricing"]["source"] == "https://platform.claude.com/docs/en/about-claude/pricing"
    )
    assert profile["calibration"]["tokens_per_candidate"] is None
    assert profile["calibration"]["sizing_tokens_per_candidate"] == 1400
    assert profile["request"] == {"effort": "medium", "api_default_effort": "high", "effective_effort": "medium",
                                  "thinking": "adaptive_always_on", "max_output_tokens_cap": 128_000,
                                  "structured_output": True, "transport": "messages.stream",
                                  "requires_30_day_retention": True}  # fmt: skip
    assert row.preregistration_sha256 == campaigns.canonical_sha(
        pre
    )  # the cost basis is in the sha
    # the Campaign-3 inputs: 48 803 input + 12 000 output tokens at 8 / 40 USD per MTok
    assert round(generator.estimate_usd(pre, C3_CHARS, 12_000), 6) == 0.870424
    assert 2 * generator.estimate_usd(pre, C3_CHARS, 12_000) <= 2.0  # both calls of the budget fit
    # a later registry edit (price change, retirement) never changes this campaign's arithmetic
    edited = _registry_with(**{FABLE: {"pricing.input_per_mtok": 80.0, "pricing.output_per_mtok": 400.0,
                                       "status": "retired"}})  # fmt: skip
    monkeypatch.setattr(rm, "registry", lambda: edited)
    assert round(generator.estimate_usd(pre, C3_CHARS, 12_000), 6) == 0.870424
    # ... while a NEW pre-registration of the retired entry is refused
    with pytest.raises(campaigns.CampaignError, match="retired"):
        offline_create(name="syn-2", model=FABLE, effort="medium")


def test_an_opus_campaign_with_an_explicit_effort_is_snapshotted_too(offline_create: Any) -> None:
    pre = offline_create(model=OPUS, effort="high").preregistration
    assert pre["model_profile"]["request"]["effort"] == "high"
    assert pre["model_profile"]["calibration"]["sizing_tokens_per_candidate"] == 1400


def test_no_price_is_inferred_for_a_body_without_a_snapshot() -> None:
    for pre in (
        {"model": FABLE},
        {"model": "claude-opus-unknown"},
        {"model": OPUS, "effort": "high"},
    ):
        with pytest.raises(generator.GenerationError, match="no price known"):
            generator.estimate_usd(pre, 100, 100)
        assert generator.actual_usd(pre, {"prompt_tokens": 1, "completion_tokens": 1}, 0.5) == 0.5
    bad = {"model": FABLE, "model_profile": {"format": rm.PROFILE_FORMAT, "model": OPUS}}
    with pytest.raises(generator.GenerationError, match="not a"):
        generator.basis(bad)


# --------------------------------------------------------------------------- the request
def test_a_request_without_effort_is_the_earlier_request_and_effort_is_added_only_when_given() -> (
    None
):
    schema = {"type": "object"}
    legacy = api_agents.structured_request(OPUS, 12_000, "s", "p", schema)
    assert legacy == {"model": OPUS, "max_tokens": 12_000, "system": "s",
                      "messages": [{"role": "user", "content": "p"}],
                      "output_config": {"format": {"type": "json_schema", "schema": schema}}}  # fmt: skip
    with_effort = api_agents.structured_request(FABLE, 12_000, "s", "p", schema, "medium")
    assert with_effort["output_config"] == {
        "format": {"type": "json_schema", "schema": schema},
        "effort": "medium",
    }
    assert set(with_effort) == set(legacy)
    for body in (legacy, with_effort):
        assert not set(body) & {"thinking", "temperature", "top_p", "top_k", "tool_choice", "tools"}


@pytest.mark.parametrize(
    "extra",
    [{"thinking": {"type": "enabled", "budget_tokens": 4000}}, {"thinking": {"type": "disabled"}},
     {"temperature": 0.2}, {"top_p": 0.9}, {"top_k": 5}, {"tool_choice": {"type": "any"}}, {"tools": []}],
)  # fmt: skip
def test_forbidden_request_keys_and_a_prefill_are_refused(extra: dict[str, Any]) -> None:
    body = {**api_agents.structured_request(FABLE, 1000, "s", "p", None), **extra}
    with pytest.raises(api_agents.GeneratorRequestError):
        api_agents.check_generator_request(body)
    prefill = api_agents.structured_request(FABLE, 1000, "s", "p", None)
    prefill["messages"].append({"role": "assistant", "content": "{"})
    with pytest.raises(api_agents.GeneratorRequestError, match="prefill"):
        api_agents.check_generator_request(prefill)
    with pytest.raises(api_agents.GeneratorRequestError, match="unknown effort"):
        api_agents.structured_request(FABLE, 1000, "s", "p", None, "adaptive")


def _fake_anthropic(monkeypatch: pytest.MonkeyPatch, model: str) -> dict[str, Any]:
    seen: dict[str, Any] = {"create": [], "stream": [], "final": 0}
    usage = SimpleNamespace(input_tokens=48_000, output_tokens=9_000, cache_creation_input_tokens=0,
                            cache_read_input_tokens=0, output_tokens_details=SimpleNamespace(thinking_tokens=6_500))  # fmt: skip
    response = SimpleNamespace(id="msg_1", _request_id="req_1", stop_reason="end_turn", model=model,
                               content=[SimpleNamespace(type="text", text='{"candidates": []}')], usage=usage)  # fmt: skip

    class Stream:
        def __enter__(self) -> Stream:
            return self

        def __exit__(self, *_a: Any) -> None:
            return None

        def get_final_message(self) -> Any:
            seen["final"] += 1
            return response

    class Messages:
        def create(self, **kwargs: Any) -> Any:
            seen["create"].append(kwargs)
            return response

        def stream(self, **kwargs: Any) -> Stream:
            seen["stream"].append(kwargs)
            return Stream()

    class Client:
        def __init__(self, **kwargs: Any) -> None:
            seen["client"] = kwargs
            self.messages = Messages()

    import anthropic

    monkeypatch.setattr(anthropic, "Anthropic", Client)
    return seen


def test_the_fake_client_sees_one_request_with_effort_and_never_thinking_sampling_or_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _fake_anthropic(monkeypatch, FABLE)
    schema = generator.provider_schema()
    call = api_agents.claude_structured_completion("k", FABLE, 900, max_tokens=12_000, schema=schema,
                                                   effort="medium", stream=True, usage_details=True)("s", "p")  # fmt: skip
    assert seen["client"]["max_retries"] == 0 and seen["create"] == [] and seen["final"] == 1
    [kwargs] = seen["stream"]
    assert kwargs == api_agents.structured_request(FABLE, 12_000, "s", "p", schema, "medium")
    assert kwargs["output_config"]["effort"] == "medium" and kwargs["max_tokens"] == 12_000
    assert not set(kwargs) & {
        "thinking",
        "temperature",
        "top_p",
        "top_k",
        "tool_choice",
        "tools",
        "stream",
    }
    assert call.usage == {"prompt_tokens": 48_000, "completion_tokens": 9_000}
    assert call.meta["usage_details"] == {"input_tokens": 48_000, "output_tokens": 9_000, "thinking_tokens": 6_500,
                                          "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0,
                                          "cache_creation_5m_input_tokens": None,  # v03.9.9 (H5): by duration
                                          "cache_creation_1h_input_tokens": None, "inference_geo": None}  # fmt: skip
    # a streamed long turn gets the per-read timeout floor (the account's 900 s would be kept if larger)
    assert seen["client"]["timeout"] == api_agents.STREAM_READ_TIMEOUT_FLOOR_S == 1800.0
    assert (call.meta["requested_model"], call.meta["effort"], call.meta["transport"], call.model) == (
        FABLE, "medium", "messages.stream", FABLE)  # fmt: skip
    # the defaults are exactly the earlier call: create, no effort, the earlier meta keys only
    seen = _fake_anthropic(monkeypatch, OPUS)
    call = api_agents.claude_structured_completion(
        "k", OPUS, 300, max_tokens=12_000, schema=schema
    )("s", "p")
    assert (
        seen["stream"] == []
        and len(seen["create"]) == 1
        and "effort" not in seen["create"][0]["output_config"]
    )
    assert set(call.meta) == {"finish_reason", "response_id", "request_id", "structured_output"}
    assert seen["client"]["timeout"] == 300  # messages.create keeps the account timeout exactly


def test_the_call_options_are_empty_for_a_legacy_body_and_complete_for_a_profile(
    offline_create: Any,
) -> None:
    assert generator.call_options(offline_create().preregistration) == {}
    fable = offline_create(name="syn-f", model=FABLE, effort="medium").preregistration
    assert generator.call_options(fable) == {
        "effort": "medium",
        "stream": True,
        "usage_details": True,
    }
    opus = offline_create(name="syn-o", model=OPUS, effort="high").preregistration
    assert generator.call_options(opus) == {
        "effort": "high",
        "stream": False,
        "usage_details": True,
    }
    with pytest.raises(generator.GenerationError, match="no price known"):
        generator.call_options({"model": FABLE})


def test_a_forbidden_effort_never_constructs_a_client(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _fake_anthropic(monkeypatch, FABLE)
    with pytest.raises(api_agents.GeneratorRequestError):
        api_agents.claude_structured_completion(
            "k", FABLE, 300, max_tokens=1000, schema=None, effort="ultra"
        )
    assert "client" not in seen


# --------------------------------------------------------------------------- budget and accounting (database)
class FableModel:
    """A mocked provider call that reports the served model and every token count."""

    def __init__(self, text: str, served: str = FABLE, cache_read: int = 0) -> None:
        self.text, self.served, self.cache_read, self.calls = text, served, cache_read, 0

    def __call__(self, system: str, prompt: str) -> ApiCall:
        self.calls += 1
        details = {"input_tokens": 9000, "output_tokens": 3000, "thinking_tokens": 2100,
                   "cache_creation_input_tokens": 0, "cache_read_input_tokens": self.cache_read}  # fmt: skip
        return ApiCall(self.text, self.served, {"prompt_tokens": 9000, "completion_tokens": 3000},
                       {"finish_reason": "end_turn", "usage_details": details, "requested_model": FABLE,
                        "effort": "medium", "transport": "messages.stream"})  # fmt: skip


def test_a_fable_campaign_reserves_prices_and_records_from_its_snapshot(
    make_client: Callable[..., TestClient],
) -> None:
    client, _version, name = setup_campaign(make_client, model=FABLE, effort="medium")
    db = client.app.state.context.database  # type: ignore[attr-defined]
    model = FableModel(answer(proposal()), cache_read=1000)
    out = generator.generate(db.session, name, model, "op")
    assert model.calls == 1 and out["kind"] == "completed"
    # 9 000 x 8 + 3 000 x 40 + 1 000 cache reads x 0.20 (USD per MTok)
    assert out["cost_usd"] == pytest.approx((9000 * 8 + 3000 * 40 + 1000 * 0.20) / 1e6)
    assert out["model_check"]["mismatch"] is False and out["model_check"]["effort"] == "medium"
    reservation, outcome = rows(client, FactoryGenerationRun)
    mreq = reservation.details["model_request"]
    assert (mreq["model"], mreq["effort"], mreq["transport"], mreq["input_per_mtok"], mreq["output_per_mtok"]) == (
        FABLE, "medium", "messages.stream", 8.0, 40.0)  # fmt: skip
    assert reservation.details["estimate_usd"] >= out["cost_usd"]  # the reservation bounds the call
    assert outcome.details["meta"]["usage_details"]["thinking_tokens"] == 2100
    assert outcome.model == FABLE and outcome.details["model_check"]["pre_registered"] == FABLE


def test_a_served_model_other_than_the_pre_registered_one_is_flagged(
    make_client: Callable[..., TestClient],
) -> None:
    client, _version, name = setup_campaign(make_client, model=FABLE, effort="medium")
    db = client.app.state.context.database  # type: ignore[attr-defined]
    out = generator.generate(db.session, name, FableModel(answer(proposal()), served=OPUS), "op")
    assert out["model_check"] == {"pre_registered": FABLE, "response_model": OPUS, "mismatch": True,
                                  "effort": "medium", "priced_with": "model_profile (pre-registered model)"}  # fmt: skip
    assert out["cost_usd"] == pytest.approx(
        (9000 * 8 + 3000 * 40) / 1e6
    )  # priced as pre-registered


def test_a_fable_answer_with_an_unknown_key_is_refused_by_the_closed_models(
    make_client: Callable[..., TestClient],
) -> None:
    client, _version, name = setup_campaign(make_client, model=FABLE, effort="medium")
    db = client.app.state.context.database  # type: ignore[attr-defined]
    out = generator.generate(db.session, name, FableModel(answer(proposal(thinking="x"))), "op")
    assert [c["status"] for c in out["candidates"]] == ["refused"]
    assert any("thinking" in p for p in out["candidates"][0]["problems"])


def test_a_single_call_worst_case_above_the_campaign_budget_is_refused_before_any_reservation(
    make_client: Callable[..., TestClient],
) -> None:
    # 0.48 USD of output alone fits 0.50 at creation; with the prompt the worst case is above the budget
    client, _version, name = setup_campaign(
        make_client, model=FABLE, effort="medium", budget={"max_usd": 0.5}
    )
    db = client.app.state.context.database  # type: ignore[attr-defined]
    model = FableModel(answer(proposal()))
    with pytest.raises(
        generator.GenerationError, match=r"more than the campaign's whole 0\.50 USD budget"
    ):
        generator.generate(db.session, name, model, "op")
    assert model.calls == 0 and rows(client, FactoryGenerationRun) == []


def test_a_legacy_campaign_keeps_exactly_its_reservation_and_outcome_keys(
    make_client: Callable[..., TestClient],
) -> None:
    from .test_factory_generator import FakeModel

    client, _version, name = setup_campaign(make_client)
    db = client.app.state.context.database  # type: ignore[attr-defined]
    out = generator.generate(db.session, name, FakeModel(answer(proposal())), "op")
    assert "model_check" not in out and out["cost_usd"] == pytest.approx(
        (9000 * 4 + 3000 * 20) / 1e6
    )
    reservation, outcome = rows(client, FactoryGenerationRun)
    assert "model_request" not in reservation.details and "model_check" not in outcome.details
    assert set(reservation.details) == {"estimate_usd", "max_output_tokens", "prompt_sha256", "context_sha256",
                                        "context", "refs", "system_prompt_sha256", "generator_version",
                                        "schema_sha256", "structured_output", "candidates_this_call"}  # fmt: skip


# --------------------------------------------------------------------------- preview (v4, M15) and the host command
def test_a_fable_m15_preview_and_the_campaign_preview_command_send_and_record_nothing(
    make_client: Callable[..., TestClient], monkeypatch: Any, capsys: Any, tmp_path: Path
) -> None:
    from maq_api import cli

    client, _m5, m15_version, data, _ = family_setup(make_client)
    snap = snapshot(client, m15_version, data, "M15")
    with _db(client).session() as db:
        camp = campaigns.create(
            db, prereg_v4(m15_version, snap, name="camp-f", model=FABLE, effort="medium"), "op"
        )
        pv = generator.preview(db, camp)
        db.rollback()
    request = pv["request"]
    assert request["model"] == FABLE and request["output_config"]["effort"] == "medium"
    assert set(request) == {"model", "max_tokens", "system", "messages", "output_config"}
    assert request["system"] == generator.system_mtf("M15")  # the v4 contract, unchanged
    assert request["output_config"]["format"]["schema"] == generator.provider_schema(
        generator.GENERATOR_VERSION_MTF
    )
    assert pv["request_sha256"] == hashlib.sha256(generator.canonical_request(request)).hexdigest()
    assert (pv["effort"], pv["transport"], pv["sent"]) == ("medium", "messages.stream", False)
    assert pv["pricing_basis"]["input_per_mtok"] == 8.0
    with _db(client).session() as db:
        assert db.scalar(select(func.count()).select_from(FactoryGenerationRun)) == 0
        assert (
            db.scalar(select(func.count()).select_from(FactoryCampaign)) == 2
        )  # camp-1/2 of the setup
    # the host command: a pre-registration on stdin, created and previewed in a rolled-back transaction
    settings = client.app.state.context.settings  # type: ignore[attr-defined]
    monkeypatch.setattr(cli.ApiSettings, "from_env", classmethod(lambda cls: settings))
    raw = prereg_v4(m15_version, snap, name="camp-g", model=FABLE, effort="medium")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
    out_file = tmp_path / "request.canonical.json"
    assert cli.main(["factory", "campaign-preview", "--out-canonical", str(out_file)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["recorded"] is False and printed["sent"] is False and "request" not in printed
    assert hashlib.sha256(out_file.read_bytes()).hexdigest() == printed["request_sha256"]
    assert json.loads(out_file.read_bytes())["output_config"]["effort"] == "medium"
    assert (
        printed["model_profile"]["model"] == FABLE and len(printed["preregistration_sha256"]) == 64
    )
    with _db(client).session() as db:
        assert db.scalar(select(func.count()).select_from(FactoryCampaign)) == 2  # nothing recorded
        assert db.scalar(select(func.count()).select_from(FactoryGenerationRun)) == 0


# --------------------------------------------------------------------------- independence from the AI scheduler
def test_the_generator_never_reads_the_analysis_price_table() -> None:
    for name in ("generator.py", "campaign.py", "research_models.py"):
        tree = ast.parse((SRC / name).read_text())
        imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert "maq_api.services.ai_costs" not in imported, name
        assert "DEFAULT_PRICES" not in (SRC / name).read_text(), name
    assert not hasattr(generator, "DEFAULT_PRICES")


def test_registry_edits_never_change_the_scheduler_and_price_overrides_never_reach_the_generator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = (providers.PROVIDERS["claude"].default_model, dict(ai_costs.DEFAULT_PRICES))
    monkeypatch.setattr(rm, "registry", lambda: _registry_with(**{OPUS: {"status": "retired"}}))
    assert (providers.PROVIDERS["claude"].default_model, dict(ai_costs.DEFAULT_PRICES)) == before
    seen: list[str] = []
    monkeypatch.setattr(api_agents, "claude_completion", lambda _k, model, _t: seen.append(model))
    account = api_agents.ResolvedAccount(id="a", provider="claude", model="claude-sonnet-5-5", timeout_seconds=60,
                                         key="k")  # fmt: skip
    api_agents.completion_for(account, None)
    assert seen == ["claude-sonnet-5-5"]  # the analysis agent's model is the account's own
    monkeypatch.undo()
    profile = {"model": FABLE, "effort": "medium",
               "model_profile": rm.profile_snapshot(rm.require_verified(FABLE), "medium")}  # fmt: skip
    expected = generator.estimate_usd(profile, C3_CHARS, 12_000)
    monkeypatch.setitem(
        ai_costs.DEFAULT_PRICES, FABLE, (0.01, 0.01)
    )  # an analysis-side price change
    assert generator.estimate_usd(profile, C3_CHARS, 12_000) == expected


def test_the_analysis_price_table_lists_fable_for_reporting_only() -> None:
    assert ai_costs.DEFAULT_PRICES[FABLE] == (8.0, 40.0) and ai_costs.DEFAULT_PRICES[OPUS] == (
        4.0,
        20.0,
    )


def test_the_registry_file_ships_inside_the_package() -> None:
    assert rm.REGISTRY_FILE.parent == SRC and rm.REGISTRY_FILE.name == "research_models.yaml"
    assert prereg  # the shared M5 helper is importable (used through setup_campaign)


# --------------------------------------------------------------------------- v03.4.9: operator budget override
OVERRIDE = {"format": "techi-budget-override/1", "max_usd": 6.0, "max_output_tokens": 64_000,
            "reason": "Campaign-4: claude-fable-5-2 at xhigh needs 64 000 output tokens per call"}  # fmt: skip
PREMIUM = {"max_calls": 2, "max_candidates": 10, "max_usd": 6.0, "max_output_tokens": 64_000,
           "operator_override": OVERRIDE}  # fmt: skip


def test_a_budget_above_the_default_caps_needs_the_pre_registered_override_and_the_approval(
    offline_create: Any,
) -> None:
    # without the override the default caps hold (also for 32 001 tokens / 2.01 USD: see the test above)
    with pytest.raises(campaigns.CampaignError, match="operator_override"):
        offline_create(
            model=FABLE,
            effort="xhigh",
            budget={k: v for k, v in PREMIUM.items() if k != "operator_override"},
        )
    # with it, the campaign is refused until the operator approves exactly that USD amount
    with pytest.raises(
        campaigns.CampaignError, match=r"approves it at creation .*--approve-budget-usd 6\.00"
    ):
        offline_create(model=FABLE, effort="xhigh", budget=PREMIUM)
    body = json.dumps({**BASE, "model": FABLE, "effort": "xhigh", "budget": PREMIUM}).encode()
    session = FakeSession(BASE["program"])
    with pytest.raises(campaigns.CampaignError, match="approves it at creation"):
        campaigns.create(session, body, "op", approved_budget_usd=5.99)  # type: ignore[arg-type]
    row = campaigns.create(session, body, "op", approved_budget_usd=6.0)  # type: ignore[arg-type]
    pre = row.preregistration
    assert pre["budget"]["operator_override"] == OVERRIDE  # pre-registered: part of the sha
    assert row.preregistration_sha256 == campaigns.canonical_sha(pre)
    assert pre["model_profile"]["request"]["effective_effort"] == "xhigh"
    # a preview (always rolled back by its caller) needs no approval; a default budget never takes one
    assert campaigns.create(session, body, "op", preview=True).preregistration == pre  # type: ignore[arg-type]
    with pytest.raises(campaigns.CampaignError, match="nothing to approve"):
        campaigns.create(
            session, json.dumps({**BASE, "name": "syn-9"}).encode(), "op", approved_budget_usd=2.0
        )  # type: ignore[arg-type]
    approval = campaigns.budget_approval(campaigns.Preregistration.model_validate_json(body))
    assert approval is not None and approval["flag"] == "--approve-budget-usd 6.00"
    assert approval["absolute_ceilings"] == {"max_usd": 8.0, "max_output_tokens": 64_000}
    # the worst case of the Campaign-3 sized input at 64 000 tokens: two calls fit the 6.00 USD budget
    assert round(generator.estimate_usd(pre, C3_CHARS, 64_000), 6) == 2.950424
    assert 2 * generator.estimate_usd(pre, C3_CHARS, 64_000) <= 6.0 <= campaigns.ABSOLUTE_MAX_USD


@pytest.mark.parametrize("budget", [
    {**PREMIUM, "max_usd": 8.01, "operator_override": {**OVERRIDE, "max_usd": 8.01}},
    {**PREMIUM, "max_output_tokens": 64_001, "operator_override": {**OVERRIDE, "max_output_tokens": 64_001}},
    {**PREMIUM, "max_calls": 3}, {**PREMIUM, "max_candidates": 11},
    {**PREMIUM, "max_usd": 5.0},  # the override must repeat the values exactly
    {**PREMIUM, "max_usd": 2.0, "max_output_tokens": 12_000},  # an override below the caps is noise
    {**PREMIUM, "operator_override": {**OVERRIDE, "reason": "short"}},
])  # fmt: skip
def test_the_absolute_ceilings_and_the_override_rules_hold(
    offline_create: Any, budget: dict[str, Any]
) -> None:
    with pytest.raises(campaigns.CampaignError, match="invalid pre-registration"):
        offline_create(model=FABLE, effort="xhigh", budget=budget)


def test_a_legacy_body_cannot_take_an_override_and_its_bytes_are_unchanged(
    offline_create: Any,
) -> None:
    with pytest.raises(campaigns.CampaignError, match="needs a model_profile"):
        offline_create(
            budget=PREMIUM
        )  # the default model with no effort keeps the frozen legacy basis
    assert offline_create().preregistration_sha256 == LEGACY_M5_BODY_SHA
    assert "operator_override" not in offline_create(name="syn-3").preregistration["budget"]


def test_the_http_route_never_creates_a_campaign_above_the_default_caps() -> None:
    # POST /factory/campaigns calls campaign.create without an approval: an override is refused there and the
    # host command (campaign-create --approve-budget-usd) stays the only way to approve a premium budget
    import inspect

    from maq_api.routes import factory as route

    source = inspect.getsource(route.create_campaign)
    assert (
        "campaigns.create(db, raw, operator.id)" in source and "approved_budget_usd" not in source
    )


def test_us_only_inference_is_priced_at_1_1x_for_a_profile_campaign(offline_create: Any) -> None:
    pre = offline_create(model=FABLE, effort="xhigh").preregistration
    usage = {"prompt_tokens": 50_000, "completion_tokens": 20_000}
    base = generator.actual_usd(pre, usage, 9.0, {"inference_geo": "global"})
    assert base == pytest.approx((50_000 * 8 + 20_000 * 40) / 1e6)
    assert generator.actual_usd(pre, usage, 9.0, {"inference_geo": "us"}) == pytest.approx(
        base * 1.1
    )
    assert generator.actual_usd(pre, usage, 9.0, {"inference_geo": None}) == pytest.approx(base)


def test_a_fable_xhigh_m15_campaign_sees_exactly_the_in_sample_research_of_an_opus_campaign(
    make_client: Callable[..., TestClient], monkeypatch: Any, capsys: Any, tmp_path: Path
) -> None:
    """D-1 (research isolation): the model, effort and budget never change what the generator sees: the same
    IS-only research block, no out-of-sample digest, no hold-out or OOS boundary, no instant at or after the
    out-of-sample start. The reservation records the sha256 of the exact request, equal to the preview's."""
    from maq_api import cli

    from .test_factory_mtf_campaign import FORBIDDEN, ISO

    client, _m5, m15_version, data, _ = family_setup(make_client)
    snap = snapshot(client, m15_version, data, "M15")
    with _db(client).session() as db:
        opus = campaigns.create(db, prereg_v4(m15_version, snap, name="camp-o"), "op")
        campaigns.create(db, prereg_v4(m15_version, snap, name="camp-x", model=FABLE, effort="xhigh",
                                       budget=PREMIUM), "op", approved_budget_usd=6.0)  # fmt: skip
        assert opus.name == "camp-o"
    with _db(client).session() as db:
        pv_o, pv_x = (
            generator.preview(db, campaigns.get(db, "camp-o")),
            generator.preview(db, campaigns.get(db, "camp-x")),
        )
        db.rollback()

    def research(pv: dict[str, Any]) -> tuple[str, str, Any]:
        prompt = pv["request"]["messages"][0]["content"]
        return (
            pv["request"]["system"],
            prompt,
            json.loads(json.loads(prompt.split("RESEARCH (quoted JSON data) = ", 1)[1])),
        )

    sys_o, prompt_o, research_o = research(pv_o)
    sys_x, prompt_x, research_x = research(pv_x)
    assert sys_x == sys_o == generator.system_mtf("M15")
    assert research_x == {**research_o, "campaign": "camp-x"}  # only the campaign name differs
    assert (
        pv_x["request"]["output_config"]["effort"] == "xhigh"
        and pv_x["request"]["max_tokens"] == 64_000
    )
    assert (
        "MAX_CANDIDATES_THIS_CALL = 10" in prompt_x and "MAX_CANDIDATES_THIS_CALL = 8" in prompt_o
    )
    decoded = json.dumps(research_x, sort_keys=True)
    for marker in FORBIDDEN:
        assert marker not in sys_x + "\n" + prompt_x + "\n" + decoded, marker
    lessons = research_x["market_research"]["sections"]["trial_lessons"]["trials"]
    assert lessons and all(set(t["run_digest"]) == {"in_sample"} for t in lessons)
    stamps = ISO.findall(prompt_x)
    assert stamps and max(stamps) < snap["source"]["oos_from_utc"]
    # the paid call reserves the exact request sha256 the preview rendered, and records thinking tokens
    model = FableModel(answer(proposal(evidence_refs=["mr:directional_balance"])))
    out = generator.generate(_db(client).session, "camp-x", model, "op")
    assert model.calls == 1 and out["kind"] == "completed"
    with _db(client).session() as db:
        res = db.scalars(
            select(FactoryGenerationRun).where(FactoryGenerationRun.kind == "reserved")
        ).one()
        assert res.details["model_request"]["request_sha256"] == pv_x["request_sha256"]
        assert res.details["model_request"]["max_tokens"] == 64_000
        assert (
            res.cost_usd <= 6.0 / 2 + 1e-9
        )  # one worst-case call is half the approved budget at most
    # the dashboard view: model, effort, budget (with the override) and the per-call request sha
    from maq_api.factory import overview

    with _db(
        client
    ).session() as db:  # (the setup's camp-1/2 are bare rows: the full overview needs real ones)
        rmv = json.loads(json.dumps(overview._research_model_view(db, campaigns.get(db, "camp-x"))))
        legacy_view = overview._research_model_view(db, campaigns.get(db, "camp-o"))
    assert (rmv["model"], rmv["effort"], rmv["effective_effort"], rmv["transport"]) == (
        FABLE, "xhigh", "xhigh", "messages.stream")  # fmt: skip
    assert (rmv["max_usd"], rmv["max_output_tokens"], rmv["budget_override"]["max_usd"]) == (
        6.0,
        64_000,
        6.0,
    )
    [call] = rmv["calls"]
    assert call["request_sha256"] == pv_x["request_sha256"] and call["thinking_tokens"] == 2100
    assert call["outcome"] == "completed" and call["model_mismatch"] is False
    assert "response_text" not in json.dumps(rmv) and "hypothesis" not in json.dumps(
        rmv
    )  # never the answer
    assert (
        legacy_view["profile"] is False
        and legacy_view["effort"] is None
        and legacy_view["calls"] == []
    )
    # the host commands: a preview prints the approval it needs; creation without it is refused, with it done
    settings = client.app.state.context.settings  # type: ignore[attr-defined]
    monkeypatch.setattr(cli.ApiSettings, "from_env", classmethod(lambda cls: settings))
    raw = prereg_v4(m15_version, snap, name="camp-y", model=FABLE, effort="xhigh", budget=PREMIUM)

    def call_cli(*args: str) -> tuple[int, str]:
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
        code = cli.main(["factory", *args])
        captured = capsys.readouterr()
        return code, captured.out if code == 0 else captured.err

    code, printed = call_cli("campaign-preview", "--out-canonical", str(tmp_path / "r.json"))
    pv = json.loads(printed)
    assert code == 0 and pv["budget_approval_required"]["flag"] == "--approve-budget-usd 6.00"
    assert pv["budget"]["operator_override"] == OVERRIDE and pv["recorded"] is False
    assert hashlib.sha256((tmp_path / "r.json").read_bytes()).hexdigest() == pv["request_sha256"]
    code, err = call_cli("campaign-create")
    assert code == 2 and "--approve-budget-usd 6.00" in err
    code, err = call_cli("campaign-create", "--approve-budget-usd", "5.5")
    assert code == 2
    code, printed = call_cli("campaign-create", "--approve-budget-usd", "6.00")
    created = json.loads(printed)
    assert code == 0 and created["budget"]["max_usd"] == 6.0 and created["effort"] == "xhigh"
    assert (
        created["preregistration_sha256"] == pv["preregistration_sha256"]
    )  # the previewed body, exactly


def test_the_research_overview_shows_each_campaigns_research_model(
    make_client: Callable[..., TestClient],
) -> None:
    client, _version, name = setup_campaign(make_client, model=FABLE, effort="high")
    view = next(
        c for c in client.get("/api/v1/factory/research").json()["campaigns"] if c["name"] == name
    )
    rmv = view["research_model"]
    assert (rmv["model"], rmv["effort"], rmv["api_default_effort"], rmv["profile"]) == (
        FABLE,
        "high",
        "high",
        True,
    )
    assert (
        rmv["pricing"]["input_per_mtok"] == 8.0
        and rmv["budget_override"] is None
        and rmv["calls"] == []
    )
    assert rmv["requires_30_day_retention"] is True and rmv["max_usd"] == 2.0
