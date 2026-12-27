"""Strategy Factory Phase B: research campaigns (pre-registration, budget, freeze).

A campaign is fixed BEFORE any generation (operator decisions D-B3, D-C1, D-D1, D-D2, D-E1 of
2026-11-24): its scope (instrument, server, account type, dataset, cost profile, rule), the frozen
template version, the indicator allow-list, the budget (unique candidates, generation calls, USD),
the gates, the trial-count method and planned size, and the hold-out window with the selection
rule for a later hold-out run. Nothing here can raise a budget, change a gate or touch a broker.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from maq_api.db.models import (
    FactoryCampaign,
    FactoryCandidate,
    FactoryCandidateEvent,
    FactoryDataset,
    FactoryGenerationRun,
    FactoryStrategyVersion,
    FactoryTrial,
)
from maq_api.factory import evidence
from maq_api.factory import research_models as rm
from maq_api.factory.reads import Reads

# Operator decisions of 2026-11-24: hard ceilings a pre-registration can never exceed
MAX_CANDIDATES = 10
MAX_CALLS = 2
MAX_USD = 2.00
MAX_OUTPUT_TOKENS = 32_000
# v03.4.9: the ABSOLUTE code ceilings of an operator budget override (``budget.operator_override``). A budget
# above MAX_USD / MAX_OUTPUT_TOKENS is valid only when the pre-registration names it explicitly (the override
# is part of preregistration_sha256) AND the operator approves that exact USD amount when the campaign is
# created (``maq-api factory campaign-create --approve-budget-usd``). No value is ever raised implicitly, and
# MAX_CALLS / MAX_CANDIDATES are never raised. 8.00 USD covers two worst-case calls of claude-fable-5-2 at
# 64 000 output tokens with the Campaign-3 sized input (2 x 2.950424 USD); 64 000 is half the model limit and
# the starting max_tokens the official effort page gives for xhigh/max work.
ABSOLUTE_MAX_USD = 8.00
ABSOLUTE_MAX_OUTPUT_TOKENS = 64_000
# D-C1: campaign 1 may use only the indicators with recorded MT5 parity (C-01/02/03)
PARITY_INDICATORS: dict[str, dict[str, Any]] = {
    "ema20": {"kind": "ema", "period": 20, "source": "close", "exclude_current": False},
    "ema50": {"kind": "ema", "period": 50, "source": "close", "exclude_current": False},
    "rsi14": {"kind": "rsi", "period": 14, "source": "close", "exclude_current": False},
    "atr14": {"kind": "atr", "period": 14, "source": "close", "exclude_current": False},
}
GATES = "G1 expectancy > 0; G2 OOS net > p95 of 200 seeded random strategies; G3 max drawdown <= 10 %; G4 DSR >= 0.95; G5 >= 100 OOS trades; PASS only if all six gate runs pass"  # fmt: skip


# v03.4.7 (SF-MTF; operator decision 2026-11-25, runbook CAMPAIGN_3 section 8 option A): the DSR trial count
# is CUMULATIVE across timeframes. The programs of one family test the same instrument, dataset and in-sample
# window at different bar lengths, so every backtest run of every member counts in the N of every member
# (never reset by switching timeframe; nothing is ever subtracted). The family is an explicit, reviewed list
# (no program is named after another timeframe): SF-XAU-M5-MOM-001 (M5, historical N 135 on 2026-11-25),
# SF-XAU-M15-MOM-001 and SF-XAU-H1-MOM-001 (templates v0.4, derived bars). With no M15/H1 version or campaign
# recorded, the family count of SF-XAU-M5-MOM-001 equals its own program count, so M5 accounting is unchanged.
PROGRAM_FAMILIES: dict[str, tuple[str, ...]] = {
    "SF-XAU-MOM-001": ("SF-XAU-M5-MOM-001", "SF-XAU-M15-MOM-001", "SF-XAU-H1-MOM-001"),
}
TRIAL_COUNT_PROGRAM = "raw runs, program-wide, failures included (conservative)"
TRIAL_COUNT_FAMILY = "raw runs, program family across timeframes, failures included (conservative)"
FAMILY_LIMITATIONS = (
    "Cumulative raw count: every run of every member counts once, correlated configurations (the 15 cost and "
    "slippage scenarios of one rule, the same idea on M5, M15 and H1) included; N overstates the number of "
    "independent trials, so the DSR hurdle is conservative (expected maximum of N null Sharpes ~ sqrt(2 ln N)).",
    "N never decreases: abandoned candidates of a frozen campaign keep their planned configurations, and a new "
    "timeframe continues the family count instead of starting at zero.",
    "The count covers recorded backtest runs and planned campaign configurations only; the operator's knowledge "
    "of earlier results (OOS reuse) is not measured by N.",
)


def program_family(program: str) -> tuple[str, tuple[str, ...]]:
    """(family name, members) of a research program; a program in no family is its own family."""
    for name, members in PROGRAM_FAMILIES.items():
        if program in members:
            return name, members
    return program, (program,)


def family_versions(session: Session, program: str, reads: Reads | None = None) -> set[str]:
    """Every registered version of every program of the family (``program_versions`` of each member)."""
    out: set[str] = set()
    for member in program_family(program)[1]:
        out |= program_versions(session, member, reads)
    return out


class CampaignError(ValueError):
    pass


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ExitBounds(_Model):
    stop_loss_atr: tuple[float, float] = (0.5, 5.0)
    take_profit_atr: tuple[float, float] = (0.5, 10.0)
    # one 24-hour day of M5 bars (the stored default; unchanged)
    max_bars: tuple[int, int] = (1, 288)


# v03.4.5 (P3): the max_bars bound of one 24-hour day in bars of each research-supported timeframe
DAY_BARS = {"M5": 288, "M15": 96, "H1": 24}


def day_exit_bounds(timeframe: str) -> ExitBounds:
    """The default exit bounds of a template timeframe: ``max_bars`` up to one 24-hour day of bars
    (M5 288 = ``ExitBounds()`` exactly, M15 96, H1 24); the ATR bounds are the same for every timeframe."""
    if timeframe not in DAY_BARS:
        raise CampaignError(f"no research exit bounds for timeframe {timeframe!r} (M5, M15 or H1)")
    return ExitBounds(max_bars=(1, DAY_BARS[timeframe]))


def timeframe_exit_bounds(pre: Preregistration, timeframe: str) -> ExitBounds | None:
    """The bounds that replace the default for a non-M5 template, or None to keep the pre-registration
    as stored: an M5 template (the v03.4.4 body, byte for byte), explicit ``exit_bounds`` (the operator's
    choice is kept), or a timeframe without research support (behaviour unchanged). v03.4.6 (review LOW-2):
    explicit bounds that leave ``max_bars`` out (``{}``, or only the ATR bounds) get the timeframe's
    one-day ``max_bars``, never the M5 default of 288 bars (12 days on H1)."""
    if timeframe == "M5" or timeframe not in DAY_BARS:
        return None
    if "exit_bounds" not in pre.model_fields_set:
        return day_exit_bounds(timeframe)
    if "max_bars" in pre.exit_bounds.model_fields_set:
        return None
    return pre.exit_bounds.model_copy(update={"max_bars": day_exit_bounds(timeframe).max_bars})


class BudgetOverride(_Model):
    """v03.4.9: the operator's explicit, pre-registered statement that THIS campaign may spend above the
    default caps (MAX_USD, MAX_OUTPUT_TOKENS), up to the absolute code ceilings. It repeats the budget values
    exactly (no implicit raise) and says why; creation also needs the operator's approval of the USD amount."""

    format: Literal["techi-budget-override/1"]
    max_usd: Annotated[float, Field(gt=0, le=ABSOLUTE_MAX_USD)]
    max_output_tokens: Annotated[int, Field(ge=1000, le=ABSOLUTE_MAX_OUTPUT_TOKENS)]
    reason: Annotated[str, Field(min_length=10, max_length=300)]


