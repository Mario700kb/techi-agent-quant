"""D-60 / ADR-0016 Rev. 2: the techi-mt5 image, its supervisor and the on-prem MT5 overlay."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.markers import posix_shell
from tools.ci.check_ci_policy import check_compose, check_dockerfile
from tools.release import mt5_requirements

ROOT = Path(__file__).resolve().parents[1]
MT5 = ROOT / "docker" / "mt5"
DOCKERFILE = (MT5 / "Dockerfile").read_text(encoding="utf-8")
SUPERVISOR = MT5 / "techi-mt5-supervisor"
HEALTHCHECK = MT5 / "techi-mt5-healthcheck"
OVERLAY = ROOT / "compose.onprem.mt5.yaml"
EA_OVERLAY = ROOT / "compose.onprem.mt5-ea.yaml"


def arg(name: str) -> str:
    match = re.search(rf"^ARG {name}=(\S+)$", DOCKERFILE, re.M)
    assert match, name
    return match.group(1)


class TestDockerfile:
    def test_policy_accepts_it(self) -> None:
        assert check_dockerfile(MT5 / "Dockerfile") == []

    def test_base_images_are_pinned(self) -> None:
        assert re.fullmatch(r"ubuntu:resolute-\d{8}(\.\d)?@sha256:[0-9a-f]{64}", arg("BASE_IMAGE"))
        assert arg("PYTHON_IMAGE").startswith("python:3.13-slim-trixie@sha256:")

    def test_windows_python_matches_the_requirements_tool(self) -> None:
        version = mt5_requirements.WINDOWS_PYTHON
        assert arg("WINPY_URL").endswith(f"/{version}/python-{version}-embed-amd64.zip")
        assert re.fullmatch(r"[0-9a-f]{64}", arg("WINPY_SHA256"))
        assert f"--python-version {'.'.join(version.split('.')[:2])}" in DOCKERFILE
        assert "--require-hashes" in DOCKERFILE

    def test_wine_is_pinned_from_the_verified_repository(self) -> None:
        assert re.fullmatch(r"11\.\d+~resolute-1", arg("WINE_VERSION"))
        assert '"winehq-devel=$WINE_VERSION" "wine-devel=$WINE_VERSION"' in DOCKERFILE  # D-60 A1
        key = (MT5 / "winehq-archive.asc").read_bytes()
        assert key.startswith(b"-----BEGIN PGP PUBLIC KEY BLOCK-----")
        assert hashlib.sha256(key).hexdigest() == arg("WINEHQ_SIGNER_SHA256")
        assert re.fullmatch(r"[0-9A-F]{40}", arg("WINEHQ_SIGNER_FPR"))
        assert "dpkg --add-architecture i386" not in DOCKERFILE  # 64-bit WoW64 build only

    def test_unused_wine_features_are_placeholders_and_no_curl(self) -> None:
        placeholders = re.search(r"for pkg in ([^;]+); do", DOCKERFILE)
        assert placeholders and placeholders.group(1).split() == [
            "libgphoto2-6t64", "libgphoto2-port12t64", "libsane1", "libasound2-plugins"]  # fmt: skip
        installs = " ".join(re.findall(r"apt-get install[^;]+", DOCKERFILE))
        for banned in ("curl", "wget", "ffmpeg", "libtiff", "libcups", "libsdl", "openssh"):
            assert banned not in installs, banned
        for needed in ("libfontconfig1", "libfreetype6", "xvfb", "tini"):
            assert needed in installs, needed

    def test_runtime_identity(self) -> None:
        assert "USER 10003:10003" in DOCKERFILE
        assert 'ENTRYPOINT ["/usr/bin/tini", "--"]' in DOCKERFILE
        assert 'CMD ["/usr/local/bin/techi-mt5-supervisor"]' in DOCKERFILE
        assert "HEALTHCHECK" in DOCKERFILE
        assert "mscoree=d;mshtml=d" in DOCKERFILE  # no Mono/Gecko dialog headless

    def test_no_secret_is_copied_into_the_image(self) -> None:
        for line in re.findall(r"^COPY .+$", DOCKERFILE, re.M):
            if line == "COPY docker/mt5/winehq-archive.asc /tmp/winehq.key":
                continue  # the PUBLIC WineHQ repository key (checked by SHA-256 and fingerprint)
            assert not re.search(r"secret|token|password|\.pem|\.key\b|kek", line, re.I), line


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv is not available")
def test_windows_requirements_match_the_lock() -> None:
    current = (MT5 / "requirements-win.txt").read_text(encoding="utf-8")
    assert current == mt5_requirements.render(mt5_requirements.export_lock())
    assert "metatrader5==" in current and "numpy==" in current
    blocks = re.split(r"\n(?=[a-z0-9])", current.split("\n", 2)[2])  # one block per requirement
    assert len(blocks) >= 20 and all(
        "==" in b and "--hash=sha256:" in b for b in blocks if b.strip()
    )


def run_script(script: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    sh = shutil.which("sh")
    assert sh
    base = {"PATH": os.environ["PATH"], "XDG_RUNTIME_DIR": "/nonexistent"}
    return subprocess.run([sh, str(script)], env={**base, **env}, capture_output=True,
                          text=True, check=False, timeout=30)  # fmt: skip


@posix_shell
class TestSupervisorRefusals:
    """The checks that run before Xvfb/Wine start (no Wine needed)."""

    def env(self, tmp_path: Path, **extra: str) -> dict[str, str]:
        for name in ("token", "cert", "key"):
            (tmp_path / name).write_text("x")
        return {"TECHI_MT5_STATE_DIR": str(tmp_path), "TECHI_MT5_GATEWAY_HOST": "172.31.251.10",
                "MAQ_GATEWAY_TOKEN_FILE": str(tmp_path / "token"),
                "TECHI_MT5_TLS_CERT": str(tmp_path / "cert"),
                "TECHI_MT5_TLS_KEY": str(tmp_path / "key"), **extra}  # fmt: skip

    def test_non_demo_sentinel_refuses_with_3(self, tmp_path: Path) -> None:
        (tmp_path / "NON-DEMO-REFUSED").write_text("2026-11-17 exit 3")
        result = run_script(SUPERVISOR, self.env(tmp_path))
        assert result.returncode == 3 and "NON-DEMO" in result.stderr

    @pytest.mark.parametrize("drop", ["TECHI_MT5_GATEWAY_HOST", "MAQ_GATEWAY_TOKEN_FILE",
                                      "TECHI_MT5_TLS_CERT", "TECHI_MT5_TLS_KEY"])  # fmt: skip
    def test_missing_settings_refuse_with_2(self, tmp_path: Path, drop: str) -> None:
        env = self.env(tmp_path)
        env.pop(drop)
        result = run_script(SUPERVISOR, env)
        assert result.returncode == 2 and drop in result.stderr

    def test_unreadable_password_file_and_login_without_server(self, tmp_path: Path) -> None:
        result = run_script(SUPERVISOR, self.env(tmp_path, MAQ_MT5_PASSWORD_FILE="/nonexistent"))
        assert result.returncode == 2 and "MAQ_MT5_PASSWORD_FILE" in result.stderr
        result = run_script(SUPERVISOR, self.env(tmp_path, TECHI_MT5_LOGIN="123"))
        assert result.returncode == 2 and "TECHI_MT5_SERVER" in result.stderr

    def test_windows_11_profile_is_set_before_the_terminal_runs(self) -> None:
        """D-60 Amendment 1: MetaQuotes' installer/terminal need the Windows 11 profile."""
        for script in (SUPERVISOR, MT5 / "techi-mt5-install"):
            text = script.read_text(encoding="utf-8")
            reg = text.index("/v Version /t REG_SZ /d win11")
            assert reg < text.index("wine "  + ("\"$TERMINAL_WIN\"" if script == SUPERVISOR
                                                else "'C:\\techi\\installer"))  # fmt: skip

    def test_secrets_never_reach_windows_code_from_the_environment(self) -> None:
        text = SUPERVISOR.read_text(encoding="utf-8")
        assert "unset MAQ_GATEWAY_TOKEN MAQ_MT5_PASSWORD" in text
        assert "--require-secret-files" in text and 'rm -f "$WINEPREFIX/dosdevices/z:"' in text
        assert '--mt5-timeout-ms "${TECHI_MT5_TIMEOUT_MS:-120000}"' in text
        assert "0.0.0.0" not in text.split("set -eu", 1)[1]

    def test_healthcheck_fails_on_the_sentinel(self, tmp_path: Path) -> None:
        (tmp_path / "NON-DEMO-REFUSED").write_text("x")
        result = run_script(HEALTHCHECK, {"TECHI_MT5_STATE_DIR": str(tmp_path),
                                          "TECHI_MT5_GATEWAY_HOST": "127.0.0.1"})  # fmt: skip
        assert result.returncode == 1


