"""Automated research campaigns ``techi-research-campaign/1`` (2026-12-04): the persistent strategy lifecycle.

A campaign is an immutable versioned document (``config_versions`` kind ``research_campaign``, library mode; no
migration). Version 1 holds the operator's configuration; later versions copy it and change only the state fields
(``status``, ``events``, ``generated``, ``iterations``, ``outcome``). Progress is never stored per step: it is DERIVED
from the existing ``research_jobs`` queue (a job is identified by its spec sha256, so re-submitting is idempotent) and
the sealed ``research_evidence`` (``job_spec_sha256``). A restarted worker therefore resumes exactly where it was.

The lifecycle reuses the existing pieces only: the strategy registry (``factory.registry``), the research job queue
and worker (sandbox runs, G2 benchmark inside the run), the evidence store and importer, the experiment registry
(trial kinds of ``techi-trial-accounting/2``: gating = ``independent_hypothesis`` / ``variant`` / ``correlated``,
cost stress = ``stress_scenario``), the qualification policy (``research.qualification``), the learning engine
(``research.diagnostics`` / ``research.lessons``) and the generator firewall (``research.firewall``).

Stages per strategy version: development screen (the registered D dataset, gating cost scenario + mandatory stress
scenarios, all conjunctive) -> robustness (a second, independent D source, only for versions that passed) ->
ranking (deterministic, never AI) -> exploratory PAPER eligibility (``research.qualification``; enrollment is a
separate, released and authorized step). A failed version never stops the campaign; nothing is discarded.

Corrective release v03.9.3-rc2 (rc-0002 root causes, 2026-12-04):

* Timeframe resolution before scheduling (``research.resolution``): a strategy whose timeframe the development
  dataset cannot provide natively or by a supported deterministic aggregation is reported as a problem and never
  scheduled. M5 -> M15 / H1 and M1 -> M5 / M15 / H1 are resolved by the engine (complete buckets only).
* Planner version (``planner``): 2 for new campaigns (the warm-up counts an indicator's own timeframe, e.g. an H1
  EMA on an M5 strategy); absent = 1, the v03.9.3-rc1 rule, so existing campaigns re-plan to their recorded jobs.
* Outcome semantics: ``NO_QUALIFIED_CANDIDATE`` only after a COMPLETE evaluation. With technical failures or work
  that never ran, the outcome is ``INCONCLUSIVE`` and ``evaluation`` says why (``completed_with_technical_errors`` /
  ``incomplete``), and so it is for a techi-generator/9 campaign none of whose ideas reached a backtest; technical
  failures carry readable reasons and are never financial reasons or lessons. Outcomes
  recorded before this rule are never rewritten: ``outcome_view`` derives the same distinction at read time.
* Recovery (``recovery_body``): a linked campaign for the technically failed jobs of a finished campaign only. The
  same evaluation (strategy, dataset, costs, window, seed) is submitted again as job ``attempt`` N (a new spec hash;
  the failed records stay). Successful jobs are reused, never re-run; anything that would change the evaluation is
  refused. Accounting (OD-39): a failed attempt left no evidence and counts nothing; each recovered evaluation counts
  once, when its evidence exists (gating = a selection unit, stress = an execution only).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import math
import re
import threading
import weakref
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final, Protocol

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from maq_api.db.models import (
    FactoryStrategyVersion,
    ResearchEvidence,
    ResearchEvidenceTrade,
    ResearchJob,
)
from maq_api.factory import mechanisms as mechanism_classes
from maq_api.permissions import Permission
from maq_api.research import (
    diagnostics,
    directional,
    evidence,
    firewall,
    history_v2,
    instruments,
    jobs,
    lessons,
    qualification,
    resolution,
    spans,
    trial_ledger,
)
from maq_api.services import config_versions as cv

log = logging.getLogger(__name__)

KIND: Final = "research_campaign"
FORMAT: Final = "techi-research-campaign/1"
MODES: Final = ("existing", "generate")
STATUSES: Final = ("draft", "running", "paused", "cancelled", "completed", "stopped_limit")
TERMINAL: Final = ("cancelled", "completed", "stopped_limit")
ACTIONS: Final = {  # operator action -> (allowed from, to)
    "start": (("draft",), "running"),
    "pause": (("running",), "paused"),
    "resume": (("paused",), "running"),
    "cancel": (("draft", "running", "paused"), "cancelled"),
}
LIMIT_KEYS: Final = (
    "max_generated",
    "max_iterations",
    "max_backtests",
    "max_duration_hours",
    "max_ai_usd",
)
#: v03.9.6: the campaign-wide AI budget ceiling, a reviewed server-side code constant (one value for the api, the worker,
#: the validation and the dashboard; never a setting). It is separate from the per-call ceiling of a child factory
#: campaign (``factory.campaign.ABSOLUTE_MAX_USD``, 8.00 per call, unchanged). Raised from 8.0 to 25.0 by operator decision
#: (2026-12-05, v03.9.6-rc2). A ceiling only: every campaign budget is set and authorized explicitly by the operator.
CAMPAIGN_MAX_AI_USD: Final = 25.0
#: v03.9.6 optional allocation limits (absent = the earlier behaviour: the initial generation may use every version)
OPTIONAL_LIMIT_KEYS: Final = ("initial_generated", "max_variants_per_round", "optimization_variants_per_parent",
                               "max_optimization_variants")  # fmt: skip
HARD_LIMITS: Final = {"max_generated": 20, "max_iterations": 5, "max_backtests": 300, "max_duration_hours": 336,
                      "max_ai_usd": CAMPAIGN_MAX_AI_USD, "initial_generated": 20, "max_variants_per_round": 10,
                      # v03.9.9 (H4): subordinate to max_generated / max_backtests / max_ai_usd (never extra capacity)
                      "optimization_variants_per_parent": 6, "max_optimization_variants": 24}  # fmt: skip
ROLES: Final = ("independent_hypothesis", "variant")
INFRA_ERRORS: Final = ("broker_error", "launcher", "no launcher result", "timeout")
MAX_RETRIES: Final = 2
SHA = re.compile(r"^[0-9a-f]{64}$")
SPEC_KEYS: Final = frozenset({"format", "name", "mode", "strategies", "roles", "generation", "development",
                              "robustness", "limits", "exploratory_paper", "seed", "note", "planner",
                              "recovery", "continuation",
                              "lifecycle",  # Workstream 3: the automatic lifecycle opt-in (lifecycle_policy)
                              "evaluation", "methodology_change",  # WA-1 design R (AQ #29): the gap policy
                              "allocation_policy",  # P1-01 / P1-02: the evidence-based AI / Python allocation
                              "inherited_spaces"})  # WS-A D-5: a hybrid continuation's continued parameter spaces  # fmt: skip
#: H9: the recorded dataset substitution of a robustness resumption (``robustness_body``)
SUBSTITUTION_KEYS: Final = frozenset({"of", "from", "to", "reason", "versions", "dataset", "experiment", "note"})
#: v03.10.2 (B): the operator's explicit development-only intent for a robustness stage that cannot run on its dataset
ACKNOWLEDGE_KEY: Final = "acknowledge_unavailable"
#: v03.9.6: a linked continuation of a finished campaign (``continuation_body``)
CONTINUATION_KEYS: Final = frozenset({"of", "parent", "selection", "improved_before", "depths", "experiment", "note"})
PLANNER: Final = 2  # new campaigns; an absent planner is version 1 (v03.9.3-rc1)
#: P1-01 / P1-02 (operator direction 2026-12-08): the evidence-based AI / Python allocation and structural diversity of
#: NEW campaigns (``ALLOCATION``). Recorded at creation; ABSENT (every campaign recorded before) = the earlier behaviour,
#: byte for byte. A linked campaign (recovery / continuation / robustness resumption) keeps its parent's value.
ALLOCATION_POLICY: Final = "techi-allocation-policy/1"
RECOVERY_KEYS: Final = frozenset({"of", "attempt", "failed", "experiment", "note"})
#: 2026-12-08 (rc-0027): a recovery created from now on records ``scope: "all_stages"``: its failed ROBUSTNESS jobs are
#: re-planned as attempt N too. Absent = a recovery recorded before, which re-plans exactly as it was recorded
#: (development failures only), so its recorded jobs and failures read as they ran.
RECOVERY_SCOPE_ALL: Final = "all_stages"
#: WA-1 design R (AQ #29; operator decision 2026-12-08: a GENERAL methodology rule for every future evaluation, no
#: candidate exception, no date exclusion, every gate unchanged). New campaigns record ``evaluation.gap_policy`` and
#: plan every job with it; ABSENT = the legacy ``techi-aggregate/1`` semantics (every campaign recorded before keeps
#: its job specs and hashes). A linked recovery / robustness resumption of a legacy parent may change it only by the
#: operator's explicit, recorded ``methodology_change`` (``recovery_body`` / ``robustness_body``, never automatic).
#: Explicit exception (coordinator decision 2026-12-08): a CONTINUATION of a legacy parent stays legacy
#: (``continuation_body`` copies the parent's evaluation), because reusing the continued versions' evidence needs
#: identical job specs and parent-versus-child merit must compare one methodology.
EVALUATION_KEYS: Final = frozenset({"gap_policy"})
METHODOLOGY_KEYS: Final = frozenset({"of", "gap_policy", "reason", "note"})
METHODOLOGY_REASON: Final = "WA-1 design R, operator decision 2026-12-08 (AQ #29)"
INCONCLUSIVE: Final = "INCONCLUSIVE"
EVALUATIONS: Final = ("complete", "completed_with_technical_errors", "incomplete")
#: technical failure codes -> readable reason (never a financial reason, never a lesson)
TECHNICAL_REASONS: Final = {
    "timeframe_mismatch": "The dataset timeframe could not be resolved to the strategy timeframe (no supported "
                          "aggregation was applied).",
    "gap_open_position": "A position was open across a gap in the market data that the engine cannot price "
                         "(the gap was not a documented market closure).",
    "unsupported_strategy_feature": "The strategy uses an element the research engine does not implement.",
    "empty_window": "The dataset has no complete bar inside the evaluation window.",
    "empty_dataset": "No usable bar after resolving the dataset.",
    "generation_failed": "The paid AI generation call produced no usable proposal (see the request error: for example "
                         "a cut-off or refused answer); nothing was registered from it.",
    "generation_unavailable": "AI generation was not available to the campaign orchestrator: no AI request was sent, "
                              "nothing was reserved and no strategy was evaluated.",
    "dataset_mismatch": "The staged dataset file does not match the registered dataset.",
    "cost_model_mismatch": "The staged cost document does not match the registered cost model.",
    "strategy_mismatch": "The staged strategy does not match the registered version.",
    "holdout_refused": "The run would have read protected hold-out data and was refused.",
    "clock_unverified": "The dataset clock is not verified for a strategy that reads the session clock.",
    "timeout": "The run exceeded the sandbox time limit.",
    "launcher": "The sandbox launcher failed (infrastructure).",
    "broker_error": "The sandbox could not be started (infrastructure).",
    "cancelled_by_campaign": "Withdrawn by the campaign before it ran (not evaluated).",
    "evidence_missing": "The job finished but its evidence was not imported: the run is not evaluated. Import the "
                        "kept bundle, then run a new campaign or a continuation (the recorded outcome is never "
                        "rewritten).",
}  # fmt: skip
#: a SUCCEEDED job without imported evidence (lifecycle integrity 2026-12-09): never a pass, never "complete"
EVIDENCE_MISSING: Final = "evidence_missing: the job succeeded but no evidence record was imported for its spec"
#: failure codes a recovery never re-runs: the job would read protected hold-out data again
NON_RECOVERABLE: Final = frozenset({"holdout_refused"})
#: the highest recovery attempt of one evaluation (``jobs.BacktestJob.attempt`` le=20)
MAX_ATTEMPT: Final = 20
STATE_KEYS: Final = frozenset(
    {"status", "events", "generated", "iterations", "outcome", "experiment", "ai", "optimization",  # v03.9.9 (H4)
     "dataset_capabilities",  # v03.10.2 (B): the capability view recorded at creation (new campaigns only)
     "style_resolution",  # WS-A D-1: the style-aware evaluation resolution recorded at creation (new style campaigns)
     "population",  # SF2: the evolution controller state (evolution.controller; local / hybrid evolution only)
     "version_allocation"}  # SF2.1 (RC-0042): the finalist-aware version allocation (``VERSION_ALLOCATION``)
)
#: WS-A: keys a summary lists only when the document carries them (absent on every campaign recorded before)
ADDITIVE_VIEW_KEYS: Final = frozenset({"allocation_policy", "inherited_spaces", "style_resolution", "population",
                                       "version_allocation"})  # fmt: skip
AI_OPEN: Final = (
    "pending",
    "running",
)  # an AI request still to be answered by the api (research campaign AI step)
AI_PROBLEMS: Final = ("refused", "failed", "interrupted")
#: SF2-10: a research-director request of a hybrid evolution campaign (``evolution.controller``): its accepted candidates
#: seed the next evolution generation (screened on the search partition) and are never registered as generated versions
DIRECTOR_KIND: Final = "direct"
#: AI requests that guide research but are not part of the campaign's evaluated generation: a technical failure of one
#: never makes a fully backtested evaluation incomplete
OPTIONAL_AI_KINDS: Final = ("improve", DIRECTOR_KIND)
NO_CANDIDATE: Final = "NO_QUALIFIED_CANDIDATE"
TF_MINUTES: Final = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}
SESSION_MINUTES: Final = 23 * 60  # XAUUSD trades about 23 h per session


def _bad(message: str, field_: str = "campaign") -> cv.VersionError:
    return cv.VersionError(422, "invalid_campaign", message, field_)


def _pos(value: Any, cap: float, name: str, integral: bool = True) -> None:
    ok = isinstance(value, int if integral else int | float) and not isinstance(value, bool)
    if not ok or not 0 <= value <= cap:
        raise _bad(f"limits.{name}: 0..{cap}", "limits")


def _validate_allocation(mode: str, limits: Mapping[str, Any]) -> None:
    """v03.9.6: the initial generation never consumes the capacity reserved for improvement rounds."""
    total, rounds = int(limits["max_generated"]), int(limits["max_iterations"])
    initial = int(limits.get("initial_generated", total if mode == "generate" else 0))
    per_round = int(limits.get("max_variants_per_round", 10))
    if initial > total:
        raise _bad(f"limits: initial_generated {initial} is above max_generated {total}", "limits")
    if mode == "generate" and initial < 1:
        raise _bad("a 'generate' campaign needs initial_generated >= 1", "limits")
    if mode == "existing" and "initial_generated" in limits and initial != 0:
        raise _bad("an 'existing' campaign generates no initial strategies (initial_generated 0)", "limits")
    if per_round < 1:
        raise _bad("limits: max_variants_per_round >= 1", "limits")
    if "initial_generated" in limits and rounds > 0 and total - initial < 1:
        raise _bad(f"limits: {rounds} improvement round(s) need reserved capacity: max_generated - initial_generated "
                   f">= 1 ({total} - {initial})", "limits")  # fmt: skip


#: SF2.1 (Research 009 / RC-0042): the finalist-aware version allocation of NEW campaigns, recorded at creation as
#: ``version_allocation``. An evolution campaign (research_mode local / hybrid_evolution) reserves explicit capacity for
#: the evolution's finalists: initial + finalists + reserved_for_improvement <= max_generated. ABSENT (every campaign
#: recorded before) = the earlier ``allocation`` report, byte for byte; the registration guards (``remaining_capacity``)
#: apply to every campaign, because ``max_generated`` was always a hard limit.
VERSION_ALLOCATION: Final = "techi-version-allocation/2"
#: the origins a generated version is counted under (``capacity_origin``)
CAPACITY_ORIGINS: Final = ("initial", "finalist", "improvement", "variant")


def _generation_of(doc: Mapping[str, Any]) -> Mapping[str, Any] | None:
    gen = doc.get("generation")
    return gen if isinstance(gen, Mapping) else None


def _evolution_of(generation: Mapping[str, Any] | None) -> tuple[str, int] | None:
    """(research mode, requested finalists) of an evolution ``generation`` block, else None (AI research)."""
    if not isinstance(generation, Mapping):
        return None
    from maq_api.evolution import controller as evolution

    mode = str(generation.get("research_mode") or "ai")
    if mode not in evolution.EVOLUTION_MODES:
        return None
    evo = generation.get("evolution") if isinstance(generation.get("evolution"), Mapping) else {}
    requested = evo.get("finalists", evolution.DEFAULTS["finalists"])  # type: ignore[union-attr]
    return mode, int(requested) if isinstance(requested, int) and not isinstance(requested, bool) else 0


def allocation(limits: Mapping[str, Any], mode: str, generation: Mapping[str, Any] | None = None) -> dict[str, int]:
    """The campaign's version allocation (initial generation, improvement reserve, per round), as validated.
    v03.9.9 (H2): ``rounds_possible`` = the most rounds that can run (each round creates at least one version).
    ``rounds_guaranteed`` = the rounds the reserved CAPACITY covers (every round creating its full ``per_round``
    versions); it is capacity, never a promise that a round executes: a round also needs an eligible parent and the
    other ``STOP_RULES`` (the rounds that ran: ``generation_summary``'s ``improvement_rounds``). ``rounds`` stays the
    configured maximum.

    SF2.1: with ``generation`` (a body to create, or a campaign recorded with ``VERSION_ALLOCATION``:
    ``version_allocation``) an EVOLUTION campaign also reserves ``finalists`` = min(requested evolution finalists,
    max_generated - initial - max_iterations x per_round) and ``reserved_for_improvement`` = max_generated - initial -
    finalists (``unallocated`` = what no origin may use). Local research makes no AI request: ``initial`` and the
    improvement reserve are 0. An absent ``initial_generated`` of hybrid evolution leaves the finalists and the rounds
    their capacity. AI research (and no ``generation``) reports exactly the earlier allocation."""
    total = int(limits["max_generated"])
    initial = int(limits.get("initial_generated", total if mode == "generate" else 0))
    rounds, per_round = int(limits["max_iterations"]), int(limits.get("max_variants_per_round", 10))
    evo = _evolution_of(generation)
    finalists: int | None = None
    if evo is None:
        reserved = total - initial
    else:
        research_mode, requested = evo
        local = research_mode == "local"
        need = 0 if local else rounds * per_round
        if local:
            initial = 0
        elif "initial_generated" not in limits and mode == "generate":
            initial = max(total - requested - need, 1)
        finalists = max(min(requested, total - initial - need), 0)
        reserved = 0 if local else total - initial - finalists
    out = {"total": total, "initial": initial, "reserved_for_improvement": reserved,
           "rounds": rounds, "per_round": per_round,
           "rounds_guaranteed": min(rounds, math.ceil(reserved / per_round)) if reserved > 0 and per_round > 0 else 0,
           "rounds_possible": min(rounds, max(reserved, 0))}  # fmt: skip
    if evo is not None and finalists is not None:
        out.update(finalists=finalists, finalists_requested=evo[1],
                   unallocated=max(total - initial - finalists - max(reserved, 0), 0))  # fmt: skip
    return out


def version_allocation(doc: Mapping[str, Any]) -> dict[str, int]:
    """SF2.1: ``allocation`` of a campaign document or of a body to create. A RECORDED campaign (it has a ``status``)
    reads the finalist-aware allocation only when it was created with ``VERSION_ALLOCATION`` (absent = the earlier
    report, never re-interpreted); a body (no ``status``: the validation, the wizard, create) is a new campaign."""
    recorded = "status" in doc
    generation = doc.get("generation") if (not recorded or doc.get("version_allocation") == VERSION_ALLOCATION) \
        else None  # fmt: skip
    return allocation(doc["limits"], str(doc["mode"]), generation if isinstance(generation, Mapping) else None)


def capacity_origin(entry: Mapping[str, Any]) -> str:
    """The origin a generated version is counted under (``CAPACITY_ORIGINS``): an evolution finalist, a Python
    variant, an AI improvement (it has a parent) or an initial AI version."""
    from maq_api.evolution import controller as evolution

    origin = entry.get("origin")
    if origin == evolution.ORIGIN:
        return "finalist"
    if origin == OPTIMIZATION_ORIGIN:
        return "variant"
    return "improvement" if entry.get("parent") else "initial"


def remaining_capacity(content: Mapping[str, Any], origin: str) -> int:
    """SF2.1: the versions a campaign may still register for ``origin`` (``CAPACITY_ORIGINS``). Pure: reads only the
    document. Never above ``max_generated`` - generated (the hard limit, every campaign), and

    * ``initial``: within the initial allocation;
    * ``finalist``: within the finalist allocation (``VERSION_ALLOCATION`` campaigns; 0 for AI research) and never the
      versions still owed to the configured improvement rounds (``VERSION_ALLOCATION``: the improvement reserve not yet
      used; earlier campaigns: rounds left x per round, the ``ai_reserve`` rule without its stop check);
    * ``improvement`` / ``variant``: never the finalist allocation still owed to an evolution that has not finished.

    The caller re-reads it after every registration (it counts ``content["generated"]``), inside the transaction that
    writes the document with ``base_version`` (``tick`` / ``ai_step``: a concurrent writer's version wins, the other
    write is refused and its transaction rolled back, so two writers never both use the last version)."""
    if origin not in CAPACITY_ORIGINS:
        raise ValueError(f"origin: one of {', '.join(CAPACITY_ORIGINS)}")
    limits = content["limits"]
    generated = content.get("generated") or []
    hard = int(limits["max_generated"]) - len(generated)
    used = dict.fromkeys(CAPACITY_ORIGINS, 0)
    for g in generated:
        used[capacity_origin(g)] += 1
    a = version_allocation(content)
    evo = _evolution_of(content.get("generation"))
    explicit = "finalists" in a  # the finalist-aware allocation (VERSION_ALLOCATION) of an evolution campaign
    if origin == "initial":
        return max(min(a["initial"] - used["initial"], hard), 0)
    if origin == "finalist":
        if evo is None:
            return 0
        if evo[0] == "local":
            owed = 0
        elif explicit:
            owed = max(a["reserved_for_improvement"] - used["improvement"] - used["variant"], 0)
        else:
            owed = max((int(limits["max_iterations"]) - _iterations_used(content)) * a["per_round"], 0)
        slot = a["finalists"] - used["finalist"] if explicit else hard
        return max(min(slot, hard - owed), 0)
    phase = (content.get("population") or {}).get("phase")
    owed = max(a["finalists"] - used["finalist"], 0) if explicit and phase not in ("complete", "stopped") else 0
    return max(hard - owed, 0)


def finalist_capacity(content: Mapping[str, Any]) -> int:
    """SF2.1: the evolution finalists a campaign may still register (``remaining_capacity(content, "finalist")``):
    the evolution controller checks it before registering each selected finalist and records a refusal explicitly."""
    return remaining_capacity(content, "finalist")


def finalist_capacity_problem(limits: Mapping[str, Any], mode: str, generation: Mapping[str, Any] | None) -> str | None:
    """SF2.1, at creation of a NEW (non-linked) campaign only (recorded campaigns are never re-validated): why the
    evolution's requested finalists do not fit beside the initial generation and the improvement rounds, or None."""
    evo = _evolution_of(generation)
    if evo is None:
        return None
    a = allocation(limits, mode, generation)
    if a["finalists"] >= evo[1]:
        return None
    need = 0 if evo[0] == "local" else a["rounds"] * a["per_round"]
    return (f"limits: the evolution's {evo[1]} finalist(s) do not fit: max_generated {a['total']} - initial_generated "
            f"{a['initial']} - improvement rounds {a['rounds'] if need else 0} x {a['per_round']} version(s) = "
            f"{a['total'] - a['initial'] - need} version(s) left for finalists; lower initial_generated, "
            "generation.evolution.finalists, max_iterations or max_variants_per_round, or raise max_generated "
            f"(at least {a['initial'] + need + evo[1]})")  # fmt: skip


def hybrid_capacity(limits: Mapping[str, Any], mode: str, generation: Mapping[str, Any] | None = None) -> int:
    """v03.9.9 (H6): the versions a hybrid campaign leaves for Python exploration: the improvement reserve minus the
    configured AI rounds' versions, at most ``max_optimization_variants`` (never extra capacity). SF2.1: with
    ``generation``, an evolution campaign's reserve excludes its finalists."""
    a = allocation(limits, mode, generation)
    cap = int(limits.get("max_optimization_variants", 16))
    return max(min(a["reserved_for_improvement"] - a["rounds"] * a["per_round"], cap), 0)


def round_capacity_problem(limits: Mapping[str, Any], mode: str) -> str | None:
    """v03.9.9 (H2): a NEW campaign may not configure more improvement rounds than versions reserved for them (every
    round creates at least one version, so the extra rounds could never run). Checked at creation only: recorded
    campaigns are never re-validated against it."""
    if "initial_generated" not in limits or int(limits["max_iterations"]) <= 0:
        return None
    a = allocation(limits, mode)
    if a["rounds"] > a["reserved_for_improvement"]:
        return (f"limits: {a['rounds']} improvement round(s) cannot all run: each round creates at least one version "
                f"and only {a['reserved_for_improvement']} version(s) are reserved for improvement (max_generated - "
                f"initial_generated); lower max_iterations to at most {a['reserved_for_improvement']} or raise "
                "max_generated")  # fmt: skip
    return None


# ---------------------------------------------------------------------------- WS-A D-2: backend-authoritative capacity
EFFECTIVE_ALLOCATION_FORMAT: Final = "techi-effective-allocation/1"


def development_backtests_per_version(development: Mapping[str, Any]) -> int:
    """The development runs of one version: the gating scenario + every stress scenario (``plan``)."""
    return 1 + len(development.get("stress_scenarios") or [])


def backtests_per_version(development: Mapping[str, Any], robustness: Mapping[str, Any]) -> int:
    """WS-A D-2: the full plan of one version (``plan``): development (gating + every stress scenario), doubled when the
    robustness stage is enabled. The ONE value ``optimization_plan``, ``continuation_body``, ``create`` and the
    validation / summary capacity read (never a fixed 4)."""
    return development_backtests_per_version(development) * (2 if robustness.get("enabled") else 1)


def exploration_room(limits: Mapping[str, Any], *, used: int, generated: int, reserve: int, planned_jobs: int,
                     per_version: int) -> dict[str, int]:  # fmt: skip
    """v03.9.9 (H4 / H6) arithmetic of ``optimization_plan``: the Python variants a cycle may still create, limited by
    the campaign's optimization cap, the versions left after the AI reserve and the backtests left (whole versions of
    the full plan) after the AI reserve. Pure; ``effective_allocation`` reads the same function."""
    left_campaign = int(limits.get("max_optimization_variants", OPTIMIZATION_DEFAULTS["max_optimization_variants"])) - used
    left_versions = int(limits["max_generated"]) - generated - reserve
    left_backtests = (int(limits["max_backtests"]) - planned_jobs) // per_version - reserve
    return {"left_campaign": left_campaign, "left_versions": left_versions, "left_backtests": left_backtests,
            "room": min(left_campaign, left_versions, left_backtests)}  # fmt: skip


def effective_allocation(spec: Mapping[str, Any], existing_backtests: int | None = None) -> dict[str, Any] | None:
    """WS-A D-2: ``_effective_allocation``, or None when the body cannot be read (the validation reports why; never a
    500 and never a create refusal of its own)."""
    try:
        return _effective_allocation(spec, existing_backtests)
    except (KeyError, TypeError, ValueError, AttributeError, ZeroDivisionError):
        return None


def _allocation_research_mode(spec: Mapping[str, Any]) -> str:
    """F21: the campaign's research mode (``ai`` | ``local`` | ``hybrid_evolution``); absent or unknown = ``ai``."""
    generation = spec.get("generation")
    mode = generation.get("research_mode") if isinstance(generation, Mapping) else None
    return mode if mode in ("local", "hybrid_evolution") else "ai"


#: MI-W1: the limits a Local campaign never uses (no initial AI versions, no improvement rounds)
LOCAL_UNUSED_LIMITS: Final = ("initial_generated", "max_variants_per_round")


def ai_budget_applies(spec: Mapping[str, Any]) -> bool:
    """MI-W1: whether the campaign has an external AI budget at all. Local algorithmic research makes no AI request:
    its budget is not applicable (0 usable), whatever a legacy record stored (rc-0044 / rc-0045 recorded 0.01). Read
    time only: a recorded document is never rewritten."""
    return _allocation_research_mode(spec) != "local"


def usable_ai_usd(spec: Mapping[str, Any]) -> float:
    """MI-W1: the AI budget the campaign may spend: ``limits.max_ai_usd``, or 0 for Local research."""
    return float(spec["limits"]["max_ai_usd"]) if ai_budget_applies(spec) else 0.0


def local_limits(spec: Mapping[str, Any]) -> dict[str, Any]:
    """MI-W1 / MI-W5, NEW campaigns only (``create`` without ``linked``): a Local campaign records ``max_ai_usd`` 0 (no
    usable AI budget) and none of ``LOCAL_UNUSED_LIMITS`` (``allocation`` ignores them for Local research), so a value
    left over from another mode or a hidden field can never refuse it. AI / Hybrid bodies are returned unchanged."""
    limits = spec.get("limits")
    if ai_budget_applies(spec) or not isinstance(limits, Mapping):
        return dict(spec)
    clean = {k: v for k, v in limits.items() if k not in LOCAL_UNUSED_LIMITS}
    clean["max_ai_usd"] = 0.0
    return {**spec, "limits": clean}


def _effective_allocation(spec: Mapping[str, Any], existing_backtests: int | None = None) -> dict[str, Any] | None:
    """WS-A D-2 (``techi-effective-allocation/1``): the campaign's effective allocation, computed by the backend from
    its limits AND its evaluation (never a fixed backtests-per-version). ``spec`` = a campaign body or document (mode,
    limits, development, robustness, generation). ``existing_backtests`` = the runs already planned before the first
    exploration opportunity besides the initial generation (a continuation's reused evidence; default: the selected
    strategies' development runs).

    * ``initial_versions`` / ``ai_improvement_versions`` (rounds x per round within the reserved versions, the AI
      reserve of ``ai_reserve`` before any round ran) / ``python_variants_first_opportunity`` (the SAME arithmetic as
      ``optimization_plan`` right after the initial generation was screened on development: ``exploration_room``);
    * ``development_backtests`` / ``robustness_backtests`` (every version of the allocation; robustness runs only for
      versions that pass, so it is an upper bound) / ``reserved_backtests`` (the AI rounds' full plans);
    * ``min_max_backtests``: the smallest ``max_backtests`` with which the first opportunity still holds the AI reserve
      and (hybrid) one Python variant; ``default_max_backtests``: every version's full plan (the value the dashboard
      uses instead of multiplying), capped by the hard limit.

    None when the body cannot be read (the validation reports why). Read only."""
    try:
        limits = spec["limits"]
        development, robustness = spec["development"], spec["robustness"]
        alloc = version_allocation(spec)  # SF2.1: an evolution campaign's finalists have their own capacity
        dev_pv = development_backtests_per_version(development)
        per_version = backtests_per_version(development, robustness)
        strategies_ = [s for s in spec.get("strategies") or [] if isinstance(s, str)]
        existing = int(existing_backtests) if existing_backtests is not None else len(strategies_) * dev_pv
        is_hybrid = (spec.get("generation") or {}).get("hybrid") is True
        templates = bool((spec.get("generation") or {}).get("templates"))
        max_backtests = limits.get("max_backtests")
        max_generated = int(limits["max_generated"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    initial, rounds, per_round = alloc["initial"], alloc["rounds"], alloc["per_round"]
    finalists = alloc.get("finalists", 0)  # SF2.1: absent (AI research, earlier campaigns) = none
    reserve = max(min(rounds * per_round, max_generated - initial - finalists, alloc["reserved_for_improvement"]), 0) \
        if templates else 0  # fmt: skip
    planned_first = existing + (initial + finalists) * dev_pv
    python = 0
    limited_by: str | None = None
    room: dict[str, int] | None = None
    if is_hybrid and isinstance(max_backtests, int):
        room = exploration_room(limits, used=0, generated=initial + finalists, reserve=reserve,
                                planned_jobs=planned_first, per_version=per_version)  # fmt: skip
        python = max(room["room"], 0)
        limited_by = min((("optimization_cap", room["left_campaign"]), ("versions", room["left_versions"]),
                          ("backtests", room["left_backtests"])), key=lambda x: x[1])[0]  # fmt: skip
    versions = initial + finalists + reserve + python
    hard = int(HARD_LIMITS["max_backtests"])
    research_mode = _allocation_research_mode(spec)
    ai_usd = limits.get("max_ai_usd")
    # F21: ``mode`` follows generation.research_mode (local / hybrid_evolution), else Python exploration (hybrid) or
    # AI only, exactly as before; ``research_mode`` / ``python_exploration`` / ``uses_ai`` / ``max_ai_usd`` are additive
    # (a record without generation.research_mode reads as AI research, byte for byte).
    mode = research_mode if research_mode in ("local", "hybrid_evolution") else "hybrid" if is_hybrid else "ai_only"
    return {"format": EFFECTIVE_ALLOCATION_FORMAT, "mode": mode,
            "research_mode": research_mode, "python_exploration": is_hybrid, "uses_ai": research_mode != "local",
            "max_ai_usd": 0 if research_mode == "local" else ai_usd if isinstance(ai_usd, (int, float)) else None,
            "backtests_per_version": per_version, "development_backtests_per_version": dev_pv,
            "robustness_enabled": bool(robustness.get("enabled")),
            "initial_versions": initial, "ai_rounds": rounds, "ai_versions_per_round": per_round,
            "ai_improvement_versions": reserve, "python_variants_first_opportunity": python,
            **({"finalist_versions": finalists} if "finalists" in alloc else {}),  # SF2.1 (evolution campaigns only)
            "python_room_limited_by": limited_by if is_hybrid else None,
            "existing_backtests": existing, "first_opportunity_planned_backtests": planned_first,
            "first_opportunity": room,
            "development_backtests": versions * dev_pv,  # the new versions' development runs (existing runs apart)
            "robustness_backtests": versions * dev_pv if robustness.get("enabled") else 0,
            "reserved_backtests": reserve * per_version,
            "max_backtests": max_backtests if isinstance(max_backtests, int) else None,
            "min_max_backtests": min(planned_first + (reserve + (1 if is_hybrid else 0)) * per_version, hard),
            "default_max_backtests": min(existing + max_generated * per_version, hard),
            "rule": "python_variants_first_opportunity = min(max_optimization_variants, max_generated - initial - "
                    "AI reserve, (max_backtests - planned backtests) // backtests_per_version - AI reserve), planned "
                    "backtests = existing runs + initial versions x development runs (optimization_plan)"}  # fmt: skip


def hybrid_backtests_problem(spec: Mapping[str, Any]) -> str | None:
    """WS-A D-2, at creation of a NEW (non-linked) hybrid campaign only (recorded campaigns are never re-validated):
    why Python exploration could never start at its first opportunity for lack of backtests, naming the required
    ``max_backtests``, or None."""
    if (spec.get("generation") or {}).get("hybrid") is not True:
        return None
    found = effective_allocation(spec)
    if found is None or found["first_opportunity"] is None or found["python_variants_first_opportunity"] >= 1:
        return None
    room = found["first_opportunity"]
    if room["left_backtests"] >= 1:  # the versions or the optimization cap are the limit: hybrid_capacity says why
        return None
    return (f"limits: max_backtests {found['max_backtests']} leaves no backtest for Python exploration at its first "
            f"opportunity: ({found['max_backtests']} - {found['first_opportunity_planned_backtests']} planned development "
            f"backtests) // {found['backtests_per_version']} backtests per version - {found['ai_improvement_versions']} "
            f"version(s) reserved for the AI rounds = {room['left_backtests']}; raise max_backtests to at least "
            f"{found['min_max_backtests']} (default {found['default_max_backtests']}: every version's full plan)")  # fmt: skip


def _validate(content: dict[str, Any], session: Session) -> dict[str, Any]:
    extra = set(content) - SPEC_KEYS - STATE_KEYS
    if extra:
        raise _bad(f"unknown field {sorted(extra)[0]}", sorted(extra)[0])
    if content.get("format") != FORMAT:
        raise _bad(f"format: {FORMAT}", "format")
    name = content.get("name")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
        raise _bad("name: 1..80 characters", "name")
    if content.get("mode") not in MODES:
        raise _bad(f"mode: one of {', '.join(MODES)}", "mode")
    strategies = content.get("strategies") or []
    if not isinstance(strategies, list) or len(strategies) > 30 or not all(isinstance(s, str) and SHA.match(s)
                                                                            for s in strategies):  # fmt: skip
        raise _bad("strategies: at most 30 registered strategy version ids", "strategies")
    if content["mode"] == "existing" and not strategies:
        raise _bad(
            "an 'existing' campaign selects at least one registered strategy version", "strategies"
        )
    known = set(
        session.scalars(
            select(FactoryStrategyVersion.id).where(FactoryStrategyVersion.id.in_(strategies))
        )
    )
    if set(strategies) - known:
        raise _bad("every strategy must be a registered version", "strategies")
    roles = content.get("roles") or {}
    if not isinstance(roles, dict) or any(k not in strategies or not isinstance(v, dict)
                                          or v.get("kind") not in ROLES
                                          or (v.get("parent") is not None and v.get("parent") not in strategies)
                                          for k, v in roles.items()):  # fmt: skip
        raise _bad(
            "roles: {version: {kind: independent_hypothesis|variant, parent: version}}", "roles"
        )
    dev = content.get("development")
    if not isinstance(dev, dict) or set(dev) != {
        "dataset",
        "cost_profile",
        "gating_scenario",
        "stress_scenarios",
    }:
        raise _bad(
            "development: {dataset, cost_profile, gating_scenario, stress_scenarios}", "development"
        )
    if not SHA.match(str(dev["dataset"])) or not isinstance(dev["stress_scenarios"], list) \
            or not dev["stress_scenarios"] or dev["gating_scenario"] in dev["stress_scenarios"]:  # fmt: skip
        raise _bad(
            "development: a dataset sha256, a gating scenario and >= 1 other stress scenario",
            "development",
        )
    rob = content.get("robustness")
    if not isinstance(rob, dict) or not {"enabled", "dataset"} <= set(rob) <= {"enabled", "dataset", "substitution",
                                                                                ACKNOWLEDGE_KEY} \
            or not isinstance(rob["enabled"], bool) or not isinstance(rob.get(ACKNOWLEDGE_KEY, False), bool) or (rob["enabled"] and not SHA.match(str(rob["dataset"]))) \
            or (rob["enabled"] and rob["dataset"] == dev["dataset"]):  # fmt: skip
        raise _bad("robustness: {enabled, dataset}: a second, independent D dataset", "robustness")
    sub = rob.get("substitution")
    if "substitution" in rob and (not isinstance(sub, dict) or set(sub) != SUBSTITUTION_KEYS
                                  or not re.match(r"^rc-[0-9]{4,6}$", str(sub["of"]))
                                  or not SHA.match(str(sub["from"])) or sub["to"] != rob["dataset"]
                                  or sub["from"] == sub["to"] or not rob["enabled"]):  # fmt: skip
        raise _bad("robustness.substitution: the recorded dataset substitution of a robustness resumption "
                   f"({', '.join(sorted(SUBSTITUTION_KEYS))}; to = the robustness dataset)", "robustness")  # fmt: skip
    limits = content.get("limits")
    if not isinstance(limits, dict) or not set(LIMIT_KEYS) <= set(limits) <= {*LIMIT_KEYS, *OPTIONAL_LIMIT_KEYS}:
        raise _bad(f"limits: {', '.join(LIMIT_KEYS)} (optional: {', '.join(OPTIONAL_LIMIT_KEYS)})", "limits")
    for key in (*LIMIT_KEYS, *(k for k in OPTIONAL_LIMIT_KEYS if k in limits)):
        _pos(limits[key], HARD_LIMITS[key], key, integral=key != "max_ai_usd")
    for key in ("optimization_variants_per_parent", "max_optimization_variants"):  # v03.9.9 (H4): at least one
        if key in limits and limits[key] < 1:
            raise _bad(f"limits.{key}: 1..{HARD_LIMITS[key]}", "limits")
    if limits["max_backtests"] < 1 or limits["max_duration_hours"] < 1:
        raise _bad("limits: at least one backtest and one hour", "limits")
    if content["mode"] == "generate" and limits["max_generated"] < 1:
        raise _bad("a 'generate' campaign needs max_generated >= 1", "limits")
    _validate_allocation(content["mode"], limits)
    paper = content.get("exploratory_paper")
    if not isinstance(paper, dict) or set(paper) != {"auto_enroll", "max_strategies"} or not isinstance(
            paper["auto_enroll"], bool) or not isinstance(paper["max_strategies"], int) or not 0 <= paper["max_strategies"] <= 3:  # fmt: skip
        raise _bad("exploratory_paper: {auto_enroll, max_strategies 0..3}", "exploratory_paper")
    generation = content.get("generation")
    if generation is not None and "templates" in generation:
        _validate_generation(generation, session)
    if content["mode"] == "generate" and not (
        isinstance(generation, dict) and generation.get("templates")
    ):
        raise _bad(
            "generation: {model, templates, objective} for a 'generate' campaign", "generation"
        )
    if not isinstance(content.get("seed"), int) or not 0 <= content["seed"] < 2**31:
        raise _bad("seed: 0..2^31-1", "seed")
    if content.get("planner") not in (None, 1, PLANNER):
        raise _bad(f"planner: 1 or {PLANNER}", "planner")
    if content.get("allocation_policy") not in (None, ALLOCATION_POLICY):  # P1-01 / P1-02 (absent = the earlier)
        raise _bad(f"allocation_policy: {ALLOCATION_POLICY}", "allocation_policy")
    if content.get("version_allocation") not in (None, VERSION_ALLOCATION):  # SF2.1 (absent = the earlier allocation)
        raise _bad(f"version_allocation: {VERSION_ALLOCATION}", "version_allocation")
    cont = content.get("continuation")
    if cont is not None and (
        not isinstance(cont, dict) or set(cont) != CONTINUATION_KEYS
        or not re.fullmatch(r"rc-[0-9]{4,6}", str(cont["of"]))
        or cont["selection"] not in ("merit", "manual")
        or (cont["parent"] is not None and (not SHA.match(str(cont["parent"])) or cont["parent"] not in strategies))
        or (cont["selection"] == "manual") != (cont["parent"] is not None)
        or not isinstance(cont["improved_before"], list) or not isinstance(cont["depths"], dict)
    ):  # fmt: skip
        raise _bad("continuation: {of, parent (manual) | null (merit), selection, improved_before, depths, experiment,"
                   " note}", "continuation")
    if cont is not None and content.get("recovery") is not None:
        raise _bad("a campaign is a recovery or a continuation, never both", "continuation")
    problem = _inherited_spaces_problem(content)  # WS-A D-5 (absent = the earlier document)
    if problem:
        raise _bad(problem, "inherited_spaces")
    rec = content.get("recovery")
    if rec is not None and (
        not isinstance(rec, dict) or set(rec) - {"scope"} != RECOVERY_KEYS
        or rec.get("scope", RECOVERY_SCOPE_ALL) != RECOVERY_SCOPE_ALL
        or not re.fullmatch(r"rc-[0-9]{4,6}", str(rec["of"]))
        or not isinstance(rec["attempt"], int) or not 2 <= rec["attempt"] <= 20
        or not isinstance(rec["failed"], list) or not rec["failed"]
        or not all(isinstance(x, str) and SHA.match(x) for x in rec["failed"])
    ):  # fmt: skip
        raise _bad(
            "recovery: {of, attempt 2..20, failed: [spec sha256], experiment, note[, scope all_stages]}",
            "recovery",
        )
    # WA-1 design R: absent = legacy (every campaign recorded before)
    problem = _methodology_problem(content)
    if problem:
        raise _bad(problem, "evaluation")
    from maq_api.research import lifecycle_policy

    lifecycle_problem = lifecycle_policy.problem(content.get("lifecycle"))  # absent = the behaviour before W3
    if lifecycle_problem:
        raise _bad(lifecycle_problem, "lifecycle")
    if content.get("status") not in STATUSES:
        raise _bad(f"status: one of {', '.join(STATUSES)}", "status")
    return content


def gap_policy(content: Mapping[str, Any]) -> str | None:
    """WA-1 design R: the recorded gap policy of the campaign's evaluation; None = legacy ``techi-aggregate/1``."""
    value = (content.get("evaluation") or {}).get("gap_policy")
    return str(value) if value is not None else None


def _methodology_problem(content: Mapping[str, Any]) -> str | None:
    """WA-1 design R: ``evaluation`` = {gap_policy} with a known policy; ``methodology_change`` only on a linked
    recovery / robustness resumption of the parent it names, from the legacy policy to the recorded one."""
    ev = content.get("evaluation")
    if ev is not None and (not isinstance(ev, dict) or set(ev) != EVALUATION_KEYS
                           or ev["gap_policy"] not in jobs.GAP_POLICIES):  # fmt: skip
        return f"evaluation: {{gap_policy: {' | '.join(jobs.GAP_POLICIES)}}}"
    change = content.get("methodology_change")
    if change is None:
        return None
    link = (content.get("recovery") or {}).get("of") or \
        ((content.get("robustness") or {}).get("substitution") or {}).get("of")  # fmt: skip
    gp = change.get("gap_policy") if isinstance(change, dict) else None
    if not isinstance(change, dict) or set(change) != METHODOLOGY_KEYS or link is None or change["of"] != link \
            or gp != {"from": None, "to": gap_policy(content)} or gp["to"] is None \
            or not isinstance(change["reason"], str) or not 1 <= len(change["reason"]) <= 200 \
            or not isinstance(change["note"], str):  # fmt: skip
        return (
            "methodology_change: {of, gap_policy: {from: null, to: evaluation.gap_policy}, reason, "
            "note}, only on the linked recovery / robustness resumption of the parent it names"
        )
    return None


def recorded_evaluation(spec: Mapping[str, Any], linked: bool) -> dict[str, Any] | None:
    """WA-1 design R: the evaluation a new campaign records. A fresh campaign always uses the current gap policy (the
    rule applies to every future evaluation); a linked body (built by the server) keeps what it carries: its parent's
    evaluation, or the operator's explicit methodology change."""
    if linked:
        return dict(spec["evaluation"]) if isinstance(spec.get("evaluation"), Mapping) else None
    current = {"gap_policy": jobs.GAP_POLICY_CURRENT}
    if spec.get("evaluation") not in (None, current):
        raise _bad(
            f"evaluation: new campaigns use gap_policy {jobs.GAP_POLICY_CURRENT} (WA-1 design R)",
            "evaluation",
        )
    return current


GENERATION_KEYS: Final = frozenset({"model", "effort", "objective", "templates", "retry_on_truncation", "hybrid",
                                    "style",  # v03.10.2 (C): the optional trading style profile
                                    "generator",  # WS-DE: the recorded generator (absent = techi-generator/6 / /7)
                                    "classifier",  # the mechanism classifier of /9 (absent = 3, ``classifier_of``)
                                    "research_mode", "evolution"})  # SF2: AI | local | hybrid_evolution research
#: v03.9.5-rc2: the error text a cut-off answer is recorded with (factory.generator.record)
TRUNCATED: Final = "stop_reason: max_tokens"


def _validate_generation(generation: Mapping[str, Any], session: Session) -> None:
    """v03.9.4 (OD-45): the AI configuration of a campaign: a verified research model (``factory/research_models.yaml``,
    the single pricing source of research generation), an optional effort and objective, and 1..6 factory templates
    (the strategy families) that have genuine evidence and a techi-market-research/2 snapshot."""
    from maq_api.factory import campaign as fc
    from maq_api.factory import research_models as rm

    extra = set(generation) - GENERATION_KEYS
    if extra:
        raise _bad(f"generation: unknown field {sorted(extra)[0]}", "generation")
    from maq_api.evolution import controller as evolution

    try:  # SF2: the research mode and its evolution settings (absent = AI research, the earlier behaviour)
        evolution.validate_config(generation)
        evolution.check_structure(session, generation)  # SF2.2: mechanisms the template's grammar can generate
    except evolution.EvolutionRefused as error:
        raise _bad(str(error), "generation") from None
    if generation.get("research_mode") == "local" and generation.get("model") is None:
        if generation.get("effort") is not None or generation.get("hybrid"):
            raise _bad("generation: local algorithmic research takes no AI model, effort or hybrid optimization",
                       "generation")  # fmt: skip
        entry = None
    else:
        try:
            entry = rm.require_verified(str(generation.get("model")))
        except rm.ResearchModelError as error:
            raise _bad(f"generation.model: {error}", "generation") from None
    effort = generation.get("effort")
    if entry is not None and effort is not None and effort not in entry.capabilities.effort_levels:
        raise _bad(
            f"generation.effort: one of {', '.join(entry.capabilities.effort_levels)}", "generation"
        )
    if "retry_on_truncation" in generation and not isinstance(generation["retry_on_truncation"], bool):
        raise _bad("generation.retry_on_truncation: true or false", "generation")
    if "hybrid" in generation and not isinstance(generation["hybrid"], bool):  # v03.9.9 (H4)
        raise _bad("generation.hybrid: true or false", "generation")
    if "generator" in generation and generation["generator"] not in GENERATORS:  # WS-DE (absent = v6 / v7)
        raise _bad(f"generation.generator: {' | '.join(GENERATORS)}", "generation")
    if "classifier" in generation and (generation["classifier"] not in mechanism_classes.CLASSIFIERS
                                       or generation.get("generator") != GENERATOR_V9):  # fmt: skip
        raise _bad(f"generation.classifier: one of {mechanism_classes.CLASSIFIERS} with {GENERATOR_V9}", "generation")
    if "style" in generation:  # v03.10.2 (C): an optional trading style profile (research.styles)
        from maq_api.research import styles

        if not isinstance(generation["style"], str) or generation["style"] not in styles.PROFILES:
            raise _bad(f"generation.style: one of {', '.join(styles.PROFILES)}", "generation")
    objective = generation.get("objective")
    if objective is not None:
        if (
            not isinstance(objective, str)
            or not fc.OBJECTIVE_MIN <= len(objective) <= fc.OBJECTIVE_MAX
        ):
            raise _bad(
                f"generation.objective: {fc.OBJECTIVE_MIN}..{fc.OBJECTIVE_MAX} characters",
                "generation",
            )
        problems = fc.objective_problems(objective)
        if problems:
            raise _bad("generation.objective: " + "; ".join(problems), "generation")
    templates = generation.get("templates")
    if (
        not isinstance(templates, list)
        or not 1 <= len(templates) <= 6
        or len(set(templates)) != len(templates)
    ):
        raise _bad("generation.templates: 1..6 distinct factory template versions", "generation")
    for tpl in templates:
        if ai_template(session, str(tpl)) is None:
            raise _bad(f"generation.templates: {str(tpl)[:12]} has no genuine evidence and research snapshot "
                       "(a generator-ready template)", "generation")  # fmt: skip


def ai_template(session: Session, template_id: str) -> dict[str, Any] | None:
    """A generator-ready factory template: backtest-ready on a server (recorded evidence) and with a recorded
    techi-market-research/2 snapshot of its own (never manufactured here). None otherwise."""
    from maq_api.db.models import FactoryTrial
    from maq_api.factory import market_research as mr

    template = session.get(FactoryStrategyVersion, template_id)
    if template is None:
        return None
    snaps = [t for t in session.scalars(select(FactoryTrial).where(FactoryTrial.kind == mr.KIND,
                                                                   FactoryTrial.strategy_version_id == template_id)
                                        .order_by(FactoryTrial.id.desc())) if (t.result or {}).get("format") == mr.FORMAT_V2]  # fmt: skip
    return _template_of(session, template, snaps)


def _template_of(session: Session, template: FactoryStrategyVersion, snaps: Sequence[Any]) -> dict[str, Any] | None:
    """``ai_template`` for one version and its recorded techi-market-research/2 snapshots (newest first). Without a
    snapshot the version is never generator-ready, so its evidence status is not read."""
    from maq_api.factory import evidence as fe

    if not snaps:
        return None
    try:
        servers = list(fe.status(session, template.id).get("ready_servers") or [])
    except fe.EvidenceError:
        return None
    for t in snaps:
        server = ((t.result or {}).get("source") or {}).get("server")
        if server in servers:
            return {"template": template.id, "strategy_id": template.strategy_id, "timeframe": template.timeframe,
                    "instrument": template.instrument, "server": server,
                    "snapshot": (t.settings or {}).get("snapshot_sha256")}  # fmt: skip
    return None


def ai_templates(session: Session) -> list[dict[str, Any]]:
    """Every generator-ready template, in registration order: the same list as ``ai_template`` over every registered
    version, read with one query for the versions and one for the market-research snapshots (the campaign list route).
    Read only."""
    from maq_api.db.models import FactoryTrial
    from maq_api.factory import market_research as mr

    snaps: dict[str, list[Any]] = {}
    for t in session.scalars(select(FactoryTrial).where(FactoryTrial.kind == mr.KIND).order_by(FactoryTrial.id.desc())):
        if (t.result or {}).get("format") == mr.FORMAT_V2:
            snaps.setdefault(str(t.strategy_version_id), []).append(t)
    return [found for v in session.scalars(select(FactoryStrategyVersion).order_by(FactoryStrategyVersion.registered_at))
            if (found := _template_of(session, v, snaps.get(v.id, []))) is not None]  # fmt: skip


SPEC = cv.register(cv.KindSpec(KIND, mode="library", validate=_validate, label="Research campaigns",
                               permission=Permission.OPERATE))  # fmt: skip


# ---------------------------------------------------------------------------- documents
def protocol_campaigns(session: Session, protocol: str) -> list[dict[str, Any]]:
    """The evolution settings of every campaign that ever named ``protocol`` (any status; the budget counts all)."""
    out = []
    for d in cv.documents(session, KIND):
        content = cv.get_version(session, KIND, d["key"], d["latest_version"]).content
        evo = ((content.get("generation") or {}).get("evolution")) or {}
        if isinstance(evo, Mapping) and evo.get("protocol") == protocol:
            out.append({"key": d["key"], "pairing_seed": evo.get("pairing_seed"),
                        "information": evo.get("information")})  # fmt: skip
    return out


def protocol_problem(session: Session, spec: Mapping[str, Any]) -> str | None:
    """Research 012: the body checks, the evolution checks (``controller.validate_config``) and the experiment-level
    trial budget of a campaign that names a protocol; None for every other campaign."""
    from maq_api.evolution import controller as evolution
    from maq_api.research import protocols

    gen = spec.get("generation") if isinstance(spec.get("generation"), Mapping) else {}
    evo = (gen or {}).get("evolution") if isinstance((gen or {}).get("evolution"), Mapping) else {}
    protocol = (evo or {}).get("protocol")
    if protocol is None:
        return None
    problems = protocols.campaign_problems(spec)
    try:
        evolution.validate_config(gen or {})
    except evolution.EvolutionRefused as error:
        problems.append(str(error))
    if problems:
        return f"protocol {protocol}: " + "; ".join(problems)
    return protocols.budget_problem(str(protocol), protocol_campaigns(session, str(protocol)), evo or {})


def create(session: Session, actor: str, body: Mapping[str, Any], *, linked: bool = False) -> dict[str, Any]:
    from maq_api.security import audit

    # P2-02 (lock order): the audit chain lock FIRST, before any read and before the rc-N key is computed and inserted,
    # so every campaign writer (the route, recovery / continuation / robustness bodies, the lifecycle automation's
    # linked create, the wizard's rolled-back validation) takes the chain lock, then the row: no lock cycle, and two
    # concurrent creates can no longer compute the same rc-N (PostgreSQL; SQLite: nothing, one writer per process).
    audit.lock_chain(session)
    spec = {k: v for k, v in body.items() if k in SPEC_KEYS and k != "format"}
    if not linked:  # MI-W1 / MI-W5: a NEW Local campaign records no usable AI budget and no AI allocation fields
        spec = local_limits(spec)
    if not linked:  # Research 012 integrity (v03.19.3): a protocol campaign matches its frozen protocol exactly
        problem = protocol_problem(session, spec)
        if problem:
            raise _bad(problem, "generation")
    if isinstance(spec.get("limits"), Mapping) and spec.get("mode") in MODES:  # v03.9.9 (H2): new campaigns only
        problem = round_capacity_problem(spec["limits"], str(spec["mode"]))
        if problem:
            raise _bad(problem, "limits")
        if (spec.get("generation") or {}).get("hybrid") is True:  # v03.9.9 (H6): room for Python exploration
            room = hybrid_capacity(spec["limits"], str(spec["mode"]), _generation_of(spec))
            if room < 1:
                raise _bad("limits: a hybrid campaign needs at least one version for Python exploration beyond the "
                           "initial generation and the configured AI rounds (max_generated - initial_generated - "
                           "max_iterations x max_variants_per_round >= 1)", "limits")  # fmt: skip
    # a linked body (recovery / continuation / robustness resumption) is built by the server only (``linked=True``):
    # a caller can never declare one and so never skips the capability check or claims an "inherited" acknowledgement
    claims = bool(spec.get("recovery") or spec.get("continuation") or (spec.get("robustness") or {}).get("substitution")
                  or spec.get("methodology_change") or spec.get("inherited_spaces"))  # fmt: skip
    if claims and not linked:
        raise _bad("recovery / continuation / robustness.substitution / methodology_change / inherited_spaces are set "
                   "only by the server's linked-campaign actions (recovery, Continue Research, robustness resumption)",
                   "robustness")  # fmt: skip
    if not linked and isinstance(spec.get("limits"), Mapping) and spec.get("mode") in MODES:
        # SF2.1 (RC-0042): an evolution's finalists need their own capacity beside the initial generation and the
        # improvement rounds (NEW campaigns only; recorded and linked campaigns are never re-validated)
        problem = finalist_capacity_problem(spec["limits"], str(spec["mode"]), _generation_of(spec))
        if problem:
            raise _bad(problem, "limits")
        problem = hybrid_backtests_problem(spec)  # WS-A D-2: NEW campaigns only (recorded ones never re-validated)
        if problem:
            raise cv.VersionError(422, "hybrid_backtests_insufficient", problem, "limits")
    # H1-D1 G3: every new or linked campaign, before anything is recorded
    problem = protected_dataset_problem(session, spec)
    if problem:
        raise _bad(problem, "development")
    # WA-1 design R: every new campaign uses the current gap policy
    evaluation = recorded_evaluation(spec, linked)
    spec.pop("evaluation", None)
    if evaluation is not None:
        spec["evaluation"] = evaluation
    if not spec.get("methodology_change"):
        spec.pop("methodology_change", None)
    style_record: dict[str, Any] | None = None
    if not linked and isinstance(spec.get("development"), Mapping) and isinstance(spec.get("robustness"), Mapping):
        problem = capability_problem(session, spec)  # v03.10.2 (B): a fresh campaign must be able to run its stages
        if problem:
            raise _bad(problem, "robustness")
        problem = superseded_costs_problem(session, spec)
        if problem:
            raise _bad(problem, "development")
        if isinstance(spec.get("generation"), Mapping) and spec["generation"].get("style") is not None:
            from maq_api.research import styles

            problem = styles.campaign_problem(session, spec)  # v03.10.2 (C): the style needs what it needs
            coded, style_record = style_evaluation_check(session, spec)  # WS-A D-1: the one style-aware resolution
            if coded is not None:
                if problem:
                    coded.message = f"{coded.message}; {problem}"
                raise coded
            if problem:
                raise _bad(problem, "generation")
    if not linked and isinstance(spec.get("generation"), Mapping) and spec["generation"].get("templates"):
        # WS-DE: a NEW campaign generates with techi-generator/9 (an explicit null, code callers only, records the
        # earlier generator); a linked body keeps what the server built (a continuation: its parent's generator)
        generation = dict(spec["generation"])
        if "generator" not in generation:
            generation["generator"] = GENERATOR_V9
        elif generation["generator"] is None:
            generation.pop("generator")
        if generation.get("generator") == GENERATOR_V9:
            generation.setdefault("classifier", mechanism_classes.LATEST)
        spec["generation"] = generation
        problem = objective_problem(session, generation) if generation.get("generator") == GENERATOR_V9 else None
        if problem:
            raise _bad(problem, "generation")
        if (mark := firewall.licensed(generation.get("objective"))) is not None:  # else refused only at the request
            raise _bad(f"the objective holds {mark}: COMEX data never reach a hosted model", "generation")
    from maq_api.research import lifecycle_policy

    # Workstream 3: the automatic lifecycle opt-in (default for new campaigns; a linked campaign inherits its parent's)
    lifecycle = lifecycle_policy.recorded(session, spec, linked=linked)
    spec.pop("lifecycle", None)
    if lifecycle is not None:
        spec["lifecycle"] = lifecycle
    content = {"format": FORMAT, **spec, "roles": spec.get("roles") or {}, "generation": spec.get("generation"),
               "status": "draft", "events": [{"at": _iso(_now()), "event": "created"}], "generated": [],
               "iterations": [], "outcome": None, "experiment": None}  # fmt: skip
    if isinstance(spec.get("development"), Mapping) and isinstance(spec.get("robustness"), Mapping):
        with contextlib.suppress(KeyError, TypeError, ValueError):  # a malformed body is refused by the validation
            content["dataset_capabilities"] = recorded_capabilities(session, content)
    if style_record is not None:  # WS-A D-1: why this evaluation (new style campaigns only; absent before)
        content["style_resolution"] = style_record
    # P1-01 / P1-02: a new campaign records the current allocation policy; a linked one keeps its parent's (absent stays
    # absent). An explicit null (code callers only: the route forbids the field) records the earlier behaviour.
    if not linked:  # SF2.1: a new campaign records the finalist-aware version allocation (absent = the earlier report)
        content["version_allocation"] = VERSION_ALLOCATION
    if not linked and "allocation_policy" not in spec:
        content["allocation_policy"] = ALLOCATION_POLICY
    elif content.get("allocation_policy") is None:
        content.pop("allocation_policy", None)
    if "planner" not in spec:
        content["planner"] = PLANNER
    elif spec["planner"] is None:
        del content[
            "planner"
        ]  # version 1 (a recovery keeps its parent's planner and therefore its windows)
    if spec.get("recovery") is None:
        content.pop("recovery", None)
    else:  # recovered evidence joins the parent's experiment (one experiment per evaluation programme)
        content["experiment"] = spec["recovery"].get("experiment")
    if spec.get("continuation") is None:
        content.pop("continuation", None)
    else:  # v03.9.6: reused evidence is already in the parent's experiment: never counted twice (OD-39)
        content["experiment"] = spec["continuation"].get("experiment")
    substitution = (spec.get("robustness") or {}).get("substitution")
    if substitution:  # H9: a robustness resumption joins the parent's experiment (development evidence counted once)
        content["experiment"] = substitution.get("experiment")
    key = f"rc-{cv.document_count(session, KIND) + 1:04d}"  # count only: the audit lock is held here
    return cv.view(cv.propose(session, actor, KIND, key, content, note="campaign created"))


def latest(session: Session, key: str) -> tuple[int, dict[str, Any]]:
    version = cv.latest_version(session, KIND, key)
    if version == 0:
        raise cv.VersionError(404, "unknown_campaign", f"no campaign {key}")
    return version, dict(cv.get_version(session, KIND, key, version).content)


def _write(session: Session, actor: str, key: str, content: dict[str, Any], note: str,
           base_version: int | None = None) -> dict[str, Any]:  # fmt: skip
    """A new version; with ``base_version`` it must still be the latest (the worker tick and the api AI step write
    the same document: a conflict is refused, never a lost update)."""
    return cv.view(
        cv.propose(session, actor, KIND, key, content, base_version=base_version, note=note[:200])
    )


def act(session: Session, actor: str, key: str, action: str) -> dict[str, Any]:
    """An operator action (start / pause / resume / cancel); cancelling also withdraws the campaign's queued jobs."""
    if action not in ACTIONS:
        raise cv.VersionError(
            422, "invalid_action", f"action: one of {', '.join(ACTIONS)}", "action"
        )
    _, content = latest(session, key)
    allowed, target = ACTIONS[action]
    if content["status"] not in allowed:
        raise cv.VersionError(
            409, "invalid_transition", f"{action} is not possible while {content['status']}"
        )
    content = {
        **content,
        "status": target,
        "events": [*content["events"], {"at": _iso(_now()), "event": action}],
    }
    if target == "cancelled":
        withdrawn = cancel_queued(session, planned_specs(session, content))
        from maq_api.evolution import controller as evolution

        withdrawn += evolution.withdraw(session, content, _now())  # SF2: the queued screening jobs
        content["events"][-1]["withdrawn_jobs"] = withdrawn
    return _write(session, actor, key, content, f"campaign {action}")


def listing(session: Session) -> list[dict[str, Any]]:
    """Every campaign's latest version, newest key first. One query for the documents (``cv.latest_rows``: only the
    latest version row of each campaign, never every version); output identical to the per-document reading."""
    out = []
    for row in cv.latest_rows(session, KIND):
        c = row.content
        view = outcome_view(c.get("outcome"), c.get("status"), ai_failures(session, c) if c.get("ai") else None,
                            c.get("ai") or [])  # v03.9.9 (H2): the same reading as summary()
        out.append({"key": row.doc_key, "version": row.version, "name": c["name"], "mode": c["mode"],
                    "status": c["status"], "strategies": len(c["strategies"]) + len(c.get("generated") or []),
                    "outcome": (view or {}).get("result"), "evaluation": (view or {}).get("evaluation"),
                    "recovery_of": (c.get("recovery") or {}).get("of"), "created_at": row.created_at,
                    "lifecycle_automatic": (c.get("lifecycle") or {}).get("automatic") is True,
                    # v03.19.3: the generation kind (local / hybrid research is not AI generation) and the evidence
                    # stage of the outcome (CANDIDATES is a development-screen result, never a qualification)
                    "research_mode": ((c.get("generation") or {}).get("research_mode")
                                      if isinstance(c.get("generation"), Mapping) else None),
                    "qualification_stage": qualification_stage(c.get("outcome"))})  # fmt: skip
    return sorted(out, key=lambda r: str(r["key"]), reverse=True)


QUALIFICATION_STAGES: Final = ("no_qualified_candidate", "development_passed_robustness_pending",
                               "development_passed_robustness_failed", "robustness_passed_validation_pending",
                               "qualified")  # fmt: skip


def qualification_stage(outcome: Mapping[str, Any] | None) -> str | None:
    """Read only: how far the best candidate of a recorded outcome got. A campaign never records an independent
    validation, so ``qualified`` is reached only when a candidate carries ``validation == "pass"`` (none does today);
    a robustness pass reads ``robustness_passed_validation_pending``. None = no outcome or an inconclusive one."""
    if not outcome:
        return None
    result = outcome.get("result")
    if result == NO_CANDIDATE:
        return "no_qualified_candidate"
    candidates = [c for c in outcome.get("candidates") or [] if isinstance(c, Mapping)]
    if result != "CANDIDATES" or not candidates:
        return None
    if any(c.get("validation") == "pass" and c.get("robustness") == "pass" for c in candidates):
        return "qualified"
    if any(c.get("robustness") == "pass" for c in candidates):
        return "robustness_passed_validation_pending"
    if all(c.get("robustness") == "fail" for c in candidates):
        return "development_passed_robustness_failed"
    return "development_passed_robustness_pending"


# ---------------------------------------------------------------------------- inputs and plan
class Store(Protocol):
    """The research input store as the orchestrator needs it (the worker and the api each provide one)."""

    def index(self) -> Mapping[str, Any]: ...

    def ensure_strategy(self, version_id: str, spec: Mapping[str, Any]) -> None: ...


@dataclass(frozen=True)
class Planned:
    stage: str  # development / robustness
    role: str  # gating / stress
    strategy_version: str
    scenario: str
    spec: dict[str, Any]
    spec_sha256: str
    # H9: the dataset lacks a capability the strategy needs (``resolution.compatibility``): never submitted, the
    # stage reads ``unavailable``; an earlier (pre-H9) job of the same spec stays visible as history
    unavailable: Mapping[str, Any] | None = None


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(when: datetime) -> str:
    return when.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _aware(value: Any) -> datetime:
    when = (
        value
        if isinstance(value, datetime)
        else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    )
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def cost_sha(index: Mapping[str, Any], profile: str, scenario: str) -> str | None:
    hits = [sha for sha, c in (index.get("costs") or {}).items()
            if c.get("profile") == profile and c.get("scenario") == scenario]  # fmt: skip
    return sorted(hits)[0] if hits else None


def dataset_manifest(session: Session, sha: str) -> Mapping[str, Any] | None:
    from maq_api.services import research_datasets

    for doc in cv.documents(session, research_datasets.KIND):
        content = cv.get_version(
            session, research_datasets.KIND, doc["key"], doc["latest_version"]
        ).content
        if content.get("sha256") == sha:
            return content
    return None


def dataset_range(session: Session, sha: str) -> tuple[datetime, datetime] | None:
    """The registered dataset's UTC range (its manifest; broker-server exports converted by their recorded rule)."""
    content = dataset_manifest(session, sha)
    if content is not None:
        time = content.get("time") or {}
        if time.get("first_utc") and time.get("last_utc"):
            return _aware(time["first_utc"]), _aware(time["last_utc"])
        interval = content.get("interval_server") or {}
        first, last = interval.get("first_bar_server"), interval.get("last_bar_server")
        if (
            first and last
        ):  # third-party bars: already UTC (techi-thirdparty-bars/1 time_basis utc_rule_normalized)
            return _aware(first), _aware(last)
    return None


def _span_problem(stage: str, sha: str, rng: tuple[datetime, datetime] | None,
                  manifest: Mapping[str, Any] | None) -> str | None:  # fmt: skip
    """H1-D1 G3: why a registered dataset may not be a development or robustness dataset (its WHOLE range, as the
    research engine reads it, touches validation, hold-out or unclassified data), or None. An unregistered dataset is
    refused elsewhere (planner: ``dataset not registered``; runner: the dataset's own bars)."""
    symbol = (manifest or {}).get("symbol")
    if symbol is not None and symbol != instruments.GOLD:
        return (f"{stage} dataset {sha[:12]} is {symbol}: campaigns, their templates and their costs are XAUUSD only "
                "(another instrument is a LAB study: docs/phase-3/SF_MULTI_ASSET.md)")  # fmt: skip
    if rng is None:
        return None
    timeframe = str((manifest or {}).get("timeframe") or "").removeprefix("PERIOD_")
    step = timedelta(minutes=TF_MINUTES.get(timeframe, 1))
    try:
        spans.assert_job_window(rng[0], rng[1] + step, purpose="development")
    except spans.SpanRefused as error:
        return (f"{stage} dataset {sha[:12]} ({rng[0].isoformat()} .. {rng[1].isoformat()}) is refused: {error}; "
                "development and robustness datasets lie in development spans only (OD-18, H1-D1)")  # fmt: skip
    return None


def protected_dataset_problem(session: Session, content: Mapping[str, Any]) -> str | None:
    """H1-D1 G3 (operator direction 2026-12-08): the first planned dataset (development, then robustness) that lies
    in a validation (V), hold-out (H) or unclassified (U) span, or None. Checked at creation (every new or linked
    campaign), by the planner and before every paid AI step, so no V dataset reaches a generator payload or a job."""
    dev = content.get("development")
    rob = content.get("robustness")
    planned = [("development", dev.get("dataset") if isinstance(dev, Mapping) else None),
               ("robustness", rob.get("dataset") if isinstance(rob, Mapping) else None)]  # fmt: skip
    for stage, sha in planned:
        if isinstance(sha, str) and SHA.match(sha):
            problem = _span_problem(
                stage, sha, dataset_range(session, sha), dataset_manifest(session, sha)
            )
            if problem:
                return problem
    return None


def warmup_bars(spec: Mapping[str, Any]) -> int:
    periods = [int(v["period"]) for v in (spec.get("indicators") or {}).values()
               if isinstance(v, dict) and isinstance(v.get("period"), int)]  # fmt: skip
    # WS-DE: techi-strategy/3 kinds only (an earlier specification keeps its warm-up): two days of bars for a clock
    # window / previous day, 11 x the period for Wilder's ADX / DI
    bars_per_day = 1440 // max(TF_MINUTES.get(str(spec.get("timeframe")), 1440), 1)
    for v in (spec.get("indicators") or {}).values():
        if isinstance(v, dict) and v.get("kind") in V3_DAY_KINDS:
            periods.append(2 * max(bars_per_day, 1))
        elif isinstance(v, dict) and v.get("kind") in V3_WILDER_KINDS and isinstance(v.get("period"), int):
            periods.append(11 * int(v["period"]))
    return max(periods) if periods else 0


def warmup_minutes(spec: Mapping[str, Any], planner: int = 1) -> int:
    """Market minutes the indicators need before the window. Planner 1 (v03.9.3-rc1): the largest period x the
    strategy timeframe. Planner 2: every indicator on its OWN timeframe (an H1 EMA(50) needs 50 hours)."""
    base = TF_MINUTES.get(str(spec.get("timeframe")), 1)
    if planner < 2:
        return warmup_bars(spec) * base
    need = [int(v["period"]) * TF_MINUTES.get(str(v.get("timeframe") or spec.get("timeframe")), base)
            for v in (spec.get("indicators") or {}).values()
            if isinstance(v, dict) and isinstance(v.get("period"), int)]  # fmt: skip
    # WS-DE (techi-strategy/3 kinds only; every earlier specification keeps its window): a clock window / day needs
    # about two days before the window, Wilder's ADX / DI 11 x its period (WS-B1)
    for v in (spec.get("indicators") or {}).values():
        if isinstance(v, dict) and v.get("kind") in V3_DAY_KINDS:
            need.append(2 * 1440)
        elif isinstance(v, dict) and v.get("kind") in V3_WILDER_KINDS and isinstance(v.get("period"), int):
            need.append(11 * int(v["period"]) * base)  # WS-B1: ADX ~10n, DI ~11n-1 bars to settle
    return max(need) if need else 0


#: WS-DE: the techi-strategy/3 kinds whose warm-up is two calendar days (clock windows, previous day) or 11 x period
V3_DAY_KINDS: Final = ("session_high", "session_low", "prev_day_high", "prev_day_low")
V3_WILDER_KINDS: Final = ("adx", "plus_di", "minus_di")


def window(
    first: datetime, last: datetime, spec: Mapping[str, Any], planner: int = 1
) -> tuple[datetime, datetime] | None:
    """Inside the dataset only: after the warm-up (whole sessions, rounded up) and before the last bar's day."""
    minutes = warmup_minutes(spec, planner)
    days = math.ceil(minutes / SESSION_MINUTES) + 1
    start = datetime(first.year, first.month, first.day, tzinfo=UTC) + timedelta(days=days)
    end = datetime(last.year, last.month, last.day, tzinfo=UTC)
    return (start, end) if end > start else None


def strategies(content: Mapping[str, Any]) -> list[str]:
    return [*content["strategies"], *[g["version"] for g in content.get("generated") or []]]


def _spec_of(session: Session, version: str) -> dict[str, Any] | None:
    row = session.get(FactoryStrategyVersion, version)
    return dict(row.spec) if row is not None else None


def _feature_file(session: Session, index: Mapping[str, Any], version: str,
                  win: tuple[datetime, datetime]) -> str | None:  # fmt: skip
    """Market Intelligence: None when the version reads no external feature; else the lowest-sha accepted feature
    file staged in the store whose spans cover the job window, or ``"missing"`` (the job is not planned)."""
    from maq_api.factory.spec import load as load_spec
    from maq_api.features import registry

    spec = _spec_of(session, version)
    if spec is None:
        return None
    try:
        reads = "techi-features-crossasset/1" in load_spec(dict(spec)).feature_sets()
    except ValueError:
        return None
    if not reads:
        return None
    start, end = _iso(win[0]), _iso(win[1])
    fits = sorted(sha for sha, e in registry.staged_feature_files(index).items() if registry._covers(e, start, end))
    return fits[0] if fits else "missing"


def _job(
    version: str,
    dataset: str,
    cost: str,
    win: tuple[datetime, datetime],
    seed: int,
    gap: str | None = None,
) -> dict[str, Any]:
    job = {"format": "techi-research-job/1", "kind": "backtest", "strategy_version": version, "dataset": dataset,
           "cost_model": cost, "seed": seed, "window": {"start": _iso(win[0]), "end": _iso(win[1])}}  # fmt: skip
    if gap is not None:  # WA-1 design R; absent = legacy (recorded specs and hashes unchanged)
        job["gap_policy"] = gap
    return job


def plan(session: Session, content: Mapping[str, Any], index: Mapping[str, Any],
         robust_for: Iterable[str] = ()) -> tuple[list[Planned], list[dict[str, Any]]]:  # fmt: skip
    """The campaign's jobs (deterministic: the same configuration gives the same spec hashes) and every input that
    could not be resolved (reported, never guessed). Robustness jobs only for ``robust_for`` versions."""
    from maq_api.research import resolution

    dev, rob = content["development"], content["robustness"]
    problems: list[dict[str, Any]] = []
    out: list[Planned] = []
    planner = int(content.get("planner") or 1)
    # WA-1 design R: None = legacy (campaigns recorded before re-plan to their jobs)
    gap = gap_policy(content)
    rec = content.get("recovery")
    change = content.get("methodology_change")
    stages = [("development", dev["dataset"], set(strategies(content)))]
    if rob["enabled"]:
        stages.append(("robustness", rob["dataset"], set(robust_for)))
    for stage, dataset, members in stages:
        rng = dataset_range(session, dataset)
        if rng is None:
            problems.append(
                {"stage": stage, "problem": "dataset not registered", "dataset": dataset}
            )
            continue
        manifest = dataset_manifest(session, dataset) or {}
        # H1-D1 G3: never a job on V / H / U data
        span_problem = _span_problem(stage, dataset, rng, manifest)
        if span_problem:
            problems.append({"stage": stage, "code": "protected_dataset", "problem": span_problem,
                             "dataset": dataset})  # fmt: skip
            continue
        for version in strategies(content):
            if version not in members:
                continue
            spec = _spec_of(session, version)
            if spec is None:
                problems.append(
                    {"stage": stage, "strategy": version, "problem": "not a registered version"}
                )
                continue
            try:  # validated BEFORE any job is scheduled; the engine applies the same rule
                resolution.resolve(str(manifest.get("source_kind") or "mt5_export"),
                                   manifest.get("timeframe"), str(spec.get("timeframe")))  # fmt: skip
            except resolution.ResolutionError as error:
                problems.append({"stage": stage, "strategy": version, "code": "timeframe_mismatch",
                                 "problem": f"timeframe: {error}"})  # fmt: skip
                continue
            missing = _compatibility(manifest, spec)  # H9: validated BEFORE any job is scheduled (one rule)
            if missing is not None:
                missing = {**missing, "stage": stage, "dataset": dataset}
            win = window(*rng, spec, planner)
            if win is None:
                problems.append(
                    {"stage": stage, "strategy": version, "problem": "no window after the warm-up"}
                )
                continue
            for role, scenario in [("gating", dev["gating_scenario"]),
                                   *[("stress", s) for s in dev["stress_scenarios"]]]:  # fmt: skip
                cost = cost_sha(index, dev["cost_profile"], scenario)
                if cost is None:
                    problems.append({"stage": stage, "strategy": version, "scenario": scenario,
                                     "problem": "cost document not staged"})  # fmt: skip
                    continue
                job: dict[str, Any] | None = _job(
                    version, dataset, cost, win, int(content["seed"]), gap
                )
                feature_need = _feature_file(session, index, version, win)  # Market Intelligence (v03.19.2)
                if feature_need == "missing":
                    problems.append({"stage": stage, "strategy": version, "scenario": scenario,
                                     "problem": "the strategy reads external features and no accepted feature file "
                                                "covering the window is staged"})  # fmt: skip
                    continue
                if feature_need is not None and job is not None:
                    job["features"] = feature_need
                if rec is not None and stage == "development" and job is not None:
                    job = _recovery_job(session, job, rec, problems, version, scenario, change)
                elif (rec is not None and job is not None and rec.get("scope") == RECOVERY_SCOPE_ALL
                      and _base_sha(job) not in set(rec["failed"])
                      and (reused := _reused_attempt(session, job)) is not None):  # fmt: skip
                    job = reused  # its evidence came from a later attempt: reused, never re-run as a first attempt
                elif (rec is not None and job is not None and rec.get("scope") == RECOVERY_SCOPE_ALL
                      and _base_sha(job) in set(rec["failed"])):  # fmt: skip
                    # a technically failed ROBUSTNESS job of the parent is attempt N of the same evaluation too
                    # (recovery_body lists it in ``failed``); before 2026-12-08 it was re-planned with its old spec,
                    # the idempotent submit returned the old failed job and nothing ran. Only recoveries recorded
                    # with scope all_stages (recorded ones re-plan as they ran); other robustness jobs are planned
                    # unchanged (a version's first robustness evaluation is never a recovery attempt).
                    job = {**job, "attempt": int(rec["attempt"])}
                if job is None:
                    continue
                out.append(
                    Planned(
                        stage, role, version, scenario, job, jobs.spec_sha256(jobs.parse_spec(job)), missing
                    )
                )
    return out, problems


def _compatibility(manifest: Mapping[str, Any], spec: Mapping[str, Any]) -> dict[str, Any] | None:
    """H9: the missing dataset capability for this strategy (``resolution.compatibility``, the rule the research engine
    applies again at run time), or None. An unparseable specification is left to the engine's own refusal."""
    from maq_api.factory import spec as spec_mod
    from maq_api.research import resolution

    try:
        parsed = spec_mod.load(dict(spec))
    except ValueError:
        return None
    return resolution.compatibility(str(manifest.get("source_kind") or "mt5_export"), parsed)


def executable(planned: Iterable[Planned]) -> list[Planned]:
    """H9: the planned runs that can be submitted (a run whose dataset lacks a capability never is)."""
    return [p for p in planned if p.unavailable is None]


# ---------------------------------------------------------------------------- dataset capabilities (v03.10.2, B)
CAPABILITIES_FORMAT: Final = "techi-campaign-capabilities/1"
CAPABILITY_RULE: Final = (
    "A strategy runs on a dataset only when the dataset supplies what the strategy reads: the bar spread "
    "(filters.spread_gate, the hourly-median rollover rule, costs.spread_stress) needs the broker_bar_spread "
    "capability of an MT5 export, and the strategy timeframe must be the dataset's own or a supported aggregation "
    "(strategy_timeframes). Such elements are inherited from the template and never chosen by a candidate: a "
    "candidate that would read them on a dataset without the capability cannot run there.")


def _members(session: Session, content: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The versions whose specification a planned dataset must be able to run: the campaign's registered strategies,
    its generated versions and (generation) its templates, whose filters and costs every candidate inherits."""
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for role, versions in (("strategy", content.get("strategies") or []),
                           ("generated", [g["version"] for g in content.get("generated") or []]),
                           ("template", (content.get("generation") or {}).get("templates") or [])):
        for v in versions:
            spec = _spec_of(session, str(v)) if v not in seen else None
            if spec is not None:
                seen.add(str(v))
                out.append({"version": str(v), "role": role, "spec": spec})
    return out


def _unrunnable(manifest: Mapping[str, Any], spec: Mapping[str, Any]) -> dict[str, Any] | None:
    """Why a registered dataset cannot run ``spec``: the timeframe (``resolution.resolve``) or a missing capability
    (``_compatibility``, the one H9 rule). None when it can, or when the dataset's own timeframe is unreadable (the
    planner reports that separately)."""
    from maq_api.research import resolution

    if manifest.get("timeframe") is not None:
        try:
            resolution.resolve(str(manifest.get("source_kind") or "mt5_export"), manifest.get("timeframe"),
                               str(spec.get("timeframe")))  # fmt: skip
        except resolution.ResolutionError as error:
            return {"format": resolution.COMPATIBILITY_FORMAT, "code": "timeframe_mismatch", "detail": str(error)}
    return _compatibility(manifest, spec)


def planned_stages(content: Mapping[str, Any]) -> list[tuple[str, str]]:
    """``[(stage, dataset sha256)]`` of the stages the campaign plans (robustness only when enabled)."""
    rob = content.get("robustness") or {}
    return [("development", content["development"]["dataset"]),
            *([("robustness", rob["dataset"])] if rob.get("enabled") else [])]  # fmt: skip


def acknowledged(content: Mapping[str, Any], stage: str) -> str | None:
    """Who accepted that ``stage`` may be unavailable: ``operator`` (explicit ``robustness.acknowledge_unavailable``),
    ``inherited`` (a recovery, continuation or robustness resumption keeps its parent's recorded configuration) or
    None. The development stage is never acknowledged: a campaign that cannot run its own screen has no purpose."""
    if stage != "robustness":
        return None
    rob = content.get("robustness") or {}
    if rob.get(ACKNOWLEDGE_KEY) is True:
        return "operator"
    return "inherited" if content.get("recovery") or content.get("continuation") or rob.get("substitution") else None


def capability_view(session: Session, content: Mapping[str, Any], index: Mapping[str, Any] | None = None,
                    ) -> dict[str, Any]:  # fmt: skip
    """``techi-campaign-capabilities/1``: for each planned dataset its source kind, capabilities and supported
    strategy timeframes (``resolution.view``), for each member version what it reads and whether each planned
    stage can run it (the SAME rules the planner applies), the development cost model's facts, and the list of
    ``unavailable`` (stage, version, reason) with who acknowledged each. Read only; recorded campaigns are never
    changed by it."""
    from maq_api.research import resolution

    members = _members(session, content)
    datasets: list[dict[str, Any]] = []
    unavailable: list[dict[str, Any]] = []
    stage_status: dict[str, dict[str, Any]] = {m["version"]: {} for m in members}
    for stage, sha in planned_stages(content):
        manifest = dataset_manifest(session, sha)
        who = acknowledged(content, stage)
        if manifest is None:
            datasets.append({"stage": stage, "dataset": sha, "registered": False, "acknowledged_unavailable": who})
            continue
        kind = str(manifest.get("source_kind") or "mt5_export")
        datasets.append({"stage": stage, "dataset": sha, "registered": True, "source": manifest.get("source"),
                         **resolution.view(kind, manifest.get("timeframe")), "acknowledged_unavailable": who})
        for m in members:
            why = _unrunnable(manifest, m["spec"])
            stage_status[m["version"]][stage] = "ok" if why is None else {k: v for k, v in why.items() if k != "format"}
            if why is not None:
                unavailable.append({"stage": stage, "version": m["version"], "role": m["role"],
                                    "strategy_id": m["spec"].get("strategy_id"), "acknowledged": who,
                                    **{k: v for k, v in why.items() if k != "format"}})
    rob = content.get("robustness") or {}
    for m in members:
        if not rob.get("enabled"):
            stage_status[m["version"]]["robustness"] = "disabled"
    cost = cost_facts(session, content["development"]["cost_profile"], index)
    return {"format": CAPABILITIES_FORMAT, "rule": CAPABILITY_RULE, "datasets": datasets, "cost_model": cost,
            "strategies": [{"version": m["version"], "role": m["role"], "strategy_id": m["spec"].get("strategy_id"),
                            "timeframe": m["spec"].get("timeframe"), "reads_bar_spread": _readers(m["spec"]),
                            "stages": stage_status[m["version"]]} for m in members],
            "unavailable": unavailable,
            "refused_at_creation": [u for u in unavailable if u["acknowledged"] is None]}  # fmt: skip


def _readers(spec: Mapping[str, Any]) -> list[str]:
    from maq_api.factory import spec as spec_mod

    try:
        return spec_mod.load(dict(spec)).bar_spread_readers()
    except ValueError:
        return []


def cost_facts(session: Session, profile: str, index: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """What the registered cost profile (``techi-cost-profile/3``) and its staged scenarios provide: the session
    spread model, the swap (financing) basis, the commission basis and the scenarios. Read from the registered
    profile (the document every staged ``techi-research-costs/2`` file is built from); never estimated: an absent
    or unavailable component says so."""
    from maq_api.factory.market_research import BUCKETS
    from maq_api.services import research_costs, research_financing

    known = {d["key"]: d for d in cv.documents(session, research_costs.KIND)}
    staged = sorted({str(c.get("scenario")) for c in ((index or {}).get("costs") or {}).values()
                     if c.get("profile") == profile})  # fmt: skip
    if profile not in known:
        return {"profile": profile, "registered": False, "staged_scenarios": staged}
    doc = cv.get_version(session, research_costs.KIND, profile, known[profile]["latest_version"]).content
    comps, spreads = doc.get("components") or {}, doc.get("spread_by_session") or {}
    swaps = [comps.get(k) or {} for k in ("swap_long_points", "swap_short_points")]
    swap_ok = all(c.get("value") is not None and c.get("basis") not in (None, "unavailable") for c in swaps)
    # H7: a modeled swap counts only with its documented broker specification (services.research_financing)
    swap_ok = swap_ok and (swaps[0].get("basis") != "modeled" or isinstance(doc.get("financing"), Mapping))
    bases = sorted({str((spreads.get(b) or {}).get("basis")) for b in BUCKETS if (spreads.get(b) or {}).get("value") is not None})
    modeled = all((spreads.get(b) or {}).get("value") is not None for b in BUCKETS)
    return {"profile": profile, "registered": True, "account_type": (doc.get("account") or {}).get("type"),
            "spread_model": "session_buckets" if modeled else "unavailable", "spread_bases": bases,
            "swap_modelled": swap_ok, "swap_basis": "unavailable" if not swap_ok else str(swaps[0].get("basis")),
            "commission_basis": (comps.get("commission_per_lot_round_turn") or {}).get("basis"),
            "scenarios": ["base", *sorted(doc.get("scenarios") or {})], "staged_scenarios": staged,
            "latency_simulated": False, **research_financing.facts(doc)}  # fmt: skip


def superseded_costs_problem(session: Session, spec: Mapping[str, Any]) -> str | None:
    """OD-55, NEW campaigns only: a cost profile whose financing model charges 9 swap nights a week is kept for the results
    recorded with it and starts nothing new. A linked campaign repeats its parent's evaluation and keeps it."""
    for stage in ("development", "robustness"):
        block = spec.get(stage)
        profile = block.get("cost_profile") if isinstance(block, Mapping) else None
        facts = cost_facts(session, str(profile)) if profile else {}
        # an observed swap without a financing block runs under the old rule as well
        if facts.get("swap_superseded") or (facts.get("swap_modelled") and not facts.get("swap_model")):
            return (f"cost profile {profile} charges 9 swap nights a week instead of 7 (the rule before techi-financing-model/2): it is kept for "
                    "its recorded results; choose a profile of the current financing model")  # fmt: skip
    return None


def capability_problem(session: Session, spec: Mapping[str, Any]) -> str | None:
    """v03.10.2 (B), at creation of a NEW campaign only (recorded campaigns are never re-validated): why the planned
    datasets cannot run the campaign's strategies or templates, or None. A development-stage problem is always a
    refusal; a robustness-stage problem is a refusal unless the body declares its development-only intent
    (``robustness.enabled`` false, or ``robustness.acknowledge_unavailable`` true: the stage is then recorded and shown
    ``unavailable``). Filters and specifications are never removed or changed to make a run possible."""
    content = {k: spec[k] for k in ("strategies", "generation", "development", "robustness", "recovery",
                                    "continuation") if k in spec}
    try:
        view = capability_view(session, {"generated": [], **content})
    except (KeyError, TypeError, ValueError):
        return None  # a malformed body is reported by the validation, not here
    bad = [u for u in view["unavailable"] if u["acknowledged"] is None]
    if not bad:
        return None
    first = bad[0]
    ds = next(d for d in view["datasets"] if d["stage"] == first["stage"])
    more = f" (+{len(bad) - 1} more)" if len(bad) > 1 else ""
    hint = ("choose a dataset that can run it" if first["stage"] == "development" else
            f"choose a compatible robustness dataset, disable the stage (robustness.enabled false) or declare the "
            f"development-only intent (robustness.{ACKNOWLEDGE_KEY} true: the stage is then recorded as unavailable)")
    return (f"{first['stage']} dataset {str(ds['dataset'])[:12]} ({ds.get('source_kind')} {ds.get('timeframe')}, "
            f"capabilities: {', '.join(ds.get('capabilities') or []) or 'none'}) cannot run {first['role']} "
            f"{first.get('strategy_id')} ({first['code']}{', missing ' + first['capability'] if first.get('capability') else ''}: "
            f"{first['detail']}){more}; filters and specifications are "
            f"never changed to make it run: {hint}")


def recorded_capabilities(session: Session, content: Mapping[str, Any]) -> dict[str, Any]:
    """The compact record kept in the new campaign's document (``dataset_capabilities``): the planned datasets with
    their capabilities and supported timeframes, the elements that cannot run and who acknowledged them. It is also the
    source of the generator's DATASET_CAPABILITIES block (``capability_block``)."""
    view = capability_view(session, content)
    return {"format": CAPABILITIES_FORMAT, "datasets": view["datasets"], "unavailable": view["unavailable"],
            "rule": CAPABILITY_RULE}  # fmt: skip


def capability_block(content: Mapping[str, Any]) -> dict[str, Any] | None:
    """The generator-facing block (firewall-safe: no hashes, scores or dates) built from the RECORDED capabilities;
    None for a campaign without them (an earlier campaign's prompt stays byte for byte). ``acknowledged_unavailable``
    marks a planned stage the operator accepted as unavailable."""
    rec = content.get("dataset_capabilities")
    if not isinstance(rec, Mapping):
        return None
    keys = ("stage", "source_kind", "timeframe", "capabilities", "strategy_timeframes", "acknowledged_unavailable")
    return {"format": CAPABILITIES_FORMAT,
            "datasets": [{k: d.get(k) for k in keys if k in d} for d in rec.get("datasets") or [] if d.get("registered")],
            "rule": rec.get("rule")}  # fmt: skip


def _attempt_shas(job: Mapping[str, Any]) -> list[str]:
    """The spec hashes of every attempt (1, 2..20) of the same evaluation (``job`` without ``attempt``)."""
    base = {k: v for k, v in job.items() if k != "attempt"}
    return [jobs.spec_sha256(jobs.parse_spec(base)),
            *(jobs.spec_sha256(jobs.parse_spec({**base, "attempt": n})) for n in range(2, 21))]  # fmt: skip


def _recovery_job(session: Session, job: dict[str, Any], rec: Mapping[str, Any], problems: list[dict[str, Any]],
                  version: str, scenario: str,
                  change: Mapping[str, Any] | None = None) -> dict[str, Any] | None:  # fmt: skip
    """In a recovery campaign: a failed job of the parent becomes attempt N of the SAME evaluation; a job that
    already has evidence is reused as it is (never re-run); anything else would be a different evaluation.

    WA-1 design R: with the recorded ``methodology_change`` (gap policy legacy -> current), every development job of
    the parent's evaluation (failed, or with evidence) is RE-RUN as a NEW first-attempt spec under the new policy
    (the earlier evidence stays untouched); the gap policy is the ONLY difference accepted (anything else is still
    ``not_a_recovery``)."""
    if change is not None and "gap_policy" in job:
        legacy = {k: v for k, v in job.items() if k != "gap_policy"}
        shas = _attempt_shas(legacy)
        if shas[0] in set(rec["failed"]) or session.scalar(
            select(ResearchEvidence.evidence_id)
            .where(ResearchEvidence.job_spec_sha256.in_(shas))
            .limit(1)
        ):
            return job
        problems.append({"stage": "development", "strategy": version, "scenario": scenario, "code": "not_a_recovery",
                         "problem": "this job is not an evaluation of the parent campaign (a methodology change "
                                    "changes the gap policy only)"})  # fmt: skip
        return None
    base = jobs.spec_sha256(jobs.parse_spec(job))
    if base in set(rec["failed"]):
        return {**job, "attempt": int(rec["attempt"])}
    if session.scalar(
        select(ResearchEvidence.evidence_id).where(ResearchEvidence.job_spec_sha256 == base)
    ):
        return job
    reused = _reused_attempt(session, job)
    if reused is not None:
        return reused
    problems.append({"stage": "development", "strategy": version, "scenario": scenario, "code": "not_a_recovery",
                     "problem": "this job is not a failed job of the parent campaign (a changed evaluation is "
                                "never submitted as a recovery)"})  # fmt: skip
    return None


def _reused_attempt(session: Session, job: Mapping[str, Any]) -> dict[str, Any] | None:
    """Lifecycle integrity: the job of the earliest LATER attempt (2..20) of this evaluation that has evidence (an
    earlier recovery that ran, or the identical job of another campaign), to be reused, never re-run; None when the
    first attempt has evidence (the plain job is reused) or no attempt has any."""
    shas = _attempt_shas(job)
    found = set(session.scalars(select(ResearchEvidence.job_spec_sha256)
                                .where(ResearchEvidence.job_spec_sha256.in_(shas))))  # fmt: skip
    if shas[0] in found:
        return None
    base = {k: v for k, v in job.items() if k != "attempt"}
    return next(({**base, "attempt": n} for n, sha in enumerate(shas[1:], start=2) if sha in found), None)


def planned_specs(session: Session, content: Mapping[str, Any]) -> list[str]:
    """Spec hashes of the campaign's queued jobs (its strategies, datasets and seed): withdrawn on cancel."""
    mine = set(strategies(content))
    datasets = {content["development"]["dataset"], content["robustness"].get("dataset")}
    return [j.spec_sha256 for j in session.scalars(select(ResearchJob).where(ResearchJob.state == "queued"))
            if (j.spec or {}).get("strategy_version") in mine and (j.spec or {}).get("dataset") in datasets]  # fmt: skip


def cancel_queued(session: Session, specs: Iterable[str]) -> int:
    """Withdraw queued (never leased) jobs: they end ``failed`` with the reason ``cancelled_by_campaign``."""
    n = 0
    for sha in specs:
        done = session.execute(update(ResearchJob).where(ResearchJob.spec_sha256 == sha, ResearchJob.state == "queued")
                               .values(state="failed", finished_at=_now(), error="cancelled_by_campaign")
                               .execution_options(synchronize_session=False))  # fmt: skip
        n += int(getattr(done, "rowcount", 0) or 0)
    return n


def requeue_withdrawn(session: Session, sha: str) -> bool:
    """A job withdrawn before it ever ran (``cancelled_by_campaign``: never leased, no attempt, no evidence) that a
    RUNNING campaign still plans (jobs are shared by spec hash, so another campaign's cancel can withdraw it) is queued
    again with the SAME specification: nothing ran, so nothing is repeated, and no seed or input changes."""
    done = session.execute(update(ResearchJob).where(ResearchJob.spec_sha256 == sha, ResearchJob.state == "failed",
                                                     ResearchJob.error == "cancelled_by_campaign",
                                                     ResearchJob.attempts == 0, ResearchJob.lease_owner.is_(None))
                           .values(state="queued", finished_at=None, error=None)
                           .execution_options(synchronize_session=False))  # fmt: skip
    return bool(getattr(done, "rowcount", 0))


# ---------------------------------------------------------------------------- progress and evaluation
def progress(session: Session, planned: list[Planned]) -> dict[str, dict[str, Any]]:
    """Per planned spec: the job state and the evidence id (derived; nothing stored)."""
    shas = [p.spec_sha256 for p in planned]
    jobs_by = {
        j.spec_sha256: j
        for j in session.scalars(select(ResearchJob).where(ResearchJob.spec_sha256.in_(shas)))
    }
    ev_by = {e.job_spec_sha256: e for e in session.scalars(select(ResearchEvidence)
                                                          .where(ResearchEvidence.job_spec_sha256.in_(shas)))}  # fmt: skip
    out = {}
    for p in planned:
        job, ev = jobs_by.get(p.spec_sha256), ev_by.get(p.spec_sha256)
        out[p.spec_sha256] = {"state": job.state if job else "not_submitted", "error": job.error if job else None,
                              "job": job.id if job else None, "evidence": ev.evidence_id if ev else None}  # fmt: skip
    return out


def _record(row: ResearchEvidence, parent: str | None = None) -> dict[str, Any]:
    try:
        span_ids = list(spans.classify(row.window_start, row.window_end)["spans"])
    except ValueError:
        span_ids = []
    return {"evidence_id": row.evidence_id, "metrics": row.metrics, "trades": row.trades, "net": row.net,
            "data_authorization": row.data_authorization, "spans": span_ids, "parent": parent}  # fmt: skip


def _rows(session: Session, evidence_id: str) -> list[dict[str, Any]]:
    trades = session.scalars(select(ResearchEvidenceTrade).where(ResearchEvidenceTrade.evidence_id == evidence_id)
                             .order_by(ResearchEvidenceTrade.seq))  # fmt: skip
    return [{c: getattr(t, c) for c in evidence.TRADE_COLUMNS} for t in trades]


def _diag(session: Session, row: ResearchEvidence) -> dict[str, Any] | None:
    record = {"evidence_id": row.evidence_id, "source": row.source, "strategy_version": row.strategy_version,
              "instrument": row.instrument, "timeframe": row.timeframe, "dataset_sha256": row.dataset_sha256,
              "window_start": row.window_start.isoformat(), "window_end": row.window_end.isoformat(),
              "data_authorization": row.data_authorization, "engineering_verdict": row.engineering_verdict,
              "financial_verdict": row.financial_verdict, "learning_eligible": row.learning_eligible,
              "eligibility": row.eligibility}  # fmt: skip
    rows = _rows(session, row.evidence_id)
    try:
        built = diagnostics.build(record, rows)
    except diagnostics.DiagnosticsError:
        return None
    return {
        "record": record,
        "diagnostics": built,
        "lessons": lessons.build(record, rows),
        # lesson policy 3: the result without the market's own move, beside the matched random strategies
        "market": directional.from_fills(
            rows,
            benchmark_median=((row.metrics or {}).get("benchmark") or {}).get("median"),
            bar_minutes=resolution.MINUTES.get(str(row.timeframe), 0),
        ),
    }


def _metrics(row: ResearchEvidence, diag: Mapping[str, Any] | None, gross: bool = False) -> dict[str, Any]:
    """One run's evaluation metrics. ``gross`` (P1-01, ``techi-allocation-policy/1`` campaigns only): the run's
    execution-adjusted gross (``diagnostics`` summary: spread and slippage paid in the fills, before commission; None
    when the diagnostics are unavailable). Absent for every campaign without the policy (the earlier dictionary)."""
    m = row.metrics or {}
    bench = m.get("benchmark") or {}
    extra = {"gross": (((diag or {}).get("diagnostics") or {}).get("summary") or {}).get("gross")} if gross else {}
    return {**extra, "evidence": row.evidence_id, "trades": row.trades, "net": row.net, "profit_factor": m.get("profit_factor"),
            "expectancy": m.get("expectancy"), "max_drawdown": m.get("max_drawdown"),
            "expectancy_r": ((diag or {}).get("diagnostics") or {}).get("r", {}).get("mean"),
            "benchmark_p95": bench.get("p95"), "benchmark_median": bench.get("median"), "g2_pass": bench.get("g2_pass"),
            "gates": qualification.gates(_record(row)),
            # v03.9.7 (D5): techi-random-benchmark/2, a NON-GATING diagnostic (G2 reads ``benchmark`` only)
            **({"benchmark_v2": diagnostic_view(m["benchmark_v2"])} if isinstance(m.get("benchmark_v2"), dict) else {}),
            # Market Intelligence P0: development folds / diagnostics (NON-GATING; absent for earlier evidence)
            **({"development_diagnostics": development_view(m["development_diagnostics"])}
               if isinstance(m.get("development_diagnostics"), dict) else {})}  # fmt: skip


def development_view(found: Mapping[str, Any]) -> dict[str, Any]:
    """The dashboard summary of a run's ``techi-dev-run-diagnostics/1`` block: per-fold nets, the empirical rank among
    the G2 random nets, concentration and the conditional MDE in R. Descriptive, reused development data, never a gate."""
    folds = found.get("folds") or {}
    blocks = [b for b in folds.get("blocks") or [] if isinstance(b, Mapping)]
    trades = found.get("trades") or {}
    conc = trades.get("concentration") or {}
    bench = trades.get("benchmark") or {}
    power = trades.get("power") or {}
    return {"format": found.get("format"), "gating": False, "scope": found.get("scope"),
            "fold_nets": [b.get("net") for b in blocks], "fold_trades": [b.get("trades") for b in blocks],
            "positive_folds": sum(1 for b in blocks if (b.get("net") or 0) > 0 and b.get("sufficient")),
            "fold_counts": folds.get("counts"), "empirical_rank": bench.get("percentile_rank"),
            "top1_day_share": conc.get("top1_day_share"),
            "net_without_best_day": (conc.get("sensitivity") or {}).get("net_without_best_day"),
            "long_short": {k: (trades.get("exposure") or {}).get(k) for k in ("long", "short")},
            "n_eff": power.get("n_eff"), "mde_r": (power.get("mde_r") or {}).get("value")}  # fmt: skip


def diagnostic_view(found: Mapping[str, Any]) -> dict[str, Any]:
    """The dashboard summary of a recorded benchmark v2 diagnostic (never a gate, never generator-facing)."""
    def part(name: str) -> dict[str, Any] | None:
        x = found.get(name)
        return {k: x.get(k) for k in ("median", "p95", "strategy_above_p95")} if isinstance(x, Mapping) else None

    return {"method": found.get("method"), "gating": False, "eligible_entry_bars": found.get("eligible_entry_bars"),
            "skipped_trades": found.get("skipped_trades"), "risk_matched": part("risk_matched"),
            "independent_side_hold": part("independent_side_hold"), "bracketed": part("bracketed")}  # fmt: skip


def evaluate(session: Session, content: Mapping[str, Any], planned: list[Planned],
             state: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:  # fmt: skip
    """Per strategy version: stage results (conjunctive over gating + stress), metrics, cost sensitivity and the
    G4 DSR as a diagnostic (techi-trial-accounting/2). Deterministic; AI is never consulted."""
    rows = {e.evidence_id: e for e in session.scalars(select(ResearchEvidence).where(ResearchEvidence.evidence_id.in_(
        [s["evidence"] for s in state.values() if s["evidence"]])))}  # fmt: skip
    out: dict[str, dict[str, Any]] = {}
    for version in strategies(content):
        entry: dict[str, Any] = {"strategy_version": version, "stages": {}}
        for stage in ("development", "robustness"):
            mine = [p for p in planned if p.strategy_version == version and p.stage == stage]
            if not mine:
                continue
            per = []
            preds = qualification.predictions(session, version) if stage == "development" else []
            for p in mine:
                s = state[p.spec_sha256]
                row = rows.get(s["evidence"]) if s["evidence"] else None
                diag = _diag(session, row) if row is not None else None
                run = {"role": p.role, "scenario": p.scenario, "job_state": s["state"], "error": s["error"],
                       **(_metrics(row, diag, allocation_policy(content)) if row is not None else {"evidence": None}),
                       **({"unavailable": dict(p.unavailable)} if p.unavailable is not None else {})}  # fmt: skip
                if s["state"] == "succeeded" and row is None and p.unavailable is None:
                    run["evidence_missing"] = True  # a finished run without evidence is a technical gap, never a pass
                if (
                    preds and p.role == "gating" and diag is not None
                ):  # OD-45: preregistered criteria, stricter only
                    run["preregistered"] = [
                        qualification.check_prediction(x, diag["diagnostics"]) for x in preds
                    ]
                per.append(run)
            missing = next((x["unavailable"] for x in per if x.get("unavailable")), None)  # H9
            pending = [x for x in per if x["job_state"] in ("not_submitted", "queued", "leased") and not x.get("unavailable")]
            failed = [x for x in per if (x["job_state"] == "failed" or x.get("evidence_missing"))
                      and not x.get("unavailable")]
            values = [v for x in per if x.get("gates") for v in x["gates"].values()]
            values += [x["result"] for r in per for x in r.get("preregistered") or []]
            status = ("unavailable" if missing else "pending" if pending else "incomplete" if failed else
                      "fail" if "fail" in values else
                      "incomplete" if any(v in ("unavailable", "not_evaluated") for v in values) else "pass")  # fmt: skip
            gating = next((x for x in per if x["role"] == "gating"), {})
            stress = [x for x in per if x["role"] == "stress" and x.get("net") is not None]
            sensitivity = None
            if gating.get("net") not in (None, 0) and stress:
                worst = min(x["net"] for x in stress)
                sensitivity = round((gating["net"] - worst) / abs(gating["net"]), 6)
            entry["stages"][stage] = {"status": status, "runs": per, "cost_sensitivity": sensitivity,
                                      "reasons": sorted({f"{x['scenario']}: {g} {v}" for x in per
                                                         for g, v in (x.get("gates") or {}).items() if v != "pass"}
                                                        | {f"{x['scenario']}: preregistered {c['metric']} "
                                                           f"{c['direction']} {c['size']} {c['result']} ({c['value']})"
                                                           for x in per for c in x.get("preregistered") or []
                                                           if c["result"] != "pass"}),
                                      "technical": [technical_failure(x["scenario"], _run_error(x)) for x in failed],
                                      **({"unavailable": missing} if missing else {})}  # fmt: skip
        out[version] = entry
    return out


def rank(evaluations: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Deterministic ranking of the versions that passed every required gate of the development screen; robustness
    passes first, then the worst-scenario expectancy in R, profit factor, lower cost sensitivity, the version id.
    Nothing passes: ``NO_QUALIFIED_CANDIDATE`` (a legitimate outcome; a winner is never forced)."""
    candidates, rejected, incomplete = [], [], []
    for version, e in evaluations.items():
        dev = e["stages"].get("development", {})
        if dev.get("status") == "pass":
            stress = list(dev["runs"])
            worst_r = min(
                (r.get("expectancy_r") for r in stress if r.get("expectancy_r") is not None),
                default=None,
            )
            worst_pf = min(
                (r.get("profit_factor") for r in stress if r.get("profit_factor") is not None),
                default=None,
            )
            robust = e["stages"].get("robustness", {}).get("status")
            candidates.append({"strategy_version": version, "robustness": robust, "worst_expectancy_r": worst_r,
                               "worst_profit_factor": worst_pf, "cost_sensitivity": dev.get("cost_sensitivity")})  # fmt: skip
        elif dev.get("status") in ("fail",):
            rejected.append({"strategy_version": version, "reasons": dev.get("reasons", [])})
        else:
            incomplete.append({"strategy_version": version, "status": dev.get("status", "not_planned"),
                               "reasons": dev.get("reasons", []), "technical": dev.get("technical", [])})  # fmt: skip

    def key(c: Mapping[str, Any]) -> tuple[Any, ...]:
        return (0 if c["robustness"] == "pass" else 1, -(c["worst_expectancy_r"] or -1e9),
                -(c["worst_profit_factor"] or -1e9), c["cost_sensitivity"] if c["cost_sensitivity"] is not None else 1e9,
                c["strategy_version"])  # fmt: skip

    ranked = sorted(candidates, key=key)
    return {"result": "CANDIDATES" if ranked else NO_CANDIDATE, "candidates": ranked, "rejected": rejected,
            "incomplete": incomplete,
            "rule": "development screen pass (G1, G2, G3, G5 at every scenario) required; order: robustness pass, "
                    "worst-scenario expectancy R, worst profit factor, cost sensitivity, version id"}  # fmt: skip


# ---------------------------------------------------------------------------- outcome semantics (v03.9.3-rc2)
def _code(error: str | None) -> str:
    return str(error or "").split(":", 1)[0].strip() or "unknown"


def technical_failure(scenario: str, error: str | None) -> dict[str, Any]:
    """A failed job in readable form: a TECHNICAL reason (no evidence exists), never a financial one."""
    code = _code(error)
    detail = str(error or "")
    while detail.startswith(code + ":"):
        detail = detail[len(code) + 1 :].strip()
    return {"scenario": scenario, "code": code,
            "reason": TECHNICAL_REASONS.get(code, "Technical failure: the run produced no evidence."),
            "detail": detail[:300], "kind": "technical"}  # fmt: skip


def generation_unavailable_failure(reason: str) -> dict[str, Any]:
    """v03.9.4-rc4: a generate campaign that could not generate is a technical failure of the campaign, never a
    financial result: nothing was evaluated."""
    return {"strategy_version": None, "stage": "generation", **technical_failure("", f"generation_unavailable: {reason}")}


def generation_failed_failure(request: Mapping[str, Any], error: str) -> dict[str, Any]:
    """v03.9.4-rc5: a paid generation call that produced no usable proposal (cut off, refused, unparseable): a
    technical failure of the campaign's generation, never a financial result."""
    return {"strategy_version": None, "stage": "generation", "request": request.get("id"),
            "request_kind": request.get("kind"),  # v03.9.8: an initial generation or an improvement round
            "child": request.get("child"), "cost_usd": request.get("cost_usd"),
            **technical_failure("", f"generation_failed: {error}")}  # fmt: skip


def ai_failures(session: Session, content: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Failed AI requests of a campaign, read from its own records and, for requests recorded ``done`` before rc5,
    from the child factory campaign's recorded outcome (``factory_generation_runs`` kind ``failed``). Read-only."""
    from maq_api.db.models import FactoryCampaign, FactoryGenerationRun

    out = []
    for r in content.get("ai") or []:
        if r.get("status") in AI_PROBLEMS and not _recovered(content, r):
            out.append(generation_failed_failure(r, str(r.get("error") or r["status"])))
        elif r.get("status") == "done" and r.get("child") and not r.get("versions"):
            camp = session.scalar(select(FactoryCampaign).where(FactoryCampaign.name == r["child"]))
            last = None if camp is None else session.scalars(
                select(FactoryGenerationRun).where(FactoryGenerationRun.campaign_id == camp.id,
                                                   FactoryGenerationRun.kind.in_(("completed", "failed")))
                .order_by(FactoryGenerationRun.id.desc())).first()  # fmt: skip
            if last is not None and last.kind == "failed":
                out.append(generation_failed_failure(r, str((last.details or {}).get("error") or "failed")))
    return out


USAGE_FIELDS: Final = ("input_tokens", "output_tokens", "thinking_tokens", "cache_creation_input_tokens",
                        "cache_creation_5m_input_tokens", "cache_creation_1h_input_tokens", "cache_read_input_tokens")


def request_usage(session: Session, child: str) -> dict[str, Any] | None:
    """v03.9.9 (H5): the provider-reported tokens of a child campaign's recorded call (completed or failed) and
    whether it was sent with the research layout and a cache breakpoint. None when nothing was recorded."""
    from maq_api.db.models import FactoryCampaign, FactoryGenerationRun

    camp = session.scalar(select(FactoryCampaign).where(FactoryCampaign.name == child))
    if camp is None:
        return None
    run = session.scalars(select(FactoryGenerationRun).where(
        FactoryGenerationRun.campaign_id == camp.id, FactoryGenerationRun.kind.in_(("completed", "failed")))
        .order_by(FactoryGenerationRun.id.desc())).first()  # fmt: skip
    if run is None:
        return None
    details = run.details or {}
    found = dict(((details.get("meta") or {}).get("usage_details")) or {})
    if not found and details.get("usage"):
        found = {"input_tokens": details["usage"].get("prompt_tokens"),
                 "output_tokens": details["usage"].get("completion_tokens")}  # fmt: skip
    pre = camp.preregistration or {}
    return {**{k: found.get(k) for k in USAGE_FIELDS}, "cost_usd": float(run.cost_usd) if run.cost_usd is not None else None,
            "prompt_layout": pre.get("prompt_layout"), "prompt_cache": bool(pre.get("prompt_cache"))}  # fmt: skip


#: v03.14.1 (rc-0035): how a request's recorded USD is known. ``provider_usage``: priced from the tokens the provider
#: reported. ``reserved_estimate``: no provider usage was recorded (an error answer such as an HTTP 400, or a crash):
#: the reserved worst case stays in the budget (never under-count) but the billing is UNCONFIRMED, never a confirmed
#: expenditure. ``not_recorded``: a request recorded before v03.9.9 (no usage record).
PROVIDER_USAGE: Final = "provider_usage"
RESERVED_ESTIMATE: Final = "reserved_estimate"
NOT_RECORDED: Final = "not_recorded"


def cost_basis(request: Mapping[str, Any]) -> str:
    """v03.14.1: the basis of one AI request's ``cost_usd`` (read only; the record is never rewritten)."""
    if request.get("status") == "interrupted":
        return RESERVED_ESTIMATE
    usage = request.get("usage")
    if not isinstance(usage, Mapping):
        return NOT_RECORDED
    reported = any(usage.get(k) is not None for k in ("input_tokens", "output_tokens"))
    return PROVIDER_USAGE if reported else RESERVED_ESTIMATE


def generation_summary(content: Mapping[str, Any]) -> dict[str, Any]:
    """v03.9.8: the AI requests of a campaign apart from its backtests: failed (and not recovered), recovered, their
    cost, improvement rounds versus technical attempts."""
    ai = list(content.get("ai") or [])
    failed = [r for r in ai if r.get("status") in AI_PROBLEMS]
    unrecovered = [r for r in failed if not _recovered(content, r)]
    tokens = {k: sum(int((r.get("usage") or {}).get(k) or 0) for r in ai) for k in USAGE_FIELDS}  # v03.9.9 (H5)
    return {"requests": len(ai), "failed": len(unrecovered), "recovered": len(failed) - len(unrecovered),
            "failed_cost_usd": round(sum(float(r.get("cost_usd") or 0) for r in failed), 6),
            "status": "incomplete" if unrecovered else "complete",
            "improvement_rounds": _iterations_used(content), "technical_attempts": technical_attempts(content),
            "cost_usd": round(sum(float(r.get("cost_usd") or 0) for r in ai), 6), "tokens": tokens,
            "cached_requests": sum(1 for r in ai if (r.get("usage") or {}).get("prompt_cache")),
            # v03.14.1: cost_usd split by basis (the budget keeps the whole cost_usd)
            "confirmed_cost_usd": round(sum(float(r.get("cost_usd") or 0) for r in ai
                                            if cost_basis(r) == PROVIDER_USAGE), 6),
            "unconfirmed_cost_usd": round(sum(float(r.get("cost_usd") or 0) for r in ai
                                              if cost_basis(r) == RESERVED_ESTIMATE), 6),
            "unconfirmed_requests": sum(1 for r in ai if cost_basis(r) == RESERVED_ESTIMATE)}


def technical_failures(evaluations: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every failed run of every stage (computed from the runs, so outcomes recorded before rc2 work too)."""
    out = []
    for version, e in evaluations.items():
        for stage, st in (e.get("stages") or {}).items():
            for r in st.get("runs") or []:
                if (r.get("job_state") == "failed" or r.get("evidence_missing")) and not r.get("unavailable"):
                    out.append({"strategy_version": version, "stage": stage,
                                **technical_failure(r.get("scenario", ""), _run_error(r))})  # fmt: skip
    return out


def _run_error(run: Mapping[str, Any]) -> str | None:
    """The technical error of a run: the job's, or ``EVIDENCE_MISSING`` for a succeeded job without evidence."""
    return EVIDENCE_MISSING if run.get("evidence_missing") else run.get("error")


def completeness(
    evaluations: Mapping[str, Any], problems: Iterable[Any], limit_hit: bool = False
) -> str:
    """``complete``: every planned run produced evidence. ``completed_with_technical_errors``: every planned run
    finished, some without evidence (technical failure). ``incomplete``: something never ran (a limit, a withdrawn
    job, an input or timeframe problem that kept a strategy from being planned)."""
    runs = [
        r
        for e in evaluations.values()
        for st in (e.get("stages") or {}).values()
        for r in st.get("runs") or []
        if not r.get("unavailable")  # H9: a stage the dataset cannot run is reported apart, never "incomplete"
    ]
    if limit_hit or list(problems) or any(r.get("job_state") in ("not_submitted", "queued", "leased")
                                          or _code(r.get("error")) == "cancelled_by_campaign" for r in runs):  # fmt: skip
        return "incomplete"
    if any(r.get("job_state") == "failed" or r.get("evidence_missing") for r in runs):
        return "completed_with_technical_errors"
    return "complete"


def outcome_view(
    outcome: Mapping[str, Any] | None, status: str | None = None,
    generation_failures: list[dict[str, Any]] | None = None, requests: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any] | None:
    """The outcome as the dashboard shows it. A recorded outcome is never rewritten: one recorded before rc2 (no
    ``evaluation`` field) is re-read here, so a NO_QUALIFIED_CANDIDATE over failed runs reads INCONCLUSIVE."""
    if not outcome:
        return None
    evaluations = outcome.get("evaluations") or {}
    derived = outcome.get("evaluation") is None
    evaluation = outcome.get("evaluation") or completeness(evaluations, outcome.get("problems") or [],
                                                           status == "stopped_limit")  # fmt: skip
    techs = outcome.get("technical_failures")
    if techs is None:
        techs = technical_failures(evaluations)
    if derived and not evaluations and not outcome.get("candidates") and not outcome.get("rejected") \
            and "generation is not released" in str(outcome.get("reason") or ""):  # fmt: skip
        # v03.9.4-rc4: recorded before rc4 as NO_QUALIFIED_CANDIDATE although nothing was generated or evaluated
        evaluation, techs = "incomplete", [generation_unavailable_failure(str(outcome["reason"]))]
    known_ai = {f.get("request") for f in techs if f.get("stage") == "generation"}
    missing_ai = [f for f in generation_failures or [] if f.get("request") not in known_ai]
    if missing_ai:  # v03.9.4-rc5: a failed generation call recorded "done" before rc5 is re-read from the ledger
        techs = [*techs, *missing_ai]
        derived = True
        if evaluation == "complete":
            evaluation = "completed_with_technical_errors"
    recorded = outcome.get("result")
    runs = [
        r
        for e in evaluations.values()
        for st in (e.get("stages") or {}).values()
        for r in st.get("runs") or []
        if not (r.get("unavailable") and r.get("job_state") == "not_submitted")  # H9: never a run
    ]
    done = sum(1 for r in runs if r.get("evidence"))
    unavailable = [{"strategy_version": v, "stage": stage, **{k: st["unavailable"].get(k) for k in
                    ("code", "capability", "source_kind", "features", "dataset", "detail")}}
                   for v, e in evaluations.items() for stage, st in (e.get("stages") or {}).items()
                   if st.get("unavailable")]  # fmt: skip
    kinds = {str(r.get("id")): r.get("kind") for r in requests}
    bases = {str(r.get("id")): cost_basis(r) for r in requests}  # v03.14.1
    ai_techs = [f for f in techs if f.get("stage") == "generation"]
    run_techs = [f for f in techs if f.get("stage") != "generation"]
    # v03.9.8: when only improvement-round AI requests failed and every planned run produced evidence, the backtests
    # are complete (read so even for an outcome recorded before v03.9.8; the record is unchanged)
    recorded_view: Any = recorded
    if evaluation == "completed_with_technical_errors" and ai_techs and not run_techs and runs and done == len(runs) \
            and all((f.get("request_kind") or kinds.get(str(f.get("request")))) in OPTIONAL_AI_KINDS
                    for f in ai_techs):  # fmt: skip
        evaluation, derived = "complete", True
        if recorded == INCONCLUSIVE and not outcome.get("candidates") and outcome.get("rejected"):
            recorded_view = NO_CANDIDATE
    result = INCONCLUSIVE if recorded_view == NO_CANDIDATE and evaluation != "complete" else recorded_view
    rejected = len(outcome.get("rejected") or [])
    open_ = len(outcome.get("incomplete") or [])
    if result == INCONCLUSIVE and not runs and ai_techs and not run_techs:  # v03.14.1 (rc-0035): never "1 of 0 runs"
        text = (f"Inconclusive: {len(ai_techs)} AI generation request(s) failed and produced no strategy version; no "
                "evaluation run was planned, so there is no financial conclusion.")  # fmt: skip
    elif result == INCONCLUSIVE and evaluation == "complete" and not runs and not techs:
        text = ("Inconclusive: no idea reached a backtest (none was proposed, or every one was refused or stopped before "
                "it), so there is no financial conclusion.")  # fmt: skip
    elif result == INCONCLUSIVE:
        text = (f"Inconclusive: {len(techs)} of {len(runs)} evaluation runs did not complete for technical reasons; "
                f"no financial conclusion for {open_} strategy version(s). {rejected} version(s) were fully "
                f"evaluated and rejected; {done} runs produced evidence.")  # fmt: skip
    elif result == NO_CANDIDATE:
        text = f"No qualified candidate after a complete evaluation ({done} runs, {rejected} version(s) rejected)."
    else:
        text = f"{len(outcome.get('candidates') or [])} candidate(s); evaluation {evaluation.replace('_', ' ')}."
    if unavailable:  # H9: a stage the dataset cannot run (a missing capability, never a technical failure)
        stages = sorted({u["stage"] for u in unavailable})
        text += (f" {' and '.join(s.capitalize() for s in stages)} unavailable for "
                 f"{len({u['strategy_version'] for u in unavailable})} version(s): the dataset lacks "
                 f"{', '.join(sorted({str(u['capability']) for u in unavailable}))}.")  # fmt: skip
    if ai_techs and result != INCONCLUSIVE:
        cost = sum(float(f.get("cost_usd") or 0) for f in ai_techs)
        text += (f" AI improvement incomplete: {len(ai_techs)} failed AI request(s) ({cost:.4f} USD) produced no "
                 "version; the backtests are unaffected.")  # fmt: skip
    return {"result": result, "recorded_result": recorded, "evaluation": evaluation, "derived_at_read": derived,
            "technical_failures": techs, "runs": len(runs), "runs_with_evidence": done, "summary": text,
            # v03.9.8: backtests and AI requests apart
            "backtests": {"runs": len(runs), "with_evidence": done, "technical_failures": len(run_techs)},
            "unavailable": unavailable,  # H9
            "ai_requests": {"failed": len(ai_techs), "failed_cost_usd": round(sum(float(f.get("cost_usd") or 0)
                                                                                  for f in ai_techs), 6),
                            # v03.14.1: of it, reserved estimates without provider-reported usage (billing unconfirmed)
                            "unconfirmed_cost_usd": round(sum(float(f.get("cost_usd") or 0) for f in ai_techs
                                                              if bases.get(str(f.get("request"))) == RESERVED_ESTIMATE), 6)}}  # fmt: skip


def _planned_state(session: Session, content: Mapping[str, Any], index: Mapping[str, Any]
                   ) -> tuple[list[Planned], list[dict[str, Any]], dict[str, dict[str, Any]]]:  # fmt: skip
    planned, problems = plan(session, content, index)
    state = progress(session, planned)
    pre = evaluate(session, content, planned, state)
    robust_for = [
        v for v, e in pre.items() if e["stages"].get("development", {}).get("status") == "pass"
    ]
    if robust_for and content["robustness"]["enabled"]:
        planned, problems = plan(session, content, index, robust_for)
        state = progress(session, planned)
    return planned, problems, state


def _self_withdrawn(content: Mapping[str, Any] | None) -> bool:
    """Did the campaign withdraw its own queued jobs (its cancel or its limit)? Then that decision is final."""
    return content is None or any(e.get("event") in ("cancel", "limit_reached") for e in content.get("events") or [])


def _recoverable(planned: list[Planned], state: Mapping[str, Mapping[str, Any]],
                 content: Mapping[str, Any] | None = None) -> list[Planned]:  # fmt: skip
    """Failed jobs without evidence. A job withdrawn before it ran (``cancelled_by_campaign``) is recoverable only
    when ANOTHER campaign withdrew it (jobs are shared by spec hash; rc-0022 / rc-0023), never after this campaign's
    own cancel or limit."""
    withdrawn_ok = not _self_withdrawn(content)
    return [p for p in executable(planned) if state[p.spec_sha256]["state"] == "failed"  # H9: never an incompatible run
            and not state[p.spec_sha256]["evidence"]
            and _code(state[p.spec_sha256]["error"]) not in NON_RECOVERABLE  # never re-read protected data
            and (withdrawn_ok or _code(state[p.spec_sha256]["error"]) != "cancelled_by_campaign")]  # fmt: skip


def _without_evidence(session: Session, failed: list[Planned]) -> list[Planned]:
    """Lifecycle integrity: the failed jobs whose evaluation has NO evidence in any attempt (``_attempt_shas``). An
    evaluation with evidence from a later attempt (an earlier recovery that ran and was cancelled afterwards, or the
    identical job of another campaign) is reused, never re-run, so it is not recoverable. The ONE rule of the summary's
    ``recoverable`` (and so ``next_action``) and of ``recovery_body``. Read only."""
    if not failed:
        return []
    evidenced = set(session.scalars(select(ResearchEvidence.job_spec_sha256).where(
        ResearchEvidence.job_spec_sha256.in_([sha for p in failed for sha in _attempt_shas(p.spec)]))))  # fmt: skip
    return [p for p in failed if not evidenced.intersection(_attempt_shas(p.spec))]


#: F5 (2026-12-09): a linked campaign created from now on is named after the ROOT of its chain, never after its parent's
#: name ("Recovery of rc-0003: <root name>", at most ``LINKED_NAME_MAX`` characters), so names stop growing along a
#: chain. Recorded names are never rewritten; the chain (``campaign_chain``) is derived on read from the recorded links.
LINKED_NAME_MAX: Final = 48
MAX_CHAIN: Final = 32


def link_of(content: Mapping[str, Any]) -> tuple[str, str] | None:
    """(relation, parent key) of a linked campaign (recovery / continuation / robustness resumption), else None."""
    links = (("recovery", content.get("recovery")), ("continuation", content.get("continuation")),
             ("robustness", (content.get("robustness") or {}).get("substitution")))  # fmt: skip
    for relation, link in links:
        if isinstance(link, Mapping) and link.get("of"):
            return relation, str(link["of"])
    return None


def campaign_chain(session: Session, key: str, content: Mapping[str, Any]) -> list[dict[str, Any]]:
    """F5: this campaign and every campaign it is linked to through recorded recovery / continuation / robustness links,
    ROOT FIRST: ``[{key, relation, name}]`` (``relation`` = how that campaign links to the one before it; None for the
    root). Read only; an unknown or repeated parent ends the walk."""
    link = link_of(content)
    out = [{"key": key, "relation": link[0] if link else None, "name": content.get("name")}]
    seen = {key}
    while link is not None and link[1] not in seen and len(out) < MAX_CHAIN:
        seen.add(link[1])
        try:
            _, parent = latest(session, link[1])
        except cv.VersionError:
            break
        key_, link = link[1], link_of(parent)
        out.append({"key": key_, "relation": link[0] if link else None, "name": parent.get("name")})
    return list(reversed(out))


def linked_name(relation: str, parent_key: str, root_name: str) -> str:
    """F5: the name of a NEW linked campaign: ``"<Relation> of <parent key>: <root name>"``, the root name shortened
    with an ellipsis so the whole name has at most ``LINKED_NAME_MAX`` characters."""
    prefix = f"{relation} of {parent_key}: "
    root = " ".join(str(root_name).split()) or parent_key
    room = LINKED_NAME_MAX - len(prefix)
    if len(root) > room:
        root = root[: max(room - 1, 0)].rstrip() + "\u2026"
    return (prefix + root)[:LINKED_NAME_MAX]


def _linked_name(session: Session, relation: str, key: str, parent: Mapping[str, Any]) -> str:
    return linked_name(relation, key, str(campaign_chain(session, key, parent)[0]["name"] or key))


def _base_sha(spec: Mapping[str, Any]) -> str:
    return jobs.spec_sha256(jobs.parse_spec({k: v for k, v in spec.items() if k != "attempt"}))


def _open_recovery(session: Session, key: str) -> str | None:
    """The key of a campaign (not cancelled) that recovers ``key``, if any."""
    for row in cv.latest_rows(session, KIND):
        other = row.content
        if (other.get("recovery") or {}).get("of") == key and other["status"] != "cancelled":
            return str(row.doc_key)
    return None


def _methodology(parent: Mapping[str, Any], key: str, requested: str | None, rerun: str
                 ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:  # fmt: skip
    """WA-1 design R: (the linked body's ``evaluation``, its ``methodology_change``). Without a request: the parent's
    evaluation unchanged (absent = legacy), no change. A request is the operator's explicit methodology change of a
    LEGACY parent to a known gap policy (recorded; never automatic: ``lifecycle_policy.advance`` never passes one)."""
    current = parent.get("evaluation")
    if requested is None:
        return (dict(current) if isinstance(current, Mapping) else None), None
    if requested not in jobs.GAP_POLICIES:
        raise cv.VersionError(422, "invalid_gap_policy", f"gap_policy: one of {', '.join(jobs.GAP_POLICIES)}",
                              "gap_policy")  # fmt: skip
    if gap_policy(parent) is not None:
        raise cv.VersionError(409, "methodology_unchanged", f"{key} already uses gap_policy {gap_policy(parent)}: "
                              "only a legacy evaluation changes its gap policy", "gap_policy")  # fmt: skip
    return {"gap_policy": requested}, {
        "of": key, "gap_policy": {"from": None, "to": requested}, "reason": METHODOLOGY_REASON,
        "note": f"explicit operator methodology change: the {rerun} of the same immutable versions runs again under "
                f"gap_policy {requested} (new job specs; the earlier runs and their evidence stay recorded) and the "
                "development screen is decided again from the new runs; every gate unchanged"}  # fmt: skip


def recovery_body(session: Session, key: str, index: Mapping[str, Any],
                  gap_policy: str | None = None) -> dict[str, Any]:  # fmt: skip
    """A linked recovery campaign for the technically failed jobs of finished campaign ``key`` (nothing else).

    WA-1 design R: ``gap_policy`` = the operator's explicit methodology change of a legacy parent; the development
    jobs of the versions with failed jobs are then re-run under the new policy (``_recovery_job``)."""
    _, parent = latest(session, key)
    if parent["status"] not in ("completed", "stopped_limit"):
        raise cv.VersionError(
            409, "not_finished", f"{key} is {parent['status']}: recover a finished campaign"
        )
    existing = _open_recovery(session, key)
    if existing:
        raise cv.VersionError(409, "recovery_exists", f"{existing} already recovers {key}")
    planned, _, state = _planned_state(session, parent, index)
    failed = _recoverable(planned, state, parent)
    if not failed:
        raise cv.VersionError(409, "nothing_to_recover", f"{key} has no technically failed job")
    failed = _without_evidence(session, failed)  # evaluations with evidence in any attempt are reused (_recovery_job)
    if not failed:
        raise cv.VersionError(409, "nothing_to_recover", f"every technically failed job of {key} already has "
                              "evidence from a later attempt (reused, never re-run)")  # fmt: skip
    versions = [v for v in strategies(parent) if any(p.strategy_version == v for p in failed)]
    roles = {}
    for v, r in (parent.get("roles") or {}).items():
        if v in versions:
            roles[v] = r if r.get("parent") in (None, *versions) else {"kind": r["kind"]}
    dev, rob = parent["development"], parent["robustness"]
    per_version = 1 + len(dev["stress_scenarios"])
    backtests = len(versions) * per_version * (2 if rob["enabled"] else 1)
    attempt = max(int(p.spec.get("attempt") or 1) for p in failed) + 1
    # lifecycle integrity: an attempt number whose job already exists WITHOUT evidence (an earlier recovery of the same
    # campaign, cancelled after its attempt failed again or while it ran) is skipped, so attempt N is always a NEW spec
    # (never the rc-0027 "submitted 0"); evaluations with evidence were removed above
    bases = [{k: v for k, v in p.spec.items() if k != "attempt"} for p in failed]
    while attempt <= MAX_ATTEMPT and session.scalar(select(ResearchJob.id).where(ResearchJob.spec_sha256.in_(
            [jobs.spec_sha256(jobs.parse_spec({**b, "attempt": attempt})) for b in bases])).limit(1)):  # fmt: skip
        attempt += 1
    if attempt > MAX_ATTEMPT:
        raise cv.VersionError(409, "recovery_attempts_exhausted", f"{key}: every attempt up to {MAX_ATTEMPT} of its "
                              "technically failed jobs already exists; no further recovery attempt is possible")  # fmt: skip
    evaluation, change = _methodology(parent, key, gap_policy, "development stage (and robustness)")
    note = (
        f"Recovery of the {len(failed)} technically failed job(s) of {key} after the v03.9.3-rc2 "
        "engine corrections; successful jobs are reused, never re-run."
    )
    rec_note = (
        "same evaluation (strategy, dataset, costs, window, seed) as attempt "
        f"{attempt}; the failed attempts left no evidence and count nothing (OD-39); "
        "each recovered evaluation counts once when its evidence exists"
    )
    if change is not None:
        note = (
            f"Recovery of {key} under the recorded methodology change (gap_policy {gap_policy}): "
            f"the development stage of the {len(versions)} version(s) with technically failed jobs "
            "runs again under the new policy."
        )
        rec_note = (
            "same strategy, dataset, costs, window and seed under the new gap policy (new "
            "first-attempt specs); a re-run of an evaluation that already has evidence is a "
            "methodology_reevaluation (OD-39 / WA-1 T7)"
        )
    body = {"name": _linked_name(session, "Recovery", key, parent), "mode": "existing", "strategies": versions,
            "roles": roles, "generation": None, "development": dev, "robustness": rob,
            "limits": {"max_generated": 0, "max_iterations": 0, "max_ai_usd": 0.0,
                       "max_backtests": min(backtests, HARD_LIMITS["max_backtests"]),
                       "max_duration_hours": parent["limits"]["max_duration_hours"]},
            "exploratory_paper": parent["exploratory_paper"], "seed": parent["seed"],
            "planner": parent.get("planner"), "evaluation": evaluation, "methodology_change": change,
            "allocation_policy": parent.get("allocation_policy"),  # P1-01 / P1-02: the parent's (absent stays absent)
            "note": note,
            "recovery": {"of": key, "attempt": attempt, "failed": sorted({_base_sha(p.spec) for p in failed}),
                         "experiment": parent.get("experiment"), "note": rec_note,
                         "scope": RECOVERY_SCOPE_ALL}}  # fmt: skip
    problem = recovery_plan_problem(session, body, index)
    if problem:
        raise cv.VersionError(409, "recovery_without_jobs", problem)
    return body


def recovery_plan_problem(session: Session, body: Mapping[str, Any], index: Mapping[str, Any]) -> str | None:
    """Lifecycle integrity (the rc-0027 class): a recovery campaign must plan at least one NEW executable job (attempt
    N of a failed evaluation, or a methodology re-run); a recovery whose plan only finds jobs that already ran (or
    nothing) would submit 0 jobs and complete as if it had run, so it is refused at creation with the reason. Read
    only (the plan of the body, never submitted)."""
    child = {**body, "generated": []}
    planned, problems, state = _planned_state(session, child, index)
    if any(state[p.spec_sha256]["state"] == "not_submitted" for p in executable(planned)):
        return None
    why = "; ".join(sorted({str(p.get("code") or p.get("problem")) for p in problems})) or "every planned job already ran"
    return (f"the recovery of {body['recovery']['of']} would submit no job ({why}): nothing would be re-run, so no "
            "recovery campaign is created")


def create_recovery(
    session: Session, actor: str, key: str, index: Mapping[str, Any], gap_policy: str | None = None
) -> dict[str, Any]:
    return create(session, actor, recovery_body(session, key, index, gap_policy), linked=True)


def _open_robustness(session: Session, key: str) -> str | None:
    """H9: the key of a campaign (not cancelled) that resumes the robustness stage of ``key``, if any."""
    for row in cv.latest_rows(session, KIND):
        other = row.content
        if ((other.get("robustness") or {}).get("substitution") or {}).get("of") == key \
                and other["status"] != "cancelled":  # fmt: skip
            return str(row.doc_key)
    return None


def robustness_pending(evaluations: Mapping[str, Any]) -> list[str]:
    """H9: versions that passed the development screen and whose robustness stage could not run (``unavailable``)
    or produced no evidence (``incomplete``): the versions a robustness resumption may evaluate."""
    return [v for v, e in evaluations.items()
            if (e.get("stages") or {}).get("development", {}).get("status") == "pass"
            and (e.get("stages") or {}).get("robustness", {}).get("status") in ("unavailable", "incomplete")]  # fmt: skip


def robustness_datasets(session: Session, content: Mapping[str, Any], versions: Sequence[str]
                        ) -> list[dict[str, Any]]:  # fmt: skip
    """H9: registered datasets that can run the robustness stage of every version: another dataset than the
    development and the current robustness one, the strategy timeframe resolvable, the capability present
    (``resolution.compatibility``) and every run window in an authorized development (D) span. Read-only; the
    research engine and ``jobs.submit`` apply their own refusals again."""
    from maq_api.research import resolution
    from maq_api.services import research_datasets

    rob = content.get("robustness") or {}
    # lifecycle integrity: a dataset the chain already ran robustness on (the resumption's own and the one it
    # substituted) is never offered again as a resumption
    taken = {content["development"]["dataset"], rob.get("dataset"), (rob.get("substitution") or {}).get("from")}
    specs = {v: spec for v in versions if (spec := _spec_of(session, v)) is not None}
    if not versions or len(specs) != len(versions):
        return []
    out = []
    for doc in cv.documents(session, research_datasets.KIND):
        manifest = cv.get_version(session, research_datasets.KIND, doc["key"], doc["latest_version"]).content
        sha = manifest.get("sha256")
        rng = dataset_range(session, str(sha)) if sha not in taken else None
        if rng is None:
            continue
        # H1-D1 G3: the same whole-dataset rule as creation, so the picker never offers what create would refuse
        if _span_problem("robustness", str(sha), rng, manifest):
            continue
        if spans.DEVELOPMENT_ONLY & set(spans.classify(rng[0], rng[1] + timedelta(minutes=1))["spans"]):  # OD-DATA-4
            continue
        kind = str(manifest.get("source_kind") or "mt5_export")
        ok = True
        for spec in specs.values():
            try:
                resolution.resolve(kind, manifest.get("timeframe"), str(spec.get("timeframe")))
            except resolution.ResolutionError:
                ok = False
                break
            win = window(*rng, spec, int(content.get("planner") or 1))
            if _compatibility(manifest, spec) is not None or win is None \
                    or spans.classify(*win)["span_class"] != "D":  # fmt: skip
                ok = False
                break
        if ok:
            out.append({"key": doc["key"], "sha256": sha, "source": manifest.get("source"), "source_kind": kind,
                        "timeframe": manifest.get("timeframe"), "server": (manifest.get("broker") or {}).get("server"),
                        "first_utc": rng[0].isoformat(), "last_utc": rng[1].isoformat()})  # fmt: skip
    return out


def robustness_body(session: Session, key: str, index: Mapping[str, Any], dataset: str,
                    gap_policy: str | None = None) -> dict[str, Any]:  # fmt: skip
    """H9: a linked campaign that runs ONLY the missing robustness stage of finished campaign ``key``'s development
    candidates on a substituted, compatible dataset. The candidates are the same immutable versions; their
    development jobs are identical (evidence reused, never re-run); no generation, no AI budget; the parent's
    experiment (development evidence counted once, the robustness evidence as its correlated trial, OD-39). The
    substitution (from / to / reason / dataset provenance) is recorded in ``robustness.substitution``; the gates and
    the qualification workflow are unchanged.

    WA-1 design R: ``gap_policy`` = the operator's explicit methodology change of a legacy parent (recorded in
    ``methodology_change``): the development stage of the same versions is then RE-RUN under the new policy (new job
    specs; the earlier evidence stays untouched) and the development screen is decided again before robustness."""
    _, parent = latest(session, key)
    if parent["status"] not in ("completed", "stopped_limit"):
        raise cv.VersionError(409, "not_finished", f"{key} is {parent['status']}: resume a finished campaign")
    existing = _open_robustness(session, key)
    if existing:
        raise cv.VersionError(409, "robustness_exists", f"{existing} already resumes the robustness of {key}")
    planned, _, state = _planned_state(session, parent, index)
    evals = evaluate(session, parent, planned, state)
    versions = robustness_pending(evals)
    if not versions or not parent["robustness"]["enabled"]:
        raise cv.VersionError(409, "nothing_to_resume", f"{key} has no development candidate without robustness")
    choice = next((d for d in robustness_datasets(session, parent, versions) if d["sha256"] == dataset), None)
    if choice is None:
        raise cv.VersionError(422, "dataset_not_compatible", f"{str(dataset)[:12]} is not a registered, compatible "
                              "D dataset for these versions (capability, timeframe, window span)", "dataset")  # fmt: skip
    reasons = sorted({str((evals[v]["stages"]["robustness"].get("unavailable") or {}).get("capability")
                          or "technical_failure") for v in versions})  # fmt: skip
    roles = {v: ({"kind": r["kind"]} if r.get("parent") not in (None, *versions) else r)
             for v, r in (parent.get("roles") or {}).items() if v in versions}  # fmt: skip
    for v in versions:  # a generated candidate keeps its lineage as a variant of a version outside this campaign
        roles.setdefault(v, {"kind": "variant"})
    dev = parent["development"]
    per_version = 1 + len(dev["stress_scenarios"])
    evaluation, change = _methodology(parent, key, gap_policy, "development stage")
    reused = "development evidence reused, never re-run"
    if change is not None:
        reused = f"development stage re-run under gap_policy {gap_policy} (methodology change)"
    return {"name": _linked_name(session, "Robustness", key, parent), "mode": "existing", "strategies": versions,
            "roles": roles, "generation": None, "development": dev,
            "robustness": {"enabled": True, "dataset": dataset,
                           "substitution": {"of": key, "from": parent["robustness"]["dataset"], "to": dataset,
                                            "reason": reasons, "versions": versions,
                                            "dataset": {k: choice[k] for k in ("key", "source", "source_kind",
                                                                               "timeframe", "server", "first_utc",
                                                                               "last_utc")},
                                            "experiment": parent.get("experiment"),
                                            "note": "robustness resumption on a substituted dataset (operator "
                                                    f"choice); {reused}; the "
                                                    "earlier robustness dataset and its failures stay recorded"}},
            "limits": {"max_generated": 0, "max_iterations": 0, "max_ai_usd": 0.0,
                       "max_backtests": min(len(versions) * per_version * 2, HARD_LIMITS["max_backtests"]),
                       "max_duration_hours": parent["limits"]["max_duration_hours"]},
            "exploratory_paper": parent["exploratory_paper"], "seed": parent["seed"], "planner": parent.get("planner"),
            "evaluation": evaluation, "methodology_change": change,
            "allocation_policy": parent.get("allocation_policy"),  # P1-01 / P1-02: the parent's (absent stays absent)
            "note": f"Robustness resumption of {key} for {len(versions)} development candidate(s): the same immutable "
                    + ("versions, development evidence reused, only the robustness stage runs." if change is None
                       else f"versions; the development stage runs again under gap_policy {gap_policy}, then "
                            "robustness for the versions that pass.")}  # fmt: skip


def create_robustness(session: Session, actor: str, key: str, index: Mapping[str, Any],
                      dataset: str, gap_policy: str | None = None) -> dict[str, Any]:  # fmt: skip
    return create(
        session, actor, robustness_body(session, key, index, dataset, gap_policy), linked=True
    )


def _open_continuation(session: Session, key: str) -> str | None:
    """The key of an unfinished campaign (draft, running, paused) that continues ``key``, if any."""
    for row in cv.latest_rows(session, KIND):
        other = row.content
        if (other.get("continuation") or {}).get("of") == key and other["status"] in ("draft", "running", "paused"):
            return str(row.doc_key)
    return None


CONTINUATION_PARENTS_FORMAT: Final = "techi-continuation-parents/1"


def _continuable(session: Session, key: str, index: Mapping[str, Any]
                 ) -> tuple[dict[str, Any], Mapping[str, Any], list[str], dict[str, dict[str, Any]]]:  # fmt: skip
    """The finished campaign ``key``, its RECORDED evaluation (never recomputed, never changed; recomputed only for a
    campaign finished before outcomes carried their evaluations), its evaluated versions and the lineage's ancestry.
    Refuses (409) what can never be continued."""
    _, prev = latest(session, key)
    if prev["status"] not in ("completed", "stopped_limit"):
        raise cv.VersionError(409, "not_finished", f"{key} is {prev['status']}: continue a finished campaign")
    existing = _open_continuation(session, key)
    if existing:
        raise cv.VersionError(409, "continuation_exists", f"{existing} already continues {key}")
    evals = (prev.get("outcome") or {}).get("evaluations")
    if not evals:
        planned, _, state = _planned_state(session, prev, index)
        evals = evaluate(session, prev, planned, state)
    evaluated = [v for v in strategies(prev) if run_merit(evals, v) is not None]
    if not evaluated:
        raise cv.VersionError(409, "nothing_to_continue", f"{key} has no evaluated strategy version")
    return prev, evals, evaluated, ancestry(session, prev, evals)


def _continued_versions(evaluated: Sequence[str], parent: str | None, anc: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """The versions a continuation carries: the manual parent (or every evaluated version, by merit), the lineage's
    elite (v03.9.7 D2) and its Pareto front (v03.9.9 H3); their evidence is reused, never re-run."""
    chosen = [parent] if parent else list(evaluated)
    best = elite(anc)
    if best and best["version"] not in chosen:
        chosen.append(best["version"])
    for r in pareto_front(anc)[:PARETO_MAX + 1]:
        if r["version"] not in chosen and anc.get(r["version"], {}).get("evaluation"):
            chosen.append(r["version"])
    return chosen


def _draft_parent_rows(session: Session, key: str, prev: Mapping[str, Any], evals: Mapping[str, Any],
                       chosen: Sequence[str], parent: str | None) -> dict[str, dict[str, Any]]:  # fmt: skip
    """WS-A D-3: ``parent_candidates`` of the continuation draft exactly as ``create`` would record it (the chosen
    versions with their reused evaluations, no round yet, the parent's allocation policy): the ONE evolution rule
    the first improvement round applies. ``evals`` = the lineage's recorded evaluations (the continued versions'
    identical jobs give the same evidence). Read only; nothing is recorded."""
    draft = {"strategies": list(chosen), "generated": [], "iterations": [], "ai": [], "status": "draft",
             "continuation": {"of": key, "parent": parent, "selection": "manual" if parent else "merit",
                              "improved_before": sorted(v for v in _improved_sources(prev) if v in chosen)},
             **({"allocation_policy": prev["allocation_policy"]} if prev.get("allocation_policy") else {})}  # fmt: skip
    reused = {v: evals[v] for v in chosen if v in evals}
    return {r["version"]: r for r in parent_candidates(session, draft, reused)}


def _merit_outcome(rows: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    first = next((r for r in sorted(rows.values(), key=lambda r: r["rank"]) if r["selectable"]), None)
    if first is not None:
        return {"eligible": True, "code": None, "would_select": {k: first[k] for k in ("version", "kind", "reason")},
                "reason": f"the first round would improve {first['version'][:12]} ({first['kind']}: {first['reason']})"}
    kinds: dict[str, int] = {}
    for r in rows.values():
        kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
    detail = ", ".join(f"{n} {k}" for k, n in sorted(kinds.items()))
    return {"eligible": False, "code": "no_eligible_parent", "would_select": None,
            "reason": f"no evaluated version may be a parent ({detail}): the first round would stop with "
                      "no_eligible_parent (below the G5 sample, improved, an inferior variant or an elite whose "
                      "attempts are used)"}  # fmt: skip


def _refuse_unselectable(key: str, rows: Mapping[str, Mapping[str, Any]], parent: str | None) -> None:
    if parent is not None:
        row = rows.get(parent)
        if row is None or not row["selectable"]:
            kind, reason = (row["kind"], row["reason"]) if row else ("unknown", "not evaluated in the draft")
            raise cv.VersionError(422, "ineligible_parent", f"{parent[:12]} cannot start a continuation of {key}: "
                                  f"{kind}: {reason}", "parent")  # fmt: skip
        return
    merit = _merit_outcome(rows)
    if not merit["eligible"]:
        raise cv.VersionError(409, "no_eligible_parent", f"a continuation of {key} by merit: {merit['reason']}; "
                              "choose an eligible version or start a new campaign", "parent")  # fmt: skip


def _refuse_development_candidate(key: str, chosen: Sequence[str], evals: Mapping[str, Any]) -> None:
    """WS-G (D-3 completion): an AI-only continuation carries the lineage's elite and Pareto front with their reused
    evaluations; when one of them passed the development screen, ``improvement_stop`` answers ``development_candidate``
    before the first round, so the continuation could only complete without doing anything. Refused here, before any
    draft or reservation (409 ``development_candidate``). A hybrid continuation is not refused: its Python exploration
    does not depend on the improvement stop rules. The stop rule itself is unchanged."""
    passed = sorted(v for v in chosen
                    if ((evals.get(v) or {}).get("stages", {}).get("development") or {}).get("status") == "pass")  # fmt: skip
    if passed:
        raise cv.VersionError(409, "development_candidate", f"a continuation of {key} would stop before its first "
                              f"improvement round: {len(passed)} continued version(s) passed the development screen "
                              f"(e.g. {passed[0][:12]}); the qualification and robustness workflow takes over "
                              "(improvement_stop development_candidate)", "parent")  # fmt: skip


def continuation_parents(session: Session, key: str, index: Mapping[str, Any]) -> dict[str, Any]:
    """WS-A D-3 (``techi-continuation-parents/1``, GET /research/campaigns/{key}/continuation-parents): which evaluated
    version of finished campaign ``key`` may start a continuation, simulated on the draft ``continuation_body`` would
    create (the evolution policy ``parent_candidates``, lineage-wide attempt accounting unchanged), per version
    ``{version, eligible, kind, reason, ...}`` as a manual parent, and the merit outcome (no parent). ``continuable``
    false with the ``refusal`` when the campaign can never be continued. Read only."""
    base: dict[str, Any] = {"format": CONTINUATION_PARENTS_FORMAT, "key": key, "parent_sample": parent_sample(),
                            "policy": EVOLUTION["format"]}  # fmt: skip
    try:
        prev, evals, evaluated, anc = _continuable(session, key, index)
    except cv.VersionError as error:
        if error.status == 404:
            raise
        return {**base, "continuable": False, "refusal": {"code": error.code, "message": error.message},
                "versions": [], "merit": None}  # fmt: skip
    lineage_evals = {**_evals_of(anc), **evals}  # a carried elite of an earlier campaign keeps its recorded evaluation
    merit_rows = _draft_parent_rows(session, key, prev, lineage_evals, _continued_versions(evaluated, None, anc), None)
    versions = []
    for v in evaluated:
        row = _draft_parent_rows(session, key, prev, lineage_evals, _continued_versions(evaluated, v, anc), v).get(v) or {}
        m = merit_rows.get(v) or {}
        versions.append({"version": v, "eligible": bool(row.get("selectable")), "kind": row.get("kind"),
                         "reason": row.get("reason"), "trades_min": row.get("trades_min"),
                         "elite": bool(row.get("elite")), "pareto_front": bool(row.get("pareto_front")),
                         "merit_kind": m.get("kind"), "merit_selectable": bool(m.get("selectable"))})  # fmt: skip
    ai_only: dict[str, Any] | None = None  # WS-G: the AI-only refusal continuation_body applies (hybrid is not refused)
    try:
        _refuse_development_candidate(key, _continued_versions(evaluated, None, anc), lineage_evals)
    except cv.VersionError as error:
        ai_only = {"code": error.code, "message": error.message}
    return {**base, "continuable": True, "refusal": None, "versions": versions, "merit": _merit_outcome(merit_rows),
            "ai_only_refusal": ai_only}  # fmt: skip


def continuation_body(session: Session, key: str, index: Mapping[str, Any], *, model: str, max_ai_usd: float,
                      max_generated: int, max_iterations: int, max_variants_per_round: int, effort: str | None = None,
                      parent: str | None = None, retry_on_truncation: bool = False, hybrid: bool = False,
                      optimization_variants_per_parent: int | None = None,
                      max_optimization_variants: int | None = None, style: str | None = None) -> dict[str, Any]:  # fmt: skip
    """v03.9.6: a linked continuation of finished campaign ``key`` (the earlier campaign is never reopened or changed).
    ``parent`` = one evaluated version to improve first (manual), or None: every evaluated version, chosen by merit.
    The continued versions keep their evaluation (dataset, costs, window, seed, planner): their identical jobs and
    evidence are reused, never re-run, and the evidence stays in the earlier campaign's experiment (counted once).
    Generation is improvement only (no initial generation); its budget, versions and rounds are the continuation's.

    WS-A: ``style`` (optional, the dashboard's) must equal the continued campaign's style (D-4, else 422
    ``style_change_refused``); a parent the first round could never select is refused here, before anything is
    recorded or paid (D-3: 422 ``ineligible_parent`` / 409 ``no_eligible_parent``, ``continuation_parents``); a hybrid
    continuation records the continued versions' parameter spaces (D-5, ``inherited_spaces``)."""
    prev, evals, evaluated, lineage_anc = _continuable(session, key, index)
    if parent is not None and parent not in evaluated:
        raise cv.VersionError(422, "invalid_parent", f"{str(parent)[:12]} is not an evaluated version of {key}")
    prev_style = (prev.get("generation") or {}).get("style")
    if style is not None and style != prev_style:  # WS-A D-4: a continuation keeps its parent's style, never another
        raise cv.VersionError(422, "style_change_refused", f"style {style!r}: a continuation of {key} keeps its style "
                              f"({prev_style or 'none'}); start a new campaign for another style", "style")  # fmt: skip
    chosen = _continued_versions(evaluated, parent, lineage_anc)
    # WS-A D-3: refused BEFORE any draft or paid call when the first improvement round could never select a parent
    rows = _draft_parent_rows(session, key, prev, {**_evals_of(lineage_anc), **evals}, chosen, parent)
    _refuse_unselectable(key, rows, parent)
    if not hybrid:  # WS-G: the earlier stop rule of the same first round (improvement_stop: development_candidate)
        _refuse_development_candidate(key, chosen, {**_evals_of(lineage_anc), **evals})
    timeframe = (_spec_of(session, chosen[0]) or {}).get("timeframe")
    templates = [t for t in ((prev.get("generation") or {}).get("templates") or [])
                 if (ai_template(session, t) or {}).get("timeframe") == timeframe]  # fmt: skip
    if not templates:
        raise cv.VersionError(409, "no_template", f"no generator-ready template of timeframe {timeframe} in {key}")
    depths = {str(k): int(v) for k, v in ((prev.get("continuation") or {}).get("depths") or {}).items()}
    depths.update({x["version"]: x["generation"] for x in lineage(prev, evals)})
    parents = {g["version"]: g.get("parent") for g in prev.get("generated") or []}
    roles: dict[str, dict[str, Any]] = {}
    for v in chosen:
        role = dict((prev.get("roles") or {}).get(v) or {})
        if v in parents:
            role = {"kind": "variant", **({"parent": parents[v]} if parents[v] in chosen else {})}
        elif role.get("parent") not in (None, *chosen):
            role = {"kind": role.get("kind", "independent_hypothesis")}
        roles[v] = role or {"kind": "independent_hypothesis"}
    dev, rob = prev["development"], prev["robustness"]
    per_version = backtests_per_version(dev, rob)  # WS-A D-2: the one per-version plan size
    reused = sum(len(st.get("runs") or []) for v in chosen for st in (evals.get(v) or {}).get("stages", {}).values())
    gen: dict[str, Any] = {"model": model, "templates": templates}
    if effort:
        gen["effort"] = effort
    if retry_on_truncation:
        gen["retry_on_truncation"] = True
    if (prev.get("generation") or {}).get("style"):  # v03.10.2 (C): a continuation keeps its style
        gen["style"] = prev["generation"]["style"]
    if generator_of(prev) is not None:  # WS-DE: a continuation keeps its parent's generator (absent stays absent)
        gen["generator"] = generator_of(prev)
    if (prev.get("generation") or {}).get("classifier") is not None:  # and its mechanism classifier
        gen["classifier"] = prev["generation"]["classifier"]
    optimization: dict[str, int] = {}
    if hybrid:  # v03.9.9 (H6): a hybrid continuation (legacy versions without a space are improved by AI first)
        gen["hybrid"] = True
        optimization = {k: int(v) for k, v in (("optimization_variants_per_parent", optimization_variants_per_parent),
                                               ("max_optimization_variants", max_optimization_variants)) if v is not None}
    # WS-A D-5: the continued versions' recorded parameter spaces (absent = none recorded: the earlier body)
    spaces = inherited_spaces(session, key, prev, chosen) if hybrid else {}
    return {"name": _linked_name(session, "Continuation", key, prev), "mode": "existing", "strategies": chosen,
            "roles": roles, "generation": gen, "development": dev, "robustness": rob,
            "limits": {"max_generated": int(max_generated), "max_iterations": int(max_iterations),
                       "max_backtests": min(reused + int(max_generated) * per_version, HARD_LIMITS["max_backtests"]),
                       "max_duration_hours": prev["limits"]["max_duration_hours"], "max_ai_usd": float(max_ai_usd),
                       "initial_generated": 0, "max_variants_per_round": int(max_variants_per_round), **optimization},
            "exploratory_paper": prev["exploratory_paper"], "seed": prev["seed"], "planner": prev.get("planner"),
            "evaluation": prev.get("evaluation"),  # WA-1 design R: the continued evaluation (absent = legacy)
            "allocation_policy": prev.get("allocation_policy"),  # P1-01 / P1-02: the continued policy (absent = earlier)
            "note": f"Continuation of {key}: improvement only; the continued versions' evidence is reused, never re-run.",
            "continuation": {"of": key, "parent": parent, "selection": "manual" if parent else "merit",
                             "improved_before": sorted(v for v in _improved_sources(prev) if v in chosen),
                             "depths": {v: d for v, d in depths.items() if v in chosen},
                             "experiment": prev.get("experiment"),
                             "note": "in-sample research on the same development data (never independent validation); "
                                     "robustness and PAPER eligibility stay with the existing policies"},
            **({"inherited_spaces": spaces} if spaces else {})}  # fmt: skip


def create_continuation(session: Session, actor: str, key: str, index: Mapping[str, Any],
                        **choice: Any) -> dict[str, Any]:  # fmt: skip
    return create(session, actor, continuation_body(session, key, index, **choice), linked=True)


def next_call(session: Session, key: str, content: Mapping[str, Any]) -> dict[str, Any] | None:
    """v03.9.6: the estimated cost of the next AI request: its output budget (every output token, thinking included)
    and the worst case reserved for the campaign's latest call, as a guide to the input part."""
    from maq_api.db.models import FactoryCampaign, FactoryGenerationRun
    from maq_api.factory import research_models as rm

    gen = content.get("generation") or {}
    if not gen.get("model"):
        return None
    entry = rm.require_verified(str(gen["model"]))
    effort = gen.get("effort") or entry.capabilities.default_effort
    tokens = rm.output_limit(entry, effort)
    output_usd = tokens * float(entry.pricing.output_per_mtok) / 1_000_000 if entry.pricing else None
    keys = [key, str((content.get("continuation") or {}).get("of") or "")]
    last = None
    for k in keys:
        ids = [c.id for c in session.scalars(select(FactoryCampaign))
               if (c.preregistration or {}).get("parent_campaign") == k]  # fmt: skip
        if ids:
            last = session.scalars(select(FactoryGenerationRun).where(FactoryGenerationRun.campaign_id.in_(ids),
                                   FactoryGenerationRun.kind == "reserved").order_by(FactoryGenerationRun.id.desc())).first()  # fmt: skip
        if last is not None:
            break
    return {"model": gen["model"], "effort": effort, "output_tokens": tokens,
            "output_usd": round(output_usd, 4) if output_usd is not None else None,
            "last_reserved_usd": round(float(last.cost_usd), 4) if last is not None and last.cost_usd is not None else None}  # fmt: skip


# ---------------------------------------------------------------------------- generation and improvement
def generation_status() -> tuple[bool, str]:
    """AI generation and improvement run only through the factory generator (``factory.generator``, techi-generator/6)
    in child factory campaigns, and only where paid generation is released (``PAID_GENERATION_FROM_UI``, a reviewed
    code constant) and every paid-call gate holds (server ceiling, panel switch, enabled account, priced model)."""
    from maq_api.factory import research_lab

    if not research_lab.PAID_GENERATION_FROM_UI:
        return (
            False,
            "paid AI generation is not released (factory.research_lab.PAID_GENERATION_FROM_UI = False)",
        )
    return True, "the factory generator (techi-generator/6) through child factory campaigns"


def _lessons_of(session: Session, evaluations: Mapping[str, Any], version: str
                ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], int]:  # fmt: skip
    """One evaluated version's development diagnostics, its development lessons (techi-dev-lesson/1 under
    ``dev_lessons.POLICY``), the eligibility of each run and its technical-failure count. D, generator-visible only."""
    from maq_api.research import dev_lessons

    dev = (evaluations.get(version) or {}).get("stages", {}).get("development", {})
    runs = list(dev.get("runs", []))
    stress = next((r for r in runs if r.get("role") == "stress" and r.get("net") is not None), None)
    items: list[dict[str, Any]] = []
    development: list[dict[str, Any]] = []
    eligibility: list[dict[str, Any]] = []
    for run in runs:
        row = session.get(ResearchEvidence, run.get("evidence")) if run.get("evidence") else None
        if row is None or not spans.generator_visible_at(row.window_start) or not spans.generator_visible_at(
                row.window_end - timedelta(seconds=1)):  # fmt: skip
            continue
        diag = _diag(session, row)
        if diag is None:
            continue
        items.append(
            {
                "scenario": run["scenario"],
                "failure_reasons": diag["diagnostics"]["failure_reasons"],
                "lessons": lessons.tier_g(diag["lessons"])[
                    :20
                ],  # Tier-G only; Tier-X stays out (never reclassified)
            }
        )
        record = {**diag["record"], "learning_eligible": row.learning_eligible}
        found = dev_lessons.eligibility(record, int(row.trades or 0))
        eligibility.append({"evidence_id": row.evidence_id, "scenario": run["scenario"],
                            "eligible": found["eligible"], "reasons": found["reasons"]})  # fmt: skip
        median = ((row.metrics or {}).get("benchmark") or {}).get("median")
        pair = (
            {"scenario": stress["scenario"], "net": stress["net"]}
            if run.get("role") == "gating" and stress
            else None
        )
        development += dev_lessons.build(
            record,
            diag["diagnostics"],
            random_median_net=median,
            stress=pair,
            market=diag["market"],
        )
    return items, development, eligibility, len(dev.get("technical") or [])


#: v03.9.5: the order in which lessons of OTHER versions fill an improvement or history block (edge first)
LESSON_PRIORITY: Final = ("negative_execution_adjusted_gross", "market_adjusted_result", "random_entry_comparison",
                          "cost_sensitivity",
                          "negative_after_commission", "entry_diagnostics", "session_performance",
                          "stop_take_profit", "exit_diagnostics", "month_performance")  # fmt: skip
MAX_BLOCK_LESSONS: Final = 30  # the Improvement / History model limit
#: v03.9.5 token guard: the bytes of quoted lessons a block adds to a prompt (the parent's own lessons always stay)
MAX_SIBLING_LESSON_BYTES: Final = 49_152
MAX_HISTORY_BYTES: Final = 24_576


def _size(value: Any) -> int:
    return len(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def _trim(lessons: list[dict[str, Any]], max_bytes: int) -> list[dict[str, Any]]:
    """The leading lessons that fit ``max_bytes`` (the order is the relevance order)."""
    out: list[dict[str, Any]] = []
    for lesson in lessons:
        if _size([*out, lesson]) > max_bytes:
            break
        out.append(lesson)
    return out


def _round_robin(groups: Sequence[Sequence[dict[str, Any]]], limit: int, per_group: int,
                 taken: set[str], rotate: bool = False) -> list[dict[str, Any]]:  # fmt: skip
    """Up to ``limit`` lessons, at most ``per_group`` from each group, alternating between groups (so every evaluated
    version contributes), each group in ``LESSON_PRIORITY`` order (``rotate``: group i starts i kinds later, so the
    failure categories spread across versions); never a lesson id twice."""
    rank = {k: i for i, k in enumerate(LESSON_PRIORITY)}
    queues = []
    for i, g in enumerate(groups):
        q = sorted(g, key=lambda x: (rank.get(str(x.get("kind")), len(rank)), str(x.get("lesson_id"))))
        if rotate and q:
            shift = i % len(q)
            q = q[shift:] + q[:shift]
        queues.append(q)
    out: list[dict[str, Any]] = []
    used = [0] * len(queues)
    progress = True
    while progress and len(out) < limit:
        progress = False
        for i, q in enumerate(queues):
            while q and used[i] < per_group:
                lesson = q.pop(0)
                if str(lesson.get("lesson_id")) in taken:
                    continue
                taken.add(str(lesson.get("lesson_id")))
                out.append(lesson)
                used[i] += 1
                progress = True
                break
            if len(out) >= limit:
                break
    return out


def learning_context(session: Session, content: Mapping[str, Any], evaluations: Mapping[str, Any],
                     version: str, siblings: Sequence[str] = (), ancestors: Sequence[str] = (),
                     extra: Mapping[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
    """What a generator may see: development-screen lessons and diagnostics summaries (D, generator-visible spans
    only), checked by the generator firewall. Robustness (reserved D) and anything else never enters. v03.9.5: the
    lessons of the other evaluated versions of the campaign (``siblings``, best first) follow the parent's own, up to
    the block limit, each with its exact provenance."""
    from maq_api.research import dev_lessons

    items, development, eligibility, technical = _lessons_of(session, evaluations, version)
    own = dev_lessons.project(development)[:MAX_BLOCK_LESSONS]
    taken = {str(x["lesson_id"]) for x in own}
    # v03.9.7 (D4): the direct ancestors (nearest first, from every campaign of the lineage) before unrelated versions
    merged = {**(extra or {}), **evaluations}
    near = [v for v in ancestors if v != version]
    # v03.9.9 (H5): the siblings of the parent's own mechanism first (stable order otherwise)
    from maq_api.factory import candidates as cands

    def core(v: str) -> str | None:
        found = _spec_of(session, v)
        return str(cands.mechanism_signature(found, classifier_of(content))["signature"]) if found else None

    mine = core(version)
    siblings = sorted(siblings, key=lambda v: core(v) != mine) if mine else list(siblings)
    first = [dev_lessons.project(_lessons_of(session, merged, v)[1]) for v in near]
    groups = [dev_lessons.project(_lessons_of(session, evaluations, v)[1]) for v in siblings
              if v != version and v not in near]  # fmt: skip
    others = _round_robin(first, MAX_BLOCK_LESSONS - len(own), 4, taken) if first else []
    others += _round_robin(groups, MAX_BLOCK_LESSONS - len(own) - len(others), 2 if near else 4, taken) if groups else []
    others = _trim(others, MAX_SIBLING_LESSON_BYTES)
    combined = [*own, *others]
    context: dict[str, Any] = {
        "strategy_version": version,
        "spec": executable_spec(_spec_of(session, version)),
        "development": items,
        # techi-dev-lesson/1: development-only diagnostics of eligible D evidence (POLICY), allowlisted fields
        "development_lessons": combined,
        "development_policy": dev_lessons.POLICY_SHA256,
        "eligibility": eligibility,
        # technical failures produced no evidence: never a lesson, never shown to a generator (counted only)
        "technical_failures_excluded": technical,
    }
    if siblings or near:  # v03.9.5: which versions contributed (absent for a parent-only context: the earlier keys)
        context["lesson_sources"] = sorted({str(x["provenance"]["strategy_version"]) for x in combined})
    firewall.check(context, "generator")
    return context


# ---------------------------------------------------------------------------- v03.9.9 (H5) proactive context compaction
#: lesson fields that are identical across a block move into its ``shared`` part once (never dropped)
SHARED_LESSON_FIELDS: Final = ("format", "tier", "limitations")
SHARED_PROVENANCE_FIELDS: Final = ("spans", "source", "window", "authorization", "policy_sha256", "dataset_sha256")
MAX_IMPROVEMENT_LESSON_BYTES: Final = 20_480  # the compacted lessons of a normal improvement request
CONTEXT_FORMAT: Final = "techi-context-compaction/1"
#: v03.9.9 (H5): an improvement round defaults to effort high only when the AI budget left covers this multiple of
#: high's output floor (input included); otherwise the model's default effort (an explicit operator effort always wins)
HIGH_EFFORT_HEADROOM: Final = 1.5
MAX_HISTORY_LESSON_BYTES: Final = 16_384  # the compacted lessons of an initial generation's history block


def compact_lessons(lessons: Sequence[Mapping[str, Any]], max_bytes: int | None = None
                    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:  # fmt: skip
    """v03.9.9 (H5): the same lessons without repeated metadata: a field (or provenance field) identical in every
    lesson moves into ``shared`` once, an empty hypothesis is omitted. Every lesson keeps its id, kind, metrics,
    observation, sample, span class, visibility and its own provenance (strategy version, evidence, diagnostics).
    ``max_bytes``: the leading lessons (relevance order: the parent's own first) that fit. Lossless otherwise."""
    items = [dict(x) for x in lessons]
    shared: dict[str, Any] = {}
    if len(items) >= 2:
        for f in SHARED_LESSON_FIELDS:
            if all(f in x for x in items) and all(x[f] == items[0][f] for x in items):
                shared[f] = items[0][f]
        prov = [x.get("provenance") if isinstance(x.get("provenance"), Mapping) else None for x in items]
        if all(prov):
            common = {f: prov[0][f] for f in SHARED_PROVENANCE_FIELDS  # type: ignore[index]
                      if all(f in q and q[f] == prov[0][f] for q in prov)}  # type: ignore[index, operator]
            if common:
                shared["provenance"] = common
    out = []
    for x in items:
        y = {k: v for k, v in x.items() if k not in shared and not (k == "hypothesis" and v is None)}
        if "provenance" in shared and isinstance(x.get("provenance"), Mapping):
            y["provenance"] = {k: v for k, v in x["provenance"].items() if k not in shared["provenance"]}
        out.append(y)
    if max_bytes is not None:
        out = _trim(out, max_bytes) or out[:1]
    return out, shared


def expand_lessons(lessons: Sequence[Mapping[str, Any]], shared: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The inverse of ``compact_lessons`` (for readers that need a whole lesson)."""
    shared = shared or {}
    out = []
    for x in lessons:
        y = {**{k: v for k, v in shared.items() if k != "provenance"}, **x}
        if "provenance" in shared:
            y["provenance"] = {**shared["provenance"], **(x.get("provenance") or {})}
        y.setdefault("hypothesis", None)
        out.append(y)
    return out


#: v03.9.5 merit-based improvement selection; v03.9.7 (D3): no novelty advantage in the merit order (mechanism
#: novelty is a classification of the evolution policy, ``EVOLUTION``, never a ranking bonus)
IMPROVEMENT_SELECTION: Final = {
    "format": "techi-improvement-selection/2",
    "eligible": "development screen pass or fail, every development run succeeded with evidence (technical failures "
                "are never improved) and every development run has the development stage's G5 sample",
    "order": ["stress-run net above the matched random median, as a share of the random p95 - median spread",
              "stress-run net", "stress-run max drawdown (lower first)", "version id (ascending, the tie-break)"],
}  # fmt: skip


def run_merit(evaluations: Mapping[str, Any], version: str | None) -> dict[str, Any] | None:
    """One version's development-screen merit from its recorded runs (None: not evaluated, or a technical failure):
    stress-run net, its excess over the matched random median (share of the p95 - median spread), base net, max
    drawdown and the smallest run's trade count. The same metrics the improvement selection reads."""
    if version is None:
        return None
    dev = (evaluations.get(version) or {}).get("stages", {}).get("development") or {}
    runs = list(dev.get("runs") or [])
    if dev.get("status") not in ("pass", "fail") or not runs or any(
            r.get("job_state") != "succeeded" or not r.get("evidence") for r in runs):  # fmt: skip
        return None
    ref = next((r for r in runs if r.get("role") == "stress"), runs[0])
    base = next((r for r in runs if r.get("role") == "gating"), runs[0])
    net, median, p95 = ref.get("net"), ref.get("benchmark_median"), ref.get("benchmark_p95")
    excess = None
    if net is not None and median is not None:
        spread = float(p95) - float(median) if p95 is not None and float(p95) > float(median) else None
        excess = round((float(net) - float(median)) / spread if spread else float(net) - float(median), 6)
    return {"status": dev["status"], "stress_net": net, "base_net": base.get("net"), "random_median_excess": excess,
            "max_drawdown": ref.get("max_drawdown"), "trades_min": min(int(r.get("trades") or 0) for r in runs),
            # v03.9.9 (H3): the Pareto objectives need the stress run's expectancy R and both evidence roles
            "stress_expectancy_r": ref.get("expectancy_r") if ref.get("role") == "stress" else None,
            "base_and_stress": {"gating", "stress"} <= {str(r.get("role")) for r in runs}}  # fmt: skip


def _merit_key(m: Mapping[str, Any] | None, version: str) -> tuple[Any, ...]:
    """The merit order of ``IMPROVEMENT_SELECTION`` (best first)."""
    m = m or {}
    return (-(m["random_median_excess"] if m.get("random_median_excess") is not None else -1e18),
            -(float(m["stress_net"]) if m.get("stress_net") is not None else -1e18),
            float(m["max_drawdown"]) if m.get("max_drawdown") is not None else 1e18, version)  # fmt: skip


def improvement_order(session: Session, content: Mapping[str, Any], evaluations: Mapping[str, Any]
                      ) -> list[dict[str, Any]]:  # fmt: skip
    """The campaign's evaluated versions by merit, best first (``IMPROVEMENT_SELECTION``), each with its parent
    eligibility (the development stage's G5 sample, D1). Reads the recorded evaluation runs only; never a gate change.
    Which of them may become a parent is the evolution policy (``parent_candidates``)."""
    from maq_api.factory import candidates as cands

    sample = parent_sample()
    rows = []
    for version in sorted(evaluations):
        m = run_merit(evaluations, version)
        if m is None:
            continue
        spec = _spec_of(session, version)
        rows.append({"version": version, "sufficient": _parent_eligible(m),
                     "mechanism": str(cands.mechanism_signature(spec, classifier_of(content))["signature"])
                     if spec else None,
                     "trades_min": m["trades_min"], "parent_sample": sample,
                     "random_median_excess": m["random_median_excess"], "stress_net": m["stress_net"],
                     "max_drawdown": m["max_drawdown"]})  # fmt: skip
    rows.sort(key=lambda r: (not r["sufficient"], *_merit_key(r, r["version"])))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows


def _dominates(child: Mapping[str, Any] | None, parent: Mapping[str, Any] | None) -> bool | None:
    """``child`` beats ``parent`` on BOTH the stress-run net and the random-median excess (None: not comparable)."""
    if not child or not parent or None in (child.get("stress_net"), parent.get("stress_net")):
        return None
    pe = parent["random_median_excess"] if parent.get("random_median_excess") is not None else -1e18
    ce = child["random_median_excess"] if child.get("random_median_excess") is not None else -1e18
    return bool(float(child["stress_net"]) > float(parent["stress_net"]) and ce > pe)


def lineage(content: Mapping[str, Any], evaluations: Mapping[str, Any],
            session: Session | None = None) -> list[dict[str, Any]]:  # fmt: skip
    """v03.9.6: every generated version with its generation (parent generation + 1; a continuation starts from its
    parent campaign's depths), its parent, mechanism and the parent-versus-child comparison of their development
    screens. ``improved``: the child beats its parent on BOTH the stress-run net and the random-median excess (None
    until both are evaluated). Read-only; never a qualification."""
    depths: dict[str, int] = {str(k): int(v) for k, v in ((content.get("continuation") or {}).get("depths") or {}).items()}
    out = []
    for g in content.get("generated") or []:
        parent = g.get("parent")
        generation = depths.get(str(parent), 0) + 1 if parent else 0
        depths[str(g["version"])] = generation
        pm, cm = run_merit(evaluations, parent), run_merit(evaluations, g["version"])
        row = {"version": g["version"], "parent": parent, "generation": generation,
               "mechanism": (g.get("mechanism") or {}).get("key"), "lineage": g.get("lineage"),
               "execution": g.get("execution"), "parent_merit": pm, "child_merit": cm, "improved": _dominates(cm, pm)}  # fmt: skip
        if g.get("style"):  # v03.10.2 (C): absent for every earlier campaign
            row["style"] = g["style"]
        if session is not None:  # v03.9.7 (D3): read from the rules (recorded labels before v03.9.7 are not rewritten)
            row.update(_variation(session, str(g["version"]), str(parent) if parent else None, classifier_of(content)))
        out.append(row)
    return out


def _variation(session: Session, version: str, parent: str | None, classifier: int = 1) -> dict[str, Any]:
    """v03.9.7 (D3): the version's mechanism (entry trigger + exit) and how it differs from its parent: a new mechanism,
    a filter variant (only contextual filters or sides changed) or a parameter variant (the same rules, other values)."""
    from maq_api.factory import candidates as cands

    spec = _spec_of(session, version)
    if spec is None:
        return {}
    mine = cands.mechanism_signature(spec, classifier)
    out: dict[str, Any] = {"mechanism": mine["key"], "context": mine["context"], "sides": mine["sides"]}
    pspec = _spec_of(session, parent) if parent else None
    if pspec is None:
        out["variation"] = "root"
        return out
    theirs = cands.mechanism_signature(pspec, classifier)
    out["variation"] = ("new_mechanism" if mine["signature"] != theirs["signature"] else
                        "filter_variant" if mine["variant_signature"] != theirs["variant_signature"] else
                        "parameter_variant")  # fmt: skip
    return out


# ---------------------------------------------------------------------------- v03.9.7 research evolution (D1-D4)
PARENT_STAGE: Final = "development_candidate"  # D1: the stage whose G5 sample requirement an evolutionary parent meets
ELITE_RETRIES: Final = 1  # D2: bounded extra attempts from the elite once its descendants failed to improve it
SELECTABLE: Final = ("manual", "elite", "pareto", "improved_child", "elite_retry", "root", "exploration")
PARETO_MAX: Final = 3  # v03.9.9 (H3): Pareto research candidates per lineage, one successful attempt each
#: v03.9.9 (H3): the Pareto objectives (field, direction): higher stress net, normalized random-median excess and stress
#: expectancy R, lower stress max drawdown. Research-parent eligibility only, never a qualification.
PARETO_OBJECTIVES: Final = (("stress_net", 1), ("random_median_excess", 1), ("stress_expectancy_r", 1),
                            ("max_drawdown", -1))  # fmt: skip
EVOLUTION: Final = {
    "format": "techi-evolution/2",
    "pareto": f"v03.9.9 (H3): the lineage's non-dominated, parent-eligible versions with complete base and combined-stress "
              f"evidence and finite objectives {[f for f, _ in PARETO_OBJECTIVES]} (stress net, normalized random-median "
              f"excess, stress expectancy R: higher; stress max drawdown: lower). Ranked by stress net, excess, "
              f"expectancy R (descending), drawdown (ascending), version id; the first {PARETO_MAX} that no other class "
              f"makes selectable (never the elite) are the Pareto candidates, one successful improvement attempt each "
              f"and at most {PARETO_MAX} successful Pareto rounds per lineage. A Pareto round goes before improved "
              f"children unless the previous successful round was a Pareto round (the statistical elite cannot starve "
              f"it). Research-parent eligibility only: G1-G5, benchmark v1 and PAPER / DEMO are unaffected",
    "parent_eligibility": "every development run succeeded with evidence AND has at least the development stage's G5 "
                          "sample (qualification.min_trades); learning eligibility (the development-lesson policy) is "
                          "separate and unchanged",
    "elite": "the best parent-eligible version of the lineage (this campaign and every campaign it continues): the "
             "best root by merit, replaced only by a version that beats it on BOTH stress net and random-median excess; "
             "never by an inferior child",
    "order": ["the operator's starting parent (once)", "the elite (first attempt)",
              "a Pareto candidate (before improved children unless the previous successful round was a Pareto round)",
              "an improved child (beats its parent), by merit",
              f"the elite again ({ELITE_RETRIES} bounded extra attempt) once its descendants failed to improve it",
              "a root version, by merit", "exploration: a child with a new mechanism (entry trigger + exit), by merit"],
    "never": "a parameter or filter variant that did not beat its parent; a version below the G5 sample",
    "merit": IMPROVEMENT_SELECTION["order"],
    "stopping": "every STOP_RULES rule, budget and version limit is unchanged; selecting the elite again never resets "
                "the stagnation count (it reads the rounds, not the parents)",
}  # fmt: skip


def parent_sample() -> int:
    """D1: the minimum trades of every development run of an evolutionary parent (the development stage's G5)."""
    return int(qualification.min_trades(PARENT_STAGE) or 0)


def _parent_eligible(m: Mapping[str, Any] | None) -> bool:
    return m is not None and int(m.get("trades_min") or 0) >= parent_sample()


def _chain(session: Session, content: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """This campaign's document followed by every campaign it continues, newest first (recorded documents, read only)."""
    out: list[Mapping[str, Any]] = [content]
    seen: set[str] = set()
    key = (content.get("continuation") or {}).get("of")
    while key and str(key) not in seen and len(out) <= 32:
        seen.add(str(key))
        try:
            _, prev = latest(session, str(key))
        except cv.VersionError:
            break
        out.append(prev)
        key = (prev.get("continuation") or {}).get("of")
    return out


def ancestry(session: Session, content: Mapping[str, Any], evaluations: Mapping[str, Any]
             ) -> dict[str, dict[str, Any]]:  # fmt: skip
    """D4: every version of the lineage (this campaign and every campaign it continues, oldest first) with its parent,
    hypothesis, creation order and development evaluation (this campaign's own first, else the most recent recorded
    one). Learning context only: an ancestor is never a parent by being listed here."""
    chain = _chain(session, content)
    out: dict[str, dict[str, Any]] = {}
    for doc in reversed(chain):
        for v in doc.get("strategies") or []:
            out.setdefault(str(v), {"parent": None, "hypothesis": None})
        for g in doc.get("generated") or []:
            out.setdefault(str(g["version"]), {"parent": g.get("parent"), "hypothesis": g.get("hypothesis")})
    for i, (v, info) in enumerate(out.items()):
        info["order"] = i
        found = evaluations.get(v)
        for doc in chain[1:]:
            if found:
                break
            found = ((doc.get("outcome") or {}).get("evaluations") or {}).get(v)
        info["evaluation"] = found
    return out


def _ancestors(anc: Mapping[str, Mapping[str, Any]], version: str) -> list[str]:
    """The direct ancestors of ``version`` (nearest first)."""
    out: list[str] = []
    v = anc.get(version, {}).get("parent")
    while v and v in anc and v not in out and v != version:
        out.append(str(v))
        v = anc[v].get("parent")
    return out


def _evals_of(anc: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    return {v: i["evaluation"] for v, i in anc.items() if i.get("evaluation")}


def elite(anc: Mapping[str, Mapping[str, Any]]) -> dict[str, Any] | None:
    """D2: the best parent-eligible version of the lineage (``EVOLUTION["elite"]``), with every replacement."""
    evals = _evals_of(anc)
    merit = {v: run_merit(evals, v) for v in evals}
    ok = {v for v, m in merit.items() if _parent_eligible(m)}
    roots = [v for v in anc if v in ok and anc[v].get("parent") not in anc]
    current = min(roots, key=lambda v: _merit_key(merit[v], v)) if roots else None
    replaced: list[dict[str, str]] = []
    for v in sorted(anc, key=lambda x: anc[x]["order"]):
        if v not in ok or v == current or anc[v].get("parent") not in anc:
            continue
        if current is None or _dominates(merit[v], merit[current]):
            if current is not None:
                replaced.append({"from": current, "to": v})
            current = v
    return None if current is None else {"version": current, "merit": merit[current], "replaced": replaced}


def _pareto_vector(m: Mapping[str, Any] | None) -> tuple[float, ...] | None:
    """The oriented Pareto objectives of a merit (higher is better for every component), or None when one is missing
    or not finite (such a version never enters the front: fail closed)."""
    if not m or not m.get("base_and_stress") or not _parent_eligible(m):
        return None
    out = []
    for field_name, sign in PARETO_OBJECTIVES:
        value = m.get(field_name)
        try:
            number = float(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
        if not math.isfinite(number):
            return None
        out.append(sign * number)
    return tuple(out)


def _dominates_all(a: Sequence[float], b: Sequence[float]) -> bool:
    return all(x >= y for x, y in zip(a, b, strict=True)) and any(x > y for x, y in zip(a, b, strict=True))


def pareto_front(anc: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """v03.9.9 (H3): the lineage's non-dominated parent-eligible versions (``EVOLUTION["pareto"]``), ranked
    deterministically, each with its objectives. Dominated, ineligible, incomplete and non-finite versions are absent."""
    evals = _evals_of(anc)
    vectors = {v: vec for v in evals if (vec := _pareto_vector(run_merit(evals, v))) is not None}
    front = [v for v, vec in vectors.items() if not any(_dominates_all(o, vec) for w, o in vectors.items() if w != v)]
    rows: list[dict[str, Any]] = []
    for v in front:
        m = run_merit(evals, v) or {}
        rows.append({"version": v, **{f: m.get(f) for f, _ in PARETO_OBJECTIVES}, "trades_min": m.get("trades_min")})
    rows.sort(key=lambda r: (-float(r["stress_net"]), -float(r["random_median_excess"]),
                             -float(r["stress_expectancy_r"]), float(r["max_drawdown"]), r["version"]))  # fmt: skip
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows


def _pareto_rounds(session: Session, content: Mapping[str, Any]) -> tuple[int, str | None]:
    """Successful Pareto rounds of the lineage and the class of its latest successful round (restart safe: read from
    the recorded iterations; a technical attempt never counts)."""
    used, last = 0, None
    for doc in reversed(_chain(session, content)):  # oldest first, so ``last`` is the latest
        for it in doc.get("iterations") or []:
            if it.get("source") and round_status(doc, it) in ("round", "open"):
                kind = (it.get("selection") or {}).get("kind")
                used += int(kind == "pareto")
                last = kind
    return used, last


def parent_candidates(session: Session, content: Mapping[str, Any], evaluations: Mapping[str, Any],
                      anc: Mapping[str, Mapping[str, Any]] | None = None) -> list[dict[str, Any]]:  # fmt: skip
    """D1-D3: every evaluated version of THIS campaign with its evolution class (``EVOLUTION``), the reason, and
    whether it may be the next parent; selectable ones first in ``SELECTABLE`` order, then by merit. Deterministic;
    reads the recorded documents and evaluations only."""
    from maq_api.factory import candidates as cands

    anc = anc if anc is not None else ancestry(session, content, evaluations)
    everything = _evals_of(anc)
    best = elite(anc)
    elite_v = best["version"] if best else None
    sample = parent_sample()
    done = _improved_sources(content)
    attempts: dict[str, int] = {}
    technical: dict[str, int] = {}
    for doc in _chain(session, content):
        for it in doc.get("iterations") or []:
            if it.get("source"):  # v03.9.8: a technical attempt never uses the elite's improvement allowance
                into = technical if round_status(doc, it) == "technical" else attempts
                into[str(it["source"])] = into.get(str(it["source"]), 0) + 1
    manual = (content.get("continuation") or {}).get("parent")

    def core(v: str | None) -> str | None:
        spec = _spec_of(session, v) if v else None
        return str(cands.mechanism_signature(spec, classifier_of(content))["signature"]) if spec else None

    def descendants(v: str) -> list[str]:
        return [x for x in anc if v in _ancestors(anc, x)]

    rows = []
    for v in sorted(evaluations):
        m = run_merit(evaluations, v)
        if m is None:
            continue
        parent = anc.get(v, {}).get("parent")
        pm = run_merit(everything, parent) if parent else None
        if not _parent_eligible(m):
            kind, reason = "ineligible", (f"{m['trades_min']} trades in a development run: below the development "
                                          f"stage's G5 sample of {sample}; never a parent (learning only)")  # fmt: skip
        elif v == manual and v not in done:
            kind, reason = "manual", "the operator's starting parent"
        elif v == elite_v and v not in done:
            kind, reason = "elite", "the best parent-eligible version of the lineage"
        elif v == elite_v:
            family = descendants(v)
            failed = bool(family) and all(run_merit(everything, x) is not None for x in family) and not any(
                _parent_eligible(run_merit(everything, x)) and _dominates(run_merit(everything, x), m)
                for x in family)  # fmt: skip
            if failed and attempts.get(v, 0) <= ELITE_RETRIES:
                kind, reason = "elite_retry", (f"the elite again: none of its {len(family)} descendants improved it "
                                               f"(attempt {attempts.get(v, 0) + 1} of {ELITE_RETRIES + 1})")  # fmt: skip
            else:
                kind, reason = "elite_exhausted", ("the elite keeps its place; its bounded attempts are used"
                                                   if failed else "the elite: its descendants are still evaluated")  # fmt: skip
        elif v in done:
            kind, reason = "improved_already", "already improved in this lineage"
        elif parent not in anc:
            kind, reason = "root", "a root version of the lineage"
        elif _dominates(m, pm):
            kind, reason = "improved_child", "beats its parent on stress net and random-median excess"
        elif core(v) != core(str(parent)):
            kind, reason = "exploration", "a new mechanism (entry trigger or exit style) on its own branch"
        else:
            kind, reason = "inferior_variant", ("a filter or parameter variant that did not beat its parent: never "
                                                "displaces the elite, never a parent")  # fmt: skip
        rows.append({"version": v, "parent": parent, "kind": kind, "reason": reason, "selectable": kind in SELECTABLE,
                     "elite": v == elite_v, "attempts": attempts.get(v, 0), "technical_attempts": technical.get(v, 0),
                     "trades_min": m["trades_min"],
                     "random_median_excess": m["random_median_excess"], "stress_net": m["stress_net"],
                     "max_drawdown": m["max_drawdown"]})  # fmt: skip
    # v03.9.9 (H3): Pareto research candidates (EVOLUTION["pareto"]): only versions no other class makes selectable
    front = pareto_front(anc)
    rank_of = {r["version"]: r["rank"] for r in front}
    pareto_used, last_kind = _pareto_rounds(session, content)
    designated = 0
    for r in rows:
        r["pareto_front"], r["pareto_rank"] = r["version"] in rank_of, rank_of.get(r["version"])
    for r in sorted((r for r in rows if r["pareto_front"] and not r["elite"]), key=lambda r: r["pareto_rank"]):
        if r["kind"] not in ("inferior_variant", "improved_already") or designated >= PARETO_MAX:
            continue
        designated += 1
        if r["attempts"] == 0 and r["kind"] == "inferior_variant" and pareto_used < PARETO_MAX:
            r["kind"], r["selectable"] = "pareto", True
            r["reason"] = (f"Pareto research candidate (front rank {r['pareto_rank']}): no lineage version is better on "
                           "stress net, normalized random-median excess, stress expectancy R and drawdown together; "
                           "research-parent eligibility only, never a qualification")  # fmt: skip
        elif r["kind"] == "inferior_variant":
            r["kind"] = "pareto_exhausted"
            r["reason"] = (f"Pareto front rank {r['pareto_rank']}: the lineage's {PARETO_MAX} successful Pareto rounds "
                           "are used")  # fmt: skip
    pareto_turn = last_kind != "pareto"  # the elite and improved children cannot starve a Pareto candidate
    sequence = ["manual", "elite", *(["pareto"] if pareto_turn else []), "improved_child",
                *([] if pareto_turn else ["pareto"]), "elite_retry", "root", "exploration"]  # fmt: skip
    order = {k: i for i, k in enumerate(sequence)}
    if allocation_policy(content):  # P1-01 (ALLOCATION["ai_parent_order"]): promise first inside each class
        for r in rows:
            found = promise(everything, r["version"])
            r["promise"] = {"promising": found["promising"], "reason": found["reason"]}
        rows.sort(key=lambda r: (order.get(r["kind"], len(order)), not r["promise"]["promising"],
                                 *_merit_key(r, r["version"])))  # fmt: skip
    else:
        rows.sort(key=lambda r: (order.get(r["kind"], len(order)), *_merit_key(r, r["version"])))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows


# --- D4: persistent research memory (generator-facing, firewall-checked, permitted D fields only)
MAX_MEMORY_LINEAGE: Final = 8
MAX_MEMORY_ATTEMPTS: Final = 10
MAX_MEMORY_MECHANISMS: Final = 12
MAX_MEMORY_BYTES: Final = 16_384
MEMORY_FORMAT: Final = "techi-research-memory/1"
MEMORY_RULES: Final = (
    "net_above_random_median is a development observation on the data the versions were evaluated on: a positive "
    "value is not financial qualification",
    "a positive net is no reason to keep a rule, a side or a session: in a rising or falling market the market's own "
    "move can explain it; read the lessons market_adjusted_result and random_entry_comparison instead",
    "a lesson's sample.sufficient means enough trades for a development diagnostic only; parent_sample_sufficient "
    "false means a version traded too little to be continued as a parent",
    "trade_frequency.declining: successive versions trade less; a filter that removes trades without raising net above "
    "the random median is not an improvement",
    "never repeat the changes of an unsuccessful attempt or an identical rule set; address a listed failure explicitly",
    "a new mechanism is a new entry trigger or exit style; adding or retuning a session, trend or volatility filter is a "
    "filter variant of the same mechanism",
)  # fmt: skip


def _cond_text(c: Mapping[str, Any]) -> str:
    right = c.get("right")
    if c.get("op") == "between":
        return f"{c.get('left')} between {c.get('low')} and {c.get('high')}"
    if isinstance(right, Mapping):
        right = f"{right.get('factor')} x {right.get('of')}"
    return f"{c.get('left')} {c.get('op')} {right}"


def spec_changes(parent: Mapping[str, Any] | None, child: Mapping[str, Any] | None) -> dict[str, Any]:
    """D4: the permitted executable changes from ``parent`` to ``child`` (entry conditions per side, sides, exits,
    filters, risk); empty for a root."""
    if not parent or not child:
        return {}
    out: dict[str, Any] = {}
    pe = {e.get("side"): {_cond_text(c) for c in e.get("all") or []} for e in parent.get("entries") or []}
    ce = {e.get("side"): {_cond_text(c) for c in e.get("all") or []} for e in child.get("entries") or []}
    for side in sorted(set(pe) | set(ce), key=str):
        if side not in ce:
            out.setdefault("sides_removed", []).append(side)
        elif side not in pe:
            out.setdefault("sides_added", []).append(side)
        else:
            if ce[side] - pe[side]:
                out.setdefault("conditions_added", {})[side] = sorted(ce[side] - pe[side])
            if pe[side] - ce[side]:
                out.setdefault("conditions_removed", {})[side] = sorted(pe[side] - ce[side])
    for block in ("exits", "filters", "risk"):
        a, b = parent.get(block) or {}, child.get(block) or {}
        diff = {k: [a.get(k), b.get(k)] for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)}
        if diff:
            out[f"{block}_changed"] = diff
    return out


def _facts(session: Session, evaluation: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """D4: one version's permitted development facts: trades, base / stress net, the stress run's random median net and
    the net above it (no percentile, no gate). Generator-visible D evidence only (fail closed)."""
    runs = ((evaluation or {}).get("stages", {}).get("development") or {}).get("runs") or []
    base = next((r for r in runs if r.get("role") == "gating"), None)
    stress = next((r for r in runs if r.get("role") == "stress"), None)
    if base is None or base.get("net") is None or any(r.get("job_state") != "succeeded" for r in runs):
        return None
    for r in runs:
        row = session.get(ResearchEvidence, r.get("evidence")) if r.get("evidence") else None
        if row is None or not spans.generator_visible_at(row.window_start) or not spans.generator_visible_at(
                row.window_end - timedelta(seconds=1)):  # fmt: skip
            return None
    ref = stress if stress is not None and stress.get("net") is not None else base
    median = ref.get("benchmark_median")
    return {"trades": {"base": base.get("trades"), "stress": (stress or {}).get("trades")},
            "net": {"base": round(float(base["net"]), 2),
                    "stress": round(float(stress["net"]), 2) if stress and stress.get("net") is not None else None},
            "random_median_net": round(float(median), 2) if median is not None else None,
            "net_above_random_median": round(float(ref["net"]) - float(median), 2) if median is not None else None,
            "trades_min": min(int(r.get("trades") or 0) for r in runs)}  # fmt: skip


def _beat(child: Mapping[str, Any] | None, parent: Mapping[str, Any] | None) -> str | None:
    """D4 (generator-facing, no percentile): the child beats its parent on stress net AND net above the random median."""
    if not child or not parent:
        return None
    cs, ps = (child.get("net") or {}).get("stress"), (parent.get("net") or {}).get("stress")
    ce, pe = child.get("net_above_random_median"), parent.get("net_above_random_median")
    if cs is None or ps is None or ce is None or pe is None:
        return None
    return "beat_parent" if float(cs) > float(ps) and float(ce) > float(pe) else "did_not_beat_parent"


def research_memory(session: Session, content: Mapping[str, Any], evaluations: Mapping[str, Any], version: str,
                    anc: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:  # fmt: skip
    """D4: the compact, deduplicated memory of an improvement round (``techi-research-memory/1``): the direct lineage
    of ``version`` with the permitted changes and facts of every step and their hypotheses' outcomes, the trade
    frequency, unsuccessful attempts (this lineage first) and the mechanisms tested. Permitted D fields only; bounded
    (``MAX_MEMORY_BYTES``); firewall-checked (raises ``FirewallRefused``)."""
    from maq_api.factory import candidates as cands
    from maq_api.services import research_hypotheses as hyp

    anc = anc if anc is not None else ancestry(session, content, evaluations)
    specs: dict[str, dict[str, Any] | None] = {}

    def spec(v: str | None) -> dict[str, Any] | None:
        if v is None:
            return None
        if v not in specs:
            specs[v] = _spec_of(session, v)
        return specs[v]

    hyps: dict[str, Any] | None = None

    def hypothesis(key: str | None) -> dict[str, Any] | None:
        nonlocal hyps
        if not key:
            return None
        if hyps is None:
            hyps = {str(h["key"]): h.get("content") or {} for h in hyp.listing(session)}
        h = hyps.get(str(key)) or {}
        return {"key": str(key), "title": str(h.get("title") or "")[:200], "mechanism": str(h.get("mechanism") or "")[:300]}

    facts = {v: _facts(session, i.get("evaluation")) for v, i in anc.items()}
    sample = parent_sample()
    chain = [*reversed(_ancestors(anc, version)), version][-MAX_MEMORY_LINEAGE:]
    steps = []
    for v in chain:
        found = anc.get(v, {}).get("parent")
        parent = str(found) if found in anc else None
        f = facts.get(v) or {}
        own, other = spec(v), spec(parent)
        mine = cands.mechanism_signature(own, classifier_of(content)) if own else None
        theirs = cands.mechanism_signature(other, classifier_of(content)) if other else None
        relation = "root" if theirs is None or mine is None else (
            "new_mechanism" if mine["signature"] != theirs["signature"] else
            "filter_variant" if mine["variant_signature"] != theirs["variant_signature"] else "parameter_variant")  # fmt: skip
        steps.append({"version": v, "parent": parent, "relation": relation, "mechanism": (mine or {}).get("key"),
                      "changes_from_parent": spec_changes(spec(parent), spec(v)),
                      **{k: f.get(k) for k in ("trades", "net", "random_median_net", "net_above_random_median")},
                      "parent_sample_sufficient": bool(f) and int(f.get("trades_min") or 0) >= sample,
                      "hypothesis": hypothesis(anc.get(v, {}).get("hypothesis")),
                      "outcome": _beat(f or None, facts.get(parent) if parent else None)})  # fmt: skip
    series = [int((facts.get(v) or {}).get("trades_min") or 0) for v in chain if facts.get(v)]
    lineage_set = set(chain)
    attempts = []
    for v, info in anc.items():
        parent = str(info.get("parent") or "")
        if v in lineage_set or parent not in anc or _beat(facts.get(v), facts.get(parent)) != "did_not_beat_parent":
            continue
        f = facts.get(v) or {}
        pf = facts.get(parent) or {}
        attempts.append((0 if parent in lineage_set else 1, -info["order"], {
            "version": v, "parent": parent, "changes_from_parent": spec_changes(spec(parent), spec(v)),
            "hypothesis": hypothesis(info.get("hypothesis")), "trades": f.get("trades"),
            "stress_net_change": round(float(f["net"]["stress"]) - float(pf["net"]["stress"]), 2),
            "net_above_random_median_change": round(float(f["net_above_random_median"])
                                                    - float(pf["net_above_random_median"]), 2)}))  # fmt: skip
    attempts.sort(key=lambda x: (x[0], x[1]))
    mechanisms: dict[str, dict[str, Any]] = {}
    for v, info in anc.items():
        s = spec(v)
        if not s:
            continue
        m = cands.mechanism_signature(s, classifier_of(content))
        agg = mechanisms.setdefault(m["signature"], {"mechanism": m["key"], "versions": 0, "variants": set(),
                                                     "beat_parent": 0, "best_net_above_random_median": None})  # fmt: skip
        agg["versions"] += 1
        agg["variants"].add(m["variant_signature"])
        fv = facts.get(v)
        if _beat(fv, facts.get(str(info.get("parent") or ""))) == "beat_parent":
            agg["beat_parent"] += 1
        if fv and fv.get("net_above_random_median") is not None and (agg["best_net_above_random_median"] is None or
                                                                     fv["net_above_random_median"] > agg["best_net_above_random_median"]):  # fmt: skip
            agg["best_net_above_random_median"] = fv["net_above_random_median"]
    tested = sorted(({**a, "variants": len(a["variants"])} for a in mechanisms.values()),
                    key=lambda a: (-a["versions"], a["mechanism"]))[:MAX_MEMORY_MECHANISMS]  # fmt: skip
    block: dict[str, Any] = {
        "format": MEMORY_FORMAT,
        "lineage": steps,
        "trade_frequency": {"series": series, "declining": len(series) >= 2 and series[-1] < series[0],
                            "parent_sample_sufficient": bool(steps) and bool(steps[-1]["parent_sample_sufficient"])},
        "unsuccessful_attempts": [a for _, _, a in attempts[:MAX_MEMORY_ATTEMPTS]],
        "tested_mechanisms": tested,
        "rules": list(MEMORY_RULES),
    }
    while _size(block) > MAX_MEMORY_BYTES and (block["unsuccessful_attempts"] or len(block["lineage"]) > 1
                                               or block["tested_mechanisms"]):  # fmt: skip
        if block["unsuccessful_attempts"]:
            block["unsuccessful_attempts"].pop()
        elif len(block["lineage"]) > 1:
            block["lineage"].pop(0)
        else:
            block["tested_mechanisms"].pop()
    firewall.check(block, "generator")
    return block


def evolution_view(session: Session, content: Mapping[str, Any], evaluations: Mapping[str, Any]) -> dict[str, Any]:
    """D1-D4 for the dashboard: the elite, the parent candidates with their class and reason, the last selection, the
    trade-count evolution of the elite's lineage, improvement / stagnation status and inherited versus new evidence."""
    anc = ancestry(session, content, evaluations)
    best = elite(anc)
    rows = parent_candidates(session, content, evaluations, anc)
    last = next((i for i in reversed(content.get("iterations") or []) if not i.get("skipped")), None)
    focus = best["version"] if best else None
    chain = [*reversed(_ancestors(anc, focus)), focus] if focus else []
    evals = _evals_of(anc)
    series = [{"version": v, "trades_min": (run_merit(evals, v) or {}).get("trades_min")} for v in chain]
    rounds = [r for r in content.get("ai") or [] if r.get("kind") == "improve" and r.get("status") == "done"]
    status = {x["version"]: x["improved"] for x in lineage(content, evaluations)}
    streak = 0
    for r in reversed(rounds):
        if any(status.get(v) for v in r.get("versions") or []):
            break
        streak += 1
    ids = {str(r["evidence"]) for e in evaluations.values() for st in (e.get("stages") or {}).values()
           for r in st.get("runs") or [] if r.get("evidence")}  # fmt: skip
    start = next((_aware(e["at"]) for e in content.get("events") or [] if e["event"] == "start"), None)
    inherited = 0
    if ids:
        for row in session.scalars(select(ResearchEvidence).where(ResearchEvidence.evidence_id.in_(ids))):
            imported = row.imported_at if row.imported_at.tzinfo else row.imported_at.replace(tzinfo=UTC)
            inherited += int(start is None or imported < start)
    pareto_used, _last = _pareto_rounds(session, content)
    return {"policy": EVOLUTION["format"], "parent_sample": parent_sample(), "elite": best, "candidates": rows,
            "pareto": {"front": pareto_front(anc), "limit": PARETO_MAX, "rounds_used": pareto_used},
            "last_selection": (last or {}).get("selection"), "trade_series": series,
            "improvement": {"rounds": len(rounds), "rounds_without_improvement": streak,
                            "stagnation_limit": STAGNATION_ROUNDS, "technical_attempts": technical_attempts(content)},
            "evidence": {"inherited": inherited, "new": len(ids) - inherited}}  # fmt: skip


# ---------------------------------------------------------------------------- v03.9.9 (H4) hybrid parameter exploration
OPTIMIZATION_FORMAT: Final = "techi-optimization/1"
OPTIMIZATION_ORIGIN: Final = "python_optimizer"
OPTIMIZATION_DEFAULTS: Final = {"optimization_variants_per_parent": 4, "max_optimization_variants": 16}
OPTIMIZATION_STAGNATION: Final = 2  # exploration cycles without an improved variant before AI is asked
MIN_FREE_STORAGE_BYTES: Final = 2 * 1024**3  # the host must keep this much free before a cycle is scheduled
MIN_FREE_STORAGE_SHARE: Final = 0.05
OPTIMIZATION_POLICY: Final = {
    "format": OPTIMIZATION_FORMAT,
    "space": "an AI candidate's validated techi-parameter-space/1 (<= 3 numeric parameters of its own rules, 2-3 "
             "values each); a Python variant explores its parent's space (same paths), never a new structure",
    "selection": "deterministic greedy farthest-point sampling on the normalized values: each next point maximizes "
                 "its smallest L1 distance to the parent and every point already tried for that space (so adjacent or "
                 "equivalent combinations are not chosen while farther ones remain); ties by sha256(seed | point); "
                 "seed = sha256(campaign | parent | space)",
    "parent": "a version with a space, parent-eligible (G5 sample, complete base and combined-stress evidence) and "
              "with untried points: the statistical elite first, then the Pareto front by rank, then merit",
    "evaluation": "every variant gets the campaign's full plan (base + every stress scenario): never stress chosen "
                  "from base alone",
    "improvement": "a cycle improves when one of its variants beats the parent on stress net AND random-median excess "
                   "(the D2 rule); the next cycle may start from that variant",
    "escalation": f"AI is asked only when no exploration is possible or after {OPTIMIZATION_STAGNATION} consecutive "
                  "cycles without improvement since the last AI round, and only within the existing round, version, "
                  "backtest and budget limits",
    "accounting": "Python variants are campaign versions (version limit) with kind 'optimization' in the experiment: "
                  "each accepted gating record is one N_sel unit and every execution counts in N_raw (no exemption)",
}  # fmt: skip


#: P1-01 / P1-02 (``ALLOCATION_POLICY``): what a campaign recorded with ``allocation_policy`` does differently. Research
#: allocation only: G1-G5, the benchmark, DSR, N_sel / N_raw, qualification and every operator limit are unchanged.
ALLOCATION: Final = {
    "format": ALLOCATION_POLICY,
    "python_parent": "Python parameter exploration starts only from a parent whose evidence shows promise: an "
                     "execution-adjusted gross (the modeled spread and slippage are paid in the fill prices; before "
                     "commission) above zero in the base run AND in every stress run, on at least the development "
                     "stage's G5 sample, besides every H4 / H6 rule (space, complete evidence, per-parent cap)",
    "mechanism_exhaustion": f"a mechanism (entry trigger + exit style) whose last {OPTIMIZATION_STAGNATION} judged Python "
                            "cycles in the lineage made no progress (no D2-improving variant and none entering the Pareto "
                            "front) is not explored in Python again, recorded with its reason; only the cycles after the "
                            "latest AI-generated version of that mechanism that is itself a promising Python parent "
                            "(promise rule, with a parameter space) count, so new structural evidence re-opens it",
    "escalation": "when no parent qualifies, no version is spent on Python: the next step is a structural AI improvement "
                  "round within the configured rounds, versions and budget, recorded with every exclusion and its reason",
    "ai_parent_order": "inside each evolution class, parents with promise before the others, then the merit order; the "
                       "classes, the elite, the Pareto rules and every stop rule are unchanged; an unknown gross is no "
                       "promise (fail closed)",
    "structural_diversity": "an initial generation's HISTORY marks a tested mechanism whose versions all had a "
                            "non-positive execution-adjusted gross (at least 2 versions, eligible development evidence); "
                            "a candidate repeating one of its tested variants (same trigger, exit style, contextual "
                            "conditions and sides) is refused with a recorded reason; a candidate with an executable "
                            "difference (another trigger, exit style, contextual condition or side) is accepted. A "
                            "version counts as positive when none of its eligible runs has a negative-gross lesson (an "
                            "unknown gross is never counted as a failure: fewer refusals, never more)",
    "limits": "no fixed share of versions: every limit stays the operator's (versions, rounds, versions per round, "
              "optimization caps, backtests, budget)",
}  # fmt: skip


def allocation_policy(content: Mapping[str, Any]) -> bool:
    """P1-01 / P1-02: the campaign was recorded with ``techi-allocation-policy/1`` (absent = the earlier behaviour)."""
    return content.get("allocation_policy") == ALLOCATION_POLICY


def promise(evaluations: Mapping[str, Any], version: str | None) -> dict[str, Any]:
    """P1-01: whether a version's recorded development runs show promise for parameter exploration
    (``ALLOCATION["python_parent"]``): every run succeeded with evidence, has the development stage's G5 sample and an
    execution-adjusted gross above zero in the base run and in every stress run. Missing gross = no promise (fail
    closed). Reads the evaluation only; never a gate or a qualification."""
    m = run_merit(evaluations, version)
    if m is None:
        return {"promising": False, "reason": "not evaluated (or a technical failure)"}
    if not _parent_eligible(m):
        return {"promising": False, "reason": f"{m['trades_min']} trades: below the development stage's G5 sample "
                                              f"of {parent_sample()}"}  # fmt: skip
    runs = ((evaluations.get(str(version)) or {}).get("stages", {}).get("development") or {}).get("runs") or []
    gross = {str(r.get("scenario")): r.get("gross") for r in runs if r.get("role") in ("gating", "stress")}
    if not {"gating", "stress"} <= {str(r.get("role")) for r in runs}:
        return {"promising": False, "reason": "no complete base and stress evidence", "gross": gross}
    if any(g is None for g in gross.values()):
        return {"promising": False, "reason": "execution-adjusted gross unavailable", "gross": gross}
    weak = {k: round(float(g), 2) for k, g in gross.items() if float(g) <= 0}
    if weak:
        detail = ", ".join(f"{k} {g}" for k, g in sorted(weak.items()))
        return {"promising": False, "reason": f"execution-adjusted gross at or below zero ({detail})", "gross": gross}
    return {"promising": True, "reason": "execution-adjusted gross above zero in the base and every stress run",
            "gross": gross}  # fmt: skip


def _judge_cycle(c: dict[str, Any], evaluations: Mapping[str, Any], front: set[str]) -> dict[str, Any]:
    """One recorded optimization cycle with its evaluated outcome (``technical``, ``improved``, ``pareto``,
    ``progress``; None = still undecided)."""
    pm = run_merit(evaluations, c["parent"])
    merits = {v: run_merit(evaluations, v) for v in c.get("versions") or []}
    # v03.10.2 (D): a variant whose run FAILED technically (infrastructure: no evidence, a recorded technical
    # failure) is not an unsuccessful strategy and never an improvement: it is reported (``technical``) and the
    # cycle is judged on its evaluated variants; a variant still running keeps the cycle undecided
    technical = sorted(v for v, m in merits.items() if m is None and
                       ((evaluations.get(v) or {}).get("stages", {}).get("development") or {}).get("technical"))
    c["technical"] = technical
    judged = [m for v, m in merits.items() if v not in technical]
    c["improved"] = (None if not merits or pm is None or not judged or any(m is None for m in judged)
                     else any(bool(_dominates(m, pm)) for m in judged))  # fmt: skip
    # v03.9.9 (H6): a variant that enters the lineage's Pareto front is research progress too (Evolution v2):
    # a D2 failure never makes an eligible Pareto candidate count as stagnation
    c["pareto"] = None if c["improved"] is None else sorted(v for v in c.get("versions") or [] if v in front)
    c["progress"] = None if c["improved"] is None else bool(c["improved"] or c["pareto"])
    return c


def mechanism_exhaustion(session: Session, content: Mapping[str, Any], evaluations: Mapping[str, Any],
                         anc: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:  # fmt: skip
    """P1-01 (``ALLOCATION["mechanism_exhaustion"]``): the mechanisms whose last ``OPTIMIZATION_STAGNATION`` judged
    Python cycles of the lineage (this campaign and every campaign it continues, oldest first) made no progress, with
    the cycles' parents and the reason. Only the cycles AFTER the latest AI-generated version of the mechanism that is
    itself a promising Python parent (``promise``, with a parameter space) count: new structural evidence re-opens the
    mechanism. Restart safe: read from the recorded documents and evaluations only."""
    from maq_api.factory import candidates as cands

    everything = {**_evals_of(anc), **evaluations}
    front = {r["version"] for r in pareto_front(anc)}
    order = {v: int(i.get("order", 0)) for v, i in anc.items()}
    chain = list(reversed(_chain(session, content)))  # oldest first
    seq: dict[str, list[tuple[bool, str, int]]] = {}
    keys: dict[str, str] = {}
    for doc in chain:
        for raw in (doc.get("optimization") or {}).get("cycles") or []:
            c = _judge_cycle(dict(raw), everything, front)
            spec = _spec_of(session, str(c["parent"]))
            if c["progress"] is None or spec is None:
                continue
            mech = cands.mechanism_signature(spec, classifier_of(content))
            keys[mech["signature"]] = mech["key"]
            at = min((order.get(str(v), 10**9) for v in c.get("versions") or []), default=10**9)
            seq.setdefault(mech["signature"], []).append((bool(c["progress"]), str(c["parent"]), at))
    fresh: dict[str, tuple[int, str]] = {}  # mechanism -> (position, version) of its latest promising AI version
    for doc in chain:
        for g in doc.get("generated") or []:
            v = str(g["version"])
            if g.get("origin") == OPTIMIZATION_ORIGIN or not _space_of(doc, v) or v not in order:
                continue
            spec = _spec_of(session, v)
            if spec is None or not promise(everything, v)["promising"]:
                continue
            sig = cands.mechanism_signature(spec, classifier_of(content))["signature"]
            if order[v] >= fresh.get(sig, (-1, ""))[0]:
                fresh[sig] = (order[v], v)
    out: dict[str, dict[str, Any]] = {}
    for sig, cycles in seq.items():
        since = fresh.get(sig, (-1, ""))[0]
        tail: list[str] = []
        for progressed, parent, at in reversed(cycles):
            if progressed or at <= since:
                break
            tail.append(parent)
        if len(tail) >= OPTIMIZATION_STAGNATION:
            out[sig] = {"mechanism": keys[sig], "cycles_without_progress": len(tail),
                        "parents": sorted(set(tail)), "since": fresh[sig][1] if sig in fresh else None,
                        "reason": f"its last {len(tail)} Python cycles made no progress (no variant beat its parent on "
                                  "stress net and random-median excess, none entered the Pareto front)"
                                  + (f" since its latest promising AI version {fresh[sig][1][:12]}" if sig in fresh
                                     else "")}  # fmt: skip
    return out


def hybrid(content: Mapping[str, Any]) -> bool:
    return (content.get("generation") or {}).get("hybrid") is True


def optimization_limits(content: Mapping[str, Any]) -> dict[str, int]:
    limits = content.get("limits") or {}
    return {k: int(limits.get(k, v)) for k, v in OPTIMIZATION_DEFAULTS.items()}


def storage_ok() -> tuple[bool, str]:
    """Free storage on the host (the filesystem holding the evidence) before a cycle is scheduled (fail closed)."""
    import shutil

    try:
        usage = shutil.disk_usage("/")
    except OSError as error:
        return False, f"storage unreadable: {error}"
    if usage.free < MIN_FREE_STORAGE_BYTES or usage.free < MIN_FREE_STORAGE_SHARE * usage.total:
        return False, f"{usage.free / 2**30:.1f} GiB free of {usage.total / 2**30:.1f} GiB: below the storage reserve"
    return True, "ok"


def _get_path(spec: Mapping[str, Any], path: str) -> Any:
    node: Any = spec
    for part in path.split("."):
        node = node[int(part)] if isinstance(node, list) else node[part]
    return node


def apply_parameters(spec: Mapping[str, Any], point: Mapping[str, float]) -> dict[str, Any]:
    """A copy of ``spec`` with the numeric values of ``point`` (path -> value) set; nothing else changes."""
    out: dict[str, Any] = json.loads(json.dumps(spec))
    for path, value in point.items():
        parts = path.split(".")
        node: Any = out
        for part in parts[:-1]:
            node = node[int(part)] if isinstance(node, list) else node[part]
        node[parts[-1]] = int(value) if parts[-1] == "max_bars" else float(value)
    return out


def _point_key(point: Mapping[str, float]) -> str:
    return json.dumps({k: float(v) for k, v in sorted(point.items())}, separators=(",", ":"))


def select_points(space: Sequence[Mapping[str, Any]], parent_point: Mapping[str, float], tried: Sequence[Mapping[str, float]],
                  k: int, seed: str, accept: Callable[[Mapping[str, float]], bool] | None = None
                  ) -> list[dict[str, float]]:  # fmt: skip
    """``OPTIMIZATION_POLICY["selection"]``: up to ``k`` untried grid points, deterministic. ``accept`` (v03.10.2) drops
    the points the campaign cannot evaluate (planned datasets, trading style) BEFORE the sampling, so the selection
    among the remaining points is the same deterministic rule."""
    import itertools

    paths = [str(p["path"]) for p in space]
    lo = {p["path"]: min(float(v) for v in p["values"]) for p in space}
    span = {p["path"]: (max(float(v) for v in p["values"]) - lo[p["path"]]) or 1.0 for p in space}

    def norm(point: Mapping[str, float]) -> list[float]:
        return [(float(point.get(q, lo[q])) - lo[q]) / span[q] for q in paths]

    seen = {_point_key(parent_point), *(_point_key(t) for t in tried)}
    grid = [dict(zip(paths, combo, strict=True))
            for combo in itertools.product(*[[float(v) for v in p["values"]] for p in space])]  # fmt: skip
    pool = [g for g in grid if _point_key(g) not in seen and (accept is None or accept(g))]
    anchors = [norm(parent_point), *(norm(t) for t in tried)]
    chosen: list[dict[str, float]] = []
    while pool and len(chosen) < k:
        def score(g: Mapping[str, float]) -> tuple[float, int]:
            v = norm(g)
            dist = min(sum(abs(a - b) for a, b in zip(v, x, strict=True)) for x in anchors)
            return round(dist, 9), -int(hashlib.sha256(f"{seed}|{_point_key(g)}".encode()).hexdigest()[:12], 16)

        best = max(pool, key=score)
        chosen.append(best)
        anchors.append(norm(best))
        pool.remove(best)
    return chosen


def variant_problems(session: Session, content: Mapping[str, Any], spec: Mapping[str, Any]) -> list[str]:
    """v03.10.2 (B4, C): why a parameter point's resulting specification may not be explored: a planned dataset
    (not acknowledged as unavailable) cannot run it (``_unrunnable``: the ONE dataset rule) or it leaves the campaign's
    trading style (``styles.spec_problems``). Empty = explorable. Never changes the specification."""
    out: list[str] = []
    try:
        stages = planned_stages(content)
    except (KeyError, TypeError):  # a document without its datasets plans nothing to check
        stages = []
    for stage, sha in stages:
        manifest = dataset_manifest(session, sha)
        if manifest is None or acknowledged(content, stage):
            continue
        why = _unrunnable(manifest, spec)
        if why is not None:
            out.append(f"{stage} dataset: {why['detail']}")
    style = (content.get("generation") or {}).get("style")
    if style:
        from maq_api.research import styles

        out += styles.spec_problems(str(style), spec)
    return out


def _space_of(content: Mapping[str, Any], version: str) -> list[dict[str, Any]] | None:
    entry = next((g for g in content.get("generated") or [] if g["version"] == version), None)
    space = (entry or {}).get("parameter_space")
    if isinstance(space, Mapping) and space.get("parameters"):
        return list(space["parameters"])
    found = _inherited_spaces(content).get(version)  # WS-A D-5: a continued version (absent = the earlier behaviour)
    return list(found["parameters"]) if found and found.get("parameters") else None


def _inherited_spaces(content: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    """WS-A D-5: the recorded parameter spaces of a continuation's continued versions (``inherited_spaces``, written by
    ``continuation_body``); empty for every other campaign."""
    found = content.get("inherited_spaces")
    return {str(k): v for k, v in found.items() if isinstance(v, Mapping)} if isinstance(found, Mapping) else {}


INHERITED_SPACE_KEYS: Final = frozenset({"parameters", "space_root", "origin", "parent", "campaign"})


def _inherited_spaces_problem(content: Mapping[str, Any]) -> str | None:
    """WS-A D-5: ``inherited_spaces`` = {continued version: {parameters, space_root[, origin, parent, campaign]}}, only
    on a continuation and only for its continued versions (None: absent or valid)."""
    found = content.get("inherited_spaces")
    if found is None:
        return None
    rule = ("inherited_spaces: {continued version: {parameters: [{path, values}], space_root[, origin, parent, "
            "campaign]}} on a continuation only")
    if content.get("continuation") is None or not isinstance(found, dict) or not found:
        return rule
    for version, entry in found.items():
        params = entry.get("parameters") if isinstance(entry, dict) else None
        if version not in (content.get("strategies") or []) or not isinstance(entry, dict) \
                or set(entry) - INHERITED_SPACE_KEYS or not isinstance(entry.get("space_root"), str) \
                or not isinstance(params, list) or not params \
                or not all(isinstance(x, dict) and isinstance(x.get("path"), str) and isinstance(x.get("values"), list)
                           for x in params):  # fmt: skip
            return rule
    return None


def inherited_spaces(session: Session, key: str, prev: Mapping[str, Any], versions: Sequence[str]
                     ) -> dict[str, dict[str, Any]]:  # fmt: skip
    """WS-A D-5: for each continued version that carries a validated parameter space in the lineage (``key`` = the
    continued campaign ``prev`` and every campaign it continues, newest first; a generated entry or an earlier
    continuation's own ``inherited_spaces``), the space, its ``space_root`` (a Python variant keeps its root, so the
    lineage's tried points stay tried), its origin and parent and the campaign that recorded it. Read only; a version
    without a recorded space has none (never fabricated)."""
    wanted = set(versions)
    out: dict[str, dict[str, Any]] = {}
    doc_key: str | None = key
    for doc in _chain(session, prev):
        for g in doc.get("generated") or []:
            v = str(g.get("version"))
            space = g.get("parameter_space")
            if v in wanted and v not in out and isinstance(space, Mapping) and space.get("parameters"):
                out[v] = {"parameters": list(space["parameters"]),
                          "space_root": str((g.get("optimization") or {}).get("space_root") or v),
                          "origin": g.get("origin"), "parent": g.get("parent"), "campaign": doc_key}  # fmt: skip
        for v, found in _inherited_spaces(doc).items():
            if v in wanted and v not in out and found.get("parameters"):
                out[v] = {k: found[k] for k in INHERITED_SPACE_KEYS if k in found}
        doc_key = (doc.get("continuation") or {}).get("of")
    return {v: out[v] for v in versions if v in out}


def optimization_state(session: Session, content: Mapping[str, Any], evaluations: Mapping[str, Any]) -> dict[str, Any]:
    """The recorded cycles with their evaluated outcome (restart safe: read from the campaign document and the
    evaluations only), the per-parent and campaign usage and the stagnation since the last AI round."""
    cycles = [dict(c) for c in ((content.get("optimization") or {}).get("cycles") or [])]
    front = {r["version"] for r in pareto_front(ancestry(session, content, evaluations))} if cycles else set()
    for c in cycles:
        _judge_cycle(c, evaluations, front)
    last_ai = max((str(r.get("at") or "") for r in content.get("ai") or [] if r.get("kind") == "improve"), default="")
    stagnation = 0
    for c in reversed(cycles):
        if str(c.get("at") or "") <= last_ai or c["progress"] is None:
            break
        if c["progress"]:
            break
        stagnation += 1
    per_parent: dict[str, int] = {}  # v03.9.9 (H6): per actual parent version ("variants per parent")
    for c in cycles:
        per_parent[c["parent"]] = per_parent.get(c["parent"], 0) + len(c.get("versions") or [])
    used = sum(len(c.get("versions") or []) for c in cycles)
    return {"cycles": cycles, "stagnation": stagnation, "per_parent": per_parent, "used": used}


MAX_EXCLUSIONS: Final = 12  # P1-01: the excluded Python parents recorded with an escalation (the rest are counted)

#: improvement_stop reasons after which no configured AI round can run any more (its reserve is released)
AI_RESERVE_RELEASED: Final = ("generation_unavailable", "budget_exhausted", "technical_failures", "development_candidate",
                              "duplicates", "stagnation")  # fmt: skip


def ai_reserve(session: Session, key: str, content: Mapping[str, Any], evaluations: Mapping[str, Any]) -> int:
    """v03.9.9 (H6): the versions kept for the configured AI improvement rounds still to run (rounds left x versions
    per round, within the versions left). Python exploration never takes them; released only when no AI round can run
    any more (``AI_RESERVE_RELEASED``)."""
    limits = content["limits"]
    rounds_left = max(int(limits["max_iterations"]) - _iterations_used(content), 0)
    if rounds_left == 0 or not (content.get("generation") or {}).get("templates"):
        return 0
    stop = improvement_stop(session, key, content, evaluations)
    if stop is not None and stop["reason"] in AI_RESERVE_RELEASED:
        return 0
    left_versions = int(limits["max_generated"]) - len(content.get("generated") or [])
    return max(min(rounds_left * allocation(limits, content["mode"])["per_round"], left_versions), 0)


def optimization_plan(session: Session, content: Mapping[str, Any], evaluations: Mapping[str, Any],
                      planned_jobs: int, key: str = "", *, check_storage: bool = True) -> dict[str, Any]:  # fmt: skip
    """The next exploration cycle (``{"parent", "space", "k", "points", "seed"}``) or why there is none
    (``{"none": reason}``): limits, stagnation, storage, no space left. Deterministic; reads only.
    ``check_storage=False`` (P1-01: a recorded outcome) leaves the host's free storage out: never recorded."""
    if not hybrid(content):
        return {"none": "not a hybrid campaign"}
    state = optimization_state(session, content, evaluations)
    caps = optimization_limits(content)
    if state["stagnation"] >= OPTIMIZATION_STAGNATION:
        return {"none": f"{state['stagnation']} exploration cycles without improvement: structural (AI) improvement"}
    reserve = ai_reserve(session, key, content, evaluations)  # v03.9.9 (H6): never the configured AI rounds' capacity
    # WS-A D-2: the one capacity arithmetic (``exploration_room``, also read by ``effective_allocation``)
    found = exploration_room({**content["limits"], "max_optimization_variants": caps["max_optimization_variants"]},
                             used=state["used"], generated=len(content.get("generated") or []), reserve=reserve,
                             planned_jobs=planned_jobs,
                             per_version=backtests_per_version(content["development"], content["robustness"]))  # fmt: skip
    left_campaign, left_versions, room = found["left_campaign"], found["left_versions"], found["room"]
    if room < 1:
        why = ("the campaign's optimization variants are used" if left_campaign < 1 else
               ("the versions left are reserved for the configured AI rounds" if reserve else
                "the campaign's version limit is reached") if left_versions < 1 else
               "the backtest limit is reached")  # fmt: skip
        return {"none": why}
    anc = ancestry(session, content, evaluations)
    best = elite(anc)
    front = {r["version"]: r["rank"] for r in pareto_front(anc)}
    tried_by_root: dict[str, list[dict[str, float]]] = {}
    for c in state["cycles"]:  # tried = registered AND skipped points (a skipped point is never proposed again)
        tried_by_root.setdefault(c["space_root"], []).extend(
            [*(c.get("points") or []), *(s["point"] for s in c.get("skipped") or [] if s.get("point"))])
    inherited = _inherited_spaces(content)
    if inherited:  # WS-A D-5: the points the lineage's earlier campaigns tried count as tried (never re-run)
        for doc in _chain(session, content)[1:]:
            for c in (doc.get("optimization") or {}).get("cycles") or []:
                tried_by_root.setdefault(str(c.get("space_root")), []).extend(
                    [*(c.get("points") or []), *(s["point"] for s in c.get("skipped") or [] if s.get("point"))])
    lineage_evals = _evals_of(anc) if inherited else {}
    rows = []
    parents = {g["version"]: g for g in content.get("generated") or []}
    policy = allocation_policy(content)  # P1-01: evidence of promise and mechanism exhaustion (absent = earlier)
    exhausted = mechanism_exhaustion(session, content, evaluations, anc) if policy else {}
    excluded: list[dict[str, Any]] = []
    for v in evaluations:
        space = _space_of(content, v)
        m = run_merit(evaluations, v)
        if not space or not _parent_eligible(m) or not (m or {}).get("base_and_stress"):
            continue
        entry = parents.get(v) or inherited.get(v) or {}  # WS-A D-5: a continued version's recorded space
        root = (entry.get("optimization") or {}).get("space_root") or entry.get("space_root") or v
        if entry.get("origin") == OPTIMIZATION_ORIGIN:  # v03.9.9 (H6): a Python variant explores further only as the
            # elite, a Pareto front member or a D2-improved child (Evolution v2: never an inferior variant)
            pm = run_merit({**lineage_evals, **evaluations}, str(entry.get("parent")))
            if not ((best and best["version"] == v) or v in front or _dominates(m, pm)):
                continue
        if state["per_parent"].get(v, 0) >= caps["optimization_variants_per_parent"]:
            continue
        if policy:
            found = promise(evaluations, v)
            if not found["promising"]:
                excluded.append({"version": v, "rule": "python_parent", "reason": found["reason"]})
                continue
            from maq_api.factory import candidates as cands

            sig = cands.mechanism_signature(_spec_of(session, v) or {}, classifier_of(content))["signature"]
            if sig in exhausted:
                excluded.append({"version": v, "rule": "mechanism_exhaustion",
                                 "reason": f"mechanism {exhausted[sig]['mechanism']}: {exhausted[sig]['reason']}"})  # fmt: skip
                continue
        rows.append((0 if best and best["version"] == v else 1, front.get(v, 10**6), *_merit_key(m, v), v, root, space))
    blocked: list[str] = []  # v03.10.2: why parameter points were not explorable (datasets, trading style)
    for row in sorted(rows):
        v, root, space = row[-3], row[-2], row[-1]
        spec = _spec_of(session, v) or {}
        try:
            parent_point = {str(p["path"]): float(_get_path(spec, str(p["path"]))) for p in space}
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        k = min(caps["optimization_variants_per_parent"] - state["per_parent"].get(v, 0), room)
        seed = hashlib.sha256(f"{content.get('name')}|{root}|{json.dumps(space, sort_keys=True)}".encode()).hexdigest()
        def explorable(pt: Mapping[str, float], spec: dict[str, Any] = spec) -> bool:
            found = variant_problems(session, content, apply_parameters(spec, pt))
            if found:
                blocked.append(found[0])
            return not found

        points = select_points(space, parent_point, tried_by_root.get(root, []), k, seed, explorable)
        if points:
            ok, why = storage_ok() if check_storage else (True, "not checked")
            if not ok:
                return {"none": why}
            return {"parent": v, "space_root": root, "space": space, "k": k, "points": points, "seed": seed,
                    "parent_point": parent_point}
    if blocked:
        return {"none": f"every untried parameter point is outside what the campaign can evaluate: {blocked[0]}"}
    excluded.sort(key=lambda x: (x["rule"], x["version"]))
    if excluded and not rows:  # P1-01: no version is spent on Python; the next step is a structural AI round
        first = excluded[0]
        return {"none": f"no parent shows promise for parameter exploration ({ALLOCATION_POLICY}): {len(excluded)} "
                        f"excluded, e.g. {first['version'][:12]}: {first['reason']}; structural (AI) improvement",
                "excluded": excluded[:MAX_EXCLUSIONS]}  # fmt: skip
    none: dict[str, Any] = {"none": "no parent-eligible version has an untried parameter space"}
    if excluded:
        none["excluded"] = excluded[:MAX_EXCLUSIONS]
    return none


def optimization_cycle(session: Session, key: str, content: dict[str, Any], plan: Mapping[str, Any], actor: str,
                       now: datetime) -> list[str]:  # fmt: skip
    """Register the plan's variants (existing grammar validation, immutable registry, fingerprint deduplication,
    same mechanism) and record the cycle with them in ``content`` (written by the caller in the same version).
    Idempotent: a variant registered by an earlier, unrecorded attempt of the SAME cycle is recognized by its id."""
    from pydantic import ValidationError

    from maq_api.factory import candidates as cands
    from maq_api.factory import dynamic_registry, registry
    from maq_api.factory.spec import load

    parent, root = str(plan["parent"]), str(plan["space_root"])
    pspec = _spec_of(session, parent)
    assert pspec is not None
    base_id = re.sub(r"-O[0-9A-F]{6}$", "", str(pspec["strategy_id"]))
    pmech = cands.mechanism_signature(pspec, classifier_of(content))
    known = dynamic_registry._registered_fingerprints(session, None)
    already = {g["version"] for g in content.get("generated") or []} | set(content.get("strategies") or [])
    versions, points, skipped = [], [], []
    for point in plan["points"]:
        data = apply_parameters(pspec, point)
        try:
            spec = load(data)
        except ValidationError as error:  # the grammar refuses: the point is recorded as skipped
            skipped.append({"point": point, "reason": f"invalid: {str(error)[:160]}"})
            continue
        found = variant_problems(session, content, data)  # v03.10.2: the plan already filtered; defence in depth
        if found:
            skipped.append({"point": point, "reason": f"not explorable: {found[0]}"[:160]})
            continue
        fp = cands.rule_fingerprint(spec)
        data["strategy_id"] = f"{base_id}-O{fp[:6].upper()}"
        if cands.mechanism_signature(data, classifier_of(content))["signature"] != pmech["signature"]:
            skipped.append({"point": point, "reason": "the values would change the mechanism"})
            continue
        source = f"optimizer:{key}:{parent[:12]}"
        twin = known.get(fp)
        if twin is not None:
            row = session.get(FactoryStrategyVersion, twin)
            if row is None or not str(row.source_file or "").startswith(f"optimizer:{key}:") or twin in already:
                skipped.append({"point": point, "reason": f"duplicate of registered version {twin[:12]}"})
                continue
        if remaining_capacity(content, "variant") < 1:  # SF2.1: defence in depth before registering (the plan's room bounds it)
            skipped.append({"point": point, "reason": "capacity_refused: the campaign's version allocation is used",
                            "capacity_refused": True})  # fmt: skip
            continue
        try:
            row, _created = registry.register_spec(session, data, source, actor if len(actor) == 32 else None)
        except registry.RegistryError as error:
            skipped.append({"point": point, "reason": str(error)[:160]})
            continue
        if row.id in already:
            skipped.append({"point": point, "reason": "already in the campaign"})
            continue
        known[fp] = row.id
        already.add(row.id)
        versions.append(row.id)
        points.append(point)
        changes = [{"path": p, "from": plan["parent_point"][p], "to": float(v)} for p, v in point.items()
                   if float(v) != float(plan["parent_point"][p])]  # fmt: skip
        content.setdefault("generated", []).append({
            "version": row.id, "parent": parent, "origin": OPTIMIZATION_ORIGIN, "hypothesis": None, "cost_usd": 0.0,
            "parameter_space": {"format": cands.PARAMETER_SPACE_FORMAT, "parameters": list(plan["space"])},
            "optimization": {"policy": OPTIMIZATION_FORMAT, "space_root": root, "seed": plan["seed"],
                             "point": point, "changes": changes},
            "mechanism": {"signature": pmech["signature"], "key": pmech["key"], "context": pmech["context"]},
            "lineage": "parameter_variant", "execution": cands.mql5_parity(data, {})["capability"],
            **({"style": content["generation"]["style"]} if (content.get("generation") or {}).get("style") else {})})  # fmt: skip
    opt = content.setdefault("optimization", {"format": OPTIMIZATION_FORMAT, "cycles": [], "escalations": []})
    opt["cycles"].append({"at": _iso(now), "parent": parent, "space_root": root, "seed": plan["seed"],
                          "requested": len(plan["points"]), "points": points, "versions": versions,
                          "skipped": skipped})  # fmt: skip
    return versions


def optimization_view(session: Session, content: Mapping[str, Any], evaluations: Mapping[str, Any],
                      planned_jobs: int, key: str = "") -> dict[str, Any]:
    """H6 contract: the mode, limits, cycles with progress and outcome, AI- versus Python-generated versions, the next
    plan or why there is none, and the recorded escalations."""
    state = optimization_state(session, content, evaluations)
    generated = content.get("generated") or []
    return {"mode": "hybrid" if hybrid(content) else "ai_only", "policy": OPTIMIZATION_POLICY,
            "limits": {**optimization_limits(content), "stagnation_cycles": OPTIMIZATION_STAGNATION},
            "used": state["used"], "stagnation": state["stagnation"], "cycles": state["cycles"],
            "capacity": {"versions_left": int(content["limits"]["max_generated"]) - len(generated),
                         "ai_reserve": ai_reserve(session, key, content, evaluations) if hybrid(content) else None,
                         "backtests_left": int(content["limits"]["max_backtests"]) - planned_jobs,
                         "optimization_left": optimization_limits(content)["max_optimization_variants"] - state["used"]},
            "versions": {"ai": sum(1 for g in generated if g.get("origin") != OPTIMIZATION_ORIGIN),
                         "python": sum(1 for g in generated if g.get("origin") == OPTIMIZATION_ORIGIN)},
            "next": {k: v for k, v in optimization_plan(session, content, evaluations, planned_jobs, key).items()
                     if k in ("parent", "k", "points", "none", "excluded")} if hybrid(content) else None,
            "escalations": list((content.get("optimization") or {}).get("escalations") or []),
            **({"allocation": ALLOCATION} if allocation_policy(content) else {})}  # fmt: skip  # P1-01 (absent before)


#: v03.9.6 deterministic stopping of the improvement loop (checked in this order before every round)
STOP_RULES: Final = ("generation_unavailable", "iteration_limit", "version_limit", "budget_exhausted",
                     "development_candidate", "technical_failures", "duplicates", "stagnation", "no_eligible_parent")
STAGNATION_ROUNDS: Final = 2  # consecutive finished rounds without an improved child (or without any new version)
MAX_AI_FAILURES: Final = 2  # unrecovered failed / refused AI requests


def improvement_stop(session: Session, key: str, content: Mapping[str, Any], evaluations: Mapping[str, Any]
                     ) -> dict[str, Any] | None:  # fmt: skip
    """Why no further improvement round may start (``STOP_RULES``, first match), or None. Deterministic: reads the
    campaign document, its evaluation runs and its AI spending only. Never a gate change."""
    from maq_api.factory import research_models as rm

    gen = content.get("generation") or {}
    if not gen.get("templates"):
        return {"reason": "generation_unavailable", "detail": "the campaign has no AI generation configuration"}
    if gen.get("research_mode") == "local":  # SF2: local algorithmic research makes no AI call
        return {"reason": "generation_unavailable", "detail": "local algorithmic research makes no AI request"}
    ok, why = generation_status()
    if not ok:
        return {"reason": "generation_unavailable", "detail": why}
    limits = content["limits"]
    if _iterations_used(content) >= int(limits["max_iterations"]):
        return {"reason": "iteration_limit", "detail": f"{_iterations_used(content)} of {limits['max_iterations']} "
                                                       "improvement rounds used"}  # fmt: skip
    if len(content.get("generated") or []) >= int(limits["max_generated"]):
        return {"reason": "version_limit", "detail": f"{len(content.get('generated') or [])} of "
                                                     f"{limits['max_generated']} strategy versions generated"}  # fmt: skip
    entry = rm.require_verified(str(gen["model"]))
    tokens = rm.output_limit(entry, gen.get("effort") or entry.capabilities.default_effort)
    floor = tokens * float(entry.pricing.output_per_mtok) / 1_000_000 if entry.pricing else 0.0
    left = float(limits["max_ai_usd"]) - ai_spent(session, key)
    if left < floor + 0.01:
        return {"reason": "budget_exhausted", "detail": f"{max(left, 0):.4f} USD of the AI budget left; one call needs "
                                                        f"at least {floor:.2f} USD of output ({tokens} tokens)"}  # fmt: skip
    passed = sorted(v for v, e in evaluations.items() if (e.get("stages", {}).get("development") or {}).get("status")
                    == "pass")  # fmt: skip
    if passed:
        return {"reason": "development_candidate", "detail": f"{len(passed)} version(s) passed the development screen: "
                                                             "the qualification and robustness workflow takes over"}  # fmt: skip
    failures = [r for r in content.get("ai") or [] if r.get("status") in AI_PROBLEMS and not _recovered(content, r)]
    if len(failures) >= MAX_AI_FAILURES:
        return {"reason": "technical_failures", "detail": f"{len(failures)} AI requests failed or were refused"}
    rounds = [r for r in content.get("ai") or [] if r.get("kind") == "improve" and r.get("status") == "done"]
    last = rounds[-STAGNATION_ROUNDS:]
    if len(last) == STAGNATION_ROUNDS:
        if all(not r.get("versions") for r in last):
            return {"reason": "duplicates", "detail": f"the last {STAGNATION_ROUNDS} improvement rounds produced no new "
                                                      "executable version (duplicates or refused proposals)"}  # fmt: skip
        status = {x["version"]: x["improved"] for x in lineage(content, evaluations)}
        verdicts = [[status.get(v) for v in r.get("versions") or []] for r in last]
        if all(None not in v for v in verdicts) and not any(any(v) for v in verdicts):
            return {"reason": "stagnation", "detail": f"the last {STAGNATION_ROUNDS} improvement rounds produced no "
                                                      "child that beats its parent (stress net and random-median excess)"}  # fmt: skip
    if not any(r["selectable"] for r in parent_candidates(session, content, evaluations)):  # v03.9.7: EVOLUTION
        return {"reason": "no_eligible_parent", "detail": "no evaluated version may be a parent: improved, below the G5 "
                                                          "sample, an inferior variant or an elite whose attempts are used"}  # fmt: skip
    return None


def _improved_sources(content: Mapping[str, Any]) -> set[str]:
    """Parents already improved: in this campaign, and (a continuation) in its parent campaign, except the operator's
    explicitly chosen starting parent before its first round here."""
    done = {str(i["source"]) for i in content.get("iterations") or []
            if i.get("source") and round_status(content, i) != "technical"}  # v03.9.8: a failed call is no round
    cont = content.get("continuation") or {}
    before = set(cont.get("improved_before") or [])
    if cont.get("parent") and not any(round_status(content, i) in ("round", "open")
                                      for i in content.get("iterations") or []):  # fmt: skip
        before.discard(str(cont["parent"]))
    return done | before


#: v03.9.5 cross-campaign learning for an initial generation (techi-history/1)
HISTORY_LESSONS: Final = 20
HISTORY_MECHANISMS: Final = 30
HISTORY_PER_VERSION: Final = 3


def history_block(session: Session, key: str, template_id: str, *, diversity: bool = False) -> dict[str, Any] | None:
    """Development lessons of EARLIER research campaigns relevant to a new generation: same instrument and timeframe
    as the template, every evaluated version contributing (newest campaign first, failure categories in
    ``LESSON_PRIORITY`` order), plus the mechanisms they tested with lesson-level observations (never a gate or a
    verdict; a mechanism is never blacklisted). Computed from the persisted evidence under the CURRENT lesson policy;
    firewall-checked; None when nothing relevant exists.

    ``diversity`` (P1-02, ``techi-allocation-policy/1`` campaigns only; absent = the earlier block, byte for byte): each
    tested mechanism also carries its versions with a non-positive execution-adjusted gross, its tested variants and
    ``repeated_failure`` (``candidates.DIVERSITY``), and the retrieval names the rule the generator enforces."""
    from maq_api.factory import candidates as cands
    from maq_api.research import dev_lessons

    template = _spec_of(session, template_id) or {}
    instrument, timeframe = template.get("instrument"), template.get("timeframe")
    found: dict[str, tuple[str, dict[str, Any], list[dict[str, Any]]]] = {}
    for d in sorted(cv.documents(session, KIND), key=lambda x: str(x["key"]), reverse=True):
        if d["key"] == key:
            continue
        evals = (cv.get_version(session, KIND, d["key"], d["latest_version"]).content.get("outcome") or {}).get(
            "evaluations") or {}  # fmt: skip
        for version in sorted(evals):
            spec = _spec_of(session, version)
            if version in found or not spec or spec.get("instrument") != instrument or spec.get("timeframe") != timeframe:
                continue
            projected = dev_lessons.project(_lessons_of(session, evals, version)[1])
            if projected:
                found[version] = (str(d["key"]), spec, projected)
    if not found:
        return None
    mechanisms: dict[str, dict[str, Any]] = {}
    variants: dict[str, set[str]] = {}
    for _camp, spec, items in found.values():
        m = cands.mechanism_signature(spec)
        variants.setdefault(m["signature"], set()).add(str(m["variant_signature"]))
        agg = mechanisms.setdefault(m["signature"], {"signature": m["signature"], "mechanism": m["key"],
                                                     "tags": m["tags"], "families": [], "versions": 0,
                                                     "above_random_median": 0, "survives_stress": 0,
                                                     "positive_execution_adjusted_gross": 0,
                                                     "positive_without_market": 0, "lesson_ids": []})  # fmt: skip
        agg["versions"] += 1
        if spec.get("type") and spec["type"] not in agg["families"]:
            agg["families"].append(spec["type"])
        kinds = {str(x["kind"]): x for x in items}
        agg["above_random_median"] += int(bool((kinds.get("random_entry_comparison") or {}).get("metrics", {}).get(
            "above_random_median")))  # fmt: skip
        agg["survives_stress"] += int(bool((kinds.get("cost_sensitivity") or {}).get("metrics", {}).get(
            "survives_stress")))  # fmt: skip
        agg["positive_execution_adjusted_gross"] += int("negative_execution_adjusted_gross" not in kinds
                                                        and "negative_expectancy_before_costs" not in kinds)  # fmt: skip
        agg["positive_without_market"] += int(float((kinds.get("market_adjusted_result") or {}).get(
            "metrics", {}).get("net_without_market") or 0) > 0)  # fmt: skip
        agg["lesson_ids"] = sorted({*agg["lesson_ids"], *(str(x["lesson_id"]) for x in items)})[:10]
    if diversity:  # P1-02: the structural-diversity facts of every tested mechanism (``candidates.DIVERSITY``)
        for sig, agg in mechanisms.items():
            agg.update(cands.diversity_facts(agg["versions"], agg["positive_execution_adjusted_gross"], variants[sig]))
    picked = _trim(_round_robin([items for (_c, _s, items) in found.values()], HISTORY_LESSONS, HISTORY_PER_VERSION,
                                set(), rotate=True), MAX_HISTORY_BYTES)  # fmt: skip
    picked, shared = compact_lessons(picked, MAX_HISTORY_LESSON_BYTES)  # v03.9.9 (H5)
    block: dict[str, Any] = {"format": "techi-history/1", "lessons": picked, "lesson_ids": [str(x["lesson_id"]) for x in picked],
             **({"shared": shared} if shared else {}),
             "tested_mechanisms": sorted(mechanisms.values(), key=lambda m: (-m["versions"], m["signature"]))[
                 :HISTORY_MECHANISMS],
             "policy_sha256": dev_lessons.POLICY_SHA256,
             "retrieval": {"instrument": instrument, "timeframe": timeframe,
                           "campaigns": sorted({c for (c, _s, _i) in found.values()}), "versions": len(found),
                           "rule": "same instrument and timeframe; every evaluated version contributes up to "
                                   f"{HISTORY_PER_VERSION} lessons, newest campaign first, failure categories by "
                                   "priority; development evidence only (techi-dev-lesson/1 policy)"}}  # fmt: skip
    if diversity:
        block["retrieval"]["structural_diversity"] = dict(cands.DIVERSITY)
    firewall.check(block, "generator")
    return block


#: the executable fields of a strategy specification a generator may see: never free text (description, notes,
#: conventions, lineage), whose dates and references the firewall would rightly refuse
EXECUTABLE_KEYS: Final = ("format", "strategy_id", "version", "instrument", "timeframe", "type", "indicators",
                          "entries", "exits", "risk", "filters", "execution")  # fmt: skip


def executable_spec(spec: Mapping[str, Any] | None) -> dict[str, Any] | None:
    return None if spec is None else {k: spec[k] for k in EXECUTABLE_KEYS if k in spec}


def round_status(content: Mapping[str, Any], iteration: Mapping[str, Any]) -> str:
    """v03.9.8: ``skipped`` (no request), ``open`` (its request or its recovery is pending or running), ``round`` (a
    request of it answered: an improvement round, evaluated like any other) or ``technical`` (every request of it
    failed, was refused or interrupted: a technical generation attempt, never an evolutionary round)."""
    if iteration.get("skipped") or not iteration.get("request"):
        return "skipped" if iteration.get("skipped") else "round"
    chain, ids = [], {str(iteration["request"])}
    for r in content.get("ai") or []:
        if str(r.get("id")) in ids or str(r.get("retry_of") or "") in ids:
            chain.append(r)
            ids.add(str(r.get("id")))
    if not chain:
        return "round"
    if any(r.get("status") == "done" for r in chain):
        return "round"
    if any(r.get("status") in AI_OPEN for r in chain):
        return "open"
    return "technical"


def _iterations_used(content: Mapping[str, Any]) -> int:
    """Improvement rounds counted against ``max_iterations``: a skipped version and (v03.9.8) a technical attempt (its
    AI request and its recovery failed, nothing was generated or evaluated) are not rounds. Technical attempts stay
    bounded by ``MAX_AI_FAILURES`` and the budget."""
    return sum(1 for i in content.get("iterations") or [] if round_status(content, i) in ("round", "open"))


def technical_attempts(content: Mapping[str, Any]) -> int:
    """v03.9.8: improvement attempts whose AI requests all failed technically (counted separately from rounds)."""
    return sum(1 for i in content.get("iterations") or [] if round_status(content, i) == "technical")


# ---------------------------------------------------------------------------- WS-DE: learning integration (D2)
#: WS-DE (2026-12-11): NEW campaigns record ``generation.generator`` = techi-generator/8 at creation (an explicit null,
#: code callers only, records the earlier behaviour); a continuation keeps its parent's value. ABSENT (every campaign
#: recorded before) = techi-generator/6 / /7 exactly as before: no intelligence block, no anti-waste rule, no change.
GENERATOR_V8: Final = "techi-generator/8"
#: the default of NEW campaigns since techi-generator/9: mechanisms read from the rules (classifier 3), learning across
#: timeframes (techi-history/2), the objective check before a paid call, the rule screen before a backtest, open slots with
#: a reason. A recorded campaign and its continuations keep their generator and everything that follows from it.
GENERATOR_V9: Final = "techi-generator/9"
GENERATORS: Final = (GENERATOR_V8, GENERATOR_V9)
INTELLIGENCE_FORMAT: Final = "techi-improvement-intelligence/1"  # ``factory.generator.INTELLIGENCE_FORMAT``
LEARNING_FORMAT: Final = "techi-learning-record/1"
#: the anti-waste rule of an improvement round (inside the existing limits: no new paid call, no budget extension, no gate)
ANTI_LOW_SAMPLE_CHILDREN: Final = 2  # frozen: consecutive low-sample children of one parent
ANTI_WASTE: Final = {
    "format": "techi-anti-waste/1",
    "low_sample_children": ANTI_LOW_SAMPLE_CHILDREN,
    "rule": "a parent whose last low_sample_children evaluated children each traded below the development sample in "
            "a development run is selected only after every other selectable parent; when it is the only one left, "
            "its round asks for a structural exploration (a new entry trigger or exit style that keeps the trade "
            "frequency). Recorded as a selection reason; inside the existing limits (no new call, no budget, no gate)",
}  # fmt: skip
MAX_DIAGNOSTIC_LESSONS: Final = 20
MAX_DIAGNOSTIC_BYTES: Final = 16_384  # the retrieval budget; the selected lessons are then compacted losslessly
MAX_PARENT_ATTEMPTS: Final = 8
MAX_FAILED_MECHANISMS: Final = 8
MAX_GUIDANCE_MECHANISMS: Final = 12
MAX_INITIAL_VERSIONS: Final = 40  # versions of earlier campaigns read for an initial generation's intelligence
#: the parts of a recorded learning view that never reach a generator (operator transparency only)
OPERATOR_ONLY: Final = ("random_p95_net",)


def generator_of(content: Mapping[str, Any]) -> str | None:
    """WS-DE: the campaign's recorded generator (None: the earlier v6 / v7 behaviour)."""
    value = (content.get("generation") or {}).get("generator")
    return str(value) if value is not None else None


def is_v8(content: Mapping[str, Any]) -> bool:
    """The learning integration of techi-generator/8 and its successors (intelligence, anti-waste, diagnostics)."""
    return generator_of(content) in GENERATORS


def is_v9(content: Mapping[str, Any]) -> bool:
    return generator_of(content) == GENERATOR_V9


def classifier_of(content: Mapping[str, Any]) -> int:
    """The mechanism classifier of a campaign (``candidates.mechanism_signature``): one per campaign, never mixed. A /9
    campaign recorded before classifier 4 names none and keeps 3."""
    if not is_v9(content):
        return 1
    return int((content.get("generation") or {}).get("classifier") or mechanism_classes.CLASSIFIER)


def _dev_runs(evaluation: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    return list((((evaluation or {}).get("stages") or {}).get("development") or {}).get("runs") or [])


def _evidence_view(session: Session, evidence_id: str | None) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """One development run's evidence record (with its learning eligibility) and diagnostics: generator-visible D
    windows only (None otherwise, fail closed)."""
    row = session.get(ResearchEvidence, evidence_id) if evidence_id else None
    if row is None or not spans.generator_visible_at(row.window_start) or not spans.generator_visible_at(
            row.window_end - timedelta(seconds=1)):  # fmt: skip
        return None
    found = _diag(session, row)
    if found is None:
        return None
    return {**found["record"], "learning_eligible": row.learning_eligible}, found["diagnostics"]


def _gating(evaluation: Mapping[str, Any] | None) -> dict[str, Any] | None:
    return next((r for r in _dev_runs(evaluation) if r.get("role") == "gating" and r.get("evidence")
                 and r.get("job_state") == "succeeded"), None)  # fmt: skip


def version_diagnostics(session: Session, evaluations: Mapping[str, Any], version: str,
                        anc: Mapping[str, Mapping[str, Any]], *, campaign: str | None = None,
                        style: str | None = None, classifier: int = 1) -> list[dict[str, Any]]:  # fmt: skip
    """WS-DE: the diagnostic lessons (``dev_lessons.build_diagnostic``, techi-dev-diagnostic/1, any sample size) of one
    evaluated version: its gating development run, the parent's trade count on the same stage (from the lineage), the
    improvement outcome (``_dominates`` of the recorded merits) and the stress runs of the evaluation. [] when nothing
    is development evidence (fail closed)."""
    from maq_api.research import dev_lessons

    run = _gating(evaluations.get(version))
    view = _evidence_view(session, run.get("evidence")) if run else None
    if run is None or view is None:
        return []
    record, diag = view
    parent = anc.get(version, {}).get("parent")
    parent = str(parent) if parent and parent in anc else None
    parent_run = _gating(evaluations.get(parent)) if parent else None
    improvement = None
    if parent is not None:
        pm, cm = run_merit(evaluations, parent), run_merit(evaluations, version)
        pf, cf = _facts(session, evaluations.get(parent)), _facts(session, evaluations.get(version))
        if pm is not None and cm is not None:
            improvement = {"improved": _dominates(cm, pm),
                           "parent": {"stress_net": pm.get("stress_net"),
                                      "net_above_random_median": (pf or {}).get("net_above_random_median")},
                           "child": {"stress_net": cm.get("stress_net"),
                                     "net_above_random_median": (cf or {}).get("net_above_random_median")}}  # fmt: skip
    stress = {str(r["scenario"]): {"net": r["net"]} for r in _dev_runs(evaluations.get(version))
              if r.get("role") == "stress" and r.get("net") is not None}  # fmt: skip
    spec = _spec_of(session, version)
    extra = {k: v for k, v in (("style", style), ("family", (spec or {}).get("type"))) if v}
    return dev_lessons.build_diagnostic(
        record, diag, campaign=campaign, parent_version=parent,
        parent_trades=int(parent_run["trades"]) if parent_run and parent_run.get("trades") is not None else None,
        random_median_net=run.get("benchmark_median"), random_p95_net=run.get("benchmark_p95"),
        improvement=improvement, stress=stress or None,
        scope=dev_lessons.diagnostic_scope(record, spec, classifier=classifier, **extra))  # fmt: skip


def _lineage_evals(anc: Mapping[str, Mapping[str, Any]], evaluations: Mapping[str, Any]) -> dict[str, Any]:
    return {**_evals_of(anc), **evaluations}


def lineage_diagnostics(session: Session, content: Mapping[str, Any], evaluations: Mapping[str, Any],
                        anc: Mapping[str, Mapping[str, Any]]) -> dict[str, list[dict[str, Any]]]:  # fmt: skip
    """WS-DE: the diagnostic lessons of every evaluated version of the lineage (this campaign and the campaigns it
    continues), computed after evaluation from the recorded evidence (deterministic, never stored as a verdict)."""
    merged = _lineage_evals(anc, evaluations)
    style = (content.get("generation") or {}).get("style")
    return {v: version_diagnostics(session, merged, v, anc, style=style, classifier=classifier_of(content))
            for v in sorted(merged)
            if run_merit(merged, v) is not None}  # fmt: skip


def low_sample_streak(anc: Mapping[str, Mapping[str, Any]], evaluations: Mapping[str, Any], version: str) -> int:
    """WS-DE: how many of the parent's most recent evaluated children (creation order) in a row traded below the
    development sample in a development run (``parent_sample``)."""
    merged = _lineage_evals(anc, evaluations)
    children = sorted((v for v, i in anc.items() if i.get("parent") == version), key=lambda v: anc[v]["order"])
    streak = 0
    for child in reversed(children):
        m = run_merit(merged, child)
        if m is None:
            continue  # not evaluated yet (or a technical failure): never counted either way
        if _parent_eligible(m):
            break
        streak += 1
    return streak


def anti_waste_order(rows: Sequence[Mapping[str, Any]], anc: Mapping[str, Mapping[str, Any]],
                     evaluations: Mapping[str, Any]) -> list[dict[str, Any]]:  # fmt: skip
    """WS-DE (``ANTI_WASTE``): the selectable parents with wasteful ones (``low_sample_children`` consecutive
    low-sample children) moved last and marked ``structural_exploration``; the order is otherwise unchanged."""
    n = ANTI_LOW_SAMPLE_CHILDREN
    fresh, wasteful = [], []
    for r in rows:
        if not r.get("selectable"):
            continue
        streak = low_sample_streak(anc, evaluations, str(r["version"]))
        if streak >= n:
            wasteful.append({**r, "low_sample_children": streak})
        else:
            fresh.append(dict(r))
    skipped = [{"version": r["version"], "low_sample_children": r["low_sample_children"]} for r in wasteful]
    out = [{**r, **({"anti_waste": {"policy": ANTI_WASTE["format"], "preferred_over": skipped}} if skipped else {})}
           for r in fresh]  # fmt: skip
    out += [{**r, "anti_waste": {"policy": ANTI_WASTE["format"], "structural_exploration": True,
                                 "low_sample_children": r["low_sample_children"],
                                 "reason": f"the last {r['low_sample_children']} evaluated children traded below the "
                                           f"development sample of {parent_sample()} trades; no other parent is "
                                           "selectable: a structural exploration is asked instead of another filter"}}
            for r in wasteful]  # fmt: skip
    return out


def _side_mix(diag: Mapping[str, Any] | None, sides_rule: str | None) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for name, g in ((diag or {}).get("sides") or {}).items():
        side = {"buy": "buy", "long": "buy", "sell": "sell", "short": "sell"}.get(str(name).lower())
        if side and isinstance(g, Mapping):
            counts[side] = counts.get(side, 0) + int(g.get("trades") or 0)
    total = sum(counts.values())
    top = max(sorted(counts), key=lambda k: counts[k]) if total else None
    return {"trades_by_side": dict(sorted(counts.items())), "dominant_side": top,
            "dominant_share": round(counts[top] / total, 4) if top else None, "rules": sides_rule,
            "one_sided": sides_rule in ("long_only", "short_only")}  # fmt: skip


def _observations(session: Session, merged: Mapping[str, Any], anc: Mapping[str, Mapping[str, Any]],
                  diagnostics_by_version: Mapping[str, Sequence[Mapping[str, Any]]], campaign: str | None,
                  context: Mapping[str, Any], classifier: int = 1) -> list[dict[str, Any]]:  # fmt: skip
    """``mechanism_memory`` observations: one per evaluated version with generator-visible D facts (``_facts``)."""
    from maq_api.research import mechanism_memory

    out = []
    for v in sorted(merged):
        facts = _facts(session, merged.get(v))
        spec = _spec_of(session, v)
        if facts is None or spec is None:
            continue
        run = _gating(merged.get(v)) or {}
        view = _evidence_view(session, run.get("evidence"))
        gross = (((view[1] if view else {}) or {}).get("summary") or {}).get("gross")
        out.append({"version": v, "campaign": campaign, "span_class": "D", "spec": spec,
                    **({"identity": mechanism_memory.identity(spec, classifier)} if classifier != 1 else {}),
                    **{k: val for k, val in context.items() if val is not None},
                    "trades": facts["trades_min"], "gross": gross, "net": facts["net"]["base"],
                    "stress_net": facts["net"]["stress"], "random_median_net": facts["random_median_net"],
                    "observations": sorted({str(x["kind"]) for x in diagnostics_by_version.get(v) or []})})  # fmt: skip
    return out


def parent_evidence(session: Session, evaluations: Mapping[str, Any], version: str,
                    anc: Mapping[str, Mapping[str, Any]], memory: Mapping[str, Any],
                    classifier: int = 1) -> dict[str, Any] | None:  # fmt: skip
    """WS-DE: the PARENT_EVIDENCE block: per development scenario the trades, execution-adjusted gross and net; the
    stress sensitivity; the random-entry median as a NEUTRAL reference (the net above it; the p95 stays operator-only,
    it is the G2 threshold); the side mix; the earlier attempts on this lineage with their outcomes; the failed
    mechanisms. D facts only; None when the parent has no generator-visible development evidence."""
    from maq_api.factory import candidates as cands

    merged = _lineage_evals(anc, evaluations)
    facts = _facts(session, merged.get(version))
    spec = _spec_of(session, version)
    if facts is None or spec is None:
        return None
    scenarios = []
    side_diag = None
    for r in _dev_runs(merged.get(version)):
        view = _evidence_view(session, r.get("evidence"))
        summary = ((view[1] if view else {}) or {}).get("summary") or {}
        if r.get("role") == "gating" and view:
            side_diag = view[1]
        scenarios.append({"scenario": r.get("scenario"), "role": r.get("role"), "trades": r.get("trades"),
                          "gross": summary.get("gross"), "net": r.get("net"),
                          "max_drawdown": r.get("max_drawdown")})  # fmt: skip
    base, stress = facts["net"]["base"], facts["net"]["stress"]
    mech = cands.mechanism_signature(spec, classifier)
    lineage_set = {version, *_ancestors(anc, version)}
    attempts = []
    for v in sorted((x for x, i in anc.items() if i.get("parent") in lineage_set), key=lambda x: anc[x]["order"]):
        parent = str(anc[v]["parent"])
        f, pf = _facts(session, merged.get(v)), _facts(session, merged.get(parent))
        child_spec, parent_spec = _spec_of(session, v), _spec_of(session, parent)
        m = cands.mechanism_signature(child_spec, classifier) if child_spec else None
        pm = cands.mechanism_signature(parent_spec, classifier) if parent_spec else None
        relation = None if m is None or pm is None else (
            "new_mechanism" if m["signature"] != pm["signature"] else
            "filter_variant" if m["variant_signature"] != pm["variant_signature"] else "parameter_variant")  # fmt: skip
        attempts.append({"version": v, "parent": parent, "relation": relation, "mechanism": (m or {}).get("key"),
                         "trades_min": (f or {}).get("trades_min"),
                         "sample_sufficient": bool(f) and int((f or {}).get("trades_min") or 0) >= parent_sample(),
                         "outcome": _beat(f, pf) or "not_comparable"})  # fmt: skip
    failed = [{"mechanism": x.get("key"), "tries": x.get("tries"), "failure_observations": x.get("failure_observations")}
              for x in memory.get("mechanisms") or [] if int(x.get("successful") or 0) == 0][:MAX_FAILED_MECHANISMS]  # fmt: skip
    return {"parent_version": version, "mechanism": mech["key"], "sides": mech["sides"], "scenarios": scenarios,
            "stress_sensitivity": {"base_net": base, "stress_net": stress,
                                   "net_change": round(float(stress) - float(base), 2) if stress is not None else None,
                                   "relative_change": round((float(stress) - float(base)) / abs(float(base)), 4)
                                   if stress is not None and base else None},
            "random_reference": {"random_median_net": facts["random_median_net"],
                                 "net_above_random_median": facts["net_above_random_median"],
                                 "note": "the median net of random entries with the same trade structure: a neutral "
                                         "development observation, never a verdict or a target"},
            "side_mix": _side_mix(side_diag, mech["sides"]),
            "attempts": attempts[-MAX_PARENT_ATTEMPTS:], "failed_mechanisms": failed}  # fmt: skip


def sample_guidance(session: Session, anc: Mapping[str, Mapping[str, Any]], evaluations: Mapping[str, Any],
                    version: str | None, diagnostics_by_version: Mapping[str, Sequence[Mapping[str, Any]]],
                    structural: bool = False) -> dict[str, Any]:  # fmt: skip
    """WS-DE: the neutral development sample requirement and what earlier rounds did to the trade count."""
    merged = _lineage_evals(anc, evaluations)
    chain = [*reversed(_ancestors(anc, version)), version] if version else []
    series = [{"version": v, "trades_min": (run_merit(merged, v) or {}).get("trades_min")} for v in chain]
    children = [v for v, i in anc.items() if i.get("parent") in set(chain)]
    below = [v for v in children if run_merit(merged, v) is not None and not _parent_eligible(run_merit(merged, v))]
    filtering = sorted(v for v, items in diagnostics_by_version.items()
                       if any(x.get("kind") == "excessive_filtering" for x in items))  # fmt: skip
    out: dict[str, Any] = {
        "development_sample_trades": parent_sample(),
        "applies_to": "every development run (the base scenario and each stress scenario)",
        "trade_series": series, "children_below_sample": len(below),
        "over_filtering_observed": bool(filtering), "over_filtered_versions": filtering[:10],
        "rule": "prefer structural changes that keep the trade frequency; an added filter that removes trades below "
                "the development sample cannot be continued as a parent",
    }  # fmt: skip
    if structural:
        out["structural_exploration"] = {"requested": True, "policy": ANTI_WASTE["format"],
                                         "instruction": "propose a new entry trigger or exit style that keeps the "
                                                        "parent's trade frequency; do not add another filter"}  # fmt: skip
    return out


def _selected_diagnostics(diagnostics_by_version: Mapping[str, Sequence[Mapping[str, Any]]],
                          query: Mapping[str, Any], order: Mapping[str, int]
                          ) -> tuple[list[dict[str, Any]], dict[str, Any]]:  # fmt: skip
    """``lesson_retrieval.select_lessons`` over the diagnostic tier under the byte budget (the recency order is the
    lineage creation order)."""
    from maq_api.research import lesson_retrieval

    pool = [dict(x) for v in sorted(diagnostics_by_version) for x in diagnostics_by_version[v]]
    scopes = {v: {"sequence": int(order[v]) + 1} for v in diagnostics_by_version if v in order}
    return lesson_retrieval.select_lessons(pool, query, {"max_lessons": MAX_DIAGNOSTIC_LESSONS,
                                                         "max_bytes": MAX_DIAGNOSTIC_BYTES}, scopes=scopes)  # fmt: skip


def _compact_diagnostics(selected: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The selected diagnostic lessons without repeated metadata (``compact_lessons``: lossless, ``expand_lessons``)."""
    lessons, shared = compact_lessons(selected)
    return {"lessons": lessons, **({"shared": shared} if shared else {})}


def _learning_record(statistical: Sequence[Mapping[str, Any]], built: Mapping[str, Sequence[Mapping[str, Any]]],
                     selected: Sequence[Mapping[str, Any]], stats: Mapping[str, Any], memory: Mapping[str, Any],
                     block: Mapping[str, Any] | None, refused: str | None,
                     operator: Mapping[str, Any]) -> dict[str, Any]:  # fmt: skip
    def kinds(items: Iterable[Mapping[str, Any]]) -> dict[str, int]:
        found: dict[str, int] = {}
        for x in items:
            found[str(x.get("kind"))] = found.get(str(x.get("kind")), 0) + 1
        return dict(sorted(found.items()))

    every = [x for items in built.values() for x in items]
    return {"format": LEARNING_FORMAT,
            "statistical": {"lessons": len(statistical), "by_kind": kinds(statistical), "bytes": _size(list(statistical))},
            "diagnostic": {"built": len(every), "versions": len(built), "by_kind_built": kinds(every),
                           "selected": len(selected), "by_kind": kinds(selected), "bytes": _size(list(selected)),
                           "retrieval": {k: v for k, v in stats.items() if k != "scores"},
                           "scores": list(stats.get("scores") or [])},
            "by_tier": {"statistical": len(statistical), "diagnostic": len(selected)},
            "mechanisms": {"memory_id": memory.get("memory_id"), "tries": memory.get("tries"),
                           "mechanisms": len(memory.get("mechanisms") or []),
                           "repeated": len(memory.get("repeated") or []), "excluded": memory.get("excluded")},
            "intelligence_bytes": _size(block) if block is not None else 0,
            **({"intelligence_refused": refused} if refused else {}),
            "operator_only": dict(operator)}  # fmt: skip


def improvement_intelligence(session: Session, content: Mapping[str, Any], evaluations: Mapping[str, Any],
                             version: str, anc: Mapping[str, Mapping[str, Any]],
                             statistical: Sequence[Mapping[str, Any]], *, structural: bool = False
                             ) -> tuple[dict[str, Any] | None, dict[str, Any]]:  # fmt: skip
    """WS-DE (techi-generator/8 improvement rounds): the intelligence block (PARENT_EVIDENCE, the diagnostic lessons of
    the lineage selected by ``lesson_retrieval``, the mechanism guidance of ``mechanism_memory``, sample and directional
    guidance) and the learning record of the request (counts by tier and kind, bytes, retrieval statistics; never
    sent). Firewall-checked: a refused block is not sent (recorded with its code)."""
    from maq_api.research import mechanism_memory

    merged = _lineage_evals(anc, evaluations)
    built = lineage_diagnostics(session, content, evaluations, anc)
    spec = _spec_of(session, version) or {}
    tf = spec.get("timeframe")
    style = (content.get("generation") or {}).get("style")
    dataset = (content.get("development") or {}).get("dataset")
    ctx = {"timeframe": tf, "style": style, "dataset": dataset}
    memory = mechanism_memory.build(_observations(session, merged, anc, built, str(content.get("name") or ""), ctx,
                                                  classifier_of(content)), ctx)  # fmt: skip
    ident = mechanism_memory.identity(spec, classifier_of(content)) if spec else None
    order = {v: int(i["order"]) for v, i in anc.items()}
    # the parent's lineage = its ancestors AND its descendants (the children of earlier rounds are what it produced)
    family = [*_ancestors(anc, version), *sorted((v for v in anc if version in _ancestors(anc, v)),
                                                 key=lambda v: anc[v]["order"])]  # fmt: skip
    query = {"instrument": spec.get("instrument"), "timeframe": tf, "style": style, "dataset": dataset,
             "version": version, "lineage": family, **({"identity": ident} if ident else {})}  # fmt: skip
    selected, stats = _selected_diagnostics(built, {k: v for k, v in query.items() if v is not None}, order)
    evidence = parent_evidence(session, evaluations, version, anc, memory, classifier_of(content))
    view = mechanism_memory.generator_view(memory, max_mechanisms=MAX_GUIDANCE_MECHANISMS)
    guidance = {**view, **({"parent": mechanism_memory.candidate_guidance(memory, ident)} if ident else {})}
    block: dict[str, Any] | None = {
        "format": INTELLIGENCE_FORMAT,
        **({"parent_evidence": evidence} if evidence is not None else {}),
        "diagnostic_lessons": _compact_diagnostics(selected),
        "mechanism_guidance": guidance,
        "sample_guidance": sample_guidance(session, anc, evaluations, version, built, structural),
        "directional_guidance": {"parent_side_mix": (evidence or {}).get("side_mix"),
                                 "rule": "the side mix is an observation; a long-only or short-only candidate is "
                                         "allowed and is flagged as one-sided (directional_concentration lessons "
                                         "say where one side dominated)"},
    }  # fmt: skip
    refused = None
    try:
        firewall.check({"intelligence": block}, "generator")
    except firewall.FirewallRefused as error:  # fail closed: nothing of it is sent
        block, refused = None, error.code
    run = _gating(merged.get(version)) or {}
    record = _learning_record(statistical, built, selected, stats, memory, block, refused,
                              {"random_p95_net": run.get("benchmark_p95")})  # fmt: skip
    return block, record


def initial_intelligence(session: Session, key: str, template_id: str, content: Mapping[str, Any]
                         ) -> tuple[dict[str, Any] | None, dict[str, Any]]:  # fmt: skip
    """WS-DE (techi-generator/8 initial generations): the diagnostic lessons and the mechanism guidance of EARLIER
    campaigns of the template's instrument and timeframe (newest campaign first, at most ``MAX_INITIAL_VERSIONS``
    versions) and the sample guidance. Firewall-checked; [] / none when nothing relevant exists."""
    from maq_api.research import mechanism_memory

    built, order, memory, query = earlier_memory(session, key, template_id, content, classifier_of(content))
    selected, stats = _selected_diagnostics(built, query, order)
    block: dict[str, Any] | None = {
        "format": INTELLIGENCE_FORMAT, "diagnostic_lessons": _compact_diagnostics(selected),
        # techi-generator/9: HISTORY gives the same mechanisms with their rules and results
        **({} if is_v9(content) else {"mechanism_guidance": mechanism_memory.generator_view(
            memory, max_mechanisms=MAX_GUIDANCE_MECHANISMS)}),
        "sample_guidance": sample_guidance(session, {}, {}, None, built),
    }  # fmt: skip
    refused = None
    try:
        firewall.check({"intelligence": block}, "generator")
    except firewall.FirewallRefused as error:
        block, refused = None, error.code
    return block, _learning_record([], built, selected, stats, memory, block, refused, {})


def earlier_memory(session: Session, key: str, template_id: str, content: Mapping[str, Any], classifier: int = 1
                   ) -> tuple[dict[str, list[dict[str, Any]]], dict[str, int], dict[str, Any], dict[str, Any]]:  # fmt: skip
    """The diagnostics (per version), their order, the ``techi-mechanism-memory/1`` and the query of the EARLIER
    campaigns of the template's instrument and timeframe (development observations only; shared by the initial
    intelligence and the SF2 learning-guided mutation)."""
    from maq_api.research import mechanism_memory

    template = _spec_of(session, template_id) or {}
    instrument, tf = template.get("instrument"), template.get("timeframe")
    style = (content.get("generation") or {}).get("style")
    built: dict[str, list[dict[str, Any]]] = {}
    observations: list[dict[str, Any]] = []
    order: dict[str, int] = {}
    docs = sorted(cv.documents(session, KIND), key=lambda x: str(x["key"]), reverse=True)
    for rank_, d in enumerate(docs):
        if d["key"] == key or len(order) >= MAX_INITIAL_VERSIONS:
            continue
        doc = cv.get_version(session, KIND, d["key"], d["latest_version"]).content
        evals = (doc.get("outcome") or {}).get("evaluations") or {}
        if not evals:
            continue
        anc = ancestry(session, doc, evals)
        mine: dict[str, list[dict[str, Any]]] = {}
        for v in sorted(evals):
            spec = _spec_of(session, v)
            if v in order or not spec or spec.get("instrument") != instrument or spec.get("timeframe") != tf:
                continue
            if len(order) >= MAX_INITIAL_VERSIONS:
                break
            order[v] = len(docs) - rank_
            mine[v] = version_diagnostics(session, _lineage_evals(anc, evals), v, anc, campaign=str(d["key"]),
                                          classifier=classifier)
        built.update(mine)
        ctx = {"timeframe": tf, "dataset": (doc.get("development") or {}).get("dataset"),
               "style": (doc.get("generation") or {}).get("style")}
        observations += _observations(session, {v: _lineage_evals(anc, evals)[v] for v in mine}, anc, mine,
                                      str(d["key"]), ctx, classifier)  # fmt: skip
    query_ctx = {"timeframe": tf, "style": style, "dataset": (content.get("development") or {}).get("dataset")}
    memory = mechanism_memory.build(observations, query_ctx)
    query = {k: v for k, v in {"instrument": instrument, **query_ctx}.items() if v is not None}
    return built, order, memory, query


def compact_intelligence(block: Mapping[str, Any]) -> dict[str, Any]:
    """WS-DE: the intelligence block of a recovery request (fewer diagnostic lessons, attempts and mechanisms;
    firewall-checked like the original)."""
    out = dict(block)
    diag = dict(block.get("diagnostic_lessons") or {})
    diag["lessons"] = list(diag.get("lessons") or [])[:8]
    out["diagnostic_lessons"] = diag
    if isinstance(block.get("mechanism_guidance"), Mapping):
        g = dict(block["mechanism_guidance"])
        g["mechanisms"] = list(g.get("mechanisms") or [])[:6]
        out["mechanism_guidance"] = g
    if isinstance(block.get("parent_evidence"), Mapping):
        pe = dict(block["parent_evidence"])
        pe["attempts"] = list(pe.get("attempts") or [])[-4:]
        pe["failed_mechanisms"] = list(pe.get("failed_mechanisms") or [])[:4]
        out["parent_evidence"] = pe
    firewall.check({"intelligence": out}, "generator")
    return out


def learning_summary(session: Session, content: Mapping[str, Any], evaluations: Mapping[str, Any]) -> dict[str, Any]:
    """WS-DE (v8 outcomes): the diagnostic lessons of every evaluated version by kind (transparency; never a verdict)."""
    anc = ancestry(session, content, evaluations)
    built = {v: items for v, items in lineage_diagnostics(session, content, evaluations, anc).items() if v in evaluations}
    by_kind: dict[str, int] = {}
    for items in built.values():
        for x in items:
            by_kind[str(x["kind"])] = by_kind.get(str(x["kind"]), 0) + 1
    return {"format": LEARNING_FORMAT, "versions": len(built), "diagnostic_lessons": sum(len(x) for x in built.values()),
            "by_kind": dict(sorted(by_kind.items())),
            "by_version": {v: sorted({str(x["kind"]) for x in items}) for v, items in sorted(built.items())}}  # fmt: skip


# ---------------------------------------------------------------------------- the tick
@dataclass
class TickResult:
    key: str
    submitted: int = 0
    events: list[str] = field(default_factory=list)


def _experiment(session: Session, actor: str, content: dict[str, Any], key: str, planned: list[Planned],
                state: Mapping[str, Mapping[str, Any]]) -> str | None:  # fmt: skip
    """Register every new campaign evidence record in the campaign's experiment with its trial kind (OD-39).

    WA-1 (T7): a gating record of a linked campaign whose job re-runs, under another gap policy, an evaluation that
    already has evidence in the same experiment is a ``methodology_reevaluation`` of that record (N_raw, never a new
    N_sel unit). A first robustness run keeps the current rule (``correlated``)."""
    from maq_api.services import research_experiments as exps

    gating_ev = {
        (p.stage, p.strategy_version): state[p.spec_sha256]["evidence"]
        for p in planned
        if p.role == "gating"
    }
    existing = content.get("experiment")
    have: set[str] = set()
    version = 0
    if existing is not None:
        version = cv.latest_version(session, exps.KIND, existing)
        have = {
            t["evidence_id"]
            for t in cv.get_version(session, exps.KIND, existing, version).content["trials"]
        }
    roles = content.get("roles") or {}
    trials: list[dict[str, Any]] = []
    for p in planned:
        ev = state[p.spec_sha256]["evidence"]
        if not ev:
            continue
        parent_gating = gating_ev.get((p.stage, p.strategy_version))
        prior = _reevaluated(session, content, p, have) if ev not in have else None
        if prior is not None:
            trials.append({"evidence_id": ev, "kind": "methodology_reevaluation", "parent": prior,
                           "note": f"the same evaluation re-run under gap_policy {p.spec['gap_policy']} "
                                   "(WA-1 design R; an execution, never a new selection unit)"})  # fmt: skip
        elif p.role == "stress":
            if not parent_gating:
                continue  # registered once its gating record exists
            trials.append({"evidence_id": ev, "kind": "stress_scenario", "parent": parent_gating})
        elif p.stage == "robustness":
            parent = gating_ev.get(("development", p.strategy_version))
            trials.append({"evidence_id": ev, "kind": "correlated", "parent": parent,
                           "note": "robustness on a second, independent D source (counted, OD-39)"})  # fmt: skip
        else:
            role = roles.get(p.strategy_version) or {}
            generated = next(
                (g for g in content.get("generated") or [] if g["version"] == p.strategy_version),
                None,
            )
            kind = (
                "optimization"  # v03.9.9 (H4): a Python parameter variant (selection over parameters is selection)
                if (generated or {}).get("origin") == OPTIMIZATION_ORIGIN
                else "variant"
                if (role.get("kind") == "variant" or generated)
                else "independent_hypothesis"
            )
            source = role.get("parent") or (generated or {}).get("parent")
            parent = gating_ev.get(("development", source)) if source else None
            trials.append({"evidence_id": ev, "kind": kind, "parent": parent})
    if not trials:
        return content.get("experiment")
    if existing is None:
        made = exps.create(session, actor, {"title": f"Campaign {key}: {content['name']}"[:120],
                                            "purpose": "development", "profile": "RESEARCH", "hypotheses": [],
                                            "trials": [t for t in trials if t["kind"] != "stress_scenario"
                                                       or t["parent"] in {x["evidence_id"] for x in trials}],
                                            "note": f"automated campaign {key}"})  # fmt: skip
        return str(made["key"])
    new = [t for t in trials if t["evidence_id"] not in have]
    new = [
        t
        for t in new
        if t.get("parent") is None or t["parent"] in have | {x["evidence_id"] for x in new}
    ]
    if new:
        exps.append_trials(
            session, actor, existing, new, base_version=version, note="campaign evidence"
        )
    return str(existing)


def _reevaluated(
    session: Session, content: Mapping[str, Any], p: Planned, have: set[str]
) -> str | None:
    """WA-1 (T7): the evidence id of the SAME evaluation (strategy, dataset, costs, window, seed; any attempt) under
    the legacy gap policy, when this gating run of a linked campaign (recovery / robustness resumption) carries a gap
    policy and that record is already a trial of the campaign's experiment; else None."""
    linked = content.get("recovery") or content.get("methodology_change") or \
        (content.get("robustness") or {}).get("substitution")  # fmt: skip
    if p.role != "gating" or not linked or not have or "gap_policy" not in p.spec:
        return None
    legacy = {k: v for k, v in p.spec.items() if k != "gap_policy"}
    found = session.scalars(select(ResearchEvidence.evidence_id)
                            .where(ResearchEvidence.job_spec_sha256.in_(_attempt_shas(legacy)))
                            .order_by(ResearchEvidence.evidence_id)).all()  # fmt: skip
    return next((str(e) for e in found if e in have), None)


def tick(session: Session, key: str, *, store: Store, now: datetime | None = None) -> TickResult:
    """Advance one running campaign by one idempotent step. Safe to repeat and to resume after a restart.

    AI generation and improvement are never called here (the worker holds no credential and has no egress): the
    tick QUEUES an AI request (``content["ai"]``) and the api answers it (``ai_step``) through the factory generator.
    While a request is open the campaign waits."""
    now = now or _now()
    result = TickResult(key)
    base_version, content = latest(session, key)
    if content["status"] != "running":
        return result
    actor = str(cv.get_version(session, KIND, key, 1).created_by or "research-orchestrator")
    limits = content["limits"]
    started = next((_aware(e["at"]) for e in reversed(content["events"]) if e["event"] in ("start", "resume")),
                   now)  # fmt: skip
    first_start = next(
        (_aware(e["at"]) for e in content["events"] if e["event"] == "start"), started
    )
    over_time = now - first_start > timedelta(hours=float(limits["max_duration_hours"]))
    index = store.index()
    ai_ok, ai_why = generation_status()
    changed = False
    from maq_api.evolution import controller as evolution

    # 1. generation (mode generate): one queued request per selected template, answered by the api (SF2: never for
    # local algorithmic research; hybrid evolution keeps it as the AI seeds)
    if content["mode"] == "generate" and not _ai_of(content, "generate") and not over_time \
            and evolution.research_mode(content) != "local":  # fmt: skip
        if not ai_ok:
            content["events"].append(
                {"at": _iso(now), "event": "generation_unavailable", "reason": ai_why}
            )
            content["status"], changed = "completed", True
            content["outcome"] = {"result": INCONCLUSIVE, "evaluation": "incomplete", "candidates": [], "rejected": [],
                                  "incomplete": [], "evaluations": {}, "reason": ai_why,
                                  "technical_failures": [generation_unavailable_failure(ai_why)]}  # fmt: skip
            _write(
                session,
                actor,
                key,
                content,
                "campaign completed: generation unavailable",
                base_version,
            )
            result.events.append("completed")
            return result
        templates = list(content["generation"]["templates"])
        total = version_allocation(content)["initial"]  # v03.9.6: never the improvement reserve (SF2.1: nor finalists)
        for n, tpl in enumerate(templates):
            share = min(
                math.ceil(total / len(templates)), total - n * math.ceil(total / len(templates)), 10
            )
            if share > 0:
                request = _ai_request(key, "generate", tpl, share, now)
                try:  # v03.9.5: lessons of earlier campaigns of this instrument and timeframe (fail closed: none)
                    diverse = allocation_policy(content)
                    history = (history_v2.build(session, key, tpl, diversity=diverse, classifier=classifier_of(content))
                               if is_v9(content) else history_block(session, key, tpl, diversity=diverse))  # fmt: skip
                except firewall.FirewallRefused:
                    history = None
                if history is not None:
                    request["history"] = history
                if is_v8(content):  # WS-DE: diagnostic lessons and mechanism guidance of earlier campaigns
                    intelligence, learned = initial_intelligence(session, key, tpl, content)
                    if intelligence is not None:
                        request["intelligence"] = intelligence
                    request["learning"] = learned
                content.setdefault("ai", []).append(request)
        changed = True
    # 1b. SF2: the evolution step (screening jobs, population, frozen finalists, the one selection look, the selected
    # finalists registered as generated versions); idempotent, never an AI call
    evolution_pending = False
    if evolution.is_evolution(content) and not over_time:
        evo_step = evolution.step(session, key, content, store=store, now=now, actor=actor, ai_available=ai_ok)
        evolution_pending = bool(evo_step["pending"])
        changed = changed or bool(evo_step["changed"])
        result.events.extend(evo_step["events"])
    # 2. strategies staged for the worker
    for v in strategies(content):
        staged = _spec_of(session, v)
        if staged is not None:
            store.ensure_strategy(v, staged)
    # 3. plan, progress, robustness for development passes
    planned, problems = plan(session, content, index)
    state = progress(session, planned)
    evaluations = evaluate(session, content, planned, state)
    robust_for = [
        v
        for v, e in evaluations.items()
        if e["stages"].get("development", {}).get("status") == "pass"
    ]
    if robust_for and content["robustness"]["enabled"]:
        planned, problems = plan(session, content, index, robust_for)
        state = progress(session, planned)
    # 4. submission within the backtest budget (idempotent: an existing spec is never queued twice)
    # a job withdrawn before it ran (another campaign's cancel; shared spec hash) never consumed a backtest
    withdrawn = {sha for sha, s in state.items()
                 if s["state"] == "failed" and _code(s["error"]) == "cancelled_by_campaign"}  # fmt: skip
    submitted_before = sum(1 for sha, s in state.items() if s["state"] != "not_submitted" and sha not in withdrawn)
    budget = int(limits["max_backtests"]) - submitted_before
    limit_hit = over_time
    for p in executable(planned):  # H9: a run the dataset cannot execute is never submitted (nor retried)
        s = state[p.spec_sha256]
        if p.spec_sha256 in withdrawn and not over_time:
            if budget <= 0:
                limit_hit = True
                break
            if requeue_withdrawn(session, p.spec_sha256):
                content["events"].append({"at": _iso(now), "event": "requeued_withdrawn", "spec": p.spec_sha256})
                budget -= 1
                result.submitted += 1
                changed = True
            continue
        if (
            s["state"] == "failed"
            and _infra(s["error"])
            and _retries(content, p) < MAX_RETRIES
            and not over_time
        ):
            if budget <= 0:
                limit_hit = True
                break
            _retry(session, content, p, now)
            budget -= 1
            result.submitted += 1
            changed = True
            continue
        if s["state"] != "not_submitted" or over_time:
            continue
        if budget <= 0:
            limit_hit = True
            break
        jobs.submit(session, p.spec, operator_id=actor if len(actor) == 32 else None)
        budget -= 1
        result.submitted += 1
    if result.submitted:
        state = progress(session, planned)
    # 4b. P1-10: the explicit campaign -> job links of this plan (submitted, adopted from another campaign, requeued,
    # retried), in this transaction; record only: nothing above or below reads them
    from maq_api.research import campaign_jobs

    campaign_jobs.record_tick(session, key, content, planned, now)
    # 5. experiment registration of new evidence
    exp = _experiment(session, actor, content, key, planned, state)
    if exp != content.get("experiment"):
        content["experiment"], changed = exp, True
    # 6. improvement iterations (bounded, documented hypothesis, firewall-checked context)
    evaluations = evaluate(session, content, planned, state)
    running = any(s["state"] in ("queued", "leased") for s in state.values())
    unsent = any(state[p.spec_sha256]["state"] == "not_submitted" for p in executable(planned))
    ai_open = any(r["status"] in AI_OPEN for r in content.get("ai") or [])
    # past a limit, unsent jobs are never sent; an open AI request is always waited for (it may hold a reservation)
    pending = running or (unsent and not limit_hit) or ai_open or evolution_pending
    # v03.9.9 (H4): a hybrid campaign explores parameter spaces in Python first (no AI call); AI is asked only when no
    # exploration is possible (OPTIMIZATION_POLICY["escalation"]), within the existing AI limits below
    escalation: str | None = None
    excluded: list[dict[str, Any]] | None = None  # P1-01: the Python parents refused for lack of evidence (recorded)
    if not pending and not over_time and not limit_hit and hybrid(content):
        nxt = optimization_plan(session, content, evaluations, len(executable(planned)), key)
        if "parent" in nxt:
            made = optimization_cycle(session, key, content, nxt, actor, now)
            changed = True
            pending = bool(made)
            if made:
                result.events.append(f"optimization:{len(made)}")
        else:
            escalation = str(nxt["none"])
            excluded = nxt.get("excluded")
    if not pending and not over_time and limits["max_iterations"] > _iterations_used(content):
        # v03.9.6: deterministic stopping (budget, limits, stagnation, duplicates, technical failures, no parent)
        if ai_ok and improvement_stop(session, key, content, evaluations) is None:
            # v03.9.7 (D1-D3): the evolution policy (EVOLUTION): parent-eligible versions only, the elite preserved,
            # never an inferior variant; the merit order (no novelty bonus) inside each class
            anc = ancestry(session, content, evaluations)
            order = parent_candidates(session, content, evaluations, anc)
            best = elite(anc)
            manual = (content.get("continuation") or {}).get("parent")
            ranked = [r["version"] for r in improvement_order(session, content, evaluations)]
            depths = {x["version"]: x["generation"] for x in lineage(content, evaluations)}
            depths.update({str(k): int(v) for k, v in ((content.get("continuation") or {}).get("depths") or {}).items()
                           if k not in depths})  # fmt: skip
            selectable = (anti_waste_order(order, anc, evaluations) if is_v8(content)  # WS-DE: ANTI_WASTE
                          else [r for r in order if r["selectable"]])  # fmt: skip
            for merit in selectable:
                version_id = merit["version"]
                ancestors = _ancestors(anc, version_id)
                try:
                    context = learning_context(session, content, evaluations, version_id,
                                               siblings=[v for v in ranked if v != version_id],
                                               ancestors=ancestors, extra=_evals_of(anc))  # fmt: skip
                except (
                    firewall.FirewallRefused
                ) as error:  # fail closed: nothing is sent, the campaign goes on
                    content.setdefault("iterations", []).append({"at": _iso(now), "source": version_id,
                                                                 "skipped": True, "result": f"firewall: {error.code}"})  # fmt: skip
                    changed = True
                    continue
                if not context[
                    "development_lessons"
                ]:  # only eligible development evidence is learned from
                    content.setdefault("iterations", []).append(
                        {
                            "at": _iso(now),
                            "source": version_id,
                            "skipped": True,
                            "result": "no eligible development lesson (techi-dev-learning-policy/3): not improved",
                        }
                    )
                    changed = True
                    continue
                used = [x["lesson_id"] for x in context["development_lessons"]]
                timeframe = str((_spec_of(session, version_id) or {}).get("timeframe"))
                template = next((t for t in content["generation"]["templates"]
                                 if (ai_template(session, t) or {}).get("timeframe") == timeframe), None)  # fmt: skip
                if (
                    template is None
                ):  # never a manufactured template: no genuine evidence-backed one, no round
                    content.setdefault("iterations", []).append(
                        {
                            "at": _iso(now),
                            "source": version_id,
                            "skipped": True,
                            "result": f"no generator-ready template of timeframe {timeframe}: not improved",
                        }
                    )
                    changed = True
                    continue
                left = remaining_capacity(content, "improvement")  # SF2.1: the hard limit (and owed finalists)
                per_round = allocation(limits, content["mode"])["per_round"]
                earlier = sum(1 for r in content.get("ai") or [] if r.get("kind") == "improve"
                              and r.get("source") == version_id and not r.get("retry_of"))  # fmt: skip
                request = _ai_request(
                    key, "improve", template, min(left, per_round, 10), now, source=version_id, attempt=earlier
                )
                # v03.9.9 (H5): proactive compaction (repeated lesson metadata once, the leading lessons that fit)
                before = context["development_lessons"][:30]
                lessons_sent, shared = compact_lessons(before, MAX_IMPROVEMENT_LESSON_BYTES)
                used = [str(x["lesson_id"]) for x in lessons_sent]
                request["improvement"] = {"format": "techi-improvement/1", "parent_version": version_id,
                                          "parent_spec": context["spec"], "lessons": lessons_sent,
                                          "lesson_ids": used, "policy_sha256": context["development_policy"],
                                          **({"shared": shared} if shared else {})}  # fmt: skip
                request["context"] = {"format": CONTEXT_FORMAT, "lessons": [len(before), len(lessons_sent)],
                                      "lesson_bytes": [_size(before), _size(lessons_sent) + _size(shared)]}  # fmt: skip
                if not content["generation"].get("effort"):  # v03.9.9 (H5): improvement default high (if offered)
                    from maq_api.factory import research_models as rm

                    entry = rm.require_verified(str(content["generation"]["model"]))
                    floor = (rm.output_limit(entry, "high") * float(entry.pricing.output_per_mtok) / 1_000_000
                             if entry.pricing and "high" in entry.capabilities.effort_levels else None)  # fmt: skip
                    ai_left = float(content["limits"]["max_ai_usd"]) - ai_spent(session, key)
                    if floor is not None and ai_left >= HIGH_EFFORT_HEADROOM * floor:  # else the model default (never a refusal)
                        request["effort"] = "high"
                with contextlib.suppress(firewall.FirewallRefused):  # v03.9.7 (D4): the lineage memory (D fields only)
                    request["improvement"]["memory"] = research_memory(session, content, evaluations, version_id, anc)
                if is_v8(content):  # WS-DE: improvement intelligence (firewall-checked) and the request's learning record
                    structural = bool((merit.get("anti_waste") or {}).get("structural_exploration"))
                    intelligence, learned = improvement_intelligence(session, content, evaluations, version_id, anc,
                                                                     lessons_sent, structural=structural)  # fmt: skip
                    if intelligence is not None:
                        request["intelligence"] = intelligence
                    request["learning"] = learned
                content.setdefault("ai", []).append(request)
                if escalation is not None:  # v03.9.9 (H4): why the hybrid campaign asks AI now (explainable)
                    content.setdefault("optimization", {"format": OPTIMIZATION_FORMAT, "cycles": [], "escalations": []})
                    content["optimization"].setdefault("escalations", []).append(
                        {"at": _iso(now), "reason": escalation, "request": request["id"], "parent": version_id,
                         **({"excluded": excluded} if excluded else {})})  # fmt: skip
                content.setdefault("iterations", []).append({"at": _iso(now), "source": version_id,
                                                             "request": request["id"], "lessons": used,
                                                             "lesson_sources": context.get("lesson_sources", []),
                                                             "selection": {"policy": EVOLUTION["format"],
                                                                           "merit_order": IMPROVEMENT_SELECTION["format"],
                                                                           "manual": version_id == manual,
                                                                           "elite_version": best["version"] if best else None,
                                                                           **merit},
                                                             "generation": depths.get(version_id, 0) + 1})  # fmt: skip
                changed = True
                break  # one improvement attempt per tick
            pending = any(
                True for g in content.get("generated") or [] if g["version"] not in evaluations
            ) or any(r["status"] in AI_OPEN for r in content.get("ai") or [])
    # 7. completion: ranking, learning summary, exploratory PAPER eligibility
    if not pending and (limit_hit or not _more_work(session, key, content, evaluations, len(executable(planned)))):
        if limit_hit:
            withdrawn_jobs = cancel_queued(
                session,
                [p.spec_sha256 for p in planned if state[p.spec_sha256]["state"] == "queued"],
            )
            content["events"].append(
                {"at": _iso(now), "event": "limit_reached", "withdrawn_jobs": withdrawn_jobs}
            )
        outcome = rank(evaluations)
        outcome["evaluation"] = completeness(evaluations, problems, limit_hit)
        ai_problems = [r for r in content.get("ai") or [] if r["status"] in AI_PROBLEMS and not _recovered(content, r)]
        # v03.9.8: a failed AI request is a technical gap of the GENERATION, not of the backtests: it makes the
        # evaluation incomplete only when the initial generation failed or nothing was evaluated; a failed
        # improvement round leaves every evaluated version fully evaluated (outcome["generation"] records it)
        evaluated_runs = any(r.get("evidence") for e in evaluations.values()
                             for st in (e.get("stages") or {}).values() for r in st.get("runs") or [])  # fmt: skip
        if ai_problems and outcome["evaluation"] == "complete" and (
                not evaluated_runs or any(r.get("kind") not in OPTIONAL_AI_KINDS for r in ai_problems)):  # fmt: skip
            outcome["evaluation"] = "completed_with_technical_errors"
        outcome["ai"] = {"requests": len(content.get("ai") or []), "problems": len(ai_problems),
                         "spent_usd": ai_spent(session, key)}  # fmt: skip
        outcome["generation"] = generation_summary(content)
        if outcome["result"] == NO_CANDIDATE and outcome["evaluation"] != "complete":
            outcome["result"] = (
                INCONCLUSIVE  # never a financial conclusion from an incomplete evaluation
            )
        if outcome["result"] == NO_CANDIDATE and is_v9(content) and not evaluations:
            outcome["result"] = INCONCLUSIVE  # an answer without an idea is valid, and nothing was evaluated
        outcome["technical_failures"] = technical_failures(evaluations) + ai_failures(session, content)
        outcome["problems"] = problems
        # v03.9.6: why the improvement loop stopped, the version allocation and the parent-versus-child lineage
        outcome["stop"] = (improvement_stop(session, key, content, evaluations) if (content.get("generation") or {})
                           .get("templates") else None) or ({"reason": "limit_reached", "detail": "a backtest or "
                           "duration limit was reached"} if limit_hit else {"reason": "evaluation_complete",
                           "detail": "every planned evaluation finished"})  # fmt: skip
        outcome["allocation"] = version_allocation(content)  # SF2.1: finalist-aware for VERSION_ALLOCATION campaigns
        if allocation_policy(content) and hybrid(content):  # P1-01: why Python stopped, with every exclusion
            last = optimization_plan(session, content, evaluations, len(executable(planned)), key,
                                     check_storage=False)  # host disk state never enters a recorded outcome
            outcome["exploration"] = {"policy": ALLOCATION_POLICY, "python": last.get("none"),
                                      "excluded": last.get("excluded") or [],
                                      "exhausted_mechanisms": mechanism_exhaustion(
                                          session, content, evaluations, ancestry(session, content, evaluations))}  # fmt: skip
        outcome["lineage"] = lineage(content, evaluations)
        if is_v8(content):  # WS-DE: the diagnostic lessons of every evaluated version (absent for earlier campaigns)
            outcome["learning"] = learning_summary(session, content, evaluations)
        outcome["exploratory_paper"] = _paper_eligibility(session, content, evaluations)
        outcome["executions"] = sum(1 for s in state.values() if s["evidence"])
        outcome["evaluations"] = evaluations
        content["outcome"], content["status"], changed = (
            outcome,
            ("stopped_limit" if limit_hit else "completed"),
            True,
        )
        content["events"].append(
            {"at": _iso(now), "event": content["status"], "result": outcome["result"]}
        )
    if changed:
        try:
            with session.begin_nested():
                _write(
                    session,
                    actor,
                    key,
                    content,
                    f"campaign step ({content['status']})",
                    base_version,
                )
        except (
            cv.VersionError
        ):  # the api answered an AI request meanwhile: the next tick re-reads and goes on
            result.events.append("conflict")
            return result
        result.events.append(content["status"])
    return result


def _infra(error: str | None) -> bool:
    return (
        bool(error)
        and any(code in str(error) for code in INFRA_ERRORS)
        and "cancelled_by_campaign" not in str(error)
    )


def _retries(content: Mapping[str, Any], p: Planned) -> int:
    return sum(
        1 for e in content["events"] if e.get("event") == "retry" and e.get("spec") == p.spec_sha256
    )


def _retry(session: Session, content: dict[str, Any], p: Planned, now: datetime) -> None:
    """An infrastructure failure produced no evidence: the same job again with the next seed (a new spec)."""
    attempt = _retries(content, p) + 1
    spec = {**p.spec, "seed": int(p.spec["seed"]) + attempt * 1_000_003 % 2**31}
    jobs.submit(session, spec, operator_id=None)
    content["events"].append({"at": _iso(now), "event": "retry", "spec": p.spec_sha256, "attempt": attempt,
                              "new_spec": jobs.spec_sha256(jobs.parse_spec(spec))})  # fmt: skip


def _more_work(
    session: Session, key: str, content: Mapping[str, Any], evaluations: Mapping[str, Any], planned_jobs: int = 0
) -> bool:
    if hybrid(content) and "parent" in optimization_plan(session, content, evaluations, planned_jobs, key):
        return True  # v03.9.9 (H4): an exploration cycle is still possible (no AI needed)
    ok, _ = generation_status()
    limits = content["limits"]
    if not ok or not (content.get("generation") or {}).get("templates"):
        return False
    return improvement_stop(session, key, content, evaluations) is None and \
        _iterations_used(content) < int(limits["max_iterations"])  # fmt: skip


# ---------------------------------------------------------------------------- the AI step (the api answers a request)
def _ai_of(content: Mapping[str, Any], kind: str) -> list[dict[str, Any]]:
    return [r for r in content.get("ai") or [] if r.get("kind") == kind]


def _ai_request(key: str, kind: str, template: str, candidates: int, now: datetime, *,
                source: str | None = None, retry_of: str | None = None, attempt: int = 0) -> dict[str, Any]:  # fmt: skip
    """One queued AI request. Its id is derived from the campaign, kind, template and source (and, for the one
    permitted retry, the failed request; v03.9.7, for a bounded later attempt from the same parent, its number): the
    same request is never queued twice and never answered twice (the factory child campaign has exactly one call)."""
    tail = (f"|retry:{retry_of}" if retry_of else "") + (f"|attempt:{attempt}" if attempt else "")
    rid = hashlib.sha256(f"{key}|{kind}|{template}|{source or ''}{tail}".encode()).hexdigest()[:16]
    out = {"id": rid, "kind": kind, "template": template, "source": source, "candidates": int(candidates),
           "status": "pending", "at": _iso(now)}  # fmt: skip
    if retry_of:
        out["retry_of"] = retry_of
    return out


def ai_pending(session: Session) -> list[str]:
    """Running campaigns with an open AI request (what the api AI loop answers)."""
    out = []
    for d in cv.documents(session, KIND):
        c = cv.get_version(session, KIND, d["key"], d["latest_version"]).content
        if c.get("status") == "running" and any(
            r.get("status") in AI_OPEN for r in c.get("ai") or []
        ):
            out.append(str(d["key"]))
    return sorted(out)


def _owner(session: Session, key: str) -> str:
    """The operator who configured the campaign (every automatic write of the campaign is made in their name, as the
    worker tick does)."""
    return str(cv.get_version(session, KIND, key, 1).created_by or "research-orchestrator")


def _floor_cents(value: float) -> float:
    return math.floor(max(value, 0.0) * 100 + 1e-9) / 100


def ai_step(open_session: Callable[[], Any], key: str, completion_for: Callable[[str], Any], *,
            actor: str | None = None, now: datetime | None = None,
            store: Path | None = None) -> dict[str, Any]:  # fmt: skip
    """Answer the campaign's oldest open AI request through the EXISTING factory pipeline: a child factory campaign
    (``research_lab.compose`` + ``factory.campaign.create``, techi-generator/5, the template's genuine evidence and
    snapshot, the parent's budget left as its cap, the improvement block for an improvement round), ONE paid call
    (``factory.generator.generate``: reservation committed before the call, the parent's campaign-wide budget checked
    under a lock, no retry) and the registration of every accepted candidate (``factory.dynamic_registry``) as an
    immutable version that the campaign then backtests, stresses, ranks and learns from like any other.

    Restart safe: a request found ``running`` is never called again once its child holds a reservation (a reservation
    without an outcome is ``interrupted`` and counts its reserved estimate). techi-generator/9: the objective is checked
    before anything is paid, the accepted candidates are screened before registration (``store``: the read-only research
    input store with the dataset)."""
    from maq_api.factory import campaign as fc
    from maq_api.factory import generator as fgen
    from maq_api.factory import research_lab
    from maq_api.factory import research_models as rm

    now = now or _now()
    ok, why = generation_status()
    if not ok:
        return {"key": key, "blocked": why}
    answered = False
    with open_session() as s:
        version, content = latest(s, key)
        req = next((r for r in content.get("ai") or [] if r["status"] in AI_OPEN), None)
        if content["status"] != "running" or req is None:
            return {"key": key, "idle": True}
        if req["status"] == "running":
            name = str(req["child"])
            if fc.budget_state(s, fc.get(s, name))[
                "calls_used"
            ]:  # the call happened (or may have): never again
                answered = True
        else:
            name = f"{key}-ai{sum(1 for r in content['ai'] if r.get('child')) + 1:02d}"
            try:
                tpl = ai_template(s, str(req["template"]))
                if tpl is None:
                    raise fc.CampaignError(
                        "the template is no longer generator-ready (evidence or snapshot)"
                    )
                # H1-D1 G3: before anything is paid
                span_problem = protected_dataset_problem(s, content)
                if span_problem:
                    raise fc.CampaignError(span_problem)
                gen = content["generation"]
                if is_v9(content):  # before anything is paid: a contradiction refuses, a doubt is recorded
                    checked = objective_view(s, gen, str(req["template"]), int(req["candidates"]))
                    if checked is not None:
                        req["objective_check"] = checked
                        if checked["refusals"]:
                            raise fc.CampaignError("the objective cannot be met: "
                                                   + "; ".join(x["text"] for x in checked["refusals"]))  # fmt: skip
                fc.lock_parent(s, key)
                left = fc.parent_budget(s, key)["remaining_usd"]
                entry = rm.require_verified(str(gen["model"]))
                # v03.9.8: a recovery request carries its own (lower) effort; otherwise the campaign's
                effort = req.get("effort") or gen.get("effort") or entry.capabilities.default_effort
                # v03.9.5-rc2: the model- and effort-aware output budget of the registry (thinking included), or the
                # larger limit of an explicitly permitted retry; never above the campaign's absolute ceiling
                tokens = min(int(req.get("max_output_tokens") or rm.output_limit(entry, effort)),
                             fc.ABSOLUTE_MAX_OUTPUT_TOKENS)  # fmt: skip
                assert entry.pricing is not None
                floor = tokens * entry.pricing.output_per_mtok / 1_000_000
                cap = _floor_cents(min(left, fc.ABSOLUTE_MAX_USD))
                if cap < floor + 0.01:
                    raise fc.CampaignError(f"{max(left, 0):.4f} USD of the campaign's AI budget is left: too little "
                                           f"for one call of {gen['model']} at effort {effort} ({tokens} output tokens "
                                           f"= {floor:.2f} USD of output alone, thinking included); raise the "
                                           "campaign's AI budget or choose a lower effort")  # fmt: skip
                override = cap > fc.MAX_USD + 1e-9 or tokens > fc.MAX_OUTPUT_TOKENS
                form = research_lab.LabForm(
                    name=name, template_version_id=tpl["template"], server=tpl["server"],
                    research_snapshot_sha256=tpl["snapshot"], model=gen["model"],
                    effort=effort, objective=gen.get("objective"),
                    max_candidates=max(1, min(int(req["candidates"]), fc.MAX_CANDIDATES)), max_calls=1,
                    max_usd=cap, max_output_tokens=tokens,
                    override_reason=f"inside research campaign {key}: its AI budget approved by the operator"
                    if override else None)  # fmt: skip
                pre = research_lab.compose(s, form)
                pre["parent_campaign"] = key
                # v03.9.5: research campaigns generate with techi-generator/6 (the research capability catalog and
                # the HISTORY block); the laboratory keeps /5
                # v03.9.9 (H4): a hybrid campaign asks techi-generator/7 (structure + an optional parameter space)
                pre["generator"] = fgen.GENERATOR_VERSION_V7 if hybrid(content) else fgen.GENERATOR_VERSION_V6
                if is_v8(content):  # WS-DE: techi-generator/8 (the v7 contract + improvement intelligence + /3)
                    pre["generator"] = generator_of(content)
                if classifier_of(content) > mechanism_classes.CLASSIFIER:
                    pre["classifier"] = classifier_of(content)
                # v03.9.9 (H5): the research prompt layout (stable first, compact, single-encoded); an explicit 1-hour
                # cache breakpoint only for improvement rounds of a campaign that can run two or more of them (same
                # effort and stable prefix, so a later round can read what the first one wrote). Recoveries and
                # initial generations are one-off calls: never a cache write that no read could repay.
                pre["prompt_layout"] = fgen.PROMPT_LAYOUT_V2
                if req["kind"] == "improve" and not req.get("retry_of") and \
                        version_allocation(content)["rounds_possible"] >= 2:  # fmt: skip
                    pre["prompt_cache"] = True
                # v03.10.2: the recorded dataset capabilities and the trading style (only when the campaign has them:
                # an earlier campaign's request is byte for byte the earlier one)
                caps = capability_block(content)
                if caps is not None:
                    pre["dataset_capabilities"] = caps
                if gen.get("style"):
                    from maq_api.research import styles

                    tf = str(tpl["timeframe"])
                    pre["style"] = styles.block(str(gen["style"]), tf)
                    pre["exit_bounds"] = styles.exit_bounds(str(gen["style"]), tf)
                if req.get("improvement"):
                    pre["improvement"] = req["improvement"]
                if req.get("history"):
                    pre["history"] = req["history"]
                if req.get("intelligence") and is_v8(content):  # WS-DE: firewall-checked again by the child
                    pre["intelligence"] = req["intelligence"]
                with s.begin_nested():
                    child = fc.create(
                        s,
                        research_lab.raw_bytes(pre),
                        actor,
                        approved_budget_usd=cap if override else None,
                    )
                    # v03.9.5-rc2: the complete request (input + every output token, thinking included) must fit the
                    # campaign budget left BEFORE anything is recorded or paid; otherwise refused with the amount
                    worst = float(fgen.preview(s, child)["estimate_usd"])
                    if worst > cap + 1e-9:
                        raise fc.CampaignError(f"one call of {gen['model']} at effort {effort} with {tokens} output "
                                               f"tokens can cost up to {worst:.4f} USD; {max(left, 0):.4f} USD of the "
                                               f"campaign's AI budget is left (raise it to at least "
                                               f"{worst + (float(content['limits']['max_ai_usd']) - left):.2f} USD or "
                                               "choose a lower effort)")  # fmt: skip
            except (
                fc.CampaignError,
                research_lab.LabError,
                rm.ResearchModelError,
                fgen.GenerationError,
                ValueError,
            ) as error:
                req.update(status="refused", error=str(error)[:300], finished_at=_iso(now))
                _write(s, _owner(s, key), key, content, f"AI request {req['id']} refused", version)
                return {
                    "key": key,
                    "request": req["id"],
                    "status": "refused",
                    "error": req["error"],
                }
            req.update(status="running", child=name, started_at=_iso(now))
            _write(s, _owner(s, key), key, content, f"AI request {req['id']} started", version)
    if answered:
        return _ai_close(open_session, key, content, req, name, None, actor, now, store)
    try:  # the paid-call gates (server ceiling, panel switch, account, price): closed gates leave the request open
        complete = completion_for(name)
    except fgen.GenerationError as error:
        return {"key": key, "request": req["id"], "status": "running", "blocked": str(error)[:300]}
    error_text: str | None = None
    try:
        recorded = fgen.generate(open_session, name, complete, actor)
        if recorded.get("kind") == "failed":  # v03.9.4-rc5: a recorded failure (cut off, refused, unparseable)
            error_text = str(recorded.get("error") or "the generation call failed")[:300]
    except fgen.GenerationError as error:
        error_text = str(error)[:300]
    return _ai_close(open_session, key, content, req, name, error_text, actor, now, store)


def _ai_close(open_session: Callable[[], Any], key: str, content: Mapping[str, Any], req: Mapping[str, Any], child: str,
              error: str | None, actor: str | None, now: datetime, store: Path | None) -> dict[str, Any]:  # fmt: skip
    """The end of an answered request: techi-generator/9 candidates go through the rule screen (outside any transaction)
    before ``_ai_finish`` registers them; evolution seeds and earlier generators do not."""
    screened = None
    if is_v9(content) and error is None and req["kind"] != DIRECTOR_KIND:
        from maq_api.research import screening

        try:
            screened = screening.run(open_session, key, child, store)
        except Exception as fault:  # the answer is paid for: a fault of the screen never holds it back
            log.exception("campaign %s: the rule screen failed", key)
            screened = {"format": screening.FORMAT, "status": "not_checked", "reason": type(fault).__name__, "candidates": []}
    with open_session() as s:
        return _ai_finish(s, key, str(req["id"]), child, error, actor, now, screened)


def _open_slots(session: Session, child: str) -> dict[str, Any] | None:
    """What a techi-generator/9 answer said about the slots it left open (None: an earlier generator, no answer)."""
    from maq_api.db.models import FactoryCampaign, FactoryGenerationRun

    details = session.scalars(select(FactoryGenerationRun.details).join(
        FactoryCampaign, FactoryCampaign.id == FactoryGenerationRun.campaign_id).where(
        FactoryCampaign.name == child, FactoryGenerationRun.kind == "completed")
        .order_by(FactoryGenerationRun.id.desc())).first()  # fmt: skip
    return (details or {}).get("open_slots")


def objective_view(session: Session, generation: Mapping[str, Any], template: str,
                   candidates: int | None = None) -> dict[str, Any] | None:  # fmt: skip
    """``objective_check`` of a campaign's objective on one template: its style's exit bounds and the costs of its recorded
    market research (None: no objective, or not a generator-ready template)."""
    from maq_api.factory import campaign as fc
    from maq_api.research import objective_check, screening, styles

    objective, tpl = generation.get("objective"), ai_template(session, template)
    if not isinstance(objective, str) or tpl is None:
        return None
    tf = str(tpl["timeframe"])
    bounds = fc.day_exit_bounds(tf).model_dump(mode="json")
    if generation.get("style"):
        bounds.update(styles.exit_bounds(str(generation["style"]), tf) or {})
    return {"template": template, "timeframe": tf, **objective_check.check(
        objective, timeframe=tf, exit_bounds=bounds, candidates=candidates,
        time_limit_required=bool(generation.get("style"))
        and styles.profile(str(generation["style"]))["time_exit"] == "max_bars",
        costs=screening.costs_of(session, tpl["snapshot"]))}  # fmt: skip


def objective_problem(session: Session, generation: Mapping[str, Any]) -> str | None:
    """Why no strategy can meet the objective on ANY of the campaign's templates, else None (one that fits is enough:
    the request of a template that cannot is refused before it is paid)."""
    reason = None
    for template in generation.get("templates") or []:
        found = objective_view(session, generation, str(template))
        if not found or not found["refusals"]:
            return None
        reason = reason or "the objective cannot be met: " + "; ".join(x["text"] for x in found["refusals"])
    return reason


def _ai_finish(s: Session, key: str, request_id: str, child: str, error: str | None, actor: str | None,
               now: datetime, screened: Mapping[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
    """Record a request's outcome: the accepted candidates registered as immutable versions of the campaign, the
    child's USD (the factory reservation ledger) and, for an improvement round, a documented hypothesis linked to the
    lessons' evidence."""
    from maq_api.factory import campaign as fc
    from maq_api.factory import dynamic_registry

    version, content = latest(s, key)
    req = next(r for r in content["ai"] if r["id"] == request_id)
    state = fc.budget_state(s, fc.get(s, child))
    req["cost_usd"] = round(float(state["usd_spent"]), 6)
    req["finished_at"] = _iso(now)
    usage = request_usage(s, child)  # v03.9.9 (H5): tokens, thinking, cache writes / reads (as the provider reported)
    if usage:
        req["usage"] = usage
    if state["pending_reservations"]:
        req.update(status="interrupted", error="the paid call has no recorded outcome (a restart or a crash): counted "
                                               "at its reserved estimate and never retried")  # fmt: skip
    elif error and not state["calls_used"]:
        req.update(status="refused", error=error)
    elif error:
        req.update(status="failed", error=error)
        _maybe_retry(s, key, content, req, child, now)
    if req["status"] in AI_PROBLEMS:  # v03.9.8: a technical attempt, recorded on its iteration (never a round)
        for it in content.get("iterations") or []:
            if it.get("request") in (request_id, req.get("retry_of")):
                it.update(technical=True, cost_usd=round(float(it.get("cost_usd") or 0) + float(req["cost_usd"]), 6),
                          result=f"technical: {str(req.get('error') or req['status'])[:200]}")  # fmt: skip
    elif req["kind"] == DIRECTOR_KIND:  # SF2-10: seeds for the evolution only (never registered, never evaluated)
        from maq_api.evolution import controller as evolution

        req.update(status="done", versions=[], accepted_candidates=len(evolution.child_proposals(s, child)))
    else:
        stopped: list[int] = []
        if screened is not None:  # a candidate the screen stopped stays an unregistered proposal: no version, no trial
            stopped = [int(x["candidate"]) for x in screened["candidates"] if x["refused"]]
            req["screen"] = dict(screened)
        keep = [int(x["candidate"]) for x in (screened or {}).get("candidates") or [] if int(x["candidate"]) not in stopped]
        reg = dynamic_registry.register_campaign(s, child, actor, **({"only": keep} if stopped else {}))
        versions = [str(e["version_id"]) for e in reg["candidates"] if e.get("version_id")]
        from maq_api.db.models import FactoryCandidate

        spaces: dict[str, dict[str, Any]] = {}  # v03.9.9 (H4): the candidate's validated parameter space (or refusal)
        for e in reg["candidates"]:
            row = s.get(FactoryCandidate, e.get("candidate")) if e.get("version_id") else None
            research = (row.research or {}) if row is not None else {}
            found = {k: research[k] for k in ("parameter_space", "parameter_space_refused") if research.get(k)}
            if found:
                spaces[str(e["version_id"])] = found
        refused = [e for e in reg["candidates"] if e.get("refused")]
        hyp_key = None
        lessons_used = list((req.get("improvement") or {}).get("lesson_ids") or [])
        if req["kind"] == "improve" and versions:
            lesson = next((x for x in req["improvement"]["lessons"] if x.get("hypothesis")
                           and x["provenance"].get("strategy_version") in (None, req.get("source"))), None)
            if lesson is not None:
                h = lesson["hypothesis"]
                refs = sorted(  # v03.9.5: the hypothesis applies to the parent: only its own evidence is cited
                    {str(x["provenance"]["evidence_id"]) for x in req["improvement"]["lessons"]
                     if x["provenance"].get("strategy_version") in (None, req.get("source"))}
                )
                hyp_key = _hypothesis(s, _owner(s, key),
                                      {"title": f"Improvement round: {h['title']}"[:120],
                                       "family": f"dev-lesson:{lesson['kind']}", "mechanism": h["mechanism"],
                                       "prediction": h["prediction"], "falsification": h["falsification"]},
                                      str(req["source"]), refs)  # fmt: skip
        known = {g["version"] for g in content.get("generated") or []}
        share = req["cost_usd"] / max(len(versions), 1)
        seen = _known_mechanisms(s, content)
        refused_capacity: list[str] = []
        for v in versions:
            if v not in known and v not in content["strategies"] and \
                    remaining_capacity(content, "improvement" if req["kind"] == "improve" else "initial") < 1:  # fmt: skip
                refused_capacity.append(v)  # SF2.1: never beyond the allocation; recorded, never silently dropped
                continue
            if v not in known and v not in content["strategies"]:
                entry: dict[str, Any] = {"version": v, "parent": req.get("source"), "hypothesis": hyp_key,
                                         "cost_usd": round(share, 6), "factory_campaign": child}  # fmt: skip
                if lessons_used:
                    entry["lessons"] = lessons_used
                entry.update(spaces.get(v, {}))
                if (content.get("generation") or {}).get("style"):  # v03.10.2 (C): the style the version was made for
                    entry["style"] = content["generation"]["style"]
                lineage = _mechanism_lineage(s, v, seen, classifier_of(content))
                if lineage is not None:  # v03.9.5: new mechanism or parameter variant; MQL5 parity or research only
                    entry.update(lineage)
                    seen.add(str(lineage["mechanism"]["signature"]))
                    sp = _spec_of(s, v)
                    if sp is not None:
                        from maq_api.factory import candidates as cands

                        seen.add("variant:" + str(cands.mechanism_signature(sp, classifier_of(content))["variant_signature"]))
                content.setdefault("generated", []).append(entry)
        if refused_capacity:
            versions = [v for v in versions if v not in refused_capacity]
            req["capacity_refused"] = refused_capacity
        req.update(status="done", versions=versions, refused_candidates=len(refused))
        if allocation_policy(content):  # P1-02: every refusal by reason (``refused_candidates`` stays the recorded
            # count of registration refusals); the structural-diversity ones logged with their reasons
            diverse = _diversity_refusals(s, child) if req.get("history") else []
            if req.get("history"):
                req["diversity_refusals"] = diverse
            req["refusals"] = {"registration": len(refused), "structural_diversity": len(diverse),
                               "other_validation": _generator_refusals(s, child) - len(diverse),
                               **({"feasibility": len(stopped)} if screened is not None else {})}  # fmt: skip
        if is_v9(content):
            slots = _open_slots(s, child)
            if slots is not None:
                req["open_slots"] = slots
            noted = {int(x["candidate"]): x["warnings"] for x in (screened or {}).get("candidates") or [] if x["warnings"]}
            by_version = {str(e["version_id"]): noted.get(int(e["candidate"])) for e in reg["candidates"] if e.get("version_id")}
            for g in content.get("generated") or []:
                if by_version.get(str(g["version"])):
                    g["warnings"] = by_version[str(g["version"])]
        for it in content.get("iterations") or []:
            if it.get("request") in (request_id, req.get("retry_of")):  # v03.9.8: or the recovery of its request
                it.update(version=versions[0] if versions else None, versions=versions, hypothesis=hyp_key,
                          cost_usd=round(float(it.get("cost_usd") or 0) + req["cost_usd"], 6)
                          if it.get("request") != request_id else req["cost_usd"],
                          result=None if versions else "no candidate passed the factory validation")  # fmt: skip
                if it.get("request") != request_id:
                    it["recovered_by"] = request_id
    _write(s, _owner(s, key), key, content, f"AI request {request_id} {req['status']}", version)
    return {"key": key, "request": request_id, "status": req["status"], "versions": req.get("versions", []),
            "cost_usd": req["cost_usd"], "error": req.get("error")}  # fmt: skip


def _generator_refusals(session: Session, child: str) -> int:
    """P1-02: the candidates of a child factory campaign the generator refused (any validation reason)."""
    from maq_api.db.models import FactoryCampaign, FactoryCandidate

    camp = session.scalars(select(FactoryCampaign).where(FactoryCampaign.name == child)).first()
    if camp is None:
        return 0
    return len(session.scalars(select(FactoryCandidate.id).where(FactoryCandidate.campaign_id == camp.id,
                                                                 FactoryCandidate.status == "refused")).all())  # fmt: skip


def _diversity_refusals(session: Session, child: str) -> list[dict[str, Any]]:
    """P1-02: the candidates of a child factory campaign the generator refused for structural diversity
    (``candidates.DIVERSITY``), with their mechanism and the recorded reason (never silent)."""
    from maq_api.db.models import FactoryCampaign, FactoryCandidate
    from maq_api.factory import candidates as cands

    camp = session.scalars(select(FactoryCampaign).where(FactoryCampaign.name == child)).first()
    if camp is None:
        return []
    out = []
    for row in session.scalars(select(FactoryCandidate).where(FactoryCandidate.campaign_id == camp.id,
                                                              FactoryCandidate.status == "refused")
                               .order_by(FactoryCandidate.id)):  # fmt: skip
        found = [str(p) for p in row.problems or [] if str(p).startswith(cands.DIVERSITY_PROBLEM)]
        if found:
            mech = (row.research or {}).get("mechanism") or {}
            out.append({"candidate": row.id, "position": row.position, "mechanism": mech.get("key"),
                        "variant": mech.get("variant_key"), "reason": found[0][:400]})  # fmt: skip
    return out


def _recovered(content: Mapping[str, Any], request: Mapping[str, Any]) -> bool:
    """v03.9.5-rc2: a failed request whose permitted retry produced versions (its cost and reason stay recorded)."""
    retry = next((r for r in content.get("ai") or [] if r.get("retry_of") == request.get("id")), None)
    return bool(retry and retry.get("status") == "done" and retry.get("versions"))


RECOVERY_FORMAT: Final = "techi-generation-recovery/1"
RECOVERY_LESSONS: Final = 12  # v03.9.8: the compact improvement block of a recovery (the parent's own lessons first)
RECOVERY_ATTEMPTS: Final = 5  # unsuccessful attempts kept in a recovery's memory
RECOVERY_MECHANISMS: Final = 6
RECOVERY_HISTORY_LESSONS: Final = 10


def compact_improvement(improvement: Mapping[str, Any]) -> dict[str, Any]:
    """v03.9.8: the structured improvement block of a recovery request: the parent's spec, its own lessons first and at
    most ``RECOVERY_LESSONS`` in all, and the essential lineage memory (lineage, trade frequency, rules, the first
    unsuccessful attempts and tested mechanisms). Firewall-checked like the original (raises ``FirewallRefused``)."""
    parent = str(improvement.get("parent_version"))
    lessons = list(improvement.get("lessons") or [])
    own = [x for x in lessons if (x.get("provenance") or {}).get("strategy_version") in (None, parent)]
    kept = (own + [x for x in lessons if x not in own])[:RECOVERY_LESSONS]
    out = {**improvement, "lessons": kept, "lesson_ids": [str(x["lesson_id"]) for x in kept]}
    memory = improvement.get("memory")
    if isinstance(memory, Mapping):
        out["memory"] = {**memory, "unsuccessful_attempts": list(memory.get("unsuccessful_attempts") or [])[:RECOVERY_ATTEMPTS],
                         "tested_mechanisms": list(memory.get("tested_mechanisms") or [])[:RECOVERY_MECHANISMS]}  # fmt: skip
    firewall.check({"improvement": out}, "generator")
    return out


def compact_history(history: Mapping[str, Any]) -> dict[str, Any]:
    """v03.9.8: the history block of a recovered initial generation (fewer quoted lessons; firewall-checked)."""
    kept = list(history.get("lessons") or [])[:RECOVERY_HISTORY_LESSONS]
    out = {**history, "lessons": kept, "lesson_ids": [str(x["lesson_id"]) for x in kept],
           "tested_mechanisms": list(history.get("tested_mechanisms") or [])[:15]}
    firewall.check(out, "generator")
    return out


def _lower_effort(levels: Sequence[str], effort: str) -> str:
    """One pre-registrable reasoning level lower (the lowest stays)."""
    return levels[levels.index(effort) - 1] if effort in levels and levels.index(effort) > 0 else effort


def _maybe_retry(s: Session, key: str, content: dict[str, Any], req: dict[str, Any], child: str,
                 now: datetime) -> None:  # fmt: skip
    """At most ONE controlled retry of a cut-off answer (stop_reason max_tokens); nothing incomplete is ever parsed and
    the failed call's cost and reason stay recorded. The budget is checked again (worst case, before anything is
    reserved) and the factory reservation is transactional when the retry is called (``ai_step``).

    * v03.9.5-rc2, with ``generation.retry_on_truncation``: twice the failed output limit, while one is supported.
    * v03.9.8, otherwise (automatic): the SAME parent / template with a compact structured context
      (``compact_improvement`` / ``compact_history``), half the requested versions and one reasoning level lower,
      at the same output limit (``techi-generation-recovery/1``). A recovery is never retried again."""
    from maq_api.factory import campaign as fc
    from maq_api.factory import research_models as rm

    if TRUNCATED not in str(req.get("error") or "") or req.get("retry_of"):
        return
    gen = content.get("generation") or {}
    used = int(fc.get(s, child).preregistration["budget"]["max_output_tokens"])
    larger = min(used * 2, fc.ABSOLUTE_MAX_OUTPUT_TOKENS)
    if gen.get("retry_on_truncation") and larger > used:
        retry = _ai_request(key, str(req["kind"]), str(req["template"]), int(req["candidates"]), now,
                            source=req.get("source"), retry_of=str(req["id"]))  # fmt: skip
        retry["max_output_tokens"] = larger
        for carried in ("improvement", "history", "effort", "intelligence"):  # WS-DE: + intelligence
            if req.get(carried):
                retry[carried] = req[carried]
        content.setdefault("ai", []).append(retry)
        req["retry"] = {"queued": True, "request": retry["id"], "mode": "larger_output", "max_output_tokens": larger}
        return
    entry = rm.require_verified(str(gen["model"]))
    effort = str(req.get("effort") or gen.get("effort") or entry.capabilities.default_effort)
    lower = _lower_effort(list(entry.capabilities.effort_levels), effort)
    candidates = max(1, int(req["candidates"]) // 2)
    retry = _ai_request(key, str(req["kind"]), str(req["template"]), candidates, now, source=req.get("source"),
                        retry_of=str(req["id"]))  # fmt: skip
    try:
        if req.get("improvement"):
            retry["improvement"] = compact_improvement(req["improvement"])
        if req.get("history"):
            retry["history"] = compact_history(req["history"])
        if req.get("intelligence"):  # WS-DE: fewer diagnostic lessons, attempts and mechanisms
            retry["intelligence"] = compact_intelligence(req["intelligence"])
    except firewall.FirewallRefused as error:  # fail closed: no recovery with a context the firewall refuses
        req["retry"] = {"queued": False, "reason": f"recovery context refused by the firewall: {error.code}"}
        return
    retry.update(effort=lower, max_output_tokens=used)
    retry["recovery"] = {"format": RECOVERY_FORMAT, "of": req["id"], "reason": "cut off (stop_reason max_tokens)",
                         "effort": [effort, lower], "candidates": [int(req["candidates"]), candidates],
                         "max_output_tokens": used,
                         "context_bytes": [_size(req.get("improvement") or req.get("history")),
                                           _size(retry.get("improvement") or retry.get("history"))]}  # fmt: skip
    content.setdefault("ai", []).append(retry)
    req["retry"] = {"queued": True, "request": retry["id"], "mode": "compact", "effort": lower,
                    "candidates": candidates, "max_output_tokens": used}  # fmt: skip


def _known_mechanisms(session: Session, content: Mapping[str, Any]) -> set[str]:
    """The mechanism signatures this campaign already holds (its strategies, its generated versions and the
    mechanisms its history block listed as tested)."""
    from maq_api.factory import candidates as cands

    out: set[str] = set()
    versions = list(content.get("strategies") or []) + [g["version"] for g in content.get("generated") or []]
    for v in versions:
        spec = _spec_of(session, str(v))
        if spec:
            m = cands.mechanism_signature(spec, classifier_of(content))
            out |= {str(m["signature"]), "variant:" + str(m["variant_signature"])}
    for r in content.get("ai") or []:
        out |= {str(m["signature"]) for m in (r.get("history") or {}).get("tested_mechanisms") or []}
    return out


def _mechanism_lineage(session: Session, version: str, seen: set[str], classifier: int = 1) -> dict[str, Any] | None:
    """A registered version's executable mechanism (read from its rules), whether it is new for the campaign or a
    parameter variant of one it already holds, and its execution capability (MQL5-verified or research only)."""
    from maq_api.factory import campaign as fc
    from maq_api.factory import candidates as cands

    spec = _spec_of(session, version)
    if not spec:
        return None
    mech = cands.mechanism_signature(spec, classifier)
    label = ("new_mechanism" if mech["signature"] not in seen else  # v03.9.7 (D3): trigger + exit, filters are context
             "filter_variant" if "variant:" + mech["variant_signature"] not in seen else "parameter_variant")  # fmt: skip
    return {"mechanism": {"signature": mech["signature"], "key": mech["key"], "context": mech["context"]},
            "lineage": label,
            "execution": cands.mql5_parity(spec, fc.PARITY_INDICATORS)["capability"]}  # fmt: skip


def paid_completion(database: Any, settings: Any, campaign_name: str) -> Callable[[str, str], Any]:
    """The existing provider abstraction for a factory campaign's model, behind every paid-call gate (the server
    ceiling MAQ_API_ENABLE_PAID_ANALYSIS, the panel's paid-analysis switch, an enabled API account of the provider, a
    priced model); used by the host command and by the AI step (moved from ``cli``, unchanged; the factory modules
    never import the analysis service)."""
    from maq_api.db.models import AiAccount, DashboardSetting
    from maq_api.factory import campaign as campaigns
    from maq_api.factory.generator import (
        STRUCTURED_OUTPUT,
        GenerationError,
        call_options,
        provider_schema,
        version_of,
    )
    from maq_api.security.envelope import SecretStore
    from maq_api.security.kek import KekUnavailable, load_keyring
    from maq_api.services import ai_accounts, api_agents
    from maq_api.services.analysis import PAID_SWITCH_KEY

    if not settings.paid_analysis_enabled:
        raise GenerationError("the server ceiling MAQ_API_ENABLE_PAID_ANALYSIS is off")
    with database.session() as session:
        switch = session.get(DashboardSetting, PAID_SWITCH_KEY)
        if not (switch is not None and (switch.value or {}).get("enabled") is True):
            raise GenerationError("the panel's paid-analysis switch is off")
        pre = campaigns.get(session, campaign_name).preregistration
        options = call_options(pre)  # v03.4.9: an unpriced model is refused before any key is read
        account = session.scalars(select(AiAccount).where(
            AiAccount.provider == pre["provider"], AiAccount.enabled.is_(True), AiAccount.deleted_at.is_(None),
            AiAccount.credential_id.is_not(None), AiAccount.auth_method == "api_key")).first()  # fmt: skip
        if account is None:
            raise GenerationError(f"no enabled {pre['provider']} API account")
        sealed = ai_accounts.sealed_key(session, account)
        timeout = float(account.timeout_seconds)
    try:
        store = SecretStore(load_keyring(settings.kek_file))
    except KekUnavailable as error:
        raise GenerationError(f"the credential store is unavailable ({error.reason})") from None
    with store.use(sealed) as value:
        key = bytes(value).decode()
    schema = provider_schema(version_of(pre), pre) if STRUCTURED_OUTPUT else None
    return api_agents.claude_structured_completion(key, pre["model"], timeout,
                                                   max_tokens=pre["budget"]["max_output_tokens"], schema=schema,
                                                   **options)  # fmt: skip


def ai_loop(database: Any, settings: Any) -> list[dict[str, Any]]:
    """The api's AI loop (background): answers every campaign's open AI request, one at a time, with the shared
    paid-call function (every gate re-checked per call). Nothing happens while paid generation is not released."""
    if not generation_status()[0]:
        return []
    with database.session() as s:
        keys = ai_pending(s)
    return [
        ai_step(database.session, key, lambda name: paid_completion(database, settings, name),
                store=getattr(settings, "research_store_dir", None))
        for key in keys
    ]


def ai_spent(session: Session, key: str) -> float:
    """USD of the campaign's AI calls: the factory reservations of its child campaigns (an estimate until the outcome
    is recorded; ``factory.campaign.parent_budget``), the authoritative spending record."""
    from maq_api.factory import campaign as fc

    try:
        return float(fc.parent_budget(session, key)["spent_usd"])
    except fc.CampaignError:
        return 0.0


def _hypothesis(session: Session, actor: str, body: Mapping[str, Any], source: str,
                evidence_refs: list[str] | None = None) -> str:  # fmt: skip
    from maq_api.services import research_hypotheses as hyp

    fields = {
        k: body[k]
        for k in ("title", "family", "mechanism", "prediction", "falsification")
        if k in body
    }
    made = hyp.create(session, actor, {**fields, "applies_to": [source], "source": "campaign_ai",
                                       "evidence_refs": evidence_refs or []})  # fmt: skip
    return str(made["key"])


def _paper_eligibility(
    session: Session, content: Mapping[str, Any], evaluations: Mapping[str, Any]
) -> list[dict[str, Any]]:
    out = []
    for version, e in evaluations.items():
        dev = e["stages"].get("development", {}).get("status")
        rob = e["stages"].get("robustness", {}).get("status")
        passed = qualification.exploratory_paper_eligible(
            dev, rob
        )  # C3: the one eligibility rule
        ids = [r["evidence"] for s in e["stages"].values() for r in s.get("runs") or [] if r.get("evidence")]  # fmt: skip
        invented = passed and session.scalar(select(ResearchEvidence.evidence_id).where(
            ResearchEvidence.evidence_id.in_(ids), ResearchEvidence.data_authorization == "synthetic").limit(1))  # fmt: skip
        eligible = passed and not invented  # invented bars are never a reason for PAPER
        out.append({"strategy_version": version, "eligible": eligible, "label": qualification.EXPLORATORY_LABEL,
                    "auto_enroll": bool(content["exploratory_paper"]["auto_enroll"]) and eligible,
                    "reason": "passed on synthetic data: no evidence" if invented else
                    "development and robustness passed" if eligible else
                    f"development {dev or 'not run'}, robustness {rob or 'not run'}"})  # fmt: skip
    return out


#: P0-06 (F-09 / A6-01): the closed vocabulary of the per-candidate verdict (read-time only).
VERDICTS: Final = (
    "qualified", "robust_candidate", "development_candidate_robustness_pending",
    "development_candidate_robustness_incomplete", "robustness_failed",
)  # fmt: skip


def candidate_verdict(
    evaluation: Mapping[str, Any] | None, lifecycle_state: str | None
) -> str | None:
    """The honest label of one evaluated version (derived on read from the recorded stage results;
    it changes no gate, no qualification rule, no lifecycle state and is never stored). ``None``:
    not a development candidate.

    Development (base + stress) must have passed, otherwise ``None`` (rejected / incomplete /
    pending are not candidates). Then, by the robustness stage status of ``evaluate``:

    * ``qualified``: ONLY when the existing formal lifecycle says so (``lifecycle_state`` in
      ``qualification.FORMAL_STATES``; ``None`` = no formal record, never qualified) AND robustness
      passed. A campaign result alone never qualifies (research results never move the lifecycle).
    * ``robust_candidate``: development pass and robustness ``pass`` (the exploratory-PAPER rule of
      ``qualification.exploratory_paper_eligible``); not a qualification.
    * ``robustness_failed``: robustness ran and failed a gate (``fail``).
    * ``development_candidate_robustness_incomplete``: robustness was attempted but has no complete
      result (``incomplete``: a failed job such as gap_open_position, bar_spread_unsupported or
      cancelled, or a gate that could not be evaluated).
    * ``development_candidate_robustness_pending``: robustness not run (no stage, ``unavailable``
      for a missing dataset capability, or ``pending`` jobs still queued / leased).
    """
    stages = (evaluation or {}).get("stages") or {}
    dev = (stages.get("development") or {}).get("status")
    if dev != "pass":
        return None
    rob = (stages.get("robustness") or {}).get("status")
    if qualification.exploratory_paper_eligible(dev, rob):
        return "qualified" if lifecycle_state in qualification.FORMAL_STATES else "robust_candidate"
    if rob == "fail":
        return "robustness_failed"
    if rob == "incomplete":
        return "development_candidate_robustness_incomplete"
    return "development_candidate_robustness_pending"


def candidate_verdicts(
    session: Session, evaluations: Mapping[str, Any], outcome: Mapping[str, Any] | None = None
) -> dict[str, str]:
    """``candidate_verdict`` of every candidate RECORDED in the outcome (version -> verdict; with
    no outcome there are no verdicts: a recorded outcome is never contradicted by jobs that finish later). The formal
    lifecycle state is read only for a robust one (the only version that could be ``qualified``); an
    unregistered version has none."""
    from maq_api.factory import lifecycle

    recorded = {c["strategy_version"] for c in (outcome or {}).get("candidates") or []}
    out: dict[str, str] = {}
    for version, e in evaluations.items():
        verdict = candidate_verdict(e, None) if version in recorded else None
        if verdict is None:
            continue
        if verdict == "robust_candidate":
            with contextlib.suppress(lifecycle.UnknownVersionError):
                state = lifecycle.version_state(session, version).state
                verdict = candidate_verdict(e, state) or verdict
        out[version] = verdict
    return out


def summary(session: Session, key: str, index: Mapping[str, Any]) -> dict[str, Any]:
    """Read-only view for the dashboard: configuration, status, derived progress and (when finished) the outcome."""
    version, content = latest(session, key)
    planned, problems, state = _planned_state(session, content, index)
    recovered_by = _open_recovery(session, key)
    counts: dict[str, int] = {}
    for p in planned:  # H9: an incompatible run never submitted is "unavailable", not "not_submitted"
        st = state[p.spec_sha256]["state"]
        if p.unavailable is None or st != "not_submitted":
            counts[st] = counts.get(st, 0) + 1
    names = {r.id: (r.strategy_id, r.version_label) for r in session.scalars(
        select(FactoryStrategyVersion).where(FactoryStrategyVersion.id.in_(strategies(content))))}  # fmt: skip
    evaluations = evaluate(session, content, planned, state)
    verdicts = candidate_verdicts(session, evaluations, content.get("outcome"))
    spent = ai_spent(session, key)
    view = {"key": key, "version": version, **{k: content.get(k) for k in SPEC_KEYS | STATE_KEYS if k != "outcome"
                                                and (k not in ADDITIVE_VIEW_KEYS or k in content)},  # additive
            "names": {v: {"strategy_id": n[0], "version": n[1]} for v, n in names.items()},
            "progress": {"planned": len(executable(planned)), "by_state": counts, "problems": problems,
                         "unavailable": len(planned) - len(executable(planned))},  # H9
            "evaluations": evaluations, "outcome": content.get("outcome"),
            "verdicts": verdicts,  # P0-06
            "outcome_view": outcome_view(content.get("outcome"), content["status"], ai_failures(session, content),
                                         content.get("ai") or []),
            "generation_summary": generation_summary(content),  # v03.9.8
            "recoverable": 0 if recovered_by or content["status"] not in ("completed", "stopped_limit")
            else len(_without_evidence(session, _recoverable(planned, state, content))), "recovered_by": recovered_by,
            # v03.9.6: allocation, budget, next request, lineage, live stop reason, continuation links
            "allocation": version_allocation(content),  # SF2.1: with the finalists (VERSION_ALLOCATION campaigns)
            # WS-A D-2: the backend-authoritative capacity (the continued / selected versions' runs as existing)
            "effective_allocation": effective_allocation(content, sum(
                1 for p in executable(planned) if p.strategy_version in set(content.get("strategies") or []))),
            # MI-W1: a Local campaign's budget is not applicable (0 usable; legacy records keep their stored value)
            "budget": {"max_ai_usd": usable_ai_usd(content), "spent_usd": round(spent, 4),
                       # v03.14.1: of spent_usd, reserved estimates without provider usage (billing unconfirmed)
                       "unconfirmed_usd": generation_summary(content)["unconfirmed_cost_usd"],
                       "remaining_usd": round(max(usable_ai_usd(content) - spent, 0.0), 4),
                       "ceiling_usd": CAMPAIGN_MAX_AI_USD, "next_call": next_call(session, key, content),
                       **({} if ai_budget_applies(content) else {
                           "applicable": False, "recorded_max_ai_usd": float(content["limits"]["max_ai_usd"])})},
            "lineage": lineage(content, evaluations, session),
            "evolution": evolution_view(session, content, evaluations),  # v03.9.7 (D1-D4)
            "optimization": optimization_view(session, content, evaluations, len(executable(planned)), key),  # v03.9.9 (H4)
            "stop": (content.get("outcome") or {}).get("stop") if content["status"] in TERMINAL else (
                improvement_stop(session, key, content, evaluations) if content.get("generation") else None),
            "continued_by": _open_continuation(session, key),
            "capability_view": capability_view(session, content, index),  # v03.10.2 (B)
            "style": styles_view(session, content),  # v03.10.2 (C): None without a style
            "robustness_resumption": _resumption_view(session, key, content, evaluations)}  # fmt: skip
    from maq_api.evolution import controller as evolution
    from maq_api.research import lifecycle_policy

    if evolution.is_evolution(content):  # SF2: the population view (additive key; absent for AI research)
        view["population"] = evolution.view(session, key, content)
    lifecycle_view: dict[str, Any] = dict(lifecycle_policy.campaign_view(content, view))  # Workstream 3 (read only)
    lifecycle_view["children"] = lifecycle_policy.linked_children(session, key)  # F25 (additive, read only)
    view["lifecycle_view"] = lifecycle_view
    view["next_action"] = next_action(key, content, view)  # F5: at most one recommended operator action
    chain = campaign_chain(session, key, content)  # F5: the recorded links, root first (derived, never stored)
    view["root_name"] = chain[0]["name"] if len(chain) > 1 else None
    view["campaign_lineage"] = chain if len(chain) > 1 else None
    view["evidence_provenance"] = evidence_provenance(session, key, chain, evaluations)  # annotates the runs
    return view


def evidence_provenance(session: Session, key: str, chain: Sequence[Mapping[str, Any]],
                        evaluations: Mapping[str, Any]) -> dict[str, Any]:  # fmt: skip
    """Lifecycle integrity (derived on read, additive, never stored): which runs' evidence THIS campaign executed and
    which it reused. A run's evidence is ``inherited`` when it was imported before the campaign was created (a
    continuation, robustness resumption or recovery reuses the identical job, never re-runs it); ``inherited_from`` =
    the earliest campaign of the recorded chain whose recorded outcome lists that evidence (None: the same job of
    another campaign, jobs being shared by spec hash). Each run gets ``evidence_origin`` (+ ``inherited_from``); the
    totals are returned."""
    runs = [r for e in evaluations.values() for st in (e.get("stages") or {}).values() for r in st.get("runs") or []
            if r.get("evidence")]  # fmt: skip
    out: dict[str, Any] = {"new": 0, "inherited": 0, "by_campaign": {}}
    if not runs:
        return out
    created = _aware(cv.get_version(session, KIND, key, 1).created_at)
    owner: dict[str, str] = {}
    for link in chain:  # root first: the earliest recorded campaign that lists the evidence
        if link["key"] == key:
            continue
        try:
            _, doc = latest(session, str(link["key"]))
        except cv.VersionError:
            continue
        for e in ((doc.get("outcome") or {}).get("evaluations") or {}).values():
            for st in (e.get("stages") or {}).values():
                for r in st.get("runs") or []:
                    if r.get("evidence"):
                        owner.setdefault(str(r["evidence"]), str(link["key"]))
    imported = {str(eid): at for eid, at in session.execute(
        select(ResearchEvidence.evidence_id, ResearchEvidence.imported_at)
        .where(ResearchEvidence.evidence_id.in_({str(r["evidence"]) for r in runs})))}  # fmt: skip
    for r in runs:
        at = imported.get(str(r["evidence"]))
        inherited = str(r["evidence"]) in owner or (at is not None and _aware(at) < created)
        r["evidence_origin"] = "inherited" if inherited else "this_campaign"
        if inherited:
            r["inherited_from"] = owner.get(str(r["evidence"]))
            out["inherited"] += 1
            src = r["inherited_from"] or "shared_job"
            out["by_campaign"][src] = out["by_campaign"].get(src, 0) + 1
        else:
            out["new"] += 1
    return out


#: F5: the operator actions ``next_action`` can recommend (one at most per campaign)
NEXT_ACTIONS: Final = ("start", "resume", "recovery", "robustness", "continuation", "dataset_admission")


def next_action(key: str, content: Mapping[str, Any], view: Mapping[str, Any]) -> dict[str, Any] | None:
    """F5: exactly one recommended operator action for the campaign, or None, derived only from the lifecycle view's
    next step (``lifecycle_policy.campaign_view``: its gates and the recoverable / robustness-resumption / continuation
    views). None while the research orchestrator acts (running, or an automatic linked step), for a cancelled campaign
    and when nothing further is possible. Read only: every action still goes through its existing route, rules and
    reauth; a recommendation never starts, approves or lifts anything."""
    nxt = (view.get("lifecycle_view") or {}).get("next") or {}
    kind, step, gate = nxt.get("kind"), nxt.get("step"), nxt.get("gate")
    if kind not in ("gate", "operator"):
        return None
    base = {"step": step, "gate": gate, "kind": kind, "detail": nxt.get("detail"), "reauth": True, "method": "POST",
            "params": {}, "performed_by": "operator", "blocked": None}  # fmt: skip
    path = f"/research/campaigns/{key}"
    if step == "campaign" and content.get("status") in ("draft", "paused"):
        action = "start" if content["status"] == "draft" else "resume"
        return {**base, "action": action, "path": f"{path}/actions", "params": {"action": action}}
    if step == "recovery" and int(view.get("recoverable") or 0) > 0 and not view.get("recovered_by"):
        return {**base, "action": "recovery", "path": f"{path}/recovery", "params": {"jobs": int(view["recoverable"])}}
    res = view.get("robustness_resumption") or {}
    if step == "robustness_resumption" and res and not res.get("open"):
        offered = sorted(res.get("datasets") or [], key=lambda d: str(d.get("key")))
        if gate == "dataset_admission" or not offered:  # datasets are registered by the operator's host command only
            return {**base, "action": "dataset_admission", "method": None, "path": None, "reauth": False,
                    "performed_by": "host_command", "params": {"versions": len(res.get("versions") or [])}}  # fmt: skip
        return {**base, "action": "robustness", "path": f"{path}/robustness",
                "params": {"dataset": offered[0].get("sha256"), "versions": len(res.get("versions") or [])}}  # fmt: skip
    if step == "continuation" and content.get("generation") and not view.get("continued_by"):
        available, reason = generation_status()
        return {**base, "action": "continuation", "path": f"{path}/continuation", "blocked": None if available else reason}
    return None


def styles_view(session: Session, content: Mapping[str, Any]) -> dict[str, Any] | None:
    from maq_api.research import styles

    return styles.campaign_view(session, content)


def _resumption_view(session: Session, key: str, content: Mapping[str, Any],
                     evaluations: Mapping[str, Any]) -> dict[str, Any] | None:  # fmt: skip
    """H9: for a finished campaign whose development candidates lack robustness: the versions, the missing
    capability, the compatible registered datasets (possibly none) and an open resumption."""
    if content["status"] not in ("completed", "stopped_limit") or not content["robustness"]["enabled"]:
        return None
    versions = robustness_pending(evaluations)
    if not versions:
        return None
    missing = sorted({str(evaluations[v]["stages"]["robustness"]["unavailable"].get("capability"))
                      for v in versions if evaluations[v]["stages"]["robustness"].get("unavailable")})  # fmt: skip
    return {"versions": versions, "missing_capabilities": missing,
            "datasets": robustness_datasets(session, content, versions), "open": _open_robustness(session, key)}


class _View(dict[str, Any]):
    """The header's numbers; ``keep`` is False when an input of their ledger could not be read."""

    keep = True


def trial_view(session: Session) -> dict[str, Any]:
    """N_raw / N_sel for the dashboard header of the campaign view (techi-trial-accounting/2)."""
    from maq_api.research import ledger_cache

    led = ledger_cache.counts(session)  # the counts only: the ledger's statistics cost ~25 s of CPU beside the engines
    view = _View({
        "n_raw": led["n_raw"],
        "n_sel": led["n_sel"],
        "binding": led["binding"],
        "format": led["format"],
    })
    view.keep = bool(led["readable"])
    return view


def _trial_inputs(session: Session) -> tuple[Any, ...]:
    """An exact fingerprint of everything ``trial_view`` reads, on the request's own session (one statement and the
    ledger's own hold-out count; no second pooled connection). Every source is append-only (insert-only triggers):
    ``research_evidence`` and its ``research_evidence_trades`` (0020), ``factory_trials`` and
    ``factory_strategy_versions`` (0010), the ``research_experiment`` versions of ``config_versions`` (0016: content
    and identity never change, rows are never deleted; only ``status`` moves, which ``exps._of_kind`` does not read).
    Their row counts therefore change with every new input; the hold-out count is the ledger's input itself."""
    from sqlalchemy import func

    from maq_api.db.models import ConfigVersion, EvolutionGeneration, EvolutionMember, FactoryTrial
    from maq_api.services import research_experiments as exps

    def count(model: Any) -> Any:
        return select(func.count()).select_from(model).scalar_subquery()

    experiments = select(func.count()).select_from(ConfigVersion).where(ConfigVersion.kind == exps.KIND)
    # SF2 (0023): the evolution trials (``trial_ledger._evolution``) are inputs too: append-only screened members and
    # selection looks; without them the header kept a stale N_raw / N_sel while only screening rows changed
    looks = select(func.count()).select_from(EvolutionGeneration).where(EvolutionGeneration.kind == "selection")
    row = session.execute(select(
        count(ResearchEvidence), count(ResearchEvidenceTrade), count(FactoryTrial),
        select(func.max(FactoryTrial.id)).scalar_subquery(), count(FactoryStrategyVersion),
        experiments.scalar_subquery(), count(EvolutionMember), looks.scalar_subquery(),
    )).one()  # fmt: skip
    # G11: validation claims and window runs (config_versions kind validation_evaluation) are ledger inputs too
    # AD-05 / MCI (v03.24.1): started factor studies and claimed confirmatory looks are ledger inputs as well
    return (*(None if v is None else int(v) for v in row), trial_ledger._holdout_looks(session),
            *(trial_ledger._validation_looks_complete(session) or (None, None)), trial_ledger._factor_looks(session),
            trial_ledger._confirmatory_looks(session))


def _inputs_readable(key: tuple[Any, ...]) -> bool:
    """False when a count could not be read: such a fingerprint never keeps a ledger or a view."""
    return all(v is not None for v in key[_HOLDOUT_INPUT:])


class _TrialViewMemo:
    """One process-local entry: (the database engine, by weak reference, the inputs' fingerprint, the view)."""

    def __init__(self) -> None:
        self.entry_lock = threading.Lock()
        # single flight: one computation at a time, the others wait for it
        self.compute_lock = threading.Lock()
        self.entry: tuple[weakref.ref[Any], tuple[Any, ...], dict[str, Any]] | None = None

    def get(self, engine: Any, key: tuple[Any, ...]) -> dict[str, Any] | None:
        with self.entry_lock:
            entry = self.entry
        if entry is None or entry[0]() is not engine or entry[1] != key:
            return None
        return dict(entry[2])

    def put(self, engine: Any, key: tuple[Any, ...], view: Mapping[str, Any]) -> None:
        with self.entry_lock:
            self.entry = (weakref.ref(engine), key, dict(view))

    def clear(self) -> None:
        with self.entry_lock:
            self.entry = None


_TRIAL_MEMO: Final = _TrialViewMemo()


#: the position of the hold-out look count in ``_trial_inputs`` (after the eight row counts of one statement)
_HOLDOUT_INPUT: Final = 8


def trial_view_memo(session: Session) -> dict[str, Any]:
    """``trial_view(session)`` for the campaign list (AQ perf, v03.13.1): the same values, recomputed only when one of
    its inputs changed (``_trial_inputs``) or another database is used. Methodology and counts are those of
    ``trial_view`` itself; a view is kept only when the fingerprint read before and after its computation agree (no
    commit to any input in between), so the kept view is always the one of its fingerprint. Read-only routes only
    (the fingerprint sees the session's own uncommitted rows)."""
    engine = session.get_bind().engine
    found = _TRIAL_MEMO.get(engine, _trial_inputs(session))
    if found is not None:
        return found
    with _TRIAL_MEMO.compute_lock:
        # read again: a waiter may find the view another request has just computed
        key = _trial_inputs(session)
        found = _TRIAL_MEMO.get(engine, key)
        if found is not None:
            return found
        view = trial_view(session)
        # SF21-R1 (R-1): an unknown hold-out count (None: the read failed or the table is absent) is never memoised, so a
        # transient failure cannot keep an understated N until the next input change
        if getattr(view, "keep", True) and _inputs_readable(key) and _trial_inputs(session) == key:
            _TRIAL_MEMO.put(engine, key, view)
        return view


B3_PRESET_NOTE: Final = (
    "B3 wave 1 (OD-42): six frozen versions on the IS ICMarkets development dataset, gating C2* = "
    "Raw base, mandatory stress C3* = combined_stress; robustness on HistData D 2018-2021 for "
    "versions that pass; 6 selection trials and 12 backtests before robustness"
)


DEFAULT_DEVELOPMENT_SPAN: Final = "xauusd-factory-is"  # the released D span (OD-18; techi-dev-learning-policy/1)
DEFAULT_ROBUSTNESS_PARTITION: Final = "XAUUSD_M1_HISTDATA_D_2018-01_2021-11"  # the reserved D robustness source
DEFAULT_COST_PROFILE: Final = "cp-0001"  # OD-42: gating C2* = Raw base, mandatory stress C3* = combined_stress
DEFAULT_GATING: Final = "base"
DEFAULT_STRESS: Final = ("combined_stress",)


def _default_datasets(index: Mapping[str, Any]) -> tuple[str | None, str | None]:
    datasets = index.get("datasets") or {}
    dev = next((sha for sha, d in datasets.items() if DEFAULT_DEVELOPMENT_SPAN in (d.get("spans") or [])), None)
    rob = next((sha for sha, d in datasets.items() if d.get("partition") == DEFAULT_ROBUSTNESS_PARTITION), None)
    return dev, rob


def resolved_defaults(index: Mapping[str, Any]) -> dict[str, Any]:
    """v03.9.4-rc3: the evaluation inputs an AI-generation campaign uses unless the operator overrides them, resolved
    from the registered store index with the OD-42 policy (never typed hashes, never guessed): the released D
    development dataset, the reserved D robustness source, cp-0001 base gating and its combined_stress scenario.
    Anything that cannot be resolved is listed in ``problems`` (fail closed: the dashboard does not create)."""
    dev, rob = _default_datasets(index)
    scenarios = {str(c.get("scenario")) for c in (index.get("costs") or {}).values()
                 if c.get("profile") == DEFAULT_COST_PROFILE}  # fmt: skip
    problems = []
    if dev is None:
        problems.append(f"no registered development dataset of the released D span {DEFAULT_DEVELOPMENT_SPAN}")
    if rob is None:
        problems.append(f"no registered robustness dataset {DEFAULT_ROBUSTNESS_PARTITION}")
    missing = [s for s in (DEFAULT_GATING, *DEFAULT_STRESS) if s not in scenarios]
    if missing:
        problems.append(f"cost profile {DEFAULT_COST_PROFILE} has no staged scenario {', '.join(missing)}")
    return {"development": {"dataset": dev, "cost_profile": DEFAULT_COST_PROFILE, "gating_scenario": DEFAULT_GATING,
                            "stress_scenarios": list(DEFAULT_STRESS)},
            "robustness": {"enabled": rob is not None, "dataset": rob},
            # WS-A D-2: derived from the resolved evaluation (gating + stress, doubled with robustness), never fixed
            "limits": {"max_iterations": 2, "max_duration_hours": 72,
                       "backtests_per_version": backtests_per_version({"stress_scenarios": list(DEFAULT_STRESS)},
                                                                      {"enabled": rob is not None})},
            "problems": problems}  # fmt: skip


# ---------------------------------------------------------------------------- WS-A D-1: style-aware evaluation
EVALUATION_RESOLUTION_FORMAT: Final = "techi-evaluation-resolution/1"
STYLE_RESOLUTION_FORMAT: Final = "techi-style-resolution/1"
_SWAP_COMPONENTS: Final = ("swap_long_points", "swap_short_points")
_RELATION_RANK: Final = {"default": 0, "financing_derivative": 1, "other": 2}
EVALUATION_RESOLUTION_RULE: Final = (
    "No style: the OD-42 default (cost profile cp-0001, gating base, stress combined_stress). A style: the stress "
    "scenarios are the default ones plus the style's required ones; the cost profile is the first REGISTERED profile "
    "whose recorded facts provide the style's cost capabilities and every one of those scenarios, in this order: the "
    "default profile, its financing derivatives (the same account, spreads, other components and scenarios, plus a "
    "documented financing), then any other registered profile, each by key. None: the style is refused "
    "(style_unsatisfiable). The resolution is never substituted into a body: a body that does not meet the style is "
    "refused (style_evaluation_mismatch) naming it.")


def _cost_docs(session: Session) -> dict[str, Mapping[str, Any]]:
    from maq_api.services import research_costs

    return {str(d["key"]): cv.get_version(session, research_costs.KIND, d["key"], d["latest_version"]).content
            for d in cv.documents(session, research_costs.KIND)}  # fmt: skip


def _without_financing(doc: Mapping[str, Any]) -> dict[str, Any]:
    comps = {k: v for k, v in (doc.get("components") or {}).items() if k not in _SWAP_COMPONENTS}
    scen = {k: v for k, v in (doc.get("scenarios") or {}).items()
            if not (isinstance(v, Mapping) and "swap_cost_multiplier" in v)}  # fmt: skip
    return {"account": doc.get("account"), "spread_by_session": doc.get("spread_by_session"), "components": comps,
            "scenarios": scen}  # fmt: skip


def financing_derivative(base: Mapping[str, Any], doc: Mapping[str, Any]) -> bool:
    """``doc`` is ``base`` plus a documented financing (``research_financing.with_financing``): the same account,
    session spreads, other components and other scenarios; only the swap components and swap stress differ."""
    return isinstance(doc.get("financing"), Mapping) and _without_financing(base) == _without_financing(doc)


def _financing_view(facts: Mapping[str, Any]) -> dict[str, Any]:
    return {k: facts.get(k) for k in ("swap_modelled", "swap_basis", "swap_application", "swap_historical_rates",
                                      "swap_spec", "swap_stress_scenarios")}  # fmt: skip


def evaluation_resolution(session: Session, style: str | None, index: Mapping[str, Any] | None = None
                          ) -> dict[str, Any]:  # fmt: skip
    """WS-A D-1 (``techi-evaluation-resolution/1``, ``EVALUATION_RESOLUTION_RULE``): the development evaluation a
    campaign of ``style`` (None: no style) uses, resolved deterministically from the REGISTERED cost profiles, with the
    reason, the financing assumptions and limitations of the resolved profile and every candidate with what it lacks.
    ``index`` (the research input store) adds whether each scenario is staged (``staged`` / ``problems``); the
    selection never depends on it, so the validation (with an index) and creation (without) resolve the same profile.
    ``status`` resolved / refused (``code`` style_unsatisfiable or invalid_style). Read only."""
    from maq_api.research import styles

    base: dict[str, Any] = {"format": EVALUATION_RESOLUTION_FORMAT, "style": style, "rule": EVALUATION_RESOLUTION_RULE,
                            "default_profile": DEFAULT_COST_PROFILE}  # fmt: skip
    candidates: list[dict[str, Any]] = []
    requires: dict[str, Any] | None = None
    dev: dict[str, Any]
    if style is None:
        dev = {"cost_profile": DEFAULT_COST_PROFILE, "gating_scenario": DEFAULT_GATING,
               "stress_scenarios": list(DEFAULT_STRESS)}  # fmt: skip
        reason = (f"no trading style: the OD-42 default (cost profile {DEFAULT_COST_PROFILE}, gating {DEFAULT_GATING}, "
                  f"stress {', '.join(DEFAULT_STRESS)})")  # fmt: skip
    elif not isinstance(style, str) or style not in styles.PROFILES:
        return {**base, "status": "refused", "code": "invalid_style", "development": None, "requires": None,
                "reason": f"generation.style: one of {', '.join(styles.PROFILES)}", "candidates": [], "financing": None,
                "limitations": [], "staged": None, "problems": []}  # fmt: skip
    else:
        p = styles.PROFILES[style]
        requires = {"cost": list(p["requires"]["cost"]), "stress_scenarios": list(p["requires"]["stress_scenarios"]),
                    "engine": list(p["requires"]["engine"])}  # fmt: skip
        stress = [*DEFAULT_STRESS, *(x for x in requires["stress_scenarios"] if x not in DEFAULT_STRESS)]
        needed = [DEFAULT_GATING, *stress]
        docs = _cost_docs(session)
        default_doc = docs.get(DEFAULT_COST_PROFILE)
        for key in sorted(docs):
            facts = cost_facts(session, key, index)
            missing = [f"{r['capability']}: {r['detail']}" for r in styles.cost_problems(style, facts, needed)]
            missing += [f"{sc}: not a registered scenario of {key}" for sc in needed
                        if sc not in (facts.get("scenarios") or [])]  # fmt: skip
            relation = ("default" if key == DEFAULT_COST_PROFILE else "financing_derivative"
                        if default_doc is not None and financing_derivative(default_doc, docs[key]) else "other")  # fmt: skip
            candidates.append({"profile": key, "name": docs[key].get("name"), "relation": relation,
                               "satisfies": not missing, "missing": missing})  # fmt: skip
        engine = [f"{r['capability']}: {r['detail']}" for r in styles.engine_problems(style)]
        ok = sorted((c for c in candidates if c["satisfies"]), key=lambda c: (_RELATION_RANK[c["relation"]], c["profile"]))
        if engine or not ok:
            why = "; ".join([*engine, *(f"{c['profile']}: {', '.join(c['missing'])}" for c in candidates)]) or \
                "no cost profile is registered"  # fmt: skip
            return {**base, "status": "refused", "code": "style_unsatisfiable", "development": None,
                    "requires": requires, "candidates": candidates, "financing": None, "limitations": [],
                    "staged": None, "problems": [],
                    "reason": f"no registered cost profile satisfies the {style} style (cost {', '.join(requires['cost'])}"
                              f", stress {', '.join(needed[1:])}): {why}; register one (never substituted)"}  # fmt: skip
        chosen = ok[0]
        dev = {"cost_profile": chosen["profile"], "gating_scenario": DEFAULT_GATING, "stress_scenarios": stress}
        relation_text = {"default": "the default profile",
                    "financing_derivative": f"the financing derivative of the default profile {DEFAULT_COST_PROFILE}",
                    "other": "another registered profile (neither the default nor its financing derivative)"}  # fmt: skip
        reason = (f"the {style} style needs cost {', '.join(requires['cost']) or 'none'} and stress "
                  f"{', '.join(requires['stress_scenarios']) or 'none beyond the default'}: {chosen['profile']} "
                  f"({relation_text[chosen['relation']]}) is the first registered profile that provides them; stress "
                  f"scenarios {', '.join(stress)} = the default {', '.join(DEFAULT_STRESS)} plus the style's")  # fmt: skip
    facts = cost_facts(session, dev["cost_profile"], index)
    scenarios = [dev["gating_scenario"], *dev["stress_scenarios"]]
    staged = {sc: cost_sha(index, dev["cost_profile"], sc) is not None for sc in scenarios} if index is not None else None
    problems = [] if facts.get("registered") else [f"cost profile {dev['cost_profile']} is not registered"]
    if staged is not None and not all(staged.values()):
        problems.append(f"cost profile {dev['cost_profile']} has no staged scenario "
                        f"{', '.join(sc for sc, ok_ in staged.items() if not ok_)}")  # fmt: skip
    return {**base, "status": "resolved", "code": None, "development": dev, "requires": requires, "reason": reason,
            "candidates": candidates, "development_backtests_per_version": development_backtests_per_version(dev),
            "financing": _financing_view(facts) if facts.get("registered") else None,
            "limitations": styles.limitations([facts]) if facts.get("registered") else [],
            "staged": staged, "problems": problems}  # fmt: skip


def style_evaluation_check(session: Session, spec: Mapping[str, Any]
                           ) -> tuple[cv.VersionError | None, dict[str, Any] | None]:  # fmt: skip
    """WS-A D-1, at creation of a NEW campaign with ``generation.style`` (the validation runs the same create path):
    ``(refusal, None)`` when no registered profile satisfies the style (422 ``style_unsatisfiable``) or the body's
    development evaluation does not meet it (422 ``style_evaluation_mismatch``, naming the resolved profile and
    scenarios; never substituted), else ``(None, the style_resolution record)``. An unknown style is left to
    ``styles.campaign_problem``."""
    from maq_api.research import styles

    style = (spec.get("generation") or {}).get("style")
    dev = spec.get("development")
    if not isinstance(style, str) or style not in styles.PROFILES or not isinstance(dev, Mapping):
        return None, None
    found = evaluation_resolution(session, style)
    if found["status"] != "resolved":
        return cv.VersionError(422, "style_unsatisfiable", f"generation.style {style}: {found['reason']}",
                               "generation"), None  # fmt: skip
    stress = [str(x) for x in dev.get("stress_scenarios") or []]
    chosen: dict[str, Any] = {"cost_profile": dev.get("cost_profile"), "gating_scenario": dev.get("gating_scenario"),
                              "stress_scenarios": stress}  # fmt: skip
    facts = cost_facts(session, str(chosen["cost_profile"]))
    unmet = styles.cost_problems(style, facts, [str(chosen["gating_scenario"]), *stress])
    if unmet:
        r = found["development"]
        return cv.VersionError(422, "style_evaluation_mismatch", (
            f"generation.style {style}: the development evaluation (cost profile {chosen['cost_profile']}, stress "
            f"{', '.join(stress)}) does not meet the style ("
            + "; ".join(f"{u['capability']}: {u['detail']}" for u in unmet)
            + f"); the style-aware resolution is cost profile {r['cost_profile']}, gating {r['gating_scenario']}, "
              f"stress {', '.join(r['stress_scenarios'])} ({found['reason']}): choose it explicitly, it is never "
              "substituted"), "development"), None  # fmt: skip
    return None, {"format": STYLE_RESOLUTION_FORMAT, "style": style, "resolved": found["development"],
                  "chosen": chosen, "matches": chosen == found["development"], "reason": found["reason"],
                  "limitations": found["limitations"]}  # fmt: skip


def strategy_catalog(session: Session) -> dict[str, dict[str, Any]]:
    """v03.9.4-rc3: how each registered version is organised in the dashboard, read from existing records only (never
    stored, never changing a state): ``template`` (a bundled member of a factory program family; ``generator_ready``
    when ``ai_template`` resolves it), ``generated`` (registered from a campaign), ``variant`` (a research campaign
    role), ``hypothesis`` (another bundled research version) or ``archived`` (lifecycle); ``failed`` marks a recorded
    lifecycle failure or a development failure of a research campaign."""
    from maq_api.factory import campaign as fc
    from maq_api.factory import manager

    family_members = {m for members in fc.PROGRAM_FAMILIES.values() for m in members}
    roles: dict[str, dict[str, Any]] = {}
    for d in cv.documents(session, KIND):
        content = cv.get_version(session, KIND, d["key"], d["latest_version"]).content
        for version, role in (content.get("roles") or {}).items():
            roles.setdefault(str(version), dict(role))
    out = {}
    for r in manager.rows(session):
        vid, state, research = r["version_id"], str(r["state"]), r.get("research") or {}
        lineage = research.get("lineage") or {}
        if r["archived"]:
            category = "archived"
        elif r["source"] == "bundled" and r["strategy_id"] in family_members:
            category = "template"
        elif r["source"] == "generated":
            category = "generated"
        elif (roles.get(vid) or {}).get("kind") == "variant" or lineage.get("parent"):
            category = "variant"
        else:
            category = "hypothesis"
        failed = "failed" in state or str(research.get("next_blocked_by") or "").endswith(": fail")
        out[vid] = {"category": category, "failed": bool(failed and category != "template"), "state": state,
                    "parent": (roles.get(vid) or {}).get("parent") or lineage.get("parent"),
                    "generator_ready": category == "template" and ai_template(session, vid) is not None}  # fmt: skip
    return out


def b3_preset(index: Mapping[str, Any]) -> dict[str, Any] | None:
    """The prepared first campaign (OD-42): resolved from the registered store index, never from typed hashes."""
    dev, rob = _default_datasets(index)
    strategies_ = {s.get("strategy_id"): sha for sha, s in (index.get("strategies") or {}).items()}
    names = ["SF-XAU-B3-H5-VEX", "SF-XAU-B3-H5-VEX-V1", "SF-XAU-B3-H1-TSM", "SF-XAU-B3-H1-TSM-V1",
             "SF-XAU-B3-H3-SPB", "SF-XAU-B3-H3-SPB-V1"]  # fmt: skip
    if dev is None or any(n not in strategies_ for n in names):
        return None
    ids = [strategies_[n] for n in names]
    roles = {ids[0]: {"kind": "independent_hypothesis"}, ids[1]: {"kind": "variant", "parent": ids[0]},
             ids[2]: {"kind": "independent_hypothesis"}, ids[3]: {"kind": "variant", "parent": ids[2]},
             ids[4]: {"kind": "independent_hypothesis"}, ids[5]: {"kind": "variant", "parent": ids[4]}}  # fmt: skip
    return {"name": "B3 wave 1 (preregistered)", "mode": "existing", "strategies": ids, "roles": roles,
            "generation": None,
            "development": {"dataset": dev, "cost_profile": "cp-0001", "gating_scenario": "base",
                            "stress_scenarios": ["combined_stress"]},
            "robustness": {"enabled": rob is not None, "dataset": rob},
            "limits": {"max_generated": 0, "max_iterations": 0, "max_backtests": 24, "max_duration_hours": 72,
                       "max_ai_usd": 0.0},
            "exploratory_paper": {"auto_enroll": False, "max_strategies": 0}, "seed": 1, "note": B3_PRESET_NOTE}  # fmt: skip


Clock = Callable[[], datetime]
