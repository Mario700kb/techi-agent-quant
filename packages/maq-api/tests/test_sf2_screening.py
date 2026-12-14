"""SF2-04: batch screening (``research_engine.screening``), the ``screen`` job kind, its lease priority, the broker /
worker path (result on the job only, never evidence) and the launcher's screen contract.

SYNTHETIC data only (seeded third-party M1 bars in the 2024 development span); no network, no Docker, no paid call.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.db.models import ResearchJob
from maq_api.db.session import Database
from maq_api.factory.spec import StrategySpec
from maq_api.research import jobs
from research_engine import broker, engine, runner, screening

from .test_research_engine_engine import simple_spec
from .test_research_engine_external import costs_v2, spec_on, thirdparty_bytes

ROOT = Path(__file__).resolve().parents[3]
START = datetime(2024, 3, 4, tzinfo=UTC)  # a Monday inside the released D span xauusd-factory-is
WINDOW = {"start": "2024-03-06T00:00:00+00:00", "end": "2024-03-08T12:00:00+00:00"}
DATA = thirdparty_bytes(START, n=7000, minutes=1)
BASE, STRESS = costs_v2("base"), costs_v2("combined_stress")
M_KEYS = {"trades", "net", "gross", "profit_factor", "max_drawdown", "expectancy_r", "win_rate", "long", "short",
          "quarters", "top5_share", "daily", "sessions"}  # fmt: skip
RESULT_KEYS = {"format", "kind", "job_sha256", "batch", "dataset", "window", "purpose", "engine_sha256", "complete",
               "processed", "stopped", "results"}  # fmt: skip


def specs() -> list[StrategySpec]:
    sell = simple_spec(side="sell").model_dump(mode="json", exclude_none=True)
    return [
        spec_on("M5"),
        spec_on("M15"),
        StrategySpec.model_validate({**sell, "timeframe": "M15"}),
    ]


def dump(spec: StrategySpec) -> dict[str, Any]:
    return spec.model_dump(mode="json", exclude_none=True)


def batch_bytes(items: Sequence[Any]) -> bytes:
    return runner.canonical({"format": screening.BATCH_FORMAT, "specs": list(items)})


def screen_job(batch: bytes, dataset: bytes = DATA, *, base: bytes = BASE, stress: bytes = STRESS,
               window: dict[str, str] | None = None, **change: Any) -> dict[str, Any]:  # fmt: skip
    job: dict[str, Any] = {
        "format": "techi-research-job/1", "kind": "screen", "batch": runner.sha256(batch),
        "dataset": runner.sha256(dataset),
        "costs": {"base": runner.sha256(base), "combined_stress": runner.sha256(stress)},
        "window": window or WINDOW, "purpose": "search", "seed": 1,
        "limits": {"max_specs": 300, "max_seconds": 840},
    }  # fmt: skip
    job.update(change)
    return job


def screen(job: dict[str, Any], batch: bytes, dataset: bytes = DATA, *, base: bytes = BASE,
           stress: bytes = STRESS, **kw: Any) -> dict[str, Any]:  # fmt: skip
    return screening.run_screen(
        job, batch, dataset, {"base": base, "combined_stress": stress}, **kw
    )


def refused(job: dict[str, Any], batch: bytes, dataset: bytes = DATA, **kw: Any) -> str:
    with pytest.raises((runner.RunError, jobs.JobError)) as error:
        screen(job, batch, dataset, **kw)
    return str(getattr(error.value, "code", ""))


@pytest.fixture(scope="module")
def full() -> tuple[bytes, dict[str, Any], dict[str, Any]]:
    batch = batch_bytes([dump(s) for s in specs()])
    job = screen_job(batch)
    return batch, job, screen(job, batch)


# ---------------------------------------------------------------------------- result
def test_the_result_has_the_contract_shape_and_is_deterministic(full: Any) -> None:
    batch, job, out = full
    assert (
        set(out) == RESULT_KEYS
        and out["format"] == "techi-screen-result/1"
        and out["kind"] == "screen"
    )
    assert out["job_sha256"] == jobs.spec_sha256(jobs.parse_spec(job))
    assert (out["batch"], out["dataset"], out["purpose"]) == (
        job["batch"],
        job["dataset"],
        "search",
    )
    assert out["window"] == {"start": "2024-03-06T00:00:00Z", "end": "2024-03-08T12:00:00Z"}
    assert out["engine_sha256"] == runner.engine_source_sha256()
    assert (out["complete"], out["processed"], out["stopped"]) == (True, 3, None)
    assert [r["spec_sha256"] for r in out["results"]] == [s.version_id() for s in specs()]
    for r in out["results"]:
        assert (
            r["status"] == "ok"
            and r["error"] is None
            and set(r["scenarios"]) == {"base", "combined_stress"}
        )
        for m in r["scenarios"].values():
            assert set(m) == M_KEYS and m["trades"] > 0
            assert m["long"]["trades"] + m["short"]["trades"] == m["trades"]
            assert round(m["long"]["net"] + m["short"]["net"], 2) == pytest.approx(
                m["net"], abs=0.02
            )
            assert sum(m["daily"].values()) == pytest.approx(m["net"], abs=0.01)
            assert set(m["quarters"]) == {"2024Q1"} and all(
                d.startswith("2024-03-0") for d in m["daily"]
            )
            assert m["max_drawdown"] >= 0 and 0 <= m["win_rate"] <= 1
        base, stress = r["scenarios"]["base"], r["scenarios"]["combined_stress"]
        assert stress["net"] < base["net"]  # the stress never lowers a cost
    assert runner.canonical(screen(job, batch)) == runner.canonical(out)  # same inputs, same bytes


@pytest.mark.parametrize("gap_policy", [None, "source_minutes/1"])
def test_screened_metrics_equal_the_full_backtest_and_a_direct_engine_run(
    gap_policy: str | None,
) -> None:
    spec = specs()[1]  # M15 derived from M1: the aggregation path
    batch = batch_bytes([dump(spec)])
    extra: dict[str, Any] = {"gap_policy": gap_policy} if gap_policy else {}
    out = screen(screen_job(batch, **extra), batch)["results"][0]["scenarios"]
    for name, costs in (("base", BASE), ("combined_stress", STRESS)):
        bt = {"format": "techi-research-job/1", "kind": "backtest", "strategy_version": spec.version_id(),
              "dataset": runner.sha256(DATA), "cost_model": runner.sha256(costs), "seed": 1, "window": WINDOW,
              **extra}  # fmt: skip
        full = runner.run_backtest(bt, json.dumps(dump(spec)).encode(), DATA, costs)
        assert (out[name]["trades"], out[name]["net"]) == (full["trades"], full["net"])
        assert out[name]["gross"] == pytest.approx(
            sum(t["gross"] for t in full["trade_list"]), abs=0.011
        )
        costing = runner.load_costing(costs, gap_policy)
        p = runner.prepare_run(spec, DATA, costing, jobs.Window.model_validate(WINDOW), purpose="development",
                               gap_policy=gap_policy)  # fmt: skip
        direct = engine.run(spec, p.used, p.contract, costing.costs, start=p.start, reject_unsupported_gaps=True,
                            clock_rule=costing.rule, holiday_closures=p.closures, gap_policy=gap_policy,
                            source_minutes=p.frame.source_minutes if gap_policy else None)  # fmt: skip
        assert screening.metrics(direct, p.contract) == out[name]
        assert direct.digest() == full["result_digest"]


def test_metric_definitions_on_known_trades() -> None:
    def trade(side: str, net: float, exit_time: str) -> engine.Trade:
        return engine.Trade(side=side, signal_index=0, entry_index=1, entry_time=exit_time, entry_price=100.0,
                            volume=0.1, stop=99.0, target=None, exit_index=2, exit_time=exit_time,
                            exit_price=101.0, reason="tp", gross=net + 1, net=net)  # fmt: skip

    gold = engine.Contract(
        tick_size=0.01, tick_value=1.0, volume_min=0.01, volume_step=0.01, point=0.01
    )
    nets = [(10.0, "2024-03-29T10:00:00+00:00"), (-5.0, "2024-04-01T10:00:00+00:00"),
            (20.0, "2024-04-01T12:00:00+00:00"), (-15.0, "2024-04-02T10:00:00+00:00")]  # fmt: skip
    m = screening.metrics(
        engine.Result([trade("buy" if n > 0 else "sell", n, t) for n, t in nets], [], {}), gold
    )
    assert (m["trades"], m["net"], m["gross"]) == (4, 10.0, 14.0)
    assert m["profit_factor"] == pytest.approx(30 / 20) and m["win_rate"] == 0.5
    assert m["max_drawdown"] == 15.0  # peak 25 -> 10
    assert m["expectancy_r"] == pytest.approx(
        10 / 4 / 10
    )  # risk = 1.0 x 0.1 lot x 100 per price unit = 10
    assert m["long"] == {"trades": 2, "net": 30.0} and m["short"] == {"trades": 2, "net": -20.0}
    assert m["quarters"] == {"2024Q1": 10.0, "2024Q2": 0.0}
    assert m["daily"] == {"2024-03-29": 10.0, "2024-04-01": 15.0, "2024-04-02": -15.0}
    assert sum(m["sessions"].values()) == pytest.approx(m["net"])  # AD-02: the same nets by session (17:00 NY)
    assert m["top5_share"] == 1.0  # four trades: the five best are all of them
    six = [trade("buy", n, nets[0][1]) for n in (8.0, 6.0, 4.0, 2.0, 1.0, -11.0)]
    assert screening.metrics(engine.Result(six, [], {}), gold)["top5_share"] == pytest.approx(
        21 / 10
    )
    losing = screening.metrics(engine.Result([trade("buy", -1.0, nets[0][1])], [], {}), gold)
    assert losing["top5_share"] is None and losing["profit_factor"] == 0.0
    empty = screening.metrics(engine.Result([], [], {}), gold)
    assert (
        empty["profit_factor"] is None
        and empty["expectancy_r"] is None
        and empty["win_rate"] is None
    )


# ---------------------------------------------------------------------------- refusals
def test_a_window_past_the_holdout_is_refused_before_anything_runs(full: Any) -> None:
    batch = full[0]
    late = {"start": "2026-08-01T00:00:00+00:00", "end": "2026-08-10T00:00:01+00:00"}
    assert refused(screen_job(batch, window=late), batch) == "holdout_refused"
    with pytest.raises(jobs.JobError) as error:
        jobs.parse_spec(screen_job(batch, window=late))
    assert error.value.code == "holdout_refused"


def test_inputs_must_hash_to_the_job(full: Any) -> None:
    batch, job, _ = full
    other = batch_bytes([dump(specs()[0])])
    assert refused(job, other) == "batch_mismatch"
    assert (
        refused(job, batch, thirdparty_bytes(START, n=7000, minutes=1, seed=8))
        == "dataset_mismatch"
    )
    assert refused(job, batch, base=costs_v2("base", rule="fixed_+02")) == "cost_model_mismatch"
    swapped = screen_job(batch, base=STRESS, stress=BASE)
    assert refused(swapped, batch, base=STRESS, stress=BASE) == "cost_scenario_mismatch"
    loose = json.dumps({"format": screening.BATCH_FORMAT, "specs": []}, indent=1).encode()
    assert (
        refused(screen_job(loose), loose) == "invalid_batch"
    )  # a batch file is its canonical JSON
    many = batch_bytes([{}] * 301)
    assert refused(screen_job(many), many) == "invalid_batch"


def test_screening_reads_released_development_data_only() -> None:
    c_span = thirdparty_bytes(
        datetime(2025, 10, 6, tzinfo=UTC), n=4000, minutes=1
    )  # the burned C span
    batch = batch_bytes([dump(specs()[0])])
    window = {"start": "2025-10-07T00:00:00+00:00", "end": "2025-10-08T12:00:00+00:00"}
    assert refused(screen_job(batch, c_span, window=window), batch, c_span) == "screen_span_refused"


def test_an_invalid_spec_is_an_error_and_the_batch_continues() -> None:
    bad = {"strategy_id": "SF-BROKEN"}
    batch = batch_bytes([bad, "not a spec", dump(specs()[0])])
    out = screen(screen_job(batch), batch)
    assert out["complete"] is True and out["processed"] == 3
    first, second, third = out["results"]
    assert first["status"] == second["status"] == "error" and first["scenarios"] is None
    assert first["error"].startswith("invalid_strategy") and second["error"].startswith(
        "invalid_strategy"
    )
    assert first["spec_sha256"] == runner.sha256(runner.canonical(bad))
    assert third["status"] == "ok" and third["spec_sha256"] == specs()[0].version_id()


def test_an_engine_failure_of_one_spec_does_not_abort_the_batch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = engine.run

    def flaky(spec: StrategySpec, *a: Any, **kw: Any) -> engine.Result:
        if spec.timeframe == "M5":
            raise ZeroDivisionError("synthetic engine fault")
        return real(spec, *a, **kw)

    monkeypatch.setattr(engine, "run", flaky)
    batch = batch_bytes([dump(s) for s in specs()[:2]])
    first, second = screen(screen_job(batch), batch)["results"]
    assert first["status"] == "error" and first["error"].startswith(
        "engine_error: ZeroDivisionError"
    )
    assert second["status"] == "ok"


# ---------------------------------------------------------------------------- bounds
def ticking(step: float) -> Callable[[], float]:
    calls = {"n": -1}

    def clock() -> float:
        calls["n"] += 1
        return calls["n"] * step

    return clock


def test_the_time_budget_stops_with_partial_results_deterministically(full: Any) -> None:
    batch, job, complete = full
    budget = {**job, "limits": {"max_specs": 300, "max_seconds": 25}}
    a = screen(
        budget, batch, clock=ticking(10)
    )  # checks at 10, 20, 30 s: the third spec is not started
    b = screen(budget, batch, clock=ticking(10))
    assert runner.canonical(a) == runner.canonical(b)
    assert (a["complete"], a["processed"], a["stopped"]) == (False, 2, "time_budget")
    assert a["results"] == complete["results"][:2]
    capped = screen({**job, "limits": {"max_specs": 1, "max_seconds": 840}}, batch)
    assert (capped["complete"], capped["processed"], capped["stopped"]) == (False, 1, "spec_limit")
    assert capped["results"] == complete["results"][:1]


# ---------------------------------------------------------------------------- the job kind
def test_the_screen_job_is_closed_and_bounded(full: Any) -> None:
    job = full[1]
    spec = jobs.parse_spec(job)
    assert isinstance(spec, jobs.ScreenJob) and "attempt" not in jobs.canonical(spec)
    assert "gap_policy" not in jobs.canonical(spec)
    assert jobs.spec_sha256(spec) == jobs.spec_sha256(
        jobs.parse_spec(json.loads(jobs.canonical(spec)))
    )
    assert jobs.spec_sha256(spec) != jobs.spec_sha256(jobs.parse_spec({**job, "attempt": 2}))
    for change, code in (
        ({"limits": {"max_specs": 301, "max_seconds": 840}}, "invalid_spec"),
        ({"limits": {"max_specs": 10, "max_seconds": 841}}, "invalid_spec"),
        ({"limits": {"max_specs": 0, "max_seconds": 840}}, "invalid_spec"),
        ({"purpose": "validation"}, "invalid_spec"),
        ({"costs": {"base": "a" * 64}}, "invalid_spec"),
        ({"command": "rm -rf /"}, "unknown_field"),
        ({"batch": "../../etc/passwd"}, "invalid_spec"),
    ):
        with pytest.raises(jobs.JobError) as error:
            jobs.parse_spec({**job, **change})
        assert error.value.code == code, change
    ea = {"format": "techi-research-job/1", "kind": "ea_build", "source_tree": "d" * 64,
          "entry": "TechiScalp.mq5", "metaeditor_build": 6328}  # fmt: skip
    with pytest.raises(runner.RunError) as wrong:
        screening.run_screen(ea, b"", DATA, {})
    assert wrong.value.code == "wrong_kind"


def _db(tmp_path: Path) -> Database:
    db = Database(f"sqlite:///{tmp_path / 'q.db'}")
    db.upgrade()
    return db


def test_lease_gives_backtests_priority_over_older_screen_jobs(tmp_path: Path, full: Any) -> None:
    db = _db(tmp_path)
    now = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
    backtest = {"format": "techi-research-job/1", "kind": "backtest", "strategy_version": "a" * 64,
                "dataset": "b" * 64, "cost_model": "c" * 64, "seed": 7, "window": WINDOW}  # fmt: skip
    with db.session() as s:
        older_screen = jobs.submit(s, full[1], operator_id=None, now=now).id
        newer_backtest = jobs.submit(s, backtest, operator_id=None, now=now + timedelta(hours=1)).id
        ea = {"format": "techi-research-job/1", "kind": "ea_build", "source_tree": "d" * 64,
              "entry": "TechiScalp.mq5", "metaeditor_build": 6328}  # fmt: skip
        newest_ea = jobs.submit(s, ea, operator_id=None, now=now + timedelta(hours=2)).id
    with db.session() as s:
        kinds = ("backtest", "ea_build", "screen")
        assert [jobs.lease(s, "w-1", kinds=kinds).id for _ in range(3)] == [  # type: ignore[union-attr]
            newer_backtest,
            newest_ea,
            older_screen,
        ]
        assert jobs.lease(s, "w-1", kinds=kinds) is None
    with db.session() as s:
        assert s.get(ResearchJob, older_screen).kind == "screen"  # type: ignore[union-attr]
    db.dispose()


# ---------------------------------------------------------------------------- runner CLI, broker, worker
def test_the_runner_cli_runs_a_screen_job_and_keeps_the_backtest_command_line(
    tmp_path: Path, full: Any
) -> None:
    batch, job, out = full
    files = {
        "job": runner.canonical(job),
        "batch": batch,
        "dataset": DATA,
        "base": BASE,
        "stress": STRESS,
    }
    for name, raw in files.items():
        (tmp_path / name).write_bytes(raw)
    target = tmp_path / "result.json"
    rc = runner.main(["--kind", "screen", "--job", str(tmp_path / "job"), "--batch", str(tmp_path / "batch"),
                      "--dataset", str(tmp_path / "dataset"), "--costs-base", str(tmp_path / "base"),
                      "--costs-stress", str(tmp_path / "stress"), "--out", str(target)])  # fmt: skip
    document = json.loads(target.read_bytes())
    assert rc == 0 and document["result"] == out
    assert document["result_sha256"] == runner.result_sha256(out)
    with pytest.raises(SystemExit):  # a screen job never takes --strategy, a backtest never --batch
        runner.main(
            ["--kind", "screen", "--job", "j", "--dataset", "d", "--out", "o", "--strategy", "s"]
        )
    with pytest.raises(SystemExit):
        runner.main(["--job", "j", "--dataset", "d", "--out", "o", "--batch", "b"])
    bad = screen_job(batch, dataset=b"x")
    (tmp_path / "job").write_bytes(runner.canonical(bad))
    assert runner.main(["--kind", "screen", "--job", str(tmp_path / "job"), "--batch", str(tmp_path / "batch"),
                        "--dataset", str(tmp_path / "dataset"), "--costs-base", str(tmp_path / "base"),
                        "--costs-stress", str(tmp_path / "stress"), "--out", str(target)]) == runner.EXIT_REFUSED  # fmt: skip
    assert json.loads(target.read_bytes())["error"] == "dataset_mismatch"


def load_worker() -> Any:
    path = ROOT / "deploy" / "research-worker" / "research_worker.py"
    loader = importlib.machinery.SourceFileLoader("techi_research_worker_sf2", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def store_with(tmp_path: Path, batch: bytes, worker: Any) -> Path:
    store = tmp_path / "store"
    for sub in ("strategies", "datasets", "costs"):
        (store / sub).mkdir(parents=True)
    (store / "datasets" / runner.sha256(DATA)).write_bytes(DATA)
    for raw in (BASE, STRESS):
        (store / "costs" / runner.sha256(raw)).write_bytes(raw)
    worker.WorkerStore(store).ensure_screen_batch(runner.sha256(batch), batch)
    return store


class InProcessSandbox:
    """A ``broker.Runner`` that runs the sandbox command's runner arguments in process (no Docker)."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        argv = list(args)
        self.calls.append(argv)
        mounts = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
        inputs = next(m.removesuffix(":/in:ro") for m in mounts if m.endswith(":/in:ro"))
        output = next(m.removesuffix(":/out:rw") for m in mounts if m.endswith(":/out:rw"))
        tail = [
            a.replace("/in/", f"{inputs}/").replace("/out/", f"{output}/")
            for a in argv[argv.index("--job") :]
        ]
        return subprocess.CompletedProcess(argv, runner.main(tail), "", "")


