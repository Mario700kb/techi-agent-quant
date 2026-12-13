"""F23 (independent audit 2026-12-13): research-worker heartbeat + Docker healthcheck, stuck-lease reporting and memory
admission. SYNTHETIC jobs only: no Docker, no launcher, no database other than a throw-away SQLite file."""

from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
import json
import sys
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.db.models import ResearchJob
from maq_api.db.session import Database
from maq_api.research import jobs, worker_status
from tools.ci.check_ci_policy import load_compose

ROOT = Path(__file__).resolve().parents[3]
WORKER_DIR = ROOT / "deploy" / "research-worker"
WINDOW = {"start": "2024-03-06T00:00:00+00:00", "end": "2024-03-08T12:00:00+00:00"}
IMAGE = "sha256:" + "e" * 64


def _load(path: Path, name: str) -> Any:
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture
def worker() -> Any:
    return _load(WORKER_DIR / "research_worker.py", "techi_research_worker_f23")


@pytest.fixture(scope="module")
def health() -> Any:
    return _load(WORKER_DIR / "healthcheck.py", "techi_research_worker_health_f23")


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    database = Database(f"sqlite:///{tmp_path / 'q.db'}")
    database.upgrade()
    yield database
    database.dispose()


def _backtest(seed: int) -> dict[str, Any]:
    return {"format": "techi-research-job/1", "kind": "backtest", "strategy_version": "a" * 64,
            "dataset": "b" * 64, "cost_model": "c" * 64, "seed": seed, "window": WINDOW}  # fmt: skip


def _meminfo(*available_mb: int) -> Callable[[str], str]:
    """A ``/proc`` reader that answers MemAvailable values in order (the last one repeats)."""
    values = list(available_mb)

    def read(path: str) -> str:
        assert path == "/proc/meminfo"
        mb = values.pop(0) if len(values) > 1 else values[0]
        return f"MemTotal: 7600000 kB\nMemAvailable: {mb * 1024} kB\n"

    return read


# ---------------------------------------------------------------------------- heartbeat + healthcheck
def _beat(path: Path, **body: Any) -> None:
    path.write_text(json.dumps({"format": "techi-worker-heartbeat/1", "at": time.time(), "phase": "idle",
                                "job": None, "consecutive_errors": 0, **body}))  # fmt: skip


def test_a_fresh_heartbeat_is_healthy(tmp_path: Path, health: Any) -> None:
    beat = tmp_path / "hb.json"
    _beat(beat)
    healthy, reason = health.check(beat, max_age=900, max_errors=30)
    assert healthy and reason.startswith("ok")


def test_a_stale_heartbeat_is_unhealthy(tmp_path: Path, health: Any) -> None:
    beat = tmp_path / "hb.json"
    _beat(beat, at=time.time() - 901, phase="lifecycle")
    healthy, reason = health.check(beat, max_age=900, max_errors=30)
    assert not healthy and "stale" in reason and "lifecycle" in reason


@pytest.mark.parametrize(
    ("body", "why"),
    [
        (None, "no heartbeat"),
        ("not json", "unreadable"),
        ({"format": "other/1", "at": 1.0}, "another format"),
        ({"at": "yesterday"}, "no time"),
        ({"at": time.time() + 3600}, "future"),
        ({"phase": "stopped"}, "stopped"),
        ({"consecutive_errors": 30}, "errors in a row"),
    ],
)
def test_the_healthcheck_fails_closed(tmp_path: Path, health: Any, body: Any, why: str) -> None:
    beat = tmp_path / "hb.json"
    if isinstance(body, dict):
        _beat(beat, **body)
    elif isinstance(body, str):
        beat.write_text(body)
    healthy, reason = health.check(beat, max_age=900, max_errors=30)
    assert not healthy and why in reason


