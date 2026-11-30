"""Host-only orchestration for the OD-02 full application backup."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from deploy.techi_ops.backup import Ctl, load_set, local_space, require_backup_mount, set_files
from deploy.techi_ops.common import (
    OpsError,
    Refused,
    require_not_writable_by_others,
    require_private_dir,
    require_tmpfs,
    sha256_file,
)

GROUPS = {"application", "scheduler", "gateway", "systemd", "proxy", "firewall", "persistent"}
IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")
STAMP = re.compile(r"techi-(\d{8}T\d{6}Z)\.dump")
HISTORY_LIMIT = 30
STATUS_NAME = "status.json"
PRIVATE_KEY = re.compile(rb"AGE-SECRET-KEY-|AGE-PLUGIN-|-----BEGIN [A-Z ]*PRIVATE KEY-----")


def utcnow() -> datetime:
    return datetime.now(UTC)


def command(args: list[str], *, capture: bool = False, env: Mapping[str, str] | None = None) -> str:
    # Tool output can include paths and configuration data. Journal only the stage on failure.
    result = subprocess.run(args, stdout=subprocess.PIPE if capture else subprocess.DEVNULL,  # noqa: S603
                            stderr=subprocess.DEVNULL, check=False, text=True, env=env)  # fmt: skip
    if result.returncode:
        raise OpsError("backup command failed")
    return result.stdout.strip() if capture else ""


def checked_file(path: Path) -> Path:
    if not path.is_absolute() or path.resolve() != path:
        raise Refused("inventory paths must be absolute canonical files")
    if not stat.S_ISREG(path.lstat().st_mode):
        raise Refused("inventory requires regular files")
    require_not_writable_by_others(path, "inventory source")
    return path


def inventory(path: Path) -> tuple[dict[str, list[Path]], dict[str, Any]]:
    value = json.loads(checked_file(path).read_text())
    if not isinstance(value, dict) or set(value) != {"files", "release"}:
        raise Refused("invalid full backup inventory")
    files = value["files"]
    release = value["release"]
    if not isinstance(files, dict) or set(files) != GROUPS:
        raise Refused("incomplete inventory groups")
    mandatory_release_fields = {
        "version",
        "commit",
        "images",
        "recovery_file",
    }
    if (
        not isinstance(release, dict)
        or not mandatory_release_fields <= release.keys()
        or release.keys() - mandatory_release_fields - {"external_proxy_recovery"}
    ):
        raise Refused("invalid release inventory")
    required_images = {"api", "postgres", "mt5", "backup", "proxy"}
    if "external_proxy_recovery" in release:
        required_images.remove("proxy")
    if not re.fullmatch(r"v[0-9][A-Za-z0-9.-]{1,60}", str(release["version"])):
        raise Refused("invalid release version")
    if not re.fullmatch(r"[0-9a-f]{40}", str(release["commit"])):
        raise Refused("invalid installed commit")
    images = release["images"]
    if (
        not isinstance(images, dict)
        or not required_images <= images.keys()
        or any(
            not re.fullmatch(r"[a-z][a-z0-9_-]*", name) or not IMAGE_ID.fullmatch(str(image))
            for name, image in images.items()
        )
    ):
        raise Refused("missing or invalid image identifiers")
    selected = {}
    for group, paths in files.items():
        if not isinstance(paths, list) or not paths or any(not isinstance(p, str) for p in paths):
            raise Refused("each inventory group requires explicit files")
        selected[group] = [checked_file(Path(name)) for name in paths]
    if "external_proxy_recovery" in release:
        external = release["external_proxy_recovery"]
        if not isinstance(external, str) or Path(external) not in selected["proxy"]:
            raise Refused("external proxy recovery descriptor is missing from proxy inventory")
        verify_external_proxy_descriptor(Path(external))
    recovery_descriptor(release)
    return selected, release


def verify_external_proxy_descriptor(path: Path) -> None:
    evidence = json.loads(path.read_text())
    if (
        not isinstance(evidence, dict)
        or set(evidence) != {"archive_id", "sha256", "image_digest", "verified_restore_at"}
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", str(evidence["archive_id"]))
        or not re.fullmatch(r"[0-9a-f]{64}", str(evidence["sha256"]))
        or not IMAGE_ID.fullmatch(str(evidence["image_digest"]))
    ):
        raise Refused("invalid external proxy recovery evidence")
    try:
        datetime.strptime(evidence["verified_restore_at"], "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError) as exc:
        raise Refused("external proxy restore verification requires a UTC timestamp") from exc


def recovery_descriptor(release: dict[str, Any]) -> tuple[Path, str]:
    record = json.loads(checked_file(Path(release["recovery_file"])).read_text())
    if (
        not isinstance(record, dict)
        or set(record) != {"archive", "sha256", "images"}
        or record["images"] != release["images"]
        or not re.fullmatch(r"[0-9a-f]{64}", str(record["sha256"]))
    ):
        raise Refused("missing recovery evidence for installed images")
    archive = checked_file(Path(record["archive"]))
    return archive, record["sha256"]


def oci_image_ids(contents: tarfile.TarFile, config_ids: set[str]) -> set[str]:
    """Resolve archived OCI identities back to configurations in Docker's manifest."""
    try:
        index = contents.getmember("index.json")
    except KeyError:
        return set()

    def read_json(member: tarfile.TarInfo) -> tuple[Any, str]:
        if not member.isfile() or member.size > 16 * 1024 * 1024:
            raise Refused("invalid OCI archive metadata member")
        stream = contents.extractfile(member)
        if stream is None:
            raise Refused("missing OCI archive metadata member")
        with stream:
            data = stream.read()
        return json.loads(data), "sha256:" + hashlib.sha256(data).hexdigest()

    def blob(digest: str) -> tarfile.TarInfo:
        if not isinstance(digest, str) or not IMAGE_ID.fullmatch(digest):
            raise Refused("invalid OCI archive digest")
        member = contents.getmember("blobs/sha256/" + digest.removeprefix("sha256:"))
        if not member.isfile():
            raise Refused("invalid OCI archive blob")
        return member

    found: set[str] = set()

    def visit(digest: str, depth: int) -> bool:
        if digest in found:
            return True
        if depth > 8:
            raise Refused("OCI image index exceeds nesting limit")
        node, actual = read_json(blob(digest))
        if actual != digest:
            raise Refused("OCI archive descriptor checksum differs")
        if not isinstance(node, dict):
            raise Refused("invalid OCI archive descriptor")
        if "manifests" in node:
            children = [visit(child["digest"], depth + 1) for child in node["manifests"]]
            complete = bool(children) and all(children)
        else:
            complete = node.get("config", {}).get("digest") in config_ids
            if complete:
                for layer in node["layers"]:
                    blob(layer["digest"])
        if complete:
            found.add(digest)
        return complete

    try:
        document, _ = read_json(index)
        for descriptor in document["manifests"]:
            visit(descriptor["digest"], 0)
    except (KeyError, TypeError, AttributeError, ValueError):
        raise Refused("OCI archive descriptors are incomplete or malformed") from None
    return found


