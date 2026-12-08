"""``factory/native_parity.py`` (``techi-native-parity/1``) on SYNTHETIC data only (tests/native_synthetic.py):
exact match, missing bars on either side, an early close, a DST-shifted clock, tolerance breaches, indicator
perturbations, the out-of-sample refusal, determinism and the host command. No broker data is used."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api import cli
from maq_api.factory import mt5_export
from maq_api.factory import native_parity as npar

from . import native_synthetic as syn

HISTORY = syn.history()
M5 = syn.m5_export(HISTORY)


def _report(native: bytes, m5: bytes = M5) -> dict[str, Any]:
    return npar.report(m5, native, syn.RULE)


def _classes(rep: dict[str, Any]) -> dict[str, int]:
    return {k: v["count"] for k, v in rep["candles"]["classes"].items() if v["count"]}


def _edit_row(data: bytes, server: datetime, column: str, delta: float) -> bytes:
    """Add ``delta`` to one column of the native row at ``server`` (a perturbed synthetic file)."""
    names = syn.COLUMNS.split(",")
    lines = data.decode().split("\n")
    stamp = f"{server:%Y.%m.%d %H:%M:%S}"
    for n, line in enumerate(lines):
        if line.startswith(stamp + ","):
            parts = line.split(",")
            k = names.index(column)
            digits = 2 if column in ("open", "high", "low", "close") else 8
            parts[k] = f"{float(parts[k]) + delta:.{digits}f}"
            lines[n] = ",".join(parts)
            return "\n".join(lines).encode()
    raise AssertionError(f"no row {stamp}")


def _in_sample_native(tf: str, after: datetime) -> syn.Bar:
    """A native candle after ``after`` (server) and past the warm-up of every indicator."""
    return next(b for b in syn.native_bars(HISTORY, tf).bars if b.server >= after)


# --------------------------------------------------------------------------- candles: exact
@pytest.mark.parametrize("tf", ["M5", "M15", "H1"])
def test_an_exact_native_export_passes(tf: str) -> None:
    rep = _report(syn.native_export(syn.native_bars(HISTORY, tf)))
    c = rep["candles"]
    assert rep["verdict"] == "PASS" and c["verdict"] == "PASS" and c["reasons"] == []
    assert _classes(rep) == {} and c["compared_complete"] == c["matched_within_tolerance"] > 0
    assert c["alignment"]["best"] == "+0h" and c["alignment"]["matches_by_shift"]["-1h"] == 0
    assert all(s["max"] == 0.0 for s in c["ohlc_points"].values())
    assert (
        c["tick_volume"]["verdict"] == "PASS"
        and c["tick_volume"]["equal"] == c["matched_within_tolerance"]
    )
    assert c["real_volume"].startswith("not comparable")
    assert c["native_warmup_before_m5_window"] > 0 and c["timestamps"]["export_offset_consistent"]
    assert c["reference"]["broker_verified"] is (tf == "M5")
    # the DST switch of 2024-03-10 falls in the window; the daily break holds no bar on either side
    (switch,) = c["dst_switches"]
    assert (
        switch["switch_utc"] == "2024-03-10T00:00:00+00:00" and switch["mismatches_within_72h"] == 0
    )
    assert switch["offset_before_hours"] == 2.0 and switch["offset_after_hours"] == 3.0
    assert c["daily_break"]["by_server_hour"]["00"] == {
        "native": 0,
        "reference_complete": 0,
        "reference_partial": 0,
    }
    ind = rep["indicators"]
    assert ind["verdict"] == "PASS"
    assert all(v["verdict"] == "PASS" and v["compared"] > 0 for v in ind["on_native_bars"].values())


def test_the_report_is_deterministic_and_reads_no_out_of_sample_price() -> None:
    native = syn.native_export(syn.native_bars(HISTORY, "M15"))
    a, b = _report(native), _report(native)
    assert a == b and a["report_sha256"] == npar.sha256(
        {k: v for k, v in a.items() if k != "report_sha256"}
    )
    # every out-of-sample / hold-out price of the M5 file changed: the report is identical
    m5 = mt5_export.parse(M5)
    is_end = a["protocol"]["is_end_index"]
    lines = M5.decode().split("\n")
    first_row = next(i for i, ln in enumerate(lines) if ln and not ln.startswith(("#", "time")))
    for n in range(first_row + is_end, len(lines)):
        if lines[n]:
            p = lines[n].split(",")
            lines[n] = ",".join([p[0], "9999.00", "9999.00", "1.00", "5000.00", *p[5:]])
    changed = "\n".join(lines).encode()
    assert mt5_export.parse(changed).rows == m5.rows
    other = _report(native, changed)
    assert other["candles"] == a["candles"] and other["indicators"] == a["indicators"]
    oos = datetime.fromisoformat(a["protocol"]["oos_from_utc"])
    last = datetime.fromisoformat(a["candles"]["timestamps"]["native_last_utc"])
    assert (
        last + timedelta(minutes=15) <= oos and a["protocol"]["m5_prices_read"] == f"[0, {is_end})"
    )


# --------------------------------------------------------------------------- candles: missing bars
def test_a_missing_m5_bar_is_classified_never_filled() -> None:
    nb = syn.native_bars(HISTORY, "H1")
    target = _in_sample_native("H1", datetime(2024, 3, 12, 10))
    bucket = [b for b in HISTORY if target.server <= b.server < target.server + timedelta(hours=1)]
    gone = max(bucket, key=lambda b: b.high)  # the M5 bar that holds the candle's high
    m5 = syn.m5_export([b for b in HISTORY if b.server != gone.server])
    rep = _report(syn.native_export(nb), m5)
    assert _classes(rep) == {"native_only_partial_m5_differs": 1}
    assert rep["verdict"] == "INVESTIGATE" and rep["candles"]["verdict"] == "INVESTIGATE"
    (m,) = rep["candles"]["mismatches"]
    assert m["server"] == target.server.isoformat() and m["m5_bars"] == 11 and m["needed"] == 12
    assert m["native"]["high"] > m["partial_m5"]["high"]  # reported as found, not repaired
    assert rep["indicators"]["on_aggregated_bars"]["reference_dropped_buckets"] == 1


def test_an_early_close_is_consistent_information_not_a_failure() -> None:
    day = datetime(2024, 3, 13).date()
    early = syn.history(drop=lambda t: t.date() == day and (t.hour, t.minute) >= (21, 30))
    rep = npar.report(
        syn.m5_export(early), syn.native_export(syn.native_bars(early, "H1")), syn.RULE
    )
    assert _classes(rep) == {"native_only_partial_m5_consistent": 1}
    assert rep["verdict"] == "PASS"
    (m,) = rep["candles"]["mismatches"]
    assert m["server"] == "2024-03-13T21:00:00" and m["m5_bars"] == 6 and m["severity"] == "info"


def test_a_missing_native_candle_fails() -> None:
    nb = syn.native_bars(HISTORY, "M15")
    target = _in_sample_native("M15", datetime(2024, 3, 14, 15))
    keep = [i for i, b in enumerate(nb.bars) if b.server != target.server]
    cut = syn.Native(
        [nb.bars[i] for i in keep], {k: [v[i] for i in keep] for k, v in nb.mt5.items()}, "M15"
    )
    rep = _report(syn.native_export(cut))
    assert _classes(rep) == {"aggregated_only": 1} and rep["verdict"] == "FAIL"
    assert rep["candles"]["mismatches"][0]["server"] == target.server.isoformat()


def test_a_native_candle_without_any_m5_bar_is_investigated() -> None:
    day = datetime(2024, 3, 15).date()
    m5 = syn.m5_export([b for b in HISTORY if not (b.server.date() == day and b.server.hour == 14)])
    rep = _report(syn.native_export(syn.native_bars(HISTORY, "H1")), m5)
    assert _classes(rep) == {"native_only_no_m5": 1} and rep["verdict"] == "INVESTIGATE"


# --------------------------------------------------------------------------- candles: DST, tolerance
def test_a_clock_that_ignores_dst_is_detected_as_a_time_shift() -> None:
    nb = syn.native_bars(HISTORY, "M15")
    rep = _report(syn.native_export(nb, times=syn.fixed_plus2_labels(nb)))
    classes = _classes(rep)
    assert rep["verdict"] == "FAIL" and set(classes) == {"time_shift_+1h"}
    assert rep["candles"]["alignment"]["matches_by_shift"]["+1h"] == classes["time_shift_+1h"] > 0
    # only the candles after the switch moved; before it the clock was right
    switch = datetime.fromisoformat(rep["candles"]["dst_switches"][0]["switch_utc"])
    assert all(
        datetime.fromisoformat(m["utc"]) >= switch - timedelta(hours=1)
        for m in rep["candles"]["mismatches"]
    )


def test_one_point_is_tolerated_and_two_points_fail() -> None:
    nb = syn.native_bars(HISTORY, "M15")
    target = _in_sample_native("M15", datetime(2024, 3, 12, 9))
    data = syn.native_export(nb)
    ok = _report(_edit_row(data, target.server, "close", 0.01))
    assert ok["verdict"] == "PASS" and ok["candles"]["ohlc_points"]["close"][
        "max"
    ] == pytest.approx(1.0)
    bad = _report(_edit_row(data, target.server, "close", 0.02))
    assert _classes(bad) == {"ohlc_beyond_tolerance": 1} and bad["verdict"] == "FAIL"
    (m,) = bad["candles"]["mismatches"]
    assert (
        m["diff_points"]["close"] == pytest.approx(2.0) and m["server"] == target.server.isoformat()
    )
    assert bad["candles"]["ohlc_points"]["close"]["over_tolerance"] == 1


def test_a_tick_volume_difference_is_investigated_separately() -> None:
    nb = syn.native_bars(HISTORY, "H1")
    target = _in_sample_native("H1", datetime(2024, 3, 12, 9))
    lines = syn.native_export(nb).decode().split("\n")
    for n, ln in enumerate(lines):
        if ln.startswith(f"{target.server:%Y.%m.%d %H:%M:%S},"):
            p = ln.split(",")
            p[5] = str(int(p[5]) + 3)
            lines[n] = ",".join(p)
    rep = _report("\n".join(lines).encode())
    tv = rep["candles"]["tick_volume"]
    assert tv["verdict"] == "INVESTIGATE" and tv["compared"] - tv["equal"] == 1
    assert rep["candles"]["verdict"] == "PASS" and rep["verdict"] == "INVESTIGATE"


# --------------------------------------------------------------------------- indicators
def test_indicator_perturbations_are_found_with_their_rows() -> None:
    nb = syn.native_bars(HISTORY, "M15")
    target = _in_sample_native("M15", datetime(2024, 3, 13, 12))
    data = syn.native_export(nb)
    ema = _report(_edit_row(data, target.server, "mt5_ema20", 0.02))["indicators"]
    assert ema["verdict"] == "FAIL" and ema["on_native_bars"]["ema20"]["verdict"] == "FAIL"
    worst = ema["on_native_bars"]["ema20"]["worst_rows"][0]
    assert worst["server"] == target.server.isoformat() and worst["abs_diff"] == pytest.approx(
        0.02, abs=1e-6
    )
    assert ema["on_native_bars"]["ema20"]["over_tolerance"] == 1
    assert ema["on_native_bars"]["ema50"]["verdict"] == "PASS"
    rsi = _report(_edit_row(data, target.server, "mt5_rsi14", 0.05))["indicators"]
    assert rsi["verdict"] == "PASS" and rsi["on_native_bars"]["rsi14"]["max"] == pytest.approx(
        0.05, abs=1e-3
    )
    atr = _report(_edit_row(data, target.server, "mt5_atr14", 0.05))["indicators"]
    assert atr["on_native_bars"]["atr14"]["verdict"] == "DOCUMENTED" and atr["verdict"] == "PASS"
    # the same rule as the registered C-01..C-03 evidence
    native = mt5_export.parse(
        _edit_row(data, target.server, "mt5_ema20", 0.02), formats=mt5_export.FORMATS
    )
    assert mt5_export.indicator_evidence(native)["ema20"]["verdict"] == "FAIL"


def test_a_short_warm_up_cannot_pass_the_native_indicators() -> None:
    nb = syn.native_bars(HISTORY, "H1")
    short = syn.Native(nb.bars[-300:], {k: v[-300:] for k, v in nb.mt5.items()}, "H1")
    ind = _report(syn.native_export(short))["indicators"]
    assert ind["on_native_bars"]["ema50"]["compared"] == 0 and ind["verdict"] == "FAIL"
    assert ind["on_aggregated_bars"]["ema50"]["verdict"] == "NOT_COMPARED"


def test_values_before_the_warm_up_are_never_compared() -> None:
    nb = syn.native_bars(HISTORY, "M15")
    first = nb.bars[100].server  # index 100 < ready_from(ema, 50) = 499
    rep = _report(_edit_row(syn.native_export(nb), first, "mt5_ema50", 5.0))
    assert rep["indicators"]["on_native_bars"]["ema50"]["verdict"] == "PASS"


# --------------------------------------------------------------------------- refusals
def test_a_native_export_reaching_the_out_of_sample_window_is_refused() -> None:
    with pytest.raises(npar.ParityError, match="out-of-sample start"):
        _report(syn.native_export(syn.native_bars(HISTORY, "H1", extra=1)))


def test_another_server_or_an_unknown_rule_is_refused() -> None:
    native = syn.native_export(syn.native_bars(HISTORY, "M15"), server="Other-Demo")
    with pytest.raises(npar.ParityError, match="server differs"):
        _report(native)
    with pytest.raises(npar.ParityError, match="unknown time-zone rule"):
        npar.report(M5, syn.native_export(syn.native_bars(HISTORY, "M15")), "gmt_plus_2_guess")
    with pytest.raises(mt5_export.ExportError, match="native-parity"):
        npar.report(syn.native_export(syn.native_bars(HISTORY, "M5")), M5, syn.RULE)


def test_a_forming_candle_and_a_wrong_export_offset_are_flagged() -> None:
    nb = syn.native_bars(HISTORY, "M15")
    last = nb.bars[-1].server
    forming = _report(
        syn.native_export(nb, exported_server=f"{last + timedelta(minutes=5):%Y.%m.%d %H:%M:%S}")
    )
    assert _classes(forming) == {"forming_bar": 1} and forming["verdict"] == "FAIL"
    offset = _report(syn.native_export(nb, offset=3 * 3600))  # the rule says +2 h on 2026-11-23
    assert offset["candles"]["verdict"] == "INVESTIGATE"
    assert not offset["candles"]["timestamps"]["export_offset_consistent"]


# --------------------------------------------------------------------------- host command
def test_the_host_command_writes_the_report_and_checks_the_hashes(
    tmp_path: Path, capsys: Any
) -> None:
    m5_file, native_file, out = (
        tmp_path / "m5.csv",
        tmp_path / "native.csv",
        tmp_path / "report.json",
    )
    m5_file.write_bytes(M5)
    native = syn.native_export(syn.native_bars(HISTORY, "H1"))
    native_file.write_bytes(native)
    sha = mt5_export.parse(native, formats=mt5_export.FORMATS).sha256
    argv = ["factory", "native-parity", "--m5-file", str(m5_file), "--native-file", str(native_file),
            "--rule", syn.RULE, "--native-sha256", sha, "--out", str(out)]  # fmt: skip
    assert cli.main(argv) == 0
    printed = json.loads(capsys.readouterr().out)
    full = json.loads(out.read_text())
    assert printed["verdict"] == "PASS" and printed["report_sha256"] == full["report_sha256"]
    assert full == npar.report(M5, native, syn.RULE)
    assert cli.main([*argv[:-2], "--native-sha256", "0" * 64]) == 2
    assert "sha256" in capsys.readouterr().err
    bad = tmp_path / "bad.csv"
    bad.write_bytes(
        _edit_row(native, syn.native_bars(HISTORY, "H1").bars[600].server, "close", 0.5)
    )
    assert cli.main(["factory", "native-parity", "--m5-file", str(m5_file), "--native-file", str(bad),
                     "--rule", syn.RULE]) == 1  # fmt: skip
    assert (
        cli.main(["factory", "native-parity", "--m5-file", str(m5_file), "--rule", syn.RULE]) == 2
    )


# --- the operator's TechiMultiTimeframeExport (format-1 columns, native IS-only header; 2026-11-25)
def _as_format1(
    data: bytes,
    *,
    drop: tuple[str, ...] = (),
    extra: dict[str, str] | None = None,
    row_count: int | None = None,
    end_shift: timedelta = timedelta(0),
) -> bytes:
    """Re-label a synthetic native file the way the operator's exporter writes it."""
    lines = data.decode().splitlines()
    meta = [ln for ln in lines if ln.startswith("#")]
    body = [ln for ln in lines if not ln.startswith("#")]
    rows = [ln for ln in body[1:] if ln.strip()]
    last = datetime.strptime(rows[-1].split(",")[0], "%Y.%m.%d %H:%M:%S")
    tf = next(m for m in meta if m.startswith("# timeframe=")).split("=", 1)[1]
    step = timedelta(minutes=mt5_export.TIMEFRAME_MINUTES[tf])
    keep = [
        m
        for m in meta
        if not m.startswith(("# format=", "# rows=", "# forming_bar_excluded=", "# exporter="))
    ]
    head = {
        "format": "techi-mt5-export/1",
        "data_source": "native_mt5_bars",
        "research_scope": "IS_ONLY",
        "end_exclusive": f"{last + step + end_shift:%Y.%m.%d %H:%M:%S}",
        "row_count": str(len(rows) if row_count is None else row_count),
        "exporter": "TechiMultiTimeframeExport 1.00 (SYNTHETIC TEST FIXTURE)",
        **(extra or {}),
    }
    out = [f"# {k}={v}" for k, v in head.items() if k not in drop] + keep + body
    return ("\n".join(out) + "\n").encode()


