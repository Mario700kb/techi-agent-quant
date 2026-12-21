"""Workstream 3: the automatic lifecycle (``techi-lifecycle-policy/1``) inside the existing research orchestrator.

Synthetic data and mocked gates only; no paid call, no broker, no production write. The automation creates and
starts only the zero-AI linked campaigns (recovery, robustness resumption on a compatible registered dataset) of a
FINISHED, opted-in campaign; it never creates a continuation and never touches the hold-out, promotion, PAPER / DEMO
or a lock. A campaign without the recorded opt-in behaves exactly as before."""

from __future__ import annotations

import ast
import inspect
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from maq_api.db.models import ResearchEvidence, ResearchJob, StrategyLifecycleEvent
from maq_api.factory import lifecycle
from maq_api.research import campaigns, lifecycle_policy, lifecycle_trace
from maq_api.services import config_versions as cv

from .test_research_campaigns import _body, _ctx, _drive, _start, _state, _tick, _work, lab  # noqa: F401
from .test_research_h9 import _ack, _all_pass, _register_substitute, _robustness_incompatible
from .test_research_rc2_corrective import GAP_ERROR, _work_failing

NO_ROBUSTNESS = {"enabled": False, "dataset": None}


def _advance(client: TestClient, lab: dict[str, Any], key: str) -> list[str]:  # noqa: F811
    with _ctx(client).database.session() as db:
        return lifecycle_policy.advance(db, key, store=lab["store"])


def _finish_failing(client: TestClient, lab: dict[str, Any], key: str, bad: str) -> dict[str, Any]:  # noqa: F811
    """Drive a campaign to its end with ``bad`` failing technically (a non-infrastructure engine error: no retry)."""
    for _ in range(8):
        _tick(client, lab, key)
        _work_failing(client, lab, {bad})
        if _state(client, key)["status"] in campaigns.TERMINAL:
            break
    state = _state(client, key)
    assert state["status"] == "completed" and state["outcome"]["evaluation"] == "completed_with_technical_errors"
    return state


def _versions(client: TestClient, key: str) -> int:
    with _ctx(client).database.session() as db:
        return cv.latest_version(db, campaigns.KIND, key)


def _keys(client: TestClient) -> list[str]:
    with _ctx(client).database.session() as db:
        return [str(d["key"]) for d in cv.documents(db, campaigns.KIND)]


def _summary(client: TestClient, lab: dict[str, Any], key: str) -> dict[str, Any]:  # noqa: F811
    with _ctx(client).database.session() as db:
        return campaigns.summary(db, key, lab["store"].index())


# ---------------------------------------------------------------------------- the policy
def test_one_policy_classifies_every_step_and_keeps_the_protected_gates() -> None:
    p = lifecycle_policy.policy()
    assert p["format"] == lifecycle_policy.FORMAT == "techi-lifecycle-policy/1" and p["default_automatic"] is True
    ids = [s["id"] for s in p["steps"]]
    assert set(lifecycle_trace.STEPS) <= set(ids)  # the trace's ten steps + the linked records
    assert {"recovery", "robustness_resumption", "continuation", "validation"} <= set(ids)
    for s in p["steps"]:
        assert s["automation"] in ("automatic", "gate")
        assert (s["gate"] is None) == (s["automation"] == "automatic") and (s["gate"] is None or s["gate"] in p["gates"])
    gate = {s["id"]: s["gate"] for s in p["steps"]}
    assert gate["campaign"] == "operator_start" and gate["continuation"] == "operator_ai_budget"
    assert gate["qualification"] == gate["validation"] == "protected_validation"
    assert gate["paper"] == gate["demo"] == "promotion_approval"
    assert lifecycle_policy.step("unknown")["automation"] == "gate"  # fail closed


def test_the_automation_calls_no_gate_function() -> None:
    """Static check: the module imports nothing from the factory, the brokers or the safety locks and calls no
    continuation, hold-out, promotion, PAPER or AI function."""
    tree = ast.parse(inspect.getsource(lifecycle_policy))
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {
        a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}  # fmt: skip
    assert imported <= {"__future__", "hashlib", "re", "collections.abc", "datetime", "typing", "sqlalchemy.orm",
                        "maq_api.services", "maq_api.research"}  # fmt: skip
    called = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    for forbidden in ("create_continuation", "continuation_body", "ai_step", "ai_loop", "paid_completion",
                      "transition_version", "evaluate_holdout", "request_approval", "decide", "enroll", "act"):  # fmt: skip
        assert forbidden not in called
    assert called & {"recovery_body", "robustness_body", "create", "_write"} == {"recovery_body", "robustness_body",
                                                                                  "create", "_write"}  # fmt: skip


