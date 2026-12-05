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
  ``incomplete``); technical failures carry readable reasons and are never financial reasons or lessons. Outcomes
  recorded before this rule are never rewritten: ``outcome_view`` derives the same distinction at read time.
* Recovery (``recovery_body``): a linked campaign for the technically failed jobs of a finished campaign only. The
  same evaluation (strategy, dataset, costs, window, seed) is submitted again as job ``attempt`` N (a new spec hash;
  the failed records stay). Successful jobs are reused, never re-run; anything that would change the evaluation is
  refused. Accounting (OD-39): a failed attempt left no evidence and counts nothing; each recovered evaluation counts
  once, when its evidence exists (gating = a selection unit, stress = an execution only).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Protocol

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from maq_api.db.models import (
    FactoryStrategyVersion,
    ResearchEvidence,
    ResearchEvidenceTrade,
    ResearchJob,
)
from maq_api.permissions import Permission
from maq_api.research import (
    diagnostics,
    evidence,
    firewall,
    jobs,
    lessons,
    qualification,
    spans,
    trial_ledger,
)
from maq_api.services import config_versions as cv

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
OPTIONAL_LIMIT_KEYS: Final = ("initial_generated", "max_variants_per_round")
HARD_LIMITS: Final = {"max_generated": 20, "max_iterations": 5, "max_backtests": 300, "max_duration_hours": 336,
                      "max_ai_usd": CAMPAIGN_MAX_AI_USD, "initial_generated": 20, "max_variants_per_round": 10}  # fmt: skip
ROLES: Final = ("independent_hypothesis", "variant")
INFRA_ERRORS: Final = ("broker_error", "launcher", "no launcher result", "timeout")
MAX_RETRIES: Final = 2
SHA = re.compile(r"^[0-9a-f]{64}$")
SPEC_KEYS: Final = frozenset({"format", "name", "mode", "strategies", "roles", "generation", "development",
                              "robustness", "limits", "exploratory_paper", "seed", "note", "planner",
                              "recovery", "continuation"})  # fmt: skip
#: v03.9.6: a linked continuation of a finished campaign (``continuation_body``)
CONTINUATION_KEYS: Final = frozenset({"of", "parent", "selection", "improved_before", "depths", "experiment", "note"})
PLANNER: Final = 2  # new campaigns; an absent planner is version 1 (v03.9.3-rc1)
RECOVERY_KEYS: Final = frozenset({"of", "attempt", "failed", "experiment", "note"})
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
}  # fmt: skip
STATE_KEYS: Final = frozenset(
    {"status", "events", "generated", "iterations", "outcome", "experiment", "ai"}
)
AI_OPEN: Final = (
    "pending",
    "running",
)  # an AI request still to be answered by the api (research campaign AI step)
AI_PROBLEMS: Final = ("refused", "failed", "interrupted")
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


def allocation(limits: Mapping[str, Any], mode: str) -> dict[str, int]:
    """The campaign's version allocation (initial generation, improvement reserve, per round), as validated."""
    total = int(limits["max_generated"])
    initial = int(limits.get("initial_generated", total if mode == "generate" else 0))
    return {"total": total, "initial": initial, "reserved_for_improvement": total - initial,
            "rounds": int(limits["max_iterations"]), "per_round": int(limits.get("max_variants_per_round", 10))}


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
    if not isinstance(rob, dict) or set(rob) != {"enabled", "dataset"} or not isinstance(rob["enabled"], bool) or (
            rob["enabled"] and not SHA.match(str(rob["dataset"]))) or (rob["enabled"] and rob["dataset"] == dev["dataset"]):  # fmt: skip
        raise _bad("robustness: {enabled, dataset}: a second, independent D dataset", "robustness")
    limits = content.get("limits")
    if not isinstance(limits, dict) or not set(LIMIT_KEYS) <= set(limits) <= {*LIMIT_KEYS, *OPTIONAL_LIMIT_KEYS}:
        raise _bad(f"limits: {', '.join(LIMIT_KEYS)} (optional: {', '.join(OPTIONAL_LIMIT_KEYS)})", "limits")
    for key in (*LIMIT_KEYS, *(k for k in OPTIONAL_LIMIT_KEYS if k in limits)):
        _pos(limits[key], HARD_LIMITS[key], key, integral=key != "max_ai_usd")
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
    rec = content.get("recovery")
    if rec is not None and (
        not isinstance(rec, dict) or set(rec) != RECOVERY_KEYS
        or not re.fullmatch(r"rc-[0-9]{4,6}", str(rec["of"]))
        or not isinstance(rec["attempt"], int) or not 2 <= rec["attempt"] <= 20
        or not isinstance(rec["failed"], list) or not rec["failed"]
        or not all(isinstance(x, str) and SHA.match(x) for x in rec["failed"])
    ):  # fmt: skip
        raise _bad(
            "recovery: {of, attempt 2..20, failed: [spec sha256], experiment, note}", "recovery"
        )
    if content.get("status") not in STATUSES:
        raise _bad(f"status: one of {', '.join(STATUSES)}", "status")
    return content


GENERATION_KEYS: Final = frozenset({"model", "effort", "objective", "templates", "retry_on_truncation"})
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
    try:
        entry = rm.require_verified(str(generation.get("model")))
    except rm.ResearchModelError as error:
        raise _bad(f"generation.model: {error}", "generation") from None
    effort = generation.get("effort")
    if effort is not None and effort not in entry.capabilities.effort_levels:
        raise _bad(
            f"generation.effort: one of {', '.join(entry.capabilities.effort_levels)}", "generation"
        )
    if "retry_on_truncation" in generation and not isinstance(generation["retry_on_truncation"], bool):
        raise _bad("generation.retry_on_truncation: true or false", "generation")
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
    from maq_api.factory import evidence as fe
    from maq_api.factory import market_research as mr

    template = session.get(FactoryStrategyVersion, template_id)
    if template is None:
        return None
    try:
        servers = list(fe.status(session, template_id).get("ready_servers") or [])
    except fe.EvidenceError:
        return None
    for t in session.scalars(select(FactoryTrial).where(FactoryTrial.kind == mr.KIND,
                                                        FactoryTrial.strategy_version_id == template_id)
                             .order_by(FactoryTrial.id.desc())):  # fmt: skip
        snap = t.result or {}
        server = (snap.get("source") or {}).get("server")
        if snap.get("format") == mr.FORMAT_V2 and server in servers:
            return {"template": template_id, "strategy_id": template.strategy_id, "timeframe": template.timeframe,
                    "instrument": template.instrument, "server": server,
                    "snapshot": (t.settings or {}).get("snapshot_sha256")}  # fmt: skip
    return None


