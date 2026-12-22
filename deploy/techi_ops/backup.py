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
``recover``   before a cycle: what an interrupted cycle left in staging no longer blocks the next one.
              A complete set (dump, anchor, state, matching checksums) is sealed; anything less, or a
              set that is already sealed, is removed from the tmpfs. A file this tool does not know, or
              a backup container that still runs, is refused. Prints the plan only without ``--apply``.
``space``     before a cycle: staging and the backup directory have room for a set 1.1 times the last one.
``verify``    ciphertext SHA-256, age structure, anchor and the set's own file names; with
              ``--identity --work-dir <tmpfs>`` also decrypt and check the plaintext SHA-256.
``decrypt``   for a restore drill: decrypt a set into a private directory, ready for
              ``docker compose --profile backup run --rm restore <dump>`` (a NEW database).
              Plugin identities (``AGE-PLUGIN-…``) and passphrase-encrypted identity files
              (uninspectable) are refused before age runs (R5-G, H1).
``upload``    copy a sealed set off-VM and publish it after verification. ``--mount`` with
              ``--expect-id`` guards the mounted ``local-dir`` target (mount point, mount table,
              same filesystem, identity marker; see ``OffsiteGuard``). The copy is re-hashed,
              the set verified, published by one atomic rename and verified again after it.
              ``s3`` is BLOCKED (D-06, 3.2b).
``prune``     retention over VERIFIED sets: invalid sets never count and are never deleted;
              dry run unless ``--apply --confirm PRUNE``; never the newest ``--keep-last``
              valid sets or one younger than ``--keep-days``; only the set's own files.
``status``    freshness of the newest sealed set, for monitoring (exit 1 when stale/missing).
              ``--offsite`` selects the timestamp-directory layout for ``prune`` and ``status``.
``offsite-defer``  the operator's explicit, time-bounded (<= 24 h, tmpfs file) acceptance that a
              failed off-VM step does not fail the backup cycle (for example to deploy during a
              QNAP outage). The local set is always sealed and verified first; nothing else
              is relaxed, and the health check keeps reporting the off-VM copy.

``age`` itself is not installed or approved yet (D-06): ``seal``/``decrypt``/``verify
--identity`` exit 3 (BLOCKED) until the operator approves and installs it.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import json
import os
import re
import secrets
import shutil
import stat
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
STAGED = re.compile(r"^techi-(\d{8}T\d{6}Z\.(dump(\.sha256)?|anchor)|state-\d{8}T\d{6}Z\.tar(\.sha256)?"
                    r"|config-\d{8}T\d{6}Z\.tar\.gz(\.sha256)?)$")  # fmt: skip
