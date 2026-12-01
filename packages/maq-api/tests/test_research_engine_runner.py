"""IRE-1: research-engine runner and broker (synthetic data only; every dataset ends before the hold-out).

Hold-out protection is checked at each step: job window (IRE-2), dataset selection, warm-up, execution and result.
The container test (``TECHI_RESEARCH_ENGINE_IMAGE=sha256:...``) runs the same job in the image with network none and
must reproduce the in-process result byte for byte.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.db.models import ResearchJob
from maq_api.db.session import Database
from maq_api.factory.registry import read_file
from maq_api.research import jobs
from research_engine import broker, engine, runner

from .test_factory_evidence import export_bytes
from .test_research_engine_engine import simple_spec

REPO = Path(__file__).resolve().parents[3]
END = datetime(
    2026, 8, 7, 20, 0, tzinfo=UTC
)  # a Friday; the synthetic dataset ends before 2026-08-10T00:00Z
COSTS = json.dumps({"format": "techi-research-costs/1", "timezone_rule": "fixed_+02", "slippage": 0.05,
                    "commission_per_lot": 7.0}, sort_keys=True).encode()  # fmt: skip


def strategy_bytes(simple: bool = False) -> tuple[bytes, str]:
    spec = simple_spec() if simple else read_file(REPO / "config", "SF-XAU-M5-MOM-001.v0.3.yaml")
    return json.dumps(spec.model_dump(mode="json", exclude_none=True)).encode(), spec.version_id()


def inputs(n: int = 1500, end: datetime = END, window: dict[str, str] | None = None,
           simple: bool = False) -> dict[str, Any]:  # fmt: skip
    data, _ = export_bytes(n=n, end_utc=end)
    strategy, version = strategy_bytes(simple)
    job = {"format": "techi-research-job/1", "kind": "backtest", "strategy_version": version,
           "dataset": runner.sha256(data), "cost_model": runner.sha256(COSTS), "seed": 1,
           "window": window or {"start": (end - timedelta(days=3)).isoformat(), "end": end.isoformat()}}  # fmt: skip
    return {"job": job, "strategy": strategy, "dataset": data, "costs": COSTS}


def run(i: dict[str, Any]) -> dict[str, Any]:
    return runner.run_backtest(i["job"], i["strategy"], i["dataset"], i["costs"])


# ---------------------------------------------------------------------------- runner
def test_a_backtest_is_reproducible_and_bound_to_its_inputs() -> None:
    i = inputs()
    a, b = run(i), run(i)
    assert runner.result_sha256(a) == runner.result_sha256(b)
    assert a["result_digest"] == b["result_digest"] and len(a["result_digest"]) == 64
    assert a["strategy_version"] == i["job"]["strategy_version"] and a["dataset"] == runner.sha256(
        i["dataset"]
    )
    assert (
        a["holdout_boundary"] == "2026-08-10T00:00:00Z"
        and a["engine_sha256"] == runner.engine_source_sha256()
    )


def test_warm_up_comes_before_the_window_and_nothing_after_it_reaches_the_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}
    real = engine.run

    def spy(spec: Any, bars: Any, contract: Any, costs: Any, **kw: Any) -> Any:
        seen["last"], seen["start"], seen["first_window"] = (
            bars[-1].time,
            kw["start"],
            bars[kw["start"]].time,
        )
        return real(spec, bars, contract, costs, **kw)

    monkeypatch.setattr(engine, "run", spy)
    i = inputs(window={"start": "2026-08-07T00:00:00+00:00", "end": "2026-08-08T12:00:00+00:00"})
    out = run(i)
    assert (
        seen["start"] > 0 and out["bars"]["warmup"] == seen["start"]
    )  # warm-up bars precede the window
    assert seen["first_window"] >= datetime(2026, 8, 7, tzinfo=UTC)
    assert seen["last"] + timedelta(minutes=5) <= datetime(
        2026, 8, 8, 12, tzinfo=UTC
    )  # nothing past the end


def test_a_window_reaching_the_holdout_is_refused_before_anything_runs() -> None:
    i = inputs(window={"start": "2026-08-09T00:00:00+00:00", "end": "2026-08-10T00:05:00+00:00"})
    with pytest.raises(jobs.JobError, match="holdout_refused"):
        run(i)


def test_a_dataset_reaching_the_holdout_is_refused_as_a_whole() -> None:
    i = inputs(end=datetime(2026, 8, 10, 0, 30, tzinfo=UTC),
               window={"start": "2026-08-08T00:00:00+00:00", "end": "2026-08-09T00:00:00+00:00"})  # fmt: skip
    with pytest.raises(runner.RunError) as refused:
        run(i)
    assert refused.value.code == "holdout_refused"


def test_a_result_outside_the_window_is_discarded(monkeypatch: pytest.MonkeyPatch) -> None:
    real = engine.run

    def late(*args: Any, **kw: Any) -> Any:
        result = real(*args, **kw)
        result.equity.append(("2026-08-09T23:00:00+00:00", 0.0))
        return result

    monkeypatch.setattr(engine, "run", late)
    i = inputs(window={"start": "2026-08-07T00:00:00+00:00", "end": "2026-08-08T00:00:00+00:00"})
    with pytest.raises(runner.RunError, match="result_outside_window"):
        run(i)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("dataset", "dataset_mismatch"),
        ("costs", "cost_model_mismatch"),
        ("strategy", "strategy_mismatch"),
    ],
)
def test_inputs_must_hash_to_the_job(change: str, code: str) -> None:
    i = inputs()
    if change == "dataset":
        i["dataset"] = i["dataset"] + b"\n"
    elif change == "costs":
        i["costs"] = i["costs"].replace(b"7.0", b"6.0")
    else:
        other = read_file(
            REPO / "config", "SF-XAU-M5-MOM-001.v0.2.yaml"
        )  # another registered version
        i["strategy"] = json.dumps(other.model_dump(mode="json", exclude_none=True)).encode()
    with pytest.raises(runner.RunError) as refused:
        run(i)
    assert refused.value.code == code


def test_the_cost_document_is_closed() -> None:
    for doc in ({"format": "techi-research-costs/1", "timezone_rule": "fixed_+02", "slippage": 0, "commission_per_lot": 0,
                 "command": "x"},
                {"format": "techi-research-costs/1", "timezone_rule": "mars", "slippage": 0, "commission_per_lot": 0}):  # fmt: skip
        with pytest.raises(runner.RunError, match="invalid_costs"):
            runner.load_costs(json.dumps(doc).encode())


# The engine output of the synthetic golden job (181 trades), pinned 2026-12-01: an engine, data or runner change
# that alters any trade, fill or equity point changes it. The container must reproduce it too.
GOLDEN_RESULT_DIGEST = "23cb3ba270ff3ea5f1635f1275429380252a4452cc737f9417c64b7b5b859e68"


def test_the_golden_synthetic_job_reproduces_its_pinned_digest() -> None:
    out = run(inputs(simple=True))
    assert out["trades"] == 181 and out["result_digest"] == GOLDEN_RESULT_DIGEST


# ---------------------------------------------------------------------------- broker + queue
def store_for(tmp: Path, i: dict[str, Any]) -> Path:
    store = tmp / "store"
    for sub in ("strategies", "datasets", "costs"):
        (store / sub).mkdir(parents=True)
    (store / "strategies" / f"{i['job']['strategy_version']}.json").write_bytes(i["strategy"])
    (store / "datasets" / i["job"]["dataset"]).write_bytes(i["dataset"])
    (store / "costs" / i["job"]["cost_model"]).write_bytes(i["costs"])
    return store


def test_the_broker_leases_runs_and_records_the_result(tmp_path: Path) -> None:
    i = inputs()
    db = Database(f"sqlite:///{tmp_path / 'q.db'}")
    db.upgrade()
    with db.session() as s:
        job_id = jobs.submit(s, i["job"], operator_id=None).id
    store = store_for(tmp_path, i)
    lines: list[str] = []
    assert (
        broker.run_next(db, store, "engine-1", image=None, execute_now=False, out=lines.append) == 0
    )
    with db.session() as s:
        assert s.get(ResearchJob, job_id).state == "queued"  # a dry run leases nothing
    assert (
        broker.run_next(db, store, "engine-1", image=None, execute_now=True, out=lines.append) == 0
    )
    with db.session() as s:
        job = s.get(ResearchJob, job_id)
        assert job.state == "succeeded" and job.result_sha256 == runner.result_sha256(run(i))
    db.dispose()


def test_a_missing_input_fails_the_job_and_the_container_is_locked_down(tmp_path: Path) -> None:
    i = inputs()
    db = Database(f"sqlite:///{tmp_path / 'q.db'}")
    db.upgrade()
    with db.session() as s:
        job_id = jobs.submit(s, i["job"], operator_id=None).id
    store = store_for(tmp_path, i)
    (store / "datasets" / i["job"]["dataset"]).unlink()
    assert (
        broker.run_next(db, store, "engine-1", image=None, execute_now=True, out=lambda _: None)
        == 3
    )
    with db.session() as s:
        job = s.get(ResearchJob, job_id)
        assert job.state == "failed" and "missing_input" in (job.error or "")
    db.dispose()
    command = broker.container_command("sha256:" + "e" * 64, tmp_path / "in", tmp_path / "out")
    for flag in ("--network", "none", "--read-only", "--cap-drop", "ALL", "no-new-privileges", "--pids-limit",
                 "--memory", "--cpus", "10001:10001"):  # fmt: skip
        assert flag in command
    assert f"{tmp_path / 'in'}:/in:ro" in command
    with pytest.raises(broker.BrokerError):
        broker.container_command("techi-research-engine:latest", tmp_path, tmp_path)


@pytest.mark.skipif(not os.environ.get("TECHI_RESEARCH_ENGINE_IMAGE"),
                    reason="set TECHI_RESEARCH_ENGINE_IMAGE=sha256:<digest> to run the job in the container")  # fmt: skip
def test_the_container_reproduces_the_in_process_result_byte_for_byte(tmp_path: Path) -> None:
    i = inputs(simple=True)
    spec = jobs.parse_spec(i["job"])
    assert isinstance(spec, jobs.BacktestJob)
    document = broker.execute(
        spec, store_for(tmp_path, i), image=os.environ["TECHI_RESEARCH_ENGINE_IMAGE"]
    )
    assert (
        document["result"] == run(i) and document["result"]["result_digest"] == GOLDEN_RESULT_DIGEST
    )
    assert document["result_sha256"] == runner.result_sha256(run(i))


def test_the_api_image_never_ships_the_research_engine() -> None:
    """M-11 / OD-20: the engine is packaged for research only (its own image), never in the API release image."""
    api = (REPO / "docker" / "api" / "Dockerfile").read_text()
    assert "research_engine" not in api
    assert not (
        REPO / "packages" / "maq-api" / "src" / "maq_api" / "factory" / "engine.py"
    ).exists()
    engine_image = (REPO / "docker" / "research-engine" / "Dockerfile").read_text()
    assert "USER 10001:10001" in engine_image and "research_engine.runner" in engine_image


@pytest.mark.skipif(not os.environ.get("TECHI_RESEARCH_ENGINE_IMAGE"),
                    reason="set TECHI_RESEARCH_ENGINE_IMAGE=sha256:<digest> to run the job in the container")  # fmt: skip
def test_a_container_run_through_the_queue_writes_a_valid_evidence_bundle(tmp_path: Path) -> None:
    from maq_api.research import evidence

    i = inputs(simple=True)
    db = Database(f"sqlite:///{tmp_path / 'q.db'}")
    db.upgrade()
    with db.session() as s:
        jobs.submit(s, i["job"], operator_id=None)
    image = os.environ["TECHI_RESEARCH_ENGINE_IMAGE"]
    assert broker.run_next(db, store_for(tmp_path, i), "engine-1", image=image, execute_now=True,
                           out=lambda _: None, evidence_dir=tmp_path / "evidence") == 0  # fmt: skip
    (bundle,) = (tmp_path / "evidence").glob("*.zip")
    manifest = evidence.validate(bundle.read_bytes())
    assert (
        bundle.stem == manifest.evidence_id
        and manifest.engine.image == image
        and manifest.metrics.trades == 181
    )
    db.dispose()
