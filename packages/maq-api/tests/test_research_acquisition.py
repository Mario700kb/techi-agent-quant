"""A6 third-party tick acquisition: plan, resumable download, quality, derived bars, register compatibility and the
cost guards (SYNTHETIC files and a fake transport only: no network, no hold-out)."""

from __future__ import annotations

import io
import json
import lzma
import struct
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from maq_api.factory import mt5_export
from maq_api.research import datasets
from maq_api.research.acquisition import downloader as dl
from maq_api.research.acquisition import sources as src
from maq_api.research.acquisition import ticks as tk
from maq_api.services import research_costs as costs
from maq_api.services import research_datasets as dsets
from tests.auth_support import PASSWORD, fresh_code

API = "/api/v1/research"
ROOT = Path(__file__).resolve().parents[3]


def histdata_zip(year: int, month: int, *, spread: Callable[[int], float] = lambda i: 0.35, n: int = 600,
                 shuffle: bool = False, dup: bool = False) -> bytes:  # fmt: skip
    """A synthetic HistData month: fixed-EST ticks every 7 s from the 2nd of the month."""
    start = datetime(year, month, 2, 3, 0)
    rows = []
    for i in range(n):
        t = start + timedelta(seconds=7 * i)
        bid = 1300 + (i % 50) / 10
        rows.append(
            f"{t:%Y%m%d %H%M%S}{t.microsecond // 1000:03d},{bid:.6f},{bid + spread(i):.6f},0"
        )
    if dup:
        rows.insert(10, rows[9])
    if shuffle:
        rows[20], rows[21] = rows[21], rows[20]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"DAT_ASCII_XAUUSD_T_{year}{month:02d}.csv", "\n".join(rows) + "\n")
        z.writestr(
            f"DAT_ASCII_XAUUSD_T_{year}{month:02d}.txt", "HistData.com (c) 2012\nsynthetic\n"
        )
    return buf.getvalue()


class FakeHistData:
    """The month page (with the download form) and get.php; records every request."""

    def __init__(self, files: dict[str, bytes], fail: dict[str, list[int]] | None = None) -> None:
        self.files, self.fail, self.calls = files, fail or {}, []  # type: ignore[var-annotated]

    def __call__(self, method: str, url: str, *, data: dict[str, str] | None = None,
                 headers: dict[str, str] | None = None) -> src.HttpResponse:  # fmt: skip
        self.calls.append((method, url))
        if method == "GET":
            y, m = url.rstrip("/").split("/")[-2:]
            ym = f"{y}{int(m):02d}"
            page = (f'<form id="file_down" method="POST" action="/get.php"><input type="hidden" name="tk" id="tk" '
                    f'value="abc123" /><input type="hidden" name="date" value="{y}" /><input type="hidden" '
                    f'name="datemonth" value="{ym}" /><input type="hidden" name="platform" value="ASCII" />'
                    f'<input type="hidden" name="timeframe" value="T" /><input type="hidden" name="fxpair" '
                    f'value="XAUUSD" /></form>')  # fmt: skip
            return src.HttpResponse(200, {}, page.encode())
        assert data is not None and data["tk"] == "abc123" and headers and headers.get("Referer")
        ym = data["datemonth"]
        if self.fail.get(ym):
            return src.HttpResponse(self.fail[ym].pop(0), {}, b"busy")
        return src.HttpResponse(200, {"content-disposition": f"attachment; filename=HISTDATA_COM_ASCII_XAUUSD_T{ym}.zip"},
                                self.files[ym])  # fmt: skip


def lots_free(_: Path) -> int:
    return 10**13


def run(store: Path, transport: Any, first: str, last: str, **limits: Any) -> dict[str, Any]:
    return dl.run(dl.plan("histdata", "XAUUSD", first, last), dl.Store(store), transport,
                  dl.Limits(**{"pause_seconds": 0, **limits}), sleep=lambda s: None, free_bytes=lots_free)  # fmt: skip


