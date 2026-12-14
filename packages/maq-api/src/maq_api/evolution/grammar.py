"""SF2-02: the local typed grammar of Strategy Factory 2.0 (``techi-local-grammar/1``).

A pure, deterministic, offline sampler of strategy candidates: no AI call, no I/O, no ``eval`` / ``exec``. Every
candidate is a canonical ``AiCandidateV8`` dict (``factory.candidates``) whose bounds come from the campaign's own
``allowed_values_v8`` record (the same validator the AI generator is held to) narrowed by the grammar's finite grids.
A candidate is data: it is validated by the existing models and assembled by ``candidates.assemble``; an invalid one
is refused (never repaired). The grammar's canonical description is frozen into pre-registrations by its sha256.
"""

from __future__ import annotations

import copy
import hashlib
import json
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from pydantic import ValidationError

from maq_api.factory import candidates as cands
from maq_api.factory.campaign import PARITY_INDICATORS
from maq_api.factory.spec import load
from maq_api.research import styles

GRAMMAR_FORMAT: Final = "techi-local-grammar/1"
EVIDENCE_REF: Final = "local:grammar"

Cond = dict[str, Any]

# --------------------------------------------------------------------------- fixed grammar elements
#: the mirror image of a price level / directional operand (a sell rule is the buy rule reflected)
MIRROR: Final[dict[str, str]] = {
    "high": "low", "low": "high", "hh20": "ll20", "ll20": "hh20", "hh50": "ll50", "ll50": "hh50",
    "bb20_upper": "bb20_lower", "bb20_lower": "bb20_upper", "asia_high": "asia_low", "asia_low": "asia_high",
    "prev_day_high": "prev_day_low", "prev_day_low": "prev_day_high", "plus_di14": "minus_di14",
    "minus_di14": "plus_di14",
}  # fmt: skip
#: SF2.2 (audit F14) session-range extension of the local grammar: the completed London and New York opening ranges
#: (``session_high`` / ``session_low`` over a DST-aware local clock window, frozen once the window completes; the
#: research engine executes them, never MQL5-verified). Used only by grammars built with ``session_ranges=True``
#: (SF2.2 campaigns): every earlier grammar, its sha256 and the AI generator's allowed values stay byte-identical.
SESSION_RANGES_V22: Final[dict[str, dict[str, Any]]] = {
    "london_high": {"kind": "session_high", "period": 1, "source": "close", "exclude_current": False,
                    "clock": "london", "start": "07:00", "end": "10:00"},
    "london_low": {"kind": "session_low", "period": 1, "source": "close", "exclude_current": False,
                   "clock": "london", "start": "07:00", "end": "10:00"},
    "ny_high": {"kind": "session_high", "period": 1, "source": "close", "exclude_current": False,
                "clock": "new_york", "start": "08:00", "end": "11:00"},
    "ny_low": {"kind": "session_low", "period": 1, "source": "close", "exclude_current": False,
               "clock": "new_york", "start": "08:00", "end": "11:00"},
}  # fmt: skip
SESSION_MIRROR_V22: Final[dict[str, str]] = {"london_high": "london_low", "london_low": "london_high",
                                             "ny_high": "ny_low", "ny_low": "ny_high"}  # fmt: skip
#: Market Intelligence P1: the causal regime extension (feature set techi-features-regime/1, techi-strategy/4). Used
#: only by grammars built with ``regimes=True`` (campaigns with ``information: price_regimes``): every earlier grammar,
#: its sha256 and the default AI generator's allowed values stay byte-identical. Regime conditions are CONTEXT filters
#: (never an entry trigger): a price mechanism still opens the trade.
REGIME_MIRROR_V4: Final[dict[str, str]] = {"rg_trend_up": "rg_trend_down", "rg_trend_down": "rg_trend_up",
                                           "rg_trend_up_new": "rg_trend_down_new",
                                           "rg_trend_down_new": "rg_trend_up_new"}  # fmt: skip
#: regime contexts per mechanism family (buy side; the sell side is mirrored): the economically matching regimes only
REGIME_CONTEXTS_BY_FAMILY: Final[dict[str, tuple[str, ...]]] = {
    "trend_following": ("regime_trend", "regime_new_trend", "regime_trending", "regime_vol_not_low"),
    "momentum": ("regime_trend", "regime_trending", "regime_vol_not_low", "regime_efficiency"),
    "breakout": ("regime_vol_low", "regime_new_trend", "regime_trending", "regime_vol_not_low"),
    "pullback": ("regime_trend", "regime_trending", "regime_efficiency"),
    "mean_reversion": ("regime_range", "regime_ranging", "regime_vol_not_high"),
    "volatility_filtered": ("regime_vol_low", "regime_vol_high", "regime_trending"),
}  # fmt: skip
REGIME_PROBABILITY: Final = 0.7  # the share of drawn structures that carry one regime context (regimes grammars)
#: Market Intelligence P2: the cross-asset extension (``external``): one context filter, never a trigger. USD weakness
#: (buy) / strength (sell, mirrored) and a positive gold-silver co-movement (the same on both sides)
EXTERNAL_NONDIRECTIONAL: Final = ("x_xau_xag_corr",)
EXTERNAL_PROBABILITY: Final = 0.5
FLIP: Final[dict[str, str]] = {"gt": "lt", "lt": "gt", "ge": "le", "le": "ge", "cross_above": "cross_below",
                               "cross_below": "cross_above"}  # fmt: skip
#: oscillators read as 0-100 strength with a mirror 100 - x (the directional indices are renamed instead)
REFLECTED_OSCILLATORS: Final = ("rsi14",)
NON_DIRECTIONAL: Final = ("adx14",)  # the same condition on both sides
DIRECTIONAL_INDEX: Final = ("plus_di14", "minus_di14")
#: entry time windows (whole hours: on every M5 / M15 / H1 bar grid) and session-exit windows per clock
TIME_WINDOWS: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    "london": (("07:00", "11:00"), ("08:00", "12:00"), ("07:00", "16:00")),
    "new_york": (("08:00", "12:00"), ("09:00", "16:00")),
    "utc": (("00:00", "07:00"), ("12:00", "17:00")),
}
SESSION_EXITS: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    "london": (("07:00", "17:00"),),
    "new_york": (("08:00", "17:00"),),
    "utc": (("00:00", "21:00"),),
}
MAX_BARS_GRID: Final = (1, 2, 3, 4, 6, 8, 12, 16, 24, 36, 48, 72, 96, 120, 144, 168, 192, 240, 288)
ACTIVATION_GRID: Final = (0.0, 0.5, 1.0, 1.5, 2.0, 3.0)
BREAKEVEN_OFFSET_GRID: Final = (0.0, 0.1, 0.25, 0.5)
#: sampling preferences inside the full grids (the operators may move anywhere on a grid)
SAMPLE_RANGES: Final[dict[str, tuple[float, float]]] = {
    "stop_loss_atr": (0.75, 3.0), "take_profit_atr": (1.0, 6.0), "trailing_atr": (1.0, 3.5),
    "breakeven_trigger_atr": (0.5, 3.0),
}  # fmt: skip
EXIT_STYLES: Final = ("target", "signal", "trail", "time")
EXIT_STYLE_WEIGHTS: Final = (45, 20, 20, 15)
ONE_SIDED_PROBABILITY: Final = 0.1
TIME_WINDOW_PROBABILITY: Final = 0.2
MAX_EXIT_WHEN_CONDITIONS: Final = 2
SAMPLE_ATTEMPTS: Final = 64

