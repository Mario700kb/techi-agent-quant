"""IRE-1: lease a job from ``research_jobs``, run it in the research-engine container, record the result.

    python -m research_engine.broker --database-url URL --store DIR --worker NAME \
        (--image sha256:<digest> | --in-process) [--execute]

Dry run unless ``--execute`` (shows the job that would be leased). The broker is the only part that touches the
database; the engine container gets no network, no credentials and no database:

* inputs come from a content-addressed store: ``DIR/strategies/<version id>.json``, ``DIR/datasets/<sha256>``,
  ``DIR/costs/<sha256>``. Each file is checked against the job's hash before it is staged;
* the container runs with ``--network none --read-only --cap-drop ALL --security-opt no-new-privileges``, a pids,
  CPU, memory (no swap) and CPU-time limit, a non-root user, the staged inputs read-only and one empty output
  directory. The limits come from the run manifest (``--limits FILE``, ``techi-research-limits/1``); without one a
  development job gets ``DEFAULT_LIMITS`` (1 CPU, 2 GiB, 64 pids, 900 s wall / 900 s CPU, B4 INFRASTRUCTURE 2.3), and
  no manifest can exceed ``HARD_LIMITS``. The subprocess timeout equals the wall limit; on expiry the named container
  is killed and the job fails (``timeout``). In-process runs (``--in-process``, tests and development) are unbounded;
* the result is accepted only if its sha256 recomputes; then the job completes (or fails with the refusal code).

No broker credential, DEMO key or MT5 password is ever staged: the store holds strategies, datasets and cost
documents only.

SF2-04 screening (``execute_screen``): a ``screen`` job stages ``DIR/screen/<batch sha256>.json``, the dataset and its
two cost scenarios (``costs-base.json``, ``costs-stress.json``), each checked against the job's hash, and runs the
runner with ``--kind screen`` under the same sandbox flags with at most ``SCREEN_MEMORY_MB``. Its result is returned
for the job only: screening is NEVER written as evidence (no ``write_evidence``, no import).
"""

from __future__ import annotations

import argparse
import functools
import json
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final

from maq_api.db.session import Database
from maq_api.research import jobs
from research_engine import runner

DIGEST: Final = re.compile(r"^sha256:[0-9a-f]{64}$")
Runner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]
LIMITS_FORMAT: Final = "techi-research-limits/1"
EA_BUILD_TIMEOUT: Final = 3600  # the IRE-3 lab path keeps its earlier bound
#: SF2-04: a screening sandbox gets at most this much memory (only ever LOWERS the configured limit)
SCREEN_MEMORY_MB: Final = 2048
SCREEN_RESULT_FORMAT: Final = "techi-screen-result/1"


class BrokerError(RuntimeError):
    pass


@dataclass(frozen=True)
class Limits:
    """The resources of one engine container."""

    cpus: float = 1.0
    memory_mb: int = 2048
    pids: int = 64
    wall_seconds: int = 900
    cpu_seconds: int = 900

    def docker_args(self) -> list[str]:
        memory = f"{self.memory_mb}m"
        return ["--cpus", f"{self.cpus:g}", "--memory", memory, "--memory-swap", memory,  # no swap
                "--pids-limit", str(self.pids), "--ulimit", f"cpu={self.cpu_seconds}:{self.cpu_seconds}"]  # fmt: skip


#: a development job without a manifest (B4 INFRASTRUCTURE section 2.3)
DEFAULT_LIMITS: Final = Limits()
#: no manifest may exceed these (the validator's A6 values: 2 CPUs, 3 GiB, 128 pids; one hour)
HARD_LIMITS: Final = Limits(cpus=2.0, memory_mb=3072, pids=128, wall_seconds=3600, cpu_seconds=3600)
LIMITS: Final = tuple(DEFAULT_LIMITS.docker_args())


