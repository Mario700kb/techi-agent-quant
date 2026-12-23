"""OD-DATA-4 (2026-12-23): 2010-2017 prepared as development data, its closure calendar and its cost profile.

Everything is PREPARED and inactive; the active behaviour is that of before. No market data is read."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from maq_api.research import confirmatory, datasets, spans
from maq_api.research import confirmatory_spans as cs
from maq_api.research import holiday_calendar_cme as calendar
from maq_api.research.acquisition.downloader import span_tag
from maq_api.services import research_costs
from research_engine import engine, holidays, runner

ROOT = Path(__file__).resolve().parents[3]
NEW_YORK = ZoneInfo("America/New_York")
PROFILE = json.loads(
    (ROOT / "docs/evidence/a6/cost_profiles/OD_DATA_4_raw_2010_2017.json").read_text()
)


def utc(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)


@pytest.fixture
def active(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(spans, "DEVELOPMENT_2010_ACTIVATED", True)
    monkeypatch.setattr(spans, "SPANS", spans.DEVELOPMENT_2010_SPANS)
    monkeypatch.setattr(
        spans, "REGISTER_SHA256", spans.register_of(spans.DEVELOPMENT_2010_SPANS)["sha256"]
    )


# ------------------------------------------------------------------ the register
def test_nothing_is_active_and_the_recorded_registers_are_unchanged() -> None:
    assert spans.DEVELOPMENT_2010_ACTIVATED is False and not cs.released()
    assert spans.REGISTER_SHA256.startswith("74811b4a5e18") and cs.REGISTER_SHA256.startswith(
        "584d61e8d231"
    )
    assert spans.classify(utc(2012, 1, 1), utc(2012, 2, 1))["span_class"] == "U"
    assert (
        datasets.classify_proposal(utc(2012, 1, 2), utc(2012, 1, 30), [])["proposed_class"] == "E"
    )


def test_only_two_development_spans_are_added() -> None:
    new = spans.DEVELOPMENT_2010_SPANS
    assert new[2:] == spans.ELIGIBLE_V_SPANS and {s.id for s in new[:2]} == spans.DEVELOPMENT_ONLY
    assert all((s.span_class, s.status) == ("D", "reserved") for s in new[:2])
    assert spans.register_of(new)["validation_spans"] == spans.register()["validation_spans"]


def test_active_the_two_parts_are_development_and_everything_else_stays_closed(
    active: None,
) -> None:
    for a, b in ((utc(2010, 1, 4), utc(2013, 3, 1)), (utc(2013, 4, 2), utc(2017, 12, 1))):
        found = spans.assert_job_window(a, b, purpose="development")
        assert found["span_class"] == "D" and not found["generator_visible_window"]
        assert datasets.classify_proposal(a, b - timedelta(minutes=1), [])["proposed_class"] == "D"
        assert span_tag(a, b)["class"] == "D"
        with pytest.raises(spans.SpanRefused):
            spans.assert_job_window(a, b, purpose="validation")
    for a, b in ((utc(2013, 2, 1), utc(2013, 5, 1)), (utc(2013, 3, 5), utc(2013, 3, 6)),  # March 2013
                 (utc(2017, 11, 1), utc(2017, 12, 2)), (utc(2017, 11, 1), utc(2018, 2, 1)),  # the embargo
                 (utc(2009, 12, 1), utc(2010, 2, 1))):  # fmt: skip
        with pytest.raises(spans.SpanRefused):
            spans.assert_job_window(a, b, purpose="development")
    assert (
        datasets.classify_proposal(utc(2017, 12, 2), utc(2017, 12, 20), [])["proposed_class"] == "E"
    )
    for a, b, code in ((utc(2022, 2, 1), utc(2022, 3, 1), "validation_span_refused"),
                       (utc(2026, 9, 1), utc(2026, 9, 2), "holdout_refused")):  # fmt: skip
        with pytest.raises(spans.SpanRefused) as refused:
            spans.assert_job_window(a, b, purpose="development")
        assert refused.value.code == code


def test_active_the_span_never_takes_a_claim_again_and_its_record_is_unchanged(
    active: None,
) -> None:
    before = "584d61e8d231"
    assert cs.register()["sha256"] == cs.REGISTER_SHA256 and cs.REGISTER_SHA256.startswith(before)
    with pytest.raises(cs.ConfirmatoryRefused) as refused:
        cs.assert_access(
            utc(2012, 1, 1), utc(2012, 2, 1), purpose="confirmatory", claim_id="g4c-0002"
        )
    assert refused.value.code == "span_released"
    body = {"hypothesis": "A synthetic claim that is long enough.", "family": "synthetic",
            **dict.fromkeys(("strategy_version", "parameters_sha256", "cost_model_sha256"), "a" * 64),
            "primary_endpoint": {"statistic": confirmatory.ENDPOINTS[0], "direction": "positive"},
            "horizons": {"lookback_sessions": 1, "holding_sessions": 1},
            "windows": [{"start": "2012-01-01T00:00:00+00:00", "end": "2012-02-01T00:00:00+00:00"}]}  # fmt: skip
    with pytest.raises(confirmatory.ConfirmatoryError) as claim:
        confirmatory._check_body(None, body)  # type: ignore[arg-type]
    assert claim.value.code == "span_released"
    assert (
        cs.assert_access(utc(2012, 1, 1), utc(2012, 2, 1), purpose="development")["released"]
        is True
    )
    for purpose in ("validation", "learning"):
        with pytest.raises(cs.ConfirmatoryRefused):
            cs.assert_access(utc(2012, 1, 1), utc(2012, 2, 1), purpose=purpose)
    with pytest.raises(cs.ConfirmatoryRefused):
        cs.assert_access(utc(2013, 3, 5), utc(2013, 3, 6), purpose="development")


def test_evidence_of_the_earlier_registers_still_reproduces(active: None) -> None:
    for sha in ("bc61da428a3c4643e924f6235301c62b6cfb30bb54b2c67109023f15ed4c1159",
                "74811b4a5e18e0e4e576a923165e1891c86d37567ffbabed5a1a38ff9c4d8c88"):  # fmt: skip
        with spans.recorded_register(sha):
            assert spans.active_register_sha256() == sha
            assert spans.classify(utc(2012, 1, 1), utc(2012, 2, 1))["span_class"] == "U"


# ------------------------------------------------------------------ the closure calendar
def test_every_closure_is_ordered_published_and_inside_the_covered_period() -> None:
    pairs = calendar.closures()
    assert (
        len(pairs) == 89
        and all(a < b for a, b in pairs)
        and [a for a, _ in pairs] == sorted(a for a, _ in pairs)
    )
    evidence = json.loads(
        (ROOT / "docs/evidence/a6/HOLIDAY_CLOSURES_CME_2010_2017.json").read_text()
    )
    for (day, _, kind, text, _, _, source), (start, end) in zip(
        calendar.ENTRIES, pairs, strict=True
    ):
        assert calendar.COVERS[0] <= day <= calendar.COVERS[1] and kind in calendar.KINDS
        assert source.split("!")[0] in evidence["archive_copies"]
        assert (
            end.astimezone(NEW_YORK).strftime("%H:%M") == "18:00"
        )  # every reopen is the printed 18:00 ET open
        if kind != "closed":  # the published Eastern time is the start of the closure
            local = start.astimezone(NEW_YORK)
            assert local.date().isoformat() == day and f"{local:%H:%M} ET" in text


def test_a_documented_closure_is_no_gap_and_an_undocumented_one_still_is() -> None:
    step, closures = timedelta(minutes=1), calendar.closures()

    def missing(a: datetime, b: datetime, known: list[tuple[datetime, datetime]]) -> float:
        return engine.missing_open_minutes(a.astimezone(UTC), b.astimezone(UTC), step, known)

    # (last bar's opening minute, next bar): the engine counts from the end of the last bar
    halt = (
        datetime(2016, 7, 4, 12, 59, tzinfo=NEW_YORK),
        datetime(2016, 7, 4, 18, 0, tzinfo=NEW_YORK),
    )
    assert missing(*halt, []) == 240 and missing(*halt, closures) == 0
    friday = (
        datetime(2014, 4, 17, 17, 14, tzinfo=NEW_YORK),
        datetime(2014, 4, 20, 18, 0, tzinfo=NEW_YORK),
    )
    assert missing(*friday, []) > 1300 and missing(*friday, closures) == 0
    # the 17:15 close of the years before 2015-09-21 is no gap
    assert (
        missing(
            datetime(2012, 5, 8, 17, 14, tzinfo=NEW_YORK),
            datetime(2012, 5, 8, 18, 0, tzinfo=NEW_YORK),
            [],
        )
        == 0
    )
    assert len(calendar.UNDOCUMENTED_GAPS) == 15
    for start, minutes in calendar.UNDOCUMENTED_GAPS:
        a = calendar._utc(start)
        assert (
            missing(a - step, a + timedelta(minutes=minutes), closures)
            >= engine.UNSUPPORTED_GAP_MINUTES
        )


def test_the_engine_does_not_use_the_staged_calendar() -> None:
    assert (
        calendar.STATUS == "staged"
        and holidays.closures("HistData") == []
        and holidays.closures(None) == []
    )


# ------------------------------------------------------------------ the cost profile
def test_the_cost_profile_is_modeled_never_cheaper_than_the_registered_one_and_builds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(research_costs, "restricted_sources", lambda _s: {})
    assert research_costs._validate(PROFILE, None) == PROFILE  # type: ignore[arg-type]
    parts = [*PROFILE["components"].items(), *PROFILE["spread_by_session"].items()]
    assert {c["basis"] for _, c in parts} == {
        "modeled",
        "unavailable",
    }  # nothing is presented as observed
    today = json.loads((ROOT / "docs/evidence/a6/cost_profiles/OD33C_raw.json").read_text())
    for group in ("components", "spread_by_session"):
        assert {k: c["value"] for k, c in PROFILE[group].items()} == {
            k: c["value"] for k, c in today[group].items()
        }
    sha = runner.sha256(runner.canonical(PROFILE))
    for scenario in ("base", "costs_x2", "costs_x3"):
        raw = runner.build_costs_v2(PROFILE, key="cp-test", version=1, profile_sha256=sha, scenario=scenario,
                                    timezone_rule="fixed_utc", contract={"point": 0.01, "tick_size": 0.01, "tick_value": 1.0,
                                              "contract_size": 100.0, "volume_min": 0.01, "volume_step": 0.01, "volume_max": 100.0})  # fmt: skip
        assert runner.load_costs_v2(raw)
