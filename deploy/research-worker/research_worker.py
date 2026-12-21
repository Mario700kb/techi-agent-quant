"""OD-09 production research worker (2026-12-04): the control plane that runs queued backtests, one at a time.

Runs inside the research-engine image (``compose.research-worker.yaml``) and composes the existing pieces only:

* ``jobs.lease`` takes the oldest queued backtest (concurrency 1: one worker, one job at a time; a lease left by a
  crashed worker expires after 30 minutes and the job is leased again);
* ``broker.execute`` stages the job's inputs from the read-only input store (each checked against the job's hash);
  the sandbox is started by the HOST launcher (``deploy/host/techi-research-launcher``): this worker has NO Docker
  socket. It writes one request (job name + its staged in/out directories + the image it expects) and waits for the
  result; the launcher accepts only its own approved image and runs one fixed command (``--network none --read-only
  --cap-drop ALL no-new-privileges``, non-root, no credential, no database, inputs read-only, one empty output
  directory, the configured limits, a wall-clock kill). The runner re-checks the hold-out, the span register
  (U / V / H refused for development), warm-up and the derived-data rules;
* ``jobs.complete`` / ``jobs.fail`` record the outcome; a succeeded container run is sealed as a
  ``techi-research-evidence/1`` bundle (``broker.write_evidence``) and imported (``importer.import_bundle``) into the
  API's evidence store, so the dashboard shows it. ``authorization`` is ``synthetic`` when the dataset header says
  ``source=synthetic`` (never learning-eligible, never counted in N_raw), else ``authorized_dev`` (an accepted research
  trial: it counts in N_raw, OD-17).

SF2-04 screening: a ``screen`` job is leased only when no backtest is queued (full evaluations keep priority) and only
while the host has room (``screen_resources_ok``: MemAvailable >= 1200 MB and CPU PSI some avg10 <= 20, fail closed on
Linux). Its batch comes from the input store's ``screen/<sha256>.json`` (``WorkerStore.ensure_screen_batch``), the
sandbox runs with at most 2048 MB (``broker.SCREEN_MEMORY_MB``, the launcher request's ``memory_mb``), and the result
document is stored on the job ONLY: screening is never sealed as evidence and never imported.

F23 (independent audit 2026-12-13) liveness and admission:

* heartbeat: every loop pass (and every ``HEARTBEAT_EVERY_SECONDS`` while waiting for the launcher) the worker replaces
  ``TECHI_WORKER_HEARTBEAT`` (default ``/tmp/techi-research-worker.heartbeat.json``, the container's tmpfs) with
  ``techi-worker-heartbeat/1`` (wall time, phase, job id). ``healthcheck.py`` (stdlib only, the compose healthcheck)
  fails when it is missing, unreadable or older than ``TECHI_WORKER_HEARTBEAT_MAX_AGE_SECONDS``. A fresh heartbeat
  says the loop is alive, never that a backtest succeeded;
* memory admission: before a job is LEASED (so a deferred job stays queued, never dropped or failed), host
  MemAvailable must cover the job's own sandbox memory limit plus ``TECHI_WORKER_HOST_RESERVE_MB`` (default
  ``HOST_RESERVE_MB_DEFAULT``, bounded to ``HOST_RESERVE_MB_MAX``). A deferral is logged at most once a minute with its
  duration; after ``ADMISSION_STARVED_SECONDS`` the line says STARVED. While a backtest is deferred no screening job
  starts either (backtests keep priority). The launcher protocol is unchanged.

Concurrency (2026-12-21, operator approval): ``TECHI_WORKER_CONCURRENCY`` (1..``CONCURRENCY_MAX``, default 1 = one job
at a time, the loop above unchanged). With N > 1 the main loop is a dispatcher with N job slots (threads) in this one
process; slot 0 leases under ``TECHI_WORKER_NAME`` (an in-flight lease stays valid), slot k under ``<name>-s<k>`` (each
lease owner distinct; ``jobs.lease`` stays the atomic conditional update, so no job is ever leased twice). Campaign
lifecycle, confirmatory and factor-study ticks stay in the main loop and run only while no slot runs (as with one
slot: a campaign never sees a succeeded job before its evidence is imported). At most one job is admitted per pass,
checked under ONE lock (``SlotAdmission``): fewer than N jobs run; host MemAvailable + what the running sandboxes use
(the launcher's live samples) - the full memory reserved by every running job covers the new job's sandbox memory +
the host reserve; CPU pressure ``some avg10`` <= ``TECHI_WORKER_MAX_CPU_SOME_AVG10`` (default 20). Unreadable host
files refuse (fail closed). The launcher's ``parallel`` must be >= N + 1 (a confirmatory look needs its own request).
So the number of running jobs drops by itself when the trading services or the host need the resources.
``TECHI_WORKER_BACKTEST_MEMORY_MB`` (256..the limits' memory, default = the limits' memory, the earlier request byte for
byte) is sent as the launcher request's validated lower ``memory_mb`` of a backtest and used for its admission. On
SIGTERM nothing new is leased and every running slot finishes (its result is recorded and imported) before exit.
Results depend only on the job specification and its inputs, never on N.

The database password is read from a secret file and never put on a command line. Nothing here reaches a broker.
"""

from __future__ import annotations

import functools
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from maq_api.db.session import Database
from maq_api.research import jobs
from maq_api.research.importer import EvidenceStore, ImportRefused, import_bundle
from research_engine import broker, runner

