"""``techi-deploy``: recreate only the affected services of the running stack (dry run unless ``--execute``).

    techi-deploy apply --label a7-rc8 --api-image sha256:<digest> [--migrate] [--execute]
    techi-deploy apply --label cfg-1 --set MAQ_API_PASSKEYS=0 [--execute]        # configuration only, no image
    techi-deploy apply --label a4-store --add-overlay compose.onprem.research.yaml [--execute]   # reviewed overlay
    techi-deploy observe [--minutes 5]
    techi-deploy verify-worker [--container techi-research-research-worker-1]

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
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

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
}  # fmt: skip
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
    must(
        [str(TECHI / "deploy/bin/techi-backupctl"), "verify", "--manifest", manifest[0]],
        "backup verify",
    )
    out(f"backup verified: {Path(manifest[0]).name}")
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
    args = parser.parse_args(argv)
    try:
        if args.command == "verify-worker":
            return verify_worker(args)
        return apply(args) if args.command == "apply" else observe(args)
    except Refused as error:
        print(f"techi-deploy: refused: {error}", file=sys.stderr)
        return 2
