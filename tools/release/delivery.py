"""Component-aware delivery: what changed, what to test, what to build and what to deploy.

    python3 tools/release/delivery.py plan --from <deployed ref> [--to HEAD]      # components + deploy plan
    python3 tools/release/delivery.py qa   --from <ref> [--to HEAD] [--run] [--full]   # risk level + targeted tests

Standard library only, read only (``qa --run`` runs the selected tests and records the evidence). Rules:

* Components: frontend (dashboard/), backend (Python code the API image contains), migration (Alembic versions),
  gateway (MT5 gateway image inputs), backup image, host tooling (deploy/), compose / edge configuration,
  dev environment, tests, docs. Docs, tests and dev changes never build or deploy anything.
* The dashboard is built into the API image (remaining dependency: a frontend change still ships a new API image,
  but rebuilds only the web stage and recreates only the API container).
* Only affected containers are recreated: PostgreSQL, the edge proxy and the MT5 gateway are never touched for an
  API change. A migration runs only when a migration file changed; ``techi-dbroles apply`` only then or when the
  role tool changed. maq-core / maq-brokers are also gateway inputs: flagged, the gateway rebuild stays a decision.
* QA levels: CRITICAL (authentication, authorization, sessions, CSRF, migrations, database roles, trading locks,
  risk, broker / execution, paid AI calls, dependency locks), STANDARD (other backend, configuration, compose),
  FAST (frontend outside the security boundary, tests only). The highest level of any changed file wins.
* Evidence reuse: a passing run is recorded in ``.qa-evidence/ledger.jsonl`` under a key that is the hash of
  (P1-06, 2026-12-09): the command; the blob hash of every input (changed files, selected tests and the FULL tree of
  every touched package or service, all files, not only ``*.py``); ``uv.lock`` and the other dependency / tool
  configuration files; the interpreter version (``sys.version`` and ``.python-version``); every ``conftest.py`` and
  every file under a ``fixtures`` / ``golden`` / ``testdata`` / ``data`` folder of the test roots; the relevant
  environment (``MAQ_*``, ``TECHI_*``, ``TZ``, ``PYTHONHASHSEED``, ``UV_PYTHON``: values are hashed, never stored);
  and the commit sha of the ``--from`` ref. Any change to one of them is a new key, so a stale pass is never
  reused; the same command with identical inputs is not run again.

QA levels and what triggers them (also in deploy/runbooks/delivery-and-release.md):

* FAST: frontend outside the security boundary and tests only. Runs the changed / related tests (vitest related,
  the pytest files that name a changed module) and the typecheck.
* STANDARD: other backend, configuration, compose, host tooling, backup / research-engine / gateway image inputs and
  migrations that carry no CRITICAL path. Targeted tests; target at most 10 minutes.
* CRITICAL: any CRITICAL path (authentication, authorization, sessions, CSRF, migrations, database roles, trading
  locks, risk, broker / execution, paid AI calls, dependency locks, the API Dockerfile, research runner / broker).
  Targeted tests plus the area suites of ``AREA_SUITES``.
* FULL: the whole Python suite (``packages/maq-api`` and ``tests``) and the whole web suite. Triggered by a
  dependency lock or ``pyproject.toml`` change (automatic), by ``--full`` (operator or a failed targeted run), and
  before every release candidate that groups several changes. FULL is not a level of the change but a scope of the
  run; the printed ``full_suite`` flag says when it applies.

Risk-based change classes (OD-48, operator decision 2026-12-21, P0). ``plan`` and ``qa`` print ``risk_class`` and its
``checks``; the class picks the release procedure, ``qa_level`` keeps picking the tests. The highest class of any file
wins; a path no rule names is C (fail closed):

* A (UI and presentation): ``dashboard/*`` except the CRITICAL dashboard files and the API contract files. Typecheck,
  related vitest, build, Playwright smoke; npm audit only when the dashboard manifest or lock changed; component-only
  deployment.
* B (research, analytics, internal API): ``research_engine/*``, ``maq_api/research/*``, ``maq_api/factory/*``,
  ``maq_api/services/ai_*`` and ``research_*``, the research and diagnostics routes, the API contract files, Python
  tests, CI and release tooling, minus ``CLASS_C_KEEP``. Targeted tests, the API contract test, the full suite only for
  a shared module, a focused review for ``FOCUSED_REVIEW``; component-only deployment.
* C (trading, risk, execution, database, authentication, locks, gateways, migrations, everything CRITICAL not
  reclassified): targeted tests; full ci.yml + security.yml and independent review only for large or critical changes
  (operator, 2026-12-23); verified backup, rollback, written approval, window, 5-minute observation, lock checks.
* Every deployment of any class keeps ``ALWAYS_CONTROLS`` (approval, backup, rollback image, locks).
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LEDGER = ROOT / ".qa-evidence" / "ledger.jsonl"

# (component, patterns): first match wins, so the specific entries come first.
COMPONENTS: list[tuple[str, tuple[str, ...]]] = [
    ("docs", ("docs/*", "*.md", "work/*", "LICENSE*")),
    ("dev", ("dev/*",)),
    ("tests", ("tests/*", "packages/*/tests/*", "services/*/tests/*", "dashboard/src/test/*")),
    ("migration", ("packages/maq-api/src/maq_api/db/migrations/versions/*",)),
    ("frontend", ("dashboard/*",)),
    ("research_engine", ("research_engine/*", "docker/research-engine/*", "deploy/research-worker/*",
                         "compose.research-worker.yaml")),
    ("gateway", ("services/mt5-gateway/*", "docker/mt5/*")),
    ("backup_image", ("docker/backup/*",)),
    ("host_tooling", ("deploy/*",)),
    ("compose", ("compose*.yaml", "docker/caddy/*", "docker/edge/*")),
    ("backend", ("packages/*", "config/*", "agents/*", "data/*", "deepseek/*", "execution/*", "fusion/*",
                 "orchestrator/*", "plugins/*", "risk/*", "tools/*", "validation/*", "pyproject.toml",
                 "uv.lock", "docker/api/*")),
]  # fmt: skip
GATEWAY_SHARED = ("packages/maq-core/src/*", "packages/maq-brokers/src/*")
# The research worker image carries the maq-api package and runs the campaign tick, the lifecycle automation and the
# evidence importer from it (deploy/research-worker/research_worker.py): a change here needs a new worker image.
# 2026-12-09: + what that code imports outside those folders (measured: import closure of
# deploy/research-worker/research_worker.py and of research/ + factory/: maq_markets.sessions and backtest.metrics,
# maq_api.messages, redaction, market_provenance, permissions, security.audit) and the dependency lock (the worker's
# virtual environment is built from it).
WORKER_SHARED = ("packages/maq-api/src/maq_api/research/*", "packages/maq-api/src/maq_api/factory/*",
                 "packages/maq-api/src/maq_api/services/*", "packages/maq-api/src/maq_api/db/*",
                 "packages/maq-core/src/*", "packages/maq-markets/src/*",
                 "packages/maq-api/src/maq_api/__init__.py", "packages/maq-api/src/maq_api/messages.py",
                 "packages/maq-api/src/maq_api/redaction.py", "packages/maq-api/src/maq_api/market_provenance.py",
                 "packages/maq-api/src/maq_api/permissions.py", "packages/maq-api/src/maq_api/security/__init__.py",
                 "packages/maq-api/src/maq_api/security/audit.py",
                 "uv.lock", "pyproject.toml", "packages/*/pyproject.toml")  # fmt: skip
# Files of the research_engine component that are inputs of the worker image (compose.research-worker.yaml is
# deployment configuration: recreate, no build) and of the sandbox image (the engine only: the sandbox imports no
# workspace package).
WORKER_IMAGE_INPUTS = ("research_engine/*", "docker/research-engine/*", "deploy/research-worker/*")
SANDBOX_IMAGE_INPUTS = ("research_engine/*", "docker/research-engine/*")
DEPENDENCY_FILES = ("uv.lock", "pyproject.toml", "packages/*/pyproject.toml")
# P1-06: what an evidence key covers besides the changed files and the selected tests
#: files (relative to the repository root, glob allowed) hashed into every key: lock, interpreter pin, tool configuration
KEY_FILES = ("uv.lock", "pyproject.toml", ".python-version", "packages/*/pyproject.toml", "services/*/pyproject.toml",
             "conftest.py", "dashboard/package.json", "dashboard/package-lock.json", "dashboard/vitest.config.*",
             "dashboard/vite.config.*", "dashboard/tsconfig*.json")  # fmt: skip
#: folders (relative globs) holding tests; their conftest.py and fixture folders are hashed into every key
TEST_ROOTS = ("tests", "packages/*/tests", "services/*/tests", "dashboard/src/test")
FIXTURE_DIRS = frozenset({"fixtures", "golden", "testdata", "data"})
#: top-level trees whose every file is hashed when one of their files changed
PACKAGE_ROOT = re.compile(
    r"^((?:packages|services)/[^/]+|research_engine|dashboard/src|deploy|docker/[^/]+)/"
)
SKIP_PARTS = frozenset({"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules", ".venv",
                        ".git", "dist", ".qa-evidence"})  # fmt: skip
ENV_PREFIXES = ("MAQ_", "TECHI_")
ENV_NAMES = ("TZ", "PYTHONHASHSEED", "UV_PYTHON")

CRITICAL: tuple[str, ...] = (
    "packages/maq-api/src/maq_api/security/*", "packages/maq-api/src/maq_api/routes/auth.py",
    "packages/maq-api/src/maq_api/routes/deps.py", "packages/maq-api/src/maq_api/permissions.py",
    "packages/maq-api/src/maq_api/web_security.py", "packages/maq-api/src/maq_api/app.py",
    "packages/maq-api/src/maq_api/settings.py", "packages/maq-api/src/maq_api/db/migrations/*",
    "packages/maq-api/src/maq_api/db/models.py", "packages/maq-api/src/maq_api/db/session.py",
    "packages/maq-api/src/maq_api/db/pool_monitor.py", "deploy/techi_ops/dbroles.py",
    "packages/maq-core/src/maq_core/safety*", "packages/maq-risk/*", "packages/maq-brokers/*",
    "packages/maq-engine/*", "execution/*", "risk/*", "services/mt5-gateway/*",
    "packages/maq-api/src/maq_api/services/signal_paper*", "packages/maq-api/src/maq_api/services/analysis*",
    "packages/maq-api/src/maq_api/services/ai_*", "packages/maq-api/src/maq_api/services/api_agents*",
    "uv.lock", "pyproject.toml", "packages/*/pyproject.toml", "dashboard/package-lock.json",
    "dashboard/src/lib/auth.tsx", "dashboard/src/lib/webauthn.ts", "dashboard/src/api/client.ts",
    "dashboard/src/pages/Security.tsx", "docker/api/Dockerfile",
    "research_engine/runner.py", "research_engine/broker.py", "packages/maq-api/src/maq_api/research/*",
)  # fmt: skip
STANDARD_COMPONENTS = {
    "backend",
    "compose",
    "host_tooling",
    "gateway",
    "backup_image",
    "research_engine",
}
LEVELS = ("NONE", "FAST", "STANDARD", "CRITICAL")

# Focused suites a CRITICAL area always adds (on top of the tests that match the changed files).
API_TESTS = "packages/maq-api/tests/"
AREA_SUITES: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    (("packages/maq-api/src/maq_api/security/*", "packages/maq-api/src/maq_api/routes/auth.py",
      "packages/maq-api/src/maq_api/routes/deps.py", "packages/maq-api/src/maq_api/permissions.py",
      "packages/maq-api/src/maq_api/web_security.py", "packages/maq-api/src/maq_api/settings.py",
      "dashboard/src/lib/auth.tsx", "dashboard/src/lib/webauthn.ts", "dashboard/src/pages/Security.tsx"),
     (API_TESTS + "test_auth.py", API_TESTS + "test_passkeys.py", API_TESTS + "test_web_security.py",
      API_TESTS + "test_api_security.py")),
    (("packages/maq-api/src/maq_api/db/*", "deploy/techi_ops/dbroles.py"),
     (API_TESTS + "test_migrations_roundtrip.py", API_TESTS + "test_db_pool.py", API_TESTS + "test_api_database.py",
      "tests/test_dbroles.py")),
    (("packages/maq-core/src/maq_core/safety*", "execution/*", "packages/maq-brokers/*", "packages/maq-engine/*"),
     ("tests/test_execution_lockdown.py", "tests/test_no_live_order_paths.py")),
    (("packages/maq-risk/*", "risk/*"), ("packages/maq-risk/tests/",)),
    (("packages/maq-api/src/maq_api/services/analysis*", "packages/maq-api/src/maq_api/services/ai_*"),
     (API_TESTS + "test_phase25_analysis.py",)),
    (("packages/maq-api/src/maq_api/app.py",), (API_TESTS + "test_db_pool.py", API_TESTS + "test_api_contract.py")),
    (("research_engine/*", "packages/maq-api/src/maq_api/research/*", "docker/research-engine/*"),
     (API_TESTS + "test_research_jobs.py", API_TESTS + "test_research_engine_runner.py",
      API_TESTS + "test_research_engine_engine.py", API_TESTS + "test_research_engine_engine_sf2c.py",
      API_TESTS + "test_research_engine_backtest.py", API_TESTS + "test_research_evidence.py",
      API_TESTS + "test_research_windows_package.py",
      API_TESTS + "test_research_engine_ea_build.py", API_TESTS + "test_research_importer.py",
      API_TESTS + "test_research_importer_postgres.py",
      API_TESTS + "test_research_dashboard_api.py", API_TESTS + "test_attribution.py",
      API_TESTS + "test_research_store.py", API_TESTS + "test_research_upload_real.py",
      API_TESTS + "test_terminals.py")),
    (("packages/maq-api/src/maq_api/terminals.py", "packages/maq-api/src/maq_api/execution_ledger.py",
      "packages/maq-api/src/maq_api/routes/terminals.py", "packages/maq-api/src/maq_api/attribution.py",
      "packages/maq-api/src/maq_api/db/migrations/versions/0021_*", "dashboard/src/pages/Terminals.tsx",
      "packages/maq-api/src/maq_api/terminal_gateways.py", "packages/maq-api/src/maq_api/services/terminal_*",
      "deploy/host/techi-terminal-lifecycle"),
     (API_TESTS + "test_terminals.py", API_TESTS + "test_execution_ledger.py", API_TESTS + "test_terminal_monitors.py", API_TESTS + "test_terminal_deals.py", API_TESTS + "test_terminal_accounts.py", API_TESTS + "test_terminal_lifecycle.py",
      API_TESTS + "test_execution_ledger_postgres.py", API_TESTS + "test_attribution.py")),
]  # fmt: skip

# ---------------------------------------------------------------- risk-based change classes (OD-48, 2026-12-21, P0)
# The class picks the release procedure; ``qa_level`` above still picks the tests and is unchanged. A change set gets the
# highest class of any of its files; a path no rule names is class C (fail closed).
CLASSES = ("-", "A", "B", "C")  # "-": nothing deploys (documentation, the dev environment)
_API = "packages/maq-api/src/maq_api/"
#: never A or B, whatever else matches: the research-integrity core (spans, firewall, hold-out, trial accounting,
#: qualification, jobs, protocols, validation), the runner / broker boundary, paid AI calls, credentials, release
#: constants, lifecycle grants, the shared test fixtures (they lift the locks) and the lock guard tests
CLASS_C_KEEP: tuple[str, ...] = (
    *(f"{_API}research/{m}.py" for m in ("spans", "firewall", "datasets", "trial_ledger", "qualification", "jobs",
                                         "protocols", "confirmatory_spans", "agents")),
    _API + "research/validation_*", _API + "factory/holdout*", _API + "factory/promotion*",
    _API + "factory/lifecycle.py", _API + "factory/generator.py", _API + "factory/research_lab.py",
    _API + "services/ai_accounts.py", _API + "services/ai_registry.py", _API + "services/ai_profiles.py",
    "research_engine/runner.py", "research_engine/broker.py",
    "conftest.py", "*/conftest.py", "tests/fakes/*", "tests/auth_support.py", "tests/test_execution_lockdown.py",
    "tests/test_no_live_order_paths.py", "packages/maq-api/tests/test_scalping_continuity.py",
)  # fmt: skip
CLASS_NONE: tuple[str, ...] = ("docs/*", "*.md", "work/*", "LICENSE*", "dev/*")
#: dashboard files that describe the API (class B: the API contract test guards them)
API_CONTRACT = ("dashboard/src/api/types.ts", "dashboard/src/api/serverMessages.json")
#: class B: research, analytics and the internal research API, the research worker, Python tests, CI and release tooling
CLASS_B: tuple[str, ...] = (
    "research_engine/*", "docker/research-engine/*", "deploy/research-worker/*", "compose.research-worker.yaml",
    _API + "research/*", _API + "factory/*", _API + "services/ai_*", _API + "services/research_*",
    _API + "intelligence/*", _API + "routes/research*.py", _API + "routes/ai_diagnostics.py", *API_CONTRACT,
    "tests/*", "packages/*/tests/*", "services/*/tests/*", ".github/*", "tools/ci/*", "tools/release/*",
)  # fmt: skip
#: class B files whose change gets a focused review (research integrity, the sandbox's isolation, the CI gates)
FOCUSED_REVIEW: tuple[str, ...] = (
    *(f"{_API}research/{m}.py" for m in ("campaigns", "evidence", "evidence_check", "importer", "resolution",
                                         "dev_lessons", "lessons", "lifecycle_policy", "campaign_jobs", "prereg",
                                         "profiles", "executions", "native", "native_interpreter")),
    *(f"{_API}factory/{m}.py" for m in ("campaign", "campaign_results", "candidates", "cost_models", "costs",
                                        "dynamic_registry", "registry", "spec", "market_research", "timeframes",
                                        "spread_profile", "research")),
    _API + "factory/indicators*", _API + "services/research_costs.py", _API + "services/research_datasets.py",
    _API + "services/research_validations.py",
    *(f"research_engine/{m}.py" for m in ("engine", "backtest", "protocol", "validator", "holidays")),
    "docker/research-engine/*", "compose.research-worker.yaml", ".github/*", "tools/ci/*", "tools/release/*",
)  # fmt: skip
#: shared modules: a change reaches every test (they are class C themselves)
SHARED_MODULES: tuple[str, ...] = (
    _API + "db/*", _API + "app.py", _API + "settings*", _API + "routes/deps*", _API + "permissions.py",
    "packages/maq-core/src/maq_core/safety*",
)  # fmt: skip
CLASS_CHECKS: dict[str, tuple[str, ...]] = {
    "-": ("none: nothing is built or deployed",),
    "A": ("typecheck (npx tsc --noEmit)", "vitest related to the changed files", "web build (npm run build)",
          "Playwright smoke (fast.yml)", "component-only deployment"),
    "B": ("targeted Python tests (delivery.py qa: the tests that name a changed module + the area suites)",
          "API contract test (packages/maq-api/tests/test_api_contract.py)",
          "full Python suite only when a shared module changed (db/*, app.py, settings*, routes/deps*, permissions.py, "
          "maq_core/safety*: class C)", "component-only deployment"),
    "C": ("targeted tests; full ci.yml + security.yml and independent review for large or critical changes (OD-48, 2026-12-23)",
          "verified local backup", "verified rollback", "written operator approval", "deployment window",
          "5-minute observation", "lock checks (BROKER_WRITES_LOCKED True, DEMO writes False)"),
}  # fmt: skip
#: every deployment, whatever its class (mandatory controls, AGENTS.md; never relaxed by a class)
ALWAYS_CONTROLS = ("operator approval of the deployment", "backup before the deployment",
                   "a verified rollback image", "the trading locks stay as they are")  # fmt: skip


def match(path: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(path, p) for p in patterns)


def git(*args: str) -> str:
    # argv list, shell=False: git with arguments built here
    command = ["git", *args]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=True)  # noqa: S603
    return result.stdout


def changed_files(base: str, head: str) -> list[str]:
    files = set(
        git("diff", "--name-only", f"{base}...{head}" if head != "WORKTREE" else base).split()
    )
    if head == "WORKTREE":
        files |= set(git("ls-files", "--others", "--exclude-standard").split())
    return sorted(f for f in files if f)


def component_of(path: str) -> str:
    for name, patterns in COMPONENTS:
        if match(path, patterns):
            return name
    return "other"


def level_of(path: str, component: str) -> str:
    if match(path, CRITICAL):
        return "CRITICAL"
    if component in STANDARD_COMPONENTS or component == "migration":
        return "STANDARD"
    if component in ("frontend", "tests", "other"):
        return "FAST"
    return "NONE"


def risk_class_of(path: str) -> str:
    """The change class of one file (OD-48): A UI and presentation, B research / analytics / internal API, C trading,
    risk, execution, database, authentication, locks, gateways, migrations and every path no rule names."""
    if match(path, CLASS_C_KEEP):
        return "C"
    if match(path, CLASS_NONE):
        return "-"
    if match(path, API_CONTRACT):
        return "B"
    # client.ts, auth, passkeys, the Security page and the lock stay C
    if path.startswith("dashboard/"):
        return "C" if match(path, CRITICAL) else "A"
    if match(path, CLASS_B):
        return "B"
    return "C"


def class_checks(cls: str, files: list[str]) -> list[str]:
    """What a change set of class ``cls`` needs before its release, with the conditional checks spelled out."""
    checks = list(CLASS_CHECKS[cls])
    dashboard = [f for f in files if f.startswith("dashboard/")]
    if dashboard and cls != "A":
        checks += [c for c in CLASS_CHECKS["A"] if c != "component-only deployment"]
    if any(f in ("dashboard/package.json", "dashboard/package-lock.json") for f in files):
        checks.append("npm audit (the dashboard manifest or lock changed)")
    if cls == "B":
        review = [f for f in files if risk_class_of(f) == "B" and match(f, FOCUSED_REVIEW)]
        if review:
            checks.append(f"focused review: {', '.join(review[:8])}")
    if any(match(f, SHARED_MODULES) or match(f, DEPENDENCY_FILES) for f in files):
        checks.append("full Python suite (a shared module or the dependency lock changed)")
    return checks


@dataclass
class Plan:
    files: dict[str, list[str]] = field(default_factory=dict)
    level: str = "NONE"
    reasons: list[str] = field(default_factory=list)
    risk_class: str = "-"
    class_reasons: list[str] = field(default_factory=list)

    @property
    def all_files(self) -> list[str]:
        return sorted(f for files in self.files.values() for f in files)

    def risk(self, deploys: bool) -> dict[str, object]:
        checks = class_checks(self.risk_class, self.all_files)
        if not deploys:
            checks = [c for c in checks if c != "component-only deployment"]
        return {"risk_class": self.risk_class, "class_reasons": self.class_reasons[:12], "checks": checks,
                "controls": list(ALWAYS_CONTROLS) if deploys else []}  # fmt: skip

    @property
    def components(self) -> set[str]:
        return set(self.files)

    def as_dict(self) -> dict[str, object]:
        c = self.components
        api_image = bool(c & {"frontend", "backend", "migration"})
        steps: list[str] = []
        engine_files = self.files.get("research_engine", [])
        worker_shared = [f for f in self.files.get("backend", []) if match(f, WORKER_SHARED)]
        worker_build = bool(worker_shared) or any(
            match(f, WORKER_IMAGE_INPUTS) for f in engine_files
        )
        sandbox_build = any(match(f, SANDBOX_IMAGE_INPUTS) for f in engine_files)
        worker_recreate = worker_build or bool(engine_files)
        edge_build = any(match(f, ("docker/edge/*",)) for f in self.files.get("compose", []))
        images = ((["api"] if api_image else []) + (["gateway"] if "gateway" in c else [])
                  + (["backup"] if "backup_image" in c else []) + (["worker"] if worker_build else [])
                  + (["sandbox"] if sandbox_build else []) + (["edge"] if edge_build else []))  # fmt: skip
        if api_image:
            steps.append(
                "build: API image only (release.py build --image api; cached layers reused)"
            )
        if "gateway" in c:
            steps.append(
                "build: MT5 gateway image (release.py build --image mt5; its own inputs changed)"
            )
        if "backup_image" in c:
            steps.append("build: backup image (release.py build --image backup)")
        if worker_build:
            steps.append(
                "build: research worker image (release.py build --image worker): it carries the changed code "
                "(maq-api campaign tick, lifecycle automation, importer, deploy/research-worker/*); deployed ONLY by "
                "a new worker image, never by copying files"
            )
        if sandbox_build:
            steps.append(
                "build: research sandbox image (release.py build --image sandbox): the engine changed; the launcher "
                "pins the sandbox by image id, so switching to it is a separate decision"
            )
        if edge_build:
            steps.append(
                "build: edge proxy image (release.py build --image edge; the Caddy pin comes from compose.yaml)"
            )
        steps.append("deploy: fresh verified backup")
        if "host_tooling" in c:
            steps.append("deploy: install changed host tooling (deploy/)")
        if "migration" in c:
            steps.append("deploy: run the migrate job, then techi-dbroles apply + verify")
        elif any(f == "deploy/techi_ops/dbroles.py" for f in self.files.get("host_tooling", [])):
            steps.append("deploy: techi-dbroles apply + verify")
        recreate = (["api"] if api_image else []) + (["mt5"] if "gateway" in c else [])
        if "compose" in c:
            steps.append(
                "deploy: compose/edge configuration changed: render diff and review before any recreate"
            )
        if worker_recreate:
            steps.append(
                "deploy: recreate the research worker (TECHI_RESEARCH_WORKER_IMAGE) and run verify-worker"
            )
        if recreate:
            steps.append(
                f"deploy: recreate only {', '.join(recreate)} (--no-deps); 5-minute observation"
            )
        untouched = [s for s in ("postgres", "mt5", "proxy") if s not in recreate]
        warnings = []
        shared = [f for f in self.files.get("backend", []) if match(f, GATEWAY_SHARED)]
        if shared and "gateway" not in c:
            warnings.append("maq-core / maq-brokers changed: they are also MT5 gateway inputs; the gateway keeps its "
                            "image unless its behaviour must change (decision)")  # fmt: skip
        if (
            any(match(f, DEPENDENCY_FILES) for f in self.files.get("backend", []))
            and not sandbox_build
        ):
            warnings.append("the dependency lock changed: the research sandbox keeps its pinned image unless a "
                            "rebuild (release.py build --image sandbox) is decided")  # fmt: skip
        deploys = not c <= {"docs", "tests", "dev"}
        if not deploys:
            steps, images = ["nothing to build or deploy"], []
            recreate, untouched = [], ["postgres", "mt5", "proxy", "api"]
        return {"components": {k: len(v) for k, v in sorted(self.files.items())}, "qa_level": self.level,
                "qa_reasons": self.reasons[:12], **self.risk(deploys), "images": images, "recreate": recreate,
                "untouched": untouched, "steps": steps, "warnings": warnings}  # fmt: skip


def make_plan(files: list[str]) -> Plan:
    plan = Plan()
    for path in files:
        component = component_of(path)
        plan.files.setdefault(component, []).append(path)
        level = level_of(path, component)
        if LEVELS.index(level) > LEVELS.index(plan.level):
            plan.level = level
        if level == "CRITICAL":
            plan.reasons.append(path)
        cls = risk_class_of(path)
        if CLASSES.index(cls) > CLASSES.index(plan.risk_class):
            plan.risk_class, plan.class_reasons = cls, []
        if cls == plan.risk_class and cls != "-":
            plan.class_reasons.append(path)
    return plan


def full_suite(files: list[str]) -> bool:
    """A dependency lock / project configuration change runs the whole suite (a concrete reason)."""
    return any(match(f, DEPENDENCY_FILES) for f in files)


def select_tests(files: list[str], full: bool = False) -> dict[str, list[str]]:
    """Targeted tests: changed tests, tests that name a changed module, and the CRITICAL area suites.

    ``full`` (``qa --full``, or a dependency change) selects the FULL scope: the whole Python and web suites."""
    py: set[str] = set()
    web: set[str] = set()
    test_files = [
        p for p in git("ls-files", "*test_*.py").split() if "/tests/" in p or p.startswith("tests/")
    ]
    for path in files:
        if (
            path.endswith(".py")
            and ("/tests/" in path or path.startswith("tests/"))
            and Path(ROOT / path).exists()
        ):
            py.add(path)
        elif path.endswith(".py") and "/src/" in path:
            stem = Path(path).stem
            if stem not in ("__init__", "models", "app", "settings"):
                py.update(t for t in test_files if stem in Path(t).stem)
        if path.startswith("dashboard/src/") and path.endswith((".ts", ".tsx")):
            web.add(path.removeprefix("dashboard/"))
        for patterns, suites in AREA_SUITES:
            if match(path, patterns):
                py.update(suites)
    if full or full_suite(files):
        py = {
            "packages/maq-api",
            "tests",
        }  # shared dependency change: the whole Python suite (a concrete reason)
    commands: dict[str, list[str]] = {}
    if py:
        commands["python"] = ["uv", "run", "pytest", "-q", "-p", "no:cacheprovider", *sorted(py)]
    if web or full:
        whole_web = full or any(f == "dashboard/package-lock.json" for f in files)
        commands["web"] = (
            ["npx", "vitest", "run"]
            if whole_web
            else ["npx", "vitest", "related", "--run", *sorted(web)]
        )
        commands["typecheck"] = ["npx", "tsc", "--noEmit", "-p", "."]
    return commands


def tree_files(directory: Path) -> list[Path]:
    """Every file under ``directory`` (all suffixes), minus caches, virtual environments and compiled files."""
    found: list[Path] = []
    for folder, dirs, names in os.walk(directory):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_PARTS and not d.endswith(".egg-info"))
        found += [Path(folder) / n for n in sorted(names) if not n.endswith((".pyc", ".pyo"))]
    return found


def blob(path: str) -> str:
    file = ROOT / path
    if file.is_dir():  # the whole tree, not only *.py: data files, SQL, JSON, templates, migrations
        return hashlib.sha256(
            "".join(
                f"{p.relative_to(ROOT)}:{blob(str(p.relative_to(ROOT)))}" for p in tree_files(file)
            ).encode()
        ).hexdigest()
    return hashlib.sha256(file.read_bytes()).hexdigest() if file.exists() else "absent"


def package_roots(files: list[str]) -> list[str]:
    """The tree of every package / service / component a changed file belongs to (hashed in full)."""
    return sorted({m.group(1) for f in files if (m := PACKAGE_ROOT.match(f))})


def support_files() -> list[str]:
    """conftest.py files and fixture folders of the test roots, plus the lock and tool configuration."""
    found: set[str] = set()
    for pattern in KEY_FILES:
        found.update(str(p.relative_to(ROOT)) for p in ROOT.glob(pattern) if p.is_file())
    for pattern in TEST_ROOTS:
        for root in ROOT.glob(pattern):
            for path in tree_files(root):
                parts = path.relative_to(root).parts
                if path.name == "conftest.py" or FIXTURE_DIRS & set(parts[:-1]):
                    found.add(str(path.relative_to(ROOT)))
    return sorted(found)


def relevant_env() -> dict[str, str]:
    """Names and value hashes of the environment that can change a test outcome (never the values themselves)."""
    selected = {k: v for k, v in os.environ.items() if k.startswith(ENV_PREFIXES) or k in ENV_NAMES}
    return {k: hashlib.sha256(v.encode()).hexdigest() for k, v in sorted(selected.items())}


def ref_sha(ref: str) -> str:
    """The commit a ``--from`` ref names (a moved tag or branch is a new key); ``unresolved`` outside a repository."""
    try:
        return git("rev-parse", "--verify", f"{ref}^{{commit}}").strip()
    except (subprocess.CalledProcessError, OSError):
        return "unresolved"


def evidence_context(base_sha: str = "") -> dict[str, object]:
    return {
        "from": base_sha,
        "python": sys.version,
        "support": {p: blob(p) for p in support_files()},
        "env": relevant_env(),
    }


def evidence_key(command: list[str], inputs: list[str], base_sha: str = "") -> str:
    """The cache key of one passing run (see the module docstring for what it covers)."""
    return hashlib.sha256(
        json.dumps(
            [command, {p: blob(p) for p in sorted(set(inputs))}, evidence_context(base_sha)],
            sort_keys=True,
        ).encode()
    ).hexdigest()


def reused(key: str) -> dict[str, object] | None:
    if not LEDGER.exists():
        return None
    for line in reversed(LEDGER.read_text().splitlines()):
        entry = json.loads(line)
        if entry.get("key") == key and entry.get("ok"):
            return dict(entry)
    return None


def run_qa(files: list[str], plan: Plan, base_sha: str = "", full: bool = False) -> int:
    failures = 0
    for name, command in select_tests(files, full=full).items():
        inputs = (files + package_roots(files)
                  + [a for a in command if (ROOT / a).exists() or (ROOT / "dashboard" / a).exists()])  # fmt: skip
        key = evidence_key(command, inputs, base_sha)
        previous = reused(key)
        if previous:
            print(f"[{name}] reused evidence from {previous['ts']} (identical inputs)")
            continue
        cwd = ROOT / "dashboard" if name in ("web", "typecheck") else ROOT
        started = time.time()
        ok = subprocess.run(command, cwd=cwd, check=False).returncode == 0  # noqa: S603 - fixed tool argv
        print(f"[{name}] {'passed' if ok else 'FAILED'} in {time.time() - started:.0f}s")
        if ok:
            LEDGER.parent.mkdir(exist_ok=True)
            with LEDGER.open("a") as handle:
                handle.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "key": key,
                                         "from": base_sha, "full": full, "name": name, "level": plan.level, "command": command, "ok": True}) + "\n")  # fmt: skip
        failures += not ok
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="delivery", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "qa"):
        p = sub.add_parser(name)
        p.add_argument(
            "--from", dest="base", required=True, help="the deployed ref (tag or commit)"
        )
        p.add_argument(
            "--to",
            dest="head",
            default="HEAD",
            help="target ref, or WORKTREE for uncommitted changes",
        )
        if name == "qa":
            p.add_argument(
                "--run", action="store_true", help="run the selected tests (default: show them)"
            )
            p.add_argument(
                "--full",
                action="store_true",
                help="FULL scope: the whole Python and web suites (automatic for a dependency lock change)",
            )
    args = parser.parse_args(argv)
    files = changed_files(args.base, args.head)
    plan = make_plan(files)
    if args.command == "plan":
        print(json.dumps(plan.as_dict(), indent=2))
        return 0
    full = bool(args.full)
    commands = select_tests(files, full=full)
    print(json.dumps({"qa_level": plan.level, "full_suite": full or full_suite(files),
                      "reasons": plan.reasons[:12], "risk_class": plan.risk_class,
                      "checks": class_checks(plan.risk_class, files),
                      "commands": {k: " ".join(v) for k, v in commands.items()}}, indent=2))  # fmt: skip
    return run_qa(files, plan, ref_sha(args.base), full) if args.run else 0


if __name__ == "__main__":
    sys.exit(main())
