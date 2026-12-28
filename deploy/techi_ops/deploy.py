"""``techi-deploy``: recreate only the affected services of the running stack (dry run unless ``--execute``).

    techi-deploy apply --label a7-rc8 --api-image sha256:<digest> [--migrate] [--execute]
    techi-deploy apply --label cfg-1 --set MAQ_API_PASSKEYS=0 [--execute]        # configuration only, no image
    techi-deploy apply --label a4-store --add-overlay compose.onprem.research.yaml [--execute]   # reviewed overlay
    techi-deploy observe [--minutes 5]
    techi-deploy verify-worker [--container techi-research-research-worker-1]
    techi-deploy dashboard --bundle techi-dashboard-<commit12>.tar --sha256 <64 hex> [--execute]
    techi-deploy dashboard --rollback [--execute]

Host tool, standard library only. Steps (each refuses on failure; nothing after a refusal runs):

1. preflight: the image is already loaded and named by digest (no pull, no build here);
2. a fresh backup, verified with ``techi-backupctl verify`` (exit 0 required);
3. a new env file ``/etc/techi/<label>/techi.env`` = the running ``/opt/techi/techi.env`` with the image digest
   and/or the ``--set`` keys changed; the rendered Compose diff may contain nothing else;
4. only with ``--migrate`` (a migration in the release): the migrate job as the owner role, then
   ``techi-dbroles apply`` + ``verify``;
5. ``up -d --no-deps --no-build --pull never --wait`` of the affected services only (api for an API image or an
   ``MAQ_API_*`` key): PostgreSQL, the edge proxy and the MT5 gateway are never recreated by an API release;
6. ``techi-dbroles check-api``; the previous env file is kept as ``techi.env.pre-<label>`` (rollback);
7. a small release record ``release-<label>.json`` in the ops state directory (label, time, the API image ID as
   deployed, the previous API image ID, sha256 of the compose files and of the installed host tooling under
   ``deploy/bin``, ``deploy/techi_ops`` and ``deploy/host``; the worker and sandbox are not applied here), written
   atomically (P0-02). The same record is also written as ``release.json`` (the current release identity).

``verify-worker`` (P0-01, read-only) fails when the running research worker has a mount at /opt/research-worker or
when the sha256 of its research_worker.py differs from the ``org.techi.worker-code.sha256`` label of its image.

``dashboard`` (P1 component deployment, change class A) installs a dashboard bundle built by
``tools/release/release.py build --image dashboard`` WITHOUT touching any container: it runs no docker or systemctl
command at all. With ``compose.onprem.dashboard.yaml`` the API serves ``/srv/techi/dashboard`` read-only, where
``dist`` is a relative symlink ``releases/<id>`` (``<id>`` = the first 12 hex of the bundle's sha256). Steps (dry run
unless ``--execute``; every check fails closed): the bundle's sha256 equals ``--sha256`` and its manifest; every tar
member is a regular ``dist/`` file listed in the manifest with that sha256, and every listed file is present; the
release is staged in ``releases/.staging-*`` and renamed to ``releases/<id>``, with the previous release's own
``assets/`` files copied in (N-1, so open tabs still load their chunks); ``dist`` is switched by ONE ``rename(2)`` of a
new symlink over the old one (atomic: every request sees the whole old or the whole new release); a deployment record
is written to the ops state directory. ``--rollback`` re-verifies the previous release directory against its stored
manifest and switches back the same way. Release directories are never pruned here.
"""

from __future__ import annotations

import argparse
import contextlib
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from deploy.techi_ops.common import Result, sha256_file