SYNTHETIC = {
    "TECHI_POSTGRES_IMAGE": "postgres:18.7-alpine@sha256:" + "c" * 64,
    "TECHI_API_IMAGE": "techi-api@sha256:" + "a" * 64,
    "TECHI_BACKUP_IMAGE": "techi-backup@sha256:" + "b" * 64,
    "TECHI_EDGE_IMAGE": "sha256:" + "e" * 64,
    "TECHI_MT5_IMAGE": "sha256:" + "f" * 64,
    "TECHI_DOMAIN": "techi.example.org", "TECHI_EDGE_PROXY_IP": "172.31.250.10",
    "TECHI_API_INGRESS_IP": "172.31.250.3", "TECHI_INGRESS_SUBNET": "172.31.250.0/24",
    "TECHI_ADMIN_NETWORKS": "", "TECHI_PGDATA_DIR": "/srv/techi/pgdata",
    "TECHI_EDGE_IP": "10.20.30.40", "TECHI_EDGE_DATA_DIR": "/var/lib/techi/edge-data",
    "TECHI_MT5_DIR": "/srv/techi/mt5", "TECHI_MT5LINK_SUBNET": "172.31.251.0/24",
    "TECHI_MT5EGRESS_SUBNET": "172.31.252.0/24",
    "TECHI_MT5_GATEWAY_IP": "172.31.251.10", "TECHI_MT5_LOGIN": "", "TECHI_MT5_SERVER": "",
}  # fmt: skip


