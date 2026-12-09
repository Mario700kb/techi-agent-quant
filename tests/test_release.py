"""R5-B4: release archives are built from a commit, checksummed, signed and verified."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tools.release import release

REPO = Path(__file__).resolve().parents[1]

FAKE_DOCKER = r"""#!/usr/bin/env python3
import json, os, sys
state_path = os.environ["FAKE_DOCKER_STATE"]
state = json.load(open(state_path)) if os.path.exists(state_path) else {}
args = sys.argv[1:]
def save():
    json.dump(state, open(state_path, "w"))
if args[:2] == ["buildx", "build"]:
    tag = args[args.index("-t") + 1]
    build_args = dict(a.split("=", 1) for i, a in enumerate(args) if args[i - 1] == "--build-arg")
    platform = args[args.index("--platform") + 1]
    state["image"] = {"Id": "sha256:" + "d" * 64, "Architecture": platform.split("/")[1],
                      "Config": {"User": os.environ.get("FAKE_USER", "10001:10001"),
                                 "Labels": {"org.opencontainers.image.revision":
                                            build_args.get("MAQ_BUILD_COMMIT"),
                                            "org.opencontainers.image.version":
                                            build_args.get("MAQ_BUILD_RELEASE"),
                                            "org.techi.worker-code.sha256":
                                            None if os.environ.get("FAKE_DROP_CODE_LABEL")
                                            else build_args.get("TECHI_WORKER_CODE_SHA256")}},
                      "tag": tag}
    state["build_args"] = build_args
    state["target"] = args[args.index("--target") + 1] if "--target" in args else None
    save()
elif args[:1] == ["save"]:
    open(args[args.index("-o") + 1], "wb").write(b"fake image archive " + json.dumps(state["image"]).encode())
elif args[:2] == ["image", "inspect"]:
    print(json.dumps([state["image"]]))
elif args[:1] == ["load"]:
    state["loaded"] = args[args.index("-i") + 1]
    save()
elif args[:1] == ["version"]:
    print("29.0.0")
elif args[:2] == ["buildx", "version"]:
    print("github.com/docker/buildx v0.30.0")
else:
    sys.exit("unexpected docker call: " + " ".join(args))
"""


FAKE_GRYPE = r"""
import json, os, sys
if sys.argv[1:] == ["version"]:
    print("Application: grype\nVersion: 0.121.2-fake"); sys.exit(0)
critical = int(os.environ.get("FAKE_GRYPE_CRITICAL", "0"))
print(json.dumps({"matches": [{"vulnerability": {"severity": "Critical"}}] * critical
                  + [{"vulnerability": {"severity": "High"}}]}))
"""


FAKE_SYFT = r"""
import sys
if sys.argv[1:] == ["version"]:
    print("Application: syft\nVersion: 1.20.0-fake"); sys.exit(0)
open(sys.argv[3].split("=", 1)[1], "w").write('{"bomFormat": "CycloneDX", "source": "' + sys.argv[1] + '"}')
"""

FAKE_GITLEAKS = r"""
import json, os, sys
if sys.argv[1:] == ["version"]:
    print("8.30.0-fake"); sys.exit(0)
found = int(os.environ.get("FAKE_GITLEAKS_FINDINGS", "0"))
args = sys.argv
open(args[args.index("--report-path") + 1], "w").write(json.dumps([{"RuleID": "x"}] * found))
open(os.environ["FAKE_GITLEAKS_ARGS"], "w").write(json.dumps(args[1:]))
sys.exit(1 if found else 0)
"""

FAKE_AGE = r"""
import sys
if sys.argv[1:] == ["--version"]:
    print("v1.2.1-fake"); sys.exit(0)