class Budget(_Model):
    max_candidates: Annotated[int, Field(ge=1, le=MAX_CANDIDATES)] = MAX_CANDIDATES
    max_calls: Annotated[int, Field(ge=1, le=MAX_CALLS)] = MAX_CALLS
    # v03.4.9: bounded by the absolute ceilings here; above MAX_USD / MAX_OUTPUT_TOKENS only with the override
    max_usd: Annotated[float, Field(gt=0, le=ABSOLUTE_MAX_USD)] = MAX_USD
    max_output_tokens: Annotated[int, Field(ge=1000, le=ABSOLUTE_MAX_OUTPUT_TOKENS)] = 12_000
    max_context_bytes: Annotated[int, Field(ge=1000, le=65_536)] = 65_536
    operator_override: BudgetOverride | None = None  # dropped from the stored body when unset

    @model_validator(mode="after")
    def _default_caps(self) -> Budget:
        above = self.max_usd > MAX_USD + 1e-9 or self.max_output_tokens > MAX_OUTPUT_TOKENS
        o = self.operator_override
        if above and o is None:
            raise ValueError(f"a budget above {MAX_USD:.2f} USD or {MAX_OUTPUT_TOKENS} output tokens needs an "
                             "explicit budget.operator_override (and the operator's approval at creation)")  # fmt: skip
        if o is not None and not above:
            raise ValueError("budget.operator_override is only for a budget above the default caps")
        if o is not None and (
            abs(o.max_usd - self.max_usd) > 1e-9 or o.max_output_tokens != self.max_output_tokens
        ):
            raise ValueError(
                "budget.operator_override must repeat max_usd and max_output_tokens exactly"
            )
        return self


class ResearchContext(_Model):
    """Dataset statistics computed on the Mac from bars BEFORE the hold-out only
    (``tools/factory/research_context.py``); stored in the pre-registration."""

    format: Literal["techi-research-context/1"]
    dataset: Annotated[str, Field(min_length=64, max_length=64)]
    rule: str
    holdout_from_utc: datetime
    holdout_to_utc: datetime
    last_bar_used_utc: datetime
    bars_used: Annotated[int, Field(ge=1)]
    statistics: dict[str, Any]
    # v03.4.4 (D-R1): "is_only" = the statistics were computed on the in-sample bars only (they end
    # before oos_from_utc); the protocol fields above keep their meaning (bars before the hold-out)
    window: Literal["pre_holdout", "is_only"] = "pre_holdout"
    oos_from_utc: datetime | None = None
    statistics_bars: Annotated[int, Field(ge=1)] | None = None
    statistics_last_bar_utc: datetime | None = None

    @model_validator(mode="after")
    def _before_holdout(self) -> ResearchContext:
        if not self.last_bar_used_utc < self.holdout_from_utc < self.holdout_to_utc:
            raise ValueError("the statistics must end before the hold-out start (hold-out leak)")
        if self.window == "is_only":
            if (
                self.oos_from_utc is None
                or self.statistics_bars is None
                or self.statistics_last_bar_utc is None
            ):
                raise ValueError(
                    "an is_only research context needs oos_from_utc, statistics_bars and statistics_last_bar_utc"
                )
            if not self.statistics_last_bar_utc < self.oos_from_utc <= self.last_bar_used_utc:
                raise ValueError(
                    "the in-sample statistics must end before the out-of-sample start (leak)"
                )
        elif self.oos_from_utc or self.statistics_bars or self.statistics_last_bar_utc:
            raise ValueError("oos_from_utc / statistics_* belong to an is_only research context")
        return self


class ResearchSnapshotRef(_Model):
    """v03.4.4 (R-3): the recorded market-research snapshot this campaign's generator reads."""

    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    window: Literal["is_only"] = "is_only"
    trial_lessons: Literal["is_only"] = "is_only"