POLL_SECONDS = 10
LIFECYCLE_SECONDS = 30  # campaign orchestration and exploratory PAPER while the queue is idle
STOP = False
LAUNCH_FORMAT = "techi-research-launch/1"
LAUNCH_MARGIN_SECONDS = (
    120  # the launcher kills the sandbox at the wall limit; this only bounds the wait
)
#: SF2-04 resource guard: no screening sandbox starts below this available memory or above this CPU pressure
SCREEN_MIN_MEM_AVAILABLE_MB = 1200
SCREEN_MAX_CPU_SOME_AVG10 = 20.0
GUARD_LOG_SECONDS = 60
_guard_logged = 0.0
_SHA = re.compile(r"^[0-9a-f]{64}$")
#: F23 heartbeat (read by deploy/research-worker/healthcheck.py; same format name there)
HEARTBEAT_FORMAT = "techi-worker-heartbeat/1"
HEARTBEAT_DEFAULT = "/tmp/techi-research-worker.heartbeat.json"  # noqa: S108 (private tmpfs)
HEARTBEAT_EVERY_SECONDS = 15
_heartbeat_path: Path | None = None
#: job-loop errors in a row (database unreachable, ...): the healthcheck fails above its limit
_consecutive_errors = 0
#: F23 memory admission: MemAvailable >= the job's sandbox memory limit + this reserve (MiB) before a job is leased
HOST_RESERVE_MB_DEFAULT = 512
HOST_RESERVE_MB_MAX = 4096
ADMISSION_STARVED_SECONDS = 1800
host_reserve_mb = HOST_RESERVE_MB_DEFAULT
_deferred_since: float | None = None
_deferred_logged = 0.0
_admission_reason = ""
#: concurrency (``TECHI_WORKER_CONCURRENCY``): job slots of this one process; 1 = the earlier loop
CONCURRENCY_MAX = 10
concurrency = 1
#: slot admission: the CPU pressure bound
MAX_CPU_SOME_AVG10_DEFAULT = 20.0
max_cpu_some_avg10 = MAX_CPU_SOME_AVG10_DEFAULT
#: ``TECHI_WORKER_BACKTEST_MEMORY_MB``: a backtest sandbox's lower memory limit (None = the limits' memory, unchanged)
backtest_memory_mb: int | None = None
#: the heartbeat file and the error counters are shared by the slot threads; ``_slot_errors``: failed jobs in a row
_STATE_LOCK = threading.Lock()
_slot_errors = 0
#: the sandboxes this worker is waiting for: launcher request name -> the memory it reserved (MiB)
_ACTIVE: dict[str, int] = {}
LIVE_MAX_AGE_SECONDS = 60  # the launcher samples every 10 s


def _stop(*_: Any) -> None:
    global STOP
    STOP = True


def log(message: str) -> None:
    print(
        f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} research-worker {message}",
        flush=True,
    )


def env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        sys.exit(f"research-worker: {name} is required")
    return value


def heartbeat(phase: str, job: str | None = None, *, path: Path | None = None, running: int | None = None) -> None:
    """F23: atomically replace the heartbeat file (``techi-worker-heartbeat/1``). Never raises: a heartbeat that cannot
    be written goes stale, and the healthcheck reports it; the work itself is not interrupted."""
    target = path or _heartbeat_path
    if target is None:
        return
    body = {"format": HEARTBEAT_FORMAT, "at": time.time(), "pid": os.getpid(), "phase": phase, "job": job,
            "consecutive_errors": _consecutive_errors + _slot_errors,
            "admission_deferred_since": None if _deferred_since is None
            else round(time.time() - (time.monotonic() - _deferred_since), 3)}  # fmt: skip
    if running is not None:  # concurrency > 1: the slots in use (absent with one slot: the earlier body)
        body["running"] = running
    try:
        with _STATE_LOCK:  # slot threads beat while their sandboxes run: one writer at a time
            tmp = target.with_name(f".{target.name}.tmp")
            tmp.write_text(json.dumps(body), encoding="utf-8")
            os.replace(tmp, target)
    except OSError as error:
        log(f"heartbeat not written: {error.__class__.__name__}")


def _count_error(*, slot: bool = False) -> None:
    global _consecutive_errors, _slot_errors
    with _STATE_LOCK:
        if slot:
            _slot_errors += 1
        else:
            _consecutive_errors += 1


def _slot_ok() -> None:
    global _slot_errors
    with _STATE_LOCK:
        _slot_errors = 0


def _clear_errors() -> None:
    global _consecutive_errors
    with _STATE_LOCK:
        _consecutive_errors = 0


def database_url() -> str:
    parts = urllib.parse.urlsplit(env("TECHI_WORKER_DATABASE_URL"))
    password = Path(env("TECHI_WORKER_DB_PASSWORD_FILE")).read_text(encoding="utf-8").strip()
    netloc = f"{parts.username}:{urllib.parse.quote(password, safe='')}@{parts.hostname}:{parts.port or 5432}"
    return urllib.parse.urlunsplit(parts._replace(netloc=netloc))


def launcher_runner(folder: Path, wall_seconds: int,
                    beat: Callable[[str], None] | None = None,
                    on_result: Callable[[str, dict[str, Any]], None] | None = None,
                    backtest_memory: int | None = None) -> Any:  # fmt: skip
    """A ``broker.Runner`` that hands the sandbox to the host launcher instead of calling Docker.

    From the broker's fixed command it takes only the container name, the two staged directories and the image; the
    launcher rebuilds the command from its own root-owned config and refuses any other image or path. ``beat`` (F23)
    is called with the container name every ``HEARTBEAT_EVERY_SECONDS`` of the (deadline-bounded) wait; the request
    and result files are unchanged."""

    def run(args: list[str]) -> subprocess.CompletedProcess[str]:
        argv = list(args)
        name = argv[argv.index("--name") + 1]
        mounts = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
        inputs = next(m.removesuffix(":/in:ro") for m in mounts if m.endswith(":/in:ro"))
        output = next(m.removesuffix(":/out:rw") for m in mounts if m.endswith(":/out:rw"))
        image = argv[argv.index("--job") - 1]
        request: dict[str, Any] = {
            "format": LAUNCH_FORMAT,
            "name": name,
            "inputs": inputs,
            "output": output,
            "image": image,
        }
        if (
            "--kind" in argv and argv[argv.index("--kind") + 1] == "screen"
        ):  # SF2-04 (backtests: unchanged)
            request["kind"] = "screen"
            request["memory_mb"] = int(argv[argv.index("--memory") + 1].removesuffix("m"))
        elif backtest_memory is not None:  # TECHI_WORKER_BACKTEST_MEMORY_MB: a validated LOWER limit (absent: unchanged)
            request["memory_mb"] = backtest_memory
        requests, results = folder / "requests", folder / "results"
        with _STATE_LOCK:
            _ACTIVE[name] = int(request.get("memory_mb") or argv[argv.index("--memory") + 1].removesuffix("m"))
        try:
            return wait(argv, name, image, request, requests, results)
        finally:
            with _STATE_LOCK:
                _ACTIVE.pop(name, None)

    def wait(argv: list[str], name: str, image: str, request: dict[str, Any], requests: Path,
             results: Path) -> subprocess.CompletedProcess[str]:  # fmt: skip
        tmp = requests / f".{name}.tmp"
        tmp.write_text(json.dumps(request), encoding="utf-8")
        os.replace(tmp, requests / f"{name}.json")
        result_file = results / f"{name}.json"
        deadline = time.monotonic() + wall_seconds + LAUNCH_MARGIN_SECONDS
        last_beat = 0.0
        while time.monotonic() < deadline:
            if beat is not None and time.monotonic() - last_beat >= HEARTBEAT_EVERY_SECONDS:
                last_beat = time.monotonic()
                beat(name)
            if result_file.exists():
                body = json.loads(result_file.read_text(encoding="utf-8"))
                result_file.unlink(missing_ok=True)
                if on_result is not None:  # v03.22.0: the finished sandbox into the execution monitor
                    on_result(name, body)
                if body.get("image") != image:
                    return subprocess.CompletedProcess(argv, 126, "", "launcher ran another image")
                stderr = str(body.get("stderr", ""))
                if body.get("refused"):
                    stderr = f"launcher refused: {body['refused']}: {stderr}"
                return subprocess.CompletedProcess(argv, int(body.get("returncode", 1)), "", stderr)
            time.sleep(1)
        return subprocess.CompletedProcess(argv, 124, "", "no launcher result before the deadline")

    return run