EA_TERMINAL = {
    "TECHI_MT5EA_IMAGE": "synthetic@sha256:" + "0" * 64, "TECHI_MT5_EA_DIR": "/srv/techi/mt5-ea", "TECHI_MT5EA_GATEWAY_IP": "172.31.253.10",
    "TECHI_MT5EALINK_SUBNET": "172.31.253.0/24", "TECHI_MT5EAEGRESS_SUBNET": "172.31.254.0/24",
}  # fmt: skip


def compose_config(tmp_path: Path, *profiles: str, extra: tuple[str, ...] = (),
                   **overrides: str) -> dict[str, Any]:  # fmt: skip
    docker = shutil.which("docker")
    if docker is None or subprocess.run([docker, "compose", "version"], capture_output=True,
                                         check=False).returncode != 0:  # fmt: skip
        pytest.skip("docker compose is not available")
    secrets = tmp_path / "secrets"
    secrets.mkdir(exist_ok=True)
    for name in ("techi_db_password", "techi_db_password_pg", "techi_kek_v1", "techi_session_key",
                 "techi_gateway_token", "techi_gateway_token_mt5", "techi_mt5_password",
                 "techi_mt5_tls_cert", "techi_mt5_tls_key", "techi_mt5_ca",
                 "techi_ea_hmac_key"):  # fmt: skip
        (secrets / name).write_text("synthetic")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("TECHI_", "MAQ_"))}
    env.update({"TECHI_SECRETS_DIR": str(secrets), "TECHI_BACKUP_DIR": str(tmp_path / "staging"),
                **SYNTHETIC, **overrides})  # fmt: skip
    args = [docker, "compose"]
    for name in ("compose.yaml", "compose.onprem.yaml", "compose.onprem.edge.yaml",
                 "compose.onprem.lan.yaml", "compose.onprem.mt5.yaml", *extra):  # fmt: skip
        args += ["-f", str(ROOT / name)]
    for profile in profiles:
        args += ["--profile", profile]
    result = subprocess.run([*args, "config", "--format", "json"], capture_output=True,
                            text=True, env=env, cwd=ROOT, check=False)  # fmt: skip
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout)


