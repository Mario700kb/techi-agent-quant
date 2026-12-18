"""The host service that starts the MT5 terminals after Docker (deploy/host/techi-mt5-autostart). No Docker is contacted."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
HOST = ROOT / "deploy" / "host"


def load() -> Any:
    loader = importlib.machinery.SourceFileLoader("techi_mt5_autostart", str(HOST / "techi-mt5-autostart"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


auto = load()


class Docker:
    """``states``: what ``inspect`` reports now; ``after``: the states a started container goes through."""

    def __init__(self, states: dict[str, str], after: Sequence[str] = ("running starting", "running healthy"),
                 start_rc: int = 0) -> None:  # fmt: skip
        self.states, self.after, self.start_rc = dict(states), list(after), start_rc
        self.calls: list[list[str]] = []
        self.queue: dict[str, list[str]] = {}

    def __call__(self, arguments: Sequence[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(arguments))
        name = arguments[-1]
        if arguments[0] == "start":
            if self.start_rc == 0:
                self.queue[name] = list(self.after)
            return subprocess.CompletedProcess(arguments, self.start_rc, "", "boom")
        if self.queue.get(name):
            self.states[name] = self.queue[name].pop(0)
        if name not in self.states:
            return subprocess.CompletedProcess(arguments, 1, "", "No such object")
        return subprocess.CompletedProcess(arguments, 0, self.states[name] + "\n", "")

    @property
    def started(self) -> list[str]:
        return [c[1] for c in self.calls if c[0] == "start"]


@pytest.fixture
def volumes(tmp_path: Path) -> list[tuple[str, Path]]:
    out = [("techi-mt5-1", tmp_path / "mt5"), ("techi-mt5-ea-1", tmp_path / "mt5-ea")]
    for _, path in out:
        path.mkdir()
    return out


def go(volumes: list[tuple[str, Path]], docker: Docker, **change: Any) -> tuple[int, str]:
    lines: list[str] = []
    ticks = iter(range(0, 10**6, 5))
    given = {"hold_file": volumes[0][1].parent / "hold", "is_mount": lambda _: True, "clock": lambda: next(ticks),
             "sleep": lambda _: None, **change}  # fmt: skip
    return auto.start_all(volumes, run=docker, log=lines.append, **given), "\n".join(lines)


def test_after_a_boot_both_terminals_are_started_and_waited_for(volumes: Any) -> None:
    docker = Docker({"techi-mt5-1": "exited ", "techi-mt5-ea-1": "exited "})
    code, log = go(volumes, docker)
    assert code == 0 and docker.started == ["techi-mt5-1", "techi-mt5-ea-1"] and log.count("healthy") == 2


def test_running_terminals_are_never_touched(volumes: Any) -> None:
    docker = Docker({"techi-mt5-1": "running healthy", "techi-mt5-ea-1": "running healthy"})
    assert go(volumes, docker)[0] == 0 and docker.started == []


def test_a_terminal_that_restarts_for_its_own_update_is_waited_for(volumes: Any) -> None:
    after = ["running starting", "restarting ", "running starting", "running healthy"]
    docker = Docker({"techi-mt5-1": "exited ", "techi-mt5-ea-1": "running healthy"}, after)
    assert go(volumes, docker)[0] == 0 and docker.started == ["techi-mt5-1"]


def test_a_non_demo_sentinel_keeps_that_terminal_down_and_starts_the_other(volumes: Any) -> None:
    (volumes[0][1] / "NON-DEMO-REFUSED").write_text("x")
    docker = Docker({"techi-mt5-1": "exited ", "techi-mt5-ea-1": "exited "})
    code, log = go(volumes, docker)
    assert code == 1 and docker.started == ["techi-mt5-ea-1"] and "NON-DEMO" in log


def test_an_unmounted_volume_is_refused(volumes: Any) -> None:
    docker = Docker({"techi-mt5-1": "exited ", "techi-mt5-ea-1": "exited "})
    code, log = go(volumes, docker, is_mount=lambda p: p.name == "mt5")
    assert code == 1 and docker.started == ["techi-mt5-1"] and "mt5-ea is not mounted" in log


@pytest.mark.parametrize(("text", "started"), [
    ("all\n", []), ("techi-mt5-ea-1  # maintenance\n", ["techi-mt5-1"]), ("# nothing\n\n", ["techi-mt5-1", "techi-mt5-ea-1"]),
])  # fmt: skip
def test_the_hold_file_of_the_operator_is_respected(volumes: Any, tmp_path: Path, text: str, started: list[str]) -> None:
    (tmp_path / "hold").write_text(text)
    docker = Docker({"techi-mt5-1": "exited ", "techi-mt5-ea-1": "exited "})
    assert go(volumes, docker)[0] == 0 and docker.started == started


def test_an_unreadable_hold_file_holds_everything(volumes: Any, tmp_path: Path) -> None:
    (tmp_path / "hold").mkdir()
    docker = Docker({"techi-mt5-1": "exited ", "techi-mt5-ea-1": "exited "})
    assert go(volumes, docker)[0] == 0 and docker.started == []


def test_failures_are_reported(volumes: Any) -> None:
    assert go(volumes, Docker({"techi-mt5-1": "exited "}))[0] == 1  # the other container does not exist
    both = {"techi-mt5-1": "exited ", "techi-mt5-ea-1": "exited "}
    assert go(volumes, Docker(both, start_rc=1))[0] == 1
    code, log = go(volumes, Docker(both, after=["running starting"]))
    assert code == 1 and "not healthy after 420 s" in log


def test_it_only_ever_inspects_and_starts(volumes: Any) -> None:
    docker = Docker({"techi-mt5-1": "exited ", "techi-mt5-ea-1": "exited "})
    go(volumes, docker)
    assert {c[0] for c in docker.calls} == {"inspect", "start"}


def test_the_containers_and_volumes_are_those_of_the_compose_files_whose_policy_stays() -> None:
    """``on-failure:5`` is a safety rule (ADR-0016: exit 3, a non-DEMO account, never restarts); this service is the addition."""
    assert [name for name, _ in auto.TERMINALS] == ["techi-mt5-1", "techi-mt5-ea-1"]
    for file, service in (("compose.onprem.mt5.yaml", "mt5"), ("compose.onprem.mt5-ea-terminal.yaml", "mt5-ea")):
        body = yaml.safe_load((ROOT / file).read_text())
        assert body["services"][service]["restart"] == "on-failure:5"


def test_the_units_order_docker_after_the_database_and_the_terminals_after_docker() -> None:
    unit = (HOST / "techi-mt5-autostart.service").read_text()
    drop_in = (HOST / "docker-techi-mounts.conf").read_text()
    assert "RequiresMountsFor=/srv/techi/pgdata\n" in drop_in and "/srv/techi/mt5" not in drop_in.split("[Unit]")[1]
    assert "After=docker.service" in unit and "PartOf=docker.service" in unit and "WantedBy=docker.service" in unit
    assert "Requires=docker.service techi-mt5-egress-firewall.service" in unit  # never without the egress filter
    timeout = int(unit.split("TimeoutStartSec=")[1].split()[0])
    assert timeout > auto.HEALTH_TIMEOUT