def authorization_for(store: Path, dataset_sha: str) -> str:
    """``synthetic`` only when the staged dataset's own header declares it; anything else is development data."""
    path = store / "datasets" / dataset_sha
    try:
        head = runner.header(path.read_bytes()[: 64 * 1024])
    except Exception:
        return "authorized_dev"
    return "synthetic" if head.get("source") == "synthetic" else "authorized_dev"


def _read_text(path: str) -> str:
    with open(path, encoding="ascii") as handle:
        return handle.read()


def screen_resources_ok(
    read: Callable[[str], str] | None = None, *, platform: str = sys.platform
) -> bool:
    """SF2-04: may a screening sandbox start now? MemAvailable (``/proc/meminfo``) >= ``SCREEN_MIN_MEM_AVAILABLE_MB``
    and CPU pressure (``/proc/pressure/cpu`` ``some avg10``) <= ``SCREEN_MAX_CPU_SOME_AVG10``. On Linux an unreadable
    or unparsable file refuses (fail closed); elsewhere (development, tests) there is nothing to read unless a reader
    is injected."""
    if read is None:
        if not platform.startswith("linux"):
            return True
        read = _read_text
    try:
        mem = next(
            line for line in read("/proc/meminfo").splitlines() if line.startswith("MemAvailable:")
        )
        available_mb = int(mem.split()[1]) / 1024  # kB
        some = next(
            line for line in read("/proc/pressure/cpu").splitlines() if line.startswith("some ")
        )
        avg10 = float(dict(part.split("=", 1) for part in some.split()[1:])["avg10"])
    except (OSError, StopIteration, ValueError, KeyError, IndexError):
        _guard_log("screening paused: host resources unreadable (fail closed)")
        return False
    if available_mb < SCREEN_MIN_MEM_AVAILABLE_MB or avg10 > SCREEN_MAX_CPU_SOME_AVG10:
        _guard_log(
            f"screening paused: MemAvailable {available_mb:.0f} MB, cpu some avg10 {avg10:g}"
        )
        return False
    return True


def _guard_log(message: str) -> None:
    global _guard_logged
    if time.monotonic() - _guard_logged >= GUARD_LOG_SECONDS or _guard_logged == 0.0:
        _guard_logged = time.monotonic()
        log(message)


def job_memory_mb(limits: broker.Limits | None, kind: str) -> int:
    """The sandbox memory limit a job of ``kind`` runs with: the worker's limits (the launcher's own config for a
    backtest is the same 3072 MiB), a screening job at most ``broker.SCREEN_MEMORY_MB``."""
    memory = int(getattr(limits, "memory_mb", 0) or broker.HARD_LIMITS.memory_mb)
    if kind == "backtest" and backtest_memory_mb is not None:
        return min(memory, backtest_memory_mb)
    return min(memory, broker.SCREEN_MEMORY_MB) if kind == "screen" else memory


def memory_admission(required_mb: int, read: Callable[[str], str] | None = None, *,
                     platform: str = sys.platform, reserve_mb: int | None = None) -> bool:  # fmt: skip
    """F23: may a sandbox with ``required_mb`` start now? Host MemAvailable (``/proc/meminfo``; inside the container it
    is the host's) >= ``required_mb`` + the host reserve. On Linux an unreadable or unparsable file refuses (fail
    closed: the job only waits); elsewhere (development, tests) there is nothing to read unless a reader is given."""
    if read is None:
        if not platform.startswith("linux"):
            return True
        read = _read_text
    global _admission_reason
    reserve = host_reserve_mb if reserve_mb is None else reserve_mb
    try:
        mem = next(
            line for line in read("/proc/meminfo").splitlines() if line.startswith("MemAvailable:")
        )
        available_mb = int(mem.split()[1]) / 1024  # kB
    except (OSError, StopIteration, ValueError, IndexError):
        _admission_reason = "host memory unreadable (fail closed)"
        return False
    if available_mb < required_mb + reserve:
        _admission_reason = (
            f"MemAvailable {available_mb:.0f} MB < sandbox {required_mb} MB + reserve {reserve} MB"
        )
        return False
    return True