@pytest.mark.parametrize("tf", ["M15", "H1"])
def test_the_operators_format1_native_export_is_accepted_and_passes(tf: str) -> None:
    rep = _report(_as_format1(syn.native_export(syn.native_bars(HISTORY, tf))))
    assert rep["verdict"] == "PASS" and rep["candles"]["verdict"] == "PASS"
    assert all(v["verdict"] == "PASS" for v in rep["indicators"]["on_native_bars"].values())


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"drop": ("data_source",)}, "data_source=native_mt5_bars"),
        ({"extra": {"research_scope": "FULL"}}, "research_scope=IS_ONLY"),
        ({"drop": ("end_exclusive",)}, "end_exclusive"),
        ({"row_count": 3}, "row_count 3"),
        ({"end_shift": timedelta(minutes=-1)}, "forming bar"),
    ],
)
def test_a_format1_file_without_the_native_is_only_header_is_refused(
    kwargs: dict[str, Any], message: str
) -> None:
    data = _as_format1(syn.native_export(syn.native_bars(HISTORY, "M15")), **kwargs)
    with pytest.raises(npar.ParityError, match=message):
        npar.load(syn.m5_export(HISTORY), data)


# --------------------------------------------------------------------------- WA-1 design R (techi-aggregate/2)
@pytest.mark.parametrize("tf", ["M15", "H1"])
def test_native_parity_is_unchanged_and_aggregate_v2_matches_its_reference_candles(tf: str) -> None:
    """Acceptance 10: the parity reference stays ``techi-aggregate/1``; the complete buckets of
    ``techi-aggregate/2`` equal it, and its partial buckets equal the parity tool's classification candles."""
    from maq_api.factory import timeframes

    target = _in_sample_native("H1", datetime(2024, 3, 12, 10))
    bucket = [b for b in HISTORY if target.server <= b.server < target.server + timedelta(hours=1)]
    m5_data = syn.m5_export(
        [b for b in HISTORY if b.server not in (bucket[4].server, bucket[5].server)]
    )
    rep = _report(syn.native_export(syn.native_bars(HISTORY, tf)), m5_data)
    assert rep["candles"]["reference"]["method"] == timeframes.METHOD == "techi-aggregate/1"
    m5 = mt5_export.parse(m5_data)
    win = npar.window(m5, syn.RULE)
    refs, boundary, provenance = npar.reference(m5, syn.RULE, tf, win)
    assert provenance is not None and provenance["method"] == timeframes.METHOD
    src = timeframes.source_bars(m5, syn.RULE)
    v1 = timeframes.aggregate(src, tf, dataset_sha256=m5.sha256, rule=syn.RULE, end=win.is_end)
    v2 = timeframes.aggregate(src, tf, dataset_sha256=m5.sha256, rule=syn.RULE, end=win.is_end,
                              method=timeframes.METHOD_V2)  # fmt: skip
    assert [b for b in v2.bars if not b.partial] == v1.bars
    assert (
        v2.provenance["complete_bars_sha256"]
        == v1.provenance["bars_sha256"]
        == provenance["bars_sha256"]
    )
    partial = [b for b in v2.bars if b.partial]
    assert partial
    for b in v2.bars:
        ref = refs[b.time]
        assert (ref.open, ref.high, ref.low, ref.close, ref.spread_points) == (
            b.open, b.high, b.low, b.close, b.spread_points)  # fmt: skip
        assert ref.m5_bars == b.source_bars and (ref.m5_bars < ref.needed) is b.partial
    assert not ({b.time for b in v2.bars} & boundary)
