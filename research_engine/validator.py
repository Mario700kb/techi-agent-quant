"""OD-09 (operator decision 2026-12-02: Docker validator on techi-bot; production install needs its own capacity check
and authorization): the independent validator. One job in, one immutable result out.

Usage inside the ``research-engine`` image (``compose.research-validator.yaml``: network none, read-only root, no
secrets, no Docker socket, CPU / memory / pids limits, non-root)::

    python -m research_engine.validator --inputs /in --out /out [--purpose reproduction|validation]

``/in`` (read-only) holds ``job.json``, ``strategy.json``, ``dataset.csv``, ``costs.json`` and ``expected.json`` (the
``result.json`` of the evidence bundle being reproduced). The validator:

1. checks the window against the span register (OD-18): never the hold-out; ``validation`` needs a registered V span
   (none exists until A6), ``reproduction`` re-runs development evidence;
2. re-runs the job with the runner under explicit limits (CPU seconds, address space, wall-clock alarm; every limit
   bounded by ``HARD_LIMITS``, above it the run is refused) and the same purpose: the runner checks the WHOLE dataset
   and the range it reads (warm-up included) against the span register again, so a development reproduction never
   reads U, V or H data, not even as warm-up;
3. compares the result sha256, the engine result digest and the trades digest with the expected ones;

   H1-D1 stage 2 reproduction plan: a result embeds the span register sha256 it was computed under. When the
   expected result names a register version other than the current one, the window is first checked under the
   CURRENT register (never less restrictive), then the job is re-run under the recorded, reviewed version
   (``spans.recorded_register``; an unknown version is refused) and the result records ``span_register``;
4. writes ``validation-<inputs sha>.json`` (``techi-validation-result/1``) ONCE (O_EXCL): a result is never overwritten.

A ``reproduced`` verdict means the same inputs give the same bytes under an independent run; it is never a
qualification. Native Windows MT5 testing stays a manual operator fallback (IRE-4).
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import json
import os
import resource
import signal
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from maq_api.factory import mt5_export
from maq_api.research import jobs, spans
from research_engine import runner

FORMAT: Final = "techi-validation-result/1"
INPUTS: Final = ("job.json", "strategy.json", "dataset.csv", "costs.json", "expected.json")
DEFAULT_LIMITS: Final = {"wall_seconds": 900, "cpu_seconds": 900, "memory_bytes": 2 * 1024**3}
#: hard upper bounds (A6 section 6 / B4 INFRASTRUCTURE section 2.3: the V run gets at most 3g); never exceeded
HARD_LIMITS: Final = {"wall_seconds": 3600, "cpu_seconds": 3600, "memory_bytes": 3 * 1024**3}
EXIT_REFUSED: Final = 3
EXIT_MISMATCH: Final = 4


class ValidatorError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


class _Timeout(Exception):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _limits(limits: dict[str, int]) -> None:
    for name, key in ((resource.RLIMIT_CPU, "cpu_seconds"), (resource.RLIMIT_AS, "memory_bytes")):
        _soft, hard = resource.getrlimit(name)
        want = int(limits[key])
        cap = want if hard == resource.RLIM_INFINITY else min(want, hard)
        try:
            resource.setrlimit(name, (cap, hard))
        except (
            ValueError,
            OSError,
        ):  # a platform without the limit (macOS RLIMIT_AS): the container enforces it
            continue


def check_limits(limits: dict[str, int]) -> None:
    """Closed keys, positive integers, never above ``HARD_LIMITS``."""
    if set(limits) != set(DEFAULT_LIMITS):
        raise ValidatorError("invalid_limits", f"exactly {sorted(DEFAULT_LIMITS)}")
    for key, value in limits.items():
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ValidatorError("invalid_limits", f"{key} must be a positive integer")
        if value > HARD_LIMITS[key]:
            raise ValidatorError("limit_above_bound", f"{key} {value} > {HARD_LIMITS[key]}")


def recorded_register(expected: dict[str, Any]) -> str | None:
    """The span register sha256 the expected result was computed under (its ``span`` block), or None (a result
    without one: costs/1). Two different values in one result are refused."""
    span = (expected.get("result") or {}).get("span") if isinstance(expected, dict) else None
    if not isinstance(span, dict):
        return None
    found = {str(v["register_sha256"]) for k in ("dataset", "read")
             if isinstance(v := span.get(k), dict) and v.get("register_sha256")}  # fmt: skip
    if len(found) > 1:
        raise ValidatorError(
            "register_inconsistent", "the expected result names two span registers"
        )
    return next(iter(found), None)


def validate(inputs: dict[str, bytes], *, purpose: str = "reproduction", limits: dict[str, int] | None = None,
             run: Callable[..., dict[str, Any]] | None = None, apply_limits: bool = True) -> dict[str, Any]:  # fmt: skip
    limits = {**DEFAULT_LIMITS, **(limits or {})}
    runner_purpose = "validation" if purpose == "validation" else "development"
    # the runner re-checks the whole dataset and the read range for the same purpose
    if run is None:
        run = functools.partial(runner.run_backtest, purpose=runner_purpose)
    missing = [n for n in INPUTS if n not in inputs]
    if missing:
        raise ValidatorError("missing_input", ", ".join(missing))
    started, t0 = datetime.now(UTC), time.monotonic()
    usage0 = resource.getrusage(resource.RUSAGE_SELF)
    job = json.loads(inputs["job.json"])
    expected = json.loads(inputs["expected.json"])
    window = job.get("window") or {}
    base = {"format": FORMAT, "purpose": purpose, "inputs": {n: _sha(inputs[n]) for n in INPUTS},
            "limits": limits, "image": os.environ.get("TECHI_VALIDATOR_IMAGE", "unknown"),
            "engine_sha256": runner.engine_source_sha256(), "started_at": started.isoformat()}  # fmt: skip
    verdict, detail, observed = "refused", "", {}
    try:
        check_limits(limits)
        span = spans.assert_job_window(window.get("start", ""), window.get("end", ""),
                                       purpose=runner_purpose)  # fmt: skip
        base["span"] = span
        recorded = recorded_register(expected)
        current = spans.active_register_sha256()
        pinned: AbstractContextManager[Any] = nullcontext()
        if recorded is not None and recorded != current:
            base["span_register"] = {"recorded": recorded, "current": current}
            pinned = spans.recorded_register(recorded)
        with pinned:
            if (
                recorded is not None and recorded != current
            ):  # the recorded version's own classification
                base["span"] = spans.assert_job_window(window.get("start", ""), window.get("end", ""),
                                                       purpose=runner_purpose)  # fmt: skip
            if apply_limits:
                _limits(limits)
            previous = signal.signal(signal.SIGALRM, lambda *_: (_ for _ in ()).throw(_Timeout()))
            signal.alarm(int(limits["wall_seconds"]))
            try:
                result = run(
                    job, inputs["strategy.json"], inputs["dataset.csv"], inputs["costs.json"]
                )
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, previous)
        observed = {"result_sha256": runner.result_sha256(result), "result_digest": result.get("result_digest"),
                    "trades_sha256": result.get("trades_sha256"), "trades": result.get("trades")}  # fmt: skip
        want = {"result_sha256": expected.get("result_sha256"),
                "result_digest": (expected.get("result") or {}).get("result_digest"),
                "trades_sha256": (expected.get("result") or {}).get("trades_sha256")}  # fmt: skip
        same = all(observed[k] == v and v for k, v in want.items())
        verdict = "reproduced" if same else "mismatch"
        detail = "" if same else ", ".join(k for k, v in want.items() if observed[k] != v)
        base["expected"] = want
    except (spans.SpanRefused, ValidatorError) as error:
        verdict, detail = "refused", error.code
    except _Timeout:
        verdict, detail = "timeout", f"wall-clock limit {limits['wall_seconds']} s"
    except MemoryError:
        verdict, detail = "resource_exceeded", "memory limit"
    except (runner.RunError, jobs.JobError, mt5_export.ExportError, ValueError) as error:
        verdict, detail = "refused", str(getattr(error, "code", "invalid_input"))
    usage1 = resource.getrusage(resource.RUSAGE_SELF)
    body = {**base, "verdict": verdict, "detail": detail, "observed": observed,
            "resources": {"wall_seconds": round(time.monotonic() - t0, 3),
                          "cpu_seconds": round((usage1.ru_utime + usage1.ru_stime) - (usage0.ru_utime + usage0.ru_stime), 3),
                          "max_rss": usage1.ru_maxrss},
            "finished_at": datetime.now(UTC).isoformat(),
            "notice": "a reproduction is never a qualification; validation results never reach strategy generation"}  # fmt: skip
    body["validation_id"] = _sha(runner.canonical(body))
    return body


def write_once(out_dir: Path, body: dict[str, Any]) -> Path:
    path = out_dir / f"validation-{_sha(runner.canonical(body['inputs']))}.json"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o444)
    try:
        os.write(fd, runner.canonical(body))
    finally:
        os.close(fd)
    return path


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="research-validator")
    parser.add_argument("--inputs", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--purpose", default="reproduction", choices=("reproduction", "validation"))
    args = parser.parse_args(argv)
    limits = {
        k: int(os.environ.get(f"TECHI_VALIDATOR_{k.upper()}", v)) for k, v in DEFAULT_LIMITS.items()
    }
    try:
        files = {n: (args.inputs / n).read_bytes() for n in INPUTS}
    except OSError as error:
        print(f"research-validator: missing input: {error.filename}", file=sys.stderr)
        return EXIT_REFUSED
    body = validate(files, purpose=args.purpose, limits=limits)
    try:
        path = write_once(args.out, body)
    except FileExistsError:
        print(
            "research-validator: a result for these inputs exists; it is never overwritten",
            file=sys.stderr,
        )
        return EXIT_REFUSED
    print(f"research-validator: {body['verdict']} -> {path.name}")
    return {"reproduced": 0, "mismatch": EXIT_MISMATCH}.get(body["verdict"], EXIT_REFUSED)


if __name__ == "__main__":
    sys.exit(main())
