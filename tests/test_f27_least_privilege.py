"""F27 (independent audit 2026-12-13): least-privilege allow-lists over EVERY Compose file in Git and the research
launcher unit. Static only (no Docker, no host). A new Docker socket, privileged flag, host namespace, device, docker
group, extra worker mount / network / secret or a new API network fails here first; see
tasks/master-remediation-sf22/evidence/F27_LEAST_PRIVILEGE_REVIEW.md for the reasoning behind each allow-list."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

from tools.ci.check_ci_policy import load_compose

ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILES = sorted(ROOT.glob("compose*.y*ml"))
SOCKET_MARKERS = ("docker.sock", "/var/run/docker", "/run/docker", "containerd.sock", "podman.sock")
HOST_NAMESPACE_KEYS = ("pid", "ipc", "uts", "userns_mode", "cgroup")
#: the only added capabilities in Git: the postgres image's entrypoint (chown of PGDATA, gosu to the postgres user)
CAP_ADD_ALLOWED = {
    ("compose.yaml", "postgres"): {"CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID"}
}
#: every network the API may join across the production overlays, and why (the review lists each one)
API_NETWORKS = {
    "edge": "local Caddy proxy / NPM edge address",
    "ingress": "internal ingress for the proxy (internal)",
    "backend": "PostgreSQL (internal)",
    "egress": "AI provider HTTPS calls (host egress filter applies)",
    "mt5link": "primary MT5 gateway (internal)",
    "mt5ealink": "EA terminal gateway (internal, overlay not in the stack)",
}
INTERNAL_NETWORKS = {"backend", "ingress", "mt5link", "mt5ealink"}


def _services() -> list[tuple[str, str, dict[str, Any]]]:
    found = []
    for path in COMPOSE_FILES:
        for name, spec in (load_compose(path).get("services") or {}).items():
            found.append((path.name, name, spec or {}))
    return found


def _mount_text(volume: Any) -> str:
    return json.dumps(volume, sort_keys=True) if isinstance(volume, dict) else str(volume)


def test_every_compose_file_is_covered() -> None:
    names = {p.name for p in COMPOSE_FILES}
    assert {"compose.yaml", "compose.onprem.yaml", "compose.research-worker.yaml"} <= names
    assert len(_services()) >= 30


@pytest.mark.parametrize(
    ("file", "name", "spec"), _services(), ids=lambda v: v if isinstance(v, str) else ""
)
def test_no_service_gets_docker_or_host_privileges(
    file: str, name: str, spec: dict[str, Any]
) -> None:
    where = f"{file}::{name}"
    for volume in spec.get("volumes") or []:
        text = _mount_text(volume)
        assert not any(marker in text for marker in SOCKET_MARKERS), (
            f"{where}: container-runtime socket {text}"
        )
    assert not spec.get("privileged"), where
    assert spec.get("network_mode") in (None, "none"), (
        f"{where}: network_mode {spec.get('network_mode')}"
    )
    for key in HOST_NAMESPACE_KEYS:
        assert spec.get(key) in (None, "private"), f"{where}: {key}={spec.get(key)}"
    assert not spec.get("devices"), f"{where}: devices"
    assert not spec.get("device_cgroup_rules"), f"{where}: device cgroup rules"
    assert not spec.get("group_add"), f"{where}: group_add (a docker group is Docker authority)"
    for option in spec.get("security_opt") or []:
        assert "unconfined" not in str(option) and "label:disable" not in str(option), (
            f"{where}: {option}"
        )
    added = set(spec.get("cap_add") or [])
    assert added <= CAP_ADD_ALLOWED.get((file, name), set()), f"{where}: cap_add {sorted(added)}"
    for key, value in (
        (spec.get("environment") or {}).items() if isinstance(spec.get("environment"), dict) else []
    ):
        assert "docker.sock" not in str(value) and key != "DOCKER_HOST", f"{where}: {key}"


def test_the_research_worker_has_exactly_its_reviewed_privileges() -> None:
    data = load_compose(ROOT / "compose.research-worker.yaml")
    assert set(data["services"]) == {"research-worker"}
    worker = data["services"]["research-worker"]
    assert worker["user"] == "10001:10001" and worker["read_only"] is True
    assert worker["cap_drop"] == ["ALL"] and worker["security_opt"] == ["no-new-privileges:true"]
    assert worker["networks"] == ["backend"]
    assert data["networks"] == {"backend": {"name": "techi_backend", "external": True}}
    assert "ports" not in worker and "expose" not in worker
    assert worker["secrets"] == [
        "techi_db_app_password"
    ]  # no KEK, session, gateway, MT5 or owner DB secret
    mounts = {(v["source"], v["target"], bool(v.get("read_only"))) for v in worker["volumes"]}
    assert mounts == {
        ("/srv/techi/research-store", "/srv/techi/research-store", True),
        ("/srv/techi/research-store/strategies", "/srv/techi/research-store/strategies", False),
        ("/srv/techi/research-store/screen", "/srv/techi/research-store/screen", False),
        ("/srv/techi/research-work", "/srv/techi/research-work", False),
        ("/srv/techi/research-outbox", "/srv/techi/research-outbox", False),
        ("/srv/techi/research-launch", "/srv/techi/research-launch", False),
        # v03.21.2: the launcher's root-owned confirmatory consumption register, read only
        ("/srv/techi/research-confirmatory", "/srv/techi/research-confirmatory", True),
        ("api_state", "/var/lib/techi/state/research-evidence", False),
    }
    evidence = next(v for v in worker["volumes"] if v["source"] == "api_state")
    assert evidence["volume"] == {
        "subpath": "research-evidence"
    }  # never the whole api_state volume
    assert not any(
        t.startswith("/opt/research-worker") for _, t, _ in mounts
    )  # P0-01: code from the image only
    env = worker["environment"]
    assert env["TECHI_WORKER_DATABASE_URL"].startswith("postgresql+psycopg://techi_app@postgres:")
    assert not [
        k for k in env if any(s in k for s in ("TOKEN", "KEK", "SESSION", "MT5", "PASSWORD="))
    ]


def test_the_api_joins_only_reviewed_networks_and_internal_ones_stay_internal() -> None:
    joined: dict[str, set[str]] = {}
    declared: dict[str, dict[str, Any]] = {}
    for path in COMPOSE_FILES:
        data = load_compose(path)
        declared.update({k: (v or {}) for k, v in (data.get("networks") or {}).items()})
        api = (data.get("services") or {}).get("api") or {}
        networks = api.get("networks") or []
        joined[path.name] = set(networks if isinstance(networks, list) else networks.keys())
    every = set().union(*joined.values())
    assert every <= set(API_NETWORKS), (
        f"unreviewed API network(s): {sorted(every - set(API_NETWORKS))}"
    )
    for name in INTERNAL_NETWORKS:
        assert declared[name].get("internal") is True, f"network {name} must stay internal"


def test_only_reviewed_services_reach_the_backend_network() -> None:
    on_backend = set()
    for _file, name, spec in _services():
        networks = spec.get("networks") or []
        if "backend" in (networks if isinstance(networks, list) else networks.keys()):
            on_backend.add(name)
    assert on_backend <= {"postgres", "migrate", "api", "backup", "restore", "research-worker"}, (
        on_backend
    )


def _unit(path: Path) -> dict[str, list[str]]:
    values: dict[str, list[str]] = {}
    for line in path.read_text().splitlines():
        if "=" in line and not line.startswith(("#", ";", "[")):
            key, value = line.split("=", 1)
            values.setdefault(key.strip(), []).append(value.strip())
    return values


def test_the_research_launcher_unit_keeps_its_confinement() -> None:
    unit = _unit(ROOT / "deploy" / "host" / "techi-research-launcher.service")
    for key, value in (("NoNewPrivileges", "yes"), ("ProtectSystem", "strict"), ("ProtectHome", "yes"),
                       ("PrivateTmp", "yes"), ("ProtectKernelTunables", "yes"), ("ProtectKernelModules", "yes"),
                       ("ProtectControlGroups", "yes"), ("RestrictSUIDSGID", "yes")):  # fmt: skip
        assert unit.get(key) == [value], key
    assert (
        unit["ReadWritePaths"] == ["/srv/techi/research-launch /srv/techi/research-confirmatory"]
    )  # results and (v03.21.2) the write-once confirmatory consumption register; work dirs are read via docker
    assert unit["ExecStart"] == [
        "/opt/techi/deploy/host/techi-research-launcher serve --config /etc/techi/research-launcher.json"
    ]


def test_the_launcher_command_never_widens_the_sandbox() -> None:
    path = ROOT / "deploy" / "host" / "techi-research-launcher"
    loader = importlib.machinery.SourceFileLoader("techi_research_launcher_f27", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    host = importlib.util.module_from_spec(spec)
    loader.exec_module(host)
    cfg = {"image": "sha256:" + "a" * 64, "uid": 10001, "work_root": "/srv/techi/research-work",
           "requests": "/r", "results": "/s", "limits": dict(host.HARD_CAPS)}  # fmt: skip
    for kind in ("backtest", "screen"):
        argv = host.command(
            cfg, "techi-research-" + "1" * 12 + "-" + "2" * 8, "/w/j/in", "/w/j/out", kind
        )
        flags = {a.split("=", 1)[0] for a in argv if a.startswith("-")}
        forbidden = {"--privileged", "--cap-add", "--device", "--pid", "--ipc", "--uts", "--userns", "--volumes-from",
                     "--mount", "--group-add", "--env", "-e", "--env-file", "--net", "--publish", "-p"}  # fmt: skip
        assert not flags & forbidden, (kind, flags & forbidden)
        assert not any("docker.sock" in a for a in argv)
        assert argv[argv.index("--network") + 1] == "none" and argv.count("-v") == 2
        assert argv[argv.index("--user") + 1] == "10001:10001"