# the work directory of `maq-api state snapshot`: a killed job leaves it behind
STAGED_WORK = re.compile(r"^\.snapshot-[A-Za-z0-9_]+$")
STAGING_JOBS = frozenset(
    {"backup", "state-snapshot"}
)  # the Compose services that write into staging
GROWTH = 1.1  # a cycle is refused below this multiple of the last set (techi-healthcheck warns below 1.5)
PLAINTEXT_MAGIC = (b"PGDMP",)  # pg_dump custom format; a ciphertext must never start like this
RECIPIENT = re.compile(r"^(age1[02-9ac-hj-np-z]{58}|ssh-(ed25519|rsa) [A-Za-z0-9+/=]+( \S+)?)$")
IDENTITY_LINE = re.compile(r"^AGE-SECRET-KEY-1[0-9A-Z]+$")  # X25519 identity; age checks the key
SSH_PRIVATE = ("-----BEGIN OPENSSH PRIVATE KEY-----", "-----BEGIN RSA PRIVATE KEY-----")
ENCRYPTED_IDENTITY = (AGE_HEADER, b"-----BEGIN AGE ENCRYPTED FILE-----")
OFFSITE_MARKER = ".techi-offsite-id"  # written once by the operator into the off-VM directory
OFFSITE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{7,63}$")
# A mount of one of these types is never an off-VM target (autofs: the real mount did not happen).
LOCAL_FSTYPES = frozenset({"tmpfs", "ramfs", "devtmpfs", "overlay", "autofs", "proc", "sysfs"})
PARTIAL_UPLOAD = re.compile(r"^\.\d{8}T\d{6}Z-")
QUARANTINE = re.compile(r"^\.quarantine-\d{8}T\d{6}Z-")  # published, then failed verification
DEFER_FILE = Path("/run/techi/offsite-deferred.json")  # tmpfs: a reboot ends every deferral
DEFER_FORMAT = "techi-offsite-deferral/1"
DEFER_MAX = timedelta(hours=24)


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
        path = self._staging_dir(env_file)
        leftovers = sorted(p.name for p in path.iterdir())
        if leftovers:
            raise Refused(f"staging directory {path} is not empty ({len(leftovers)} file(s); an "
                          "earlier cycle left them, they may be plaintext)")  # fmt: skip
        return {"staging": str(path)}

    def _staging_dir(self, env_file: Path) -> Path:
        values = parse_env_file(env_file)
        raw = values.get("TECHI_BACKUP_DIR", "")
        if not raw:
            raise Refused(f"TECHI_BACKUP_DIR is not set in {env_file}")
        path = Path(raw)
        require_private_dir(path, "staging directory (TECHI_BACKUP_DIR)")
        require_tmpfs(path, "staging directory (TECHI_BACKUP_DIR)", self.mounts, False)
        return path

    def recover(self, env_file: Path, out: Path, recipients: Path, age_path: str | None = None,
                *, apply: bool = False, local_policy: bool = False) -> dict[str, Any]:  # fmt: skip
        """Clear what an interrupted cycle left in staging (2026-12-22: one killed job blocked every later
        cycle). The caller holds the cycle lock. A dump without its state archive is not worth a set: the
        cycle that follows at once writes a newer, complete one."""
        staging = self._staging_dir(env_file)
        files = sorted(staging.iterdir())
        plan: dict[str, Any] = {"staging": str(staging), "files": [p.name for p in files]}
        if not files:
            return {**plan, "action": "empty"}
        work = [p for p in files if STAGED_WORK.fullmatch(p.name) and p.is_dir() and not p.is_symlink()]
        foreign = [p for p in files if p not in work
                   and (p.is_symlink() or not p.is_file() or not STAGED.fullmatch(p.name))]  # fmt: skip
        if foreign:
            raise Refused(f"staging directory {staging} is not empty and holds {len(foreign)} file(s) that no "
                          "backup job writes; nothing was removed")  # fmt: skip
        running = self.run(["docker", "ps", "--filter", "label=com.docker.compose.oneoff=True",
                            "--format", '{{.Label "com.docker.compose.service"}}'])  # fmt: skip
        if running.returncode != 0 or STAGING_JOBS & set(running.stdout.split()):
            raise Refused(
                "a backup job still runs (or docker does not answer); staging was not touched"
            )
        problem = "an interrupted state snapshot" if work else leftover_problem(files, local_policy)
        if problem is None:
            stamp = next(m.group(1) for p in files if (m := DUMP.match(p.name)))
            manifest = out / f"techi-backup-{stamp}.manifest.json"
            damaged = os.path.lexists(manifest) and not self._verifies(manifest)
            if os.path.lexists(manifest) and not damaged:
                problem = f"{manifest.name} is sealed and verified already"
            elif not apply:
                return {**plan, "action": "would seal", "stamp": stamp}
            else:
                if damaged:  # keep the evidence; staging holds the only good copy
                    aside = f"{manifest.name}.damaged-{self.clock():%Y%m%dT%H%M%SZ}"
                    manifest.rename(manifest.with_name(aside))
                # ciphertext without a valid manifest is the rest of a killed seal: no set owns it
                for payload in (
                    p.name for p in files if not p.name.endswith((".sha256", ".anchor"))
                ):
                    (out / f"{payload}.age").unlink(missing_ok=True)
                (out / f"techi-{stamp}.anchor").unlink(missing_ok=True)
                sealed = self.seal(staging, out, recipients, age_path, local_policy=local_policy)
                return {**plan, "action": "sealed", "manifest": sealed["manifest"]}
        if not apply:
            return {**plan, "action": "would remove", "reason": problem}
        for path in files:
            if path in work:
                shutil.rmtree(path)  # never follows a link
            else:
                path.unlink()
        return {**plan, "action": "removed", "reason": problem}

    def _verifies(self, manifest: Path) -> bool:
        try:
            self.verify(manifest)
        except (OpsError, OSError, ValueError, KeyError, TypeError):
            return False
        return True

    def space(self, staging: Path, out: Path) -> dict[str, Any]:
        """Room for the next cycle, judged by the last set. Without a readable last set nothing is refused."""
        size = max((sum(set_sizes(m).values()) for m in list_manifests(out, False)[-1:]), default=0)
        needed = int(size * GROWTH)
        free = {
            "staging": shutil.disk_usage(staging).free,
            "destination": shutil.disk_usage(out).free,
        }
        short = [name for name, value in free.items() if value < needed]
        if short:
            raise Refused(f"not enough space for a backup cycle in {' and '.join(short)}: free "
                          f"{min(free[n] for n in short) >> 20} MiB, needed {needed >> 20} MiB")  # fmt: skip
        return {
            "needed_bytes": needed,
            **{f"{name}_free_bytes": value for name, value in free.items()},
        }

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
        if len(states) != 1:
            raise Refused(f"expected exactly one state snapshot in staging, found {len(states)}")
        anchor_file = staging / f"techi-{stamp}.anchor"
        if not anchor_file.is_file():
            raise Refused(f"{anchor_file.name} is missing (the audit anchor is part of the set)")
        config = staging / f"techi-config-{stamp}.tar.gz"
        if (local_policy or full) and not config.is_file():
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
            # the manifest appears complete or not at all: a killed seal never leaves a torn one
            partial = out / f".{manifest_path.name}.partial"
            partial.unlink(missing_ok=True)
            written.append(partial)
            write_exclusive(partial, (dump_json(manifest) + "\n").encode())
            partial.rename(manifest_path)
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
               allow_disk: bool = False, *, quick: bool = False) -> dict[str, Any]:  # fmt: skip
        """Ciphertext SHA-256 + age structure + anchor; files must be regular, never links.

        With ``identity`` the set is also decrypted, into ``work_dir`` only: a private,
        tmpfs directory (R5-D P2-4), never the default temp directory.
        ``quick`` (frequent monitoring of a network target only) compares the recorded sizes
        instead of re-hashing; upload, prune and restore always hash.
        """
        manifest = load_set(manifest_path)
        directory = manifest_path.parent
        for name in set_files(manifest, manifest_path.name)[1:]:
            target = directory / name
            if target.is_symlink() or not target.is_file():
                raise OpsError(f"{name} is missing or not a regular file")
        for entry in manifest["entries"]:
            target = directory / entry["ciphertext"]
            if quick:
                recorded = entry.get("ciphertext_bytes")
                if not isinstance(recorded, int) or target.stat().st_size != recorded:
                    raise OpsError(f"ciphertext size mismatch for {target.name}")
            elif sha256_file(target) != entry["ciphertext_sha256"]:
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
    def guard(self, mount: Path, expected_id: str | None,
              fstype: str | None = None) -> OffsiteGuard:  # fmt: skip
        return OffsiteGuard(mount, expected_id or "", fstype or None, self.mounts)

    def upload(
        self,
        manifest_path: Path,
        backend: str,
        target: Path | None,
        mount: Path | None = None,
        *,
        expected_id: str | None = None,
        fstype: str | None = None,
    ) -> dict[str, Any]:
        manifest = load_set(manifest_path)
        self.verify(manifest_path)
        if backend == "s3":
            raise Blocked("the s3 backend is not available: no S3 client is approved (D-06) and "
                          "no Object Storage bucket exists (3.2b approval)")  # fmt: skip
        if backend != "local-dir" or target is None:
            raise Refused("backend must be local-dir with --target, or s3 (blocked)")
        guard = self.guard(mount, expected_id, fstype) if mount is not None else None
        store = LocalDirBackend(target)
        files = set_files(manifest, manifest_path.name)  # verified: age structure, own names
        shipped = store.put_set(manifest["stamp"], manifest_path.parent, files, self.verify, guard)
        return {"backend": backend, "stamp": manifest["stamp"], "files": shipped,
                "verified_after_publication": True}  # fmt: skip

    # ------------------------------------------------------------------ prune
    def prune(self, directory: Path, keep_last: int, keep_days: int, apply: bool = False,
              confirm: str | None = None, *, offsite: bool = False, full_only: bool = False,
              guard: OffsiteGuard | None = None) -> dict[str, Any]:  # fmt: skip
        """Retention over VERIFIED sets only (R5-D P1-2).

        * Every set is verified (``verify``: SHA-256, age structure, anchor, own file names,
          regular files). Corrupt, incomplete or unverifiable sets are **invalid**: they never
          count towards ``keep_last`` and are **never deleted** (kept for inspection).
        * Kept: the newest ``keep_last`` valid sets and every valid set younger than
          ``keep_days``. Only older valid sets beyond those are candidates.
        * A file claimed by two manifests makes the run refuse to delete anything.
        * Dry run unless ``--apply --confirm PRUNE``; on apply each candidate is verified
          again right before deletion, and any error stops the run (fail closed).
        * ``guard`` (off-VM target): the mount identity is checked before listing and again
          before every deletion. Unpublished upload directories are reported, never deleted.
        """
        if keep_last < 2 or keep_days < 1:
            raise Refused("retention must keep at least 2 sets and 1 day")
        if guard is not None:
            guard.check(directory)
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
        if offsite:
            report["incomplete_uploads"] = sorted(
                p.name for p in directory.iterdir() if PARTIAL_UPLOAD.match(p.name)
            )
            report["quarantined"] = quarantined(directory)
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
            if guard is not None:
                guard.check(directory)  # the share is still the expected one
            self.verify(path)  # again, right before deleting: any doubt stops the run
            size = sum(
                (path.parent / name).stat().st_size for name in set_files(manifest, path.name)
            )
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
        self,
        directory: Path,
        max_age_hours: float,
        *,
        offsite: bool = False,
        full_only: bool = False,
        quick: bool = False,
    ) -> dict[str, Any]:
        manifests = list_manifests(directory, offsite) if directory.is_dir() else []
        extra = (
            {"quarantined": len(quarantined(directory))} if offsite and directory.is_dir() else {}
        )
        if full_only:
            manifests = [p for p in manifests if p.is_file() and not p.is_symlink()]
        if not manifests:
            return {"fresh": False, "sets": 0, "detail": "no sealed backup set", **extra}
        newest = manifests[-1]
        stamp = MANIFEST.match(newest.name).group(1)  # type: ignore[union-attr]
        try:
            age_hours = (self.clock() - stamp_time(stamp)).total_seconds() / 3600
        except ValueError:
            age_hours = None
        try:
            self.verify(newest, quick=quick)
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
                "max_age_hours": max_age_hours, "detail": detail,
                "newest_manifest": str(newest), "verification": "size" if quick else "sha256",
                **extra}  # fmt: skip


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


