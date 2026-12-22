"""R5-B6: the deployment kit is non-destructive by default and consistent with the overlay."""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from deploy.techi_ops import preflight
from tests.markers import posix_only, posix_shell

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"
# R5-F F1: not under an `env/` directory, which .gitignore reserves for virtualenvs.
TEMPLATE = DEPLOY / "config" / "techi.env.example"


@posix_only
def test_entry_points_are_executable() -> None:
    for script in (DEPLOY / "bin").iterdir():
        assert script.stat().st_mode & stat.S_IXUSR, script.name


def test_python_entry_points_and_modules_need_only_the_stdlib() -> None:
    for script in (DEPLOY / "bin").iterdir():
        text = script.read_text()
        if text.startswith("#!/usr/bin/env python3"):
            assert "from deploy.techi_ops" in text, script.name
    for module in (DEPLOY / "techi_ops").glob("*.py"):
        imports = re.findall(r"^\s*(?:from|import) ([\w.]+)", module.read_text(), re.M)
        third_party = {i.split(".")[0] for i in imports} - set(
            __import__("sys").stdlib_module_names
        )
        assert third_party <= {"deploy", "__future__"}, (module.name, third_party)


# The one narrow exception (2026-12-01, delivery workflow): techi-deploy runs the EXISTING one-shot backup unit
# before an approved deployment (`systemctl start techi-backup.service`). It installs, enables and reloads nothing.
ALLOWED_STARTS = {"deploy.py": "systemctl start techi-backup.service"}


def test_nothing_in_the_kit_installs_or_enables_anything() -> None:
    for path in list((DEPLOY / "bin").iterdir()) + list((DEPLOY / "techi_ops").glob("*.py")):
        text = path.read_text()
        allowed = ALLOWED_STARTS.get(path.name)
        if allowed is not None:
            text = text.replace(allowed, "")
        for forbidden in ("systemctl enable", "systemctl start", "daemon-reload", "apt-get",
                          "curl ", "wget ", "docker network connect", "ssh "):  # fmt: skip
            assert forbidden not in text, (path.name, forbidden)
    deploy = (DEPLOY / "techi_ops" / "deploy.py").read_text()
    assert (
        '["systemctl", "start", "techi-backup.service"]' in deploy
    )  # the only unit it ever starts


def test_systemd_units_never_pull_or_build_and_run_the_preflight() -> None:
    unit = (DEPLOY / "systemd" / "techi.service").read_text()
    assert "--pull never" in unit and "--no-build" in unit and "--wait" in unit
    assert "ExecStartPre=/opt/techi/deploy/bin/techi-preflight" in unit
    assert "compose.linode.yaml" in unit
    backup = (DEPLOY / "systemd" / "techi-backup.service").read_text()
    assert "techi-backup-run --execute" in backup
    tmpfiles = (DEPLOY / "systemd" / "techi-tmpfiles.conf").read_text()
    assert "d /run/techi/backup-staging 0700 10001 10001" in tmpfiles


def test_env_template_lists_every_variable_and_fails_the_preflight_as_is() -> None:
    template = TEMPLATE
    values = preflight.parse_env_file(template)
    assert set(preflight.REQUIRED) | set(preflight.DEFINED) <= set(values)
    report = preflight.Report()
    preflight.check_env(values, report)
    assert not report.passed  # placeholders are never accepted
    text = template.read_text()
    assert not preflight.SECRET_VALUE.search(text)
    assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", text)


def test_overlay_variables_are_in_the_template() -> None:
    overlay = (ROOT / "compose.linode.yaml").read_text()
    used = set(re.findall(r"\$\{(TECHI_[A-Z_]+)", overlay))
    used |= set(re.findall(r"\$\{(TECHI_[A-Z_]+)", (ROOT / "compose.yaml").read_text()))
    values = preflight.parse_env_file(TEMPLATE)
    assert used - {"TECHI_RESTORE_DB"} <= set(values), used - set(values)


