"""``techi-preflight``: read-only checks before any TECHI start on the VM (R5-B6).

It never writes, starts or changes anything. Exit 0 = every check passed, 1 = at least one
FAIL (WARN does not fail). Checks:

``env``       the env file parses; every required variable is set; no secret value in it;
              images are immutable references; PostgreSQL is not the CI-only 18.6 (D-48);
              domain, subnet and addresses are consistent (both addresses inside the private
              ingress subnet, distinct, not the gateway); admin networks are private (A-3)
              and do not overlap the ingress subnet (else NPM itself would count as an admin)
``secrets``   the secrets directory is 0700; the four files exist, are 0400, owned by the
              right UID (10001 api / 999 postgres), non-empty; the KEK is exactly 32 bytes,
              the session key ≥ 32 characters, and the two DB password copies are equal
              (compared by hash; no value is ever printed)
``staging``   the backup staging directory is 0700, owned by 10001, and on tmpfs
``recipients`` (optional) the age recipients file holds public recipients only
``host``      MemTotal ≥ 3.5 GiB (the stack does not fit the current 1 GB plan; D-28/D-53)
``compose``   (optional, ``--compose``) the merged configuration renders and publishes no port;
              ``--overlay`` names the overlay files (default ``compose.linode.yaml``; C-6) and
              ``--allow-loopback-edge`` accepts exactly one exception (C-10, on-prem Path T):
              the ``proxy`` service publishing 127.0.0.1:8443 only, from a pinned image;
              ``--allow-edge-bind IP`` the same on one RFC 1918 IPv4 address (the LAN edge,
              whose source filter is deploy/host/techi-edge-firewall)
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import re
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from deploy.techi_ops.backup import load_recipients
from deploy.techi_ops.common import OpsError, Runner, dump_json, parse_env_file, run_command
from deploy.techi_ops.common import on_tmpfs as staging_on_tmpfs

REQUIRED = ("TECHI_DOMAIN", "TECHI_EDGE_PROXY_IP", "TECHI_API_INGRESS_IP", "TECHI_INGRESS_SUBNET",
            "TECHI_API_IMAGE", "TECHI_BACKUP_IMAGE", "TECHI_POSTGRES_IMAGE", "TECHI_SECRETS_DIR",
            "TECHI_BACKUP_DIR")  # fmt: skip
DEFINED = ("TECHI_ADMIN_NETWORKS",)  # may be empty, must be present
SECRET_KEY = re.compile(r"(PASSWORD|PASSWD|TOKEN|SECRET|API_KEY|PRIVATE|SESSION_KEY|KEK)", re.I)
SECRET_VALUE = re.compile(r"(AGE-SECRET-KEY-|://[^/\s:@]+:[^/\s@]+@|nvapi-|sk-[A-Za-z0-9]{16}|"
                          r"BEGIN [A-Z ]*PRIVATE KEY)")  # fmt: skip
IMMUTABLE = re.compile(r"(@sha256:[0-9a-f]{64}|^sha256:[0-9a-f]{64})$")
HOSTNAME = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
# "Private" here means RFC 1918 / ULA only. Python's ``is_private`` also accepts documentation
# and benchmarking ranges (RFC 5737, 198.18/15), which are not usable private networks.
RFC1918_ULA = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12",
                                                      "192.168.0.0/16", "fc00::/7"))  # fmt: skip


def is_rfc1918(network: ipaddress.IPv4Network | ipaddress.IPv6Network) -> bool:
    return any(network.version == p.version and network.subnet_of(p)  # type: ignore[arg-type]
               for p in RFC1918_ULA)  # fmt: skip


SECRETS = {"techi_db_password": "api", "techi_kek_v1": "api", "techi_session_key": "api",
           "techi_db_password_pg": "pg"}  # fmt: skip


@dataclass
class Report:
    results: list[dict[str, str]] = field(default_factory=list)

    def add(self, check: str, status: str, detail: str) -> None:
        self.results.append({"check": check, "status": status, "detail": detail})

    def ok(self, check: str, detail: str) -> None:
        self.add(check, "PASS", detail)

    def fail(self, check: str, detail: str) -> None:
        self.add(check, "FAIL", detail)

    def warn(self, check: str, detail: str) -> None:
        self.add(check, "WARN", detail)

    @property
    def passed(self) -> bool:
        return not any(r["status"] == "FAIL" for r in self.results)


def check_env(env: dict[str, str], report: Report) -> None:
    missing = [k for k in REQUIRED if not env.get(k)] + [k for k in DEFINED if k not in env]
    if missing:
        report.fail("env", f"missing: {', '.join(missing)}")
    secretish = [k for k, v in env.items() if (SECRET_KEY.search(k) and not k.endswith("_FILE")
                 and not k.endswith("_DIR")) or SECRET_VALUE.search(v)]  # fmt: skip
    if secretish:
        report.fail("env", f"secret-looking entries (secrets belong in files): "
                           f"{', '.join(sorted(secretish))}")  # fmt: skip
    for key in (
        "TECHI_API_IMAGE",
        "TECHI_BACKUP_IMAGE",
        "TECHI_POSTGRES_IMAGE",
        "TECHI_EDGE_IMAGE",
    ):
        value = env.get(key, "")
        if value and not IMMUTABLE.search(value):
            report.fail("env", f"{key} is not an immutable reference (…@sha256:<64> or "
                               f"sha256:<image id>)")  # fmt: skip
    pg = env.get("TECHI_POSTGRES_IMAGE", "")
    if "postgres:18.6" in pg:
        report.fail("env", "TECHI_POSTGRES_IMAGE is 18.6, which is CI-only (D-48, B-OP-2)")
    domain = env.get("TECHI_DOMAIN", "").lower()
    if domain and (not HOSTNAME.match(domain) or domain.endswith((".local", ".localhost"))):
        report.fail("env", "TECHI_DOMAIN is not a public DNS host name")
    _check_addresses(env, report)
    edge_ip = env.get("TECHI_EDGE_IP", "")
    if edge_ip and (edge_ip == "127.0.0.1" or not edge_bind_allowed(edge_ip)):
        report.fail("env", "TECHI_EDGE_IP must be an RFC 1918 IPv4 address (the VM's LAN address)")
    if env.get("TECHI_ADMIN_NETWORKS", "").strip():
        report.warn("env", "TECHI_ADMIN_NETWORKS is set: behind NPM a client address can be "
                           "chosen via X-Real-IP from trusted ranges; keep it empty and enrol "
                           "on the host (R5-D P1-3)")  # fmt: skip
    if report.passed:
        report.ok("env", f"{len(env)} variables, no secret value, images immutable")


def _check_addresses(env: dict[str, str], report: Report) -> None:
    try:
        subnet = ipaddress.ip_network(env.get("TECHI_INGRESS_SUBNET", ""), strict=True)
        api = ipaddress.ip_address(env.get("TECHI_API_INGRESS_IP", ""))
        proxy = ipaddress.ip_address(env.get("TECHI_EDGE_PROXY_IP", ""))
    except ValueError:
        if all(env.get(k) for k in ("TECHI_INGRESS_SUBNET", "TECHI_API_INGRESS_IP",
                                    "TECHI_EDGE_PROXY_IP")):  # fmt: skip
            report.fail("env", "ingress subnet or addresses are not valid IP values")
        return
    if not is_rfc1918(subnet) or subnet.prefixlen < 16:
        report.fail("env", "TECHI_INGRESS_SUBNET must be a private network of /16 or smaller")
    gateway = next(subnet.hosts(), None)
    for name, address in (("TECHI_API_INGRESS_IP", api), ("TECHI_EDGE_PROXY_IP", proxy)):
        if address not in subnet or address in (subnet.network_address, subnet.broadcast_address,
                                                gateway):  # fmt: skip
            report.fail("env", f"{name} must be a host address inside the ingress subnet "
                               "(not its network, broadcast or gateway address)")  # fmt: skip
    if api == proxy:
        report.fail("env", "the api and the edge proxy need different addresses")
    for item in filter(None, (s.strip() for s in env.get("TECHI_ADMIN_NETWORKS", "").split(","))):
        try:
            network = ipaddress.ip_network(item, strict=False)
        except ValueError:
            report.fail("env", f"TECHI_ADMIN_NETWORKS: {item} is not a network")
            continue
        if network.prefixlen == 0 or not (is_rfc1918(network) or network.is_loopback):
            report.fail("env", f"TECHI_ADMIN_NETWORKS: {item} is not private (A-3)")
        if network.version == subnet.version and network.overlaps(subnet):
            report.fail("env", f"TECHI_ADMIN_NETWORKS: {item} overlaps the ingress subnet: the "
                               "proxy's own address would count as an admin network")  # fmt: skip


def check_secrets(directory: Path, report: Report, api_uid: int, pg_uid: int) -> None:
    if not directory.is_dir():
        report.fail("secrets", f"{directory} does not exist")
        return
    if stat.S_IMODE(directory.stat().st_mode) & 0o077:
        report.fail("secrets", f"{directory} must be 0700")
    digests: dict[str, str] = {}
    for name, owner in SECRETS.items():
        path = directory / name
        if not path.is_file() or path.is_symlink():
            report.fail("secrets", f"{name} is missing or not a regular file")
            continue
        info = path.stat()
        expected = api_uid if owner == "api" else pg_uid
        if stat.S_IMODE(info.st_mode) != 0o400:
            report.fail("secrets", f"{name} must be mode 0400")
        if info.st_uid != expected:
            report.fail("secrets", f"{name} must be owned by UID {expected}")
        if info.st_size == 0:
            report.fail("secrets", f"{name} is empty")
        try:
            data = path.read_bytes()
        except OSError:
            report.warn("secrets", f"{name} not readable by this user (run as root)")
            continue
        digests[name] = hashlib.sha256(data.rstrip(b"\n")).hexdigest()
        if name == "techi_kek_v1" and len(data) != 32:
            report.fail("secrets", "techi_kek_v1 must be exactly 32 bytes")
        if name == "techi_session_key" and len(data.rstrip(b"\n")) < 32:
            report.fail("secrets", "techi_session_key must have at least 32 characters")
    if {"techi_db_password", "techi_db_password_pg"} <= set(digests) and (
        digests["techi_db_password"] != digests["techi_db_password_pg"]
    ):
        report.fail("secrets", "techi_db_password and techi_db_password_pg differ")
    if not any(r["check"] == "secrets" and r["status"] == "FAIL" for r in report.results):
        report.ok("secrets", "4 files, modes and owners as in the runbook")


def check_staging(directory: Path, report: Report, api_uid: int, mounts: Path) -> None:
    if not directory.is_dir():
        report.fail("staging", f"{directory} does not exist")
        return
    info = directory.stat()
    if stat.S_IMODE(info.st_mode) & 0o077 or info.st_uid != api_uid:
        report.fail("staging", f"{directory} must be 0700 and owned by UID {api_uid}")
    on_tmpfs = staging_on_tmpfs(directory, mounts)
    if on_tmpfs is False:
        report.fail("staging", f"{directory} is not on tmpfs: plaintext dumps would reach disk")
    elif on_tmpfs is None:
        report.warn("staging", "could not read the mount table (tmpfs not verified)")
    if not any(r["check"] == "staging" and r["status"] == "FAIL" for r in report.results):
        report.ok("staging", "private staging directory")


def check_host(report: Report, meminfo: Path, min_gib: float = 3.5) -> None:
    try:
        total_kb = next(int(line.split()[1]) for line in meminfo.read_text().splitlines()
                        if line.startswith("MemTotal:"))  # fmt: skip
    except (OSError, StopIteration, ValueError, IndexError):
        report.warn("host", "MemTotal unreadable (not Linux?)")
        return
    gib = total_kb / 1024 / 1024
    if gib < min_gib:
        report.fail("host", f"{gib:.1f} GiB RAM: below {min_gib} GiB; resize the plan to Shared "
                            "4 GB first (D-28; the 1 GB plan cannot hold the stack)")  # fmt: skip
    else:
        report.ok("host", f"{gib:.1f} GiB RAM")


METADATA = "169.254.169.254"


def check_metadata_block(report: Report, run: Runner) -> None:
    """R5-D P3-6 (read-only): is the cloud metadata address dropped in DOCKER-USER?"""
    result = run(["iptables", "-S", "DOCKER-USER"])
    if result.returncode != 0:
        report.warn("metadata", "iptables -S DOCKER-USER failed (run as root on the VM)")
        return
    rules = [line.split() for line in result.stdout.splitlines()]
    blocked = any(("-d" in r and r[r.index("-d") + 1] in (METADATA, f"{METADATA}/32"))
                  and r[-2:] in (["-j", "DROP"], ["-j", "REJECT"]) for r in rules
                  if "-d" in r and r.index("-d") + 1 < len(r))  # fmt: skip
    if blocked:
        report.ok("metadata", "containers cannot reach the cloud metadata service")
    else:
        report.warn("metadata", "no DOCKER-USER rule drops 169.254.169.254: containers can "
                                "reach the metadata service (deploy/host/docker-user-metadata.rules)")  # fmt: skip


OVERLAY_NAME = re.compile(r"^compose\.[a-z0-9.-]+\.yaml$")
EDGE_PORT = {"target": 8443, "published": "8443", "protocol": "tcp"}


def _is_edge(service: dict[str, Any], bind: str) -> bool:
    ports = service.get("ports") or []
    return (len(ports) == 1 and ports[0].get("host_ip") == bind
            and all(ports[0].get(k) == v for k, v in EDGE_PORT.items()))  # fmt: skip


def edge_bind_allowed(address: str) -> bool:
    """127.0.0.1 (Path T) or one RFC 1918 IPv4 address (the filtered LAN edge)."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return ip.version == 4 and (str(ip) == "127.0.0.1" or is_rfc1918(ipaddress.ip_network(ip)))