# ---------------------------------------------------------------------------- sources and plan
def test_dukascopy_is_blocked_and_the_holdout_is_refused_before_any_request() -> None:
    assert (
        src.SOURCES["dukascopy"]["status"] == "blocked"
        and src.SOURCES["histdata"]["status"] == "available"
    )
    with pytest.raises(dl.AcquisitionRefused) as blocked:
        dl.plan("dukascopy", "XAUUSD", "2018-01", "2018-01")
    assert blocked.value.code == "source_blocked"
    with pytest.raises(src.SourceError):
        src.Dukascopy().fetch()
    with pytest.raises(dl.AcquisitionRefused) as late:
        dl.plan("histdata", "XAUUSD", "2026-06", "2026-08")
    assert late.value.code == "holdout_refused"
    assert dl.plan("histdata", "XAUUSD", "2018-11", "2019-02").partitions == [
        "2018-11",
        "2018-12",
        "2019-01",
        "2019-02",
    ]


def test_the_dukascopy_decoder_reads_licensed_bi5_files() -> None:
    raw = b"".join(struct.pack(">IIIff", ms, 1302820, 1302340, 1.0, 2.0) for ms in (0, 1500))
    ticks = src.Dukascopy().decode_bi5(lzma.compress(raw, format=lzma.FORMAT_ALONE),
                                       start_utc=datetime(2018, 1, 2, tzinfo=UTC), divisor=1000)  # fmt: skip
    assert ticks[1] == (datetime(2018, 1, 2, 0, 0, 1, 500000, tzinfo=UTC), 1302.34, 1302.82)
    with pytest.raises(src.SourceError):
        src.Dukascopy().decode_bi5(b"", start_utc=datetime(2018, 1, 2, tzinfo=UTC), divisor=0)


# ---------------------------------------------------------------------------- download, resume, limits
def test_a_partition_is_downloaded_once_verified_and_resumed(tmp_path: Path) -> None:
    fake = FakeHistData({"201801": histdata_zip(2018, 1)})
    out = run(tmp_path, fake, "2018-01", "2018-01")
    assert (
        out["fetched"] == 1 and out["results"][0]["state"] == "verified" and out["stopped"] is None
    )
    st = dl.Store(tmp_path).state("histdata", "XAUUSD", "2018-01")
    folder = tmp_path / "histdata" / "XAUUSD" / "2018-01"
    original = (folder / "original" / "HISTDATA_COM_ASCII_XAUUSD_T201801.zip").read_bytes()
    assert (
        st["original"]["sha256"] == sha256(original).hexdigest()
        and "tk" not in st["original"]["url"]
    )
    assert (
        st["quality"]["ticks"] == 600
        and st["quality"]["outside_partition"] == 0
        and st["quality"]["ok"]
    )
    assert (
        st["quality"]["spread_points"]["varies"] is False
    )  # constant 0.35: a markup, never an observed spread
    assert st["provenance"]["evaluation"]["status"] == "available"
    assert len((folder / "events.jsonl").read_text().splitlines()) == 2
    calls = len(fake.calls)
    again = run(tmp_path, fake, "2018-01", "2018-01")
    assert (
        again["results"][0].get("skipped") and len(fake.calls) == calls
    )  # resumable: no second request
    with pytest.raises(dl.AcquisitionRefused) as conflict:
        dl.Store(tmp_path).write_once(
            folder / "original" / "HISTDATA_COM_ASCII_XAUUSD_T201801.zip", b"other"
        )
    assert conflict.value.code == "original_conflict"


def test_rate_limits_stop_the_run_and_errors_retry_with_backoff(tmp_path: Path) -> None:
    fake = FakeHistData({"201801": histdata_zip(2018, 1), "201802": histdata_zip(2018, 2)},
                        fail={"201801": [503, 502], "201802": [429]})  # fmt: skip
    out = run(tmp_path, fake, "2018-01", "2018-02", limit=5)
    assert out["results"][0]["state"] == "verified"  # two 5xx, then success on the third attempt
    assert out["stopped"].startswith("rate_limited")
    assert dl.Store(tmp_path).state("histdata", "XAUUSD", "2018-02")["state"] == "rate_limited"
    resumed = run(tmp_path, fake, "2018-01", "2018-02", limit=5)
    assert [r["state"] for r in resumed["results"]] == ["verified", "verified"]