def _shm_is_tmpfs() -> bool:
    from deploy.techi_ops.common import on_tmpfs

    shm = Path("/dev/shm")
    return shm.is_dir() and on_tmpfs(shm) is True


def _staging(tmp_path: Path, on_tmpfs: bool) -> Path:
    import tempfile

    base = Path(tempfile.mkdtemp(dir="/dev/shm")) if on_tmpfs else tmp_path
    staging = base / "staging"
    staging.mkdir(mode=0o700)
    staging.chmod(0o700)
    return staging


@pytest.fixture
def fake_path(tmp_path: Path) -> dict[str, str]:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    marker = tmp_path / "docker-called"
    docker = bindir / "docker"
    docker.write_text(f"#!/bin/sh\ntouch {marker}\nexit 1\n")
    docker.chmod(0o755)
    flock = bindir / "flock"  # util-linux; absent on macOS
    flock.write_text("#!/bin/sh\nexit ${FLOCK_STATUS:-0}\n")
    flock.chmod(0o755)
    sealed = tmp_path / "sealed"
    sealed.mkdir(mode=0o700)
    env = {k: v for k, v in os.environ.items() if not k.startswith("TECHI_")}
    env["TECHI_SEALED_DIR"] = str(sealed)
    env["PATH"] = f"{bindir}{os.pathsep}{env['PATH']}"
    env["TECHI_ENV_FILE"] = str(tmp_path / "techi.env")
    env["MARKER"] = str(marker)
    return env


def _run(env: dict[str, str], staging: Path, *args: str) -> subprocess.CompletedProcess[str]:
    Path(env["TECHI_ENV_FILE"]).write_text(f"TECHI_BACKUP_DIR={staging}\n")
    script = DEPLOY / "bin" / "techi-backup-run"
    return subprocess.run(["bash", str(script), *args], env=env, capture_output=True, text=True,
                          check=False)  # fmt: skip


@posix_shell
@pytest.mark.skipif(not _shm_is_tmpfs(), reason="needs a real tmpfs (/dev/shm on Linux)")
def test_backup_run_is_a_dry_run_by_default(fake_path: dict[str, str], tmp_path: Path) -> None:
    staging = _staging(tmp_path, on_tmpfs=True)
    try:
        result = _run(fake_path, staging)
        assert result.returncode == 0, result.stderr
        assert "DRY RUN" in result.stdout and "run --rm --no-deps backup" in result.stdout
        assert f"seal --staging {staging}" in result.stdout  # the env file's TECHI_BACKUP_DIR
        assert not Path(fake_path["MARKER"]).exists()  # docker was never called
        (staging / "techi-x.dump").write_text("plaintext")
        for args in ([], ["--execute"]):
            refused = _run(fake_path, staging, *args)
            assert refused.returncode == 2 and "not empty" in refused.stderr
        assert not Path(fake_path["MARKER"]).exists()
    finally:
        import shutil as _shutil

        _shutil.rmtree(staging.parent, ignore_errors=True)  # the directory this test created


@posix_shell
@pytest.mark.skipif(shutil.which("bash") is None, reason="bash not available")
def test_backup_run_refuses_staging_that_is_not_tmpfs(fake_path: dict[str, str],
                                                       tmp_path: Path) -> None:  # fmt: skip
    staging = _staging(tmp_path, on_tmpfs=False)  # a normal disk directory
    for args in ([], ["--execute"]):
        result = _run(fake_path, staging, *args)
        assert result.returncode == 2, result.stdout
        assert "tmpfs" in result.stderr and "nothing was started" in result.stderr
    assert not Path(fake_path["MARKER"]).exists()


@posix_shell
@pytest.mark.skipif(shutil.which("bash") is None, reason="bash not available")
@pytest.mark.parametrize("overlays", ["../compose.evil.yaml", "/etc/compose.x.yaml",
                                      "compose.onprem.yaml x.yaml", "compose.a/b.yaml"])  # fmt: skip