def quarantined(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir() if QUARANTINE.match(p.name))


def default_max_age_hours(*, full: bool = False, offsite: bool = False) -> float:
    """Freshness limit when none is given: TECHI_OFFSITE_MAX_AGE_HOURS for an off-VM target if
    set, else 26 h for one set a day (``--full`` or TECHI_BACKUP_MODE full/local), else 7 h
    (the 6-hourly legacy cycle plus its random delay)."""
    configured = os.environ.get("TECHI_OFFSITE_MAX_AGE_HOURS", "") if offsite else ""
    if configured:
        try:
            value = float(configured)
        except ValueError:
            raise Refused("TECHI_OFFSITE_MAX_AGE_HOURS is not a number") from None
        if not 0 < value <= 24 * 7:
            raise Refused("TECHI_OFFSITE_MAX_AGE_HOURS must be more than 0 and at most 168")
        return value
    daily = full or os.environ.get("TECHI_BACKUP_MODE", "legacy") in {"full", "local"}
    return 26.0 if daily else 7.0


def mount_entry(mount: Path, mounts: Path) -> tuple[str, str] | None:
    """(source, fstype) of the LAST mount-table entry for exactly this mount point (an automount
    lists autofs first and the real mount after it); None when it is not listed."""
    try:
        lines = mounts.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    found = None
    for line in lines:
        parts = line.split()
        if len(parts) >= 3 and Path(parts[1].replace("\\040", " ")) == mount:
            found = (parts[0], parts[2])
    return found