def check_compose(compose: list[str], report: Report, run: Runner,
                  edge_bind: str | None = None) -> None:  # fmt: skip
    result = run([*compose, "config", "--format", "json"])
    if result.returncode != 0:
        report.fail("compose", "docker compose config failed (see `docker compose config`)")
        return
    services: dict[str, Any] = json.loads(result.stdout).get("services", {})
    edge = services.get("proxy") if edge_bind else None
    edge_ok = edge is not None and _is_edge(edge, str(edge_bind)) and bool(
        IMMUTABLE.search(str(edge.get("image", ""))))  # fmt: skip
    published = sorted(n for n, s in services.items() if s.get("ports")
                       and not (n == "proxy" and edge_ok))  # fmt: skip
    built = sorted(n for n, s in services.items() if "build" in s)  # even an empty build: {}
    if published:
        report.fail("compose", f"services publish ports: {', '.join(published)}")
    if built:
        report.fail("compose", f"services would build on the VM: {', '.join(built)}")
    if "proxy" in services and not edge_ok:
        report.fail("compose", "the proxy is enabled (only a pinned edge on 127.0.0.1:8443 is "
                               "allowed, with --allow-loopback-edge / --allow-edge-bind)")  # fmt: skip
    if not published and not built and ("proxy" not in services or edge_ok):
        extra = f"; edge on {edge_bind}:8443 only" if edge_ok else ""
        report.ok("compose", f"{len(services)} services, no LAN-published port, no build{extra}")


