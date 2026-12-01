"""IRE-1: lease a job from ``research_jobs``, run it in the research-engine container, record the result.

    python -m research_engine.broker --database-url URL --store DIR --worker NAME \
        (--image sha256:<digest> | --in-process) [--execute]

Dry run unless ``--execute`` (shows the job that would be leased). The broker is the only part that touches the
database; the engine container gets no network, no credentials and no database:

* inputs come from a content-addressed store: ``DIR/strategies/<version id>.json``, ``DIR/datasets/<sha256>``,
  ``DIR/costs/<sha256>``. Each file is checked against the job's hash before it is staged;
* the container runs with ``--network none --read-only --cap-drop ALL --security-opt no-new-privileges``, a pids,
  CPU and memory limit, a non-root user, the staged inputs read-only and one empty output directory;
* the result is accepted only if its sha256 recomputes; then the job completes (or fails with the refusal code).

No broker credential, DEMO key or MT5 password is ever staged: the store holds strategies, datasets and cost
documents only.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final

from maq_api.db.session import Database
from maq_api.research import jobs
from research_engine import runner

DIGEST: Final = re.compile(r"^sha256:[0-9a-f]{64}$")
LIMITS: Final = ("--cpus", "2", "--memory", "2g", "--pids-limit", "128")
Runner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


class BrokerError(RuntimeError):
    pass


def _run(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(args), capture_output=True, text=True, check=False, timeout=3600)  # noqa: S603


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
    (into / "job.json").write_bytes(runner.canonical(job.model_dump(mode="json")))


def container_command(image: str, inputs: Path, output: Path) -> list[str]:
    if not DIGEST.fullmatch(image):
        raise BrokerError("the engine image must be named by its sha256 digest")
    return ["docker", "run", "--rm", "--network", "none", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges", *LIMITS, "--user", "10001:10001",
            "--tmpfs", "/tmp:size=64m",  # noqa: S108 - a tmpfs inside the container
            "-v", f"{inputs}:/in:ro", "-v", f"{output}:/out:rw", image,
            "--job", "/in/job.json", "--strategy", "/in/strategy.json", "--dataset", "/in/dataset.csv",
            "--costs", "/in/costs.json", "--out", "/out/result.json"]  # fmt: skip


def execute(
    job: jobs.BacktestJob, store: Path, *, image: str | None, run: Runner = _run
) -> dict[str, Any]:
    """Stage, run (container or in process) and return the runner's output document."""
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
            completed = run(container_command(image, inputs, output))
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

    spec = jobs.parse_spec(job_raw)
    assert isinstance(spec, jobs.BacktestJob)
    strategy = load_strategy(
        json.loads((store / "strategies" / f"{spec.strategy_version}.json").read_bytes())
    )
    bundle = evidence.build_docker_bundle(job_raw, document, image=image, instrument=strategy.instrument,
                                          timeframe=strategy.timeframe, authorization=authorization)  # fmt: skip
    manifest = evidence.validate(bundle)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    target = evidence_dir / f"{manifest.evidence_id}.zip"
    target.write_bytes(bundle)
    return target


def run_next(database: Database, store: Path, worker: str, *, image: str | None, execute_now: bool,
             out: Callable[[str], None] = print, run: Runner = _run, evidence_dir: Path | None = None,
             authorization: str = "synthetic", lab_template: Path | None = None) -> int:  # fmt: skip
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
        return _run_ea_build(database, store, worker, lab_template, out=out, run=run)
    with database.session() as session:
        leased = jobs.lease(session, worker, kinds=("backtest",))
        if leased is None:
            out("no job to lease")
            return 0
        job_id, job_raw, spec = leased.id, dict(leased.spec), jobs.parse_spec(leased.spec)
    assert isinstance(spec, jobs.BacktestJob)
    try:
        document = execute(spec, store, image=image, run=run)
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
    parser.add_argument(
        "--evidence-dir",
        type=Path,
        help="write a techi-research-evidence/1 bundle (container runs)",
    )
    parser.add_argument(
        "--authorization", choices=("synthetic", "authorized_dev"), default="synthetic"
    )
    args = parser.parse_args(argv)
    database = Database(args.database_url)
    try:
        return run_next(database, args.store, args.worker, image=None if args.in_process else args.image,
                        execute_now=args.execute, evidence_dir=args.evidence_dir,
                        authorization=args.authorization, lab_template=args.lab_template)  # fmt: skip
    finally:
        database.dispose()


if __name__ == "__main__":
    sys.exit(main())
