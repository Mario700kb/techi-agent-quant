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

The database password is read from a secret file and never put on a command line. Nothing here reaches a broker.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
import traceback
import urllib.parse
from collections.abc import Callable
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


def database_url() -> str:
    parts = urllib.parse.urlsplit(env("TECHI_WORKER_DATABASE_URL"))
    password = Path(env("TECHI_WORKER_DB_PASSWORD_FILE")).read_text(encoding="utf-8").strip()
    netloc = f"{parts.username}:{urllib.parse.quote(password, safe='')}@{parts.hostname}:{parts.port or 5432}"
    return urllib.parse.urlunsplit(parts._replace(netloc=netloc))


def launcher_runner(folder: Path, wall_seconds: int) -> Any:
    """A ``broker.Runner`` that hands the sandbox to the host launcher instead of calling Docker.

    From the broker's fixed command it takes only the container name, the two staged directories and the image; the
    launcher rebuilds the command from its own root-owned config and refuses any other image or path."""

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
        requests, results = folder / "requests", folder / "results"
        tmp = requests / f".{name}.tmp"
        tmp.write_text(json.dumps(request), encoding="utf-8")
        os.replace(tmp, requests / f"{name}.json")
        result_file = results / f"{name}.json"
        deadline = time.monotonic() + wall_seconds + LAUNCH_MARGIN_SECONDS
        while time.monotonic() < deadline:
            if result_file.exists():
                body = json.loads(result_file.read_text(encoding="utf-8"))
                result_file.unlink(missing_ok=True)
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
            resources: Callable[[], bool] = screen_resources_ok) -> bool:  # fmt: skip
    """One job, if any: a backtest first; a screening job only when no backtest is queued and ``resources`` allow
    it. Returns whether a job was leased."""
    with database.session() as session:
        leased = jobs.lease(session, worker, kinds=("backtest",))
        if leased is None and resources():
            leased = jobs.lease(session, worker, kinds=("screen",))
        if leased is None:
            return False
        job_id, job_raw, spec = leased.id, dict(leased.spec), jobs.parse_spec(leased.spec)
    if isinstance(spec, jobs.ScreenJob):
        run_screen(database, store, worker, image, limits, launch, job_id, spec)
        return True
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
            return True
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
    return True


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

    def screen_batch(self, sha: str) -> bytes | None:
        """The stored batch (verified against its sha256), or None when absent."""
        target = self._screen_path(sha)
        if not target.is_file():
            return None
        raw = target.read_bytes()
        if runner.sha256(raw) != sha:
            raise ValueError(f"screen batch {sha[:12]}: the stored file does not hash to its name")
        return raw


def lifecycle_tick(database: Database, store: Path) -> None:
    """Advance every running campaign one idempotent step and every finished campaign that opted in to the automatic
    lifecycle (``lifecycle_policy.advance``: linked zero-AI recovery / robustness resumption, never a gate), then
    replay exploratory PAPER (no-op while unreleased)."""
    from maq_api.research import campaigns, lifecycle_policy
    from maq_api.services import config_versions as cv
    from research_engine import exploratory

    access = WorkerStore(store)
    with database.session() as session:
        keys = [d["key"] for d in cv.documents(session, campaigns.KIND)]
    for key in keys:
        with database.session() as session:
            _, content = campaigns.latest(session, key)
            auto = lifecycle_policy.automatic(content)
            if content["status"] != "running" and not auto:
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
    with database.session() as session:
        written = exploratory.tick(session, "research-worker", store)
    if written:
        log(f"exploratory PAPER: {written} state version(s)")


def main() -> int:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    store = Path(env("TECHI_WORKER_STORE"))
    image = env("TECHI_RESEARCH_ENGINE_IMAGE")
    worker = env("TECHI_WORKER_NAME")
    limits = broker.limits_from_manifest(json.loads(Path(env("TECHI_WORKER_LIMITS")).read_bytes()))
    outbox = Path(env("TECHI_WORKER_OUTBOX"))
    evidence = EvidenceStore(Path(env("TECHI_WORKER_EVIDENCE_STORE")))
    launch = launcher_runner(Path(env("TECHI_WORKER_LAUNCH_DIR")), limits.wall_seconds)
    database = Database(database_url())
    log(f"started: image {image[:19]} limits {limits} store {store}")
    last_lifecycle = 0.0
    try:
        while not STOP:
            try:
                busy = run_one(database, store, worker, image, limits, outbox, evidence, launch)
            except Exception:
                log("error:\n" + traceback.format_exc(limit=5))
                busy = False
            if not busy:
                if time.monotonic() - last_lifecycle >= LIFECYCLE_SECONDS:
                    last_lifecycle = time.monotonic()
                    try:
                        lifecycle_tick(database, store)
                    except Exception:
                        log("lifecycle error:\n" + traceback.format_exc(limit=5))
                for _ in range(POLL_SECONDS):
                    if STOP:
                        break
                    time.sleep(1)
    finally:
        database.dispose()
        log("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