@dataclass(frozen=True)
class OffsiteGuard:
    """Proof that an off-VM directory is the expected share, checked before every write or delete.

    1. the mount point is a mount (``require_backup_mount``: mount point, destination inside it,
       private 0700 directory); an unmounted share is never written to (its empty mount point
       lies on the local root filesystem);
    2. the mount table lists exactly this mount point with a network type (``fstype``, if
       given, must match; tmpfs, overlay and an untriggered autofs are refused);
    3. the destination directory is on the mounted filesystem itself (same ``st_dev`` as the
       mount point: no nested mount, no symlink out of it);
    4. the destination holds ``.techi-offsite-id``, a regular file (not a link, not writable by
       group/other, owned by the same numeric id as the destination directory: the share's
       mapped service id under NFS squash) on the same filesystem, whose content equals
       ``expected_id``: a different share mounted at the same place (or the wrong export) is
       refused.
    """

    mount: Path
    expected_id: str
    fstype: str | None = None
    mounts: Path = Path("/proc/mounts")

    def check(self, directory: Path) -> os.stat_result:
        if not OFFSITE_ID.fullmatch(self.expected_id):
            raise Refused("the off-VM identity (--expect-id / TECHI_OFFSITE_ID) is missing or "
                          "malformed: 8-64 characters [A-Za-z0-9._-]")  # fmt: skip
        info = require_backup_mount(directory, self.mount)
        entry = mount_entry(self.mount.resolve(), self.mounts)
        if entry is None:
            raise Refused("configured off-VM mount is not listed in the mount table")
        if entry[1] in LOCAL_FSTYPES or (self.fstype and entry[1] != self.fstype):
            raise Refused(f"configured off-VM mount has filesystem type {entry[1]!r}"
                          + (f", expected {self.fstype!r}" if self.fstype else ""))  # fmt: skip
        if os.stat(self.mount).st_dev != info.st_dev:
            raise Refused("off-VM directory is not on the mounted filesystem")
        marker = directory / OFFSITE_MARKER
        try:
            marker_info = marker.lstat()
        except OSError:
            raise Refused(f"off-VM identity marker {OFFSITE_MARKER} is missing") from None
        if (
            not stat.S_ISREG(marker_info.st_mode)
            or marker_info.st_dev != info.st_dev
            or marker_info.st_uid != info.st_uid
            or stat.S_IMODE(marker_info.st_mode) & 0o022
            or marker_info.st_size > 256
        ):
            raise Refused(f"off-VM identity marker {OFFSITE_MARKER} is not a private regular file")
        if marker.read_text(encoding="utf-8", errors="replace").strip() != self.expected_id:
            raise Refused("off-VM identity marker does not match: a different share is mounted")
        return info


