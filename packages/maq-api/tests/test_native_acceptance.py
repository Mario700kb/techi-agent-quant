"""F2 (wave-4 fusion plan): native acceptance in the lifecycle policy. SYNTHETIC fixtures only.

* the ONE policy has the gate ``native_evidence`` and the step ``native_acceptance`` (a gate) between ``validation``
  and ``paper``; the lifecycle trace shows it and, today, every version is ``unavailable`` (the interpreter EX5 is
  pending: ``ex5_sha256`` None);
* ``research.native.accepted`` is derived on read: an accepted executor whose EX5 is a ``research_executor`` entry of
  the configured allow-list (missing / unreadable = fail closed) + imported native evidence of THAT EX5 + EVERY native
  record compared with its ``docker_engine`` counterpart within the declared tolerances; a record outside the
  tolerances, without a counterpart, not comparable or malformed refuses (no cherry-picking); it never raises on
  malformed evidence and writes nothing;
* ``mark_demo_eligible`` is refused with the coded reason ``promotion.native_acceptance_missing`` (``lifecycle.check``
  and ``factory.promotion``); a qualified PAPER start / resume is refused with ``native_acceptance_missing`` while the
  risk-reducing actions keep working; experimental PAPER is unchanged.

The synthetic allow-listed fixture lives in ``native_acceptance_support`` (TEST ONLY).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from maq_api import messages
from maq_api.db.models import ResearchEvidence, StrategyLifecycleEvent
from maq_api.ea import lifecycle as ea_lifecycle
from maq_api.factory import promotion
from maq_api.research import lifecycle_policy, lifecycle_trace, native

from .native_acceptance_support import (
    SYNTHETIC_EX5,
    SYNTHETIC_EXECUTOR,
    accept_natively,
    evidence_row,
    write_allowlist,
)
from .test_ea_bridge import Env, make_env  # noqa: F401 - the EA environment fixture

LATER = datetime(2026, 12, 2, tzinfo=UTC)


def _db(client: TestClient) -> Any:
    return client.app.state.context.database  # type: ignore[attr-defined]


H8_EX5 = "2c7971f834e55402a8b020dbabfaf4c668da27d4b93f956e2ef6e3982937e191"  # H8 Rev3 functional acceptance (2026-12-11)
SHIPPED_ALLOWLIST = (
    Path(__file__).resolve().parents[3] / "config" / "research" / "ex5_allowlist.json"
)


# ---------------------------------------------------------------------------- the policy
def test_the_policy_has_the_native_evidence_gate_and_the_step_between_validation_and_paper() -> (
    None
):
    p = lifecycle_policy.policy()
    assert len(p["gates"]) == 8 and "native_evidence" in p["gates"]
    ids = [s["id"] for s in p["steps"]]
    assert ids.index("validation") + 1 == ids.index("native_acceptance") == ids.index("paper") - 1
    step = lifecycle_policy.BY_ID["native_acceptance"]
    assert step["automation"] == lifecycle_policy.GATE and step["gate"] == "native_evidence"
    assert "techi-native-vs-python/1" in step["automatic_part"]
    assert lifecycle_policy.step("native_acceptance") == {"id": "native_acceptance", "automation": "gate",
                                                          "gate": "native_evidence"}  # fmt: skip
    assert "native Windows Strategy Tester run and evidence import" in p["never_automatic"]
    trace_steps = list(lifecycle_trace.STEPS)
    assert trace_steps.index("qualification") + 1 == trace_steps.index("native_acceptance")
    assert trace_steps.index("native_acceptance") + 1 == trace_steps.index("paper")


# ---------------------------------------------------------------------------- derived acceptance
def test_the_accepted_interpreter_accepts_no_version_without_the_allowlist_and_its_own_native_evidence(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert native.SPEC_INTERPRETER.accepted and native.SPEC_INTERPRETER.ex5_sha256 == H8_EX5
    with _db(client).session() as s:
        accept_natively(
            s, "a" * 64, monkeypatch, executor=False
        )  # native rows of ANOTHER (synthetic) EX5 + a synthetic allow-list without the H8 EX5
        found = native.accepted(s, "a" * 64)
        assert found["accepted"] is False and found["status"] == "unavailable"
        assert found["reason"] == "executor_not_allow_listed" and found["lifts_lock"] is False
        monkeypatch.setitem(
            native._ALLOWLIST, "path", None
        )  # allow-list not configured: fail closed
        assert native.accepted(s, "a" * 64)["reason"] == "allowlist_unavailable"
        monkeypatch.setitem(
            native._ALLOWLIST, "path", SHIPPED_ALLOWLIST
        )  # the reviewed file lists the H8 EX5
        found = native.accepted(s, "a" * 64)
        assert (
            found["reason"] == "no_native_evidence" and found["accepted"] is False
        )  # no H8-EX5 evidence
        assert found["executors"] == [native.SPEC_INTERPRETER.name] and found["lifts_lock"] is False


def test_acceptance_needs_the_accepted_ex5_native_evidence_and_a_comparison_within_tolerance(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    v_ok, v_none, v_far, v_other = "b" * 64, "c" * 64, "d" * 64, "e" * 64
    with _db(client).session() as s:
        before = s.scalar(select(func.count()).select_from(ResearchEvidence))
        accept_natively(s, v_ok, monkeypatch)
        accept_natively(s, v_far, monkeypatch, native_net=180.0)  # 80 > max(1, 10 % of 100)
        # native evidence of ANOTHER EX5 (not the accepted executor) never counts
        s.add(evidence_row("f" * 62 + "mt", v_other, "mt5_native_tester", net=100.0, trades=40, drawdown=20.0,
                   ex5="9" * 64, imported_at=datetime(2026, 12, 2, tzinfo=UTC), session=s))  # fmt: skip
        s.flush()
        ok = native.accepted(s, v_ok)
        assert ok["accepted"] is True and ok["status"] == "accepted" and ok["reason"] is None
        assert ok["executors"] == [SYNTHETIC_EXECUTOR]
        assert [c["verdict"] for c in ok["comparisons"]] == ["within_tolerance"]
        assert native.accepted(s, v_none)["reason"] == "no_native_evidence"
        assert native.accepted(s, v_other)["reason"] == "no_native_evidence"
        far = native.accepted(s, v_far)
        assert far["accepted"] is False and far["status"] == "outside_tolerance"
        # an allow-list that does not list the executor's EX5 refuses
        assert (
            native.accepted(s, v_ok, allowlist=frozenset({"0" * 64}))["reason"]
            == "executor_not_allow_listed"
        )
        assert native.accepted(s, v_ok, allowlist=frozenset({SYNTHETIC_EX5}))["accepted"] is True
        # one record outside the tolerances refuses even next to one within (no cherry-picking)
        accept_natively(s, v_ok, monkeypatch, native_net=300.0)
        assert native.accepted(s, v_ok)["status"] == "outside_tolerance"
        assert (
            s.scalar(select(func.count()).select_from(ResearchEvidence)) == before + 7
        )  # only the fixture rows


def test_native_evidence_without_a_python_counterpart_is_unavailable(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _db(client).session() as s:
        accept_natively(s, "1" * 64, monkeypatch, evidence=False)
        s.add(evidence_row("2" * 62 + "mt", "1" * 64, "mt5_native_tester", net=100.0, trades=40, drawdown=20.0,
                   ex5=SYNTHETIC_EX5, imported_at=datetime(2026, 12, 2, tzinfo=UTC), session=s))  # fmt: skip
        s.flush()
        found = native.accepted(s, "1" * 64)
        assert found["accepted"] is False and found["reason"] == "no_comparable_python_evidence"


# ---------------------------------------------------------------------------- promotion and the EA
def test_mark_demo_eligible_is_refused_with_a_coded_reason_without_native_acceptance(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _db(client).session() as s:
        with pytest.raises(promotion.PromotionError) as refused:
            promotion._require_native(s, "3" * 64)
        assert refused.value.code == "native_acceptance_missing" and refused.value.status == 409
        assert refused.value.message == messages.ref("promotion.native_acceptance_missing", acceptance="unavailable",
                                                     reason="allowlist_unavailable")  # fmt: skip
        monkeypatch.setitem(
            native._ALLOWLIST, "path", SHIPPED_ALLOWLIST
        )  # the accepted H8 EX5 alone: still refused
        with pytest.raises(promotion.PromotionError) as refused:
            promotion._require_native(s, "3" * 64)
        assert refused.value.message == messages.ref("promotion.native_acceptance_missing", acceptance="unavailable",
                                                     reason="no_native_evidence")  # fmt: skip
        accept_natively(s, "3" * 64, monkeypatch)
        promotion._require_native(s, "3" * 64)  # the synthetic allow-listed fixture: accepted
        assert promotion.native_acceptance(s, "3" * 64)["accepted"] is True


def test_a_qualified_paper_start_needs_native_acceptance_experimental_is_unchanged(
    make_env: Callable[..., Env],  # noqa: F811 - the EA environment fixture (imported above)
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = make_env()
    env.portfolio()
    env.portfolio("qual-1", kind="qualified_paper")
    ea_lifecycle.set_provider(lambda _db, _v: "qualified_paper_eligible")
    try:
        assert env.assign("qual-1").status_code == 201  # the assignment itself is unchanged
        refused = env.control("start", "qual-1", reauth=True)
        assert refused.status_code == 409 and refused.json()["error"] == "native_acceptance_missing"
        assert "native_acceptance:unavailable" in refused.json()["reasons"]
        assert not (env.files / "manifests" / "qual-1.json").exists()
        assert env.assign().status_code == 201
        assert (
            env.control("start", reauth=True).status_code == 200
        )  # experimental PAPER: no native rule
        with env.ctx.database.session() as s:
            accept_natively(s, env.version_id, monkeypatch)
        assert env.control("start", "qual-1", reauth=True).status_code == 200
    finally:
        ea_lifecycle.set_provider(None)


# ---------------------------------------------------------------------------- the trace
def test_the_trace_shows_native_acceptance_unavailable_and_writes_nothing(
    make_env: Callable[..., Env],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = make_env()
    with env.ctx.database.session() as s:
        events = s.scalar(select(func.count()).select_from(StrategyLifecycleEvent))
        t = lifecycle_trace.trace(s, env.version_id)
        assert [x["id"] for x in t["steps"]] == list(lifecycle_trace.STEPS)
        assert t["by_step"]["native_acceptance"] == "unavailable"
        assert t["current_step"] != "native_acceptance"  # not on the formal PAPER path
        step = next(x for x in t["steps"] if x["id"] == "native_acceptance")
        assert step["automation"] == "gate" and step["gate"] == "native_evidence"
        assert step["detail"]["reason"] == "allowlist_unavailable"
        assert t["native_acceptance"]["accepted"] is False and t["promotes"] is False
        accept_natively(s, env.version_id, monkeypatch)
        assert lifecycle_trace.trace(s, env.version_id)["by_step"]["native_acceptance"] == "done"
        assert s.scalar(select(func.count()).select_from(StrategyLifecycleEvent)) == events
        assert lifecycle_trace.trace(s, "0" * 64)["by_step"]["native_acceptance"] == "unavailable"


# ---------------------------------------------------------------------------- F2 QA: allow-list, cherry-picking, malformed
def test_the_configured_allow_list_is_required_and_fails_closed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    v = "4" * 64
    assert (
        native._ALLOWLIST["path"] is None
    )  # the test settings configure none (create_app binds the setting)
    with _db(client).session() as s:
        accept_natively(s, v, monkeypatch, allowlist=False)
        assert native.accepted(s, v)["reason"] == "allowlist_unavailable"  # not configured
        monkeypatch.setitem(native._ALLOWLIST, "path", tmp_path / "missing.json")
        assert native.accepted(s, v)["reason"] == "allowlist_unavailable"  # unreadable
        (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
        monkeypatch.setitem(native._ALLOWLIST, "path", tmp_path / "broken.json")
        assert native.accepted(s, v)["reason"] == "allowlist_unavailable"  # invalid
        research = write_allowlist(
            tmp_path / "research.json", role="research"
        )  # not a research_executor entry
        monkeypatch.setitem(native._ALLOWLIST, "path", research)
        assert native.accepted(s, v)["reason"] == "executor_not_allow_listed"
        other = write_allowlist(tmp_path / "other.json", ex5="7" * 64)
        monkeypatch.setitem(native._ALLOWLIST, "path", other)
        assert native.accepted(s, v)["reason"] == "executor_not_allow_listed"
        good = write_allowlist(tmp_path / "good.json")
        monkeypatch.setitem(native._ALLOWLIST, "path", good)
        assert native.accepted(s, v)["accepted"] is True
        # the production callers read the configured file too
        monkeypatch.setitem(native._ALLOWLIST, "path", None)
        assert promotion.native_acceptance(s, v)["reason"] == "allowlist_unavailable"
        assert lifecycle_trace.trace(s, v)["by_step"]["native_acceptance"] == "unavailable"


def test_every_native_record_must_compare_within_tolerance(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A native record without a docker counterpart, or not comparable, refuses next to one within tolerance."""
    v_gap, v_nc = "5" * 64, "6" * 64
    with _db(client).session() as s:
        accept_natively(s, v_gap, monkeypatch)
        assert native.accepted(s, v_gap)["accepted"] is True
        s.add(evidence_row("8" * 62 + "mt", v_gap, "mt5_native_tester", net=100.0, trades=40, drawdown=20.0,
                           ex5=SYNTHETIC_EX5, imported_at=LATER, session=s,
                           window=datetime(2025, 1, 6, tzinfo=UTC)))  # fmt: skip
        s.flush()
        gap = native.accepted(s, v_gap)
        assert gap["accepted"] is False and gap["reason"] == "no_comparable_python_evidence"
        assert sorted(c["verdict"] for c in gap["comparisons"]) == [
            "no_counterpart",
            "within_tolerance",
        ]
        accept_natively(s, v_nc, monkeypatch)
        s.add(evidence_row("9" * 62 + "mt", v_nc, "mt5_native_tester", net=100.0, trades=40, drawdown=None,
                           ex5=SYNTHETIC_EX5, imported_at=LATER, session=s))  # fmt: skip
        s.flush()
        nc = native.accepted(s, v_nc)
        assert nc["accepted"] is False and nc["reason"] == "not_comparable"


