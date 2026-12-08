"""Synthetic exercises of the host runner and its existing sealing and retention paths."""

from __future__ import annotations

import json
import os
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from deploy.techi_ops import backup, full_backup
from tests.markers import posix_only
from tests.test_backupctl import NOW, RECIPIENT, STAMP, fake_age, stage

pytestmark = posix_only


@pytest.fixture
def site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    root = tmp_path.resolve()
    staging = root / "staging"
    out = root / "out"
    status = root / "status"
    for path in (staging, out, status):
        path.mkdir(mode=0o700)
    config = root / "config.txt"
    config.write_text("synthetic settings\n")
    files = {name: [config] for name in full_backup.GROUPS}
    env_file = root / "techi.env"
    env_file.write_text(f"TECHI_BACKUP_DIR={staging}\n")
    compose = root / "compose.yaml"
    compose.write_text("services: {}\n")
    archive = root / "recovery.txt"
    archive.write_text("synthetic recovery instructions\n")
    releases = {"images": {}, "recovery_file": str(archive)}
    recipients = root / "recipients"
    recipients.write_text(RECIPIENT + "\n")
    age = Path(fake_age(root, name="age"))
    monkeypatch.setenv("PATH", f"{age.parent}:{os.environ['PATH']}")
    monkeypatch.setenv("TECHI_PROJECT_DIR", str(root))
    monkeypatch.setenv("TECHI_SEALED_DIR", str(out))
    monkeypatch.setenv("TECHI_BACKUP_STATUS_DIR", str(status))
    monkeypatch.setenv("TECHI_BACKUP_VOLUME", str(out))
    monkeypatch.setenv("TECHI_AGE_RECIPIENTS", str(recipients))
    monkeypatch.setenv("TECHI_BACKUP_PRUNE", "1")
    for name in ("DIR", "MOUNT", "ID", "FSTYPE"):
        monkeypatch.delenv(f"TECHI_OFFSITE_{name}", raising=False)
    monkeypatch.setattr(full_backup, "next_schedule", lambda: None)
    monkeypatch.setattr(full_backup, "require_backup_mount", lambda path, mount: path.stat())
    monkeypatch.setattr(full_backup, "preflight", lambda *_: (staging, files, releases, [compose]))
    return locals()


