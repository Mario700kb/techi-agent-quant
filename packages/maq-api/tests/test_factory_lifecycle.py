"""v03.5.0 strategy lifecycle + Strategy Manager (SYNTHETIC fixtures only; never the real hold-out).

* the transition matrix: exactly ``EDGES_FROM`` exists, every other action is refused;
* the evidence derivation (registered / backtested / qualification_failed / qualification_passed) reads
  recorded rows only and writes nothing; ``qualification_passed`` only from a recorded campaign PASS;
* a failed strategy is never promoted (also when a FAIL arrives after a promotion);
* the hold-out runs ONCE per version (persisted claim; a crash consumes it), refuses a real source
  without the operator flag, and a synthetic outcome never makes a version PAPER-eligible;
* the forward Qualified PAPER requirement (8 weeks active AND 100 closed trades) before demo_eligible;
* archive / restore / bulk (all or nothing), active assignments refuse an archive;
* clone makes a new DRAFT and never touches its source; only eligible drafts are deleted, never a
  registered version, a trial, a campaign record or a DSR contribution;
* transitions are append-only, hash-chained and linked to the audit chain; the routes need reauth;
* the overview counters equal the records (family N counted once, campaigns as recorded).
"""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from maq_api.db.models import (
    ConfigAuditEvent,
    FactoryCampaign,
    FactoryCandidateEvent,
    FactoryDataset,
    FactoryStrategyVersion,
    FactoryTrial,
    Operator,
    StrategyAssignment,
    StrategyDraft,
    StrategyHoldoutEvaluation,
    StrategyLifecycleEvent,
)
from maq_api.factory import campaign as campaigns
from maq_api.factory import (
    campaign_results,
    evidence,
    holdout,
    lifecycle,
    manager,
    overview,
    registry,
)
from maq_api.factory.reads import Reads
from maq_api.factory.spec import load
from tests.auth_support import PASSWORD, fresh_code

V031 = "SF-XAU-M5-MOM-001.v0.3.1.yaml"
_labels = itertools.count(10)


def ctx(client: TestClient) -> Any:
    return client.app.state.context  # type: ignore[attr-defined]


def reauth(client: TestClient) -> dict[str, str]:
    return {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]


@pytest.fixture
def db(client: TestClient) -> Iterator[Session]:
    with ctx(client).database.session() as session:
        yield session


# --------------------------------------------------------------------------- synthetic records
def make_version(session: Session, config_dir: Path, strategy_id: str | None = None,
                 timeframe: str | None = None) -> str:  # fmt: skip
    base = registry.read_file(config_dir, V031).model_dump(mode="json")
    data = {**base, "version": f"9.{next(_labels)}"}
    if strategy_id:
        data["strategy_id"] = strategy_id
    if timeframe:
        data["timeframe"] = timeframe
    spec = load(data)
    session.add(FactoryStrategyVersion(id=spec.version_id(), strategy_id=spec.strategy_id, version_label=spec.version,
                                       status=spec.status, engine=spec.engine, instrument=spec.instrument,
                                       timeframe=spec.timeframe, spec=spec.model_dump(mode="json"),
                                       source_file="synthetic-test", registered_by="op"))  # fmt: skip
    session.flush()
    return spec.version_id()


def make_campaign(
    session: Session, name: str, template: str, program: str = "SF-XAU-M5-MOM-001"
) -> FactoryCampaign:
    if session.get(FactoryDataset, "d" * 64) is None:
        session.add(FactoryDataset(id="d" * 64, instrument="XAUUSD", timeframe="M5", source="synthetic",
                                   first_bar=datetime(2025, 1, 1, tzinfo=UTC),
                                   last_bar=datetime(2025, 6, 1, tzinfo=UTC), rows=10, quality=None))  # fmt: skip
        session.flush()
    camp = FactoryCampaign(name=name, program=program, template_version_id=template, dataset_id="d" * 64,
                           server="Test-Demo", preregistration={"synthetic": True, "budget": {"max_calls": 2, "max_usd": 2.0, "max_candidates": 10}},
                           preregistration_sha256="e" * 64)  # fmt: skip
    session.add(camp)
    session.flush()
    return camp


def backtest(session: Session, version: str, verdict: str, campaign: str | None = None,
             runs: int = 1) -> FactoryTrial:  # fmt: skip
    settings: dict[str, Any] = {"synthetic": True}
    if campaign:
        settings["campaign"] = campaign
    result = {
        "runs": [{"scenario": "s", "slippage": 0.0, "out_of_sample": {"daily_sharpe": 0.01}}] * runs
    }
    return evidence.append_trial(session, version_id=version, dataset_id=None, kind=evidence.BACKTEST_KIND,
                                 settings=settings, result=result, verdict=verdict)  # fmt: skip


def results(session: Session, camp: FactoryCampaign, items: list[dict[str, Any]]) -> None:
    session.add(FactoryCandidateEvent(campaign_id=camp.id, candidate_id=None, event="results", actor="op",
                                      details={"results": items, "label": "synthetic"}))  # fmt: skip
    session.flush()


def config_dir(client: TestClient) -> Path:
    return Path(ctx(client).settings.config_dir)


