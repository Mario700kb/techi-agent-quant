"""R5-B5: techi-backupctl seals, verifies, ships and prunes backups without ever losing one.

``age`` is not approved yet (D-06), so these tests use a stand-in that implements the same
command line; the real-age test runs only where ``age`` is installed.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from deploy.techi_ops import backup
from deploy.techi_ops.backup import Ctl
from deploy.techi_ops.common import Blocked, OpsError, Refused, Result, run_command
from tests.markers import POSIX, posix_only

STAMP = "20261116T030000Z"
NOW = datetime(2026, 11, 16, 4, 0, tzinfo=UTC)
RECIPIENT = "age1" + "q" * 58
IDENTITY = "AGE-SECRET-KEY-1FAKEIDENTITYFORTESTSONLY"  # gitleaks:allow (synthetic)

FAKE_AGE = r"""#!PYTHON
import sys
args = sys.argv[1:]
if args == ["--version"]:
    print("v1.2.1-fake"); sys.exit(0)
out = args[args.index("-o") + 1]
src = args[-1]
data = open(src, "rb").read()
if "-e" in args:
    open(out, "wb").write(b"age-encryption.org/v1\n" + HEADER + MODE(data))
elif "-d" in args:
    identity = open(args[args.index("-i") + 1]).read()
    if "AGE-SECRET-KEY-1FAKE" not in identity or not data.startswith(b"age-encryption.org/v1\n"):
        sys.exit(1)
    body = data[len(b"age-encryption.org/v1\n"):]
    body = body.split(b"\n--- fakemac\n", 1)[1] if b"\n--- fakemac\n" in body else body
    open(out, "wb").write(body[::-1])
"""


def via_python(args: list[str] | tuple[str, ...]) -> Result:
    """Run the test's fake age through this interpreter (portable: no shebang, no exec bit)."""
    args = list(args)
    if Path(args[0]).name in ("fake-age", "broken-age"):
        args = [sys.executable, *args]
    return run_command(args)


_MOUNTS: dict[str, Path] = {}  # the fixture's synthetic mount table (pytest's tmp root = tmpfs)


def make_ctl(**kwargs: object) -> Ctl:
    kwargs.setdefault("mounts", _MOUNTS.get("path", Path("/nonexistent/mounts")))
    return Ctl(run=via_python, **kwargs)  # type: ignore[arg-type]


