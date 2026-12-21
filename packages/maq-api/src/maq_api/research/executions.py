"""v03.22.0 (U1): the unified execution monitor, ``techi-execution-monitor/1``. READ ONLY.

One operator-facing view of everything that executes, derived from the records that already exist (never a new
orchestrator, queue or column):

* ``research_jobs`` (backtest / screen / EA build; robustness and recovery roles from ``campaign_jobs``),
* research campaigns (AI, local and hybrid generation), factor studies, G4-C confirmatory claims,
* AI PAPER analysis requests and the scheduler, the research worker (lease report, last seen),
* the sandbox telemetry the host launcher samples from the container's cgroup (memory now / peak, CPU time) and the
  research worker publishes (``LIVE_KEY`` while a sandbox runs, ``RECENT_KEY`` = the last finished sandboxes).

Every backend state maps to ONE presentation state (``STATES``). The technical outcome (did the execution run to the
end?) and the financial / statistical verdict (what did it find?) are separate fields and never merged: a technically
completed job may carry a financial FAIL; a technical failure is never a rejected hypothesis. Nothing is estimated:
progress only when work units are recorded, otherwise ``None`` ("Not available"). A running confirmatory look exposes
its phase and resources only, never an intermediate result.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

FORMAT: Final = "techi-execution-monitor/1"
LIVE_KEY: Final = "research_execution_live"
RECENT_KEY: Final = "research_execution_recent"
RECENT_MAX: Final = 20
STATES: Final = ("draft", "awaiting_approval", "queued", "preparing", "running", "waiting", "finalizing",
                 "completed", "failed", "interrupted", "cancelled", "inconclusive", "stale")  # fmt: skip
ACTIVE: Final = frozenset({"queued", "preparing", "running", "waiting", "finalizing"})
#: a sandbox sample older than this is stale (the launcher samples every 10 s, the worker publishes every 15 s)
LIVE_STALE_AFTER: Final = timedelta(seconds=90)
RECENT_JOBS: Final = 15


def _aware(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _iso(value: Any) -> str | None:
    found = _aware(value)
    return found.isoformat() if found else None


def _elapsed(start: Any, end: Any, now: datetime) -> float | None:
    a, b = _aware(start), _aware(end) or now
    return round((b - a).total_seconds(), 1) if a else None


def item(**fields: Any) -> dict[str, Any]:
    """One execution, every field present (missing = None = "Not available")."""
    base: dict[str, Any] = dict.fromkeys(("id", "type", "ref", "title", "state", "backend_state", "phase", "started_at", "finished_at", "elapsed_s", "heartbeat_at", "worker", "progress", "telemetry", "queue_position", "wait_reason", "last_event", "technical_outcome", "financial_verdict", "verdict_basis", "link", "irreversible"))  # fmt: skip
    base.update(fields)
    assert base["state"] in STATES, base["state"]
    return base


# ---------------------------------------------------------------------------- telemetry (worker writes, API reads)
def _setting(session: Session, key: str) -> dict[str, Any] | None:
    from maq_api.db.models import DashboardSetting

    row = session.get(DashboardSetting, key)
    return dict(row.value) if row is not None and isinstance(row.value, dict) else None


def _put(session: Session, key: str, value: dict[str, Any]) -> None:
    from maq_api.db.models import DashboardSetting

    row = session.get(DashboardSetting, key)
    if row is None:
        session.add(DashboardSetting(key=key, value=value))
    else:
        row.value = value


TELEMETRY_KEYS: Final = ("name", "kind", "started", "sampled_at", "memory_current_bytes", "memory_peak_bytes",
                         "cpu_usec", "memory_limit_bytes", "cpus", "wall_seconds", "container")  # fmt: skip


def publish_live(session: Session, sample: Mapping[str, Any]) -> None:
    """Research worker: the launcher's latest cgroup sample of the running sandbox (closed key set)."""
    _put(
        session,
        LIVE_KEY,
        {k: sample.get(k) for k in TELEMETRY_KEYS}
        | {"published_at": datetime.now(UTC).isoformat()},
    )


