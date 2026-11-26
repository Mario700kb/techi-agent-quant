"""v03.5.1 promotion approvals on PostgreSQL (MAQ_TEST_POSTGRES_URL, database name *_test): concurrent requests and
decisions serialise on the audit chain lock (exactly one wins each), the evidence sha256 recomputes after the JSONB
round trip, and the 0018 triggers refuse rewrites. SYNTHETIC data; a recorded non-synthetic hold-out row stands in
for the operator's real evaluation."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError

from maq_api.db.models import (
    StrategyApprovalDecision,
    StrategyApprovalRequest,
    StrategyHoldoutEvaluation,
)
from maq_api.db.session import Database
from maq_api.factory import lifecycle, promotion

from .test_factory_lifecycle_postgres import _qualify
from .test_factory_postgres import V, pg, race  # noqa: F401 (fixture)
from .test_migrations_roundtrip import POSTGRES_URL

pytestmark = pytest.mark.skipif(
    not POSTGRES_URL, reason="set MAQ_TEST_POSTGRES_URL to run on PostgreSQL"
)


def _validated(db: Database) -> None:
    _qualify(db)
    with db.session() as s:
        lifecycle.record_holdout_transition(s, V, "holdout_pending", actor=None, reason="t", details={},
                                            _via=lifecycle.HOLDOUT_VIA)  # fmt: skip
        s.add(
            StrategyHoldoutEvaluation(
                strategy_version_id=V, kind="claimed", synthetic=False, details={}
            )
        )
        s.add(StrategyHoldoutEvaluation(strategy_version_id=V, kind="completed", outcome="validated", synthetic=False,
                                        details={"metrics": {"net": 0.1, "runs": [1.5, -2.25]}}))  # fmt: skip
        s.flush()
        lifecycle.record_holdout_transition(s, V, "holdout_validated", actor=None, reason="t", details={},
                                            _via=lifecycle.HOLDOUT_VIA)  # fmt: skip


def test_concurrent_requests_and_decisions_record_once(pg: Database) -> None:  # noqa: F811
    _validated(pg)

    def request(i: int) -> Any:
        with pg.session() as s:
            return promotion.request_approval(s, V, "mark_paper_eligible", actor=None, reason=f"race {i}",
                                              policy=promotion.production_policy(s)).id  # fmt: skip

    out = race(4, request)
    ids = [o for o in out if isinstance(o, int)]
    assert len(ids) == 1 and all(
        getattr(o, "code", None) == "request_open" for o in out if not isinstance(o, int)
    )
    with pg.session() as s:
        req = s.get(StrategyApprovalRequest, ids[0])
        assert req is not None
        sha = req.evidence_sha256
        # the stored (JSONB) evidence hashes to the recorded sha256, and the evidence recomputes to it
        assert promotion.evidence_sha256(req.evidence) == sha
        st = lifecycle.version_state(s, V)
        assert (
            promotion.evidence_sha256(
                promotion.evidence(s, st, req.action, policy=promotion.production_policy(s))
            )
            == sha
        )

    def decide(i: int) -> Any:
        with pg.session() as s:
            return promotion.decide(s, ids[0], "approved", actor=None, reason=f"race {i}", evidence_sha=sha,
                                    policy=promotion.production_policy(s)).id  # fmt: skip

    out = race(4, decide)
    wins = [o for o in out if isinstance(o, int)]
    assert len(wins) == 1 and all(
        getattr(o, "code", None) == "already_decided" for o in out if not isinstance(o, int)
    )
    with pg.session() as s:
        assert lifecycle.lifecycle_state(V, s) == "qualified_paper_eligible"
        assert s.query(StrategyApprovalDecision).count() == 1
        assert lifecycle.verify_lifecycle_chain(s)["ok"] is True


def test_triggers_refuse_rewrites_of_approvals(pg: Database) -> None:  # noqa: F811
    _validated(pg)
    with pg.session() as s:
        policy = promotion.production_policy(s)
        req = promotion.request_approval(
            s, V, "mark_paper_eligible", actor=None, reason="request", policy=policy
        )
        promotion.decide(
            s,
            req.id,
            "rejected",
            actor=None,
            reason="not now",
            evidence_sha=req.evidence_sha256,
            policy=policy,
        )
    for statement in ("DELETE FROM strategy_approval_decisions", "UPDATE strategy_approval_requests SET reason = 'x'",
                      "UPDATE strategy_approval_decisions SET decision = 'approved'",
                      "TRUNCATE strategy_approval_decisions", "TRUNCATE strategy_approval_requests CASCADE"):  # fmt: skip
        with pytest.raises(DatabaseError, match="append-only"), pg.engine.begin() as connection:
            connection.execute(text(statement))
    with pg.session() as s:
        assert (
            s.query(StrategyApprovalRequest).count() == 1
            and s.query(StrategyApprovalDecision).count() == 1
        )
