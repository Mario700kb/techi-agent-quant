"""The versioned MT5 export reader: ``techi-mt5-export/1`` unchanged, ``techi-mt5-export/2`` (native
parity exports of tools/mt5/TechiNativeExport.mq5) only on request. SYNTHETIC fixtures, plus a pin of the
registered M5 export's parse when that file is present on this machine (skipped otherwise)."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path

import pytest

from maq_api.factory import mt5_export

from . import native_synthetic as syn

REPO = Path(__file__).resolve().parents[3]
REGISTERED = Path(
    os.environ.get(
        "MAQ_REGISTERED_M5_EXPORT",
        REPO.parent / "ic-evidence" / "techi_factory_XAUUSD_M5_ICMarketsSC-Demo.csv",
    )
)
REGISTERED_SHA256 = "1b8fb2df6631c8506d4b46dbb4a0c41940c4c1952607eafbfa80ab3e0c26c63c"
# digest of the parsed fields (meta, times, OHLC, spread, MT5 indicator columns) computed with the parser
# BEFORE format 2 was added (techi/sf2c f9fb2fc): the registered file must parse to exactly the same bars
REGISTERED_PARSE_DIGEST = "53c8fcc067318d3aed3d10a9f4b2ef919824925de13532dc32a99469edf5cc03"

OLD_FORMAT = b"""# format=techi-mt5-export/1
# company=Synthetic Broker Ltd
# server=Synthetic-Demo
# account_kind=demo
# symbol=XAUUSD
# timeframe=PERIOD_M5
# digits=2
# point=0.0100000000
# server_minus_gmt_seconds_at_export=7200
time,open,high,low,close,tick_volume,spread_points,real_volume,mt5_ema20,mt5_ema50,mt5_rsi14,mt5_atr14
2024.03.04 01:00:00,2030.00,2030.50,2029.80,2030.10,120,15,0,,,,
2024.03.04 01:05:00,2030.10,2030.90,2030.00,2030.70,95,14,0,2030.40000000,,55.12345678,0.75000000
2024.03.04 01:10:00,2030.70,2031.00,2030.20,2030.30,x,16,0,2030.35000000,2030.20000000,50.00000000,0.70000000
"""


def _digest(e: mt5_export.Export) -> str:
    body = json.dumps({"sha256": e.sha256, "meta": e.meta, "time": [t.isoformat() for t in e.time],
                       "open": e.open, "high": e.high, "low": e.low, "close": e.close,
                       "spread_points": e.spread_points, "mt5": e.mt5}, sort_keys=True, separators=(",", ":"))  # fmt: skip
    return hashlib.sha256(body.encode()).hexdigest()


def _native(timeframe: str = "M15", **kw: object) -> bytes:
    return syn.native_export(syn.native_bars(syn.history(), timeframe), **kw)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- format 1 (unchanged)
def test_the_old_format_parses_as_before_and_now_keeps_the_volumes() -> None:
    e = mt5_export.parse(OLD_FORMAT)
    assert e.format == "techi-mt5-export/1" and e.rows == 3
    assert e.time == [
        datetime(2024, 3, 4, 1, 0),
        datetime(2024, 3, 4, 1, 5),
        datetime(2024, 3, 4, 1, 10),
    ]
    assert e.open == [2030.0, 2030.1, 2030.7] and e.close == [2030.1, 2030.7, 2030.3]
    assert e.high == [2030.5, 2030.9, 2031.0] and e.low == [2029.8, 2030.0, 2030.2]
    assert e.spread_points == [15, 14, 16]
    assert e.mt5 == {"ema20": [None, 2030.4, 2030.35], "ema50": [None, None, 2030.2],
                     "rsi14": [None, 55.12345678, 50.0], "atr14": [None, 0.75, 0.7]}  # fmt: skip
    # format 1 never validated the volume columns: a non-integer stays accepted (None), as before
    assert e.tick_volume == [120, 95, None] and e.real_volume == [0, 0, 0]
    assert e.sha256 == hashlib.sha256(OLD_FORMAT).hexdigest()


def test_the_default_parse_refuses_a_native_file() -> None:
    with pytest.raises(mt5_export.ExportError, match="native-parity"):
        mt5_export.parse(_native())
    with pytest.raises(mt5_export.ExportError, match="unknown export formats"):
        mt5_export.parse(OLD_FORMAT, formats=("techi-mt5-export/9",))


@pytest.mark.skipif(
    not REGISTERED.is_file(), reason="the registered M5 export is not on this machine"
)
def test_the_registered_m5_export_parses_to_the_pinned_bars() -> None:
    data = REGISTERED.read_bytes()
    e = mt5_export.parse(data)
    assert e.sha256 == REGISTERED_SHA256
    assert _digest(e) == REGISTERED_PARSE_DIGEST
    assert _digest(mt5_export.parse(data, formats=mt5_export.FORMATS)) == REGISTERED_PARSE_DIGEST
    assert len(e.tick_volume) == e.rows and None not in e.tick_volume


# --------------------------------------------------------------------------- format 2 (native)
def test_a_native_export_parses_on_request() -> None:
    data = _native("H1")
    e = mt5_export.parse(data, formats=mt5_export.FORMATS)
    assert (
        e.format == "techi-mt5-export/2"
        and e.meta["timeframe"] == "PERIOD_H1"
        and e.timeframe_minutes == 60
    )
    assert e.rows == int(e.meta["rows"]) and len(e.tick_volume) == e.rows
    assert all(isinstance(v, int) for v in e.tick_volume) and set(e.real_volume) == {0}
    assert e == mt5_export.parse(data, formats=(mt5_export.FORMAT_NATIVE,))
    with pytest.raises(mt5_export.ExportError, match="not a techi-mt5-export/2 file"):
        mt5_export.parse(OLD_FORMAT, formats=(mt5_export.FORMAT_NATIVE,))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d.replace(b"# rows=", b"# rows=1"), "header rows="),
        (lambda d: d.replace(b"# first_bar=2024", b"# first_bar=2023"), "header first_bar="),
        (
            lambda d: d.replace(b"# forming_bar_excluded=true", b"# forming_bar_excluded=false"),
            "forming bar",
        ),
        (lambda d: d.replace(b"# timeframe=PERIOD_M15", b"# timeframe=PERIOD_H4"), "M5, M15 or H1"),
        (lambda d: d.replace(b"# account_kind=demo", b"# account_kind=real"), "DEMO"),
        (lambda d: d.replace(b"# tick_value=1.0000000000\n", b""), "header tick_value missing"),
        (
            lambda d: d.replace(b"# time_basis=broker_server_time", b"# time_basis=utc"),
            "time_basis",
        ),
        (lambda d: d.rsplit(b"\n", 2)[0] + b"\n", "header rows="),  # a cut file
        (lambda d: d.replace(b",0,", b",x,", 1), "row "),  # format 2 volumes are integers
    ],
)
def test_a_native_export_with_a_wrong_header_or_body_is_refused(change, message) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(mt5_export.ExportError, match=message):
        mt5_export.parse(change(_native("M15")), formats=mt5_export.FORMATS)


def test_a_native_export_written_with_windows_line_ends_parses_the_same() -> None:
    """MQL5 FILE_TXT writes CRLF on Windows: the bars are the same (the sha256 is of the bytes as written)."""
    data = _native("M5")
    crlf = data.replace(b"\n", b"\r\n")
    a = mt5_export.parse(data, formats=mt5_export.FORMATS)
    b = mt5_export.parse(crlf, formats=mt5_export.FORMATS)
    assert (a.time, a.close, a.tick_volume, a.mt5, a.meta) == (
        b.time,
        b.close,
        b.tick_volume,
        b.mt5,
        b.meta,
    )
    assert a.sha256 != b.sha256 == hashlib.sha256(crlf).hexdigest()
