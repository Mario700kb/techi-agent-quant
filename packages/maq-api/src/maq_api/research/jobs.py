"""IRE-2: the research job specification and the ``research_jobs`` queue (A3 Integrated Research Engine).

A job is DATA, never a command: a closed, typed specification per job kind (``backtest``, ``ea_build``, ``screen``). There is
no free-form field anywhere (no command, shell, args, script or path the worker would run); unknown kinds and
unknown fields are refused. Every reference is a content hash (sha256) of something already registered.

Hold-out refusal: no job may touch market data on or after ``PROTECTED_FROM`` (2026-08-10T00:00Z, OD-06 A). A
window that ends after it is refused, whatever else the job says; there is no token or override while OD-07 is
open (the protected hold-out is read only by the sealed one-time evaluator, never by a research job).

The queue: ``submit`` validates and stores a job once per specification hash (idempotent); ``lease`` hands the
oldest queued job (or one whose lease expired) to one worker with an atomic conditional update; only the leasing
worker can ``complete`` or ``fail`` it, and only while its lease holds. Full backtests keep priority: a ``screen`` job
is leased only when no other job of the requested kinds is leasable (SF2-04). Jobs are never deleted. Nothing here runs a
job: the research-engine container (IRE-1) leases and executes them on the internal network only.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Final, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)
from sqlalchemy import case, or_, select, update
from sqlalchemy.orm import Session

from maq_api.db.models import ResearchJob

PROTECTED_FROM: Final = datetime(
    2026, 8, 10, tzinfo=UTC
)  # OD-06 A: the reader cut-off for research
SHA256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
NAME = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")]
FORMAT: Final = "techi-research-job/1"
LEASE: Final = timedelta(minutes=30)
STATES: Final = ("queued", "leased", "succeeded", "failed")
_WORKER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
#: WA-1 design R (AQ #29, operator approval 2026-12-08, a general rule for future evaluations): signals and indicators
#: on complete aggregated buckets only, gap minutes measured on the SOURCE M5 timeline, exits of an open position
#: evaluated on the M5 bars of a partial bucket and a conservative bound across missing source minutes
#: (``techi-aggregate/2``). A backtest job without ``gap_policy`` keeps the legacy ``techi-aggregate/1`` semantics.
GAP_POLICY_CURRENT: Final = "source_minutes/1"
GAP_POLICIES: Final = (GAP_POLICY_CURRENT,)


class JobError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


class Window(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    start: datetime
    end: datetime

    @field_validator("start", "end")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("timestamps must carry a time zone (UTC)")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _ordered_and_before_the_holdout(self) -> Window:
        if self.end <= self.start:
            raise ValueError("window end must be after its start")
        if self.end > PROTECTED_FROM:
            raise ValueError(
                f"holdout_refused: the window ends after {PROTECTED_FROM.isoformat()} (OD-06 A)"
            )
        return self


class _Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    format: Literal["techi-research-job/1"]


class BacktestJob(_Spec):
    """One deterministic engine run of a registered strategy version on a registered dataset (seen data only)."""

    kind: Literal["backtest"]
    strategy_version: SHA256
    dataset: SHA256
    cost_model: SHA256
    window: Window
    seed: int = Field(ge=0, le=2**31 - 1)
    #: a later attempt of the SAME evaluation (strategy, dataset, costs, window and seed unchanged) after an earlier
    #: attempt ended with a technical failure and produced no evidence (campaign recovery). Absent = the first attempt:
    #: existing specifications and their hashes are unchanged (None is never serialized). The engine ignores it.
    attempt: int | None = Field(default=None, ge=2, le=20)
    #: the gap policy of this evaluation (WA-1 design R): ``"source_minutes/1"`` selects ``techi-aggregate/2`` and the
    #: source-timeline gap semantics; absent = the legacy ``techi-aggregate/1`` semantics. None is never serialized, so
    #: every existing specification and its hash are unchanged.
    gap_policy: Literal["source_minutes/1"] | None = None
    #: Market Intelligence: the sha256 of the immutable ``techi-feature-file/1`` the sandbox aligns the external
    #: (cross-asset) features from; staged as ``features.json`` beside the dataset and refused unless it hashes to this.
    #: None is never serialized: every existing specification and its hash are unchanged.
    features: SHA256 | None = None


class EaBuildJob(_Spec):
    """Compile of record: a registered EA source tree with the pinned MetaEditor build; no market data at all."""

    kind: Literal["ea_build"]
    source_tree: SHA256
    entry: NAME  # the .mq5 file name inside the registered tree (a name, never a path)
    metaeditor_build: Literal[6328]


#: SF2-04: a screening batch (``techi-screen-batch/1``) is at most this many specs; its time budget stays below the
#: sandbox wall limit (900 s)
SCREEN_MAX_SPECS: Final = 300
SCREEN_MAX_SECONDS: Final = 840


class ScreenCosts(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    base: SHA256
    combined_stress: SHA256


class ScreenLimits(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    max_specs: int = Field(ge=1, le=SCREEN_MAX_SPECS)
    max_seconds: int = Field(ge=1, le=SCREEN_MAX_SECONDS)


class ScreenFitness(BaseModel):
    """Strategy Factory 2.1 (``techi-sf21-edge/1``): the progressive benchmark-relative screening of a screening job.
    Absent = the Strategy Factory 2.0 screening, byte for byte (every existing job hash is unchanged). Level 1 = the
    engine metrics and the trade floor ``min_trades`` (both scenarios); level 2 = ``l2_seeds`` random strategies of the
    screening seed bank ``bank`` for the candidates that pass level 1; level 3 = ``l3_seeds`` of the separate
    confirmation bank for the candidates whose worst-scenario level-2 ``edge_z`` reaches ``l3_threshold`` (and for every
    candidate of a ``selection`` job). Never a gate: G2 keeps its 200 official seeds."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    engine: Literal["techi-sf21-edge/1"]
    bank: int = Field(ge=0, le=2**31 - 1)
    min_trades: int = Field(ge=1, le=1000)
    l2_seeds: int = Field(ge=16, le=200)
    l3_seeds: int = Field(ge=0, le=400)
    l3_threshold: float = Field(ge=-8.0, le=8.0)
    quarter_min_trades: int = Field(ge=1, le=200)