def test_overlay_policy() -> None:
    assert check_compose(OVERLAY) == []
    assert check_compose(EA_OVERLAY) == []


@pytest.mark.skipif(sys.platform == "win32", reason="Linux deployment target")
class TestEaKeyOverlay:
    """v03.5.0: the TECHI EA HMAC key reaches only the Gold Bot terminal (mt5-ea), as a file secret, opt-in."""

    def test_without_the_overlay_no_service_gets_the_key(self, tmp_path: Path) -> None:
        services = compose_config(tmp_path)["services"]
        for name, service in services.items():
            assert "techi_ea_hmac_key" not in json.dumps(service.get("secrets", [])), name
            assert "MAQ_EA_HMAC_KEY_FILE" not in (service.get("environment") or {}), name

    def test_the_overlay_gives_the_key_file_to_the_gold_bot_terminal_only(
        self, tmp_path: Path
    ) -> None:
        overlays = ("compose.onprem.mt5-ea-terminal.yaml", "compose.onprem.mt5-ea.yaml")
        services = compose_config(tmp_path, extra=overlays, **EA_TERMINAL)["services"]
        mt5 = {s["source"] for s in services["mt5-ea"]["secrets"]}
        assert (
            "techi_ea_hmac_key" in mt5 and "techi_gateway_token_mt5ea" in mt5
        )  # merged, not replaced
        assert (
            services["mt5-ea"]["environment"]["MAQ_EA_HMAC_KEY_FILE"]
            == "/run/secrets/techi_ea_hmac_key"
        )
        assert "MAQ_EA_HMAC_KEY" not in services["mt5-ea"]["environment"]
        for name, service in services.items():
            if name != "mt5-ea":
                assert "techi_ea_hmac_key" not in json.dumps(service.get("secrets", [])), name
        assert services["api"]["environment"]["MAQ_EA_ENVIRONMENT"] == "production"
        assert not services["mt5-ea"].get("ports")


@posix_shell
def test_the_supervisor_installs_the_ea_key_only_when_it_exists() -> None:
    text = SUPERVISOR.read_text(encoding="utf-8")
    body = text.split("set -eu", 1)[1]
    assert '[ -r "$MAQ_EA_HMAC_KEY_FILE" ] && [ -s "$MAQ_EA_HMAC_KEY_FILE" ]' in body
    assert "umask 077" in body and 'chmod 0600 "$EA_DIR/ea.key.tmp.$$"' in body
    assert 'mv -f "$EA_DIR/ea.key.tmp.$$" "$EA_DIR/ea.key"' in body
    assert 'rm -f "$EA_DIR/ea.key"' in body  # no key: no stale copy for the EA either
    assert "unset MAQ_EA_HMAC_KEY_FILE" in body
    assert (
        "MAQ_GATEWAY_ADMIN_TOKEN MAQ_EA_HMAC_KEY" in body
    )  # the env variant never reaches Windows
    assert '--ea-files-dir "$(winpath "$EA_DIR")"' in body
    assert not re.search(r"(cat|echo|printf)[^\n]*MAQ_EA_HMAC_KEY_FILE\"?\)", body)  # never printed


