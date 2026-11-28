from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.routes.backup_status import read_status

URL = "/api/v1/backup-status"
NOW = datetime(2026, 11, 28, 12, tzinfo=UTC)


def test_backup_status_requires_authentication(make_client: Any) -> None:
    assert make_client(authenticated=False).get(URL).status_code == 401


def test_missing_and_untrusted_metadata_are_unknown(make_client: Any, tmp_path: Path) -> None:
    path = tmp_path / "status.json"
    client = make_client(backup_status_file=path)
    response = client.get(URL)
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["backup"]["status"] == "UNKNOWN"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "updated_at": NOW.isoformat(),
                "cleanup": {},
                "backup": {"status": "FAILED", "reason": "internal detail must not be exposed"},
            }
        )
    )
    assert client.get(URL).json()["backup"]["status"] == "UNKNOWN"


@pytest.mark.parametrize(
    ("age", "backup", "cleanup", "expected"),
    [
        (25, "SUCCESS", "FAILED", "SUCCESS"),
        (27, "SUCCESS", "NOTHING_TO_DELETE", "STALE"),
        (1, "FAILED", "SKIPPED", "FAILED"),
        (1, "RUNNING", "RUNNING", "UNKNOWN"),
    ],
)
def test_daily_freshness_and_independent_states(
    tmp_path: Path, age: int, backup: str, cleanup: str, expected: str
) -> None:
    path = tmp_path / "status.json"
    prior = (NOW - timedelta(hours=age)).isoformat()
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "updated_at": NOW.isoformat(),
                "discard_me": "internal host detail",
                "backup": {
                    "status": backup,
                    "integrity": "VERIFIED",
                    "succeeded_at": prior,
                    "attempted_at": prior,
                },
                "cleanup": {"status": cleanup, "attempted_at": NOW.isoformat()},
            }
        )
    )
    result = read_status(path, NOW)
    assert result.backup.status == expected
    assert result.cleanup.status == cleanup
    assert "internal host detail" not in result.model_dump_json()