def drop_cache(fd: int) -> None:
    """Best effort: evict a written file's pages so a re-read comes from the server."""
    advise = getattr(os, "posix_fadvise", None)
    if advise is not None:
        with contextlib.suppress(OSError):
            advise(fd, 0, 0, os.POSIX_FADV_DONTNEED)


def defer_offsite(path: Path, hours: float, reason: str, now: datetime) -> dict[str, Any]:
    """Write the operator's time-bounded deferral of the off-VM step (fail-closed otherwise)."""
    if not 0 < hours <= DEFER_MAX.total_seconds() / 3600:
        raise Refused("a deferral lasts more than 0 and at most 24 hours")
    reason = reason.strip()
    if not 8 <= len(reason) <= 200 or not reason.isprintable():
        raise Refused("give a printable reason of 8 to 200 characters (it is shown in the journal)")
    require_private_dir(path.parent, "deferral directory")
    record = {"format": DEFER_FORMAT, "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
              "until": (now + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "reason": reason}  # fmt: skip
    temporary = path.with_name(path.name + ".tmp")
    temporary.unlink(missing_ok=True)
    write_exclusive(temporary, (dump_json(record) + "\n").encode())
    os.replace(temporary, path)
    return record


def offsite_deferral(path: Path, now: datetime) -> dict[str, Any] | None:
    """The active deferral, or None (absent, expired, foreign, unsafe or malformed: fail closed)."""
    try:
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_IMODE(info.st_mode) & 0o077
            or (hasattr(os, "geteuid") and info.st_uid != os.geteuid())
            or info.st_size > 4096
        ):
            return None
        record = json.loads(path.read_text(encoding="utf-8"))
        created, until = (
            datetime.strptime(record[key], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
            for key in ("created_at", "until")
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if record.get("format") != DEFER_FORMAT or not created <= now < until:
        return None
    if until - created > DEFER_MAX:
        return None
    return {"until": record["until"], "reason": str(record.get("reason", ""))[:200]}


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
        guard: OffsiteGuard | None = None,
    ) -> list[str]:
        root_info = guard.check(self.root) if guard is not None else None
        if root_info is not None and root_info.st_dev == source.stat().st_dev:
            raise Refused("off-VM destination must be on a different filesystem")
        target = self.root / stamp
        if os.path.lexists(target):
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), target)
        needed = sum((source / name).stat().st_size for name in files)
        if shutil.disk_usage(self.root).free < needed + needed // 10:
            raise Refused(f"off-VM target has less free space than the set needs ({needed} bytes "
                          "plus 10 %); nothing was written")  # fmt: skip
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
                    drop_cache(writer.fileno())  # the re-hash below reads from the server
                if sha256_file(copy) != sha256_file(origin):
                    raise OpsError(f"verification after upload failed for {name}")
            verify(staging / files[0])
            if os.path.lexists(target):
                raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), target)
            if guard is not None and root_info is not None:
                self._publish_mounted(staging, target, guard, root_info, staged_info)
            else:
                staging.rename(target)  # same filesystem; the complete set appears together
        finally:
            if staging.exists():
                shutil.rmtree(staging)
        # The published set, read again under its final name: exactly its own files, verified.
        # A failure moves it out of the set layout (never counted as a set, kept for inspection).
        try:
            if {p.name for p in target.iterdir()} != set(files):
                raise OpsError("published off-VM set holds unexpected files")
            verify(target / files[0])
        except (OpsError, OSError) as error:
            reason = str(error) if isinstance(error, OpsError) else type(error).__name__
            raise OpsError(f"{reason}; {self._quarantine(target, stamp, guard)}") from None
        return files

    def _quarantine(self, target: Path, stamp: str, guard: OffsiteGuard | None) -> str:
        name = f".quarantine-{stamp}-{secrets.token_hex(4)}"
        try:
            if guard is not None:
                guard.check(self.root)  # rename only on the verified share
            os.rename(target, self.root / name)
        except (OpsError, OSError):
            return (
                f"quarantine failed: {target.name} stays in place (a full check reports it invalid)"
            )
        return f"the set was quarantined as {name} (kept for inspection, never counted)"

    def _publish_mounted(
        self,
        staging: Path,
        target: Path,
        guard: OffsiteGuard,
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
            if not os.path.samestat(expected_root, guard.check(self.root)):
                raise OpsError("off-VM filesystem changed before publication")
            # Relative descriptors stay on the verified filesystem if the mount is detached.
            os.rename(staging.name, target.name, src_dir_fd=root_fd, dst_dir_fd=root_fd)
            sync_directory(root_fd)
        finally:
            os.close(root_fd)
        if not os.path.samestat(expected_root, guard.check(self.root)):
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


def set_sizes(manifest_path: Path) -> dict[str, int]:
    """Plaintext bytes per payload kind (``dump``, ``state``, ``config``) of a set; {} when it is unreadable."""
    sizes: dict[str, int] = {}
    try:
        for entry in load_set(manifest_path)["entries"]:
            kind = (
                "dump"
                if DUMP.match(entry["payload"])
                else "state"
                if STATE.match(entry["payload"])
                else "config"
            )
            sizes[kind] = int(entry["plaintext_bytes"])
    except (OpsError, OSError, KeyError, TypeError, ValueError):
        return {}
    return sizes


def leftover_problem(files: list[Path], local_policy: bool = False) -> str | None:
    """Why these staged files are not one complete set; None when they are."""
    names = {p.name for p in files}
    payloads = [p for p in files if not p.name.endswith((".sha256", ".anchor"))]
    dumps = [m.group(1) for p in payloads if (m := DUMP.match(p.name))]
    states = [m.group(1) for p in payloads if (m := STATE.match(p.name))]
    if len(dumps) != 1 or len(states) != 1:
        return f"{len(dumps)} dump(s) and {len(states)} state archive(s)"
    if f"techi-{dumps[0]}.anchor" not in names:
        return "the audit anchor is missing"
    if local_policy and f"techi-config-{dumps[0]}.tar.gz" not in names:
        return "the configuration archive is missing"
    try:
        if not timedelta(0) <= stamp_time(states[0]) - stamp_time(dumps[0]) <= STATE_WINDOW:
            return "the state archive belongs to another cycle"
        for payload in payloads:
            sums = payload.with_name(payload.name + ".sha256")
            if sums.name not in names or read_sha256_file(sums).get(payload.name) != sha256_file(
                payload
            ):
                return f"{payload.name} has no matching checksum"
    except (OpsError, ValueError):
        return "malformed time stamp or checksum"
    expected = {f"techi-{dumps[0]}.anchor"} | {
        p.name + s for p in payloads for s in ("", ".sha256")
    }
    return None if names == expected else "files of more than one cycle"


def _fingerprint(recipient: str) -> str:
    import hashlib

    return "sha256:" + hashlib.sha256(recipient.encode()).hexdigest()[:16]


def _identity_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--expect-id", default=os.environ.get("TECHI_OFFSITE_ID") or None,
                        help="with --mount: the id in <dir>/.techi-offsite-id (default "
                             "$TECHI_OFFSITE_ID)")  # fmt: skip
    parser.add_argument("--expect-fstype", default=os.environ.get("TECHI_OFFSITE_FSTYPE") or None,
                        help="with --mount: required filesystem type, e.g. nfs4 (default "
                             "$TECHI_OFFSITE_FSTYPE)")  # fmt: skip


