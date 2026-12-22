"""R5-B7: host health checks classify correctly and alert only on a change."""

from __future__ import annotations

import json
import os
from collections import namedtuple
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from deploy.techi_ops import monitor
from deploy.techi_ops.common import Blocked, Result, append_line, lock_file
from deploy.techi_ops.monitor import Check, Monitor, transitions
from tests.markers import POSIX, posix_only

Usage = namedtuple("Usage", "total used free")
NOW = datetime(2026, 11, 16, 4, 0, tzinfo=UTC)
PS_OK = "\n".join(json.dumps(r) for r in [
    {"Service": "postgres", "State": "running", "Health": "healthy"},
    {"Service": "api", "State": "running", "Health": "healthy"},
    {"Service": "migrate", "State": "exited", "Health": "", "ExitCode": 0},
])  # fmt: skip
READY = json.dumps({"ready": True, "checks": {"schema": {"ok": True, "current": "0004a",
                                                         "head": "0004a"}}})  # fmt: skip


SERVICES = Result(0, "postgres\napi\nmigrate\n", "")


def units(state: str = "inactive", result: str = "success") -> Result:
    names = [*monitor.BACKUP_UNITS, monitor.LAUNCHER_UNIT]
    return Result(
        0, "\n".join(f"Id={n}\nLoadState=loaded\nActiveState={state}\nResult={result}\n" for n in names), ""
    )


class Fake:
    def __init__(self, replies: dict[str, Result]) -> None:
        self.replies = replies
        self.calls: list[str] = []

    def __call__(self, args: Sequence[str]) -> Result:
        text = " ".join(args)
        self.calls.append(text)
        for needle, reply in self.replies.items():
            if needle in text:
                return reply
        if text.startswith("systemctl show"):
            return units("active" if monitor.LAUNCHER_UNIT in text else "inactive")
        return Result(0, "", "")


def make(tmp_path: Path, replies: dict[str, Result], used: float = 0.3,
         available_kb: int = 3_000_000) -> Monitor:  # fmt: skip
    meminfo = tmp_path / "meminfo"
    meminfo.write_text(f"MemTotal: 4000000 kB\nMemAvailable: {available_kb} kB\n")
    pressure = tmp_path / "pressure"
    pressure.write_text("some avg10=0.00 avg60=0.50 avg300=0.10 total=1\n")
    return Monitor(["docker", "compose"], run=Fake(replies),
                   disk_usage=lambda _p: Usage(100 << 30, int(100 * used) << 30, (100 - int(100 * used)) << 30),
                   meminfo=meminfo, pressure=pressure, now=lambda: NOW)  # fmt: skip


def test_all_ok(tmp_path: Path) -> None:
    m = make(
        tmp_path,
        {
            " ps ": Result(0, PS_OK, ""),
            "ready --json": Result(0, READY, ""),
            "config --services": SERVICES,
        },
    )
    assert m.containers().status == "ok"
    assert m.postgres().status == "ok"
    ready = m.readiness()
    assert ready.status == "ok" and ready.data == {"revision": "0004a", "head": "0004a"}
    assert m.disk(["/"]).status == "ok" and m.memory().status == "ok"


def test_unhealthy_api_and_failed_migrate_are_critical(tmp_path: Path) -> None:
    rows = PS_OK.replace(
        '"Service": "api", "State": "running", "Health": "healthy"',
        '"Service": "api", "State": "running", "Health": "unhealthy"',
    )
    rows = rows.replace('"ExitCode": 0', '"ExitCode": 1')
    check = make(tmp_path, {" ps ": Result(0, rows, "")}).containers()
    assert check.status == "crit" and "api unhealthy" in check.detail and "migrate exited 1" in (
        check.detail)  # fmt: skip


def test_schema_mismatch_is_critical_with_the_revision(tmp_path: Path) -> None:
    report = {"ready": False, "checks": {"schema": {"ok": False, "detail": "mismatch",
                                                    "current": "0004", "head": "0004a"}}}  # fmt: skip
    check = make(tmp_path, {"ready --json": Result(1, json.dumps(report), "")}).readiness()
    assert check.status == "crit" and check.data["revision"] == "0004"
    assert make(tmp_path, {"ready --json": Result(1, "Traceback", "")}).readiness().status == "crit"


def test_postgres_down(tmp_path: Path) -> None:
    assert make(tmp_path, {"pg_isready": Result(2, "", "")}).postgres().status == "crit"


@pytest.mark.parametrize(("used", "status"), [(0.5, "ok"), (0.75, "warn"), (0.9, "crit")])
def test_disk_thresholds(tmp_path: Path, used: float, status: str) -> None:
    assert make(tmp_path, {}, used=used).disk(["/"]).status == status


@pytest.mark.parametrize(("kb", "status"), [(3_000_000, "ok"), (1_000_000, "warn"),
                                            (200_000, "crit")])  # fmt: skip
