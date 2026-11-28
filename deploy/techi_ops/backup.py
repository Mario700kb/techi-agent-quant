"""``techi-backupctl``: seal, verify, ship, prune and report TECHI backups (R5-B5).

The backup containers write **plaintext** only into a tmpfs staging directory on the host
(``/run/techi/backup-staging``): ``techi-<stamp>.dump`` (+ ``.sha256``, ``.anchor``) from the
``backup`` service and ``techi-state-<stamp>.tar`` (+ ``.sha256``) from ``state-snapshot``. This
tool is the one place where encryption happens:

``seal``      verify every staged checksum, encrypt each payload with ``age`` to the public
              recipients only, check the ciphertext, write a set manifest, and only then
              remove the sealed plaintext from staging. The host never holds the private key:
              a recipients file containing ``AGE-SECRET-KEY`` is refused.
``staging``   before a cycle: the TECHI_BACKUP_DIR of the env file is private, tmpfs, empty.
``verify``    ciphertext SHA-256, age structure, anchor and the set's own file names; with
              ``--identity --work-dir <tmpfs>`` also decrypt and check the plaintext SHA-256.
``decrypt``   for a restore drill: decrypt a set into a private directory, ready for
              ``docker compose --profile backup run --rm restore <dump>`` (a NEW database).
              Plugin identities (``AGE-PLUGIN-…``) and passphrase-encrypted identity files
              (uninspectable) are refused before age runs (R5-G, H1).
``upload``    copy a sealed set off-VM and publish it after verification. ``--mount`` guards
              the mounted ``local-dir`` target. ``s3`` is BLOCKED (D-06, 3.2b).
``prune``     retention over VERIFIED sets: invalid sets never count and are never deleted;
              dry run unless ``--apply --confirm PRUNE``; never the newest ``--keep-last``
              valid sets or one younger than ``--keep-days``; only the set's own files.
``status``    freshness of the newest sealed set, for monitoring (exit 1 when stale/missing).
              ``--offsite`` selects the timestamp-directory layout for ``prune`` and ``status``.

``age`` itself is not installed or approved yet (D-06): ``seal``/``decrypt``/``verify
--identity`` exit 3 (BLOCKED) until the operator approves and installs it.
"""

from __future__ import annotations

import argparse
import errno
import os
import re
import shutil
import sys
import tarfile
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from deploy.techi_ops.common import (
    EXIT_OK,
    Blocked,
    OpsError,
    Refused,
    Result,
    Runner,
    dump_json,
    parse_env_file,
    read_sha256_file,
    require_not_writable_by_others,
    require_private_dir,
    require_tmpfs,
    run_command,
    sha256_file,
    write_exclusive,
)

MANIFEST_FORMAT = "techi-backup-set/1"
AGE_HEADER = b"age-encryption.org/v1\n"
DUMP = re.compile(r"^techi-(\d{8}T\d{6}Z)\.dump$")
STATE = re.compile(r"^techi-state-(\d{8}T\d{6}Z)\.tar$")
MANIFEST = re.compile(r"^techi-backup-(\d{8}T\d{6}Z)\.manifest\.json$")
SET_DIRECTORY = re.compile(r"^\d{8}T\d{6}Z$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
PLAINTEXT_MAGIC = (b"PGDMP",)  # pg_dump custom format; a ciphertext must never start like this
RECIPIENT = re.compile(r"^(age1[02-9ac-hj-np-z]{58}|ssh-(ed25519|rsa) [A-Za-z0-9+/=]+( \S+)?)$")
IDENTITY_LINE = re.compile(r"^AGE-SECRET-KEY-1[0-9A-Z]+$")  # X25519 identity; age checks the key
SSH_PRIVATE = ("-----BEGIN OPENSSH PRIVATE KEY-----", "-----BEGIN RSA PRIVATE KEY-----")
ENCRYPTED_IDENTITY = (AGE_HEADER, b"-----BEGIN AGE ENCRYPTED FILE-----")


def stamp_time(stamp: str) -> datetime:
    return datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)


def load_recipients(path: Path) -> list[str]:
    if not path.is_file():
        raise Refused(f"recipients file {path} does not exist")
    require_not_writable_by_others(path, "recipients file")
    text = path.read_text(encoding="utf-8")
    if "AGE-SECRET-KEY" in text.upper():
        raise Refused("the recipients file contains a private age key: the host must hold "
                      "public recipients only (the identity stays offline)")  # fmt: skip
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    if not lines:
        raise Refused("the recipients file lists no recipient")
    bad = [ln[:12] for ln in lines if not RECIPIENT.match(ln)]
    if bad:
        raise Refused(f"not an age/SSH public recipient: {', '.join(bad)}…")
    return lines


