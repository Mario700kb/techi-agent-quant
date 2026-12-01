"""v03.5.1 open promotion decisions OD-P1..OD-P4 (one recorded configuration point, both settings of each) and the
OD-P5 procedure for the protected hold-out (seal -> register -> status -> evaluate), end to end with a SYNTHETIC
sealed fixture only (never broker data, never the protected hold-out)."""

from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api import cli
from maq_api.db.models import Operator, StrategyHoldoutEvaluation
from maq_api.factory import (
    campaign_results,
    holdout,
    holdout_dataset,
    lifecycle,
    mt5_export,
    promotion,
    promotion_decisions,
)
from maq_api.factory import timezone as tz
from maq_api.settings import ApiSettings

from .test_factory_evidence import export_bytes
from .test_factory_lifecycle import _validated, config_dir, ctx, make_version, op, reauth
from .test_factory_promotion import (
    API,
    ENGINE,
    IN_WINDOW_END,
    RULE,
    SERVER,
    Reads,
    _args,
    holdout_source,
    needs_engine,
    qualified,
    qualified_on,
    register_sealed,
    sealed,
    sealed_source,
    synthetic_pass,
)

D = promotion_decisions.Decisions


@pytest.fixture
def settings(settings: ApiSettings) -> ApiSettings:
    """These tests exercise the promotion chain itself: enabled explicitly (OD-10 keeps it off by default)."""
    return dataclasses.replace(settings, promotion_enabled=True)


@pytest.fixture
def db(client: TestClient) -> Iterator[Session]:
    with ctx(client).database.session() as session:
        yield session


def decide(monkeypatch: pytest.MonkeyPatch, **kw: Any) -> None:
    """The operator's one-line decision (``promotion_decisions.DECISIONS``), for this test only."""
    monkeypatch.setattr(promotion_decisions, "DECISIONS", D(**kw))


# --------------------------------------------------------------------------- the configuration point
def test_the_decisions_are_one_validated_recorded_configuration_point() -> None:
    assert D() == promotion_decisions.DECISIONS and D().record() == {
        "holdout_needs_approval": False, "holdout_timeframes": ["M5"], "holdout_min_trades": 100,
        "self_approval": "allowed"}  # fmt: skip
    for bad in ({"holdout_min_trades": 99}, {"holdout_timeframes": ()}, {"holdout_timeframes": ("D1",)},
                {"self_approval": "maybe"}, {"holdout_needs_approval": "yes"}):  # fmt: skip
        with pytest.raises(ValueError, match="OD-P"):
            D(**bad)
    src = Path(__file__).resolve().parents[1] / "src"
    defined = [p.relative_to(src).as_posix() for p in src.rglob("*.py")
               if "class Decisions" in p.read_text(encoding="utf-8")]  # fmt: skip
    assert defined == ["maq_api/factory/promotion_decisions.py"]
    texts = "".join(p.read_text(encoding="utf-8") for p in src.rglob("*.py"))
    assert "MAQ_PROMOTION_SELF_APPROVAL" not in texts  # no second (environment) configuration point


# --------------------------------------------------------------------------- OD-P1
def test_od_p1_default_the_hold_out_needs_no_operator_approval(
    client: TestClient, db: Session
) -> None:
    vid = qualified(db, config_dir(client), "campaign-p1-off")
    with pytest.raises(lifecycle.VersionLifecycleError) as caught:
        promotion.request_approval(db, vid, "evaluate_holdout", actor=op(db), reason="evaluate",
                                   policy=promotion.production_policy(db))  # fmt: skip
    assert caught.value.code == "holdout_approval_not_required"
    assert "approval_holdout" not in {s["key"] for s in promotion.chain(db, vid)["steps"]}


