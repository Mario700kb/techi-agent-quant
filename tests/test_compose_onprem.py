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

    def test_backup_jobs_have_the_memory_the_health_check_assumes(self, tmp_path: Path) -> None:
        """2026-12-22: the 294 MB state archive did not fit into 256m; the dump job was next (2 x 129 MB)."""
        from deploy.techi_ops.monitor import JOB_MEMORY_BYTES

        services = compose_config(tmp_path, "backup")["services"]
        for name in ("backup", "restore", "state-snapshot"):
            assert int(services[name]["mem_limit"]) == JOB_MEMORY_BYTES, name
        assert services["state-snapshot"]["healthcheck"] == {"disable": True}

    def test_api_env(self, tmp_path: Path) -> None:
        env = compose_config(tmp_path)["services"]["api"]["environment"]
        assert env["MAQ_DEPLOYMENT_TOPOLOGY"] == "single_host"
        assert env["MAQ_API_REQUIRE_POSTGRES"] == "1"
        assert env["MAQ_API_ENABLE_PAID_ANALYSIS"] == "0"  # off unless the host turns it on
        assert env["MAQ_API_ADMIN_NETWORKS"] == ""
        assert env["MAQ_BINANCE_ENABLED"] == "0"  # Phase 3.4: off unless the host turns it on
        assert env["MAQ_BINANCE_REACHABILITY_PASSED"] == ""

    def test_binance_feed_is_a_host_switch_behind_the_gate(self, tmp_path: Path) -> None:
        from maq_api.settings import ApiSettings

        env = compose_config(tmp_path, TECHI_ENABLE_BINANCE="1",
                             TECHI_BINANCE_REACHABILITY_PASSED="2026-11-22")["services"]["api"][
            "environment"
        ]  # fmt: skip
        settings = ApiSettings.from_env(
            {k: env[k] for k in ("MAQ_BINANCE_ENABLED", "MAQ_BINANCE_REACHABILITY_PASSED")}
        )
        assert settings.binance_enabled and settings.binance_reachability_passed == "2026-11-22"
        assert not ApiSettings.from_env({"MAQ_BINANCE_ENABLED": "yes"}).binance_enabled

    @pytest.mark.parametrize(("value", "expected"), [("1", "1"), ("0", "0"), ("yes", "yes")])
    def test_paid_analysis_is_a_host_switch(self, tmp_path: Path, value: str,
                                            expected: str) -> None:  # fmt: skip
        """ADR-0018 decision 1: only the host env enables it; the api accepts exactly "1"."""
        env = compose_config(tmp_path, TECHI_ENABLE_PAID_ANALYSIS=value)["services"]["api"][
            "environment"
        ]
        assert env["MAQ_API_ENABLE_PAID_ANALYSIS"] == expected
        from maq_api.settings import ApiSettings

        enabled = ApiSettings.from_env(
            {"MAQ_API_ENABLE_PAID_ANALYSIS": expected}
        ).paid_analysis_enabled
        assert enabled is (expected == "1")

    @pytest.mark.parametrize("missing", ["TECHI_PGDATA_DIR", "TECHI_API_IMAGE",
                                         "TECHI_INGRESS_SUBNET"])  # fmt: skip
    def test_required_values_fail_closed(self, tmp_path: Path, missing: str) -> None:
        with pytest.raises(AssertionError, match=missing):
            compose_config(tmp_path, **{missing: ""})


EDGE_OVERLAY = ROOT / "compose.onprem.edge.yaml"


def edge_config(tmp_path: Path, **overrides: str) -> dict[str, Any]:
    """Path T: compose.yaml + compose.onprem.yaml + compose.onprem.edge.yaml."""
    return compose_config_with(tmp_path, [OVERLAY, EDGE_OVERLAY], **overrides)