def check_identity_file(path: Path) -> str:
    """The identity handed to ``age -d -i`` (R5-G). Accepted: X25519 ``AGE-SECRET-KEY-1…``
    lines (comments allowed) or an SSH private key. Refused: plugin identities
    (``AGE-PLUGIN-…``): age would run an external ``age-plugin-<name>`` program, the
    GHSA-32gq-x56h-299c class (fixed upstream in age 1.2.1, still present in Ubuntu 24.04's
    age 1.1.1). Also refused (H1 review): a passphrase-encrypted identity file, because age
    parses its decrypted content with the same plugin-aware parser and that content cannot be
    inspected here; decrypt it onto tmpfs first (``age -d -o``, scrypt only) and pass the
    result. Any other line is refused too. The content is never echoed. Returns the kind."""
    if not path.is_file():
        raise Refused(f"identity file {path} does not exist")
    require_not_writable_by_others(path, "identity file")
    data = path.read_bytes()
    if data.startswith(ENCRYPTED_IDENTITY):
        raise Refused(f"identity file {path} is passphrase-encrypted: its content (which may "
                      "hold plugin identities) cannot be checked; decrypt it onto tmpfs with "
                      "`age -d -o` first and pass the plaintext identity")  # fmt: skip
    # age decides "SSH key" from the file's first bytes (no whitespace skipped): match it exactly
    if data.startswith(tuple(header.encode() for header in SSH_PRIVATE)):
        return "ssh"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused(f"identity file {path} is not a text identity file") from None
    lines = [
        ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")
    ]
    if not lines:
        raise Refused(f"identity file {path} holds no identity")
    if any(ln.upper().startswith("AGE-PLUGIN-") for ln in lines):
        raise Refused("plugin identities are refused: age would start an external age-plugin-* "
                      "program (GHSA-32gq-x56h-299c class); use an X25519 identity")  # fmt: skip
    bad = sum(1 for ln in lines if not IDENTITY_LINE.match(ln))
    if bad:
        raise Refused(f"identity file {path}: {bad} line(s) are not X25519 age identities")
    return "x25519"


def find_age(explicit: str | None) -> str:
    age = explicit or shutil.which("age")
    if not age:
        raise Blocked("age is not installed: it needs D-06 approval (version, advisories, "
                      "7-day age) before 3.2b; nothing was encrypted or removed")  # fmt: skip
    return age