SPEC = cv.register(cv.KindSpec(KIND, mode="library", validate=_validate, label="Research campaigns",
                               permission=Permission.OPERATE))  # fmt: skip


# ---------------------------------------------------------------------------- documents
def create(session: Session, actor: str, body: Mapping[str, Any]) -> dict[str, Any]:
    spec = {k: v for k, v in body.items() if k in SPEC_KEYS and k != "format"}
    content = {"format": FORMAT, **spec, "roles": spec.get("roles") or {}, "generation": spec.get("generation"),
               "status": "draft", "events": [{"at": _iso(_now()), "event": "created"}], "generated": [],
               "iterations": [], "outcome": None, "experiment": None}  # fmt: skip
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
    key = f"rc-{len(cv.documents(session, KIND)) + 1:04d}"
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
        content["events"][-1]["withdrawn_jobs"] = withdrawn
    return _write(session, actor, key, content, f"campaign {action}")


def listing(session: Session) -> list[dict[str, Any]]:
    out = []
    for d in cv.documents(session, KIND):
        row = cv.get_version(session, KIND, d["key"], d["latest_version"])
        c = row.content
        view = outcome_view(c.get("outcome"), c.get("status"), ai_failures(session, c) if c.get("ai") else None)
        out.append({"key": d["key"], "version": d["latest_version"], "name": c["name"], "mode": c["mode"],
                    "status": c["status"], "strategies": len(c["strategies"]) + len(c.get("generated") or []),
                    "outcome": (view or {}).get("result"), "evaluation": (view or {}).get("evaluation"),
                    "recovery_of": (c.get("recovery") or {}).get("of"), "created_at": row.created_at})  # fmt: skip
    return sorted(out, key=lambda r: str(r["key"]), reverse=True)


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


def warmup_bars(spec: Mapping[str, Any]) -> int:
    periods = [int(v["period"]) for v in (spec.get("indicators") or {}).values()
               if isinstance(v, dict) and isinstance(v.get("period"), int)]  # fmt: skip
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
    return max(need) if need else 0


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


def _job(
    version: str, dataset: str, cost: str, win: tuple[datetime, datetime], seed: int
) -> dict[str, Any]:
    return {"format": "techi-research-job/1", "kind": "backtest", "strategy_version": version, "dataset": dataset,
            "cost_model": cost, "seed": seed, "window": {"start": _iso(win[0]), "end": _iso(win[1])}}  # fmt: skip


def plan(session: Session, content: Mapping[str, Any], index: Mapping[str, Any],
         robust_for: Iterable[str] = ()) -> tuple[list[Planned], list[dict[str, Any]]]:  # fmt: skip
    """The campaign's jobs (deterministic: the same configuration gives the same spec hashes) and every input that
    could not be resolved (reported, never guessed). Robustness jobs only for ``robust_for`` versions."""
    from maq_api.research import resolution

    dev, rob = content["development"], content["robustness"]
    problems: list[dict[str, Any]] = []
    out: list[Planned] = []
    planner = int(content.get("planner") or 1)
    rec = content.get("recovery")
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
                job: dict[str, Any] | None = _job(version, dataset, cost, win, int(content["seed"]))
                if rec is not None and stage == "development" and job is not None:
                    job = _recovery_job(session, job, rec, problems, version, scenario)
                if job is None:
                    continue
                out.append(
                    Planned(
                        stage, role, version, scenario, job, jobs.spec_sha256(jobs.parse_spec(job))
                    )
                )
    return out, problems


def _recovery_job(session: Session, job: dict[str, Any], rec: Mapping[str, Any], problems: list[dict[str, Any]],
                  version: str, scenario: str) -> dict[str, Any] | None:  # fmt: skip
    """In a recovery campaign: a failed job of the parent becomes attempt N of the SAME evaluation; a job that
    already has evidence is reused as it is (never re-run); anything else would be a different evaluation."""
    base = jobs.spec_sha256(jobs.parse_spec(job))
    if base in set(rec["failed"]):
        return {**job, "attempt": int(rec["attempt"])}
    if session.scalar(
        select(ResearchEvidence.evidence_id).where(ResearchEvidence.job_spec_sha256 == base)
    ):
        return job
    problems.append({"stage": "development", "strategy": version, "scenario": scenario, "code": "not_a_recovery",
                     "problem": "this job is not a failed job of the parent campaign (a changed evaluation is "
                                "never submitted as a recovery)"})  # fmt: skip
    return None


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
    try:
        built = diagnostics.build(record, _rows(session, row.evidence_id))
    except diagnostics.DiagnosticsError:
        return None
    return {
        "record": record,
        "diagnostics": built,
        "lessons": lessons.build(record, _rows(session, row.evidence_id)),
    }


def _metrics(row: ResearchEvidence, diag: Mapping[str, Any] | None) -> dict[str, Any]:
    m = row.metrics or {}
    bench = m.get("benchmark") or {}
    return {"evidence": row.evidence_id, "trades": row.trades, "net": row.net, "profit_factor": m.get("profit_factor"),
            "expectancy": m.get("expectancy"), "max_drawdown": m.get("max_drawdown"),
            "expectancy_r": ((diag or {}).get("diagnostics") or {}).get("r", {}).get("mean"),
            "benchmark_p95": bench.get("p95"), "benchmark_median": bench.get("median"), "g2_pass": bench.get("g2_pass"),
            "gates": qualification.gates(_record(row))}  # fmt: skip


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
                       **(_metrics(row, diag) if row is not None else {"evidence": None})}  # fmt: skip
                if (
                    preds and p.role == "gating" and diag is not None
                ):  # OD-45: preregistered criteria, stricter only
                    run["preregistered"] = [
                        qualification.check_prediction(x, diag["diagnostics"]) for x in preds
                    ]
                per.append(run)
            pending = [x for x in per if x["job_state"] in ("not_submitted", "queued", "leased")]
            failed = [x for x in per if x["job_state"] == "failed"]
            values = [v for x in per if x.get("gates") for v in x["gates"].values()]
            values += [x["result"] for r in per for x in r.get("preregistered") or []]
            status = ("pending" if pending else "incomplete" if failed else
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
                                      "technical": [technical_failure(x["scenario"], x["error"]) for x in failed]}  # fmt: skip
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