def test_memory_thresholds(tmp_path: Path, kb: int, status: str) -> None:
    assert make(tmp_path, {}, available_kb=kb).memory().status == status


def test_memory_pressure_warns(tmp_path: Path) -> None:
    m = make(tmp_path, {})
    m.pressure.write_text("some avg10=30.0 avg60=25.0 avg300=5.0 total=9\n")
    check = m.memory()
    assert check.status == "warn" and check.data["psi_some_avg60"] == 25.0


def test_app_errors_from_json_logs(tmp_path: Path) -> None:
    lines = "\n".join([json.dumps({"level": "INFO"}), json.dumps({"level": "ERROR"}),
                       "not json"])  # fmt: skip
    assert make(tmp_path, {" logs ": Result(0, lines, "")}).app_errors("15m").status == "warn"
    lines += "\n" + json.dumps({"level": "CRITICAL"})
    assert make(tmp_path, {" logs ": Result(0, lines, "")}).app_errors("15m").status == "crit"


def test_backup_missing_is_critical(tmp_path: Path) -> None:
    empty = tmp_path / "b"
    empty.mkdir()
    assert make(tmp_path, {}).backup(empty, 7).status == "crit"


def _sealed(tmp_path: Path, dump: int, state: int) -> Path:
    from tests.test_backupctl import fake_age, make_ctl, private, stage

    staging, out = private(tmp_path / "staging"), private(tmp_path / "sets")
    stage(staging, "20261116T030000Z")
    recipients = tmp_path / "recipients"
    recipients.write_text("age1" + "q" * 58 + "\n")
    recipients.chmod(0o644)
    manifest = (
        out / make_ctl(now=NOW).seal(staging, out, recipients, fake_age(tmp_path))["manifest"]
    )
    data = json.loads(manifest.read_text())
    for entry in data["entries"]:
        entry["plaintext_bytes"] = state if "state" in entry["payload"] else dump
    manifest.write_text(json.dumps(data))
    return out


def test_a_failed_backup_unit_is_critical_at_once(tmp_path: Path) -> None:
    """2026-12-22: the set was still young enough, so nothing was reported for almost seven hours."""
    out = _sealed(tmp_path, 1, 1)
    assert make(tmp_path, {}).backup(out, 7).status == "ok"
    check = make(tmp_path, {"systemctl": units("failed", "exit-code")}).backup(out, 7)
    assert check.status == "crit" and check.detail.startswith(
        "techi-backup.service failed (exit-code)"
    )
    for silent in (Result(0, "", ""), Result(1, "", "no bus")):
        check = make(tmp_path, {"systemctl": silent}).backup(out, 7)
        assert check.status == "warn" and "not readable" in check.detail


@pytest.mark.parametrize(
    ("dump", "state", "status"), [(129, 294, "ok"), (270, 294, "warn"), (129, 540, "warn")]
)
def test_backup_jobs_near_their_memory_limit_warn(
    tmp_path: Path, dump: int, state: int, status: str
) -> None:
    check = make(tmp_path, {}).backup(_sealed(tmp_path, dump << 20, state << 20), 7)
    assert check.status == status and ("memory limit" in check.detail) is (status == "warn")


@pytest.mark.parametrize("unit", [("failed", "exit-code"), ("activating", "exit-code"), ("inactive", "success")])
def test_a_launcher_unit_that_does_not_run_is_critical(tmp_path: Path, unit: tuple[str, str]) -> None:
    """Restart=always: a crash loop is `activating (auto-restart)`, never `failed`."""
    running = {"docker ps --all": Result(0, "running|Up 4 hours (healthy)", "")}
    m = make(tmp_path, {**running, "systemctl": units(*unit)})
    m.launcher_config = _launcher(tmp_path)
    assert m.worker().status == "crit"
    m = make(tmp_path, {**running, "systemctl": units("active")})
    m.launcher_config = _launcher(tmp_path)
    assert m.worker().status == "ok"


def test_a_unit_that_is_not_installed_or_a_host_without_systemd(tmp_path: Path) -> None:
    out = _sealed(tmp_path, 1, 1)
    absent = Result(0, units().stdout.replace("LoadState=loaded", "LoadState=not-found"), "")
    assert make(tmp_path, {"systemctl": absent}).backup(out, 7).status == "crit"
    m = make(tmp_path, {})
    fake = m.run

    def no_systemctl(args: Sequence[str]) -> Result:
        if args[0] == "systemctl":
            raise FileNotFoundError("systemctl")
        return fake(args)

    m.run = no_systemctl
    assert m.backup(out, 7).status == "warn"


def test_a_staging_that_gets_too_small_warns_before_a_cycle_is_refused(tmp_path: Path) -> None:
    out = _sealed(tmp_path, 124 << 20, 294 << 20)
    m = make(tmp_path, {})
    for total, status in ((1484, "ok"), (600, "warn")):
        m.disk_usage = lambda _p, total=total: Usage(total << 20, 0, total << 20)
        assert m.backup(out, 7).status == status


