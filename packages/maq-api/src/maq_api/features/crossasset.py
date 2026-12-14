"""Market Intelligence: causal cross-asset features of XAUUSD decisions (feature set ``techi-features-crossasset/1``).

Inputs are per-decision values aligned by :func:`maq_api.features.multiseries.align` (the close of the latest secondary
bar CLOSED at or before the decision, ``None`` when missing or stale) plus the XAUUSD close of each decision bar. Every
feature at decision ``i`` is computed from inputs at decisions ``i - WARMUP[feature] .. i`` only: no centred window, no
full-sample normalisation, no later value. Lags count decisions (primary bars), not clock hours.

USD-strength proxy ``techi-usd-proxy/1``: this is NOT the ICE U.S. Dollar Index (DXY) and is never presented as it. It
is a synthetic log index from the broker's own FX bars::

    log_index = sum_i w_i * o_i * ln(price_i)

with orientation ``o = -1`` where USD is the quote currency (EURUSD, GBPUSD) and ``o = +1`` where USD is the base
(USDJPY, USDCAD, USDSEK, USDCHF), so a stronger USD raises the index. The weights are fixed and versioned, taken from
the public DXY basket shares (EUR 0.576, JPY 0.136, GBP 0.119, CAD 0.091, SEK 0.042, CHF 0.036; they sum to 1).
AUDUSD is not part of the proxy. Only differences of the log index carry meaning (its level has no unit).

Missing-instrument rule (fail closed): the proxy is ``None`` at a decision when ANY component is ``None`` (missing or
stale aligned value, or a non-positive price). Renormalising the remaining weights is deliberately NOT done: it would
silently change what the index measures from one decision to the next. A ``None`` feature makes a condition false.

Warm-up (explicit): each feature is ``None`` until its full lookback exists in the loaded window
(``WARMUP[feature]`` decisions before it); ``WARMUP_DECISIONS`` is the largest. Live parity: a live window holding at
least ``WARMUP_DECISIONS + 1`` decisions (the decision included) reproduces the historical value exactly.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
from collections.abc import Mapping, Sequence
from datetime import datetime
from types import MappingProxyType
from typing import Any, Final

FEATURE_SET: Final = "techi-features-crossasset/1"
#: the six-leg public DXY basket shares (``techi-usd-proxy/1``): kept as the reference definition. NOT usable on the
#: research spans: the broker server serves USDCAD and USDSEK history only from 2025-01-01 (read-only acquisition
#: 2026-12-14, evidence ``multiseries_acquisition_report.json``), so /1 would be None for all of 2024 (fail closed)
PRIMARY: Final = "XAUUSD"
SILVER: Final = "XAGUSD"
PROXY_FORMAT_V1: Final = "techi-usd-proxy/1"
WEIGHTS_V1: Final[Mapping[str, float]] = MappingProxyType(
    {"EURUSD": 0.576, "USDJPY": 0.136, "GBPUSD": 0.119, "USDCAD": 0.091, "USDSEK": 0.042, "USDCHF": 0.036})  # fmt: skip
#: ``techi-usd-proxy/2`` (the feature set's proxy): the four legs with full broker history on every research span,
#: the /1 shares renormalised ONCE over EUR, JPY, GBP and CHF (0.867) and frozen. Chosen from data availability before
#: any research look; a change is a new PROXY_FORMAT. Never labelled DXY.
PROXY_FORMAT: Final = "techi-usd-proxy/2"
_LEGS_V2: Final = ("EURUSD", "USDJPY", "GBPUSD", "USDCHF")
WEIGHTS: Final[Mapping[str, float]] = MappingProxyType(
    {s: round(WEIGHTS_V1[s] / sum(WEIGHTS_V1[x] for x in _LEGS_V2), 6) for s in _LEGS_V2})  # fmt: skip
#: -1: USD is the quote currency; +1: USD is the base currency (a stronger USD raises the index)
ORIENTATION: Final[Mapping[str, int]] = MappingProxyType(
    {"EURUSD": -1, "USDJPY": 1, "GBPUSD": -1, "USDCAD": 1, "USDSEK": 1, "USDCHF": 1})  # fmt: skip
PROXY_SYMBOLS: Final = tuple(WEIGHTS)
REQUIRED_SYMBOLS: Final = (*PROXY_SYMBOLS, SILVER)
RET_LAG: Final = 24
Z_WINDOW: Final = 500
Z_MIN_VALUES: Final = 100
CORR_WINDOW: Final = 120
FEATURES: Final = ("usd_ret_24", "usd_ret_z", "xag_ret_24", "xau_xag_rel_24", "xau_xag_corr_120")
#: decisions of lookback each feature needs before it (the value at i reads inputs i - WARMUP .. i only)
WARMUP: Final[Mapping[str, int]] = MappingProxyType({
    "usd_ret_24": RET_LAG, "usd_ret_z": RET_LAG + Z_WINDOW, "xag_ret_24": RET_LAG, "xau_xag_rel_24": RET_LAG,
    "xau_xag_corr_120": CORR_WINDOW})  # fmt: skip
WARMUP_DECISIONS: Final = max(WARMUP.values())
PARAMS: Final[Mapping[str, Any]] = MappingProxyType({
    "proxy_format": PROXY_FORMAT, "weights": dict(WEIGHTS), "reference_v1_weights": dict(WEIGHTS_V1), "orientation": dict(ORIENTATION), "ret_lag": RET_LAG,
    "z_window": Z_WINDOW, "z_min_values": Z_MIN_VALUES, "corr_window": CORR_WINDOW, "warmup": dict(WARMUP)})  # fmt: skip
PARAMS_SHA256: Final = hashlib.sha256(
    json.dumps(dict(PARAMS), separators=(",", ":"), sort_keys=True).encode()).hexdigest()  # fmt: skip


def _positive(v: float | None) -> float | None:
    return v if v is not None and math.isfinite(v) and v > 0 else None


def usd_proxy(aligned: Mapping[str, Sequence[float | None]], n: int) -> list[float | None]:
    """The ``techi-usd-proxy/2`` log index per decision (``None`` when any component is missing: fail closed)."""
    for s in PROXY_SYMBOLS:
        if s not in aligned or len(aligned[s]) != n:
            raise ValueError(f"aligned values of {s} missing or not {n} long")
    out: list[float | None] = []
    for i in range(n):
        prices = [_positive(aligned[s][i]) for s in PROXY_SYMBOLS]
        if any(p is None for p in prices):
            out.append(None)
            continue
        out.append(math.fsum(WEIGHTS[s] * ORIENTATION[s] * math.log(p)
                             for s, p in zip(PROXY_SYMBOLS, prices, strict=True) if p is not None))  # fmt: skip
    return out


def _log_ret(values: Sequence[float | None], i: int, lag: int) -> float | None:
    if i - lag < 0:
        return None
    a, b = _positive(values[i - lag]), _positive(values[i])
    return None if a is None or b is None else math.log(b / a)


def _diff(values: Sequence[float | None], i: int, lag: int) -> float | None:
    if i - lag < 0:
        return None
    a, b = values[i - lag], values[i]
    return None if a is None or b is None else b - a


def _sample_std(xs: Sequence[float]) -> float:
    m = math.fsum(xs) / len(xs)
    return math.sqrt(math.fsum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def _pearson(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    n = len(xs)
    mx, my = math.fsum(xs) / n, math.fsum(ys) / n
    sxy = math.fsum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    sxx = math.fsum((x - mx) ** 2 for x in xs)
    syy = math.fsum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return None  # a constant series has no correlation
    return sxy / math.sqrt(sxx * syy)


def compute(primary_close_times: Sequence[datetime], xau_closes: Sequence[float | None],
            aligned: Mapping[str, Sequence[float | None]]) -> dict[str, list[float | None]]:  # fmt: skip
    """Every ``techi-features-crossasset/1`` feature as a per-decision series (``None`` = undefined, fail closed).

    ``primary_close_times``: the decision times (XAUUSD bar closes, aware, strictly increasing); ``xau_closes``: the
    XAUUSD close of each decision bar; ``aligned``: per symbol the values of ``multiseries.align`` at those decisions
    (every symbol of ``REQUIRED_SYMBOLS``; a missing symbol is an error, a missing value is ``None``).
    """
    n = len(primary_close_times)
    if any(t.tzinfo is None or t.utcoffset() is None for t in primary_close_times):
        raise ValueError("decision times must be timezone-aware (UTC)")
    if any(b <= a for a, b in itertools.pairwise(primary_close_times)):
        raise ValueError("decision times must be strictly increasing")
    if len(xau_closes) != n:
        raise ValueError(f"xau_closes must have {n} values")
    for s in REQUIRED_SYMBOLS:
        if s not in aligned or len(aligned[s]) != n:
            raise ValueError(f"aligned values of {s} missing or not {n} long")
    proxy = usd_proxy(aligned, n)
    xag = aligned[SILVER]
    usd_ret = [_diff(proxy, i, RET_LAG) for i in range(n)]
    xag_ret = [_log_ret(xag, i, RET_LAG) for i in range(n)]
    xau_ret = [_log_ret(xau_closes, i, RET_LAG) for i in range(n)]
    rel: list[float | None] = [None if a is None or b is None else a - b for a, b in zip(xau_ret, xag_ret, strict=True)]
    z: list[float | None] = [None] * n
    for i in range(WARMUP["usd_ret_z"], n):
        cur = usd_ret[i]
        if cur is None:
            continue
        window = [v for v in usd_ret[i - Z_WINDOW:i] if v is not None]  # strictly trailing: i excluded
        if len(window) < Z_MIN_VALUES:
            continue
        sd = _sample_std(window)
        z[i] = cur / sd if sd > 0 else None
    xau_1 = [_log_ret(xau_closes, i, 1) for i in range(n)]
    xag_1 = [_log_ret(xag, i, 1) for i in range(n)]
    corr: list[float | None] = [None] * n
    for i in range(WARMUP["xau_xag_corr_120"], n):
        a = xau_1[i - CORR_WINDOW + 1:i + 1]
        b = xag_1[i - CORR_WINDOW + 1:i + 1]
        if any(v is None for v in a) or any(v is None for v in b):
            continue  # all 121 prices of both series must be defined
        corr[i] = _pearson([v for v in a if v is not None], [v for v in b if v is not None])
    return {"usd_ret_24": usd_ret, "usd_ret_z": z, "xag_ret_24": xag_ret, "xau_xag_rel_24": rel,
            "xau_xag_corr_120": corr}  # fmt: skip


def describe() -> dict[str, Any]:
    """The registry entry of this feature set (definition, causality, warm-up, missing rule, live parity)."""
    return {
        "id": FEATURE_SET, "kind": "derived_from_price", "params_sha256": PARAMS_SHA256,
        "source": "broker bar series of the XAUUSD server (techi-multiseries-dataset/1), aligned by multiseries.align",
        "features": {
            "usd_ret_24": "proxy(t) - proxy(t - 24 decisions)",
            "usd_ret_z": f"usd_ret_24 / sample std of usd_ret_24 over the strictly trailing {Z_WINDOW} decisions "
                         f"(at least {Z_MIN_VALUES} defined values)",
            "xag_ret_24": "ln(XAGUSD_t / XAGUSD_t-24)",
            "xau_xag_rel_24": "ln(XAUUSD_t / XAUUSD_t-24) - xag_ret_24",
            "xau_xag_corr_120": f"Pearson correlation of 1-step log returns of XAUUSD and XAGUSD over the trailing "
                                f"{CORR_WINDOW} decisions (all {CORR_WINDOW + 1} prices defined)"},
        "usd_proxy": {"format": PROXY_FORMAT, "not": "NOT the ICE U.S. Dollar Index (DXY); a synthetic proxy",
                      "formula": "sum_i w_i * o_i * ln(price_i)", "weights": dict(WEIGHTS),
                      "weights_source": "public DXY basket shares (fixed, versioned)",
                      "orientation": dict(ORIENTATION), "excluded": ["AUDUSD"]},
        "required_symbols": list(REQUIRED_SYMBOLS), "warmup": dict(WARMUP), "warmup_decisions": WARMUP_DECISIONS,
        "causal": "value at decision i from aligned values at decisions i - warmup .. i only (bars closed at or before "
                  "the decision); no centred window, no full-sample normalisation",
        "missing": "the proxy is None when any component is None (missing or stale); no renormalisation (it would "
                   "change the index's meaning over time); a None input or warm-up gives None: condition false",
        "live_parity": f"identical to the historical value once the live window holds at least "
                       f"{WARMUP_DECISIONS + 1} decisions (the decision included) aligned with the same "
                       f"max_staleness"}  # fmt: skip