class ScreenJob(_Spec):
    """SF2-04: a bounded batch of exploratory engine runs (base + combined_stress) of the specs in one
    ``techi-screen-batch/1`` file on one registered dataset. Screening is NEVER qualification evidence: its result
    stays on the job (never a ``research_evidence`` row, never a gate verdict). ``window`` is a ``Window``, so the
    hold-out boundary is enforced exactly as for a backtest."""

    kind: Literal["screen"]
    batch: SHA256
    dataset: SHA256
    costs: ScreenCosts
    window: Window
    #: AD-05 / AD-06: ``factor_study`` = FS-1 market factor discovery (batch ``techi-factor-batch/1``, D data only)
    purpose: Literal["search", "selection", "factor_study"]
    seed: int = Field(ge=0, le=2**31 - 1)
    limits: ScreenLimits
    #: as ``BacktestJob.attempt``: a later attempt of the SAME screening after a technical failure. None is never
    #: serialized (absent = the first attempt); the engine ignores it.
    attempt: int | None = Field(default=None, ge=2, le=20)
    #: as ``BacktestJob.gap_policy`` (absent = the legacy techi-aggregate/1 semantics; None is never serialized), so a
    #: screening can use the same semantics as the full evaluation of its finalists
    gap_policy: Literal["source_minutes/1"] | None = None
    #: Market Intelligence: the sha256 of the immutable ``techi-feature-file/1`` the sandbox aligns the external
    #: (cross-asset) features from; staged as ``features.json`` beside the dataset and refused unless it hashes to this.
    #: None is never serialized: every existing specification and its hash are unchanged.
    features: SHA256 | None = None
    #: Strategy Factory 2.1 (absent = 2.0 screening; None is never serialized)
    fitness: ScreenFitness | None = None


AnyJob = BacktestJob | EaBuildJob | ScreenJob
JobSpec = Annotated[AnyJob, Field(discriminator="kind")]
_ADAPTER: TypeAdapter[AnyJob] = TypeAdapter(JobSpec)


def parse_spec(raw: Any) -> AnyJob:
    """A validated specification, or ``JobError`` with a stable code."""
    if not isinstance(raw, dict):
        raise JobError("invalid_spec", "a job specification is a JSON object")
    try:
        return _ADAPTER.validate_python(raw)
    except ValidationError as error:
        messages = " ".join(str(e.get("msg", "")) for e in error.errors())
        if "holdout_refused" in messages:
            raise JobError("holdout_refused", messages) from error
        kinds = [e for e in error.errors() if e.get("type") == "union_tag_invalid"]
        if kinds or ("kind" not in raw):
            raise JobError("unknown_job_kind", str(raw.get("kind"))) from error
        extras = [
            ".".join(map(str, e["loc"]))
            for e in error.errors()
            if e.get("type") == "extra_forbidden"
        ]
        if extras:
            raise JobError("unknown_field", ", ".join(extras)) from error
        raise JobError("invalid_spec", messages[:300]) from error