def qualified(session: Session, cfg: Path, name: str = "campaign-q") -> str:
    """A version whose backtest PASS is listed as PASS in its campaign's recorded results."""
    vid = make_version(session, cfg)
    camp = make_campaign(session, name, vid)
    t = backtest(session, vid, "PASS", campaign=name)
    results(session, camp, [{"trial_row": t.id, "verdict": "PASS", "candidate_id": 1}])
    return vid


def op(session: Session) -> str | None:
    """The signed-in operator (the audit chain's actor is a foreign key to it)."""
    return session.scalars(select(Operator.id)).first()


def act(session: Session, vid: str, action: str) -> StrategyLifecycleEvent:
    return lifecycle.transition_version(
        session, vid, action, actor=op(session), reason=f"test {action}"
    )


def approve(session: Session, vid: str, action: str) -> StrategyLifecycleEvent:
    """v03.5.1: a promotion transition through the two-step operator approval (production policy)."""
    from maq_api.factory import promotion

    policy = promotion.production_policy(session)
    req = promotion.request_approval(
        session, vid, action, actor=op(session), reason="test request", policy=policy
    )
    done = promotion.decide(session, req.id, "approved", actor=op(session), reason="test approval",
                            evidence_sha=req.evidence_sha256, policy=policy)  # fmt: skip
    event = session.get(StrategyLifecycleEvent, done.lifecycle_event_id)
    assert event is not None
    return event


def refused(session: Session, vid: str, action: str) -> str:
    with pytest.raises(lifecycle.VersionLifecycleError) as caught:
        act(session, vid, action)
    return caught.value.code


# --------------------------------------------------------------------------- the transition matrix
def _state(
    state: str, derived: str = "backtested", events: list[StrategyLifecycleEvent] | None = None
) -> lifecycle.VersionState:
    from maq_api import messages

    d = lifecycle.Derived(derived, messages.ref("lifecycle.basis_registered"))
    return lifecycle.VersionState("v" * 64, state, "recorded", d, events or [])


@pytest.mark.parametrize("state", lifecycle.STATES)
def test_the_transition_matrix_is_exactly_the_declared_edges(state: str, db: Session) -> None:
    prior = [StrategyLifecycleEvent(from_state="paper_paused", to_state=t, action="x", reason="r",
                                    details={}) for t in ("disabled", "archived")]  # fmt: skip
    for action in lifecycle.ACTIONS:
        st = _state(state, events=prior)
        if action in lifecycle.EDGES_FROM[state]:
            to = lifecycle.target_of(db, st, action)
            assert to in lifecycle.STATES
        else:
            with pytest.raises(lifecycle.VersionLifecycleError) as caught:
                lifecycle.target_of(db, st, action)
            assert caught.value.code == "not_allowed"
    assert set(lifecycle.EDGES_FROM) == set(lifecycle.STATES)
    assert lifecycle.EDGES_FROM["qualification_failed"] == ("disable", "archive")
    assert lifecycle.EDGES_FROM["draft"] == ()
    # no operator action ever leads to a hold-out result
    assert not {"holdout_validated", "qualification_failed"} & {
        t for t in lifecycle.ACTIONS.values() if t
    }


def test_unknown_action_and_short_reason_are_refused(client: TestClient, db: Session) -> None:
    vid = make_version(db, config_dir(client))
    assert refused(db, vid, "promote_to_live") == "unknown_action"
    with pytest.raises(lifecycle.VersionLifecycleError) as caught:
        lifecycle.transition_version(db, vid, "archive", actor=op(db), reason=" ")
    assert caught.value.code == "reason_required"


# --------------------------------------------------------------------------- derivation
def test_initial_states_are_derived_from_evidence_without_writing(
    client: TestClient, db: Session
) -> None:
    cfg = config_dir(client)
    plain = make_version(db, cfg)
    inconclusive = make_version(db, cfg)
    backtest(db, inconclusive, "INCONCLUSIVE")
    handwritten_pass = make_version(db, cfg)
    backtest(db, handwritten_pass, "PASS")  # not a campaign result
    failed = make_version(db, cfg)
    backtest(db, failed, "PASS")
    backtest(db, failed, "FAIL")
    unlisted = make_version(db, cfg)
    camp = make_campaign(db, "campaign-x", unlisted)
    t = backtest(db, unlisted, "PASS", campaign="campaign-x")
    results(db, camp, [{"trial_row": t.id, "verdict": "FAIL"}])  # results disagree: not a PASS
    passed = qualified(db, cfg)
    before = (db.scalar(select(text("count(*)")).select_from(FactoryTrial)),
              db.scalar(select(text("count(*)")).select_from(StrategyLifecycleEvent)))  # fmt: skip
    states = {
        v: lifecycle.lifecycle_state(v, db)
        for v in (plain, inconclusive, handwritten_pass, failed, unlisted, passed)
    }
    assert states == {plain: "registered", inconclusive: "backtested", handwritten_pass: "backtested",
                      failed: "qualification_failed", unlisted: "backtested", passed: "qualification_passed"}  # fmt: skip
    assert lifecycle.version_state(db, passed).source == "evidence"
    after = (db.scalar(select(text("count(*)")).select_from(FactoryTrial)),
             db.scalar(select(text("count(*)")).select_from(StrategyLifecycleEvent)))  # fmt: skip
    assert before == after  # derivation never writes


