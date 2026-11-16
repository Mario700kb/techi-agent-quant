"""R5-B6: the preflight is read-only and fails closed on every unsafe setting."""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from pathlib import Path

import pytest

from deploy.techi_ops import preflight
from deploy.techi_ops.common import Result
from tests.markers import POSIX, posix_only

UID = os.getuid() if hasattr(os, "getuid") else 0  # Windows has no getuid
DIGEST = "@sha256:" + "a" * 64
GOOD = {
    "TECHI_DOMAIN": "techi.example.org",
    "TECHI_EDGE_PROXY_IP": "172.31.250.10",
    "TECHI_API_INGRESS_IP": "172.31.250.3",
    "TECHI_INGRESS_SUBNET": "172.31.250.0/24",
    "TECHI_ADMIN_NETWORKS": "172.18.0.1/32",
    "TECHI_API_IMAGE": "sha256:" + "b" * 64,
    "TECHI_BACKUP_IMAGE": "techi-backup" + DIGEST,
    "TECHI_POSTGRES_IMAGE": "postgres:18.7-trixie" + DIGEST,
}


@pytest.fixture
def layout(tmp_path: Path) -> dict[str, Path]:
    secrets = tmp_path / "secrets"
    secrets.mkdir(mode=0o700)
    secrets.chmod(0o700)
    (secrets / "techi_db_password").write_text("same-password-123")
    (secrets / "techi_db_password_pg").write_text("same-password-123")
    (secrets / "techi_kek_v1").write_bytes(os.urandom(32))
    (secrets / "techi_session_key").write_text("s" * 48)
    for path in secrets.iterdir():
        path.chmod(0o400)
    staging = tmp_path / "staging"
    staging.mkdir(mode=0o700)
    staging.chmod(0o700)
    mounts = tmp_path / "mounts"
    mounts.write_text(f"tmpfs {staging} tmpfs rw 0 0\n/dev/sda / ext4 rw 0 0\n")
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:        4006432 kB\n")
    env = tmp_path / "techi.env"
    write_env(env, {**GOOD, "TECHI_SECRETS_DIR": str(secrets), "TECHI_BACKUP_DIR": str(staging)})
    return {"env": env, "secrets": secrets, "staging": staging, "mounts": mounts,
            "meminfo": meminfo, "tmp": tmp_path}  # fmt: skip


def write_env(path: Path, values: dict[str, str]) -> None:
    path.write_text("# synthetic\n" + "".join(f"{k}={v}\n" for k, v in values.items()))
    path.chmod(0o640)


def run(layout: dict[str, Path], *extra: str, runner=None) -> tuple[int, dict]:
    import contextlib
    import io

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = preflight.main(["--env-file", str(layout["env"]), "--api-uid", str(UID),
                               "--pg-uid", str(UID), "--meminfo", str(layout["meminfo"]),
                               "--mounts", str(layout["mounts"]), "--json", *extra],
                              runner)  # fmt: skip
    return code, json.loads(out.getvalue())


def failures(report: dict) -> str:
    return " | ".join(r["detail"] for r in report["results"] if r["status"] == "FAIL")


@posix_only
def test_a_correct_layout_passes(layout: dict[str, Path]) -> None:
    code, report = run(layout)
    assert code == 0, failures(report)


def edit(layout: dict[str, Path], **changes: str) -> None:
    values = preflight.parse_env_file(layout["env"])
    values.update(changes)
    write_env(layout["env"], {k: v for k, v in values.items() if v != "<drop>"})


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"TECHI_DOMAIN": "<drop>"}, "missing: TECHI_DOMAIN"),
        ({"TECHI_ADMIN_NETWORKS": "<drop>"}, "missing: TECHI_ADMIN_NETWORKS"),
        ({"TECHI_DB_PASSWORD": "hunter2"}, "secret-looking"),
        ({"TECHI_NOTE": "postgresql://u:pw@db/x"}, "secret-looking"),
        ({"TECHI_API_IMAGE": "techi-api:latest"}, "immutable"),
        ({"TECHI_POSTGRES_IMAGE": "postgres:18.6-bookworm" + DIGEST}, "CI-only"),
        ({"TECHI_DOMAIN": "localhost"}, "public DNS"),
        ({"TECHI_INGRESS_SUBNET": "203.0.113.0/24"}, "private network"),  # RFC 5737
        ({"TECHI_API_INGRESS_IP": "172.31.251.3"}, "inside the ingress subnet"),
        ({"TECHI_EDGE_PROXY_IP": "172.31.250.1"}, "gateway"),
        ({"TECHI_EDGE_PROXY_IP": "172.31.250.3"}, "different addresses"),
        ({"TECHI_ADMIN_NETWORKS": "0.0.0.0/0"}, "not private"),
        ({"TECHI_ADMIN_NETWORKS": "198.51.100.0/24"}, "not private"),  # RFC 5737
        ({"TECHI_ADMIN_NETWORKS": "172.31.0.0/16"}, "overlaps the ingress subnet"),
    ],
)
def test_unsafe_env_fails(layout: dict[str, Path], changes: dict, message: str) -> None:
    edit(layout, **changes)
    code, report = run(layout)
    assert code == 1 and message in failures(report), failures(report)