def canonical(spec: AnyJob) -> str:
    return json.dumps(
        spec.model_dump(mode="json", exclude_none=True),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def spec_sha256(spec: AnyJob) -> str:
    return hashlib.sha256(canonical(spec).encode()).hexdigest()


# ---------------------------------------------------------------------------- queue
def _now() -> datetime:
    return datetime.now(UTC)


def submit(
    session: Session, raw: Any, *, operator_id: str | None, now: datetime | None = None
) -> ResearchJob:
    """Validate and queue a job once per specification hash (the same spec returns the existing job).

    OD-18: a queued (development) job never touches validation or hold-out data (``spans.assert_job_window``)."""
    spec = parse_spec(raw)
    window = getattr(spec, "window", None)
    if window is not None:
        from maq_api.research import spans

        try:
            spans.assert_job_window(window.start, window.end, purpose="development")
        except spans.SpanRefused as error:
            raise JobError(error.code, str(error)) from error
    digest = spec_sha256(spec)
    existing = session.scalars(select(ResearchJob).where(ResearchJob.spec_sha256 == digest)).first()
    if existing is not None:
        return existing
    job = ResearchJob(kind=spec.kind, spec=json.loads(canonical(spec)), spec_sha256=digest, state="queued",
                      attempts=0, created_by=operator_id, created_at=now or _now())  # fmt: skip
    session.add(job)
    session.flush()
    return job


def lease(session: Session, worker: str, *, kinds: tuple[str, ...] = ("backtest", "ea_build"),
          now: datetime | None = None, ttl: timedelta = LEASE) -> ResearchJob | None:  # fmt: skip
    """The oldest queued job (or one with an expired lease) for ``worker``, or None. Atomic: a concurrent worker
    that read the same row matches nothing in the conditional update and gets the next one or None.

    Priority (SF2-04): a ``screen`` job only when no leasable job of another requested kind exists; the order among
    the other kinds is unchanged (oldest first)."""
    if not _WORKER.fullmatch(worker or ""):
        raise JobError("invalid_worker", worker)
    now = now or _now()
    candidates = session.scalars(
        select(ResearchJob)
        .where(ResearchJob.kind.in_(kinds),
               or_(ResearchJob.state == "queued",
                   (ResearchJob.state == "leased") & (ResearchJob.lease_expires_at <= now)))
        .order_by(case((ResearchJob.kind == "screen", 1), else_=0), ResearchJob.created_at, ResearchJob.id)
        .limit(5)
    ).all()  # fmt: skip
    for job in candidates:
        claimed = session.execute(
            update(ResearchJob)
            .where(ResearchJob.id == job.id,
                   or_(ResearchJob.state == "queued",
                       (ResearchJob.state == "leased") & (ResearchJob.lease_expires_at <= now)))
            .values(state="leased", lease_owner=worker, lease_expires_at=now + ttl,
                    attempts=ResearchJob.attempts + 1)
            .execution_options(synchronize_session=False)
        )  # fmt: skip
        if int(getattr(claimed, "rowcount", 0) or 0) == 1:
            session.refresh(job)
            return job
    return None


def _finish(session: Session, job_id: str, worker: str, state: str, values: dict[str, Any],
            now: datetime | None) -> ResearchJob:  # fmt: skip
    now = now or _now()
    done = session.execute(
        update(ResearchJob)
        .where(ResearchJob.id == job_id, ResearchJob.state == "leased", ResearchJob.lease_owner == worker,
               ResearchJob.lease_expires_at > now)
        .values(state=state, finished_at=now, **values)
        .execution_options(synchronize_session=False)
    )  # fmt: skip
    if int(getattr(done, "rowcount", 0) or 0) != 1:
        raise JobError("not_leased", "the job is not leased by this worker, or the lease expired")
    job = session.get(ResearchJob, job_id)
    assert job is not None
    session.refresh(job)
    return job


def complete(session: Session, job_id: str, worker: str, *, result_sha256: str,
             result: dict[str, Any], now: datetime | None = None) -> ResearchJob:  # fmt: skip
    if (
        not isinstance(result_sha256, str)
        or len(result_sha256) != 64
        or not all(c in "0123456789abcdef" for c in result_sha256)
    ):
        raise JobError("invalid_result", "result_sha256 must be a sha256 hex digest")
    return _finish(session, job_id, worker, "succeeded",
                   {"result_sha256": result_sha256, "result": result}, now)  # fmt: skip


def fail(
    session: Session, job_id: str, worker: str, *, reason: str, now: datetime | None = None
) -> ResearchJob:
    return _finish(session, job_id, worker, "failed", {"error": reason[:500]}, now)