@dataclass
class Ctl:
    run: Runner = run_command
    now: datetime | None = None
    mounts: Path = Path("/proc/mounts")

    def clock(self) -> datetime:
        return self.now or datetime.now(UTC)

    def _age(self, age: str, args: list[str]) -> Result:
        result = self.run([age, *args])
        if result.returncode != 0:
            raise OpsError(f"age failed (exit {result.returncode})")
        return result

    # ------------------------------------------------------------------ staging (R5-D P2-2)
    def staging(self, env_file: Path) -> dict[str, Any]:
        """The staging directory the backup containers WILL write to (TECHI_BACKUP_DIR from
        the same env file Compose reads), checked before any dump: private, on tmpfs, empty."""
        values = parse_env_file(env_file)
        raw = values.get("TECHI_BACKUP_DIR", "")
        if not raw:
            raise Refused(f"TECHI_BACKUP_DIR is not set in {env_file}")
        path = Path(raw)
        require_private_dir(path, "staging directory (TECHI_BACKUP_DIR)")
        require_tmpfs(path, "staging directory (TECHI_BACKUP_DIR)", self.mounts, False)
        leftovers = sorted(p.name for p in path.iterdir())
        if leftovers:
            raise Refused(f"staging directory {path} is not empty ({len(leftovers)} file(s); an "
                          "earlier cycle left them, they may be plaintext)")  # fmt: skip
        return {"staging": str(path)}

    # ------------------------------------------------------------------ seal
    def seal(self, staging: Path, out: Path, recipients_file: Path,
             age_path: str | None = None, *, local_policy: bool = False, full: bool = False) -> dict[str, Any]:  # fmt: skip
        require_private_dir(staging, "staging directory")
        require_private_dir(out, "backup directory")
        recipients = load_recipients(recipients_file)
        dumps = sorted(p for p in staging.iterdir() if DUMP.match(p.name))
        if len(dumps) != 1:
            raise Refused(f"expected exactly one techi-<stamp>.dump in staging, found {len(dumps)}")
        dump = dumps[0]
        stamp = DUMP.match(dump.name).group(1)  # type: ignore[union-attr]
        states = sorted(p for p in staging.iterdir() if STATE.match(p.name))
        if len(states) > 1:
            raise Refused(f"more than one state snapshot in staging ({len(states)})")
        anchor_file = staging / f"techi-{stamp}.anchor"
        if not anchor_file.is_file():
            raise Refused(f"{anchor_file.name} is missing (the audit anchor is part of the set)")
        config = staging / f"techi-config-{stamp}.tar.gz"
        if (local_policy or full) and (not states or not config.is_file()):
            raise Refused("local backup needs both the state snapshot and configuration archive")
        payloads = [dump, *states]
        if config.is_file():
            payloads.append(config)
        expected: dict[str, str] = {}
        for payload in payloads:
            sums = payload.with_name(payload.name + ".sha256")
            if not sums.is_file():
                raise Refused(f"{sums.name} is missing")
            listed = read_sha256_file(sums).get(payload.name)
            if listed is None or listed != sha256_file(payload):
                raise Refused(f"staged checksum mismatch for {payload.name}")
            expected[payload.name] = listed
        manifest_path = out / f"techi-backup-{stamp}.manifest.json"
        if manifest_path.exists():
            raise Refused(f"{manifest_path.name} already exists (sets are never overwritten)")
        age = find_age(age_path)
        version = self.run([age, "--version"]).stdout.strip() or "unknown"
        args: list[str] = []
        for recipient in recipients:
            args += ["-r", recipient]
        entries, written = [], []
        try:
            for payload in payloads:
                target = out / f"{payload.name}.age"
                if target.exists():
                    raise Refused(f"{target.name} already exists")
                self._age(age, ["-e", *args, "-o", str(target), str(payload)])
                written.append(target)
                check_ciphertext(target, payload)
                target.chmod(0o600)
                entries.append({"payload": payload.name, "plaintext_sha256": expected[payload.name],
                                "plaintext_bytes": payload.stat().st_size,
                                "ciphertext": target.name, "ciphertext_sha256": sha256_file(target),
                                "ciphertext_bytes": target.stat().st_size})  # fmt: skip
            anchor = anchor_file.read_text(encoding="utf-8").strip()
            anchor_copy = out / anchor_file.name
            write_exclusive(anchor_copy, (anchor + "\n").encode())
            written.append(anchor_copy)
            manifest = {
                "format": MANIFEST_FORMAT, "stamp": stamp,
                "sealed_at": self.clock().strftime("%Y-%m-%dT%H:%M:%SZ"),
                "entries": entries, "anchor": anchor, "anchor_file": anchor_copy.name,
                "recipients": [_fingerprint(r) for r in recipients], "age_version": version,
            }  # fmt: skip
            if full:
                manifest["backup_type"] = "full-application"
            write_exclusive(manifest_path, (dump_json(manifest) + "\n").encode())
            written.append(manifest_path)
            self.verify(manifest_path)
        except BaseException:
            for path in written:  # only what this call created; staging stays as it was
                path.unlink(missing_ok=True)
            raise
        removed = []
        for payload in payloads:  # plaintext leaves the tmpfs only after the set is complete
            for path in (payload, payload.with_name(payload.name + ".sha256")):
                path.unlink()
                removed.append(path.name)
        anchor_file.unlink()
        removed.append(anchor_file.name)
        return {"manifest": manifest_path.name, "entries": len(entries), "anchor": anchor,
                "removed_from_staging": removed}  # fmt: skip

    # ------------------------------------------------------------------ verify / decrypt
    def verify(self, manifest_path: Path, identity: Path | None = None,
               age_path: str | None = None, work_dir: Path | None = None,
               allow_disk: bool = False) -> dict[str, Any]:  # fmt: skip
        """Ciphertext SHA-256 + age structure + anchor; files must be regular, never links.

        With ``identity`` the set is also decrypted, into ``work_dir`` only: a private,
        tmpfs directory (R5-D P2-4), never the default temp directory.
        """
        manifest = load_set(manifest_path)
        directory = manifest_path.parent
        for name in set_files(manifest, manifest_path.name)[1:]:
            target = directory / name
            if target.is_symlink() or not target.is_file():
                raise OpsError(f"{name} is missing or not a regular file")
        for entry in manifest["entries"]:
            target = directory / entry["ciphertext"]
            if sha256_file(target) != entry["ciphertext_sha256"]:
                raise OpsError(f"ciphertext SHA-256 mismatch for {target.name}")
            problems = ciphertext_problems(read_head(target))
            if problems:
                raise OpsError(f"{target.name} is not an age file ({', '.join(problems)})")
        anchor = (directory / manifest["anchor_file"]).read_text(encoding="utf-8").strip()
        if anchor != manifest["anchor"]:
            raise OpsError("anchor file does not match the manifest")
        decrypted = False
        if identity is not None:
            if work_dir is None:
                raise Refused("verify --identity needs --work-dir (a private tmpfs directory)")
            require_private_dir(work_dir, "work directory")
            require_tmpfs(work_dir, "work directory", self.mounts, allow_disk)
            work = Path(tempfile.mkdtemp(prefix="techi-verify-", dir=work_dir))
            try:
                self.decrypt(manifest_path, identity, work, age_path=age_path,
                             allow_disk=allow_disk)  # fmt: skip
            finally:
                shutil.rmtree(work, ignore_errors=True)  # only the directory created here
            decrypted = True
        return {"manifest": manifest_path.name, "entries": len(manifest["entries"]),
                "decrypted": decrypted, "anchor": manifest["anchor"]}  # fmt: skip

    def decrypt(self, manifest_path: Path, identity: Path, to: Path,
                age_path: str | None = None, allow_disk: bool = False) -> dict[str, Any]:  # fmt: skip
        manifest = load_set(manifest_path)
        self.verify(manifest_path)
        require_private_dir(to, "decrypt directory")
        require_tmpfs(to, "decrypt directory", self.mounts, allow_disk)
        identity = identity.absolute()  # age reads stdin for `-i -`: never hand it a bare name
        identity_kind = check_identity_file(identity)
        require_private_dir(identity.parent, "identity directory")
        age = find_age(age_path)
        restored = [e["payload"] for e in manifest["entries"]]
        names = [*restored, *(f"{name}.sha256" for name in restored), manifest["anchor_file"]]
        for name in names:
            if os.path.lexists(to / name):
                raise Refused(f"{name} already exists in {to}")
        with tempfile.TemporaryDirectory(prefix=".techi-decrypt-", dir=to) as temporary:
            work = Path(temporary)
            for entry in manifest["entries"]:
                source = manifest_path.parent / entry["ciphertext"]
                target = work / entry["payload"]
                self._age(age, ["-d", "-i", str(identity), "-o", str(target), str(source)])
                if sha256_file(target) != entry["plaintext_sha256"]:
                    raise OpsError(f"decrypted {target.name} does not match its recorded SHA-256")
                target.chmod(0o600)
                write_exclusive(work / f"{target.name}.sha256",
                                f"{entry['plaintext_sha256']}  {target.name}\n".encode())  # fmt: skip
            write_exclusive(work / manifest["anchor_file"], (manifest["anchor"] + "\n").encode())
            published = []
            try:
                for name in names:
                    os.link(work / name, to / name)  # publish without overwriting existing files
                    published.append(to / name)
            except OSError:
                for path in published:
                    path.unlink(missing_ok=True)
                raise
        return {"decrypted": restored, "to": str(to), "anchor": manifest["anchor"],
                "identity": identity_kind}  # fmt: skip

    # ------------------------------------------------------------------ upload
    def upload(
        self, manifest_path: Path, backend: str, target: Path | None, mount: Path | None = None
    ) -> dict[str, Any]:
        manifest = load_set(manifest_path)
        self.verify(manifest_path)
        if backend == "s3":
            raise Blocked("the s3 backend is not available: no S3 client is approved (D-06) and "
                          "no Object Storage bucket exists (3.2b approval)")  # fmt: skip
        if backend != "local-dir" or target is None:
            raise Refused("backend must be local-dir with --target, or s3 (blocked)")
        store = LocalDirBackend(target)
        files = set_files(manifest, manifest_path.name)  # verified: age structure, own names
        shipped = store.put_set(manifest["stamp"], manifest_path.parent, files, self.verify, mount)
        return {"backend": backend, "stamp": manifest["stamp"], "files": shipped}

    # ------------------------------------------------------------------ prune
    def prune(self, directory: Path, keep_last: int, keep_days: int, apply: bool = False,
              confirm: str | None = None, *, offsite: bool = False, full_only: bool = False) -> dict[str, Any]:  # fmt: skip
        """Retention over VERIFIED sets only (R5-D P1-2).

        * Every set is verified (``verify``: SHA-256, age structure, anchor, own file names,
          regular files). Corrupt, incomplete or unverifiable sets are **invalid**: they never
          count towards ``keep_last`` and are **never deleted** (kept for inspection).
        * Kept: the newest ``keep_last`` valid sets and every valid set younger than
          ``keep_days``. Only older valid sets beyond those are candidates.
        * A file claimed by two manifests makes the run refuse to delete anything.
        * Dry run unless ``--apply --confirm PRUNE``; on apply each candidate is verified
          again right before deletion, and any error stops the run (fail closed).
        """
        if keep_last < 2 or keep_days < 1:
            raise Refused("retention must keep at least 2 sets and 1 day")
        valid: list[tuple[datetime, Path, dict[str, Any]]] = []
        invalid: list[dict[str, str]] = []
        owners: dict[Path, list[str]] = {}
        for path in list_manifests(directory, offsite):
            stamp = MANIFEST.match(path.name).group(1)  # type: ignore[union-attr]
            try:
                manifest = load_set(path)
                if full_only and manifest.get("backup_type") != "full-application":
                    continue
                self.verify(path)
                if offsite and {p.name for p in path.parent.iterdir()} != set(
                    set_files(manifest, path.name)
                ):
                    raise OpsError("unexpected files in off-VM set directory")
                created = stamp_time(stamp)
            except (OpsError, OSError, KeyError, ValueError) as error:
                invalid.append({"set": stamp, "reason": str(error)[:200]})
                continue
            for name in set_files(manifest, path.name):
                owners.setdefault(path.parent / name, []).append(stamp)
            valid.append((created, path, manifest))
        shared = sorted(path.name for path, sets in owners.items() if len(sets) > 1)
        cutoff = self.clock() - timedelta(days=keep_days)
        keep = {p for _, p, _ in valid[-keep_last:]} | {p for t, p, _ in valid if t >= cutoff}
        candidates = [(p, m) for _, p, m in valid if p not in keep]
        plan = [{"set": m["stamp"], "files": set_files(m, p.name)} for p, m in candidates]
        report = {"sets": len(valid) + len(invalid), "valid": len(valid),
                  "invalid_kept": invalid, "shared_files": shared}  # fmt: skip
        if not apply:
            return {"dry_run": True, **report, "would_delete": plan}
        if confirm != "PRUNE":
            raise Refused("deleting needs --apply --confirm PRUNE")
        if shared:
            raise Refused(
                f"{len(shared)} file(s) are claimed by more than one set; nothing deleted"
            )
        if candidates and len(valid) - len(candidates) < keep_last:  # defence in depth
            raise Refused("refusing: fewer than keep_last verified sets would remain")
        deleted = []
        reclaimed = 0
        for path, manifest in candidates:
            self.verify(path)  # again, right before deleting: any doubt stops the run
            size = sum((path.parent / name).stat().st_size
                       for name in set_files(manifest, path.name))
            if full_only:
                names = set_files(manifest, path.name)
                if {p.name for p in path.parent.iterdir()} != set(names):
                    raise Refused("full set contains unexpected files")
                quarantine = Path(tempfile.mkdtemp(dir=directory, prefix=".expired-"))
                retired = quarantine / path.parent.name
                path.parent.rename(retired)
                for name in names:
                    (retired / name).unlink()
                retired.rmdir()
                quarantine.rmdir()
                deleted.append({"set": manifest["stamp"], "files": names})
                reclaimed += size
                continue
            for name in set_files(manifest, path.name)[1:]:
                (path.parent / name).unlink()
            path.unlink()  # manifest last: a half-pruned set stays listed (and invalid)
            if offsite:
                path.parent.rmdir()
            deleted.append({"set": manifest["stamp"], "files": set_files(manifest, path.name)})
            reclaimed += size
        return {"dry_run": False, **report, "deleted": deleted, "reclaimed_bytes": reclaimed}

    # ------------------------------------------------------------------ status
    def status(
        self, directory: Path, max_age_hours: float, *, offsite: bool = False, full_only: bool = False
    ) -> dict[str, Any]:
        manifests = list_manifests(directory, offsite) if directory.is_dir() else []
        if full_only:
            manifests = [p for p in manifests if p.is_file() and not p.is_symlink()]
        if not manifests:
            return {"fresh": False, "sets": 0, "detail": "no sealed backup set"}
        newest = manifests[-1]
        stamp = MANIFEST.match(newest.name).group(1)  # type: ignore[union-attr]
        try:
            age_hours = (self.clock() - stamp_time(stamp)).total_seconds() / 3600
        except ValueError:
            age_hours = None
        try:
            self.verify(newest)
            intact = not full_only or load_set(newest).get("backup_type") == "full-application"
        except (OpsError, OSError, ValueError):
            intact = False
        fresh = intact and age_hours is not None and 0 <= age_hours <= max_age_hours
        detail = "ok"
        if not intact or age_hours is None:
            detail = "newest set fails verification"
        elif age_hours < 0:
            detail = "newest set has a future timestamp"
        elif not fresh:
            detail = "newest set is older than allowed"
        return {"fresh": fresh, "sets": len(manifests), "newest": stamp, "intact": intact,
                "age_hours": round(age_hours, 2) if age_hours is not None else None,
                "max_age_hours": max_age_hours, "detail": detail}  # fmt: skip