def _admission_log(reason: str) -> None:
    """Rate-limited (``GUARD_LOG_SECONDS``) deferral line with how long jobs have been deferred (only logged when a
    job is actually waiting: ``_defer``)."""
    global _deferred_logged
    now = time.monotonic()
    if _deferred_logged and now - _deferred_logged < GUARD_LOG_SECONDS:
        return
    _deferred_logged = now
    waited = 0.0 if _deferred_since is None else now - _deferred_since
    starved = " STARVED" if waited >= ADMISSION_STARVED_SECONDS else ""
    log(f"admission deferred{starved}: {reason}; waiting {waited:.0f} s (the job stays queued)")


def _defer(kind: str) -> bool:
    """A leasable job of ``kind`` is held back by admission: start (or keep) the deferral clock. Returns False (no
    job leased) for ``run_one``."""
    global _deferred_since
    if _deferred_since is None:
        _deferred_since = time.monotonic()
        log(f"admission: a queued {kind} job is deferred until the host has memory (never dropped)")
    _admission_log(f"{kind}: {_admission_reason or 'refused by the admission check'}")
    return False


def _admitted(how: str) -> None:
    """The deferral (if any) is over: a job was leased, or none is waiting any more."""
    global _deferred_since, _deferred_logged
    if _deferred_since is not None:
        log(f"admission: {how} after {time.monotonic() - _deferred_since:.0f} s of deferral")
    _deferred_since = None
    _deferred_logged = 0.0


def _leasable(session: Any, kind: str) -> bool:
    """Read-only peek used only when admission refuses (to log a real deferral). An unreadable answer counts as a
    waiting job (conservative: nothing is leased either way)."""
    from maq_api.research import worker_status

    try:
        return worker_status.leasable(session, kind)
    except Exception:
        return True


def run_screen(database: Database, store: Path, worker: str, image: str, limits: broker.Limits,
               launch: Any, job_id: str, spec: jobs.ScreenJob) -> None:  # fmt: skip
    """One leased screening job: the result on the job only (never evidence); a failure is a stable code."""
    log(f"leased {job_id} screen {spec.batch[:12]} on {spec.dataset[:12]} ({spec.purpose})")
    started = time.monotonic()
    try:
        document = broker.execute_screen(spec, store, image=image, limits=limits, run=launch)
    except broker.BrokerError as error:
        document = {"error": "broker_error", "detail": str(error)}
    with database.session() as session:
        if "result" not in document:
            jobs.fail(session, job_id, worker,
                      reason=f"{document.get('error')}: {document.get('detail', '')}")  # fmt: skip
            log(
                f"job {job_id} failed: {document.get('error')} {str(document.get('detail', ''))[:200]}"
            )
            return
        jobs.complete(session, job_id, worker, result_sha256=document["result_sha256"],
                      result=document["result"])  # fmt: skip
    result = document["result"]
    log(f"job {job_id} screened {result['processed']} spec(s) (stopped {result['stopped']}) "
        f"in {time.monotonic() - started:.1f} s")  # fmt: skip


def run_one(database: Database, store: Path, worker: str, image: str, limits: broker.Limits,
            outbox: Path, evidence: EvidenceStore, launch: Any,
            resources: Callable[[], bool] = screen_resources_ok,
            admission: Callable[[int], bool] | None = None) -> bool:  # fmt: skip
    """One job, if any: a backtest first; a screening job only when no backtest is queued and ``resources`` allow
    it. F23: a job is leased only when ``admission(<its sandbox memory MiB>)`` allows it (default
    ``memory_admission``); otherwise it stays queued (deferred, logged) and, while a backtest is deferred, no screening
    job starts. Returns whether a job was leased."""
    leased = lease_next(database, worker, limits, admission or memory_admission, resources)
    if leased is None:
        return False
    execute_leased(database, store, worker, image, limits, outbox, evidence, launch, *leased)
    return True


def lease_next(database: Database, worker: str, limits: broker.Limits, admit: Callable[[int], bool],
               resources: Callable[[], bool]) -> tuple[str, dict[str, Any], Any] | None:  # fmt: skip
    """The admission and lease step of ``run_one`` (a backtest first, a screening job only when no backtest is
    queued and ``resources`` allow it): (job id, its raw spec, the parsed spec), or None (nothing leased)."""
    with database.session() as session:
        leased = None
        if admit(job_memory_mb(limits, "backtest")):
            leased = jobs.lease(session, worker, kinds=("backtest",))
        elif _leasable(session, "backtest"):
            _defer("backtest")
            return None
        if leased is None and resources():
            if admit(job_memory_mb(limits, "screen")):
                leased = jobs.lease(session, worker, kinds=("screen",))
            elif _leasable(session, "screen"):
                _defer("screen")
                return None
        if leased is None:
            _admitted("no job is waiting any more")
            return None
        _admitted("resumed")
        job_id, job_raw, spec = leased.id, dict(leased.spec), jobs.parse_spec(leased.spec)
        heartbeat("job", job_id)
    return job_id, job_raw, spec


def execute_leased(database: Database, store: Path, worker: str, image: str, limits: broker.Limits, outbox: Path,
                   evidence: EvidenceStore, launch: Any, job_id: str, job_raw: dict[str, Any], spec: Any) -> None:  # fmt: skip
    """Run one leased job to its recorded outcome (``worker``: the lease owner that completes or fails it); a
    succeeded backtest is sealed and imported exactly once."""
    if isinstance(spec, jobs.ScreenJob):
        run_screen(database, store, worker, image, limits, launch, job_id, spec)
        return
    assert isinstance(spec, jobs.BacktestJob)
    log(f"leased {job_id} {spec.strategy_version[:12]} on {spec.dataset[:12]}")
    started = time.monotonic()
    try:
        document = broker.execute(spec, store, image=image, limits=limits, run=launch)
    except broker.BrokerError as error:
        document = {"error": "broker_error", "detail": str(error)}
    with database.session() as session:
        if "result" not in document:
            jobs.fail(session, job_id, worker,
                      reason=f"{document.get('error')}: {document.get('detail', '')}")  # fmt: skip
            log(
                f"job {job_id} failed: {document.get('error')} {str(document.get('detail', ''))[:200]}"
            )
            return
        jobs.complete(session, job_id, worker, result_sha256=document["result_sha256"],
                      result=document["result"])  # fmt: skip
    log(
        f"job {job_id} succeeded {document['result_sha256'][:12]} in {time.monotonic() - started:.1f} s"
    )
    authorization = authorization_for(store, spec.dataset)
    bundle = broker.write_evidence(job_raw, document, store, image, outbox, authorization)
    try:
        with database.session() as session:
            outcome = import_bundle(session, bundle.read_bytes(), store=evidence, ex5_allowlist=frozenset(),
                                    actor=None)  # fmt: skip
        log(f"evidence {outcome.key} {outcome.status} ({authorization})")
        bundle.unlink()
    except ImportRefused as error:
        log(f"evidence {bundle.name} NOT imported: {error.code} {error} (kept in the outbox)")


