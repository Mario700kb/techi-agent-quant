"""Safe provider-CLI runner (ADR-0015 §11-13; closes B7).

* ``subprocess.Popen`` with an argument **list** and ``shell=False`` on every OS; never a string
  command, ``list2cmdline`` or ``cmd /c``.
* The executable is pinned (``ResolvedExecutable``) and re-hashed before every call.
* The prompt goes through stdin only; argv comes from an approved template.
* The child gets an allowlisted environment and an empty, runner-owned working directory.
* POSIX: a new session (process group); timeout/cancel → ``killpg(SIGTERM)``, then ``SIGKILL``
  after a grace period. Windows: a suspended spawn assigned to a Job Object, then resumed;
  timeout/cancel → ``TerminateJobObject`` (fallback ``taskkill /T /F``).
* ``communicate()`` always runs with a timeout, including the drain after a kill (the D-21
  root cause: a grandchild holding the pipes open).
* Cleanup is **verified** after every call. If processes remain, the result is flagged
  ``cleanup_incomplete``, a CRITICAL log is written and the next call for this account is
  refused until the processes are gone.
* Logs carry the account, template id, executable fingerprint, model, exit status, duration and
  a redacted stderr tail. Never the prompt, the environment or stdout; argv only at DEBUG (it
  never contains a secret: templates are fixed and the prompt is on stdin).
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from maq_core.process.environment import child_environment
from maq_core.process.resolve import ResolutionError, ResolvedExecutable, check_fallback_arguments
from maq_core.process.templates import Template, TemplateError

log = logging.getLogger("maq_core.process")

MAX_TIMEOUT_SECONDS = 900.0
KILL_GRACE_SECONDS = 5.0
DRAIN_SECONDS = 2.0
VERIFY_SECONDS = 2.0
STDERR_TAIL_BYTES = 2048
MAX_OUTPUT_CHARS = 4 * 1024 * 1024
_SLICE = 0.1

# Failure classification from the CLI's own messages (T-CLI-06). Order matters.
_FAILURES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("not_signed_in", re.compile(r"not (logged|signed) in|please (log|sign) in|login required|"
                                 r"unauthori[sz]ed|authentication (failed|required)|\b401\b", re.I)),
    ("usage_limit", re.compile(r"usage limit|quota|limit reached|credit balance|out of credits|"
                               r"billing", re.I)),
    ("rate_limited", re.compile(r"rate.?limit|too many requests|\b429\b", re.I)),
    ("model_unavailable", re.compile(r"(unknown|invalid|unsupported) model|model .{0,40}"
                                     r"(not (found|available|supported)|does not exist)", re.I)),
)  # fmt: skip
_SECRETS = re.compile(
    r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}|"
    r"\b(sk|pk|rk|nvapi|ghp|gho|xox[abp])[-_][A-Za-z0-9_-]{8,}|"
    r"\b[A-Za-z0-9_-]{32,}\b"
)


def redact_text(text: str) -> str:
    return _SECRETS.sub(lambda m: (m.group(1) or "") + "[REDACTED]", text)


def classify_failure(text: str) -> str:
    for code, pattern in _FAILURES:
        if pattern.search(text):
            return code
    return "cli_error"


class CliRunError(RuntimeError):
    """A refused or failed CLI call. ``code`` is one of the documented error codes."""

    def __init__(self, code: str, message: str, result: CliResult | None = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.result = result


@dataclass(frozen=True)
class CliResult:
    code: str  # ok | timeout | cancelled | not_signed_in | usage_limit | rate_limited | ...
    exit_code: int | None
    stdout: str
    output_file_text: str | None
    stderr_tail: str  # redacted, at most STDERR_TAIL_BYTES
    duration_seconds: float
    cleanup_ok: bool

    @property
    def ok(self) -> bool:
        return self.code == "ok"

    @property
    def output(self) -> str:
        """The CLI's answer: the output file if the template writes one, else stdout."""
        return (self.output_file_text if self.output_file_text is not None else self.stdout).strip()


@dataclass
class _Leftover:
    """Processes that survived a kill; the account stays blocked until they are gone."""

    pgid: int | None = None
    job: Any = None

    def gone(self) -> bool:
        if self.job is not None:
            try:
                return not self.job.process_ids()
            except OSError:
                return False
        if self.pgid is not None:
            return _group_gone(self.pgid)
        return True