def limits_from_manifest(manifest: Mapping[str, Any] | None) -> Limits:
    """``techi-research-limits/1``: ``format`` plus any of the ``Limits`` fields; the rest keep the defaults.
    Unknown keys, non-positive values and anything above ``HARD_LIMITS`` are refused (never clamped)."""
    if manifest is None:
        return DEFAULT_LIMITS
    if not isinstance(manifest, Mapping) or manifest.get("format") != LIMITS_FORMAT:
        raise BrokerError(f"invalid_limits: a {LIMITS_FORMAT} document")
    fields = set(asdict(DEFAULT_LIMITS))
    extra = set(manifest) - fields - {"format"}
    if extra:
        raise BrokerError(f"invalid_limits: unknown key {sorted(extra)[0]}")
    values: dict[str, Any] = {}
    for key in sorted(fields & set(manifest)):
        value, bound = manifest[key], getattr(HARD_LIMITS, key)
        integral = key != "cpus"
        if (
            isinstance(value, bool)
            or not isinstance(value, int if integral else int | float)
            or value <= 0
        ):
            raise BrokerError(
                f"invalid_limits: {key} must be a positive {'integer' if integral else 'number'}"
            )
        if value > bound:
            raise BrokerError(f"limit_above_bound: {key} {value} > {bound}")
        values[key] = float(value) if key == "cpus" else int(value)
    return Limits(**{**asdict(DEFAULT_LIMITS), **values})


def _run(
    args: Sequence[str], timeout: float = DEFAULT_LIMITS.wall_seconds
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(args), capture_output=True, text=True, check=False, timeout=timeout)  # noqa: S603


def stage(job: jobs.BacktestJob, store: Path, into: Path) -> None:
    """Copy the job's inputs from the store after checking each against the job's hash."""
    strategy = store / "strategies" / f"{job.strategy_version}.json"
    dataset = store / "datasets" / job.dataset
    costs = store / "costs" / job.cost_model
    for path in (strategy, dataset, costs):
        if not path.is_file() or path.is_symlink():
            raise BrokerError(f"missing_input: {path.relative_to(store)}")
    if (
        runner.sha256(dataset.read_bytes()) != job.dataset
        or runner.sha256(costs.read_bytes()) != job.cost_model
    ):
        raise BrokerError("input_hash_mismatch")
    into.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(strategy, into / "strategy.json")
    shutil.copyfile(dataset, into / "dataset.csv")
    shutil.copyfile(costs, into / "costs.json")
    stage_features(job.features, store, into)
    (into / "job.json").write_bytes(runner.canonical(job.model_dump(mode="json")))


FEATURES_FILE: Final = "features.json"


def stage_features(features: str | None, store: Path, into: Path) -> None:
    """Market Intelligence: the job's immutable feature file (``store/features/<sha256>``), checked against the job's
    hash and staged read-only beside the dataset as ``features.json``; nothing when the job names none."""
    if features is None:
        return
    path = store / "features" / features
    if not path.is_file() or path.is_symlink():
        raise BrokerError(f"missing_input: features/{features}")
    if runner.sha256(path.read_bytes()) != features:
        raise BrokerError("input_hash_mismatch")
    shutil.copyfile(path, into / FEATURES_FILE)


def screen_limits(limits: Limits) -> Limits:
    """The limits of a screening sandbox: the configured ones with the memory lowered to ``SCREEN_MEMORY_MB``."""
    return Limits(**{**asdict(limits), "memory_mb": min(limits.memory_mb, SCREEN_MEMORY_MB)})


def stage_screen(job: jobs.ScreenJob, store: Path, into: Path) -> None:
    """Copy a screening job's inputs (batch, dataset, both cost scenarios) after checking each against its hash."""
    files = {
        "batch.json": (store / "screen" / f"{job.batch}.json", job.batch),
        "dataset.csv": (store / "datasets" / job.dataset, job.dataset),
        "costs-base.json": (store / "costs" / job.costs.base, job.costs.base),
        "costs-stress.json": (
            store / "costs" / job.costs.combined_stress,
            job.costs.combined_stress,
        ),
    }
    for path, _ in files.values():
        if not path.is_file() or path.is_symlink():
            raise BrokerError(f"missing_input: {path.relative_to(store)}")
    for path, digest in files.values():
        if runner.sha256(path.read_bytes()) != digest:
            raise BrokerError("input_hash_mismatch")
    into.mkdir(parents=True, exist_ok=True)
    for name, (path, _) in files.items():
        shutil.copyfile(path, into / name)
    stage_features(job.features, store, into)
    (into / "job.json").write_bytes(
        runner.canonical(job.model_dump(mode="json", exclude_none=True))
    )


