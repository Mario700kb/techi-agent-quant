"""deploy/host/techi-mt5-egress-firewall against a fake iptables (no root, no kernel)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.markers import posix_shell
from tests.test_edge_firewall import FAKE

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "deploy" / "host" / "techi-mt5-egress-firewall"
UNIT = ROOT / "deploy" / "host" / "techi-mt5-egress-firewall.service"
SUB = "172.31.252.0/24"
TAG = "-m comment --comment techi-mt5-egress"


@pytest.fixture
def fake(tmp_path: Path) -> dict[str, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    helper = tmp_path / "fake_iptables.py"
    helper.write_text(FAKE)
    state = tmp_path / "docker-user"
    state.write_text("-A DOCKER-USER -s 10.20.30.41/32 -m comment --comment techi-edge -j RETURN\n")
    wrapper = bin_dir / "iptables"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{helper}" "{state}" "$@"\n')
    wrapper.chmod(0o755)
    return {"bin": bin_dir, "state": state, "env": tmp_path / "techi.env"}


def run(fake: dict[str, Path], action: str, **values: str) -> subprocess.CompletedProcess[str]:
    fake["env"].write_text("".join(f"{k}={v}\n" for k, v in values.items()))
    bash = shutil.which("bash")
    assert bash
    env = {**os.environ, "PATH": f"{fake['bin']}{os.pathsep}{os.environ['PATH']}"}
    return subprocess.run([bash, str(SCRIPT), action, str(fake["env"])], capture_output=True,
                          text=True, env=env, check=False)  # fmt: skip


def rules(fake: dict[str, Path]) -> list[str]:
    return fake["state"].read_text().splitlines()


@posix_shell
def test_apply_allows_dns_and_https_refuses_the_lan_and_drops_the_rest(
    fake: dict[str, Path],
) -> None:
    result = run(fake, "apply", TECHI_MT5EGRESS_SUBNET=SUB)
    assert result.returncode == 0, result.stderr
    assert rules(fake) == [
        f"-A DOCKER-USER -s {SUB} -m conntrack --ctstate ESTABLISHED,RELATED {TAG} -j RETURN",
        f"-A DOCKER-USER -s {SUB} -p udp --dport 53 {TAG} -j RETURN",
        f"-A DOCKER-USER -s {SUB} -p tcp --dport 53 {TAG} -j RETURN",
        f"-A DOCKER-USER -s {SUB} -d 10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10,"
        f"169.254.0.0/16 {TAG} -j DROP",
        f"-A DOCKER-USER -s {SUB} -p tcp --dport 443 {TAG} -j RETURN",
        f"-A DOCKER-USER -s {SUB} -m limit --limit 6/min {TAG} -j LOG --log-prefix "
        "techi-mt5-egress-drop:",  # no space: iptables -S must print it unquoted for remove
        f"-A DOCKER-USER -s {SUB} {TAG} -j DROP",
        "-A DOCKER-USER -s 10.20.30.41/32 -m comment --comment techi-edge -j RETURN",  # untouched
    ]


@posix_shell
def test_apply_is_idempotent_and_remove_takes_only_its_own_rules(fake: dict[str, Path]) -> None:
    assert run(fake, "apply", TECHI_MT5EGRESS_SUBNET=SUB).returncode == 0
    assert run(fake, "apply", TECHI_MT5EGRESS_SUBNET=SUB).returncode == 0
    assert sum("techi-mt5-egress" in r for r in rules(fake)) == 7
    assert run(fake, "remove", TECHI_MT5EGRESS_SUBNET=SUB).returncode == 0
    assert rules(fake) == [
        "-A DOCKER-USER -s 10.20.30.41/32 -m comment --comment techi-edge -j RETURN"
    ]


@posix_shell
@pytest.mark.parametrize("subnet", ["", "8.8.8.0/24", "172.31.252.1/24", "10.0.0.0/8", "fd00::/64"])
def test_a_bad_subnet_changes_nothing(fake: dict[str, Path], subnet: str) -> None:
    before = rules(fake)
    result = run(fake, "apply", TECHI_MT5EGRESS_SUBNET=subnet)
    assert result.returncode != 0 and "TECHI_MT5EGRESS_SUBNET" in result.stderr
    assert rules(fake) == before


def test_the_unit_runs_before_docker_and_again_with_it() -> None:
    text = UNIT.read_text()
    assert "Before=docker.service" in text and "PartOf=docker.service" in text
    assert "techi-mt5-egress-firewall apply" in text and "techi-mt5-egress-firewall remove" in text


@posix_shell
def test_the_ea_scalping_subnet_gets_the_same_rules_and_nothing_else_changes(
    fake: dict[str, Path],
) -> None:
    ea = "172.31.253.0/24"
    assert run(fake, "apply", TECHI_MT5EGRESS_SUBNET=SUB).returncode == 0
    primary_only = [r for r in rules(fake) if "techi-mt5-egress" in r]
    result = run(fake, "apply", TECHI_MT5EGRESS_SUBNET=SUB, TECHI_MT5EAEGRESS_SUBNET=ea)
    assert result.returncode == 0, result.stderr
    both = [r for r in rules(fake) if "techi-mt5-egress" in r]
    assert len(both) == 14 and set(primary_only) <= set(both)
    assert [
        r.replace(ea, SUB) for r in both if f"-s {ea} " in r
    ] == primary_only  # identical rules per subnet
    assert (
        run(
            fake, "apply", TECHI_MT5EGRESS_SUBNET=SUB, TECHI_MT5EAEGRESS_SUBNET="8.8.8.0/24"
        ).returncode
        != 0
    )


KERNEL_LIKE = """
import sys
from pathlib import Path
state = Path(sys.argv[1]); args = sys.argv[2:]
rules = state.read_text().splitlines() if state.exists() else []   # canonical form, unquoted
def shown(rule):  # what the real iptables -S prints: the LOG prefix quoted
    head, sep, tail = rule.partition("--log-prefix ")
    return head + sep + ('"' + tail + '"' if sep else "")
