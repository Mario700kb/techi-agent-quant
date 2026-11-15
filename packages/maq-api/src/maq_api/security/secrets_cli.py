"""``maq-api secrets …``: host-only KEK lifecycle commands (ADR-0015 §10; T-KEK-02/04).

These run only from a shell on the host (never at start-up, never from a web route). Passphrases
are prompted (``getpass``), never passed as arguments or environment variables. Key values are
never printed.

    secrets init [--out PATH] [--rotation]   write a new 32-byte KEK file (0400); never overwrites
    secrets status                           KEK availability, versions, key ids; row check (M5)
    secrets export-recovery --out FILE       passphrase-wrapped copy of the current KEK
    secrets import-recovery --in FILE --out PATH   restore a KEK file from a recovery file
    secrets rotate-kek --new PATH            re-encrypt every credential row (M5, needs 0004)
    secrets retire-kek VERSION               confirm no row uses VERSION; then remove its file
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path

from maq_api.security import recovery
from maq_api.security.kek import (
    KekUnavailable,
    kek_status,
    load_keyring,
    parse_version,
    write_key_bytes,
    write_new_key,
)
from maq_api.settings import ApiSettings

Prompt = Callable[[str], str]


def add_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    secrets = sub.add_parser("secrets", help="credential-store master key (host only)")
    actions = secrets.add_subparsers(dest="action", required=True)
    init = actions.add_parser("init", help="create a new KEK file (never overwrites)")
    init.add_argument("--out", type=Path, help="default: MAQ_API_KEK_FILE")
    init.add_argument("--rotation", action="store_true",
                      help="create the next version while the current KEK exists")  # fmt: skip
    actions.add_parser("status", help="is the store available; do all rows decrypt")
    export = actions.add_parser("export-recovery", help="passphrase-wrapped KEK backup")
    export.add_argument("--out", type=Path, required=True)
    restore = actions.add_parser("import-recovery", help="restore a KEK file from a backup")
    restore.add_argument("--in", dest="source", type=Path, required=True)
    restore.add_argument("--out", type=Path, required=True)
    rotate = actions.add_parser("rotate-kek", help="re-encrypt every credential with a new KEK")
    rotate.add_argument("--new", type=Path, required=True)
    retire = actions.add_parser("retire-kek", help="check that no row still uses a KEK version")
    retire.add_argument("version", type=int)
    retire.add_argument("--delete", action="store_true", help="delete the file after the check")


def run(args: argparse.Namespace, settings: ApiSettings, *, prompt: Prompt = getpass.getpass,
        out: Callable[[str], None] = print) -> int:  # fmt: skip
    try:
        if args.action == "init":
            return _init(args, settings, out)
        if args.action == "status":
            return _status(settings, out)
        if args.action == "export-recovery":
            return _export(args, settings, prompt, out)
        if args.action == "import-recovery":
            return _import(args, prompt, out)
        if args.action in ("rotate-kek", "retire-kek"):
            from maq_api.security import rotation

            if args.action == "rotate-kek":
                return rotation.rotate_command(settings, args.new, out)
            return rotation.retire_command(settings, args.version, out, delete=args.delete)
    except (KekUnavailable, recovery.RecoveryError) as error:
        print(f"maq-api secrets {args.action}: refused: {error}", file=sys.stderr)
        return 2
    return 2


def _init(args: argparse.Namespace, settings: ApiSettings, out: Callable[[str], None]) -> int:
    target: Path | None = args.out or settings.kek_file
    if target is None:
        raise KekUnavailable("not_configured: pass --out or set MAQ_API_KEK_FILE")
    _, new_version = parse_version(target)
    current = kek_status(settings) if settings.kek_file else None
    if current is not None and current.available:
        if not args.rotation:
            raise KekUnavailable(
                "exists: a KEK is already configured; use --rotation to create the next version"
            )
        if new_version <= (current.current_version or 0):
            raise KekUnavailable(f"the new version must be > v{current.current_version}")
    write_new_key(target)
    _audit(settings, "kek_created", {"version": new_version, "rotation": bool(args.rotation)})
    out(f"wrote a new KEK (v{new_version}) to {target} with mode 0400.")
    out("Back it up now: `maq-api secrets export-recovery --out <offline file>`.")
    return 0


def _status(settings: ApiSettings, out: Callable[[str], None]) -> int:
    status = kek_status(settings)
    report: dict[str, object] = {
        "available": status.available, "reason": status.reason,
        "current_version": status.current_version, "versions": list(status.versions),
        "key_ids": {f"v{k}": v for k, v in status.key_ids.items()},
        "warnings": list(status.warnings),
    }  # fmt: skip
    if status.available:
        from maq_api.security import rotation

        report["credentials"] = rotation.verify_rows(settings)
    out(json.dumps(report, indent=2))
    rows = report.get("credentials")
    rows_ok = not isinstance(rows, dict) or not rows.get("failed")
    return 0 if status.available and rows_ok else 1


def _export(args: argparse.Namespace, settings: ApiSettings, prompt: Prompt,
            out: Callable[[str], None]) -> int:  # fmt: skip
    target: Path = args.out
    if target.exists():
        raise recovery.RecoveryError(f"{target} exists; recovery files are never overwritten")
    passphrase = prompt("Recovery passphrase (>= 16 characters): ")
    if prompt("Repeat the passphrase: ") != passphrase:
        raise recovery.RecoveryError("the passphrases differ")
    recovery.check_passphrase(passphrase)
    ring = load_keyring(settings.kek_file)
    try:
        version = ring.current_version
        document = recovery.wrap(ring.current, version, ring.key_id(version), passphrase)
    finally:
        ring.close()
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(recovery.dumps(document))
    _audit(settings, "kek_recovery_exported", {"version": version})
    out(f"wrote the recovery file for KEK v{version} to {target}. Store it OFFLINE, separately "
        "from database backups; without it and the KEK, credentials are unrecoverable.")  # fmt: skip
    return 0


def _import(args: argparse.Namespace, prompt: Prompt, out: Callable[[str], None]) -> int:
    document = recovery.loads(Path(args.source).read_text(encoding="utf-8"))
    recovered = recovery.unwrap(document, prompt("Recovery passphrase: "))
    try:
        _, version = parse_version(args.out)
        if version != recovered.key_version:
            raise recovery.RecoveryError(
                f"the recovery file holds KEK v{recovered.key_version}; name the output _v"
                f"{recovered.key_version}"
            )
        write_key_bytes(args.out, recovered.key)
    finally:
        for i in range(len(recovered.key)):
            recovered.key[i] = 0
    out(f"restored KEK v{recovered.key_version} (id {recovered.key_id}) to {args.out} (0400).")
    out("Next: set MAQ_API_KEK_FILE to it and run `maq-api secrets status`.")
    return 0


def _audit(settings: ApiSettings, action: str, details: dict[str, object]) -> None:
    """Audit a host-side action when the audit table exists (0004); never blocks the action."""
    try:
        from maq_api.security.audit import record_host_action

        record_host_action(settings, action, details)
    except Exception as error:  # the action itself already happened; say so, do not hide it
        print(
            f"warning: audit event {action} not recorded: {type(error).__name__}", file=sys.stderr
        )