def test_alerts_only_on_change(tmp_path: Path) -> None:
    state = tmp_path / "state.json"
    first = transitions([Check("disk", "warn", "75 %")], state, NOW)
    assert [e["to"] for e in first] == ["warn"]
    assert transitions([Check("disk", "warn", "76 %")], state, NOW) == []
    back = transitions([Check("disk", "ok", "50 %")], state, NOW)
    assert [(e["from"], e["to"]) for e in back] == [("warn", "ok")]
    assert not POSIX or oct(state.stat().st_mode & 0o777) == "0o600"


def test_a_check_that_stays_critical_is_reminded_without_spam(tmp_path: Path) -> None:
    state, crit = tmp_path / "state.json", [Check("backup", "crit", "stale"), Check("disk", "warn", "75 %")]
    assert len(transitions(crit, state, NOW)) == 2
    sent = {m: transitions(crit, state, NOW + timedelta(minutes=m)) for m in range(5, 24 * 60, 5)}
    at = [m for m, events in sent.items() if events]
    assert all(event["reminder"] is True for events in sent.values() for event in events)
    assert at == [60, 420, 780, 1140]  # after one hour, then every six; never for a warning
    later = NOW + timedelta(days=1)
    assert [e["to"] for e in transitions([Check("backup", "ok", "-"), crit[1]], state, later)] == ["ok"]
    assert transitions([Check("backup", "ok", "-"), crit[1]], state, later + timedelta(days=1)) == []
    assert len(transitions(crit, state, later)) == 1  # a new failure starts again: no early reminder
    assert transitions(crit, state, later + timedelta(minutes=55)) == []


def test_an_alert_that_could_not_be_written_is_raised_again(tmp_path: Path) -> None:
    def full(_event: dict[str, object]) -> None:
        raise OSError(28, "No space left on device")

    state, crit = tmp_path / "state.json", [Check("disk", "crit", "100 %")]
    seen: list[dict[str, object]] = []
    for later in (crit, [Check("disk", "ok", "50 %")]):  # also when the check recovered in between
        state.unlink(missing_ok=True)
        seen.clear()
        for _ in range(2):  # the second failure keeps one event, not two
            with pytest.raises(OSError):
                transitions(crit, state, NOW, full)
        transitions(later, state, NOW, seen.append)
        assert [e["to"] for e in seen] == ["crit", "ok"][: 1 if later is crit else 2]
        assert transitions(later, state, NOW, seen.append) == [] and "_unsent" not in state.read_text()


def test_alerts_that_wait_for_the_outbox_keep_their_order_and_a_bound(tmp_path: Path) -> None:
    state, seen = tmp_path / "state.json", []

    def second_fails(event: dict[str, object]) -> None:
        if event["check"] == "b":
            raise BlockingIOError
        seen.append(event["check"])

    checks = [Check("a", "crit", "-"), Check("b", "crit", "-"), Check("c", "warn", "x" * 5000)]
    for _ in range(3):
        with pytest.raises(OSError):
            transitions(checks, state, NOW, second_fails)
    assert seen == ["a"]  # written once
    transitions(checks, state, NOW, lambda e: seen.append(e["check"]))
    assert seen == ["a", "b", "c"]

    def full(_event: dict[str, object]) -> None:
        raise OSError(28, "No space left on device")

    for n in range(60):
        with pytest.raises(OSError):
            transitions([Check("a", "crit" if n % 2 else "ok", "-"), *checks[1:]], state, NOW, full)
    kept = json.loads(state.read_text())["_unsent"]
    assert len(kept) <= monitor.MAX_UNSENT and kept[-1]["to"] == "crit" and state.stat().st_size < 10_000


@pytest.mark.parametrize("content", ["[]", "{", '{"_reminders": 3, "disk": "crit"}', '{"_reminders": {"disk": {"at": 5}}, "disk": "crit"}'])
def test_a_damaged_state_file_never_stops_the_check(tmp_path: Path, content: str) -> None:
    state = tmp_path / "state.json"
    state.write_text(content)
    transitions([Check("disk", "crit", "95 %")], state, NOW)
    assert transitions([Check("disk", "crit", "95 %")], state, NOW + timedelta(minutes=5)) == []


