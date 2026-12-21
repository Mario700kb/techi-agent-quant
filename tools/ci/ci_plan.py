"""What one GitHub run has to check (AQ #15). Standard library only; the answer goes to ``$GITHUB_OUTPUT``.

    python3 tools/ci/ci_plan.py full [--python311 auto|yes|no]     # ci.yml: the full regression of a release candidate
    python3 tools/ci/ci_plan.py fast [--base COMMIT] --files FILE  # fast.yml: what the commits since the last green run touch

* **Python 3.13** runs every time. **3.11** runs when asked for, when the last complete pass on it is older than its marker artifact lives
  (7 days), or when the dependencies changed since then. GitHub's own schedule would need this file on ``main``.
* **fast** compares with the last commit whose run was green, never with the previous push: a run that a newer commit ended has proved
  nothing, so its changes stay in the next plan.
* A file selects the tests that **name** its module, plus ``ALWAYS``. A dependency, a shared fixture, configuration, the database layer, the
  application's frame, a CI file or a source file that no test names selects all tests. Imports are not followed: a test that reaches a
  module only through another one is not selected. This is a filter for routine commits and no evidence for a release: that is the full run.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Final

ROOT: Final = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tools.release import delivery, local_ci  # noqa: E402 - both are standard library only

JOBS: Final = 4  # parallel test jobs of a whole run, each with PROCESSES processes
PROCESSES: Final = 4
TARGET: Final = 240.0  # seconds of tests one job of a fast run should take
MARKER: Final = "python-3.11-passed"
API: Final = "packages/maq-api/tests/"
ALWAYS: Final = (
    "tests/test_ci_security.py", "tests/test_local_ci.py", "tests/test_execution_lockdown.py", "tests/test_no_live_order_paths.py",
    "tests/test_public_ip_hygiene.py", "tests/test_state_docs.py", API + "test_api_contract.py", API + "test_api_security.py",
    API + "test_scalping_continuity.py", API + "test_server_messages.py",
)  # fmt: skip
EVERYTHING: Final = (
    "uv.lock", "pyproject.toml", "*/pyproject.toml", ".python-version", "conftest.py", "*/conftest.py", "tests/fakes/*", "tests/auth_support.py",
    "tests/factories.py", "tests/markers.py", ".github/*", "packages/maq-api/src/maq_api/schemas.py",
    "tools/ci/*", "tools/release/local_ci.py", "tools/release/delivery.py", "config/*", "agents/prompts/*", "packages/maq-core/src/*",
    "packages/maq-api/src/maq_api/db/*", "packages/maq-api/src/maq_api/app.py", "packages/maq-api/src/maq_api/context.py",
    "packages/maq-api/src/maq_api/settings.py", "packages/maq-api/src/maq_api/permissions.py", "packages/maq-api/src/maq_api/routes/deps.py",
)  # fmt: skip
NO_PYTHON: Final = ("docs", "dev", "frontend")  # components whose files only select the tests that name them
# The dashboard's own tests (component "tests" in delivery.py) are TypeScript: no Python test names or imports them, and the
# dashboard job runs them (WEB). Python test files keep the strict rule (a file no test is or names selects all tests).
FRONTEND_ONLY: Final = ("dashboard/*",)
WINDOWS: Final = ("packages/maq-core/*", "packages/maq-brokers/*", "packages/maq-risk/*", "packages/maq-engine/*", "services/mt5-gateway/*",
                  "execution/*", "conftest.py", "tests/conftest.py", "tests/factories.py", "tests/markers.py", "tests/fakes/*", "tests/test_mt5_executor.py", "uv.lock", "pyproject.toml", ".github/workflows/fast.yml")  # fmt: skip
WEB: Final = ("dashboard/*", ".github/workflows/fast.yml")
LOCKS: Final = ("uv.lock", "*pyproject.toml", "dashboard/package.json", "dashboard/package-lock.json", "tools/ci/pip-audit/*", ".github/workflows/fast.yml")
IMAGES: Final = ("docker/*", "compose*", "deploy/*", "tools/release/*", "tools/ci/*", "security/*", ".github/workflows/security.yml")


def test_files() -> list[str]:
    found = [p for folder in ("tests", "packages", "services") for p in (ROOT / folder).rglob("test_*.py")]
    return sorted(str(p.relative_to(ROOT)) for p in found if "tests" in p.relative_to(ROOT).parts and ".venv" not in p.parts)


def names_of(path: str) -> list[str]:
    """What a test writes when it uses this file: the module, the package of an ``__init__``, or the file's own name."""
    p = Path(path)
    if p.suffix == ".py":
        return [p.parent.name if p.stem == "__init__" else p.stem]
    return [p.name]


def select(files: list[str], texts: dict[str, str]) -> tuple[list[str] | None, str]:
    """The test files for these changes and why. ``None``: all of them."""
    chosen = set(ALWAYS) & texts.keys()
    for path in files:
        if delivery.match(path, EVERYTHING):
            return None, f"{path} can reach every test"
        if path in texts:
            chosen.add(path)
            continue
        words = re.compile("|".join(rf"(?<![A-Za-z0-9_]){re.escape(n)}(?![A-Za-z0-9_])" for n in names_of(path)))
        naming = {t for t, text in texts.items() if words.search(text) or words.search(Path(t).stem.removeprefix("test_"))}
        chosen |= naming
        if not naming and delivery.component_of(path) not in NO_PYTHON and not delivery.match(path, FRONTEND_ONLY):
            return None, f"no test names {path}"
    chosen |= {t for command in (delivery.select_tests(files).get("python") or [])[6:] for t in texts if t.startswith(command)}
    return sorted(chosen), f"{len(files)} changed files"