@posix_only
def test_secret_files_are_checked_without_printing_values(layout: dict[str, Path]) -> None:
    secrets = layout["secrets"]
    (secrets / "techi_db_password_pg").chmod(0o600)
    (secrets / "techi_db_password_pg").write_text("different-password")
    (secrets / "techi_db_password_pg").chmod(0o400)
    (secrets / "techi_kek_v1").chmod(0o600)
    (secrets / "techi_kek_v1").write_bytes(b"short")
    (secrets / "techi_session_key").chmod(0o444)
    code, report = run(layout)
    text = failures(report)
    assert code == 1
    assert "differ" in text and "32 bytes" in text and "techi_session_key must be mode 0400" in text
    assert "different-password" not in json.dumps(report) and "same-password" not in json.dumps(
        report)  # fmt: skip


@posix_only
def test_wrong_owner_and_directory_mode(layout: dict[str, Path]) -> None:
    layout["secrets"].chmod(0o755)
    _, report = run(layout, "--api-uid", str(UID + 1))
    text = failures(report)
    assert "must be 0700" in text and f"owned by UID {UID + 1}" in text


@posix_only
def test_staging_must_be_tmpfs(layout: dict[str, Path]) -> None:
    layout["mounts"].write_text("/dev/sda / ext4 rw 0 0\n")
    code, report = run(layout)
    assert code == 1 and "not on tmpfs" in failures(report)


def test_one_gigabyte_host_fails(layout: dict[str, Path]) -> None:
    layout["meminfo"].write_text("MemTotal:        1004032 kB\n")
    code, report = run(layout)
    assert code == 1 and "resize the plan" in failures(report)


def test_recipients_with_a_private_key_fail(layout: dict[str, Path]) -> None:
    recipients = layout["tmp"] / "recipients.txt"
    recipients.write_text("AGE-SECRET-KEY-1ABCDEF\n")
    code, report = run(layout, "--recipients", str(recipients))
    assert code == 1 and "private age key" in failures(report)


def test_compose_check(layout: dict[str, Path]) -> None:
    def runner(services: dict) -> object:
        def call(_args: Sequence[str]) -> Result:
            return Result(0, json.dumps({"services": services}), "")

        return call

    ok = {"api": {}, "postgres": {}, "migrate": {}}
    if POSIX:  # elsewhere the secrets/staging checks fail first (POSIX modes and owners)
        assert run(layout, "--compose", runner=runner(ok))[0] == 0
    code, report = run(
        layout,
        "--compose",
        runner=runner(
            {**ok, "proxy": {"ports": [{"published": "8443"}]}, "migrate": {"build": {}}}
        ),
    )
    text = failures(report)
    assert code == 1 and "publish ports: proxy" in text and "build on the VM: migrate" in text


def test_the_preflight_writes_nothing(layout: dict[str, Path]) -> None:
    before = {p: p.stat().st_mtime_ns for p in layout["tmp"].rglob("*")}
    run(layout)
    assert {p: p.stat().st_mtime_ns for p in layout["tmp"].rglob("*")} == before


def test_admin_networks_set_is_a_warning(layout: dict[str, Path]) -> None:
    """R5-D P1-3: a client address behind NPM can be chosen; the cloud keeps it empty."""
    _, report = run(layout)
    warnings = [r["detail"] for r in report["results"] if r["status"] == "WARN"]
    assert any("TECHI_ADMIN_NETWORKS is set" in w for w in warnings)
    edit(layout, TECHI_ADMIN_NETWORKS="")
    _, report = run(layout)
    assert not any("TECHI_ADMIN_NETWORKS" in r["detail"] for r in report["results"])


@pytest.mark.parametrize(
    ("rules", "status"),
    [("-N DOCKER-USER\n-A DOCKER-USER -d 169.254.169.254/32 -j DROP\n-A DOCKER-USER -j RETURN\n",
      "PASS"),
     ("-N DOCKER-USER\n-A DOCKER-USER -j RETURN\n", "WARN"),
     ("-N DOCKER-USER\n-A DOCKER-USER -d 169.254.169.254/32 -j ACCEPT\n", "WARN")],
)  # fmt: skip
def test_metadata_block_check(layout: dict[str, Path], rules: str, status: str) -> None:
    calls: list[list[str]] = []

    def runner(args: Sequence[str]) -> Result:
        calls.append(list(args))
        return Result(0, rules, "")

    _, report = run(layout, "--check-metadata-block", runner=runner)
    result = next(r for r in report["results"] if r["check"] == "metadata")
    assert result["status"] == status and calls == [["iptables", "-S", "DOCKER-USER"]]


def test_metadata_template_matches_the_check() -> None:
    template = (
        Path(__file__).resolve().parents[1] / "deploy" / "host" / "docker-user-metadata.rules"
    )
    rule = next(line for line in template.read_text().splitlines() if line.startswith("-I"))
    assert rule == "-I DOCKER-USER -d 169.254.169.254/32 -j DROP"
