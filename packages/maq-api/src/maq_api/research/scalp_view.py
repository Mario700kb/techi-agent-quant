"""P1 (operator approval 2026-12-21): the read-only dashboard view of the preregistered scalping study
(``techi-scalp-study-view/1``, ``GET /research/scalp-study``). READ ONLY.

The study (``research.scalp_study``) is NOT a campaign: ``maq-api research-scalp submit`` queues ordinary ``backtest``
research jobs whose ``spec.strategy_version`` is one of ``scalp_study.VERSION_IDS``. This view derives everything from
records that already exist (never a new table, column or write):

* ``research_jobs`` of the study (selected WITHOUT the large ``result`` column): per stage (the job window names the
  stage, ``scalp_study.WINDOWS``) the planned count, the state counts and the progress; the variant x scenario table;
* ``research_evidence`` joined by ``job_spec_sha256``: evidence id, trades, net and the recorded financial verdict;
* the research worker's leases (actual parallel jobs) and the sandbox telemetry it publishes
  (``research.executions``: memory now / peak, CPU time), when a sample exists;
* the cost scenario of a job: the ``scenario.id`` of its cost file in the research input store (content-addressed:
  the file's sha256 is the job's ``cost_model``, so the mapping never changes once read).

Never: ``scalp_stats.evaluate``, a bootstrap, a Holm correction, a gate, an estimated financial value. The ETA is a
projection of the observed completion rate (``eta_projection``, ``None`` below ``ETA_MIN_FINISHED`` finished jobs),
never a commitment. Per-run records are not a decision: the frozen evaluation runs after all development jobs.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.db.models import ResearchEvidence, ResearchJob
from maq_api.research import executions, jobs, scalp_study

FORMAT: Final = "techi-scalp-study-view/1"
STAGES: Final = tuple(scalp_study.WINDOWS)  # development, robustness
#: the development plan: every grid document x every preregistered cost scenario (90)
DEVELOPMENT_PLANNED: Final = len(scalp_study.GRID) * len(scalp_study.SCENARIOS)
#: no projection below this many finished study jobs; the rate uses the latest ``ETA_WINDOW`` finished jobs
ETA_MIN_FINISHED: Final = 3
ETA_WINDOW: Final = 10
VARIANT_OF: Final[dict[str, str]] = {sha: vid for vid, sha in scalp_study.VERSION_IDS.items()}
#: what is decided when, by the stage that was submitted last (the evaluation itself is a host command)
DECISION: Final = {
    "development": {
        "status": "pending",
        "note": "frozen evaluation (Holm, bootstrap, gates) runs after all development jobs; per-run records are not a "
        "decision",
    },
    "robustness": {
        "status": "robustness_pending",
        "note": "the frozen development evaluation chose the robustness variants; the robustness evaluation is pending and "
        "nothing is promoted",
    },
}
NOTICE: Final = (
    "Incomplete research: per-run records, not a decision. Values are recorded results of finished jobs; nothing is "
    "estimated. The study is not a campaign and qualifies nothing."
)
_SHA_CHARS: Final = frozenset("0123456789abcdef")
#: cost file sha256 -> its scenario id (content-addressed: immutable once read)
_SCENARIO_BY_COST: dict[str, str] = {}


def _is_sha(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= _SHA_CHARS


def _aware(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _iso(value: Any) -> str | None:
    found = _aware(value)
    return found.isoformat() if found else None


def _parse(value: Any) -> datetime | None:
    try:
        return _aware(datetime.fromisoformat(str(value).replace("Z", "+00:00")))
    except ValueError:
        return None


_WINDOW_STAGE: Final = {
    (_parse(a), _parse(b)): stage for stage, (a, b) in scalp_study.WINDOWS.items()
}


def stage_of(spec: Mapping[str, Any]) -> str | None:
    """The study stage named by a job's window (``scalp_study.WINDOWS``), else None."""
    window = spec.get("window") or {}
    if not isinstance(window, Mapping):
        return None
    return _WINDOW_STAGE.get((_parse(window.get("start")), _parse(window.get("end"))))


def remember_scenario(cost_sha: str, scenario: Any) -> None:
    if _is_sha(cost_sha) and isinstance(scenario, str) and scenario:
        _SCENARIO_BY_COST[cost_sha] = scenario


def _store_from_env() -> Path | None:
    raw = os.environ.get("MAQ_RESEARCH_STORE_DIR")
    return Path(raw) if raw else None