def test_backup_run_refuses_overlay_paths(fake_path: dict[str, str], tmp_path: Path,
                                          overlays: str) -> None:  # fmt: skip
    """C-6: TECHI_COMPOSE_OVERLAYS holds plain file names only, checked before anything runs."""
    staging = _staging(tmp_path, on_tmpfs=False)
    result = _run({**fake_path, "TECHI_COMPOSE_OVERLAYS": overlays}, staging)
    assert result.returncode == 2 and "invalid overlay name" in result.stderr
    assert not Path(fake_path["MARKER"]).exists()


def test_backup_run_overlays_default_to_the_cloud_file() -> None:
    script = (DEPLOY / "bin" / "techi-backup-run").read_text()
    assert 'OVERLAYS="${TECHI_COMPOSE_OVERLAYS:-compose.linode.yaml}"' in script


@posix_shell
@pytest.mark.parametrize(
    ("upload_status", "defer_mode", "deferred"),
    [
        (0, "none", False),
        (1, "none", False),
        (2, "none", False),
        (2, "json", True),  # a refused share, operator deferral active
        (1, "json", False),  # QA L2: an integrity failure is never deferred
        (143, "json", False),  # QA L2: a killed upload (SIGTERM) is never deferred
        (2, "exit0-false", False),  # QA L3: exit 0 alone is not a deferral
    ],
)
def test_backup_run_uses_current_manifest_and_reports_upload_failure(
    fake_path: dict[str, str], tmp_path: Path, upload_status: int, defer_mode: str, deferred: bool
) -> None:
    """P0-08: the off-VM step is fail closed (the unit fails, so techi-deploy stops) unless the
    share was refused (exit 2) and the operator's explicit, time-bounded deferral reports
    "deferred": true; the mount identity is always passed."""
    kit = tmp_path / "kit"
    kit.mkdir()
    script = kit / "techi-backup-run"
    shutil.copy(DEPLOY / "bin" / script.name, script)
    ctl = kit / "techi-backupctl"
    ctl.write_text(
        """#!/bin/sh
printf '%s\n' "$*" >> "$CALLS"
case "$1" in
  recover|staging) printf '%s\n' '{"staging":"synthetic staging"}' ;;
  seal) printf '%s\n' '{"manifest":"techi-backup-20261116T030000Z.manifest.json"}' ;;
  upload) exit "$UPLOAD_STATUS" ;;
  offsite-defer)
    case "$DEFER_MODE" in
      json) printf '%s\n' '{"deferred": true, "until": "2026-11-16T08:00:00Z"}' ;;
      exit0-false) printf '%s\n' '{"deferred": false}' ;;
      *) exit 1 ;;
    esac ;;
esac
"""
    )
    ctl.chmod(0o755)
    docker = tmp_path / "bin" / "docker"
    docker.write_text("#!/bin/sh\nexit 0\n")
    local = tmp_path / "local"
    local.mkdir()
    (local / "techi-backup-20261116T040000Z.manifest.json").touch()
    calls = tmp_path / "calls"
    env = {
        **fake_path,
        "CALLS": str(calls),
        "TECHI_SEALED_DIR": str(local),
        "TECHI_OFFSITE_DIR": str(tmp_path / "mount" / "backups"),
        "TECHI_OFFSITE_MOUNT": str(tmp_path / "mount"),
        "TECHI_OFFSITE_ID": "qnap-techi-0001",
        "TECHI_OFFSITE_FSTYPE": "nfs4",
        "UPLOAD_STATUS": str(upload_status),
        "DEFER_MODE": defer_mode,
    }

    result = subprocess.run(
        ["bash", str(script), "--execute"], env=env, capture_output=True, text=True, check=False
    )

    upload = next(line for line in calls.read_text().splitlines() if line.startswith("upload "))
    assert f"--manifest {local}/techi-backup-20261116T030000Z.manifest.json" in upload
    assert f"--target {env['TECHI_OFFSITE_DIR']} --mount {env['TECHI_OFFSITE_MOUNT']}" in upload
    assert upload.endswith("--expect-id qnap-techi-0001 --expect-fstype nfs4")
    assert result.returncode == (0 if deferred else upload_status)
    failed = f"FAILED step=offsite-upload exit={upload_status}"
    assert (failed in result.stderr) is bool(upload_status)
    assert ("OFFSITE DEFERRED" in result.stderr) is deferred
    assert ("status --offsite --quick" in calls.read_text()) is not bool(upload_status)
    # the local freshness report runs after a successful or deferred off-VM step only
    assert ("status --dir" in calls.read_text()) is (not upload_status or deferred)


