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

import math
import re
from collections.abc import Callable, Iterable, Mapping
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
HARD_LIMITS: Final = {"max_generated": 20, "max_iterations": 5, "max_backtests": 300, "max_duration_hours": 336,
                      "max_ai_usd": 8.0}  # fmt: skip  # max_ai_usd: the generator's budget override ceiling
ROLES: Final = ("independent_hypothesis", "variant")
INFRA_ERRORS: Final = ("broker_error", "launcher", "no launcher result", "timeout")
MAX_RETRIES: Final = 2
SHA = re.compile(r"^[0-9a-f]{64}$")
SPEC_KEYS: Final = frozenset({"format", "name", "mode", "strategies", "roles", "generation", "development",
                              "robustness", "limits", "exploratory_paper", "seed", "note", "planner",
                              "recovery"})  # fmt: skip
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
    {"status", "events", "generated", "iterations", "outcome", "experiment"}
)
NO_CANDIDATE: Final = "NO_QUALIFIED_CANDIDATE"
TF_MINUTES: Final = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}
SESSION_MINUTES: Final = 23 * 60  # XAUUSD trades about 23 h per session


def _bad(message: str, field_: str = "campaign") -> cv.VersionError:
    return cv.VersionError(422, "invalid_campaign", message, field_)


def _pos(value: Any, cap: float, name: str, integral: bool = True) -> None:
    ok = isinstance(value, int if integral else int | float) and not isinstance(value, bool)
    if not ok or not 0 <= value <= cap:
        raise _bad(f"limits.{name}: 0..{cap}", "limits")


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
    if not isinstance(limits, dict) or set(limits) != set(LIMIT_KEYS):
        raise _bad(f"limits: exactly {', '.join(LIMIT_KEYS)}", "limits")
    for key in LIMIT_KEYS:
        _pos(limits[key], HARD_LIMITS[key], key, integral=key != "max_ai_usd")
    if limits["max_backtests"] < 1 or limits["max_duration_hours"] < 1:
        raise _bad("limits: at least one backtest and one hour", "limits")
    if content["mode"] == "generate" and limits["max_generated"] < 1:
        raise _bad("a 'generate' campaign needs max_generated >= 1", "limits")
    paper = content.get("exploratory_paper")
    if not isinstance(paper, dict) or set(paper) != {"auto_enroll", "max_strategies"} or not isinstance(
            paper["auto_enroll"], bool) or not isinstance(paper["max_strategies"], int) or not 0 <= paper["max_strategies"] <= 3:  # fmt: skip
        raise _bad("exploratory_paper: {auto_enroll, max_strategies 0..3}", "exploratory_paper")
    generation = content.get("generation")
    if content["mode"] == "generate" and (
        not isinstance(generation, dict) or not generation.get("brief")
    ):
        raise _bad("generation: {brief, seed_strategies} for a 'generate' campaign", "generation")
    if not isinstance(content.get("seed"), int) or not 0 <= content["seed"] < 2**31:
        raise _bad("seed: 0..2^31-1", "seed")
    if content.get("planner") not in (None, 1, PLANNER):
        raise _bad(f"planner: 1 or {PLANNER}", "planner")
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
    key = f"rc-{len(cv.documents(session, KIND)) + 1:04d}"
    return cv.view(cv.propose(session, actor, KIND, key, content, note="campaign created"))


def latest(session: Session, key: str) -> tuple[int, dict[str, Any]]:
    version = cv.latest_version(session, KIND, key)
    if version == 0:
        raise cv.VersionError(404, "unknown_campaign", f"no campaign {key}")
    return version, dict(cv.get_version(session, KIND, key, version).content)


def _write(
    session: Session, actor: str, key: str, content: dict[str, Any], note: str
) -> dict[str, Any]:
    return cv.view(cv.propose(session, actor, KIND, key, content, note=note[:200]))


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
        view = outcome_view(c.get("outcome"))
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
            "benchmark_p95": bench.get("p95"), "g2_pass": bench.get("g2_pass"),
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
            for p in mine:
                s = state[p.spec_sha256]
                row = rows.get(s["evidence"]) if s["evidence"] else None
                diag = _diag(session, row) if row is not None else None
                per.append({"role": p.role, "scenario": p.scenario, "job_state": s["state"], "error": s["error"],
                            **(_metrics(row, diag) if row is not None else {"evidence": None})})  # fmt: skip
            pending = [x for x in per if x["job_state"] in ("not_submitted", "queued", "leased")]
            failed = [x for x in per if x["job_state"] == "failed"]
            values = [v for x in per if x.get("gates") for v in x["gates"].values()]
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
                                                         for g, v in (x.get("gates") or {}).items() if v != "pass"}),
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
    outcome: Mapping[str, Any] | None, status: str | None = None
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