def record_finished(session: Session, entry: Mapping[str, Any]) -> None:
    """Research worker: one finished sandbox into the bounded ring; the live sample is cleared."""
    ring = (_setting(session, RECENT_KEY) or {}).get("runs") or []
    keep = {
        k: entry.get(k)
        for k in (*TELEMETRY_KEYS, "finished", "returncode", "refused", "duration_s", "ref")
    }
    _put(
        session,
        RECENT_KEY,
        {"runs": ([keep] + [r for r in ring if r.get("name") != keep["name"]])[:RECENT_MAX]},
    )
    live = _setting(session, LIVE_KEY)
    if live and live.get("name") == entry.get("name"):
        _put(session, LIVE_KEY, {})


def _telemetry_for(name: str | None, live: Mapping[str, Any] | None, recent: list[dict[str, Any]],
                   now: datetime) -> dict[str, Any] | None:  # fmt: skip
    if not name:
        return None
    if live and live.get("name") == name:
        sampled = _aware(live.get("sampled_at"))
        return {**{k: live.get(k) for k in TELEMETRY_KEYS}, "live": True,
                "stale": sampled is None or now - sampled > LIVE_STALE_AFTER}  # fmt: skip
    found = next((r for r in recent if r.get("name") == name), None)
    return {**found, "live": False, "stale": False} if found else None


def _telemetry_by_prefix(prefix: str, live: Mapping[str, Any] | None, recent: list[dict[str, Any]],
                         now: datetime) -> dict[str, Any] | None:  # fmt: skip
    """Backtest / screen sandboxes are named ``techi-research-<first 12 of the job id>-<nonce>``."""
    want = f"techi-research-{prefix[:12]}-"
    if live and str(live.get("name") or "").startswith(want):
        return _telemetry_for(str(live["name"]), live, recent, now)
    found = next((r for r in recent if str(r.get("name") or "").startswith(want)), None)
    return _telemetry_for(str(found["name"]), None, recent, now) if found else None


# ---------------------------------------------------------------------------- state mapping (pure)
def job_state(state: str, lease_expires_at: Any, now: datetime) -> str:
    if state == "queued":
        return "queued"
    if state == "leased":
        expires = _aware(lease_expires_at)
        return "stale" if expires is not None and expires <= now else "running"
    return {"succeeded": "completed", "failed": "failed"}.get(state, "stale")


def campaign_state(
    status: str, outcome: str | None, evaluation: str | None
) -> tuple[str, str | None, str | None]:
    """(presentation state, technical outcome, financial verdict)."""
    if status == "draft":
        return "draft", None, None
    if status == "running":
        return "running", None, None
    if status == "paused":
        return "waiting", None, None
    if status == "cancelled":
        return "cancelled", "cancelled", None
    verdict = {"NO_QUALIFIED_CANDIDATE": "no_qualified_candidate", "CANDIDATES": "development_candidates",
               "INCONCLUSIVE": "inconclusive"}.get(str(outcome))  # fmt: skip
    if outcome == "INCONCLUSIVE" or (evaluation not in (None, "complete")):
        return "inconclusive", "incomplete", verdict or "inconclusive"
    return "completed", "completed", verdict


def claim_state(content: Mapping[str, Any]) -> tuple[str, str | None, str | None, str | None]:
    """(state, phase, technical outcome, financial verdict) of a G4-C claim; never an intermediate result."""
    status = content.get("status")
    phase = (content.get("execution") or {}).get("phase")
    verdict = content.get("verdict")
    if status == "draft":
        return "draft", None, None, None
    if status in ("registered", "approved"):
        return "awaiting_approval", status, None, None
    if status == "looking":
        return (
            {"authorized": "preparing", "launched": "running"}.get(str(phase), "running"),
            phase,
            None,
            None,
        )
    if status == "evaluated":
        return (
            "completed",
            "recorded",
            "completed",
            str(verdict or (content.get("result") or {}).get("decision")),
        )
    if status == "failed":
        if verdict == "inconclusive":
            return "inconclusive", "recorded", "completed", "inconclusive"
        failure = str(content.get("failure") or "")
        return (
            ("interrupted" if failure.startswith("interrupted") else "failed"),
            "recorded",
            "failed",
            None,
        )
    if status == "cancelled":
        return "cancelled", None, "cancelled", None
    return "stale", phase, None, None


