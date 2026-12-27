"""The host timer of the OD-07 scorecard (AQ #38): it only runs the existing command and reports a failure."""

import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from deploy.techi_ops import alerting
from maq_api.intelligence.scorecard_live import TAIL
from maq_api.scalping.schedule import closes_at
from tests.markers import posix_only

ROOT = Path(__file__).resolve().parents[1]
UNITS = ROOT / "deploy/systemd"
GOOD = {
    "recorded": [{"session": "2026-12-28", "runs": 40, "without_result": 1}],
    "failed": [],
    "sessions_recorded": 1,
}

pytestmark = posix_only


def run(
    tmp_path: Path, answer: object, code: int = 0, *extra: str, operator: str = "op"
) -> tuple[subprocess.CompletedProcess[str], list]:
    docker = tmp_path / "docker"
    (tmp_path / "answer").write_text(answer if isinstance(answer, str) else json.dumps(answer))
    docker.write_text(
        f'#!/bin/sh\necho "$@" >> "{tmp_path}/calls"\ncat "{tmp_path}/answer"\necho SECRET-TEXT >&2\nexit {code}\n'
    )
    docker.chmod(0o755)
    outbox = tmp_path / "alerts.jsonl"
    done = subprocess.run([sys.executable, str(ROOT / "deploy/bin/techi-scorecard-record"), "--outbox", str(outbox), *extra],
                          capture_output=True, text=True, check=False,
                          env={"PATH": f"{tmp_path}:{os.environ['PATH']}", "TECHI_SCORECARD_OPERATOR": operator})  # fmt: skip
    assert "SECRET-TEXT" not in done.stdout + done.stderr
    return done, [json.loads(x) for x in outbox.read_text().splitlines()] if outbox.exists() else []


def test_a_good_run_uses_the_existing_command_and_sends_nothing(tmp_path: Path) -> None:
    done, events = run(tmp_path, GOOD, 0, "--execute")
    assert (done.returncode, events) == (0, []) and "2026-12-28" in done.stdout
    calls = (tmp_path / "calls").read_text().splitlines()
    assert calls == [
        "exec -e OMP_NUM_THREADS=1 techi-api-1 nice -n 19 timeout -k 10 600 maq-api a7 scorecard-update --operator op "
        "--display /var/lib/techi/state/scorecard-display.json"
    ]


@pytest.mark.parametrize(("answer", "code", "said"), [
    ({**GOOD, "failed": [{"session": "2026-12-29", "error": "DataError"}]}, 1, "2026-12-29 (DataError)"),
    ("", 1, "kodi 1"),                      # no container, no database
    ("", 3, "kodi 3"),                      # the measurement is closed
    ("", 124, "kodi 124"),                  # it did not end
    ("not json", 0, "kodi 125"),
])  # fmt: skip
def test_every_failure_is_one_alert_that_telegram_can_show(
    tmp_path: Path, answer: object, code: int, said: str
) -> None:
    done, events = run(tmp_path, answer, code, "--execute")
    assert done.returncode == 1 and len(events) == 1
    assert (events[0]["check"], events[0]["from"], events[0]["to"]) == (
        "scorecard_od07",
        "ok",
        "warn",
    )
    assert said in events[0]["detail"]
    alerts = alerting.read_outbox(tmp_path / "alerts.jsonl")
    assert len(alerts) == 1 and alerts[0].event is not None


def test_a_session_without_a_quote_is_said_once_and_never_as_repaired(tmp_path: Path) -> None:
    empty = {**GOOD, "recorded": [{"session": "2026-12-28", "runs": 40, "without_result": 40}]}
    done, events = run(tmp_path, empty, 0, "--execute")
    assert done.returncode == 0 and [e["check"] for e in events] == ["scorecard_od07_session"]
    assert "pa asnjë kuotë" in events[0]["detail"] and "nuk provohen përsëri" in events[0]["detail"]
    _, events = run(tmp_path, {**GOOD, "recorded": []}, 0, "--execute")
    assert len(events) == 1  # no "works again"
    assert all(a.event for a in alerting.read_outbox(tmp_path / "alerts.jsonl"))


def test_a_missing_operator_is_a_failure_and_starts_nothing(tmp_path: Path) -> None:
    done, events = run(tmp_path, GOOD, 0, "--execute", operator="")
    assert done.returncode == 1 and events[0]["to"] == "warn" and not (tmp_path / "calls").exists()


def test_the_recovery_is_said_once(tmp_path: Path) -> None:
    run(tmp_path, "", 1, "--execute")
    run(tmp_path, GOOD, 0, "--execute")
    _, events = run(tmp_path, {**GOOD, "recorded": []}, 0, "--execute")
    assert [(e["from"], e["to"]) for e in events] == [("ok", "warn"), ("warn", "ok")]


def test_the_dry_run_reads_the_status_only(tmp_path: Path) -> None:
    done, events = run(
        tmp_path,
        {
            "registered": True,
            "protocol_unchanged": True,
            "sessions_recorded": 0,
            "last_7_days": {"votes": 1},
        },
    )
    assert done.returncode == 0 and not events and "votes" not in done.stdout
    assert (tmp_path / "calls").read_text().split()[-1] == "scorecard-status"


def test_a_lasting_fault_is_said_once_a_day(tmp_path: Path) -> None:
    for _ in range(3):
        _, events = run(tmp_path, "", 1, "--execute")
    assert len(events) == 1
    old = {
        **events[0],
        "ts": (datetime.now(UTC) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    (tmp_path / "alerts.jsonl").write_text(json.dumps(old) + "\n")
    _, events = run(tmp_path, "", 1, "--execute")
    assert [(e["from"], e["to"]) for e in events] == [("ok", "warn"), ("warn", "warn")]


def test_an_hourly_start_records_a_session_within_the_hour_in_all_clock_weeks() -> None:
    timer = (UNITS / "techi-scorecard.timer").read_text()
    assert re.findall(r"^OnCalendar=(.*)$", timer, re.M) == ["*-*-* *:42:00 UTC"]
    assert "Persistent=true" in timer
    tirana, seen = ZoneInfo("Europe/Tirane"), set()
    for n in range(366):
        day = datetime(2027, 1, 1, 12, tzinfo=UTC) + timedelta(days=n)
        if day.weekday() < 5:
            ready = closes_at(day) + TAIL + timedelta(minutes=5)
            first = ready.replace(minute=42, second=0) + timedelta(hours=ready.minute >= 42)
            assert timedelta(0) < first - ready < timedelta(hours=1)
            seen.add(first.astimezone(tirana).strftime("%H:%M"))
    assert seen == {"02:42", "03:42"}  # as the runbook says


def test_the_unit_names_no_operator_and_restarts_nothing() -> None:
    text = (UNITS / "techi-scorecard.service").read_text()
    assert (
        "EnvironmentFile=-/etc/techi/scorecard.env" in text
        and "Restart=" not in text
        and "OnFailure" not in text
    )
    script = (ROOT / "deploy/bin/techi-scorecard-record").read_text()
    assert not re.search(r"docker[\"', ]+(restart|compose|stop)|scorecard-re(gister|port)", script)