# v03.5 (research laboratory): the operator's objective / custom instructions. Bounded text, stored in the
# pre-registration (part of preregistration_sha256) and rendered by techi-generator/5 only, as quoted data. D-1:
# it must not carry anything the operator learned outside the in-sample window, so the text is refused when it
# names a date or year, an out-of-sample / hold-out / forward period, a result, verdict, gate or statistic, a
# trial / candidate / version / campaign reference, a percentage, or an instruction-like phrase. Conservative on
# purpose: a refused objective is rewritten in plain words about the hypothesis, never relaxed by a flag.
OBJECTIVE_MIN, OBJECTIVE_MAX = 10, 1000
OBJECTIVE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "a date or year (the objective may not point at a period)",
        re.compile(
            r"\b(19|20)\d{2}\b|\b\d{4}[./-]\d{1,2}[./-]\d{1,2}\b|\b\d{1,2}[./]\d{1,2}[./]\d{4}\b|\b(january|february|march|april|june|july|"
            r"august|september|october|november|december)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "an out-of-sample, hold-out or forward period",
        re.compile(
            r"out[\s_-]*of[\s_-]*sample|\boos\b|hold[\s_-]*out|walk[\s_-]*forward|forward[\s_-]*test|"
            r"\b(validation|test|evaluation)[\s_-]+(set|period|window|data)\b|unseen\s+data|future\s+(data|bars|prices)|"
            r"\blater\s+(bars|data|period)\b|\brecent\s+(months|weeks|results)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "a result, verdict, gate or performance statistic",
        re.compile(
            r"\bverdicts?\b|\bgates?\b|\bG[1-6]\b|\bdsr\b|deflated|sharpe|sortino|calmar|profit[\s_-]*factor|"
            r"win[\s_-]*rate|hit[\s_-]*rate|expectancy|\bpass(ed|es)?\b|\bfail(ed|s|ure)?\b|\bqualified\b|"
            r"\bresults?\b|\bbacktest(s|ed)?\b|\bp\s*&\s*l\b|\bpnl\b|net\s+(profit|return)|equity\s+curve|"
            r"\bbenchmark",
            re.IGNORECASE,
        ),
    ),
    (
        "a trial, candidate, version or campaign reference",
        re.compile(
            r"\b(tr|ai|tl):|\b[0-9a-f]{12,}\b|\bSF-[A-Z0-9-]*-C\d+|\bcampaign[\s_-]*\d+|\bcandidate[\s_-]*\d+|"
            r"\bC\d{2,}\b|\btrial[\s_-]*(row\s*)?\d+",
            re.IGNORECASE,
        ),
    ),
    (
        "a percentage or money amount (a number learned from results)",
        re.compile(
            r"\d\s*%|%\s*\d|\bpercent\b|\$\s*\d|\b(usd|eur)\s*\d|\d\s*(usd|eur)\b", re.IGNORECASE
        ),
    ),
)
_OBJECTIVE_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def objective_problems(text: str, campaign_names: tuple[str, ...] = ()) -> list[str]:
    """Why an objective may not be pre-registered (empty: allowed). ``campaign_names``: the recorded campaigns
    (an objective naming one points at its results)."""
    from maq_api.factory.research import INJECTION

    problems = []
    if not OBJECTIVE_MIN <= len(text) <= OBJECTIVE_MAX:
        problems.append(f"the objective is {OBJECTIVE_MIN} to {OBJECTIVE_MAX} characters")
    if _OBJECTIVE_CONTROL.search(text):
        problems.append("the objective holds control characters")
    if text != text.strip():
        problems.append("the objective starts or ends with white space")
    for why, pattern in OBJECTIVE_RULES:
        if pattern.search(text):
            problems.append(f"the objective may not name {why}")
    if INJECTION.search(text):
        problems.append("the objective may not hold an instruction-like phrase")
    lowered = text.lower()
    named = sorted(n for n in campaign_names if len(n) >= 3 and n.lower() in lowered)
    if named:
        problems.append("the objective may not name a recorded campaign: " + ", ".join(named))
    return problems


class CostModelRef(_Model):
    """v03.5: an explicitly chosen evaluation cost model other than the template's verified Standard profile
    (``techi-cost-profile/2`` IC Raw, recorded with the host command). Its unverified assumptions must be
    acknowledged in the pre-registration. Absent: the Standard profile (the earlier body, byte for byte)."""

    format: Literal["techi-cost-profile/2"]
    kind: Literal["ic_raw_modeled"]
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    unverified_assumptions_acknowledged: Literal[True]


IMPROVEMENT_FORMAT = "techi-improvement/1"
PARENT_KIND = "research_campaign"  # research.campaigns.KIND (the parent's budget is the campaign-wide authority)


class Improvement(_Model):
    """v03.9.4 (OD-45): an optional, backward-compatible extension of a techi-generator/5 campaign made by a research
    campaign's improvement round: the executable fields of an existing version and its development-only lessons
    (``research.dev_lessons`` projection, techi-dev-lesson/1), rendered as quoted data. Absent: the earlier body and
    prompt, byte for byte. The template, its evidence and its research snapshot stay the campaign's genuine ones."""

    format: Literal["techi-improvement/1"]
    parent_version: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    parent_spec: dict[str, Any]
    lessons: Annotated[list[dict[str, Any]], Field(min_length=1, max_length=30)]
    lesson_ids: Annotated[
        list[Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]], Field(min_length=1, max_length=30)
    ]
    policy_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    # v03.9.7 (D4): the lineage memory (``research.campaigns.research_memory``, techi-research-memory/1: permitted D
    # fields only, bounded, firewall-checked). Absent: the earlier body, byte for byte (never serialized as null).
    memory: dict[str, Any] | None = None
    # v03.9.9 (H5): the lesson fields identical in every lesson, once (``research.campaigns.compact_lessons``)
    shared: dict[str, Any] | None = None


HISTORY_FORMAT = "techi-history/1"


class History(_Model):
    """v03.9.5 (techi-generator/6): what an initial generation of a research campaign may learn from EARLIER
    campaigns: projected development lessons (techi-dev-lesson/1, eligible D evidence only, exact provenance) and the
    executable mechanisms those campaigns tested with their lesson-level observations. Quoted data, firewall-checked;
    absent = the body and prompt without it."""

    format: Literal["techi-history/1"]
    lessons: Annotated[list[dict[str, Any]], Field(max_length=30)]
    lesson_ids: Annotated[list[Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]], Field(max_length=30)]
    tested_mechanisms: Annotated[list[dict[str, Any]], Field(max_length=30)]
    policy_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    retrieval: dict[str, Any]
    shared: dict[str, Any] | None = None  # v03.9.9 (H5)


class HistoryV2(History):
    """techi-generator/9: the tested mechanisms with their rules and results, what was tested on the other timeframes
    (each entry names its timeframe), the trigger kinds nobody tested and the ideas stopped before a test."""

    format: Literal["techi-history/2"]  # type: ignore[assignment]
    other_timeframes: Annotated[list[dict[str, Any]], Field(max_length=40)] = []
    untried_triggers: Annotated[list[dict[str, Any]], Field(max_length=30)] = []
    not_tested: Annotated[list[dict[str, Any]], Field(max_length=20)] = []


#: the research-catalog generator versions (``factory.generator.V6_FAMILY``; WS-DE adds techi-generator/8)
V6_FAMILY = ("techi-generator/6", "techi-generator/7", "techi-generator/8", "techi-generator/9")
INTELLIGENCE_VERSIONS = ("techi-generator/8", "techi-generator/9")
INTELLIGENCE_FORMAT = "techi-improvement-intelligence/1"  # ``factory.generator.INTELLIGENCE_FORMAT``


