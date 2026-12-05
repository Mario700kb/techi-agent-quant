"""Strategy Factory Phase B: the research-model registry (``research_models.yaml``, reviewed configuration).

The generator's models, their API capabilities and their prices come from this registry only. It is a
file shipped with the code (not an environment variable, a setting or a database row), so a change is a
reviewed code change. Fail closed:

* only a ``verified`` entry with sourced pricing (an official URL and a verification date) can be
  pre-registered; ``unverified``/``retired`` entries and unknown ids are refused;
* no price is ever inferred or taken from elsewhere (the analysis price table of ``services.ai_costs`` and
  its operator overrides never reach the generator);
* a pre-registration copies its entry into ``model_profile`` (``profile_snapshot``): later edits of the
  registry never change the budget arithmetic of an existing campaign. Bodies without a profile (every
  campaign created before this registry) are priced with the frozen ``legacy_basis``.

The live AI scheduler (analysis agents) never reads this module.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Final, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

REGISTRY_FORMAT = "techi-research-models/1"
PROFILE_FORMAT = "techi-model-profile/1"
REGISTRY_FILE = Path(__file__).with_name("research_models.yaml")
DEFAULT_MODEL = "claude-opus-5-5"  # the pre-registration default (campaign-1/2/3)

Effort = Literal["low", "medium", "high", "xhigh", "max"]
EFFORT_ORDER: tuple[str, ...] = ("low", "medium", "high", "xhigh", "max")
OFFICIAL_SOURCE = r"^https://platform\.claude\.com/docs/en/[a-z0-9/_.-]+$"
MODEL_ID = r"^[a-z][a-z0-9-]{2,63}$"
PRICE = Annotated[float, Field(gt=0, le=1000)]  # USD per million tokens


class ResearchModelError(ValueError):
    pass


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Capabilities(_Model):
    # the only thinking mode the adapter supports: it never sends a ``thinking`` block, so a budget or
    # ``disabled`` (both 400 on these models) cannot be sent by construction
    thinking: Literal["adaptive_always_on"]
    provider_effort_levels: tuple[Effort, ...]
    effort_levels: tuple[Effort, ...]  # the levels a pre-registration may choose
    default_effort: Effort
    structured_output: bool
    forced_tool_choice: bool
    prefill: bool
    sampling_parameters: bool
    max_output_tokens: Annotated[int, Field(ge=1000, le=1_000_000)]
    context_window_tokens: Annotated[int, Field(ge=1000)]
    requires_30_day_retention: bool
    streaming_recommended: bool
    # v03.9.5-rc2: the APPLICATION's output-token budget per pre-registrable effort (thinking is billed as output and
    # counted inside max_tokens on these models, so a higher effort needs a larger budget). A policy, not a provider
    # capability: bounded by max_output_tokens here and by the campaign's absolute ceiling. Absent = the earlier fixed
    # 12 000 tokens.
    output_tokens_by_effort: dict[Effort, Annotated[int, Field(ge=1000)]] | None = None

    @model_validator(mode="after")
    def _levels(self) -> Capabilities:
        if not self.effort_levels or not set(self.effort_levels) <= set(
            self.provider_effort_levels
        ):
            raise ValueError("effort_levels must be a non-empty subset of provider_effort_levels")
        if self.default_effort not in self.provider_effort_levels:
            raise ValueError("default_effort must be one of provider_effort_levels")
        policy = self.output_tokens_by_effort or {}
        if not set(policy) <= set(self.effort_levels):
            raise ValueError("output_tokens_by_effort may name pre-registrable effort levels only")
        if any(v > self.max_output_tokens for v in policy.values()):
            raise ValueError("an output-token budget above the model's max_output_tokens")
        return self


class Pricing(_Model):
    currency: Literal["USD"]
    input_per_mtok: PRICE
    output_per_mtok: PRICE
    cache_read_per_mtok: PRICE | None = None
    cache_write_5m_per_mtok: PRICE | None = None
    cache_write_1h_per_mtok: PRICE | None = None
    batch_input_per_mtok: PRICE | None = None
    batch_output_per_mtok: PRICE | None = None
    source: Annotated[str, Field(pattern=OFFICIAL_SOURCE)]
    verified_on: date


class Calibration(_Model):
    chars_per_token: Annotated[float, Field(gt=0.5, le=10)]
    # None = never measured for this model: the answer is sized with the legacy basis and the cost bound
    # stays the full max_tokens (worst case). Set only from a recorded, approved call.
    tokens_per_candidate: Annotated[int, Field(ge=100, le=20_000)] | None
    basis: str | None = None


class ResearchModel(_Model):
    id: Annotated[str, Field(pattern=MODEL_ID)]
    provider: Literal["anthropic"]
    account_provider: Literal["claude"]  # the AI account provider (``Preregistration.provider``)
    display_name: str
    status: Literal["verified", "unverified", "retired"]
    capabilities: Capabilities
    pricing: Pricing | None = None
    calibration: Calibration
    sources: tuple[Annotated[str, Field(pattern=OFFICIAL_SOURCE)], ...] = ()

    @model_validator(mode="after")
    def _verified_needs_sources(self) -> ResearchModel:
        if self.status == "verified" and (self.pricing is None or not self.sources):
            raise ValueError(f"{self.id}: a verified entry needs sourced pricing and its sources")
        if self.status == "verified" and not self.capabilities.structured_output:
            raise ValueError(
                f"{self.id}: the generator needs structured outputs (output_config.format)"
            )
        return self


class LegacyBasis(_Model):
    model: Annotated[str, Field(pattern=MODEL_ID)]
    input_per_mtok: PRICE
    output_per_mtok: PRICE
    chars_per_token: Annotated[float, Field(gt=0.5, le=10)]
    tokens_per_candidate: Annotated[int, Field(ge=100, le=20_000)]
    source: Annotated[str, Field(pattern=OFFICIAL_SOURCE)]
    verified_on: date


class Registry(_Model):
    format: Literal["techi-research-models/1"]
    legacy_basis: LegacyBasis
    models: tuple[ResearchModel, ...]

    @model_validator(mode="after")
    def _unique(self) -> Registry:
        ids = [m.id for m in self.models]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate model ids in the research-model registry")
        return self

    def get(self, model_id: str) -> ResearchModel | None:
        return next((m for m in self.models if m.id == model_id), None)


def parse(text: str) -> Registry:
    """Validate a registry document (YAML); any problem refuses the whole registry."""
    try:
        raw = yaml.safe_load(text)
        return Registry.model_validate(raw)
    except (yaml.YAMLError, ValidationError) as error:
        raise ResearchModelError(f"invalid research-model registry: {error}") from None


@lru_cache(maxsize=1)
def registry() -> Registry:
    """The shipped registry (read once per process)."""
    return parse(REGISTRY_FILE.read_text(encoding="utf-8"))


def require_verified(model_id: str, reg: Registry | None = None) -> ResearchModel:
    """The registry entry of a model a pre-registration may use, or ResearchModelError."""
    entry = (reg or registry()).get(model_id)
    if entry is None:
        raise ResearchModelError(f"model {model_id!r} is not in the research-model registry")
    if entry.status != "verified":
        raise ResearchModelError(
            f"model {model_id!r} is {entry.status} in the research-model registry"
        )
    # unreachable for a validated verified entry; kept explicit (fail closed)
    if entry.pricing is None:
        raise ResearchModelError(f"model {model_id!r} has no sourced pricing")
    return entry


#: the official Python SDK refuses a NON-streaming request whose max_tokens implies more than 10 minutes
#: (60 * 60 * max_tokens / 128 000 > 600); above this a call must stream
NONSTREAMING_MAX_OUTPUT_TOKENS: Final = 21_333
LEGACY_OUTPUT_TOKENS: Final = 12_000


def output_limit(entry: ResearchModel, effort: str | None) -> int:
    """The output-token budget of one generation call of ``entry`` at ``effort`` (None = the model's API default):
    the registry policy for that effort, never above the model's max_output_tokens. An effort that is not
    pre-registrable, or a model without a policy for it, is refused (fail closed: never a silent downgrade)."""
    caps = entry.capabilities
    level = effort or caps.default_effort
    if level not in caps.effort_levels:
        raise ResearchModelError(f"effort {level!r} is not pre-registrable for {entry.id} "
                                 f"({', '.join(caps.effort_levels)})")  # fmt: skip
    if caps.output_tokens_by_effort is None:
        return min(LEGACY_OUTPUT_TOKENS, caps.max_output_tokens)
    limit = caps.output_tokens_by_effort.get(level)
    if limit is None:
        raise ResearchModelError(f"no output-token budget for {entry.id} at effort {level!r}")
    return min(int(limit), caps.max_output_tokens)


def entry_sha256(entry: ResearchModel) -> str:
    body = json.dumps(entry.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def profile_snapshot(entry: ResearchModel, effort: str | None) -> dict[str, Any]:
    """The ``model_profile`` copied into a pre-registration: everything the budget arithmetic and the
    request need, frozen with the campaign (part of its preregistration_sha256)."""
    assert entry.pricing is not None
    caps, cal, legacy = entry.capabilities, entry.calibration, registry().legacy_basis
    sizing = cal.tokens_per_candidate or legacy.tokens_per_candidate
    sizing_basis = (
        "measured"
        if cal.tokens_per_candidate
        else f"uncalibrated: sized with the legacy basis ({legacy.model}); the cost bound is the full max_tokens"
    )
    return {
        "format": PROFILE_FORMAT,
        "registry_format": REGISTRY_FORMAT,
        "model": entry.id,
        "provider": entry.provider,
        "entry_sha256": entry_sha256(entry),
        "pricing": entry.pricing.model_dump(mode="json"),
        "calibration": {
            "chars_per_token": cal.chars_per_token,
            "tokens_per_candidate": cal.tokens_per_candidate,
            "sizing_tokens_per_candidate": sizing,
            "sizing_basis": sizing_basis,
            "basis": cal.basis,
        },
        "request": {
            "effort": effort,  # None: no effort is sent and the API default applies
            "api_default_effort": caps.default_effort,
            "effective_effort": effort or caps.default_effort,
            "thinking": caps.thinking,
            "max_output_tokens_cap": caps.max_output_tokens,
            "structured_output": caps.structured_output,
            "transport": "messages.stream" if caps.streaming_recommended else "messages.create",
            "requires_30_day_retention": caps.requires_30_day_retention,
        },
    }
