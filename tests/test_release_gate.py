"""AQ #9 (OD-05): a deployment by an agent runs once, only as approved by another account."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path

import pytest

from deploy.techi_ops import release_gate as gate
from deploy.techi_ops.common import OpsError, Refused
from tests.markers import posix_only

pytestmark = posix_only
IMAGE = "sha256:" + "a" * 64
ROOT = Path(__file__).resolve().parents[1]


class Host:
    def __init__(self, tmp: Path, patch: pytest.MonkeyPatch) -> None:
        self.tmp, self.patch, self.calls, self.lines = tmp, patch, [], []
        self.code, self.clock = 0, 1_800_000_000.0
        patch.setattr(gate, "STORE", tmp / "store")
        patch.setattr(gate, "CONFIG", tmp / "gate.json")
        patch.setattr(gate, "FREE_BYTES", 0)
        patch.setattr(gate, "_now", lambda: self.clock)
        self.config({"requester": "techi-release", "approvers": ["operator"]})
        self.archive = tmp / "api.tar.gz"
        self.archive.write_bytes(b"image")
        self.login("techi-release")

    def config(self, value: object) -> None:
        (self.tmp / "gate.json").write_text(json.dumps(value))
        (self.tmp / "gate.json").chmod(0o644)

    def login(self, name: str) -> None:
        self.patch.setenv("SUDO_USER", name)
        self.patch.setenv("SUDO_UID", str(os.getuid()))

    def run(self, command, log: Path) -> int:
        self.calls.append(list(command))
        with open(log, "ab") as out:
            out.write(b"DRY RUN step \x1b[2Jx\n")
        return self.code

    def request(self, **change: object) -> str:
        self.login("techi-release")
        args = {"kind": "api", "label": "v1", "commit": "c" * 40, "api_image": IMAGE, "archive": str(self.archive),
                "migrate": False, "bundle": None, "manifest": None, **change}  # fmt: skip
        gate.make(argparse.Namespace(**args), self.lines.append, self.run)
        return str(self.lines[-1]).split()[1]

    def approve(self, identity: str, typed: str | None = None, by: str = "operator") -> None:
        self.login(by)
        gate.approve(
            identity, self.lines.append, lambda q: typed if typed is not None else identity
        )

    def start(self, identity: str) -> int:
        self.login("techi-release")
        return gate.run_approved(identity, self.lines.append, self.run)


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Host:
    return Host(tmp_path, monkeypatch)


def test_the_approved_request_runs_once_with_fixed_arguments(host: Host) -> None:
    identity = host.request()
    assert [c[-1] for c in host.calls] == [IMAGE]  # the plan only: no --execute, nothing loaded
    host.approve(identity)
    host.calls.clear()
    assert host.start(identity) == 0
    load, deploy = host.calls
    assert load[:3] == [gate.DOCKER, "load", "--input"]
    assert deploy == [
        gate.TECHI_DEPLOY,
        "apply",
        "--label",
        "v1",
        "--api-image",
        IMAGE,
        "--execute",
    ]
    with pytest.raises(Refused, match="done"):
        host.start(identity)
    assert not (gate.STORE / identity / "files").exists()
    events = [
        json.loads(line)["event"] for line in (gate.STORE / "log.jsonl").read_text().splitlines()
    ]
    assert events == ["requested", "approved", "started", "finished"]


def test_nothing_runs_without_the_operator(host: Host) -> None:
    identity = host.request()
    with pytest.raises(Refused, match="waiting"):
        host.start(identity)
    for by in ("techi-release", "techi-audit"):
        with pytest.raises(Refused, match="cannot approve"):
            host.approve(identity, by=by)
    with pytest.raises(Refused, match="not approved"):
        host.approve(identity, typed="yes")
    with pytest.raises(Refused, match="waiting"):
        host.start(identity)
    host.login("techi-audit")
    with pytest.raises(Refused, match="release account"):
        gate.run_approved(identity, host.lines.append, host.run)


def test_a_change_after_the_approval_is_refused_before_any_step(host: Host) -> None:
    identity = host.request()
    host.approve(identity)
    host.calls.clear()
    (gate.STORE / identity / "files" / "api.tar.gz").write_bytes(b"other")
    with pytest.raises(Refused, match="changed after the request"):
        host.start(identity)
    path = gate.STORE / identity / "request.json"
    path.write_text(path.read_text().replace('"migrate": false', '"migrate": true'))
    with pytest.raises(Refused, match="was changed"):
        host.start(identity)
    assert host.calls == []


def test_an_approval_of_another_request_does_not_count(host: Host) -> None:
    first, second = host.request(), host.request(label="v2")
    host.approve(first)
    (gate.STORE / second / "approval.json").write_text(
        (gate.STORE / first / "approval.json").read_text()
    )
    with pytest.raises(Refused, match="does not belong"):
        host.start(second)


def test_request_and_approval_expire(host: Host) -> None:
    identity = host.request()
    host.approve(identity)
    host.clock += gate.APPROVAL_MINUTES * 60
    with pytest.raises(Refused, match="expired"):
        host.start(identity)
    late = host.request()
    host.clock += gate.REQUEST_HOURS * 3600
    with pytest.raises(Refused, match="expired"):
        host.approve(late)


def test_a_failed_step_uses_the_approval_up_and_stops(host: Host) -> None:
    identity = host.request()
    host.approve(identity)
    host.calls.clear()
    host.code = 2
    assert host.start(identity) == 1
    assert len(host.calls) == 1  # the image was not loaded: no deployment
    with pytest.raises(Refused, match="failed"):
        host.start(identity)


def test_an_interrupted_deployment_stops_the_next_one(host: Host) -> None:
    first, second = host.request(), host.request(label="v2")
    host.approve(first)
    host.approve(second)
    (gate.STORE / first / "used.json").write_text("{}")  # killed in the middle: no result
    host.calls.clear()
    with pytest.raises(Refused, match="is started"):
        host.start(second)
    with pytest.raises(Refused, match="started"):
        host.start(first)
    assert host.calls == []


def test_a_step_that_cannot_start_is_a_failure(host: Host) -> None:
    identity = host.request()
    host.approve(identity)
    real = host.run

    def second_is_missing(command, log: Path) -> int:
        if command[0] == gate.TECHI_DEPLOY:
            raise FileNotFoundError
        return real(command, log)

    host.patch.setattr(host, "run", second_is_missing)
    with pytest.raises(FileNotFoundError):
        host.start(identity)
    assert json.loads((gate.STORE / identity / "result.json").read_text())["exit"] == 1


def test_a_damaged_record_is_shown_and_stops_every_run(host: Host) -> None:
    good, bad = host.request(), host.request(label="v2")
    host.approve(good)
    (gate.STORE / bad / "request.json").write_text("")
    host.lines.clear()
    assert gate.show(host.lines.append) == 0
    assert any(line.startswith(f"{bad}  damaged") for line in host.lines)
    with pytest.raises(Refused, match="damaged"):
        host.start(good)


def test_the_commit_of_a_dashboard_is_the_one_of_its_manifest(host: Host) -> None:
    bundle, manifest = host.tmp / "d.tar", host.tmp / "d.manifest.json"
    bundle.write_bytes(b"tar")
    manifest.write_text(json.dumps({"commit": "d" * 40}))
    page = {"kind": "dashboard", "bundle": str(bundle), "manifest": str(manifest)}
    with pytest.raises(Refused, match="not the commit of the manifest"):
        host.request(**page)
    with pytest.raises(Refused, match="different names"):
        host.request(**{**page, "manifest": str(bundle)})
    with pytest.raises(Refused):
        host.request(**{**page, "bundle": ""})
    host.approve(host.request(**page, commit="d" * 40))
    shown = "\n".join(host.lines)  # the manifest comes from the requester: its commit is no proof
    assert f"{'d' * 40} (as stated by the requester, NOT checked)" in shown
    assert "Nothing above proves where the files come from" in shown


def test_the_work_leaves_the_session_of_the_caller(host: Host) -> None:
    cgroup = host.tmp / "cgroup"
    host.patch.setattr(gate, "CGROUP", cgroup)
    for text, own in (("0::/user.slice/user-1001.slice/session-3.scope\n", False), ("0::/system.slice/techi-release-7-1.service\n", True),
                      ("0::/user.slice/user-1001.slice/user@1001.service/app.slice/system.slice/techi-release-1.service\n", False)):  # fmt: skip
        cgroup.write_text(text)
        assert gate.in_own_unit() is own
    command = gate.own_unit(["run", "0" * 16])
    assert command[0] == gate.SYSTEMD_RUN and "--setenv=SUDO_USER=techi-release" in command
    assert command[command.index("--") + 2 :] == ["run", "0" * 16]


def test_it_moves_to_a_unit_only_once(host: Host, capsys: pytest.CaptureFixture[str]) -> None:
    cgroup, moves = host.tmp / "cgroup", []
    cgroup.write_text("1:name=systemd:/system.slice/techi-release-1.service\n")  # cgroup v1
    host.patch.setattr(gate, "CGROUP", cgroup)
    host.patch.setattr(
        gate.os, "execve", lambda *a: moves.append(a) or (_ for _ in ()).throw(OSError())
    )
    host.patch.setattr(gate.os, "geteuid", lambda: 0)
    host.patch.delenv(gate.MOVED, raising=False)
    assert gate.main(["status"]) != 0 and len(moves) == 1
    assert f"--setenv={gate.MOVED}=1" in moves[0][1]
    host.patch.setenv(gate.MOVED, "1")
    assert gate.main(["status"]) != 0 and len(moves) == 1
    assert "cgroup v2" in capsys.readouterr().err


def test_a_plan_that_hangs_is_stopped(tmp_path: Path) -> None:
    assert gate.execute(["sleep", "30"], tmp_path / "log", seconds=0.2) == 124


def test_a_plan_that_techi_deploy_refuses_leaves_nothing(host: Host) -> None:
    host.code = 2
    with pytest.raises(Refused, match="refuses this plan"):
        host.request()
    assert [p.name for p in gate.STORE.iterdir()] == ["lock"]


def test_only_files_of_the_caller_are_read(host: Host) -> None:
    link = host.tmp / "link.tar"
    link.symlink_to(host.archive)
    os.mkfifo(host.tmp / "pipe.tar")
    for source in (link, host.tmp / "pipe.tar", host.tmp, host.tmp / "absent.tar"):
        with pytest.raises(Refused, match="not a readable file"):
            host.request(archive=str(source))
    host.patch.setattr(host, "login", lambda name: None)
    host.patch.setenv("SUDO_UID", str(os.getuid() + 1))
    with pytest.raises(Refused, match="not a readable file"):
        host.request()


@pytest.mark.parametrize("change", [{"label": "--execute"}, {"label": "a b"}, {"api_image": "latest"}, {"commit": "HEAD"},
                                    {"commit": "c" * 40 + "\n"}, {"label": "v1\n"}])  # fmt: skip
def test_arguments_are_closed(host: Host, change: dict[str, str]) -> None:
    with pytest.raises(Refused):
        host.request(**change)
    assert host.calls == []


def test_open_requests_and_sizes_are_limited(host: Host) -> None:
    host.patch.setitem(gate.MAX_BYTES, "archive", 2)
    with pytest.raises(Refused, match="larger"):
        host.request()
    host.patch.setitem(gate.MAX_BYTES, "archive", 100)
    for n in range(gate.MAX_OPEN):
        host.request(label=f"v{n}")
    with pytest.raises(Refused, match="requests are open"):
        host.request(label="more")


def test_the_operator_sees_the_whole_request_without_control_codes(host: Host) -> None:
    identity = host.request(migrate=True)
    host.lines.clear()
    host.approve(identity)
    text = "\n".join(host.lines)
    digest = hashlib.sha256(b"image").hexdigest()
    assert digest in text and IMAGE in text and "schema changes" in text and "c" * 40 in text
    assert "\x1b" not in text


@pytest.mark.parametrize("value", [{}, [], {"requester": "a", "approvers": []}, {"requester": "a", "approvers": ["a"]},
                                   {"requester": "a", "approvers": "bc"}])  # fmt: skip
def test_a_bad_configuration_refuses_everything(host: Host, value: object) -> None:
    host.config(value)
    with pytest.raises(OpsError):
        host.request()


def test_a_configuration_others_can_write_is_refused(host: Host) -> None:
    (host.tmp / "gate.json").chmod(0o666)
    with pytest.raises(Refused, match="root"):
        host.request()


def test_the_command_of_the_agents_cannot_approve() -> None:
    text = (ROOT / "deploy/bin/techi-release").read_text()
    assert "approve" not in text
    with pytest.raises(SystemExit):
        gate.main(["approve", "0" * 16])
    with pytest.raises(SystemExit):
        gate.main(["request", "api", "--set", "MAQ_API_PASSKEYS=0"])