FAMILY_TEXT: Final[dict[str, str]] = {
    "trend_following": "Trend following",
    "momentum": "Momentum continuation",
    "mean_reversion": "Mean reversion",
    "pullback": "Pullback in a trend",
    "breakout": "Breakout",
    "volatility_filtered": "Volatility-filtered entry",
}
REGIME_TEXT: Final[dict[str, str]] = {
    "trend_following": "a persistent directional trend",
    "momentum": "directional momentum that continues for several bars",
    "mean_reversion": "a ranging market where stretched prices revert",
    "pullback": "a trend with shallow pullbacks",
    "breakout": "range expansion after a level is broken",
    "volatility_filtered": "a volatility regime change that precedes a move",
}
OP_TEXT: Final[dict[str, str]] = {"gt": ">", "lt": "<", "ge": ">=", "le": "<=", "cross_above": "crosses above",
                                  "cross_below": "crosses below"}  # fmt: skip


def _frange(lo: float, hi: float, step: float) -> tuple[float, ...]:
    n = round((hi - lo) / step)
    return tuple(round(lo + i * step, 4) for i in range(n + 1))


def _within(
    values: Sequence[float], lo: float, hi: float, *, exclusive: bool = False
) -> tuple[float, ...]:
    if exclusive:
        return tuple(v for v in values if lo < v < hi)
    return tuple(v for v in values if lo <= v <= hi)


@dataclass(frozen=True)
class Grammar:
    """The frozen local grammar of one template (timeframe) and campaign exit bounds (and optional style)."""

    timeframe: str
    style: str | None
    allowed: dict[str, Any]
    catalog: dict[str, dict[str, Any]]
    classes: dict[str, str]  # operand -> price / volatility / oscillator / unitless
    operands: dict[str, tuple[str, ...]]  # class -> operands
    ops: tuple[str, ...]
    numbers: dict[str, tuple[float, ...]]  # oscillator / adx / zscore thresholds
    bands: dict[str, tuple[float, ...]]  # price / volatility {factor, of} factors
    exits: dict[str, tuple[float, ...]]  # stop_loss_atr / take_profit_atr / max_bars
    management: dict[str, tuple[float, ...]]
    time_windows: dict[str, tuple[tuple[str, str], ...]]
    session_exits: dict[str, tuple[tuple[str, str], ...]]
    max_conditions: int
    max_indicators: int
    max_exit_conditions: int = MAX_EXIT_WHEN_CONDITIONS
    archetypes: tuple[str, ...] = field(default=())
    #: SF2.2 extensions (absent = the earlier grammar, byte for byte): ``session_ranges``; Market Intelligence P1:
    #: ``regimes``
    extensions: tuple[str, ...] = field(default=())
    #: Market Intelligence MI-02: the common eligibility floor stamped on every assembled specification (absent =
    #: each specification's own indicator warm-up; the description and sha256 are then unchanged)
    min_history_bars: int | None = None

    @property
    def bounds(self) -> dict[str, Any]:
        """The exit bounds the validator checks (``semantic_problems_v8``)."""
        return dict(self.allowed["exits"])

    def number_grid(self, operand: str) -> tuple[float, ...]:
        if operand == "adx14":
            return self.numbers["adx"]
        if self.classes.get(operand) in ("flag", "fraction"):  # regimes extension only
            return self.numbers[str(self.classes[operand])]
        return self.numbers["zscore" if self.classes.get(operand) == "unitless" else "oscillator"]

    def band_grid(self, cls: str) -> tuple[float, ...]:
        return self.bands["volatility" if cls == "volatility" else "price"]


def build_grammar(template_spec: Mapping[str, Any], exit_bounds: Mapping[str, Any], *, style: str | None = None,
                  max_conditions: int = 4, max_indicators: int = 8, session_ranges: bool = False,
                  regimes: bool = False, min_history_bars: int | None = None,
                  external: bool = False) -> Grammar:  # fmt: skip
    """The grammar of ``template_spec`` under the campaign ``exit_bounds`` (a style replaces ``max_bars`` with its
    holding range on the template timeframe, as the research campaign does)."""
    timeframe = str(template_spec.get("timeframe") or "")
    bounds = {k: list(exit_bounds[k]) for k in ("stop_loss_atr", "take_profit_atr", "max_bars")}
    if style is not None:
        narrowed = styles.exit_bounds(style, timeframe)
        if narrowed is None:
            raise ValueError(f"the {style} style does not cover {timeframe} templates")
        bounds.update({k: list(v) for k, v in narrowed.items()})
    if not 1 <= max_conditions <= cands.MAX_CONDITIONS:
        raise ValueError(f"max_conditions: 1 to {cands.MAX_CONDITIONS}")
    if not 2 <= max_indicators <= cands.MAX_INDICATORS_V8:
        raise ValueError(f"max_indicators: 2 to {cands.MAX_INDICATORS_V8}")
    allowed = cands.allowed_values_v8(template_spec, PARITY_INDICATORS, bounds, max_candidates=10)
    catalog = {k: dict(v) for k, v in allowed["indicator_definitions"].items()}
    extensions: tuple[str, ...] = ()
    if session_ranges and timeframe in ("M5", "M15", "H1"):  # SF2.2 F14: bar-aligned intraday windows only
        catalog.update({k: dict(v) for k, v in SESSION_RANGES_V22.items()})
        extensions = ("session_ranges",)
    if regimes:  # Market Intelligence P1: causal regime contexts (techi-strategy/4)
        catalog.update({k: dict(v) for k, v in cands.REGIME_INDICATORS_V4.items()})
        extensions = (*extensions, "regimes")
    if external:  # Market Intelligence P2: cross-asset contexts (techi-strategy/4 external kind)
        catalog.update({k: dict(v) for k, v in cands.EXTERNAL_INDICATORS_V4.items()})
        extensions = (*extensions, "external")
    classes = cands.operand_classes_v8(set(catalog))
    operands = {k: tuple(v) for k, v in allowed["operands"].items()}
    if "session_ranges" in extensions:  # v03.19.3: only the session-range extension adds its price operands
        operands["price"] = (*operands["price"], *SESSION_RANGES_V22)
    osc_lo, osc_hi = allowed["oscillator_number_exclusive"]
    z_lo, z_hi = allowed["zscore_number_inclusive"]
    p_lo, p_hi = allowed["price_band_factor"]
    v_lo, v_hi = allowed["volatility_band_factor"]
    sl, tp, mb = bounds["stop_loss_atr"], bounds["take_profit_atr"], bounds["max_bars"]
    bars = sorted({int(mb[0]), int(mb[1]), *(b for b in MAX_BARS_GRID if mb[0] <= b <= mb[1])})
    man = allowed["management"]
    tr_lo, tr_hi = man["trailing_atr"]
    be_lo, be_hi = man["breakeven_trigger_atr"]
    g = Grammar(
        timeframe=timeframe,
        style=style,
        allowed=allowed,
        catalog=catalog,
        classes=classes,
        operands=operands,
        ops=tuple(allowed["ops"]),
        numbers={"oscillator": _within(_frange(20, 80, 5), osc_lo, osc_hi, exclusive=True),
                 "adx": _within(_frange(15, 40, 5), osc_lo, osc_hi, exclusive=True),
                 "zscore": _within(_frange(-3, 3, 0.5), z_lo, z_hi),
                 **({"flag": (1.0,), "fraction": _frange(0.1, 0.9, 0.1)} if regimes else {})},
        bands={"price": tuple(v for v in _frange(p_lo, p_hi, 0.01) if v != 1.0),
               "volatility": tuple(v for v in _frange(v_lo, v_hi, 0.1) if v != 1.0)},
        exits={"stop_loss_atr": _within(_frange(0.25, 20, 0.25), sl[0], sl[1]),
               "take_profit_atr": _within(_frange(0.25, 50, 0.25), tp[0], tp[1]),
               "max_bars": tuple(float(b) for b in bars)},
        management={"trailing_atr": _within(_frange(0.25, 20, 0.25), tr_lo, tr_hi),
                    "trailing_activation_atr": ACTIVATION_GRID,
                    "breakeven_trigger_atr": _within(_frange(0.5, 20, 0.5), be_lo, be_hi),
                    "breakeven_offset_atr": BREAKEVEN_OFFSET_GRID},
        time_windows={k: v for k, v in TIME_WINDOWS.items() if k in allowed["time_windows"]["clocks"]},
        session_exits={k: v for k, v in SESSION_EXITS.items() if k in man["session_exit_clocks"]},
        max_conditions=max_conditions,
        max_indicators=max_indicators,
        extensions=extensions,
        min_history_bars=min_history_bars,
    )  # fmt: skip
    if not all(g.exits[k] for k in ("stop_loss_atr", "take_profit_atr", "max_bars")):
        raise ValueError(f"the exit bounds leave an empty grid: {bounds}")
    return Grammar(**{**g.__dict__, "archetypes": tuple(a for a in ARCHETYPES if _available(g, a))})