def test_the_worker_writes_the_heartbeat_the_healthcheck_reads(tmp_path: Path, worker: Any, health: Any,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    beat = tmp_path / "hb.json"
    worker.heartbeat("job", "job-1", path=beat)
    body = json.loads(beat.read_text())
    assert body["format"] == health.FORMAT == worker.HEARTBEAT_FORMAT
    assert body["phase"] == "job" and body["job"] == "job-1" and body["consecutive_errors"] == 0
    assert health.check(beat, max_age=900, max_errors=30)[0] is True
    # the same file read 15 minutes later: the stuck worker is unhealthy
    assert health.check(beat, max_age=900, max_errors=30, now=time.time() + 1000)[0] is False
    # the CLI uses the environment and exits 1 / 0
    monkeypatch.setenv("TECHI_WORKER_HEARTBEAT", str(beat))
    assert health.main() == 0
    monkeypatch.setenv("TECHI_WORKER_HEARTBEAT", str(tmp_path / "missing.json"))
    assert health.main() == 1


def test_a_heartbeat_that_cannot_be_written_never_breaks_the_worker(
    tmp_path: Path, worker: Any
) -> None:
    worker.heartbeat("poll", path=tmp_path / "no-such-dir" / "hb.json")  # logged, not raised


def test_the_launcher_wait_beats_and_the_request_is_unchanged(tmp_path: Path, worker: Any) -> None:
    from research_engine import broker

    (tmp_path / "requests").mkdir()
    (tmp_path / "results").mkdir()
    name = "techi-research-" + "a" * 12 + "-" + "b" * 8
    (tmp_path / "results" / f"{name}.json").write_text(
        json.dumps({"image": IMAGE, "returncode": 0})
    )
    beats: list[str] = []
    run = worker.launcher_runner(tmp_path, 5, beat=beats.append)
    argv = broker.container_command(IMAGE, tmp_path / "in", tmp_path / "out", name=name)
    assert run(argv).returncode == 0
    assert beats == [name]
    request = json.loads((tmp_path / "requests" / f"{name}.json").read_text())
    assert set(request) == {
        "format",
        "name",
        "inputs",
        "output",
        "image",
    }  # techi-research-launch/1 unchanged


def test_the_healthcheck_is_standard_library_only_and_wired_into_compose_and_image(
    health: Any,
) -> None:
    tree = ast.parse((WORKER_DIR / "healthcheck.py").read_text())
    imported = {
        a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names
    }
    imported |= {
        n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module
    }
    assert imported <= set(sys.stdlib_module_names) | {"__future__"}
    service = load_compose(ROOT / "compose.research-worker.yaml")["services"]["research-worker"]
    check = service["healthcheck"]
    assert check["test"] == ["CMD", "python", "-I", "/opt/research-worker/healthcheck.py"]
    assert check["interval"] == "60s" and check["retries"] == 3
    env = service["environment"]
    assert env["TECHI_WORKER_HEARTBEAT"] == health.DEFAULT_PATH
    assert env["TECHI_WORKER_HEARTBEAT"].startswith("/tmp/")  # the worker's only writable tmpfs
    assert "/tmp:" in service["tmpfs"][0] and service["read_only"] is True
    dockerfile = (ROOT / "docker" / "research-engine" / "Dockerfile").read_text()
    worker_stage = dockerfile[
        dockerfile.index("FROM runtime AS worker") : dockerfile.index("FROM runtime AS sandbox")
    ]
    assert "deploy/research-worker/healthcheck.py" in worker_stage  # never in the sandbox image


# ---------------------------------------------------------------------------- stuck leases (read-only status)
def test_the_lease_report_finds_the_oldest_lease_and_stuck_jobs(db: Database) -> None:
    now = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)
    with db.session() as s:
        report = worker_status.lease_report(s, now=now)
        assert report["active"] == report["expired"] == 0 and report["stuck"] is False
        assert report["oldest_active"] is None and report["oldest_queued_age_seconds"] is None
        for seed in (1, 2):
            jobs.submit(s, _backtest(seed), operator_id=None, now=now)
        first = jobs.lease(s, "w-1", kinds=("backtest",), now=now)
        second = jobs.lease(s, "w-1", kinds=("backtest",), now=now + timedelta(minutes=5))
        assert first is not None and second is not None
    with db.session() as s:
        report = worker_status.lease_report(s, now=now + timedelta(minutes=10))
        assert report["active"] == 2 and report["stuck"] is False
        assert report["oldest_active"]["job_id"] == first.id
        assert report["oldest_active"]["age_seconds"] == 600.0
        assert report["oldest_active"]["leased_at_basis"] == "derived"
        # past the worker's own launcher deadline the lease is not progressing
        late = worker_status.lease_report(s, now=now + timedelta(minutes=19))
        assert late["stuck"] is True and late["expired"] == 0
        # a dead worker: the lease expired (jobs.lease would hand it out again)
        dead = worker_status.lease_report(s, now=now + timedelta(minutes=31))
        assert dead["expired"] == 1 and dead["active"] == 1 and dead["stuck"] is True
        assert worker_status.leasable(s, "backtest", now=now + timedelta(minutes=31)) is True
        assert worker_status.leasable(s, "backtest", now=now + timedelta(minutes=10)) is False
        assert s.get(ResearchJob, first.id).state == "leased"  # type: ignore[union-attr]  # read only