# ---------------------------------------------------------------------------- generation and improvement
class Generator(Protocol):
    """The existing AI factory behind a narrow interface: data in (firewall-checked context), data out (specs)."""

    def available(self) -> tuple[bool, str]: ...

    def generate(
        self, context: Mapping[str, Any], count: int
    ) -> tuple[list[dict[str, Any]], float]: ...

    def improve(self, context: Mapping[str, Any]) -> tuple[dict[str, Any] | None, float]: ...


class ReleasedFactoryGenerator:
    """Production adapter: paid generation runs only where the factory releases it (``PAID_GENERATION_FROM_UI`` and
    the paid gates). While that constant is False this adapter is unavailable and says why; it never calls a model."""

    def available(self) -> tuple[bool, str]:
        from maq_api.factory import research_lab

        if not research_lab.PAID_GENERATION_FROM_UI:
            return (
                False,
                "paid AI generation is not released (factory.research_lab.PAID_GENERATION_FROM_UI = False)",
            )
        return False, "the factory generator adapter for campaigns needs a reviewed release"

    def generate(
        self, context: Mapping[str, Any], count: int
    ) -> tuple[list[dict[str, Any]], float]:
        return [], 0.0

    def improve(self, context: Mapping[str, Any]) -> tuple[dict[str, Any] | None, float]:
        return None, 0.0


def learning_context(session: Session, content: Mapping[str, Any], evaluations: Mapping[str, Any],
                     version: str) -> dict[str, Any]:  # fmt: skip
    """What a generator may see: development-screen lessons and diagnostics summaries (D, generator-visible spans
    only), checked by the generator firewall. Robustness (reserved D) and anything else never enters."""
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
    context = {
        "strategy_version": version,
        "spec": executable_spec(_spec_of(session, version)),
        "development": items,
        # techi-dev-lesson/1: development-only diagnostics of eligible D evidence (POLICY), allowlisted fields
        "development_lessons": dev_lessons.project(development),
        "development_policy": dev_lessons.POLICY_SHA256,
        "eligibility": eligibility,
        # technical failures produced no evidence: never a lesson, never shown to a generator (counted only)
        "technical_failures_excluded": len(dev.get("technical") or []),
    }
    firewall.check(context, "generator")
    return context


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


def tick(session: Session, key: str, *, store: Store, generator: Generator | None = None,
         now: datetime | None = None) -> TickResult:  # fmt: skip
    """Advance one running campaign by one idempotent step. Safe to repeat and to resume after a restart."""
    now = now or _now()
    result = TickResult(key)
    _, content = latest(session, key)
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
    gen = generator or ReleasedFactoryGenerator()
    changed = False
    # 1. generation (mode generate) within the configured limits
    if content["mode"] == "generate" and not content.get("generated") and not over_time:
        ok, why = gen.available()
        if not ok:
            content["events"].append(
                {"at": _iso(now), "event": "generation_unavailable", "reason": why}
            )
            content["status"], changed = "completed", True
            content["outcome"] = {"result": NO_CANDIDATE, "candidates": [], "rejected": [], "incomplete": [],
                                  "reason": why}  # fmt: skip
            _write(session, actor, key, content, "campaign completed: generation unavailable")
            result.events.append("completed")
            return result
        else:
            specs, cost = gen.generate(
                {"brief": content["generation"]["brief"]}, int(limits["max_generated"])
            )
            for spec in specs[: int(limits["max_generated"])]:
                _register_generated(
                    session,
                    actor,
                    content,
                    spec,
                    parent=None,
                    hypothesis=None,
                    cost=cost / max(len(specs), 1),
                )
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
    pending = running or (unsent and not limit_hit)  # past a limit, unsent jobs are never sent
    if not pending and not over_time and limits["max_iterations"] > _iterations_used(content):
        ok, _ = gen.available()
        spent = _spent(content)
        if (
            ok
            and len(content.get("generated") or []) < int(limits["max_generated"])
            and spent < float(limits["max_ai_usd"])
        ):
            done = {i["source"] for i in content.get("iterations") or []}
            for version_id in sorted(evaluations):
                if version_id in done or evaluations[version_id]["stages"].get(
                    "development", {}
                ).get("status") not in ("pass", "fail"):
                    continue
                try:
                    context = learning_context(session, content, evaluations, version_id)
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
                            "result": "no eligible development lesson (techi-dev-learning-policy/1): not improved",
                        }
                    )
                    changed = True
                    continue
                proposal, cost = gen.improve(context)
                used = [x["lesson_id"] for x in context["development_lessons"]]
                iteration = {
                    "at": _iso(now),
                    "source": version_id,
                    "cost_usd": round(cost, 4),
                    "lessons": used,
                }
                if proposal and proposal.get("hypothesis") and proposal.get("spec"):
                    from maq_api.factory import registry

                    refs = sorted(
                        {x["provenance"]["evidence_id"] for x in context["development_lessons"]}
                    )
                    try:
                        with session.begin_nested():
                            hyp_key = _hypothesis(
                                session, actor, proposal["hypothesis"], version_id, refs
                            )
                            new = _register_generated(session, actor, content, proposal["spec"], parent=version_id,
                                                      hypothesis=hyp_key, cost=cost, lessons=used)  # fmt: skip
                    except (registry.RegistryError, cv.VersionError) as error:
                        new, hyp_key = None, None
                        iteration["result"] = f"proposal refused: {str(error)[:160]}"
                    if hyp_key is not None and new is None:
                        iteration["result"] = (
                            "the proposal is an existing version: nothing new to re-test"
                        )
                    elif hyp_key is not None:
                        iteration.update(hypothesis=hyp_key, version=new)
                else:
                    iteration["result"] = "no documented hypothesis: nothing generated"
                content.setdefault("iterations", []).append(iteration)
                changed = True
                break  # one improvement attempt per tick
            pending = any(
                True for g in content.get("generated") or [] if g["version"] not in evaluations
            )
    # 7. completion: ranking, learning summary, exploratory PAPER eligibility
    if not pending and (limit_hit or not _more_work(content, evaluations, gen)):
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
        if outcome["result"] == NO_CANDIDATE and outcome["evaluation"] != "complete":
            outcome["result"] = (
                INCONCLUSIVE  # never a financial conclusion from an incomplete evaluation
            )
        outcome["technical_failures"] = technical_failures(evaluations)
        outcome["problems"] = problems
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
        _write(session, actor, key, content, f"campaign step ({content['status']})")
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