def describe(g: Grammar) -> dict[str, Any]:
    """The canonical JSON description of the grammar (what a pre-registration freezes)."""
    return {"format": GRAMMAR_FORMAT, "timeframe": g.timeframe, "style": g.style, "allowed": g.allowed,
            "classes": g.classes, "operands": {k: list(v) for k, v in g.operands.items()}, "ops": list(g.ops),
            "numbers": {k: list(v) for k, v in g.numbers.items()}, "bands": {k: list(v) for k, v in g.bands.items()},
            "exits": {k: list(v) for k, v in g.exits.items()},
            "management": {k: list(v) for k, v in g.management.items()},
            "time_windows": {k: [list(w) for w in v] for k, v in g.time_windows.items()},
            "session_exits": {k: [list(w) for w in v] for k, v in g.session_exits.items()},
            "limits": {"max_conditions": g.max_conditions, "max_indicators": g.max_indicators,
                       "max_exit_conditions": g.max_exit_conditions},
            "archetypes": {a: ARCHETYPES[a][0] for a in g.archetypes},
            "sampling": {"ranges": {k: list(v) for k, v in SAMPLE_RANGES.items()},
                         "exit_styles": dict(zip(EXIT_STYLES, EXIT_STYLE_WEIGHTS, strict=True)),
                         "one_sided": ONE_SIDED_PROBABILITY, "time_window": TIME_WINDOW_PROBABILITY},
            "mirror": MIRROR,
            **({"extensions": _extensions(g)} if g.extensions else {}),
            **({"eligibility": {"min_history_bars": g.min_history_bars}} if g.min_history_bars else {})}  # fmt: skip


def _extensions(g: Grammar) -> dict[str, Any]:
    """The frozen description of the grammar's extensions (a session-ranges-only grammar is described exactly as
    before the regime extension existed)."""
    out: dict[str, Any] = {}
    if "session_ranges" in g.extensions:
        out.update({"session_ranges": {k: SESSION_RANGES_V22[k] for k in sorted(SESSION_RANGES_V22)},
                    "mirror": SESSION_MIRROR_V22})  # fmt: skip
    if "external" in g.extensions:
        out["external"] = {"feature_set": "techi-features-crossasset/1",
                           "indicators": {k: cands.EXTERNAL_INDICATORS_V4[k] for k in sorted(cands.EXTERNAL_INDICATORS_V4)},
                           "nondirectional": list(EXTERNAL_NONDIRECTIONAL), "probability": EXTERNAL_PROBABILITY}
    if "regimes" in g.extensions:
        out["regimes"] = {"feature_set": "techi-features-regime/1",
                          "indicators": {k: cands.REGIME_INDICATORS_V4[k] for k in sorted(cands.REGIME_INDICATORS_V4)},
                          "mirror": REGIME_MIRROR_V4, "by_family": {k: list(v) for k, v in
                                                                   REGIME_CONTEXTS_BY_FAMILY.items()},
                          "probability": REGIME_PROBABILITY}  # fmt: skip
    return out


def grammar_sha256(g: Grammar) -> str:
    body = json.dumps(describe(g), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(body.encode()).hexdigest()


def rng_for(*parts: str | int) -> random.Random:
    """A generator seeded by the sha256 of the ``|``-joined parts (stable across processes and platforms)."""
    seed = int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest(), 16)
    return random.Random(seed)  # noqa: S311 (a research sampler, not a secret)


# --------------------------------------------------------------------------- conditions
def cond(op: str, left: str, right: Any) -> Cond:
    return {"op": op, "left": left, "right": right}


def between(left: str, low: float, high: float) -> Cond:
    return {"op": "between", "left": left, "low": float(low), "high": float(high)}


def scaled(op: str, left: str, factor: float, of: str) -> Cond:
    return {"op": op, "left": left, "right": {"factor": round(float(factor), 4), "of": of}}


def _has(g: Grammar, *names: str) -> bool:
    return all(n in cands.OHLC or n in g.catalog for n in names)


def pick(
    rng: random.Random, values: Sequence[Any], lo: float | None = None, hi: float | None = None
) -> Any:
    inner = [v for v in values if (lo is None or v >= lo) and (hi is None or v <= hi)]
    return rng.choice(inner or list(values))