@posix_shell
@pytest.mark.parametrize("offsite", ["", "ok", "fail", "deferred"])
def test_local_mode_ships_off_vm_and_prunes_only_after_a_verified_copy(
    tmp_path: Path, offsite: str
) -> None:
    """P0-08: local mode and the off-VM copy are no longer exclusive. Local retention runs only
    after the off-VM copy is verified (or when none is configured)."""
    script = tmp_path / "techi-backup-run"
    shutil.copy(DEPLOY / "bin" / script.name, script)
    ctl = tmp_path / "techi-backupctl"
    ctl.write_text("""#!/bin/sh
printf '%s\n' "$*" >> "$CALLS"
case "$1" in
  recover|staging) printf '%s\n' '{"staging":"synthetic staging"}' ;;
  seal) printf '%s\n' '{"manifest":"techi-backup-20261116T030000Z.manifest.json"}' ;;
  upload) [ "$FAKE_OFFSITE" = ok ] || exit 2 ;;
  offsite-defer) [ "$FAKE_OFFSITE" = deferred ] || exit 1; printf '%s\n' '{"deferred": true}' ;;
esac
""")
    for name in ("docker", "flock"):
        tool = tmp_path / name
        tool.write_text("#!/bin/sh\nexit 0\n")
        tool.chmod(0o755)
    ctl.chmod(0o755)
    calls = tmp_path / "calls"
    env = {
        **os.environ,
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "TECHI_BACKUP_MODE": "local",
        "TECHI_SEALED_DIR": str(tmp_path),
        "TECHI_OFFSITE_DIR": str(tmp_path / "share" / "techi") if offsite else "",
        "TECHI_OFFSITE_MOUNT": str(tmp_path / "share") if offsite else "",
        "TECHI_OFFSITE_ID": "qnap-techi-0001",
        "CALLS": str(calls),
        "FAKE_OFFSITE": offsite,
    }
    result = subprocess.run(
        ["bash", str(script), "--execute"], env=env, capture_output=True, text=True, check=False
    )
    lines = calls.read_text().splitlines()
    assert result.returncode == (2 if offsite == "fail" else 0), result.stderr
    assert any(line.startswith("upload ") for line in lines) is bool(offsite)
    assert any(line.startswith("prune ") for line in lines) is (offsite in {"", "ok"})


