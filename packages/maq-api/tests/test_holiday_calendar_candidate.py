"""The staged 2022-2023 IC Markets XAUUSD holiday-closure candidate: structurally valid, never applied by the engine."""

from __future__ import annotations

import research_engine.holidays as engine_calendar
from maq_api.research import holiday_calendar_candidate as candidate


def test_the_candidate_entries_are_consistent_and_cover_2022_2023() -> None:
    assert candidate.problems() == []
    assert candidate.STATUS == "staged" and candidate.FORMAT.endswith("/4")
    dates = [e[0] for e in candidate.ENTRIES]
    assert dates[0] >= "2022-01-03" and all(d <= "2024-01-01" for d in dates)
    kinds = {e[2] for e in candidate.ENTRIES}
    assert kinds == {"early_close", "closed"}
    # Good Friday is a full closure in both years, Thanksgiving an early close
    assert {e[0] for e in candidate.ENTRIES if e[1] == "Good Friday"} == {"2022-04-15", "2023-04-07"}
    assert all(e[2] == "closed" for e in candidate.ENTRIES if e[1] == "Good Friday")


def test_the_engine_calendar_v4_adopts_exactly_the_broker_verified_candidate_entries() -> None:
    assert engine_calendar.FORMAT == "techi-xau-holiday-closures/4"
    engine = {e[0]: e for e in engine_calendar.ENTRIES}
    verified = [e for e in candidate.ENTRIES if e[8] == "icm_bars_verified"]
    assert len(verified) == 16
    for e in verified:  # same interval, same notice
        assert engine[e[0]][5:8] == e[5:8]
    unverified = {e[0] for e in candidate.ENTRIES if e[8] != "icm_bars_verified"}
    assert not unverified & {d for d in engine if d < "2024-01-01"}  # never an entry the bars did not confirm
    assert "2022-01-03" in engine_calendar.COVERS and "2023-12-31" in engine_calendar.COVERS