def scenario_of(cost_sha: Any, store: Path | None = None) -> str | None:
    """The cost scenario id of a staged cost file (``scenario.id``), read once from the research input store
    (``store``, else ``MAQ_RESEARCH_STORE_DIR``); None when unknown."""
    if not _is_sha(cost_sha):
        return None
    if cost_sha in _SCENARIO_BY_COST:
        return _SCENARIO_BY_COST[cost_sha]
    root = store or _store_from_env()
    if root is None:
        return None
    try:
        doc = json.loads((root / "costs" / cost_sha).read_bytes()[: 1024 * 1024])
    except (OSError, ValueError):
        return None
    scenario = (doc.get("scenario") or {}).get("id") if isinstance(doc, dict) else None
    remember_scenario(cost_sha, scenario)
    return _SCENARIO_BY_COST.get(cost_sha)


def study_job(spec: Any) -> dict[str, Any] | None:
    """``{variant, hypothesis, stage, scenario}`` when a job spec belongs to the study, else None (no DB)."""
    if not isinstance(spec, Mapping):
        return None
    variant = VARIANT_OF.get(str(spec.get("strategy_version")))
    if variant is None:
        return None
    return {"variant": variant, "hypothesis": scalp_study.BY_ID[variant]["hypothesis"],
            "stage": stage_of(spec), "scenario": scenario_of(spec.get("cost_model"))}  # fmt: skip


def job_label(spec: Any) -> str | None:
    """A short title suffix for a study job: ``scalp study S2-m1-1.0 · base · development``."""
    found = study_job(spec)
    if found is None:
        return None
    cost = str((spec or {}).get("cost_model") or "")
    scenario = found["scenario"] or (f"cost {cost[:8]}" if cost else "cost ?")
    return " · ".join(
        str(p)
        for p in ("scalp study " + found["variant"], scenario, found["stage"] or "other window")
    )


def _eta(finished: list[datetime], remaining: int, now: datetime) -> dict[str, Any] | None:
    """remaining / the observed completion rate of the latest ``ETA_WINDOW`` finished jobs; a projection only."""
    if remaining <= 0 or len(finished) < ETA_MIN_FINISHED:
        return None
    window = sorted(finished)[-ETA_WINDOW:]
    span = (window[-1] - window[0]).total_seconds()
    if span <= 0:
        return None
    rate = (len(window) - 1) / span  # jobs per second
    seconds = remaining / rate
    return {"kind": "projection", "remaining": remaining, "finished_used": len(window),
            "rate_per_hour": round(rate * 3600, 2), "seconds_remaining": round(seconds),
            "projected_finish_at": (now + timedelta(seconds=seconds)).isoformat(),
            "basis": f"remaining jobs / completion rate of the latest {len(window)} finished study jobs; a projection, "
                     "not a commitment (the rate changes with the worker's parallel slots)"}  # fmt: skip


def _counts(rows: list[Any], now: datetime) -> dict[str, int]:
    out = {"queued": 0, "leased": 0, "succeeded": 0, "failed": 0, "stale": 0}
    for r in rows:
        out[r.state] = out.get(r.state, 0) + 1
        expires = _aware(r.lease_expires_at)
        if r.state == "leased" and expires is not None and expires <= now:
            out["stale"] += 1
    return out


def _stage_view(stage: str, rows: list[Any], now: datetime) -> dict[str, Any]:
    counts = _counts(rows, now)
    finished = counts["succeeded"] + counts["failed"]
    submitted = len(rows)
    done = {(r.spec.get("strategy_version"), r.spec.get("cost_model")) for r in rows if r.state == "succeeded"}
    # a re-staged cost file or dataset gives further job specs: the plan is then the submitted jobs, never above 100 %
    planned: int | None = (
        max(DEVELOPMENT_PLANNED, submitted) if stage == "development" else (submitted or None)
    )
    if submitted == 0:
        status = "not_submitted"
    elif counts["queued"] or counts["leased"]:
        status = "in_progress"
    elif counts["failed"] or (planned is not None and len(done) < min(planned, DEVELOPMENT_PLANNED)):
        status = "incomplete"  # the evaluation needs every variant x cost scenario to have succeeded
    else:
        status = "finished"
    return {"stage": stage, "window": scalp_study.window(stage), "status": status, "planned": planned,
            "planned_basis": "18 grid documents x 5 cost scenarios" if stage == "development"
            else "the submitted robustness jobs (B0 + the development candidates of the frozen evaluation)",
            "submitted": submitted, "counts": counts, "finished": finished,
            "running": counts["leased"] - counts["stale"],
            "progress_pct": round(100.0 * finished / planned, 1) if planned else None,
            "remaining": max(0, planned - finished) if planned is not None else 0}  # fmt: skip