def test_a_full_disk_is_critical_and_never_repeats_an_alert_that_was_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def full(*_args: object) -> None:
        raise OSError(28, "No space left on device")

    m = make(tmp_path, {" ps ": Result(0, PS_OK, ""), "ready --json": Result(0, READY, ""), "config --services": SERVICES},
             used=0.9)  # fmt: skip
    outbox, state = tmp_path / "outbox.jsonl", tmp_path / "s.json"
    args = ["--json", "--skip", "backup", "--skip", "gateway_data", "--skip", "scheduler", "--skip", "scalping",
            "--skip", "terminals", "--state", str(state), "--notify", f"outbox:{outbox}",
            "--report", str(tmp_path / "health.json")]  # fmt: skip
    with monkeypatch.context() as patch:  # nothing can be written: not exit 1, which systemd counts as a success
        patch.setattr(monitor, "write_exclusive", full)
        patch.setattr(monitor, "append_line", full)
        assert monitor.main(args, m) == 2
    assert "next run tries again" in capsys.readouterr().err and not outbox.exists()
    state.write_text("{}")
    with monkeypatch.context() as patch:  # only new files fail: the state goes into the existing file
        patch.setattr(monitor, "write_exclusive", full)
        for _ in range(3):
            assert monitor.main(args, m) == 2
    assert outbox.read_text().count("\n") == 1


@posix_only
def test_a_short_write_is_an_error_and_the_next_line_is_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path, write = tmp_path / "outbox.jsonl", os.write
    with monkeypatch.context() as patch:
        patch.setattr(os, "write", lambda fd, data: write(fd, data[:5]))
        with pytest.raises(OSError, match="short write"):
            append_line(path, '{"check": "disk"}')
    append_line(path, '{"check": "backup"}')
    assert path.read_text().splitlines()[1] == '{"check": "backup"}'


def test_outbox_and_blocked_email(tmp_path: Path) -> None:
    outbox = tmp_path / "outbox.jsonl"
    monitor.notifier(f"outbox:{outbox}").send({"check": "disk"})
    monitor.notifier(f"outbox:{outbox}").send({"check": "memory"})
    assert [json.loads(x)["check"] for x in outbox.read_text().splitlines()] == ["disk", "memory"]
    assert not POSIX or oct(outbox.stat().st_mode & 0o777) == "0o600"
    with pytest.raises(Blocked, match="OD-27"):
        monitor.notifier("email")