TECHI = Path("/opt/techi")
ENV = TECHI / "techi.env"
STACK_ENV = Path("/etc/techi/compose-stack.env")
OPS_STATE = Path(
    "/var/lib/techi-ops"
)  # the ops state directory (health.json, alerts.jsonl live here)
WORKER_CONTAINER = "techi-research-research-worker-1"
EA_TERMINAL = "techi-mt5-ea-1"
WORKER_CODE_DIR = "/opt/research-worker"
WORKER_CODE_FILE = f"{WORKER_CODE_DIR}/research_worker.py"
WORKER_CODE_LABEL = "org.techi.worker-code.sha256"
SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
LABEL = re.compile(r"^[a-z0-9][a-z0-9.-]{1,40}$")
KEY = re.compile(r"^(MAQ_API_[A-Z0-9_]+|TECHI_[A-Z0-9_]+)$")
# Stack keys that only feed the API container (compose.onprem.yaml), with the variable the API sees.
API_STACK_KEYS = {
    "TECHI_AI_PROMPT_CACHE": "MAQ_API_AI_PROMPT_CACHE",
    "TECHI_AI_COMPACT_CONTEXT": "MAQ_API_AI_COMPACT_CONTEXT",
    "TECHI_AI_COMPACT_PROVIDERS": "MAQ_API_AI_COMPACT_PROVIDERS",
    "TECHI_MARKET_CONTEXT": "MAQ_API_MARKET_CONTEXT",  # 2026-12-26: context in the gold request; changes no entry rule
    "TECHI_ASSISTANT": "MAQ_API_ASSISTANT",  # OD-58: pages, tools and approvals
    "TECHI_ASSISTANT_URL": "MAQ_API_ASSISTANT_URL",  # OD-59: the container with the official Claude Code program
    "TECHI_FUSION2_CAPABILITIES": "MAQ_API_FUSION2_CAPABILITIES",  # v03.23.0: the ceiling; switches nothing on by itself
    "TECHI_SCALPING_PAPER": "MAQ_API_SCALPING_PAPER",  # v03.26.0: permission only; the activation is the operator's
    "TECHI_TERMINAL_MARKET_DATA": "MAQ_API_TERMINAL_MARKET_DATA",  # v03.27.0: prices of the scalping terminal; reads only
    "TECHI_TICK_STREAM": "MAQ_API_TICK_STREAM",  # MT-4: its live ticks; reads only
    "TECHI_SCALPING_TICK_PROTOCOL": "MAQ_API_SCALPING_TICK_PROTOCOL",  # MT-4: permission only; the activation is the operator's
}
APP_PASSWORD_FILE = "/etc/techi/secrets/techi_db_app_password"  # noqa: S105 - a path, not a secret
SECRET_WORDS = ("PASSWORD", "SECRET", "TOKEN", "KEY_FILE", "SESSION_KEY")
# Reviewed overlays techi-deploy may add, with the only rendered lines each may introduce: an api environment key
# (a bare NAME), or an exact rendered line (anything with a space or a colon), e.g. one reviewed read-only bind mount.
REVIEWED_OVERLAYS = {
    "compose.onprem.research.yaml": ("MAQ_RESEARCH_EVIDENCE_DIR", "MAQ_RESEARCH_EX5_ALLOWLIST"),
    "compose.onprem.research-store.yaml": (
        "MAQ_RESEARCH_STORE_DIR", "- type: bind", "source: /srv/techi/research-store",
        "target: /var/lib/techi/research-store", "read_only: true", "bind:", "create_host_path: false",
    ),
    # Backup & Recovery panel (2026-12-10, option A): the sanitized status record, read only
    "compose.onprem.backup-status.yaml": (
        "MAQ_BACKUP_STATUS_FILE", "- type: bind", "source: /var/lib/techi-backup-status",
        "target: /run/techi-backup-status", "read_only: true", "bind:", "create_host_path: false",
    ),
    # P1 component deployment (2026-12-21): the dashboard releases, read only, over the image's /app/dashboard
    "compose.onprem.dashboard.yaml": (
        "- type: bind", "source: /srv/techi/dashboard", "target: /app/dashboard", "read_only: true", "bind:",
        "create_host_path: false",
    ),
}  # fmt: skip
DASHBOARD_OVERLAY = "compose.onprem.dashboard.yaml"
DASHBOARD_ROOT = Path("/srv/techi/dashboard")  # bind-mounted read-only at /app/dashboard (DASHBOARD_OVERLAY)
DASHBOARD_LINK = "dist"  # the API serves /app/dashboard/dist: here a relative symlink releases/<id>
DASHBOARD_FORMAT = "techi-dashboard-bundle/1"  # = tools/release/release.py DASHBOARD_FORMAT
DASHBOARD_ID = re.compile(r"^[0-9a-f]{12}$")
DASHBOARD_MAX_FILES = 5000
DASHBOARD_MAX_BYTES = 200 * 1024 * 1024  # uncompressed; the dashboard is a few MB
Runner = Callable[[Sequence[str]], Result]


def run(args: Sequence[str]) -> Result:
    completed = subprocess.run(list(args), capture_output=True, text=True, check=False)  # noqa: S603 - argv list
    return Result(completed.returncode, completed.stdout, completed.stderr)


class Refused(Exception):
    pass


@dataclass
class Stack:
    overlays: list[str]
    extra_env: list[str]

    @classmethod
    def load(cls, text: str) -> Stack:
        values = dict(re.findall(r'^(TECHI_[A-Z_]+)="?([^"\n]*)"?$', text, re.M))
        return cls(
            values.get("TECHI_COMPOSE_OVERLAYS", "").split(),
            values.get("TECHI_EXTRA_ENV_FILES", "").split(),
        )

    def compose(self, env_file: Path) -> list[str]:
        command = [
            "docker",
            "compose",
            "--project-directory",
            str(TECHI),
            "-p",
            "techi",
            "--env-file",
            str(env_file),
        ]
        for extra in self.extra_env:
            command += ["--env-file", extra]
        command += ["-f", str(TECHI / "compose.yaml")]
        for overlay in self.overlays:
            command += ["-f", str(TECHI / overlay)]
        return command


def new_env(current: str, image: str | None, sets: dict[str, str]) -> str:
    lines: list[str] = []
    seen: set[str] = set()
    for line in current.splitlines():
        key = line.split("=", 1)[0]
        if image and key == "TECHI_API_IMAGE":
            line = f"TECHI_API_IMAGE={image}"
        elif key in sets:
            line = f"{key}={sets[key]}"
            seen.add(key)
        lines.append(line)
    lines += [f"{k}={v}" for k, v in sets.items() if k not in seen]
    return "\n".join(lines) + "\n"


def unexpected_changes(
    before: str,
    after: str,
    image: str | None,
    sets: dict[str, str],
    overlay_keys: Sequence[str] = (),
) -> list[str]:
    """Rendered-config lines that changed for any other reason than the requested image / keys."""
    diff = difflib.unified_diff(before.splitlines(), after.splitlines(), n=0, lineterm="")
    changed = [
        line[1:].strip() for line in diff if line.startswith("+") and not line.startswith("+++")
    ]

    exact = {k for k in overlay_keys if " " in k or ":" in k}

    def expected(line: str) -> bool:
        if image and line == f"image: {image}":
            return True
        if line in exact:
            return True
        names = [API_STACK_KEYS.get(k, k) for k in sets] + [
            k for k in overlay_keys if k not in exact
        ]
        return any(line.startswith((f"{k}:", f"{k}=")) for k in names)

    return [line for line in changed if not expected(line)]


