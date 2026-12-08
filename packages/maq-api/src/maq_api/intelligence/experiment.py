"""A7 bounded V1 vs V2 shadow experiment: scenarios, identical snapshots, cost estimate, gates.

The experiment compares, on the SAME market snapshot per scenario:
  arm A (V1): the four live agents with the shipped prompt + output schema, fused by the live fusion;
  arm B (V2): the four experimental roles (``prompts_v2``), fused by the pre-declared role fusion.
Both arms are scored by ``counterfactual`` over 5..240 minutes with the same costs.

Why recorded V1 answers cannot be reused: the live analysis stores only ``snapshot_meta`` (symbol,
timeframe, timestamp), never the snapshot the agents read, so no recorded answer can be paired with
an identical input. Both arms are therefore asked on snapshots rebuilt here with the live helpers
(``services.analysis._fresh_context``, ``services.stops.stop_units``), byte-identical for A and B.

Nothing here calls a provider. ``plan`` selects the scenarios with a pre-registered rule (evenly
spaced, no outcome is looked at), builds the snapshots, records their sha256 and estimates calls and
cost; the run itself needs the gates in ``gates()`` to be open.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from maq_api.intelligence import counterfactual, fusion_v3, prompts_v2

EXPERIMENT_SCHEMA: Final = "techi-a7-experiment/1"
AUTHORIZATION_SCHEMA: Final = "techi-a7-data-authorization/1"
SCENARIOS: Final = 20
V1_AGENTS: Final = ("claude", "gemini", "gpt", "deepseek")
# Arm B: one role per provider, so both arms use the same four models and the same call count.
ROLE_MODELS: Final[dict[str, str]] = {
    "trend": "claude", "breakout": "gemini", "mean_reversion": "gpt", "risk": "deepseek",
}  # fmt: skip
TIMEFRAME_MINUTES: Final = 15
WARMUP_BARS: Final = 50  # completed bars in the snapshot, as live
FORWARD_MINUTES: Final = max(counterfactual.HORIZONS)
FORMING_OFFSET: Final = 7  # minutes into the forming bar (live runs see a forming bar)
COST_MARGIN: Final = 1.25
FORMING_NOTE: Final = (
    "replay dataset has M5 bars only: no forming bar is available (a dataset limit, not a market "
    "condition; quotes and completed bars are current)"
)
PAPER_ACCOUNT: Final = {  # identical for both arms; the system sizes positions, not the models
    "kind": "paper", "balance": 10000.0, "currency": "USD", "open_positions": 0, "positions": [],
    "open_risk": 0.0, "pnl_today": 0.0,
}  # fmt: skip


@dataclass(frozen=True)
class M1:
    """One BID M1 bar with the attributes the live snapshot helpers read."""

    time: datetime
    open: float
    high: float
    low: float
    close: float
    tick_volume: float = 0.0


def _time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def load_m1(rows: Sequence[Sequence[Any]]) -> list[M1]:
    bars = [M1(_time(str(r[0])), float(r[1]), float(r[2]), float(r[3]), float(r[4]),
               float(r[5]) if len(r) > 5 else 0.0) for r in rows]  # fmt: skip
    return sorted(bars, key=lambda b: b.time)


MASK_WEEKS: Final = 104  # whole weeks: weekday and hour (sessions) are kept
MASK_SCALE: Final = 1.25  # every price and cost distance scales alike, so R is unchanged


def mask(bars: Sequence[M1], weeks: int = MASK_WEEKS, scale: float = MASK_SCALE) -> list[M1]:
    """Disguise the calendar and price level the models could remember from training (same mask
    for both arms; R-multiples are invariant). The mask is recorded with every result."""
    shift = timedelta(weeks=weeks)
    return [M1(b.time + shift, round(b.open * scale, 4), round(b.high * scale, 4),
               round(b.low * scale, 4), round(b.close * scale, 4), b.tick_volume) for b in bars]  # fmt: skip


def aggregate(bars: Sequence[M1], minutes: int, base_minutes: int = 1) -> list[M1]:
    """Complete UTC-aligned buckets only (a bucket missing any base bar is dropped, never filled)."""
    buckets: dict[datetime, list[M1]] = {}
    for b in bars:
        epoch = int(b.time.timestamp()) // 60
        start = datetime.fromtimestamp((epoch - epoch % minutes) * 60, tz=UTC)
        buckets.setdefault(start, []).append(b)
    out = []
    for start, group in sorted(buckets.items()):
        if len(group) != minutes // base_minutes:
            continue
        out.append(M1(start, group[0].open, max(g.high for g in group), min(g.low for g in group),
                      group[-1].close, sum(g.tick_volume for g in group)))  # fmt: skip
    return out


def check_authorization(manifest: Mapping[str, Any], instrument: str, start: datetime,
                        end: datetime) -> str:  # fmt: skip
    """The recorded data boundaries must cover the requested span; returns the authorization ref.

    The manifest is written BEFORE any access (OD-07 proposal): reference, instrument, the exact
    [from, to) window, purpose, who approved it, and the restrictions every report carries.
    """
    if manifest.get("schema") != AUTHORIZATION_SCHEMA:
        raise counterfactual.DataGateClosed(f"the authorization must be {AUTHORIZATION_SCHEMA}")
    for key in ("ref", "instrument", "from", "to", "purpose", "approved_by", "approved_at"):
        if not manifest.get(key):
            raise counterfactual.DataGateClosed(f"the authorization has no {key}")
    restrictions = manifest.get("restrictions") or {}
    required = {"independent_validation": False, "prompt_tuning": False, "learning": False}
    if any(restrictions.get(k) is not v for k, v in required.items()):
        raise counterfactual.DataGateClosed(
            "the authorization must forbid independent validation, prompt tuning and learning"
        )
    if manifest["instrument"] != instrument:
        raise counterfactual.DataGateClosed(f"not authorized for {instrument}")
    lo, hi = _time(manifest["from"]), _time(manifest["to"])
    if start < lo or end > hi:
        raise counterfactual.DataGateClosed(
            f"the span {_iso(start)} .. {_iso(end)} is outside the authorized window "
            f"{_iso(lo)} .. {_iso(hi)}"
        )
    counterfactual.check_data_access(source="authorized_dev", instrument=instrument, start=start,
                                     end=end, authorization_ref=str(manifest["ref"]))  # fmt: skip
    return str(manifest["ref"])


def select_scenarios(m15: Sequence[M1], m1: Sequence[M1], count: int = SCENARIOS) -> list[datetime]:
    """Pre-registered rule: evenly spaced M15 buckets with 50 completed bars before them and 240
    minutes of M1 bars after the decision time. Prices and outcomes are never looked at."""
    m1_times = {b.time for b in m1}
    eligible = []
    for i in range(WARMUP_BARS, len(m15)):
        t0 = m15[i].time + timedelta(minutes=FORMING_OFFSET)
        if m15[i].time - m15[i - WARMUP_BARS].time != timedelta(
            minutes=TIMEFRAME_MINUTES * WARMUP_BARS
        ):
            continue  # the 50 bars before it are not contiguous (weekend, gap)
        forward = [t0 + timedelta(minutes=k) for k in range(FORWARD_MINUTES)]
        if (
            sum(1 for t in forward if t in m1_times)
            >= counterfactual.MIN_COVERAGE * FORWARD_MINUTES
        ):
            eligible.append(t0)
    if len(eligible) < count:
        raise ValueError(f"only {len(eligible)} eligible scenarios, {count} needed")
    step = len(eligible) / count
    return [eligible[int(k * step)] for k in range(count)]


REGIMES: Final = ("bullish", "bearish", "reversal", "ranging", "high_volatility")
PER_REGIME: Final = 4


def _atr(bars: Sequence[M1], n: int = 14) -> float:
    trs = [max(b.high - b.low, abs(b.high - a.close), abs(b.low - a.close))
           for a, b in zip(bars[-n - 1:-1], bars[-n:], strict=True)]  # fmt: skip
    return sum(trs) / len(trs) if trs else 0.0


def regime_features(completed: Sequence[M1]) -> dict[str, float]:
    """Backward-looking only: the 50 completed M15 bars before the decision time."""
    c = [b.close for b in completed]
    atr = _atr(completed) or 1e-9
    return {"atr": atr, "slope50": (c[-1] - c[0]) / atr, "recent": (c[-1] - c[-12]) / atr,
            "prior": (c[-12] - c[-36]) / atr}  # fmt: skip


def classify(features: Mapping[str, float], atr_p90: float) -> str | None:
    """Pre-declared rule (2026-11-30, before any scenario was drawn); first match wins."""
    f = features
    if f["atr"] >= atr_p90:
        return "high_volatility"
    if f["prior"] * f["recent"] < 0 and abs(f["prior"]) >= 2.0 and abs(f["recent"]) >= 1.5:
        return "reversal"
    if f["slope50"] >= 4.0:
        return "bullish"
    if f["slope50"] <= -4.0:
        return "bearish"
    if abs(f["slope50"]) <= 1.5 and abs(f["recent"]) <= 1.0:
        return "ranging"
    return None


def select_stratified(m15: Sequence[M1], base: Sequence[M1], base_minutes: int,
                      per_regime: int = PER_REGIME) -> list[tuple[datetime, str]]:  # fmt: skip
    """``per_regime`` decision times per regime, evenly spaced through each regime's eligible set.
    Eligibility and regime use only bars before the decision time; outcomes are never looked at."""
    base_times = {b.time for b in base}
    offset = timedelta(minutes=base_minutes)  # decide at the first base-bar close of the bucket
    points = []
    for i in range(WARMUP_BARS, len(m15)):
        bucket = m15[i].time
        if bucket - m15[i - WARMUP_BARS].time != timedelta(minutes=TIMEFRAME_MINUTES * WARMUP_BARS):
            continue
        t0 = bucket + offset
        needed = range(0, FORWARD_MINUTES, base_minutes)
        if sum(1 for k in needed if t0 + timedelta(minutes=k) in base_times) < (
            counterfactual.MIN_COVERAGE * len(needed)
        ):
            continue
        points.append((t0, regime_features(m15[i - WARMUP_BARS : i])))
    if not points:
        raise ValueError("no eligible decision time")
    atrs = sorted(f["atr"] for _, f in points)
    atr_p90 = atrs[int(0.9 * (len(atrs) - 1))]
    by_regime: dict[str, list[datetime]] = {r: [] for r in REGIMES}
    for t0, f in points:
        regime = classify(f, atr_p90)
        if regime is not None:
            by_regime[regime].append(t0)
    chosen = []
    for regime in REGIMES:
        pool = by_regime[regime]
        if len(pool) < per_regime:
            raise ValueError(f"only {len(pool)} eligible {regime} scenarios, {per_regime} needed")
        step = len(pool) / per_regime
        chosen += [(pool[int((k + 0.5) * step)], regime) for k in range(per_regime)]
    return sorted(chosen)


def build_snapshot(instrument: str, t0: datetime, base: Sequence[M1], m15: Sequence[M1],
                   m5: Sequence[M1], spread: float, spec: Mapping[str, Any],
                   base_minutes: int = 1) -> dict[str, Any]:  # fmt: skip
    """The snapshot a live agent would read at ``t0`` (live helpers, no bar that closes after ``t0``).

    With M1 base bars the forming M15 bar is built as live; with M5 base bars there is no M1 data, so
    the snapshot has no forming bar (identical for both arms, and noted in ``context_notes``)."""
    from maq_api.services.analysis import _fresh_context
    from maq_api.services.stops import stop_units

    bucket = t0 - timedelta(minutes=(t0.minute % TIMEFRAME_MINUTES), seconds=t0.second)
    completed = [b for b in m15 if b.time + timedelta(minutes=TIMEFRAME_MINUTES) <= bucket][
        -WARMUP_BARS:
    ]
    seen = [b for b in base if b.time + timedelta(minutes=base_minutes) <= t0]
    bid = seen[-1].close
    tick = type("Tick", (), {"bid": bid, "ask": round(bid + spread, 10),
                             "time": seen[-1].time + timedelta(minutes=base_minutes)})()  # fmt: skip
    rates = [{"time": _iso(b.time), "open": b.open, "high": b.high, "low": b.low, "close": b.close,
              "tick_volume": b.tick_volume} for b in completed]  # fmt: skip
    point, digits = float(spec["point"]), int(spec["digits"])
    snapshot: dict[str, Any] = {
        "timestamp": _iso(t0), "symbol": instrument, "broker_symbol": instrument,
        "timeframe": f"M{TIMEFRAME_MINUTES}", "account": dict(PAPER_ACCOUNT),
        "symbol_info": {"name": instrument, "digits": digits, "point": point,
                        "spread": round(spread / point) if point else None},
        "tick": {"bid": tick.bid, "ask": tick.ask, "time": _iso(tick.time)},
        "rates": rates,
    }  # fmt: skip
    snapshot["stop_units"] = stop_units(digits, point, tick.bid, tick.ask,
                                        [{"high": b.high, "low": b.low, "close": b.close}
                                         for b in completed])  # fmt: skip
    m1 = [b for b in seen if b.time >= bucket] if base_minutes == 1 else []
    extra = {"m1": m1, "m5": [b for b in m5 if b.time + timedelta(minutes=5) <= t0][-12:],
             "errors": []}  # fmt: skip
    snapshot.update(_fresh_context(instrument, f"M{TIMEFRAME_MINUTES}", rates,
                                   completed[-1].time, tick, extra, t0))  # fmt: skip
    if base_minutes != 1:
        # V3: the dataset has no M1 bars. Say so as a property of the EXPERIMENT DATA, never as a
        # market condition (EXP1: a "no forming bar" note was read as a data-quality risk).
        notes = [
            n for n in snapshot.get("context_notes") or [] if not n.startswith("no forming bar")
        ]
        notes.append(FORMING_NOTE)
        snapshot["context_notes"] = notes
    snapshot["data_provenance"] = {
        "kind": "experiment_replay", "base_timeframe": f"M{base_minutes}",
        "forming_bar": "point_in_time_from_m1" if base_minutes == 1 else "not_in_dataset",
        "market_quote_age_seconds": snapshot["quote"]["age_seconds"],
    }  # fmt: skip
    return snapshot


def snapshot_sha256(snapshot: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True, default=str).encode()).hexdigest()


def estimate_cost(per_call: Mapping[str, Mapping[str, float]], scenarios: int = SCENARIOS,
                  reuse_v1: int = 0) -> dict[str, Any]:  # fmt: skip
    """Calls and USD from the recorded per-call cost of each model (average and p90).

    ``per_call`` = {agent: {"avg": usd, "p90": usd, "model": name}} from real recorded calls.
    """
    v1_calls = {a: max(scenarios - reuse_v1, 0) for a in V1_AGENTS}
    v2_calls = dict.fromkeys(ROLE_MODELS, scenarios)

    def usd(calls: Mapping[str, int], key: str, models: Mapping[str, str] | None = None) -> float:
        return sum(n * float(per_call[(models or {}).get(k, k)][key]) for k, n in calls.items())

    expected = usd(v1_calls, "avg") + usd(v2_calls, "avg", ROLE_MODELS)
    p90 = usd(v1_calls, "p90") + usd(v2_calls, "p90", ROLE_MODELS)
    return {
        "calls": {"v1": sum(v1_calls.values()), "v2": sum(v2_calls.values()),
                  "total": sum(v1_calls.values()) + sum(v2_calls.values())},
        "usd_expected": round(expected, 2),
        "usd_p90": round(p90, 2),
        "usd_cap": round(p90 * COST_MARGIN, 2),
        "models": {a: per_call[a].get("model") for a in V1_AGENTS},
        "role_models": dict(ROLE_MODELS),
        "reused_v1_answers": reuse_v1,
        "basis": "recorded cost per real call, last 14 days; V2 input assumed no smaller than V1",
    }  # fmt: skip


def gates(*, source: str, authorization: Mapping[str, Any] | None,
          paid_approval: Mapping[str, Any] | None, estimate: Mapping[str, Any]) -> dict[str, Any]:  # fmt: skip
    """What still blocks the run: data authorization (OD-07 when the window is protected) and the
    operator's paid-call approval covering the estimated calls and cap."""
    blockers = []
    if source == "synthetic":
        blockers.append(
            "synthetic scenarios: a dry run of the pipeline, never evidence about prompts"
        )
    elif authorization is None:
        blockers.append("no recorded data authorization (techi-a7-data-authorization/1)")
    elif _time(str(authorization.get("to"))) > counterfactual.PROTECTED_FROM and (
        counterfactual.FORWARD_DATA_POLICY is None
    ):
        blockers.append("the authorized window reaches the protected hold-out: OD-07 not approved")
    elif (problem := counterfactual.span_problem(str(authorization.get("instrument") or "XAUUSD"),
                                                 _time(str(authorization.get("from"))),
                                                 _time(str(authorization.get("to"))))) is not None:  # fmt: skip
        blockers.append(f"the authorized window is not development data: {problem}")  # H1-D1 G5
    calls, cap = estimate["calls"]["total"], estimate["usd_cap"]
    if paid_approval is None:
        blockers.append(f"no paid-call approval for {calls} calls / {cap} USD")
    elif int(paid_approval.get("calls", 0)) < calls or float(paid_approval.get("usd", 0)) < cap:
        blockers.append("the paid-call approval does not cover the estimate")
    return {"ready": not blockers, "blockers": blockers}