def analysis_state(state: str, expires: Any, now: datetime) -> str:
    if state == "awaiting_confirmation":
        until = _aware(expires)
        return "stale" if until is not None and until <= now else "awaiting_approval"
    return {"queued": "queued", "running": "running", "completed": "completed", "failed": "failed",
            "interrupted": "interrupted", "discarded": "cancelled", "cancelled": "cancelled"}.get(state, "stale")  # fmt: skip


def wait_reason(running: int) -> str:
    """Why a queued job waits, with the real number of active leases (the worker may run several sandboxes)."""
    if running <= 0:
        return "waiting for the research worker (no sandbox running; slot and memory admission)"
    if running == 1:
        return "waiting for the research worker (1 sandbox running; slot and memory admission)"
    return f"waiting for the research worker ({running} sandboxes running in parallel; slot and memory admission)"


# ---------------------------------------------------------------------------- the monitor
def _research_jobs(
    session: Session, now: datetime, live: Any, recent: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    from maq_api.db.models import CampaignJob, ResearchJob

    active = session.scalars(select(ResearchJob).where(ResearchJob.state.in_(("queued", "leased")))
                             .order_by(ResearchJob.created_at)).all()  # fmt: skip
    done = session.scalars(select(ResearchJob).where(ResearchJob.state.in_(("succeeded", "failed")))
                           .order_by(ResearchJob.finished_at.desc().nulls_last()).limit(RECENT_JOBS)).all()  # fmt: skip
    rows = [*active, *done]
    roles: dict[str, tuple[str, str]] = {}
    if rows:
        for link in session.scalars(
            select(CampaignJob).where(CampaignJob.job_id.in_([r.id for r in rows]))
        ):
            roles.setdefault(link.job_id, (link.role, link.campaign_key))
    from maq_api.research import scalp_view

    queued = [r.id for r in active if r.state == "queued"]
    wait = wait_reason(sum(1 for r in active if job_state(r.state, r.lease_expires_at, now) == "running"))
    out = []
    for r in rows:
        role, campaign = roles.get(r.id, (None, None))
        purpose = (r.spec or {}).get("purpose")
        study = scalp_view.job_label(r.spec)  # P1: the preregistered scalping study (variant, scenario, stage)
        kind = "robustness_job" if role == "robustness" else f"{r.kind}_job"
        state = job_state(r.state, r.lease_expires_at, now)
        expires = _aware(r.lease_expires_at)
        started = (expires - timedelta(minutes=30)) if r.state == "leased" and expires else None
        out.append(item(
            id=f"job:{r.id}", type=kind, ref=r.id, title=f"{r.kind} {r.id[:12]}" + (f" · {campaign}" if campaign else "")
            + (f" · {purpose}" if purpose else "") + (f" · {study}" if study else ""), state=state, backend_state=r.state, phase=role,
            started_at=_iso(started), finished_at=_iso(r.finished_at),
            elapsed_s=_elapsed(started, r.finished_at, now) if started else None, worker=r.lease_owner,
            telemetry=_telemetry_by_prefix(r.id, live, recent, now),
            queue_position=(queued.index(r.id) + 1) if r.id in queued else None,
            wait_reason=wait if state == "queued" else None,
            last_event=(r.error or None) if r.state == "failed" else None,
            technical_outcome={"succeeded": "completed", "failed": "failed"}.get(r.state),
            link=f"/advanced?tab=jobs&job={r.id}"))  # fmt: skip
    return out


def _campaigns(session: Session) -> list[dict[str, Any]]:
    from maq_api.research import campaigns

    out = []
    for c in campaigns.listing(session):
        state, tech, verdict = campaign_state(c["status"], c.get("outcome"), c.get("evaluation"))
        mode = c.get("research_mode") or c.get("mode")
        out.append(item(id=f"campaign:{c['key']}", type=f"campaign_{mode}" if mode else "campaign", ref=c["key"],
                        title=f"{c['key']} · {c['name']}", state=state, backend_state=c["status"],
                        phase=c.get("qualification_stage"), started_at=_iso(c.get("created_at")),
                        technical_outcome=tech, financial_verdict=verdict,
                        verdict_basis="campaign outcome (development screen; never a qualification)" if verdict else None,
                        link=f"/research?campaign={c['key']}"))  # fmt: skip
    return out


def _factor_studies(session: Session) -> list[dict[str, Any]]:
    from maq_api.research import factor_studies as fs

    out = []
    for s in fs.studies(session):
        status = s.get("status")
        state = {
            "draft": "draft",
            "running": "running",
            "finished": "completed",
            "cancelled": "cancelled",
        }.get(str(status), "stale")
        classes = ((s.get("results") or {}).get("classification") or {}).get("factors") or {}
        counts: dict[str, int] = {}
        for f in classes.values():
            counts[str(f.get("class"))] = counts.get(str(f.get("class")), 0) + 1
        jobs = s.get("jobs") or []
        out.append(item(id=f"factor_study:{s.get('key')}", type="factor_study", ref=s.get("key"),
                        title=f"{s.get('key')} · {s.get('name')}", state=state, backend_state=status,
                        started_at=_iso(s.get("started_at")), finished_at=_iso((s.get("results") or {}).get("recorded_at")),
                        progress={"done": None, "total": len(jobs)} if jobs and status == "running" else None,
                        technical_outcome="completed" if status == "finished" else None,
                        financial_verdict=", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or None,
                        verdict_basis="exploratory classification (never a strategy or a gate)" if counts else None,
                        link="/advanced?tab=factor-studies&section=exploratory"))  # fmt: skip
    return out


def _claims(
    session: Session, now: datetime, live: Any, recent: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    from maq_api.research import confirmatory as g4c

    out = []
    for c in g4c.claims(session):
        state, phase, tech, verdict = claim_state(c)
        ex = c.get("execution") or {}
        launcher = ex.get("launcher") or {}
        name = ex.get("launch_name")
        tel = _telemetry_for(name, live, recent, now) or (
            launcher.get("telemetry") if launcher else None
        )
        start = ex.get("launched_at") or ex.get("authorized_at")
        end = launcher.get("finished") or (
            c.get("finished_at") if c.get("status") in ("evaluated", "failed") else None
        )
        out.append(item(id=f"claim:{c['key']}", type="confirmatory", ref=c["key"], title=f"{c['key']} · {c.get('family')}",
                        state=state, backend_state=c.get("status"), phase=phase, started_at=_iso(start),
                        finished_at=_iso(end), elapsed_s=_elapsed(start, end, now) if start else None,
                        heartbeat_at=(tel or {}).get("sampled_at"), worker=ex.get("worker"), telemetry=tel,
                        last_event=c.get("failure"), technical_outcome=tech, financial_verdict=verdict,
                        verdict_basis="G4-C binding decision (DSR, HAC, direction, T)" if verdict in ("pass", "fail") else
                        ("frozen inconclusive rule" if verdict == "inconclusive" else None),
                        link=f"/advanced?tab=factor-studies&section=history&claim={c['key']}", irreversible=True))  # fmt: skip
    return out


def _analysis(session: Session, now: datetime) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from maq_api.db.models import AnalysisRequest
    from maq_api.services import analysis_schedule as sched

    active = session.scalars(select(AnalysisRequest).where(AnalysisRequest.state.in_(
        ("queued", "running", "awaiting_confirmation"))).order_by(AnalysisRequest.created_at)).all()  # fmt: skip
    done = session.scalars(select(AnalysisRequest).where(AnalysisRequest.state.notin_(
        ("queued", "running", "awaiting_confirmation"))).order_by(AnalysisRequest.created_at.desc()).limit(5)).all()  # fmt: skip
    out = []
    for r in [*active, *done]:
        state = analysis_state(r.state, r.confirmation_expires_at, now)
        agents = ((r.progress or {}).get("agents") or {}) if isinstance(r.progress, dict) else {}
        finished = sum(
            1 for v in agents.values() if v in ("done", "ok", "failed", "error", "timeout")
        )
        out.append(item(id=f"analysis:{r.id}", type="ai_paper_analysis", ref=r.id,
                        title=f"{r.instrument} {r.timeframe} · {r.mode}" + (" · scheduled" if str(r.idempotency_key or "").startswith("sched") else ""),
                        state=state, backend_state=r.state, started_at=_iso(r.started_at or r.created_at),
                        finished_at=_iso(r.finished_at), elapsed_s=_elapsed(r.started_at, r.finished_at, now) if r.started_at else None,
                        progress={"done": finished, "total": len(agents)} if agents and state == "running" else None,
                        last_event=r.error, technical_outcome={"completed": "completed", "failed": "failed",
                                                               "interrupted": "interrupted"}.get(r.state),
                        link=f"/runs/{r.run_id}" if r.run_id else "/scheduler"))  # fmt: skip
    config = sched.load(session)
    schedule = {"enabled": bool(config.get("enabled")), "interval_minutes": config.get("interval_minutes"),
                "max_runs_per_day": config.get("max_runs_per_day"), "runs_today": sched.runs_today(session, now),
                "instruments": config.get("instruments")}  # fmt: skip
    return out, schedule


def monitor(session: Session, *, now: datetime | None = None) -> dict[str, Any]:
    """The whole view; bounded queries (active rows, the latest few finished ones, one row per document)."""
    from maq_api.research import confirmatory_exec as cx
    from maq_api.research import worker_status

    now = now or datetime.now(UTC)
    live = _setting(session, LIVE_KEY) or None
    live = live if live and live.get("name") else None
    recent = list((_setting(session, RECENT_KEY) or {}).get("runs") or [])
    items = [*_claims(session, now, live, recent), *_research_jobs(session, now, live, recent),
             *_factor_studies(session), *_campaigns(session)]  # fmt: skip
    analysis, schedule = _analysis(session, now)
    items += analysis
    register = cx.register_state(session) or {}
    seen = max((t for t in (_aware(register.get("reported_at")), _aware((live or {}).get("published_at"))) if t),
               default=None)  # fmt: skip
    leases = worker_status.lease_report(session, now=now)
    worker = {"last_seen": _iso(seen), "stale": seen is None or now - seen > timedelta(minutes=5),
              "leases": leases, "sandbox": _telemetry_for((live or {}).get("name"), live, recent, now)}  # fmt: skip
    counts = {s: sum(1 for i in items if i["state"] == s) for s in STATES}
    return {"format": FORMAT, "at": now.isoformat(), "states": list(STATES), "counts": counts,
            "active": sum(counts[s] for s in ACTIVE), "items": items, "worker": worker, "ai_schedule": schedule,
            "recent_sandboxes": recent,
            "notice": "Technical outcome (did it run to the end?) and verdict (what did it find?) are separate. "
                      "Values the system does not record show as not available; nothing is estimated. A running "
                      "confirmatory look shows its phase and resources only, never an intermediate result."}  # fmt: skip


def active_summary(session: Session, *, now: datetime | None = None) -> dict[str, Any]:
    """The compact header indicator: only what is active (cheap: no campaign or study scan)."""
    # importing them registers their document kinds: a fresh process may not have done it yet
    from maq_api.db.models import AnalysisRequest, ResearchJob
    from maq_api.research import campaigns, factor_studies
    from maq_api.research import confirmatory as g4c

    now = now or datetime.now(UTC)
    jobs = dict(session.execute(select(ResearchJob.state, func.count()).where(
        ResearchJob.state.in_(("queued", "leased"))).group_by(ResearchJob.state)).all())  # fmt: skip
    analysis = int(session.scalar(select(func.count()).select_from(AnalysisRequest)
                                  .where(AnalysisRequest.state.in_(("queued", "running")))) or 0)  # fmt: skip
    looks = [c["key"] for c in g4c.claims(session) if c.get("status") == "looking"]
    from maq_api.services import config_versions as cv

    running_campaigns = sum(
        1
        for r in cv.latest_rows(session, campaigns.KIND)
        if r.content.get("status") == "running"
    )
    running_studies = sum(
        1
        for r in cv.latest_rows(session, factor_studies.KIND)
        if r.content.get("status") == "running"
    )
    total = (
        int(jobs.get("queued", 0))
        + int(jobs.get("leased", 0))
        + analysis
        + len(looks)
        + running_campaigns
        + running_studies
    )
    return {"format": FORMAT, "at": now.isoformat(), "active": total, "jobs_queued": int(jobs.get("queued", 0)),
            "jobs_running": int(jobs.get("leased", 0)), "analysis": analysis, "confirmatory_looks": looks,
            "campaigns_running": running_campaigns, "studies_running": running_studies}  # fmt: skip
