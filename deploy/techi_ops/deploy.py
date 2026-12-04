"""``techi-deploy``: recreate only the affected services of the running stack (dry run unless ``--execute``).

    techi-deploy apply --label a7-rc8 --api-image sha256:<digest> [--migrate] [--execute]
    techi-deploy apply --label cfg-1 --set MAQ_API_PASSKEYS=0 [--execute]        # configuration only, no image
    techi-deploy apply --label a4-store --add-overlay compose.onprem.research.yaml [--execute]   # reviewed overlay
    techi-deploy observe [--minutes 5]

Host tool, standard library only. Steps (each refuses on failure; nothing after a refusal runs):

1. preflight: the image is already loaded and named by digest (no pull, no build here);
2. a fresh backup, verified with ``techi-backupctl verify`` (exit 0 required);
3. a new env file ``/etc/techi/<label>/techi.env`` = the running ``/opt/techi/techi.env`` with the image digest
   and/or the ``--set`` keys changed; the rendered Compose diff may contain nothing else;
4. only with ``--migrate`` (a migration in the release): the migrate job as the owner role, then
   ``techi-dbroles apply`` + ``verify``;
5. ``up -d --no-deps --no-build --pull never --wait`` of the affected services only (api for an API image or an
   ``MAQ_API_*`` key): PostgreSQL, the edge proxy and the MT5 gateway are never recreated by an API release;
6. ``techi-dbroles check-api``; the previous env file is kept as ``techi.env.pre-<label>`` (rollback).
"""

from __future__ import annotations

import argparse
import difflib
import re
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from deploy.techi_ops.common import Result

TECHI = Path("/opt/techi")
ENV = TECHI / "techi.env"
STACK_ENV = Path("/etc/techi/compose-stack.env")
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
LABEL = re.compile(r"^[a-z0-9][a-z0-9.-]{1,40}$")
KEY = re.compile(r"^(MAQ_API_[A-Z0-9_]+|TECHI_[A-Z0-9_]+)$")
# Stack keys that only feed the API container (compose.onprem.yaml), with the variable the API sees.
API_STACK_KEYS = {
    "TECHI_AI_PROMPT_CACHE": "MAQ_API_AI_PROMPT_CACHE",
    "TECHI_AI_COMPACT_CONTEXT": "MAQ_API_AI_COMPACT_CONTEXT",
    "TECHI_AI_COMPACT_PROVIDERS": "MAQ_API_AI_COMPACT_PROVIDERS",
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
        names = [API_STACK_KEYS.get(k, k) for k in sets] + [k for k in overlay_keys if k not in exact]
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
    return 0


def observe(
    args: argparse.Namespace, runner: Runner = run, out: Callable[[str], None] = print
) -> int:
    containers = ["techi-api-1", "techi-mt5-1", "techi-proxy-1", "techi-postgres-1"]
    samples, bad = 5, 0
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
            states.append(f"{name.split('-')[1]}={result.stdout.strip() or 'missing'}")
            bad += "healthy:0" not in result.stdout
        out(f"{time.strftime('%H:%M:%S')} {' '.join(states)}")
        if i < samples - 1:
            time.sleep(args.minutes * 60 / (samples - 1))
    out("observation: " + ("clean" if not bad else f"{bad} unhealthy sample(s)"))
    return 0 if not bad else 1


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
    args = parser.parse_args(argv)
    try:
        return apply(args) if args.command == "apply" else observe(args)
    except Refused as error:
        print(f"techi-deploy: refused: {error}", file=sys.stderr)
        return 2