@pytest.mark.skipif(sys.platform == "win32", reason="Linux deployment target")
class TestMt5Overlay:
    def test_mt5_publishes_nothing_and_is_hardened(self, tmp_path: Path) -> None:
        services = compose_config(tmp_path)["services"]
        mt5 = services["mt5"]
        assert not mt5.get("ports") and "build" not in mt5
        assert mt5["user"] == "10003:10003" and mt5["read_only"] is True
        assert mt5["cap_drop"] == ["ALL"] and "no-new-privileges:true" in mt5["security_opt"]
        assert mt5["mem_limit"] and mt5["pids_limit"] == 512 and mt5["restart"] == "on-failure:5"
        assert not mt5.get("privileged")
        assert "docker.sock" not in json.dumps(mt5.get("volumes", []))
        published = sorted(n for n, s in services.items() if s.get("ports"))
        assert published == ["proxy"]  # the LAN edge stays the only publisher

    def test_networks_isolate_the_gateway(self, tmp_path: Path) -> None:
        config = compose_config(tmp_path)
        services, networks = config["services"], config["networks"]
        assert networks["mt5link"]["internal"] is True
        assert set(services["mt5"]["networks"]) == {"mt5link", "mt5egress"}
        assert services["mt5"]["networks"]["mt5link"]["ipv4_address"] == "172.31.251.10"
        assert "mt5link" in services["api"]["networks"]
        assert set(services["postgres"]["networks"]) == {"backend"}

    def test_secrets_reach_only_their_service(self, tmp_path: Path) -> None:
        services = compose_config(tmp_path)["services"]
        mt5 = {s["source"] for s in services["mt5"]["secrets"]}
        api = {s["source"] for s in services["api"]["secrets"]}
        assert mt5 == {"techi_gateway_token_mt5", "techi_mt5_password", "techi_mt5_tls_cert",
                       "techi_mt5_tls_key", "techi_gateway_admin_token_mt5"}  # fmt: skip
        assert {"techi_gateway_token", "techi_gateway_admin_token", "techi_mt5_ca",
                "techi_kek_v1"} <= api  # fmt: skip
        assert not api & {
            "techi_mt5_password",
            "techi_mt5_tls_key",
            "techi_gateway_admin_token_mt5",
        }
        assert not mt5 & {"techi_gateway_admin_token", "techi_gateway_token"}  # one copy per uid
        for key, value in services["mt5"]["environment"].items():
            if any(w in key for w in ("PASSWORD", "TOKEN", "KEY", "CERT")):
                assert str(value).startswith("/run/secrets/"), key

    def test_api_calls_the_gateway_over_tls_with_a_file_token(self, tmp_path: Path) -> None:
        env = compose_config(tmp_path)["services"]["api"]["environment"]
        assert env["MAQ_GATEWAY_URL"] == "https://mt5:8765"
        assert env["MAQ_GATEWAY_TOKEN_FILE"] == "/run/secrets/techi_gateway_token"
        assert env["MAQ_GATEWAY_CA_BUNDLE"] == "/run/secrets/techi_mt5_ca"
        assert env["MAQ_GATEWAY_ADMIN_TOKEN_FILE"] == "/run/secrets/techi_gateway_admin_token"
        assert "MAQ_GATEWAY_TOKEN" not in env and "MAQ_GATEWAY_ADMIN_TOKEN" not in env

    def test_the_installer_is_an_opt_in_one_shot(self, tmp_path: Path) -> None:
        assert "mt5-install" not in compose_config(tmp_path)["services"]
        install = compose_config(tmp_path, "mt5-install")["services"]["mt5-install"]
        assert set(install["networks"]) == {"mt5egress"} and install["restart"] == "no"
        assert "secrets" not in install  # the password is never used by the installer
        assert install["cap_drop"] == ["ALL"] and install["read_only"] is True

    @pytest.mark.parametrize("missing", ["TECHI_MT5_IMAGE", "TECHI_MT5_DIR",
                                         "TECHI_MT5LINK_SUBNET", "TECHI_MT5_GATEWAY_IP",
                                         "TECHI_MT5EGRESS_SUBNET"])  # fmt: skip
    def test_required_values_fail_closed(self, tmp_path: Path, missing: str) -> None:
        with pytest.raises(AssertionError, match=missing):
            compose_config(tmp_path, **{missing: ""})