def test_lifecycle_state_interface_for_the_bridge(client: TestClient) -> None:
    with ctx(client).database.session() as s:
        vid = make_version(s, config_dir(client))
    assert lifecycle.lifecycle_state(vid) == "registered"  # bound database, no session
    with pytest.raises(lifecycle.UnknownVersionError):
        lifecycle.lifecycle_state("0" * 64)
    with ctx(client).database.session() as s:
        d = manager.clone(s, vid, "9.999", actor="op")
        draft_id = d.id
    assert lifecycle.lifecycle_state(draft_id) == "draft"
    assert lifecycle.active_assignments(ctx(client).database._sessions(), vid) == []  # none -> none


# --------------------------------------------------------------------------- failed / qualification
def test_a_failed_strategy_can_never_be_promoted(client: TestClient, db: Session) -> None:
    vid = make_version(db, config_dir(client))
    backtest(db, vid, "FAIL")
    for action in ("request_holdout", "start_experimental_paper", "mark_paper_eligible", "start_paper",
                   "complete_paper", "mark_demo_eligible", "resume_paper", "enable", "restore"):  # fmt: skip
        assert refused(db, vid, action) == "not_allowed"
    act(db, vid, "disable")
    assert lifecycle.lifecycle_state(vid, db) == "disabled"
    assert act(db, vid, "enable").to_state == "qualification_failed"
    act(db, vid, "archive")
    assert act(db, vid, "restore").to_state == "qualification_failed"


def test_a_late_fail_dominates_a_promotion(client: TestClient, db: Session) -> None:
    vid = qualified(db, config_dir(client), "campaign-late")
    act(db, vid, "request_holdout")
    assert lifecycle.lifecycle_state(vid, db) == "holdout_pending"
    backtest(db, vid, "FAIL")  # a later recorded FAIL of the same version
    assert lifecycle.lifecycle_state(vid, db) == "qualification_failed"
    assert refused(db, vid, "request_holdout") == "not_allowed"


def test_qualification_passed_only_from_a_recorded_campaign_pass(
    client: TestClient, db: Session
) -> None:
    cfg = config_dir(client)
    handwritten = make_version(db, cfg)
    backtest(db, handwritten, "PASS")
    assert refused(db, handwritten, "request_holdout") == "not_allowed"  # backtested: no such edge
    st = lifecycle.version_state(db, handwritten)
    forged = lifecycle.VersionState(
        handwritten, "qualification_passed", "recorded", st.derived, st.events
    )
    with pytest.raises(lifecycle.VersionLifecycleError) as caught:
        lifecycle.check(db, forged, "request_holdout")
    assert caught.value.code == "needs_campaign_pass"
    vid = qualified(db, cfg, "campaign-p")
    assert act(db, vid, "request_holdout").to_state == "holdout_pending"


# --------------------------------------------------------------------------- hold-out (synthetic)
def _pass(spec: dict[str, Any], source: holdout.HoldoutSource) -> holdout.HoldoutOutcome:
    assert source.synthetic and len(source.bars()) == 3
    return holdout.HoldoutOutcome(True, {"synthetic_net": 1.0})


def _fail(spec: dict[str, Any], source: holdout.HoldoutSource) -> holdout.HoldoutOutcome:
    return holdout.HoldoutOutcome(False, {"synthetic_net": -1.0})


SYNTH = holdout.SyntheticHoldout(data=(1.0, 2.0, 3.0))


class _NotSynthetic:
    synthetic = False
    description = "pretend real source (test)"

    def bars(self) -> tuple[float, ...]:
        return (1.0,)


def test_holdout_runs_once_only_and_records_the_outcome(client: TestClient) -> None:
    database = ctx(client).database
    with database.session() as s:
        vid = qualified(s, config_dir(client), "campaign-h1")
    out = holdout.evaluate(database, vid, source=SYNTH, evaluator=_pass, actor=None, environ={},
                           allow_synthetic=True)  # fmt: skip
    assert out["outcome"] == "validated" and out["synthetic"] is True
    with database.session() as s:
        assert lifecycle.lifecycle_state(vid, s) == "holdout_validated"
        rows = s.scalars(
            select(StrategyHoldoutEvaluation).where(
                StrategyHoldoutEvaluation.strategy_version_id == vid
            )
        ).all()
        assert [r.kind for r in rows] == ["claimed", "completed"]
        # a synthetic outcome never qualifies for Qualified PAPER
        assert refused(s, vid, "mark_paper_eligible") == "needs_holdout_validated"
    with pytest.raises(holdout.HoldoutError) as caught:
        holdout.evaluate(
            database,
            vid,
            source=SYNTH,
            evaluator=_pass,
            actor=None,
            environ={},
            allow_synthetic=True,
        )
    assert caught.value.code == "holdout_needs_qualified"
    with (
        database.session() as s,
        pytest.raises(IntegrityError),
        s.begin_nested(),
    ):  # the DB guard itself
        s.add(
            StrategyHoldoutEvaluation(
                strategy_version_id=vid, kind="claimed", synthetic=True, details={}
            )
        )
        s.flush()