def local_space(staging: Path, out: Path, staging_bytes: int, out_bytes: int,
                recipients: Path) -> dict[str, int]:  # fmt: skip
    if not out.is_absolute():
        raise Refused("local backup destination must be an absolute path")
    require_private_dir(out, "local backup destination")
    if staging.resolve() == out.resolve() or out.resolve().is_relative_to(staging.resolve()):
        raise Refused("local backup destination must be outside plaintext staging")
    if min(staging_bytes, out_bytes) <= 0:
        raise Refused("local backup requires positive staging and destination space budgets")
    free = {"staging_free_bytes": shutil.disk_usage(staging).free,
            "destination_free_bytes": shutil.disk_usage(out).free}  # fmt: skip
    if free["staging_free_bytes"] < staging_bytes or free["destination_free_bytes"] < out_bytes:
        raise Refused(f"insufficient local backup space: {free}; required staging={staging_bytes}, "
                      f"destination={out_bytes} bytes")  # fmt: skip
    load_recipients(recipients)
    find_age(None)
    return free


def archive_local_config(staging: Path, env_file: Path, mounts: Path) -> dict[str, str]:
    require_private_dir(staging, "staging directory")
    require_tmpfs(staging, "staging directory", mounts, False)
    dumps = [p for p in staging.iterdir() if DUMP.fullmatch(p.name)]
    if len(dumps) != 1:
        raise Refused("local configuration archive requires exactly one staged database dump")
    stamp = dumps[0].stem.removeprefix("techi-")
    if env_file.is_symlink() or not env_file.is_file():
        raise Refused("site configuration must be a regular environment file")
    require_not_writable_by_others(env_file, "site configuration")
    target = staging / f"techi-config-{stamp}.tar.gz"
    with target.open("xb") as output:
        target.chmod(0o600)
        try:
            with (
                tarfile.open(fileobj=output, mode="w:gz") as archive,
                env_file.open("rb") as source,
            ):
                info = tarfile.TarInfo("techi.env")
                info.size, info.mode = os.fstat(source.fileno()).st_size, 0o600
                archive.addfile(info, source)
        except BaseException:
            target.unlink()
            raise
    write_exclusive(target.with_name(target.name + ".sha256"),
                    f"{sha256_file(target)}  {target.name}\n".encode())  # fmt: skip
    return {"archive": target.name}


