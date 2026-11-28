"""Render local host-security candidates and check account/credential metadata."""

from __future__ import annotations

import argparse
import grp
import ipaddress
import json
import os
import pwd
import re
import stat
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from deploy.techi_ops.common import Refused, write_exclusive
from deploy.techi_ops.preflight import is_rfc1918

ACCOUNT_NAME = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
SERVICE_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}\.service")
STATE_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")
NON_LOGIN_SHELLS = {"/usr/sbin/nologin", "/sbin/nologin", "/usr/bin/false", "/bin/false"}
PRIVILEGED_GROUPS = {
    "admin", "adm", "disk", "docker", "incus", "libvirt", "lxd", "root", "shadow", "sudo",
    "systemd-journal", "wheel",
}  # fmt: skip


@dataclass(frozen=True)
class RemoteManagement:
    service: str
    account: str
    state_directory: str


@dataclass(frozen=True)
class HostPolicy:
    agent: str
    administrator: str
    recovery: str
    management_networks: tuple[str, ...]
    remote_management: RemoteManagement | None


def _account_name(value: object) -> str:
    if not isinstance(value, str) or not ACCOUNT_NAME.fullmatch(value) or value == "root":
        raise Refused("Each role requires a dedicated non-root account name.")
    return value


def load_policy(path: Path) -> HostPolicy:
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        raise Refused("Host policy cannot be read as JSON.") from None
    required = {"agent", "administrator", "recovery", "management_networks"}
    if not isinstance(config, dict) or not required <= config.keys() <= required | {
        "remote_management"
    }:
        raise Refused(
            "Host policy requires agent, administrator, recovery and management_networks."
        )

    agent = _account_name(config["agent"])
    administrator = _account_name(config["administrator"])
    recovery = _account_name(config["recovery"])
    rmm = None
    if "remote_management" in config:
        raw = config["remote_management"]
        if not isinstance(raw, dict) or raw.keys() != {"service", "account", "state_directory"}:
            raise Refused("Remote management requires service, account and state_directory.")
        service, state_directory = raw["service"], raw["state_directory"]
        if (
            not isinstance(service, str)
            or not SERVICE_NAME.fullmatch(service)
            or service in {"ssh.service", "sshd.service"}
        ):
            raise Refused("Remote management requires one systemd service unit name.")
        if not isinstance(state_directory, str) or not STATE_NAME.fullmatch(state_directory):
            raise Refused("Remote management requires a dedicated state directory name.")
        rmm = RemoteManagement(service, _account_name(raw["account"]), state_directory)

    accounts = [agent, administrator, recovery]
    if rmm is not None:
        accounts.append(rmm.account)
    if len(set(accounts)) != len(accounts):
        raise Refused("Agent, administration, recovery and management accounts must be distinct.")

    sources = config["management_networks"]
    if not isinstance(sources, list) or not sources or not all(isinstance(n, str) for n in sources):
        raise Refused("Specify at least one private management CIDR.")
    try:
        # Scoped IPv6 addresses admit arbitrary text after "%". Only literals belong in Match.
        if any(not re.fullmatch(r"[0-9a-fA-F:./]+", source) for source in sources):
            raise ValueError
        networks = [ipaddress.ip_network(source, strict=True) for source in sources]
    except ValueError:
        raise Refused("Management sources must be CIDRs without host bits.") from None
    if any(not is_rfc1918(network) for network in networks):
        raise Refused("Management CIDRs must be RFC 1918 IPv4 or ULA IPv6.")
    return HostPolicy(agent, administrator, recovery, tuple(map(str, networks)), rmm)