def services_for(image: str | None, sets: dict[str, str]) -> list[str]:
    api_keys = {"TECHI_API_IMAGE", *API_STACK_KEYS}
    services = (
        {"api"} if image or any(k.startswith("MAQ_API_") or k in api_keys for k in sets) else set()
    )
    if any(k.startswith("TECHI_") and k not in api_keys for k in sets):
        raise Refused(
            "TECHI_* stack keys can affect several services: change them with a reviewed compose plan"
        )
    return sorted(services)


def compose_files(stack: Stack) -> list[Path]:
    return [TECHI / "compose.yaml", *(TECHI / overlay for overlay in stack.overlays)]


TOOLING_DIRS = ("bin", "techi_ops", "host")


def tooling_hashes(root: Path) -> dict[str, str]:
    """sha256 of the installed host tooling (``bin``, ``techi_ops``, ``host``), keyed by relative path.

    Operator backups (``*.pre-*``), compiled caches and ``__pycache__`` are not tooling and are skipped.
    """
    found: dict[str, str] = {}
    for name in TOOLING_DIRS:
        for path in sorted((root / name).glob("*")):
            if path.is_file() and ".pre-" not in path.name and path.suffix != ".pyc":
                found[f"{name}/{path.name}"] = sha256_file(path)
    return found


def release_record(
    label: str,
    deployed: dict[str, str],
    previous: dict[str, str],
    files: Sequence[Path],
    now: str,
    tooling: dict[str, str] | None = None,
) -> dict[str, object]:
    """The small, secret-free record of one applied release: what runs now, what it replaced, which compose files."""
    return {
        "version": 1,
        "label": label,
        "applied_at": now,
        "images": dict(sorted(deployed.items())),
        "previous_images": dict(sorted(previous.items())),
        "compose_files_sha256": {
            path.name: sha256_file(path) if path.is_file() else "missing" for path in files
        },
        "tooling_sha256": dict(sorted((tooling or {}).items())),
    }


def write_release_record(
    directory: Path, record: dict[str, object], name: str | None = None
) -> Path:
    """Atomic write (temporary file + rename) of ``release-<label>.json`` (or ``name``), mode 0600."""
    target = directory / (name or f"release-{record['label']}.json")
    tmp = target.with_name(target.name + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(record, indent=2, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, target)
    dir_fd = os.open(directory, os.O_RDONLY)  # make the rename itself durable
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)
    return target


def env_value(text: str, key: str) -> str | None:
    match = re.search(rf"^{re.escape(key)}=(.*)$", text, re.M)
    return match.group(1).strip().strip('"') if match else None


