"""deploy/host/techi-external-api-firewall (the production NPM source filter) against a fake iptables.

P0-02: the script and unit were running on the production VM but only existed on an archived branch; they are the
installed versions now. No root and no kernel: `iptables` and `iptables-restore` are shell stubs that log their
arguments, and a state file stands for "the jump rule exists".
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.markers import posix_shell

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "deploy" / "host" / "techi-external-api-firewall"
UNIT = ROOT / "deploy" / "host" / "techi-external-api-firewall.service"

IPTABLES = """#!/bin/sh
echo "iptables $*" >> "$FAKE_LOG"
case " $* " in
  *" -C "*) [ -e "$FAKE_STATE" ] ;;
  *" -I "*) : > "$FAKE_STATE" ;;
  *" -D "*) rm -f "$FAKE_STATE" ;;
esac
"""
RESTORE = """#!/bin/sh
echo "iptables-restore $*" >> "$FAKE_LOG"
cat >> "$FAKE_LOG"
"""
BIND, SOURCE = "10.20.30.40", "10.20.30.41"
GOOD = {"TECHI_EDGE_IP": BIND, "TECHI_EXTERNAL_NPM_SOURCE_IP": SOURCE}
JUMP = (
    f"-p tcp -m conntrack --ctorigdst {BIND} --ctorigdstport 8000 --ctdir ORIGINAL -j TECHI-NPM-API"
)


@pytest.fixture
def fake(tmp_path: Path) -> dict[str, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("iptables", IPTABLES), ("iptables-restore", RESTORE)):
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    return {
        "bin": bin_dir,
        "env": tmp_path / "external-npm.env",
        "log": tmp_path / "log",
        "state": tmp_path / "state",
    }


def run(fake: dict[str, Path], action: str, text: str | None = None, **values: str):
    fake["env"].write_text(
        text if text is not None else "".join(f"{k}={v}\n" for k, v in values.items())
    )
    bash = shutil.which("bash")
    assert bash
    env = {
        **os.environ,
        "PATH": f"{fake['bin']}{os.pathsep}{os.environ['PATH']}",
        "FAKE_LOG": str(fake["log"]),
        "FAKE_STATE": str(fake["state"]),
    }
    return subprocess.run(
        [bash, str(SCRIPT), action, str(fake["env"])],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def log(fake: dict[str, Path]) -> str:
    return fake["log"].read_text() if fake["log"].exists() else ""


@posix_shell
def test_apply_allows_only_the_npm_source_then_drops_and_jumps_first(
    fake: dict[str, Path],
) -> None:
    result = run(fake, "apply", **GOOD)
    assert result.returncode == 0, result.stderr
    text = log(fake)
    assert f"-A TECHI-NPM-API -s {SOURCE}/32 -j RETURN" in text
    assert text.index("-j RETURN") < text.index("-A TECHI-NPM-API -j DROP")
    assert f"iptables -w -I DOCKER-USER 1 {JUMP}" in text  # inserted at the top of DOCKER-USER
    assert "-F TECHI-NPM-API\n-A" in text  # only our own chain is replaced, inside one restore
    assert "--noflush" in text


@posix_shell
def test_apply_is_idempotent_when_the_jump_already_exists(fake: dict[str, Path]) -> None:
    run(fake, "apply", **GOOD)
    first = log(fake).count(" -I DOCKER-USER")
    assert run(fake, "apply", **GOOD).returncode == 0
    assert log(fake).count(" -I DOCKER-USER") == first == 1


@posix_shell
def test_remove_deletes_the_jump_then_only_our_chain(fake: dict[str, Path]) -> None:
    run(fake, "apply", **GOOD)
    assert run(fake, "remove", **GOOD).returncode == 0
    text = log(fake)
    assert f"iptables -w -D DOCKER-USER {JUMP}" in text
    assert "iptables -w -F TECHI-NPM-API" in text and "iptables -w -X TECHI-NPM-API" in text
    assert (
        "-F DOCKER-USER" not in text and "-X DOCKER-USER" not in text
    )  # never flushes foreign rules
    assert not fake["state"].exists()


@posix_shell
@pytest.mark.parametrize(
    "values",
    [
        {"TECHI_EDGE_IP": BIND},  # source missing
        {"TECHI_EXTERNAL_NPM_SOURCE_IP": SOURCE},  # bind missing
        {**GOOD, "TECHI_EXTERNAL_NPM_SOURCE_IP": BIND},  # same address
        {**GOOD, "TECHI_EDGE_IP": "127.0.0.1"},  # loopback
        {**GOOD, "TECHI_EXTERNAL_NPM_SOURCE_IP": "0.0.0.0"},  # unspecified
        {**GOOD, "TECHI_EXTERNAL_NPM_SOURCE_IP": "224.0.0.1"},  # multicast
        {**GOOD, "TECHI_EXTERNAL_NPM_SOURCE_IP": "10.20.30.0/24"},  # not a single address
    ],
)
def test_invalid_values_touch_no_firewall_rule(
    fake: dict[str, Path], values: dict[str, str]
) -> None:
    assert run(fake, "apply", **values).returncode != 0
    assert log(fake) == ""


@posix_shell
def test_a_duplicated_value_is_refused(fake: dict[str, Path]) -> None:
    text = f"TECHI_EDGE_IP={BIND}\nTECHI_EDGE_IP={BIND}\nTECHI_EXTERNAL_NPM_SOURCE_IP={SOURCE}\n"
    assert run(fake, "apply", text=text).returncode != 0
    assert log(fake) == ""


@posix_shell
def test_unknown_action_is_refused_without_touching_the_firewall(fake: dict[str, Path]) -> None:
    assert run(fake, "flush", **GOOD).returncode == 2
    assert log(fake) == ""


def test_unit_runs_before_docker_and_follows_its_restarts() -> None:
    text = UNIT.read_text()
    for line in (
        "Before=docker.service",
        "PartOf=docker.service",
        "RequiredBy=docker.service",
        "Type=oneshot",
        "RemainAfterExit=yes",
        "ExecStart=/opt/techi/deploy/host/techi-external-api-firewall apply /etc/techi/external-npm.env",
    ):
        assert line in text, line
    assert "TEMPLATE" not in text.upper()  # the installed unit, not an inactive template
    assert "iptables -F" not in SCRIPT.read_text()  # never flushes