def technical_failures(evaluations: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every failed run of every stage (computed from the runs, so outcomes recorded before rc2 work too)."""
    out = []
    for version, e in evaluations.items():
        for stage, st in (e.get("stages") or {}).items():
            for r in st.get("runs") or []:
                if r.get("job_state") == "failed":
                    out.append({"strategy_version": version, "stage": stage,
                                **technical_failure(r.get("scenario", ""), r.get("error"))})  # fmt: skip
    return out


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
    ]
    if limit_hit or list(problems) or any(r.get("job_state") in ("not_submitted", "queued", "leased")
                                          or _code(r.get("error")) == "cancelled_by_campaign" for r in runs):  # fmt: skip
        return "incomplete"
    if any(r.get("job_state") == "failed" for r in runs):
        return "completed_with_technical_errors"
    return "complete"


def outcome_view(
    outcome: Mapping[str, Any] | None, status: str | None = None,
    generation_failures: list[dict[str, Any]] | None = None,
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
    result = INCONCLUSIVE if recorded == NO_CANDIDATE and evaluation != "complete" else recorded
    runs = [
        r
        for e in evaluations.values()
        for st in (e.get("stages") or {}).values()
        for r in st.get("runs") or []
    ]
    done = sum(1 for r in runs if r.get("evidence"))
    rejected = len(outcome.get("rejected") or [])
    open_ = len(outcome.get("incomplete") or [])
    if result == INCONCLUSIVE:
        text = (f"Inconclusive: {len(techs)} of {len(runs)} evaluation runs did not complete for technical reasons; "
                f"no financial conclusion for {open_} strategy version(s). {rejected} version(s) were fully "
                f"evaluated and rejected; {done} runs produced evidence.")  # fmt: skip
    elif result == NO_CANDIDATE:
        text = f"No qualified candidate after a complete evaluation ({done} runs, {rejected} version(s) rejected)."
    else:
        text = f"{len(outcome.get('candidates') or [])} candidate(s); evaluation {evaluation.replace('_', ' ')}."
    return {"result": result, "recorded_result": recorded, "evaluation": evaluation, "derived_at_read": derived,
            "technical_failures": techs, "runs": len(runs), "runs_with_evidence": done, "summary": text}  # fmt: skip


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


def _recoverable(planned: list[Planned], state: Mapping[str, Mapping[str, Any]]) -> list[Planned]:
    return [p for p in planned if state[p.spec_sha256]["state"] == "failed" and not state[p.spec_sha256]["evidence"]
            and _code(state[p.spec_sha256]["error"]) != "cancelled_by_campaign"]  # fmt: skip


def _base_sha(spec: Mapping[str, Any]) -> str:
    return jobs.spec_sha256(jobs.parse_spec({k: v for k, v in spec.items() if k != "attempt"}))


def _open_recovery(session: Session, key: str) -> str | None:
    """The key of a campaign (not cancelled) that recovers ``key``, if any."""
    for d in cv.documents(session, KIND):
        other = cv.get_version(session, KIND, d["key"], d["latest_version"]).content
        if (other.get("recovery") or {}).get("of") == key and other["status"] != "cancelled":
            return str(d["key"])
    return None


def recovery_body(session: Session, key: str, index: Mapping[str, Any]) -> dict[str, Any]:
    """A linked recovery campaign for the technically failed jobs of finished campaign ``key`` (nothing else)."""
    _, parent = latest(session, key)
    if parent["status"] not in ("completed", "stopped_limit"):
        raise cv.VersionError(
            409, "not_finished", f"{key} is {parent['status']}: recover a finished campaign"
        )
    existing = _open_recovery(session, key)
    if existing:
        raise cv.VersionError(409, "recovery_exists", f"{existing} already recovers {key}")
    planned, _, state = _planned_state(session, parent, index)
    failed = _recoverable(planned, state)
    if not failed:
        raise cv.VersionError(409, "nothing_to_recover", f"{key} has no technically failed job")
    versions = [v for v in strategies(parent) if any(p.strategy_version == v for p in failed)]
    roles = {}
    for v, r in (parent.get("roles") or {}).items():
        if v in versions:
            roles[v] = r if r.get("parent") in (None, *versions) else {"kind": r["kind"]}
    dev, rob = parent["development"], parent["robustness"]
    per_version = 1 + len(dev["stress_scenarios"])
    backtests = len(versions) * per_version * (2 if rob["enabled"] else 1)
    attempt = max(int(p.spec.get("attempt") or 1) for p in failed) + 1
    return {"name": f"Recovery of {key}: {parent['name']}"[:80], "mode": "existing", "strategies": versions,
            "roles": roles, "generation": None, "development": dev, "robustness": rob,
            "limits": {"max_generated": 0, "max_iterations": 0, "max_ai_usd": 0.0,
                       "max_backtests": min(backtests, HARD_LIMITS["max_backtests"]),
                       "max_duration_hours": parent["limits"]["max_duration_hours"]},
            "exploratory_paper": parent["exploratory_paper"], "seed": parent["seed"],
            "planner": parent.get("planner"),
            "note": f"Recovery of the {len(failed)} technically failed job(s) of {key} after the v03.9.3-rc2 "
                    "engine corrections; successful jobs are reused, never re-run.",
            "recovery": {"of": key, "attempt": attempt, "failed": sorted({_base_sha(p.spec) for p in failed}),
                         "experiment": parent.get("experiment"),
                         "note": "same evaluation (strategy, dataset, costs, window, seed) as attempt "
                                 f"{attempt}; the failed attempts left no evidence and count nothing (OD-39); "
                                 "each recovered evaluation counts once when its evidence exists"}}  # fmt: skip


def create_recovery(
    session: Session, actor: str, key: str, index: Mapping[str, Any]
) -> dict[str, Any]:
    return create(session, actor, recovery_body(session, key, index))


def _open_continuation(session: Session, key: str) -> str | None:
    """The key of an unfinished campaign (draft, running, paused) that continues ``key``, if any."""
    for d in cv.documents(session, KIND):
        other = cv.get_version(session, KIND, d["key"], d["latest_version"]).content
        if (other.get("continuation") or {}).get("of") == key and other["status"] in ("draft", "running", "paused"):
            return str(d["key"])
    return None


def continuation_body(session: Session, key: str, index: Mapping[str, Any], *, model: str, max_ai_usd: float,
                      max_generated: int, max_iterations: int, max_variants_per_round: int, effort: str | None = None,
                      parent: str | None = None, retry_on_truncation: bool = False) -> dict[str, Any]:  # fmt: skip
    """v03.9.6: a linked continuation of finished campaign ``key`` (the earlier campaign is never reopened or changed).
    ``parent`` = one evaluated version to improve first (manual), or None: every evaluated version, chosen by merit.
    The continued versions keep their evaluation (dataset, costs, window, seed, planner): their identical jobs and
    evidence are reused, never re-run, and the evidence stays in the earlier campaign's experiment (counted once).
    Generation is improvement only (no initial generation); its budget, versions and rounds are the continuation's."""
    _, prev = latest(session, key)
    if prev["status"] not in ("completed", "stopped_limit"):
        raise cv.VersionError(409, "not_finished", f"{key} is {prev['status']}: continue a finished campaign")
    existing = _open_continuation(session, key)
    if existing:
        raise cv.VersionError(409, "continuation_exists", f"{existing} already continues {key}")
    # the RECORDED evaluation of the finished campaign (never recomputed, never changed); recomputed only for a
    # campaign finished before outcomes carried their evaluations
    evals = (prev.get("outcome") or {}).get("evaluations")
    if not evals:
        planned, _, state = _planned_state(session, prev, index)
        evals = evaluate(session, prev, planned, state)
    evaluated = [v for v in strategies(prev) if run_merit(evals, v) is not None]
    if not evaluated:
        raise cv.VersionError(409, "nothing_to_continue", f"{key} has no evaluated strategy version")
    if parent is not None and parent not in evaluated:
        raise cv.VersionError(422, "invalid_parent", f"{str(parent)[:12]} is not an evaluated version of {key}")
    chosen = [parent] if parent else evaluated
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
    per_version = (1 + len(dev["stress_scenarios"])) * (2 if rob["enabled"] else 1)
    reused = sum(len(st.get("runs") or []) for v in chosen for st in (evals.get(v) or {}).get("stages", {}).values())
    gen: dict[str, Any] = {"model": model, "templates": templates}
    if effort:
        gen["effort"] = effort
    if retry_on_truncation:
        gen["retry_on_truncation"] = True
    return {"name": f"Continuation of {key}: {prev['name']}"[:80], "mode": "existing", "strategies": chosen,
            "roles": roles, "generation": gen, "development": dev, "robustness": rob,
            "limits": {"max_generated": int(max_generated), "max_iterations": int(max_iterations),
                       "max_backtests": min(reused + int(max_generated) * per_version, HARD_LIMITS["max_backtests"]),
                       "max_duration_hours": prev["limits"]["max_duration_hours"], "max_ai_usd": float(max_ai_usd),
                       "initial_generated": 0, "max_variants_per_round": int(max_variants_per_round)},
            "exploratory_paper": prev["exploratory_paper"], "seed": prev["seed"], "planner": prev.get("planner"),
            "note": f"Continuation of {key}: improvement only; the continued versions' evidence is reused, never re-run.",
            "continuation": {"of": key, "parent": parent, "selection": "manual" if parent else "merit",
                             "improved_before": sorted(v for v in _improved_sources(prev) if v in chosen),
                             "depths": {v: d for v, d in depths.items() if v in chosen},
                             "experiment": prev.get("experiment"),
                             "note": "in-sample research on the same development data (never independent validation); "
                                     "robustness and PAPER eligibility stay with the existing policies"}}  # fmt: skip


def create_continuation(session: Session, actor: str, key: str, index: Mapping[str, Any],
                        **choice: Any) -> dict[str, Any]:  # fmt: skip
    return create(session, actor, continuation_body(session, key, index, **choice))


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
            record, diag["diagnostics"], random_median_net=median, stress=pair
        )
    return items, development, eligibility, len(dev.get("technical") or [])