def test_the_worker_store_keeps_screen_batches_by_their_hash(tmp_path: Path, full: Any) -> None:
    worker = load_worker()
    batch = full[0]
    sha = runner.sha256(batch)
    store = worker.WorkerStore(tmp_path)
    assert store.screen_batch(sha) is None
    store.ensure_screen_batch(sha, batch)
    store.ensure_screen_batch(sha, batch)  # idempotent
    assert (
        store.screen_batch(sha) == batch
        and (tmp_path / "screen" / f"{sha}.json").read_bytes() == batch
    )
    with pytest.raises(ValueError):
        store.ensure_screen_batch("0" * 64, batch)  # not its hash
    loose = json.dumps({"format": screening.BATCH_FORMAT, "specs": []}).encode()
    with pytest.raises(ValueError):
        store.ensure_screen_batch(runner.sha256(loose), loose)  # not canonical
    with pytest.raises(ValueError):
        store.screen_batch("../x")
    (tmp_path / "screen" / f"{sha}.json").write_bytes(batch + b" ")
    with pytest.raises(ValueError):
        store.screen_batch(sha)


def test_the_worker_runs_a_screen_job_onto_the_job_only(tmp_path: Path, full: Any) -> None:
    from maq_api.research.importer import EvidenceStore

    worker = load_worker()
    batch, job, out = full
    store = store_with(tmp_path, batch, worker)
    db = _db(tmp_path)
    with db.session() as s:
        job_id = jobs.submit(s, job, operator_id=None).id
    outbox, evidence = tmp_path / "outbox", EvidenceStore(tmp_path / "evidence")
    outbox.mkdir()
    sandbox = InProcessSandbox()
    image = "sha256:" + "e" * 64
    limits = broker.limits_from_manifest(
        json.loads((ROOT / "deploy" / "research-worker" / "limits.json").read_bytes())
    )
    # the resource guard holds a screening job back (a backtest would never be held)
    assert (
        worker.run_one(
            db, store, "w-1", image, limits, outbox, evidence, sandbox, resources=lambda: False
        )
        is False
    )
    with db.session() as s:
        assert s.get(ResearchJob, job_id).state == "queued"  # type: ignore[union-attr]
    assert worker.run_one(
        db, store, "w-1", image, limits, outbox, evidence, sandbox, resources=lambda: True
    )
    with db.session() as s:
        row = s.get(ResearchJob, job_id)
        assert row is not None and row.state == "succeeded" and row.result == out
        assert row.result_sha256 == runner.result_sha256(out)
        from sqlalchemy import text

        assert (
            s.execute(text("SELECT count(*) FROM research_evidence")).scalar() == 0
        )  # never evidence
    assert list(outbox.iterdir()) == [] and not any((tmp_path / "evidence").rglob("*.zip"))
    argv = sandbox.calls[0]
    assert (
        argv[argv.index("--memory") + 1] == "2048m" and argv[argv.index("--network") + 1] == "none"
    )
    assert argv[argv.index(image) + 1 :] == list(broker.SCREEN_ARGS)
    db.dispose()