# ---------------------------------------------------------------------------- concurrency (N > 1)
def slot_owner(worker: str, slot: int) -> str:
    """The lease owner of a slot: slot 0 is the worker's own name (an in-flight lease stays valid)."""
    return worker if slot == 0 else f"{worker}-s{slot}"


def _host_reading(read: Callable[[str], str]) -> tuple[float, float]:
    """(MemAvailable MiB, CPU pressure some avg10) of the host; raises on anything unreadable."""
    mem = next(line for line in read("/proc/meminfo").splitlines() if line.startswith("MemAvailable:"))
    some = next(line for line in read("/proc/pressure/cpu").splitlines() if line.startswith("some "))
    return int(mem.split()[1]) / 1024, float(dict(part.split("=", 1) for part in some.split()[1:])["avg10"])


def launcher_live_mb(launch_dir: Path, *, now: datetime | None = None) -> float:
    """The memory THIS worker's running sandboxes use now (MiB): the launcher's own cgroup samples
    (``results/.<name>.live.json``) of the requests in ``_ACTIVE``, each at most its own reservation and at most
    ``LIVE_MAX_AGE_SECONDS`` old. Anything else (a sandbox a killed worker left behind, an old or unreadable sample)
    counts 0, so it never makes room for a new job."""
    now = now or datetime.now(UTC)
    with _STATE_LOCK:
        active = dict(_ACTIVE)
    total = 0.0
    for name, reserved_mb in active.items():
        try:
            sample = json.loads((launch_dir / "results" / f".{name}.live.json").read_text(encoding="utf-8"))
            used = sample["memory_current_bytes"]
            age = (now - datetime.fromisoformat(sample["sampled_at"])).total_seconds()
        except (OSError, ValueError, TypeError, KeyError):
            continue
        if isinstance(used, int) and not isinstance(used, bool) and used > 0 and abs(age) <= LIVE_MAX_AGE_SECONDS:
            total += min(used / (1024 * 1024), float(reserved_mb))
    return total


class SlotAdmission:
    """N > 1: whether one more job may be leased now, every condition checked under ONE lock (see the module text).

    Every RUNNING job keeps its full memory need reserved for its whole run: free = MemAvailable + what the running
    sandboxes already use (``live_mb``, never more than they reserved) - everything reserved; a new job needs free >=
    its need + the host reserve, and CPU pressure ``some avg10`` <= the bound. ``read`` (tests) answers ``/proc``;
    without one, a non-Linux platform has nothing to read (admitted)."""

    def __init__(self, slots: int, reserve_mb: int, max_psi: float, *, read: Callable[[str], str] | None = None,
                 platform: str = sys.platform, live_mb: Callable[[], float] | None = None) -> None:  # fmt: skip
        self.slots, self.reserve_mb, self.max_psi = slots, reserve_mb, max_psi
        self.read, self.platform, self.live_mb = read, platform, live_mb
        self.lock = threading.Lock()
        self.reserved: list[int] = []

    @property
    def running(self) -> int:
        return len(self.reserved)

    def check(self, required_mb: int) -> bool:
        global _admission_reason
        with self.lock:
            if len(self.reserved) >= self.slots:
                _admission_reason = f"{len(self.reserved)} of {self.slots} slots busy"
                return False
            read = self.read
            if read is None:
                if not self.platform.startswith("linux"):
                    return True
                read = _read_text
            try:
                available, psi = _host_reading(read)
            except (OSError, StopIteration, ValueError, KeyError, IndexError):
                _admission_reason = "host memory or CPU pressure unreadable (fail closed)"
                return False
            reserved = sum(self.reserved)
            in_use = min(max(self.live_mb() if self.live_mb is not None else 0.0, 0.0), float(reserved))
            free = available + in_use - reserved
            if free < required_mb + self.reserve_mb:
                _admission_reason = (f"MemAvailable {available:.0f} MB + sandboxes' use {in_use:.0f} MB - reserved "
                                     f"{reserved} MB < sandbox {required_mb} MB + reserve {self.reserve_mb} MB")  # fmt: skip
                return False
            if psi > self.max_psi:
                _admission_reason = f"cpu some avg10 {psi:g} > {self.max_psi:g}"
                return False
            return True

    def started(self, mb: int) -> None:
        with self.lock:
            self.reserved.append(mb)

    def finished(self, mb: int) -> None:
        with self.lock:
            if mb in self.reserved:
                self.reserved.remove(mb)


def _slot_job(admission: SlotAdmission, run: Callable[[], None], job_id: str, mb: int) -> None:
    try:
        run()
        _slot_ok()
    except Exception:
        _count_error(slot=True)
        log(f"slot error ({job_id}):\n" + traceback.format_exc(limit=5))
    finally:
        admission.finished(mb)


