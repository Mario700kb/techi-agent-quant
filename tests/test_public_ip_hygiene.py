"""R5-D P0-1: no globally routable IPv4 address in the R5 deployment / test material.

The repository is public. Examples must use RFC 1918 (private), RFC 5737 (documentation:
192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24), loopback or link-local addresses. This scans
repository TEXT only; nothing restricts which addresses an operator configures at run time.
There is deliberately no deny-list of real addresses here (that would publish them).
"""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCANNED = [
    "compose.linode.yaml",
    "deploy",
    "tools/release",
    "tools/ci/edge-rehearsal.sh",
    "tests/edge",
    "packages/maq-api/src/maq_api/logging_setup.py",
    "packages/maq-api/src/maq_api/readiness.py",
    "packages/maq-api/src/maq_api/state_snapshot.py",
    "packages/maq-api/tests/test_logging_setup.py",
    "packages/maq-api/tests/test_readiness.py",
    "packages/maq-api/tests/test_state_snapshot.py",
    "docs/phase-3/R5B_SPRINT_REPORT.md",
    "docs/phase-3/R5D_CORRECTIVE_REPORT.md",
    "docs/phase-3/IMAGE_SECURITY_R5B8.md",
    *(f"tests/{name}" for name in (
        "test_backupctl.py", "test_compose_linode.py", "test_deploy_kit.py",
        "test_healthcheck.py", "test_preflight.py", "test_release.py",
        "test_restore_promote.py", "test_public_ip_hygiene.py",
    )),
]  # fmt: skip
IPV4 = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])")


def files() -> list[Path]:
    out: list[Path] = []
    for entry in SCANNED:
        path = ROOT / entry
        if path.is_dir():
            out.extend(p for p in sorted(path.rglob("*")) if p.is_file()
                       and "__pycache__" not in p.parts)  # fmt: skip
        elif path.is_file():
            out.append(path)
    return out


def global_addresses(text: str) -> list[str]:
    found = []
    for match in IPV4.finditer(text):
        try:
            address = ipaddress.ip_address(match.group(1))
        except ValueError:
            continue  # e.g. a version string like 1.2.300.4
        if address.is_global:
            found.append(match.group(1))
    return found


def test_the_scanner_itself() -> None:
    assert global_addresses("ok 10.1.2.3 172.31.250.3 192.168.0.1 127.0.0.1 169.254.169.254") == []
    assert global_addresses("docs 192.0.2.1 198.51.100.0/24 203.0.113.77 0.0.0.0") == []
    public = [".".join(["8"] * 4), ".".join(["1", "1", "1", "0"])]  # built, not literal
    assert global_addresses(f"public {public[0]} and {public[1]}/24") == public
    assert global_addresses("version 2.11.8 and 0.13.7.1 is not an address") == []


@pytest.mark.parametrize("path", files(), ids=lambda p: p.relative_to(ROOT).as_posix())
def test_no_globally_routable_ipv4_literal(path: Path) -> None:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return  # binary fixtures carry no addresses
    found = global_addresses(text)
    # The addresses themselves are not printed: the message names the file only.
    assert not found, f"{len(found)} globally routable IPv4 literal(s); use RFC 5737 examples"
