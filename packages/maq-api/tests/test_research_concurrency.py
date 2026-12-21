"""Research job concurrency (operator approval 2026-12-21): the host launcher's ``parallel`` / ``cpu_shares`` and the
worker's ``TECHI_WORKER_CONCURRENCY`` slots with trading-first admission. SYNTHETIC jobs only: no Docker, no real
launcher, no database other than a throw-away SQLite file."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.db.models import ResearchJob
from maq_api.db.session import Database
from maq_api.research import jobs

ROOT = Path(__file__).resolve().parents[3]
IMAGE = "sha256:" + "a" * 64
LIMITS = {"cpus": 2, "memory_mb": 3072, "pids": 64, "wall_seconds": 900, "cpu_seconds": 900}
WINDOW = {"start": "2024-03-06T00:00:00+00:00", "end": "2024-03-08T12:00:00+00:00"}


def _load(path: Path, name: str) -> Any:
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture
def host() -> Any:
    return _load(ROOT / "deploy" / "host" / "techi-research-launcher", "techi_research_launcher_concurrency")


@pytest.fixture
def worker() -> Any:
    return _load(ROOT / "deploy" / "research-worker" / "research_worker.py", "techi_research_worker_concurrency")


@pytest.fixture
def cfg(tmp_path: Path, host: Any) -> dict[str, Any]:
    base = tmp_path.resolve()
    for folder in ("work", "requests", "results"):
        (base / folder).mkdir()
    return host.check_config({"image": IMAGE, "uid": os.getuid(), "work_root": str(base / "work"),
                              "requests": str(base / "requests"), "results": str(base / "results"),
                              "limits": dict(LIMITS)})  # fmt: skip


def _name(k: int) -> str:
    return f"techi-research-{k:012x}-{k:08x}"


def _request(cfg: dict[str, Any], k: int) -> Path:
    name = _name(k)
    root = Path(cfg["work_root"]) / name
    (root / "in").mkdir(parents=True)
    (root / "out").mkdir()
    for f in ("job.json", "strategy.json", "dataset.csv", "costs.json"):
        (root / "in" / f).write_text("x")
    path = Path(cfg["requests"]) / f"{name}.json"
    path.write_text(json.dumps({"format": "techi-research-launch/1", "name": name, "inputs": str(root / "in"),
                                "output": str(root / "out"), "image": IMAGE}))  # fmt: skip
    return path


class Docker:
    """A fake ``subprocess.run``: ``barrier`` makes every ``docker run`` wait for the others (proves concurrency)."""

    def __init__(self, barrier: threading.Barrier | None = None, existing: tuple[str, ...] = ()) -> None:
        self.calls: list[list[str]] = []
        self.lock = threading.Lock()
        self.barrier = barrier
        self.existing = existing  # containers ``docker inspect`` knows
        self.missing = "error: no such object"

    def __call__(self, argv: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        with self.lock:
            self.calls.append(list(argv))
        if argv[1] == "inspect":
            if argv[-1] in self.existing:
                return subprocess.CompletedProcess(argv, 0, "running\n", "")
            return subprocess.CompletedProcess(argv, 1, "", self.missing)
        if argv[1] == "run" and self.barrier is not None:
            self.barrier.wait(timeout=10)
        return subprocess.CompletedProcess(argv, 0, "", "")


# ---------------------------------------------------------------------------- launcher
def test_defaults_keep_the_command_byte_for_byte_and_cpu_shares_only_adds_its_flag(host: Any, cfg: dict[str, Any]) -> None:
    base = host.command(cfg, _name(1), "/w/j/in", "/w/j/out")
    assert "--cpu-shares" not in base and "parallel" not in cfg and "cpu_shares" not in cfg
    shared = host.command(host.check_config({**cfg, "cpu_shares": 128, "parallel": 5}), _name(1), "/w/j/in", "/w/j/out")
    at = base.index("--cpus") + 2
    assert shared == [*base[:at], "--cpu-shares", "128", *base[at:]]


@pytest.mark.parametrize("change", [{"parallel": 0}, {"parallel": 11}, {"parallel": True}, {"parallel": "2"},
                                    {"cpu_shares": 1}, {"cpu_shares": 1025}, {"cpu_shares": 1.5},
                                    {"parallel": 2}])  # fmt: skip
def test_the_config_bounds_parallel_and_cpu_shares(host: Any, cfg: dict[str, Any], change: dict[str, Any]) -> None:
    with pytest.raises(SystemExit):
        host.check_config({**cfg, **change})


def test_a_request_is_claimed_once(host: Any, cfg: dict[str, Any]) -> None:
    path = _request(cfg, 1)
    taken = host.claim(path)
    assert taken is not None and taken.name == f".{path.name}.claimed" and not path.exists()
    assert host.claim(path) is None and host.pending(cfg) == []  # a claimed request is never listed again


def test_parallel_requests_run_at_once_each_exactly_once(host: Any, cfg: dict[str, Any]) -> None:
    for k in range(1, 4):
        _request(cfg, k)
    docker = Docker(threading.Barrier(3))
    host.serve_parallel(cfg, 3, run=docker, rounds=1, sleep=lambda _s: None)
    runs = sorted(c[c.index("--name") + 1] for c in docker.calls if c[1] == "run")
    assert runs == [_name(k) for k in range(1, 4)]  # all three together (the barrier), once each
    assert sorted(os.listdir(cfg["requests"])) == []  # no request and no claim left
    for k in range(1, 4):
        body = json.loads((Path(cfg["results"]) / f"{_name(k)}.json").read_text())
        assert body["returncode"] == 0 and body["image"] == IMAGE


def test_never_more_than_parallel_requests_are_taken(host: Any, cfg: dict[str, Any]) -> None:
    for k in range(1, 5):
        _request(cfg, k)
    release = threading.Event()

    def slow(argv: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if argv[1] == "inspect":  # no container of that name: the requests never started
            return subprocess.CompletedProcess(argv, 1, "", "error: no such object")
        release.wait(timeout=10)
        return subprocess.CompletedProcess(argv, 0, "", "")

    def first_round_then_release(_seconds: float) -> None:
        names = os.listdir(cfg["requests"])
        assert sum(n.endswith(".claimed") for n in names) == 2 and sum(not n.startswith(".") for n in names) == 2
        release.set()

    host.serve_parallel(cfg, 2, run=slow, rounds=1, sleep=first_round_then_release)


def test_a_restart_never_runs_a_claimed_request_again(host: Any, cfg: dict[str, Any]) -> None:
    interrupted, finished = _request(cfg, 1), _request(cfg, 2)
    host.claim(interrupted)
    host.claim(finished)
    (Path(cfg["results"]) / f"{_name(2)}.json").write_text(json.dumps({"returncode": 0, "image": IMAGE}))
    docker = Docker()
    host.serve_parallel(cfg, 2, run=docker, rounds=1, sleep=lambda _s: None)
    assert [c for c in docker.calls if c[1] == "run"] == []  # nothing ran again
    assert ["docker", "kill", _name(1)] in docker.calls
    body = json.loads((Path(cfg["results"]) / f"{_name(1)}.json").read_text())
    assert body["refused"] == "interrupted" and body["returncode"] == 126
    assert json.loads((Path(cfg["results"]) / f"{_name(2)}.json").read_text()) == {"returncode": 0, "image": IMAGE}
    assert os.listdir(cfg["requests"]) == []


def test_a_claimed_request_is_validated_under_its_own_name(host: Any, cfg: dict[str, Any]) -> None:
    path = _request(cfg, 1)
    taken = host.claim(path)
    body = host.process(cfg, taken, run=Docker(), filename=path.name)
    assert body["returncode"] == 0 and not taken.exists()
    wrong = host.claim(_request(cfg, 2))
    assert host.process(cfg, wrong, run=Docker(), filename=f"{_name(3)}.json")["refused"] == "bad_name"


def test_any_error_of_a_claimed_request_is_answered_once(host: Any, cfg: dict[str, Any],
                                                         monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    path = _request(cfg, 1)
    taken = host.claim(path)

    def broken(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("unexpected")

    monkeypatch.setattr(host, "process", broken)
    body = host._process_claimed(cfg, taken, path.name, Docker())
    assert body["refused"] == "launcher_error" and not taken.exists()
    written = json.loads((Path(cfg["results"]) / f"{_name(1)}.json").read_text())
    assert written["refused"] == "launcher_error" and "RuntimeError" in written["stderr"]


def test_a_second_serve_is_refused(host: Any, cfg: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RUNTIME_DIRECTORY", raising=False)
    first = host.single_instance(cfg)
    try:
        with pytest.raises(SystemExit, match="single instance"):
            host.single_instance(cfg)
    finally:
        first.close()
    host.single_instance(cfg).close()  # free again once the first one ended


def test_a_request_left_in_place_by_a_stopped_launcher_never_runs_twice(host: Any, cfg: dict[str, Any]) -> None:
    running, done, fresh = _request(cfg, 1), _request(cfg, 2), _request(cfg, 3)
    (Path(cfg["results"]) / f"{_name(2)}.json").write_text(json.dumps({"returncode": 0, "image": IMAGE}))
    docker = Docker(existing=(_name(1),))
    assert sorted(host.recover(cfg, docker)) == [_name(1), _name(2)]
    assert ["docker", "kill", _name(1)] in docker.calls and ["docker", "kill", _name(3)] not in docker.calls
    assert json.loads((Path(cfg["results"]) / f"{_name(1)}.json").read_text())["refused"] == "interrupted"
    assert json.loads((Path(cfg["results"]) / f"{_name(2)}.json").read_text())["returncode"] == 0  # untouched
    assert not running.exists() and not done.exists() and fresh.exists()  # never started: processed normally
    assert host.pending(cfg) == [fresh]


def test_a_docker_error_never_loses_a_recovered_request(host: Any, cfg: dict[str, Any]) -> None:
    host.claim(_request(cfg, 1))

    def docker(argv: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(argv, 60)

    assert host.recover(cfg, docker) == [_name(1)]
    assert json.loads((Path(cfg["results"]) / f"{_name(1)}.json").read_text())["refused"] == "interrupted"
    assert os.listdir(cfg["requests"]) == []


def test_an_unreachable_docker_is_not_an_absent_container(host: Any, cfg: dict[str, Any]) -> None:
    request, docker = _request(cfg, 1), Docker()
    docker.missing = "Cannot connect to the Docker daemon"
    assert host.recover(cfg, docker) == [_name(1)] and not request.exists()  # answered, never run a second time


def test_a_planted_link_is_never_written_through(host: Any, cfg: dict[str, Any], tmp_path: Path,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    victim, results = tmp_path / "victim", Path(cfg["results"])
    victim.write_text("keep")
    for planted in (f".{_name(1)}.tmp", f"{_name(1)}.json", f".{_name(1)}.live.json"):
        (results / planted).symlink_to(victim)
    host._write_result(cfg, _name(1), {"returncode": 0})
    host._write_live(cfg, _name(1), {"x": 1})
    assert victim.read_text() == "keep" and not (results / f"{_name(1)}.json").is_symlink()
    monkeypatch.setattr(host.secrets, "token_hex", lambda _n: "known")
    (results / f".{_name(2)}.known.tmp").symlink_to(victim)
    with pytest.raises(FileExistsError):
        host._write_result(cfg, _name(2), {"returncode": 0})
    assert victim.read_text() == "keep"
    claim = Path(cfg["requests"]) / f".{_name(3)}.json.claimed"
    claim.symlink_to(victim)
    docker = Docker()
    assert host.recover(cfg, docker) == [] and not claim.is_symlink() and docker.calls == []


def test_a_kill_docker_does_not_answer_ends_the_run_and_its_live_sample(host: Any, cfg: dict[str, Any],
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    asked, clock = [], iter([0.0, 1.0, 10_000.0])

    class Client:
        returncode, ended = 0, False

        def communicate(self, timeout: float | None = None) -> tuple[str, str]:
            raise subprocess.TimeoutExpired("docker", timeout or 0)

        def kill(self) -> None:
            self.ended = True

    def silent(argv: list[str], **_: Any) -> Any:
        asked.append(argv)
        raise subprocess.TimeoutExpired(argv, 60)

    monkeypatch.setattr(host.subprocess, "run", silent)
    client = Client()
    code, why, _ = host.run_monitored(cfg, ["docker"], _name(1), "backtest", 900.0, popen=lambda *a, **k: client,
                                      inspect=lambda: "a" * 64, sample=lambda _c: {"memory_current_bytes": 1},
                                      clock=lambda: next(clock))  # fmt: skip
    assert code == 124 and "did not confirm" in why and client.ended and len(asked) == host.KILL_ATTEMPTS
    assert os.listdir(cfg["results"]) == []


# ---------------------------------------------------------------------------- worker: configuration
@pytest.mark.parametrize(("value", "ok"), [("", 1), ("1", 1), ("5", 5), ("10", 10), ("0", None), ("11", None),
                                           ("x", None), ("-2", None)])  # fmt: skip
def test_concurrency_env_is_1_to_10(worker: Any, monkeypatch: pytest.MonkeyPatch, value: str, ok: int | None) -> None:
    monkeypatch.setenv("TECHI_WORKER_CONCURRENCY", value)
    if ok is None:
        with pytest.raises(SystemExit):
            worker._concurrency_from_env()
    else:
        assert worker._concurrency_from_env() == ok


def test_the_pressure_bound_and_the_backtest_memory_are_validated(worker: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from research_engine import broker

    for bad in ("abc", "101", "-1"):
        monkeypatch.setenv("TECHI_WORKER_MAX_CPU_SOME_AVG10", bad)
        with pytest.raises(SystemExit):
            worker._max_psi_from_env()
    monkeypatch.setenv("TECHI_WORKER_MAX_CPU_SOME_AVG10", "35")
    assert worker._max_psi_from_env() == 35.0
    limits = broker.Limits(memory_mb=3072)
    for bad in ("100", "4096", "1g"):
        monkeypatch.setenv("TECHI_WORKER_BACKTEST_MEMORY_MB", bad)
        with pytest.raises(SystemExit):
            worker._backtest_memory_from_env(limits)
    monkeypatch.setenv("TECHI_WORKER_BACKTEST_MEMORY_MB", "")
    assert worker._backtest_memory_from_env(limits) is None
    monkeypatch.setenv("TECHI_WORKER_BACKTEST_MEMORY_MB", "1024")
    assert worker._backtest_memory_from_env(limits) == 1024


def test_one_slot_keeps_the_earlier_request_heartbeat_and_memory(tmp_path: Path, worker: Any) -> None:
    from research_engine import broker

    assert worker.concurrency == 1 and worker.backtest_memory_mb is None
    assert worker.job_memory_mb(broker.Limits(memory_mb=3072), "backtest") == 3072
    beat = tmp_path / "hb.json"
    worker.heartbeat("idle", path=beat)
    assert "running" not in json.loads(beat.read_text())
    worker.heartbeat("slots", "a,b", path=beat, running=2)
    assert json.loads(beat.read_text())["running"] == 2
    (tmp_path / "requests").mkdir()
    (tmp_path / "results").mkdir()
    name = "techi-research-" + "a" * 12 + "-" + "b" * 8
    (tmp_path / "results" / f"{name}.json").write_text(json.dumps({"image": IMAGE, "returncode": 0}))
    run = worker.launcher_runner(tmp_path, 5, backtest_memory=1024)
    assert run(broker.container_command(IMAGE, tmp_path / "in", tmp_path / "out", name=name)).returncode == 0
    assert json.loads((tmp_path / "requests" / f"{name}.json").read_text())["memory_mb"] == 1024


def test_slot_owners_are_distinct_and_valid_and_slot_0_keeps_the_name(worker: Any) -> None:
    owners = [worker.slot_owner("techi-bot-research-1", k) for k in range(10)]
    assert owners[0] == "techi-bot-research-1" and len(set(owners)) == 10
    assert all(jobs._WORKER.fullmatch(o) for o in owners)


# ---------------------------------------------------------------------------- worker: admission
def _host(available_mb: Callable[[], float], psi: Callable[[], float]) -> Callable[[str], str]:
    def read(path: str) -> str:
        if path == "/proc/meminfo":
            return f"MemTotal: 7600000 kB\nMemAvailable: {int(available_mb() * 1024)} kB\n"
        assert path == "/proc/pressure/cpu"
        return f"some avg10={psi():.2f} avg60=0.00 avg300=0.00 total=1\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=1\n"

    return read


def test_admission_reserves_every_running_job_and_reads_pressure(worker: Any, tmp_path: Path) -> None:
    mem, psi, live = [4000.0], [5.0], [0.0]
    adm = worker.SlotAdmission(3, 512, 20.0, read=_host(lambda: mem[0], lambda: psi[0]), live_mb=lambda: live[0])
    assert adm.check(1024)
    adm.started(1024)
    adm.started(1024)  # 4000 + 0 used - 2048 reserved = 1952 >= 1024 + 512
    assert adm.check(1024)
    mem[0] = 3000.0  # enough by MemAvailable alone, but the two running jobs still have 2048 reserved
    assert not adm.check(1024) and "reserved 2048 MB" in worker._admission_reason
    mem[0] = 4000.0
    adm.started(1024)  # every slot is busy
    assert not adm.check(1024) and "slots busy" in worker._admission_reason
    adm.finished(1024)
    # 4000 - 2048 = 1952 ... the two running sandboxes now use 1200 MB, MemAvailable shows it: 2800 + 1200 - 2048
    mem[0], live[0] = 2800.0, 1200.0
    assert adm.check(1024)
    live[0] = 5000.0  # a sample never counts more than was reserved: 1400 + min(5000, 2048) - 2048 < 1536
    mem[0] = 1400.0
    assert not adm.check(1024) and "reserved 2048 MB" in worker._admission_reason
    adm.finished(1024)
    adm.finished(1024)
    mem[0] = 4000.0
    assert adm.running == 0 and adm.check(1024)
    mem[0], psi[0] = 4800.0, 35.0
    assert not adm.check(1024) and "cpu some avg10 35" in worker._admission_reason

    def unreadable(_path: str) -> str:
        raise OSError("no /proc")

    for read in (lambda _p: "garbage", unreadable):
        assert not worker.SlotAdmission(3, 512, 20.0, read=read).check(256)
        assert "fail closed" in worker._admission_reason


def test_only_fresh_samples_of_this_workers_own_sandboxes_make_room(worker: Any, tmp_path: Path) -> None:
    """A sandbox a killed worker left behind, or an old sample, never cancels a reservation."""
    results, now = tmp_path / "results", datetime(2026, 12, 21, 12, tzinfo=UTC)
    results.mkdir()

    def sample(name: str, mb: int, age: int = 5) -> None:
        (results / f".{name}.live.json").write_text(json.dumps(
            {"memory_current_bytes": mb * 1024 * 1024, "sampled_at": (now - timedelta(seconds=age)).isoformat()}))

    worker._ACTIVE.update({"mine": 1024, "big": 1024, "old": 1024, "broken": 1024, "unsampled": 1024})
    sample("mine", 300)
    sample("big", 5000)  # at most its own reservation
    sample("old", 400, age=600)
    sample("orphan", 900)
    (results / ".broken.live.json").write_text("not json")
    assert worker.launcher_live_mb(tmp_path, now=now) == 300.0 + 1024.0
    assert worker.launcher_live_mb(tmp_path / "missing", now=now) == 0.0


def test_a_request_is_active_only_while_the_worker_waits_for_it(worker: Any, tmp_path: Path) -> None:
    for folder in ("requests", "results"):
        (tmp_path / folder).mkdir()
    name, seen = _name(1), {}

    def beat(_name: str) -> None:
        seen.update(worker._ACTIVE)
        (tmp_path / "results" / f"{name}.json").write_text(json.dumps({"returncode": 0, "image": IMAGE}))

    argv = ["docker", "run", "--name", name, "--memory", "3072m", "-v", "/i:/in:ro", "-v", "/o:/out:rw", IMAGE, "--job", "x"]
    assert worker.launcher_runner(tmp_path, 5, beat=beat, backtest_memory=1024)(argv).returncode == 0
    assert seen == {name: 1024} and worker._ACTIVE == {}


# ---------------------------------------------------------------------------- worker: slots on a real queue
@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    database = Database(f"sqlite:///{tmp_path / 'q.db'}")
    database.upgrade()
    yield database
    database.dispose()


def _submit(db: Database, n: int) -> list[str]:
    with db.session() as s:
        ids = [jobs.submit(s, {"format": "techi-research-job/1", "kind": "backtest", "strategy_version": "a" * 64,
                               "dataset": "b" * 64, "cost_model": "c" * 64, "seed": seed, "window": WINDOW},
                           operator_id=None).id for seed in range(n)]  # fmt: skip
        s.commit()
    return ids


def _serve(worker: Any, db: Database, tmp_path: Path, slots: int, **kw: Any) -> None:
    from research_engine import broker

    adm = worker.SlotAdmission(slots, 512, 20.0, read=_host(lambda: 64000.0, lambda: 0.0))
    worker.serve_slots(db, tmp_path, "w-1", IMAGE, broker.Limits(memory_mb=1024), tmp_path, None, None, adm,
                       resources=lambda: True, sleep=lambda _s: None, **kw)  # fmt: skip


def test_slots_lease_distinct_jobs_with_distinct_owners_and_run_them_at_once(
        tmp_path: Path, db: Database, worker: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    ids = _submit(db, 5)
    barrier = threading.Barrier(3)
    seen: list[int] = []

    def execute(spec: Any, *_a: Any, **_k: Any) -> dict[str, Any]:
        barrier.wait(timeout=10)  # breaks unless three jobs run together
        seen.append(spec.seed)
        return {"error": "synthetic", "detail": "concurrency test"}

    monkeypatch.setattr(worker.broker, "execute", execute)
    monkeypatch.setattr(worker, "log", lambda _m: None)
    _serve(worker, db, tmp_path, 3, rounds=3)  # one admission per pass: three passes fill the three slots
    assert sorted(seen) == [0, 1, 2] and worker._consecutive_errors == worker._slot_errors == 0
    with db.session() as s:
        rows = {r.id: r for r in s.query(ResearchJob).all()}
        done = [rows[i] for i in ids if rows[i].state == "failed"]
        assert len(done) == 3 and {r.lease_owner for r in done} == {"w-1", "w-1-s1", "w-1-s2"}
        assert all(r.attempts == 1 for r in done) and [rows[i].state for i in ids[3:]] == ["queued", "queued"]


def test_a_stop_drains_the_running_slots_and_leases_nothing_more(
        tmp_path: Path, db: Database, worker: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    ids = _submit(db, 3)
    stop = threading.Event()
    leases: list[bool] = []  # was the stop already requested when a lease was attempted?
    original = worker.jobs.lease

    def lease(*a: Any, **k: Any) -> Any:
        leases.append(stop.is_set())
        return original(*a, **k)

    def execute(spec: Any, *_a: Any, **_k: Any) -> dict[str, Any]:
        stop.set()  # SIGTERM arrives while the job runs
        time.sleep(0.3)
        return {"error": "synthetic", "detail": "drain test"}

    monkeypatch.setattr(worker.jobs, "lease", lease)
    monkeypatch.setattr(worker.broker, "execute", execute)
    monkeypatch.setattr(worker, "log", lambda _m: None)
    _serve(worker, db, tmp_path, 2, stop=stop.is_set)
    with db.session() as s:
        states = [s.get(ResearchJob, i).state for i in ids]  # type: ignore[union-attr]
    # the running job finished and was recorded before the dispatcher returned; no lease after the stop
    assert states == ["failed", "queued", "queued"] and leases == [False]


def test_nothing_is_leased_when_the_stop_comes_first(tmp_path: Path, db: Database, worker: Any,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    ids = _submit(db, 2)
    monkeypatch.setattr(worker, "log", lambda _m: None)
    _serve(worker, db, tmp_path, 3, stop=lambda: True)
    with db.session() as s:
        assert [s.get(ResearchJob, i).state for i in ids] == ["queued", "queued"]  # type: ignore[union-attr]


def test_a_stop_between_the_pass_and_the_lease_leases_nothing(tmp_path: Path, db: Database, worker: Any,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    ids = _submit(db, 1)
    monkeypatch.setattr(worker, "log", lambda _m: None)
    answers = iter([False])  # the pass begins, then SIGTERM arrives
    _serve(worker, db, tmp_path, 2, stop=lambda: next(answers, True))
    with db.session() as s:
        assert s.get(ResearchJob, ids[0]).state == "queued"  # type: ignore[union-attr]


def test_one_pass_admits_at_most_one_job(tmp_path: Path, db: Database, worker: Any,
                                         monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    ids = _submit(db, 3)
    monkeypatch.setattr(worker.broker, "execute", lambda *_a, **_k: {"error": "synthetic", "detail": "one"})
    monkeypatch.setattr(worker, "log", lambda _m: None)
    _serve(worker, db, tmp_path, 3, rounds=1)
    with db.session() as s:
        assert [s.get(ResearchJob, i).state for i in ids] == ["failed", "queued", "queued"]  # type: ignore[union-attr]


def test_succeeding_slots_never_show_a_succeeded_job_without_its_evidence_to_the_lifecycle(
        tmp_path: Path, db: Database, worker: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from types import SimpleNamespace

    ids = _submit(db, 4)
    imported: list[str] = []
    lock = threading.Lock()
    ticks: list[int] = []
    violations: list[set[str]] = []

    def execute(spec: Any, *_a: Any, **_k: Any) -> dict[str, Any]:
        time.sleep(0.05)
        return {"result": {"seed": spec.seed}, "result_sha256": f"{spec.seed + 1:064x}"}

    def write_evidence(job_raw: dict[str, Any], *_a: Any, **_k: Any) -> Path:
        path = tmp_path / f"bundle-{job_raw['seed']}.zip"
        path.write_text(str(job_raw["seed"]))
        return path

    def import_bundle(_session: Any, data: bytes, **_k: Any) -> Any:
        time.sleep(0.2)  # the window between jobs.complete and the import is wide open
        with lock:
            imported.append(data.decode())
        return SimpleNamespace(key=data.decode(), status="imported")

    def lifecycle() -> None:
        with db.session() as s:
            done = {str(r.spec["seed"]) for r in s.query(ResearchJob).all() if r.state == "succeeded"}
        with lock:
            missing = done - set(imported)
        if missing:  # recorded, not asserted here: the dispatcher catches and logs a lifecycle exception
            violations.append(missing)
        ticks.append(len(done))

    monkeypatch.setattr(worker.broker, "execute", execute)
    monkeypatch.setattr(worker.broker, "write_evidence", write_evidence)
    monkeypatch.setattr(worker, "import_bundle", import_bundle)
    monkeypatch.setattr(worker, "authorization_for", lambda *_a: "synthetic")
    monkeypatch.setattr(worker, "LIFECYCLE_SECONDS", 0)
    monkeypatch.setattr(worker, "log", lambda _m: None)

    def finished() -> bool:
        with db.session() as s:
            return bool(ticks) and all(s.get(ResearchJob, i).state == "succeeded" for i in ids)  # type: ignore[union-attr]

    from research_engine import broker

    adm = worker.SlotAdmission(3, 512, 20.0, read=_host(lambda: 64000.0, lambda: 0.0))
    worker.serve_slots(db, tmp_path, "w-1", IMAGE, broker.Limits(memory_mb=1024), tmp_path, None, None, adm,
                       resources=lambda: True, sleep=lambda _s: time.sleep(0.01), stop=finished,
                       lifecycle=lifecycle)  # fmt: skip
    assert violations == []  # no tick ever saw a succeeded job whose evidence was not imported yet
    assert sorted(imported) == ["0", "1", "2", "3"]  # every job's evidence exactly once
    assert ticks and ticks[-1] == 4 and adm.running == 0


def test_the_lifecycle_runs_in_the_dispatcher_when_nothing_is_leased(
        tmp_path: Path, db: Database, worker: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    calls: list[str] = []
    monkeypatch.setattr(worker, "log", lambda _m: None)
    _serve(worker, db, tmp_path, 3, rounds=1, lifecycle=lambda: calls.append(threading.current_thread().name))
    assert calls == [threading.current_thread().name]  # the main loop, never a slot thread
    _submit(db, 1)
    monkeypatch.setattr(worker, "LIFECYCLE_SECONDS", 0)
    release = threading.Event()

    def execute(*_a: Any, **_k: Any) -> dict[str, Any]:
        release.wait(timeout=10)
        return {"error": "synthetic", "detail": "busy"}

    monkeypatch.setattr(worker.broker, "execute", execute)
    calls.clear()

    def stop_after_three_passes() -> bool:
        passes.append(1)
        if len(passes) >= 8:
            release.set()
        return len(passes) >= 12

    passes: list[int] = []
    _serve(worker, db, tmp_path, 3, stop=stop_after_three_passes, lifecycle=lambda: calls.append("tick"))
    assert calls == []  # a slot was running the whole time: no campaign tick beside it


def test_a_slot_error_is_counted_and_the_slot_freed(tmp_path: Path, db: Database, worker: Any,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    _submit(db, 1)

    def execute(*_a: Any, **_k: Any) -> dict[str, Any]:
        raise RuntimeError("boom")

    monkeypatch.setattr(worker.broker, "execute", execute)
    monkeypatch.setattr(worker, "log", lambda _m: None)
    from research_engine import broker

    adm = worker.SlotAdmission(2, 512, 20.0, read=_host(lambda: 64000.0, lambda: 0.0))
    worker.serve_slots(db, tmp_path, "w-1", IMAGE, broker.Limits(memory_mb=1024), tmp_path, None, None, adm,
                       resources=lambda: True, sleep=lambda _s: None, rounds=1)  # fmt: skip
    assert worker._slot_errors == 1 and adm.running == 0
    beat = tmp_path / "hb.json"
    worker.heartbeat("slots", path=beat)
    assert json.loads(beat.read_text())["consecutive_errors"] == 1  # the healthcheck sees failing slots