def verify_release(path: Path) -> None:
    _, release = inventory(path)
    archive, digest = recovery_descriptor(release)
    if sha256_file(archive) != digest:
        raise Refused("release image archive checksum differs")
    with tarfile.open(archive) as contents:
        manifest = contents.extractfile("manifest.json")
        if manifest is None:
            raise Refused("release image archive has no Docker manifest")
        image_ids = set()
        for entry in json.load(manifest):
            config = contents.extractfile(entry["Config"])
            if config is None:
                raise Refused("release image configuration is missing")
            with config:
                config_bytes = config.read(16 * 1024 * 1024 + 1)
            if len(config_bytes) > 16 * 1024 * 1024:
                raise Refused("release image configuration exceeds size limit")
            image_ids.add("sha256:" + hashlib.sha256(config_bytes).hexdigest())
        expected = set(release["images"].values())
        if not expected <= image_ids:
            if not expected <= (image_ids | oci_image_ids(contents, image_ids)):
                raise Refused("release image archive lacks an inventoried image")


def add_file(archive: tarfile.TarFile, path: Path, name: str) -> None:
    with checked_file(path).open("rb") as handle:
        # Scan the same descriptor sealed into the archive. Key material remains in custody.
        tail = b""
        while block := handle.read(1024 * 1024):
            if PRIVATE_KEY.search(tail + block) or b"age-encryption.org/v1" in tail + block:
                raise Refused("inventory contains private key material or an encrypted payload")
            tail = block[-80:]
        handle.seek(0)
        info = tarfile.TarInfo(name)
        info.size = os.fstat(handle.fileno()).st_size
        info.mode = 0o600
        archive.addfile(info, handle)


