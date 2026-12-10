"""Legacy / local backup cycle: the dashboard status record (Backup & Recovery panel).

The panel showed UNKNOWN in production because only the full mode wrote /var/lib/techi-backup-status/status.json.
The legacy cycle and the prune timer now write the same record: opt-in (only when the directory exists), best
effort (never raises, never fails the cycle) and in the API's own schema (maq_api.routes.backup_status).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from deploy.techi_ops import backup, full_backup
from tests import test_backupctl
from tests.markers import posix_only
from tests.test_backupctl import seal

pytestmark = posix_only
env = test_backupctl.env  # the sealed-set fixture of the backup tests


def _env(status_dir: Path) -> dict[str, str]:
    return {"TECHI_BACKUP_STATUS_DIR": str(status_dir)}


def _record(status_dir: Path) -> dict[str, Any]:
    return json.loads((status_dir / "status.json").read_text())


def test_nothing_is_written_without_the_status_directory(tmp_path: Path) -> None:
    missing = tmp_path / "absent"
    assert full_backup.record_legacy("start", _env(missing)) == "not-configured"
    assert not missing.exists()


def test_a_successful_cycle_is_recorded_in_the_api_schema(
    env: dict, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(full_backup, "next_schedule", lambda: None)
    status_dir = tmp_path / "status"
    status_dir.mkdir()
    result = seal(env)
    assert full_backup.record_legacy("start", _env(status_dir), out=env["out"]) == "written"
    assert _record(status_dir)["backup"]["status"] == "RUNNING"
    manifest = env["out"] / result["manifest"]
    assert (
        full_backup.record_legacy("success", _env(status_dir), out=env["out"], manifest=manifest)
        == "written"
    )
    record = _record(status_dir)
    assert record["backup"]["status"] == "SUCCESS" and record["backup"]["integrity"] == "VERIFIED"
    assert record["backup"]["encrypted"] is True and record["backup"]["size_bytes"] > 0
    assert (
        record["backup_type"] is None
        and record["location"] == "LOCAL"
        and len(record["history"]) == 1
    )
    assert record["capacity_bytes"] > 0
    assert str(env["out"]) not in json.dumps(record)  # metadata only, no paths

    from maq_api.routes.backup_status import read_status

    view = read_status(status_dir / "status.json", datetime.now(UTC))
    assert (
        view.backup.status == "SUCCESS" and view.backup.size_bytes == record["backup"]["size_bytes"]
    )


@pytest.mark.parametrize(
    ("step", "reason", "integrity"),
    [("database-dump", "database-dump", None), ("seal", "verification", "FAILED"),
     ("offsite-upload", "publication", None), ("something-new", "backup-failed", None)],
)  # fmt: skip
def test_a_failed_step_is_recorded_with_the_fixed_reason_vocabulary(
    tmp_path: Path, step: str, reason: str, integrity: str | None
) -> None:
    status_dir = tmp_path / "status"
    status_dir.mkdir()
    full_backup.record_legacy("start", _env(status_dir))
    assert full_backup.record_legacy("failed", _env(status_dir), step=step) == "written"
    entry = _record(status_dir)["backup"]
    assert (entry["status"], entry["reason"], entry["integrity"]) == ("FAILED", reason, integrity)

    from maq_api.routes.backup_status import read_status

    assert read_status(status_dir / "status.json", datetime.now(UTC)).backup.status == "FAILED"


def test_cleanup_results_are_recorded(tmp_path: Path) -> None:
    status_dir = tmp_path / "status"
    status_dir.mkdir()
    full_backup.record_legacy("cleanup", _env(status_dir), removed=0, reclaimed=0, retained=14)
    record = _record(status_dir)
    assert record["cleanup"]["status"] == "NOTHING_TO_DELETE" and record["retained_sets"] == 14
    full_backup.record_legacy("cleanup", _env(status_dir), removed=2, reclaimed=4096, retained=14)
    assert _record(status_dir)["cleanup"] | {"attempted_at": None, "succeeded_at": None} == {
        "status": "SUCCESS", "attempted_at": None, "succeeded_at": None, "reason": None,
        "removed_sets": 2, "reclaimed_bytes": 4096,
    }  # fmt: skip
    full_backup.record_legacy("cleanup-failed", _env(status_dir))
    assert _record(status_dir)["cleanup"]["status"] == "FAILED"


def test_a_record_error_is_reported_never_raised(tmp_path: Path, capsys) -> None:
    status_dir = tmp_path / "status"
    status_dir.mkdir()
    assert (
        full_backup.record_legacy("success", _env(status_dir), manifest=tmp_path / "nope.json")
        == "error"
    )
    assert "status record not written" in capsys.readouterr().err


def test_the_record_command_always_exits_zero(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("TECHI_BACKUP_STATUS_DIR", str(tmp_path / "absent"))
    assert backup.main(["record", "start"]) == 0
    assert json.loads(capsys.readouterr().out) == {"record": "not-configured"}
    status_dir = tmp_path / "status"
    status_dir.mkdir()
    monkeypatch.setenv("TECHI_BACKUP_STATUS_DIR", str(status_dir))
    assert backup.main(["record", "success", "--manifest", str(tmp_path / "missing.json")]) == 0


def test_the_legacy_cycle_and_the_prune_timer_write_the_record() -> None:
    root = Path(__file__).resolve().parents[1]
    run = (root / "deploy/bin/techi-backup-run").read_text()
    assert '"$CTL" record start --out "$OUT" >/dev/null 2>&1 || true' in run
    assert "trap record_outcome EXIT" in run and 'record failed --out "$OUT" --step' in run
    assert run.index("cycle_ok=1") > run.index(
        "step=local-status"
    )  # success only after the freshness check
    unit = (root / "deploy/systemd/techi-backup-prune.service").read_text()
    assert "--apply --confirm PRUNE --record-status" in unit
