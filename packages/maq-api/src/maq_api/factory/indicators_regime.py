"""Market Intelligence P1: the causal regime indicators of ``techi-strategy/4`` (feature set ``techi-features-regime/1``).

One indicator kind, ``regime``, exposes ONE decision-time feature of :func:`maq_api.research.regimes.causal_features`
(``techi-regime/1``, frozen parameters, sha256 below) as a per-bar series. The value at bar ``t`` is computed from bars
``0..t`` only: no centred window, no full-sample quantile, no label that looks forward (the retrospective labels of
``regimes`` are never reachable from here; ``regimes.decision_inputs`` guards the accessor).

* state flags (operand class ``flag``, 0 / 1): ``trend_up``, ``trend_down``, ``range``, ``transition`` (ADX / DI and the
  EMA50 slope in ATR units), ``trending`` / ``ranging`` (Kaufman efficiency ratio), ``vol_low`` / ``vol_normal`` /
  ``vol_high`` (terciles of the normalized ATR against a STRICTLY trailing 500-bar window);
* values (operand class ``unitless``): ``efficiency`` (0..1), ``vol_pct`` (0..1), ``ema_slope_atr``;
* ``within`` (flags only, 1..500): a regime TRANSITION observable at ``t``: 1 when the state holds at ``t`` and began at
  most ``within - 1`` bars earlier (the state did not hold ``within`` bars ago or since), else 0.

Warm-up (explicit, fail closed): every regime series is ``None`` before ``WARMUP_BARS`` bars of the loaded window (the
EMA50 seed, 10 x 50 bars, and the 500-bar volatility window of converged Wilder ATR values, 500 + 20 x 14 bars), and while ``regimes`` reports
``warmup``. A ``None`` operand makes a condition false (the engine's rule), so a missing feature never opens a trade.

Parity: live and historical values agree once both windows hold ``WARMUP_BARS`` bars before the decision bar (the EMA
seed's influence decays below 1e-8; the percentile window is the same 500 bars) - ``tests`` pin it.
"""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping, Sequence
from datetime import UTC, datetime
from typing import Any, Final

from maq_api.research import regimes

FEATURE_SET: Final = "techi-features-regime/1"
REGIME_FORMAT: Final = regimes.FORMAT
#: the frozen techi-regime/1 parameters this feature set reads (a change of them is a new feature set)
PARAMS_SHA256: Final = regimes.sha256(dict(regimes.PARAMS["causal"]))
TREND_FLAGS: Final = ("trend_up", "trend_down", "range", "transition")
STRUCTURE_FLAGS: Final = ("trending", "ranging")
VOL_FLAGS: Final = ("vol_low", "vol_normal", "vol_high")
FLAGS: Final = (*TREND_FLAGS, *STRUCTURE_FLAGS, *VOL_FLAGS)
VALUES: Final = ("efficiency", "vol_pct", "ema_slope_atr")
FEATURES: Final = (*FLAGS, *VALUES)
WITHIN_MAX: Final = 500
_C = regimes.PARAMS["causal"]
#: explicit warm-up: max(10 x EMA period, volatility window + 20 x ATR period). The Wilder ATR seed decays as
#: (13/14)^k, so the trailing 500-bar percentile window holds only converged values (< 1e-8 seed influence) from here
WARMUP_BARS: Final = max(10 * int(_C["ema_period"]), int(_C["volatility_window_bars"]) + 20 * int(_C["atr_period"]))


def operand_class(feature: str) -> str:
    return "flag" if feature in FLAGS else "unitless"


def _features(times: Sequence[datetime], prices: Mapping[str, Sequence[float]],
              cache: MutableMapping[str, Any]) -> regimes.CausalFeatures:  # fmt: skip
    key = "regime_features"
    if key not in cache:
        aware = bool(times) and times[0].tzinfo is not None
        bars = regimes.Bars(time=[t.astimezone(UTC) for t in times] if aware else list(times), open=prices["open"],
                            high=prices["high"], low=prices["low"], close=prices["close"],
                            clock="utc" if aware else "server_unverified")  # fmt: skip
        cache[key] = regimes.decision_inputs(regimes.causal_features(bars))
    out = cache[key]
    assert isinstance(out, regimes.CausalFeatures)
    return out


def _state(features: regimes.CausalFeatures, feature: str, i: int) -> bool | None:
    if feature in TREND_FLAGS:
        s = features.trend_state[i]
        return None if s == "warmup" else s == feature
    if feature in STRUCTURE_FLAGS:
        s = features.structure[i]
        return None if s == "warmup" else s == feature
    s = features.volatility_state[i]
    return None if s == "warmup" else s == feature[len("vol_"):]


def series(feature: str, times: Sequence[datetime], prices: Mapping[str, Sequence[float]], *,
           within: int | None = None, cache: MutableMapping[str, Any] | None = None) -> list[float | None]:  # fmt: skip
    """The per-bar series of one regime feature (``None`` = undefined: warm-up or missing input)."""
    if feature not in FEATURES:
        raise ValueError(f"not a {FEATURE_SET} feature: {feature!r}")
    if within is not None and (feature not in FLAGS or not 1 <= within <= WITHIN_MAX):
        raise ValueError(f"within: 1..{WITHIN_MAX}, for a state flag only")
    f = _features(times, prices, {} if cache is None else cache)
    n = len(times)
    out: list[float | None] = [None] * n
    if feature in VALUES:
        raw = {"efficiency": f.efficiency, "vol_pct": f.volatility_percentile, "ema_slope_atr": f.ema_slope_atr}[feature]
        for i in range(WARMUP_BARS, n):
            out[i] = raw[i]
        return out
    states = [_state(f, feature, i) for i in range(n)]
    for i in range(WARMUP_BARS, n):
        s = states[i]
        if s is None:
            continue
        if within is None:
            out[i] = 1.0 if s else 0.0
            continue
        start = i - within
        if start < 0 or any(states[j] is None for j in range(start, i + 1)):
            continue  # the transition is not observable yet: undefined, never guessed
        began_recently = s and not all(states[j] for j in range(start, i + 1))
        out[i] = 1.0 if began_recently else 0.0
    return out


def compute(spec_ind: Any, times: Sequence[datetime], prices: Mapping[str, Sequence[float]],
            cache: MutableMapping[str, Any]) -> tuple[list[float | None], int]:  # fmt: skip
    """``(series, first usable index)`` of one ``regime`` indicator of a ``techi-strategy/4`` version."""
    values = series(spec_ind.feature, times, prices, within=spec_ind.within, cache=cache)
    first = next((i for i, v in enumerate(values) if v is not None), len(values))
    return values, max(first, WARMUP_BARS)


def describe() -> dict[str, Any]:
    """The registry entry of this feature set (provenance, causality, warm-up)."""
    return {"id": FEATURE_SET, "kind": "derived_from_price", "source": "the campaign's own XAUUSD bars",
            "definition": REGIME_FORMAT, "params_sha256": PARAMS_SHA256, "features": list(FEATURES),
            "flags": list(FLAGS), "values": list(VALUES), "within_max": WITHIN_MAX, "warmup_bars": WARMUP_BARS,
            "causal": "value at bar t from bars 0..t only (techi-regime/1 causal_features); retrospective labels refused",
            "missing": "None before warm-up or while an input is undefined: the condition is false (fail closed)",
            "live_parity": f"identical once {WARMUP_BARS} bars precede the decision bar"}  # fmt: skip
