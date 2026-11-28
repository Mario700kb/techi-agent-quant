from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest

from deploy.techi_ops.common import Refused

if os.name != "posix":
    pytest.skip("Host policy checks require a POSIX host.", allow_module_level=True)

from deploy.techi_ops import host_policy


def policy_data() -> dict[str, object]:
    return {
        "agent": "example_job",
        "administrator": "example_admin",
        "recovery": "example_recovery",
        "management_networks": ["192.168.10.0/24", "fd00:15::/64"],
        "remote_management": {
            "service": "example-management.service",
            "account": "example_management",
            "state_directory": "example-management",
        },
    }


def write_policy(path: Path, data: dict[str, object]) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_render_candidates_are_scoped(tmp_path: Path) -> None:
    policy = host_policy.load_policy(write_policy(tmp_path / "policy.json", policy_data()))
    output = tmp_path / "candidate"
    host_policy.render_policy(policy, output)

    sudoers = (output / "techi-agent.sudoers").read_text()
    assert sudoers == (
        "example_job ALL=(root) PASSWD: NOSETENV: "
        "/usr/bin/systemctl is-active --quiet techi.service\n"
    )
    sshd = (output / "techi-management.sshd").read_text()
    assert "Match User example_job,example_admin Address *,!192.168.10.0/24,!fd00:15::/64" in sshd
    assert "DenyUsers example_job example_admin" in sshd
    assert "PasswordAuthentication no" in sshd
    assert "AuthenticationMethods" not in sshd  # Existing MFA chains still apply.
    assert "DisableForwarding yes" in sshd
    assert "example_recovery" not in sshd + sudoers
    rmm = output / "example-management.service.d/90-techi-hardening.conf"
    assert "User=example_management\nGroup=\nSupplementaryGroups=\n" in rmm.read_text()
    assert "CapabilityBoundingSet=\n" in rmm.read_text()
    assert "NoNewPrivileges=yes\n" in rmm.read_text()
    assert "ProtectSystem=strict\n" in rmm.read_text()
    assert (
        "StateDirectory=\nStateDirectory=example-management\nStateDirectoryMode=0700\n"
        in rmm.read_text()
    )
    assert output.stat().st_mode & 0o777 == 0o700
    assert all(path.stat().st_mode & 0o777 == 0o600 for path in output.rglob("*") if path.is_file())
    with pytest.raises(Refused, match="new output directory"):
        host_policy.render_policy(policy, output)
    assert (output / "techi-agent.sudoers").read_text() == sudoers


def test_render_without_selecting_remote_management(tmp_path: Path) -> None:
    data = policy_data()
    del data["remote_management"]
    path = write_policy(tmp_path / "policy.json", data)
    assert (
        host_policy.main(["render", "--policy", str(path), "--output", str(tmp_path / "out")]) == 0
    )
    assert len(list((tmp_path / "out").iterdir())) == 2


@pytest.mark.parametrize(
    "overrides",
    [
        {"agent": "root"},
        {"agent": "bad\nname"},
        {"recovery": "example_admin"},
        {"management_networks": []},
        {"management_networks": ["0.0.0.0/0"]},
        {"management_networks": ["198.51.100.0/24"]},
        {"management_networks": ["192.168.10.1/24"]},
        {"management_networks": ["192.168.10.1\nPermitRootLogin yes"]},
        {"management_networks": ["fd00:15::%eth0/128"]},
        {
            "remote_management": {
                "service": "sshd.service",
                "account": "worker",
                "state_directory": "state",
            }
        },
        {
            "remote_management": {
                "service": "../../invalid",
                "account": "worker",
                "state_directory": "state",
            }
        },
        {
            "remote_management": {
                "service": "example.service",
                "account": "worker",
                "state_directory": "../common",
            }
        },
    ],
)
def test_policy_rejects_unsafe_inputs(tmp_path: Path, overrides: dict[str, object]) -> None:
    with pytest.raises(Refused):
        host_policy.load_policy(write_policy(tmp_path / "policy.json", policy_data() | overrides))


