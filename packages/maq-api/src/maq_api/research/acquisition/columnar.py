"""AD-04: compressed columnar tick storage ``techi-tick-columns/1`` (standard library only; no new dependency).

One file per partition: a JSON header line, then one LZMA (xz) stream holding three integer columns:
* ``t``: milliseconds since the partition start, delta-encoded (non-negative deltas; a negative delta is refused: the
  caller passes the ticks of a NON-quarantined partition in time order);
* ``bid`` / ``ask``: prices in integer points (``round(price / point)``), delta-encoded.
Deltas are zig-zag varints, so quiet markets compress to a few bytes per tick. The header carries the row count, the
first/last UTC instants, the point, the source, the clock rule, and the sha256 of the uncompressed column bytes; a read
re-verifies that digest. Files are written once (``.part`` then a hard link: never replaced).

Why not Parquet: no columnar library is in the dependency set; this format gives the properties the research needs
(exact round trip, immutable identity, ~5-10x compression of tick rows, streaming read) without a new dependency.
"""

from __future__ import annotations

import hashlib
import json
import lzma
import os
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

FORMAT: Final = "techi-tick-columns/1"


class ColumnarError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def _zigzag(n: int) -> int:
    return (n << 1) ^ (n >> 63)


def _unzigzag(n: int) -> int:
    return (n >> 1) ^ -(n & 1)


def _varint(n: int, out: bytearray) -> None:
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return


def _read_varints(data: bytes, count: int, pos: int) -> tuple[list[int], int]:
    values: list[int] = []
    for _ in range(count):
        shift = result = 0
        while True:
            if pos >= len(data):
                raise ColumnarError("truncated", "a column ends early")
            byte = data[pos]
            pos += 1
            result |= (byte & 0x7F) << shift
            if not byte & 0x80:
                break
            shift += 7
        values.append(result)
    return values, pos


def encode(ticks: Iterable[tuple[datetime, float, float]], *, start: datetime, point: float) -> tuple[bytes, dict[str, Any]]:
    """(uncompressed column bytes, header fields) of ticks (UTC, bid, ask) in non-decreasing time order."""
    if point <= 0:
        raise ColumnarError("bad_point", "a positive point is required")
    t_col, b_col, a_col = bytearray(), bytearray(), bytearray()
    prev_t = prev_b = prev_a = 0
    rows = 0
    first = last = None
    for when, bid, ask in ticks:
        ms = round((when - start).total_seconds() * 1000)
        if ms < 0:
            raise ColumnarError("before_start", "a tick precedes the partition start")
        if rows and ms < prev_t:
            raise ColumnarError("out_of_order", "ticks must be in time order")
        b, a = round(bid / point), round(ask / point)
        _varint(ms - prev_t, t_col)
        _varint(_zigzag(b - prev_b), b_col)
        _varint(_zigzag(a - prev_a), a_col)
        prev_t, prev_b, prev_a = ms, b, a
        rows += 1
        first = first or when
        last = when
    body = bytes(t_col) + bytes(b_col) + bytes(a_col)
    return body, {"rows": rows, "columns_bytes": [len(t_col), len(b_col), len(a_col)],
                  "first_utc": first.isoformat() if first else None, "last_utc": last.isoformat() if last else None}  # fmt: skip


def write(path: Path, ticks: Iterable[tuple[datetime, float, float]], *, start: datetime, point: float,
          source: str, clock_rule: str, partition: str) -> dict[str, Any]:  # fmt: skip
    """Write one partition file once (an identical existing file is kept; a different one is a conflict)."""
    body, fields = encode(ticks, start=start, point=point)
    header = {"format": FORMAT, "source": source, "clock_rule": clock_rule, "partition": partition,
              "start_utc": start.astimezone(UTC).isoformat(), "point": point,
              "columns_sha256": hashlib.sha256(body).hexdigest(), **fields}  # fmt: skip
    blob = json.dumps(header, sort_keys=True).encode() + b"\n" + lzma.compress(body, preset=6)
    digest = hashlib.sha256(blob).hexdigest()
    if path.exists():
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ColumnarError("conflict", f"{path.name} exists with other bytes: never replaced")
        return {**header, "file_sha256": digest, "file_bytes": len(blob)}
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
    tmp = path.with_name(path.name + ".part")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(blob)
    os.chmod(tmp, 0o440)
    os.link(tmp, path)
    tmp.unlink()
    return {**header, "file_sha256": digest, "file_bytes": len(blob)}


def header(path: Path) -> dict[str, Any]:
    with path.open("rb") as handle:
        return dict(json.loads(handle.readline()))


def read(path: Path) -> Iterator[tuple[datetime, float, float]]:
    """Stream the ticks back (exact: integer points x point), after verifying the column digest."""
    raw = path.read_bytes()
    line, _, packed = raw.partition(b"\n")
    head = json.loads(line)
    if head.get("format") != FORMAT:
        raise ColumnarError("unknown_format", str(head.get("format")))
    try:
        body = lzma.decompress(packed)
    except lzma.LZMAError:
        raise ColumnarError("corrupt", "the column stream is not valid xz") from None
    if hashlib.sha256(body).hexdigest() != head["columns_sha256"]:
        raise ColumnarError("digest_mismatch", "the columns do not match their recorded sha256")
    rows, point = int(head["rows"]), float(head["point"])
    start = datetime.fromisoformat(head["start_utc"])
    t_d, pos = _read_varints(body, rows, 0)
    b_d, pos = _read_varints(body, rows, pos)
    a_d, pos = _read_varints(body, rows, pos)
    if pos != len(body):
        raise ColumnarError("trailing_bytes", "unexpected bytes after the columns")
    t = b = a = 0
    for dt, db, da in zip(t_d, b_d, a_d, strict=True):
        t, b, a = t + dt, b + _unzigzag(db), a + _unzigzag(da)
        yield start + timedelta(milliseconds=t), round(b * point, 10), round(a * point, 10)