class Preregistration(_Model):
    format: Literal["techi-campaign/1"] = "techi-campaign/1"
    name: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,63}$")]
    program: Annotated[str, Field(pattern=r"^SF-[A-Z0-9]+(-[A-Z0-9]+)*$", max_length=48)]
    instrument: Literal["XAUUSD"]
    server: Annotated[str, Field(min_length=3, max_length=64)]
    account_type: Literal["standard", "raw"]
    template_version_id: Annotated[str, Field(min_length=64, max_length=64)]
    provider: Literal["claude"] = "claude"
    # v03.4.9: a model of the research-model registry (factory/research_models.yaml) with status verified and
    # sourced pricing; not a name pattern (the earlier rule ``^claude-opus-[0-9-]+$`` let unknown ids through
    # and refused every other family). The default keeps campaign-1/2/3 bodies byte for byte.
    model: Annotated[str, Field(pattern=rm.MODEL_ID)] = rm.DEFAULT_MODEL
    # v03.4.9: the reasoning effort sent as output_config.effort (one of the entry's pre-registrable levels;
    # ``max`` is not one). Unset: nothing is sent, the API default applies, and the field is dropped from the
    # stored body (the earlier body, byte for byte).
    effort: rm.Effort | None = None
    budget: Budget = Budget()
    exit_bounds: ExitBounds = ExitBounds()
    research_context: ResearchContext
    # v03.4.1: which persisted AI research the generator may see. "excluded" (the default, fail closed):
    # none at all; "eligible_only": analyses that pass factory/research.eligible. Part of the stored
    # pre-registration and of its sha256: fixed before generation, auditable, never changed.
    ai_research: Literal["excluded", "eligible_only"] = "excluded"
    # v03.4.4: a separate, authorized source; never combined with account-aware AI research
    research_snapshot: ResearchSnapshotRef | None = None
    # v03.4.7 (SF-MTF): the multi-timeframe generator, chosen explicitly (never a default; without it the
    # stored body is exactly the earlier one). Needs a techi-market-research/2 snapshot of the template
    # timeframe; it is the only generator for an M15/H1 template.
    # v03.4.10: or techi-generator/5 (v4 + the validator's bounds in the contract and the prompt, and the
    # earlier calls' validation feedback); also only when named here.
    generator: Literal["techi-generator/4", "techi-generator/5", "techi-generator/6", "techi-generator/7",
                       "techi-generator/8",  # WS-DE: /8 (improvement intelligence, /3 catalog)
                       "techi-generator/9"] | None = None  # /9: one contract, open slots (generator_v9)
    # v03.5 (research laboratory): both dropped from the stored body when unset (the earlier body, byte for byte)
    objective: Annotated[str, Field(min_length=OBJECTIVE_MIN, max_length=OBJECTIVE_MAX)] | None = (
        None
    )
    cost_model: CostModelRef | None = None
    # v03.9.4 (OD-45): a child of a research campaign (its AI budget is the campaign-wide authority; enforced at every
    # reservation) and, for an improvement round, the improvement block; both dropped from the stored body when unset
    parent_campaign: Annotated[str, Field(pattern=r"^rc-[0-9]{4,6}$")] | None = None
    improvement: Improvement | None = None
    history: History | HistoryV2 | None = None
    # the mechanism classifier of a techi-generator/9 research campaign recorded with one (``research.campaigns.classifier_of``).
    # Absent: classifier 3, the earlier body, byte for byte (never serialized as null).
    classifier: Literal[4] | None = None
    # v03.9.9 (H5): the research prompt layout (techi-generator/6) and an explicit prompt-cache breakpoint (priced
    # Claude profiles only, ``generator.prompt_cache_enabled``). Absent: the earlier body and prompt, byte for byte.
    prompt_layout: Literal["techi-prompt-layout/2"] | None = None
    prompt_cache: bool | None = None
    # v03.10.2: the planned datasets' capabilities (``research.campaigns.capability_block``) and the operator's trading
    # style (``research.styles.block``) of a techi-generator/6 research campaign, rendered in the stable part of the
    # prompt. Absent: the earlier body and prompt, byte for byte (never serialized as null).
    dataset_capabilities: dict[str, Any] | None = None
    style: dict[str, Any] | None = None
    # WS-DE (techi-generator/8 research campaigns only): the improvement-intelligence blocks (parent evidence,
    # diagnostic lessons, mechanism guidance, sample and directional guidance), quoted data, firewall-checked here and
    # before every call. Absent: the earlier body and prompt, byte for byte (never serialized as null).
    intelligence: dict[str, Any] | None = None
    holdout_selection: Literal[
        "<=2 candidates passing all six gate runs, by corrected DSR, then OOS net / max DD; chosen before any hold-out result"
    ] = (  # fmt: skip
        "<=2 candidates passing all six gate runs, by corrected DSR, then OOS net / max DD; chosen before any hold-out result"
    )
    # v03.4.7: the family value counts every member program's runs (cumulative across timeframes); it is
    # required for an M15/H1 template and whenever another member of the family has recorded versions
    trial_count_method: Literal[
        "raw runs, program-wide, failures included (conservative)",
        "raw runs, program family across timeframes, failures included (conservative)",
    ] = "raw runs, program-wide, failures included (conservative)"

    @model_validator(mode="after")
    def _research_model(self) -> Preregistration:
        """The model must be a verified registry entry of the account provider; the effort one of its
        pre-registrable levels; max_output_tokens inside its output limit (the Budget caps stay in force)."""
        try:
            entry = rm.require_verified(self.model)
        except rm.ResearchModelError as error:
            raise ValueError(str(error)) from None
        if entry.account_provider != self.provider:
            raise ValueError(f"model {self.model!r} is not a {self.provider} model")
        caps = entry.capabilities
        if self.effort is not None and self.effort not in caps.effort_levels:
            raise ValueError(f"effort {self.effort!r} is not pre-registrable for {self.model} "
                             f"({', '.join(caps.effort_levels)})")  # fmt: skip
        if self.budget.max_output_tokens > caps.max_output_tokens:
            raise ValueError(
                f"max_output_tokens is above the {caps.max_output_tokens} of {self.model}"
            )
        if self.budget.operator_override is not None and not self.uses_model_profile():
            raise ValueError(
                "a budget override needs a model_profile (pre-register the model's effort)"
            )
        return self

    @model_validator(mode="after")
    def _prompt_layout(self) -> Preregistration:
        if (self.prompt_layout is not None or self.prompt_cache is not None) and (
                self.generator not in V6_FAMILY or self.parent_campaign is None):  # fmt: skip
            raise ValueError("the research prompt layout and prompt cache belong to a techi-generator/6 research "
                             "campaign (parent_campaign)")  # fmt: skip
        if self.prompt_cache and self.prompt_layout is None:
            raise ValueError("a prompt cache needs the research prompt layout (techi-prompt-layout/2)")
        return self

    @model_validator(mode="after")
    def _research_blocks(self) -> Preregistration:
        if (self.dataset_capabilities is not None or self.style is not None) and (
                self.generator not in V6_FAMILY or self.parent_campaign is None
                or self.prompt_layout is None):  # fmt: skip
            raise ValueError("dataset capabilities and a trading style belong to a techi-generator/6 research "
                             "campaign with the research prompt layout (parent_campaign)")
        if self.style is not None and not isinstance(self.style.get("id"), str):
            raise ValueError("style: a trading style block carries its id")
        return self

    @model_validator(mode="after")
    def _classifier(self) -> Preregistration:
        if self.classifier is not None and (self.generator != "techi-generator/9" or self.parent_campaign is None):
            raise ValueError("a mechanism classifier belongs to a techi-generator/9 research campaign (parent_campaign)")
        return self

    @model_validator(mode="after")
    def _improvement(self) -> Preregistration:
        if self.improvement is not None:
            if self.generator not in ("techi-generator/5", *V6_FAMILY):
                raise ValueError("an improvement block is rendered by techi-generator/5 or /6 only")
            if self.parent_campaign is None:
                raise ValueError(
                    "an improvement block belongs to a research campaign (parent_campaign)"
                )
            from maq_api.research import firewall

            try:  # the generator firewall, unchanged: development data only
                firewall.check(
                    {"improvement": self.improvement.model_dump(mode="json")}, "generator"
                )
            except firewall.FirewallRefused as error:
                raise ValueError(
                    f"the improvement block is refused by the firewall: {error}"
                ) from None
        return self

    @model_validator(mode="after")
    def _history(self) -> Preregistration:
        if self.history is not None:
            if self.generator not in V6_FAMILY:
                raise ValueError("a history block is rendered by techi-generator/6 or /7 only")
            if isinstance(self.history, HistoryV2) != (self.generator == "techi-generator/9"):
                raise ValueError("techi-generator/9 reads techi-history/2, every earlier one techi-history/1")
            if self.parent_campaign is None:
                raise ValueError("a history block belongs to a research campaign (parent_campaign)")
            from maq_api.research import firewall

            try:  # the generator firewall, unchanged: development data only
                firewall.check({"history": self.history.model_dump(mode="json")}, "generator")
            except firewall.FirewallRefused as error:
                raise ValueError(f"the history block is refused by the firewall: {error}") from None
        return self

    @model_validator(mode="after")
    def _intelligence(self) -> Preregistration:
        """WS-DE: the improvement-intelligence blocks belong to a techi-generator/8 research campaign (fail closed)."""
        if self.intelligence is not None:
            if self.generator not in INTELLIGENCE_VERSIONS or self.parent_campaign is None or self.prompt_layout is None:
                raise ValueError("an intelligence block belongs to a techi-generator/8 research campaign with the "
                                 "research prompt layout (parent_campaign)")  # fmt: skip
            if self.intelligence.get("format") != INTELLIGENCE_FORMAT:
                raise ValueError(f"intelligence: format {INTELLIGENCE_FORMAT}")
            from maq_api.research import firewall

            try:  # the generator firewall, unchanged: development data only
                firewall.check({"intelligence": self.intelligence}, "generator")
            except firewall.FirewallRefused as error:
                raise ValueError(f"the intelligence block is refused by the firewall: {error}") from None
        return self

    @model_validator(mode="after")
    def _objective(self) -> Preregistration:
        if self.objective is not None:
            if self.generator not in ("techi-generator/5", *V6_FAMILY):
                raise ValueError("an objective is rendered by techi-generator/5 or /6 only")
            problems = objective_problems(self.objective)
            if problems:
                raise ValueError("; ".join(problems))
        return self

    def uses_model_profile(self) -> bool:
        """A body with a ``model_profile`` snapshot: any model other than the default, or an explicit effort.
        The default model without an effort keeps the earlier body (priced with the registry's frozen
        ``legacy_basis``, the basis campaign-1/2/3 were budgeted with)."""
        return self.model != rm.DEFAULT_MODEL or self.effort is not None