def apply(
    args: argparse.Namespace, runner: Runner = run, out: Callable[[str], None] = print
) -> int:
    if not LABEL.fullmatch(args.label):
        raise Refused("--label: lower-case letters, digits, '.' and '-'")
    image = args.api_image
    if image and not DIGEST.fullmatch(image):
        raise Refused("--api-image must be sha256:<64 hex> (an image already loaded on this host)")
    sets = dict(item.split("=", 1) for item in args.set)
    for key in sets:
        if not KEY.fullmatch(key) or any(word in key for word in SECRET_WORDS):
            raise Refused(
                f"--set {key}: only non-secret MAQ_API_* / TECHI_* keys (secrets stay file secrets)"
            )
    overlay = getattr(args, "add_overlay", None)
    if overlay is not None and overlay not in REVIEWED_OVERLAYS:
        raise Refused(
            f"--add-overlay {overlay}: not a reviewed overlay ({sorted(REVIEWED_OVERLAYS)})"
        )
    if not image and not sets and overlay is None:
        raise Refused("nothing to deploy: give --api-image, --set and/or --add-overlay")
    services = services_for(image, sets) if (image or sets) else ["api"]
    stack = Stack.load(STACK_ENV.read_text())
    new_stack = stack
    if overlay is not None:
        if overlay in stack.overlays:
            raise Refused(f"{overlay} is already part of the stack")
        if not (TECHI / overlay).is_file():
            raise Refused(f"{TECHI / overlay} is not installed")
        if overlay == DASHBOARD_OVERLAY:  # the mount hides the image's dashboard: it must hold a verified release
            problem = dashboard_seed_problem()
            if problem:
                raise Refused(f"{overlay}: {problem} (seed it first: deploy/runbooks/dashboard-deploy.md)")
        new_stack = Stack([*stack.overlays, overlay], stack.extra_env)
    target = Path("/etc/techi") / args.label / "techi.env"
    current = ENV.read_text()
    rendered_env = new_env(current, image, sets)
    plan = [f"preflight: image {image} loaded" if image else "preflight: configuration only (no image change)",
            "backup: systemctl start techi-backup.service; techi-backupctl verify <newest manifest>",
            f"env: write {target} (image/keys changed only); rendered Compose diff must show nothing else"]  # fmt: skip
    if overlay is not None:
        plan.append(f"overlay: add {overlay} (rendered diff limited to {', '.join(REVIEWED_OVERLAYS[overlay])}); "
                    f"{STACK_ENV} updated after success (previous kept as compose-stack.env.pre-{args.label})")  # fmt: skip
    if args.migrate:
        plan += [
            "migrate: compose run --rm --no-deps migrate (owner role)",
            "grants: techi-dbroles apply + verify",
        ]
    plan += [f"recreate: {' '.join(services)} (--no-deps --no-build --pull never --wait); postgres, proxy, mt5 untouched",
             "check: techi-dbroles check-api", f"persist: {ENV} (previous kept as techi.env.pre-{args.label})",
             f"record: {OPS_STATE / ('release-' + args.label + '.json')} (images, previous images, compose sha256)",
             f"rollback: techi-deploy apply --label {args.label}-rollback --api-image <previous digest>"
             + (" after `maq-api db downgrade` with the new image" if args.migrate else "")]  # fmt: skip
    if image and DASHBOARD_OVERLAY in new_stack.overlays:
        plan.append("NOTE dashboard: this stack serves /srv/techi/dashboard, not the image's own dashboard; "
                    "install the bundle of the same commit with techi-deploy dashboard; after an API rollback roll the "
                    "dashboard back too (techi-deploy dashboard --rollback)")  # fmt: skip
    for step in plan:
        out(("EXECUTE " if args.execute else "DRY RUN ") + step)
    if not args.execute:
        return 0

    def must(command: Sequence[str], what: str) -> Result:
        result = runner(command)
        if result.returncode != 0:
            raise Refused(f"{what} failed: {result.stderr.strip()[-400:]}")
        return result

    if image:
        must(["docker", "image", "inspect", image, "--format", "{{.Id}}"], "image preflight")
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    must(["systemctl", "start", "techi-backup.service"], "backup")
    manifest = must(["find", "/var/backups/techi", "-maxdepth", "2", "-name", "*manifest.json", "-newermt", started],
                    "backup lookup").stdout.split()  # fmt: skip
    if not manifest:
        raise Refused("no backup manifest newer than the deployment start")
    newest = max(manifest, key=lambda path: Path(path).name)  # recovery may have sealed an older set too
    must(
        [str(TECHI / "deploy/bin/techi-backupctl"), "verify", "--manifest", newest],
        "backup verify",
    )
    out(f"backup verified: {Path(newest).name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(rendered_env)
    target.chmod(ENV.stat().st_mode & 0o777)
    before = must([*stack.compose(ENV), "config"], "render current").stdout
    after = must([*new_stack.compose(target), "config"], "render new").stdout
    surprises = unexpected_changes(
        before, after, image, sets, REVIEWED_OVERLAYS.get(overlay or "", ())
    )
    if surprises:
        raise Refused(f"the rendered configuration changes more than requested: {surprises[:3]}")
    if args.migrate:
        out(
            must(
                [*new_stack.compose(target), "run", "--rm", "--no-deps", "migrate"], "migrate"
            ).stdout.strip()[-200:]
        )
        password = APP_PASSWORD_FILE
        must(
            [
                str(TECHI / "deploy/bin/techi-dbroles"),
                "apply",
                "--password-file",
                password,
                "--execute",
            ],
            "grants",
        )
        must(
            [str(TECHI / "deploy/bin/techi-dbroles"), "verify", "--password-file", password],
            "grant verify",
        )
        out("migration applied; grants verified")
    must([*new_stack.compose(target), "up", "-d", "--no-deps", "--no-build", "--pull", "never", "--wait",
          "--wait-timeout", "180", *services], "recreate")  # fmt: skip
    out(must([str(TECHI / "deploy/bin/techi-dbroles"), "check-api"], "check-api").stdout.strip())
    backup_env = ENV.with_name(f"techi.env.pre-{args.label}")
    must(["cp", "-p", str(ENV), str(backup_env)], "keep previous env")
    must(["cp", "-p", str(target), str(ENV)], "persist env")
    if overlay is not None:
        must(
            [
                "cp",
                "-p",
                str(STACK_ENV),
                str(STACK_ENV.with_name(f"compose-stack.env.pre-{args.label}")),
            ],
            "keep stack env",
        )
        STACK_ENV.write_text(re.sub(r'^TECHI_COMPOSE_OVERLAYS="[^"]*"$',
                                    f'TECHI_COMPOSE_OVERLAYS="{" ".join(new_stack.overlays)}"',
                                    STACK_ENV.read_text(), count=1, flags=re.M))  # fmt: skip
        out(f"overlay {overlay} added to {STACK_ENV}")
    out(f"deployed {' '.join(services)}; previous env kept as {backup_env.name}")
    previous_api = env_value(current, "TECHI_API_IMAGE")
    api_now = image or previous_api
    record = release_record(
        args.label,
        {"api": api_now} if api_now else {},
        {"api": previous_api} if previous_api else {},
        compose_files(new_stack),
        time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        tooling_hashes(TECHI / "deploy"),
    )
    try:
        out(f"release record: {write_release_record(OPS_STATE, record)}")
        write_release_record(OPS_STATE, record, "release.json")  # the current release identity
    except OSError as error:  # the deployment itself succeeded; do not report it as failed
        out(f"WARNING: release record not written: {error}")
    return 0


def observe(
    args: argparse.Namespace, runner: Runner = run, out: Callable[[str], None] = print
) -> int:
    """Five samples over ``--minutes``. A sample is bad when a container is missing, its health status is not exactly
    ``healthy``, or its restart count rose above the count of the FIRST sample (R-3: a cumulative restart count from
    before the observation is a baseline, printed once, never a failure by itself)."""
    containers = ["techi-api-1", "techi-mt5-1", "techi-proxy-1", "techi-postgres-1"]
    if runner(["docker", "inspect", EA_TERMINAL, "--format", "{{.Id}}"]).returncode == 0:
        containers.append(EA_TERMINAL)  # the second terminal, on hosts that have it

    def short(name: str) -> str:
        return name.removeprefix("techi-").removesuffix("-1")

    samples, bad = 5, 0
    baseline: dict[str, int | None] = {}
    for i in range(samples):
        states = []
        for name in containers:
            result = runner(
                [
                    "docker",
                    "inspect",
                    name,
                    "--format",
                    "{{.State.Health.Status}}:{{.RestartCount}}",
                ]
            )
            text = result.stdout.strip()
            states.append(f"{short(name)}={text or 'missing'}")
            status, _, count = text.rpartition(":")
            restarts = int(count) if count.isdigit() else None
            if i == 0:
                baseline[name] = restarts
            first = baseline.get(name)
            bad += status != "healthy" or restarts is None or first is None or restarts > first
        if i == 0:
            out(
                "restart baseline: "
                + " ".join(f"{short(n)}={baseline[n]}" for n in containers)
            )
        out(f"{time.strftime('%H:%M:%S')} {' '.join(states)}")
        if i < samples - 1:
            time.sleep(args.minutes * 60 / (samples - 1))
    out("observation: " + ("clean" if not bad else f"{bad} unhealthy sample(s)"))
    return 0 if not bad else 1


def verify_worker(
    args: argparse.Namespace, runner: Runner = run, out: Callable[[str], None] = print
) -> int:
    """P0-01: the running worker must run the code of its image (read-only; exit 1 on any failure)."""
    container = args.container
    problems: list[str] = []
    inspected = runner(["docker", "inspect", container, "--format", "{{json .Mounts}}"])
    if inspected.returncode != 0:
        out(f"FAIL {container}: cannot inspect the container")
        return 1
    try:
        mounts = json.loads(inspected.stdout)
    except ValueError:
        out(f"FAIL {container}: unreadable mount list")
        return 1
    if mounts is None:
        mounts = []
    if not isinstance(mounts, list) or not all(isinstance(m, dict) for m in mounts):
        out(f"FAIL {container}: unreadable mount list")
        return 1
    for mount in mounts:
        destination = str(mount.get("Destination", "")).rstrip("/")
        if destination == WORKER_CODE_DIR or destination.startswith(WORKER_CODE_DIR + "/"):
            problems.append(
                f"a {mount.get('Type', 'unknown')} mount shadows {destination} (host code)"
            )
    image = runner(["docker", "inspect", container, "--format", "{{.Image}}"]).stdout.strip()
    label = (
        runner(
            [
                "docker",
                "image",
                "inspect",
                image,
                "--format",
                f'{{{{index .Config.Labels "{WORKER_CODE_LABEL}"}}}}',
            ]
        ).stdout.strip()
        if image
        else ""
    )
    if not SHA256_HEX.fullmatch(label):
        problems.append(f"image {image[:19] or '?'} has no valid {WORKER_CODE_LABEL} label")
    hashed = runner(["docker", "exec", container, "sha256sum", WORKER_CODE_FILE])
    running = hashed.stdout.split()[0] if hashed.returncode == 0 and hashed.stdout.split() else ""
    if not SHA256_HEX.fullmatch(running):
        problems.append(f"cannot hash {WORKER_CODE_FILE} in the running container")
    elif label and running != label:
        problems.append(
            f"{WORKER_CODE_FILE} sha256 {running[:12]} differs from the image label {label[:12]}"
        )
    if problems:
        for problem in problems:
            out(f"FAIL {container}: {problem}")
        return 1
    out(
        f"OK {container}: no mount at {WORKER_CODE_DIR}; code sha256 {running[:12]} matches the image label"
    )
    return 0


# ---------------------------------------------------------------------- dashboard (change class A, no container)
def dashboard_state() -> Path:
    """Records and stored manifests: in the ops state directory, never inside the directory the API mounts."""
    return OPS_STATE / "dashboard"


def _sha256_hex(value: object, what: str) -> str:
    if not isinstance(value, str) or not SHA256_HEX.fullmatch(value):
        raise Refused(f"{what} must be 64 lower-case hex characters")
    return value


def _relative(name: str) -> str:
    """A file name inside a dashboard release: relative, forward slashes, no '.', '..' or empty part."""
    path = PurePosixPath(name)
    if (
        not name
        or "\\" in name
        or "\x00" in name
        or path.is_absolute()
        or any(part in ("", ".", "..") for part in name.split("/"))
    ):
        raise Refused(f"unsafe file name in the dashboard bundle: {name[:80]!r}")
    return name


def load_dashboard_manifest(path: Path) -> dict[str, Any]:
    """The bundle manifest written by release.py: format, clean commit, archive and every file with its sha256."""
    try:
        manifest = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise Refused(f"dashboard manifest {path.name} unreadable: {type(error).__name__}") from None
    if not isinstance(manifest, dict) or manifest.get("format") != DASHBOARD_FORMAT:
        raise Refused(f"{path.name} is not a {DASHBOARD_FORMAT} manifest")
    if not re.fullmatch(r"[0-9a-f]{40}", str(manifest.get("commit"))):
        raise Refused(f"{path.name}: commit is missing or malformed")
    if manifest.get("dirty") is not False:
        raise Refused(f"{path.name} describes a build from uncommitted changes (not a release)")
    _sha256_hex(manifest.get("archive_sha256"), "manifest archive_sha256")
    files = manifest.get("files")
    if not isinstance(files, dict) or not files or len(files) > DASHBOARD_MAX_FILES:
        raise Refused(f"{path.name}: files must list 1..{DASHBOARD_MAX_FILES} files")
    for name, digest in files.items():
        _relative(name)
        _sha256_hex(digest, f"manifest sha256 of {name}")
    if "index.html" not in files:
        raise Refused(f"{path.name}: the bundle has no index.html")
    return manifest


def _bundle_files(bundle: Path, files: dict[str, str], dest: Path | None) -> None:
    """Stream the bundle: every member must be a regular ``dist/<name>`` file of the manifest with its sha256, and
    every manifest file must be present exactly once. With ``dest`` the files are written there (0644)."""
    seen: set[str] = set()
    total = 0
    try:
        with tarfile.open(bundle, "r:") as tar:
            for member in tar:
                if not member.name.startswith("dist/") or not member.isfile():
                    raise Refused(f"bundle member {member.name[:80]!r} is not a regular dist/ file")
                name = _relative(member.name[len("dist/") :])
                if name not in files or name in seen:
                    raise Refused(f"bundle member {name[:80]!r} is not listed once in the manifest")
                total += member.size
                if total > DASHBOARD_MAX_BYTES:
                    raise Refused("the dashboard bundle is larger than the limit")
                source = tar.extractfile(member)
                if source is None:
                    raise Refused(f"bundle member {name[:80]!r} is unreadable")
                digest = hashlib.sha256()
                with contextlib.ExitStack() as stack:
                    sink = None
                    if dest is not None:
                        target = dest / name
                        target.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
                        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
                        sink = stack.enter_context(os.fdopen(fd, "wb"))
                    while chunk := source.read(1024 * 1024):
                        digest.update(chunk)
                        if sink is not None:
                            sink.write(chunk)
                    if sink is not None:
                        sink.flush()
                        os.fsync(sink.fileno())
                if digest.hexdigest() != files[name]:
                    raise Refused(f"sha256 of {name} does not match the manifest")
                seen.add(name)
    except (tarfile.TarError, OSError, EOFError) as error:
        raise Refused(f"the dashboard bundle cannot be read: {type(error).__name__}") from None
    missing = sorted(set(files) - seen)
    if missing:
        raise Refused(f"the bundle lacks {len(missing)} manifest file(s), e.g. {missing[0][:80]}")


def _tree_files(directory: Path) -> Iterator[tuple[str, Path]]:
    for path in sorted(directory.rglob("*")):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise Refused(f"{path.relative_to(directory)} in {directory.name} is not a plain file")
        if path.is_file():
            yield path.relative_to(directory).as_posix(), path


def release_problems(directory: Path, expected: dict[str, str]) -> list[str]:
    """A staged release directory holds exactly the expected files with their sha256 (nothing more, nothing less)."""
    if directory.is_symlink() or not directory.is_dir():
        return [f"{directory.name} is not a release directory"]
    try:
        found = {name: sha256_file(path) for name, path in _tree_files(directory)}
    except Refused as error:
        return [str(error)]
    problems = [f"{name}: sha256 differs" for name in sorted(set(found) & set(expected))
                if found[name] != expected[name]]  # fmt: skip
    problems += [f"{name}: missing" for name in sorted(set(expected) - set(found))]
    problems += [f"{name}: not part of the release" for name in sorted(set(found) - set(expected))]
    return problems


def current_dashboard() -> str | None:
    """The release ``dist`` points at, or None before the first install; anything unexpected refuses."""
    link = DASHBOARD_ROOT / DASHBOARD_LINK
    if not link.is_symlink():
        if link.exists():
            raise Refused(f"{link} exists and is not a release symlink")
        return None
    target = os.readlink(link)
    match = re.fullmatch(r"releases/([0-9a-f]{12})", target)
    if not match or not (DASHBOARD_ROOT / target).is_dir():
        raise Refused(f"{link} points at {target!r}, not at an installed release")
    return match.group(1)


def dashboard_seed_problem() -> str | None:
    """Why the dashboard overlay must not be added yet (it would hide the image's dashboard), or None."""
    try:
        release = current_dashboard()
    except Refused as error:
        return str(error)
    if release is None:
        return f"{DASHBOARD_ROOT / DASHBOARD_LINK} does not exist yet"
    directory = DASHBOARD_ROOT / "releases" / release
    try:
        _current_record(release)
        problems = release_problems(directory, _stored_release(release))
    except Refused as error:
        return str(error)
    problems += [f"{path} is not readable by the API's user"
                 for path in (DASHBOARD_ROOT, directory.parent, directory, *directory.rglob("*"))
                 if path.stat().st_mode & (0o005 if path.is_dir() else 0o004) != (0o005 if path.is_dir() else 0o004)]  # fmt: skip
    return "; ".join(problems[:3]) or None


def _readable_directory(path: Path) -> None:
    """0755 whatever the umask is: the API's user (10001) reads the releases through the read-only mount."""
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o755)