#: v03.9.5: the order in which lessons of OTHER versions fill an improvement or history block (edge first)
LESSON_PRIORITY: Final = ("negative_execution_adjusted_gross", "random_entry_comparison", "cost_sensitivity",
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
                     version: str, siblings: Sequence[str] = ()) -> dict[str, Any]:  # fmt: skip
    """What a generator may see: development-screen lessons and diagnostics summaries (D, generator-visible spans
    only), checked by the generator firewall. Robustness (reserved D) and anything else never enters. v03.9.5: the
    lessons of the other evaluated versions of the campaign (``siblings``, best first) follow the parent's own, up to
    the block limit, each with its exact provenance."""
    from maq_api.research import dev_lessons

    items, development, eligibility, technical = _lessons_of(session, evaluations, version)
    own = dev_lessons.project(development)[:MAX_BLOCK_LESSONS]
    taken = {str(x["lesson_id"]) for x in own}
    groups = [dev_lessons.project(_lessons_of(session, evaluations, v)[1]) for v in siblings if v != version]
    others = _round_robin(groups, MAX_BLOCK_LESSONS - len(own), 4, taken) if groups else []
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
    if siblings:  # v03.9.5: which versions contributed (absent for a parent-only context: the earlier keys)
        context["lesson_sources"] = sorted({str(x["provenance"]["strategy_version"]) for x in combined})
    firewall.check(context, "generator")
    return context