def test_the_run_limit_storage_limits_and_duplicates(tmp_path: Path) -> None:
    same = histdata_zip(2018, 3)
    fake = FakeHistData({"201803": same, "201804": same, "201805": histdata_zip(2018, 5)})
    out = run(tmp_path, fake, "2018-03", "2018-05", limit=2)
    assert [r["state"] for r in out["results"]] == ["verified", "duplicate", "planned"]
    assert out["results"][1]["of"] == "2018-03" and out["results"][2]["deferred"] == "limit"
    tight = dl.run(dl.plan("histdata", "XAUUSD", "2018-05", "2018-05"), dl.Store(tmp_path), fake,
                   dl.Limits(limit=1, max_store_bytes=10), sleep=lambda s: None, free_bytes=lots_free)  # fmt: skip
    assert tight["stopped"].startswith("storage_limit") and tight["fetched"] == 0
    low_disk = dl.run(dl.plan("histdata", "XAUUSD", "2018-05", "2018-05"), dl.Store(tmp_path), fake, dl.Limits(),
                      sleep=lambda s: None, free_bytes=lambda _: 1024)  # fmt: skip
    assert low_disk["stopped"].startswith("storage_limit")


# ---------------------------------------------------------------------------- quality and derived bars
def test_quality_counts_duplicates_and_refuses_out_of_order_ticks() -> None:
    hd = src.HistData()
    start, end = hd.window(2018, 1)
    assert start == datetime(
        2018, 1, 1, 5, tzinfo=UTC
    )  # the source file's own month (New York, winter)
    assert hd.window(2019, 4)[0] == datetime(2019, 4, 1, 4, tzinfo=UTC)  # UTC-4 in EU summer time
    q, bars = tk.assess(hd.ticks(histdata_zip(2018, 1, dup=True)), start=start, end=end, point=0.01)
    assert q["exact_duplicates"] == 1 and q["ok"] is False and q["derivable"] and bars
    q2, bars2 = tk.assess(
        hd.ticks(histdata_zip(2018, 1, shuffle=True)), start=start, end=end, point=0.01
    )
    assert q2["non_increasing"] == 1 and q2["derivable"] is False and bars2 == []
    q3, _ = tk.assess(hd.ticks(histdata_zip(2018, 1, spread=lambda i: 0.2 + (i % 7) / 10)), start=start, end=end,
                      point=0.01)  # fmt: skip
    assert q3["spread_points"]["varies"] is True


def test_derived_bars_go_through_the_register_but_never_the_runner(tmp_path: Path) -> None:
    run(tmp_path, FakeHistData({"201801": histdata_zip(2018, 1)}), "2018-01", "2018-01")
    st = dl.Store(tmp_path).state("histdata", "XAUUSD", "2018-01")
    data = (
        tmp_path / "histdata" / "XAUUSD" / "2018-01" / "derived" / st["derived"]["filename"]
    ).read_bytes()
    m = datasets.build(data, source="histdata", provenance="test")
    assert (
        m["source_kind"] == "third_party"
        and m["derived_from"]["source_sha256"] == st["original"]["sha256"]
    )
    assert (
        m["time"]["status"] == "RULE_NORMALIZED_UNCONFIRMED"
        and m["classification"]["proposed_class"] == "U"
    )
    assert "not representative of IC Markets" in m["prices"]["execution_costs"]
    confirmed = datasets.build(
        data, source="histdata", provenance="test", timezone_rule="fixed_utc"
    )
    assert confirmed["classification"]["proposed_class"] in ("D", "V")  # the registered (reserved) span class
    assert confirmed["classification"]["operator_decision_required"] is True
    with pytest.raises(datasets.DatasetRefused):
        datasets.build(data, source="histdata", provenance="test", timezone_rule="fixed_+02")
    with pytest.raises(mt5_export.ExportError):
        mt5_export.parse(data)  # the research engine runner stays format 1 (DEMO MT5 exports) only
    with pytest.raises(mt5_export.ExportError):
        mt5_export.parse(data.replace(b"# source_kind=third_party\n", b"# source_kind=third_party\n# account_kind=demo\n"),
                         formats=(mt5_export.FORMAT_THIRD_PARTY,))  # fmt: skip