def require_backup_mount(directory: Path, mount: Path) -> os.stat_result:
    mount = mount.resolve()
    if not mount.is_mount():
        raise Refused("configured off-VM mount is unavailable")
    if not directory.resolve().is_relative_to(mount):
        raise Refused("off-VM destination is outside the configured mount")
    require_private_dir(directory, "off-VM backup directory")
    return directory.stat()


def sync_directory(fd: int) -> None:
    try:
        os.fsync(fd)
    except OSError as error:
        if error.errno not in {errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP}:
            raise


def list_manifests(directory: Path, offsite: bool) -> list[Path]:
    if offsite:
        return [
            path / f"techi-backup-{path.name}.manifest.json"
            for path in sorted(directory.iterdir())
            if SET_DIRECTORY.fullmatch(path.name)
        ]
    return sorted(p for p in directory.iterdir() if MANIFEST.fullmatch(p.name))


class LocalDirBackend:
    """Off-site target as a directory (a mounted remote filesystem, or a test double)."""

    def __init__(self, root: Path) -> None:
        require_private_dir(root, "upload target")
        self.root = root

    def put_set(
        self,
        stamp: str,
        source: Path,
        files: list[str],
        verify: Callable[[Path], dict[str, Any]],
        mount: Path | None = None,
    ) -> list[str]:
        root_info = require_backup_mount(self.root, mount) if mount is not None else None
        if root_info is not None and root_info.st_dev == source.stat().st_dev:
            raise Refused("off-VM destination must be on a different filesystem")
        target = self.root / stamp
        if os.path.lexists(target):
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), target)
        staging = Path(tempfile.mkdtemp(prefix=f".{stamp}-", dir=self.root))
        try:
            staged_info = staging.stat()
            if root_info is not None and staged_info.st_dev != root_info.st_dev:
                raise OpsError("off-VM filesystem changed before transfer")
            for name in files:
                origin, copy = source / name, staging / name
                with origin.open("rb") as reader, copy.open("xb") as writer:
                    copy.chmod(0o600)
                    shutil.copyfileobj(reader, writer)
                    writer.flush()
                    os.fsync(writer.fileno())
                if sha256_file(copy) != sha256_file(origin):
                    raise OpsError(f"verification after upload failed for {name}")
            verify(staging / files[0])
            if os.path.lexists(target):
                raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), target)
            if mount is not None and root_info is not None:
                self._publish_mounted(staging, target, mount, root_info, staged_info)
            else:
                staging.rename(target)  # same filesystem; the complete set appears together
        finally:
            if staging.exists():
                shutil.rmtree(staging)
        return files

    def _publish_mounted(
        self,
        staging: Path,
        target: Path,
        mount: Path,
        expected_root: os.stat_result,
        expected_staging: os.stat_result,
    ) -> None:
        root_fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            if not os.path.samestat(expected_root, os.fstat(root_fd)):
                raise OpsError("off-VM filesystem changed before publication")
            staging_fd = os.open(
                staging.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd
            )
            try:
                if not os.path.samestat(expected_staging, os.fstat(staging_fd)):
                    raise OpsError("off-VM staging directory changed before publication")
                sync_directory(staging_fd)
            finally:
                os.close(staging_fd)
            if not os.path.samestat(expected_root, require_backup_mount(self.root, mount)):
                raise OpsError("off-VM filesystem changed before publication")
            # Relative descriptors stay on the verified filesystem if the mount is detached.
            os.rename(staging.name, target.name, src_dir_fd=root_fd, dst_dir_fd=root_fd)
            sync_directory(root_fd)
        finally:
            os.close(root_fd)
        if not os.path.samestat(expected_root, require_backup_mount(self.root, mount)):
            raise OpsError("off-VM filesystem changed after publication")