def mirror_condition(c: Cond, g: Grammar) -> Cond:
    """The sell-side image of a buy-side condition (and back): price levels reflected (high <-> low, upper <-> lower,
    the op flipped, a band factor f -> 2 - f), rsi14 x -> 100 - x, a z-score negated, +DI <-> -DI renamed; ADX and
    volatility conditions are the same on both sides."""
    out = copy.deepcopy(c)
    left = str(c["left"])
    cls = g.classes.get(left, "price" if left in cands.OHLC else "")
    if left in EXTERNAL_NONDIRECTIONAL:  # gold-silver co-movement: the same condition on both sides
        return out
    if cls in ("flag", "fraction"):  # a regime: up <-> down trend renamed, every other regime is the same both sides
        out["left"] = REGIME_MIRROR_V4.get(left, left)
        return out
    if cls == "volatility" or left in NON_DIRECTIONAL:
        return out
    if left in DIRECTIONAL_INDEX:
        out["left"] = MIRROR[left]
        if isinstance(c.get("right"), str):
            out["right"] = MIRROR.get(c["right"], c["right"])
        return out
    out["op"] = FLIP.get(str(c["op"]), c["op"])
    right = c.get("right")
    if c["op"] == "between":
        lo, hi = float(c["low"]), float(c["high"])
        lo, hi = (100.0 - hi, 100.0 - lo) if cls == "oscillator" else (-hi, -lo)
        out["low"], out["high"] = round(lo, 4), round(hi, 4)
        return out
    out["left"] = MIRROR.get(left, SESSION_MIRROR_V22.get(left, left))
    if isinstance(right, bool) or right is None:
        return out
    if isinstance(right, int | float):
        if cls == "oscillator":
            out["right"] = round(100.0 - float(right), 4)
        else:
            out["right"] = round(-float(right), 4)
    elif isinstance(right, str):
        out["right"] = MIRROR.get(right, SESSION_MIRROR_V22.get(right, right))
    elif isinstance(right, Mapping):
        factor = float(right["factor"])
        out["right"] = {"factor": round(2.0 - factor, 4) if cls == "price" else factor,
                        "of": MIRROR.get(str(right["of"]), right["of"])}  # fmt: skip
    return out


def referenced(cand: Mapping[str, Any]) -> list[str]:
    """Every operand the candidate's entry and exit conditions read (in order, without repeats)."""
    names: list[str] = []
    conds = [c for e in cand.get("entries") or [] for c in e.get("all") or []]
    man = (cand.get("exits") or {}).get("management") or {}
    conds += [c for r in man.get("exit_when") or [] for c in r.get("all") or []]
    for c in conds:
        right = c.get("right")
        for n in (c.get("left"), right.get("of") if isinstance(right, Mapping) else right):
            if isinstance(n, str) and n not in names:
                names.append(n)
    return names


# --------------------------------------------------------------------------- context and trigger pieces (buy side)
Piece = Callable[[random.Random, "Grammar"], Cond | None]


def _ctx_trend_stack(rng: random.Random, g: Grammar) -> Cond | None:
    return cond("gt", "ema20", "ema50") if _has(g, "ema20", "ema50") else None


def _ctx_long_trend(rng: random.Random, g: Grammar) -> Cond | None:
    options = [p for p in (("close", "ema200"), ("ema50", "ema200")) if _has(g, *p)]
    return cond("gt", *rng.choice(options)) if options else None


def _ctx_htf_trend(rng: random.Random, g: Grammar) -> Cond | None:
    return cond("gt", "close", "ema50_h1") if _has(g, "ema50_h1") else None


def _ctx_adx_trend(rng: random.Random, g: Grammar) -> Cond | None:
    return cond("gt", "adx14", pick(rng, g.numbers["adx"], 20, 30)) if _has(g, "adx14") else None


def _ctx_adx_range(rng: random.Random, g: Grammar) -> Cond | None:
    return cond("lt", "adx14", pick(rng, g.numbers["adx"], 15, 25)) if _has(g, "adx14") else None


def _ctx_di_bias(rng: random.Random, g: Grammar) -> Cond | None:
    return cond("gt", "plus_di14", "minus_di14") if _has(g, "plus_di14", "minus_di14") else None


def _ctx_rsi_bias(rng: random.Random, g: Grammar) -> Cond | None:
    return (
        cond("gt", "rsi14", pick(rng, g.numbers["oscillator"], 50, 60))
        if _has(g, "rsi14")
        else None
    )


def _ctx_rsi_oversold(rng: random.Random, g: Grammar) -> Cond | None:
    return (
        cond("lt", "rsi14", pick(rng, g.numbers["oscillator"], 25, 40))
        if _has(g, "rsi14")
        else None
    )


def _ctx_vol_expansion(rng: random.Random, g: Grammar) -> Cond | None:
    if not _has(g, "atr14", "atr14_sma50"):
        return None
    return scaled("gt", "atr14", pick(rng, g.bands["volatility"], 1.1, 1.5), "atr14_sma50")


def _ctx_vol_compression(rng: random.Random, g: Grammar) -> Cond | None:
    options = []
    if _has(g, "atr14", "atr14_sma50"):
        options.append(("atr14", "atr14_sma50"))
    if _has(g, "stdev20", "atr14"):
        options.append(("stdev20", "atr14"))
    if not options:
        return None
    left, of = rng.choice(options)
    return scaled("lt", left, pick(rng, g.bands["volatility"], 0.6, 0.9), of)


def _ctx_bull_candle(rng: random.Random, g: Grammar) -> Cond | None:
    return cond("gt", "close", "open")


def _ctx_above_average(rng: random.Random, g: Grammar) -> Cond | None:
    options = [n for n in ("ema20", "ema50", "bb20_mid") if _has(g, n)]
    return cond("gt", "close", rng.choice(options)) if options else None


def _rg(name: str, g: Grammar) -> bool:
    return "regimes" in g.extensions and name in g.catalog


def _ctx_regime_trend(rng: random.Random, g: Grammar) -> Cond | None:
    return cond("ge", "rg_trend_up", 1.0) if _rg("rg_trend_up", g) else None


def _ctx_regime_new_trend(rng: random.Random, g: Grammar) -> Cond | None:
    return cond("ge", "rg_trend_up_new", 1.0) if _rg("rg_trend_up_new", g) else None


def _ctx_regime_range(rng: random.Random, g: Grammar) -> Cond | None:
    return cond("ge", "rg_range", 1.0) if _rg("rg_range", g) else None


def _ctx_regime_trending(rng: random.Random, g: Grammar) -> Cond | None:
    return cond("ge", "rg_trending", 1.0) if _rg("rg_trending", g) else None


def _ctx_regime_ranging(rng: random.Random, g: Grammar) -> Cond | None:
    return cond("ge", "rg_ranging", 1.0) if _rg("rg_ranging", g) else None


def _ctx_regime_vol_low(rng: random.Random, g: Grammar) -> Cond | None:
    return cond("ge", "rg_vol_low", 1.0) if _rg("rg_vol_low", g) else None


def _ctx_regime_vol_high(rng: random.Random, g: Grammar) -> Cond | None:
    return cond("ge", "rg_vol_high", 1.0) if _rg("rg_vol_high", g) else None


def _ctx_regime_vol_not_low(rng: random.Random, g: Grammar) -> Cond | None:
    return cond("gt", "rg_vol_pct", pick(rng, g.numbers["fraction"], 0.2, 0.4)) if _rg("rg_vol_pct", g) else None