# ---------------------------------------------------------------------------- clock rule (techi-histdata-clock/1)
def zip_rows(year: int, month: int, rows: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"DAT_ASCII_XAUUSD_T_{year}{month:02d}.csv", "\n".join(rows) + "\n")
    return buf.getvalue()


def row(t: datetime, bid: float, spread: float = 0.3) -> str:
    return f"{t:%Y%m%d %H%M%S}{t.microsecond // 1000:03d},{bid:.6f},{bid + spread:.6f},0"


@pytest.mark.parametrize(("local", "utc", "status", "segment"), [
    (datetime(2018, 1, 15, 12), datetime(2018, 1, 15, 17), "ok", "new_york"),
    (datetime(2018, 3, 15, 12), datetime(2018, 3, 15, 16), "ok", "new_york"),  # US-only summer week: EDT
    (datetime(2018, 7, 10, 12), datetime(2018, 7, 10, 16), "ok", "new_york"),
    (datetime(2018, 3, 11, 2, 30), None, "nonexistent", "new_york"),
    (datetime(2018, 11, 4, 1, 30), None, "ambiguous", "new_york"),
    (datetime(2019, 3, 15, 12), datetime(2019, 3, 15, 17), "ok", "est_eu"),  # US-only week: still UTC-5
    (datetime(2019, 7, 10, 12), datetime(2019, 7, 10, 16), "ok", "est_eu"),
    (datetime(2019, 11, 1, 8, 30), datetime(2019, 11, 1, 13, 30), "ok", "est_eu"),  # NFP at 07:30 source = 08:30 NY
    (datetime(2019, 3, 30, 20, 30), None, "nonexistent", "est_eu"),  # EU switch: market closed
    (datetime(2019, 10, 26, 20, 30), None, "ambiguous", "est_eu"),
])  # fmt: skip
def test_clock_rule_converts_from_evidence_and_flags_impossible_times(
    local: datetime, utc: datetime | None, status: str, segment: str
) -> None:
    from maq_api.research.acquisition import clock

    got, st, seg = clock.to_utc(local)
    assert (got, st, seg) == ((utc.replace(tzinfo=UTC) if utc else None), status, segment)


def test_exact_duplicate_hour_is_marked_and_kept_out_of_bars_only() -> None:
    """The October pattern: 17:00..19:59:59 source, then the 19:00 hour again, identical, then 20:00 onwards."""
    hd = src.HistData()
    base = datetime(2019, 10, 27, 17, 0)
    first = [
        row(base + timedelta(seconds=30 * i), 1500 + i / 100) for i in range(360)
    ]  # 17:00..19:59:30
    copy = first[240:]  # the 19:00 hour, field for field
    later = [
        row(datetime(2019, 10, 27, 20, 0) + timedelta(seconds=30 * i), 1510 + i / 100)
        for i in range(10)
    ]
    data = zip_rows(2019, 10, first + copy + later)
    ticks = list(hd.ticks(data))
    dup = [t for t in ticks if t.status == "duplicate_block"]
    assert (
        len(dup) == 120
        and dup[0].row == 361
        and dup[0].duplicate_of == 241
        and dup[-1].duplicate_of == 360
    )
    assert [t.row for t in ticks] == list(range(1, 491))  # original order, nothing dropped
    start, end = hd.window(2019, 10)
    q, bars = tk.assess(iter(ticks), start=start, end=end, point=0.01)
    assert (
        q["derivable"]
        and q["non_increasing"] == 0
        and q["timestamps"]["duplicate_block_rows"] == 120
    )
    ex = q["timestamps"]["exceptions"][0]
    assert (
        ex["first_row"],
        ex["last_row"],
        ex["duplicate_of_first_row"],
        ex["duplicate_of_last_row"],
    ) == (361, 480, 241, 360)
    assert sum(b.ticks for b in bars) == 370  # the copy is not counted twice
    assert bars[0].minute == datetime(
        2019, 10, 27, 22, 0, tzinfo=UTC
    )  # 17:00 source, UTC-5 after the EU switch