def main(argv: list[str] | None = None, runner: Runner | None = None) -> int:
    parser = argparse.ArgumentParser(prog="techi-preflight", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    parser.add_argument("--env-file", default="/opt/techi/techi.env")
    parser.add_argument("--project-dir", default="/opt/techi")
    parser.add_argument("--recipients")
    parser.add_argument("--compose", action="store_true", help="also render the merged config")
    parser.add_argument("--overlay", action="append",
                        help="overlay file name in the project dir (repeatable; default "
                             "compose.linode.yaml)")  # fmt: skip
    parser.add_argument(
        "--allow-loopback-edge",
        action="store_true",
        help="accept the proxy publishing 127.0.0.1:8443 only (C-10, Path T)",
    )
    parser.add_argument(
        "--allow-edge-bind",
        metavar="IP",
        help="accept the proxy publishing IP:8443 only (one RFC 1918 IPv4 address; LAN edge)",
    )
    parser.add_argument("--check-metadata-block", action="store_true",
                        help="read DOCKER-USER (iptables -S) for the metadata block (root)")  # fmt: skip
    parser.add_argument("--api-uid", type=int, default=10001)
    parser.add_argument("--pg-uid", type=int, default=999)
    parser.add_argument("--meminfo", default="/proc/meminfo")
    parser.add_argument("--mounts", default="/proc/mounts")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = Report()
    env_path = Path(args.env_file)
    try:
        if env_path.stat().st_mode & 0o002:
            report.fail("env", f"{env_path} is world-writable")
        env = parse_env_file(env_path)
    except (OSError, OpsError) as error:
        report.fail("env", f"env file unreadable: {error}")
        env = {}
    if env:
        check_env(env, report)
    if env.get("TECHI_SECRETS_DIR"):
        check_secrets(Path(env["TECHI_SECRETS_DIR"]), report, args.api_uid, args.pg_uid)
    if env.get("TECHI_BACKUP_DIR"):
        check_staging(Path(env["TECHI_BACKUP_DIR"]), report, args.api_uid, Path(args.mounts))
    if args.recipients:
        try:
            load_recipients(Path(args.recipients))
            report.ok("recipients", "public age/SSH recipients only")
        except OpsError as error:
            report.fail("recipients", str(error))
    check_host(report, Path(args.meminfo))
    if args.compose:
        overlays = args.overlay or ["compose.linode.yaml"]
        bad = [o for o in overlays if not OVERLAY_NAME.match(o)]
        if bad:  # a plain file name inside the project dir, never a path (C-6)
            report.fail("compose", f"invalid overlay name: {', '.join(bad)}")
        else:
            compose = [
                "docker",
                "compose",
                "--project-directory",
                args.project_dir,
                "--env-file",
                str(env_path),
                "-f",
                f"{args.project_dir}/compose.yaml",
            ]
            for overlay in overlays:
                compose += ["-f", f"{args.project_dir}/{overlay}"]
            bind = args.allow_edge_bind or ("127.0.0.1" if args.allow_loopback_edge else None)
            if bind is not None and not edge_bind_allowed(bind):
                report.fail("compose", f"--allow-edge-bind {bind}: not 127.0.0.1 or RFC 1918 IPv4")
            else:
                check_compose(compose, report, runner or run_command, bind)
    if args.check_metadata_block:
        check_metadata_block(report, runner or run_command)
    if args.json:
        print(dump_json({"passed": report.passed, "results": report.results}))
    else:
        for item in report.results:
            print(f"{item['status']:<4} {item['check']:<10} {item['detail']}")
        print("PREFLIGHT PASSED" if report.passed else "PREFLIGHT FAILED")
    return 0 if report.passed else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
