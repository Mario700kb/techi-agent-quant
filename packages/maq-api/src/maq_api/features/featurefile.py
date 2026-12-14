"""Market Intelligence: the immutable research feature file (``techi-feature-file/1``) that carries the secondary
broker series of ``techi-features-crossasset/1`` to the research sandbox.

One canonical JSON document: the series (``multiseries.Series`` rows), their per-instrument row hashes and quality, the
declared spans, the protected boundary and the feature set it serves. Its sha256 (of the exact bytes) is the dataset
identity a job names (``features``); the sandbox refuses a file whose bytes do not hash to it, whose per-instrument
hashes do not recompute, that misses a required instrument, or that holds any bar outside its declared spans or closing
at or after the protected boundary. Nothing is filled or interpolated. Pure, no I/O.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Final

from maq_api.features import crossasset, multiseries

FORMAT: Final = "techi-feature-file/1"
#: the instruments a crossasset feature file must hold (the proxy legs and silver)
REQUIRED: Final = tuple(sorted({*crossasset.PROXY_SYMBOLS, crossasset.SILVER}))


class FeatureFileError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def _iso(t: datetime) -> str:
    return multiseries._iso(t)


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _inside(t_open: datetime, close: datetime, spans: Sequence[tuple[datetime, datetime]]) -> bool:
    return any(a <= t_open and close <= b for a, b in spans)


def build(series: Sequence[multiseries.Series], *, spans: Sequence[tuple[datetime, datetime]],
          protected_from: datetime, source: Mapping[str, Any]) -> bytes:  # fmt: skip
    """The canonical bytes of a feature file (refuses what the sandbox would refuse)."""
    if not series:
        raise FeatureFileError("empty", "no series")
    names = [s.symbol for s in series]
    if len(set(names)) != len(names):
        raise FeatureFileError("duplicate_symbol", ", ".join(names))
    missing = [s for s in REQUIRED if s not in names]
    if missing:
        raise FeatureFileError("missing_instrument", ", ".join(missing))
    body: dict[str, Any] = {"format": FORMAT, "series_format": multiseries.FORMAT,
                            "feature_set": crossasset.FEATURE_SET, "params_sha256": crossasset.PARAMS_SHA256,
                            "proxy_format": crossasset.PROXY_FORMAT, "protected_from": _iso(protected_from),
                            "spans": [[_iso(a), _iso(b)] for a, b in spans], "source": dict(source),
                            "instruments": {}, "series": {}}  # fmt: skip
    for s in sorted(series, key=lambda x: x.symbol):
        step = timedelta(minutes=s.timeframe_minutes)
        for r in s.rows:
            if r[0] + step > protected_from:
                raise FeatureFileError("protected_period", f"{s.symbol} bar {_iso(r[0])} closes after the boundary")
            if not _inside(r[0], r[0] + step, spans):
                raise FeatureFileError("outside_spans", f"{s.symbol} bar {_iso(r[0])} lies outside the declared spans")
        q = multiseries.quality(s)
        if q.get("duplicates") or q.get("non_increasing") or q.get("bad_ohlc"):
            raise FeatureFileError("bad_rows", f"{s.symbol}: {q}")
        body["instruments"][s.symbol] = {"timeframe_minutes": s.timeframe_minutes, "rows": len(s.rows),
                                         "rows_sha256": multiseries.sha256(s),
                                         "first": _iso(s.rows[0][0]) if s.rows else None,
                                         "last": _iso(s.rows[-1][0]) if s.rows else None,
                                         "gaps": {k: q["gaps"].get(k) for k in ("weekend", "daily_break", "other")}
                                         if isinstance(q.get("gaps"), Mapping) else None}  # fmt: skip
        body["series"][s.symbol] = multiseries.canonical_rows(s)
    return canonical(body)


def parse(raw: bytes, *, expected_sha256: str, protected_from: datetime) -> tuple[dict[str, Any],
                                                                                  dict[str, multiseries.Series]]:  # fmt: skip
    """The verified header and series of a feature file (``FeatureFileError`` with a stable code otherwise)."""
    if sha256(raw) != expected_sha256:
        raise FeatureFileError("features_mismatch", "the feature file does not hash to the job's features")
    try:
        doc = json.loads(raw)
    except ValueError as error:
        raise FeatureFileError("invalid_features", "not JSON") from error
    if not isinstance(doc, dict) or doc.get("format") != FORMAT or doc.get("series_format") != multiseries.FORMAT:
        raise FeatureFileError("invalid_features", "not a techi-feature-file/1 document")
    if doc.get("params_sha256") != crossasset.PARAMS_SHA256 or doc.get("feature_set") != crossasset.FEATURE_SET:
        raise FeatureFileError("feature_set_mismatch", "the file serves another feature definition")
    boundary = datetime.fromisoformat(str(doc["protected_from"]))
    if boundary > protected_from:
        raise FeatureFileError("protected_period", "the file's boundary is later than the hold-out")
    spans = [(datetime.fromisoformat(a), datetime.fromisoformat(b)) for a, b in doc.get("spans") or []]
    out: dict[str, multiseries.Series] = {}
    for sym, meta in sorted((doc.get("instruments") or {}).items()):
        rows = tuple((datetime.fromisoformat(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]))
                     for r in (doc.get("series") or {}).get(sym) or [])  # fmt: skip
        s = multiseries.Series(symbol=sym, timeframe_minutes=int(meta["timeframe_minutes"]), rows=rows,
                               source=dict(doc.get("source") or {}))  # fmt: skip
        if multiseries.sha256(s) != meta.get("rows_sha256"):
            raise FeatureFileError("tampered", f"{sym}: rows do not hash to the declared rows_sha256")
        step = timedelta(minutes=s.timeframe_minutes)
        if any(r[0] + step > protected_from or not _inside(r[0], r[0] + step, spans) for r in rows):
            raise FeatureFileError("protected_period", f"{sym}: a bar lies outside the spans or after the boundary")
        out[sym] = s
    missing = [s for s in REQUIRED if s not in out]
    if missing:
        raise FeatureFileError("missing_instrument", ", ".join(missing))
    header = {k: v for k, v in doc.items() if k != "series"}
    return header, out


def external_columns(decision_times: Sequence[datetime], xau_closes: Sequence[float | None],
                     series: Mapping[str, multiseries.Series], *, max_staleness: timedelta) -> dict[str, list[float | None]]:  # fmt: skip
    """The per-decision external feature columns the engine reads (``techi-strategy/4`` ``external`` kind): every
    required series aligned causally at the decision times, then ``crossasset.compute``."""
    aligned = {sym: multiseries.align(decision_times, series[sym], max_staleness=max_staleness) for sym in REQUIRED}
    feats = crossasset.compute(decision_times, xau_closes, aligned)
    return {name: list(feats[name]) for name in feats}
