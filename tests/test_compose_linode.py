"""R5-B1: the cloud overlay (compose.linode.yaml) on top of compose.yaml.

Static checks read the overlay itself; the merged checks run ``docker compose config`` with
synthetic values (no image is pulled, nothing is started) when the Docker CLI is available.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tools.ci.check_ci_policy import check_compose, load_compose

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "compose.linode.yaml"
DIGEST = "@sha256:" + "a" * 64
SYNTHETIC = {
    "TECHI_POSTGRES_IMAGE": "postgres:18.6-bookworm@sha256:" + "c" * 64,
    "TECHI_API_IMAGE": "techi-api" + DIGEST,
    "TECHI_BACKUP_IMAGE": "techi-backup" + DIGEST,
    "TECHI_DOMAIN": "techi.example.org",
    "TECHI_EDGE_PROXY_IP": "172.31.250.10",
    "TECHI_API_INGRESS_IP": "172.31.250.3",
    "TECHI_INGRESS_SUBNET": "172.31.250.0/24",
    "TECHI_ADMIN_NETWORKS": "",
}
UID_10001_SECRETS = frozenset({"techi_db_password", "techi_kek_v1", "techi_session_key"})


@pytest.fixture(scope="module")
def overlay() -> dict[str, Any]:
    return load_compose(OVERLAY)["services"]


class TestOverlayFile:
    def test_policy_accepts_it(self) -> None:
        assert check_compose(OVERLAY) == []

    def test_caddy_is_profiled_out_without_a_port(self, overlay: dict[str, Any]) -> None:
        assert overlay["proxy"]["profiles"] == ["local-caddy"]
        assert overlay["proxy"]["ports"] is None  # `!reset`: removed from the merged service

    def test_no_build_and_only_required_image_variables(self, overlay: dict[str, Any]) -> None:
        for name, service in overlay.items():
            assert service.get("build") is None, name
            image = service.get("image")
            if image is not None:
                assert image.startswith("${TECHI_") and ":?" in image, (name, image)

    def test_no_literal_address_or_domain(self) -> None:
        import re

        text = "\n".join(line.split("#", 1)[0] for line in OVERLAY.read_text().splitlines())
        assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", text.replace("127.0.0.1", ""))
        assert "example" not in text and "linode.com" not in text

    def test_cloud_env_is_strict(self, overlay: dict[str, Any]) -> None:
        env = overlay["api"]["environment"]
        assert env["MAQ_API_REQUIRE_POSTGRES"] == "1" == overlay["migrate"]["environment"][
            "MAQ_API_REQUIRE_POSTGRES"]  # fmt: skip
        assert env["MAQ_LOG_FORMAT"] == "json"
        assert env["MAQ_API_ENABLE_PAID_ANALYSIS"] == "0"
        assert env["MAQ_API_TRUSTED_PROXIES"].startswith("${TECHI_EDGE_PROXY_IP:?")
        assert not any(k.endswith(("PASSWORD", "TOKEN", "KEY")) for k in env)

    def test_state_snapshot_has_no_network_and_no_secret(self, overlay: dict[str, Any]) -> None:
        snap = overlay["state-snapshot"]
        assert snap["network_mode"] == "none" and "secrets" not in snap
        assert snap["user"] == "10001:10001" and snap["read_only"] is True
        assert snap["cap_drop"] == ["ALL"] and snap["profiles"] == ["backup"]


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
    # The caller's environment minus anything TECHI_/MAQ_ (Docker needs HOME for its plugins).
    import os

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
    def test_default_services_publish_nothing_and_build_nothing(self, tmp_path: Path) -> None:
        config = compose_config(tmp_path)
        services = config["services"]
        assert set(services) == {"postgres", "migrate", "api"}  # no Caddy
        for name, service in services.items():
            assert not service.get("ports"), name
            assert "build" not in service, name

    def test_networks_isolate_the_database(self, tmp_path: Path) -> None:
        config = compose_config(tmp_path)
        services, networks = config["services"], config["networks"]
        assert set(services["postgres"]["networks"]) == {"backend"}
        assert set(services["migrate"]["networks"]) == {"backend"}
        assert set(services["api"]["networks"]) == {"ingress", "backend", "egress"}
        assert services["api"]["networks"]["ingress"]["ipv4_address"] == "172.31.250.3"
        assert networks["backend"]["internal"] is True
        assert networks["ingress"]["internal"] is True
        assert not networks["egress"].get("internal")
        assert "edge" not in networks  # the local Caddy network is not created

    def test_start_order_and_health(self, tmp_path: Path) -> None:
        services = compose_config(tmp_path)["services"]
        assert services["migrate"]["depends_on"]["postgres"]["condition"] == "service_healthy"
        assert (services["api"]["depends_on"]["migrate"]["condition"]
                == "service_completed_successfully")  # fmt: skip
        assert services["api"]["restart"] == "unless-stopped"
        assert services["migrate"]["restart"] == "no"
        assert "healthcheck" in services["postgres"]

    def test_limits_on_every_service(self, tmp_path: Path) -> None:
        services = compose_config(tmp_path, "backup")["services"]
        for name, service in services.items():
            assert service.get("mem_limit"), name
            assert service.get("pids_limit"), name
            assert service.get("cpus"), name

    def test_hardening_survives_the_merge(self, tmp_path: Path) -> None:
        services = compose_config(tmp_path, "backup")["services"]
        assert set(services) == {"postgres", "migrate", "api", "backup", "restore",
                                 "state-snapshot"}  # fmt: skip
        for name, service in services.items():
            assert service.get("cap_drop") == ["ALL"], name
            assert "no-new-privileges:true" in service.get("security_opt", []), name
            assert not service.get("privileged"), name
            assert "docker.sock" not in json.dumps(service.get("volumes", [])), name
            assert not service.get("ports"), name
            if UID_10001_SECRETS & {s["source"] for s in service.get("secrets", [])}:
                assert service.get("user") == "10001:10001", name
            for key, value in (service.get("environment") or {}).items():
                if any(word in key for word in ("PASSWORD", "TOKEN", "KEK", "SESSION_KEY")):
                    assert str(value).startswith("/run/secrets/"), (name, key)

    def test_cloud_values_reach_the_api(self, tmp_path: Path) -> None:
        env = compose_config(tmp_path)["services"]["api"]["environment"]
        assert env["MAQ_API_ALLOWED_HOSTS"] == "techi.example.org,127.0.0.1"
        assert env["MAQ_API_PUBLIC_ORIGIN"] == "https://techi.example.org"
        assert env["MAQ_API_TRUSTED_PROXIES"] == "172.31.250.10"
        assert env["MAQ_API_DATABASE_URL"].startswith("postgresql+psycopg://techi@postgres")

    @pytest.mark.parametrize("missing", ["TECHI_API_IMAGE", "TECHI_DOMAIN", "TECHI_EDGE_PROXY_IP",
                                         "TECHI_INGRESS_SUBNET", "TECHI_API_INGRESS_IP"])  # fmt: skip
    def test_required_values_fail_closed(self, tmp_path: Path, missing: str) -> None:
        with pytest.raises(AssertionError, match=missing):
            compose_config(tmp_path, **{missing: ""})

    def test_the_local_caddy_profile_still_has_no_port(self, tmp_path: Path) -> None:
        services = compose_config(tmp_path, "local-caddy")["services"]
        assert "proxy" in services and not services["proxy"].get("ports")


def test_edge_rehearsal_runs_in_ci_with_a_ci_only_postgres() -> None:
    import yaml

    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / "security.yml").read_text())["jobs"]
    job = jobs["edge-linux"]
    assert job["needs"] == "policy" and "if" not in job
    assert job["env"]["TECHI_POSTGRES_IMAGE"].startswith("postgres:18.6-bookworm@sha256:")
    assert any(step.get("run") == "tools/ci/edge-rehearsal.sh" for step in job["steps"])
    script = (ROOT / "tools" / "ci" / "edge-rehearsal.sh").read_text()
    for needle in ("compose.linode.yaml", "spoof", "X-Forwarded-For", "sse_arrivals",
                   "oversized_body", "unknown_host", "isolation", "EDGE REHEARSAL: PASS"):  # fmt: skip
        assert needle in script, needle
    emulation = (ROOT / "tests" / "edge" / "Caddyfile.npm-emulation").read_text()
    assert '"{http.request.header.X-Forwarded-For}, {remote_host}"' in emulation  # append