@posix_shell
@pytest.mark.parametrize("failure", ["local-space", "seal", "verify", "none"])
def test_local_backup_prunes_only_after_verification(tmp_path: Path, failure: str) -> None:
    script = tmp_path / "techi-backup-run"
    shutil.copy(DEPLOY / "bin" / script.name, script)
    ctl = tmp_path / "techi-backupctl"
    ctl.write_text("""#!/bin/sh
printf '%s\n' "$*" >> "$CALLS"
if [ "$1" = "$FAILURE" ]; then exit 1; fi
case "$1" in
  recover|staging) printf '%s\n' '{"staging":"synthetic staging"}' ;;
  seal) printf '%s\n' '{"manifest":"techi-backup-20261116T030000Z.manifest.json"}' ;;
esac
""")
    for name in ("docker", "flock"):
        tool = tmp_path / name
        tool.write_text("#!/bin/sh\nexit 0\n")
        tool.chmod(0o755)
    ctl.chmod(0o755)
    calls = tmp_path / "calls"
    env = {
        **os.environ,
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "TECHI_BACKUP_MODE": "local",
        "TECHI_SEALED_DIR": str(tmp_path),
        "TECHI_OFFSITE_DIR": "",
        "TECHI_OFFSITE_MOUNT": "",
        "CALLS": str(calls),
        "FAILURE": failure,
    }
    result = subprocess.run(
        ["bash", str(script), "--execute"], env=env, capture_output=True, text=True, check=False
    )

    every = calls.read_text().splitlines()
    records = [
        line for line in every if line.startswith("record ")
    ]  # dashboard status record (best effort)
    lines = [line for line in every if not line.startswith("record ")]
    assert records[0].startswith("record start --out ")
    if failure == "none":
        assert result.returncode == 0, result.stderr
        assert lines[-2].endswith("/techi-backup-20261116T030000Z.manifest.json")
        assert lines[-2].startswith("verify ")
        assert lines[-1].endswith(
            "--keep-days 5 --keep-last 2 --apply --confirm PRUNE --record-status"
        )
        assert every[-1].startswith("record success --out ")
        assert every[-1].endswith("/techi-backup-20261116T030000Z.manifest.json")
    else:
        assert result.returncode == 1
        assert "FAILED step=" in result.stderr
        assert not any(line.startswith("prune ") for line in lines)
        assert every[-1].startswith("record failed --out ") and " --step " in every[-1]


def test_runbooks_exist_and_name_their_approval_gates() -> None:
    runbooks = DEPLOY / "runbooks"
    for name in ("deploy-dry-run.md", "rollback.md", "disaster-recovery.md",
                 "totp-enrolment.md"):  # fmt: skip
        text = (runbooks / name).read_text()
        assert "approval" in text.lower(), name
        assert "BROKER_WRITES_LOCKED" in text, name


def test_every_read_write_path_is_created_by_tmpfiles() -> None:
    """R5-D P3-3: a missing ReadWritePaths= directory makes systemd refuse the unit."""
    tmpfiles = (DEPLOY / "systemd" / "techi-tmpfiles.conf").read_text()
    created = {line.split()[1] for line in tmpfiles.splitlines() if line.startswith("d ")}
    for unit in (DEPLOY / "systemd").glob("*.service"):
        for line in unit.read_text().splitlines():
            if line.startswith("ReadWritePaths="):
                for path in line.split("=", 1)[1].split():
                    assert path in created, (unit.name, path)
            if line.startswith("Environment=DOCKER_CONFIG="):
                assert line.split("=", 2)[2] in created, unit.name


def test_backup_retention_keeps_verified_sets_and_runs_apart_from_the_backup_cycle() -> None:
    """2026-12-06: the daily prune keeps the newest 14 verified sets and every set of the last 3 days (techi-backupctl
    refuses below keep-last and never deletes an invalid set); it writes only the backup directory."""
    unit = (DEPLOY / "systemd" / "techi-backup-prune.service").read_text()
    [exec_line] = [x for x in unit.splitlines() if x.startswith("ExecStart=")]
    assert "techi-backupctl prune --dir /var/backups/techi" in exec_line
    assert (
        "--keep-last 14" in exec_line
        and "--keep-days 3" in exec_line
        and "--confirm PRUNE" in exec_line
    )
    assert "ReadWritePaths=/var/backups/techi\n" in unit and "NoNewPrivileges=yes" in unit
    timer = (DEPLOY / "systemd" / "techi-backup-prune.timer").read_text()
    assert "OnCalendar=*-*-* 03:45:00 UTC" in timer and "Persistent=true" in timer
    backup = (DEPLOY / "systemd" / "techi-backup.timer").read_text()
    assert (
        "00/6:15:00" in backup
    )  # the prune hour never meets a backup cycle (00:15, 06:15, 12:15, 18:15)