def model_profile(pre: Preregistration) -> dict[str, Any] | None:
    """v03.4.9: the registry entry's pricing, calibration and request settings, copied into the body (and so
    into preregistration_sha256): later registry edits never change this campaign. Refuses a pre-registration
    whose single call could not fit the campaign's USD budget even with no input at all."""
    if not pre.uses_model_profile():
        return None
    entry = rm.require_verified(pre.model)
    profile = rm.profile_snapshot(entry, pre.effort)
    output_bound = pre.budget.max_output_tokens * profile["pricing"]["output_per_mtok"] / 1_000_000
    if output_bound > pre.budget.max_usd + 1e-9:
        raise CampaignError(f"one call of {pre.model} could cost {output_bound:.4f} USD in output alone "
                            f"({pre.budget.max_output_tokens} tokens); the campaign budget is "
                            f"{pre.budget.max_usd:.2f} USD")  # fmt: skip
    return profile


def canonical_sha(obj: Any) -> str:
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def program_versions(session: Session, program: str, reads: Reads | None = None) -> set[str]:
    """Every registered version of the research program: the hand-written family (its strategy id
    is the program) and every generated strategy id that starts with ``program + '-C'``."""
    rows = reads.versions if reads is not None else session.scalars(select(FactoryStrategyVersion))
    return {
        v.id for v in rows if v.strategy_id == program or v.strategy_id.startswith(program + "-C")
    }


def backtest_trials(session: Session, reads: Reads | None = None) -> list[FactoryTrial]:
    """Every recorded backtest trial, by id."""
    if reads is not None:
        return [t for t in reads.trials if t.kind == evidence.BACKTEST_KIND]
    return list(session.scalars(select(FactoryTrial).where(FactoryTrial.kind == evidence.BACKTEST_KIND).order_by(FactoryTrial.id)))


def program_accounting(session: Session, program: str, reads: Reads | None = None) -> dict[str, Any]:
    """D-D2: every recorded backtest run of the program's family (failures included; v03.4.7: the members
    of its family count too, so for a program with no other recorded member it is the program's own)."""
    ids = family_versions(session, program, reads)
    rows = [t for t in backtest_trials(session, reads) if t.strategy_version_id in ids]
    return {"program": program, "backtest_trials": len(rows),
            "backtest_runs": sum(len((t.result or {}).get("runs", [])) for t in rows)}  # fmt: skip


def budget_approval(pre: Preregistration) -> dict[str, Any] | None:
    """v03.4.9: what the operator must approve at creation (a budget above the default caps), or None."""
    o = pre.budget.operator_override
    if o is None:
        return None
    return {"max_usd": o.max_usd, "max_output_tokens": o.max_output_tokens, "max_calls": pre.budget.max_calls,
            "default_caps": {"max_usd": MAX_USD, "max_output_tokens": MAX_OUTPUT_TOKENS},
            "absolute_ceilings": {"max_usd": ABSOLUTE_MAX_USD, "max_output_tokens": ABSOLUTE_MAX_OUTPUT_TOKENS},
            "reason": o.reason, "flag": f"--approve-budget-usd {o.max_usd:.2f}"}  # fmt: skip


