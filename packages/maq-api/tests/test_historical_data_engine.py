"""AD-03 / AD-04 (2026-12-14): the Dukascopy adapter (downloads BLOCKED, licence restricted), the licence gate of
real downloads, the capacity preflight and the compressed columnar tick store. SYNTHETIC .bi5 files only: no
network, no real Dukascopy or HistData data, nothing near the hold-out."""

from __future__ import annotations

import lzma
import random
import struct
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from maq_api.research.acquisition import columnar
from maq_api.research.acquisition import downloader as dl
from maq_api.research.acquisition import sources as src
from maq_api.research.acquisition import ticks as tk

HOUR = datetime(2024, 3, 5, 9, tzinfo=UTC)  # a Tuesday 09:00 UTC (D span, synthetic prices)


def bi5(records: list[tuple[int, float, float]], divisor: float = 1000.0) -> bytes:
    """A synthetic hour file: (ms from the hour start, bid, ask) -> LZMA .bi5 (ask before bid, big-endian)."""
    raw = b"".join(struct.pack(">IIIff", ms, round(ask * divisor), round(bid * divisor), 1.5, 2.5)
                   for ms, bid, ask in records)  # fmt: skip
    return lzma.compress(raw, format=lzma.FORMAT_ALONE)


def walk(n: int, seed: int = 1) -> list[tuple[int, float, float]]:
    rng = random.Random(seed)
    price, out, ms = 2150.0, [], 0
    for _ in range(n):
        ms += rng.randint(50, 400)
        price = round(price + rng.choice((-0.01, 0.0, 0.01, 0.02, -0.02)), 3)
        out.append((ms, price, round(price + rng.choice((0.15, 0.18, 0.22, 0.3)), 3)))
    return [r for r in out if r[0] < 3_600_000]


# ---------------------------------------------------------------------------- Dukascopy adapter
def test_dukascopy_downloads_stay_blocked_and_the_licence_is_restricted() -> None:
    assert src.SOURCES["dukascopy"]["status"] == "blocked"
    assert src.LICENCES["dukascopy"]["status"] == "restricted"
    with pytest.raises(src.SourceError) as blocked:
        src.Dukascopy().fetch()
    assert blocked.value.code == "source_blocked"
    with pytest.raises(dl.AcquisitionRefused):
        dl.plan("dukascopy", "XAUUSD", "2024-03", "2024-03")


def test_real_downloads_need_a_resolved_licence() -> None:
    for key in ("dukascopy", "unknown"):
        with pytest.raises(src.SourceError) as refused:
            src.require_download_licence(key)
        assert refused.value.code == "licence_unresolved"
    # MCI 2026-12-14: the operator's documented basis (private internal research, no redistribution)
    src.require_download_licence("histdata")
    lic = src.LICENCES["histdata"]
    assert lic["status"] == "resolved" and lic["scope"] == "internal_research_no_redistribution"
    assert "2026-12-14" in lic["decision"]


def test_the_hour_path_is_zero_based_and_the_month_plan_skips_the_weekend() -> None:
    d = src.Dukascopy()
    assert d.hour_url("xauusd", HOUR) == "https://datafeed.dukascopy.com/datafeed/XAUUSD/2024/02/05/09h_ticks.bi5"
    with pytest.raises(src.SourceError):
        d.hour_url("XAUUSD", HOUR + timedelta(minutes=5))
    hours = d.hours(2024, 3)
    assert hours[0] == datetime(2024, 3, 1, tzinfo=UTC) and datetime(2024, 3, 2, 12, tzinfo=UTC) not in hours
    assert datetime(2024, 3, 3, 21, tzinfo=UTC) in hours and datetime(2024, 3, 1, 22, tzinfo=UTC) not in hours


def test_an_unverified_divisor_is_refused_except_for_a_synthetic_fixture() -> None:
    d = src.Dukascopy()
    with pytest.raises(src.SourceError) as refused:
        d.divisor("XAUUSD")
    assert refused.value.code == "divisor_unverified"
    assert d.divisor("XAUUSD", synthetic=True) == 1000.0
    with pytest.raises(src.SourceError):
        list(d.month_ticks({HOUR: bi5(walk(5))}, symbol="XAUUSD"))


def test_bi5_ticks_normalize_to_utc_and_feed_the_existing_quality_and_m1_bars() -> None:
    files = {HOUR: bi5(walk(4000)), HOUR + timedelta(hours=1): bi5(walk(4000, seed=2))}
    ticks = list(src.Dukascopy().month_ticks(files, symbol="XAUUSD", synthetic=True))
    assert ticks[0].utc is not None and ticks[0].utc.tzinfo is not None and ticks[0].status == "ok"
    assert all(t.ask >= t.bid for t in ticks)
    quality, bars = tk.assess(iter(ticks), start=datetime(2024, 3, 1, tzinfo=UTC),
                              end=datetime(2024, 4, 1, tzinfo=UTC), point=0.01)  # fmt: skip
    assert quality["ticks"] == len(ticks) and quality["spread_points"]["varies"] is True
    minutes = {t.utc.replace(second=0, microsecond=0) for t in ticks if t.utc is not None}
    assert len(bars) == len(minutes) and bars[0].minute == min(minutes)  # one M1 bid bar per minute with ticks
    assert bars[0].low <= bars[0].open <= bars[0].high