#: v03.9.5 merit-based improvement selection (replaces the version-id order); deterministic, recorded per round
IMPROVEMENT_SELECTION: Final = {
    "format": "techi-improvement-selection/1",
    "eligible": "development screen pass or fail and every development run succeeded with evidence (technical "
                "failures are never improved)",
    "order": ["sample sufficient: every development run has at least the development-lesson policy's min_trades",
              "mechanism not yet improved in this campaign (diversity)",
              "stress-run net above the matched random median, as a share of the random p95 - median spread",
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
            "max_drawdown": ref.get("max_drawdown"), "trades_min": min(int(r.get("trades") or 0) for r in runs)}  # fmt: skip


def improvement_order(session: Session, content: Mapping[str, Any], evaluations: Mapping[str, Any]
                      ) -> list[dict[str, Any]]:  # fmt: skip
    """The campaign's evaluated versions that may be improved, best first (``IMPROVEMENT_SELECTION``). Reads the
    recorded evaluation runs only (the same metrics the ranking uses); never a gate change, never a new ranking."""
    from maq_api.factory import candidates as cands
    from maq_api.research import dev_lessons

    def mechanism(v: str) -> str | None:
        spec = _spec_of(session, v)
        return str(cands.mechanism_signature(spec)["signature"]) if spec else None

    sources = {str(it["source"]) for it in content.get("iterations") or [] if it.get("source") and not it.get("skipped")}
    sources |= set((content.get("continuation") or {}).get("improved_before") or [])
    improved = {mechanism(v) for v in sources}
    rows = []
    for version in sorted(evaluations):
        m = run_merit(evaluations, version)
        if m is None:
            continue
        mech = mechanism(version)
        rows.append({"version": version, "sufficient": m["trades_min"] >= int(dev_lessons.POLICY["min_trades"]),
                     "new_mechanism": mech not in improved, "mechanism": mech,
                     "random_median_excess": m["random_median_excess"], "stress_net": m["stress_net"],
                     "max_drawdown": m["max_drawdown"]})  # fmt: skip
    rows.sort(key=lambda r: (not r["sufficient"], not r["new_mechanism"],
                             -(r["random_median_excess"] if r["random_median_excess"] is not None else -1e18),
                             -(float(r["stress_net"]) if r["stress_net"] is not None else -1e18),
                             float(r["max_drawdown"]) if r["max_drawdown"] is not None else 1e18,
                             r["version"]))  # fmt: skip
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows


def lineage(content: Mapping[str, Any], evaluations: Mapping[str, Any]) -> list[dict[str, Any]]:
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
        improved = None
        if pm and cm and None not in (pm["stress_net"], cm["stress_net"]):
            pe = pm["random_median_excess"] if pm["random_median_excess"] is not None else -1e18
            ce = cm["random_median_excess"] if cm["random_median_excess"] is not None else -1e18
            improved = bool(float(cm["stress_net"]) > float(pm["stress_net"]) and ce > pe)
        out.append({"version": g["version"], "parent": parent, "generation": generation,
                    "mechanism": (g.get("mechanism") or {}).get("key"), "lineage": g.get("lineage"),
                    "execution": g.get("execution"), "parent_merit": pm, "child_merit": cm, "improved": improved})  # fmt: skip
    return out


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
    done = _improved_sources(content)
    if not any(r["version"] not in done for r in improvement_order(session, content, evaluations)):
        return {"reason": "no_eligible_parent", "detail": "every evaluated version has been improved or is not eligible"}
    return None


def _improved_sources(content: Mapping[str, Any]) -> set[str]:
    """Parents already improved: in this campaign, and (a continuation) in its parent campaign, except the operator's
    explicitly chosen starting parent before its first round here."""
    done = {str(i["source"]) for i in content.get("iterations") or [] if i.get("source")}
    cont = content.get("continuation") or {}
    before = set(cont.get("improved_before") or [])
    if cont.get("parent") and not any(not i.get("skipped") for i in content.get("iterations") or []):
        before.discard(str(cont["parent"]))
    return done | before


#: v03.9.5 cross-campaign learning for an initial generation (techi-history/1)
HISTORY_LESSONS: Final = 20
HISTORY_MECHANISMS: Final = 30
HISTORY_PER_VERSION: Final = 3


def history_block(session: Session, key: str, template_id: str) -> dict[str, Any] | None:
    """Development lessons of EARLIER research campaigns relevant to a new generation: same instrument and timeframe
    as the template, every evaluated version contributing (newest campaign first, failure categories in
    ``LESSON_PRIORITY`` order), plus the mechanisms they tested with lesson-level observations (never a gate or a
    verdict; a mechanism is never blacklisted). Computed from the persisted evidence under the CURRENT lesson policy;
    firewall-checked; None when nothing relevant exists."""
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
    for _camp, spec, items in found.values():
        m = cands.mechanism_signature(spec)
        agg = mechanisms.setdefault(m["signature"], {"signature": m["signature"], "mechanism": m["key"],
                                                     "tags": m["tags"], "families": [], "versions": 0,
                                                     "above_random_median": 0, "survives_stress": 0,
                                                     "positive_execution_adjusted_gross": 0, "lesson_ids": []})  # fmt: skip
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
        agg["lesson_ids"] = sorted({*agg["lesson_ids"], *(str(x["lesson_id"]) for x in items)})[:10]
    picked = _trim(_round_robin([items for (_c, _s, items) in found.values()], HISTORY_LESSONS, HISTORY_PER_VERSION,
                                set(), rotate=True), MAX_HISTORY_BYTES)  # fmt: skip
    block = {"format": "techi-history/1", "lessons": picked, "lesson_ids": [str(x["lesson_id"]) for x in picked],
             "tested_mechanisms": sorted(mechanisms.values(), key=lambda m: (-m["versions"], m["signature"]))[
                 :HISTORY_MECHANISMS],
             "policy_sha256": dev_lessons.POLICY_SHA256,
             "retrieval": {"instrument": instrument, "timeframe": timeframe,
                           "campaigns": sorted({c for (c, _s, _i) in found.values()}), "versions": len(found),
                           "rule": "same instrument and timeframe; every evaluated version contributes up to "
                                   f"{HISTORY_PER_VERSION} lessons, newest campaign first, failure categories by "
                                   "priority; development evidence only (techi-dev-lesson/1 policy)"}}  # fmt: skip
    firewall.check(block, "generator")
    return block


#: the executable fields of a strategy specification a generator may see: never free text (description, notes,
#: conventions, lineage), whose dates and references the firewall would rightly refuse
EXECUTABLE_KEYS: Final = ("format", "strategy_id", "version", "instrument", "timeframe", "type", "indicators",
                          "entries", "exits", "risk", "filters", "execution")  # fmt: skip


def executable_spec(spec: Mapping[str, Any] | None) -> dict[str, Any] | None:
    return None if spec is None else {k: spec[k] for k in EXECUTABLE_KEYS if k in spec}


def _iterations_used(content: Mapping[str, Any]) -> int:
    """Improvement attempts counted against ``max_iterations`` (a skipped version is not an attempt)."""
    return sum(1 for i in content.get("iterations") or [] if not i.get("skipped"))


# ---------------------------------------------------------------------------- the tick
@dataclass
class TickResult:
    key: str
    submitted: int = 0
    events: list[str] = field(default_factory=list)


def _experiment(session: Session, actor: str, content: dict[str, Any], key: str, planned: list[Planned],
                state: Mapping[str, Mapping[str, Any]]) -> str | None:  # fmt: skip
    """Register every new campaign evidence record in the campaign's experiment with its trial kind (OD-39)."""
    from maq_api.services import research_experiments as exps

    gating_ev = {
        (p.stage, p.strategy_version): state[p.spec_sha256]["evidence"]
        for p in planned
        if p.role == "gating"
    }
    roles = content.get("roles") or {}
    trials: list[dict[str, Any]] = []
    for p in planned:
        ev = state[p.spec_sha256]["evidence"]
        if not ev:
            continue
        parent_gating = gating_ev.get((p.stage, p.strategy_version))
        if p.role == "stress":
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
                "variant"
                if (role.get("kind") == "variant" or generated)
                else "independent_hypothesis"
            )
            source = role.get("parent") or (generated or {}).get("parent")
            parent = gating_ev.get(("development", source)) if source else None
            trials.append({"evidence_id": ev, "kind": kind, "parent": parent})
    if not trials:
        return content.get("experiment")
    existing = content.get("experiment")
    if existing is None:
        made = exps.create(session, actor, {"title": f"Campaign {key}: {content['name']}"[:120],
                                            "purpose": "development", "profile": "RESEARCH", "hypotheses": [],
                                            "trials": [t for t in trials if t["kind"] != "stress_scenario"
                                                       or t["parent"] in {x["evidence_id"] for x in trials}],
                                            "note": f"automated campaign {key}"})  # fmt: skip
        return str(made["key"])
    version = cv.latest_version(session, exps.KIND, existing)
    have = {
        t["evidence_id"]
        for t in cv.get_version(session, exps.KIND, existing, version).content["trials"]
    }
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
    # 1. generation (mode generate): one queued request per selected template, answered by the api
    if content["mode"] == "generate" and not _ai_of(content, "generate") and not over_time:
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
        total = allocation(limits, content["mode"])["initial"]  # v03.9.6: never the improvement reserve
        for n, tpl in enumerate(templates):
            share = min(
                math.ceil(total / len(templates)), total - n * math.ceil(total / len(templates)), 10
            )
            if share > 0:
                request = _ai_request(key, "generate", tpl, share, now)
                try:  # v03.9.5: lessons of earlier campaigns of this instrument and timeframe (fail closed: none)
                    history = history_block(session, key, tpl)
                except firewall.FirewallRefused:
                    history = None
                if history is not None:
                    request["history"] = history
                content.setdefault("ai", []).append(request)
        changed = True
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
    submitted_before = sum(1 for s in state.values() if s["state"] != "not_submitted")
    budget = int(limits["max_backtests"]) - submitted_before
    limit_hit = over_time
    for p in planned:
        s = state[p.spec_sha256]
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
    # 5. experiment registration of new evidence
    exp = _experiment(session, actor, content, key, planned, state)
    if exp != content.get("experiment"):
        content["experiment"], changed = exp, True
    # 6. improvement iterations (bounded, documented hypothesis, firewall-checked context)
    evaluations = evaluate(session, content, planned, state)
    running = any(s["state"] in ("queued", "leased") for s in state.values())
    unsent = any(s["state"] == "not_submitted" for s in state.values())
    ai_open = any(r["status"] in AI_OPEN for r in content.get("ai") or [])
    # past a limit, unsent jobs are never sent; an open AI request is always waited for (it may hold a reservation)
    pending = running or (unsent and not limit_hit) or ai_open
    if not pending and not over_time and limits["max_iterations"] > _iterations_used(content):
        # v03.9.6: deterministic stopping (budget, limits, stagnation, duplicates, technical failures, no parent)
        if ai_ok and improvement_stop(session, key, content, evaluations) is None:
            done = _improved_sources(content)
            # v03.9.5: merit order (IMPROVEMENT_SELECTION), not the version-id order; technically invalid excluded
            order = improvement_order(session, content, evaluations)
            manual = (content.get("continuation") or {}).get("parent")
            if manual and manual not in done:  # v03.9.6: the operator's starting parent goes first, once
                order = sorted(order, key=lambda r: r["version"] != manual)
            ranked = [r["version"] for r in order]
            depths = {x["version"]: x["generation"] for x in lineage(content, evaluations)}
            depths.update({str(k): int(v) for k, v in ((content.get("continuation") or {}).get("depths") or {}).items()
                           if k not in depths})  # fmt: skip
            for merit in order:
                version_id = merit["version"]
                if version_id in done:
                    continue
                try:
                    context = learning_context(session, content, evaluations, version_id,
                                               siblings=[v for v in ranked if v != version_id])  # fmt: skip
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
                            "result": "no eligible development lesson (techi-dev-learning-policy/2): not improved",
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
                left = int(limits["max_generated"]) - len(content.get("generated") or [])
                per_round = allocation(limits, content["mode"])["per_round"]
                request = _ai_request(
                    key, "improve", template, min(left, per_round, 10), now, source=version_id
                )
                request["improvement"] = {"format": "techi-improvement/1", "parent_version": version_id,
                                          "parent_spec": context["spec"], "lessons": context["development_lessons"][:30],
                                          "lesson_ids": used[:30], "policy_sha256": context["development_policy"]}  # fmt: skip
                content.setdefault("ai", []).append(request)
                content.setdefault("iterations", []).append({"at": _iso(now), "source": version_id,
                                                             "request": request["id"], "lessons": used,
                                                             "lesson_sources": context.get("lesson_sources", []),
                                                             "selection": {"policy": IMPROVEMENT_SELECTION["format"],
                                                                           "manual": version_id == manual, **merit},
                                                             "generation": depths.get(version_id, 0) + 1})  # fmt: skip
                changed = True
                break  # one improvement attempt per tick
            pending = any(
                True for g in content.get("generated") or [] if g["version"] not in evaluations
            ) or any(r["status"] in AI_OPEN for r in content.get("ai") or [])
    # 7. completion: ranking, learning summary, exploratory PAPER eligibility
    if not pending and (limit_hit or not _more_work(session, key, content, evaluations)):
        if limit_hit:
            withdrawn = cancel_queued(
                session,
                [p.spec_sha256 for p in planned if state[p.spec_sha256]["state"] == "queued"],
            )
            content["events"].append(
                {"at": _iso(now), "event": "limit_reached", "withdrawn_jobs": withdrawn}
            )
        outcome = rank(evaluations)
        outcome["evaluation"] = completeness(evaluations, problems, limit_hit)
        ai_problems = [r for r in content.get("ai") or [] if r["status"] in AI_PROBLEMS and not _recovered(content, r)]
        if (
            ai_problems and outcome["evaluation"] == "complete"
        ):  # an AI request that failed is a technical gap
            outcome["evaluation"] = "completed_with_technical_errors"
        outcome["ai"] = {"requests": len(content.get("ai") or []), "problems": len(ai_problems),
                         "spent_usd": ai_spent(session, key)}  # fmt: skip
        if outcome["result"] == NO_CANDIDATE and outcome["evaluation"] != "complete":
            outcome["result"] = (
                INCONCLUSIVE  # never a financial conclusion from an incomplete evaluation
            )
        outcome["technical_failures"] = technical_failures(evaluations) + ai_failures(session, content)
        outcome["problems"] = problems
        # v03.9.6: why the improvement loop stopped, the version allocation and the parent-versus-child lineage
        outcome["stop"] = (improvement_stop(session, key, content, evaluations) if (content.get("generation") or {})
                           .get("templates") else None) or ({"reason": "limit_reached", "detail": "a backtest or "
                           "duration limit was reached"} if limit_hit else {"reason": "evaluation_complete",
                           "detail": "every planned evaluation finished"})  # fmt: skip
        outcome["allocation"] = allocation(limits, content["mode"])
        outcome["lineage"] = lineage(content, evaluations)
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
    session: Session, key: str, content: Mapping[str, Any], evaluations: Mapping[str, Any]
) -> bool:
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
                source: str | None = None, retry_of: str | None = None) -> dict[str, Any]:  # fmt: skip
    """One queued AI request. Its id is derived from the campaign, kind, template and source (and, for the one
    permitted retry, the failed request): the same request is never queued twice and never answered twice (the
    factory child campaign has exactly one call)."""
    tail = f"|retry:{retry_of}" if retry_of else ""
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
            actor: str | None = None, now: datetime | None = None) -> dict[str, Any]:  # fmt: skip
    """Answer the campaign's oldest open AI request through the EXISTING factory pipeline: a child factory campaign
    (``research_lab.compose`` + ``factory.campaign.create``, techi-generator/5, the template's genuine evidence and
    snapshot, the parent's budget left as its cap, the improvement block for an improvement round), ONE paid call
    (``factory.generator.generate``: reservation committed before the call, the parent's campaign-wide budget checked
    under a lock, no retry) and the registration of every accepted candidate (``factory.dynamic_registry``) as an
    immutable version that the campaign then backtests, stresses, ranks and learns from like any other.

    Restart safe: a request found ``running`` is never called again once its child holds a reservation (a reservation
    without an outcome is ``interrupted`` and counts its reserved estimate)."""
    from maq_api.factory import campaign as fc
    from maq_api.factory import generator as fgen
    from maq_api.factory import research_lab
    from maq_api.factory import research_models as rm

    now = now or _now()
    ok, why = generation_status()
    if not ok:
        return {"key": key, "blocked": why}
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
                return _ai_finish(s, key, req["id"], name, None, actor, now)
        else:
            name = f"{key}-ai{sum(1 for r in content['ai'] if r.get('child')) + 1:02d}"
            try:
                tpl = ai_template(s, str(req["template"]))
                if tpl is None:
                    raise fc.CampaignError(
                        "the template is no longer generator-ready (evidence or snapshot)"
                    )
                fc.lock_parent(s, key)
                left = fc.parent_budget(s, key)["remaining_usd"]
                gen = content["generation"]
                entry = rm.require_verified(str(gen["model"]))
                effort = gen.get("effort") or entry.capabilities.default_effort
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
                    effort=gen.get("effort") or entry.capabilities.default_effort, objective=gen.get("objective"),
                    max_candidates=max(1, min(int(req["candidates"]), fc.MAX_CANDIDATES)), max_calls=1,
                    max_usd=cap, max_output_tokens=tokens,
                    override_reason=f"inside research campaign {key}: its AI budget approved by the operator"
                    if override else None)  # fmt: skip
                pre = research_lab.compose(s, form)
                pre["parent_campaign"] = key
                # v03.9.5: research campaigns generate with techi-generator/6 (the research capability catalog and
                # the HISTORY block); the laboratory keeps /5
                pre["generator"] = fgen.GENERATOR_VERSION_V6
                if req.get("improvement"):
                    pre["improvement"] = req["improvement"]
                if req.get("history"):
                    pre["history"] = req["history"]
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
    with open_session() as s:
        return _ai_finish(s, key, req["id"], name, error_text, actor, now)