def serve_slots(database: Database, store: Path, worker: str, image: str, limits: broker.Limits, outbox: Path,
                evidence: EvidenceStore, launch: Any, admission: SlotAdmission, *,
                lifecycle: Callable[[], None] | None = None, resources: Callable[[], bool] = screen_resources_ok,
                stop: Callable[[], bool] = lambda: STOP, sleep: Callable[[float], None] = time.sleep,
                rounds: int | None = None) -> None:  # fmt: skip
    """The dispatcher of N slots: at most ONE new job per pass (admission reads the host afresh each time), each job in
    its own thread. The lifecycle (campaigns, confirmatory looks, factor studies) runs in this thread ONLY when no slot
    is running and nothing was leased (the queue is idle: the contract of one job at a time, so a campaign never sees a
    succeeded job before its evidence is imported and no look runs beside a slot), every ``LIFECYCLE_SECONDS``. On
    ``stop``: lease nothing more and wait for every running slot (drain). ``rounds``: tests stop after that many
    passes."""
    threads: dict[int, threading.Thread] = {}
    running_jobs: dict[int, str] = {}
    last_lifecycle, passes = 0.0, 0
    try:
        while not stop() and (rounds is None or passes < rounds):
            passes += 1
            for k in [k for k, t in threads.items() if not t.is_alive()]:
                threads.pop(k).join()
                running_jobs.pop(k, None)
            leased_any = False
            try:
                for k in range(admission.slots):
                    if k in threads or stop():
                        continue
                    owner = slot_owner(worker, k)
                    got = lease_next(database, owner, limits, admission.check, resources)
                    if got is None:
                        break
                    job_id, job_raw, spec = got
                    mb = job_memory_mb(limits, getattr(spec, "kind", "backtest"))
                    admission.started(mb)
                    run = functools.partial(execute_leased, database, store, owner, image, limits, outbox, evidence,
                                            launch, job_id, job_raw, spec)  # fmt: skip
                    thread = threading.Thread(target=_slot_job, args=(admission, run, job_id, mb), name=f"slot-{k}",
                                              daemon=False)  # fmt: skip
                    try:
                        thread.start()
                    except RuntimeError:  # no thread available: the lease expires and the job is leased again
                        admission.finished(mb)
                        raise
                    threads[k], running_jobs[k] = thread, job_id
                    leased_any = True
                    break  # one admission per pass: the next one reads the host afresh
                _clear_errors()
            except Exception:
                _count_error()
                log("error:\n" + traceback.format_exc(limit=5))
            heartbeat("slots" if threads else ("deferred" if _deferred_since is not None else "idle"),
                      ",".join(running_jobs[k] for k in sorted(running_jobs)) or None, running=len(threads))  # fmt: skip
            idle = not leased_any and not any(t.is_alive() for t in threads.values())
            if idle and lifecycle is not None and time.monotonic() - last_lifecycle >= LIFECYCLE_SECONDS:
                last_lifecycle = time.monotonic()
                try:
                    lifecycle()
                except Exception:
                    log("lifecycle error:\n" + traceback.format_exc(limit=5))
            for _ in range(1 if leased_any else POLL_SECONDS):
                if stop():
                    break
                sleep(1)
    finally:
        if threads:
            log(f"draining {len(threads)} running slot(s): nothing new is leased")
            heartbeat("draining", running=len(threads))
        for thread in threads.values():
            thread.join()