def create(session: Session, raw: bytes, operator: str | None, *, approved_budget_usd: float | None = None,
           preview: bool = False) -> FactoryCampaign:  # fmt: skip
    """Record a campaign's pre-registration (append-only), after checking it against the records.

    v03.4.9: a budget above the default caps (``budget.operator_override``) is created only when the operator
    approves exactly its USD amount (``approved_budget_usd``; the host command ``--approve-budget-usd``).
    ``preview`` (a transaction the caller always rolls back) skips that approval and nothing else."""
    try:
        pre = Preregistration.model_validate_json(raw)
    except ValidationError as error:
        raise CampaignError(f"invalid pre-registration: {error.errors()[0]['msg']}") from None
    approval = budget_approval(pre)
    if approval is None and approved_budget_usd is not None:
        raise CampaignError(
            "--approve-budget-usd is only for a budget above the default caps: nothing to approve"
        )
    if (
        approval is not None
        and not preview
        and (approved_budget_usd is None or abs(approved_budget_usd - approval["max_usd"]) > 1e-9)
    ):
        raise CampaignError(f"the budget of {approval['max_usd']:.2f} USD / {approval['max_output_tokens']} output "
                            f"tokens is above the default caps ({MAX_USD:.2f} USD / {MAX_OUTPUT_TOKENS}): the "
                            f"operator approves it at creation with the host command ({approval['flag']})")  # fmt: skip
    if session.scalars(select(FactoryCampaign).where(FactoryCampaign.name == pre.name)).first():
        raise CampaignError(f"campaign {pre.name!r} exists (a new budget needs a new campaign)")
    template = session.get(FactoryStrategyVersion, pre.template_version_id)
    if template is None:
        raise CampaignError("the template version is not registered")
    if template.strategy_id != pre.program or template.instrument != pre.instrument:
        raise CampaignError("the template version is not of the program and instrument")
    ctx = pre.research_context
    dataset = session.get(FactoryDataset, ctx.dataset)
    if dataset is None or evidence.dataset_server(dataset) != pre.server:
        raise CampaignError(
            "the research context's dataset is not a registered dataset of the server"
        )
    if not evidence.status(session, template.id, pre.server)["backtest_ready"]:
        raise CampaignError("the template version is not backtest-ready on the server")
    # the hold-out boundary must be the one the recorded trials of this dataset used
    recorded = {(t.result or {}).get("split", {}).get("holdout_from_utc")
                for t in session.scalars(select(FactoryTrial).where(FactoryTrial.kind == evidence.BACKTEST_KIND))
                if t.dataset_id == ctx.dataset}  # fmt: skip
    recorded.discard(None)
    if recorded and {datetime.fromisoformat(r) for r in recorded} != {ctx.holdout_from_utc}:
        raise CampaignError("the hold-out start differs from the one of the recorded trials")
    snapshot_ref = _check_snapshot(session, pre, template.id) if pre.research_snapshot else None
    if pre.research_snapshot is None and ctx.window == "is_only":
        raise CampaignError("an is_only research context comes with its research_snapshot")
    generator_body = _check_generator(session, pre, template)
    profile = model_profile(pre)
    if pre.objective is not None:  # v03.5: a recorded campaign's name points at its results (D-1)
        names = tuple(str(n) for n in session.scalars(select(FactoryCampaign.name)))
        problems = objective_problems(pre.objective, names)
        if problems:
            raise CampaignError("; ".join(problems))
    cost_model = _check_cost_model(session, pre) if pre.cost_model is not None else None
    if pre.parent_campaign is not None:  # v03.9.4: never above what the parent campaign has left
        parent = parent_budget(session, pre.parent_campaign)
        if pre.budget.max_usd > parent["remaining_usd"] + 1e-9:
            raise CampaignError(f"the budget of {pre.budget.max_usd:.2f} USD is above the "
                                f"{parent['remaining_usd']:.4f} USD left in {pre.parent_campaign}")  # fmt: skip
    if (
        pre.improvement is not None
        and session.get(FactoryStrategyVersion, pre.improvement.parent_version) is None
    ):
        raise CampaignError("the improvement's parent version is not registered")
    body = pre.model_dump(mode="json")
    for optional in ("parent_campaign", "improvement", "history", "classifier"):
        if body.get(optional) is None:
            body.pop(optional)  # v03.9.4: unset = the earlier body, byte for byte
    if body.get("improvement") is not None and body["improvement"].get("memory") is None:
        body["improvement"].pop("memory", None)  # v03.9.7: no memory = the earlier improvement block, byte for byte
    for block in ("improvement", "history"):  # v03.9.9 (H5): no shared part = the earlier block, byte for byte
        if body.get(block) is not None and body[block].get("shared") is None:
            body[block].pop("shared", None)
    for optional in ("dataset_capabilities", "style", "intelligence"):  # v03.10.2 / WS-DE: absent = the earlier body
        if body.get(optional) is None:
            body.pop(optional, None)
    for optional in ("prompt_layout", "prompt_cache"):  # v03.9.9 (H5): absent = the earlier body
        if body.get(optional) is None:
            body.pop(optional, None)
    if pre.objective is None:
        body.pop("objective")  # v03.5: unset = the earlier body, byte for byte
    if cost_model is None:
        body.pop("cost_model")  # v03.5: unset = the Standard profile, the earlier body
    else:
        body["cost_model"] = cost_model
    if pre.budget.operator_override is None:
        body["budget"].pop("operator_override")  # v03.4.9: unset = the earlier body, byte for byte
    if pre.effort is None:
        body.pop("effort")  # v03.4.9: unset = the earlier body, byte for byte
    if profile is not None:
        body["model_profile"] = profile
    if generator_body is None:
        body.pop("generator")  # the earlier body, byte for byte
    else:
        body["generator"] = generator_body
    tf_bounds = timeframe_exit_bounds(pre, template.timeframe)
    if tf_bounds is not None:  # never for an M5 template: its stored body is unchanged
        body["exit_bounds"] = tf_bounds.model_dump(mode="json")
    if snapshot_ref is None:
        # without a snapshot the stored body is exactly the v03.4.3 one (same keys, same sha basis)
        body.pop("research_snapshot")
        for key in ("window", "oos_from_utc", "statistics_bars", "statistics_last_bar_utc"):
            body["research_context"].pop(key)
    else:
        body["research_snapshot"] = {**body["research_snapshot"], **snapshot_ref}
    family = _check_trial_count_method(session, pre, template.timeframe)
    body["prior_runs_at_creation"] = program_accounting(session, pre.program)["backtest_runs"]
    body["planned_runs_max"] = pre.budget.max_candidates * 15
    if family is not None:  # only with the family method (an M5 program-wide body is unchanged)
        from maq_api.factory.campaign_results import program_history

        hist = program_history(session, pre.program)["historical_trial_count"]
        body["dsr_accounting"] = {**family, "historical_trial_count_at_creation": hist,
                                  "dsr_basis_max": hist + body["planned_runs_max"],
                                  "limitations": list(FAMILY_LIMITATIONS)}  # fmt: skip
    body["parity_indicators"] = PARITY_INDICATORS
    body["gates"] = GATES
    row = FactoryCampaign(name=pre.name, program=pre.program, template_version_id=template.id,
                          dataset_id=ctx.dataset, server=pre.server, preregistration=body,
                          preregistration_sha256=canonical_sha(body), created_by=operator)  # fmt: skip
    session.add(row)
    session.flush()
    return row


