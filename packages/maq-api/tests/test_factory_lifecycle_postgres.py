"""v03.5.0 strategy lifecycle on PostgreSQL (MAQ_TEST_POSTGRES_URL, database name *_test): concurrent
transitions serialise on the audit chain lock (exactly one wins), the hold-out claim is once-only under
a race, the chains verify after the JSONB round trip, and the triggers refuse deletes. SYNTHETIC data."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError

from maq_api.db.models import (
    FactoryCandidateEvent,
    StrategyHoldoutEvaluation,
    StrategyLifecycleEvent,
)
from maq_api.db.session import Database
from maq_api.factory import evidence, holdout, lifecycle
from maq_api.security import audit

from .test_factory_postgres import V, pg, race  # noqa: F401 (fixture)
from .test_migrations_roundtrip import POSTGRES_URL

pytestmark = pytest.mark.skipif(
    not POSTGRES_URL, reason="set MAQ_TEST_POSTGRES_URL to run on PostgreSQL"
)


def _qualify(db: Database) -> None:
    with db.session() as s:
        t = evidence.append_trial(s, version_id=V, dataset_id=None, kind=evidence.BACKTEST_KIND,
                                  settings={"campaign": "c1", "synthetic": True}, result={"runs": []},
                                  verdict="PASS")  # fmt: skip
        s.add(FactoryCandidateEvent(campaign_id=1, candidate_id=None, event="results", actor=None,
                                    details={"results": [{"trial_row": t.id, "verdict": "PASS"}]}))  # fmt: skip


def test_concurrent_identical_transitions_record_once(pg: Database) -> None:  # noqa: F811
    def work(i: int) -> Any:
        with pg.session() as s:
            return lifecycle.transition_version(s, V, "archive", actor=None, reason=f"race {i}").id

    out = race(4, work)
    wins = [o for o in out if isinstance(o, int)]
    losses = [o for o in out if isinstance(o, lifecycle.VersionLifecycleError)]
    assert len(wins) == 1 and len(losses) == 3 and all(e.code == "not_allowed" for e in losses)
    with pg.session() as s:
        assert lifecycle.lifecycle_state(V, s) == "archived"
        assert lifecycle.verify_lifecycle_chain(s)["ok"] is True
        assert audit.verify_chain(s).ok
        lifecycle.transition_version(s, V, "restore", actor=None, reason="back")
    with pg.session() as s:
        chain = lifecycle.verify_lifecycle_chain(s)
        assert (
            chain["ok"] is True and chain["rows"] == 2
        )  # hashes recompute after the JSONB round trip


def test_the_holdout_claim_is_once_only_under_a_race(pg: Database) -> None:  # noqa: F811
    _qualify(pg)
    runs: list[int] = []

    def evaluator(spec: dict[str, Any], source: holdout.HoldoutSource) -> holdout.HoldoutOutcome:
        runs.append(1)
        return holdout.HoldoutOutcome(True, {})

    def work(i: int) -> Any:
        return holdout.evaluate(pg, V, source=holdout.SyntheticHoldout(data=(1.0,)), evaluator=evaluator,
                                actor=None, environ={}, allow_synthetic=True)  # fmt: skip

    out = race(4, work)
    assert sum(1 for o in out if isinstance(o, dict)) == 1 and len(runs) == 1
    assert all(isinstance(o, holdout.HoldoutError) for o in out if not isinstance(o, dict))
    with pg.session() as s:
        assert lifecycle.lifecycle_state(V, s) == "holdout_validated"
        assert s.query(StrategyHoldoutEvaluation).count() == 2


def test_triggers_refuse_rewrites_of_lifecycle_records(pg: Database) -> None:  # noqa: F811
    with pg.session() as s:
        lifecycle.transition_version(s, V, "disable", actor=None, reason="test")
    for statement in ("DELETE FROM strategy_lifecycle_events", "UPDATE strategy_lifecycle_events SET reason='x'",
                      "TRUNCATE strategy_lifecycle_events", "DELETE FROM factory_strategy_versions"):  # fmt: skip
        with pytest.raises(DatabaseError, match="append-only"), pg.engine.begin() as connection:
            connection.execute(text(statement))
    with pg.session() as s:
        assert s.query(StrategyLifecycleEvent).count() == 1