def test_a_failed_screen_job_fails_with_a_stable_code(tmp_path: Path, full: Any) -> None:
    worker = load_worker()
    batch, job, _ = full
    store = store_with(tmp_path, batch, worker)
    (store / "costs" / runner.sha256(STRESS)).write_bytes(BASE)  # a corrupted store file
    db = _db(tmp_path)
    with db.session() as s:
        job_id = jobs.submit(s, job, operator_id=None).id
    from maq_api.research.importer import EvidenceStore

    assert worker.run_one(db, store, "w-1", "sha256:" + "e" * 64, broker.DEFAULT_LIMITS, tmp_path,
                          EvidenceStore(tmp_path / "ev"), InProcessSandbox(), resources=lambda: True)  # fmt: skip
    with db.session() as s:
        row = s.get(ResearchJob, job_id)
        assert (
            row is not None
            and row.state == "failed"
            and str(row.error).startswith("broker_error: input_hash_mismatch")
        )
    db.dispose()


def test_the_resource_guard_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    worker = load_worker()

    def reader(mem_kb: int, avg10: float) -> Callable[[str], str]:
        files = {"/proc/meminfo": f"MemTotal: 7700000 kB\nMemAvailable: {mem_kb} kB\n",
                 "/proc/pressure/cpu": f"some avg10={avg10} avg60=0.10 avg300=0.35 total=1\n"}  # fmt: skip
        return files.__getitem__

    assert worker.screen_resources_ok(reader(2_000_000, 1.0)) is True
    assert worker.screen_resources_ok(reader(1_000_000, 1.0)) is False  # < 1200 MB available
    assert worker.screen_resources_ok(reader(2_000_000, 25.0)) is False  # CPU pressure
    assert worker.screen_resources_ok(lambda _p: "garbage") is False

    def unreadable(path: str) -> str:
        raise OSError(path)

    assert worker.screen_resources_ok(unreadable) is False
    assert worker.screen_resources_ok(platform="darwin") is True  # nothing to read off Linux
    monkeypatch.setattr(worker, "_read_text", unreadable)
    assert worker.screen_resources_ok(platform="linux") is False