def render_policy(policy: HostPolicy, output: Path) -> None:
    accounts = f"{policy.agent},{policy.administrator}"
    outside_networks = ",".join(["*", *(f"!{network}" for network in policy.management_networks)])
    files = {
        "techi-agent.sudoers": (
            f"{policy.agent} ALL=(root) PASSWD: NOSETENV: "
            "/usr/bin/systemctl is-active --quiet techi.service\n"
        ),
        "techi-management.sshd": (
            f"Match User {accounts} Address {outside_networks}\n"
            f"    DenyUsers {policy.agent} {policy.administrator}\n"
            f"Match User {accounts}\n"
            "    PasswordAuthentication no\n"
            "    DisableForwarding yes\n"
            "    PermitTunnel no\n"
            "    PermitUserRC no\n"
        ),
    }
    rmm = policy.remote_management
    if rmm is not None:
        files[f"{rmm.service}.d/90-techi-hardening.conf"] = (
            "[Service]\n"
            f"User={rmm.account}\n"
            "Group=\n"
            "SupplementaryGroups=\n"
            "NoNewPrivileges=yes\n"
            "CapabilityBoundingSet=\n"
            "AmbientCapabilities=\n"
            "PrivateDevices=yes\n"
            "PrivateTmp=yes\n"
            "ProtectSystem=strict\n"
            "ProtectHome=yes\n"
            "ProtectKernelModules=yes\n"
            "ProtectKernelTunables=yes\n"
            "ProtectControlGroups=yes\n"
            "RestrictSUIDSGID=yes\n"
            "UMask=0077\n"
            "StateDirectory=\n"
            f"StateDirectory={rmm.state_directory}\n"
            "StateDirectoryMode=0700\n"
        )

    try:
        output.mkdir(mode=0o700)
        for filename, content in files.items():
            candidate = output / filename
            candidate.parent.mkdir(mode=0o700, exist_ok=True)
            write_exclusive(candidate, content.encode())
    except OSError:
        raise Refused("Cannot create the candidate bundle in a new output directory.") from None


def check_accounts(policy: HostPolicy) -> None:
    """Check local account identity and inherited groups without emitting names."""
    roles = {
        "agent": policy.agent,
        "administrator": policy.administrator,
        "recovery": policy.recovery,
    }
    if policy.remote_management is not None:
        roles["remote management"] = policy.remote_management.account

    seen_uids: set[int] = set()
    for role, name in roles.items():
        try:
            account = pwd.getpwnam(name)
            if account.pw_uid == 0 or account.pw_uid in seen_uids:
                raise Refused(f"The {role} account shares a privileged or existing role UID.")
            if role == "remote management" and account.pw_shell not in NON_LOGIN_SHELLS:
                raise Refused("The remote management account requires a non-login shell.")
            if role in {"agent", "remote management"}:
                for gid in os.getgrouplist(name, account.pw_gid):
                    if gid == 0 or grp.getgrgid(gid).gr_name in PRIVILEGED_GROUPS:
                        raise Refused(f"The {role} account inherits a privileged group.")
        except (KeyError, OSError):
            raise Refused(f"The {role} account or group could not be verified.") from None
        seen_uids.add(account.pw_uid)


def check_credential(path: Path, owner_uid: int) -> None:
    """Use metadata only. Treat links, public directories and shared files as unsafe."""
    if not path.is_absolute() or ".." in path.parts or owner_uid < 0:
        raise Refused("Use an absolute credential path and a valid owner UID.")
    try:
        file_info = path.lstat()
        directory = path.parent.lstat()
        if (
            not stat.S_ISREG(file_info.st_mode)
            or file_info.st_nlink != 1
            or file_info.st_uid != owner_uid
            or stat.S_IMODE(file_info.st_mode) != 0o400
        ):
            raise Refused(
                "Credential must be a single-link regular file with the expected UID and mode 0400."
            )
        if (
            not stat.S_ISDIR(directory.st_mode)
            or directory.st_uid not in {0, owner_uid}
            or stat.S_IMODE(directory.st_mode) != 0o700
        ):
            raise Refused(
                "Credential directory must be owned by root or the consumer and use mode 0700."
            )
        for parent in path.parents[1:]:
            info = parent.lstat()
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid not in {0, owner_uid}
                or info.st_mode & 0o022
            ):
                raise Refused(
                    "Credential ancestry must consist of trusted, non-publicly-writable directories."
                )
    except OSError:
        raise Refused("Credential file metadata is unavailable.") from None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    render = commands.add_parser("render", help="generate candidates without installing them")
    render.add_argument("--policy", type=Path, required=True)
    render.add_argument("--output", type=Path, required=True)
    accounts = commands.add_parser("check-accounts", help="check local role separation and groups")
    accounts.add_argument("--policy", type=Path, required=True)
    credential = commands.add_parser("check-credential", help="validate credential metadata only")
    credential.add_argument("--file", type=Path, required=True)
    credential.add_argument("--owner-uid", type=int, required=True)
    try:
        args = parser.parse_args(argv)
        if args.command == "render":
            render_policy(load_policy(args.policy), args.output)
            print("Host policy candidates created.")
        elif args.command == "check-accounts":
            check_accounts(load_policy(args.policy))
            print("Role identities and restricted account groups passed.")
        else:
            check_credential(args.file, args.owner_uid)
            print("Credential metadata passed.")
    except Refused as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return exc.exit_code
    return 0