def test_main_exit_code_and_notification(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    m = make(tmp_path, {" ps ": Result(0, PS_OK, ""), "ready --json": Result(0, READY, ""), "config --services": SERVICES},
             used=0.9)  # fmt: skip
    outbox = tmp_path / "outbox.jsonl"
    args = ["--json", "--skip", "backup", "--skip", "gateway_data", "--skip", "scheduler",
            "--skip", "scalping", "--skip", "terminals", "--state", str(tmp_path / "s.json"),
            "--notify", f"outbox:{outbox}", "--notify", "stdout"]  # fmt: skip
    assert monitor.main(args, m) == 2
    out = capsys.readouterr().out
    assert "ALERT" in out and json.loads(outbox.read_text())["check"] == "disk"
    assert monitor.main([*args[:-2]], m) == 2  # same state: no new alert
    assert outbox.read_text().count("\n") == 1
    assert monitor.main(["--notify", "email"], m) == 3


# ---------------------------------------------------------------------- AQ #14
def _ops(**values: object) -> Result:
    return Result(0, json.dumps(values) + "\n", "")


def test_onprem_services_are_checked_when_present(tmp_path: Path) -> None:
    rows = [json.loads(line) for line in PS_OK.splitlines()] + [
        {"Service": "mt5", "State": "running", "Health": "healthy"},
        {"Service": "proxy", "State": "running", "Health": "unhealthy"},
    ]
    m = make(tmp_path, {" ps ": Result(0, "\n".join(json.dumps(r) for r in rows), "")})
    check = m.containers()
    assert check.status == "warn" and "proxy unhealthy" in check.detail
    rows[-1] = {"Service": "proxy", "State": "exited", "Health": ""}
    m = make(tmp_path, {" ps ": Result(0, "\n".join(json.dumps(r) for r in rows), "")})
    assert m.containers().status == "crit"


def test_gateway_data_age(tmp_path: Path) -> None:
    m = make(tmp_path, {})
    assert m.gateway_data({"snapshot_age_s": 12}).status == "ok"
    assert m.gateway_data({"snapshot_age_s": 600}).status == "warn"
    assert m.gateway_data({"snapshot_age_s": 1200}).status == "crit"
    assert m.gateway_data({"snapshot_age_s": None}).status == "warn"
    assert m.gateway_data(None).status == "warn"


def test_scheduler_states(tmp_path: Path) -> None:
    m = make(tmp_path, {})  # NOW is a Monday
    off = {"schedule": {"enabled": False}, "mode": {"mode": "ADAPTIVE_HYBRID"}}
    assert m.scheduler(off).status == "ok"
    dry = {"schedule": {"enabled": True}, "mode": {"mode": "ADAPTIVE_HYBRID", "dry_run": True}}
    assert m.scheduler(dry).status == "ok"
    fresh = {
        "schedule": {"enabled": True},
        "mode": {"mode": "ADAPTIVE_HYBRID", "periodic_context_minutes": 60},
        "last_scheduled_run_age_s": 1800,
    }
    assert m.scheduler(fresh).status == "ok"
    stale = {**fresh, "last_scheduled_run_age_s": 3 * 3600}
    assert m.scheduler(stale).status == "warn"
    fixed = {
        "schedule": json.dumps({"enabled": True, "interval_minutes": 15}),
        "mode": json.dumps({"mode": "FIXED_INTERVAL"}),
        "last_scheduled_run_age_s": None,
    }
    assert m.scheduler(fixed).status == "warn"
    weekend = Monitor(
        ["docker", "compose"], run=Fake({}), now=lambda: datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    )
    assert weekend.scheduler(stale).status == "ok"
    assert m.scheduler(None).status == "warn"


def test_ops_query_is_read_only_and_parsed(tmp_path: Path) -> None:
    fake = Fake(
        {
            "exec -T postgres": _ops(
                snapshot_age_s=5, schedule=None, mode=None, last_scheduled_run_age_s=None
            )
        }
    )
    m = Monitor(["docker", "compose"], run=fake, now=lambda: NOW)
    data = m.ops_data()
    assert data is not None and data["snapshot_age_s"] == 5
    call = fake.calls[-1]
    assert "default_transaction_read_only = on" in call and "SELECT json_build_object" in call
    assert not any(
        word in monitor.OPS_QUERY.upper()
        for word in ("INSERT", "UPDATE ", "DELETE", "DROP", "ALTER")
    )
    failing = Monitor(
        ["docker", "compose"], run=Fake({"exec -T postgres": Result(2, "", "err")}), now=lambda: NOW
    )
    assert failing.ops_data() is None


def test_compose_command_uses_the_running_overlays() -> None:
    cmd = monitor.compose_command(
        "/opt/techi",
        ["/opt/techi/techi.env", "/etc/techi/external-npm.env"],
        ["compose.onprem.yaml", "compose.onprem.mt5.yaml"],
    )
    assert cmd.count("--env-file") == 2 and "/opt/techi/compose.onprem.mt5.yaml" in cmd
    assert "/opt/techi/compose.linode.yaml" not in cmd
    with pytest.raises(ValueError):
        monitor.compose_command("/opt/techi", [], ["../evil.yaml"])


def test_report_file_is_sanitized_and_atomic(tmp_path: Path) -> None:
    report = tmp_path / "health.json"
    checks = [
        Check("gateway_data", "ok", "newest market snapshot 1 s old", {"snapshot_age_s": 1}),
        Check("disk", "warn", "x" * 300, {"used_percent": {"/": 72.0}}),
    ]
    monitor.write_report(report, "warn", checks, NOW)
    body = json.loads(report.read_text())
    assert (
        body["version"] == 1
        and body["status"] == "warn"
        and body["generated_at"] == "2026-11-16T04:00:00Z"
    )
    assert body["checks"][0] == {
        "name": "gateway_data",
        "status": "ok",
        "detail": "newest market snapshot 1 s old",
    }
    assert len(body["checks"][1]["detail"]) == 200 and "used_percent" not in report.read_text()
    assert (
        oct(report.stat().st_mode & 0o777) == "0o644"
        and not (tmp_path / "health.json.tmp").exists()
    )


# ---------------------------------------------------------------------- P0-02 sandbox image
SANDBOX_ID = "sha256:" + "9" * 64


def _launcher(tmp_path: Path, image: object = SANDBOX_ID) -> Path:
    path = tmp_path / "research-launcher.json"
    path.write_text(json.dumps({"image": image}))
    return path


def test_sandbox_image_present_is_ok(tmp_path: Path) -> None:
    m = make(tmp_path, {"image inspect": Result(0, SANDBOX_ID, "")})
    m.launcher_config = _launcher(tmp_path)
    check = m.sandbox_image()
    assert check.status == "ok" and SANDBOX_ID[:19] in check.detail
    assert m.run.calls == [f"docker image inspect {SANDBOX_ID} --format {{{{.Id}}}}"]  # type: ignore[attr-defined]


def test_sandbox_image_missing_is_critical(tmp_path: Path) -> None:
    m = make(tmp_path, {"image inspect": Result(1, "", "No such image")})
    m.launcher_config = _launcher(tmp_path)
    check = m.sandbox_image()
    assert check.status == "crit" and "missing locally" in check.detail


@pytest.mark.parametrize("image", ["latest", None, 5])
def test_sandbox_image_needs_a_pinned_id_in_the_config(tmp_path: Path, image: object) -> None:
    m = make(tmp_path, {})
    m.launcher_config = _launcher(tmp_path, image)
    assert m.sandbox_image().status == "crit"
    assert m.run.calls == []  # type: ignore[attr-defined]


def test_sandbox_image_without_a_launcher_config_is_not_an_alert(tmp_path: Path) -> None:
    m = make(tmp_path, {})
    m.launcher_config = tmp_path / "absent.json"
    assert m.sandbox_image().status == "ok"
    m.launcher_config.write_text("not json")
    assert m.sandbox_image().status == "crit"


# ---------------------------------------------------------------------- P0-08 off-VM copy
@pytest.fixture
def offsite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """A disposable share stand-in: ``mount`` counts as an nfs4 mount, ``target/<stamp>/`` holds one
    sealed synthetic set (fake age), the identity marker is in place."""
    from deploy.techi_ops import backup
    from tests.test_backupctl import OFFSITE_ID, RECIPIENT, STAMP, fake_age, stage, via_python

    root = tmp_path.resolve()
    mount, staging = root / "qnapbackup", root / "staging"
    target = mount / "techi"
    for path in (mount, target, staging, target / STAMP, root / "run"):
        path.mkdir(mode=0o700)
    marker = target / backup.OFFSITE_MARKER
    marker.write_text(OFFSITE_ID + "\n")
    marker.chmod(0o600)
    recipients = root / "recipients"
    recipients.write_text(RECIPIENT + "\n")
    stage(staging)
    backup.Ctl(run=via_python, now=NOW).seal(staging, target / STAMP, recipients, fake_age(root))
    table = root / "mounts"
    table.write_text(f"qnap.invalid:/techi {mount} nfs4 rw,soft 0 0\n")
    state = {"mounted": True}
    original = Path.is_mount
    monkeypatch.setattr(
        Path, "is_mount", lambda p: (state["mounted"] and p == mount) or original(p)
    )
    return {"mount": mount, "target": target, "state": state, "table": table, "id": OFFSITE_ID,
            "defer": root / "run" / "offsite-deferred.json", "stamp": STAMP}  # fmt: skip


def _offsite_monitor(tmp_path: Path, offsite: dict, hours_later: float = 0) -> Monitor:
    m = make(tmp_path, {})
    m.now = lambda: NOW + timedelta(hours=hours_later)
    m.mounts, m.defer_file = offsite["table"], offsite["defer"]
    return m


def _check(m: Monitor, offsite: dict) -> Check:
    return m.backup_offsite(offsite["target"], offsite["mount"], offsite["id"], "nfs4", 7)


@posix_only
def test_backup_offsite_fresh_stale_broken_and_unavailable(tmp_path: Path, offsite: dict) -> None:
    ok = _check(_offsite_monitor(tmp_path, offsite), offsite)
    assert ok.status == "ok" and ok.data["newest"] == offsite["stamp"] and ok.data["age_hours"] == 1
    assert _check(_offsite_monitor(tmp_path, offsite, 10), offsite).status == "warn"  # stale
    offsite["state"]["mounted"] = False
    missing = _check(_offsite_monitor(tmp_path, offsite), offsite)
    assert missing.status == "crit" and "mount is unavailable" in missing.detail
    offsite["state"]["mounted"] = True
    wrong = _offsite_monitor(tmp_path, offsite).backup_offsite(
        offsite["target"], offsite["mount"], "another-share-0002", None, 7
    )
    assert wrong.status == "crit" and "different share" in wrong.detail
    next((offsite["target"] / offsite["stamp"]).glob("*.dump.age")).open("ab").write(b"x")
    broken = _check(_offsite_monitor(tmp_path, offsite), offsite)
    assert broken.status == "crit" and "fails verification" in broken.detail


@posix_only
def test_backup_offsite_deferral_lowers_crit_to_warn_and_is_named(
    tmp_path: Path, offsite: dict
) -> None:
    from deploy.techi_ops import backup

    backup.defer_offsite(offsite["defer"], 4, "QNAP firmware update", NOW)
    offsite["state"]["mounted"] = False
    deferred = _check(_offsite_monitor(tmp_path, offsite, 1), offsite)
    assert deferred.status == "warn" and "deferred by the operator" in deferred.detail
    expired = _check(_offsite_monitor(tmp_path, offsite, 5), offsite)
    assert expired.status == "crit"


@posix_only
def test_backup_offsite_runs_only_when_configured(
    tmp_path: Path, offsite: dict, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    m = _offsite_monitor(tmp_path, offsite)
    skip = [arg for name in ("containers", "postgres", "readiness", "backup", "disk", "memory",
                             "app_errors", "sandbox_image", "gateway_data", "scheduler", "worker", "scalping", "terminals")
            for arg in ("--skip", name)]  # fmt: skip
    for name in ("DIR", "MOUNT", "ID", "FSTYPE"):
        monkeypatch.delenv(f"TECHI_OFFSITE_{name}", raising=False)
    assert monitor.main(["--json", *skip], m) == 0
    assert json.loads(capsys.readouterr().out)["checks"] == []
    monkeypatch.setenv("TECHI_OFFSITE_DIR", str(offsite["target"]))
    monkeypatch.setenv("TECHI_OFFSITE_MOUNT", str(offsite["mount"]))
    monkeypatch.setenv("TECHI_OFFSITE_ID", offsite["id"])
    assert monitor.main(["--json", *skip], m) == 0
    (check,) = json.loads(capsys.readouterr().out)["checks"]
    assert check["name"] == "backup_offsite" and check["status"] == "ok"
    offsite["state"]["mounted"] = False
    assert monitor.main(["--json", *skip], m) == 2


@posix_only
def test_backup_offsite_quarantine_warns_and_the_limit_follows_the_mode(
    tmp_path: Path, offsite: dict, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    """QA L1: a quarantined set is shown until inspected; QA M1: one set a day in full/local mode."""
    m = _offsite_monitor(tmp_path, offsite, 10)  # 11 h after the set
    skip = [arg for name in ("containers", "postgres", "readiness", "backup", "disk", "memory",
                             "app_errors", "sandbox_image", "gateway_data", "scheduler", "worker", "scalping", "terminals")
            for arg in ("--skip", name)]  # fmt: skip
    for name in ("MOUNT", "ID", "FSTYPE", "MAX_AGE_HOURS"):
        monkeypatch.delenv(f"TECHI_OFFSITE_{name}", raising=False)
    monkeypatch.delenv("TECHI_BACKUP_MODE", raising=False)
    monkeypatch.setenv("TECHI_OFFSITE_DIR", str(offsite["target"]))
    monkeypatch.setenv("TECHI_OFFSITE_MOUNT", str(offsite["mount"]))
    monkeypatch.setenv("TECHI_OFFSITE_ID", offsite["id"])
    assert monitor.main(["--json", *skip], m) == 1  # legacy: 7 h, so stale
    capsys.readouterr()
    monkeypatch.setenv("TECHI_OFFSITE_MAX_AGE_HOURS", "26")
    assert monitor.main(["--json", *skip], m) == 0
    capsys.readouterr()
    monkeypatch.setenv("TECHI_OFFSITE_MAX_AGE_HOURS", "never")
    assert monitor.main(["--json", *skip], m) == 2  # a malformed limit is crit, not a crash
    capsys.readouterr()
    monkeypatch.setenv("TECHI_OFFSITE_MAX_AGE_HOURS", "26")
    (offsite["target"] / f".quarantine-{offsite['stamp']}-0a1b2c3d").mkdir(mode=0o700)
    assert monitor.main(["--json", *skip], m) == 1
    (check,) = json.loads(capsys.readouterr().out)["checks"]
    assert "1 quarantined set(s)" in check["detail"] and check["quarantined"] == 1


# ---------------------------------------------------------------------- AQ #14 worker and scalping
@pytest.mark.parametrize(("reply", "status", "detail"), [
    (Result(0, "running|Up 4 hours (healthy)", ""), "ok", "running and healthy"),
    (Result(0, "running|Up 4 hours (unhealthy)", ""), "warn", "unhealthy"),
    (Result(0, "running|Up 5 seconds (health: starting)", ""), "warn", "starting"),
    (Result(0, "exited|Exited (1) 2 minutes ago", ""), "warn", "not running"),
    (Result(0, "", ""), "warn", "missing"),
    (Result(1, "", "err"), "warn", "docker ps failed"),
])  # fmt: skip
def test_the_research_worker_of_the_other_project_is_checked(
    tmp_path: Path, reply: Result, status: str, detail: str
) -> None:
    m = make(tmp_path, {"docker ps --all": reply})
    m.launcher_config = _launcher(tmp_path)
    check = m.worker()
    assert check.status == status and detail in check.detail
    m.launcher_config = tmp_path / "absent.json"
    assert m.worker().status == "ok"


@pytest.mark.parametrize(("data", "status", "detail"), [
    ({"status": None, "overdue": 0, "open": 0}, "ok", "not activated"),
    ({"status": "running", "overdue": 0, "open": 3}, "ok", "stored status: running"),
    ({"status": "stopped", "overdue": 0, "open": 0}, "ok", "stored status: stopped"),
    ({"status": "halted", "overdue": 0, "open": 0}, "warn", "halted"),
    ({"status": "running", "overdue": 2, "open": 2}, "warn", "2 virtual position(s)"),
    ({"status": "halted", "overdue": 1, "open": 1}, "warn", "past their time limit"),
    ({"status": "running", "overdue": "many", "open": 1}, "warn", "no usable counts"),
    ({"status": "running", "overdue": [1], "open": 1}, "warn", "no usable counts"),
])  # fmt: skip
def test_the_scalping_engine_is_watched_without_a_price(
    tmp_path: Path, data: dict, status: str, detail: str
) -> None:
    m = make(tmp_path, {"exec -T postgres": _ops(**data)})
    check = m.scalping()
    assert check.status == status and detail in check.detail
    assert "default_transaction_read_only = on" in m.run.calls[-1]  # type: ignore[attr-defined]
    assert make(tmp_path, {"exec -T postgres": Result(2, "", "err")}).scalping().status == "warn"
    assert not any(
        w in monitor.SCALPING_QUERY.upper()
        for w in ("INSERT", "UPDATE ", "DELETE", "DROP", "BALANCE", "PRICE", "NET")
    )


# ---------------------------------------------------------------------- both MT5 terminals (MT-1)
def _stack(*extra: dict[str, str]) -> Result:
    return Result(0, "\n".join([PS_OK, *(json.dumps(r) for r in extra)]), "")


MT5 = {"Service": "mt5", "State": "running", "Health": "healthy"}


@pytest.mark.parametrize(("second", "status", "detail"), [
    ({"Service": "mt5-ea", "State": "running", "Health": "healthy"}, "ok", "mt5-ea"),
    ({"Service": "mt5-ea", "State": "running", "Health": "unhealthy"}, "warn", "mt5-ea unhealthy"),
    ({"Service": "mt5-ea", "State": "exited", "Health": ""}, "crit", "mt5-ea not running"),
    (None, "crit", "mt5-ea container missing"),
])  # fmt: skip
def test_the_second_terminal_is_watched_like_the_first(
    tmp_path: Path, second: dict | None, status: str, detail: str
) -> None:
    rows = [MT5, *([second] if second else [])]
    m = make(
        tmp_path,
        {" ps ": _stack(*rows), "config --services": Result(0, "postgres\napi\nmt5\nmt5-ea\n", "")},
    )
    check = m.containers()
    assert check.status == status and detail in check.detail


def test_a_host_without_the_second_terminal_is_not_an_alert(tmp_path: Path) -> None:
    m = make(
        tmp_path, {" ps ": _stack(MT5), "config --services": Result(0, "postgres\napi\nmt5\n", "")}
    )
    assert m.containers().status == "ok"


def _link(state: str, age: float, seen: float = 60) -> dict:
    return {"mt5:ea-scalping": {"state": state, "age_s": age, "seen_s": seen}}


@pytest.mark.parametrize(("found", "status", "detail"), [
    (_link("connected", 90000), "ok", "ea-scalping connected"),
    (_link("disconnected", 60), "ok", "ea-scalping disconnected"),
    (_link("disconnected", 660), "warn", "ea-scalping disconnected for 11 min"),
    (_link("stale", 660), "warn", "ea-scalping stale"),
    (_link("connected", 90000, 2400), "warn", "ea-scalping: no report for 40 min"),
    ({"mt5:ea-scalping": {"state": "connected"}}, "warn", "no usable states"),
    (None, "ok", "no further MT5 terminal"),
])  # fmt: skip
def test_a_lost_terminal_link_is_named(
    tmp_path: Path, found: dict | None, status: str, detail: str
) -> None:
    check = make(tmp_path, {"exec -T postgres": _ops(terminals=found)}).terminals()
    assert check.status == status and detail in check.detail
    assert make(tmp_path, {"exec -T postgres": Result(2, "", "err")}).terminals().status == "warn"


def test_an_unreadable_stack_is_a_warning_not_silence(tmp_path: Path) -> None:
    m = make(tmp_path, {" ps ": _stack(MT5), "config --services": Result(1, "", "bad env file")})
    assert m.containers().status == "warn" and "not readable" in m.containers().detail


def test_another_feed_never_hides_a_silent_gateway() -> None:
    assert "FROM market_snapshots WHERE source = 'mt5-gateway'" in monitor.OPS_QUERY
    for query in (monitor.TERMINALS_QUERY, monitor.SCALPING_QUERY):
        assert not any(
            word in query.upper() for word in ("INSERT", "UPDATE ", "DELETE", "DROP", "ALTER")
        )


@posix_only
def test_a_suspended_writer_never_hangs_the_check(tmp_path: Path) -> None:
    import fcntl

    with open(tmp_path / "outbox.jsonl", "a") as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        with open(tmp_path / "outbox.jsonl", "a") as mine, pytest.raises(OSError):
            lock_file(mine.fileno(), 0.1)


def test_a_failed_write_is_never_exit_1_even_when_every_check_is_ok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_args: object) -> None:
        raise OSError(28, "No space left on device")

    m = make(tmp_path, {" ps ": Result(0, PS_OK, ""), "ready --json": Result(0, READY, ""), "config --services": SERVICES})
    args = ["--skip", "backup", "--skip", "gateway_data", "--skip", "scheduler", "--skip", "scalping", "--skip", "terminals"]
    assert monitor.main(args, m) == 0
    monkeypatch.setattr(monitor, "write_exclusive", full)
    assert monitor.main([*args, "--state", str(tmp_path / "s.json")], m) == 2
    assert monitor.main([*args, "--report", str(tmp_path / "r.json")], m) == 2


def test_a_shorter_state_written_in_place_stays_readable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(*_args: object) -> None:
        raise OSError(28, "No space left on device")

    state = tmp_path / "s.json"
    transitions([Check("disk", "crit", "-"), Check("backup", "crit", "-")], state, NOW)
    monkeypatch.setattr(monitor, "write_exclusive", full)
    transitions([Check("disk", "ok", "-")], state, NOW)
    assert json.loads(state.read_text())["disk"] == "ok"