def plan(dataset: Mapping[str, Any], per_call: Mapping[str, Mapping[str, float]]) -> dict[str, Any]:
    """Scenarios + identical snapshots (sha256 only in the plan) + cost + gates. No provider call."""
    instrument = str(dataset["instrument"])
    m1 = load_m1(dataset["m1"])
    if not m1:
        raise ValueError("the dataset has no M1 bars")
    source = str(dataset.get("source"))
    if source == "synthetic":
        counterfactual.check_data_access(source="synthetic", instrument=instrument,
                                         start=m1[0].time, end=m1[-1].time)  # fmt: skip
        ref = None
    else:
        ref = check_authorization(dataset.get("authorization") or {}, instrument, m1[0].time,
                                  m1[-1].time + timedelta(minutes=1))  # fmt: skip
    base_minutes = int(dataset.get("base_minutes", 1))
    base = mask(m1) if dataset.get("mask", True) else m1
    m5 = base if base_minutes == 5 else aggregate(base, 5, base_minutes)
    m15 = aggregate(base, TIMEFRAME_MINUTES, base_minutes)
    spread = float(dataset["spread"]) * (MASK_SCALE if dataset.get("mask", True) else 1.0)
    count = int(dataset.get("scenarios", SCENARIOS))
    if dataset.get("stratified", True):
        picked = select_stratified(
            m15, base, base_minutes, per_regime=max(count // len(REGIMES), 1)
        )
    else:
        picked = [(t, "unstratified") for t in select_scenarios(m15, base, count)]
    scenarios = []
    for t0, regime in picked:
        snap = build_snapshot(instrument, t0, base, m15, m5, spread, dataset["spec"], base_minutes)
        scenarios.append({"t0": _iso(t0), "regime": regime, "snapshot_sha256": snapshot_sha256(snap),
                          "bid0": snap["tick"]["bid"], "atr": (snap.get("levels") or {}).get("atr14")})  # fmt: skip
    estimate = estimate_cost(per_call, len(scenarios))
    return {
        "schema": EXPERIMENT_SCHEMA,
        "instrument": instrument,
        "source": source,
        "authorization_ref": ref,
        "scenarios": scenarios,
        "arms": {"A": "V1: shipped prompt + live fusion", "B": f"V2 {prompts_v2.PROMPT_SET} roles",
                 "C": f"V2 answers + {fusion_v3.FUSION_VERSION} (no extra calls)"},
        "prompt_fingerprint_v2": prompts_v2.fingerprint(),
        "v1_reuse": "not possible: recorded runs keep no input snapshot (snapshot_meta only)",
        "metrics": ["directional_accuracy", "net_r", "missed_opportunities", "avoided_losses",
                    "mfe_mae", "confidence_calibration", "by_horizon"],
        "estimate": estimate,
        "gates": gates(source=source, authorization=dataset.get("authorization"),
                       paid_approval=dataset.get("paid_approval"), estimate=estimate),
        "restrictions": {"independent_validation": False, "prompt_tuning": False, "learning": False},
    }  # fmt: skip