def test_inexact_copy_or_impossible_time_quarantines_the_partition() -> None:
    hd = src.HistData()
    base = datetime(2019, 10, 27, 17, 0)
    first = [row(base + timedelta(seconds=30 * i), 1500 + i / 100) for i in range(360)]
    altered = first[240:]
    altered[5] = row(
        base + timedelta(seconds=30 * 245), 1499.0
    )  # one price differs: not an exact copy
    start, end = hd.window(2019, 10)
    q, bars = tk.assess(
        hd.ticks(zip_rows(2019, 10, first + altered)), start=start, end=end, point=0.01
    )
    assert q["timestamps"]["quarantined"] and q["derivable"] is False and bars == []
    assert q["timestamps"]["status"]["out_of_order"] >= 1
    impossible = [row(datetime(2019, 10, 26, 20, 30), 1500.0), *first]
    q2, _ = tk.assess(hd.ticks(zip_rows(2019, 10, impossible)), start=start, end=end, point=0.01)
    assert q2["timestamps"]["status"]["ambiguous"] == 1 and q2["derivable"] is False


def test_intraday_outages_make_a_partition_incomplete_but_not_the_daily_break() -> None:
    hd = src.HistData()
    rows_ = []
    for day in range(
        2, 6
    ):  # Tue..Fri 2023-05-02..05: ticks 00:00-16:59 and 18:00-23:59 (break kept)
        for minute in [m for m in range(0, 24 * 60, 5) if not 17 * 60 <= m < 18 * 60]:
            rows_.append(row(datetime(2023, 5, day) + timedelta(minutes=minute), 2000.0))
    start, end = hd.window(2023, 5)
    complete, _ = tk.assess(hd.ticks(zip_rows(2023, 5, rows_)), start=start, end=end, point=0.01)
    assert (
        complete["coverage"]["status"] == "complete" and complete["coverage"]["outage_hours"] == 0
    )
    holed = [r for r in rows_ if not ("0600" <= r[9:13] < "1500")]  # 9 h missing each day
    q, _ = tk.assess(hd.ticks(zip_rows(2023, 5, holed)), start=start, end=end, point=0.01)
    assert q["coverage"]["status"] == "incomplete" and q["ok"] is False and q["derivable"]


def test_reverify_rederives_from_stored_originals_and_archives_the_old_manifest(
    tmp_path: Path,
) -> None:
    run(tmp_path, FakeHistData({"201807": histdata_zip(2018, 7)}), "2018-07", "2018-07")
    store = dl.Store(tmp_path)
    st = store.state("histdata", "XAUUSD", "2018-07")
    st["derived"]["clock_rule"] = "older-rule"  # as if derived under a superseded rule
    store.save(st)
    fake = FakeHistData({})
    out = dl.reverify(dl.plan("histdata", "XAUUSD", "2018-07", "2018-07"), store)
    assert out["results"][0]["state"] == "verified" and fake.calls == []
    folder = tmp_path / "histdata" / "XAUUSD" / "2018-07"
    assert list((folder / "history").glob("partition-*.json"))
    st = store.state("histdata", "XAUUSD", "2018-07")
    assert st["derived"]["clock_rule"] == "techi-histdata-clock/1"
    data = (folder / "derived" / st["derived"]["filename"]).read_bytes()
    assert (
        b"# time_basis=utc_rule_normalized" in data
        and b"# clock_rule=techi-histdata-clock/1" in data
    )
    assert (
        b"2018.07.02 07:00:00" in data
    )  # 03:00 EDT source = 07:00 UTC (the old fixed-EST rule said 08:00)
    stale = store.state("histdata", "XAUUSD", "2018-07")
    stale["derived"]["clock_rule"] = "older-rule"
    store.save(stale)
    again = run(
        tmp_path, fake, "2018-07", "2018-07"
    )  # a stale rule is re-derived, never downloaded again
    assert again["results"][0].get("resumed") and fake.calls == []