def _ai_finish(s: Session, key: str, request_id: str, child: str, error: str | None, actor: str | None,
               now: datetime) -> dict[str, Any]:  # fmt: skip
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
    if state["pending_reservations"]:
        req.update(status="interrupted", error="the paid call has no recorded outcome (a restart or a crash): counted "
                                               "at its reserved estimate and never retried")  # fmt: skip
    elif error and not state["calls_used"]:
        req.update(status="refused", error=error)
    elif error:
        req.update(status="failed", error=error)
        _maybe_retry(s, key, content, req, child, now)
    else:
        reg = dynamic_registry.register_campaign(s, child, actor)
        versions = [str(e["version_id"]) for e in reg["candidates"] if e.get("version_id")]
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
        for v in versions:
            if v not in known and v not in content["strategies"]:
                entry: dict[str, Any] = {"version": v, "parent": req.get("source"), "hypothesis": hyp_key,
                                         "cost_usd": round(share, 6), "factory_campaign": child}  # fmt: skip
                if lessons_used:
                    entry["lessons"] = lessons_used
                lineage = _mechanism_lineage(s, v, seen)
                if lineage is not None:  # v03.9.5: new mechanism or parameter variant; MQL5 parity or research only
                    entry.update(lineage)
                    seen.add(str(lineage["mechanism"]["signature"]))
                content.setdefault("generated", []).append(entry)
        req.update(status="done", versions=versions, refused_candidates=len(refused))
        for it in content.get("iterations") or []:
            if it.get("request") == request_id:
                it.update(version=versions[0] if versions else None, versions=versions, hypothesis=hyp_key,
                          cost_usd=req["cost_usd"],
                          result=None if versions else "no candidate passed the factory validation")  # fmt: skip
    _write(s, _owner(s, key), key, content, f"AI request {request_id} {req['status']}", version)
    return {"key": key, "request": request_id, "status": req["status"], "versions": req.get("versions", []),
            "cost_usd": req["cost_usd"], "error": req.get("error")}  # fmt: skip