def _more_work(content: Mapping[str, Any], evaluations: Mapping[str, Any], gen: Generator) -> bool:
    ok, _ = gen.available()
    if not ok:
        return False
    limits = content["limits"]
    done = {i["source"] for i in content.get("iterations") or []}
    eligible = [v for v, e in evaluations.items() if v not in done
                and e["stages"].get("development", {}).get("status") in ("pass", "fail")]  # fmt: skip
    spent = _spent(content)
    return bool(eligible) and _iterations_used(content) < int(limits["max_iterations"]) \
        and len(content.get("generated") or []) < int(limits["max_generated"]) and spent < float(limits["max_ai_usd"])  # fmt: skip


def _spent(content: Mapping[str, Any]) -> float:
    """AI spend recorded by the campaign: every generated version's cost and every iteration that produced none."""
    generated = sum(float(g.get("cost_usd") or 0) for g in content.get("generated") or [])
    empty = sum(
        float(i.get("cost_usd") or 0)
        for i in content.get("iterations") or []
        if not i.get("version")
    )
    return generated + empty


def _register_generated(session: Session, actor: str, content: dict[str, Any], spec: Mapping[str, Any], *,
                        parent: str | None, hypothesis: str | None, cost: float,
                        lessons: list[str] | None = None) -> str | None:  # fmt: skip
    """Register a generated / improved version (immutable: its id is the sha256 of its content). An improvement that
    equals an existing version is not new (None); an invalid proposal is refused by the registry grammar."""
    from maq_api.factory import registry

    row, created = registry.register_spec(
        session, dict(spec), f"campaign {content['name']}", actor if len(actor) == 32 else None
    )
    if parent is not None and not created:
        return None
    entry: dict[str, Any] = {"version": row.id, "parent": parent, "hypothesis": hypothesis,
                             "cost_usd": round(cost, 4)}  # fmt: skip
    if lessons:
        entry["lessons"] = (
            lessons  # the development lessons (techi-dev-lesson/1) the change was derived from
        )
    content.setdefault("generated", []).append(entry)
    return str(row.id)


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
        eligible = dev == "pass" and rob == "pass"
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
    return {"key": key, "version": version, **{k: content.get(k) for k in SPEC_KEYS | STATE_KEYS if k != "outcome"},
            "names": {v: {"strategy_id": n[0], "version": n[1]} for v, n in names.items()},
            "progress": {"planned": len(planned), "by_state": counts, "problems": problems},
            "evaluations": evaluate(session, content, planned, state), "outcome": content.get("outcome"),
            "outcome_view": outcome_view(content.get("outcome"), content["status"]),
            "recoverable": 0 if recovered_by or content["status"] not in ("completed", "stopped_limit")
            else len(_recoverable(planned, state)), "recovered_by": recovered_by}  # fmt: skip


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


def b3_preset(index: Mapping[str, Any]) -> dict[str, Any] | None:
    """The prepared first campaign (OD-42): resolved from the registered store index, never from typed hashes."""
    datasets = index.get("datasets") or {}
    dev = next(
        (sha for sha, d in datasets.items() if "xauusd-factory-is" in (d.get("spans") or [])), None
    )
    rob = next(
        (
            sha
            for sha, d in datasets.items()
            if d.get("partition") == "XAUUSD_M1_HISTDATA_D_2018-01_2021-11"
        ),
        None,
    )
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
