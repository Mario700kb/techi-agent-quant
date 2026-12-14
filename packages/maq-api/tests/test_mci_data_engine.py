"""MCI (2026-12-14): the reserved confirmatory span E, Parquet tick partitions, the timing-only clock audit and the
immutable manifests (SYNTHETIC files and a fake transport only: no network, no real observation)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from maq_api.research import confirmatory_spans as cs
from maq_api.research import datasets, spans
from maq_api.research.acquisition import clock
from maq_api.research.acquisition import downloader as dl
from maq_api.research.acquisition import parquet_store as pqs

from .test_research_acquisition import FakeHistData, histdata_zip, run


def utc(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)


# ------------------------------------------------------------------ span E
def test_e_is_reserved_embargoed_and_outside_every_executable_span() -> None:
    assert cs.E_SPAN.start == utc(2010, 1, 1) and cs.E_SPAN.end == utc(2017, 12, 1)
    assert (utc(2017, 12, 1), utc(2018, 1, 1)) == cs.EMBARGO and cs.EMBARGO[1] == cs.D_START
    # the techi-span/1 register (and so the frozen V protocol) is unchanged: E is U there, never executable
    assert spans.classify(utc(2012, 1, 1), utc(2012, 2, 1))["span_class"] == "U"
    for purpose in ("development", "validation"):
        with pytest.raises(spans.SpanRefused):
            spans.assert_job_window(utc(2012, 1, 1), utc(2012, 2, 1), purpose=purpose)
    assert cs.classify(utc(2012, 1, 1), utc(2012, 2, 1))["class"] == "E"
    assert cs.classify(utc(2017, 11, 20), utc(2017, 12, 5))["class"] == "E_EMBARGO"
    assert cs.classify(utc(2017, 12, 5), utc(2017, 12, 6))["class"] == "E_EMBARGO"
    assert cs.classify(utc(2018, 1, 1), utc(2018, 2, 1))["class"] == "NOT_E"
    assert not cs.touches_e(utc(2012, 1, 1), utc(2012, 2, 1), "EURUSD")


@pytest.mark.parametrize("purpose", ["development", "exploratory", "validation", "learning"])
def test_only_integrity_and_an_approved_claim_may_read_e(purpose: str) -> None:
    with pytest.raises(cs.ConfirmatoryRefused) as refused:
        cs.assert_access(utc(2012, 1, 1), utc(2012, 2, 1), purpose=purpose)  # type: ignore[arg-type]
    assert refused.value.code == "confirmatory_span_refused"
    assert cs.assert_access(utc(2012, 1, 1), utc(2012, 2, 1), purpose="integrity")["class"] == "E"
    with pytest.raises(cs.ConfirmatoryRefused, match="claim_required"):
        cs.assert_access(utc(2012, 1, 1), utc(2012, 2, 1), purpose="confirmatory")
    assert cs.assert_access(utc(2012, 1, 1), utc(2012, 2, 1), purpose="confirmatory", claim_id="g4c-1")["claim_id"]
    with pytest.raises(cs.ConfirmatoryRefused, match="embargo_refused"):
        cs.assert_access(utc(2017, 11, 1), utc(2017, 12, 15), purpose="confirmatory", claim_id="g4c-1")


def test_the_embargo_is_at_least_one_month_and_grows_with_the_horizons() -> None:
    assert cs.embargo_days(0) == 31 and cs.embargo_days(14, 1) == 31 and cs.embargo_days(20, 1) == 33
    assert cs.embargo_days(40, 5) == 66
    assert cs.embargo_covers(14, 1) and not cs.embargo_covers(20, 1)


def test_a_dataset_touching_e_is_proposed_e_never_v_candidate() -> None:
    got = datasets.classify_proposal(utc(2013, 1, 2), utc(2013, 1, 30), [])
    assert got["proposed_class"] == "E" and got["operator_decision_required"]
    assert datasets.classify_proposal(utc(2017, 12, 2), utc(2017, 12, 20), [])["proposed_class"] == "E"


# ------------------------------------------------------------------ Parquet
def norm(n: int, start: datetime) -> list[clock.NormTick]:
    out = []
    for i in range(n):
        t = start + timedelta(seconds=3 * i)
        out.append(clock.NormTick(i + 1, f"{t:%Y%m%d %H%M%S}000", t, 1200 + i * 0.01, 1200.35 + i * 0.01,
                                  clock.OK, "new_york"))  # fmt: skip
    return out


def test_parquet_round_trips_in_original_order_is_deterministic_and_written_once(tmp_path: Path) -> None:
    ticks = norm(5000, utc(2012, 3, 5, 10))
    ticks.insert(100, ticks[99]._replace(row=0, status=clock.DUPLICATE, duplicate_of=100))
    ticks = [t._replace(row=i + 1) for i, t in enumerate(ticks)]
    path = tmp_path / "p" / "t.parquet"
    rec = pqs.write_ticks(path, ticks, metadata={"source": "histdata"})
    assert rec["rows"] == 5001 and rec["compression"] == "zstd-9"
    assert pqs.verify_file(path, rec)["ok"]
    assert path.stat().st_mode & 0o777 == 0o440
    again = pqs.write_ticks(path, ticks, metadata={"source": "histdata"})  # same bytes: kept
    assert again["sha256"] == rec["sha256"]
    back = list(pqs.read_ticks(path))
    assert len(back) == 5000 and back[0] == (ticks[0].utc, ticks[0].bid, ticks[0].ask)
    table = pq.read_table(path)
    assert table.column("status").to_pylist().count(clock.DUPLICATE) == 1
    assert table.schema.metadata[b"format"] == pqs.FORMAT.encode()
    with pytest.raises(pqs.ParquetError, match="parquet_conflict"):
        pqs.write_ticks(path, ticks[:10], metadata={"source": "histdata"})


def test_parquet_verification_detects_tampering(tmp_path: Path) -> None:
    path = tmp_path / "t.parquet"
    rec = pqs.write_ticks(path, norm(300, utc(2012, 3, 5, 10)), metadata={})
    assert not pqs.verify_file(path, {**rec, "rows": rec["rows"] + 1})["ok"]
    assert "sha256_mismatch" in pqs.verify_file(path, {**rec, "sha256": "0" * 64})["problems"]


# ------------------------------------------------------------------ clock audit (timing only)
def days_with_break(first: datetime, days: int, reopen_ny_hour: int, shift_in_summer: int = 0) -> list[clock.NormTick]:
    """Ticks every 10 min 16:00-17:00 NY, a break, then ``reopen_ny_hour``; ``shift_in_summer`` moves the whole source
    clock in US summer (a source on fixed EST read as New York)."""
    out: list[clock.NormTick] = []
    for d in range(days):
        day = (first + timedelta(days=d)).date()
        if day.weekday() >= 5:
            continue
        base = datetime(day.year, day.month, day.day, tzinfo=clock.NEW_YORK)
        shift = shift_in_summer if base.replace(hour=12).dst() else 0
        for h, m in [(16 + shift, x) for x in range(0, 60, 10)] + [(reopen_ny_hour + shift, x) for x in range(0, 60, 10)]:
            t = base.replace(hour=h, minute=m).astimezone(UTC)
            out.append(clock.NormTick(len(out) + 1, "", t, 1.0, 1.1, clock.OK, "new_york"))
    return out


def test_clock_audit_is_consistent_under_a_correct_clock_and_flags_an_hour_shift() -> None:
    good = pqs.ClockAudit()
    for t in days_with_break(datetime(2014, 2, 24), 30, 18):  # Feb (winter) .. Mar 25 (US-only summer weeks)
        good.add(t.utc, t.status)
    rep = good.report()
    assert rep["verdict"] == "consistent" and rep["reopen_mode_ny"]["us_winter"] == "18:00"
    assert rep["reopen_mode_ny"]["us_only_summer"] == "18:00"
    bad = pqs.ClockAudit()  # a source on fixed EST read as New York: summer reopens one hour off
    for t in days_with_break(datetime(2014, 2, 24), 30, 18, shift_in_summer=-1):
        bad.add(t.utc, t.status)
    assert bad.report()["verdict"] == "inconsistent"
    winter_only = pqs.ClockAudit()
    for t in days_with_break(datetime(2014, 1, 6), 10, 18):
        winter_only.add(t.utc, t.status)
    assert winter_only.report()["verdict"] == "insufficient"
    assert pqs.ClockAudit.merge([winter_only.report(), good.report()])["verdict"] == "consistent"
    assert "bid" not in json.dumps(rep) and "price" not in json.dumps(rep)


# ------------------------------------------------------------------ pipeline: E partitions, manifests, resume
def test_an_e_partition_is_stored_as_parquet_with_an_immutable_manifest_and_integrity_only(tmp_path: Path) -> None:
    fake = FakeHistData({"201203": histdata_zip(2012, 3), "201204": histdata_zip(2012, 4)})
    out = run(tmp_path, fake, "2012-03", "2012-04", limit=2)
    assert [r["state"] for r in out["results"]] == ["verified", "verified"]
    st = dl.Store(tmp_path).state("histdata", "XAUUSD", "2012-03")
    assert st["span"]["class"] == "E" and st["span"]["access"] == "integrity_only_until_g4c_claim"
    folder = tmp_path / "histdata" / "XAUUSD" / "2012-03"
    assert (folder / "parquet" / st["parquet"]["filename"]).is_file() and st["parquet"]["rows"] == 600
    man = json.loads((folder / st["manifest"]["path"]).read_text())
    assert man["format"] == pqs.MANIFEST and man["licence"]["status"] == "resolved"
    assert set(man["integrity"]) >= {"ticks", "exact_duplicates", "coverage", "spread_points"}
    assert not {"first_price", "close", "return", "pnl"} & set(man["integrity"])
    status = dl.status(tmp_path)
    assert status["partitions"][0]["span"]["class"] == "E" and status["partitions"][0]["parquet"]["rows"] == 600
    ds = status["datasets"]["histdata/XAUUSD"]
    assert ds.startswith("tds-")
    calls = len(fake.calls)
    again = run(tmp_path, fake, "2012-03", "2012-04", limit=2)  # resumable: nothing fetched twice
    assert len(fake.calls) == calls and all(r.get("skipped") for r in again["results"])
    assert dl.status(tmp_path)["datasets"]["histdata/XAUUSD"] == ds  # same set = same immutable id


def test_a_d_partition_is_tagged_d(tmp_path: Path) -> None:
    run(tmp_path, FakeHistData({"201801": histdata_zip(2018, 1)}), "2018-01", "2018-01")
    st = dl.Store(tmp_path).state("histdata", "XAUUSD", "2018-01")
    assert st["span"]["class"] == "D" and st["span"]["spans"] == ["xauusd-histdata-d"]


def test_dataset_manifest_identity_changes_with_any_partition() -> None:
    base = [{"partition": "2012-01", "original": {"sha256": "a"}, "parquet": {"sha256": "b", "rows": 1},
             "manifest": {"sha256": "c"}, "span": {"class": "E"}, "state": "verified"}]  # fmt: skip
    one = pqs.dataset_manifest(base, source="histdata", symbol="XAUUSD")
    two = pqs.dataset_manifest([{**base[0], "parquet": {"sha256": "x", "rows": 1}}], source="histdata",
                               symbol="XAUUSD")  # fmt: skip
    assert one["dataset_id"] != two["dataset_id"]