def _ctx_regime_vol_not_high(rng: random.Random, g: Grammar) -> Cond | None:
    return cond("lt", "rg_vol_pct", pick(rng, g.numbers["fraction"], 0.6, 0.8)) if _rg("rg_vol_pct", g) else None


def _ctx_regime_efficiency(rng: random.Random, g: Grammar) -> Cond | None:
    return cond("gt", "rg_efficiency", pick(rng, g.numbers["fraction"], 0.2, 0.4)) if _rg("rg_efficiency", g) else None


def _ctx_ext_usd_weak(rng: random.Random, g: Grammar) -> Cond | None:
    ok = "external" in g.extensions and "x_usd_ret_z" in g.catalog
    return cond("lt", "x_usd_ret_z", pick(rng, g.numbers["zscore"], -1.5, -0.5)) if ok else None


def _ctx_ext_silver_confirms(rng: random.Random, g: Grammar) -> Cond | None:
    ok = "external" in g.extensions and "x_xau_xag_corr" in g.catalog
    return cond("gt", "x_xau_xag_corr", pick(rng, g.numbers["zscore"], 0.0, 0.5)) if ok else None


EXTERNAL_CONTEXTS: Final[dict[str, Piece]] = {"ext_usd_weak": _ctx_ext_usd_weak,
                                               "ext_silver_confirms": _ctx_ext_silver_confirms}  # fmt: skip


#: Market Intelligence P1 regime contexts (regimes grammars only; never in ``CONTEXTS``, whose sorted names drive the
#: earlier grammars' random draws)
REGIME_CONTEXTS: Final[dict[str, Piece]] = {
    "regime_trend": _ctx_regime_trend, "regime_new_trend": _ctx_regime_new_trend, "regime_range": _ctx_regime_range,
    "regime_trending": _ctx_regime_trending, "regime_ranging": _ctx_regime_ranging,
    "regime_vol_low": _ctx_regime_vol_low, "regime_vol_high": _ctx_regime_vol_high,
    "regime_vol_not_low": _ctx_regime_vol_not_low, "regime_vol_not_high": _ctx_regime_vol_not_high,
    "regime_efficiency": _ctx_regime_efficiency,
}  # fmt: skip

CONTEXTS: Final[dict[str, Piece]] = {
    "trend_stack": _ctx_trend_stack, "long_trend": _ctx_long_trend, "htf_trend": _ctx_htf_trend,
    "adx_trend": _ctx_adx_trend, "adx_range": _ctx_adx_range, "di_bias": _ctx_di_bias, "rsi_bias": _ctx_rsi_bias,
    "rsi_oversold": _ctx_rsi_oversold, "vol_expansion": _ctx_vol_expansion, "vol_compression": _ctx_vol_compression,
    "bull_candle": _ctx_bull_candle, "above_average": _ctx_above_average,
}  # fmt: skip


def _tr_ma_cross(rng: random.Random, g: Grammar) -> Cond | None:
    pairs = [p for p in (("ema20", "ema50"), ("close", "ema20"), ("close", "ema50"), ("ema50", "ema200"))
             if _has(g, *p)]  # fmt: skip
    return cond("cross_above", *rng.choice(pairs)) if pairs else None


def _tr_di_cross(rng: random.Random, g: Grammar) -> Cond | None:
    return (
        cond("cross_above", "plus_di14", "minus_di14")
        if _has(g, "plus_di14", "minus_di14")
        else None
    )


def _tr_rsi_momentum(rng: random.Random, g: Grammar) -> Cond | None:
    if not _has(g, "rsi14"):
        return None
    grid = g.numbers["oscillator"]
    if rng.random() < 0.5:
        return cond("cross_above", "rsi14", pick(rng, grid, 50, 60))
    low = pick(rng, grid, 50, 60)
    return between("rsi14", low, pick(rng, grid, low + 10, min(low + 20, 80)))


def _tr_channel_breakout(rng: random.Random, g: Grammar) -> Cond | None:
    levels = [n for n in ("hh20", "hh50") if _has(g, n)]
    return cond(rng.choice(("gt", "cross_above")), "close", rng.choice(levels)) if levels else None


def _tr_session_breakout(rng: random.Random, g: Grammar) -> Cond | None:
    levels = [n for n in ("asia_high", "prev_day_high", "london_high", "ny_high") if _has(g, n)]
    return cond(rng.choice(("gt", "cross_above")), "close", rng.choice(levels)) if levels else None


def _tr_band_break(rng: random.Random, g: Grammar) -> Cond | None:
    options: list[Cond] = []
    if _has(g, "bb20_upper"):
        options += [cond("gt", "close", "bb20_upper"), cond("cross_above", "close", "bb20_upper")]
    if _has(g, "zscore20"):
        options.append(cond("gt", "zscore20", pick(rng, g.numbers["zscore"], 1.0, 2.5)))
    return rng.choice(options) if options else None


def _tr_band_fade(rng: random.Random, g: Grammar) -> Cond | None:
    options: list[Cond] = []
    if _has(g, "bb20_lower"):
        options += [cond("lt", "close", "bb20_lower"), cond("lt", "low", "bb20_lower")]
    if _has(g, "zscore20"):
        options.append(cond("lt", "zscore20", pick(rng, g.numbers["zscore"], -3.0, -1.5)))
    return rng.choice(options) if options else None


def _tr_rsi_reversion(rng: random.Random, g: Grammar) -> Cond | None:
    if not _has(g, "rsi14"):
        return None
    op = rng.choice(("lt", "cross_above"))
    return cond(op, "rsi14", pick(rng, g.numbers["oscillator"], 20, 35))


def _tr_pullback(rng: random.Random, g: Grammar) -> Cond | None:
    averages = [n for n in ("ema20", "ema50") if _has(g, n)]
    if not averages:
        return None
    return cond(rng.choice(("lt", "le")), "low", rng.choice(averages))


def _tr_candle(rng: random.Random, g: Grammar) -> Cond | None:
    return cond("gt", "close", "open")


TRIGGERS: Final[dict[str, Piece]] = {
    "ma_cross": _tr_ma_cross, "di_cross": _tr_di_cross, "rsi_momentum": _tr_rsi_momentum,
    "channel_breakout": _tr_channel_breakout, "session_breakout": _tr_session_breakout,
    "band_break": _tr_band_break, "band_fade": _tr_band_fade, "rsi_reversion": _tr_rsi_reversion,
    "pullback": _tr_pullback, "candle": _tr_candle,
}  # fmt: skip