def test_the_research_overview_reports_the_leases(client: TestClient) -> None:
    body = client.get("/api/v1/research/overview").json()
    leases = body["worker_leases"]
    assert leases["format"] == "techi-worker-leases/1"
    assert (
        leases["active"] == 0 and leases["stuck"] is False and "never evidence" in leases["notice"]
    )


# ---------------------------------------------------------------------------- memory admission
class _Recorder:
    """Stands in for ``broker.execute``: records which job ran and fails it with a stable code (no sandbox)."""

    def __init__(self) -> None:
        self.ran: list[int] = []

    def __call__(self, spec: Any, store: Path, **_: Any) -> dict[str, Any]:
        self.ran.append(spec.seed)
        return {"error": "synthetic", "detail": "F23 test"}


def _run(worker: Any, db: Database, tmp_path: Path, read: Callable[[str], str]) -> bool:
    from research_engine import broker

    def admission(required: int) -> bool:
        return bool(worker.memory_admission(required, read, reserve_mb=512))

    return bool(worker.run_one(db, tmp_path, "w-1", IMAGE, broker.Limits(memory_mb=3072), tmp_path, None,
                               None, resources=lambda: True, admission=admission))  # fmt: skip


def test_constrained_memory_defers_the_second_job_and_enough_memory_runs_it(
    tmp_path: Path, db: Database, worker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder = _Recorder()
    monkeypatch.setattr(worker.broker, "execute", recorder)
    lines: list[str] = []
    monkeypatch.setattr(worker, "log", lines.append)
    with db.session() as s:
        ids = [jobs.submit(s, _backtest(seed), operator_id=None).id for seed in (1, 2)]
    # first job: 5000 MB available >= 3072 + 512 -> runs
    assert _run(worker, db, tmp_path, _meminfo(5000)) is True and recorder.ran == [1]
    # second job while the host is constrained: deferred, stays queued (never leased, failed or dropped)
    for _ in range(3):
        assert _run(worker, db, tmp_path, _meminfo(3000)) is False
    assert recorder.ran == [1]
    with db.session() as s:
        row = s.get(ResearchJob, ids[1])
        assert row is not None and row.state == "queued" and row.attempts == 0
    assert worker._deferred_since is not None
    assert (
        sum("deferred until the host has memory" in line for line in lines) == 1
    )  # logged once, not per pass
    assert any("MemAvailable 3000 MB < sandbox 3072 MB + reserve 512 MB" in line for line in lines)
    # memory back: the deferred job runs
    assert _run(worker, db, tmp_path, _meminfo(6000)) is True and recorder.ran == [1, 2]
    assert worker._deferred_since is None and any("resumed after" in line for line in lines)
    with db.session() as s:
        assert {s.get(ResearchJob, i).state for i in ids} == {"failed"}  # type: ignore[union-attr]


def test_a_deferred_backtest_also_holds_screening_back(tmp_path: Path, worker: Any,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    calls: list[str] = []
    monkeypatch.setattr(worker, "log", lambda _m: None)
    monkeypatch.setattr(worker, "_leasable", lambda _s, kind: kind == "backtest")
    monkeypatch.setattr(worker.jobs, "lease", lambda _s, _w, *, kinds: calls.append(kinds[0]))

    class Session:
        def __enter__(self) -> Session:
            return self

        def __exit__(self, *a: Any) -> None:
            return None

    class Db:
        def session(self) -> Session:
            return Session()

    from research_engine import broker

    args = (Db(), tmp_path, "w", IMAGE, broker.Limits(memory_mb=3072), tmp_path, None, None)
    assert worker.run_one(*args, resources=lambda: True, admission=lambda _mb: False) is False
    assert calls == []  # neither kind leased
    # only the screen's smaller sandbox fits and no backtest waits: screening may run
    monkeypatch.setattr(worker, "_leasable", lambda _s, kind: False)
    assert worker.run_one(*args, resources=lambda: True, admission=lambda mb: mb <= 2048) is False
    assert calls == ["screen"]


def test_admission_reads_the_host_and_fails_closed(
    worker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worker, "log", lambda _m: None)
    assert worker.memory_admission(3072, _meminfo(3584), reserve_mb=512) is True
    assert worker.memory_admission(3072, _meminfo(3583), reserve_mb=512) is False
    assert worker.memory_admission(2048, _meminfo(2560), reserve_mb=512) is True
    assert worker.memory_admission(3072, lambda _p: "garbage", reserve_mb=0) is False

    def unreadable(path: str) -> str:
        raise OSError(path)

    assert worker.memory_admission(3072, unreadable) is False
    assert worker.memory_admission(3072, platform="darwin") is True  # nothing to read off Linux
    monkeypatch.setattr(worker, "_read_text", unreadable)
    assert worker.memory_admission(3072, platform="linux") is False
    assert (
        worker.job_memory_mb(None, "backtest") == 3072
    )  # unknown limits: the hard cap, never zero
    from research_engine import broker

    assert worker.job_memory_mb(broker.Limits(memory_mb=3072), "screen") == broker.SCREEN_MEMORY_MB


def test_the_reserve_setting_is_bounded(worker: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TECHI_WORKER_HOST_RESERVE_MB", raising=False)
    assert worker._reserve_from_env() == worker.HOST_RESERVE_MB_DEFAULT == 512
    monkeypatch.setenv("TECHI_WORKER_HOST_RESERVE_MB", "1024")
    assert worker._reserve_from_env() == 1024
    for bad in ("-1", "lots", "4097"):
        monkeypatch.setenv("TECHI_WORKER_HOST_RESERVE_MB", bad)
        with pytest.raises(SystemExit):
            worker._reserve_from_env()
    service = load_compose(ROOT / "compose.research-worker.yaml")["services"]["research-worker"]
    assert (
        service["environment"]["TECHI_WORKER_HOST_RESERVE_MB"]
        == "${TECHI_WORKER_HOST_RESERVE_MB:-512}"
    )


def test_a_long_deferral_is_flagged_starved_and_an_empty_queue_logs_nothing(
    tmp_path: Path, db: Database, worker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines: list[str] = []
    monkeypatch.setattr(worker, "log", lines.append)
    assert (
        _run(worker, db, tmp_path, _meminfo(1000)) is False
    )  # nothing queued: no deferral, no line
    assert lines == [] and worker._deferred_since is None
    with db.session() as s:
        jobs.submit(s, _backtest(9), operator_id=None)
    assert _run(worker, db, tmp_path, _meminfo(1000)) is False
    monkeypatch.setattr(
        worker, "_deferred_since", time.monotonic() - worker.ADMISSION_STARVED_SECONDS - 1
    )
    monkeypatch.setattr(worker, "_deferred_logged", 0.0)
    assert _run(worker, db, tmp_path, _meminfo(1000)) is False
    assert any(
        "admission deferred STARVED: backtest: MemAvailable 1000 MB" in line for line in lines
    )