def _read_json(path: Path, what: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        raise Refused(f"{what} ({path}) is missing or unreadable") from None
    if not isinstance(value, dict):
        raise Refused(f"{what} ({path}) is not a JSON object")
    return value


def _stored_release(release: str) -> dict[str, str]:
    """Every file a recorded release directory must hold: its manifest files plus the N-1 assets carried into it."""
    stored = _read_json(dashboard_state() / "manifests" / f"{release}.json", f"stored manifest of {release}")
    files, carried = stored.get("files"), stored.get("carried", {})
    if not isinstance(files, dict) or not isinstance(carried, dict):
        raise Refused(f"stored manifest of {release} is malformed")
    return {**{str(k): str(v) for k, v in carried.items()}, **{str(k): str(v) for k, v in files.items()}}


def _switch(release: str) -> None:
    """ONE rename(2) of a new relative symlink over ``dist``: requests see the whole old or the whole new release."""
    link = DASHBOARD_ROOT / DASHBOARD_LINK
    tmp = DASHBOARD_ROOT / f".{DASHBOARD_LINK}.tmp-{os.getpid()}"
    tmp.unlink(missing_ok=True)
    os.symlink(f"releases/{release}", tmp)
    os.replace(tmp, link)
    dir_fd = os.open(DASHBOARD_ROOT, os.O_RDONLY)  # make the rename itself durable
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)
    if os.readlink(link) != f"releases/{release}" or not (link / "index.html").is_file():
        raise Refused(f"{link} does not serve release {release} after the switch")


