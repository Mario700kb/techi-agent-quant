"""OD-09: the host research launcher starts only the approved sandbox; the worker has no Docker socket."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]
IMAGE = "sha256:" + "a" * 64
NAME = "techi-research-0123456789ab-89abcdef"
LIMITS = {"cpus": 2, "memory_mb": 3072, "pids": 64, "wall_seconds": 900, "cpu_seconds": 900}


def load(path: Path, name: str) -> Any:
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture
def host() -> Any:
    return load(ROOT / "deploy" / "host" / "techi-research-launcher", "techi_research_launcher")


@pytest.fixture
def cfg(tmp_path: Path, host: Any) -> dict[str, Any]:
    base = tmp_path.resolve()
    for folder in ("work", "requests", "results"):
        (base / folder).mkdir()
    return host.check_config({"image": IMAGE, "uid": os.getuid(), "work_root": str(base / "work"),
                              "requests": str(base / "requests"), "results": str(base / "results"),
                              "limits": dict(LIMITS)})  # fmt: skip


def job(cfg: dict[str, Any], name: str = "techi-research-abc") -> tuple[str, str]:
    root = Path(cfg["work_root"]) / name
    (root / "in").mkdir(parents=True)
    (root / "out").mkdir()
    for f in ("job.json", "strategy.json", "dataset.csv", "costs.json"):
        (root / "in" / f).write_text("x")
    return str(root / "in"), str(root / "out")


def request(cfg: dict[str, Any], in_dir: str, out_dir: str, **change: Any) -> Path:
    body = {
        "format": "techi-research-launch/1",
        "name": NAME,
        "inputs": in_dir,
        "output": out_dir,
        "image": IMAGE,
    }
    body.update(change)
    path = Path(cfg["requests"]) / f"{NAME}.json"
    path.write_text(json.dumps(body))
    return path


class Docker:
    def __init__(self, timeout: bool = False) -> None:
        self.calls: list[list[str]] = []
        self.timeout = timeout

    def __call__(self, argv: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        if self.timeout and argv[1] == "run":
            raise subprocess.TimeoutExpired(argv, 1)
        return subprocess.CompletedProcess(argv, 0, "", "")


def result(cfg: dict[str, Any]) -> dict[str, Any]:
    return dict(json.loads((Path(cfg["results"]) / f"{NAME}.json").read_text()))


def test_a_valid_request_runs_exactly_the_fixed_sandbox_command(
    host: Any, cfg: dict[str, Any]
) -> None:
    inputs, output = job(cfg)
    docker = Docker()
    body = host.process(cfg, request(cfg, inputs, output), run=docker)
    assert body["returncode"] == 0 and result(cfg)["image"] == IMAGE
    uid = os.getuid()
    assert docker.calls == [[
        "docker", "run", "--rm", "--name", NAME, "--network", "none", "--read-only", "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges", "--cpus", "2", "--memory", "3072m", "--memory-swap", "3072m",
        "--oom-score-adj", "1000", "--pids-limit", "64", "--ulimit", "cpu=900:900", "--user", f"{uid}:{uid}", "--tmpfs", "/tmp:size=64m",
        "-v", f"{inputs}:/in:ro", "-v", f"{output}:/out:rw", IMAGE, "--job", "/in/job.json",
        "--strategy", "/in/strategy.json", "--dataset", "/in/dataset.csv", "--costs", "/in/costs.json",
        "--out", "/out/result.json"]]  # fmt: skip
    assert not (Path(cfg["requests"]) / f"{NAME}.json").exists()


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"image": "sha256:" + "b" * 64}, "image_not_approved"),
        ({"inputs": "/etc"}, "path_outside_work_root"),
        ({"name": "busybox"}, "bad_name"),
        ({"format": "techi-research-launch/2"}, "bad_keys"),
        ({"privileged": True}, "bad_keys"),
    ],
)
def test_anything_else_is_refused_and_nothing_starts(host: Any, cfg: dict[str, Any], change: dict[str, Any],
                                                     code: str) -> None:  # fmt: skip
    inputs, output = job(cfg)
    docker = Docker()
    body = host.process(cfg, request(cfg, inputs, output, **change), run=docker)
    assert body["refused"] == code and body["returncode"] == 126 and docker.calls == []


def test_paths_must_be_the_jobs_own_real_directories(
    host: Any, cfg: dict[str, Any], tmp_path: Path
) -> None:
    inputs, output = job(cfg)
    docker = Docker()
    outside = tmp_path.resolve() / "elsewhere"
    outside.mkdir()
    link = Path(cfg["work_root"]) / "techi-research-link"
    link.symlink_to(outside, target_is_directory=True)
    assert (
        host.process(cfg, request(cfg, f"{link}/in", f"{link}/out"), run=docker)["refused"]
        == "path_not_real"
    )
    other_inputs, _ = job(cfg, "techi-research-other")
    assert (
        host.process(cfg, request(cfg, other_inputs, output), run=docker)["refused"]
        == "path_outside_work_root"
    )
    (Path(inputs) / "extra.sh").write_text("x")
    assert (
        host.process(cfg, request(cfg, inputs, output), run=docker)["refused"]
        == "unexpected_inputs"
    )
    (Path(inputs) / "extra.sh").unlink()
    (Path(output) / "result.json").write_text("{}")
    assert (
        host.process(cfg, request(cfg, inputs, output), run=docker)["refused"] == "output_not_empty"
    )
    assert docker.calls == []


def test_a_request_of_another_uid_is_refused(host: Any, cfg: dict[str, Any]) -> None:
    inputs, output = job(cfg)
    other = {**cfg, "uid": os.getuid() + 1}
    assert (
        host.process(other, request(cfg, inputs, output), run=Docker())["refused"]
        == "bad_request_file"
    )


def test_a_run_past_the_wall_limit_is_killed(host: Any, cfg: dict[str, Any]) -> None:
    inputs, output = job(cfg)
    docker = Docker(timeout=True)
    body = host.process(cfg, request(cfg, inputs, output), run=docker)
    assert body["returncode"] == 124 and docker.calls[-1] == ["docker", "kill", NAME]


def test_the_config_never_exceeds_the_hard_caps(host: Any, cfg: dict[str, Any]) -> None:
    for key, value in (("cpus", 4), ("memory_mb", 8192), ("pids", 1000)):
        with pytest.raises(SystemExit, match=f"limits.{key}"):
            host.check_config({**cfg, "limits": {**LIMITS, key: value}})
    with pytest.raises(SystemExit, match="image"):
        host.check_config({**cfg, "image": "busybox:latest"})


def test_the_worker_hands_the_sandbox_to_the_launcher(
    host: Any, cfg: dict[str, Any], tmp_path: Path
) -> None:
    from research_engine import broker

    worker = load(
        ROOT / "deploy" / "research-worker" / "research_worker.py", "techi_research_worker"
    )
    launch_dir = Path(cfg["requests"]).parent
    (launch_dir / "requests").rename(
        launch_dir / "requests_"
    )  # the worker writes <dir>/requests, <dir>/results
    (launch_dir / "requests_").rename(launch_dir / "requests")
    inputs, output = job(cfg)
    run = worker.launcher_runner(launch_dir, 5)
    argv = broker.container_command(IMAGE, Path(inputs), Path(output), name=NAME)
    out: dict[str, Any] = {}
    thread = threading.Thread(target=lambda: out.update(done=run(argv)))
    thread.start()
    req = Path(cfg["requests"]) / f"{NAME}.json"
    for _ in range(50):
        if req.exists():
            break
        time.sleep(0.05)
    assert json.loads(req.read_text()) == {"format": "techi-research-launch/1", "name": NAME, "inputs": inputs,
                                           "output": output, "image": IMAGE}  # fmt: skip
    host.process(cfg, req, run=Docker())
    thread.join(10)
    assert out["done"].returncode == 0