#: archetype -> (family, triggers (one is drawn), mandatory contexts, optional contexts, exit-signal kind)
ARCHETYPES: Final[dict[str, tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...], str]]] = {
    "ma_cross": ("trend_following", ("ma_cross",), (),
                 ("adx_trend", "long_trend", "htf_trend", "rsi_bias", "di_bias", "vol_expansion"), "trend"),
    "di_cross": ("trend_following", ("di_cross",), (),
                 ("adx_trend", "trend_stack", "long_trend", "htf_trend"), "trend"),
    "rsi_momentum": ("momentum", ("rsi_momentum",), (),
                     ("trend_stack", "long_trend", "adx_trend", "htf_trend", "bull_candle", "vol_expansion"), "trend"),
    "channel_breakout": ("breakout", ("channel_breakout",), (),
                         ("trend_stack", "adx_trend", "vol_expansion", "rsi_bias", "long_trend"), "trend"),
    "session_breakout": ("breakout", ("session_breakout",), (),
                         ("trend_stack", "adx_trend", "vol_expansion", "bull_candle", "long_trend"), "trend"),
    "band_break": ("momentum", ("band_break",), (), ("adx_trend", "trend_stack", "vol_expansion", "di_bias"), "trend"),
    "band_fade": ("mean_reversion", ("band_fade",), (),
                  ("adx_range", "rsi_oversold", "long_trend", "bull_candle", "vol_compression"), "reversion"),
    "rsi_reversion": ("mean_reversion", ("rsi_reversion",), (),
                      ("adx_range", "long_trend", "bull_candle", "vol_compression"), "reversion"),
    "pullback": ("pullback", ("pullback",), ("trend_stack",),
                 ("bull_candle", "rsi_bias", "adx_trend", "long_trend", "htf_trend"), "trend"),
    "volatility_breakout": ("volatility_filtered", ("channel_breakout", "band_break", "ma_cross"),
                            ("vol_compression",), ("trend_stack", "adx_trend", "long_trend"), "trend"),
    "volatility_expansion": ("volatility_filtered", ("candle",), ("vol_expansion",),
                             ("above_average", "trend_stack", "adx_trend", "di_bias"), "trend"),
}  # fmt: skip

#: buy-side exit_when rules per exit-signal kind (each a list of conditions)
EXIT_SIGNALS: Final[dict[str, tuple[tuple[tuple[str, str, Any], ...], ...]]] = {
    "trend": ((("cross_below", "close", "ema20"),), (("lt", "close", "ema50"),), (("cross_below", "ema20", "ema50"),),
              (("cross_below", "plus_di14", "minus_di14"),), (("lt", "rsi14", 45.0),)),
    "reversion": ((("cross_above", "close", "bb20_mid"),), (("gt", "close", "ema20"),), (("gt", "zscore20", 0.0),),
                  (("gt", "rsi14", 55.0),), (("gt", "close", "bb20_mid"),)),
}  # fmt: skip


def _available(g: Grammar, archetype: str) -> bool:
    _, triggers, mandatory, _, _ = ARCHETYPES[archetype]
    probe = random.Random(0)  # noqa: S311 (availability only depends on the catalog, never on the draw)
    return any(TRIGGERS[t](probe, g) is not None for t in triggers) and all(
        CONTEXTS[c](probe, g) is not None for c in mandatory
    )


def family_of(archetype: str) -> str:
    return ARCHETYPES[archetype][0]


def exit_kind(family: str) -> str:
    return "reversion" if family == "mean_reversion" else "trend"


def random_condition(rng: random.Random, g: Grammar) -> Cond | None:
    """One buy-side condition from any context or trigger piece of the grammar (None: the piece is unavailable)."""
    base = sorted([*CONTEXTS, *TRIGGERS])
    name = rng.choice(base)  # the price draw consumes the main stream exactly as in a price-only grammar
    piece = CONTEXTS.get(name) or TRIGGERS[name]
    cond = piece(rng, g)
    extra = sorted(REGIME_CONTEXTS) if "regimes" in g.extensions else []
    extra += sorted(EXTERNAL_CONTEXTS) if "external" in g.extensions else []
    if not extra:
        return cond
    # Research 012 integrity (v03.19.3): whether an extension context replaces the price draw is decided by an
    # INDEPENDENT stream keyed by that draw (same overall share as one uniform pick over all pieces), so the main
    # stream, and every later price draw of the campaign, is identical across the information arms
    xrng = rng_for("extension-condition", name, json.dumps(cond, sort_keys=True), g.timeframe)
    if xrng.random() < len(extra) / (len(base) + len(extra)):
        pick = xrng.choice(extra)
        return (REGIME_CONTEXTS.get(pick) or EXTERNAL_CONTEXTS[pick])(xrng, g)
    return cond


def exit_rule(rng: random.Random, g: Grammar, kind: str) -> list[Cond] | None:
    """One buy-side exit_when condition list of ``kind`` (trend / reversion) the catalog supports."""
    options = [
        r
        for r in EXIT_SIGNALS[kind]
        if all(_has(g, n) for _, a, b in r for n in (a, b) if isinstance(n, str))
    ]
    if not options:
        return None
    return [cond(op, a, b) for op, a, b in rng.choice(options)]


def management_off() -> dict[str, Any]:
    return {"trailing_atr": 0.0, "trailing_activation_atr": 0.0, "breakeven_trigger_atr": 0.0,
            "breakeven_offset_atr": 0.0, "exit_when": [], "session_exit": []}  # fmt: skip


def is_off(man: Mapping[str, Any] | None) -> bool:
    return man is None or not (man.get("trailing_atr") or man.get("breakeven_trigger_atr") or man.get("exit_when")
                               or man.get("session_exit"))  # fmt: skip


def pick_window(
    rng: random.Random, windows: Mapping[str, Sequence[tuple[str, str]]]
) -> dict[str, str]:
    clock = rng.choice(sorted(windows))
    start, end = rng.choice(list(windows[clock]))
    return {"clock": clock, "start": start, "end": end}


def exit_style_of(exits: Mapping[str, Any]) -> str:
    man = exits.get("management") or {}
    if exits.get("take_profit_atr"):
        return "target"
    if man.get("exit_when"):
        return "signal"
    if man.get("trailing_atr"):
        return "trail"
    return "time"


def set_exit_style(rng: random.Random, g: Grammar, exits: dict[str, Any], style: str, sides: Sequence[str],
                   kind: str) -> dict[str, Any] | None:  # fmt: skip
    """``exits`` with exit style ``style`` (the stop and the optional breakeven / session exit kept)."""
    out = copy.deepcopy(exits)
    man = dict(out.get("management") or management_off())
    out["take_profit_atr"] = None
    man["trailing_atr"], man["trailing_activation_atr"], man["exit_when"] = 0.0, 0.0, []
    if style == "target":
        lo, hi = SAMPLE_RANGES["take_profit_atr"]
        out["take_profit_atr"] = pick(rng, g.exits["take_profit_atr"], lo, hi)
    elif style == "signal":
        rule = exit_rule(rng, g, kind)
        if rule is None:
            return None
        man["exit_when"] = [{"side": s, "all": rule if s == "buy" else [mirror_condition(c, g) for c in rule]}
                            for s in sides]  # fmt: skip
    elif style == "trail":
        lo, hi = SAMPLE_RANGES["trailing_atr"]
        man["trailing_atr"] = pick(rng, g.management["trailing_atr"], lo, hi)
        man["trailing_activation_atr"] = rng.choice(g.management["trailing_activation_atr"])
    if out.get("max_bars") is None and (style == "time" or g.style is not None):
        out["max_bars"] = int(rng.choice(g.exits["max_bars"]))
    out["management"] = None if is_off(man) else man
    return out