def _switch_and_record(release: str, current: str | None, record: dict[str, object]) -> Path:
    """Switch, then record. When the record cannot be written the switch is undone: ``dist`` and its record agree.

    The record is first stored as ``intent.json``: when the run is cut between the switch and its record (a signal, a
    power loss), ``_current_record`` still knows what ``dist`` serves and which release came before it."""
    intent = dashboard_state() / "intent.json"
    dashboard_state().mkdir(parents=True, exist_ok=True, mode=0o755)
    write_release_record(dashboard_state(), record, intent.name)
    try:
        _switch(release)
        path = _write_records(record)
        intent.unlink(missing_ok=True)
        return path
    except (OSError, Refused) as error:
        if current is None:
            (DASHBOARD_ROOT / DASHBOARD_LINK).unlink(missing_ok=True)
        else:
            _switch(current)
        intent.unlink(missing_ok=True)
        raise Refused(f"the switch to {release} failed and was undone: {error}") from None


@contextlib.contextmanager
def _dashboard_lock() -> Iterator[None]:
    import fcntl  # POSIX host tool

    state = dashboard_state()
    state.mkdir(parents=True, exist_ok=True, mode=0o755)
    with open(state / ".lock", "w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Refused("another techi-deploy dashboard run holds the lock") from None
        yield


def _dashboard_record(action: str, release: str, previous: str | None, manifest: dict[str, Any],
                      carried: int, now: str) -> dict[str, object]:  # fmt: skip
    return {
        "version": 1,
        "kind": "dashboard",
        "action": action,
        "at": now,
        "release": release,
        "previous": previous,
        "bundle_sha256": manifest.get("archive_sha256"),
        "commit": manifest.get("commit"),
        "files": len(manifest.get("files", {})),
        "carried_assets": carried,
        "containers_touched": [],
    }


def _write_records(record: dict[str, object]) -> Path:
    state = dashboard_state()
    (state / "records").mkdir(parents=True, exist_ok=True, mode=0o755)
    stamp = str(record["at"]).replace(":", "").replace("-", "")
    target = write_release_record(state / "records", record, f"{stamp}-{record['action']}-{record['release']}.json")
    try:
        write_release_record(state, record, "current.json")
    except OSError:
        target.unlink(missing_ok=True)  # the history never names a deployment that did not take effect
        raise
    return target


def _current_record(current: str | None) -> dict[str, Any] | None:
    """The record must describe what ``dist`` serves (state drift refuses: never guess the previous release)."""
    path, intent = dashboard_state() / "current.json", dashboard_state() / "intent.json"
    if current is not None and intent.exists():  # an earlier run was cut after the switch: its intent is the record
        interrupted = _read_json(intent, "the interrupted dashboard deployment")
        if interrupted.get("release") == current:
            return interrupted
    if current is None:
        if path.exists():
            raise Refused(f"{path} exists but {DASHBOARD_ROOT / DASHBOARD_LINK} does not: state drift")
        return None
    record = _read_json(path, "the current dashboard record")
    if record.get("release") != current:
        raise Refused(f"the dashboard record names {record.get('release')!r} but dist serves {current}: state drift")
    return record


def dashboard(args: argparse.Namespace, out: Callable[[str], None] = print) -> int:
    """Install (or roll back) a dashboard release. Never runs a command: no docker, no systemctl, no container."""
    try:
        if not args.execute:
            return _dashboard(args, out)
        with _dashboard_lock():  # the whole run: what was verified is what is switched
            return _dashboard(args, out)
    except OSError as error:
        raise Refused(f"dashboard: {type(error).__name__}: {error}") from None


def _dashboard(args: argparse.Namespace, out: Callable[[str], None]) -> int:
    mode = "EXECUTE " if args.execute else "DRY RUN "
    current = current_dashboard()
    record = _current_record(current)
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if args.rollback:
        if args.bundle or args.sha256:
            raise Refused("--rollback takes no --bundle / --sha256")
        if record is None or not record.get("previous"):
            raise Refused("no previous dashboard release recorded: nothing to roll back to")
        previous = str(record["previous"])
        if not DASHBOARD_ID.fullmatch(previous):
            raise Refused("the recorded previous release is malformed")
        problems = release_problems(DASHBOARD_ROOT / "releases" / previous, _stored_release(previous))
        if problems:
            raise Refused(f"release {previous} does not match its stored manifest: {'; '.join(problems[:3])}")
        stored = _read_json(dashboard_state() / "manifests" / f"{previous}.json", "stored manifest")
        for step in (f"verify: releases/{previous} matches its stored manifest ({len(stored.get('files', {}))} files)",
                     f"switch: {DASHBOARD_LINK} -> releases/{previous} (one atomic rename; was {current})",
                     "record: dashboard/current.json + records/ (action rollback)",
                     "untouched: every container, PostgreSQL, MT5 terminals, the research worker (no docker command)"):  # fmt: skip
            out(mode + step)
        if not args.execute:
            return 0
        path = _switch_and_record(
            previous, current, _dashboard_record("rollback", previous, current, stored, 0, now)
        )
        out(f"dashboard rolled back to {previous} (record {path.name}); a tab opened on {current} must be reloaded")
        return 0

    if not args.bundle or not args.sha256:
        raise Refused("give --bundle <tar> and --sha256 <64 hex>, or --rollback")
    expected = _sha256_hex(args.sha256.lower(), "--sha256")
    bundle = Path(args.bundle)
    if not bundle.is_file() or bundle.suffix != ".tar":
        raise Refused(f"{bundle} is not a .tar bundle file")
    actual = sha256_file(bundle)
    if actual != expected:
        raise Refused(f"sha256 of {bundle.name} is {actual[:12]}…, not the given {expected[:12]}…")
    manifest_path = Path(args.manifest) if args.manifest else bundle.with_suffix(".manifest.json")
    manifest = load_dashboard_manifest(manifest_path)
    if manifest.get("archive") != bundle.name or manifest["archive_sha256"] != actual:
        raise Refused(f"{manifest_path.name} describes another bundle")
    files: dict[str, str] = manifest["files"]
    _bundle_files(bundle, files, None)  # every member verified before anything is written
    release = actual[:12]
    if release == current:
        out(f"dashboard release {release} is already current; nothing to do")
        return 0
    final = DASHBOARD_ROOT / "releases" / release
    carry: dict[str, str] = {}
    if final.exists():  # deployed before (e.g. forward again after a rollback): re-verified as it was staged
        staged = _stored_release(release)
        problems = release_problems(final, staged)
        if problems:
            raise Refused(f"releases/{release} exists but does not match: {'; '.join(problems[:3])}")
        carry = {name: digest for name, digest in staged.items() if name not in files}
    elif current is not None:
        own = _read_json(dashboard_state() / "manifests" / f"{current}.json", f"stored manifest of {current}")
        carry = {name: digest for name, digest in dict(own.get("files", {})).items()
                 if name.startswith("assets/") and name not in files}  # fmt: skip
    for step in (f"verify: {bundle.name} sha256 {actual[:12]}… = --sha256 = manifest; {len(files)} files, commit "
                 f"{manifest['commit'][:12]}",
                 f"stage: releases/{release}" + (" (exists: re-verified, reused)" if final.exists() else ""),
                 f"carry: {len(carry)} asset file(s) of the release before it (N-1, open tabs keep loading)"
                 if carry or current else "carry: none (first release)",
                 f"switch: {DASHBOARD_LINK} -> releases/{release} (one atomic rename)",
                 "record: dashboard/current.json + records/ (action deploy)",
                 f"rollback: techi-deploy dashboard --rollback (back to {current})" if current
                 else "rollback: none before a second release",
                 "untouched: every container, PostgreSQL, MT5 terminals, the research worker (no docker command)"):  # fmt: skip
        out(mode + step)
    if not args.execute:
        return 0
    _readable_directory(DASHBOARD_ROOT)
    _readable_directory(DASHBOARD_ROOT / "releases")
    manifests = dashboard_state() / "manifests"
    manifests.mkdir(parents=True, exist_ok=True, mode=0o755)
    if not final.exists():
        staging = DASHBOARD_ROOT / "releases" / f".staging-{release}-{os.getpid()}"
        if staging.exists():
            shutil.rmtree(staging)
        _readable_directory(staging)
        try:
            _bundle_files(bundle, files, staging)
            source = DASHBOARD_ROOT / "releases" / str(current)
            for name, digest in carry.items():
                target = staging / name
                if sha256_file(source / name) != digest:
                    raise Refused(f"carried asset {name} of {current} does not match its manifest")
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
                shutil.copyfile(source / name, target)
                target.chmod(0o644)
            for path in staging.rglob("*"):
                path.chmod(0o755 if path.is_dir() else 0o644)
            problems = release_problems(staging, {**carry, **files})
            if problems:
                raise Refused(f"the staged release does not verify: {'; '.join(problems[:3])}")
            # the stored manifest first: a release directory never exists without the record that verifies it
            stored = {key: manifest[key] for key in ("format", "commit", "archive", "archive_sha256", "files")}
            write_release_record(manifests, {**stored, "carried": carry}, f"{release}.json")
            os.rename(staging, final)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
    path = _switch_and_record(
        release, current, _dashboard_record("deploy", release, current, manifest, len(carry), now)
    )
    out(f"dashboard release {release} is live (record {path.name}); no container was recreated")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="techi-deploy", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    a = sub.add_parser("apply")
    a.add_argument("--label", required=True)
    a.add_argument("--api-image")
    a.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    a.add_argument("--migrate", action="store_true")
    a.add_argument("--add-overlay", help="a reviewed compose overlay (REVIEWED_OVERLAYS)")
    a.add_argument("--execute", action="store_true")
    o = sub.add_parser("observe")
    o.add_argument("--minutes", type=float, default=5.0)
    w = sub.add_parser("verify-worker")
    w.add_argument("--container", default=WORKER_CONTAINER)
    d = sub.add_parser("dashboard", help="install or roll back a dashboard bundle (no container is touched)")
    d.add_argument("--bundle", help="techi-dashboard-<commit12>.tar from release.py build --image dashboard")
    d.add_argument("--sha256", help="the bundle's sha256, as recorded when it was built")
    d.add_argument("--manifest", help="default: <bundle stem>.manifest.json next to the bundle")
    d.add_argument("--rollback", action="store_true", help="switch back to the previous release")
    d.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "verify-worker":
            return verify_worker(args)
        if args.command == "dashboard":
            return dashboard(args)
        return apply(args) if args.command == "apply" else observe(args)
    except Refused as error:
        print(f"techi-deploy: refused: {error}", file=sys.stderr)
        return 2