def test_holdout_failure_is_final_and_an_evaluator_crash_consumes_the_claim(
    client: TestClient,
) -> None:
    database = ctx(client).database
    with database.session() as s:
        failing = qualified(s, config_dir(client), "campaign-h2")
        crashing = qualified(s, config_dir(client), "campaign-h3")
    assert holdout.evaluate(database, failing, source=SYNTH, evaluator=_fail, actor=None, environ={},
                            allow_synthetic=True)["state"] == "qualification_failed"  # fmt: skip
    with database.session() as s:
        assert lifecycle.lifecycle_state(failing, s) == "qualification_failed"
        assert (
            lifecycle.derive(s, failing).state == "qualification_passed"
        )  # the evidence is unchanged
        assert refused(s, failing, "request_holdout") == "not_allowed"
        act(s, failing, "archive")
        assert act(s, failing, "restore").to_state == "qualification_failed"

    def boom(spec: dict[str, Any], source: holdout.HoldoutSource) -> holdout.HoldoutOutcome:
        raise RuntimeError("synthetic crash")

    with pytest.raises(holdout.HoldoutError) as caught:
        holdout.evaluate(
            database,
            crashing,
            source=SYNTH,
            evaluator=boom,
            actor=None,
            environ={},
            allow_synthetic=True,
        )
    assert caught.value.code == "holdout_evaluation_error"
    with database.session() as s:
        assert lifecycle.lifecycle_state(crashing, s) == "holdout_pending"
        assert holdout.claimed(s, crashing)
    with pytest.raises(holdout.HoldoutError) as again:
        holdout.evaluate(
            database,
            crashing,
            source=SYNTH,
            evaluator=_pass,
            actor=None,
            environ={},
            allow_synthetic=True,
        )
    assert again.value.code == "holdout_already_used"


def test_holdout_guard_refuses_without_the_operator_flag_and_the_qualified_state(
    client: TestClient,
) -> None:
    database = ctx(client).database
    with database.session() as s:
        vid = qualified(s, config_dir(client), "campaign-h4")
        plain = make_version(s, config_dir(client))
    for env in ({}, {holdout.AUTH_ENV: "1"}, {holdout.AUTH_ENV: plain}):
        with pytest.raises(holdout.HoldoutError) as caught:
            holdout.evaluate(
                database, vid, source=_NotSynthetic(), evaluator=_pass, actor=None, environ=env
            )
        assert caught.value.code == "holdout_not_authorized"
    with pytest.raises(holdout.HoldoutError) as synthetic:
        holdout.evaluate(database, vid, source=SYNTH, evaluator=_pass, actor=None, environ={})
    assert synthetic.value.code == "holdout_synthetic_refused"
    with pytest.raises(holdout.HoldoutError) as unqualified:
        holdout.evaluate(database, plain, source=_NotSynthetic(), evaluator=_pass, actor=None,
                         environ={holdout.AUTH_ENV: plain})  # fmt: skip
    assert unqualified.value.code == "holdout_needs_qualified"
    with database.session() as s:
        assert not holdout.claimed(s, vid) and not holdout.claimed(
            s, plain
        )  # refused before the claim
    # no route evaluates a hold-out (v03.5.1: the host command only; the descriptor list is a GET)
    writes = {getattr(r, "path", "") for r in client.app.routes  # type: ignore[attr-defined]
              if set(getattr(r, "methods", None) or ()) - {"GET", "HEAD"}}  # fmt: skip
    assert not [p for p in writes if "holdout" in p]


# --------------------------------------------------------------------------- forward Qualified PAPER
def _validated(s: Session, vid: str) -> None:
    """A recorded non-synthetic hold-out validation (stands in for the operator's real evaluation)."""
    lifecycle.record_holdout_transition(s, vid, "holdout_pending", actor=None, reason="t", details={},
                                        _via=lifecycle.HOLDOUT_VIA)  # fmt: skip
    s.add(
        StrategyHoldoutEvaluation(
            strategy_version_id=vid, kind="claimed", synthetic=False, details={}
        )
    )
    s.add(StrategyHoldoutEvaluation(strategy_version_id=vid, kind="completed", outcome="validated",
                                    synthetic=False, details={}))  # fmt: skip
    s.flush()
    lifecycle.record_holdout_transition(s, vid, "holdout_validated", actor=None, reason="t", details={},
                                        _via=lifecycle.HOLDOUT_VIA)  # fmt: skip


def test_holdout_edges_are_never_operator_actions(client: TestClient, db: Session) -> None:
    vid = qualified(db, config_dir(client), "campaign-e")
    with pytest.raises(lifecycle.VersionLifecycleError) as caught:
        lifecycle.record_holdout_transition(db, vid, "holdout_validated", actor=None, reason="t", details={},
                                            _via="operator")  # fmt: skip
    assert caught.value.code == "holdout_only"