def ciphertext_problems(head: bytes) -> list[str]:
    """Structural age v1 check of a file's first bytes (no key needed).

    age v1: ``age-encryption.org/v1`` / one or more ``-> <type> …`` recipient stanzas / a
    ``--- <mac>`` line / the encrypted payload.
    """
    problems = []
    if not head.startswith(AGE_HEADER):
        problems.append("no age header")
    lines = head[len(AGE_HEADER) :].split(b"\n")
    if not lines or not lines[0].startswith(b"-> "):
        problems.append("no recipient stanza")
    if not any(line.startswith(b"--- ") for line in lines[:64]):
        problems.append("no header MAC")
    if any(head.startswith(magic) for magic in PLAINTEXT_MAGIC):
        problems.append("plaintext signature")
    return problems


def read_head(path: Path) -> bytes:
    with open(path, "rb") as handle:
        return handle.read(64 * 1024)


def check_ciphertext(target: Path, plaintext: Path) -> None:
    """At seal time: the structure above, and the plaintext must not be visible. A tool that
    only prepended a header, or copied its input, fails; the broken file (created by this
    call) is removed."""
    head = read_head(target)
    with open(plaintext, "rb") as handle:
        sample = handle.read(32)
    problems = ciphertext_problems(head)
    if len(sample) >= 16 and sample in head:
        problems.append("plaintext visible")
    if problems:
        target.unlink(missing_ok=True)
        raise OpsError(f"{target.name} does not look encrypted ({', '.join(problems)})")