def _group_gone(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False  # something with that group id exists that we may not signal
    return False


def _wait_group_gone(pgid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while not _group_gone(pgid):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)
    return True


class CliRunner:
    """Runs one provider account's CLI. Thread-safe; at most ``max_concurrency`` calls at once."""

    def __init__(
        self,
        account: str,
        executable: ResolvedExecutable,
        *,
        environ: Mapping[str, str] | None = None,
        network: Iterable[str] = (),
        max_concurrency: int = 1,
        kill_grace_seconds: float = KILL_GRACE_SECONDS,
        on_critical: Callable[[str, str], None] | None = None,
        windows: bool | None = None,
    ) -> None:
        if not 1 <= max_concurrency <= 4:
            raise ValueError("max_concurrency must be 1..4")
        self.account = account
        self.executable = executable
        self._environ = environ
        self._network = tuple(network)
        self._slots = threading.BoundedSemaphore(max_concurrency)
        self._grace = kill_grace_seconds
        self._on_critical = on_critical
        self._windows = sys.platform == "win32" if windows is None else windows
        self._leftover: _Leftover | None = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ public
    @property
    def blocked(self) -> bool:
        with self._lock:
            if self._leftover is not None and self._leftover.gone():
                self._release_leftover()
            return self._leftover is not None

    def run(
        self,
        template: Template,
        *,
        stdin_text: str = "",
        timeout: float,
        model: str | None = None,
        allowed_models: Iterable[str] = (),
        cancel: threading.Event | None = None,
    ) -> CliResult:
        if not 0 < timeout <= MAX_TIMEOUT_SECONDS:
            raise CliRunError(
                "invalid_timeout", f"timeout must be in (0, {MAX_TIMEOUT_SECONDS:.0f}] s"
            )
        if not self._slots.acquire(timeout=timeout):
            raise CliRunError("busy", f"{self.account}: concurrency limit reached")
        try:
            if self.blocked:
                raise CliRunError(
                    "cleanup_incomplete",
                    f"{self.account}: processes from an earlier call are still running",
                )
            try:
                self.executable.verify_unchanged()
            except ResolutionError as error:
                raise CliRunError(error.code, str(error)) from error
            return self._run(template, stdin_text, timeout, model, allowed_models, cancel)
        finally:
            self._slots.release()

    # ------------------------------------------------------------------ internals
    def _run(
        self,
        template: Template,
        stdin_text: str,
        timeout: float,
        model: str | None,
        allowed_models: Iterable[str],
        cancel: threading.Event | None,
    ) -> CliResult:
        root = Path(tempfile.mkdtemp(prefix="techi-cli-"))  # 0700 on POSIX
        try:
            work = root / "work"  # empty, runner-owned working directory
            work.mkdir()
            out_dir = root / "out"
            out_dir.mkdir()
            output_file = str(out_dir / "result.txt") if template.uses_output_file else None
            try:
                args = template.render(model=model, allowed_models=allowed_models,
                                       output_file=output_file)  # fmt: skip
                if self.executable.degraded:
                    check_fallback_arguments([self.executable.program, *args])
            except (TemplateError, ResolutionError) as error:
                raise CliRunError(error.code, str(error)) from error
            argv = [*self.executable.argv_prefix, *args]
            env = child_environment(
                os.environ if self._environ is None else self._environ,
                network=self._network, windows=self._windows,
            )  # fmt: skip
            log.debug("cli argv account=%s argv=%r", self.account, argv)
            started = time.monotonic()
            result = self._execute(argv, env, str(work), stdin_text, timeout, cancel, output_file,
                                   started)  # fmt: skip
            self._log(template, model, result)
            return result
        finally:
            shutil.rmtree(root, ignore_errors=True)  # the output file never outlives the call

    def _execute(
        self,
        argv: list[str],
        env: dict[str, str],
        cwd: str,
        stdin_text: str,
        timeout: float,
        cancel: threading.Event | None,
        output_file: str | None,
        started: float,
    ) -> CliResult:
        job: Any = None
        kwargs: dict[str, Any] = {}
        if self._windows:
            from maq_core.process import winjob

            try:
                job = winjob.Job()  # created before the spawn: no job, no process
            except OSError as error:
                raise CliRunError("refused", f"job object unavailable: {error}") from error
            kwargs["creationflags"] = winjob.spawn_flags()
        else:
            kwargs["start_new_session"] = True
        try:
            process = subprocess.Popen(  # noqa: S603 - argv list, shell=False, pinned program
                argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=cwd, env=env, shell=False, text=True, encoding="utf-8", errors="replace",
                **kwargs,
            )  # fmt: skip
        except OSError as error:
            if job is not None:
                job.close()
            raise CliRunError("not_installed", f"could not start: {error.strerror}") from error
        if job is not None:
            try:
                job.assign(process.pid)
                job.resume(process.pid)
            except OSError as error:
                job.kill_unassigned(process.pid)
                job.close()
                self._drain(process)
                raise CliRunError("refused", f"job assignment failed: {error}") from error
        pgid = None if self._windows else process.pid

        outcome = "ok"
        stdout, stderr = "", ""
        deadline = started + timeout
        stdin_payload: str | None = stdin_text
        while True:
            try:
                stdout, stderr = process.communicate(stdin_payload, timeout=_SLICE)
                break
            except subprocess.TimeoutExpired:
                stdin_payload = None  # already handed to the writer; never resent
                if cancel is not None and cancel.is_set():
                    outcome = "cancelled"
                elif time.monotonic() >= deadline:
                    outcome = "timeout"
                else:
                    continue
                self._kill_tree(process, pgid, job)
                stdout, stderr = self._drain(process)
                break

        cleanup_ok = self._finish(process, pgid, job)
        duration = time.monotonic() - started
        output_text = None
        if output_file is not None and os.path.isfile(output_file):
            output_text = Path(output_file).read_text(encoding="utf-8", errors="replace")
            output_text = output_text[:MAX_OUTPUT_CHARS]
        stdout = (stdout or "")[:MAX_OUTPUT_CHARS]
        tail = redact_text((stderr or "")[-STDERR_TAIL_BYTES:])
        code = outcome
        if outcome == "ok" and process.returncode != 0:
            code = classify_failure(f"{stderr}\n{stdout}")
        return CliResult(code, process.returncode, stdout, output_text, tail, duration, cleanup_ok)

    def _kill_tree(self, process: subprocess.Popen[str], pgid: int | None, job: Any) -> None:
        if job is not None:
            job.terminate(process.pid)
            return
        assert pgid is not None
        try:
            os.killpg(pgid, signal.SIGTERM)
        except ProcessLookupError:
            return
        deadline = time.monotonic() + self._grace
        while time.monotonic() < deadline:
            if process.poll() is not None and _group_gone(pgid):
                return
            time.sleep(0.05)
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pgid, signal.SIGKILL)

    def _drain(self, process: subprocess.Popen[str]) -> tuple[str, str]:
        try:
            out, err = process.communicate(timeout=DRAIN_SECONDS)
            return out or "", err or ""
        except subprocess.TimeoutExpired:
            process.kill()
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None:
                    with contextlib.suppress(OSError):
                        stream.close()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=DRAIN_SECONDS)
            return "", ""

    def _finish(self, process: subprocess.Popen[str], pgid: int | None, job: Any) -> bool:
        """Kill any straggler and verify that nothing of this call is still running."""
        if process.poll() is None:
            process.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=DRAIN_SECONDS)
        if job is not None:
            try:
                if job.process_ids():
                    job.terminate(process.pid)
                clean = bool(job.wait_empty(VERIFY_SECONDS))
            except OSError:
                clean = False  # the job cannot be queried: fail closed, keep the handle
            if clean:
                job.close()
                return True
            self._block(_Leftover(job=job))
            return False
        assert pgid is not None
        if not _group_gone(pgid):
            with contextlib.suppress(ProcessLookupError):
                os.killpg(pgid, signal.SIGKILL)  # a grandchild outlived the CLI
        if _wait_group_gone(pgid, VERIFY_SECONDS):
            return True
        self._block(_Leftover(pgid=pgid))
        return False

    def _block(self, leftover: _Leftover) -> None:
        with self._lock:
            self._leftover = leftover
        message = f"{self.account}: CLI processes survived the kill; the account is blocked"
        log.critical("cli cleanup_incomplete account=%s", self.account)
        if self._on_critical is not None:
            self._on_critical("cleanup_incomplete", message)

    def _release_leftover(self) -> None:
        leftover = self._leftover
        self._leftover = None
        if leftover is not None and leftover.job is not None:
            leftover.job.close()

    def _log(self, template: Template, model: str | None, result: CliResult) -> None:
        level = logging.INFO if result.ok else logging.WARNING
        log.log(
            level,
            "cli call account=%s template=%s executable=%s mode=%s model=%s code=%s exit=%s "
            "duration=%.2fs cleanup_ok=%s",
            self.account, template.id, self.executable.fingerprint, self.executable.mode,
            model or "-", result.code, result.exit_code, result.duration_seconds,
            result.cleanup_ok,
        )  # fmt: skip
        if not result.ok and result.stderr_tail:
            log.warning("cli stderr tail account=%s: %s", self.account, result.stderr_tail)