def jobs_for(chosen: list[str] | None, seconds: dict[str, float]) -> int:
    if chosen is None:
        return JOBS
    usual = sorted(seconds.values())[len(seconds) * 3 // 4] if seconds else 20.0  # a new file counts as a slow one
    need = sum(seconds.get(f, usual) for f in chosen) / PROCESSES / TARGET
    return min(max(math.ceil(need), 1), JOBS, max(len(chosen) // PROCESSES, 1))


def matrix(python: str, of: int) -> list[dict[str, Any]]:
    return [{"python": python, "part": n, "of": of} for n in range(1, of + 1)]


# ---------------------------------------------------------------- what GitHub and git know
def ask(path: str) -> Any:
    """One read of the repository's own API; ``None`` when it does not answer."""
    command = ["gh", "api", f"repos/{os.environ.get('GITHUB_REPOSITORY', '')}/{path}"]
    done = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603 - fixed argv, no shell
    try:
        return json.loads(done.stdout) if done.returncode == 0 else None
    except ValueError:
        return None


def changed(base: str) -> list[str] | None:
    """Every path that differs, a renamed file under both names; ``None`` when ``base`` is no ancestor."""
    command = ["git", "merge-base", "--is-ancestor", base, "HEAD"]
    if subprocess.run(command, cwd=ROOT, capture_output=True, check=False).returncode:  # noqa: S603 - fixed argv, no shell
        return None
    return [f for f in delivery.git("diff", "--no-renames", "--name-only", "-z", base, "HEAD").split("\0") if f]


def last_green() -> str | None:
    """Only a fast run counts: the full one has neither PostgreSQL nor the audits in it."""
    runs = (ask("actions/workflows/fast.yml/runs?status=success&per_page=30") or {}).get("workflow_runs") or []
    for run in sorted(runs, key=lambda r: str(r["created_at"]), reverse=True):
        if changed(str(run["head_sha"])) is not None:
            return str(run["head_sha"])
    return None


def python311(wish: str) -> tuple[bool, str]:
    if wish in ("yes", "no"):
        return wish == "yes", f"asked for: {wish}"
    found = ask(f"actions/artifacts?name={MARKER}&per_page=10")
    live = [a for a in (found or {}).get("artifacts") or [] if not a.get("expired")]
    for marker in sorted(live, key=lambda a: str(a["created_at"]), reverse=True):
        files = changed(str(marker["workflow_run"]["head_sha"]))
        if files is not None:
            moved = [f for f in files if delivery.match(f, (*delivery.DEPENDENCY_FILES, "services/*/pyproject.toml"))]
            return bool(moved), f"dependencies changed: {moved[0]}" if moved else f"passed on {marker['created_at']}"
    return True, "no complete pass in the last 7 days"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("full")
    p.add_argument("--python311", choices=("auto", "yes", "no"), default="auto")
    p = sub.add_parser("fast")
    p.add_argument("--base", default="")
    p.add_argument("--files", type=Path, required=True, help="where the selected test files are written; empty: all")
    args = parser.parse_args(argv)
    out: dict[str, Any]
    if args.command == "full":
        old, why = python311(args.python311)
        out = {"tests": [*matrix("3.13", JOBS), *(matrix("3.11", JOBS) if old else [])], "pythons": ["3.13", *(["3.11"] if old else [])]}
        note = f"Python 3.11: {'yes' if old else 'no'} ({why})"
    else:
        base = args.base or last_green()
        files = changed(base) if base else None
        if files is None:
            chosen, why, files = None, "no earlier green commit to compare with", ["uv.lock", ".github/workflows/fast.yml"]
        else:
            chosen, why = select(files, {t: (ROOT / t).read_text(encoding="utf-8") for t in test_files()})
        seconds = json.loads(local_ci.SECONDS.read_text(encoding="utf-8")) if local_ci.SECONDS.is_file() else {}
        args.files.write_text("".join(f"{f}\n" for f in chosen or []), encoding="utf-8")
        out = {"tests": matrix("3.13", jobs_for(chosen, seconds)), "all": chosen is None, "web": any(delivery.match(f, WEB) for f in files),
               "windows": any(delivery.match(f, WINDOWS) for f in files), "locks": any(delivery.match(f, LOCKS) for f in files),
               "risk_class": delivery.make_plan(files).risk_class}  # fmt: skip
        note = f"since {str(base)[:12]}: {why}; tests: {'all' if chosen is None else len(chosen)} files; change class {out['risk_class']} (OD-48)"
        if any(delivery.match(f, IMAGES) for f in files):
            note += ". Image, Compose or release files changed: the Security workflow is needed before a release"
    for target in (os.environ.get("GITHUB_OUTPUT"), os.environ.get("GITHUB_STEP_SUMMARY")):
        if target:
            with open(target, "a", encoding="utf-8") as handle:
                handle.write(f"{note}\n" if target == os.environ.get("GITHUB_STEP_SUMMARY") else "".join(f"{k}={json.dumps(v)}\n" for k, v in out.items()))
    print(note, json.dumps(out, indent=1), sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