def private(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


GOOD_HEADER = 'b"-> X25519 fakestanza\\nZmFrZQ\\n--- fakemac\\n"'


def fake_age(tmp_path: Path, mode: str = "data[::-1]", header: str = GOOD_HEADER,
             name: str = "fake-age") -> str:  # fmt: skip
    path = tmp_path / name
    path.write_text(FAKE_AGE.replace("#!PYTHON", f"#!{sys.executable}")
                    .replace("MODE(data)", mode).replace("HEADER", header))  # fmt: skip
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


def stage(staging: Path, stamp: str = STAMP, with_state: bool = True) -> None:
    dump = staging / f"techi-{stamp}.dump"
    dump.write_bytes(b"PGDMP" + os.urandom(2048))
    (staging / f"{dump.name}.sha256").write_text(
        f"{hashlib.sha256(dump.read_bytes()).hexdigest()}  {dump.name}\n")  # fmt: skip
    (staging / f"techi-{stamp}.anchor").write_text("42 " + "ab" * 32 + "\n")
    if with_state:
        tar = staging / f"techi-state-{stamp}.tar"
        tar.write_bytes(os.urandom(1024))
        (staging / f"{tar.name}.sha256").write_text(
            f"{hashlib.sha256(tar.read_bytes()).hexdigest()}  {tar.name}\n")  # fmt: skip


@pytest.fixture
def env(tmp_path: Path) -> dict[str, Path | str]:
    staging, out = private(tmp_path / "staging"), private(tmp_path / "backups")
    recipients = tmp_path / "recipients.txt"
    recipients.write_text(f"# operator offline key\n{RECIPIENT}\n")
    recipients.chmod(0o644)
    keys = private(tmp_path / "offline")
    identity = keys / "identity.txt"
    identity.write_text(IDENTITY + "\n")
    identity.chmod(0o600)
    stage(staging)
    mounts = tmp_path / "mounts"
    mounts.write_text(f"tmpfs {tmp_path.resolve()} tmpfs rw 0 0\n/dev/disk1 / apfs rw 0 0\n")
    _MOUNTS["path"] = mounts
    return {"mounts": mounts, "staging": staging, "out": out, "recipients": recipients, "identity": identity,
            "age": fake_age(tmp_path), "tmp": tmp_path}  # fmt: skip


def seal(env: dict, ctl: Ctl | None = None) -> dict:
    return (ctl or make_ctl(now=NOW)).seal(
        env["staging"], env["out"], env["recipients"], env["age"]
    )


OFFSITE_ID = "qnap-techi-0001"  # synthetic share identity (not a secret)


def mark_share(env: dict, mount: Path, directory: Path | None = None) -> Path:
    """List ``mount`` as an NFS mount in the fixture's mount table and write the identity marker."""
    directory = directory or mount
    with env["mounts"].open("a") as table:
        table.write(f"qnap.invalid:/techi {mount.resolve()} nfs4 rw,soft 0 0\n")
    marker = directory / backup.OFFSITE_MARKER
    marker.write_text(OFFSITE_ID + "\n")
    marker.chmod(0o600)
    return marker


@pytest.fixture
def share(env: dict, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """A disposable stand-in for the mounted QNAP share: ``mount`` counts as a mount point, the
    local backup directory reports another device, ``target`` is the 0700 off-VM directory."""
    mount = private(env["tmp"] / "qnapbackup").resolve()
    target = private(mount / "techi")
    mark_share(env, mount, target)
    original_is_mount, original_stat = Path.is_mount, Path.stat
    local = Path(env["out"])
    state = {"mounted": True}

    def is_mount(path: Path) -> bool:
        return (state["mounted"] and path == mount) or original_is_mount(path)

    def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        info = original_stat(path, follow_symlinks=follow_symlinks)
        if path == local:
            fields = list(info)
            fields[2] += 1  # st_dev: the local disk is another filesystem than the share
            return os.stat_result(fields)
        return info

    monkeypatch.setattr(Path, "is_mount", is_mount)
    monkeypatch.setattr(Path, "stat", stat)
    return {"mount": mount, "target": target, "state": state}  # type: ignore[dict-item]


def test_local_backup_seals_compressed_configuration(env: dict) -> None:
    import tarfile

    config = env["tmp"] / "techi.env"
    config.write_text("TECHI_EXAMPLE=synthetic\n")
    ctl = make_ctl(now=NOW)
    with pytest.raises(Refused, match="configuration archive"):
        ctl.seal(env["staging"], env["out"], env["recipients"], env["age"], local_policy=True)

    backup.archive_local_config(env["staging"], config, env["mounts"])
    result = ctl.seal(env["staging"], env["out"], env["recipients"], env["age"], local_policy=True)
    assert result["entries"] == 3
    restored = env["tmp"] / "restore"
    restored.mkdir(mode=0o700)
    ctl.decrypt(env["out"] / result["manifest"], env["identity"], restored, env["age"])
    with tarfile.open(restored / f"techi-config-{STAMP}.tar.gz", "r:gz") as archive:
        assert archive.getnames() == ["techi.env"]
        content = archive.extractfile("techi.env")
        assert content is not None and content.read() == b"TECHI_EXAMPLE=synthetic\n"


def test_local_backup_refuses_insufficient_space(env: dict) -> None:
    with pytest.raises(Refused, match="insufficient local backup space"):
        backup.local_space(env["staging"], env["out"], 1, 10**30, env["recipients"])


class TestSeal:
    def test_seal_encrypts_manifests_and_clears_staging(self, env: dict) -> None:
        result = seal(env)
        out = env["out"]
        manifest = json.loads((out / result["manifest"]).read_text())
        assert manifest["stamp"] == STAMP and len(manifest["entries"]) == 2
        for entry in manifest["entries"]:
            data = (out / entry["ciphertext"]).read_bytes()
            assert data.startswith(backup.AGE_HEADER) and b"PGDMP" not in data[:64]
            assert not POSIX or oct((out / entry["ciphertext"]).stat().st_mode & 0o777) == "0o600"
        assert manifest["anchor"] == "42 " + "ab" * 32
        assert (out / manifest["anchor_file"]).is_file()
        assert manifest["recipients"][0].startswith("sha256:")
        assert RECIPIENT not in json.dumps(manifest)  # fingerprint only
        assert list(env["staging"].iterdir()) == []  # no plaintext left behind
        assert not any(p.suffix in (".dump", ".tar") for p in out.iterdir())

    def test_private_key_on_the_host_is_refused(self, env: dict) -> None:
        env["recipients"].write_text(f"{RECIPIENT}\n{IDENTITY}\n")
        with pytest.raises(Refused, match="private age key"):
            seal(env)
        assert len(list(env["staging"].iterdir())) == 5  # untouched

    @pytest.mark.parametrize("content", ["", "# nothing\n", "not-a-key\n", "age1short\n"])
    def test_bad_recipients_are_refused(self, env: dict, content: str) -> None:
        env["recipients"].write_text(content)
        with pytest.raises(Refused):
            seal(env)

    @posix_only
    def test_world_writable_recipients_are_refused(self, env: dict) -> None:
        env["recipients"].chmod(0o666)
        with pytest.raises(Refused, match="writable"):
            seal(env)

    def test_staged_checksum_mismatch_is_refused(self, env: dict) -> None:
        dump = next(env["staging"].glob("*.dump"))
        dump.write_bytes(dump.read_bytes() + b"x")
        with pytest.raises(Refused, match="checksum mismatch"):
            seal(env)
        assert list(env["out"].iterdir()) == []

    def test_missing_anchor_is_refused(self, env: dict) -> None:
        next(env["staging"].glob("*.anchor")).unlink()
        with pytest.raises(Refused, match="anchor"):
            seal(env)

    def test_two_dumps_are_refused(self, env: dict) -> None:
        stage(env["staging"], "20261116T020000Z", with_state=False)
        with pytest.raises(Refused, match="exactly one"):
            seal(env)

    @posix_only
    def test_public_directories_are_refused(self, env: dict) -> None:
        env["out"].chmod(0o755)
        with pytest.raises(Refused, match="group/other"):
            seal(env)

    def test_missing_age_is_blocked_and_changes_nothing(self, env: dict,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
        monkeypatch.setattr(shutil, "which", lambda _name: None)
        before = sorted(p.name for p in env["staging"].iterdir())
        with pytest.raises(Blocked, match="D-06"):
            env["age"] = None
            seal(env)
        assert sorted(p.name for p in env["staging"].iterdir()) == before
        assert list(env["out"].iterdir()) == []

    @pytest.mark.parametrize(
        ("mode", "header", "reason"),
        [("data", GOOD_HEADER, "plaintext visible"),        # stanzas, then the plaintext
         ("data[::-1]", "b''", "no recipient stanza"),       # a bare header
         ("data[::-1]", 'b"-> X25519 x\\n"', "no header MAC")],
    )  # fmt: skip
    def test_an_age_that_does_not_encrypt_is_caught(self, env: dict, mode: str, header: str,
                                                    reason: str) -> None:  # fmt: skip
        env["age"] = fake_age(env["tmp"], mode=mode, header=header, name="broken-age")
        dump = next(env["staging"].glob("*.dump"))
        original = dump.read_bytes()
        with pytest.raises(OpsError, match=reason):
            seal(env)
        assert dump.read_bytes() == original and list(env["out"].iterdir()) == []

    def test_an_existing_set_is_never_overwritten(self, env: dict) -> None:
        seal(env)
        stage(env["staging"])
        with pytest.raises(Refused, match="already exists"):
            seal(env)


class TestVerifyAndDecrypt:
    def test_verify_and_decrypt_round_trip(self, env: dict) -> None:
        dump = next(env["staging"].glob("*.dump"))
        original = dump.read_bytes()
        result = seal(env)
        manifest = env["out"] / result["manifest"]
        ctl = make_ctl(now=NOW)
        assert ctl.verify(manifest)["decrypted"] is False
        work = private(env["tmp"] / "work")
        assert ctl.verify(manifest, env["identity"], env["age"], work)["decrypted"] is True
        assert list(work.iterdir()) == []  # nothing left behind
        with pytest.raises(Refused, match="--work-dir"):
            ctl.verify(manifest, env["identity"], env["age"])
        restore = private(env["tmp"] / "restore")
        done = ctl.decrypt(manifest, env["identity"], restore, env["age"])
        assert (restore / dump.name).read_bytes() == original
        assert sorted(done["decrypted"]) == sorted([dump.name, f"techi-state-{STAMP}.tar"])
        assert (restore / f"techi-{STAMP}.anchor").read_text().strip() == done["anchor"]
        assert (restore / f"{dump.name}.sha256").is_file()  # ready for restore.sh
        with pytest.raises(Refused, match="already exists"):
            ctl.decrypt(manifest, env["identity"], restore, env["age"])

    def test_tampering_is_detected(self, env: dict) -> None:
        result = seal(env)
        manifest_path = env["out"] / result["manifest"]
        manifest = json.loads(manifest_path.read_text())
        target = env["out"] / manifest["entries"][0]["ciphertext"]
        target.write_bytes(target.read_bytes() + b"x")
        with pytest.raises(OpsError, match="SHA-256 mismatch"):
            make_ctl().verify(manifest_path)

    def test_anchor_file_must_match(self, env: dict) -> None:
        result = seal(env)
        (env["out"] / f"techi-{STAMP}.anchor").chmod(0o600)
        (env["out"] / f"techi-{STAMP}.anchor").write_text("43 cafe\n")
        with pytest.raises(OpsError, match="anchor"):
            make_ctl().verify(env["out"] / result["manifest"])

    def test_second_plaintext_checksum_failure_leaves_restore_empty(self, env: dict) -> None:
        result = seal(env)
        manifest_path = env["out"] / result["manifest"]
        manifest = json.loads(manifest_path.read_text())
        manifest["entries"][1]["plaintext_sha256"] = "0" * 64
        manifest_path.write_text(json.dumps(manifest))
        restore = private(env["tmp"] / "restore")

        with pytest.raises(OpsError, match="recorded SHA-256"):
            make_ctl().decrypt(manifest_path, env["identity"], restore, env["age"])

        assert list(restore.iterdir()) == []

    def test_wrong_identity_fails(self, env: dict) -> None:
        result = seal(env)
        env["identity"].write_text("AGE-SECRET-KEY-1SOMEONEELSE\n")
        with pytest.raises(OpsError, match="age failed"):
            make_ctl().decrypt(env["out"] / result["manifest"], env["identity"],
                          private(env["tmp"] / "r"), env["age"])  # fmt: skip

    @posix_only
    def test_decrypt_needs_private_directories(self, env: dict) -> None:
        result = seal(env)
        public = env["tmp"] / "public"
        public.mkdir()
        public.chmod(0o755)
        with pytest.raises(Refused, match="group/other"):
            make_ctl().decrypt(env["out"] / result["manifest"], env["identity"], public, env["age"])

    def test_manifest_with_unsafe_names_is_refused(self, env: dict) -> None:
        result = seal(env)
        path = env["out"] / result["manifest"]
        manifest = json.loads(path.read_text())
        manifest["entries"][0]["ciphertext"] = "../../etc/passwd"
        path.chmod(0o600)
        path.write_text(json.dumps(manifest))
        with pytest.raises(OpsError, match="unsafe"):
            make_ctl().verify(path)


class TestUpload:
    def test_local_dir_upload_is_verified_and_never_overwrites(self, env: dict) -> None:
        result = seal(env)
        target = private(env["tmp"] / "offsite")
        shipped = make_ctl().upload(env["out"] / result["manifest"], "local-dir", target)
        assert len(shipped["files"]) == 4
        for name in shipped["files"]:
            assert (target / STAMP / name).read_bytes() == (env["out"] / name).read_bytes()
        with pytest.raises(FileExistsError):
            make_ctl().upload(env["out"] / result["manifest"], "local-dir", target)

    def test_failed_transfer_does_not_publish_and_can_retry(
        self, env: dict, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        result = seal(env)
        source = env["out"] / result["manifest"]
        target = private(env["tmp"] / "offsite")
        ctl = make_ctl()

        def interrupted(reader: object, writer: object) -> None:
            assert not (target / STAMP).exists()
            raise OSError("synthetic transfer failure")

        with monkeypatch.context() as patch:
            patch.setattr(shutil, "copyfileobj", interrupted)
            with pytest.raises(OSError, match="transfer failure"):
                ctl.upload(source, "local-dir", target)

        assert list(target.iterdir()) == []
        assert ctl.verify(source)["entries"] == 2
        ctl.upload(source, "local-dir", target)
        assert ctl.verify(target / STAMP / source.name)["entries"] == 2

    def test_mount_guard_refuses_unmounted_directory(
        self, env: dict, capsys: pytest.CaptureFixture[str]
    ) -> None:
        result = seal(env)
        target = private(env["tmp"] / "offsite")
        manifest = env["out"] / result["manifest"]
        assert (
            backup.main(
                [
                    "upload",
                    "--manifest",
                    str(manifest),
                    "--backend",
                    "local-dir",
                    "--target",
                    str(target),
                    "--mount",
                    str(target),
                    "--expect-id",
                    OFFSITE_ID,
                ],
                make_ctl(),
            )
            == 2
        )
        assert "configured off-VM mount is unavailable" in capsys.readouterr().err
        assert list(target.iterdir()) == []

    @posix_only
    def test_upload_rechecks_the_mount_before_publication(
        self, env: dict, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        result = seal(env)
        target = private(env["tmp"] / "offsite")
        source = env["out"]
        original_stat = Path.stat
        mount_checks = 0

        def source_on_another_device(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            info = original_stat(path, follow_symlinks=follow_symlinks)
            if path == source:
                fields = list(info)
                fields[2] += 1  # st_dev
                return os.stat_result(fields)
            return info

        def disappearing_mount(directory: Path, _mount: Path) -> os.stat_result:
            nonlocal mount_checks
            mount_checks += 1
            if mount_checks > 1:
                raise Refused("configured off-VM mount is unavailable")
            return original_stat(directory)

        monkeypatch.setattr(Path, "stat", source_on_another_device)
        monkeypatch.setattr(backup, "require_backup_mount", disappearing_mount)
        mark_share(env, target)
        manifest = source / result["manifest"]

        with pytest.raises(Refused, match="off-VM mount is unavailable"):
            make_ctl().upload(manifest, "local-dir", target, target, expected_id=OFFSITE_ID)

        assert mount_checks == 2  # the first check before copying, the second before the rename
        assert [p.name for p in target.iterdir()] == [backup.OFFSITE_MARKER]

    def test_s3_is_blocked(self, env: dict) -> None:
        result = seal(env)
        with pytest.raises(Blocked, match="no S3 client is approved"):
            make_ctl().upload(env["out"] / result["manifest"], "s3", None)


class TestRetentionAndStatus:
    def make_sets(self, env: dict, hours_ago: list[int]) -> list[str]:
        for staged in env["staging"].iterdir():  # the fixture's own synthetic set
            staged.unlink()
        stamps = []
        for hours in hours_ago:
            stamp = (NOW - timedelta(hours=hours)).strftime("%Y%m%dT%H%M%SZ")
            stage(env["staging"], stamp)
            seal(env)
            stamps.append(stamp)
        return stamps

    def test_prune_is_a_dry_run_by_default_and_keeps_the_newest(self, env: dict) -> None:
        stamps = self.make_sets(env, [24 * 30, 24 * 20, 24 * 3, 2, 1])
        ctl = make_ctl(now=NOW)
        plan = ctl.prune(env["out"], keep_last=2, keep_days=7)
        assert plan["dry_run"] is True
        assert [s["set"] for s in plan["would_delete"]] == stamps[:2]
        assert len(list(env["out"].glob("*.manifest.json"))) == 5  # nothing deleted
        with pytest.raises(Refused, match="--confirm PRUNE"):
            ctl.prune(env["out"], keep_last=2, keep_days=7, apply=True)
        done = ctl.prune(env["out"], keep_last=2, keep_days=7, apply=True, confirm="PRUNE")
        assert [s["set"] for s in done["deleted"]] == stamps[:2]
        left = sorted(p.name for p in env["out"].glob("*.manifest.json"))
        assert left == [f"techi-backup-{s}.manifest.json" for s in stamps[2:]]
        for stamp in stamps[2:]:
            make_ctl().verify(env["out"] / f"techi-backup-{stamp}.manifest.json")

    def test_keep_last_protects_old_sets(self, env: dict) -> None:
        self.make_sets(env, [24 * 40, 24 * 30])
        plan = make_ctl(now=NOW).prune(env["out"], keep_last=2, keep_days=1)
        assert plan["would_delete"] == []

    @pytest.mark.parametrize(("last", "days"), [(1, 7), (0, 7), (2, 0)])
    def test_retention_floor(self, env: dict, last: int, days: int) -> None:
        with pytest.raises(Refused):
            make_ctl(now=NOW).prune(env["out"], keep_last=last, keep_days=days)

    def test_status_fresh_stale_missing_and_tampered(self, env: dict) -> None:
        empty = private(env["tmp"] / "empty")
        assert make_ctl(now=NOW).status(empty, 7)["fresh"] is False
        self.make_sets(env, [2])
        assert make_ctl(now=NOW).status(env["out"], 7)["fresh"] is True
        assert make_ctl(now=NOW + timedelta(hours=10)).status(env["out"], 7)["fresh"] is False
        cipher = next(env["out"].glob("*.age"))
        cipher.write_bytes(b"age-encryption.org/v1\nbroken")
        report = make_ctl(now=NOW).status(env["out"], 7)
        assert report["fresh"] is False and report["intact"] is False

    def test_offsite_retention_keeps_verified_sets_and_incomplete_copies(self, env: dict) -> None:
        oldest, *kept = self.make_sets(env, [24 * 40, 24 * 20, 1])
        ctl = make_ctl(now=NOW)
        target = private(env["tmp"] / "offsite")
        for manifest in env["out"].glob("*.manifest.json"):
            ctl.upload(manifest, "local-dir", target)
        assert ctl.status(target, 7, offsite=True)["fresh"]

        incomplete = (NOW - timedelta(minutes=10)).strftime("%Y%m%dT%H%M%SZ")
        private(target / incomplete)
        assert ctl.status(target, 7, offsite=True)["detail"] == "newest set fails verification"
        plan = ctl.prune(target, keep_last=2, keep_days=14, offsite=True)
        assert [row["set"] for row in plan["would_delete"]] == [oldest]
        assert [row["set"] for row in plan["invalid_kept"]] == [incomplete]
        assert (target / oldest).is_dir()

        report = ctl.prune(
            target, keep_last=2, keep_days=14, apply=True, confirm="PRUNE", offsite=True
        )
        assert [row["set"] for row in report["deleted"]] == [oldest]
        assert {entry.name for entry in target.iterdir()} == {incomplete, *kept}
        assert (env["out"] / f"techi-backup-{oldest}.manifest.json").is_file()


class TestCli:
    def test_exit_codes(self, env: dict, capsys: pytest.CaptureFixture[str],
                        monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
        args = ["seal", "--staging", str(env["staging"]), "--out", str(env["out"]),
                "--recipients", str(env["recipients"])]  # fmt: skip
        monkeypatch.setattr(shutil, "which", lambda _name: None)
        assert backup.main(args) == 3  # BLOCKED: no age
        assert "BLOCKED" in capsys.readouterr().err
        assert backup.main([*args, "--age", env["age"]], make_ctl(now=NOW)) == 0
        assert backup.main(["status", "--dir", str(env["out"])], make_ctl(now=NOW)) == 0
        manifest = next(env["out"].glob("*.manifest.json"))
        assert backup.main(["upload", "--manifest", str(manifest), "--backend", "s3"]) == 3
        assert backup.main(["prune", "--dir", str(env["out"]), "--keep-last", "1"]) == 2

    def test_entry_point_runs_with_system_python(self, env: dict) -> None:
        import subprocess

        script = Path(__file__).resolve().parents[1] / "deploy" / "bin" / "techi-backupctl"
        result = subprocess.run([sys.executable, "-I", str(script), "status", "--dir",
                                 str(env["out"])], capture_output=True, text=True, check=False)  # fmt: skip
        assert result.returncode == 1 and json.loads(result.stdout)["sets"] == 0


@pytest.mark.skipif(shutil.which("age") is None,
                    reason="age is not installed (BLOCKED: D-06 approval pending)")  # fmt: skip
def test_with_real_age(env: dict) -> None:  # pragma: no cover - needs the approved binary
    import subprocess

    identity = env["identity"]
    subprocess.run(["age-keygen", "-o", str(identity.with_name("real.txt"))], check=True,
                   capture_output=True)  # fmt: skip
    real = identity.with_name("real.txt")
    public = next(ln.split(": ")[1] for ln in real.read_text().splitlines() if "public key" in ln)
    env["recipients"].write_text(public + "\n")
    env["age"] = shutil.which("age")
    result = seal(env)
    restore = private(env["tmp"] / "restore")
    make_ctl().decrypt(env["out"] / result["manifest"], real, restore, env["age"])


class TestR5DHardening:
    """R5-D P1-2 / P2-2 / P2-4 / P2-5."""

    def sets(self, env: dict, hours_ago: list[int]) -> list[str]:
        for staged in env["staging"].iterdir():
            staged.unlink()
        stamps = []
        for hours in hours_ago:
            stamp = (NOW - timedelta(hours=hours)).strftime("%Y%m%dT%H%M%SZ")
            stage(env["staging"], stamp)
            seal(env)
            stamps.append(stamp)
        return stamps

    def corrupt(self, env: dict, stamp: str) -> None:
        manifest = json.loads((env["out"] / f"techi-backup-{stamp}.manifest.json").read_text())
        target = env["out"] / manifest["entries"][0]["ciphertext"]
        target.chmod(0o600)
        target.write_bytes(b"garbage")

    def test_corrupt_recent_sets_never_cost_the_only_valid_one(self, env: dict) -> None:
        stamps = self.sets(env, [24 * 30, 3, 2, 1])
        for stamp in stamps[1:]:
            self.corrupt(env, stamp)
        ctl = make_ctl(now=NOW)
        plan = ctl.prune(env["out"], keep_last=2, keep_days=1)
        assert plan["valid"] == 1 and plan["would_delete"] == []
        assert sorted(i["set"] for i in plan["invalid_kept"]) == sorted(stamps[1:])
        done = ctl.prune(env["out"], keep_last=2, keep_days=1, apply=True, confirm="PRUNE")
        assert done["deleted"] == []
        assert len(list(env["out"].glob("*.manifest.json"))) == 4  # invalid sets kept too
        make_ctl().verify(env["out"] / f"techi-backup-{stamps[0]}.manifest.json")

    def test_only_valid_sets_count_towards_keep_last(self, env: dict) -> None:
        stamps = self.sets(env, [24 * 40, 24 * 30, 24 * 20, 2, 1])
        for stamp in stamps[3:]:
            self.corrupt(env, stamp)  # the two newest are broken
        plan = make_ctl(now=NOW).prune(env["out"], keep_last=2, keep_days=7)
        # valid: 40 d, 30 d, 20 d -> keep the newest two VALID (30 d, 20 d); only 40 d goes
        assert [p["set"] for p in plan["would_delete"]] == [stamps[0]]

    def test_a_manifest_cannot_reach_another_sets_files(self, env: dict) -> None:
        stamps = self.sets(env, [24 * 30, 24 * 20, 2, 1])
        victim = json.loads((env["out"] / f"techi-backup-{stamps[3]}.manifest.json").read_text())
        rogue_path = env["out"] / f"techi-backup-{stamps[0]}.manifest.json"
        rogue = json.loads(rogue_path.read_text())
        rogue["entries"].append(victim["entries"][0])  # claims the newest set's dump
        rogue_path.chmod(0o600)
        rogue_path.write_text(json.dumps(rogue))
        with pytest.raises(OpsError, match="foreign"):
            backup.load_set(rogue_path)
        done = make_ctl(now=NOW).prune(env["out"], keep_last=2, keep_days=1, apply=True,
                                       confirm="PRUNE")  # fmt: skip
        assert stamps[0] in [i["set"] for i in done["invalid_kept"]]
        assert (env["out"] / victim["entries"][0]["ciphertext"]).is_file()
        make_ctl().verify(env["out"] / f"techi-backup-{stamps[3]}.manifest.json")

    @pytest.mark.parametrize("change", ["anchor", "extra", "state_window", "ciphertext_name"])
    def test_set_names_are_bound_to_the_stamp(self, env: dict, change: str) -> None:
        result = seal(env)
        path = env["out"] / result["manifest"]
        manifest = json.loads(path.read_text())
        if change == "anchor":
            manifest["anchor_file"] = "techi-20200101T000000Z.anchor"
        elif change == "extra":
            manifest["entries"].append(dict(manifest["entries"][0]))
        elif change == "state_window":
            state = next(e for e in manifest["entries"] if e["payload"].startswith("techi-state"))
            state["payload"] = "techi-state-20261117T000000Z.tar"
            state["ciphertext"] = state["payload"] + ".age"
        else:
            manifest["entries"][0]["ciphertext"] = "techi-x.dump.age"
        path.chmod(0o600)
        path.write_text(json.dumps(manifest))
        with pytest.raises(OpsError):
            backup.load_set(path)

    @posix_only
    def test_symlinked_set_member_is_invalid(self, env: dict) -> None:
        result = seal(env)
        path = env["out"] / result["manifest"]
        anchor = env["out"] / f"techi-{STAMP}.anchor"
        elsewhere = env["tmp"] / "elsewhere.anchor"
        elsewhere.write_text(anchor.read_text())
        anchor.unlink()
        os.symlink(elsewhere, anchor)
        with pytest.raises(OpsError, match="not a regular file"):
            make_ctl().verify(path)

    def test_upload_refuses_a_plaintext_disguised_by_its_manifest(self, env: dict) -> None:
        result = seal(env)
        path = env["out"] / result["manifest"]
        manifest = json.loads(path.read_text())
        entry = manifest["entries"][0]
        target = env["out"] / entry["ciphertext"]
        target.chmod(0o600)
        target.write_bytes(b"PGDMP" + os.urandom(256))  # a plaintext dump under the .age name
        entry["ciphertext_sha256"] = hashlib.sha256(target.read_bytes()).hexdigest()
        path.chmod(0o600)
        path.write_text(json.dumps(manifest))
        offsite = private(env["tmp"] / "offsite")
        with pytest.raises(OpsError, match="not an age file"):
            make_ctl().upload(path, "local-dir", offsite)
        assert list(offsite.iterdir()) == []

    def test_decrypt_requires_tmpfs_unless_disk_is_accepted(self, env: dict) -> None:
        result = seal(env)
        manifest = env["out"] / result["manifest"]
        disk_mounts = env["tmp"] / "disk-mounts"  # the tmp root mounted from a disk
        disk_mounts.write_text(f"/dev/sda1 {env['tmp'].resolve()} ext4 rw 0 0\n")
        to = private(env["tmp"] / "to")
        ctl = make_ctl(mounts=disk_mounts)
        with pytest.raises(Refused, match="not on tmpfs"):
            ctl.decrypt(manifest, env["identity"], to, env["age"])
        assert list(to.iterdir()) == []
        assert ctl.decrypt(manifest, env["identity"], to, env["age"], allow_disk=True)["decrypted"]
        unreadable = make_ctl(mounts=env["tmp"] / "missing")
        with pytest.raises(Refused, match="cannot be verified"):
            unreadable.decrypt(manifest, env["identity"], private(env["tmp"] / "t2"), env["age"])

    def staging_env(self, env: dict, directory: Path) -> Path:
        env_file = env["tmp"] / "techi.env"
        env_file.write_text(f"TECHI_BACKUP_DIR={directory}\n")
        return env_file

    def test_staging_check(self, env: dict) -> None:
        empty = private(env["tmp"] / "fresh-staging")
        assert make_ctl().staging(self.staging_env(env, empty))["staging"] == str(empty)
        with pytest.raises(Refused, match="not empty"):
            make_ctl().staging(self.staging_env(env, env["staging"]))  # holds a staged set
        disk_mounts = env["tmp"] / "disk-mounts"  # the tmp root mounted from a disk
        disk_mounts.write_text(f"/dev/sda1 {env['tmp'].resolve()} ext4 rw 0 0\n")
        with pytest.raises(Refused, match="not on tmpfs"):
            make_ctl(mounts=disk_mounts).staging(self.staging_env(env, empty))
        (env["tmp"] / "techi.env").write_text("TECHI_DOMAIN=x\n")
        with pytest.raises(Refused, match="TECHI_BACKUP_DIR is not set"):
            make_ctl().staging(env["tmp"] / "techi.env")


class TestRecovery:
    """2026-12-22: a killed job left its files in staging and every later cycle was refused."""

    def ctl(self, reply: Result | None = None) -> Ctl:
        ctl = make_ctl()
        reply = reply or Result(0, "", "")
        ctl.run = lambda args: reply if args[0] == "docker" else via_python(args)
        return ctl

    def recover(self, env: dict, ctl: Ctl | None = None, *, apply: bool = True) -> dict:
        env_file = env["tmp"] / "techi.env"
        env_file.write_text(f"TECHI_BACKUP_DIR={env['staging']}\n")
        return (ctl or self.ctl()).recover(
            env_file, env["out"], env["recipients"], env["age"], apply=apply
        )

    def left(self, env: dict) -> list[str]:
        return sorted(p.name for p in env["staging"].iterdir())

    def test_a_complete_set_is_sealed_and_staging_is_free(self, env: dict) -> None:
        before = self.left(env)
        assert self.recover(env, apply=False)["action"] == "would seal"
        assert self.left(env) == before and not list(env["out"].iterdir())
        result = self.recover(env)
        assert result["action"] == "sealed" and self.left(env) == []
        assert make_ctl().verify(env["out"] / result["manifest"])["entries"] == 2
        assert self.recover(env)["action"] == "empty"

    def test_the_rest_of_a_killed_seal_does_not_block(self, env: dict) -> None:
        (env["out"] / f"techi-{STAMP}.dump.age").write_bytes(b"half")
        (env["out"] / f"techi-{STAMP}.anchor").write_text("half")
        assert self.recover(env)["action"] == "sealed"

    def test_a_set_sealed_before_the_kill_is_kept_and_its_plaintext_removed(
        self, env: dict
    ) -> None:
        saved = {p.name: p.read_bytes() for p in env["staging"].iterdir()}
        manifest = env["out"] / seal(env)["manifest"]
        for name, data in saved.items():
            (env["staging"] / name).write_bytes(data)
        sealed = manifest.read_bytes()
        assert self.recover(env)["action"] == "removed" and self.left(env) == []
        assert manifest.read_bytes() == sealed and make_ctl().verify(manifest)

    @pytest.mark.parametrize("damage", ["no-dump", "no-state", "no-anchor", "no-sum", "torn-state", "torn-sum",
                                        "other-cycle"])  # fmt: skip
    def test_an_incomplete_set_is_removed(self, env: dict, damage: str) -> None:
        staging = env["staging"]
        state = staging / f"techi-state-{STAMP}.tar"
        if damage == "no-dump":
            (staging / f"techi-{STAMP}.dump").unlink()
        elif damage == "no-state":
            state.unlink()
        elif damage == "no-anchor":
            (staging / f"techi-{STAMP}.anchor").unlink()
        elif damage == "no-sum":
            state.with_name(state.name + ".sha256").unlink()
        elif damage == "torn-state":
            state.write_bytes(state.read_bytes()[:10])
        elif damage == "torn-sum":
            state.with_name(state.name + ".sha256").write_text("ab")
        else:
            (staging / "techi-20260101T000000Z.anchor").write_text("1 " + "a" * 64)
        assert self.recover(env, apply=False)["action"] == "would remove" and self.left(env)
        result = self.recover(env)
        assert result["action"] == "removed" and result["reason"]
        assert self.left(env) == [] and not list(env["out"].iterdir())

    def test_unknown_files_links_and_running_jobs_are_never_touched(self, env: dict) -> None:
        for reply in (Result(0, "state-snapshot\n", ""), Result(1, "", "no daemon")):
            with pytest.raises(Refused, match="still runs"):
                self.recover(env, self.ctl(reply))
        before = self.left(env)
        extra = env["staging"] / "notes.txt"
        extra.write_text("x")
        with pytest.raises(Refused, match="not empty"):
            self.recover(env)
        extra.unlink()
        link = env["staging"] / "techi-20260101T000000Z.dump"
        link.symlink_to(env["identity"])
        with pytest.raises(Refused, match="not empty"):
            self.recover(env)
        link.unlink()
        assert self.left(env) == before

    def test_a_state_snapshot_killed_while_it_writes_does_not_block(self, env: dict) -> None:
        """The real job, killed: it leaves its work directory and a partial archive (review, 2026-12-22)."""
        staging = env["staging"]
        for path in staging.glob("techi-state-*"):
            path.unlink()
        source = env["tmp"] / "state"
        source.mkdir()
        (source / "large.bin").write_bytes(b"x" * (64 << 20))
        code = ("import os,signal,sys,tarfile;from pathlib import Path;from maq_api import state_snapshot as s;"
                "add=tarfile.TarFile.addfile;"
                "tarfile.TarFile.addfile=lambda *a,**k:(add(*a,**k),os.kill(os.getpid(),signal.SIGKILL));"
                "s.snapshot(Path(sys.argv[1]),Path(sys.argv[2]))")  # fmt: skip
        subprocess.run([sys.executable, "-c", code, str(source), str(staging)], check=False)
        names = self.left(env)
        assert any(n.startswith(".snapshot-") for n in names)
        assert any(n.startswith("techi-state-") for n in names)
        assert self.recover(env)["action"] == "removed" and self.left(env) == []

    def test_a_link_named_like_the_work_directory_is_foreign(self, env: dict) -> None:
        kept = env["tmp"] / "kept"
        kept.mkdir()
        (kept / "file").write_text("x")
        (env["staging"] / ".snapshot-abc").symlink_to(kept)
        with pytest.raises(Refused, match="not empty"):
            self.recover(env)
        assert (kept / "file").exists()

    @pytest.mark.parametrize("torn", [b"", b'{"format": "techi-ba'])
    def test_a_torn_manifest_never_costs_the_plaintext(self, env: dict, torn: bytes) -> None:
        manifest = env["out"] / f"techi-backup-{STAMP}.manifest.json"
        manifest.write_bytes(torn)
        assert self.recover(env)["action"] == "sealed"
        assert make_ctl().verify(manifest)["entries"] == 2
        assert [p.read_bytes() for p in env["out"].glob("*.damaged-*")] == [torn]

    def test_local_mode_does_not_seal_a_set_without_its_configuration(self, env: dict) -> None:
        env_file = env["tmp"] / "techi.env"
        env_file.write_text(f"TECHI_BACKUP_DIR={env['staging']}\n")
        plan = self.ctl().recover(env_file, env["out"], env["recipients"], env["age"], local_policy=True)
        assert plan["action"] == "would remove" and "configuration" in plan["reason"]

    def test_a_set_that_cannot_be_sealed_stays_in_staging(self, env: dict) -> None:
        before = self.left(env)
        env["age"] = fake_age(env["tmp"], mode="data", name="broken-age")
        with pytest.raises(OpsError):
            self.recover(env)
        assert self.left(env) == before and not list(env["out"].iterdir())

    def test_a_set_without_its_state_archive_is_never_sealed(self, env: dict) -> None:
        for path in env["staging"].glob("techi-state-*"):
            path.unlink()
        with pytest.raises(Refused, match="state snapshot"):
            seal(env)

    def test_space_is_judged_by_the_last_set(
        self, env: dict, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert make_ctl().space(env["staging"], env["out"])["needed_bytes"] == 0  # the first cycle
        manifest = env["out"] / seal(env)["manifest"]
        needed = int(sum(backup.set_sizes(manifest).values()) * backup.GROWTH)
        free = {"value": needed}
        monkeypatch.setattr(
            backup.shutil, "disk_usage", lambda _p: shutil._ntuple_diskusage(9, 9, free["value"])
        )
        assert make_ctl().space(env["staging"], env["out"])["needed_bytes"] == needed > 0
        free["value"] = needed - 1
        with pytest.raises(Refused, match="staging and destination"):
            make_ctl().space(env["staging"], env["out"])


def _real_shm() -> bool:
    from deploy.techi_ops.common import on_tmpfs

    return Path("/dev/shm").is_dir() and on_tmpfs(Path("/dev/shm")) is True


@pytest.mark.skipif(not _real_shm(), reason="needs a real tmpfs (/dev/shm on Linux)")
def test_real_mount_table_enforces_tmpfs(env: dict) -> None:
    """R5-F F3: on Linux the production default (/proc/mounts) is exercised for real."""
    result = seal(env)
    manifest = env["out"] / result["manifest"]
    ctl = Ctl(run=via_python)  # default mounts=/proc/mounts, no synthetic table
    disk_dir = private(env["tmp"] / "on-disk")
    from deploy.techi_ops.common import on_tmpfs

    if on_tmpfs(disk_dir) is not True:  # pytest's tmp dir is on disk in CI
        with pytest.raises(Refused, match="not on tmpfs"):
            ctl.decrypt(manifest, env["identity"], disk_dir, env["age"])
        assert list(disk_dir.iterdir()) == []
    shm = Path(tempfile.mkdtemp(dir="/dev/shm"))
    try:
        shm.chmod(0o700)
        assert ctl.decrypt(manifest, env["identity"], shm, env["age"])["decrypted"]
    finally:
        shutil.rmtree(shm, ignore_errors=True)  # only the directory this test created


class TestR5GIdentityPolicy:
    """R5-G G3: the identity given to ``age -d`` can never make age start a plugin program
    (GHSA-32gq-x56h-299c class; Ubuntu 24.04 ships age 1.1.1 without the upstream fix)."""

    PLUGIN = "AGE-PLUGIN-YUBIKEY-1QQQQQQQQQQ"  # gitleaks:allow (synthetic)

    @pytest.mark.parametrize(
        "content",
        [
            f"{PLUGIN}\n",
            f"# created: today\n{IDENTITY}\n{PLUGIN}\n",  # one plugin line among valid ones
            "age-plugin-evil-1abc\n",  # case does not matter
        ],
    )
    def test_plugin_identity_is_refused_before_age_runs(self, env: dict, content: str) -> None:
        result = seal(env)
        calls: list[list[str]] = []

        def recording(args: list[str] | tuple[str, ...]) -> Result:
            calls.append(list(args))
            return via_python(args)

        env["identity"].write_text(content)
        restore = private(env["tmp"] / "r")
        with pytest.raises(Refused, match="plugin identities are refused") as refused:
            Ctl(run=recording, mounts=env["mounts"]).decrypt(
                env["out"] / result["manifest"], env["identity"], restore, env["age"]
            )
        assert calls == [] and list(restore.iterdir()) == []
        assert "YUBIKEY-1Q" not in str(refused.value) and "evil-1abc" not in str(refused.value)

    @pytest.mark.parametrize(
        ("content", "reason"),
        [
            ("", "holds no identity"),
            ("# only a comment\n", "holds no identity"),
            ("not-an-identity\n", r"1 line\(s\) are not X25519"),
            (f"{IDENTITY}\nsomething else\n", r"1 line\(s\) are not X25519"),
            # age only treats a file as an SSH key when it *starts* with -----BEGIN (H1 review)
            (f" {backup.SSH_PRIVATE[0]}\nAAAA\n", "are not X25519"),
        ],
    )
    def test_anything_else_is_refused(self, env: dict, content: str, reason: str) -> None:
        env["identity"].write_text(content)
        with pytest.raises(Refused, match=reason):
            backup.check_identity_file(env["identity"])

    @pytest.mark.parametrize("head", [backup.AGE_HEADER, b"-----BEGIN AGE ENCRYPTED FILE-----\n"])
    def test_passphrase_encrypted_identity_is_refused_before_age_runs(
        self, env: dict, head: bytes
    ) -> None:
        """H1 review: age 1.1.1 parses the decrypted content of an encrypted identity with the
        plugin-aware parser, so an uninspectable file could still start a plugin."""
        result = seal(env)
        calls: list[list[str]] = []

        def recording(args: list[str] | tuple[str, ...]) -> Result:
            calls.append(list(args))
            return via_python(args)

        env["identity"].write_bytes(head + b"-> scrypt c2FsdA 18\n--- mac\n\x00\x01")
        restore = private(env["tmp"] / "r")
        with pytest.raises(Refused, match="passphrase-encrypted"):
            Ctl(run=recording, mounts=env["mounts"]).decrypt(
                env["out"] / result["manifest"], env["identity"], restore, env["age"]
            )
        assert calls == [] and list(restore.iterdir()) == []

    def test_accepted_kinds(self, env: dict) -> None:
        identity = env["identity"]
        identity.write_text(f"# created: 2026-11-16\n# public key: {RECIPIENT}\n{IDENTITY}\n")
        assert backup.check_identity_file(identity) == "x25519"
        identity.write_text(
            "-----BEGIN OPENSSH PRIVATE KEY-----\nAAAA\n-----END OPENSSH PRIVATE KEY-----\n"
        )
        assert backup.check_identity_file(identity) == "ssh"

    def test_round_trip_reports_the_identity_kind(
        self, env: dict, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        result = seal(env)
        calls: list[list[str]] = []

        def recording(args: list[str] | tuple[str, ...]) -> Result:
            calls.append(list(args))
            return via_python(args)

        # a relative identity path (even one named "-", which age reads as stdin) reaches age
        # only as an absolute path
        monkeypatch.chdir(env["identity"].parent)
        done = Ctl(run=recording, mounts=env["mounts"]).decrypt(
            env["out"] / result["manifest"], Path(env["identity"].name),
            private(env["tmp"] / "r"), env["age"])  # fmt: skip
        assert done["identity"] == "x25519" and done["decrypted"]
        identities = [args[args.index("-i") + 1] for args in calls if "-i" in args]
        assert identities and all(Path(i).is_absolute() for i in identities), identities

    @posix_only
    def test_writable_identity_is_refused(self, env: dict) -> None:
        env["identity"].chmod(0o666)
        with pytest.raises(Refused, match="writable"):
            backup.check_identity_file(env["identity"])

    def test_plugin_recipients_never_match(self) -> None:
        assert not backup.RECIPIENT.match("age1yubikey1" + "q" * 50)
        assert not backup.RECIPIENT.match("age1" + "q" * 57 + "1")
        assert backup.RECIPIENT.match(RECIPIENT)


@posix_only
class TestOffsiteGuard:
    """P0-08: the off-VM copy lands only on the expected mounted share, verified, and stays restorable."""

    def upload(self, env: dict, share: dict, **kwargs: object) -> dict:
        manifest = env["out"] / seal(env)["manifest"]
        return make_ctl(now=NOW).upload(manifest, "local-dir", share["target"], share["mount"],
                                        expected_id=kwargs.pop("expected_id", OFFSITE_ID),
                                        **kwargs)  # type: ignore[arg-type]  # fmt: skip

    def test_upload_is_verified_after_the_atomic_publication(self, env: dict, share: dict) -> None:
        result = self.upload(env, share, fstype="nfs4")
        published = share["target"] / STAMP
        assert result["verified_after_publication"] is True
        assert sorted(p.name for p in published.iterdir()) == sorted(result["files"])
        for name in result["files"]:
            assert (published / name).read_bytes() == (env["out"] / name).read_bytes()
        assert sorted(p.name for p in share["target"].iterdir()) == [backup.OFFSITE_MARKER, STAMP]

    def test_missing_mount_never_writes_to_the_local_disk(self, env: dict, share: dict) -> None:
        share["state"]["mounted"] = False  # the empty mount point now lies on the local root fs
        with pytest.raises(Refused, match="mount is unavailable"):
            self.upload(env, share)
        assert [p.name for p in share["target"].iterdir()] == [backup.OFFSITE_MARKER]

    @pytest.mark.parametrize("problem", ["other-id", "no-marker", "linked-marker", "no-id"])
    def test_wrong_share_or_missing_identity_is_refused(self, env: dict, share: dict,
                                                        problem: str) -> None:  # fmt: skip
        marker = share["target"] / backup.OFFSITE_MARKER
        expected: str | None = OFFSITE_ID
        if problem == "other-id":
            marker.write_text("another-share-0002\n")
        elif problem == "no-marker":
            marker.unlink()
        elif problem == "linked-marker":
            real = env["tmp"] / "elsewhere-id"
            real.write_text(OFFSITE_ID)
            marker.unlink()
            marker.symlink_to(real)
        else:
            expected = None
        with pytest.raises(Refused, match="identity"):
            self.upload(env, share, expected_id=expected)
        assert STAMP not in {p.name for p in share["target"].iterdir()}

    @pytest.mark.parametrize(("fstype", "expected"), [("tmpfs", None), ("autofs", None),
                                                      ("nfs4", "cifs")])  # fmt: skip
    def test_local_untriggered_or_unexpected_filesystems_are_refused(
        self, env: dict, share: dict, fstype: str, expected: str | None
    ) -> None:
        with env["mounts"].open("a") as table:  # the last entry for a mount point counts
            table.write(f"x {share['mount']} {fstype} rw 0 0\n")
        with pytest.raises(Refused, match="filesystem type"):
            self.upload(env, share, fstype=expected)
        assert STAMP not in {p.name for p in share["target"].iterdir()}

    def test_unlisted_mount_point_is_refused(self, env: dict, share: dict) -> None:
        env["mounts"].write_text(f"tmpfs {env['tmp'].resolve()} tmpfs rw 0 0\n")
        with pytest.raises(Refused, match="not listed in the mount table"):
            self.upload(env, share)

    def test_directory_on_another_filesystem_than_the_mount_is_refused(
        self, env: dict, share: dict, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        patched = Path.stat

        def nested(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            info = patched(path, follow_symlinks=follow_symlinks)
            if path == share["target"]:
                fields = list(info)
                fields[2] += 7  # a different filesystem mounted below the share
                return os.stat_result(fields)
            return info

        monkeypatch.setattr(Path, "stat", nested)
        with pytest.raises(Refused, match="not on the mounted filesystem"):
            self.upload(env, share)

    def test_share_on_the_local_backup_filesystem_is_refused(
        self, env: dict, share: dict, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(Path, "stat", _plain_stat)  # the share's device equals the local disk
        with pytest.raises(Refused, match="different filesystem"):
            self.upload(env, share)
        assert STAMP not in {p.name for p in share["target"].iterdir()}

    def test_a_corrupted_copy_is_never_published(
        self, env: dict, share: dict, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        original = shutil.copyfileobj

        def corrupting(reader: object, writer: object) -> None:
            original(reader, writer)  # type: ignore[arg-type]
            writer.write(b"x")  # type: ignore[attr-defined]

        monkeypatch.setattr(shutil, "copyfileobj", corrupting)
        with pytest.raises(OpsError, match="verification after upload failed"):
            self.upload(env, share)
        assert [p.name for p in share["target"].iterdir()] == [backup.OFFSITE_MARKER]

    def test_a_set_damaged_at_publication_is_quarantined_and_kept(
        self, env: dict, share: dict, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """QA L1: it never stays under its set name, so a size-only check can never take it
        for the newest good off-VM copy; it is kept for inspection and never pruned."""
        publish = backup.LocalDirBackend._publish_mounted

        def damaging(
            self: backup.LocalDirBackend, staging: Path, target: Path, *rest: object
        ) -> None:
            publish(self, staging, target, *rest)  # type: ignore[arg-type]
            next(target.glob("*.dump.age")).write_bytes(b"age-encryption.org/v1\nbroken")

        monkeypatch.setattr(backup.LocalDirBackend, "_publish_mounted", damaging)
        with pytest.raises(OpsError, match=r"SHA-256 mismatch.*quarantined as \.quarantine-"):
            self.upload(env, share)
        assert not (share["target"] / STAMP).exists()
        [jail] = share["target"].glob(f".quarantine-{STAMP}-*")
        assert len(list(jail.iterdir())) == 4  # every file kept for inspection
        ctl = make_ctl(now=NOW)
        for quick in (True, False):
            report = ctl.status(share["target"], 7, offsite=True, quick=quick)
            assert report["sets"] == 0 and report["fresh"] is False and report["quarantined"] == 1
        plan = ctl.prune(share["target"], 2, 14, apply=True, confirm="PRUNE", offsite=True,
                         guard=ctl.guard(share["mount"], OFFSITE_ID))  # fmt: skip
        assert plan["quarantined"] == [jail.name] and plan["deleted"] == []
        assert jail.is_dir()

    def test_marker_owned_by_another_id_than_the_directory_is_refused(
        self, env: dict, share: dict, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        original = Path.lstat

        def foreign(path: Path) -> os.stat_result:
            info = original(path)
            if path.name == backup.OFFSITE_MARKER:
                fields = list(info)
                fields[4] += 1  # st_uid
                return os.stat_result(fields)
            return info

        monkeypatch.setattr(Path, "lstat", foreign)
        with pytest.raises(Refused, match="identity marker"):
            self.upload(env, share)

    def test_status_reports_the_newest_offsite_set_and_restore_reads_it(
        self, env: dict, share: dict
    ) -> None:
        self.upload(env, share)
        later = make_ctl(now=NOW + timedelta(hours=3))
        for quick in (False, True):
            report = later.status(share["target"], 7, offsite=True, quick=quick)
            assert report["fresh"] and report["newest"] == STAMP and report["age_hours"] == 4.0
        manifest = Path(report["newest_manifest"])
        assert manifest.parent == share["target"] / STAMP
        restore = private(env["tmp"] / "restore")
        done = make_ctl().decrypt(manifest, env["identity"], restore, env["age"])
        assert done["decrypted"][0] == f"techi-{STAMP}.dump"
        restored = restore / f"techi-{STAMP}.dump"
        recorded = (restore / f"{restored.name}.sha256").read_text().split()[0]
        assert hashlib.sha256(restored.read_bytes()).hexdigest() == recorded
        next((share["target"] / STAMP).glob("*.dump.age")).open("ab").write(b"x")
        assert later.status(share["target"], 7, offsite=True, quick=True)["intact"] is False

    def test_cli_status_and_prune_check_the_mount_identity(
        self, env: dict, share: dict, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self.upload(env, share)
        guard = ["--mount", str(share["mount"]), "--expect-id", OFFSITE_ID]
        status = ["status", "--offsite", "--dir", str(share["target"]), "--quick"]
        assert backup.main([*status, *guard], make_ctl(now=NOW)) == 0
        assert json.loads(capsys.readouterr().out)["verification"] == "size"
        share["state"]["mounted"] = False
        assert backup.main([*status, *guard], make_ctl(now=NOW)) == 2
        assert "mount is unavailable" in capsys.readouterr().err
        share["state"]["mounted"] = True
        prune = [
            "prune",
            "--offsite",
            "--dir",
            str(share["target"]),
            "--apply",
            "--confirm",
            "PRUNE",
        ]
        assert backup.main(prune, make_ctl(now=NOW)) == 2
        assert "needs --mount" in capsys.readouterr().err
        assert backup.main([*prune, *guard[:2], "--expect-id", "another-share-0002"],
                           make_ctl(now=NOW)) == 2  # fmt: skip
        assert backup.main([*prune, *guard], make_ctl(now=NOW)) == 0
        assert json.loads(capsys.readouterr().out)["deleted"] == []  # the only set is the newest
        assert (share["target"] / STAMP).is_dir()

    def test_offsite_prune_stops_when_the_share_changes_before_a_deletion(
        self, env: dict, share: dict
    ) -> None:
        for staged in env["staging"].iterdir():
            staged.unlink()
        ctl = make_ctl(now=NOW)
        stamps = []
        for days in (30, 20, 10, 0):
            stamp = (NOW - timedelta(days=days, hours=1)).strftime("%Y%m%dT%H%M%SZ")
            stage(env["staging"], stamp)
            ctl.upload(env["out"] / seal(env)["manifest"], "local-dir", share["target"],
                       share["mount"], expected_id=OFFSITE_ID)  # fmt: skip
            stamps.append(stamp)
        partial = share["target"] / f".{STAMP}-leftover"
        partial.mkdir()
        guard = ctl.guard(share["mount"], OFFSITE_ID)
        plan = ctl.prune(share["target"], 2, 14, offsite=True, guard=guard)
        assert [row["set"] for row in plan["would_delete"]] == stamps[:2]
        assert plan["incomplete_uploads"] == [partial.name]  # reported, never deleted

        class Vanishing:
            calls = 0

            def check(self, directory: Path) -> os.stat_result:
                Vanishing.calls += 1
                if Vanishing.calls > 1:
                    raise Refused("configured off-VM mount is unavailable")
                return guard.check(directory)

        with pytest.raises(Refused, match="unavailable"):
            ctl.prune(share["target"], 2, 14, apply=True, confirm="PRUNE", offsite=True,
                      guard=Vanishing())  # type: ignore[arg-type]  # fmt: skip
        assert all((share["target"] / stamp).is_dir() for stamp in stamps)
        done = ctl.prune(share["target"], 2, 14, apply=True, confirm="PRUNE", offsite=True,
                         guard=guard)  # fmt: skip
        assert [row["set"] for row in done["deleted"]] == stamps[:2]
        assert partial.is_dir() and all((share["target"] / s).is_dir() for s in stamps[2:])


def _plain_stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
    return os.stat(path, follow_symlinks=follow_symlinks)


@posix_only
class TestOffsiteDeferral:
    """The operator's explicit, bounded acceptance of a failed off-VM step (deploy during an outage)."""

    def test_deferral_is_bounded_and_needs_a_reason(self, tmp_path: Path) -> None:
        path = private(tmp_path / "run") / "offsite-deferred.json"
        assert backup.offsite_deferral(path, NOW) is None
        for hours, reason in ((25, "QNAP firmware update"), (0, "QNAP firmware update"),
                              (2, "short"), (2, "line\nbreak in it")):  # fmt: skip
            with pytest.raises(Refused):
                backup.defer_offsite(path, hours, reason, NOW)
        record = backup.defer_offsite(path, 4, "QNAP firmware update", NOW)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert backup.offsite_deferral(path, NOW + timedelta(hours=3))["until"] == record["until"]
        assert backup.offsite_deferral(path, NOW + timedelta(hours=4)) is None  # expired
        assert backup.offsite_deferral(path, NOW - timedelta(minutes=1)) is None  # not yet valid

    @pytest.mark.parametrize("tamper", ["mode", "format", "too-long", "garbage", "symlink"])
    def test_unsafe_or_malformed_deferrals_are_ignored(self, tmp_path: Path, tamper: str) -> None:
        path = private(tmp_path / "run") / "offsite-deferred.json"
        backup.defer_offsite(path, 4, "QNAP firmware update", NOW)
        record = json.loads(path.read_text())
        if tamper == "mode":
            path.chmod(0o644)
        elif tamper == "format":
            path.write_text(json.dumps({**record, "format": "other/1"}))
        elif tamper == "too-long":
            path.write_text(json.dumps({**record, "until": "2026-11-18T04:00:00Z"}))
        elif tamper == "garbage":
            path.write_text("{")
        else:
            real = path.with_name("real.json")
            path.rename(real)
            path.symlink_to(real)
        assert backup.offsite_deferral(path, NOW + timedelta(hours=1)) is None

    def test_cli(self, tmp_path: Path, capsys: pytest.CaptureFixture[str],
                 monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
        path = private(tmp_path / "run") / "offsite-deferred.json"
        base = ["offsite-defer", "--file", str(path)]
        logged: list[list[str]] = []

        def make_ctl(now: datetime) -> Ctl:  # records the journal call instead of running logger
            return Ctl(run=lambda args: logged.append(list(args)) or Result(0, "", ""), now=now)

        monkeypatch.setattr(
            shutil, "which", lambda name: "/usr/bin/logger" if name == "logger" else None
        )
        monkeypatch.setenv("SUDO_USER", "operator1")
        assert backup.main([*base, "--status"], make_ctl(now=NOW)) == 1
        assert backup.main([*base, "--hours", "4", "--reason", "QNAP maintenance"],
                           make_ctl(now=NOW)) == 2  # fmt: skip
        assert "--confirm DEFER" in capsys.readouterr().err
        assert backup.main([*base, "--hours", "4", "--reason", "QNAP maintenance", "--confirm",
                            "DEFER"], make_ctl(now=NOW)) == 0  # fmt: skip
        capsys.readouterr()
        assert backup.main([*base, "--status"], make_ctl(now=NOW + timedelta(hours=1))) == 0
        assert json.loads(capsys.readouterr().out)["reason"] == "QNAP maintenance"
        assert backup.main([*base, "--clear"], make_ctl(now=NOW)) == 0
        assert backup.main([*base, "--status"], make_ctl(now=NOW)) == 1
        # QA L4: setting and clearing are journaled with the reason and the operator, nothing else
        assert [args[:5] for args in logged] == [
            ["/usr/bin/logger", "-t", "techi-backup", "-p", "auth.notice"]
        ] * 2
        assert "until 2026-11-16T08:00:00Z: QNAP maintenance (operator operator1" in logged[0][-1]
        assert logged[1][-1].startswith("off-VM deferral cleared (operator operator1")
        assert "off-VM deferral cleared" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("env_vars", "full", "offsite", "expected"),
    [
        ({}, False, False, 7.0),
        ({}, True, False, 26.0),
        ({"TECHI_BACKUP_MODE": "full"}, False, True, 26.0),
        ({"TECHI_BACKUP_MODE": "local"}, False, False, 26.0),
        ({"TECHI_BACKUP_MODE": "legacy"}, False, True, 7.0),
        ({"TECHI_OFFSITE_MAX_AGE_HOURS": "26"}, False, True, 26.0),
        ({"TECHI_OFFSITE_MAX_AGE_HOURS": "26"}, False, False, 7.0),  # local sets: not this knob
    ],
)
def test_freshness_limit_follows_the_backup_mode(
    monkeypatch: pytest.MonkeyPatch, env_vars: dict, full: bool, offsite: bool, expected: float
) -> None:
    """QA M1: one set a day (full or local mode) must not make the off-VM checks fail daily."""
    for name in ("TECHI_BACKUP_MODE", "TECHI_OFFSITE_MAX_AGE_HOURS"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env_vars.items():
        monkeypatch.setenv(name, value)
    assert backup.default_max_age_hours(full=full, offsite=offsite) == expected


@pytest.mark.parametrize("value", ["soon", "0", "500"])
def test_a_malformed_freshness_limit_is_refused(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("TECHI_OFFSITE_MAX_AGE_HOURS", value)
    with pytest.raises(Refused, match="TECHI_OFFSITE_MAX_AGE_HOURS"):
        backup.default_max_age_hours(offsite=True)