def _recovered(content: Mapping[str, Any], request: Mapping[str, Any]) -> bool:
    """v03.9.5-rc2: a failed request whose permitted retry produced versions (its cost and reason stay recorded)."""
    retry = next((r for r in content.get("ai") or [] if r.get("retry_of") == request.get("id")), None)
    return bool(retry and retry.get("status") == "done" and retry.get("versions"))


def _maybe_retry(s: Session, key: str, content: dict[str, Any], req: dict[str, Any], child: str,
                 now: datetime) -> None:  # fmt: skip
    """v03.9.5-rc2: at most ONE controlled retry of a cut-off answer (stop_reason max_tokens), only when the campaign
    configuration permits it (``generation.retry_on_truncation``), with a larger supported output limit (twice the
    failed one, never above the campaign's absolute ceiling). The budget is checked again before the retry is called
    (``ai_step``); the failed call's cost and reason stay recorded. Nothing incomplete is ever parsed."""
    from maq_api.factory import campaign as fc

    if TRUNCATED not in str(req.get("error") or "") or req.get("retry_of"):
        return
    if not (content.get("generation") or {}).get("retry_on_truncation"):
        req["retry"] = {"queued": False, "reason": "retry_on_truncation is not enabled for this campaign"}
        return
    used = int(fc.get(s, child).preregistration["budget"]["max_output_tokens"])
    larger = min(used * 2, fc.ABSOLUTE_MAX_OUTPUT_TOKENS)
    if larger <= used:
        req["retry"] = {"queued": False, "reason": f"{used} output tokens is already the largest supported limit"}
        return
    retry = _ai_request(key, str(req["kind"]), str(req["template"]), int(req["candidates"]), now,
                        source=req.get("source"), retry_of=str(req["id"]))  # fmt: skip
    retry["max_output_tokens"] = larger
    for carried in ("improvement", "history"):
        if req.get(carried):
            retry[carried] = req[carried]
    content.setdefault("ai", []).append(retry)
    req["retry"] = {"queued": True, "request": retry["id"], "max_output_tokens": larger}


