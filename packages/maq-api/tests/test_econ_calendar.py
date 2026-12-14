"""MCI: the historical US macro release schedule registry (schedule metadata only)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from maq_api.research import confirmatory_spans as cs
from maq_api.research import econ_calendar as ec


def test_the_reviewed_file_is_pinned_complete_and_schedule_only() -> None:
    got = ec.completeness()
    assert got["complete"] and got["problems"] == [] and got["events"] == 257
    assert all(got["counts"][k][str(y)] == ec.EXPECTED[k] for k in ec.KINDS for y in ec.YEARS)
    assert got["unscheduled_fomc"] == ["fomc-2010-05-09-u"]
    raw = json.loads(ec.DATA.read_text())
    assert not any(ec.VALUE_FIELDS & set(e) for e in raw["events"])
    assert all(e["source_url"].startswith("https://") for e in ec.events())


def test_historical_dst_and_fomc_time_regimes() -> None:
    by_id = {e["id"]: e for e in ec.events()}
    assert by_id["nfp-2013-03-08"]["utc"] == "2013-03-08T13:30:00+00:00"  # EST, before 2013-03-10
    assert by_id["cpi-2013-03-15"]["utc"] == "2013-03-15T12:30:00+00:00"  # EDT
    assert by_id["fomc-2013-03-20"]["local_time"] == "14:00" and by_id["fomc-2013-03-20"]["time_basis"] == "official"
    assert by_id["fomc-2010-01-27"]["local_time"] == "14:15" and by_id["fomc-2010-01-27"]["time_basis"] == "derived"
    pc = [e for e in ec.events() if e["kind"] == "FOMC" and e["press_conference"] and e["release_date"] < "2013"]
    assert pc and all("12:15" <= e["local_time"] <= "12:45" for e in pc)


@pytest.mark.parametrize(("kind", "ref", "day"), [("NFP", "2013-09", "2013-10-22"), ("CPI", "2013-09", "2013-10-30"),
                                                   ("NFP", "2013-10", "2013-11-08"), ("CPI", "2013-10", "2013-11-20")])
def test_the_2013_shutdown_reschedules(kind: str, ref: str, day: str) -> None:
    hit = [e for e in ec.events() if e["kind"] == kind and e["reference_period"] == ref]
    assert len(hit) == 1 and hit[0]["release_date"] == day and hit[0]["rescheduled"]


def test_events_inside_e_and_a_changed_file_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    inside = ec.between(cs.E_SPAN.start, cs.E_SPAN.end)
    assert 245 <= len(inside) < 257  # December 2017 falls in the embargo
    assert all(datetime.fromisoformat(e["utc"]) < datetime(2017, 12, 1, tzinfo=UTC) for e in inside)
    bad = tmp_path / "x.json"
    bad.write_text("{}")
    monkeypatch.setattr(ec, "DATA", bad)
    ec._raw.cache_clear()
    with pytest.raises(ec.CalendarError):
        ec._raw()
    ec._raw.cache_clear()
