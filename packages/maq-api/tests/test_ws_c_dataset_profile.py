"""WS-C ``techi-dataset-profile/1`` and the read-only ``maq-api research-data profile`` command (SYNTHETIC files only;
the protected hold-out is never opened)."""

from __future__ import annotations

import io
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from maq_api.cli import main as cli
from maq_api.research import dataset_profile as dp
from maq_api.research import datasets

from .ws_c_synthetic import D_START, RULE, mt5_bytes, schedule_times, thirdparty_bytes

DAY = 276  # M5 slots per full trading day (23 h)


def synthetic(skip: tuple[int, ...] = (500, 501, 502), days: int = 15, **kw: Any) -> bytes:
    return mt5_bytes(schedule_times(D_START, DAY * days, skip=set(skip)), **kw)


class Counting:
    """A reader that records how many bytes were consumed (the guard must stop after the header)."""

    def __init__(self, data: bytes) -> None:
        self.stream = io.BytesIO(data)
        self.consumed = 0

    def read(self, n: int) -> bytes:
        chunk = self.stream.read(n)
        self.consumed += len(chunk)
        return chunk


def late_file() -> bytes:
    return mt5_bytes(schedule_times(datetime(2026, 8, 10, 1, 0, tzinfo=UTC), 50))


# ---------------------------------------------------------------------------- hold-out
def test_the_holdout_header_is_refused_before_any_row_is_read() -> None:
    data = late_file()
    head = dp.header_bytes(data)
    reader = Counting(data)
    with pytest.raises(datasets.DatasetRefused) as refused:
        dp.read_guarded(reader.read)
    assert refused.value.code == "holdout_refused"
    assert reader.consumed == len(head) + 1  # the first byte of the column line, nothing after it
    with pytest.raises(datasets.DatasetRefused) as named:
        dp.read_guarded(io.BytesIO(synthetic()).read, name="XAUUSD_M5_20260812.csv")
    assert named.value.code == "holdout_refused"


def test_bars_reaching_the_holdout_are_refused_even_when_the_header_says_otherwise() -> None:
    times = schedule_times(datetime(2026, 8, 6, 12, 0, tzinfo=UTC), 2000)
    lying = mt5_bytes(times, header_last="2026.08.06 18:00:00")
    with pytest.raises(dp.ProfileRefused) as refused:
        dp.profile(lying, timezone_rule=RULE)
    assert refused.value.code == "holdout_refused"


def test_a_missing_last_bar_header_refuses() -> None:
    data = b"\n".join(ln for ln in synthetic().split(b"\n") if not ln.startswith(b"# last_bar="))
    with pytest.raises(datasets.DatasetRefused) as refused:
        dp.read_guarded(io.BytesIO(data).read)
    assert refused.value.code == "header_incomplete"


# ---------------------------------------------------------------------------- the profile
def test_a_profile_reports_coverage_gaps_quality_spread_time_regimes_and_purpose() -> None:
    data = synthetic()
    p = dp.profile(
        dp.read_guarded(io.BytesIO(data).read), timezone_rule=RULE, source="synthetic test"
    )
    assert p["format"] == "techi-dataset-profile/1" and p["read_only"] is True
    d = p["dataset"]
    assert (d["instrument"], d["timeframe"], d["source_kind"], d["rows"]) == (
        "XAUUSD",
        "M5",
        "mt5_export",
        DAY * 15,
    )
    assert (
        d["register_key"] == f"ds-{d['sha256'][:16]}"
        and p["checksums"]["file_sha256"] == d["sha256"]
    )
    c = p["coverage"]
    assert (
        c["expected_bars"] == DAY * 15 + 3
        and c["missing_in_schedule"] == 3
        and c["outside_schedule"] == 0
    )
    g = p["gaps"]["classes"]
    assert g["unexplained"]["count"] == 1 and g["unexplained"]["missing_slots_in_schedule"] == 3
    assert g["weekend"]["count"] == 3 and g["weekend"]["missing_slots_in_schedule"] == 0
    assert g["session_close"]["count"] >= 10  # the 17:00-18:00 New York break, Monday to Thursday
    assert p["quality"]["ok"] is True and p["ticks"]["available"] is False
    assert p["spread"]["available"] is True and p["spread"]["capability"] == "broker_bar_spread"
    assert p["spread"]["semantics"] == "techi-bar-spread/2"
    assert (
        p["time"]["status"] == "VERIFIED_RULE_SUPPLIED"
        and p["time"]["dst"]["periods"][0]["year"] == 2024
    )
    assert p["regimes"]["format"] == "techi-regime/1"
    assert p["regimes"]["retrospective"]["retrospective"] is True
    assert p["regimes"]["decision_time"]["retrospective"] is False
    assert p["compatibility"]["strategy_timeframes"] == ["M5", "M15", "H1"]
    assert p["purpose"]["span_class"] == "D" and p["purpose"]["spans"] == ["xauusd-factory-is"]
    assert p["purpose"]["purpose"].startswith("development")
    assert dp.profile(data, timezone_rule=RULE, source="synthetic test") == p  # deterministic