target = sys.argv[sys.argv.index("-o") + 1]
open(target, "wb").write(b"age-encryption.org/v1\n" + sys.stdin.buffer.read())
"""


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "repo"
    (root / "docker" / "api").mkdir(parents=True)
    (root / "docker" / "backup").mkdir(parents=True)
    (root / "docker" / "research-engine").mkdir(parents=True)
    (root / "docker" / "edge").mkdir(parents=True)
    (root / "docker" / "mt5").mkdir(parents=True)
    (root / "deploy" / "research-worker").mkdir(parents=True)
    shutil.copy(
        REPO / "docker" / "research-engine" / "Dockerfile",
        root / "docker" / "research-engine" / "Dockerfile",
    )
    (root / "deploy" / "research-worker" / "research_worker.py").write_text(
        "# synthetic worker code\n"
    )
    shutil.copy(REPO / "docker" / "api" / "Dockerfile", root / "docker" / "api" / "Dockerfile")
    shutil.copy(REPO / "docker" / "edge" / "Dockerfile", root / "docker" / "edge" / "Dockerfile")
    shutil.copy(REPO / "docker" / "mt5" / "Dockerfile", root / "docker" / "mt5" / "Dockerfile")
    shutil.copy(REPO / "compose.yaml", root / "compose.yaml")
    shutil.copy(
        REPO / "docker" / "backup" / "Dockerfile", root / "docker" / "backup" / "Dockerfile"
    )
    git = ["git", "-C", str(root), "-c", "user.email=t@example.invalid", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", "-b", "techi/development", str(root)], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)
    fake = tmp_path / "fake_docker.py"
    fake.write_text(FAKE_DOCKER)
    (tmp_path / "fake_grype.py").write_text(FAKE_GRYPE)
    for name, source in (("syft", FAKE_SYFT), ("gitleaks", FAKE_GITLEAKS), ("age", FAKE_AGE)):
        tool = tmp_path / f"fake_{name}.py"
        tool.write_text(source)
        tool.chmod(0o755)
    real_run = release.run

    def run(args: list[str], *, cwd: Path | None = None) -> str:
        # fakes run through this interpreter (portable: no PATH lookup, no shebang)
        if args and args[0] == "docker":
            args = [sys.executable, str(fake), *args[1:]]
        elif args and args[0].endswith(".py"):
            args = [sys.executable, *args]
        return real_run(args, cwd=cwd)

    real_spawn = release.spawn

    def spawn(args: list[str], **kwargs: Any) -> Any:
        return real_spawn([sys.executable, *args] if args[0].endswith(".py") else args, **kwargs)

    monkeypatch.setattr(release, "run", run)
    monkeypatch.setattr(release, "spawn", spawn)
    monkeypatch.setenv("FAKE_DOCKER_STATE", str(tmp_path / "docker-state.json"))
    monkeypatch.setattr(release, "ROOT", root)
    return root


def build(out: Path, *extra: str, scan: bool = True) -> tuple[int, dict[str, Any]]:
    grype = ["--scan-with", str(out.parent / "fake_grype.py")] if scan else []
    code = release.main(["build", "--out", str(out), *grype, *extra])
    manifests = sorted(out.glob("*.manifest.json"))
    return code, json.loads(manifests[-1].read_text()) if manifests else {}


def test_build_writes_archive_manifest_and_checksums(repo: Path, tmp_path: Path) -> None:
    out = tmp_path / "out"
    code, manifest = build(out)
    assert code == 0
    commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True,
                            text=True, check=True).stdout.strip()  # fmt: skip
    assert manifest["commit"] == commit and manifest["platform"] == "linux/amd64"
    assert manifest["dirty"] is False and manifest["image_id"] == "sha256:" + "d" * 64
    assert manifest["base_images"]["PYTHON_IMAGE"].startswith("python:3.13-slim-trixie@sha256:")
    state = json.loads((tmp_path / "docker-state.json").read_text())
    assert state["build_args"]["MAQ_BUILD_COMMIT"] == commit
    archive = out / manifest["archive"]
    sums = (out / archive.name.replace(".tar", ".sha256")).read_text().split()
    assert sums[0] == release.sha256_file(archive) == manifest["archive_sha256"]


def test_release_identity_survives_archive_and_image_verification(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    code, manifest = build(out, "--release", "v03.5.0")
    assert code == 0 and manifest["release"] == "v03.5.0"
    manifest_path = next(out.glob("*.manifest.json"))
    verify = ["verify", "--manifest", str(manifest_path), "--load", "--allow-unsigned"]
    assert release.main(verify) == 0

    manifest["release"] = "v03.5.1"
    manifest_path.write_text(json.dumps(manifest))
    assert release.main(verify) == 1
    assert "release label" in capsys.readouterr().err


def test_dirty_tree_is_refused_unless_explicit(repo: Path, tmp_path: Path) -> None:
    (repo / "uncommitted.txt").write_text("x")
    assert build(tmp_path / "a")[0] == 1
    code, manifest = build(tmp_path / "b", "--allow-dirty")
    assert code == 0 and manifest["dirty"] is True and "-dirty" in manifest["archive"]
    manifest_path = next((tmp_path / "b").glob("*.manifest.json"))
    assert (
        release.main(["verify", "--manifest", str(manifest_path), "--allow-unsigned"]) == 1
    )  # never a release


def test_existing_archive_is_never_overwritten(repo: Path, tmp_path: Path) -> None:
    out = tmp_path / "out"
    assert build(out)[0] == 0
    assert build(out)[0] == 1


def test_backup_image_needs_a_digest_pinned_postgres(repo: Path, tmp_path: Path) -> None:
    assert build(tmp_path / "a", "--image", "backup")[0] == 1
    assert build(tmp_path / "b", "--image", "backup", "--postgres-image", "postgres:18.7")[0] == 1


def test_verify_checks_the_archive_and_the_loaded_image(repo: Path, tmp_path: Path,
                                                        capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    out = tmp_path / "out"
    _, manifest = build(out)
    manifest_path = next(out.glob("*.manifest.json"))
    capsys.readouterr()
    assert (
        release.main(["verify", "--manifest", str(manifest_path), "--load", "--allow-unsigned"])
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["loaded"] and report["image_reference"] == manifest["image_id"]
    archive = out / manifest["archive"]
    archive.write_bytes(archive.read_bytes() + b"tampered")
    assert release.main(["verify", "--manifest", str(manifest_path), "--allow-unsigned"]) == 1
    assert "SHA-256 mismatch" in capsys.readouterr().err


def test_verify_refuses_a_loaded_image_that_does_not_match(repo: Path, tmp_path: Path,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    out = tmp_path / "out"
    build(out)
    manifest_path = next(out.glob("*.manifest.json"))
    state_file = tmp_path / "docker-state.json"
    state = json.loads(state_file.read_text())
    state["image"]["Config"]["User"] = "root"
    state_file.write_text(json.dumps(state))
    assert (
        release.main(["verify", "--manifest", str(manifest_path), "--load", "--allow-unsigned"])
        == 1
    )


@pytest.mark.parametrize("change", [{"format": "other"}, {"commit": "abc"},
                                    {"archive": "../x.tar"}, {"image_id": "latest"}])  # fmt: skip
def test_malformed_manifests_fail_closed(repo: Path, tmp_path: Path, change: dict) -> None:
    out = tmp_path / "out"
    build(out)
    manifest_path = next(out.glob("*.manifest.json"))
    manifest_path.write_text(json.dumps({**json.loads(manifest_path.read_text()), **change}))
    assert release.main(["verify", "--manifest", str(manifest_path), "--allow-unsigned"]) == 1


@pytest.mark.skipif(
    shutil.which("ssh-keygen") is None or sys.platform == "win32",
    reason="needs OpenSSH ssh-keygen -Y (not verified on the Windows runner)",
)
def test_ssh_signature_is_verified(repo: Path, tmp_path: Path) -> None:
    out = tmp_path / "out"
    build(out)
    manifest_path = next(out.glob("*.manifest.json"))
    key = tmp_path / "release_key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "test", "-f", str(key)],
                   check=True)  # fmt: skip
    public = (tmp_path / "release_key.pub").read_text().split()
    signers = tmp_path / "allowed_signers"
    signers.write_text(f'release@techi namespaces="techi-release" {public[0]} {public[1]}\n')
    verify = ["verify", "--manifest", str(manifest_path), "--allowed-signers", str(signers),
              "--identity", "release@techi"]  # fmt: skip
    assert release.main(verify) == 1  # unsigned
    assert release.main(["sign", "--manifest", str(manifest_path), "--key", str(key)]) == 0
    assert release.main(verify) == 0
    manifest_path.write_text(manifest_path.read_text().replace('"dirty": false', '"dirty": false '))
    assert release.main(verify) == 1  # any change to the signed manifest


def test_ci_builds_scans_and_verifies_but_never_publishes() -> None:
    import yaml

    security = yaml.safe_load((REPO / ".github" / "workflows" / "security.yml").read_text())
    job = security["jobs"]["release-artifact"]
    assert job["needs"] == "policy" and "if" not in job
    text = json.dumps(job)
    assert "release.py build" in text and "--scan-with" in text and "--grype-config" in text
    assert "release.py verify" in text and "--load" in text and "--allow-unsigned" in text
    assert "--allow-unscanned" not in text  # the scan of the same image is required
    assert "--platform linux/amd64" in text and "docker image rm" in text
    assert "GRYPE_DB_REQUIRE_UPDATE_CHECK" in text
    for forbidden in ("docker push", "docker login", "upload-artifact", "ghcr.io", "secrets."):
        assert forbidden not in text, forbidden
    assert "continue-on-error" not in text
    ci = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text())
    assert "release-artifact" not in ci["jobs"]  # moved next to the other scans


class TestR5DReleaseGates:
    """R5-D P3-4: the scan is required by default; the VM's platform. Signing is optional (OD-38)."""

    def made(self, tmp_path: Path, *extra: str, scan: bool = True) -> Path:
        out = tmp_path / "out"
        assert build(out, *extra, scan=scan)[0] == 0
        return next(out.glob("*.manifest.json"))

    def test_unsigned_is_accepted_but_checksum_still_binds(
        self, repo: Path, tmp_path: Path
    ) -> None:
        """OD-38: no signature gate; a changed archive is still refused without one."""
        manifest = self.made(tmp_path)
        assert release.main(["verify", "--manifest", str(manifest)]) == 0
        archive = manifest.with_name(json.loads(manifest.read_text())["archive"])
        archive.write_bytes(archive.read_bytes() + b"x")
        assert release.main(["verify", "--manifest", str(manifest)]) == 1

    def test_the_scan_is_of_the_same_image_and_recorded(self, repo: Path, tmp_path: Path) -> None:
        manifest = json.loads(self.made(tmp_path).read_text())
        assert manifest["scan"]["passed"] is True and manifest["scan"]["critical"] == 0
        assert manifest["scan"]["image_id"] == manifest["image_id"]
        assert manifest["scan"]["high"] == 1

    def test_unscanned_is_refused_unless_explicit(self, repo: Path, tmp_path: Path) -> None:
        manifest = self.made(tmp_path, scan=False)
        base = ["verify", "--manifest", str(manifest), "--allow-unsigned"]
        assert release.main(base) == 1
        assert release.main([*base, "--allow-unscanned"]) == 0

    def test_a_scan_of_another_image_is_refused(self, repo: Path, tmp_path: Path) -> None:
        path = self.made(tmp_path)
        manifest = json.loads(path.read_text())
        manifest["scan"]["image_id"] = "sha256:" + "e" * 64
        path.write_text(json.dumps(manifest))
        assert release.main(["verify", "--manifest", str(path), "--allow-unsigned"]) == 1

    def test_a_critical_finding_refuses_the_build(self, repo: Path, tmp_path: Path,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
        monkeypatch.setenv("FAKE_GRYPE_CRITICAL", "2")
        out = tmp_path / "out"
        assert build(out)[0] == 1
        assert list(out.glob("*.manifest.json")) == [] and list(out.glob("*.tar")) == []

    def test_only_the_vm_platform_by_default(self, repo: Path, tmp_path: Path) -> None:
        manifest = self.made(tmp_path, "--platform", "linux/arm64")
        base = ["verify", "--manifest", str(manifest), "--allow-unsigned"]
        assert release.main(base) == 1
        assert release.main([*base, "--expect-platform", "linux/arm64"]) == 0


def test_worker_image_builds_the_worker_target_with_its_code_hash_and_verifies(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    code, manifest = build(out, "--image", "worker")
    assert code == 0
    code_sha = release.sha256_file(repo / "deploy" / "research-worker" / "research_worker.py")
    assert manifest["image"] == "worker" and manifest["repository"] == "techi-research-worker"
    assert manifest["target"] == "worker" and manifest["worker_code_sha256"] == code_sha
    assert manifest["user"] == "10001:10001" and manifest["archive"].startswith(
        "techi-research-worker-"
    )
    assert manifest["base_images"]["PYTHON_IMAGE"].startswith("python:3.13-slim-trixie@sha256:")
    state = json.loads((tmp_path / "docker-state.json").read_text())
    assert state["target"] == "worker"
    assert state["build_args"]["UV_EXTRAS"] == "--extra postgres"
    assert state["build_args"]["TECHI_WORKER_CODE_SHA256"] == code_sha
    manifest_path = next(out.glob("*.manifest.json"))
    verify = ["verify", "--manifest", str(manifest_path), "--load"]
    assert release.main(verify) == 0
    # a manifest naming other worker code than the image's label fails closed
    manifest["worker_code_sha256"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest))
    assert release.main(verify) == 1
    assert "worker code label" in capsys.readouterr().err
    del manifest["worker_code_sha256"]
    manifest_path.write_text(json.dumps(manifest))
    assert release.main(verify) == 1
    assert "worker_code_sha256" in capsys.readouterr().err


def test_worker_build_refuses_an_image_without_the_code_label(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_DROP_CODE_LABEL", "1")
    code, manifest = build(tmp_path / "out", "--image", "worker")
    assert code == 1 and manifest == {}


def test_sandbox_image_is_the_default_target_without_a_database_driver(
    repo: Path, tmp_path: Path
) -> None:
    out = tmp_path / "out"
    code, manifest = build(out, "--image", "sandbox")
    assert (
        code == 0
        and manifest["repository"] == "techi-research-engine"
        and manifest["target"] == "sandbox"
    )
    assert "worker_code_sha256" not in manifest
    state = json.loads((tmp_path / "docker-state.json").read_text())
    assert state["target"] == "sandbox"
    assert (
        "UV_EXTRAS" not in state["build_args"]
        and "TECHI_WORKER_CODE_SHA256" not in state["build_args"]
    )
    assert (
        release.main(["verify", "--manifest", str(next(out.glob("*.manifest.json"))), "--load"])
        == 0
    )


def test_release_identity_stays_api_only(repo: Path, tmp_path: Path) -> None:
    assert build(tmp_path / "out", "--image", "worker", "--release", "v03.5.0")[0] == 1


def test_the_worker_target_and_its_code_check_exist_in_the_dockerfile() -> None:
    dockerfile = (REPO / "docker" / "research-engine" / "Dockerfile").read_text()
    assert "FROM runtime AS worker" in dockerfile and "FROM runtime AS sandbox" in dockerfile
    assert "ARG TECHI_WORKER_CODE_SHA256" in dockerfile and release.WORKER_CODE_LABEL in dockerfile
    assert 'ARG UV_EXTRAS=""' in dockerfile
    assert release.IMAGES["worker"]["code_file"] == "deploy/research-worker/research_worker.py"
    assert (REPO / release.IMAGES["worker"]["code_file"]).is_file()


# ------------------------------------------------------------------ P1-05: the remaining images, one release set
def test_edge_image_takes_the_caddy_pin_from_compose_and_builds_the_zlib_fix(
    repo: Path, tmp_path: Path
) -> None:
    out = tmp_path / "out"
    code, manifest = build(out, "--image", "edge")
    assert code == 0 and manifest["repository"] == "techi-edge" and manifest["user"] == ""
    state = json.loads((tmp_path / "docker-state.json").read_text())
    assert state["build_args"]["CADDY_IMAGE"] == manifest["base_images"]["CADDY_IMAGE"]
    assert (
        state["build_args"]["CADDY_IMAGE"].startswith("caddy:")
        and "@sha256:" in (state["build_args"]["CADDY_IMAGE"])
    )
    assert release.main(["verify", "--manifest", str(next(out.glob("*.manifest.json")))]) == 0


def test_edge_image_refuses_a_caddy_pin_that_is_not_a_digest(repo: Path, tmp_path: Path) -> None:
    assert build(tmp_path / "out", "--image", "edge", "--caddy-image", "caddy:2")[0] == 1


def test_mt5_image_is_amd64_only_and_carries_the_revision_label(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FAKE_USER", "10003:10003")
    out = tmp_path / "out"
    code, manifest = build(out, "--image", "mt5")
    assert code == 0 and manifest["repository"] == "techi-mt5" and manifest["user"] == "10003:10003"
    assert manifest["base_images"]["BASE_IMAGE"].startswith("ubuntu:")
    verify = ["verify", "--manifest", str(next(out.glob("*.manifest.json"))), "--load"]
    assert release.main(verify) == 0
    assert "mt5" in release.REVISION_LABELLED
    assert build(tmp_path / "arm", "--image", "mt5", "--platform", "linux/arm64")[0] == 1
    assert "linux/amd64 only" in capsys.readouterr().err


def test_every_dockerfile_of_the_release_images_exists_in_the_repository() -> None:
    for name, spec in release.IMAGES.items():
        assert (REPO / spec["dockerfile"]).is_file(), name
    assert set(release.DEFAULT_SET) == set(release.IMAGES)


def test_the_build_records_its_seconds(repo: Path, tmp_path: Path) -> None:
    manifest = build(tmp_path / "out")[1]
    assert manifest["timings"]["build_seconds"] >= 0


class TestReleaseSet:
    def make(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, images: str) -> Path:
        monkeypatch.setenv("FAKE_USER", "10001:10001")
        out = tmp_path / "set"
        code = release.main(["build-set", "--out", str(out), "--images", images, "--scan-with",
                             str(tmp_path / "fake_grype.py"), "--postgres-image",
                             "postgres:18.7@sha256:" + "a" * 64])  # fmt: skip
        assert code == 0
        return next(out.glob("release-*.json"))

    def test_one_commit_one_manifest_with_every_digest_and_the_timing_template(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = self.make(tmp_path, monkeypatch, "api,worker,sandbox,backup,edge")
        record = json.loads(path.read_text())
        commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True,
                                text=True, check=True).stdout.strip()  # fmt: skip
        assert record["format"] == release.SET_FORMAT and record["commit"] == commit
        assert path.name == f"release-{commit[:12]}.json"
        assert [m["image"] for m in record["images"]] == [
            "api",
            "worker",
            "sandbox",
            "backup",
            "edge",
        ]
        for member in record["images"]:
            image_manifest = json.loads((path.parent / member["manifest"]).read_text())
            assert (
                image_manifest["commit"] == commit
                and image_manifest["image_id"] == member["image_id"]
            )
            assert member["archive_sha256"] == image_manifest["archive_sha256"]
        timings = record["timings"]
        assert set(timings["build_seconds"]) == {"api", "worker", "sandbox", "backup", "edge"}
        assert timings["transfer_seconds"] is None and timings["recreate_seconds"] is None

    def test_timing_records_the_transfer_and_recreate_seconds(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = self.make(tmp_path, monkeypatch, "api,worker")
        args = ["timing", "--manifest", str(path)]
        assert release.main([*args, "--transfer-seconds", "41.26", "--recreate-seconds", "9"]) == 0
        timings = json.loads(path.read_text())["timings"]
        assert timings["transfer_seconds"] == 41.3 and timings["recreate_seconds"] == 9.0
        assert release.main([*args, "--transfer-seconds", "-1"]) == 1

    def test_verify_set_checks_every_member_and_detects_a_changed_manifest(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = self.make(tmp_path, monkeypatch, "api,worker")
        base = ["verify-set", "--manifest", str(path)]
        assert release.main(base) == 0
        member = next(path.parent.glob("techi-api-*.manifest.json"))
        member.write_text(member.read_text().replace('"dirty": false', '"dirty": false '))
        assert release.main(base) == 1

    def test_an_existing_set_and_unknown_images_are_refused(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.make(tmp_path, monkeypatch, "api")
        assert release.main(["build-set", "--out", str(tmp_path / "set"), "--images", "api"]) == 1
        assert (
            release.main(["build-set", "--out", str(tmp_path / "o2"), "--images", "api,nope"]) == 1
        )

    def test_a_moving_head_aborts_the_set(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real_build = release.build

        def moving(args: Any) -> dict[str, Any]:
            manifest = real_build(args)
            manifest["commit"] = "0" * 40
            return manifest

        monkeypatch.setattr(release, "build", moving)
        code = release.main(["build-set", "--out", str(tmp_path / "set"), "--images", "api,worker"])
        assert code == 1 and not list((tmp_path / "set").glob("release-*.json"))


# ------------------------------------------------------------------ P1-05: the age bundle is BLOCKED until approved
class TestBundle:
    def set_path(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        return TestReleaseSet().make(tmp_path, monkeypatch, "api,worker")

    def test_blocked_exit_3_without_the_approved_age_binary(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:  # fmt: skip
        path = self.set_path(tmp_path, monkeypatch)
        recipients = tmp_path / "recipients.txt"
        recipients.write_text("age1" + "q" * 58 + "\n")
        assert (
            release.main(["bundle", "--manifest", str(path), "--recipients", str(recipients)]) == 3
        )
        assert "BLOCKED" in capsys.readouterr().err
        missing = [
            "bundle",
            "--manifest",
            str(path),
            "--recipients",
            str(recipients),
            "--age",
            "/nonexistent/age",
        ]
        assert release.main(missing) == 3
        assert not list(path.parent.glob("*.age"))

    def test_the_bundle_streams_a_tar_into_age_and_records_its_hash(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import io
        import tarfile

        path = self.set_path(tmp_path, monkeypatch)
        recipients = tmp_path / "recipients.txt"
        recipients.write_text("age1" + "q" * 58 + "\n")
        args = ["bundle", "--manifest", str(path), "--recipients", str(recipients),
                "--age", str(tmp_path / "fake_age.py")]  # fmt: skip
        assert release.main(args) == 0
        bundle = path.with_suffix(".bundle.tar.age")
        raw = bundle.read_bytes()
        assert raw.startswith(b"age-encryption.org/v1\n")
        with tarfile.open(fileobj=io.BytesIO(raw[len(b"age-encryption.org/v1\n") :])) as tar:
            names = tar.getnames()
        assert path.name in names and any(n.endswith(".tar") for n in names)
        assert not any(p.suffix == ".tar" and "bundle" in p.name for p in path.parent.iterdir())
        record = json.loads(path.read_text())
        assert record["bundle"]["sha256"] == release.sha256_file(bundle)
        assert release.main(args) == 1  # never overwritten

    def test_a_private_key_in_the_recipients_file_is_refused(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = self.set_path(tmp_path, monkeypatch)
        recipients = tmp_path / "recipients.txt"
        recipients.write_text("AGE-SECRET-KEY-1" + "Q" * 58 + "\n")
        args = ["bundle", "--manifest", str(path), "--recipients", str(recipients),
                "--age", str(tmp_path / "fake_age.py")]  # fmt: skip
        assert release.main(args) == 1


# ------------------------------------------------------------------ P1-14: SBOM + gitleaks per release
class TestSupplyChain:
    def attested(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> tuple[Path, int]:
        subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@example.invalid", "-c", "user.name=t",
                        "commit", "-q", "--allow-empty", "-m", "second"], check=True)  # fmt: skip
        monkeypatch.setenv("FAKE_GITLEAKS_ARGS", str(tmp_path / "gitleaks-args.json"))
        out = tmp_path / "out"
        assert build(out)[0] == 0
        manifest = next(out.glob("*.manifest.json"))
        code = release.main(["attest", "--manifest", str(manifest), "--from", "HEAD~1",
                             "--syft", str(tmp_path / "fake_syft.py"),
                             "--gitleaks", str(tmp_path / "fake_gitleaks.py")])  # fmt: skip
        return manifest, code

    def test_syft_and_gitleaks_are_blocked_exit_3_unless_named(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:  # fmt: skip
        out = tmp_path / "out"
        assert build(out)[0] == 0
        manifest = str(next(out.glob("*.manifest.json")))
        assert release.main(["attest", "--manifest", manifest, "--from", "HEAD"]) == 3
        assert "syft" in capsys.readouterr().err
        half = [
            "attest",
            "--manifest",
            manifest,
            "--from",
            "HEAD",
            "--syft",
            str(tmp_path / "fake_syft.py"),
        ]
        assert release.main(half) == 3 and "gitleaks" in capsys.readouterr().err
        assert not list(out.glob("*.supply-chain.json")) and not list(out.glob("*.sbom*"))

    def test_attest_archives_both_reports_with_their_hashes_and_verify_checks_them(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        manifest, code = self.attested(repo, tmp_path, monkeypatch)
        assert code == 0
        record = json.loads(
            manifest.with_name(manifest.name.replace(".manifest", ".supply-chain")).read_text()
        )
        sbom, leaks = (
            manifest.parent / record["sbom"]["file"],
            manifest.parent / record["gitleaks"]["file"],
        )
        assert record["sbom"]["sha256"] == release.sha256_file(sbom)
        assert (
            record["gitleaks"]["sha256"] == release.sha256_file(leaks)
            and record["gitleaks"]["findings"] == 0
        )
        assert record["grype"]["passed"] is True
        args = json.loads((tmp_path / "gitleaks-args.json").read_text())
        commit = json.loads(manifest.read_text())["commit"]
        assert args[args.index("--log-opts") + 1].endswith(f"..{commit}") and "--redact" in args
        assert release.main(["verify", "--manifest", str(manifest)]) == 0
        sbom.write_text("{}")  # a changed SBOM breaks the check
        assert release.main(["verify", "--manifest", str(manifest)]) == 1

    def test_without_a_sidecar_verify_warns_and_passes_unless_required(
        self, repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        out = tmp_path / "out"
        assert build(out)[0] == 0
        manifest = str(next(out.glob("*.manifest.json")))
        capsys.readouterr()  # drop the build output
        assert release.main(["verify", "--manifest", manifest]) == 0
        captured = capsys.readouterr()
        assert "WARNING: no supply-chain sidecar" in captured.err
        assert json.loads(captured.out)["supply_chain"] is None
        assert (
            release.main(["verify", "--manifest", manifest, "--allow-no-supply-chain"]) == 0
        )  # no-op alias
        assert release.main(["verify", "--manifest", manifest, "--require-supply-chain"]) == 1
        assert "supply-chain.json is missing" in capsys.readouterr().err

    def test_an_existing_sidecar_is_checked_without_the_require_flag(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        manifest, _ = self.attested(repo, tmp_path, monkeypatch)
        assert release.main(["verify", "--manifest", str(manifest), "--require-supply-chain"]) == 0
        leaks = next(manifest.parent.glob("*.gitleaks.json"))
        leaks.write_text("[]  ")
        assert release.main(["verify", "--manifest", str(manifest)]) == 1

    def test_a_gitleaks_finding_fails_the_attestation_and_writes_no_sidecar(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("FAKE_GITLEAKS_FINDINGS", "2")
        manifest, code = self.attested(repo, tmp_path, monkeypatch)
        assert code == 1 and not list(manifest.parent.glob("*.supply-chain.json"))

    def test_a_sidecar_of_another_archive_is_refused(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        manifest, _ = self.attested(repo, tmp_path, monkeypatch)
        sidecar = manifest.with_name(manifest.name.replace(".manifest", ".supply-chain"))
        record = json.loads(sidecar.read_text())
        record["archive_sha256"] = "0" * 64
        sidecar.write_text(json.dumps(record))
        assert release.main(["verify", "--manifest", str(manifest)]) == 1