@pytest.mark.parametrize(
    ("shell_uid", "primary_gid", "groups", "expected"),
    [
        (1001, 1001, [1001], None),
        (0, 1001, [1001], "privileged or existing role UID"),
        (1001, 1001, [1001, 2000], "inherits a privileged group"),
        (1001, 0, [0], "inherits a privileged group"),
        (1002, 1001, [1001], "privileged or existing role UID"),
    ],
)
def test_checks_role_uids_and_groups(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    shell_uid: int,
    primary_gid: int,
    groups: list[int],
    expected: str | None,
) -> None:
    policy = host_policy.load_policy(write_policy(tmp_path / "policy.json", policy_data()))
    identities = {
        policy.agent: SimpleNamespace(pw_uid=shell_uid, pw_gid=primary_gid),
        policy.administrator: SimpleNamespace(pw_uid=1002, pw_gid=1002),
        policy.recovery: SimpleNamespace(pw_uid=1003, pw_gid=1003),
        "example_management": SimpleNamespace(
            pw_uid=1004, pw_gid=1004, pw_shell="/usr/sbin/nologin"
        ),
    }
    monkeypatch.setattr(host_policy.pwd, "getpwnam", identities.__getitem__)
    monkeypatch.setattr(
        os, "getgrouplist", lambda name, gid: groups if name == policy.agent else [gid]
    )
    monkeypatch.setattr(
        host_policy.grp,
        "getgrgid",
        lambda gid: SimpleNamespace(gr_name="docker" if gid == 2000 else "plain"),
    )
    if expected:
        with pytest.raises(Refused, match=expected):
            host_policy.check_accounts(policy)
    else:
        host_policy.check_accounts(policy)
        identities["example_management"].pw_shell = "/bin/sh"
        with pytest.raises(Refused, match="non-login shell"):
            host_policy.check_accounts(policy)


def test_credentials_only_check_metadata(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A Linux system temporary directory may have a globally writable ancestor.
    with TemporaryDirectory(dir=Path.home()) as workspace:
        directory = Path(workspace) / "private"
        directory.mkdir(mode=0o700)
        path = directory / "credential"
        path.touch(mode=0o400)
        # Resolve the platform's temporary file path, without resolving credential symlinks.
        path = path.parent.resolve() / path.name
        monkeypatch.setattr(
            Path, "open", lambda *args, **kwargs: pytest.fail("read credential contents")
        )
        args = ["check-credential", "--file", str(path), "--owner-uid", str(os.getuid())]
        assert host_policy.main(args) == 0
        assert capsys.readouterr().out == "Credential metadata passed.\n"

        path.chmod(0o440)
        assert host_policy.main(args) == 2
        path.chmod(0o400)
        link = path.with_name("linked")
        link.hardlink_to(path)
        assert host_policy.main(args) == 2
        link.unlink()
        link.symlink_to(path)
        with pytest.raises(Refused, match="single-link regular file"):
            host_policy.check_credential(link, os.getuid())
        with pytest.raises(Refused, match="expected UID"):
            host_policy.check_credential(path, os.getuid() + 1)
        directory.chmod(0o750)
        assert host_policy.main(args) == 2
        assert "credential" not in capsys.readouterr().err


def test_native_sudoers_syntax(tmp_path: Path) -> None:
    executable = shutil.which("visudo")
    if executable is None:
        pytest.skip("visudo is unavailable")
    policy = host_policy.load_policy(write_policy(tmp_path / "policy.json", policy_data()))
    output = tmp_path / "candidate"
    host_policy.render_policy(policy, output)
    result = subprocess.run(
        [executable, "-c", "-f", str(output / "techi-agent.sudoers")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("user", "address", "denied", "restricted"),
    [
        ("example_job", "192.168.10.21", False, True),
        ("example_admin", "fd00:15::21", False, True),
        ("example_job", "203.0.113.21", True, True),
        ("example_admin", "fd00:16::21", True, True),
        ("example_recovery", "203.0.113.21", False, False),
    ],
)
def test_native_ssh_context(
    tmp_path: Path, user: str, address: str, denied: bool, restricted: bool
) -> None:
    executable = shutil.which("sshd")
    if executable is None:
        pytest.skip("sshd is unavailable")
    policy = host_policy.load_policy(write_policy(tmp_path / "policy.json", policy_data()))
    output = tmp_path / "candidate"
    host_policy.render_policy(policy, output)
    candidate = tmp_path / "staged-sshd"
    candidate.write_text(
        "PubkeyAuthentication yes\n"
        "KbdInteractiveAuthentication yes\n"
        "AuthenticationMethods publickey,keyboard-interactive\n"
        "PasswordAuthentication yes\n" + (output / "techi-management.sshd").read_text(),
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            executable,
            "-T",
            "-G",
            "-f",
            str(candidate),
            "-C",
            f"user={user},host=localhost,addr={address}",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if "unknown option" in result.stderr.lower() or "option -- G" in result.stderr:
        pytest.skip("Installed sshd lacks host-key-free syntax checking (-G).")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert any(line == f"denyusers {user}" for line in lines) is denied
    assert ("passwordauthentication no" in lines) is restricted
    assert ("disableforwarding yes" in lines) is restricted
    assert "authenticationmethods publickey,keyboard-interactive" in lines