def stub_commands(site: dict[str, Any], monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    def command(args: list[str], *, capture: bool = False, env: Any = None) -> str:
        if "config" in args:
            return '{"services":{"backup":{"image":"fake"}}}'
        if args[:3] == ["docker", "image", "inspect"]:
            return "synthetic"
        if args[-1] == "backup":
            work = Path(env["TECHI_BACKUP_DIR"])
            stage(work)
            if mode != "missing":
                (work / "postgres-roles.sql").write_text("synthetic roles\n")
            if mode == "digest":
                (work / f"techi-{STAMP}.dump").write_text("bad bytes")
            if mode == "dump":
                raise backup.OpsError("the failure message must not be persisted")
        return ""

    site["releases"]["images"]["backup"] = "synthetic"
    monkeypatch.setattr(full_backup, "command", command)


@pytest.mark.parametrize(
    ("mode", "backup_status", "cleanup_status", "reason"),
    [
        ("none", "SUCCESS", "NOTHING_TO_DELETE", None),
        ("preview", "SUCCESS", "SKIPPED", None),
        ("missing", "FAILED", "SKIPPED", "configuration"),
        ("digest", "FAILED", "SKIPPED", "verification"),
        ("dump", "FAILED", "SKIPPED", "database-dump"),
        ("prune", "SUCCESS", "FAILED", None),
    ],
)
def test_full_backup_lifecycle(
    site: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    backup_status: str,
    cleanup_status: str,
    reason: str | None,
) -> None:
    stub_commands(site, monkeypatch, mode)
    if mode == "preview":
        monkeypatch.setenv("TECHI_BACKUP_PRUNE", "0")
    if mode == "prune":

        def fail(*args: Any, **kwargs: Any) -> Any:
            raise backup.OpsError("raw traceback detail")

        monkeypatch.setattr(backup.Ctl, "prune", fail)
    out, status, staging = (site[key] for key in ("out", "status", "staging"))
    previous = out / "legacy.dump.age"
    previous.write_text("existing")
    assert full_backup.run_full(backup.Ctl(now=NOW), execute=True) == (
        mode not in {"none", "preview"}
    )
    view = json.loads((status / "status.json").read_text())
    assert view["backup"]["status"] == backup_status
    assert view["backup"]["reason"] == reason
    assert view["cleanup"]["status"] == cleanup_status
    assert view["history"][0]["status"] == backup_status
    assert "traceback" not in (status / "status.json").read_text()
    assert [p.name for p in staging.iterdir()] == []
    assert previous.is_file()
    assert (out / STAMP).exists() == (backup_status == "SUCCESS")


def test_retention_keeps_two_complete_sets_and_leaves_legacy(
    site: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stub_commands(site, monkeypatch, "none")
    out = site["out"]
    assert full_backup.run_full(backup.Ctl(now=NOW), execute=True) == 0
    original = out / STAMP
    # Re-seal synthetic old sets with unique timestamps.
    for days in (9, 8, 7):
        old = NOW - timedelta(days=days)
        stamp = old.strftime("%Y%m%dT%H%M%SZ")
        staging = site["staging"]
        stage(staging, stamp=stamp)
        (staging / "postgres-roles.sql").write_text("synthetic roles")
        full_backup.archive_config(
            staging, site["files"], site["releases"], site["env_file"], [site["compose"]]
        )
        target = out / stamp
        target.mkdir(mode=0o700)
        backup.Ctl(now=old).seal(staging, target, site["recipients"], site["age"], full=True)
        (staging / "postgres-roles.sql").unlink()

    foreign = out / "20200101T000000Z"
    foreign.mkdir()
    (foreign / "rollback.zip").write_text("unrelated")
    retained = backup.Ctl(now=NOW).prune(out, 2, 5, True, "PRUNE", offsite=True, full_only=True)
    assert len(retained["deleted"]) == 2
    assert retained["reclaimed_bytes"] > 0
    assert foreign.is_dir() and original.is_dir()
    assert len(list(out.glob("*/techi-backup-*.manifest.json"))) == 2


def test_release_verification_requires_explicit_inventory(tmp_path: Path) -> None:
    descriptor = tmp_path.resolve() / "inventory.json"
    descriptor.write_text("{}")
    with pytest.raises(backup.Refused, match="invalid full backup inventory"):
        full_backup.verify_release(descriptor)


def test_release_archive_must_cover_all_image_ids(tmp_path: Path) -> None:
    import hashlib
    import io
    import tarfile

    root = tmp_path.resolve()
    source = root / "settings"
    source.write_text("synthetic configuration")
    archive = root / "images.tar"
    contents = {
        "config.json": b'{"synthetic":"image"}',
        "manifest.json": b'[{"Config":"config.json","RepoTags":[],"Layers":[]}]',
    }
    with tarfile.open(archive, "w") as bundle:
        for name, payload in contents.items():
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            bundle.addfile(info, io.BytesIO(payload))
    image_id = "sha256:" + hashlib.sha256(contents["config.json"]).hexdigest()
    images = dict.fromkeys(("api", "postgres", "proxy", "mt5", "backup"), image_id)
    image_digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    recovery = root / "recovery.json"
    definition = root / "inventory.json"

    def write_inventory() -> None:
        recovery.write_text(
            json.dumps({"archive": str(archive), "sha256": image_digest, "images": images})
        )
        definition.write_text(
            json.dumps(
                {
                    "files": {group: [str(source)] for group in full_backup.GROUPS},
                    "release": {
                        "version": "v0.1.0",
                        "commit": "a" * 40,
                        "images": images,
                        "recovery_file": str(recovery),
                    },
                }
            )
        )

    write_inventory()
    full_backup.verify_release(definition)
    images["api"] = "sha256:" + "e" * 64
    write_inventory()
    with pytest.raises(backup.Refused, match="lacks an inventoried image"):
        full_backup.verify_release(definition)


def test_next_backup_uses_only_the_confirmed_running_timer(monkeypatch: pytest.MonkeyPatch) -> None:
    values = {
        "NextElapseUSecRealtime": "n/a",
        "ActiveState": "active",
        "TimersCalendar": "OnCalendar={ OnCalendar=*-*-* 03:00:00 UTC }",
    }
    monkeypatch.setattr(full_backup, "utcnow", lambda: NOW)
    monkeypatch.setattr(full_backup, "command", lambda argv, *, capture: values[argv[-2]])
    assert full_backup.next_schedule() == (NOW.replace(hour=3) + timedelta(days=1)).isoformat()
    values["ActiveState"] = "inactive"
    assert full_backup.next_schedule() is None


def test_release_archive_accepts_digest_checked_oci_manifest(tmp_path: Path) -> None:
    import hashlib
    import io
    import tarfile

    config_id = "sha256:" + "a" * 64
    body = json.dumps({"config": {"digest": config_id}, "layers": []}).encode()
    image = hashlib.sha256(body).hexdigest()
    index = json.dumps({"manifests": [{"digest": f"sha256:{image}"}]}).encode()

    def verify_body(payload: bytes) -> set[str]:
        archive = tmp_path / "image.tar"
        with tarfile.open(archive, "w") as bundle:
            for name, data in {"index.json": index, f"blobs/sha256/{image}": payload}.items():
                member = tarfile.TarInfo(name)
                member.size = len(data)
                bundle.addfile(member, io.BytesIO(data))
        with tarfile.open(archive) as bundle:
            return full_backup.oci_image_ids(bundle, {config_id})

    assert verify_body(body) == {f"sha256:{image}"}
    with pytest.raises(backup.Refused, match="descriptor checksum differs"):
        verify_body(body + b" ")


OFFSITE_ID = "qnap-techi-0001"  # synthetic share identity


@pytest.fixture
def share(site: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A disposable stand-in for the mounted QNAP share (P0-08); the local set directory reports
    another device than the share, the mount table lists the share as nfs4."""
    root = site["root"]
    mount = root / "qnapbackup"
    target = mount / "techi"
    for path in (mount, target):
        path.mkdir(mode=0o700)
    marker = target / backup.OFFSITE_MARKER
    marker.write_text(OFFSITE_ID + "\n")
    marker.chmod(0o600)
    table = root / "mounts"
    table.write_text(f"tmpfs {root} tmpfs rw 0 0\nqnap.invalid:/techi {mount} nfs4 rw,soft 0 0\n")
    local_set = site["out"] / STAMP
    original_is_mount, original_stat = Path.is_mount, Path.stat
    state = {"mounted": True}

    def is_mount(path: Path) -> bool:
        return (state["mounted"] and path == mount) or original_is_mount(path)

    def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        info = original_stat(path, follow_symlinks=follow_symlinks)
        if path == local_set:
            fields = list(info)
            fields[2] += 1  # st_dev
            return os.stat_result(fields)
        return info

    monkeypatch.setattr(Path, "is_mount", is_mount)
    monkeypatch.setattr(Path, "stat", stat)
    monkeypatch.setenv("TECHI_OFFSITE_DIR", str(target))
    monkeypatch.setenv("TECHI_OFFSITE_MOUNT", str(mount))
    monkeypatch.setenv("TECHI_OFFSITE_ID", OFFSITE_ID)
    monkeypatch.setenv("TECHI_OFFSITE_FSTYPE", "nfs4")
    monkeypatch.setattr(full_backup, "DEFER_FILE", root / "no-deferral.json")
    return {
        "mount": mount,
        "target": target,
        "state": state,
        "ctl": backup.Ctl(now=NOW, mounts=table),
    }


def test_full_mode_ships_its_sealed_set_off_vm(site: dict[str, Any], share: dict[str, Any],
                                               monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    """The former defect: full mode refused any off-VM setting. It now ships the published set
    with the upload guarantees, and the dashboard still reads the status file."""
    from maq_api.routes.backup_status import read_status

    stub_commands(site, monkeypatch, "none")
    assert full_backup.run_full(share["ctl"], execute=True) == 0
    local, remote = site["out"] / STAMP, share["target"] / STAMP
    assert sorted(p.name for p in remote.iterdir()) == sorted(p.name for p in local.iterdir())
    for path in local.iterdir():
        assert (remote / path.name).read_bytes() == path.read_bytes()
    manifest = next(remote.glob("techi-backup-*.manifest.json"))
    assert backup.load_set(manifest)["backup_type"] == "full-application"
    assert share["ctl"].status(share["target"], 26, offsite=True, full_only=True)["fresh"]
    view = json.loads((site["status"] / "status.json").read_text())
    assert view["offsite"]["status"] == "SUCCESS" and view["offsite"]["stamp"] == STAMP
    assert view["cleanup"]["status"] == "NOTHING_TO_DELETE"
    shown = read_status(site["status"] / "status.json", full_backup.utcnow())
    assert shown.backup.status == "SUCCESS" and shown.cleanup.status == "NOTHING_TO_DELETE"


@pytest.mark.parametrize("deferred", [False, True])
def test_full_mode_off_vm_failure_is_fail_closed_and_keeps_the_local_set(
    site: dict[str, Any], share: dict[str, Any], monkeypatch: pytest.MonkeyPatch, deferred: bool
) -> None:
    from maq_api.routes.backup_status import read_status

    stub_commands(site, monkeypatch, "none")
    share["state"]["mounted"] = False
    if deferred:
        defer = site["root"] / "run"
        defer.mkdir(mode=0o700)
        monkeypatch.setattr(full_backup, "DEFER_FILE", defer / "offsite-deferred.json")
        backup.defer_offsite(defer / "offsite-deferred.json", 4, "QNAP firmware update",
                             full_backup.utcnow())  # fmt: skip
    assert full_backup.run_full(share["ctl"], execute=True) == (0 if deferred else 1)
    assert (site["out"] / STAMP).is_dir()  # the local set is published and verified
    backup.Ctl().verify(next((site["out"] / STAMP).glob("*.manifest.json")))
    assert [p.name for p in share["target"].iterdir()] == [backup.OFFSITE_MARKER]
    view = json.loads((site["status"] / "status.json").read_text())
    assert view["backup"]["status"] == "SUCCESS"
    assert view["offsite"]["status"] == ("DEFERRED" if deferred else "FAILED")
    assert view["offsite"]["reason"] == "offsite-unavailable"
    assert view["cleanup"]["status"] == "SKIPPED"  # no local set is thinned out meanwhile
    assert view["cleanup"]["cause"] == ("offsite-deferred" if deferred else "offsite-failed")
    assert view["cleanup"]["reason"] == (None if deferred else "backup-failed")
    assert view["cleanup"]["attempted_at"]
    assert (
        read_status(site["status"] / "status.json", full_backup.utcnow()).cleanup.status
        == "SKIPPED"
    )


def test_full_mode_dry_run_checks_the_off_vm_identity(site: dict[str, Any], share: dict[str, Any],
                                                      monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    assert full_backup.run_full(share["ctl"], execute=False) == 0
    monkeypatch.setenv("TECHI_OFFSITE_ID", "another-share-0002")
    with pytest.raises(backup.Refused, match="different share"):
        full_backup.run_full(share["ctl"], execute=False)
    monkeypatch.delenv("TECHI_OFFSITE_DIR")
    with pytest.raises(backup.Refused, match="without TECHI_OFFSITE_DIR"):
        full_backup.run_full(share["ctl"], execute=False)


def _defer(site: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    defer = site["root"] / "run"
    defer.mkdir(mode=0o700)
    monkeypatch.setattr(full_backup, "DEFER_FILE", defer / "offsite-deferred.json")
    backup.defer_offsite(defer / "offsite-deferred.json", 4, "QNAP firmware update",
                         full_backup.utcnow())  # fmt: skip


@pytest.mark.parametrize("failure", ["integrity", "interrupted"])
def test_full_mode_deferral_never_covers_integrity_or_interruption(
    site: dict[str, Any], share: dict[str, Any], monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """QA L2: only a refused share can be deferred; a hash mismatch or SIGTERM always fails."""
    import shutil

    from maq_api.routes.backup_status import read_status

    stub_commands(site, monkeypatch, "none")
    _defer(site, monkeypatch)
    original = shutil.copyfileobj

    def broken(reader: Any, writer: Any) -> None:
        if failure == "interrupted":
            raise InterruptedError  # what the SIGTERM handler raises inside the upload
        original(reader, writer)
        writer.write(b"x")

    monkeypatch.setattr(shutil, "copyfileobj", broken)
    started = full_backup.utcnow()
    assert full_backup.run_full(share["ctl"], execute=True) == 1
    view = json.loads((site["status"] / "status.json").read_text())
    assert view["offsite"]["status"] == "FAILED"
    assert view["offsite"]["reason"] == "offsite-transfer"
    assert [p.name for p in share["target"].iterdir()] == [backup.OFFSITE_MARKER]
    cleanup = view["cleanup"]
    assert cleanup["status"] == "SKIPPED" and cleanup["reason"] == "backup-failed"  # QA L5
    assert cleanup["cause"] == "offsite-failed"
    assert full_backup.datetime.fromisoformat(cleanup["attempted_at"]) >= started
    shown = read_status(site["status"] / "status.json", full_backup.utcnow())
    assert shown.cleanup.status == "SKIPPED" and shown.cleanup.reason == "backup-failed"