def archive_config(
    staging: Path,
    files: dict[str, list[Path]],
    release: dict[str, Any],
    env_file: Path,
    compose_files: list[Path],
) -> None:
    dumps = [match.group(1) for p in staging.iterdir() if (match := STAMP.fullmatch(p.name))]
    if len(dumps) != 1:
        raise Refused("full backup requires one staged database dump")
    target = staging / f"techi-config-{dumps[0]}.tar.gz"
    with target.open("xb") as stream, tarfile.open(fileobj=stream, mode="w:gz") as archive:
        target.chmod(0o600)
        add_file(archive, env_file, "compose/techi.env")
        for path in compose_files:
            add_file(archive, path, f"compose/{path.name}")
        add_file(archive, staging / "postgres-roles.sql", "postgres/roles.sql")
        add_file(archive, Path(release["recovery_file"]), "release/recovery.json")
        for group, paths in sorted(files.items()):
            for index, path in enumerate(paths, 1):
                add_file(archive, path, f"{group}/{index:03d}-{path.name}")
        from io import BytesIO

        records: dict[str, list[dict[str, str | int]]] = {}
        for group, paths in files.items():
            records[group] = []
            for index, path in enumerate(paths, 1):
                info = path.stat()
                records[group].append(
                    {
                        "archive_member": f"{group}/{index:03d}-{path.name}",
                        "source": str(path),
                        "mode": stat.S_IMODE(info.st_mode),
                        "uid": info.st_uid,
                        "gid": info.st_gid,
                    }
                )
        data = json.dumps({"release": release, "files": records}, indent=2).encode()
        index_entry = tarfile.TarInfo("inventory.json")
        index_entry.size, index_entry.mode = len(data), 0o600
        archive.addfile(index_entry, BytesIO(data))
    target.with_name(target.name + ".sha256").write_text(f"{sha256_file(target)}  {target.name}\n")


class Status:
    def __init__(self, directory: Path) -> None:
        self.path = directory / STATUS_NAME
        try:
            data = json.loads(self.path.read_text())
            self.data = data if data.get("version") == 1 else {}
        except (OSError, ValueError, AttributeError):
            self.data = {}
        self.data.update(version=1, backup_type="FULL_APPLICATION", location="LOCAL")
        self.data.setdefault("history", [])
        self.data.setdefault("backup", {"status": "NEVER_RUN"})
        self.data.setdefault("cleanup", {"status": "NEVER_RUN"})

    def write(self) -> None:
        self.data["updated_at"] = utcnow().isoformat()
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False, mode="w") as handle:
            temporary = Path(handle.name)
            try:
                os.fchmod(handle.fileno(), 0o640)
                json.dump(self.data, handle)
                handle.flush()
                os.fsync(handle.fileno())
                os.replace(temporary, self.path)
            finally:
                temporary.unlink(missing_ok=True)

    def start(self, kind: str) -> None:
        self.data[kind].update(status="RUNNING", attempted_at=utcnow().isoformat(), reason=None)
        if kind == "backup":
            self.data[kind].update(
                integrity=None, encrypted=None, size_bytes=None, duration_seconds=None
            )
        else:
            self.data[kind].update(removed_sets=None, reclaimed_bytes=None)
        self.write()

    def finish(self, kind: str, status: str, **values: Any) -> None:
        entry = self.data[kind]
        now = utcnow()
        entry.update(status=status, **values)
        if status in {"SUCCESS", "NOTHING_TO_DELETE"}:
            entry["succeeded_at"] = now.isoformat()
        if kind == "backup":
            entry["duration_seconds"] = round(
                (now - datetime.fromisoformat(entry["attempted_at"])).total_seconds()
            )
            self.data["history"] = [entry.copy(), *self.data["history"]][:HISTORY_LIMIT]
        self.write()


def next_schedule() -> str | None:
    timer = ["systemctl", "show", "techi-backup.timer"]
    now = utcnow()
    try:
        value = command([*timer, "-p", "NextElapseUSecRealtime", "--value"], capture=True)
        if value and value != "n/a":
            try:
                iso = command(["date", "-u", "-d", value, "+%Y-%m-%dT%H:%M:%SZ"], capture=True)
                if datetime.fromisoformat(iso.replace("Z", "+00:00")) > now:
                    return iso
            except (OpsError, ValueError):
                pass
        # While the service runs, systemd may withhold the next elapse. Only use
        # the daily recurrence if the active timer confirms this calendar.
        if command([*timer, "-p", "ActiveState", "--value"], capture=True) == "active":
            calendar = command([*timer, "-p", "TimersCalendar", "--value"], capture=True)
            if "*-*-* 03:00:00 UTC" in calendar:
                due = now.replace(hour=3, minute=0, second=0, microsecond=0)
                return (due if due > now else due + timedelta(days=1)).isoformat()
    except (OSError, OpsError):
        pass
    return None