def test_the_launcher_runs_the_fixed_screen_command_with_a_lower_memory_limit(
    tmp_path: Path,
) -> None:
    host = importlib.machinery.SourceFileLoader(
        "techi_research_launcher_sf2", str(ROOT / "deploy" / "host" / "techi-research-launcher")
    )
    spec = importlib.util.spec_from_loader(host.name, host)
    assert spec is not None
    launcher = importlib.util.module_from_spec(spec)
    host.exec_module(launcher)
    base = tmp_path.resolve()
    for folder in ("work", "requests", "results"):
        (base / folder).mkdir()
    image, name = "sha256:" + "a" * 64, "techi-research-0123456789ab-89abcdef"
    cfg = launcher.check_config({"image": image, "uid": os.getuid(), "work_root": str(base / "work"),
                                 "requests": str(base / "requests"), "results": str(base / "results"),
                                 "limits": {"cpus": 2, "memory_mb": 3072, "pids": 64, "wall_seconds": 900,
                                            "cpu_seconds": 900}})  # fmt: skip
    job_dir = base / "work" / "techi-research-x"
    (job_dir / "in").mkdir(parents=True)
    (job_dir / "out").mkdir()
    for f in launcher.SCREEN_INPUT_FILES:
        (job_dir / "in" / f).write_text("x")
    calls: list[list[str]] = []

    def docker(argv: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        calls.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, "", "")

    def request(**change: Any) -> Any:
        body = {
            "format": "techi-research-launch/1",
            "name": name,
            "inputs": str(job_dir / "in"),
            "output": str(job_dir / "out"),
            "image": image,
            "kind": "screen",
            "memory_mb": 2048,
            **change,
        }
        path = base / "requests" / f"{name}.json"
        path.write_text(json.dumps({k: v for k, v in body.items() if v is not None}))
        return launcher.process(cfg, path, run=docker)

    assert request()["returncode"] == 0
    argv = calls.pop()
    assert (
        argv[argv.index("--memory") + 1] == "2048m"
        and argv[argv.index("--memory-swap") + 1] == "2048m"
    )
    assert argv[argv.index(image) + 1 :] == list(broker.SCREEN_ARGS) == list(launcher.SCREEN_ARGS)
    assert argv[: argv.index("--cpus")] == ["docker", "run", "--rm", "--name", name, "--network", "none",
                                           "--read-only", "--cap-drop", "ALL", "--security-opt",
                                           "no-new-privileges"]  # fmt: skip
    assert request(memory_mb=4096)["refused"] == "memory_above_limit"
    assert request(memory_mb=True)["refused"] == "memory_above_limit"
    assert request(kind="shell")["refused"] == "bad_kind"
    assert (
        request(kind=None, memory_mb=None)["refused"] == "unexpected_inputs"
    )  # backtest inputs expected
    assert calls == []