def sample_exits(
    rng: random.Random, g: Grammar, sides: Sequence[str], kind: str
) -> dict[str, Any] | None:
    lo, hi = SAMPLE_RANGES["stop_loss_atr"]
    exits: dict[str, Any] = {"stop_loss_atr": pick(rng, g.exits["stop_loss_atr"], lo, hi), "take_profit_atr": None,
                             "max_bars": None, "management": None}  # fmt: skip
    if g.style is not None or rng.random() < 0.5:
        exits["max_bars"] = int(rng.choice(g.exits["max_bars"]))
    style = rng.choices(EXIT_STYLES, weights=EXIT_STYLE_WEIGHTS)[0]
    out = set_exit_style(rng, g, exits, style, sides, kind)
    if out is None:
        return None
    man = dict(out.get("management") or management_off())
    if rng.random() < 0.2:
        lo, hi = SAMPLE_RANGES["breakeven_trigger_atr"]
        man["breakeven_trigger_atr"] = pick(rng, g.management["breakeven_trigger_atr"], lo, hi)
        man["breakeven_offset_atr"] = rng.choice(
            [v for v in g.management["breakeven_offset_atr"] if v < man["breakeven_trigger_atr"]]
        )
    if rng.random() < 0.1 and g.session_exits:
        man["session_exit"] = [pick_window(rng, g.session_exits)]
    out["management"] = None if is_off(man) else man
    return out


# --------------------------------------------------------------------------- canonical form and texts
def _cond_text(c: Mapping[str, Any]) -> str:
    if c.get("op") == "between":
        return f"{c['left']} in [{c['low']:g}, {c['high']:g}]"
    right = c.get("right")
    if isinstance(right, Mapping):
        rtext = f"{float(right['factor']):g} x {right['of']}"
    elif isinstance(right, float | int):
        rtext = f"{float(right):g}"
    else:
        rtext = str(right)
    return f"{c['left']} {OP_TEXT.get(str(c['op']), c['op'])} {rtext}"


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _texts(d: Mapping[str, Any]) -> dict[str, Any]:
    """Short deterministic texts that state the candidate's own rules (a research hypothesis, never a result)."""
    family = str(d["family"])
    rules = "; ".join(
        f"{e['side']} when " + " and ".join(_cond_text(c) for c in e["all"]) for e in d["entries"]
    )
    ex = d["exits"]
    parts = [f"stop {float(ex['stop_loss_atr']):g} x atr14"]
    if ex.get("take_profit_atr") is not None:
        parts.append(f"target {float(ex['take_profit_atr']):g} x atr14")
    if ex.get("max_bars") is not None:
        parts.append(f"time limit {int(ex['max_bars'])} bars")
    man = ex.get("management") or {}
    if man.get("trailing_atr"):
        parts.append(f"trailing {float(man['trailing_atr']):g} x atr14")
    if man.get("breakeven_trigger_atr"):
        parts.append(f"breakeven after {float(man['breakeven_trigger_atr']):g} x atr14")
    for r in man.get("exit_when") or []:
        parts.append(f"{r['side']} exit when " + " and ".join(_cond_text(c) for c in r["all"]))
    if man.get("session_exit"):
        w = man["session_exit"][0]
        parts.append(f"session exit outside {w['clock']} {w['start']}-{w['end']}")
    windows = d.get("time_windows") or []
    window_text = "; entries only in " + ", ".join(f"{w['clock']} {w['start']}-{w['end']}" for w in windows) \
        if windows else ""  # fmt: skip
    return {
        "hypothesis": _clip(f"{FAMILY_TEXT[family]} (local grammar): {rules}.", 1000),
        "rationale": _clip(f"A rule-based {family.replace('_', ' ')} mechanism drawn from the local typed grammar "
                           f"without an AI call; exits: {', '.join(parts)}{window_text}.", 2000),
        "regime_assumptions": [REGIME_TEXT[family]],
        "indicator_selection": _clip("Indicators read by the rules: " + ", ".join(d["indicators"]), 600),
        "evidence_refs": [EVIDENCE_REF],
        "known_limitations": ["an untested hypothesis generated by the local grammar; no development evidence yet"],
    }  # fmt: skip


def indicators_of(d: Mapping[str, Any], g: Grammar) -> list[str]:
    """atr14 (the exits' unit), every catalog operand the rules read and what those need (``REQUIRES``), sorted."""
    ids = {cands.EXIT_ATR, *(n for n in referenced(d) if n in g.catalog)}
    ids |= {cands.REQUIRES[n] for n in ids if n in cands.REQUIRES}
    return sorted(ids)


def finish(d: Mapping[str, Any], g: Grammar) -> dict[str, Any] | None:
    """The canonical candidate of a structure: entries buy-then-sell, indicators derived from the rules, the texts
    restated from the rules, then the closed model's own dump (None: the model refuses the structure)."""
    body = copy.deepcopy(dict(d))
    body["entries"] = sorted(body.get("entries") or [], key=lambda e: str(e.get("side")))
    man = (body.get("exits") or {}).get("management")
    if man is not None and man.get("exit_when"):
        man["exit_when"] = sorted(man["exit_when"], key=lambda r: str(r.get("side")))
    body["indicators"] = indicators_of(body, g)
    body.setdefault("filters", {})
    body.setdefault("time_windows", None)
    body.setdefault("parameter_space", None)
    body.setdefault("explanation", None)
    try:
        body.update(_texts(body))
        return canonical(body)
    except (ValidationError, KeyError, TypeError, ValueError):
        return None


def canonical(d: Mapping[str, Any]) -> dict[str, Any]:
    """The closed model's JSON dump without nulls, with the optional top-level / exit fields stated as null."""
    model = cands.AiCandidateV8.model_validate(d)
    out = model.model_dump(mode="json", exclude_none=True)
    for key in ("time_windows", "parameter_space", "explanation"):
        out.setdefault(key, None)
    for key in ("take_profit_atr", "max_bars", "management"):
        out["exits"].setdefault(key, None)
    return out