SCREEN_ARGS: Final = ("--job", "/in/job.json", "--kind", "screen", "--batch", "/in/batch.json",
                      "--dataset", "/in/dataset.csv", "--costs-base", "/in/costs-base.json",
                      "--costs-stress", "/in/costs-stress.json", "--out", "/out/result.json")  # fmt: skip


def container_command(image: str, inputs: Path, output: Path, *, limits: Limits = DEFAULT_LIMITS,
                      name: str | None = None) -> list[str]:  # fmt: skip
    if not DIGEST.fullmatch(image):
        raise BrokerError("the engine image must be named by its sha256 digest")
    named = ["--name", name] if name else []
    return ["docker", "run", "--rm", *named, "--network", "none", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges", *limits.docker_args(), "--user", "10001:10001",
            "--tmpfs", "/tmp:size=64m",  # noqa: S108 - a tmpfs inside the container
            "-v", f"{inputs}:/in:ro", "-v", f"{output}:/out:rw", image,
            "--job", "/in/job.json", "--strategy", "/in/strategy.json", "--dataset", "/in/dataset.csv",
            "--costs", "/in/costs.json", "--out", "/out/result.json"]  # fmt: skip


def screen_container_command(image: str, inputs: Path, output: Path, *, limits: Limits,
                             name: str | None = None) -> list[str]:  # fmt: skip
    """The backtest sandbox command with the screening runner arguments (the image stays right before ``--job``)."""
    base = container_command(image, inputs, output, limits=limits, name=name)
    return [*base[: base.index(image) + 1], *SCREEN_ARGS]


def execute_screen(job: jobs.ScreenJob, store: Path, *, image: str | None, run: Runner | None = None,
                   limits: Limits = DEFAULT_LIMITS) -> dict[str, Any]:  # fmt: skip
    """Stage, run (container with ``screen_limits`` or in process) and return the runner's output document. The
    result must recompute to its sha256 and name this job and format; it is never evidence."""
    limits = screen_limits(limits)
    if run is None:
        run = functools.partial(_run, timeout=limits.wall_seconds)
    with tempfile.TemporaryDirectory(prefix="techi-research-") as tmp:
        inputs, output = Path(tmp) / "in", Path(tmp) / "out"
        stage_screen(job, store, inputs)
        output.mkdir()
        output.chmod(0o777)  # the container's non-root user writes the one result file
        if image is None:
            runner.main([*(a.replace("/in/", f"{inputs}/").replace("/out/", f"{output}/")
                           for a in SCREEN_ARGS)])  # fmt: skip
        else:
            name = f"techi-research-{jobs.spec_sha256(job)[:12]}-{secrets.token_hex(4)}"
            try:
                completed = run(
                    screen_container_command(image, inputs, output, limits=limits, name=name)
                )
            except subprocess.TimeoutExpired as error:
                subprocess.run(["docker", "kill", name], capture_output=True, text=True, check=False,  # noqa: S603,S607
                               timeout=60)  # fmt: skip
                raise BrokerError(f"timeout: wall-clock limit {limits.wall_seconds} s") from error
            if completed.returncode not in (0, runner.EXIT_REFUSED):
                raise BrokerError(
                    f"engine container failed ({completed.returncode}): {completed.stderr[-300:]}"
                )
        try:
            document = json.loads((output / "result.json").read_bytes())
        except (OSError, ValueError) as error:
            raise BrokerError("no_result: the sandbox wrote no readable result") from error
    if "result" in document:
        result = document["result"]
        if runner.result_sha256(result) != document.get("result_sha256"):
            raise BrokerError("result_sha256 does not recompute")
        if (result.get("format"), result.get("job_sha256")) != (
            SCREEN_RESULT_FORMAT,
            jobs.spec_sha256(job),
        ):
            raise BrokerError("result_not_this_job: not the screening result of this job")
    return dict(document)