def journal(ctl: Ctl, message: str) -> None:
    """An operator action, recorded in the journal (``logger``, tag techi-backup) and on stderr.
    Who: the invoking operator from sudo (``SUDO_USER``) and the effective uid."""
    who = os.environ.get("SUDO_USER") or "-"
    uid = os.geteuid() if hasattr(os, "geteuid") else -1
    line = f"{message} (operator {who}, uid {uid})"
    print(f"techi-backupctl: {line}", file=sys.stderr)
    logger = shutil.which("logger")
    if logger:
        with contextlib.suppress(OSError):
            ctl.run([logger, "-t", "techi-backup", "-p", "auth.notice", "--", line])


def _offsite_defer(args: argparse.Namespace, ctl: Ctl) -> int:
    path = Path(args.file)
    if args.status:
        active = offsite_deferral(path, ctl.clock())
        print(dump_json({"deferred": active is not None, **(active or {})}))
        return EXIT_OK if active else 1
    if args.clear:
        existed = os.path.lexists(path)
        path.unlink(missing_ok=True)
        if existed:
            journal(ctl, "off-VM deferral cleared")
        print(dump_json({"deferred": False}))
        return EXIT_OK
    if args.confirm != "DEFER":
        raise Refused("a deferral needs --reason and --confirm DEFER")
    record = defer_offsite(path, args.hours, args.reason or "", ctl.clock())
    journal(ctl, f"off-VM deferral set until {record['until']}: {record['reason']}")
    print(dump_json({"deferred": True, **record}))
    return EXIT_OK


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
    r = sub.add_parser(
        "recover",
        help="clear what an interrupted cycle left in staging (plan only without --apply)",
    )
    r.add_argument("--env-file", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--recipients", required=True)
    r.add_argument("--age")
    r.add_argument("--apply", action="store_true")
    r.add_argument("--local-policy", action="store_true")
    sp = sub.add_parser(
        "space", help="refuse a cycle that does not fit (staging and backup directory)"
    )
    sp.add_argument("--staging", required=True)
    sp.add_argument("--out", required=True)
    u = sub.add_parser("upload")
    u.add_argument("--manifest", required=True)
    u.add_argument("--backend", choices=["local-dir", "s3"], required=True)
    u.add_argument("--target")
    u.add_argument("--mount", help="refuse if this off-VM filesystem is not mounted")
    _identity_arguments(u)
    p = sub.add_parser("prune")
    p.add_argument("--dir", required=True)
    p.add_argument("--keep-last", type=int, default=7)
    p.add_argument("--keep-days", type=int, default=14)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--confirm")
    p.add_argument("--offsite", action="store_true", help="use the off-VM set directory layout")
    p.add_argument("--mount", help="refuse if this off-VM filesystem is not mounted")
    p.add_argument(
        "--record-status",
        action="store_true",
        help="legacy/local cleanup: update the dashboard status record (only if its directory exists)",
    )
    _identity_arguments(p)
    rec = sub.add_parser(
        "record", help="legacy/local cycle: dashboard status record (best effort, never fails)"
    )
    rec.add_argument("event", choices=["start", "success", "failed"])
    rec.add_argument("--out", help="the sealed set directory (capacity / usage)")
    rec.add_argument("--manifest", help="success: the new set's manifest")
    rec.add_argument("--step", default="", help="failed: the techi-backup-run step that failed")
    st = sub.add_parser("status")
    st.add_argument("--dir", required=True)
    st.add_argument("--max-age-hours", type=float,
                    help="default: $TECHI_OFFSITE_MAX_AGE_HOURS (with --offsite), else 26 with "
                         "--full or TECHI_BACKUP_MODE=full|local, else 7")  # fmt: skip
    st.add_argument("--full", action="store_true", help="check full application sets")
    st.add_argument("--offsite", action="store_true", help="use the off-VM set directory layout")
    st.add_argument("--mount", help="refuse if this off-VM filesystem is not mounted")
    st.add_argument("--quick", action="store_true",
                    help="compare recorded sizes instead of re-hashing (frequent monitoring)")  # fmt: skip
    _identity_arguments(st)
    df = sub.add_parser("offsite-defer", help="operator: accept a failed off-VM step for a while")
    df.add_argument("--file", default=str(DEFER_FILE))
    action = df.add_mutually_exclusive_group(required=True)
    action.add_argument("--hours", type=float, help="set a deferral (needs --reason, --confirm)")
    action.add_argument("--status", action="store_true", help="exit 0 if a deferral is active")
    action.add_argument("--clear", action="store_true", help="end the deferral now")
    df.add_argument("--reason")
    df.add_argument("--confirm")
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
        elif args.command == "recover":
            result = ctl.recover(Path(args.env_file), Path(args.out), Path(args.recipients), args.age,
                                 apply=args.apply, local_policy=args.local_policy)  # fmt: skip
        elif args.command == "space":
            result = ctl.space(Path(args.staging), Path(args.out))
        elif args.command == "upload":
            result = ctl.upload(Path(args.manifest), args.backend,
                                Path(args.target) if args.target else None,
                                Path(args.mount) if args.mount else None,
                                expected_id=args.expect_id, fstype=args.expect_fstype)  # fmt: skip
        elif args.command == "offsite-defer":
            return _offsite_defer(args, ctl)
        elif args.command == "record":
            from deploy.techi_ops.full_backup import record_legacy

            outcome = record_legacy(args.event, os.environ, out=Path(args.out) if args.out else None,
                                    manifest=Path(args.manifest) if args.manifest else None,
                                    step=args.step)  # fmt: skip
            print(dump_json({"record": outcome}))
            return EXIT_OK
        elif args.command == "prune":
            directory = Path(args.dir)
            if args.offsite and args.apply and not args.mount:
                raise Refused("deleting off-VM sets needs --mount and --expect-id (mount identity)")
            guard = (
                ctl.guard(Path(args.mount), args.expect_id, args.expect_fstype)
                if args.mount
                else None
            )
            record = args.record_status and args.apply and not args.offsite
            try:
                result = ctl.prune(directory, args.keep_last, args.keep_days, args.apply,
                                   args.confirm, offsite=args.offsite, guard=guard)  # fmt: skip
            except (OpsError, OSError, ValueError):
                if record:
                    from deploy.techi_ops.full_backup import record_legacy

                    record_legacy("cleanup-failed", os.environ, out=directory)
                raise
            if record:
                from deploy.techi_ops.full_backup import record_legacy

                record_legacy("cleanup", os.environ, out=directory, removed=len(result["deleted"]),
                              reclaimed=result["reclaimed_bytes"],
                              retained=result["valid"] - len(result["deleted"]))  # fmt: skip
        else:
            directory = Path(args.dir)
            if args.mount:
                ctl.guard(Path(args.mount), args.expect_id, args.expect_fstype).check(directory)
            limit = args.max_age_hours or default_max_age_hours(
                full=args.full, offsite=args.offsite
            )
            result = ctl.status(directory, limit, offsite=args.offsite or args.full,
                                full_only=args.full, quick=args.quick)  # fmt: skip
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