@contextmanager
def interrupted() -> Iterator[None]:
    def stop(*_: object) -> None:
        raise InterruptedError

    previous = {signum: signal.signal(signum, stop) for signum in (signal.SIGTERM, signal.SIGINT)}
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


@contextmanager
def locked_directory(out: Path) -> Iterator[int]:
    import fcntl

    fd = os.open(out, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused("backup already running") from None
        yield fd
    finally:
        os.close(fd)


def run_full(ctl: Ctl, *, execute: bool) -> int:
    env = os.environ
    project = Path(env.get("TECHI_PROJECT_DIR", "/opt/techi"))
    env_file = Path(env.get("TECHI_ENV_FILE", str(project / "techi.env")))
    out = Path(env.get("TECHI_SEALED_DIR", "/var/backups/techi"))
    recipients = Path(env.get("TECHI_AGE_RECIPIENTS", "/etc/techi/backup/age-recipients.txt"))
    status_dir = Path(env.get("TECHI_BACKUP_STATUS_DIR", "/var/lib/techi-backup-status"))
    input_inventory = Path(env.get("TECHI_BACKUP_INVENTORY", "/etc/techi/backup/inventory.json"))
    stage = "preflight"
    if env.get("TECHI_OFFSITE_DIR") or env.get("TECHI_OFFSITE_MOUNT"):
        raise Refused("full local mode requires empty off-VM settings")
    if not execute:
        preflight(ctl, env, project, env_file, out, recipients, input_inventory)
        print("Full backup dry run passed capacity and inventory checks. Nothing was written.")
        return 0

    # The lock is shared with the existing local backup mode.
    with locked_directory(out) as directory:
        status = Status(status_dir)
        status.data["next_at"] = next_schedule()
        space = shutil.disk_usage(out)
        status.data.update(capacity_bytes=space.total, used_bytes=space.used)
        status.start("backup")
        try:
            with interrupted():
                staging, files, release, compose_files = preflight(
                    ctl, env, project, env_file, out, recipients, input_inventory
                )
                runtime = Path(env.get("TECHI_FULL_BACKUP_STAGING", str(staging)))
                require_private_dir(runtime, "full backup runtime staging")
                if runtime != staging:
                    require_tmpfs(runtime, "full backup runtime staging", ctl.mounts, False)
                    local_space(runtime, out, int(env["TECHI_LOCAL_MIN_STAGING_BYTES"]),
                                int(env["TECHI_LOCAL_MIN_FREE_BYTES"]), recipients)  # fmt: skip
                stage = "image-inventory"
                compose = ["docker", "compose", "--project-directory", str(project),
                           "--env-file", str(env_file)]  # fmt: skip
                for path in compose_files:
                    compose.extend(["-f", str(path)])
                compose.extend(["--profile", "backup"])
                for service, image in release["images"].items():
                    if service == "mt5" and "compose.onprem.mt5.yaml" not in {
                        p.name for p in compose_files
                    }:
                        continue  # separately operated gateway is checked during activation
                    if service == "backup":
                        continue  # backup job image is checked by resolved Compose config below
                    container = command([*compose, "ps", "-q", service], capture=True)
                    if not container or "\n" in container:
                        raise Refused("expected one active container per inventoried service")
                    if command(["docker", "inspect", "--format", "{{.Image}}", container],
                               capture=True) != image:  # fmt: skip
                        raise Refused("installed image differs from the recovery inventory")
                if "api" in release["images"]:
                    revision = command(
                        [
                            "docker",
                            "image",
                            "inspect",
                            "--format",
                            '{{index .Config.Labels "org.opencontainers.image.revision"}}',
                            release["images"]["api"],
                        ],
                        capture=True,
                    )
                    if revision != release["commit"]:
                        raise Refused("installed API commit differs from the recovery inventory")
                configuration = json.loads(command([*compose, "config", "--format", "json"],
                                                    capture=True))  # fmt: skip
                backup_image = configuration["services"]["backup"]["image"]
                if command(["docker", "image", "inspect", "--format", "{{.Id}}", backup_image],
                           capture=True) != release["images"]["backup"]:  # fmt: skip
                    raise Refused("backup job image differs from the recovery inventory")

                with tempfile.TemporaryDirectory(dir=runtime, prefix=".full-") as plain, \
                     tempfile.TemporaryDirectory(dir=out, prefix=".incoming-") as sealed:  # fmt: skip
                    work = Path(plain)
                    owner = staging.stat()
                    os.chown(work, owner.st_uid, owner.st_gid)
                    container_env = {**env, "TECHI_BACKUP_DIR": str(work)}
                    run = [*compose, "run", "--rm", "--no-deps", "--pull", "never"]
                    stage = "database-dump"
                    command([*run, "-e", "TECHI_FULL_BACKUP=1", "backup"], env=container_env)
                    stage = "state-snapshot"
                    command([*run, "state-snapshot"], env=container_env)
                    stage = "configuration"
                    archive_config(work, files, release, env_file, compose_files)
                    stage = "verification"
                    pending = Path(sealed) / "set"
                    pending.mkdir(mode=0o700)
                    result = ctl.seal(work, pending, recipients, full=True)
                    manifest_path = pending / result["manifest"]
                    ctl.verify(manifest_path)
                    manifest = load_set(manifest_path)
                    size = 0
                    for name in set_files(manifest, manifest_path.name):
                        with (pending / name).open("rb") as artifact:
                            os.fsync(artifact.fileno())
                            size += os.fstat(artifact.fileno()).st_size
                    dir_fd = os.open(pending, os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        os.fsync(dir_fd)
                    finally:
                        os.close(dir_fd)
                    stage = "publication"
                    target = out / manifest["stamp"]
                    if os.path.lexists(target):
                        raise Refused("backup destination already exists")
                    mount = Path(env["TECHI_BACKUP_VOLUME"])
                    if not os.path.samestat(os.fstat(directory), require_backup_mount(out, mount)):
                        raise Refused("local backup volume changed")
                    os.rename(f"{pending.parent.name}/set", target.name,
                              src_dir_fd=directory, dst_dir_fd=directory)  # fmt: skip
                    os.fsync(directory)
        except (OSError, OpsError, ValueError, TypeError, KeyError, tarfile.TarError):
            status.finish(
                "backup",
                "FAILED",
                reason=stage,
                integrity="FAILED" if stage == "verification" else None,
            )
            status.finish(
                "cleanup",
                "SKIPPED",
                reason="backup-failed",
                removed_sets=None,
                reclaimed_bytes=None,
            )
            print(f"techi-backup-run: FAILED step={stage}", file=sys.stderr)
            return 1

        status.data["next_at"] = next_schedule()
        status.finish("backup", "SUCCESS", integrity="VERIFIED", encrypted=True, size_bytes=size)
        return cleanup(ctl, status, out, apply=env.get("TECHI_BACKUP_PRUNE") == "1")


def preflight(
    ctl: Ctl,
    env: Mapping[str, str],
    project: Path,
    env_file: Path,
    out: Path,
    recipients: Path,
    input_inventory: Path,
) -> tuple[Path, dict[str, list[Path]], dict[str, Any], list[Path]]:
    volume = env.get("TECHI_BACKUP_VOLUME")
    if not volume:
        raise Refused("the local backup volume mount point must be configured")
    require_backup_mount(out, Path(volume))
    staging = Path(ctl.staging(env_file)["staging"])
    local_space(staging, out, int(env.get("TECHI_LOCAL_MIN_STAGING_BYTES", "0")),
                int(env.get("TECHI_LOCAL_MIN_FREE_BYTES", "0")), recipients)  # fmt: skip
    files, release = inventory(input_inventory)
    overlays = env.get("TECHI_COMPOSE_OVERLAYS", "").split()
    if not overlays or any(
        not re.fullmatch(r"compose\.[a-z0-9.-]+\.yaml", name) for name in overlays
    ):
        raise Refused("explicit production Compose overlays are required")
    compose = [checked_file(project / name) for name in ["compose.yaml", *overlays]]
    return staging, files, release, compose


def cleanup(ctl: Ctl, status: Status, out: Path, *, apply: bool) -> int:
    status.start("cleanup")
    try:
        plan = ctl.prune(out, 2, 5, apply, "PRUNE" if apply else None, offsite=True, full_only=True)
        usage = shutil.disk_usage(out)
        status.data.update(capacity_bytes=usage.total, used_bytes=usage.used,
                           retained_sets=plan["valid"] - len(plan.get("deleted", [])))  # fmt: skip
        removed = len(plan.get("deleted", []))
        if not apply:
            status.finish(
                "cleanup", "SKIPPED", reason="preview-only", removed_sets=0, reclaimed_bytes=0
            )
            print(f"Backup retention preview: {len(plan['would_delete'])} expired set(s)")
        else:
            status.finish("cleanup", "SUCCESS" if removed else "NOTHING_TO_DELETE",
                          removed_sets=removed, reclaimed_bytes=plan["reclaimed_bytes"])  # fmt: skip
    except (OSError, OpsError, ValueError, KeyError):
        status.finish("cleanup", "FAILED", reason="retention")
        print("techi-backup-run: FAILED step=retention", file=sys.stderr)
        return 1
    return 0