def execute(job: jobs.BacktestJob, store: Path, *, image: str | None, run: Runner | None = None,
            limits: Limits = DEFAULT_LIMITS) -> dict[str, Any]:  # fmt: skip
    """Stage, run (container or in process) and return the runner's output document. A container run is bounded by
    ``limits``: docker resource flags, a CPU-time ulimit and a wall-clock timeout equal to ``limits.wall_seconds``."""
    if run is None:
        run = functools.partial(_run, timeout=limits.wall_seconds)
    with tempfile.TemporaryDirectory(prefix="techi-research-") as tmp:
        inputs, output = Path(tmp) / "in", Path(tmp) / "out"
        stage(job, store, inputs)
        output.mkdir()
        output.chmod(0o777)  # the container's non-root user writes the one result file
        if image is None:
            runner.main(["--job", str(inputs / "job.json"), "--strategy", str(inputs / "strategy.json"),
                         "--dataset", str(inputs / "dataset.csv"), "--costs", str(inputs / "costs.json"),
                         "--out", str(output / "result.json")])  # fmt: skip
        else:
            name = f"techi-research-{jobs.spec_sha256(job)[:12]}-{secrets.token_hex(4)}"
            try:
                completed = run(container_command(image, inputs, output, limits=limits, name=name))
            except subprocess.TimeoutExpired as error:
                subprocess.run(["docker", "kill", name], capture_output=True, text=True, check=False,  # noqa: S603,S607
                               timeout=60)  # fmt: skip
                raise BrokerError(f"timeout: wall-clock limit {limits.wall_seconds} s") from error
            if completed.returncode not in (0, runner.EXIT_REFUSED):
                raise BrokerError(
                    f"engine container failed ({completed.returncode}): {completed.stderr[-300:]}"
                )
        document = json.loads((output / "result.json").read_bytes())
    if "result" in document and runner.result_sha256(document["result"]) != document.get(
        "result_sha256"
    ):
        raise BrokerError("result_sha256 does not recompute")
    return dict(document)


def write_evidence(job_raw: dict[str, Any], document: dict[str, Any], store: Path, image: str,
                   evidence_dir: Path, authorization: str) -> Path:  # fmt: skip
    """IRE-5: seal the container run as a techi-research-evidence/1 bundle named by its evidence id."""
    from maq_api.factory.spec import load as load_strategy
    from maq_api.research import evidence
    from research_engine import scalp_replay

    spec = jobs.parse_spec(job_raw)
    assert isinstance(spec, jobs.BacktestJob)
    raw = (store / "strategies" / f"{spec.strategy_version}.json").read_bytes()
    if scalp_replay.is_scalp_strategy(raw):  # R1: a scalping study variant (XAUUSD M1)
        instrument, timeframe = scalp_replay.variant_meta(raw)
    else:
        strategy = load_strategy(json.loads(raw))
        instrument, timeframe = strategy.instrument, strategy.timeframe
    bundle = evidence.build_docker_bundle(job_raw, document, image=image, instrument=instrument,
                                          timeframe=timeframe, authorization=authorization)  # fmt: skip
    manifest = evidence.validate(bundle)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    target = evidence_dir / f"{manifest.evidence_id}.zip"
    target.write_bytes(bundle)
    return target