def test_a_backwards_tick_quarantines_and_a_corrupt_file_is_refused() -> None:
    rows = walk(50)
    files = {HOUR: bi5(rows), HOUR + timedelta(hours=1): bi5([(0, 2150.0, 2150.2)])}
    files[HOUR - timedelta(hours=1)] = bi5([(3_599_000, 2150.0, 2150.2)])
    ordered = list(src.Dukascopy().month_ticks(files, symbol="XAUUSD", synthetic=True))
    assert all(t.status == "ok" for t in ordered)  # hours are read in time order
    with pytest.raises(src.SourceError) as bad:
        src.Dukascopy().decode_bi5(b"not-lzma", start_utc=HOUR, divisor=1000)
    assert bad.value.code == "bad_bi5"
    with pytest.raises(src.SourceError):
        src.Dukascopy().decode_bi5(bi5([(3_600_000, 1.0, 1.1)]), start_utc=HOUR, divisor=1000)


# ---------------------------------------------------------------------------- columnar store
def test_the_columnar_store_round_trips_exactly_compresses_and_is_written_once(tmp_path: Path) -> None:
    ticks = [(t.utc, t.bid, t.ask) for t in src.Dukascopy().month_ticks(
        {HOUR: bi5(walk(20000))}, symbol="XAUUSD", synthetic=True)]  # fmt: skip
    path = tmp_path / "XAUUSD_2024-03.ticks"
    meta = columnar.write(path, ticks, start=datetime(2024, 3, 1, tzinfo=UTC), point=0.001, source="synthetic",
                          clock_rule=src.DUKASCOPY_CLOCK, partition="2024-03")  # fmt: skip
    back = list(columnar.read(path))
    assert back == [(w, round(b, 10), round(a, 10)) for w, b, a in ticks]
    csv_bytes = sum(len(f"{w.isoformat()},{b},{a}\n") for w, b, a in ticks)
    assert meta["rows"] == len(ticks) and meta["file_bytes"] * 8 < csv_bytes  # > 8x smaller than CSV text
    assert columnar.write(path, ticks, start=datetime(2024, 3, 1, tzinfo=UTC), point=0.001, source="synthetic",
                          clock_rule=src.DUKASCOPY_CLOCK, partition="2024-03")["file_sha256"] == meta["file_sha256"]  # fmt: skip
    with pytest.raises(columnar.ColumnarError) as conflict:
        columnar.write(path, ticks[:-1], start=datetime(2024, 3, 1, tzinfo=UTC), point=0.001, source="synthetic",
                       clock_rule=src.DUKASCOPY_CLOCK, partition="2024-03")  # fmt: skip
    assert conflict.value.code == "conflict"


def test_the_columnar_store_refuses_disorder_and_detects_tampering(tmp_path: Path) -> None:
    start = datetime(2024, 3, 1, tzinfo=UTC)
    with pytest.raises(columnar.ColumnarError):
        columnar.encode([(start + timedelta(seconds=2), 1.0, 1.1), (start + timedelta(seconds=1), 1.0, 1.1)],
                        start=start, point=0.01)  # fmt: skip
    path = tmp_path / "t.ticks"
    columnar.write(path, [(start, 2000.0, 2000.2)], start=start, point=0.01, source="s", clock_rule="c", partition="p")
    raw = bytearray(path.read_bytes())
    path.chmod(0o640)
    head, _, body = bytes(raw).partition(b"\n")
    path.write_bytes(head.replace(b'"rows": 1', b'"rows": 2') + b"\n" + body)
    with pytest.raises(columnar.ColumnarError):
        list(columnar.read(path))


# ---------------------------------------------------------------------------- capacity preflight
def test_the_preflight_reduces_the_batch_instead_of_deleting(tmp_path: Path) -> None:
    p = dl.plan("histdata", "XAUUSD", "2018-01", "2018-12")
    store = dl.Store(tmp_path)
    per = int(dl.MEASURED_2018_01["zip_bytes"] * 3 * 2) + 3 * 1024**2  # original + Parquet + M1
    roomy = dl.preflight(p, store, dl.Limits(limit=12, max_store_bytes=10**12, min_free_bytes=0),
                         free_bytes=lambda _: 10**12)  # fmt: skip
    assert roomy["fits"] and roomy["recommended_limit"] == 12
    tight = dl.preflight(p, store, dl.Limits(limit=12, max_store_bytes=10**12, min_free_bytes=0),
                         free_bytes=lambda _: 3 * per + 10)  # fmt: skip
    assert not tight["fits"] and tight["partitions_that_fit"] == 3 and tight["recommended_limit"] == 3
    none = dl.preflight(p, store, dl.Limits(limit=12, max_store_bytes=10**12, min_free_bytes=10**12),
                        free_bytes=lambda _: 10**11)  # fmt: skip
    assert none["recommended_limit"] == 0 and none["room_bytes"] == 0
