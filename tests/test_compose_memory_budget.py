"""P1-09: one memory budget for the production VM. MT5 2 GiB each (measured peaks 1362 / 1398 MiB rule out the
roadmap's 1.5 GiB), the research sandbox bounded and one at a time, and OOM priorities that end research work first and protect postgres and the terminals
(deploy/runbooks/memory-limits.md)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
from pathlib import Path
from typing import Any

import pytest

from tools.ci.check_ci_policy import check_compose, load_compose

ROOT = Path(__file__).resolve().parents[1]
GIB = 1024
VM_MIB = 7422  # production VM RAM, read-only measurement 2026-12-09
SANDBOX_TARGET_MIB = (
    2048  # roadmap target, applied in the launcher config only after the peak is measured
)
# The resident production services and the files that define them, in stack order (later wins).
RESIDENT = {
    "postgres": ("compose.yaml", "compose.onprem.yaml"),
    "api": ("compose.yaml", "compose.onprem.yaml"),
    "proxy": ("compose.yaml", "compose.onprem.yaml", "compose.onprem.edge.yaml"),
    "mt5": ("compose.onprem.mt5.yaml",),
    "mt5-ea": ("compose.onprem.mt5-ea-terminal.yaml",),
    "research-worker": ("compose.research-worker.yaml",),
}
ONE_OFFS = {"research-validator": "compose.research-validator.yaml",
            "research-acquire": "compose.research-acquire.yaml"}  # fmt: skip
DEFAULT = re.compile(r"^\$\{(?P<var>[A-Z0-9_]+):-(?P<value>[^}]+)\}$")


def service(name: str, files: tuple[str, ...]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for file in files:
        merged.update(load_compose(ROOT / file)["services"].get(name) or {})
    return merged


def resolve(value: Any) -> str:
    match = DEFAULT.fullmatch(str(value))
    return match["value"] if match else str(value)


def mib(value: Any) -> int:
    text = resolve(value).lower()
    number, unit = re.fullmatch(r"(\d+)([mg]?)", text).groups()  # type: ignore[union-attr]
    return int(number) * (GIB if unit == "g" else 1) if unit else int(number) // (1024 * 1024)


@pytest.fixture(scope="module")
def launcher() -> Any:
    path = ROOT / "deploy" / "host" / "techi-research-launcher"
    loader = importlib.machinery.SourceFileLoader("techi_research_launcher_budget", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def stack() -> dict[str, dict[str, Any]]:
    return {name: service(name, files) for name, files in RESIDENT.items()}


def test_policy_still_accepts_every_changed_file() -> None:
    for name in ("compose.onprem.yaml", "compose.onprem.mt5.yaml", "compose.onprem.mt5-ea-terminal.yaml",
                 "compose.research-worker.yaml", *ONE_OFFS.values()):  # fmt: skip
        assert check_compose(ROOT / name) == [], name


def test_each_terminal_gets_2_gib_without_swap_and_a_rollback_variable(
    stack: dict[str, Any],
) -> None:
    for name, variable in (("mt5", "TECHI_MT5_MEM_LIMIT"), ("mt5-ea", "TECHI_MT5EA_MEM_LIMIT")):
        terminal = stack[name]
        assert terminal["mem_limit"] == terminal["memswap_limit"] == f"${{{variable}:-2048m}}", name
        assert mib(terminal["mem_limit"]) == 2048  # memory.peak 1362 / 1398 MiB measured


def test_the_resident_budget(stack: dict[str, Any], launcher: Any) -> None:
    limits = {name: mib(spec["mem_limit"]) for name, spec in stack.items()}
    assert limits == {"postgres": 1024, "api": 1536, "proxy": 128, "mt5": 2048, "mt5-ea": 2048,
                      "research-worker": 512}  # fmt: skip
    resident = sum(limits.values())
    assert resident == 7296 < VM_MIB  # was 8832 MiB (MT5 3072 + 2560) before P1-09
    sandbox_cap = launcher.HARD_CAPS["memory_mb"]
    assert (
        sandbox_cap == 3072
    )  # today's parameter: not lowered blindly, the peak is not measured yet
    assert resident + sandbox_cap == 10368  # was 11904 MiB
    # the roadmap's "about 8 G" is not reachable without cutting below the measured MT5 peaks: the OOM
    # priorities (next test) protect postgres and the terminals instead
    assert resident + SANDBOX_TARGET_MIB == 9344


def test_oom_priorities_end_research_first_and_protect_postgres_and_mt5(stack: dict[str, Any],
                                                                        launcher: Any) -> None:  # fmt: skip
    adj = {name: int(spec.get("oom_score_adj", 0)) for name, spec in stack.items()}
    adj["sandbox"] = launcher.SANDBOX_OOM_SCORE_ADJ
    for name, file in ONE_OFFS.items():
        adj[name] = int(load_compose(ROOT / file)["services"][name]["oom_score_adj"])
    assert adj == {"postgres": -500, "api": 0, "proxy": 0, "mt5": -300, "mt5-ea": -200,
                   "research-worker": 500, "sandbox": 1000, "research-validator": 800,
                   "research-acquire": 800}  # fmt: skip
    assert (adj["sandbox"] > adj["research-validator"] > adj["research-worker"] > adj["api"]
            > adj["mt5-ea"] > adj["mt5"] > adj["postgres"])  # fmt: skip
    assert max(adj.values()) == adj["sandbox"] == 1000 and min(adj.values()) == adj["postgres"]


def test_the_sandbox_is_one_at_a_time_with_a_bounded_memory_parameter(
    tmp_path: Path, launcher: Any
) -> None:
    worker = load_compose(ROOT / "compose.research-worker.yaml")["services"]["research-worker"]
    assert "deploy" not in worker and "scale" not in worker  # one worker
    assert (
        "one job at a time"
        in (ROOT / "deploy" / "research-worker" / "research_worker.py").read_text()
    )
    limits = json.loads((ROOT / "deploy" / "research-worker" / "limits.json").read_text())
    assert limits["memory_mb"] <= launcher.HARD_CAPS["memory_mb"]
    for folder in ("work", "requests", "results"):
        (tmp_path / folder).mkdir()
    cfg = launcher.check_config({
        "image": "sha256:" + "a" * 64, "uid": 10001, "work_root": str((tmp_path / "work").resolve()),
        "requests": str((tmp_path / "requests").resolve()), "results": str((tmp_path / "results").resolve()),
        "limits": {"cpus": 2, "memory_mb": SANDBOX_TARGET_MIB, "pids": 64, "wall_seconds": 900, "cpu_seconds": 900},
    })  # fmt: skip
    argv = launcher.command(cfg, "techi-research-0123456789ab-89abcdef", "/w/j/in", "/w/j/out")
    assert argv[argv.index("--memory") + 1] == argv[argv.index("--memory-swap") + 1] == "2048m"
    assert argv[argv.index("--oom-score-adj") + 1] == "1000"
    with pytest.raises(SystemExit):  # the cap is never exceeded by a config
        launcher.check_config({**cfg, "limits": {**cfg["limits"], "memory_mb": 4096}})


def test_the_rendered_stack_carries_the_limits(tmp_path: Path) -> None:
    from tests.test_mt5_image import compose_config

    services = compose_config(tmp_path)["services"]
    assert (
        services["mt5"]["mem_limit"] == services["mt5"]["memswap_limit"] == str(2048 * 1024 * 1024)
    )
    assert (services["mt5"]["oom_score_adj"], services["postgres"]["oom_score_adj"]) == (-300, -500)
    rollback = compose_config(tmp_path, TECHI_MT5_MEM_LIMIT="3072m")["services"]["mt5"]
    assert rollback["mem_limit"] == rollback["memswap_limit"] == str(3072 * 1024 * 1024)