def test_the_worker_hands_a_screen_sandbox_to_the_launcher(tmp_path: Path) -> None:
    worker = load_worker()
    folder = tmp_path / "launch"
    (folder / "requests").mkdir(parents=True)
    (folder / "results").mkdir()
    image, name = "sha256:" + "a" * 64, "techi-research-0123456789ab-89abcdef"
    argv = broker.screen_container_command(image, tmp_path / "w" / "in", tmp_path / "w" / "out",
                                           limits=broker.screen_limits(broker.HARD_LIMITS), name=name)  # fmt: skip
    run = worker.launcher_runner(folder, 5)
    out: dict[str, Any] = {}
    thread = threading.Thread(target=lambda: out.update(done=run(argv)))
    thread.start()
    req = folder / "requests" / f"{name}.json"
    for _ in range(100):
        if req.exists():
            break
        time.sleep(0.05)
    body = json.loads(req.read_text())
    assert body["kind"] == "screen" and body["memory_mb"] == 2048 and body["image"] == image
    (folder / "results" / f"{name}.json").write_text(json.dumps({"image": image, "returncode": 0}))
    thread.join(10)
    assert out["done"].returncode == 0
    backtest = broker.container_command(
        image, tmp_path / "w" / "in", tmp_path / "w" / "out", name=name
    )
    assert (
        "--kind" not in backtest
    )  # the backtest command (and so its launcher request) is unchanged
