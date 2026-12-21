"""R1-R4 (operator approval D1 + D3, 2026-12-21): the preregistered scalping research study (``techi-scalp-study/1``).

The frozen preregistration is ``docs/phase-3/STRATEGY_RESEARCH_PREREG_2026_12_21.json`` (``PREREG_SHA256``); this module
encodes its variant grid as DATA and never adds to it. A variant is a closed ``techi-scalp-variant/1`` document whose
identity (its ``strategy_version`` in a research job) is the sha256 of its canonical JSON. ``load_variant`` accepts a
document only when it is byte for byte one of ``GRID``: a new grid point is a new preregistration, never an edit.

* B0 = the frozen production rules (``scalping.signals.evaluate``: STOP_ATR 1.5, TARGET_R 1.2, 900 s) on the same
  data with the same fill model; every variant is compared with B0 at the same monetary risk.
* S2, S3, S4, S5, S6, S8, S9 are variants (trial kind ``variant``); S1, S10, S11, S12 are diagnostics of every run.
* S7 (tick-confirmed entry) is BLOCKED: no eligible historical tick data (requirement R5). It is reported as blocked,
  never simulated.

The study runs on the EXISTING research path: one ``backtest`` job (``research.jobs.BacktestJob``) per variant, cost
scenario and stage, whose ``strategy_version`` names the variant document staged as ``strategies/<id>.json`` in the
research input store; the research engine (``research_engine.scalp_replay``) recognises the format. Each succeeded job
is sealed and imported as research evidence by the worker like any backtest, so ``techi-experiment/1`` can register
B0 (``independent_hypothesis``), every variant (``variant``) and every stress run (``stress_scenario``): every variant
counts in N_sel and every execution in N_raw (``research.trial_ledger``). ``experiment_trials`` builds that list.

Pure: no database, no file, no network. Statistics and the frozen acceptance rules: ``research.scalp_stats``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

PREREG_PATH: Final = "docs/phase-3/STRATEGY_RESEARCH_PREREG_2026_12_21.json"
PREREG_SHA256: Final = "da0ad45a2d73329c94af1df1ee473afefba1893ad355e0363c13872e5abe094e"
STUDY_FORMAT: Final = "techi-scalp-study/1"
VARIANT_FORMAT: Final = "techi-scalp-variant/1"
INSTRUMENT: Final = "XAUUSD"
TIMEFRAME: Final = "M1"
#: B0: the frozen production signal rules (P1-P4), never re-implemented (the engine calls ``scalping.signals``)
BASELINE: Final[dict[str, Any]] = {
    "engine": "techi-scalping-signals/1", "stop_atr": 1.5, "target_r": 1.2, "max_holding_seconds": 900,
    "strategies": ["breakout", "pullback", "reversion"],
}  # fmt: skip
#: D1 (operator 2026-12-21): HistData M1 2018-2019 development, 2020-2021 robustness (never optimized on). The
#: robustness window ends where the registered D span ends (``spans``: 2021-12-31T00:00Z, embargo after it).
WINDOWS: Final[dict[str, tuple[str, str]]] = {
    "development": ("2018-01-01T00:00:00+00:00", "2020-01-01T00:00:00+00:00"),
    "robustness": ("2020-01-01T00:00:00+00:00", "2021-12-31T00:00:00+00:00"),
}
#: the preregistered cost scenarios: the prereg's name -> the ``techi-research-costs/2`` scenario id of the Raw
#: profile (``services.research_costs`` naming). ``base`` is the gating run; the others are conjunctive stress runs.
SCENARIOS: Final[dict[str, str]] = {
    "base": "base", "spread_x1.5": "spread_x1_5", "spread_x2": "spread_x2", "slippage_x2": "slippage_x2",
    "combined_stress": "combined_stress",
}  # fmt: skip
STRESS: Final = ("spread_x1_5", "spread_x2", "slippage_x2", "combined_stress")
JOB_SEED: Final = 0  # the replay is deterministic; the seed field of a backtest job is required
BLOCKED: Final[dict[str, str]] = {
    "S7": "BLOCKED: no eligible historical tick data (requirement R5); never simulated from bars",
}
DIAGNOSTICS: Final[dict[str, str]] = {
    "S1": "entry timing vs stop: close location in the signal bar, stop / bar range, seconds to the stop",
    "S10": "BUY/SELL asymmetry: per side on B0 and on every variant (no side-specific parameters)",
    "S11": "fixed-horizon counterfactual: P(+1.2 R before -1 R) within 5 / 10 / 15 / 30 min by stop width",
    "S12": "per session (Asia / Europe / America on the New York clock); a session filter needs its own prereg",
}
#: S12 session labels on the New York clock (the broker schedule of P4, ``scalping.schedule``): [from, to) hours.
#: Declared here because the preregistration names the sessions without boundaries (reported, never tuned).
SESSION_HOURS_NY: Final[dict[str, tuple[tuple[int, int], ...]]] = {
    "asia": ((18, 24), (0, 3)), "europe": ((3, 8),), "america": ((8, 17),),
}
#: S11 stop-width buckets (price units, upper bounds; the last is open)
STOP_WIDTH_EDGES: Final = (1.0, 2.0, 3.0, 5.0)
S11_HORIZONS: Final = (5, 10, 15, 30)
EXCURSION_HORIZON_MINUTES: Final = 15


class VariantError(ValueError):
    code = "invalid_strategy"


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def version_id(doc: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical(dict(doc))).hexdigest()


def _doc(vid: str, hypothesis: str, params: dict[str, Any]) -> dict[str, Any]:
    return {"format": VARIANT_FORMAT, "id": vid, "hypothesis": hypothesis, "prereg_sha256": PREREG_SHA256,
            "instrument": INSTRUMENT, "timeframe": TIMEFRAME, "baseline": BASELINE, "params": params}  # fmt: skip


def _grid() -> tuple[dict[str, Any], ...]:
    out = [_doc("B0", "B0", {})]
    out += [_doc(f"S2-m1-{k}", "S2", {"stop": {"basis": "atr_m1", "k": k}}) for k in (1.0, 1.5, 2.0, 2.5)]
    out += [_doc(f"S2-m5-{k}", "S2", {"stop": {"basis": "atr_m5", "k": k}}) for k in (0.5, 0.75, 1.0)]
    out.append(_doc("S3", "S3", {"stop": {"basis": "structure", "fractal_bars": 5, "buffer_spreads": 1,
                                          "bounds_atr_m1": [1.0, 4.0]}}))  # fmt: skip
    out += [_doc(f"S4-{f}", "S4", {"breakout_filter": {"close_beyond_atr_m1": f, "max_bar_range_atr": 1.5}})
            for f in (0.1, 0.25)]  # fmt: skip
    out += [_doc(f"S5-{n}", "S5", {"entry": {"kind": "retest_limit", "within_bars": n, "fill_through_spreads": 1}})
            for n in (3, 5)]  # fmt: skip
    out += [_doc(f"S6-{r}", "S6", {"entry": {"kind": "pullback_limit", "retracement": r, "valid_bars": 3,
                                             "fill_through_spreads": 1}}) for r in (0.3, 0.5)]  # fmt: skip
    out.append(_doc("S8", "S8", {"strategies": ["pullback"]}))
    out += [_doc(f"S9-h1-{'on' if agree else 'off'}", "S9",
                 {"regime": {"atr_m5_percentile_band": [0.2, 0.8], "lookback_days": 20, "h1_trend_agreement": agree}})
            for agree in (True, False)]  # fmt: skip
    return tuple(out)


#: the preregistered grid: B0 and the 17 variants of S2-S6, S8, S9 (S2-m1-1.5 has B0's rules: a counted grid point
#: and a built-in reproduction check of the replay)
GRID: Final = _grid()
BY_ID: Final[dict[str, dict[str, Any]]] = {d["id"]: d for d in GRID}
VERSION_IDS: Final[dict[str, str]] = {d["id"]: version_id(d) for d in GRID}
BASELINE_ID: Final = "B0"
VARIANT_IDS: Final = tuple(d["id"] for d in GRID if d["id"] != BASELINE_ID)


@dataclass(frozen=True)
class Variant:
    """The executable reading of one grid document (every field from the document; defaults = B0)."""

    id: str
    hypothesis: str
    stop_basis: str = "b0"  # b0 | atr_m1 | atr_m5 | structure
    stop_k: float = 1.5
    fractal_bars: int = 5
    buffer_spreads: float = 1.0
    stop_bounds_atr: tuple[float, float] = (1.0, 4.0)
    breakout_close_beyond_atr: float | None = None
    breakout_max_range_atr: float | None = None
    entry: str = "market"  # market | retest_limit | pullback_limit
    limit_bars: int = 0
    retracement: float = 0.0
    fill_through_spreads: float = 1.0
    strategies: tuple[str, ...] = ("breakout", "pullback", "reversion")
    regime_band: tuple[float, float] | None = None
    regime_lookback_days: int = 20
    h1_trend_agreement: bool = False


def _variant(doc: Mapping[str, Any]) -> Variant:
    p = dict(doc["params"])
    stop, filt, entry, regime = p.get("stop") or {}, p.get("breakout_filter"), p.get("entry"), p.get("regime")
    fields: dict[str, Any] = {"id": doc["id"], "hypothesis": doc["hypothesis"]}
    if stop:
        fields["stop_basis"] = stop["basis"]
        if stop["basis"] == "structure":
            fields.update(fractal_bars=int(stop["fractal_bars"]), buffer_spreads=float(stop["buffer_spreads"]),
                          stop_bounds_atr=(float(stop["bounds_atr_m1"][0]), float(stop["bounds_atr_m1"][1])))  # fmt: skip
        else:
            fields["stop_k"] = float(stop["k"])
    if filt:
        fields.update(breakout_close_beyond_atr=float(filt["close_beyond_atr_m1"]),
                      breakout_max_range_atr=float(filt["max_bar_range_atr"]))  # fmt: skip
    if entry:
        fields.update(entry=entry["kind"], fill_through_spreads=float(entry["fill_through_spreads"]),
                      limit_bars=int(entry.get("within_bars") or entry.get("valid_bars") or 0),
                      retracement=float(entry.get("retracement") or 0.0))  # fmt: skip
    if "strategies" in p:
        fields["strategies"] = tuple(p["strategies"])
    if regime:
        band = regime["atr_m5_percentile_band"]
        fields.update(regime_band=(float(band[0]), float(band[1])), regime_lookback_days=int(regime["lookback_days"]),
                      h1_trend_agreement=bool(regime["h1_trend_agreement"]))  # fmt: skip
    return Variant(**fields)


VARIANTS: Final[dict[str, Variant]] = {d["id"]: _variant(d) for d in GRID}


def load_variant(raw: bytes) -> tuple[dict[str, Any], Variant]:
    """A staged variant file -> (its document, its executable reading). Closed: only a document of ``GRID``, in any
    key order, is accepted (a new grid point is a new preregistration); anything else is ``VariantError``."""
    try:
        doc = json.loads(raw)
    except ValueError as error:
        raise VariantError("the variant file is not JSON") from error
    if not isinstance(doc, dict) or doc.get("format") != VARIANT_FORMAT:
        raise VariantError(f"not a {VARIANT_FORMAT} document")
    known = BY_ID.get(str(doc.get("id")))
    if known is None or canonical(doc) != canonical(known):
        raise VariantError("the document is not a variant of the frozen preregistered grid")
    return dict(known), VARIANTS[known["id"]]


def is_variant_document(raw: bytes) -> bool:
    """Whether a staged strategy file claims the variant format (the engine then refuses anything off the grid)."""
    try:
        doc = json.loads(raw)
    except ValueError:
        return False
    return isinstance(doc, dict) and doc.get("format") == VARIANT_FORMAT


def session_label(hour_ny: int) -> str:
    """S12: the session of a New York clock hour (``SESSION_HOURS_NY``)."""
    for name, ranges in SESSION_HOURS_NY.items():
        if any(lo <= hour_ny < hi for lo, hi in ranges):
            return name
    return "closed"  # 17:00-18:00 New York: the daily break (no entry is possible then)


def stop_width_bucket(stop: float) -> str:
    lo = 0.0
    for edge in STOP_WIDTH_EDGES:
        if stop <= edge:
            return f"({lo:g},{edge:g}]"
        lo = edge
    return f">{lo:g}"


# ---------------------------------------------------------------------------- jobs
@dataclass(frozen=True)
class PlannedJob:
    variant: str
    scenario: str  # the costs/2 scenario id
    stage: str
    spec: dict[str, Any]
    spec_sha256: str


def window(stage: str) -> dict[str, str]:
    if stage not in WINDOWS:
        raise VariantError(f"stage: one of {', '.join(WINDOWS)}")
    start, end = WINDOWS[stage]
    return {"start": start, "end": end}


def plan(stage: str, dataset: str, costs: Mapping[str, str], variants: Sequence[str] | None = None) -> list[PlannedJob]:
    """The research jobs of one stage: every (variant, scenario) of ``variants`` (default: B0 + every variant).
    ``costs``: costs/2 scenario id -> the sha256 of its staged cost file; every scenario of ``SCENARIOS`` is needed.
    The specs pass ``jobs.parse_spec`` (hold-out refusal) here already; ``jobs.submit`` checks them again."""
    from maq_api.research import jobs

    missing = [s for s in SCENARIOS.values() if s not in costs]
    if missing:
        raise VariantError(f"cost files missing for {', '.join(missing)}")
    chosen = list(variants) if variants is not None else [d["id"] for d in GRID]
    unknown = [v for v in chosen if v not in BY_ID]
    if unknown:
        raise VariantError(f"not a preregistered variant: {', '.join(unknown)}")
    out: list[PlannedJob] = []
    for vid in chosen:
        for scenario in SCENARIOS.values():
            raw = {"format": "techi-research-job/1", "kind": "backtest", "strategy_version": VERSION_IDS[vid],
                   "dataset": dataset, "cost_model": costs[scenario], "window": window(stage), "seed": JOB_SEED}  # fmt: skip
            spec = jobs.parse_spec(raw)
            out.append(PlannedJob(vid, scenario, stage, json.loads(jobs.canonical(spec)), jobs.spec_sha256(spec)))
    return out


def experiment_trials(records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The ``techi-experiment/1`` trials of imported study evidence. ``records``: ``{evidence_id, variant, scenario,
    stage}``. Development: B0 base = ``independent_hypothesis``; every other variant's base = ``variant`` (parent: B0
    base); every stress run = ``stress_scenario`` (parent: its variant's base). Robustness runs re-use the rules of a
    counted trial: ``correlated`` (parent: the development base), their stress runs ``stress_scenario``. Nothing is
    dropped: every record of a failed variant is listed too."""
    base = {(r["stage"], r["variant"]): r["evidence_id"] for r in records if r["scenario"] == "base"}
    out: list[dict[str, Any]] = []
    order = sorted(records, key=lambda r: (r["stage"] != "development", r["scenario"] != "base",
                                           r["variant"] != BASELINE_ID, r["variant"], r["scenario"]))  # fmt: skip
    for r in order:
        stage, vid, ev = r["stage"], r["variant"], r["evidence_id"]
        if r["scenario"] != "base":
            parent = base.get((stage, vid))
            if parent is None:
                raise VariantError(f"{vid} {r['scenario']} ({stage}): its base record is missing")
            out.append({"evidence_id": ev, "kind": "stress_scenario", "parent": parent,
                        "note": f"{STUDY_FORMAT} {vid} {r['scenario']} {stage}"})  # fmt: skip
        elif stage == "development":
            kind = "independent_hypothesis" if vid == BASELINE_ID else "variant"
            parent = None if vid == BASELINE_ID else base.get((stage, BASELINE_ID))
            out.append({"evidence_id": ev, "kind": kind, "parent": parent, "note": f"{STUDY_FORMAT} {vid} base"})
        else:
            parent = base.get(("development", vid))
            out.append({"evidence_id": ev, "kind": "correlated", "parent": parent,
                        "note": f"{STUDY_FORMAT} {vid} base {stage}"})  # fmt: skip
    return out


def describe() -> dict[str, Any]:
    """The study as data (CLI ``grid``): the frozen grid with identities, the blocked and the diagnostic hypotheses."""
    return {"format": STUDY_FORMAT, "prereg": {"path": PREREG_PATH, "sha256": PREREG_SHA256},
            "baseline": BASELINE, "windows": WINDOWS, "scenarios": SCENARIOS,
            "variants": [{"id": d["id"], "hypothesis": d["hypothesis"], "version": VERSION_IDS[d["id"]],
                          "params": d["params"]} for d in GRID],
            "blocked": BLOCKED, "diagnostics": DIAGNOSTICS,
            "described_at": datetime.now(UTC).isoformat()}  # fmt: skip
