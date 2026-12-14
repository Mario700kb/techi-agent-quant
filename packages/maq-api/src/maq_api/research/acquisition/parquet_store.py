"""MCI (2026-12-14): compressed Parquet tick partitions (``techi-tick-parquet/1``), the clock audit and immutable
partition / dataset manifests.

One partition = one source month. Layout inside the acquisition store (next to the original, never replacing it)::

    <root>/<source>/<SYMBOL>/<YYYY-MM>/parquet/<SYMBOL>_ticks_<YYYY-MM>_<source>.parquet   written once (0440)
    <root>/<source>/<SYMBOL>/<YYYY-MM>/manifest/<sha16>.json                              written once (0440)

Columns (row order = ORIGINAL file order, nothing sorted, dropped or filled):
``row`` int32 (1-based source row), ``utc_us`` int64 (microseconds since epoch, UTC; null when the clock rule could not
convert the row), ``bid`` / ``ask`` float64 (as written), ``status`` dictionary string (``clock`` statuses),
``duplicate_of`` int32 (null unless ``duplicate_block``). zstd level 9, 1,048,576-row groups, written in bounded
batches (memory independent of the month size). The file sha256 is recorded in the manifest; a manifest is named by its
own content hash and never replaced (a re-derivation writes a new one: history is kept).

The clock audit (``ClockAudit``) uses ONLY the timing of the daily trading break (the first tick after a weekday
gap of 30-120 minutes that reopens between 16:00 and 20:00 New York): no price, no return. Under a correct source
clock the reopen time in New York is the same in US winter, common summer and the US-only summer weeks (second Sunday
of March to the last Sunday of March; last Sunday of October to the first Sunday of November). A one-hour difference
between those categories means the clock rule is wrong for the period: the partition is ``clock_unverified`` and
never becomes executable.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import os
from collections import Counter
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import pyarrow as pa
import pyarrow.parquet as pq

from . import clock

FORMAT: Final = "techi-tick-parquet/1"
MANIFEST: Final = "techi-partition-manifest/1"
DATASET_MANIFEST: Final = "techi-dataset-manifest/1"
CLOCK_AUDIT: Final = "techi-clock-audit/1"
BATCH_ROWS: Final = 262_144
ROW_GROUP: Final = 1_048_576
COMPRESSION: Final = {"compression": "zstd", "compression_level": 9}
#: measured on the 2018-01 pilot (3,326,569 ticks): dictionary defaults 28.2 MB, byte-stream-split prices 20.6 MB,
#: delta integers + PLAIN float prices 9.0 MB (the zip original is 14.3 MB). Prices stay float64 exactly as written.
ENCODING: Final = {"use_dictionary": ["status"],
                   "column_encoding": {"row": "DELTA_BINARY_PACKED", "utc_us": "DELTA_BINARY_PACKED",
                                       "duplicate_of": "DELTA_BINARY_PACKED", "bid": "PLAIN", "ask": "PLAIN"}}  # fmt: skip
SCHEMA: Final = pa.schema([
    ("row", pa.int32()), ("utc_us", pa.int64()), ("bid", pa.float64()), ("ask", pa.float64()),
    ("status", pa.dictionary(pa.int8(), pa.string())), ("duplicate_of", pa.int32()),
])  # fmt: skip
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
REOPEN_GAP: Final = (timedelta(minutes=30), timedelta(minutes=120))
#: the categories must agree within this tolerance (minutes of New York clock time)
CLOCK_TOLERANCE_MIN: Final = 10


class ParquetError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def _us(when: datetime) -> int:
    delta = when - _EPOCH
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


def _second_sunday(year: int, month: int) -> datetime:
    first = datetime(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7)


def dst_category(when_utc: datetime) -> str:
    """``us_winter`` | ``common_summer`` | ``us_only_summer`` (US summer time while the EU is still on winter time)."""
    naive = when_utc.astimezone(UTC).replace(tzinfo=None)
    us_summer = bool(when_utc.astimezone(clock.NEW_YORK).dst())
    if not us_summer:
        return "us_winter"
    return "common_summer" if clock.eu_summer(naive) else "us_only_summer"


class ClockAudit:
    """Reopen times after the daily break, in New York minutes of day, per DST category (timing only)."""

    def __init__(self) -> None:
        self.reopen: dict[str, Counter[int]] = {k: Counter() for k in ("us_winter", "common_summer", "us_only_summer")}
        self._last: datetime | None = None

    def add(self, utc: datetime | None, status: str) -> None:
        if utc is None or status != clock.OK:
            return
        last, self._last = self._last, utc
        if last is None:
            return
        gap = utc - last
        if not (REOPEN_GAP[0] <= gap <= REOPEN_GAP[1]):
            return
        ny = utc.astimezone(clock.NEW_YORK)
        if ny.weekday() >= 5 or not (16 <= ny.hour < 20):
            return
        self.reopen[dst_category(utc)][ny.hour * 60 + ny.minute] += 1

    @staticmethod
    def merge(reports: Iterable[dict[str, Any]]) -> dict[str, Any]:
        merged: dict[str, Counter[int]] = {k: Counter() for k in ("us_winter", "common_summer", "us_only_summer")}
        for rep in reports:
            for cat, hist in (rep.get("reopen_minutes") or {}).items():
                merged[cat].update({int(k): int(v) for k, v in hist.items()})
        return ClockAudit._verdict(merged)

    def report(self) -> dict[str, Any]:
        return self._verdict(self.reopen)

    @staticmethod
    def _verdict(reopen: dict[str, Counter[int]]) -> dict[str, Any]:
        modes = {cat: (hist.most_common(1)[0][0] if hist else None) for cat, hist in reopen.items()}
        seen = [m for m in modes.values() if m is not None]
        if len(seen) < 2:
            verdict = "insufficient"  # one category only (most months): decided on the merged period
        elif max(seen) - min(seen) <= CLOCK_TOLERANCE_MIN:
            verdict = "consistent"
        else:
            verdict = "inconsistent"
        return {"format": CLOCK_AUDIT, "rule": clock.RULE, "verdict": verdict,
                "reopen_mode_ny": {k: (None if v is None else f"{v // 60:02d}:{v % 60:02d}") for k, v in modes.items()},
                "reopen_minutes": {k: {str(m): n for m, n in sorted(h.items())} for k, h in reopen.items()},
                "basis": "first tick after a weekday 30-120 min gap reopening 16:00-20:00 New York; timing only"}  # fmt: skip


def _batches(ticks: Iterable[clock.NormTick], audit: ClockAudit) -> Iterator[pa.RecordBatch]:
    cols: dict[str, list[Any]] = {k: [] for k in SCHEMA.names}

    def flush() -> pa.RecordBatch:
        status = pa.array(cols["status"], pa.string()).dictionary_encode()
        status = status.cast(pa.dictionary(pa.int8(), pa.string()))
        batch = pa.RecordBatch.from_arrays(
            [pa.array(cols["row"], pa.int32()), pa.array(cols["utc_us"], pa.int64()),
             pa.array(cols["bid"], pa.float64()), pa.array(cols["ask"], pa.float64()), status,
             pa.array(cols["duplicate_of"], pa.int32())], schema=SCHEMA)  # fmt: skip
        for v in cols.values():
            v.clear()
        return batch

    for t in ticks:
        audit.add(t.utc, t.status)
        cols["row"].append(t.row)
        cols["utc_us"].append(None if t.utc is None else _us(t.utc))
        cols["bid"].append(t.bid)
        cols["ask"].append(t.ask)
        cols["status"].append(t.status)
        cols["duplicate_of"].append(t.duplicate_of)
        if len(cols["row"]) >= BATCH_ROWS:
            yield flush()
    if cols["row"]:
        yield flush()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write_ticks(path: Path, ticks: Iterable[clock.NormTick], *, metadata: dict[str, str]) -> dict[str, Any]:
    """Write one partition's ticks once (``.part`` then a hard link that refuses to replace). An existing file is
    kept only when a fresh write gives the same bytes (deterministic writer); otherwise ``parquet_conflict``."""
    audit = ClockAudit()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
    tmp = path.with_name(path.name + ".part")
    tmp.unlink(missing_ok=True)
    schema = SCHEMA.with_metadata({"format": FORMAT, **metadata})
    rows = 0
    try:
        with pq.ParquetWriter(tmp, schema, write_statistics=True, **COMPRESSION, **ENCODING) as writer:
            for batch in _batches(ticks, audit):
                writer.write_batch(batch, row_group_size=ROW_GROUP)
                rows += batch.num_rows
        digest = _sha256(tmp)
        if path.exists():
            if _sha256(path) != digest:
                raise ParquetError("parquet_conflict", f"{path.name} exists with other bytes: never replaced")
        else:
            os.chmod(tmp, 0o440)
            os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return {"format": FORMAT, "filename": path.name, "sha256": digest, "bytes": path.stat().st_size, "rows": rows,
            "compression": f"zstd-{COMPRESSION['compression_level']}", "clock_audit": audit.report()}  # fmt: skip


def verify_file(path: Path, expected: dict[str, Any]) -> dict[str, Any]:
    """Re-read check: sha256, row count, schema, row numbers strictly increasing (original order kept)."""
    problems: list[str] = []
    if _sha256(path) != expected["sha256"]:
        problems.append("sha256_mismatch")
    meta = pq.read_metadata(path)
    if meta.num_rows != expected["rows"]:
        problems.append("row_count_mismatch")
    pf = pq.ParquetFile(path)
    if pf.schema_arrow.remove_metadata() != SCHEMA:
        problems.append("schema_mismatch")
    prev = 0
    for batch in pf.iter_batches(columns=["row"], batch_size=BATCH_ROWS):
        rows = batch.column(0).to_pylist()
        if rows and (rows[0] <= prev or any(b <= a for a, b in itertools.pairwise(rows))):
            problems.append("row_order_changed")
            break
        prev = rows[-1] if rows else prev
    return {"ok": not problems, "problems": problems, "rows": meta.num_rows,
            "row_groups": meta.num_row_groups}  # fmt: skip


def read_ticks(path: Path, *, statuses: frozenset[str] = frozenset({clock.OK})) -> Iterator[tuple[datetime, float, float]]:
    """(UTC, bid, ask) of the rows with an accepted status, in original order (callers enforce span access first)."""
    for batch in pq.ParquetFile(path).iter_batches(columns=["utc_us", "bid", "ask", "status"], batch_size=BATCH_ROWS):
        utc, bid, ask, status = (batch.column(i).to_pylist() for i in range(4))
        for u, b, a, s in zip(utc, bid, ask, status, strict=True):
            if u is not None and s in statuses:
                yield _EPOCH + timedelta(microseconds=u), b, a


def write_manifest(folder: Path, body: dict[str, Any]) -> dict[str, Any]:
    """An immutable manifest named by its own sha256 (identical content = the same file; never replaced)."""
    data = json.dumps({"format": MANIFEST, **body}, sort_keys=True, indent=2, default=str).encode()
    digest = hashlib.sha256(data).hexdigest()
    path = folder / "manifest" / f"{digest[:16]}.json"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
    if path.exists():
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ParquetError("manifest_conflict", f"{path.name} exists with other bytes")
    else:
        tmp = path.with_name(path.name + ".part")
        tmp.write_bytes(data)
        os.chmod(tmp, 0o440)
        os.link(tmp, path)
        tmp.unlink()
    return {"sha256": digest, "path": str(path.relative_to(folder))}


def dataset_manifest(partitions: list[dict[str, Any]], *, source: str, symbol: str) -> dict[str, Any]:
    """The identity of a set of verified partitions: sorted by partition, each with its original, Parquet and manifest
    sha256. The dataset id is the sha256 of that canonical list (immutable: another set is another id)."""
    rows = sorted(
        ({"partition": p["partition"], "original_sha256": p["original"]["sha256"],
          "parquet_sha256": (p.get("parquet") or {}).get("sha256"), "rows": (p.get("parquet") or {}).get("rows"),
          "manifest_sha256": (p.get("manifest") or {}).get("sha256"), "span": (p.get("span") or {}).get("class"),
          "state": p["state"]}
         for p in partitions), key=lambda r: r["partition"])  # fmt: skip
    body = {"format": DATASET_MANIFEST, "source": source, "symbol": symbol, "partitions": rows}
    digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    return {**body, "dataset_id": f"tds-{digest[:16]}", "sha256": digest}
