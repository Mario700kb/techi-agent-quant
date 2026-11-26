"""v03.5.1 release line: the image ships WITHOUT the research engine (``factory.engine`` / ``backtest`` /
``protocol`` / ``holdout_eval`` are engine-only files). Then the hold-out evaluation degrades safely: the host
command refuses with the coded message ``promotion.engine_not_in_build`` before any claim or read, a sealed
source is refused before the claim, the loader never opens the file; sealing, registration, status, the
promotion chain and the approvals keep working. On the development line the absence is simulated (the
engine-only imports raise ImportError); on the release line it is real. SYNTHETIC fixtures only."""

from __future__ import annotations

import builtins
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from maq_api import cli, messages
from maq_api.factory import holdout, holdout_dataset, lifecycle, promotion

from .test_factory_lifecycle import _validated, config_dir, ctx, op, reauth
from .test_factory_promotion import (
    API,
    RULE,
    Reads,
    _args,
    qualified,
    register_sealed,
    sealed_source,
    synthetic_pass,
)
from .test_factory_promotion_decisions import export_file

ENGINE_ONLY = {"engine", "backtest", "protocol", "holdout_eval"}


@pytest.fixture
def no_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """The release image: the engine-only modules cannot be imported."""
    real = builtins.__import__

    def guarded(
        name: str, globals: Any = None, locals: Any = None, fromlist: Any = (), level: int = 0
    ) -> Any:
        short = name.rsplit(".", 1)[-1]
        if name.startswith("maq_api.factory.") and short in ENGINE_ONLY:
            raise ImportError(f"{name}: engine-only file absent")
        if name == "maq_api.factory" and fromlist and ENGINE_ONLY & set(fromlist):
            raise ImportError("engine-only file absent")
        return real(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", guarded)


@pytest.fixture
def db(client: TestClient) -> Iterator[Session]:
    with ctx(client).database.session() as session:
        yield session


def test_without_the_engine_the_hold_out_evaluation_refuses_before_any_claim_or_read(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    no_engine: None,
) -> None:  # fmt: skip
    assert holdout_dataset.engine_available() is False
    reads = Reads(monkeypatch)
    settings, database = ctx(client).settings, ctx(client).database
    text, ref = messages.coded("promotion.engine_not_in_build")
    assert ref["code"] == "promotion.engine_not_in_build" and "not in this build" in text
    # sealing and registration work (no engine needed: no bar is parsed)
    file = export_file(tmp_path)
    desc = holdout_dataset.seal(
        str(file), rule=RULE, exported_by="op", sealed_by="op", synthetic=True
    )
    descriptor = tmp_path / "descriptor.json"
    descriptor.write_bytes(desc.canonical())
    assert cli._factory_holdout(_args(action="holdout-register", descriptor=str(descriptor), file=str(file)),
                                settings, {}) == 0  # fmt: skip
    assert json.loads(capsys.readouterr().out)["ok"] is True
    dataset_id = register_sealed(database, desc)
    with database.session() as s:
        vid = qualified(s, config_dir(client), "campaign-release")
    # the host command refuses, dry run and --execute alike, with the coded message; nothing is claimed
    for extra in ({}, {"execute": True, "confirm_version": vid}):
        assert cli._factory_holdout(_args(version=vid, dataset=dataset_id, file=str(file), **extra), settings,
                                    {holdout.AUTH_ENV: vid}) == 2  # fmt: skip
        assert text in capsys.readouterr().err
    # a sealed source is refused before the claim (the one-time hold-out is never consumed by this build)
    with pytest.raises(holdout.HoldoutError) as refused:
        holdout.evaluate(database, vid, source=sealed_source(database, dataset_id, vid, file),
                         evaluator=synthetic_pass, actor=None, environ={holdout.AUTH_ENV: vid}, allow_synthetic=True)  # fmt: skip
    assert (
        refused.value.code == "engine_not_in_build" and refused.value.message["code"] == ref["code"]
    )
    with database.session() as s:
        assert not holdout.claimed(s, vid)
        assert lifecycle.lifecycle_state(vid, s) == "qualification_passed"
    # status and the chain still work
    assert cli._factory_holdout(_args(action="holdout-status", version=vid), settings, {}) == 0
    assert json.loads(capsys.readouterr().out)["holdout"]["status"] == "unused"
    assert client.get(f"{API}/promotion/{vid}").status_code == 200
    assert client.get(f"{API}/holdout-datasets").json()["datasets"][0]["dataset_id"] == dataset_id
    assert reads.paths == []  # the sealed file was never opened


def test_without_the_engine_approvals_still_work(
    client: TestClient, db: Session, tmp_path: Path, no_engine: None
) -> None:
    assert holdout_dataset.engine_available() is False
    vid = qualified(db, config_dir(client), "campaign-release-approvals")
    _validated(
        db, vid
    )  # a recorded non-synthetic validation (stands in; this build cannot evaluate)
    db.commit()
    req = client.post(f"{API}/approvals", json={"version_id": vid, "action": "mark_paper_eligible",
                                                "reason": "validated", **reauth(client)})  # fmt: skip
    assert req.status_code == 201, req.text
    assert set(req.json()["evidence"]["gates"]) == {"min_expectancy", "benchmark_percentile", "max_drawdown",
                                                    "min_dsr", "min_oos_trades"}  # fmt: skip
    ok = client.post(f"{API}/approvals/{req.json()['id']}/decision", json={
        "decision": "approved", "reason": "reviewed", "evidence_sha256": req.json()["evidence_sha256"],
        **reauth(client)})  # fmt: skip
    assert ok.status_code == 201 and ok.json()["lifecycle"]["state"] == "qualified_paper_eligible"
    assert promotion.production_policy(db).record()["decisions"]["holdout_min_trades"] == 100
    assert op(db) is not None