# --------------------------------------------------------------------------- sampling, validation, assembly
def _build(rng: random.Random, g: Grammar, archetype: str) -> dict[str, Any] | None:
    family, triggers, mandatory, optional, kind = ARCHETYPES[archetype]
    usable = [t for t in triggers if TRIGGERS[t](random.Random(0), g) is not None]  # noqa: S311 (availability)
    trigger = TRIGGERS[rng.choice(usable)](rng, g)
    if trigger is None:
        return None
    buy = [trigger]
    for name in mandatory:
        c = CONTEXTS[name](rng, g)
        if c is None:
            return None
        buy.append(c)
    room = g.max_conditions - len(buy)
    extra = [n for n in optional if CONTEXTS[n](random.Random(0), g) is not None]  # noqa: S311 (availability)
    k = min(room, len(extra), rng.choice((0, 1, 1, 2, 2, 3)))
    for name in rng.sample(extra, k) if k > 0 else []:
        c = CONTEXTS[name](rng, g)
        if c is not None:
            buy.append(c)
    if "regimes" in g.extensions:  # Market Intelligence P1 (regimes only)
        # MI-01: an INDEPENDENT stream keyed by the drawn price structure, so the main draw sequence (and with the
        # same seed every price structure) is identical with and without the regime extension (paired arms)
        rrng = rng_for("regime", family, json.dumps(buy, sort_keys=True))
        options = [n for n in REGIME_CONTEXTS_BY_FAMILY.get(family, ()) if REGIME_CONTEXTS[n](random.Random(0), g)]  # noqa: S311
        c = REGIME_CONTEXTS[rrng.choice(options)](rrng, g) if options and rrng.random() < REGIME_PROBABILITY else None
        if c is not None:
            if len(buy) < g.max_conditions:  # never displaces the trigger or a mandatory context
                buy.append(c)
    if "external" in g.extensions:  # Market Intelligence P2 (independent stream, like the regime one)
        xrng = rng_for("external", family, json.dumps(buy, sort_keys=True))
        if xrng.random() < EXTERNAL_PROBABILITY and len(buy) < g.max_conditions:
            c = EXTERNAL_CONTEXTS[xrng.choice(sorted(EXTERNAL_CONTEXTS))](xrng, g)
            if c is not None:
                buy.append(c)
    sides = ["buy", "sell"]
    if rng.random() < ONE_SIDED_PROBABILITY:
        sides = [rng.choice(sides)]
    entries = [
        {"side": s, "all": buy if s == "buy" else [mirror_condition(c, g) for c in buy]}
        for s in sides
    ]
    exits = sample_exits(rng, g, sides, kind)
    if exits is None:
        return None
    windows = None
    if g.time_windows and rng.random() < (
        0.4 if archetype == "session_breakout" else TIME_WINDOW_PROBABILITY
    ):
        windows = [pick_window(rng, g.time_windows)]
    return {"family": family, "entries": entries, "exits": exits, "filters": {}, "time_windows": windows,
            "parameter_space": None, "explanation": None}  # fmt: skip


def sample(rng: random.Random, g: Grammar, *, family: str | None = None) -> dict[str, Any]:
    """One valid canonical candidate (rejection sampling over the grammar: an invalid draw is discarded, never
    repaired). ``family`` restricts the archetypes."""
    pool = [a for a in g.archetypes if family is None or ARCHETYPES[a][0] == family]
    if not pool:
        raise ValueError(f"no grammar archetype for family {family!r} on {g.timeframe}")
    for _ in range(SAMPLE_ATTEMPTS):
        body = _build(rng, g, rng.choice(pool))
        cand = None if body is None else finish(body, g)
        if cand is not None and not validate(cand, g):
            return cand
        # MI-01 (v03.19.2): a structure that fails only because of its added regime / external context (e.g. the 9th
        # indicator above the limit) keeps its price structure without that context: no re-sample, so the main draw
        # sequence stays paired with the price-only arm (re-sampling here shifted every later draw)
        plain = None if body is None else _without_extension_contexts(body)
        if plain is not None:
            cand = finish(plain, g)
            if cand is not None and not validate(cand, g):
                return cand
    raise RuntimeError(
        "the grammar produced no valid candidate (a grammar defect)"
    )  # pragma: no cover


def _without_extension_contexts(body: Mapping[str, Any]) -> dict[str, Any] | None:
    """The body without its regime (``rg_``) / external (``x_``) entry contexts; None when it has none."""
    out = copy.deepcopy(dict(body))
    removed = False
    for e in out.get("entries") or []:
        kept = [c for c in e.get("all") or [] if not str(c.get("left")).startswith(("rg_", "x_"))]
        removed = removed or len(kept) != len(e.get("all") or [])
        e["all"] = kept
    return out if removed else None


def validate(cand: Mapping[str, Any], g: Grammar) -> list[str]:
    """[] when the candidate is a valid v8 candidate of this grammar (the closed model, the v8 semantic rules, the
    explanation rule of an initial generation and the grammar's complexity limits); else the problems."""
    try:
        c = cands.AiCandidateV8.model_validate(dict(cand))
    except ValidationError as error:
        return [f"model: {e['loc']}: {e['msg']}" for e in error.errors()[:10]]
    problems = cands.semantic_problems_v8(c, g.catalog, g.bounds)
    problems += cands.explanation_problems(c, False)
    if c.parameter_space:
        problems += cands.parameter_space_problems(c, g.catalog, g.bounds)
    for e in c.entries:
        if len(e.all) > g.max_conditions:
            problems.append(
                f"grammar: {e.side} has {len(e.all)} conditions (at most {g.max_conditions})"
            )
    if len(c.indicators) > g.max_indicators:
        problems.append(f"grammar: {len(c.indicators)} indicators (at most {g.max_indicators})")
    man = c.exits.management
    for r in man.exit_when if man is not None else []:
        if len(r.all) > g.max_exit_conditions:
            problems.append(
                f"grammar: exit_when {r.side} has more than {g.max_exit_conditions} conditions"
            )
    if g.style is not None and c.exits.max_bars is None:
        problems.append(f"grammar: the {g.style} style needs exits.max_bars")
    return problems


def to_spec(template_spec: Mapping[str, Any], cand: Mapping[str, Any], g: Grammar, *,
            strategy_id: str) -> tuple[dict[str, Any] | None, list[str]]:  # fmt: skip
    """The full strategy specification JSON of a valid candidate (``candidates.assemble``) and the style's problems."""
    problems = validate(cand, g)
    if problems:
        return None, problems
    c = cands.AiCandidateV8.model_validate(dict(cand))
    spec, problems = cands.assemble(dict(template_spec), c, strategy_id=strategy_id, parity=PARITY_INDICATORS,
                                    catalog=g.catalog)  # fmt: skip
    if spec is None:
        return None, problems
    out = spec.model_dump(mode="json", exclude_none=True)
    if g.min_history_bars:  # MI-02: the common eligibility floor (a techi-strategy/4 element)
        try:
            out = load({**out, "format": "techi-strategy/4", "min_history_bars": int(g.min_history_bars)}).model_dump(
                mode="json", exclude_none=True)
        except ValueError as error:
            return None, [f"eligibility floor: {error}"[:300]]
    if g.style is not None:
        problems = styles.spec_problems(g.style, out)
        if problems:
            return None, problems
    return out, []


def identity(spec_json: Mapping[str, Any]) -> dict[str, str]:
    """The identities of an assembled specification: version id, rule fingerprint (dedup), mechanism key (niche)
    and execution capability."""
    spec = load(dict(spec_json))
    return {"version_id": spec.version_id(), "fingerprint": cands.rule_fingerprint(spec),
            "mechanism": str(cands.mechanism_signature(spec_json)["key"]),
            "execution": str(cands.mql5_parity(spec_json, PARITY_INDICATORS)["capability"])}  # fmt: skip