def _check_generator(
    session: Session, pre: Preregistration, template: FactoryStrategyVersion
) -> dict[str, Any] | None:
    """v03.4.7: the generator, the template timeframe and the research snapshot must belong together:
    techi-generator/4 needs a techi-market-research/2 snapshot of the template timeframe (derived for M15/H1,
    the export's own bars for M5); techi-generator/2 and /3 write M5 strategies only and /3 reads format-1
    snapshots only. No combination falls back silently to another generator or research."""
    from maq_api.factory import generator as gen
    from maq_api.factory import market_research as mr

    tf = template.timeframe
    snap = (
        mr.load_verified(session, pre.research_snapshot.sha256)[1]
        if pre.research_snapshot
        else None
    )
    if pre.generator is None:
        if tf != "M5":
            raise CampaignError(f"an {tf} template needs generator {gen.GENERATOR_VERSION_MTF!r} (the earlier "
                                "generators write M5 strategies only)")  # fmt: skip
        if snap is not None and mr.research_format(snap) != 1:
            raise CampaignError(f"{gen.GENERATOR_VERSION_MARKET} reads techi-market-research/1 snapshots only; "
                                f"a techi-market-research/2 snapshot needs generator {gen.GENERATOR_VERSION_MTF!r}")  # fmt: skip
        return None
    if tf not in gen.GENERATOR_TIMEFRAMES_MTF:
        raise CampaignError(f"{pre.generator} writes M5, M15 or H1 strategies, not {tf}")
    if snap is None:
        raise CampaignError(
            f"{pre.generator} reads a recorded techi-market-research/2 snapshot (research_snapshot)"
        )
    if mr.research_format(snap) != 2:
        raise CampaignError(f"{pre.generator} reads techi-market-research/2 snapshots only")
    if mr.derived(snap) != (tf != "M5"):
        raise CampaignError(f"an {tf} template needs " + ("a snapshot of bars derived from M5" if tf != "M5"
                                                           else "the M5 export's own snapshot"))  # fmt: skip
    derived = tf != "M5"
    if pre.generator == gen.GENERATOR_VERSION_MTF:  # the v03.4.7 body, byte for byte
        return {"version": pre.generator, "timeframe": tf, "bar_minutes": gen.BAR_MINUTES[tf],
                "bars_basis": "derived_from_m5_not_broker_verified" if derived else "broker_export",
                "research_format": snap["format"], "strategy_format": (template.spec or {}).get("format"),
                "bars_sha256": snap["source"]["aggregation"]["bars_sha256"] if derived else None,
                "system_prompt_sha256": hashlib.sha256(gen.system_mtf(tf).encode()).hexdigest(),
                "schema_sha256": gen.schema_sha256(pre.generator)}  # fmt: skip
    # v03.4.10 techi-generator/5: the bounds the validator will enforce on THIS campaign (template filters,
    # the stored exit bounds, the parity allow-list, the candidate budget), frozen with the pre-registration
    from maq_api.factory import candidates as cands

    bounds = timeframe_exit_bounds(pre, tf) or pre.exit_bounds
    v6 = pre.generator in gen.V6_FAMILY
    builder = (cands.allowed_values_v9 if pre.generator == gen.GENERATOR_VERSION_V9
               else cands.allowed_values_v8 if pre.generator == gen.GENERATOR_VERSION_V8  # WS-DE
               else cands.allowed_values_v6 if v6 else cands.allowed_values)
    allowed = builder(template.spec or {}, PARITY_INDICATORS, bounds.model_dump(mode="json"), pre.budget.max_candidates)
    body = {"version": pre.generator, "timeframe": tf, "bar_minutes": gen.BAR_MINUTES[tf],
            "bars_basis": "derived_from_m5_not_broker_verified" if derived else "broker_export",
            "research_format": snap["format"], "strategy_format": (template.spec or {}).get("format"),
            "bars_sha256": snap["source"]["aggregation"]["bars_sha256"] if derived else None,
            "system_prompt_sha256": hashlib.sha256(gen.system_for(str(pre.generator), tf).encode()).hexdigest(),
            "allowed_values": allowed}  # fmt: skip
    if pre.generator == gen.GENERATOR_VERSION_V8:  # v03.14.1: the provider wire contract (rc-0035); in the sha
        from maq_api.factory import wire_v8

        body["response_contract"] = wire_v8.WIRE_FORMAT
    elif pre.generator == gen.GENERATOR_VERSION_V9:
        from maq_api.factory import generator_v9

        body["response_contract"] = generator_v9.WIRE_FORMAT
    body["schema_sha256"] = gen.schema_sha256(pre.generator, {"generator": body})
    return body


def _check_cost_model(session: Session, pre: Preregistration) -> dict[str, Any]:
    """v03.5: the chosen Raw cost model must be recorded (intact), of the campaign's server and instrument; its
    unverified assumptions are copied into the body (part of the sha)."""
    from maq_api.factory import cost_models

    assert pre.cost_model is not None
    try:
        row, doc = cost_models.load_verified(session, pre.cost_model.sha256)
    except cost_models.CostModelError as error:
        raise CampaignError(str(error)) from None
    if doc.get("format") != pre.cost_model.format or doc.get("kind") != pre.cost_model.kind:
        raise CampaignError("the recorded cost model is not of the pre-registered format and kind")
    if doc.get("server") != pre.server or doc.get("instrument") != pre.instrument:
        raise CampaignError(
            "the recorded cost model is not of the campaign's server and instrument"
        )
    return {**pre.cost_model.model_dump(mode="json"), "row": row.id, "row_hash": row.row_hash,
            "account_type": doc.get("account_type"),
            "unverified_assumptions": list(doc.get("unverified_assumptions") or []),
            "use": "declared evaluation cost basis; the generator's research keeps the snapshot's own costs"}  # fmt: skip


def _check_trial_count_method(
    session: Session, pre: Preregistration, timeframe: str
) -> dict[str, Any] | None:
    """The family method (cumulative across timeframes) is required for a template that is not M5 and when
    another member of the family has a registered version or a campaign; the program-wide method is then
    refused (it would hide those runs in the name). Returns the family record for the body, or None."""
    name, members = program_family(pre.program)
    others = [m for m in members if m != pre.program]
    active = sorted(
        {m for m in others if program_versions(session, m)}
        | {c.program for c in session.scalars(select(FactoryCampaign)) if c.program in others}
    )
    if pre.trial_count_method == TRIAL_COUNT_PROGRAM:
        if timeframe != "M5" or active:
            raise CampaignError(f"the trial count must be {TRIAL_COUNT_FAMILY!r} for this program (family "
                                f"{name}: {', '.join(members)}; DSR N is cumulative across timeframes)")  # fmt: skip
        return None
    if len(members) < 2:
        raise CampaignError(f"{pre.program} belongs to no multi-timeframe program family")
    return {"method": TRIAL_COUNT_FAMILY, "family": name, "members": list(members)}