STATE_WINDOW = timedelta(hours=1)  # the state snapshot runs right after the dump


def load_set(path: Path) -> dict[str, Any]:
    """Read a set manifest and bind every file it names to THIS set (R5-D P1-2).

    Allowed, exactly: ``techi-<stamp>.dump.age`` (one), at most one
    ``techi-state-<s>.tar.age`` with ``stamp <= s <= stamp + 1 h``,
    an optional ``techi-config-<stamp>.tar.gz.age``, and
    ``techi-<stamp>.anchor``; each ciphertext is its payload name + ``.age``. A manifest that
    names any other file (another set's, a plaintext, a path) is invalid, so verification,
    upload and retention can never act outside their own set.
    """
    import json

    match = MANIFEST.match(path.name)
    if not match:
        raise Refused(f"{path.name} is not a techi-backup-<stamp>.manifest.json")
    stamp = match.group(1)
    try:
        snapshot_time = stamp_time(stamp)
    except ValueError:
        raise OpsError(f"{path.name} has an invalid timestamp") from None
    try:
        if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
            raise OpsError(f"{path.name} is missing or not a regular file in a set directory")
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise OpsError(f"{path.name} unreadable ({type(error).__name__})") from None
    if not isinstance(manifest, dict) or manifest.get("format") != MANIFEST_FORMAT:
        raise OpsError(f"{path.name} is not a backup set manifest")
    entries = manifest.get("entries")
    if manifest.get("stamp") != stamp or not isinstance(entries, list) or not entries:
        raise OpsError(f"{path.name}: stamp or entries do not match the file name")
    if manifest.get("anchor_file") != f"techi-{stamp}.anchor" or not isinstance(
        manifest.get("anchor"), str
    ):
        raise OpsError(f"{path.name} lists an unsafe or foreign anchor file name")
    dumps = states = configs = 0
    for entry in entries:
        payload = str(entry.get("payload", "")) if isinstance(entry, dict) else ""
        if not isinstance(entry, dict) or entry.get("ciphertext") != payload + ".age":
            raise OpsError(f"{path.name} lists an unsafe file name")
        if not all(
            isinstance(digest, str) and SHA256.fullmatch(digest)
            for digest in (entry.get("ciphertext_sha256"), entry.get("plaintext_sha256"))
        ):
            raise OpsError(f"{path.name} lists a missing or malformed SHA-256")
        if payload == f"techi-{stamp}.dump":
            dumps += 1
            continue
        if payload == f"techi-config-{stamp}.tar.gz":
            configs += 1
            continue
        state = STATE.match(payload)
        if state and timedelta(0) <= stamp_time(state.group(1)) - snapshot_time <= STATE_WINDOW:
            states += 1
            continue
        raise OpsError(f"{path.name} lists an unsafe or foreign file name")
    if manifest.get("backup_type") == "full-application" and (states != 1 or configs != 1):
        raise OpsError("full application backup is missing required components")
    if dumps != 1 or states > 1 or configs > 1:
        raise OpsError(
            f"{path.name}: expected one dump and at most one state and configuration archive"
        )
    return dict(manifest)


def set_files(manifest: dict[str, Any], manifest_name: str) -> list[str]:
    return [manifest_name, manifest["anchor_file"], *(e["ciphertext"] for e in manifest["entries"])]


def _fingerprint(recipient: str) -> str:
    import hashlib

    return "sha256:" + hashlib.sha256(recipient.encode()).hexdigest()[:16]


