"""INFRA-04 C-1/C-3: the on-prem overlay (compose.onprem.yaml) on top of compose.yaml."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tools.ci.check_ci_policy import check_compose, load_compose

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "compose.onprem.yaml"
DIGEST = "@sha256:" + "a" * 64
SYNTHETIC = {
    "TECHI_POSTGRES_IMAGE": "postgres:18.7-alpine@sha256:" + "c" * 64,
    "TECHI_API_IMAGE": "techi-api" + DIGEST,
    "TECHI_BACKUP_IMAGE": "techi-backup" + DIGEST,
    "TECHI_DOMAIN": "techi.example.org",
    "TECHI_EDGE_PROXY_IP": "172.31.250.10",
    "TECHI_API_INGRESS_IP": "172.31.250.3",
    "TECHI_INGRESS_SUBNET": "172.31.250.0/24",
    "TECHI_ADMIN_NETWORKS": "",
    "TECHI_PGDATA_DIR": "/srv/techi/pgdata",
}


@pytest.fixture(scope="module")
def overlay() -> dict[str, Any]:
    return load_compose(OVERLAY)


def test_policy_accepts_it() -> None:
    assert check_compose(OVERLAY) == []


def test_no_build_and_only_required_image_variables(overlay: dict[str, Any]) -> None:
    for name, service in overlay["services"].items():
        assert service.get("build") is None, name
        image = service.get("image")
        if image is not None:
            assert image.startswith("${TECHI_") and ":?" in image, (name, image)


def test_no_literal_address_or_domain() -> None:
    text = "\n".join(line.split("#", 1)[0] for line in OVERLAY.read_text().splitlines())
    assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", text.replace("127.0.0.1", ""))
    assert "example" not in text


def test_pgdata_is_a_required_bind(overlay: dict[str, Any]) -> None:
    opts = overlay["volumes"]["pgdata"]["driver_opts"]
    assert opts["type"] == "none" and opts["o"] == "bind"
    assert opts["device"].startswith("${TECHI_PGDATA_DIR:?")


def compose_config(tmp_path: Path, *profiles: str, **overrides: str) -> dict[str, Any]:
    docker = shutil.which("docker")
    if docker is None or subprocess.run([docker, "compose", "version"], capture_output=True,
                                         check=False).returncode != 0:  # fmt: skip
        pytest.skip("docker compose is not available")
    secrets = tmp_path / "secrets"
    secrets.mkdir(exist_ok=True)
    for name in ("techi_db_password", "techi_db_password_pg", "techi_kek_v1",
                 "techi_session_key"):  # fmt: skip
        (secrets / name).write_text("synthetic")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("TECHI_", "MAQ_"))}
    env.update({"TECHI_SECRETS_DIR": str(secrets), "TECHI_BACKUP_DIR": str(tmp_path / "staging"),
                **SYNTHETIC, **overrides})  # fmt: skip
    args = [docker, "compose", "-f", str(ROOT / "compose.yaml"), "-f", str(OVERLAY)]
    for profile in profiles:
        args += ["--profile", profile]
    result = subprocess.run([*args, "config", "--format", "json"], capture_output=True,
                            text=True, env=env, cwd=ROOT, check=False)  # fmt: skip
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="Linux deployment target: the Windows runner's Docker is a Windows engine",
)
class TestMergedConfiguration:
    def test_publishes_nothing_and_builds_nothing(self, tmp_path: Path) -> None:
        services = compose_config(tmp_path, "backup")["services"]
        assert "proxy" not in services
        for name, service in services.items():
            assert not service.get("ports"), name
            assert "build" not in service, name

    def test_database_isolation_and_bind(self, tmp_path: Path) -> None:
        config = compose_config(tmp_path)
        services, networks = config["services"], config["networks"]
        assert set(services["postgres"]["networks"]) == {"backend"}
        assert set(services["migrate"]["networks"]) == {"backend"}
        assert networks["backend"]["internal"] is True
        assert networks["ingress"]["internal"] is True
        assert "edge" not in networks
        pgdata = config["volumes"]["pgdata"]
        assert pgdata["driver_opts"] == {"type": "none", "o": "bind",
                                         "device": "/srv/techi/pgdata"}  # fmt: skip

    def test_hardening_survives_the_merge(self, tmp_path: Path) -> None:
        services = compose_config(tmp_path, "backup")["services"]
        for name, service in services.items():
            assert service.get("cap_drop") == ["ALL"], name
            assert "no-new-privileges:true" in service.get("security_opt", []), name
            assert not service.get("privileged"), name
            assert service.get("mem_limit") and service.get("pids_limit"), name
            assert service.get("cpus"), name

    def test_api_env(self, tmp_path: Path) -> None:
        env = compose_config(tmp_path)["services"]["api"]["environment"]
        assert env["MAQ_DEPLOYMENT_TOPOLOGY"] == "single_host"
        assert env["MAQ_API_REQUIRE_POSTGRES"] == "1"
        assert env["MAQ_API_ENABLE_PAID_ANALYSIS"] == "0"
        assert env["MAQ_API_ADMIN_NETWORKS"] == ""

    @pytest.mark.parametrize("missing", ["TECHI_PGDATA_DIR", "TECHI_API_IMAGE",
                                         "TECHI_INGRESS_SUBNET"])  # fmt: skip
    def test_required_values_fail_closed(self, tmp_path: Path, missing: str) -> None:
        with pytest.raises(AssertionError, match=missing):
            compose_config(tmp_path, **{missing: ""})