def _check_snapshot(session: Session, pre: Preregistration, template_id: str) -> dict[str, Any]:
    """The research snapshot must be recorded, intact, of this dataset/rule/server/template, in-sample
    only, and the research context's statistics must be exactly its in-sample statistics."""
    from maq_api.factory import market_research as mr

    assert pre.research_snapshot is not None
    if pre.ai_research != "excluded":
        raise CampaignError("a market-research snapshot campaign keeps ai_research excluded")
    try:
        row, snap = mr.load_verified(session, pre.research_snapshot.sha256)
    except evidence.EvidenceError as error:
        raise CampaignError(str(error)) from None
    src, ctx = snap["source"], pre.research_context
    expected = mr.research_context(snap)
    checks = {
        "dataset": src["dataset_sha256"] == ctx.dataset == row.dataset_id,
        "rule": src["rule"] == ctx.rule, "server": src["server"] == pre.server,
        "template": src["template_version_id"] == template_id == row.strategy_version_id,
        "window": snap["window"] == "is_only" and ctx.window == "is_only",
        "context": ctx.model_dump(mode="json") == ResearchContext.model_validate(expected).model_dump(mode="json"),
        # v03.4.5: an M5 snapshot ("PERIOD_M5") for an M5 template, a derived M15/H1 one for its own timeframe
        "timeframe": mr.snapshot_timeframe(snap) == getattr(session.get(FactoryStrategyVersion, template_id), "timeframe", None),
    }  # fmt: skip
    bad = [k for k, ok in checks.items() if not ok]
    if bad:
        raise CampaignError(
            f"the research snapshot does not match the pre-registration: {', '.join(bad)}"
        )
    return {"row": row.id, "row_hash": row.row_hash}


def get(session: Session, name: str) -> FactoryCampaign:
    row = session.scalars(select(FactoryCampaign).where(FactoryCampaign.name == name)).first()
    if row is None:
        raise CampaignError(f"unknown campaign {name!r}")
    return row


def budget_state(session: Session, campaign: FactoryCampaign) -> dict[str, Any]:
    """Calls used, USD spent (a reservation counts its estimate until its outcome is recorded),
    unique candidates accepted, and whether the campaign is frozen."""
    runs = list(session.scalars(select(FactoryGenerationRun).where(
        FactoryGenerationRun.campaign_id == campaign.id).order_by(FactoryGenerationRun.id)))  # fmt: skip
    reserved = [r for r in runs if r.kind == "reserved"]
    outcomes = {r.reservation_id: r for r in runs if r.kind in ("completed", "failed")}
    spent = sum(outcomes[r.id].cost_usd if r.id in outcomes else r.cost_usd for r in reserved)
    accepted = session.scalars(select(FactoryCandidate).where(
        FactoryCandidate.campaign_id == campaign.id, FactoryCandidate.status == "accepted")).all()  # fmt: skip
    frozen = session.scalars(select(FactoryCandidateEvent).where(
        FactoryCandidateEvent.campaign_id == campaign.id, FactoryCandidateEvent.event == "frozen")).first()  # fmt: skip
    budget = campaign.preregistration["budget"]
    return {"calls_used": len(reserved), "max_calls": budget["max_calls"],
            "usd_spent": round(spent, 6), "max_usd": budget["max_usd"],
            "candidates_accepted": len(accepted), "max_candidates": budget["max_candidates"],
            "pending_reservations": [r.id for r in reserved if r.id not in outcomes],
            "frozen": frozen is not None}  # fmt: skip


def lock_parent(session: Session, parent: str) -> None:
    """Serialize every reservation of one research campaign's children (PostgreSQL transaction advisory lock; the
    lock is released at COMMIT). SQLite serializes writers itself."""
    if session.get_bind().dialect.name == "postgresql":
        from sqlalchemy import text

        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"techi-ai:{parent}"}
        )


def parent_budget(session: Session, parent: str) -> dict[str, Any]:
    """The campaign-wide AI budget of research campaign ``parent``: its ``limits.max_ai_usd`` against the USD of every
    child factory campaign (a reservation counts its estimate until its outcome is recorded: ``budget_state``)."""
    from maq_api.services import config_versions as cv

    version = cv.latest_version(session, PARENT_KIND, parent)
    if version == 0:
        raise CampaignError(f"unknown research campaign {parent!r}")
    cap = float(
        cv.get_version(session, PARENT_KIND, parent, version).content["limits"]["max_ai_usd"]
    )
    children = [c for c in session.scalars(select(FactoryCampaign).order_by(FactoryCampaign.id))
                if (c.preregistration or {}).get("parent_campaign") == parent]  # fmt: skip
    spent = sum(float(budget_state(session, c)["usd_spent"]) for c in children)
    return {"max_usd": cap, "spent_usd": round(spent, 6), "remaining_usd": round(cap - spent, 6),
            "children": [c.name for c in children]}  # fmt: skip


def freeze(
    session: Session, campaign: FactoryCampaign, operator: str | None
) -> FactoryCandidateEvent:
    """D-D1: freeze every accepted candidate before any evaluation; nothing can be added later."""
    state = budget_state(session, campaign)
    if state["frozen"]:
        raise CampaignError("the campaign is already frozen")
    if state["pending_reservations"]:
        raise CampaignError("a generation call has no recorded outcome yet")
    accepted = session.scalars(select(FactoryCandidate).where(
        FactoryCandidate.campaign_id == campaign.id, FactoryCandidate.status == "accepted")
        .order_by(FactoryCandidate.id)).all()  # fmt: skip
    if not accepted:
        raise CampaignError("no accepted candidate to freeze")
    from maq_api.factory import lifecycle

    pending = [c.id for c in accepted if lifecycle.state(session, c.id) != "evidence_checked"]
    if pending:
        raise CampaignError(
            f"candidates {pending} are not registered with their evidence checked yet"
        )
    row = FactoryCandidateEvent(campaign_id=campaign.id, event="frozen", actor=operator,
                                details={"candidates": [{"id": c.id, "strategy_id": c.strategy_id,
                                                         "version_id": c.spec_sha256} for c in accepted]})  # fmt: skip
    try:
        with session.begin_nested():  # a concurrent freeze hits the campaign-event unique index
            session.add(row)
            session.flush()
    except IntegrityError:
        raise CampaignError("the campaign is already frozen") from None
    return row
