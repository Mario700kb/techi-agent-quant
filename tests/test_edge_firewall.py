"""C-10 LAN variant: deploy/host/techi-edge-firewall against a fake iptables (no root, no kernel)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.markers import posix_shell

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "deploy" / "host" / "techi-edge-firewall"
UNIT = ROOT / "deploy" / "host" / "techi-edge-firewall.service"

# A fake `iptables` that keeps DOCKER-USER in a file. It runs the stdlib-only helper below through
# the current interpreter (sys.executable), never through a shebang of its own.
FAKE = """
import sys
from pathlib import Path
state = Path(sys.argv[1]); args = sys.argv[2:]
rules = state.read_text().splitlines() if state.exists() else []
if args[:1] == ["-N"]:
    sys.exit(1 if state.exists() else (state.write_text("") or 0))
if args[:1] == ["-S"]:
    print("-N DOCKER-USER"); print("\\n".join(rules)); sys.exit(0)
if args[:1] == ["-I"]:
    pos = int(args[2]) - 1; rules.insert(pos, "-A DOCKER-USER " + " ".join(args[3:]))
elif args[:1] == ["-D"]:
    rules.remove("-A DOCKER-USER " + " ".join(args[2:]))
else:
    sys.exit(f"unsupported: {args}")
state.write_text("\\n".join(rules) + ("\\n" if rules else ""))
"""


@pytest.fixture
def fake(tmp_path: Path) -> dict[str, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    helper = tmp_path / "fake_iptables.py"
    helper.write_text(FAKE)
    state = tmp_path / "docker-user"
    state.write_text("-A DOCKER-USER -d 169.254.169.254/32 -j DROP\n")  # someone else's rule
    wrapper = bin_dir / "iptables"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{helper}" "{state}" "$@"\n')
    wrapper.chmod(0o755)
    env_file = tmp_path / "techi.env"
    return {"bin": bin_dir, "state": state, "env": env_file}


def run(fake: dict[str, Path], action: str, **values: str) -> subprocess.CompletedProcess[str]:
    fake["env"].write_text("".join(f"{k}={v}\n" for k, v in values.items()))
    bash = shutil.which("bash")
    assert bash
    env = {**os.environ, "PATH": f"{fake['bin']}{os.pathsep}{os.environ['PATH']}"}
    return subprocess.run([bash, str(SCRIPT), action, str(fake["env"])], capture_output=True,
                          text=True, env=env, check=False)  # fmt: skip


def rules(fake: dict[str, Path]) -> list[str]:
    return fake["state"].read_text().splitlines()


GOOD = {"TECHI_EDGE_IP": "10.20.30.40", "TECHI_EDGE_ALLOWED_SOURCES": "10.20.30.41/32"}
MATCH = "-p tcp -m conntrack --ctorigdst 10.20.30.40 --ctorigdstport 8443 --ctdir ORIGINAL"


@posix_shell
def test_apply_allows_only_the_listed_sources_then_drops(fake: dict[str, Path]) -> None:
    result = run(fake, "apply", **GOOD)
    assert result.returncode == 0, result.stderr
    assert rules(fake) == [
        f"-A DOCKER-USER -s 10.20.30.41/32 {MATCH} -m comment --comment techi-edge -j RETURN",
        f"-A DOCKER-USER {MATCH} -m comment --comment techi-edge -j DROP",
        "-A DOCKER-USER -d 169.254.169.254/32 -j DROP",  # untouched, still after ours
    ]


@posix_shell
def test_apply_is_idempotent_and_remove_keeps_foreign_rules(fake: dict[str, Path]) -> None:
    run(fake, "apply", **GOOD)
    run(fake, "apply", **{**GOOD, "TECHI_EDGE_ALLOWED_SOURCES": "10.20.30.41/32,10.20.30.42/32"})
    tagged = [r for r in rules(fake) if "techi-edge" in r]
    assert len(tagged) == 3 and tagged[-1].endswith("-j DROP")
    assert run(fake, "remove", **GOOD).returncode == 0
    assert rules(fake) == ["-A DOCKER-USER -d 169.254.169.254/32 -j DROP"]


@posix_shell
@pytest.mark.parametrize("values", [
    {**GOOD, "TECHI_EDGE_IP": "203.0.113.5"},           # not RFC 1918
    {**GOOD, "TECHI_EDGE_IP": ""},
    {**GOOD, "TECHI_EDGE_ALLOWED_SOURCES": ""},
    {**GOOD, "TECHI_EDGE_ALLOWED_SOURCES": "0.0.0.0/0"},
    {**GOOD, "TECHI_EDGE_ALLOWED_SOURCES": "10.0.0.0/8"},  # wider than /16
    {**GOOD, "TECHI_EDGE_ALLOWED_SOURCES": "10.20.30.41/24"},  # host bits set
])  # fmt: skip
def test_invalid_values_change_nothing(fake: dict[str, Path], values: dict[str, str]) -> None:
    before = rules(fake)
    assert run(fake, "apply", **values).returncode != 0
    assert rules(fake) == before


def test_unit_runs_before_docker_and_follows_its_restarts() -> None:
    text = UNIT.read_text()
    for line in ("Before=docker.service", "PartOf=docker.service", "WantedBy=docker.service",
                 "Type=oneshot", "RemainAfterExit=yes"):  # fmt: skip
        assert line in text, line
    script = SCRIPT.read_text()
    assert "iptables -F" not in script and "-X DOCKER-USER" not in script  # never flushes