def test_malformed_metrics_are_unavailable_and_never_raise(
    make_env: Callable[..., Env],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = make_env()
    v = env.version_id
    with env.ctx.database.session() as s:
        accept_natively(s, v, monkeypatch, evidence=False)
        s.add(evidence_row("a1" * 31 + "py", v, "docker_engine", net=100.0, trades=40, drawdown=20.0, ex5=None,
                           imported_at=LATER, session=s))  # fmt: skip
        s.add(evidence_row("b1" * 31 + "mt", v, "mt5_native_tester", net=100.0, trades=40, drawdown="not a number",
                           ex5=SYNTHETIC_EX5, imported_at=LATER, session=s))  # fmt: skip
        s.flush()
        found = native.accepted(s, v)
        assert found["accepted"] is False and found["reason"] == "malformed_evidence"
        row = s.get(ResearchEvidence, "b1" * 31 + "mt")
        assert row is not None
        row.metrics = ["not", "a", "mapping"]  # (session only, never committed)
        assert native._as_manifest(row)["metrics"]["max_drawdown"] is None
        s.rollback()

        def broken(*_: Any, **__: Any) -> dict[str, Any]:
            raise RuntimeError("unreadable acceptance")

        monkeypatch.setattr(native, "accepted", broken)  # a GET trace never fails on the acceptance
        step = next(
            x for x in lifecycle_trace.trace(s, v)["steps"] if x["id"] == "native_acceptance"
        )
        assert step["status"] == "unavailable" and step["detail"]["reason"] == "unreadable"


def test_a_qualified_resume_needs_native_acceptance_risk_reducing_actions_do_not(
    make_env: Callable[..., Env],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = make_env()
    env.portfolio("qual-1", kind="qualified_paper")
    ea_lifecycle.set_provider(lambda _db, _v: "qualified_paper_eligible")
    try:
        with env.ctx.database.session() as s:
            accept_natively(s, env.version_id, monkeypatch)
        assert env.assign("qual-1").status_code == 201
        assert env.control("start", "qual-1", reauth=True).status_code == 200
        assert env.control("pause", "qual-1").status_code == 200
        monkeypatch.delitem(native.NATIVE_EXECUTORS, SYNTHETIC_EXECUTOR)  # the acceptance is gone
        resume = env.control("resume", "qual-1", reauth=True)
        assert resume.status_code == 409 and resume.json()["error"] == "native_acceptance_missing"
        assert env.control("stop", "qual-1").status_code == 200  # risk-reducing: never needs it
        assert env.control("emergency_stop", "qual-1").status_code == 200
    finally:
        ea_lifecycle.set_provider(None)