class WorkerStore:
    """The input store as the campaign orchestrator needs it: the staging index (read only) and the strategies
    folder (the only writable part: a registered version's own spec, written once, re-loaded to its id)."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def index(self) -> dict[str, Any]:
        try:
            return dict(json.loads((self.root / "index.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return {}

    def ensure_strategy(self, version_id: str, spec: Any) -> None:
        from maq_api.factory.spec import load as load_strategy

        target = self.root / "strategies" / f"{version_id}.json"
        if target.exists():
            return
        if load_strategy(dict(spec)).version_id() != version_id:
            raise ValueError(f"strategy {version_id[:12]} does not re-load to its id")
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(spec, sort_keys=True), encoding="utf-8")
        os.replace(tmp, target)

    def _screen_path(self, sha: str) -> Path:
        if not _SHA.fullmatch(sha or ""):
            raise ValueError("a screening batch is named by its sha256")
        return self.root / "screen" / f"{sha}.json"

    def ensure_screen_batch(self, sha: str, raw: bytes) -> None:
        """SF2-04: store a ``techi-screen-batch/1`` file once as ``screen/<sha256>.json`` (its canonical bytes, the
        sha256 of the content; validated before it is written; an existing file must hold the same bytes)."""
        from research_engine import screening

        target = self._screen_path(sha)
        if runner.sha256(raw) != sha:
            raise ValueError(f"screen batch {sha[:12]}: the bytes do not hash to its name")
        screening.parse_batch(raw)  # format, size, canonical form
        if target.exists():
            if runner.sha256(target.read_bytes()) != sha:
                raise ValueError(f"screen batch {sha[:12]}: the stored file differs")
            return
        target.parent.mkdir(exist_ok=True)
        tmp = target.with_name(f".{sha}.tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, target)

    def ensure_factor_batch(self, sha: str, raw: bytes) -> None:
        """AD-05: store a ``techi-factor-batch/1`` file once beside the screening batches (the sandbox stages it as
        ``batch.json``); refused unless it names this engine's frozen catalog identity."""
        from research_engine import factors

        target = self._screen_path(sha)
        if runner.sha256(raw) != sha:
            raise ValueError(f"factor batch {sha[:12]}: the bytes do not hash to its name")
        body = json.loads(raw)
        if body.get("format") != factors.BATCH_FORMAT or body.get("catalog_sha256") != factors.catalog_sha256():
            raise ValueError(f"factor batch {sha[:12]}: not a {factors.BATCH_FORMAT} of this engine's catalog")
        if target.exists():
            if runner.sha256(target.read_bytes()) != sha:
                raise ValueError(f"factor batch {sha[:12]}: the stored file differs")
            return
        target.parent.mkdir(exist_ok=True)
        tmp = target.with_name(f".{sha}.tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, target)

    def screen_batch(self, sha: str) -> bytes | None:
        """The stored batch (verified against its sha256), or None when absent."""
        target = self._screen_path(sha)
        if not target.is_file():
            return None
        raw = target.read_bytes()
        if runner.sha256(raw) != sha:
            raise ValueError(f"screen batch {sha[:12]}: the stored file does not hash to its name")
        return raw


#: Campaigns found idle on an earlier pass: key -> (the version read, the registered-datasets fingerprint then). Idle =
#: not running and, when it opted in, ``lifecycle_policy.advance`` did nothing. Both outcomes depend only on that
#: version's content and on that fingerprint (``advance`` returns nothing only when the campaign is not automatic,
#: not finished, already settled for these datasets, or has no actor), so a pass skips the campaign without reading
#: its content until either changes. Network fix 2026-12-21: every pass read the content of every campaign (about
#: 6 MB with the current listing, 43 MB with the old one) although none had changed.
_IDLE: dict[str, tuple[int, str]] = {}


def lifecycle_tick(database: Database, store: Path) -> None:
    """Advance every running campaign one idempotent step and every finished campaign that opted in to the automatic
    lifecycle (``lifecycle_policy.advance``: linked zero-AI recovery / robustness resumption, never a gate), then
    replay exploratory PAPER (no-op while unreleased). A campaign idle at an unchanged version and datasets fingerprint
    is skipped without reading its content (``_IDLE``); a running campaign is always ticked."""
    from maq_api.research import campaigns, lifecycle_policy
    from maq_api.services import config_versions as cv
    from research_engine import exploratory

    confirmatory_tick(database)
    access = WorkerStore(store)
    with database.session() as session:  # identity columns only (never a content)
        latest = {str(d["key"]): int(d["latest_version"]) for d in cv.documents(session, campaigns.KIND)}
        fingerprint = lifecycle_policy.datasets_fingerprint(session)
    for gone in set(_IDLE) - set(latest):
        del _IDLE[gone]
    for key, version in latest.items():
        if _IDLE.get(key) == (version, fingerprint):
            continue
        _IDLE.pop(key, None)
        with database.session() as session:
            read, content = campaigns.latest(session, key)
            auto = lifecycle_policy.automatic(content)
            if content["status"] != "running" and not auto:
                _IDLE[key] = (read, fingerprint)
                continue
            if content["status"] == "running":
                step = campaigns.tick(session, key, store=access)
                if step.submitted or step.events:
                    log(f"campaign {key}: submitted {step.submitted} {' '.join(step.events)}")
        if auto:  # techi-lifecycle-policy/1: the same process and store, its own transaction
            with database.session() as session:
                moved = lifecycle_policy.advance(session, key, store=access)
            if moved:
                log(f"campaign {key}: lifecycle {' '.join(moved)}")
            elif content["status"] != "running":
                _IDLE[key] = (read, fingerprint)
    factor_study_tick(database, access)
    with database.session() as session:
        written = exploratory.tick(session, "research-worker", store)
    if written:
        log(f"exploratory PAPER: {written} state version(s)")


#: v03.21.2: the root-owned consumption register of the host launcher (read-only mount; absent = looks wait)
CONFIRM_REGISTER_DEFAULT = "/srv/techi/research-confirmatory"
CONFIRM_MEMORY_MB = 3072  # the launcher's configured sandbox memory (the look uses it whole)
_confirm_host: Any = None


def publish_live(database: Database, launch_dir: Path, name: str) -> None:
    """v03.22.0: the launcher's latest cgroup sample of the running sandbox into the execution monitor (best effort:
    telemetry never stops or fails a job)."""
    from maq_api.research import executions

    path = launch_dir / "results" / f".{name}.live.json"
    try:
        sample = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        if sample:
            with database.session() as session:
                executions.publish_live(session, sample)
    except Exception as error:
        log(f"telemetry: {type(error).__name__}")


def record_finished(database: Database, name: str, body: dict[str, Any]) -> None:
    """v03.22.0: one finished sandbox (outcome, duration, last cgroup sample) into the monitor's bounded ring."""
    from maq_api.research import executions

    tel = dict(body.get("telemetry") or {})
    try:
        started, finished = body.get("started"), body.get("finished")
        duration = None
        if started and finished:
            from datetime import datetime

            duration = round((datetime.fromisoformat(finished) - datetime.fromisoformat(started)).total_seconds(), 1)
        with database.session() as session:
            executions.record_finished(session, {**tel, "name": name, "started": started, "finished": finished,
                                                 "returncode": body.get("returncode"), "refused": body.get("refused"),
                                                 "duration_s": duration})  # fmt: skip
    except Exception as error:
        log(f"telemetry: {type(error).__name__}")


def confirmatory_tick(database: Database) -> None:
    """v03.21.2: publish the host consumption register and run / resume every claimed one-time confirmatory look
    (``confirmatory_exec.worker_tick``: launched once, recorded once, never retried). Blocks while a look runs (one
    sandbox at a time); a failure is logged and the look is resumed or recorded on a later pass."""
    from maq_api.research import confirmatory_exec as cx

    if _confirm_host is None:
        return
    try:
        for event in cx.worker_tick(database, _confirm_host, admit=lambda: memory_admission(CONFIRM_MEMORY_MB)):
            log(f"confirmatory: {event}")
    except Exception as error:  # never stops the campaigns; the claim keeps its phase
        log(f"confirmatory: tick failed: {type(error).__name__}: {str(error)[:300]}")


def factor_study_tick(database: Database, access: Any) -> None:
    """AD-05: advance every RUNNING factor study one idempotent step (submit its span jobs; record the classification
    once every job ended). A failure of one study is logged and never stops the campaigns or the other studies."""
    from maq_api.research import factor_studies
    from maq_api.services import config_versions as cv
    from research_engine import factors

    with database.session() as session:
        keys = [d["key"] for d in cv.documents(session, factor_studies.KIND)]
    for key in keys:
        try:
            with database.session() as session:
                events = factor_studies.tick(session, key, store=access, classify=factors.classify)
            if events:
                log(f"factor study {key}: {' '.join(events)}")
        except Exception as error:  # one study never blocks the tick
            log(f"factor study {key}: tick failed: {type(error).__name__}: {str(error)[:200]}")


def _reserve_from_env() -> int:
    """``TECHI_WORKER_HOST_RESERVE_MB``: an integer 0..``HOST_RESERVE_MB_MAX``; absent = the default; anything else is
    refused at start (a typo never silently disables or inflates the reserve)."""
    raw = os.environ.get("TECHI_WORKER_HOST_RESERVE_MB", "").strip()
    if not raw:
        return HOST_RESERVE_MB_DEFAULT
    if not raw.isdigit() or int(raw) > HOST_RESERVE_MB_MAX:
        sys.exit(f"research-worker: TECHI_WORKER_HOST_RESERVE_MB must be 0..{HOST_RESERVE_MB_MAX}")
    return int(raw)


def _concurrency_from_env() -> int:
    """``TECHI_WORKER_CONCURRENCY``: an integer 1..``CONCURRENCY_MAX``; absent = 1; anything else is refused at start."""
    raw = os.environ.get("TECHI_WORKER_CONCURRENCY", "").strip()
    if not raw:
        return 1
    if not raw.isdigit() or not 1 <= int(raw) <= CONCURRENCY_MAX:
        sys.exit(f"research-worker: TECHI_WORKER_CONCURRENCY must be 1..{CONCURRENCY_MAX}")
    return int(raw)


def _max_psi_from_env() -> float:
    """``TECHI_WORKER_MAX_CPU_SOME_AVG10``: a number 0..100 (CPU pressure, percent); absent = the default."""
    raw = os.environ.get("TECHI_WORKER_MAX_CPU_SOME_AVG10", "").strip()
    if not raw:
        return MAX_CPU_SOME_AVG10_DEFAULT
    try:
        value = float(raw)
    except ValueError:
        value = -1.0
    if not 0 <= value <= 100:
        sys.exit("research-worker: TECHI_WORKER_MAX_CPU_SOME_AVG10 must be 0..100")
    return value


def _backtest_memory_from_env(limits: broker.Limits) -> int | None:
    """``TECHI_WORKER_BACKTEST_MEMORY_MB``: an integer 256..the limits' memory (the launcher refuses more); absent =
    None (the earlier request, byte for byte)."""
    raw = os.environ.get("TECHI_WORKER_BACKTEST_MEMORY_MB", "").strip()
    if not raw:
        return None
    if not raw.isdigit() or not 256 <= int(raw) <= int(limits.memory_mb):
        sys.exit(f"research-worker: TECHI_WORKER_BACKTEST_MEMORY_MB must be 256..{limits.memory_mb}")
    return int(raw)


def main() -> int:
    global _heartbeat_path, host_reserve_mb, _consecutive_errors, _confirm_host
    global concurrency, max_cpu_some_avg10, backtest_memory_mb
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    _heartbeat_path = Path(os.environ.get("TECHI_WORKER_HEARTBEAT") or HEARTBEAT_DEFAULT)
    host_reserve_mb = _reserve_from_env()
    concurrency = _concurrency_from_env()
    max_cpu_some_avg10 = _max_psi_from_env()
    heartbeat("starting")
    store = Path(env("TECHI_WORKER_STORE"))
    image = env("TECHI_RESEARCH_ENGINE_IMAGE")
    worker = env("TECHI_WORKER_NAME")
    if concurrency > 1 and not jobs._WORKER.fullmatch(slot_owner(worker, concurrency - 1)):
        sys.exit("research-worker: TECHI_WORKER_NAME is too long for its slot names (<name>-s<k>, at most 64)")
    limits = broker.limits_from_manifest(json.loads(Path(env("TECHI_WORKER_LIMITS")).read_bytes()))
    backtest_memory_mb = _backtest_memory_from_env(limits)
    outbox = Path(env("TECHI_WORKER_OUTBOX"))
    evidence = EvidenceStore(Path(env("TECHI_WORKER_EVIDENCE_STORE")))
    database = Database(database_url())
    launch_dir = Path(env("TECHI_WORKER_LAUNCH_DIR"))

    def beat(name: str) -> None:
        heartbeat("sandbox", name)
        publish_live(database, launch_dir, name)

    def finished(name: str, body: dict[str, Any]) -> None:
        record_finished(database, name, body)

    launch = launcher_runner(launch_dir, limits.wall_seconds, beat=beat, on_result=finished,
                             backtest_memory=backtest_memory_mb)  # fmt: skip
    from maq_api.research import confirmatory_exec as cx

    _confirm_host = cx.HostRun(launch_dir=launch_dir,
                               work_root=Path(os.environ.get("TMPDIR") or "/srv/techi/research-work"),
                               register_dir=Path(os.environ.get("TECHI_WORKER_CONFIRM_REGISTER")
                                                 or CONFIRM_REGISTER_DEFAULT),
                               evidence_dir=Path(env("TECHI_WORKER_EVIDENCE_STORE")), image=image, worker=worker,
                               beat=beat, on_result=finished)  # fmt: skip
    log(
        f"started: image {image[:19]} limits {limits} store {store} host reserve {host_reserve_mb} MB"
    )
    if concurrency > 1:
        log(f"concurrency {concurrency} slots, cpu some avg10 <= {max_cpu_some_avg10:g}, backtest memory "
            f"{job_memory_mb(limits, 'backtest')} MB")  # fmt: skip
        admission = SlotAdmission(concurrency, host_reserve_mb, max_cpu_some_avg10,
                                  live_mb=lambda: launcher_live_mb(launch_dir))  # fmt: skip
        try:
            serve_slots(database, store, worker, image, limits, outbox, evidence, launch, admission,
                        lifecycle=lambda: lifecycle_tick(database, store))  # fmt: skip
        finally:
            database.dispose()
            heartbeat("stopped")
            log("stopped")
        return 0
    last_lifecycle = 0.0
    try:
        while not STOP:
            heartbeat("deferred" if _deferred_since is not None else "poll")
            try:
                busy = run_one(database, store, worker, image, limits, outbox, evidence, launch)
                _consecutive_errors = 0
            except Exception:
                _consecutive_errors += 1
                log("error:\n" + traceback.format_exc(limit=5))
                busy = False
            if not busy:
                if time.monotonic() - last_lifecycle >= LIFECYCLE_SECONDS:
                    last_lifecycle = time.monotonic()
                    heartbeat("lifecycle")
                    try:
                        lifecycle_tick(database, store)
                    except Exception:
                        log("lifecycle error:\n" + traceback.format_exc(limit=5))
                heartbeat("deferred" if _deferred_since is not None else "idle")
                for _ in range(POLL_SECONDS):
                    if STOP:
                        break
                    time.sleep(1)
    finally:
        database.dispose()
        heartbeat("stopped")
        log("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