def view(session: Session, *, describe_cost: Callable[[str], dict[str, Any] | None] | None = None,
         describe_dataset: Callable[[str], dict[str, Any] | None] | None = None,
         now: datetime | None = None) -> dict[str, Any]:  # fmt: skip
    """The study as recorded. ``describe_cost`` / ``describe_dataset``: sha256 -> the input store's labels (the
    ``GET /research/inputs`` helpers), or None when the store is not configured. Bounded: three selects plus two
    dashboard settings; the ``result`` column of ``research_jobs`` is never loaded."""
    now = now or datetime.now(UTC)
    rows = session.execute(
        select(ResearchJob.id, ResearchJob.spec, ResearchJob.spec_sha256, ResearchJob.state,
               ResearchJob.lease_owner, ResearchJob.lease_expires_at, ResearchJob.attempts, ResearchJob.error,
               ResearchJob.created_at, ResearchJob.finished_at)
        .where(ResearchJob.kind == "backtest",
               ResearchJob.spec["strategy_version"].as_string().in_(list(scalp_study.VERSION_IDS.values())))
        .order_by(ResearchJob.created_at, ResearchJob.id)
    ).all()  # fmt: skip
    evidence: dict[str, Any] = {}
    if rows:
        for found in session.execute(
            select(ResearchEvidence.evidence_id, ResearchEvidence.job_spec_sha256, ResearchEvidence.trades,
                   ResearchEvidence.net, ResearchEvidence.financial_verdict, ResearchEvidence.engineering_verdict,
                   ResearchEvidence.imported_at)
            .where(ResearchEvidence.job_spec_sha256.in_([r.spec_sha256 for r in rows]))
            .order_by(ResearchEvidence.imported_at, ResearchEvidence.evidence_id)
        ).all():  # fmt: skip
            evidence.setdefault(found.job_spec_sha256, found)  # the first import of a job
    all_running = int(session.scalar(select(func.count()).select_from(ResearchJob).where(
        ResearchJob.state == "leased", ResearchJob.lease_expires_at > now)) or 0)  # fmt: skip
    live = executions._setting(session, executions.LIVE_KEY) or None
    live = live if live and live.get("name") else None
    recent = list((executions._setting(session, executions.RECENT_KEY) or {}).get("runs") or [])

    costs: dict[str, dict[str, Any] | None] = {}
    datasets: dict[str, dict[str, Any] | None] = {}
    dataset_stages: dict[str, set[str]] = {}
    by_stage: dict[str, list[Any]] = {s: [] for s in STAGES}
    table: list[dict[str, Any]] = []
    resources: list[dict[str, Any]] = []
    finished_at: dict[str, list[datetime]] = {}
    for r in rows:
        spec = r.spec if isinstance(r.spec, Mapping) else {}
        variant = VARIANT_OF[str(spec.get("strategy_version"))]
        stage = stage_of(spec)
        cost, dataset = str(spec.get("cost_model") or ""), str(spec.get("dataset") or "")
        if cost not in costs:
            costs[cost] = describe_cost(cost) if describe_cost and _is_sha(cost) else None
            remember_scenario(cost, (costs[cost] or {}).get("scenario"))
        if dataset not in datasets:
            datasets[dataset] = (
                describe_dataset(dataset) if describe_dataset and _is_sha(dataset) else None
            )
        if stage is not None:
            by_stage[stage].append(r)
            dataset_stages.setdefault(dataset, set()).add(stage)
        expires = _aware(r.lease_expires_at)
        leased_at = (
            expires - jobs.LEASE if expires is not None else None
        )  # derived (default TTL, no renewal)
        done = _aware(r.finished_at)
        if r.state in ("succeeded", "failed") and done is not None:
            finished_at.setdefault(stage or "", []).append(done)
        running = r.state == "leased" and expires is not None and expires > now
        state = executions.job_state(r.state, r.lease_expires_at, now)
        ev = evidence.get(r.spec_sha256)
        telemetry = executions._telemetry_by_prefix(r.id, live, recent, now)
        if running and telemetry is not None:
            resources.append({"job_id": r.id, "variant": variant, "scenario": scenario_of(cost),
                              **{k: telemetry.get(k) for k in ("memory_current_bytes", "memory_peak_bytes",
                                                               "memory_limit_bytes", "cpu_usec", "cpus",
                                                               "sampled_at")},
                              "live": bool(telemetry.get("live")), "stale": bool(telemetry.get("stale"))})  # fmt: skip
        table.append({
            "job_id": r.id, "variant": variant, "hypothesis": scalp_study.BY_ID[variant]["hypothesis"],
            "strategy_version": spec.get("strategy_version"), "scenario": scenario_of(cost), "cost_model": cost,
            "stage": stage, "state": state, "backend_state": r.state, "attempts": r.attempts,
            "worker": r.lease_owner if r.state == "leased" else None,
            "error": r.error if r.state == "failed" else None,
            "created_at": _iso(r.created_at), "started_at": _iso(leased_at) if r.state != "queued" else None,
            "finished_at": _iso(done),
            "run_seconds": round(((done or now) - leased_at).total_seconds(), 1)
            if leased_at is not None and r.state != "queued" and (done is not None or running) else None,
            "peak_memory_bytes": (telemetry or {}).get("memory_peak_bytes"),
            "evidence_id": ev.evidence_id if ev else None, "trades": ev.trades if ev else None,
            "net": ev.net if ev else None, "financial_verdict": ev.financial_verdict if ev else None,
            "engineering_verdict": ev.engineering_verdict if ev else None,
        })  # fmt: skip

    stages = [_stage_view(s, by_stage[s], now) for s in STAGES]
    totals = _counts(list(rows), now)
    study_running = totals["leased"] - totals["stale"]
    development = stages[0]
    current = next((s for s in reversed(stages) if s["submitted"]), development)
    if not rows:
        status = "not_submitted"
    elif study_running:
        status = "running"
    elif totals["queued"]:
        status = "queued"
    elif totals["stale"]:
        status = "stale"
    elif all(s["status"] in ("finished", "not_submitted") for s in stages):
        status = "finished"
    else:
        status = "incomplete"
    # a projection of the current stage only, and only while it is being worked on (a pause is not a rate)
    remaining = current["counts"]["queued"] + current["counts"]["leased"] if status in ("running", "queued") else 0
    profiles = sorted({(c.get("profile"), c.get("profile_version")) for c in costs.values() if c and c.get("profile")},
                      key=str)  # fmt: skip
    return {
        "format": FORMAT,
        "at": now.isoformat(),
        "study": {
            "format": scalp_study.STUDY_FORMAT,
            "prereg_path": scalp_study.PREREG_PATH,
            "prereg_sha256": scalp_study.PREREG_SHA256,
            "instrument": scalp_study.INSTRUMENT,
            "timeframe": scalp_study.TIMEFRAME,
            "is_campaign": False,
            "variants": [
                {
                    "id": d["id"],
                    "hypothesis": d["hypothesis"],
                    "strategy_version": scalp_study.VERSION_IDS[d["id"]],
                }
                for d in scalp_study.GRID
            ],
            "scenarios": list(scalp_study.SCENARIOS.values()),
            "blocked": dict(scalp_study.BLOCKED),
        },
        "status": status,
        "current_stage": current["stage"],
        "progress_pct": current["progress_pct"],
        "stages": stages,
        "totals": {**totals, "submitted": len(rows)},
        "parallel": {
            "study_running": study_running,
            "all_running": all_running,
            "stale_leases": totals["stale"],
        },
        "eta_projection": _eta(finished_at.get(current["stage"], []), remaining, now),
        "datasets": [
            {"sha256": sha, "stages": sorted(dataset_stages.get(sha, ())), "detail": d}
            for sha, d in datasets.items()
        ],
        "cost_models": [
            {"sha256": sha, "scenario": scenario_of(sha), "detail": d} for sha, d in costs.items()
        ],
        "cost_profiles": [{"profile": p, "version": v} for p, v in profiles],
        "rows": table,
        "resources": resources or None,
        "resources_note": "the research worker publishes one live sandbox sample at a time; other running jobs show "
        "no sample",
        "decision": dict(DECISION[current["stage"]]),
        "notice": NOTICE,
    }