def test_od_p1_on_the_hold_out_needs_an_approved_unchanged_approval(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    decide(monkeypatch, holdout_needs_approval=True)
    database = ctx(client).database
    path, desc = sealed(tmp_path)
    with database.session() as s:
        vid = qualified(s, config_dir(client), "campaign-p1-on")
    dataset_id = register_sealed(database, desc)

    def evaluate() -> dict[str, Any]:
        return holdout.evaluate(database, vid, source=holdout_source(database, dataset_id, vid, path),
                                evaluator=synthetic_pass, actor=None, environ={}, allow_synthetic=True)  # fmt: skip

    with pytest.raises(holdout.HoldoutError) as missing:
        evaluate()
    assert missing.value.code == "holdout_needs_approval"
    chain = client.get(f"{API}/promotion/{vid}").json()
    assert (
        chain["next"] == "approval_holdout" and chain["decisions"]["holdout_needs_approval"] is True
    )
    req = client.post(f"{API}/approvals", json={"version_id": vid, "action": "evaluate_holdout",
                                                "reason": "evaluate once", **reauth(client)}).json()  # fmt: skip
    assert (
        req["to"] == "holdout_pending"
        and req["evidence"]["decisions"]["holdout_needs_approval"] is True
    )
    rejected = client.post(f"{API}/approvals/{req['id']}/decision", json={
        "decision": "rejected", "reason": "not yet", "evidence_sha256": req["evidence_sha256"], **reauth(client)})  # fmt: skip
    assert rejected.status_code == 201
    with pytest.raises(holdout.HoldoutError):  # a rejected approval never counts
        evaluate()
    req = client.post(f"{API}/approvals", json={"version_id": vid, "action": "evaluate_holdout",
                                                "reason": "evaluate once", **reauth(client)}).json()  # fmt: skip
    ok = client.post(f"{API}/approvals/{req['id']}/decision", json={
        "decision": "approved", "reason": "evidence reviewed", "evidence_sha256": req["evidence_sha256"],
        **reauth(client)})  # fmt: skip
    assert ok.status_code == 201, ok.text
    assert (
        ok.json()["decision"]["lifecycle_event_id"] is None
    )  # no transition: the evaluation consumes it
    assert ok.json()["lifecycle"]["state"] == "qualification_passed"
    out = evaluate()
    assert out["outcome"] == "validated"
    with database.session() as s:
        claim = s.scalars(select(StrategyHoldoutEvaluation).where(
            StrategyHoldoutEvaluation.strategy_version_id == vid, StrategyHoldoutEvaluation.kind == "claimed")).one()  # fmt: skip
        assert (
            claim.details["decisions"]["holdout_needs_approval"] is True
        )  # the decision is recorded


def test_od_p1_on_a_changed_evidence_voids_the_approval(client: TestClient, db: Session,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    decide(monkeypatch, holdout_needs_approval=True)
    vid = qualified(db, config_dir(client), "campaign-p1-change")
    policy = promotion.production_policy(db)
    req = promotion.request_approval(
        db, vid, "evaluate_holdout", actor=op(db), reason="evaluate", policy=policy
    )
    promotion.decide(db, req.id, "approved", actor=op(db), reason="approve", evidence_sha=req.evidence_sha256,
                     policy=policy)  # fmt: skip
    assert promotion.holdout_approval(db, vid) is not None
    lifecycle.transition_version(
        db, vid, "request_holdout", actor=op(db), reason="operator request"
    )
    assert (
        promotion.holdout_approval(db, vid) is None
    )  # another lifecycle event: the evidence changed


# --------------------------------------------------------------------------- OD-P2
def _m15(session: Session, cfg: Path, name: str) -> str:
    vid = make_version(session, cfg, strategy_id="SF-XAU-M15-MOM-001-C07-01", timeframe="M15")
    qualified_on(session, vid, name)
    return vid


@needs_engine
def test_od_p2_default_only_m5_versions_are_evaluated(client: TestClient, tmp_path: Path) -> None:
    database = ctx(client).database
    path, desc = sealed(tmp_path)
    with database.session() as s:
        vid = _m15(s, config_dir(client), "campaign-p2-off")
    dataset_id = register_sealed(database, desc)
    with pytest.raises(holdout.HoldoutError) as caught:
        holdout.evaluate(database, vid, source=sealed_source(database, dataset_id, vid, path),
                         evaluator=synthetic_pass, actor=None, environ={}, allow_synthetic=True)  # fmt: skip
    assert caught.value.code == "holdout_dataset_mismatch" and "OD-P2" in str(caught.value)


@needs_engine
def test_od_p2_m15_runs_on_buckets_derived_from_the_sealed_m5_bars(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    decide(monkeypatch, holdout_timeframes=("M5", "M15"))
    database = ctx(client).database
    path, desc = sealed(tmp_path, n=600)
    with database.session() as s:
        vid = _m15(s, config_dir(client), "campaign-p2-on")
    dataset_id = register_sealed(database, desc)
    source = sealed_source(database, dataset_id, vid, path)
    seen: dict[str, Any] = {}

    def evaluator(spec: dict[str, Any], src: holdout.HoldoutSource) -> holdout.HoldoutOutcome:
        bars = src.bars()
        seen["bars"], seen["derived"] = list(bars), getattr(src, "derived", None)
        return holdout.HoldoutOutcome(True, {"bars": len(bars)})

    holdout.evaluate(
        database,
        vid,
        source=source,
        evaluator=evaluator,
        actor=None,
        environ={},
        allow_synthetic=True,
    )
    derived = seen["derived"]
    assert source.timeframe == "M15" and derived["method"] == "techi-aggregate/1"
    assert derived["broker_verified"] is False and derived["m5_bars"] == 600
    assert 190 <= len(seen["bars"]) <= 200 and all(b.time.minute % 15 == 0 for b in seen["bars"])


# --------------------------------------------------------------------------- OD-P3
METRICS = {"expectancy": 1.0, "net": 10.0, "max_drawdown": 0.01, "trades": 120}


def test_od_p3_a_trade_minimum_below_g5_is_refused() -> None:
    assert D().holdout_min_trades == campaign_results.GATES["min_oos_trades"] == 100
    with pytest.raises(ValueError, match="OD-P3"):
        D(holdout_min_trades=99)  # never relaxed (release-safe: no engine needed)
    assert D(holdout_min_trades=150).record()["holdout_min_trades"] == 150


@needs_engine
def test_od_p3_the_hold_out_trade_minimum_is_g5_or_stricter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from maq_api.factory import holdout_eval, protocol

    assert holdout_eval.min_trades() == protocol.GATES["min_oos_trades"] == 100
    assert holdout_eval._gates(METRICS, 0.0)["G5_trades"] is True
    decide(monkeypatch, holdout_min_trades=150)
    assert (
        holdout_eval.min_trades() == 150 and holdout_eval._gates(METRICS, 0.0)["G5_trades"] is False
    )
    assert protocol.GATES["min_oos_trades"] == 100  # the protocol's own gate never moves
    with pytest.raises(ValueError, match="OD-P3"):
        D(holdout_min_trades=50)  # never relaxed


# --------------------------------------------------------------------------- OD-P4
def test_od_p4_every_self_approval_rule(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    actor = op(db)
    vid = qualified(db, config_dir(client), "campaign-p4")
    _validated(db, vid)
    assert promotion.production_policy(db).self_approval == "allowed"  # default
    decide(monkeypatch, self_approval="forbidden_if_multiple_operators")
    policy = promotion.production_policy(db)
    assert (policy.self_approval, policy.rule, policy.operators) == (
        "allowed",
        "forbidden_if_multiple_operators",
        1,
    )
    db.add(Operator(username="second-operator", password_hash="x"))
    db.flush()
    policy = promotion.production_policy(db)
    assert (policy.self_approval, policy.operators) == ("forbidden", 2)
    req = promotion.request_approval(
        db, vid, "mark_paper_eligible", actor=actor, reason="request", policy=policy
    )
    with pytest.raises(promotion.PromotionError) as own:
        promotion.decide(db, req.id, "approved", actor=actor, reason="mine", evidence_sha=req.evidence_sha256,
                         policy=policy)  # fmt: skip
    assert own.value.code == "self_approval_forbidden"
    decide(monkeypatch, self_approval="forbidden")
    assert promotion.production_policy(db).self_approval == "forbidden"


# --------------------------------------------------------------------------- OD-P5 procedure (synthetic)
def export_file(tmp_path: Path, *, n: int = 400, end: datetime = IN_WINDOW_END, server: str = SERVER,
                account: str = "demo", name: str = "techi_holdout_XAUUSD_M5.csv") -> Path:  # fmt: skip
    """A SYNTHETIC file shaped like a TechiFactoryExport.mq5 output (the header fields the seal reads)."""
    data, _ = export_bytes(n=n, end_utc=end, server=server, account=account)
    lines = data.decode().splitlines()
    first = tz.to_server(RULE, end - timedelta(minutes=5 * n))
    last = tz.to_server(RULE, end - timedelta(minutes=5))
    stamp = "%Y.%m.%d %H:%M:%S"
    extra = [f"# first_bar={first.strftime(stamp)}", f"# last_bar={last.strftime(stamp)}",
             f"# exported_gmt={(end + timedelta(hours=1)).strftime(stamp)}"]  # fmt: skip
    head = sum(1 for ln in lines if ln.startswith("#"))
    path = tmp_path / name
    path.write_text("\n".join([*lines[:head], *extra, *lines[head:]]) + "\n")
    return path


def test_od_p5_seal_reads_the_header_only_and_refuses_what_is_not_the_protected_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_bars(*_: Any, **__: Any) -> Any:
        raise AssertionError("the seal parsed a bar")

    monkeypatch.setattr(mt5_export, "parse", no_bars)
    path = export_file(tmp_path)
    desc = holdout_dataset.seal(
        str(path), rule=RULE, exported_by="op", sealed_by="op", synthetic=True
    )
    data = path.read_bytes()
    assert desc.data.sha256 == __import__("hashlib").sha256(
        data
    ).hexdigest() and desc.data.bytes == len(data)
    assert desc.data.rows == 400 and desc.server == SERVER and desc.synthetic is True
    assert desc.window.end == IN_WINDOW_END - timedelta(minutes=5)
    assert desc.provenance.exported_at == IN_WINDOW_END + timedelta(hours=1)
    refusals = {
        "not on the DEMO server allowlist": (export_file(tmp_path, name="a.csv"), ("MetaQuotes-Demo",)),
        "not exported from a DEMO account": (export_file(tmp_path, account="real", name="b.csv"), (SERVER,)),
        "starts at or after 2026-08-11": (export_file(tmp_path, end=datetime(2026, 8, 11, 2, 0, tzinfo=UTC),
                                                      name="c.csv"), (SERVER,)),
    }  # fmt: skip
    for fragment, (file, servers) in refusals.items():
        with pytest.raises(holdout.HoldoutError) as caught:
            holdout_dataset.seal(
                str(file), rule=RULE, exported_by="op", sealed_by="op", demo_servers=servers
            )
        assert caught.value.code == "holdout_seal_refused" and fragment in str(caught.value)


def test_od_p5_the_procedure_end_to_end_with_a_synthetic_sealed_fixture(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """export -> seal (descriptor, 0400 file) -> holdout-register dry run (stat only) -> register -> status ->
    the one evaluation (the only read). Synthetic throughout; the host command refuses to register it."""
    reads = Reads(monkeypatch)
    settings, database = ctx(client).settings, ctx(client).database
    path = export_file(tmp_path)
    path.chmod(0o400)  # step 3 of the procedure: the sealed file is read-only
    desc = holdout_dataset.seal(
        str(path), rule=RULE, exported_by="op", sealed_by="op", synthetic=True
    )
    descriptor = tmp_path / "descriptor.json"
    descriptor.write_bytes(desc.canonical())
    with database.session() as s:
        vid = qualified(s, config_dir(client), "campaign-p5")
    assert cli._factory_holdout(_args(action="holdout-register", descriptor=str(descriptor), file=str(path)),
                                settings, {}) == 0  # fmt: skip
    dry = json.loads(capsys.readouterr().out)
    assert (
        dry["ok"]
        and dry["file"]["sealed_permissions"]
        and dry["bars_read"] == 0
        and dry["synthetic"]
    )
    assert cli._factory_holdout(_args(action="holdout-register", descriptor=str(descriptor), execute=True,
                                      approve_sha256=desc.dataset_id()), settings, {}) == 2  # fmt: skip
    capsys.readouterr()
    dataset_id = register_sealed(
        database, desc
    )  # tests register synthetic descriptors through the module
    assert cli._factory_holdout(_args(action="holdout-status", version=vid), settings, {}) == 0
    assert json.loads(capsys.readouterr().out)["holdout"]["status"] == "unused"
    assert reads.paths == []  # sealed, verified, registered, reported: the loader never ran
    if (
        not ENGINE
    ):  # release line: the one evaluation is refused before the claim, and nothing is read
        with pytest.raises(holdout.HoldoutError) as absent:
            holdout.evaluate(database, vid, source=sealed_source(database, dataset_id, vid, path),
                             evaluator=synthetic_pass, actor=None, environ={}, allow_synthetic=True)  # fmt: skip
        assert absent.value.code == "engine_not_in_build" and reads.paths == []
        with database.session() as s:
            assert not holdout.claimed(s, vid)
        return
    out = holdout.evaluate(database, vid, source=sealed_source(database, dataset_id, vid, path),
                           evaluator=synthetic_pass, actor=None, environ={}, allow_synthetic=True)  # fmt: skip
    assert out["outcome"] == "validated" and reads.paths == [
        str(path)
    ]  # exactly one read, after the claim
    chain = client.get(f"{API}/promotion/{vid}").json()
    assert (
        chain["holdout"]["dataset"]["dataset_id"] == dataset_id
        and chain["holdout"]["synthetic"] is True
    )


def test_od_p5_the_seal_command_writes_a_read_only_descriptor_once(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    settings = ctx(client).settings
    path = export_file(tmp_path)
    args = {"action": "holdout-seal", "file": str(path), "rule": RULE, "exported_by": "op", "sealed_by": "op",
            "note": "", "out": str(tmp_path / "d.json")}  # fmt: skip
    # the real command: a synthetic server is not on the DEMO allowlist -> refused, nothing written
    assert cli._factory_holdout(_args(**args), settings, {}) == 2
    assert (
        "not on the DEMO server allowlist" in capsys.readouterr().err
        and not (tmp_path / "d.json").exists()
    )
    # the command's plumbing with a synthetic descriptor standing in for the seal (never a fabricated real one)
    synthetic = holdout_dataset.seal(
        str(path), rule=RULE, exported_by="op", sealed_by="op", synthetic=True
    )
    monkeypatch.setattr(holdout_dataset, "seal", lambda *a, **k: synthetic)
    assert cli._factory_holdout(_args(**args), settings, {}) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["dataset_id"] == synthetic.dataset_id() and printed["bars_parsed"] == 0
    assert (tmp_path / "d.json").read_bytes().strip() == synthetic.canonical()
    assert os.stat(tmp_path / "d.json").st_mode & 0o777 == 0o444
    assert cli._factory_holdout(_args(**args), settings, {}) == 2  # never overwritten
    assert "File exists" in capsys.readouterr().err