def test_without_a_verified_rule_nothing_is_claimed_in_utc() -> None:
    p = dp.profile(synthetic())
    assert p["time"]["status"] == "TIMEZONE_UNVERIFIED" and p["coverage"]["first_bar_utc"] is None
    assert p["coverage"]["expected_bars"] is None and p["purpose"]["span_class"] is None
    assert p["regimes"]["decision_time"]["session"]["unavailable"]["share"] == 1.0
    assert (
        p["gaps"]["classes"]["session_close"]["count"] == 0
    )  # cannot be told apart without a clock
    assert p["gaps"]["classes"]["weekend"]["count"] == 3


def test_third_party_bars_have_no_spread_and_aggregate_from_m1() -> None:
    times = schedule_times(datetime(2019, 3, 4, tzinfo=UTC), 3000, minutes=1)
    p = dp.profile(thirdparty_bytes(times))
    assert p["dataset"]["source_kind"] == "third_party" and p["spread"]["available"] is False
    assert p["time"]["status"] == "RULE_NORMALIZED_UNCONFIRMED"
    assert p["compatibility"]["strategy_timeframes"] == ["M1", "M5", "M15", "H1"]
    assert p["compatibility"]["capabilities"] == []
    assert (
        p["purpose"]["spans"] == ["xauusd-histdata-d"] and "robustness" in p["purpose"]["purpose"]
    )
    with pytest.raises(dp.ProfileRefused) as refused:
        dp.profile(thirdparty_bytes(times), timezone_rule=RULE)
    assert refused.value.code == "unknown_timezone_rule"


def test_an_unknown_rule_and_an_invalid_file_are_refused() -> None:
    with pytest.raises(dp.ProfileRefused) as rule:
        dp.profile(synthetic(), timezone_rule="gmt_guess")
    assert rule.value.code == "unknown_timezone_rule"
    broken = synthetic().replace(b"# account_kind=demo", b"# account_kind=real")
    with pytest.raises(dp.ProfileRefused) as invalid:
        dp.profile(broken)
    assert invalid.value.code == "invalid_export"


# ---------------------------------------------------------------------------- the host command
def test_the_command_reads_a_file_and_prints_a_summary_or_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "synthetic_m5.csv"
    path.write_bytes(synthetic())
    assert (
        cli(["research-data", "profile", "--dataset-file", str(path), "--timezone-rule", RULE]) == 0
    )
    text = capsys.readouterr().out
    assert "techi-dataset-profile/1" in text and "span D" in text
    assert (
        cli(
            [
                "research-data",
                "profile",
                "--dataset-file",
                str(path),
                "--timezone-rule",
                RULE,
                "--json",
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["profile_sha256"] == dp.profile(synthetic(), timezone_rule=RULE)["profile_sha256"]


def test_the_command_reads_stdin_and_stops_at_the_holdout_header(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    late = tmp_path / "piped.csv"
    late.write_bytes(late_file())
    with late.open("rb") as handle:
        monkeypatch.setattr("sys.stdin", io.TextIOWrapper(handle))
        assert cli(["research-data", "profile", "--dataset-file", "-"]) == 3
        assert os.lseek(handle.fileno(), 0, os.SEEK_CUR) == len(dp.header_bytes(late_file())) + 1
    assert "REFUSED holdout_refused" in capsys.readouterr().err

    class Memory:  # a test stdin without a descriptor
        buffer = io.BytesIO(synthetic())

        def fileno(self) -> int:
            raise io.UnsupportedOperation("no descriptor")

    monkeypatch.setattr("sys.stdin", Memory())
    assert (
        cli(["research-data", "profile", "--dataset-file", "-", "--timezone-rule", RULE, "--json"])
        == 0
    )
    assert json.loads(capsys.readouterr().out)["dataset"]["rows"] == DAY * 15


def test_a_holdout_file_name_is_never_opened(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "XAUUSD_M5_2026-08-11.csv"  # does not even exist: refused before any open
    assert cli(["research-data", "profile", "--dataset-file", str(missing)]) == 3
    assert "holdout_refused" in capsys.readouterr().err
    assert cli(["research-data", "profile", "--dataset-file", str(tmp_path / "absent.csv")]) == 2


def test_other_research_data_actions_still_parse_as_before(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        cli(["research-data", "unknown-action"])
    assert "invalid choice" in capsys.readouterr().err


def test_duplicate_bars_are_reported_and_leave_the_regimes_unavailable() -> None:
    lines = synthetic().split(b"\n")
    first_row = next(
        i
        for i, ln in enumerate(lines)
        if ln and not ln.startswith(b"#") and not ln.startswith(b"time")
    )
    duplicated = b"\n".join([*lines[: first_row + 1], lines[first_row], *lines[first_row + 1 :]])
    p = dp.profile(duplicated, timezone_rule=RULE)
    assert p["quality"]["duplicates"] == 1 and p["quality"]["ok"] is False
    assert p["regimes"]["status"] == "unavailable" and p["regimes"]["code"] == "invalid_bars"
    assert any(line.startswith("regimes unavailable") for line in dp.summary_lines(p))
