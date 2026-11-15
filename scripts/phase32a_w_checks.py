"""Phase 3.2a host checks W-3 .. W-6 for the safe CLI runner (B7; review R3).

Guide: docs/operations/phase-3-2a-windows-prerequisites.md (section "W-2 .. W-7").

    uv run python scripts/phase32a_w_checks.py w3   # how codex / claude are resolved
    uv run python scripts/phase32a_w_checks.py w4   # `--version` through the runner
    uv run python scripts/phase32a_w_checks.py w5   # timeout + grandchild, 0 leftovers
    uv run python scripts/phase32a_w_checks.py w6   # child environment (variable NAMES only)

Safety: no prompt is ever sent and no model is called (W-4 runs only the approved
``--version`` probe). W-5 and W-6 run harmless doubles: the Python interpreter itself, and on
Windows also a throw-away ``.cmd`` file in a new private directory, deleted afterwards. W-6
injects synthetic canary variables into the runner's *input* environment; the operator never
has to set a fake key. Nothing touches the repository, the dashboard database, the MT5 gateway
or a CLI account. Environment **values** are never printed. Paths under the user profile are
shown as ``%USERPROFILE%`` / ``%HOME%``.

Exit code: 0 = every check PASS; 1 = at least one FAIL; 2 = a check could not run.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path

from maq_core.process import PROBE_VERSION, CliRunError, CliRunner, ResolutionError
from maq_core.process import resolve_executable as resolve
from maq_core.process.environment import FIXED, POSIX_ALLOWED, WINDOWS_ALLOWED
from maq_core.process.resolve import FALLBACK_SAFE
from maq_core.process.templates import Template

WINDOWS = sys.platform == "win32"
MARKER = "TECHI_W5_" + "MARKER"  # split so this file's own text is not a process match
TIMEOUT = 3.0
MAX_RETURN_SECONDS = 8.0  # ADR-0015 §13: timeout + 5 s on Windows
# Synthetic canaries (never real values): none of them may reach the child (W-6). One shared
# obviously-fake value, assigned by name, so no key-shaped literal sits in this file.
CANARY_VALUE = "w6-synthetic-canary"
CANARY_NAMES = (
    "NODE_OPTIONS", "NODE_PATH", "MAQ_GATEWAY_TOKEN", "MAQ_API_DATABASE_URL", "MAQ_API_KEK_FILE",
    "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "GEMINI_API_KEY",
    "NVIDIA_API_KEY", "BINANCE_API_KEY",
)  # fmt: skip
CANARIES = dict.fromkeys(CANARY_NAMES, CANARY_VALUE)
# Added by the operating system or interpreter inside the double, not by the runner.
PLATFORM_ARTIFACTS = frozenset({"__CF_USER_TEXT_ENCODING", "__PYVENV_LAUNCHER__"})


def redact(text: str, environ: Mapping[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    for name in ("USERPROFILE", "HOME"):
        value = env.get(name)
        if value and len(value) > 3:
            text = re.sub(re.escape(value), f"%{name}%", text, flags=re.IGNORECASE)
    return text


def emit(check: str, verdict: str, details: dict[str, object]) -> None:
    print(redact(json.dumps({"check": check, **details}, indent=2, default=str)))
    print(f"{check}: {verdict}")


def interpreter() -> str:
    """The real interpreter (not a venv redirector), so W-6 sees only what the runner passes."""
    return str(getattr(sys, "_base_executable", None) or sys.executable)


# ---------------------------------------------------------------------------- W-3
def w3() -> int:
    expected = (
        {"codex": {"node_script", "vendor_binary"}, "claude": {"native"}}
        if WINDOWS
        else {"codex": {"native"}, "claude": {"native"}}
    )
    worst = 0
    for name, modes in expected.items():
        try:
            pinned = resolve(name)
        except ResolutionError as error:
            emit(f"W-3 {name}", "FAIL", {"error": error.code, "message": str(error)})
            worst = max(worst, 1)
            continue
        ok = pinned.mode in modes
        emit(f"W-3 {name}", "PASS" if ok else "FAIL", {
            "mode": pinned.mode, "expected": sorted(modes), "degraded": pinned.degraded,
            "program": pinned.program, "program_sha256": pinned.program_sha256,
            "script": pinned.script, "script_sha256": pinned.script_sha256,
            "notes": list(pinned.notes),
        })  # fmt: skip
        worst = max(worst, 0 if ok else 1)
    return worst


# ---------------------------------------------------------------------------- W-4
def w4() -> int:
    worst = 0
    for name in ("codex", "claude"):
        try:
            pinned = resolve(name)
            result = CliRunner(name, pinned).run(PROBE_VERSION, timeout=30)
        except (ResolutionError, CliRunError) as error:
            emit(
                f"W-4 {name}", "FAIL", {"error": getattr(error, "code", "?"), "message": str(error)}
            )
            worst = max(worst, 1)
            continue
        first_line = (result.stdout.strip().splitlines() or [""])[0][:120]
        ok = result.code == "ok" and result.exit_code == 0 and result.cleanup_ok
        emit(f"W-4 {name}", "PASS" if ok else "FAIL", {
            "mode": pinned.mode, "executable": pinned.fingerprint, "code": result.code,
            "exit_code": result.exit_code, "version": first_line,
            "duration_seconds": round(result.duration_seconds, 2), "cleanup_ok": result.cleanup_ok,
            "stderr_tail": result.stderr_tail if not ok else "",
        })  # fmt: skip
        worst = max(worst, 0 if ok else 1)
    return worst


# ---------------------------------------------------------------------------- W-5
def leftovers() -> list[str]:
    """Processes whose command line carries the marker (this process excluded)."""
    if WINDOWS:
        shell = os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32",
                             "WindowsPowerShell", "v1.0", "powershell.exe")  # fmt: skip
        query = (
            "$m = 'TECHI_W5_' + 'MARKER'; Get-CimInstance Win32_Process | "
            "Where-Object { $_.CommandLine -like ('*' + $m + '*') } | "
            'ForEach-Object { "$($_.ProcessId) $($_.Name)" }'
        )
        out = subprocess.run(  # noqa: S603 - fixed absolute system binary, fixed script
            [shell, "-NoProfile", "-NonInteractive", "-Command", query],
            capture_output=True, text=True, timeout=120, check=False,
        )  # fmt: skip
        lines = out.stdout.splitlines()
    else:
        out = subprocess.run(  # fixed absolute system binary
            ["/bin/ps", "-axo", "pid=,command="], capture_output=True, text=True, timeout=60,
            check=False,
        )  # fmt: skip
        lines = [line for line in out.stdout.splitlines() if MARKER in line]
    own = str(os.getpid())
    return [line.strip() for line in lines if line.strip() and line.split()[0] != own]


def _timeout_case(
    label: str, runner: CliRunner, template: Template
) -> tuple[int, dict[str, object]]:
    started = time.monotonic()
    try:
        result = runner.run(template, timeout=TIMEOUT)
    except CliRunError as error:
        return 1, {"case": label, "error": error.code, "message": str(error)}
    elapsed = time.monotonic() - started
    time.sleep(1.0)  # let the OS finish tearing down before counting
    left = leftovers()
    ok = (result.code == "timeout" and result.cleanup_ok and elapsed < MAX_RETURN_SECONDS
          and not left)  # fmt: skip
    return (0 if ok else 1), {
        "case": label, "mode": runner.executable.mode, "code": result.code,
        "returned_after_seconds": round(elapsed, 2), "limit_seconds": MAX_RETURN_SECONDS,
        "cleanup_ok": result.cleanup_ok, "leftover_processes": left,
        "verdict": "PASS" if ok else "FAIL",
    }  # fmt: skip


def w5() -> int:
    before = leftovers()
    if before:
        emit("W-5", "NOT RUN", {"reason": "marker processes already exist; end them first",
                                "processes": before})  # fmt: skip
        return 2
    grandchild = f"import time; time.sleep(60)  # {MARKER}"
    child = (f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', "
             f"{grandchild!r}]); time.sleep(60)  # {MARKER}")  # fmt: skip
    cases: list[dict[str, object]] = []
    worst = 0
    native = CliRunner("w5-native-double", resolve(sys.executable))
    code, details = _timeout_case("native .exe double + grandchild", native,
                                  Template("w5-native-double", ("-c", child)))  # fmt: skip
    worst, _ = max(worst, code), cases.append(details)
    if WINDOWS:
        base = tempfile.gettempdir()
        if not FALLBACK_SAFE.match(base):  # e.g. a profile path with a space or `~`
            base = os.environ.get("SYSTEMDRIVE", "C:") + "\\"
        work = Path(tempfile.mkdtemp(prefix="techi-w5-", dir=base))
        try:
            double = work / "double.cmd"
            double.write_text(f'@echo off\r\n"{interpreter()}" -c "{grandchild}"\r\n',
                              encoding="ascii")  # fmt: skip
            shim = CliRunner("w5-cmd-double", resolve(str(double)))
            code, details = _timeout_case(".cmd double (degraded fallback) + grandchild", shim,
                                          PROBE_VERSION)  # fmt: skip
            worst, _ = max(worst, code), cases.append(details)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    emit("W-5", "PASS" if worst == 0 else "FAIL", {"timeout_seconds": TIMEOUT, "cases": cases})
    return worst


# ---------------------------------------------------------------------------- W-6
def w6() -> int:
    probe = "import json, os; print(json.dumps(sorted(os.environ)))"
    parent = {**os.environ, **CANARIES}
    runner = CliRunner("w6-env-double", resolve(interpreter()), environ=parent)
    try:
        result = runner.run(Template("w6-env-names", ("-c", probe)), timeout=30)
        names: list[str] = json.loads(result.stdout)
    except (CliRunError, ValueError) as error:
        emit("W-6", "NOT RUN", {"error": str(error)})
        return 2
    upper = {n.upper() for n in names}
    allowed = {n.upper() for n in (*(WINDOWS_ALLOWED if WINDOWS else POSIX_ALLOWED), *FIXED)}
    leaked = sorted(n for n in names if n.upper() in {c.upper() for c in CANARIES}
                    or n.upper().startswith(("NODE_", "MAQ_")))  # fmt: skip
    required = ("SYSTEMROOT", "COMSPEC", "PATHEXT") if WINDOWS else ("PATH",)
    missing = [n for n in required if n not in upper]
    unexpected = sorted(
        n for n in names if n.upper() not in allowed and n not in PLATFORM_ARTIFACTS
    )
    ok = not leaked and not missing and not unexpected and result.cleanup_ok
    emit("W-6", "PASS" if ok else "FAIL", {
        "child_variable_names": names, "canaries_offered": sorted(CANARIES),
        "leaked": leaked, "missing_required": missing, "unexpected": unexpected,
        "platform_artifacts_seen": sorted(set(names) & PLATFORM_ARTIFACTS),
        "cleanup_ok": result.cleanup_ok,
    })  # fmt: skip
    return 0 if ok else 1


CHECKS: dict[str, Callable[[], int]] = {"w3": w3, "w4": w4, "w5": w5, "w6": w6}


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0].lower() not in CHECKS:
        print(__doc__)
        return 2
    print(f"platform={sys.platform} python={sys.version.split()[0]}")
    try:
        return CHECKS[argv[0].lower()]()
    except Exception as error:  # report, never hide: the check could not run
        print(f"{argv[0]}: NOT RUN ({type(error).__name__}: {redact(str(error))})")
        return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