if args[:1] == ["-N"]:
    sys.exit(1)
if args[:1] == ["-S"]:
    print("-N DOCKER-USER"); print("\\n".join(shown(r) for r in rules)); sys.exit(0)
if args[:1] == ["-I"]:
    rules.insert(int(args[2]) - 1, "-A DOCKER-USER " + " ".join(args[3:]))
elif args[:1] == ["-D"]:
    rule = "-A DOCKER-USER " + " ".join(args[2:])
    if rule not in rules:
        sys.exit("iptables: Bad rule (does a matching rule exist in that chain?).")
    rules.remove(rule)
state.write_text("\\n".join(rules) + ("\\n" if rules else ""))
"""


@posix_shell
def test_remove_and_reapply_survive_the_quoted_log_prefix(fake: dict[str, Path]) -> None:
    """Regression 2026-12-02: the real iptables quotes --log-prefix in -S; remove stopped half way."""
    helper = fake["bin"].parent / "fake_iptables.py"
    helper.write_text(KERNEL_LIKE)
    assert run(fake, "apply", TECHI_MT5EGRESS_SUBNET=SUB).returncode == 0
    assert any('--log-prefix "techi-mt5-egress-drop:"' in line for line in
               subprocess.run([str(fake["bin"] / "iptables"), "-S"], capture_output=True, text=True).stdout.splitlines())
    again = run(fake, "apply", TECHI_MT5EGRESS_SUBNET=SUB)  # a restart: remove, then apply
    assert again.returncode == 0, again.stderr
    assert sum("techi-mt5-egress" in r for r in rules(fake)) == 7
    assert run(fake, "remove", TECHI_MT5EGRESS_SUBNET=SUB).returncode == 0
    assert not [r for r in rules(fake) if "techi-mt5-egress" in r]
    assert rules(fake) == ["-A DOCKER-USER -s 10.20.30.41/32 -m comment --comment techi-edge -j RETURN"]