def run_next(database: Database, store: Path, worker: str, *, image: str | None, execute_now: bool,
             out: Callable[[str], None] = print, run: Runner | None = None, evidence_dir: Path | None = None,
             authorization: str = "synthetic", lab_template: Path | None = None,
             limits: Limits = DEFAULT_LIMITS) -> int:  # fmt: skip
    if not execute_now:
        with database.session() as session:
            from sqlalchemy import select

            from maq_api.db.models import ResearchJob

            nxt = session.scalars(select(ResearchJob).where(ResearchJob.state == "queued")
                                  .order_by(ResearchJob.created_at)).first()  # fmt: skip
            out(
                f"DRY RUN next job: {nxt.id} {nxt.kind} {nxt.spec_sha256[:12]}"
                if nxt
                else "DRY RUN no queued job"
            )
        return 0
    if lab_template is not None:
        return _run_ea_build(
            database,
            store,
            worker,
            lab_template,
            out=out,
            run=run or functools.partial(_run, timeout=EA_BUILD_TIMEOUT),
        )
    with database.session() as session:
        leased = jobs.lease(session, worker, kinds=("backtest",))
        if leased is None:
            out("no job to lease")
            return 0
        job_id, job_raw, spec = leased.id, dict(leased.spec), jobs.parse_spec(leased.spec)
    assert isinstance(spec, jobs.BacktestJob)
    try:
        document = execute(spec, store, image=image, run=run, limits=limits)
    except BrokerError as error:
        document = {"error": "broker_error", "detail": str(error)}
    with database.session() as session:
        if "result" in document:
            jobs.complete(
                session,
                job_id,
                worker,
                result_sha256=document["result_sha256"],
                result=document["result"],
            )
            out(f"job {job_id} succeeded: {document['result_sha256'][:12]}")
            if evidence_dir is not None and image is not None:  # evidence only from a container run
                bundle = write_evidence(
                    job_raw, document, store, image, evidence_dir, authorization
                )
                out(f"evidence {bundle.name}")
            return 0
        jobs.fail(
            session, job_id, worker, reason=f"{document.get('error')}: {document.get('detail', '')}"
        )
        out(f"job {job_id} failed: {document.get('error')}")
        return runner.EXIT_REFUSED


def _run_ea_build(database: Database, store: Path, worker: str, lab_template: Path, *,
                  out: Callable[[str], None], run: Runner) -> int:  # fmt: skip
    """IRE-3: lease one ea_build job and compile it in the isolated EA lab."""
    from research_engine import ea_build

    with database.session() as session:
        leased = jobs.lease(session, worker, kinds=("ea_build",))
        if leased is None:
            out("no ea_build job to lease")
            return 0
        job_id, spec = leased.id, jobs.parse_spec(leased.spec)
    assert isinstance(spec, jobs.EaBuildJob)
    try:
        document = ea_build.build(spec, store, lab_template, run=run)
    except ea_build.BuildError as error:
        document = {"error": error.code, "detail": str(error)}
    with database.session() as session:
        if document.get("result", {}).get("status") == "built":
            jobs.complete(session, job_id, worker, result_sha256=document["result_sha256"],
                          result=document["result"])  # fmt: skip
            out(f"job {job_id} built {document['result']['ex5']['sha256'][:12]}")
            return 0
        reason = document.get("error") or "compile_failed"
        jobs.fail(session, job_id, worker, reason=f"{reason}: {document.get('detail', '')}"[:500])
        out(f"job {job_id} failed: {reason}")
        return runner.EXIT_REFUSED


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="research-broker", description=__doc__.split("\n\n")[0])
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--store", required=True, type=Path)
    parser.add_argument("--worker", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--image")
    mode.add_argument("--in-process", action="store_true")
    mode.add_argument("--lab-template", type=Path, help="IRE-3: lease ea_build jobs for the EA lab")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--limits", type=Path,
                        help=f"run manifest ({LIMITS_FORMAT}); default: the development limits")  # fmt: skip
    parser.add_argument(
        "--evidence-dir",
        type=Path,
        help="write a techi-research-evidence/1 bundle (container runs)",
    )
    parser.add_argument(
        "--authorization", choices=("synthetic", "authorized_dev"), default="synthetic"
    )
    args = parser.parse_args(argv)
    try:
        limits = limits_from_manifest(json.loads(args.limits.read_bytes()) if args.limits else None)
    except (OSError, ValueError, BrokerError) as error:
        print(f"research-broker: refused limits: {error}", file=sys.stderr)
        return runner.EXIT_REFUSED
    database = Database(args.database_url)
    try:
        return run_next(database, args.store, args.worker, image=None if args.in_process else args.image,
                        execute_now=args.execute, evidence_dir=args.evidence_dir,
                        authorization=args.authorization, lab_template=args.lab_template,
                        limits=limits)  # fmt: skip
    finally:
        database.dispose()


if __name__ == "__main__":
    sys.exit(main())