# Files the deployment kit cannot work without. R5-E shipped a commit without the env template
# because `.gitignore` (env/) hid it from `git ls-files --others --exclude-standard`.
REQUIRED_KIT_FILES = (
    "compose.linode.yaml",
    "deploy/README.md",
    "deploy/config/techi.env.example",
    "deploy/host/docker-user-metadata.rules",
    *(f"deploy/bin/{n}" for n in ("techi-backup-run", "techi-backupctl", "techi-healthcheck",
                                  "techi-preflight", "techi-restore-promote")),
    *(f"deploy/systemd/{n}" for n in ("techi.service", "techi-backup.service",
                                      "techi-backup.timer", "techi-backup-prune.service",
                                      "techi-backup-prune.timer", "techi-healthcheck.service",
                                      "techi-healthcheck.timer", "techi-tmpfiles.conf")),
    *(f"deploy/runbooks/{n}" for n in ("deploy-dry-run.md", "rollback.md",
                                       "disaster-recovery.md", "totp-enrolment.md")),
    "tools/release/release.py",
    "tools/ci/edge-rehearsal.sh",
    "tests/edge/Caddyfile.npm-emulation",
    "tests/edge/compose.edge-test.yaml",
    "tests/edge/edge_client.py",
)  # fmt: skip


@pytest.mark.parametrize("name", REQUIRED_KIT_FILES)
def test_required_kit_file_exists_and_is_not_gitignored(name: str) -> None:
    path = ROOT / name
    assert path.is_file(), f"{name} is missing"
    git = shutil.which("git")
    if git is None or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    ignored = subprocess.run([git, "-C", str(ROOT), "check-ignore", "-q", "--no-index", name],
                             capture_output=True, check=False)  # fmt: skip
    assert ignored.returncode == 1, f"{name} is matched by .gitignore and would not be committed"


def test_template_holds_placeholders_only() -> None:
    values = preflight.parse_env_file(TEMPLATE)
    for key in preflight.REQUIRED:
        value = values[key]
        assert value.startswith("<") or value.startswith("/"), (key, "must be a placeholder")
    assert not preflight.SECRET_VALUE.search(TEMPLATE.read_text())


def test_commit_hygiene_flags_ignored_kit_files_and_artifacts() -> None:
    from tools.ci import check_commit_hygiene as hygiene

    assert hygiene.global_ipv4("10.0.0.1 198.51.100.7 127.0.0.1") == 0
    assert hygiene.global_ipv4(".".join(["8"] * 4)) == 1  # built, not a literal in the repo
    for name in ("x/techi.db", "backups/a.dump", "s/techi-x.tar", "k/id.pem", "m.dump.age",
                 "deploy/.env"):  # fmt: skip
        assert hygiene.ARTIFACT.search(name), name
    for name in ("deploy/config/techi.env.example", "deploy/techi_ops/backup.py"):
        assert not hygiene.ARTIFACT.search(name), name
    assert hygiene.CACHE.search("deploy/techi_ops/__pycache__/x.pyc")
    if shutil.which("git") and (ROOT / ".git").exists():
        assert hygiene.ignored_kit_files() == []  # the current tree hides nothing in kit paths