def _known_mechanisms(session: Session, content: Mapping[str, Any]) -> set[str]:
    """The mechanism signatures this campaign already holds (its strategies, its generated versions and the
    mechanisms its history block listed as tested)."""
    from maq_api.factory import candidates as cands

    out: set[str] = set()
    versions = list(content.get("strategies") or []) + [g["version"] for g in content.get("generated") or []]
    for v in versions:
        spec = _spec_of(session, str(v))
        if spec:
            out.add(str(cands.mechanism_signature(spec)["signature"]))
    for r in content.get("ai") or []:
        out |= {str(m["signature"]) for m in (r.get("history") or {}).get("tested_mechanisms") or []}
    return out


def _mechanism_lineage(session: Session, version: str, seen: set[str]) -> dict[str, Any] | None:
    """A registered version's executable mechanism (read from its rules), whether it is new for the campaign or a
    parameter variant of one it already holds, and its execution capability (MQL5-verified or research only)."""
    from maq_api.factory import campaign as fc
    from maq_api.factory import candidates as cands

    spec = _spec_of(session, version)
    if not spec:
        return None
    mech = cands.mechanism_signature(spec)
    return {"mechanism": {"signature": mech["signature"], "key": mech["key"]},
            "lineage": "parameter_variant" if mech["signature"] in seen else "new_mechanism",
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
        ai_step(database.session, key, lambda name: paid_completion(database, settings, name))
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
        eligible = qualification.exploratory_paper_eligible(
            dev, rob
        )  # C3: the one eligibility rule
        out.append({"strategy_version": version, "eligible": eligible, "label": qualification.EXPLORATORY_LABEL,
                    "auto_enroll": bool(content["exploratory_paper"]["auto_enroll"]) and eligible,
                    "reason": "development and robustness passed" if eligible else
                    f"development {dev or 'not run'}, robustness {rob or 'not run'}"})  # fmt: skip
    return out


def summary(session: Session, key: str, index: Mapping[str, Any]) -> dict[str, Any]:
    """Read-only view for the dashboard: configuration, status, derived progress and (when finished) the outcome."""
    version, content = latest(session, key)
    planned, problems, state = _planned_state(session, content, index)
    recovered_by = _open_recovery(session, key)
    counts: dict[str, int] = {}
    for s in state.values():
        counts[s["state"]] = counts.get(s["state"], 0) + 1
    names = {r.id: (r.strategy_id, r.version_label) for r in session.scalars(
        select(FactoryStrategyVersion).where(FactoryStrategyVersion.id.in_(strategies(content))))}  # fmt: skip
    evaluations = evaluate(session, content, planned, state)
    spent = ai_spent(session, key)
    return {"key": key, "version": version, **{k: content.get(k) for k in SPEC_KEYS | STATE_KEYS if k != "outcome"},
            "names": {v: {"strategy_id": n[0], "version": n[1]} for v, n in names.items()},
            "progress": {"planned": len(planned), "by_state": counts, "problems": problems},
            "evaluations": evaluations, "outcome": content.get("outcome"),
            "outcome_view": outcome_view(content.get("outcome"), content["status"], ai_failures(session, content)),
            "recoverable": 0 if recovered_by or content["status"] not in ("completed", "stopped_limit")
            else len(_recoverable(planned, state)), "recovered_by": recovered_by,
            # v03.9.6: allocation, budget, next request, lineage, live stop reason, continuation links
            "allocation": allocation(content["limits"], content["mode"]),
            "budget": {"max_ai_usd": float(content["limits"]["max_ai_usd"]), "spent_usd": round(spent, 4),
                       "remaining_usd": round(max(float(content["limits"]["max_ai_usd"]) - spent, 0.0), 4),
                       "ceiling_usd": CAMPAIGN_MAX_AI_USD, "next_call": next_call(session, key, content)},
            "lineage": lineage(content, evaluations),
            "stop": (content.get("outcome") or {}).get("stop") if content["status"] in TERMINAL else (
                improvement_stop(session, key, content, evaluations) if content.get("generation") else None),
            "continued_by": _open_continuation(session, key)}  # fmt: skip


def trial_view(session: Session) -> dict[str, Any]:
    """N_raw / N_sel for the dashboard header of the campaign view (techi-trial-accounting/2)."""
    from maq_api.routes.research_learning import _all_returns
    from maq_api.services import research_experiments as exps

    led = trial_ledger.accounting(
        session, _all_returns(session), exps.reruns(session), exps.stress_scenarios(session)
    )
    return {
        "n_raw": led["n_raw"],
        "n_sel": led["n_sel"],
        "binding": led["binding"],
        "format": led["format"],
    }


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
            "limits": {"max_iterations": 2, "max_duration_hours": 72, "backtests_per_version": 4},
            "problems": problems}  # fmt: skip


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