# ---------------------------------------------------------------------------- opt-in and the old behaviour
def test_new_campaigns_record_the_default_and_an_explicit_choice(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    with _ctx(client).database.session() as db:
        on = campaigns.create(db, lab["actor"], _body(lab))["content"]
        off = campaigns.create(db, lab["actor"], _body(lab, lifecycle={"automatic": False}))["content"]
    assert on["lifecycle"] == {"automatic": True, "policy": lifecycle_policy.FORMAT}
    assert off["lifecycle"] == {"automatic": False, "policy": lifecycle_policy.FORMAT}
    assert lifecycle_policy.automatic(on) and not lifecycle_policy.automatic(off)


@pytest.mark.parametrize("forged", [
    {"automatic": True, "inherited_from": "rc-0001"},  # only the server links a child
    {"automatic": "yes"}, {"automatic": True, "skip_gates": True}, {"automatic": True, "policy": "other/9"},
    {"policy": lifecycle_policy.FORMAT}, "on", ["automatic"],
])  # fmt: skip
def test_a_forged_lifecycle_field_is_refused(client: TestClient, lab: dict[str, Any], forged: Any) -> None:  # noqa: F811
    with _ctx(client).database.session() as db, pytest.raises(cv.VersionError) as refused:
        campaigns.create(db, lab["actor"], _body(lab, lifecycle=forged))
    assert refused.value.code == "invalid_campaign" and refused.value.field == "lifecycle"


def test_a_forged_field_in_a_later_version_is_refused_by_the_validation(client: TestClient,
                                                                       lab: dict[str, Any]) -> None:  # noqa: F811  # fmt: skip
    key = _start(client, lab)
    with _ctx(client).database.session() as db:
        version, content = campaigns.latest(db, key)
        for bad in ({**content["lifecycle"], "promote": True}, {**content["lifecycle"], "inherited_from": "x"}):
            with pytest.raises(cv.VersionError, match="lifecycle"):
                campaigns._write(db, lab["actor"], key, {**content, "lifecycle": bad}, "forged", version)


def test_without_the_recorded_field_nothing_is_ever_advanced(client: TestClient, lab: dict[str, Any],  # noqa: F811
                                                             monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    """A campaign recorded before the policy (no ``lifecycle`` field, as rc-0021): exactly the earlier behaviour."""
    with monkeypatch.context() as m:
        m.setattr(lifecycle_policy, "recorded", lambda *a, **k: None)
        key = _start(client, lab, robustness=NO_ROBUSTNESS)
    assert "lifecycle" not in _state(client, key)
    _finish_failing(client, lab, key, lab["versions"][1])
    before, keys = _versions(client, key), _keys(client)
    for _ in range(3):
        assert _advance(client, lab, key) == []
    assert _versions(client, key) == before and _keys(client) == keys  # not even an event
    view = _summary(client, lab, key)
    assert view["recoverable"] == 2 and view["recovered_by"] is None  # the operator button stays as before
    lv = view["lifecycle_view"]
    assert lv["automatic"] is False and lv["recorded"] is False and lv["next"]["kind"] == "operator"
    assert lv["next"]["step"] == "recovery"


def test_an_opted_out_campaign_and_its_manual_children_stay_manual(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    key = _start(client, lab, robustness=NO_ROBUSTNESS, lifecycle={"automatic": False})
    _finish_failing(client, lab, key, lab["versions"][1])
    assert _advance(client, lab, key) == []
    index = lab["store"].index()
    with _ctx(client).database.session() as db:
        body = campaigns.recovery_body(db, key, index)
        body["lifecycle"] = {"automatic": True, "policy": lifecycle_policy.FORMAT}  # never taken from a body
        child = str(campaigns.create(db, lab["actor"], body, linked=True)["key"])
    content = _state(client, child)
    assert "lifecycle" not in content and content["status"] == "draft"  # the operator starts it, as before


# ---------------------------------------------------------------------------- automatic recovery
def test_recovery_is_created_and_started_once_and_bounded(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    bad = lab["versions"][1]
    key = _start(client, lab, robustness=NO_ROBUSTNESS)
    _finish_failing(client, lab, key, bad)
    done = _advance(client, lab, key)
    assert len(done) == 1 and done[0].startswith("recovery:rc-")
    child = done[0].split(":", 1)[1]
    parent = _state(client, key)
    auto = [e for e in parent["events"] if e["event"] == lifecycle_policy.EVENT]
    assert len(auto) == 1 and auto[0]["actor"] == "research-orchestrator" and auto[0]["created"] == child
    assert auto[0]["policy"] == lifecycle_policy.FORMAT and auto[0]["authorized_by"] == lab["actor"]
    assert parent["events"][-1]["event"] == lifecycle_policy.SETTLED and parent["events"][-1]["final"] is True
    c = _state(client, child)
    assert c["status"] == "running" and c["recovery"]["of"] == key and c["recovery"]["attempt"] == 2
    assert c["lifecycle"] == {"automatic": True, "policy": lifecycle_policy.FORMAT, "inherited_from": key}
    assert c["limits"]["max_ai_usd"] == 0.0 and c["limits"]["max_generated"] == 0 and c["generation"] is None
    start = next(e for e in c["events"] if e["event"] == "start")
    assert start["actor"] == "research-orchestrator" and start["automatic"] == "recovery" and start["of"] == key
    # idempotent: repeated calls never create a second one
    for _ in range(3):
        assert _advance(client, lab, key) == []
    view = _summary(client, lab, key)
    assert view["recovered_by"] == child and view["lifecycle_view"]["automatic"] is True
    assert view["next_action"] is None  # F5: recovered automatically, nothing for the operator
    kids = view["lifecycle_view"]["children"]  # F25: the linked child with its stage and cost ceilings
    assert [(k["key"], k["relation"], k["status"], k["automatic"], k["zero_ai"], k["max_ai_usd"]) for k in kids] \
        == [(child, "recovery", "running", True, True, 0.0)] and kids[0]["max_backtests"] > 0  # fmt: skip
    assert view["lifecycle_view"]["max_automatic_recoveries"] == lifecycle_policy.MAX_AUTOMATIC_RECOVERIES
    # the child runs by the ordinary tick, fails again, and recovers once more (attempt 3) ...
    _finish_failing(client, lab, child, bad)
    second = _advance(client, lab, child)
    assert len(second) == 1 and second[0].startswith("recovery:")
    third = second[0].split(":", 1)[1]
    assert _state(client, third)["recovery"]["attempt"] == 3
    _finish_failing(client, lab, third, bad)
    # ... and then stops: the cap is an operator gate, never a loop
    keys = _keys(client)
    assert _summary(client, lab, third)["next_action"] is None  # F5: the orchestrator decides first
    assert _advance(client, lab, third) == ["settled"]
    assert _keys(client) == keys and _advance(client, lab, third) == []
    na = _summary(client, lab, third)["next_action"]  # F5: then the operator_recovery gate is the one action
    assert na["action"] == "recovery" and na["kind"] == "gate" and na["gate"] == "operator_recovery"
    last = _state(client, third)["events"][-1]
    assert last["event"] == lifecycle_policy.SETTLED
    assert last["waiting"][0]["step"] == "recovery" and last["waiting"][0]["gate"] == "operator_recovery"
    assert _summary(client, lab, third)["lifecycle_view"]["next"]["gate"] == "operator_recovery"
    with _ctx(client).database.session() as db:
        assert all(not (campaigns.latest(db, k)[1].get("ai")) for k in _keys(client))  # no AI request anywhere


def test_the_automation_never_changes_the_methodology(client: TestClient, lab: dict[str, Any],  # noqa: F811
                                                     monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    """WA-1 design R: an opted-in campaign recorded before the gap policy (legacy evaluation) is recovered
    automatically with its OWN evaluation; only the operator-created body carries a ``methodology_change``."""
    from maq_api.research import jobs

    bad = lab["versions"][1]
    with monkeypatch.context() as m:
        m.setattr(campaigns, "recorded_evaluation", lambda spec, linked: None)
        key = _start(client, lab, robustness=NO_ROBUSTNESS)
    assert "evaluation" not in _state(client, key) and lifecycle_policy.automatic(
        _state(client, key)
    )
    _finish_failing(client, lab, key, bad)
    done = _advance(client, lab, key)
    assert len(done) == 1 and done[0].startswith("recovery:")
    child = done[0].split(":", 1)[1]
    c = _state(client, child)
    assert "evaluation" not in c and "methodology_change" not in c and c["status"] == "running"
    with _ctx(client).database.session() as db:
        before = {j.id for j in db.scalars(select(ResearchJob))}
    _tick(client, lab, child)
    with _ctx(client).database.session() as db:
        new = [j.spec for j in db.scalars(select(ResearchJob)) if j.id not in before]
    assert len(new) == 2 and all(s["attempt"] == 2 and "gap_policy" not in s for s in new)
    # a new campaign's automatic child keeps the current policy (inherited, never changed)
    key2 = _start(client, lab, robustness=NO_ROBUSTNESS)
    _finish_failing(client, lab, key2, bad)
    child2 = _advance(client, lab, key2)[0].split(":", 1)[1]
    c2 = _state(client, child2)
    assert (
        c2["evaluation"] == {"gap_policy": jobs.GAP_POLICY_CURRENT}
        and "methodology_change" not in c2
    )
    # structurally: the policy builds the linked bodies without a gap policy (positional arguments only)
    tree = ast.parse(inspect.getsource(lifecycle_policy))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr in ("recovery_body", "robustness_body", "create_recovery", "create_robustness")]  # fmt: skip
    assert {n.func.attr for n in calls} == {"recovery_body", "robustness_body"}  # type: ignore[attr-defined]
    for n in calls:
        assert not n.keywords and len(n.args) == (3 if n.func.attr == "recovery_body" else 4)  # type: ignore[attr-defined]


def test_a_conflict_rolls_back_the_child_and_the_next_call_retries(client: TestClient, lab: dict[str, Any],  # noqa: F811
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    key = _start(client, lab, robustness=NO_ROBUSTNESS)
    _finish_failing(client, lab, key, lab["versions"][1])
    keys, before = _keys(client), _versions(client, key)
    real = campaigns._write

    def racing(session: Any, actor: str, k: str, content: dict[str, Any], note: str,
               base_version: int | None = None) -> dict[str, Any]:  # fmt: skip
        if k == key:
            raise cv.VersionError(409, "version_conflict", "changed meanwhile")
        return real(session, actor, k, content, note, base_version)

    with monkeypatch.context() as m:
        m.setattr(campaigns, "_write", racing)
        assert _advance(client, lab, key) == ["conflict"]
    assert _keys(client) == keys and _versions(client, key) == before  # the child was rolled back with the step
    assert len(_advance(client, lab, key)) == 1 and len(_keys(client)) == len(keys) + 1
    assert _advance(client, lab, key) == [] and len(_keys(client)) == len(keys) + 1


def test_running_and_cancelled_campaigns_are_never_advanced(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    key = _start(client, lab, robustness=NO_ROBUSTNESS)
    _tick(client, lab, key)
    before = _versions(client, key)
    assert _advance(client, lab, key) == [] and _versions(client, key) == before  # the tick owns a running campaign
    with _ctx(client).database.session() as db:
        campaigns.act(db, lab["actor"], key, "cancel")
    assert _advance(client, lab, key) == []


# ---------------------------------------------------------------------------- automatic robustness resumption
def test_robustness_resumes_automatically_only_on_a_compatible_registered_dataset(
        client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811  # fmt: skip
    _all_pass(monkeypatch)
    _robustness_incompatible(monkeypatch, lab)
    key = _start(client, lab, robustness=_ack(lab))
    parent = _drive(client, lab, key)
    assert parent["status"] == "completed"
    keys = _keys(client)
    assert _advance(client, lab, key) == ["settled"]  # no compatible dataset: waits, creates nothing
    settled = _state(client, key)["events"][-1]
    assert settled["final"] is False and settled["waiting"][0]["gate"] == "dataset_admission"
    assert _advance(client, lab, key) == [] and _keys(client) == keys  # looked at again only when datasets change
    view = _summary(client, lab, key)
    lv = view["lifecycle_view"]
    assert lv["next"] == {"kind": "gate", "step": "robustness_resumption", "gate": "dataset_admission",
                          "detail": "no compatible registered dataset"}  # fmt: skip
    na = view["next_action"]  # F5: a host command (dataset registration), never a dashboard write
    assert na["action"] == "dataset_admission" and na["performed_by"] == "host_command" and na["path"] is None
    substitute = _register_substitute(client, lab)
    done = _advance(client, lab, key)
    assert len(done) == 1 and done[0].startswith("robustness_resumption:")
    child = done[0].split(":", 1)[1]
    c = _state(client, child)
    assert c["status"] == "running" and c["robustness"]["substitution"]["to"] == substitute
    assert c["lifecycle"]["inherited_from"] == key and c["limits"]["max_ai_usd"] == 0.0
    assert _advance(client, lab, key) == []
    jobs_before = _count_jobs(client)
    done_child = _drive(client, lab, child)
    assert done_child["status"] == "completed" and _count_jobs(client) - jobs_before == 4  # robustness only
    for v in done_child["outcome"]["evaluations"].values():
        assert v["stages"]["robustness"]["status"] == "pass"
    # (c) lifecycle integrity: reused development evidence vs the robustness runs this campaign executed (on read)
    cv_ = _summary(client, lab, child)
    for e in cv_["evaluations"].values():
        assert {(r["evidence_origin"], r.get("inherited_from")) for r in e["stages"]["development"]["runs"]} == {
            ("inherited", key)}
        assert {r["evidence_origin"] for r in e["stages"]["robustness"]["runs"]} == {"this_campaign"}
        assert all("inherited_from" not in r for r in e["stages"]["robustness"]["runs"])
    assert cv_["evidence_provenance"] == {"new": 4, "inherited": 4, "by_campaign": {key: 4}}
    assert "evidence_origin" not in json.dumps(done_child["outcome"])  # derived on read, never recorded
    root = _summary(client, lab, key)["evidence_provenance"]
    assert root["inherited"] == 0 and root["new"] > 0
    # (d) the resumption never offers the dataset it substituted (nor its own) for another resumption
    with _ctx(client).database.session() as db:
        offered = {d["sha256"] for d in campaigns.robustness_datasets(db, done_child, lab["versions"])}
    assert substitute not in offered and lab["rob"] not in offered
    with _ctx(client).database.session() as db:  # the compatible substitute is offered only while it never ran
        other = {**done_child, "robustness": {"enabled": True, "dataset": "f" * 64}}
        assert substitute in {d["sha256"] for d in campaigns.robustness_datasets(db, other, lab["versions"])}
        ran = {**done_child, "robustness": {"enabled": True, "dataset": "f" * 64, "substitution": {"from": substitute}}}
        assert substitute not in {d["sha256"] for d in campaigns.robustness_datasets(db, ran, lab["versions"])}
    # the resumption's own robustness is never resumed again automatically (no chain of substitutions)
    assert _advance(client, lab, child) == ["settled"] and _advance(client, lab, child) == []
    assert _state(client, key)["outcome"] == parent["outcome"]  # the parent's record is never rewritten


def _count_jobs(client: TestClient) -> int:
    with _ctx(client).database.session() as db:
        return int(db.scalar(select(func.count()).select_from(ResearchJob)) or 0)


# ---------------------------------------------------------------------------- gates never touched
def test_continuation_is_always_an_operator_gate() -> None:
    content = {"status": "completed", "generation": {"templates": ["t"]}, "events": [],
               "lifecycle": {"automatic": True, "policy": lifecycle_policy.FORMAT}}  # fmt: skip
    view = lifecycle_policy.campaign_view(content, {"recoverable": 0, "recovered_by": None, "continued_by": None,
                                                    "robustness_resumption": None})  # fmt: skip
    assert view["next"] == {"kind": "gate", "step": "continuation", "gate": "operator_ai_budget",
                            "detail": "Continue Research needs a new model and AI budget"}  # fmt: skip


def test_promotion_holdout_paper_and_locks_are_never_touched(client: TestClient, lab: dict[str, Any],  # noqa: F811
                                                            monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from maq_api.factory import holdout, promotion

    def boom(*a: Any, **k: Any) -> Any:
        raise AssertionError("a gate function was called")

    for module, names in ((campaigns, ("create_continuation", "continuation_body", "ai_step")),
                          (lifecycle, ("transition_version",)),
                          (promotion, ("request_approval", "decide")),
                          (holdout, ("evaluate", "guard"))):  # fmt: skip
        for name in names:
            monkeypatch.setattr(module, name, boom)
    _all_pass(monkeypatch)
    key = _start(client, lab, robustness=NO_ROBUSTNESS)
    _finish_failing(client, lab, key, lab["versions"][1])
    states = {}
    with _ctx(client).database.session() as db:
        states = {v: lifecycle.lifecycle_state(v, db) for v in lab["versions"]}
    for _ in range(3):
        _advance(client, lab, key)
    with _ctx(client).database.session() as db:
        assert db.scalar(select(func.count()).select_from(StrategyLifecycleEvent)) == 0
        assert {v: lifecycle.lifecycle_state(v, db) for v in lab["versions"]} == states
    from maq_core import safety

    assert safety.BROKER_WRITES_LOCKED is True


# ---------------------------------------------------------------------------- the worker loop and the trace
def test_the_worker_loop_advances_finished_campaigns_next_to_the_tick(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    from .test_research_launcher import ROOT, load

    worker = load(ROOT / "deploy" / "research-worker" / "research_worker.py", "techi_research_worker_w3")
    root: Path = lab["store"].root
    key = _start(client, lab, robustness=NO_ROBUSTNESS)
    bad = lab["versions"][1]
    for _ in range(8):
        (root / "index.json").write_text(json.dumps(lab["store"].index()))
        worker.lifecycle_tick(_ctx(client).database, root)
        _work_failing(client, lab, {bad})
        if _state(client, key)["status"] in campaigns.TERMINAL:
            break
    assert _state(client, key)["status"] == "completed"
    # the same pass that completed the campaign advanced it: the recovery was created and started
    child = next(k for k in _keys(client) if k != key)
    assert _state(client, child)["status"] == "running" and _state(client, child)["recovery"]["of"] == key
    worker.lifecycle_tick(_ctx(client).database, root)  # repeated: nothing new; the child is ticked like any other
    assert _keys(client) == [key, child]
    with _ctx(client).database.session() as db:
        queued = list(db.scalars(select(ResearchJob).where(ResearchJob.state == "queued")))
    assert queued and all(j.spec.get("attempt") == 2 for j in queued)


def test_the_worker_loop_reads_an_idle_campaign_again_only_after_a_change(client: TestClient, lab: dict[str, Any],  # noqa: F811
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """Network fix 2026-12-21: a finished, settled campaign is not re-read on every pass; a new version or a change
    of the registered datasets makes the next pass read it (and advance it) exactly as before."""
    from .test_research_launcher import ROOT, load

    worker = load(ROOT / "deploy" / "research-worker" / "research_worker.py", "techi_research_worker_idle")
    root: Path = lab["store"].root
    reads: list[str] = []
    original = campaigns.latest

    def counted(session: Any, k: str) -> Any:
        reads.append(k)
        return original(session, k)

    monkeypatch.setattr(campaigns, "latest", counted)
    key = _start(client, lab, robustness=NO_ROBUSTNESS)
    for _ in range(8):
        (root / "index.json").write_text(json.dumps(lab["store"].index()))
        running = _state(client, key)["status"] == "running"
        reads.clear()
        worker.lifecycle_tick(_ctx(client).database, root)
        if running:  # a running campaign is read and ticked on every pass, never skipped
            assert key in reads and key not in worker._IDLE
        _work(client, lab)
        if _state(client, key)["status"] in campaigns.TERMINAL:
            break
    assert _state(client, key)["status"] == "completed"
    worker.lifecycle_tick(_ctx(client).database, root)  # settles (or finds settled): a new version may be written
    worker.lifecycle_tick(_ctx(client).database, root)
    reads.clear()
    worker.lifecycle_tick(_ctx(client).database, root)
    assert key not in reads  # nothing changed: the content is not read again
    with _ctx(client).database.session() as db:
        assert worker._IDLE[key][0] == cv.latest_version(db, campaigns.KIND, key)
    monkeypatch.setattr(lifecycle_policy, "datasets_fingerprint", lambda session: "changed-datasets")
    reads.clear()
    worker.lifecycle_tick(_ctx(client).database, root)
    assert key in reads  # the registered datasets changed: read and judged again
    reads.clear()
    worker.lifecycle_tick(_ctx(client).database, root)
    assert key not in reads
    # a new version (any writer: operator, API, AI step) makes the next pass read it again
    with _ctx(client).database.session() as db:
        version, content = original(db, key)
        actor = str(cv.get_version(db, campaigns.KIND, key, 1).created_by)
        campaigns._write(db, actor, key, {**content, "events": [*content["events"], {
            "at": "2026-12-21T12:00:00+00:00", "event": "test_note", "actor": actor}]}, "test", version)
        db.commit()
    reads.clear()
    worker.lifecycle_tick(_ctx(client).database, root)
    assert key in reads


def test_the_trace_names_automation_gates_and_the_next_step(client: TestClient, lab: dict[str, Any],  # noqa: F811
                                                            monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    _all_pass(monkeypatch)
    key = _start(client, lab)
    _drive(client, lab, key)
    version = lab["versions"][0]
    with _ctx(client).database.session() as db:
        t = lifecycle_trace.trace(db, version)
    by = {s["id"]: s for s in t["steps"]}
    assert by["development"]["automation"] == "automatic" and by["development"]["gate"] is None
    assert by["qualification"]["automation"] == "gate" and by["qualification"]["gate"] == "protected_validation"
    assert by["paper"]["gate"] == "promotion_approval" and by["campaign"]["gate"] == "operator_start"
    auto = t["automation"]
    assert auto["policy"] == lifecycle_policy.FORMAT and auto["automatic"] is True
    assert auto["next"] == {"kind": "gate", "step": "qualification", "gate": "protected_validation"}
    assert {x["id"] for x in auto["linked"]} == {"recovery", "robustness_resumption", "continuation", "validation"}
    assert t["read_only"] is True and t["promotes"] is False


# ---------------------------------------------------------------------------- F5: one next action, lineage names
def test_next_action_is_one_operator_action_or_none(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    """F5: derived from the lifecycle view: start a draft, resume a paused campaign, nothing while running or cancelled."""
    with _ctx(client).database.session() as db:
        draft = str(campaigns.create(db, lab["actor"], _body(lab))["key"])
    na = _summary(client, lab, draft)["next_action"]
    assert na["action"] == "start" and na["gate"] == "operator_start" and na["reauth"] is True
    assert na["path"] == f"/research/campaigns/{draft}/actions" and na["params"] == {"action": "start"}
    key = _start(client, lab, robustness=NO_ROBUSTNESS)
    assert _summary(client, lab, key)["next_action"] is None  # running: the orchestrator acts
    with _ctx(client).database.session() as db:
        campaigns.act(db, lab["actor"], key, "pause")
    assert _summary(client, lab, key)["next_action"]["action"] == "resume"
    with _ctx(client).database.session() as db:
        campaigns.act(db, lab["actor"], key, "cancel")
    assert _summary(client, lab, key)["next_action"] is None
    assert set(campaigns.NEXT_ACTIONS) >= {"start", "resume", "recovery", "robustness", "continuation"}


def test_next_action_recovery_without_automation_is_the_operator_action(client: TestClient,
                                                                       lab: dict[str, Any]) -> None:  # noqa: F811  # fmt: skip
    """Automation off: the recovery is the operator's one action (with automation, see the bounded recovery test)."""
    manual = _start(client, lab, robustness=NO_ROBUSTNESS, lifecycle={"automatic": False})
    _finish_failing(client, lab, manual, lab["versions"][1])
    na = _summary(client, lab, manual)["next_action"]
    assert na["action"] == "recovery" and na["kind"] == "operator" and na["params"] == {"jobs": 2}
    assert na["path"] == f"/research/campaigns/{manual}/recovery" and na["performed_by"] == "operator"
    with _ctx(client).database.session() as db:
        campaigns.create_recovery(db, lab["actor"], manual, lab["store"].index())
    assert _summary(client, lab, manual)["next_action"] is None  # recovered: nothing further


def test_new_linked_names_stay_short_and_recorded_names_are_never_rewritten(
        client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811  # fmt: skip
    """F5: a NEW linked campaign is named after the root of its chain (<= 48 characters, never 'Recovery of Recovery
    of ...'); a linked campaign recorded with the earlier name keeps it; the chain is derived on read."""
    bad = lab["versions"][1]
    long_name = "Gold breakout research with a very long descriptive campaign name x"  # 67 characters
    root = _start(client, lab, name=long_name, robustness=NO_ROBUSTNESS, lifecycle={"automatic": False})
    _finish_failing(client, lab, root, bad)
    index = lab["store"].index()
    with _ctx(client).database.session() as db:
        # a linked child recorded before F5 (the earlier name rule), kept as recorded
        body = campaigns.recovery_body(db, root, index)
        old_name = f"Recovery of {root}: {long_name}"[:80]
        body["name"] = old_name
        recorded = str(campaigns.create(db, lab["actor"], body, linked=True)["key"])
        campaigns.act(db, lab["actor"], recorded, "start")
    _finish_failing(client, lab, recorded, bad)
    with _ctx(client).database.session() as db:
        grandchild = campaigns.create_recovery(db, lab["actor"], recorded, index)
    name = grandchild["content"]["name"]
    assert len(name) <= campaigns.LINKED_NAME_MAX and name.startswith(f"Recovery of {recorded}: Gold breakout")
    assert name.endswith("…") and "Recovery of rc-" not in name.split(": ", 1)[1]  # the root's name, not the parent's
    assert _state(client, recorded)["name"] == old_name  # never rewritten
    view = _summary(client, lab, str(grandchild["key"]))
    assert view["name"] == name and view["root_name"] == long_name
    assert [(x["key"], x["relation"]) for x in view["campaign_lineage"]] == [
        (root, None), (recorded, "recovery"), (str(grandchild["key"]), "recovery")]
    old = _summary(client, lab, recorded)
    assert old["name"] == old_name and old["root_name"] == long_name  # derived on read for a recorded child too
    top = _summary(client, lab, root)
    assert top["root_name"] is None and top["campaign_lineage"] is None
    assert campaigns.linked_name("Continuation", "rc-123456", "x" * 80).__len__() == campaigns.LINKED_NAME_MAX
    assert campaigns.linked_name("Robustness", "rc-0001", "short") == "Robustness of rc-0001: short"


# ---------------------------------------------------------------------------- lifecycle integrity (2026-12-09)
def _specs(client: TestClient) -> set[str]:
    with _ctx(client).database.session() as db:
        return set(db.scalars(select(ResearchJob.spec_sha256)))


def test_recovery_attempts_are_new_specs_and_a_recovery_without_jobs_is_refused(
        client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811  # fmt: skip
    """(a)/(d): every recovery attempt plans NEW specs of the same evaluations (attempt 2, then 3 along a chain). The
    rc-0027 class: a second recovery of the SAME parent after a cancelled first one used to re-plan attempt 2, whose
    jobs had already run (submitted 0, completed at once). Now the attempt number skips existing jobs, and a body
    whose plan would still submit no job is refused at creation (``recovery_without_jobs``); the automation records
    that refusal as the operator_recovery gate with the reason."""
    bad = lab["versions"][1]
    key = _start(client, lab, robustness=NO_ROBUSTNESS, lifecycle={"automatic": False})
    _finish_failing(client, lab, key, bad)
    index = lab["store"].index()
    seen = _specs(client)
    with _ctx(client).database.session() as db:
        first = str(campaigns.create_recovery(db, lab["actor"], key, index)["key"])
        campaigns.act(db, lab["actor"], first, "start")
    assert _tick(client, lab, first).submitted == 2  # attempt 2 of the failed base + stress jobs
    _work_failing(client, lab, {bad})  # attempt 2 failed too, then the operator cancels the recovery
    with _ctx(client).database.session() as db:
        campaigns.act(db, lab["actor"], first, "cancel")
    attempt2 = _specs(client) - seen
    assert len(attempt2) == 2
    seen |= attempt2
    with _ctx(client).database.session() as db:
        body = campaigns.recovery_body(db, key, index)
        assert body["recovery"]["attempt"] == 3  # never attempt 2 again
        stale = {**body, "recovery": {**body["recovery"], "attempt": 2}}
        problem = campaigns.recovery_plan_problem(db, stale, index)
        assert problem is not None and "would submit no job" in problem  # what the old numbering produced
        again = str(campaigns.create(db, lab["actor"], body, linked=True)["key"])
        campaigns.act(db, lab["actor"], again, "start")
    assert _tick(client, lab, again).submitted == 2 and not (_specs(client) - seen) & attempt2


def test_an_automatic_recovery_without_jobs_is_a_recorded_gate(
        client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811  # fmt: skip
    """The automatic path records a refused recovery (``recovery_without_jobs``) as a gate, never a silent child."""
    bad = lab["versions"][1]
    auto = _start(client, lab, robustness=NO_ROBUSTNESS)
    _finish_failing(client, lab, auto, bad)
    monkeypatch.setattr(campaigns, "recovery_plan_problem", lambda *a: "the recovery would submit no job (test)")
    keys = _keys(client)
    assert _advance(client, lab, auto) == ["refused:recovery:recovery_without_jobs"] and _keys(client) == keys
    last = _state(client, auto)["events"][-1]
    assert last["event"] == lifecycle_policy.SETTLED and last["waiting"][0]["gate"] == "operator_recovery"
    assert "recovery_without_jobs" in last["waiting"][0]["detail"]


def _evidence_count(client: TestClient) -> int:
    with _ctx(client).database.session() as db:
        return int(db.scalar(select(func.count()).select_from(ResearchEvidence)) or 0)


def _work_scenarios(client: TestClient, lab: dict[str, Any], fail: set[str]) -> None:  # noqa: F811
    """The in-process worker; jobs whose cost scenario is in ``fail`` end with a non-infrastructure failure, the rest
    succeed with imported evidence."""
    from maq_api.research import evidence, importer, jobs
    from research_engine import broker

    from .test_research_campaigns import IMAGE

    scenario_of = {sha: c["scenario"] for sha, c in lab["store"].data["costs"].items()}
    while True:
        with _ctx(client).database.session() as db:
            leased = jobs.lease(db, "test-worker", kinds=("backtest",))
            if leased is None:
                return
            job_id, raw, spec = leased.id, dict(leased.spec), jobs.parse_spec(leased.spec)
            if scenario_of.get(spec.cost_model) in fail:
                jobs.fail(db, job_id, "test-worker", reason=GAP_ERROR)
                continue
        document = broker.execute(spec, lab["store"].root, image=None)
        with _ctx(client).database.session() as db:
            jobs.complete(db, job_id, "test-worker", result_sha256=document["result_sha256"],
                          result=document["result"])  # fmt: skip
            bundle = evidence.build_docker_bundle(raw, document, image=IMAGE, instrument="XAUUSD", timeframe="M5",
                                                  authorization="synthetic")  # fmt: skip
            importer.import_bundle(db, bundle, store=lab["ev"], ex5_allowlist=frozenset(), actor=None)


def _cancelled_recovery(client: TestClient, lab: dict[str, Any], fail: set[str]) -> tuple[str, str]:  # noqa: F811
    """A finished parent with both jobs of one version failed, and a first recovery (attempt 2) that ran with the
    ``fail`` scenarios failing again and was cancelled before its next tick."""
    key = _start(client, lab, robustness=NO_ROBUSTNESS, lifecycle={"automatic": False})
    _finish_failing(client, lab, key, lab["versions"][1])
    with _ctx(client).database.session() as db:
        first = str(campaigns.create_recovery(db, lab["actor"], key, lab["store"].index())["key"])
        campaigns.act(db, lab["actor"], first, "start")
    assert _tick(client, lab, first).submitted == 2
    _work_scenarios(client, lab, fail)
    with _ctx(client).database.session() as db:
        campaigns.act(db, lab["actor"], first, "cancel")
    return key, first


def test_a_later_attempt_with_evidence_is_reused_never_re_run(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    """QA M1: the cancelled recovery's attempt-2 jobs SUCCEEDED with evidence: a new recovery re-runs nothing (the
    evaluations have evidence; N_raw is not inflated)."""
    key, _ = _cancelled_recovery(client, lab, set())
    before, specs = _evidence_count(client), _specs(client)
    view = _summary(client, lab, key)  # the summary uses the same rule: nothing recoverable, no recovery recommended
    assert view["recoverable"] == 0 and view["recovered_by"] is None and view["next_action"] is None
    with _ctx(client).database.session() as db, pytest.raises(cv.VersionError) as refused:
        campaigns.recovery_body(db, key, lab["store"].index())
    assert refused.value.code == "nothing_to_recover" and "already has evidence" in refused.value.message
    assert _evidence_count(client) == before and _specs(client) == specs


def test_a_mixed_recovery_re_runs_only_the_failed_evaluation(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    """QA M1 mixed: attempt 2 of the base scenario has evidence, attempt 2 of the stress scenario failed again: the
    new recovery reuses the base evidence (attempt 2) and re-runs ONLY the stress evaluation (attempt 3)."""
    key, _ = _cancelled_recovery(client, lab, {"combined_stress"})
    before, specs = _evidence_count(client), _specs(client)
    view = _summary(client, lab, key)  # only the evaluation without evidence in any attempt counts
    assert view["recoverable"] == 1
    assert view["next_action"]["action"] == "recovery" and view["next_action"]["params"] == {"jobs": 1}
    with _ctx(client).database.session() as db:
        body = campaigns.recovery_body(db, key, lab["store"].index())
        assert body["recovery"]["attempt"] == 3 and len(body["recovery"]["failed"]) == 1
        again = str(campaigns.create(db, lab["actor"], body, linked=True)["key"])
        campaigns.act(db, lab["actor"], again, "start")
    assert _tick(client, lab, again).submitted == 1  # the stress evaluation only
    new = _specs(client) - specs
    assert len(new) == 1
    with _ctx(client).database.session() as db:
        job = db.scalars(select(ResearchJob).where(ResearchJob.spec_sha256.in_(new))).one()
        planned, problems, _ = campaigns._planned_state(db, _state(client, again), lab["store"].index())
    assert job.spec["attempt"] == 3 and not problems
    assert sorted(p.spec.get("attempt") for p in planned) == [2, 3]  # base reused at attempt 2, stress re-run
    _work_scenarios(client, lab, set())
    done = _drive(client, lab, again)
    assert done["status"] == "completed" and done["outcome"]["evaluation"] == "complete"
    assert _evidence_count(client) == before + 1  # only the stress run is new evidence


def test_an_identical_later_attempt_of_another_campaign_is_reused(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    """QA M1: the attempt-2 jobs were submitted and run by ANOTHER campaign (jobs are shared by spec hash): their
    evidence is reused, nothing is re-run; and an exhausted attempt range is a coded refusal, never a 500."""
    from maq_api.research import jobs

    key = _start(client, lab, robustness=NO_ROBUSTNESS, lifecycle={"automatic": False})
    _finish_failing(client, lab, key, lab["versions"][1])
    with _ctx(client).database.session() as db:
        planned, _, state = campaigns._planned_state(db, _state(client, key), lab["store"].index())
        failed = campaigns._recoverable(planned, state, _state(client, key))
        for p in failed:  # what another campaign's identical attempt-2 job would be
            jobs.submit(db, {**p.spec, "attempt": 2}, operator_id=None)
    _work_scenarios(client, lab, set())
    before = _evidence_count(client)
    with _ctx(client).database.session() as db, pytest.raises(cv.VersionError) as refused:
        campaigns.recovery_body(db, key, lab["store"].index())
    assert refused.value.code == "nothing_to_recover" and _evidence_count(client) == before


def test_an_exhausted_attempt_range_is_a_coded_refusal(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    from maq_api.research import jobs

    key = _start(client, lab, robustness=NO_ROBUSTNESS, lifecycle={"automatic": False})
    _finish_failing(client, lab, key, lab["versions"][1])
    with _ctx(client).database.session() as db:
        planned, _, state = campaigns._planned_state(db, _state(client, key), lab["store"].index())
        for p in campaigns._recoverable(planned, state, _state(client, key)):
            for n in range(2, campaigns.MAX_ATTEMPT + 1):  # every attempt exists (queued, no evidence)
                jobs.submit(db, {**p.spec, "attempt": n}, operator_id=None)
        with pytest.raises(cv.VersionError) as refused:
            campaigns.recovery_body(db, key, lab["store"].index())
    assert refused.value.status == 409 and refused.value.code == "recovery_attempts_exhausted"


def test_the_automation_never_recovers_an_evaluation_that_has_evidence(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    """One recoverable rule everywhere: an opted-in finished campaign whose failed evaluations already have evidence
    from a later attempt (here the identical attempt-2 jobs, run elsewhere) is settled without a recovery attempt and
    without an operator_recovery gate (recovery_body would refuse it)."""
    from maq_api.research import jobs

    key = _start(client, lab, robustness=NO_ROBUSTNESS)
    _finish_failing(client, lab, key, lab["versions"][1])
    with _ctx(client).database.session() as db:
        planned, _, state = campaigns._planned_state(db, _state(client, key), lab["store"].index())
        for p in campaigns._recoverable(planned, state, _state(client, key)):
            jobs.submit(db, {**p.spec, "attempt": 2}, operator_id=None)
    _work_scenarios(client, lab, set())
    keys, evidence_before = _keys(client), _evidence_count(client)
    assert _advance(client, lab, key) == ["settled"]
    assert _keys(client) == keys and _evidence_count(client) == evidence_before  # no recovery campaign, no run
    events = _state(client, key)["events"]
    assert not any(e["event"] == lifecycle_policy.EVENT for e in events)
    last = events[-1]
    assert last["event"] == lifecycle_policy.SETTLED and last["waiting"] == [] and last["final"] is True
    view = _summary(client, lab, key)
    assert view["recoverable"] == 0 and view["next_action"] is None