# ---------------------------------------------------------------------------- cost guards (OD-33) and the API
def reauth(client: TestClient) -> dict[str, str]:
    return {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]


def _profile(
    component: dict[str, Any], *, commission: dict[str, Any] | None = None
) -> dict[str, Any]:
    na = {"value": None, "basis": "unavailable"}
    return {"name": "IC Raw (historical)", "account": {"broker": "IC Markets", "server": "ICMarketsSC-Demo", "type": "raw"},
            "spread_by_session": {"london": component},
            "components": {"commission_per_lot_round_turn": commission or na, "slippage_points": na, "latency_ms": na,
                           "swap_long_points": na, "swap_short_points": na}}  # fmt: skip


def test_third_party_and_operational_evidence_are_never_cost_sources(
    make_client: Any, tmp_path: Path
) -> None:
    store = tmp_path / "acq"
    run(store, FakeHistData({"201801": histdata_zip(2018, 1)}), "2018-01", "2018-01")
    client: TestClient = make_client(research_acquisition_dir=store)
    st = dl.Store(store).state("histdata", "XAUUSD", "2018-01")
    view = client.get(f"{API}/acquisition").json()
    assert view["partitions"][0]["import"]["status"] == "not_registered"
    assert (
        view["sources"]["dukascopy"]["status"] == "blocked"
        and view["estimate_2018_2023"]["months"] == 72
    )
    data = (
        store / "histdata" / "XAUUSD" / "2018-01" / "derived" / st["derived"]["filename"]
    ).read_bytes()
    from sqlalchemy import select

    from maq_api.db.models import Operator

    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        actor = db.scalars(select(Operator.id).where(Operator.username == "operator")).one()
        dsets.register(db, str(actor), datasets.build(data, source="histdata", provenance="test"))
    assert (
        client.get(f"{API}/acquisition").json()["partitions"][0]["import"]["status"] == "registered"
    )
    for source in (
        st["derived"]["sha256"],
        st["original"]["sha256"],
        *costs.OPERATIONAL_ONLY_SHA256,
    ):
        observed = {
            "value": 35,
            "unit": "points",
            "basis": "observed",
            "source": source,
            "period": "2018-01",
        }
        refused = client.post(f"{API}/cost-profiles", json={**_profile(observed), **reauth(client)})
        assert refused.status_code == 422, refused.text
    zero = {
        "value": 0,
        "unit": "USD",
        "basis": "modeled",
        "assumption": "no commission seen on the statement",
    }
    refused = client.post(f"{API}/cost-profiles", json={**_profile({"value": None, "basis": "unavailable"},
                                                                   commission=zero), **reauth(client)})  # fmt: skip
    assert refused.status_code == 422 and "never assumed" in refused.text


def test_the_od33_baseline_is_pinned_and_restricted() -> None:
    path = ROOT / costs.OPERATIONAL_ONLY_EVIDENCE
    assert sha256(path.read_bytes()).hexdigest() in costs.OPERATIONAL_ONLY_SHA256
    body = json.loads(path.read_text())
    assert body["interpretation"]["commission"].startswith("UNVERIFIED")
    assert (
        body["restrictions"]["research_datasets"] == "excluded"
        and body["restrictions"]["ai_learning"] == "excluded"
    )


def test_the_acquisition_job_is_separate_from_the_isolated_validator() -> None:
    acquire = yaml.safe_load((ROOT / "compose.research-acquire.yaml").read_text())["services"][
        "research-acquire"
    ]
    validator = yaml.safe_load((ROOT / "compose.research-validator.yaml").read_text())["services"][
        "research-validator"
    ]
    assert validator["network_mode"] == "none" and "network_mode" not in acquire
    assert acquire["read_only"] and acquire["cap_drop"] == ["ALL"] and "secrets" not in acquire
    assert "environment" not in acquire  # no database URL, no key, no token
    assert [v["target"] for v in acquire["volumes"]] == ["/store"]