def test_paper_completion_needs_eight_active_weeks_and_100_closed_trades(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    vid = qualified(db, config_dir(client), "campaign-paper")
    _validated(db, vid)
    t0 = datetime(2027, 1, 4, tzinfo=UTC)
    clock = {"now": t0}
    monkeypatch.setattr(lifecycle, "_now", lambda: clock["now"])
    assert (
        refused(db, vid, "mark_paper_eligible") == "needs_approval"
    )  # v03.5.1: only through an approval
    approve(db, vid, "mark_paper_eligible")
    act(db, vid, "start_paper")
    assert lifecycle.lifecycle_state(vid, db) == "paper_active"
    assert refused(db, vid, "archive") == "not_allowed"  # a running strategy is paused first
    trades = {"n": None}

    def counter(_s: Session, version: str, since: datetime) -> int | None:
        assert version == vid and since == t0  # counted from the start of paper_active
        return trades["n"]

    monkeypatch.setattr(lifecycle, "_TRADE_COUNTERS", [])  # no bridge: not available, fail closed
    progress = lifecycle.paper_progress(db, vid)
    assert progress["trades_source"] == "no_trade_counter" and progress["closed_trades"] is None
    clock["now"] = t0 + timedelta(weeks=9)
    assert refused(db, vid, "complete_paper") == "paper_requirement"  # no trade count: not met
    monkeypatch.setattr(lifecycle, "_TRADE_COUNTERS", [counter])
    trades["n"] = 99
    assert lifecycle.paper_progress(db, vid)["closed_trades"] == 99
    assert refused(db, vid, "complete_paper") == "paper_requirement"
    trades["n"] = 100
    # pausing excludes time: 9 weeks elapsed, paused for 2 of them -> 7 active weeks: not met
    clock["now"] = t0 + timedelta(weeks=4)
    act(db, vid, "pause_paper")
    clock["now"] = t0 + timedelta(weeks=6)
    act(db, vid, "resume_paper")
    clock["now"] = t0 + timedelta(weeks=9)
    progress = lifecycle.paper_progress(db, vid)
    assert (
        progress["closed_trades"] == 100
        and 6.9 < progress["active_weeks"] < 7.1
        and not progress["met"]
    )
    assert refused(db, vid, "complete_paper") == "paper_requirement"
    assert refused(db, vid, "mark_demo_eligible") == "not_allowed"
    clock["now"] = t0 + timedelta(weeks=10, days=1)
    done = act(db, vid, "complete_paper")
    assert done.to_state == "paper_completed" and done.details["paper_progress"]["met"] is True
    from maq_api.factory import promotion

    from .native_acceptance_support import accept_natively

    # F2: without native acceptance the guard refuses (the actions preview included), before any approval
    assert refused(db, vid, "mark_demo_eligible") == "native_acceptance_missing"
    view = lifecycle.view(db, vid)["actions"]
    demo = next(a for a in view if a["action"] == "mark_demo_eligible")
    assert demo["allowed"] is False
    assert demo["blocked_msg"]["code"] == "promotion.native_acceptance_missing"
    with pytest.raises(lifecycle.VersionLifecycleError) as native:
        approve(db, vid, "mark_demo_eligible")
    assert native.value.code == "native_acceptance_missing"
    accept_natively(db, vid, monkeypatch)  # the TEST-ONLY synthetic allow-listed fixture
    assert refused(db, vid, "mark_demo_eligible") == "needs_approval"
    # a native acceptance that changes after the request refuses the decision (evidence_changed)
    policy = promotion.production_policy(db)
    req = promotion.request_approval(db, vid, "mark_demo_eligible", actor=op(db), reason="demo request",
                                     policy=policy)  # fmt: skip
    assert req.evidence["native_acceptance"]["accepted"] is True
    # a further native record: still accepted, but other evidence
    accept_natively(db, vid, monkeypatch, native_net=103.0)
    with pytest.raises(promotion.PromotionError) as changed:
        promotion.decide(db, req.id, "approved", actor=op(db), reason="approve", evidence_sha=req.evidence_sha256,
                         policy=policy)  # fmt: skip
    assert changed.value.code == "evidence_changed"
    promotion.decide(db, req.id, "rejected", actor=op(db), reason="evidence changed", evidence_sha=req.evidence_sha256,
                     policy=policy)  # fmt: skip
    assert approve(db, vid, "mark_demo_eligible").to_state == "demo_eligible"


def test_a_bridge_trade_counter_takes_precedence(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    vid = make_version(db, config_dir(client))
    monkeypatch.setattr(lifecycle, "_TRADE_COUNTERS", [])
    calls: list[str] = []

    def counter(s: Session, version: str, since: datetime) -> int | None:
        calls.append(version)
        return 7

    lifecycle.register_trade_counter(counter)
    db.add(StrategyLifecycleEvent(strategy_version_id=vid, action="x", from_state="qualified_paper_eligible",
                                  to_state="paper_active", reason="t", details={}, row_hash="h" * 64))  # fmt: skip
    db.flush()
    p = lifecycle.paper_progress(db, vid)
    assert p["closed_trades"] == 7 and p["trades_source"] == "bridge" and calls == [vid]


# --------------------------------------------------------------------------- archive / restore / bulk
def test_archive_hides_from_the_primary_list_and_restore_returns(
    client: TestClient, db: Session
) -> None:
    cfg = config_dir(client)
    a, b = make_version(db, cfg), make_version(db, cfg)
    backtest(db, b, "INCONCLUSIVE")
    act(db, a, "archive")
    active = {r["version_id"] for r in manager.listing(db)["versions"]}
    archived = {r["version_id"] for r in manager.listing(db, view="archived")["versions"]}
    assert a not in active and b in active and archived == {a}
    assert act(db, a, "restore").to_state == "registered"
    backtest(db, a, "INCONCLUSIVE")  # evidence arriving after a restore is followed
    assert lifecycle.lifecycle_state(a, db) == "backtested"
    assert a in {r["version_id"] for r in manager.listing(db)["versions"]}


def test_an_active_runtime_assignment_refuses_the_archive(client: TestClient, db: Session) -> None:
    cfg = config_dir(client)
    vid = make_version(db, cfg)
    db.add(
        StrategyAssignment(
            strategy_version_id=vid, mode="paper_shadow", reason="synthetic", details={}
        )
    )
    db.flush()
    assert refused(db, vid, "archive") == "active_assignment"
    db.add(
        StrategyAssignment(strategy_version_id=vid, mode="disabled", reason="synthetic", details={})
    )
    db.flush()
    act(db, vid, "archive")
    other = make_version(db, cfg)

    def provider(s: Session, version: str) -> list[dict[str, Any]]:
        return [{"source": "ea_bridge", "portfolio": "p1"}] if version == other else []

    lifecycle.register_assignment_provider(provider)
    try:
        assert refused(db, other, "archive") == "active_assignment"
    finally:
        lifecycle._ASSIGNMENT_PROVIDERS.remove(provider)


def test_bulk_archive_is_all_or_nothing(client: TestClient, db: Session) -> None:
    cfg = config_dir(client)
    ids = [make_version(db, cfg) for _ in range(3)]
    act(db, ids[2], "archive")  # archiving it again is not an allowed edge
    before = db.scalar(select(text("count(*)")).select_from(StrategyLifecycleEvent))
    with pytest.raises(manager.BulkRefused) as caught:
        manager.bulk(db, ids, "archive", actor=op(db), reason="tidy up")
    assert [r["version_id"] for r in caught.value.refused] == [ids[2]]
    assert db.scalar(select(text("count(*)")).select_from(StrategyLifecycleEvent)) == before
    done = manager.bulk(db, ids[:2], "archive", actor=op(db), reason="tidy up")
    assert [d["to"] for d in done] == ["archived", "archived"]
    assert {r["version_id"] for r in manager.listing(db, view="archived")["versions"]} == set(ids)


# --------------------------------------------------------------------------- clone / delete
def test_clone_creates_a_new_draft_and_never_touches_the_source(
    client: TestClient, db: Session
) -> None:
    vid = make_version(db, config_dir(client))
    source = db.get(FactoryStrategyVersion, vid)
    assert source is not None
    before = (dict(source.spec), source.version_label, source.status)
    d = manager.clone(db, vid, "8.1", actor="op", note="try a tighter stop")
    assert d.spec_sha256 != vid and d.spec["version"] == "8.1" and d.spec["status"] == "RESEARCH"
    assert d.source_version_id == vid and lifecycle.lifecycle_state(d.id, db) == "draft"
    db.expire_all()
    again = db.get(FactoryStrategyVersion, vid)
    assert again is not None and (dict(again.spec), again.version_label, again.status) == before
    with pytest.raises(lifecycle.VersionLifecycleError) as taken:
        manager.clone(db, vid, "8.1", actor="op")
    assert taken.value.code == "clone_label_taken"
    with pytest.raises(lifecycle.VersionLifecycleError) as same:
        manager.clone(db, vid, source.version_label, actor="op")
    assert same.value.code in ("clone_is_registered", "clone_label_taken")
    child = manager.clone(db, d.id, "8.2", actor="op")
    assert child.source_draft_id == d.id


def test_only_eligible_drafts_are_deleted_never_registered_records(
    client: TestClient, db: Session
) -> None:
    cfg = config_dir(client)
    vid = make_version(db, cfg)
    camp = make_campaign(db, "campaign-del", vid)
    t = backtest(db, vid, "FAIL", campaign="campaign-del", runs=15)
    results(db, camp, [{"trial_row": t.id, "verdict": "FAIL"}])
    n_before = campaigns.program_accounting(db, "SF-XAU-M5-MOM-001")
    hist_before = campaign_results.program_history(db, "SF-XAU-M5-MOM-001")[
        "historical_trial_count"
    ]
    chain_before = evidence.verify_chain(db)
    # a registered version (and with it its trials, campaign history and DSR contribution): never
    elig = manager.deletion_eligibility(db, vid)
    assert (
        elig["eligible"] is False
        and elig["reasons_msg"][0]["code"] == "lifecycle.delete_registered"
    )
    with pytest.raises(lifecycle.VersionLifecycleError):
        manager.delete_draft(db, vid)
    for row in (db.get(FactoryStrategyVersion, vid), t, camp):
        with pytest.raises(RuntimeError, match="append-only"), db.begin_nested():
            db.delete(row)
            db.flush()
    # archiving changes no count, no DSR basis
    act(db, vid, "archive")
    assert campaigns.program_accounting(db, "SF-XAU-M5-MOM-001") == n_before
    assert (
        campaign_results.program_history(db, "SF-XAU-M5-MOM-001")["historical_trial_count"]
        == hist_before
    )
    assert evidence.verify_chain(db) == chain_before
    # drafts: eligible only unregistered, without evidence or dependents
    parent = manager.clone(db, vid, "7.1", actor="op")
    child = manager.clone(db, parent.id, "7.2", actor="op")
    assert (
        manager.deletion_eligibility(db, parent.id)["reasons_msg"][0]["code"]
        == "lifecycle.delete_has_dependents"
    )
    assert manager.deletion_eligibility(db, child.id)["eligible"] is True
    manager.delete_draft(db, child.id)
    assert db.get(StrategyDraft, child.id) is None
    assert manager.deletion_eligibility(db, parent.id)["eligible"] is True
    # a draft whose content got registered is no longer deletable
    spec = load(parent.spec)
    db.add(FactoryStrategyVersion(id=spec.version_id(), strategy_id=spec.strategy_id, version_label=spec.version,
                                  status=spec.status, engine=spec.engine, instrument=spec.instrument,
                                  timeframe=spec.timeframe, spec=parent.spec, source_file="synthetic-test"))  # fmt: skip
    db.flush()
    assert (
        manager.deletion_eligibility(db, parent.id)["reasons_msg"][0]["code"]
        == "lifecycle.delete_registered"
    )
    with pytest.raises(lifecycle.VersionLifecycleError):
        manager.delete_draft(db, parent.id)
    assert (
        db.get(FactoryStrategyVersion, vid) is not None and db.get(FactoryTrial, t.id) is not None
    )


# --------------------------------------------------------------------------- append-only, chain, audit
def test_transitions_are_append_only_chained_and_audited(client: TestClient, db: Session) -> None:
    vid = make_version(db, config_dir(client))
    events = [act(db, vid, a) for a in ("disable", "enable", "archive", "restore")]
    assert [e.to_state for e in events] == ["disabled", "registered", "archived", "registered"]
    assert lifecycle.verify_lifecycle_chain(db) == {"rows": 4, "ok": True, "first_bad": None,
                                                    "head": events[-1].row_hash}  # fmt: skip
    for e in events:
        audit_row = db.get(ConfigAuditEvent, e.audit_event_id)
        assert audit_row is not None and audit_row.action == lifecycle.AUDIT_ACTION
        assert audit_row.target_id == vid and audit_row.actor_operator_id == op(db) == e.actor
    with pytest.raises(RuntimeError, match="append-only"), db.begin_nested():
        events[0].reason = "rewritten"
        db.flush()
    with pytest.raises(RuntimeError, match="append-only"), db.begin_nested():
        db.delete(events[1])
        db.flush()
    # (the database triggers of 0015: test_migrations_roundtrip.py)


# --------------------------------------------------------------------------- routes
def test_routes_need_reauth_and_record_refusals(client: TestClient) -> None:
    with ctx(client).database.session() as s:
        vid = make_version(s, config_dir(client))
        failed = make_version(s, config_dir(client))
        backtest(s, failed, "FAIL")
    listing = client.get("/api/v1/factory/manager").json()
    assert {vid, failed} <= {r["version_id"] for r in listing["versions"]}
    body = {"action": "archive", "reason": "parked"}
    assert (
        client.post(f"/api/v1/factory/lifecycle/{vid}", json=body).status_code == 403
    )  # reauth required
    ok = client.post(f"/api/v1/factory/lifecycle/{vid}", json={**body, **reauth(client)})
    assert ok.status_code == 201 and ok.json()["to"] == "archived"
    no = client.post(
        f"/api/v1/factory/lifecycle/{failed}",
        json={"action": "start_experimental_paper", "reason": "try"},
    )
    assert no.status_code == 409 and no.json()["error"] == "not_allowed"
    assert no.json()["detail_msg"]["code"] == "lifecycle.not_allowed"
    detail = client.get(f"/api/v1/factory/manager/versions/{failed}").json()
    assert detail["lifecycle"]["state"] == "qualification_failed"
    assert [a["action"] for a in detail["lifecycle"]["actions"]] == ["disable", "archive"]
    gone = client.post(f"/api/v1/factory/drafts/{vid}/delete", json={})
    assert gone.status_code == 409 and gone.json()["error"] == "delete_registered"
    draft = client.post("/api/v1/factory/drafts", json={"source_id": vid, "version": "6.1"})
    assert draft.status_code == 201 and draft.json()["deletion"]["eligible"] is True
    cmp = client.get(f"/api/v1/factory/manager/compare?ids={vid},{failed}")
    assert cmp.status_code == 200 and len(cmp.json()["versions"]) == 2
    assert client.get(f"/api/v1/factory/manager/compare?ids={vid}").status_code == 422
    deleted = client.post(f"/api/v1/factory/drafts/{draft.json()['id']}/delete", json={})
    assert deleted.status_code == 200
    with ctx(client).database.session() as s:
        actions = list(s.scalars(select(ConfigAuditEvent.action).where(
            ConfigAuditEvent.action.startswith("factory.")).order_by(ConfigAuditEvent.id)))  # fmt: skip
    assert actions == ["factory.lifecycle_transition", "factory.lifecycle_refused", "factory.lifecycle_refused",
                       "factory.draft_created", "factory.draft_deleted"]  # fmt: skip
    bulk = client.post(
        "/api/v1/factory/manager/bulk",
        json={"ids": [vid, failed], "action": "archive", "reason": "x y"},
    )
    assert bulk.status_code == 409 and [r["version_id"] for r in bulk.json()["refused"]] == [vid]


def test_get_routes_write_nothing(client: TestClient) -> None:
    with ctx(client).database.session() as s:
        vid = qualified(s, config_dir(client), "campaign-g")
    for path in ("/api/v1/factory/manager", "/api/v1/factory/manager?view=archived&state=qualification_passed",
                 f"/api/v1/factory/lifecycle/{vid}", f"/api/v1/factory/manager/versions/{vid}",
                 f"/api/v1/factory/deletion/{vid}", "/api/v1/factory/research"):  # fmt: skip
        assert client.get(path).status_code == 200, path
    with ctx(client).database.session() as s:
        assert s.scalar(select(text("count(*)")).select_from(StrategyLifecycleEvent)) == 0
        assert s.scalar(select(text("count(*)")).select_from(ConfigAuditEvent).where(
            ConfigAuditEvent.action.startswith("factory."))) == 0  # fmt: skip
    view = client.get(f"/api/v1/factory/lifecycle/{vid}").json()
    allowed = {a["action"]: a["allowed"] for a in view["actions"]}
    assert allowed == {
        "request_holdout": True,
        "start_experimental_paper": True,
        "disable": True,
        "archive": True,
    }
    assert view["derived"]["basis_msg"]["code"] == "lifecycle.basis_passed"


# --------------------------------------------------------------------------- counters reconciliation
def test_overview_counters_equal_the_records(client: TestClient, db: Session) -> None:
    """Production (2026-11-26): 23 versions, 134 chain rows, family N 270, 4 campaign rows named
    campaign-1/2/4/5. The dashboard summed the family N once per member program (3 x 270 = 810)."""
    cfg = config_dir(client)
    m5 = make_version(db, cfg)
    m15 = make_version(db, cfg, strategy_id="SF-XAU-M15-MOM-001-C07-01", timeframe="M15")
    h1 = make_version(db, cfg, strategy_id="SF-XAU-H1-MOM-001", timeframe="H1")
    for name in ("campaign-1", "campaign-2", "campaign-4", "campaign-5"):
        make_campaign(db, name, m5)
    backtest(db, m5, "FAIL", runs=15)
    backtest(db, m15, "FAIL", runs=15)
    evidence.append_trial(db, version_id=h1, dataset_id=None, kind="evidence_inherited", settings={}, result={},
                          verdict="INHERITED")  # fmt: skip
    data = overview.build(db)
    c = data["counters"]
    assert c["versions"] == len(data["versions"]) == 3
    assert (
        c["chain_rows"]
        == data["chain"]["rows"]
        == db.scalar(select(text("count(*)")).select_from(FactoryTrial))
        == 3
    )
    assert c["backtest_trials"] == len(data["backtests"]) == 2 and c["evidence_rows"] == 1
    assert c["campaigns"] == 4 and c["campaign_names"] == [
        "campaign-1",
        "campaign-2",
        "campaign-4",
        "campaign-5",
    ]
    (family,) = c["dsr_families"]
    assert family["family"] == "SF-XAU-MOM-001" and family["backtest_runs"] == 30 == c["dsr_n"]
    assert (
        sum(a["backtest_runs"] for a in data["accounting"]) == 90
    )  # the old per-program sum (3 x 30)
    assert {a["family"] for a in data["accounting"]} == {"SF-XAU-MOM-001"}
    assert c["qualified"] == 0 and c["failed"] == 2
    assert {v["lifecycle"] for v in data["versions"]} == {"qualification_failed", "registered"}


def test_one_read_of_the_history_gives_the_same_answers_for_every_program(client: TestClient, db: Session) -> None:
    """AQ #16: the overview read every version and trial again per program (56 s in production). The shared rows must change no
    answer, and the history is read a fixed number of times however many programs there are."""
    cfg = config_dir(client)
    versions = [make_version(db, cfg), make_version(db, cfg, strategy_id="SF-XAU-M15-MOM-001-C07-01", timeframe="M15"),
                make_version(db, cfg, strategy_id="SF-XAU-H1-MOM-001", timeframe="H1")]  # fmt: skip
    make_campaign(db, "campaign-1", versions[0])
    backtest(db, versions[0], "FAIL", runs=15)
    backtest(db, versions[1], "INCONCLUSIVE", runs=3)
    evidence.append_trial(db, version_id=versions[2], dataset_id=None, kind="evidence_inherited", settings={}, result={},
                          verdict="INHERITED")  # fmt: skip

    def check() -> None:
        shared = Reads.load(db)
        for v in versions:
            assert evidence.status(db, v, reads=shared) == evidence.status(db, v)
            assert lifecycle.version_state(db, v, shared) == lifecycle.version_state(db, v)
        for program in {v.strategy_id.split("-C")[0] for v in shared.versions} | {"SF-OTHER-001"}:
            assert campaigns.program_versions(db, program, shared) == campaigns.program_versions(db, program)
            assert campaigns.program_accounting(db, program, shared) == campaigns.program_accounting(db, program)
            assert campaign_results.program_history(db, program, reads=shared) == campaign_results.program_history(db, program)
        assert manager.counters(db, shared) == manager.counters(db)

    def history_reads() -> int:
        seen: list[str] = []
        listen = lambda _c, _cur, statement, *_: seen.append(statement)  # noqa: E731
        event.listen(db.get_bind(), "before_cursor_execute", listen)
        try:
            overview.build(db)
        finally:
            event.remove(db.get_bind(), "before_cursor_execute", listen)
        return sum("FROM factory_trials" in q or "FROM factory_strategy_versions" in q for q in seen)

    check()
    before = history_reads()
    for n in range(6):
        versions.append(make_version(db, cfg, strategy_id=f"SF-XAU-M5-OTHER-{n:03d}"))
        backtest(db, versions[-1], "FAIL", runs=2)
    check()
    assert history_reads() == before