def main(argv: list[str] | None = None, ctl: Ctl | None = None) -> int:
    parser = argparse.ArgumentParser(prog="techi-backupctl", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    sub = parser.add_subparsers(dest="command", required=True)
    full = sub.add_parser("full-run")
    full.add_argument("--execute", action="store_true")
    recovery = sub.add_parser("verify-release")
    recovery.add_argument("--inventory", required=True)
    s = sub.add_parser("seal")
    s.add_argument("--staging", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--recipients", required=True)
    s.add_argument("--age")
    s.add_argument("--local-policy", action="store_true")
    local = sub.add_parser("local-space")
    local.add_argument("--staging", required=True)
    local.add_argument("--out", required=True)
    local.add_argument("--staging-bytes", type=int, required=True)
    local.add_argument("--out-bytes", type=int, required=True)
    local.add_argument("--recipients", required=True)
    config = sub.add_parser("local-config")
    config.add_argument("--staging", required=True)
    config.add_argument("--env-file", required=True)
    v = sub.add_parser("verify")
    v.add_argument("--manifest", required=True)
    v.add_argument("--identity")
    v.add_argument("--age")
    v.add_argument("--work-dir", help="with --identity: a private tmpfs directory")
    v.add_argument("--plaintext-on-disk-ok", action="store_true",
                   help="accept a non-tmpfs work dir (encrypted workstation disk only)")  # fmt: skip
    d = sub.add_parser("decrypt")
    d.add_argument("--manifest", required=True)
    d.add_argument("--identity", required=True)
    d.add_argument("--to", required=True)
    d.add_argument("--age")
    d.add_argument("--plaintext-on-disk-ok", action="store_true",
                   help="accept a non-tmpfs --to (encrypted workstation disk only)")  # fmt: skip
    g = sub.add_parser("staging", help="check the staging dir named in the env file")
    g.add_argument("--env-file", required=True)
    u = sub.add_parser("upload")
    u.add_argument("--manifest", required=True)
    u.add_argument("--backend", choices=["local-dir", "s3"], required=True)
    u.add_argument("--target")
    u.add_argument("--mount", help="refuse if this off-VM filesystem is not mounted")
    p = sub.add_parser("prune")
    p.add_argument("--dir", required=True)
    p.add_argument("--keep-last", type=int, default=7)
    p.add_argument("--keep-days", type=int, default=14)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--confirm")
    p.add_argument("--offsite", action="store_true", help="use the off-VM set directory layout")
    p.add_argument("--mount", help="refuse if this off-VM filesystem is not mounted")
    st = sub.add_parser("status")
    st.add_argument("--dir", required=True)
    st.add_argument("--max-age-hours", type=float)
    st.add_argument("--full", action="store_true", help="check full application sets")
    st.add_argument("--offsite", action="store_true", help="use the off-VM set directory layout")
    st.add_argument("--mount", help="refuse if this off-VM filesystem is not mounted")
    args = parser.parse_args(argv)
    ctl = ctl or Ctl()
    try:
        if args.command == "full-run":
            from deploy.techi_ops.full_backup import run_full

            return run_full(ctl, execute=args.execute)
        if args.command == "verify-release":
            from deploy.techi_ops.full_backup import verify_release

            verify_release(Path(args.inventory))
            print("Release archive checksums and image identifiers verified.")
            return 0
        if args.command == "seal":
            result = ctl.seal(Path(args.staging), Path(args.out), Path(args.recipients), args.age,
                              local_policy=args.local_policy)  # fmt: skip
        elif args.command == "local-space":
            result = local_space(Path(args.staging), Path(args.out), args.staging_bytes,
                                 args.out_bytes, Path(args.recipients))  # fmt: skip
        elif args.command == "local-config":
            result = archive_local_config(Path(args.staging), Path(args.env_file), ctl.mounts)
        elif args.command == "verify":
            result = ctl.verify(Path(args.manifest),
                                Path(args.identity) if args.identity else None, args.age,
                                Path(args.work_dir) if args.work_dir else None,
                                args.plaintext_on_disk_ok)  # fmt: skip
        elif args.command == "decrypt":
            result = ctl.decrypt(Path(args.manifest), Path(args.identity), Path(args.to), args.age,
                                 args.plaintext_on_disk_ok)  # fmt: skip
        elif args.command == "staging":
            result = ctl.staging(Path(args.env_file))
        elif args.command == "upload":
            result = ctl.upload(Path(args.manifest), args.backend,
                                Path(args.target) if args.target else None,
                                Path(args.mount) if args.mount else None)  # fmt: skip
        elif args.command == "prune":
            directory = Path(args.dir)
            if args.mount:
                require_backup_mount(directory, Path(args.mount))
            result = ctl.prune(directory, args.keep_last, args.keep_days, args.apply,
                               args.confirm, offsite=args.offsite)  # fmt: skip
        else:
            directory = Path(args.dir)
            if args.mount:
                require_backup_mount(directory, Path(args.mount))
            result = ctl.status(directory, args.max_age_hours or (26 if args.full else 7),
                                offsite=args.offsite or args.full, full_only=args.full)  # fmt: skip
            print(dump_json(result))
            return EXIT_OK if result["fresh"] else 1
    except OpsError as error:
        print(f"techi-backupctl {args.command}: {type(error).__name__.upper()}: {error}",
              file=sys.stderr)  # fmt: skip
        return error.exit_code
    except FileExistsError as error:
        print(f"techi-backupctl {args.command}: REFUSED: {error.filename} exists", file=sys.stderr)
        return 2
    except (OSError, ValueError) as error:
        print(f"techi-backupctl {args.command}: FAILED: {type(error).__name__}", file=sys.stderr)
        return 1
    print(dump_json(result))
    return EXIT_OK