# ---------------------------------------------------------------------- extra env files (AQ #14 follow-up)
@posix_shell
@pytest.mark.skipif(shutil.which("bash") is None, reason="bash not available")
@pytest.mark.parametrize("problem", ["relative", "missing", "sets_backup_dir"])
def test_backup_run_refuses_bad_extra_env_files(fake_path: dict[str, str], tmp_path: Path,
                                                problem: str) -> None:  # fmt: skip
    staging = _staging(tmp_path, on_tmpfs=False)
    extra = tmp_path / "extra.env"
    if problem == "relative":
        value = "extra.env"
    elif problem == "missing":
        value = str(tmp_path / "absent.env")
    else:
        extra.write_text("TECHI_BACKUP_DIR=/elsewhere\n")
        value = str(extra)
    result = _run({**fake_path, "TECHI_EXTRA_ENV_FILES": value}, staging)
    assert result.returncode == 2 and "extra env file" in result.stderr
    assert not Path(fake_path["MARKER"]).exists()


@posix_shell
def test_backup_run_passes_extra_env_files_in_order(
    fake_path: dict[str, str], tmp_path: Path
) -> None:
    kit = tmp_path / "kit"
    kit.mkdir()
    script = kit / "techi-backup-run"
    shutil.copy(DEPLOY / "bin" / script.name, script)
    ctl = kit / "techi-backupctl"
    ctl.write_text(
        """#!/bin/sh
printf 'ctl %s\\n' "$*" >> "$CALLS"
case "$1" in
  recover|staging) printf '%s\\n' '{"staging":"synthetic staging"}' ;;
  seal) printf '%s\\n' '{"manifest":"techi-backup-20261116T030000Z.manifest.json"}' ;;
esac
"""
    )
    ctl.chmod(0o755)
    calls = tmp_path / "calls"
    docker = tmp_path / "bin" / "docker"
    docker.write_text(f"#!/bin/sh\nprintf 'docker %s\\n' \"$*\" >> {calls}\nexit 0\n")
    docker.chmod(0o755)
    one, two = tmp_path / "npm.env", tmp_path / "other.env"
    one.write_text("TECHI_EXTERNAL_NPM_SOURCE_IP=192.0.2.1\n")
    two.write_text("X=1\n")
    local = tmp_path / "local"
    local.mkdir()
    env = {
        **fake_path,
        "CALLS": str(calls),
        "TECHI_SEALED_DIR": str(local),
        "TECHI_EXTRA_ENV_FILES": f"{one} {two}",
        "TECHI_COMPOSE_OVERLAYS": "compose.onprem.yaml",
    }
    Path(env["TECHI_ENV_FILE"]).write_text("TECHI_BACKUP_DIR=/run/x\n")
    subprocess.run(
        ["bash", str(script), "--execute"], env=env, capture_output=True, text=True, check=False
    )
    docker_calls = [line for line in calls.read_text().splitlines() if line.startswith("docker ")]
    assert docker_calls, calls.read_text()
    first = docker_calls[0]
    expected = f"--env-file {env['TECHI_ENV_FILE']} --env-file {one} --env-file {two} -f"
    assert expected in first and "compose.onprem.yaml" in first
    staging_calls = [
        line for line in calls.read_text().splitlines() if line.startswith("ctl staging")
    ]
    assert staging_calls == [f"ctl staging --env-file {env['TECHI_ENV_FILE']}"]


@posix_shell
def test_backup_run_without_extra_env_files_is_unchanged(
    fake_path: dict[str, str], tmp_path: Path
) -> None:
    script = (DEPLOY / "bin" / "techi-backup-run").read_text()
    assert 'ENV_FILE="${TECHI_ENV_FILE:-$PROJECT/techi.env}"' in script
    assert '"$CTL" staging --env-file "$ENV_FILE"' in script


@posix_shell
def test_a_second_cycle_is_refused_before_it_touches_or_records_anything(
    fake_path: dict[str, str], tmp_path: Path
) -> None:
    result = _run(
        {**fake_path, "FLOCK_STATUS": "1"}, _staging(tmp_path, on_tmpfs=False), "--execute"
    )
    assert result.returncode == 2 and "another backup cycle is running" in result.stderr
    assert not Path(fake_path["MARKER"]).exists()


