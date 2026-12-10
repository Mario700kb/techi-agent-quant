"""AQ #14: the System Health page reads the host health report read-only."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from maq_api.routes.host_health import read_report

URL = "/api/v1/host-health"
NOW = datetime(2026, 11, 30, 14, tzinfo=UTC)


def report(generated: datetime, **extra: Any) -> str:
    body = {
        "version": 1,
        "generated_at": generated.isoformat(),
        "status": "ok",
        "checks": [
            {"name": "gateway_data", "status": "ok", "detail": "newest market snapshot 1 s old"}
        ],
    }
    body.update(extra)
    return json.dumps(body)


def test_requires_authentication(make_client: Any) -> None:
    assert make_client(authenticated=False).get(URL).status_code == 401


def test_not_configured_and_missing(make_client: Any, tmp_path: Path) -> None:
    body = make_client().get(URL)
    assert body.headers["cache-control"] == "no-store"
    assert body.json()["configured"] is False and body.json()["available"] is False
    missing = make_client(host_health_file=tmp_path / "health.json").get(URL).json()
    assert missing["configured"] is True and missing["available"] is False


def test_real_report_is_returned_with_age(tmp_path: Path) -> None:
    path = tmp_path / "health.json"
    path.write_text(report(NOW - timedelta(minutes=2)))
    view = read_report(path, NOW)
    assert view.available and not view.stale and view.age_seconds == 120 and view.status == "ok"
    assert view.checks[0].name == "gateway_data"


def test_the_sandbox_image_check_is_accepted(tmp_path: Path) -> None:
    path = tmp_path / "health.json"
    checks = [
        {"name": "sandbox_image", "status": "crit", "detail": "pinned sandbox image is missing"},
        {"name": "gateway_data", "status": "ok", "detail": "newest market snapshot 1 s old"},
    ]
    path.write_text(report(NOW, status="crit", checks=checks))
    view = read_report(path, NOW)
    assert view.available and [c.name for c in view.checks] == ["sandbox_image", "gateway_data"]


def test_stale_future_and_untrusted_reports(tmp_path: Path) -> None:
    path = tmp_path / "health.json"
    path.write_text(report(NOW - timedelta(minutes=20)))
    assert read_report(path, NOW).stale is True
    path.write_text(report(NOW + timedelta(minutes=5)))
    assert read_report(path, NOW).available is False
    path.write_text(report(NOW, checks=[{"name": "shell", "status": "ok", "detail": "x"}]))
    assert read_report(path, NOW).available is False  # unknown check name
    path.write_text(report(NOW, status="fine"))
    assert read_report(path, NOW).available is False
    path.write_text("x" * 40_000)
    assert read_report(path, NOW).available is False
    link = tmp_path / "link.json"
    link.symlink_to(path)
    assert read_report(link, NOW).available is False


def test_route_serves_the_report(make_client: Any, tmp_path: Path) -> None:
    path = tmp_path / "health.json"
    path.write_text(report(datetime.now(UTC) - timedelta(seconds=30)))
    body = make_client(host_health_file=path).get(URL).json()
    assert body["available"] is True and body["checks"][0]["detail"].startswith(
        "newest market snapshot"
    )


def test_every_check_the_host_monitor_emits_is_accepted() -> None:
    """Contract with deploy/techi_ops/monitor.py: the API rejects a whole report with an unknown check name, so a new
    host check (backup_offsite, P0-08) made System Health show "Unavailable" until the API learned it."""
    import re
    import typing

    from maq_api.routes.host_health import CheckName

    monitor = (
        Path(__file__).resolve().parents[3] / "deploy" / "techi_ops" / "monitor.py"
    ).read_text()
    emitted = set(re.findall(r'Check\(\s*"([a-z_]+)"', monitor)) | set(
        re.findall(r'collectors\["([a-z_]+)"\]', monitor)
    )
    assert "backup_offsite" in emitted and "sandbox_image" in emitted
    assert emitted <= set(typing.get_args(CheckName)), emitted - set(typing.get_args(CheckName))


def test_a_report_with_the_offsite_check_is_available(tmp_path: Path) -> None:
    now = datetime.now(UTC)
    path = tmp_path / "health.json"
    path.write_text(json.dumps({"version": 1, "generated_at": now.isoformat(), "status": "ok", "checks": [
        {"name": "backup", "status": "ok", "detail": "ok"},
        {"name": "backup_offsite", "status": "ok", "detail": "newest off-VM set 20261210T121740Z is 3.4 h old"},
    ]}))  # fmt: skip
    view = read_report(path, now)
    assert view.available and [c.name for c in view.checks] == ["backup", "backup_offsite"]
