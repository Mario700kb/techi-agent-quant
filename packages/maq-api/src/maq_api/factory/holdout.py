"""The one-time hold-out evaluation of a qualified strategy version (v03.5.0; protected).

The protected hold-out (market data from ``HOLDOUT_START``, 2026-08-11T01:30Z, onwards) may be evaluated
ONCE per version, only after a recorded campaign PASS (``qualification_passed``), and only with an
explicit operator authorization. This module is the guard and the recording; it ships NO source of
real hold-out data: the caller supplies a ``HoldoutSource`` and an ``Evaluator``.

* Once only (persisted): the ``claimed`` row of ``strategy_holdout_evaluations`` (UNIQUE version + kind)
  is COMMITTED in its own transaction before anything is evaluated, so a crash, an error or a second
  concurrent request can never evaluate the hold-out twice. The outcome is a ``completed`` row and the
  lifecycle transition ``holdout_validated`` or ``qualification_failed`` (``via="holdout"``).
* A source that is not synthetic needs ``MAQ_HOLDOUT_EVALUATION_AUTHORIZED=<version id>`` in the
  environment (the operator's explicit flag) AND the qualified state; otherwise it is refused before
  the claim. No route and no automatic job calls this.
* A synthetic source (tests) needs ``allow_synthetic=True`` and is recorded ``synthetic: true``; a
  synthetic outcome never makes a version eligible for Qualified PAPER (``lifecycle.check``).
* v03.5.1: a source over a registered SEALED dataset (``factory.holdout_dataset.SealedHoldoutSource``,
  ``dataset_id``) must fit the version (instrument, M5, the passing trial's broker server, synthetic flag)
  before the claim, and the claim names the dataset: the loader reads the file only for that claim. The
  host command ``maq-api factory holdout-evaluate`` (dry run unless ``--execute``) is the only caller in
  production; no route and no job evaluates.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final, Protocol

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from maq_api.db.models import FactoryStrategyVersion, StrategyHoldoutEvaluation
from maq_api.factory import lifecycle

HOLDOUT_START: Final = datetime(2026, 8, 11, 1, 30, tzinfo=UTC)
AUTH_ENV: Final = "MAQ_HOLDOUT_EVALUATION_AUTHORIZED"
QUALIFIED: Final = ("qualification_passed", "holdout_pending")


class HoldoutSource(Protocol):
    synthetic: bool
    description: str

    def bars(self) -> Sequence[Any]: ...


@dataclass(frozen=True)
class SyntheticHoldout:
    """Generated bars for tests (never market data, never the protected hold-out)."""

    data: tuple[Any, ...]
    description: str = "synthetic fixture"
    synthetic: bool = True

    def bars(self) -> Sequence[Any]:
        return self.data


@dataclass(frozen=True)
class HoldoutOutcome:
    passed: bool
    metrics: dict[str, Any] = field(default_factory=dict)


Evaluator = Callable[[dict[str, Any], HoldoutSource], HoldoutOutcome]


class HoldoutError(lifecycle.VersionLifecycleError):
    pass


def _refuse(code: str, status: int = 409, **params: Any) -> HoldoutError:
    from maq_api import messages

    return HoldoutError(code.split(".", 1)[1], messages.ref(code, **params), status)


def _decided() -> Any:
    from maq_api.factory import promotion_decisions

    return promotion_decisions.current()


def claimed(session: Session, version_id: str) -> bool:
    return session.scalars(select(StrategyHoldoutEvaluation).where(
        StrategyHoldoutEvaluation.strategy_version_id == version_id)).first() is not None  # fmt: skip


def guard(session: Session, version_id: str, *, source: HoldoutSource, environ: Mapping[str, str],
          allow_synthetic: bool = False) -> lifecycle.VersionState:  # fmt: skip
    """Every precondition, read only; raises ``HoldoutError`` on the first that fails."""
    st = lifecycle.version_state(session, version_id)
    if st.state not in QUALIFIED or st.derived.state != "qualification_passed":
        raise _refuse("lifecycle.holdout_needs_qualified", state=st.state)
    if claimed(session, version_id):
        raise _refuse("lifecycle.holdout_already_used")
    if source.synthetic:
        if not allow_synthetic:
            raise _refuse("lifecycle.holdout_synthetic_refused")
    elif environ.get(AUTH_ENV, "") != version_id:
        raise _refuse("lifecycle.holdout_not_authorized", env=AUTH_ENV)
    if _decided().holdout_needs_approval:  # OD-P1: an approved evaluate_holdout approval as well
        from maq_api.factory import promotion

        if promotion.holdout_approval(session, version_id) is None:
            raise _refuse("promotion.holdout_needs_approval")
    dataset_id = getattr(source, "dataset_id", None)
    # a sealed dataset (v03.5.1): it must fit the version before the claim
    if dataset_id is not None:
        from maq_api.factory import holdout_dataset

        holdout_dataset.check_fit(session, st, str(dataset_id), synthetic=source.synthetic)
    return st


def evaluate(database: Any, version_id: str, *, source: HoldoutSource, evaluator: Evaluator,
             actor: str | None, environ: Mapping[str, str] | None = None,
             allow_synthetic: bool = False) -> dict[str, Any]:  # fmt: skip
    """Run the one-time hold-out evaluation of ``version_id`` (``database``: a ``db.session.Database``)."""
    env = os.environ if environ is None else environ
    with database.session() as session:  # 1: guard + claim, committed before any evaluation
        st = guard(session, version_id, source=source, environ=env, allow_synthetic=allow_synthetic)
        claim = StrategyHoldoutEvaluation(strategy_version_id=version_id, kind="claimed", synthetic=source.synthetic,
                                          actor=actor, details={"source": source.description[:200],
                                                                "passing_trial": st.derived.passing_trial,
                                                                "campaign": st.derived.campaign,
                                                                "dataset": getattr(source, "dataset_id", None),
                                                                "decisions": _decided().record()})  # fmt: skip
        try:
            with session.begin_nested():
                session.add(claim)
                session.flush()
        except IntegrityError:
            raise _refuse("lifecycle.holdout_already_used") from None
        if st.state == "qualification_passed":
            lifecycle.record_holdout_transition(
                session, version_id, "holdout_pending", actor=actor, reason="hold-out evaluation claimed",
                details={"claim": claim.id, "synthetic": source.synthetic}, _via=lifecycle.HOLDOUT_VIA)  # fmt: skip
        claim_id = claim.id
    with database.session() as session:
        spec = session.get(FactoryStrategyVersion, version_id)
        assert spec is not None
        spec_data = dict(spec.spec)
    try:
        outcome = evaluator(spec_data, source)
    except Exception as error:  # the claim stays consumed: the hold-out is never evaluated again
        with database.session() as session:
            session.add(StrategyHoldoutEvaluation(strategy_version_id=version_id, kind="completed", outcome="error",
                                                  synthetic=source.synthetic, actor=actor,
                                                  details={"claim": claim_id, "error": type(error).__name__}))  # fmt: skip
        raise _refuse("lifecycle.holdout_evaluation_error", error=type(error).__name__) from None
    verdict = "validated" if outcome.passed else "failed"
    to_state = "holdout_validated" if outcome.passed else lifecycle.FAILED
    with database.session() as session:
        done = StrategyHoldoutEvaluation(strategy_version_id=version_id, kind="completed", outcome=verdict,
                                         synthetic=source.synthetic, actor=actor,
                                         details={"claim": claim_id, "metrics": outcome.metrics,
                                                  "dataset": getattr(source, "dataset_id", None)})  # fmt: skip
        session.add(done)
        session.flush()
        event = lifecycle.record_holdout_transition(
            session, version_id, to_state, actor=actor, reason=f"hold-out evaluation {verdict}",
            details={"claim": claim_id, "completed": done.id, "synthetic": source.synthetic, "stage": "holdout"},
            _via=lifecycle.HOLDOUT_VIA)  # fmt: skip
        return {"version_id": version_id, "outcome": verdict, "state": to_state, "synthetic": source.synthetic,
                "claim": claim_id, "completed": done.id, "lifecycle_event": event.id}  # fmt: skip