def compose_config_with(tmp_path: Path, overlays: list[Path], **overrides: str) -> dict[str, Any]:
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
                "TECHI_EDGE_IMAGE": "sha256:" + "e" * 64, **SYNTHETIC, **overrides})  # fmt: skip
    args = [docker, "compose", "-f", str(ROOT / "compose.yaml")]
    for overlay in overlays:
        args += ["-f", str(overlay)]
    result = subprocess.run([*args, "config", "--format", "json"], capture_output=True,
                            text=True, env=env, cwd=ROOT, check=False)  # fmt: skip
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="Linux deployment target: the Windows runner's Docker is a Windows engine",
)
class TestLoopbackEdge:
    """C-10 / B1 §9.2 Path T: the edge publishes on the VM's loopback only."""

    def test_only_the_proxy_publishes_and_only_on_loopback(self, tmp_path: Path) -> None:
        services = edge_config(tmp_path)["services"]
        assert set(services) == {"postgres", "migrate", "api", "proxy"}
        published = {n: s["ports"] for n, s in services.items() if s.get("ports")}
        assert set(published) == {"proxy"}
        assert [(p["host_ip"], p["published"], p["target"]) for p in published["proxy"]] == [
            ("127.0.0.1", "8443", 8443)]  # fmt: skip
        for name, service in services.items():
            assert "build" not in service, name

    def test_edge_image_is_required_and_pinned(self, tmp_path: Path) -> None:
        assert edge_config(tmp_path)["services"]["proxy"]["image"] == "sha256:" + "e" * 64
        with pytest.raises(AssertionError, match="TECHI_EDGE_IMAGE"):
            edge_config(tmp_path, TECHI_EDGE_IMAGE="")

    def test_api_matches_the_local_trust_model(self, tmp_path: Path) -> None:
        config = edge_config(tmp_path)
        api, proxy = config["services"]["api"], config["services"]["proxy"]
        env = api["environment"]
        assert env["MAQ_API_PUBLIC_ORIGIN"] == "https://localhost:8443"
        assert env["MAQ_API_ALLOWED_HOSTS"] == "localhost,127.0.0.1"
        assert env["MAQ_API_TRUSTED_PROXIES"] == proxy["networks"]["edge"]["ipv4_address"]
        assert env["MAQ_API_ADMIN_NETWORKS"] == ""  # empty unless the window is open
        assert api["networks"]["edge"]["ipv4_address"] == "172.30.0.3"
        assert set(config["services"]["postgres"]["networks"]) == {"backend"}
        assert config["networks"]["backend"]["internal"] is True
        assert proxy["user"] == "10002:10002" and proxy["read_only"] is True
        assert proxy["cap_drop"] == ["ALL"]


LAN_OVERLAY = ROOT / "compose.onprem.lan.yaml"
LAN = {"TECHI_EDGE_IP": "10.20.30.40", "TECHI_EDGE_DATA_DIR": "/var/lib/techi/edge-data"}


def site_block(path: Path, address: str) -> list[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    start = lines.index(f"{address} {{")
    return lines[start + 1 : lines.index("}", start)]


def test_onprem_caddyfile_keeps_every_proxy_rule() -> None:
    """The LAN Caddyfile differs only in the site address, default_sni and the catch-all port."""
    original = site_block(ROOT / "docker/caddy/Caddyfile", "https://localhost:8443")
    onprem = ROOT / "docker/caddy/Caddyfile.onprem"
    assert site_block(onprem, "https://{$TECHI_EDGE_IP}:8443") == original
    text = onprem.read_text(encoding="utf-8")
    assert "\tdefault_sni {$TECHI_EDGE_IP}" in text and "admin off" in text
    assert site_block(onprem, "https://:8443") == ["\ttls internal", "\tabort"]


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="Linux deployment target: the Windows runner's Docker is a Windows engine",
)
class TestLanEdge:
    """C-10 LAN variant: the edge on the VM's LAN address only; origin = that address."""

    def config(self, tmp_path: Path, **overrides: str) -> dict[str, Any]:
        return compose_config_with(tmp_path, [OVERLAY, EDGE_OVERLAY, LAN_OVERLAY],
                                   **{**LAN, **overrides})  # fmt: skip

    def test_publishes_only_the_lan_address(self, tmp_path: Path) -> None:
        services = self.config(tmp_path)["services"]
        published = {n: s["ports"] for n, s in services.items() if s.get("ports")}
        assert set(published) == {"proxy"}
        assert [(p["host_ip"], p["published"], p["target"]) for p in published["proxy"]] == [
            ("10.20.30.40", "8443", 8443)]  # fmt: skip

    def test_origin_hosts_and_admin_network(self, tmp_path: Path) -> None:
        env = self.config(tmp_path)["services"]["api"]["environment"]
        assert env["MAQ_API_PUBLIC_ORIGIN"] == "https://10.20.30.40:8443"
        assert env["MAQ_API_ALLOWED_HOSTS"] == "10.20.30.40,127.0.0.1"
        assert env["MAQ_API_TRUSTED_PROXIES"] == "172.30.0.2"
        assert env["MAQ_API_ADMIN_NETWORKS"] == ""

    def test_caddy_files_and_hardening(self, tmp_path: Path) -> None:
        proxy = self.config(tmp_path)["services"]["proxy"]
        mounts = {(v["source"].rsplit("/", 1)[-1], v["target"], v.get("read_only", False))
                  for v in proxy["volumes"]}  # fmt: skip
        assert mounts == {("Caddyfile.onprem", "/etc/caddy/Caddyfile", True),
                          ("edge-data", "/data", False)}  # fmt: skip
        assert proxy["tmpfs"] == ["/config:uid=10002,gid=10002,mode=0700"]
        assert proxy["environment"]["TECHI_EDGE_IP"] == "10.20.30.40"
        assert proxy["user"] == "10002:10002" and proxy["read_only"] is True
        assert proxy["cap_drop"] == ["ALL"]

    @pytest.mark.parametrize("missing", ["TECHI_EDGE_IP", "TECHI_EDGE_DATA_DIR"])
    def test_required_values_fail_closed(self, tmp_path: Path, missing: str) -> None:
        with pytest.raises(AssertionError, match=missing):
            self.config(tmp_path, **{missing: ""})