@posix_shell
@pytest.mark.parametrize("failing", ["recover", "staging", "space"])
def test_a_refused_cycle_is_recorded_and_starts_no_job(
    fake_path: dict[str, str], tmp_path: Path, failing: str
) -> None:
    """2026-12-22: two refused cycles left no trace in the dashboard record."""
    kit = tmp_path / "kit"
    kit.mkdir()
    script = kit / "techi-backup-run"
    shutil.copy(DEPLOY / "bin" / script.name, script)
    ctl = kit / "techi-backupctl"
    ctl.write_text("""#!/bin/sh
printf '%s\n' "$*" >> "$CALLS"
if [ "$1" = "$FAILING" ]; then exit 2; fi
case "$1" in recover|staging) printf '%s\n' '{"staging":"synthetic staging"}' ;; esac
""")
    ctl.chmod(0o755)
    calls = tmp_path / "calls"
    env = {**fake_path, "CALLS": str(calls), "FAILING": failing}
    result = subprocess.run(
        ["bash", str(script), "--execute"], env=env, capture_output=True, text=True, check=False
    )
    assert result.returncode == 2, result.stderr
    lines = calls.read_text().splitlines()
    assert lines[0].startswith("record start ")
    assert lines[1].startswith("recover ") and lines[1].endswith(" --apply")
    step = "space" if failing == "space" else "staging"
    assert lines[-1].startswith("record failed ") and lines[-1].endswith(f"--step {step}")
    assert not Path(fake_path["MARKER"]).exists()  # docker was never called


def test_offsite_templates_guard_the_mount_identity_and_hold_placeholders_only() -> None:
    """P0-08: every off-VM consumer checks the mount identity; the prune ships as a dry run; the
    health check observes without mounting; no address, user or secret path is in Git."""
    import re

    offsite = DEPLOY / "host" / "offsite"
    backup_dropin = (offsite / "92-offsite.conf").read_text()
    for line in ("TECHI_OFFSITE_MOUNT=/mnt/qnapbackup", "TECHI_OFFSITE_DIR=/mnt/qnapbackup/<OFFSITE_SUBDIR>",
                 "TECHI_OFFSITE_ID=<OFFSITE_ID>", "TECHI_OFFSITE_FSTYPE=nfs4"):  # fmt: skip
        assert f'Environment="{line}"' in backup_dropin
    health = (offsite / "92-offsite-healthcheck.conf").read_text()
    assert 'Environment="TECHI_OFFSITE_ID=<OFFSITE_ID>"' in health
    directives = [ln for ln in health.splitlines() if ln and not ln.startswith("#")]
    assert not any(ln.startswith(("ExecStart", "Wants=", "Requires=")) for ln in directives)
    assert 'Environment="TECHI_OFFSITE_MAX_AGE_HOURS=7"' in health  # QA M1: 26 in full/local mode
    prune = (offsite / "techi-backup-offsite-prune.service").read_text()
    assert 'Environment="TECHI_OFFSITE_MAX_AGE_HOURS=7"' in prune
    assert "TECHI_BACKUP_MODE is full" in prune and "TECHI_BACKUP_MODE is full" in backup_dropin
    for line in (ln for ln in prune.splitlines() if ln.startswith("ExecStart")):
        assert "--mount /mnt/qnapbackup --expect-id <OFFSITE_ID> --expect-fstype nfs4" in line
        assert "--apply" not in line  # deleting off-VM sets needs the operator's approval
        assert "--max-age-hours" not in line  # the limit follows TECHI_OFFSITE_MAX_AGE_HOURS
    mount = (offsite / "mnt-qnapbackup.mount").read_text()
    assert "What=<QNAP_HOST>:<EXPORT_PATH>" in mount and "vers=4.1" in mount and ",soft," in mount
    for path in offsite.iterdir():
        text = path.read_text()
        assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", text), path.name  # no address
        assert "password=" not in text.lower(), path.name
