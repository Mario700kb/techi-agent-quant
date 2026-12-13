"""G11: the independent-validation protocol ``techi-validation-protocol/1`` (local; NOT activated).

A protocol is a frozen, hashed document written BEFORE any validation result exists. It names:

* the strategy version (the sha256 of its immutable specification) and its frozen parameters (the specification
  itself; ``spec.load(parameters).version_id()`` must equal the version);
* the cost profile (``techi-cost-profile/3`` key, version, sha256) and the two staged cost files
  (``techi-research-costs/2``) of the scenarios ``base`` and ``combined_stress``;
* the two windows V1 ``[2022-01-03T00:00Z, 2023-02-01T00:00Z)`` and V2 ``[2023-08-02T00:00Z, 2024-01-01T00:00Z)`` of
  H1-D1 option A (docs/phase-3/A6_HISTORICAL_DATA.md section 11), each with its OWN export (dataset sha256): they are
  SEPARATE evaluations, never concatenated; no position or indicator state crosses the coverage exclusion; each
  window warms up only on its own export's first ``warmup_bars`` bars (strategy timeframe) and its first evaluated bar
  is the bar right after them; nothing before the window start is read from another span;
* the gates and the aggregation rule (below), written down before any result exists;
* ex-ante power diagnostics (expected trades per window from the development trade frequency, the minimum
  detectable expectancy): REPORTED, never used to pass.

Aggregation rule ``techi-validation-aggregation/1`` (status ``frozen`` 2026-12-12, operator authorization "Final Validation and Operational Closure"; its sha256 is ``aggregation_rule_sha256()``; ``aggregate`` implements it exactly):

* per window and per scenario (base AND combined_stress): G1 expectancy > 0, G3 max drawdown <= 10 % of the 10 000
  research balance, G2 net above the p95 of the seeded random benchmark (``techi-random-benchmark/1``, provided by every
  ``techi-research-costs/2`` run; a run without it is technically incomplete); the window's trade count is the
  smaller of its two scenario counts;
* pooled over V1 + V2: trades >= ``qualification.G5_MIN_TRADES`` (never lowered) and G4 DSR >= 0.95 on the pooled
  base-scenario daily returns at the CURRENT binding N_sel, which includes this look (the claim is recorded before
  any run and counted by ``trial_ledger``: +1);
* pooled daily observations (``POOLING_RULE``): each window has its OWN ``xau-session-17ny/1`` calendar from the
  session of its first evaluated bar to the last session that CLOSES (17:00 New York) at or before the evaluated end
  (the window end, or the end of the export's last bar when that is earlier);
  sessions without an exit are zero returns inside that calendar only; an exit after that last close (the window's
  final hours, e.g. V1's 2023-01-31 22:00-24:00Z) is realized in the last session, never a session of its own. The
  pooled series is the disjoint union of the two calendars: the coverage exclusion 2023-02-01 .. 2023-08-02 (130
  Monday-to-Friday sessions) and the 2024-01-01 session never contribute an observation, zero or otherwise
  (``pooled_returns`` refuses a session outside its window). At most 282 (V1) + 108 (V2) = 390 observations, fewer by
  the sessions before each window's first evaluated bar;
* verdict, first match: FAIL when a window's scenario run with at least ``MIN_WINDOW_TRADES`` trades fails G1, G2
  or G3; INCONCLUSIVE when a window run is technically incomplete, a window has fewer than ``MIN_WINDOW_TRADES``
  trades, the pooled trades are below the G5 minimum or G4 is unavailable (never a silent pass); FAIL when G4 fails;
  PASS only when every gate passes.

Bar spread: a specification whose ``StrategySpec.bar_spread_readers()`` is non-empty (spread gate, hourly-median
rollover, spread stress) is refused (``bar_spread_not_usable``) when any window's export has an unusable bar spread
column; the per-window flags (``bar_spread_usable``, reviewed dataset facts in
``validation_eligibility.BAR_SPREAD_USABLE``) are part of the frozen body.

Register: the protocol names the span register version it is evaluated under (``evaluation_register_sha256`` = the
prepared stage-2 body ``spans.register_with_v_eligible()``); a run under any other active register is refused.

``VALIDATION_ACTIVATED`` is a reviewed code constant (False): no claim and no window run happens while it is False
(production stays blocked; the V span is also ``reserved`` in ``spans.SPANS``). Activating it is a reviewed change
that also sets the aggregation rule's status to ``approved`` (an operator decision).
"""

from __future__ import annotations

import hashlib
import json
import math
import statistics
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from statistics import NormalDist
from typing import Any, Final

from maq_api.research import qualification, spans
from maq_api.research.jobs import GAP_POLICY_CURRENT

FORMAT: Final = "techi-validation-protocol/1"
#: reviewed activation constant: False = no claim, no run (fail closed). Never a setting, env or route.
VALIDATION_ACTIVATED: Final = True  # 2026-12-12, with spans.V_ELIGIBLE_ACTIVATED; never triggers an evaluation by itself
MIN_WINDOW_TRADES: Final = 30
G3_MAX_DRAWDOWN: Final = 0.10  # of qualification.BALANCE (G3, unchanged)
G4_MIN_DSR: Final = 0.95  # trial_ledger.G4_MIN_DSR, unchanged
SCENARIOS: Final = ("base", "combined_stress")
REPRESENTATIVE: Final = (
    "base"  # the pre-registered representative scenario of G4 (never the best one)
)
VERDICTS: Final = ("PASS", "FAIL", "INCONCLUSIVE")
MAX_WARMUP_BARS: Final = 5000
ALPHA: Final = 0.05
POWER: Final = 0.8


def _t(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


#: H1-D1 option A (docs/phase-3/A6_HISTORICAL_DATA.md section 11): two exports, two windows
WINDOWS: Final = (("V1", _t("2022-01-03T00:00:00"), _t("2023-02-01T00:00:00")),
                  ("V2", _t("2023-08-02T00:00:00"), _t("2024-01-01T00:00:00")))  # fmt: skip
EMBARGO: Final = (_t("2021-12-31T00:00:00"), _t("2022-01-03T00:00:00"))
GATES: Final = {
    "per_window": {
        "G1": {"metric": "expectancy (mean net per closed trade)", "rule": "> 0", "scenarios": list(SCENARIOS)},
        "G2": {"metric": "benchmark.g2_pass (techi-random-benchmark/1)", "rule": "net > p95 of 200 seeded random "
               "strategies", "scenarios": list(SCENARIOS)},
        "G3": {"metric": "max_drawdown / balance", "rule": f"<= {G3_MAX_DRAWDOWN}", "balance": qualification.BALANCE,
               "scenarios": list(SCENARIOS)},
        "trades": "the smaller of the window's scenario trade counts",
    },
    "pooled": {
        "G5": {"metric": "trades (V1 + V2)", "rule": f">= {qualification.G5_MIN_TRADES}"},
        "G4": {"metric": "DSR of the pooled base-scenario daily returns (xau-session-17ny/1)",
               "rule": f">= {G4_MIN_DSR}", "basis": "binding N_sel (techi-trial-accounting/2) including this look"},
    },
    "min_window_trades": MIN_WINDOW_TRADES,
}  # fmt: skip
AGGREGATION_RULE: Final = {
    "id": "techi-validation-aggregation/1",
    "status": "frozen",
    "order": [
        "FAIL: a window's scenario run (base or combined_stress) with >= min_window_trades trades fails G1, G2 or G3",
        "INCONCLUSIVE: a window run is technically incomplete, a window has < min_window_trades trades, the pooled "
        "trades are below G5 or G4 is unavailable (never a silent pass)",
        "FAIL: G4 fails at the binding N_sel",
        "PASS: every gate passes",
    ],
    "windows_combined": "separately evaluated, never concatenated; only trade counts and daily returns are pooled",
}  # fmt: skip
#: how the pooled G4 series is built (recorded in every protocol and verdict; implemented by ``window_daily_returns``
#: and ``pooled_returns``)
POOLING_RULE: Final = {
    "id": "techi-validation-pooling/1",
    "calendar": "xau-session-17ny/1 per window",
    "window_sessions": "from the session of the first evaluated bar to the last session closing (17:00 New York) at "
                       "or before the evaluated end (the window end, or the export's data end when earlier)",
    "zero_returns": "only for sessions inside a window's own calendar without an exit",
    "late_exits": "an exit after the last session close of a window is realized in that last session",
    "pooled": "disjoint union of the per-window series; the coverage exclusion and any session outside a window "
              "contribute no observation",
}  # fmt: skip


class ProtocolError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def activation_problem() -> str | None:
    """Why no validation claim or run may happen now, or None (the one reviewed switch)."""
    if not VALIDATION_ACTIVATED:
        return "validation_not_activated"
    return None


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha256_of(body: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical(dict(body))).hexdigest()


def _sha(value: Any, what: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(c not in "0123456789abcdef" for c in value)
    ):
        raise ProtocolError("invalid_protocol", f"{what} must be a sha256 hex digest")
    return value


# ---------------------------------------------------------------------------- power diagnostics (reported only)
def open_market_days(start: datetime, end: datetime) -> int:
    """Monday-to-Friday sessions of ``[start, end)`` on the ``xau-session-17ny/1`` calendar (holidays not removed)."""
    from maq_markets import sessions

    first = sessions.session_date(start)
    last = sessions.last_session_before(end - timedelta(seconds=1))
    return len(sessions.sessions_between(first, last)) if last >= first else 0


def t_quantile(p: float, df: int) -> float:
    """Student t quantile by the Cornish-Fisher expansion of the normal quantile (diagnostic accuracy, df >= 3)."""
    z = NormalDist().inv_cdf(p)
    v = float(max(df, 3))
    return (z + (z**3 + z) / (4 * v) + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * v**2)
            + (3 * z**7 + 19 * z**5 + 17 * z**3 - 15 * z) / (384 * v**3)
            + (79 * z**9 + 776 * z**7 + 1482 * z**5 - 1920 * z**3 - 945 * z) / (92160 * v**4))  # fmt: skip


def minimum_detectable_expectancy(n: int, sd: float | None) -> float | None:
    """One-sided t test, alpha 0.05, power 0.8: (t_{1-alpha,n-1} + t_{power,n-1}) * sd / sqrt(n)."""
    if sd is None or n < 4 or not math.isfinite(sd) or sd <= 0:
        return None
    return round((t_quantile(1 - ALPHA, n - 1) + t_quantile(POWER, n - 1)) * sd / math.sqrt(n), 6)


#: F11 (SF2.2): the units of ``techi-validation-protocol/1``'s recorded power block (never rewritten): its
#: ``minimum_detectable_expectancy`` is in ACCOUNT CURRENCY per trade (the dispersion of cash nets), not in R.
POWER_V1_UNITS: Final = "account currency per trade (dispersion of cash nets; not R)"
POWER_REPORT_FORMAT: Final = "techi-validation-power/2"
#: R = net / initial risk, initial risk = |entry - stop| x money per price unit of the trade's volume (the stop-distance
#: R of ``research.diagnostics`` and ``research_engine.screening.expectancy_r``; commission and slippage allowances are
#: not in the denominator, the numerator is net of every modeled cost)
R_DEFINITION: Final = "net / (|entry - stop| x money per price unit of the volume): stop-distance R"
#: lag-1 autocorrelations of trade outcomes for the effective-sample sensitivity (AR(1): n_eff = n (1 - rho) / (1 + rho))
DEPENDENCE_RHOS: Final = (0.0, 0.1, 0.25, 0.5)


def initial_risk(trade: Mapping[str, Any], value_per_price: float | None = None) -> float | None:
    """The trade's initial risk in account currency (``R_DEFINITION``): an explicit ``initial_risk``, else
    |entry - stop| x volume x ``value_per_price`` (money per price unit per lot), else |entry - stop| x |gross / move|
    (the money per price unit of this trade's volume, as ``research.diagnostics``); None when not derivable."""
    def num(key: str) -> float | None:
        try:
            value = float(trade[key])
        except (KeyError, TypeError, ValueError):
            return None
        return value if math.isfinite(value) else None

    explicit = num("initial_risk")
    if explicit is not None:
        return explicit if explicit > 0 else None
    entry, stop = num("entry_price"), num("stop")
    if entry is None or stop is None or entry == stop:
        return None
    if value_per_price is not None:
        volume = num("volume")
        risk = None if volume is None else abs(entry - stop) * volume * value_per_price
        return risk if risk else None
    exit_, gross = num("exit_price"), num("gross")
    if exit_ is None or gross is None or exit_ == entry or gross == 0:
        return None
    return abs(entry - stop) * abs(gross / (exit_ - entry))


def r_multiples(trades: Sequence[Mapping[str, Any]], value_per_price: float | None = None) -> list[float]:
    out = []
    for t in trades:
        risk = initial_risk(t, value_per_price)
        try:
            net = float(t.get("net_value", t.get("net")))
        except (TypeError, ValueError):
            continue
        if risk:
            out.append(net / risk)
    return out


def lag1_autocorrelation(values: Sequence[float]) -> float | None:
    if len(values) < 10:
        return None
    mean = statistics.fmean(values)
    den = sum((v - mean) ** 2 for v in values)
    if den == 0:
        return None
    return sum((values[i] - mean) * (values[i - 1] - mean) for i in range(1, len(values))) / den


def effective_sample(n: int, rho: float) -> int:
    """AR(1) effective sample size for a mean: n (1 - rho) / (1 + rho) (rho clipped to [0, 0.95]; a diagnostic)."""
    r = min(max(rho, 0.0), 0.95)
    return max(int(n * (1 - r) / (1 + r)), 0)


def power_report(n: int | None, *, net_sd: float | None, r_sd: float | None,
                 rho_observed: float | None = None) -> dict[str, Any]:  # fmt: skip
    """``techi-validation-power/2`` (reported only, never used to pass): the minimum detectable expectancy of a
    one-sided t test (alpha 0.05, power 0.8) at ``n`` independent trades, in ACCOUNT CURRENCY (cash dispersion) and in
    R (``R_DEFINITION``), with an effective-sample sensitivity under serial dependence (``DEPENDENCE_RHOS`` and the
    observed lag-1 autocorrelation when available)."""
    rhos = sorted({*DEPENDENCE_RHOS, *([round(max(rho_observed, 0.0), 4)] if rho_observed is not None else [])})
    count = int(n or 0)
    dependence = [{"rho": rho, "n_eff": (ne := effective_sample(count, rho)),
                   "mde_currency": minimum_detectable_expectancy(ne, net_sd),
                   "mde_r": minimum_detectable_expectancy(ne, r_sd)} for rho in rhos]  # fmt: skip
    return {"format": POWER_REPORT_FORMAT, "n": count, "test": {"kind": "one-sided t", "alpha": ALPHA, "power": POWER},
            "currency": {"units": "account currency per trade", "sd": net_sd,
                         "mde": minimum_detectable_expectancy(count, net_sd)},
            "r": {"units": "R per trade", "definition": R_DEFINITION, "sd": r_sd,
                  "mde": minimum_detectable_expectancy(count, r_sd)},
            "dependence": {"model": "AR(1) lag-1 autocorrelation of trade outcomes, n_eff = n (1 - rho) / (1 + rho)",
                           "rho_observed": None if rho_observed is None else round(rho_observed, 6),
                           "sensitivity": dependence},
            "limitations": ["independent trades and a stable trade frequency assumed at rho 0",
                            "two windows, stressed scenarios and the DSR make the nominal MDE optimistic",
                            "more seeds or subdivided dates never add independent observations"],
            "use": "reported only; never used to pass"}  # fmt: skip


def power_ex_ante(development: Mapping[str, Any]) -> dict[str, Any]:
    """The protocol/1 power block (unchanged bytes: part of the frozen protocol body). Its MDE is in account currency
    (``POWER_V1_UNITS``); the R and dependence view is ``power_report`` (techi-validation-power/2)."""
    trades, days = int(development["trades"]), int(development["open_market_days"])
    rate = trades / days if days > 0 else None
    per_window = {w: {"open_market_days": (d := open_market_days(a, b)),
                      "expected_trades": None if rate is None else round(rate * d, 2)}
                  for w, a, b in WINDOWS}  # fmt: skip
    pooled = (
        None
        if rate is None
        else round(sum(v["expected_trades"] or 0 for v in per_window.values()), 2)
    )
    return {"trades_per_open_market_day": None if rate is None else round(rate, 6), "windows": per_window,
            "expected_pooled_trades": pooled,
            "minimum_detectable_expectancy": None if pooled is None else
            minimum_detectable_expectancy(int(pooled), development.get("net_sd")),
            "test": {"kind": "one-sided t", "alpha": ALPHA, "power": POWER},
            "use": "reported only; never used to pass"}  # fmt: skip


# ---------------------------------------------------------------------------- the protocol
def aggregation_rule_sha256() -> str:
    """The identity of the frozen aggregation and pooling rules (canonical JSON of both constants)."""
    return hashlib.sha256(json.dumps({"aggregation": AGGREGATION_RULE, "pooling": POOLING_RULE}, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()  # fmt: skip


def canonical_warmup_bars(spec: Mapping[str, Any]) -> int:
    """The engine's own warm-up of a specification in bars of its timeframe (``campaigns.warmup_minutes``, planner 2:
    every indicator on its own timeframe), rounded up and at least 1. The protocol never chooses it freely."""
    from maq_api.research import campaigns

    base = campaigns.TF_MINUTES.get(str(spec.get("timeframe")), 1)
    return max(1, -(-campaigns.warmup_minutes(spec, planner=2) // base))


def bar_spread_problem(
    parameters: Mapping[str, Any], usable: Any
) -> tuple[list[str], dict[str, bool]]:
    """The specification's bar-spread readers and the validated per-window flags; raises ``bar_spread_not_usable``
    when the specification reads the bar spread and a window's export cannot provide it."""
    from maq_api.factory.spec import load as load_spec

    windows = [w for w, _, _ in WINDOWS]
    if not isinstance(usable, Mapping) or set(usable) != set(windows) or \
            any(not isinstance(usable[w], bool) for w in windows):  # fmt: skip
        raise ProtocolError(
            "invalid_protocol", "bar_spread_usable names V1 and V2 with a boolean each"
        )
    try:
        readers = load_spec(dict(parameters)).bar_spread_readers()
    except ValueError as error:
        raise ProtocolError("invalid_parameters", str(error)[:200]) from error
    unusable = [w for w in windows if not usable[w]]
    if readers and unusable:
        raise ProtocolError("bar_spread_not_usable", f"the specification reads the bar spread ({', '.join(readers)}) "
                                                     f"and {', '.join(unusable)} has no usable bar spread column")  # fmt: skip
    return readers, {w: bool(usable[w]) for w in windows}


def build(*, strategy_version: str, parameters: Mapping[str, Any], cost_profile: Mapping[str, Any],
          costs: Mapping[str, str], datasets: Mapping[str, str], warmup_bars: int, seed: int,
          development: Mapping[str, Any], bar_spread_usable: Mapping[str, bool]) -> dict[str, Any]:  # fmt: skip
    """The frozen protocol (``protocol_sha256`` = the sha256 of its canonical body). Raises ``ProtocolError``.
    ``bar_spread_usable``: per window, whether its export's bar spread column is usable (required; the reviewed
    facts are ``validation_eligibility.BAR_SPREAD_USABLE``)."""
    from maq_api.factory.spec import load as load_spec

    _sha(strategy_version, "strategy_version")
    try:
        found = load_spec(dict(parameters)).version_id()
    except ValueError as error:
        raise ProtocolError("invalid_parameters", str(error)[:200]) from error
    if found != strategy_version:
        raise ProtocolError(
            "parameters_mismatch", "the parameters are not the strategy version's specification"
        )
    if set(costs) != set(SCENARIOS):
        raise ProtocolError("invalid_protocol", f"costs name exactly {list(SCENARIOS)}")
    if set(datasets) != {w for w, _, _ in WINDOWS}:
        raise ProtocolError("invalid_protocol", "datasets name exactly V1 and V2 (one export each)")
    if len(set(datasets.values())) != len(datasets):
        raise ProtocolError(
            "windows_not_separate", "V1 and V2 are two exports, never one concatenated file"
        )
    if not isinstance(warmup_bars, int) or not 1 <= warmup_bars <= MAX_WARMUP_BARS:
        raise ProtocolError(
            "invalid_warmup", f"warmup_bars is an explicit count 1..{MAX_WARMUP_BARS}"
        )
    canonical = canonical_warmup_bars(parameters)
    if warmup_bars < canonical:  # never fewer bars than the engine's indicators need (no state from outside V)
        raise ProtocolError("warmup_below_canonical", f"warmup_bars must be at least the engine's canonical warm-up "
                                                      f"of this specification ({canonical} bars)")  # fmt: skip
    if not isinstance(seed, int) or not 0 <= seed <= 2**31 - 1:
        raise ProtocolError("invalid_protocol", "seed")
    readers, usable = bar_spread_problem(parameters, bar_spread_usable)
    if set(cost_profile) != {"key", "version", "sha256"}:
        raise ProtocolError("invalid_protocol", "cost_profile is {key, version, sha256}")
    dev = {"trades": int(development["trades"]), "open_market_days": int(development["open_market_days"]),
           "net_sd": None if development.get("net_sd") is None else float(development["net_sd"]),
           "evidence": sorted(str(e) for e in development.get("evidence") or [])}  # fmt: skip
    body = {
        "format": FORMAT, "strategy_version": strategy_version, "parameters": dict(parameters),
        "cost_profile": {"key": str(cost_profile["key"]), "version": int(cost_profile["version"]),
                         "sha256": _sha(cost_profile["sha256"], "cost_profile.sha256")},
        "costs": {s: _sha(costs[s], f"costs.{s}") for s in SCENARIOS},
        "windows": [{"id": w, "start": a.isoformat(), "end": b.isoformat(),
                     "dataset_sha256": _sha(datasets[w], f"datasets.{w}")} for w, a, b in WINDOWS],
        "evaluation": {"purpose": "validation", "separate_windows": True, "concatenated": False,
                       "state_across_exclusion": "none: each window is its own engine run on its own export",
                       "warmup_bars": warmup_bars, "warmup_canonical_bars": canonical,
                       "warmup": "the window's own export only: the first evaluated bar is the bar after the first "
                                 "warmup_bars bars of the export on the strategy timeframe; nothing before the "
                                 "window start is read from another span",
                       "gap_policy": GAP_POLICY_CURRENT, "seed": seed, "scenarios": list(SCENARIOS),
                       "representative_scenario": REPRESENTATIVE, "bar_spread_usable": usable,
                       "bar_spread_readers": readers, "pooling": POOLING_RULE},
        "exclusions": {"coverage": [{"start": a.isoformat(), "end": b.isoformat(), "reason": r}
                                    for a, b, r in spans.VALIDATION_EXCLUSIONS],
                       "embargo": {"start": EMBARGO[0].isoformat(), "end": EMBARGO[1].isoformat()}},
        "span_register_sha256": spans.REGISTER_SHA256,
        "evaluation_register_sha256": spans.register_with_v_eligible()["sha256"],
        "gates": GATES, "aggregation": AGGREGATION_RULE,
        "development": dev, "power": power_ex_ante(dev),
    }  # fmt: skip
    return {**body, "protocol_sha256": sha256_of(body)}


def verify(protocol: Mapping[str, Any]) -> str:
    """The protocol's sha256 when it recomputes and names the frozen rule and gates; raises otherwise."""
    if protocol.get("format") != FORMAT:
        raise ProtocolError("invalid_protocol", "not a techi-validation-protocol/1 document")
    body = {k: v for k, v in protocol.items() if k != "protocol_sha256"}
    sha = sha256_of(body)
    if sha != protocol.get("protocol_sha256"):
        raise ProtocolError(
            "protocol_changed", "protocol_sha256 does not recompute (the document was changed)"
        )
    if json.loads(canonical(body["gates"])) != json.loads(canonical(GATES)) or \
            json.loads(canonical(body["aggregation"])) != json.loads(canonical(AGGREGATION_RULE)):  # fmt: skip
        raise ProtocolError(
            "protocol_rule_changed", "the gates or the aggregation rule differ from the frozen rule"
        )
    evaluation = body.get("evaluation") or {}
    if json.loads(canonical(evaluation.get("pooling"))) != json.loads(canonical(POOLING_RULE)):
        raise ProtocolError(
            "protocol_rule_changed", "the pooling rule differs from the frozen rule"
        )
    readers, _ = bar_spread_problem(
        body.get("parameters") or {}, evaluation.get("bar_spread_usable")
    )
    if readers != evaluation.get("bar_spread_readers"):
        raise ProtocolError("invalid_protocol", "bar_spread_readers is not the specification's")
    return sha


def window_bounds(protocol: Mapping[str, Any], window_id: str) -> tuple[datetime, datetime, str]:
    for w in protocol["windows"]:
        if w["id"] == window_id:
            return spans._aware(w["start"]), spans._aware(w["end"]), str(w["dataset_sha256"])
    raise ProtocolError("unknown_window", window_id)


# ---------------------------------------------------------------------------- pooled daily returns (G4 basis)
def session_close(day: date) -> datetime:
    """The UTC close (17:00 New York) of the ``xau-session-17ny/1`` session ``day``."""
    from maq_markets import sessions

    return datetime.combine(day, time(17, 0), tzinfo=sessions.NEW_YORK).astimezone(UTC)


def last_complete_session(window_end: datetime) -> date:
    """The last session that closes at or before ``window_end`` (V1: 2023-01-31; V2: 2023-12-29)."""
    from maq_markets import sessions

    day = sessions.last_session_before(window_end - timedelta(seconds=1))
    while session_close(day) > window_end or day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def window_daily_returns(trades: Sequence[Mapping[str, Any]], *, first_bar: datetime, window_end: datetime,
                         balance: float = qualification.BALANCE) -> dict[date, float]:  # fmt: skip
    """``POOLING_RULE`` for ONE window: compounded closed-trade equity returns on the window's own session calendar
    (first evaluated bar's session .. ``last_complete_session``); a later exit is realized in the last session. It
    never creates a session outside the window (the shared ``trial_ledger.daily_returns`` is unchanged).

    F08 (SF2.2): this IS the common series ``research.daily_series`` ``techi-daily-series/1`` (same calendar, edges,
    zero sessions and equity basis); it delegates there, so the frozen pooling rule's output is unchanged."""
    from maq_api.research import daily_series

    return daily_series.series([{"exit": t["exit"], "net": t["net"]} for t in trades], start=first_bar,
                               end=window_end, capital=balance)  # fmt: skip


# ---------------------------------------------------------------------------- per-run summary and aggregation
def run_summary(
    result: Mapping[str, Any], *, window_start: datetime, window_end: datetime
) -> dict[str, Any]:
    """The formal-evaluation summary of one runner result (``techi-research-result/2``): the evidence metrics
    (``evidence.compute_metrics`` on the trade schema), the gates of ``qualification.gates`` (G1/G2/G3) and the
    session daily returns of the window's own calendar (``window_daily_returns``, 10 000 balance)."""
    from maq_api.research import evidence

    trades = list(result.get("trade_list") or [])
    metrics = evidence.compute_metrics(evidence.read_trades(evidence.trades_csv(trades)))
    bench = result.get("benchmark") if isinstance(result.get("benchmark"), Mapping) else None
    gates = qualification.gates({"trades": metrics.trades, "metrics": {
        "expectancy": metrics.expectancy, "max_drawdown": metrics.max_drawdown, "benchmark": bench}})  # fmt: skip
    returns = window_daily_returns(
        [{"exit": t["exit_time"], "net": t["net"]} for t in trades if t.get("exit_time")],
        first_bar=window_start, window_end=window_end)  # fmt: skip
    nets = [float(t["net"]) for t in trades]
    rs = r_multiples(trades)  # F11: R per trade (stop-distance R), reported beside the currency dispersion
    return {"trades": metrics.trades, "net_units": "account currency",
            "r_trades": len(rs), "r_mean": round(statistics.fmean(rs), 6) if rs else None,
            "r_sd": round(statistics.stdev(rs), 6) if len(rs) > 1 else None,
            "r_lag1_autocorrelation": None if (ac := lag1_autocorrelation(rs)) is None else round(ac, 6), "net": metrics.net, "expectancy": metrics.expectancy,
            "max_drawdown": metrics.max_drawdown, "net_sd": round(statistics.stdev(nets), 6) if len(nets) > 1
            else None, "g2": None if bench is None else {"g2_pass": bench.get("g2_pass"), "p95": bench.get("p95")},
            "gates": {k: gates[k] for k in ("G1", "G2", "G3")}, "daily_observations": len(returns),
            "daily_returns": {d.isoformat(): round(v, 12) for d, v in sorted(returns.items())}}  # fmt: skip


def _pooled_sd(parts: Sequence[tuple[int, float | None, float | None]]) -> float | None:
    """Pooled per-trade standard deviation of windows given (n, mean, sd)."""
    n = sum(p[0] for p in parts)
    if n < 2 or any(p[0] > 1 and (p[1] is None or p[2] is None) for p in parts):
        return None
    mean = sum(p[0] * (p[1] or 0.0) for p in parts) / n
    ss = sum((p[0] - 1) * (p[2] or 0.0) ** 2 + p[0] * ((p[1] or 0.0) - mean) ** 2 for p in parts)
    return math.sqrt(ss / (n - 1))


def aggregate(protocol: Mapping[str, Any], runs: Sequence[Mapping[str, Any]],
              g4: Mapping[str, Any] | None) -> dict[str, Any]:  # fmt: skip
    """The verdict of the PROPOSED rule ``techi-validation-aggregation/1`` (pure; see the module docstring).

    ``runs``: one record per (window, scenario): ``{"window", "scenario", "status": "complete" | "technical_failure",
    "summary": run_summary(...) | None, "error": code | None}``. ``g4``: ``trial_ledger.dsr_at_bases`` of the pooled
    base daily returns at the current ledger (which counts this look), or None."""
    verify(protocol)
    by = {(str(r["window"]), str(r["scenario"])): r for r in runs}
    windows: dict[str, Any] = {}
    fail_reasons: list[str] = []
    inconclusive: list[str] = []
    for w in (w["id"] for w in protocol["windows"]):
        scen: dict[str, Any] = {}
        incomplete: list[str] = []
        for s in SCENARIOS:
            r = by.get((w, s))
            summary = (r or {}).get("summary")
            if r is None or r.get("status") != "complete" or not isinstance(summary, Mapping):
                incomplete.append(f"{s}: {(r or {}).get('error') or 'missing'}")
                continue
            if summary.get("g2") is None:
                incomplete.append(f"{s}: G2 not provided by the run")
                continue
            scen[s] = {
                "trades": int(summary["trades"]),
                "gates": dict(summary["gates"]),
                "expectancy": summary.get("expectancy"),
                "max_drawdown": summary.get("max_drawdown"),
            }
        trades = min((v["trades"] for v in scen.values()), default=0) if not incomplete else None
        # a failure counts only from a scenario run with at least MIN_WINDOW_TRADES trades
        failed = sorted(f"{s}.{g}" for s, v in scen.items() if v["trades"] >= MIN_WINDOW_TRADES
                        for g, x in v["gates"].items() if x == "fail")  # fmt: skip
        if failed:
            status = "fail"
            fail_reasons.append(f"{w}: {', '.join(failed)}")
        elif incomplete:
            status = "incomplete"
            inconclusive.append(f"{w}: technically incomplete ({'; '.join(incomplete)})")
        elif trades is not None and trades < MIN_WINDOW_TRADES:
            status = "insufficient_trades"
            inconclusive.append(f"{w}: {trades} trades < {MIN_WINDOW_TRADES}")
        else:
            status = "pass"
        windows[w] = {"status": status, "trades": trades, "failed_gates": failed, "scenarios": scen,
                      "incomplete": incomplete}  # fmt: skip
    complete = all(not v["incomplete"] for v in windows.values())
    pooled_trades = sum(v["trades"] or 0 for v in windows.values()) if complete else None
    g5 = "unavailable" if pooled_trades is None else ("pass" if pooled_trades >= qualification.G5_MIN_TRADES
                                                       else "fail")  # fmt: skip
    if g5 == "fail":
        inconclusive.append(
            f"pooled trades {pooled_trades} < G5 minimum {qualification.G5_MIN_TRADES}"
        )
    dsr = None if g4 is None or g4.get("available") is not True else g4.get("dsr_n_sel")
    if dsr is None:
        g4_status = "unavailable"
        inconclusive.append(f"G4 unavailable ({(g4 or {}).get('reason', 'not computed')})")
    else:
        g4_status = "pass" if float(dsr) >= G4_MIN_DSR else "fail"
    if fail_reasons:
        verdict = "FAIL"
    elif inconclusive:
        verdict = "INCONCLUSIVE"
    elif g4_status == "fail":
        n_sel = (g4 or {}).get("n_sel")
        verdict, fail_reasons = "FAIL", [f"G4: DSR {dsr} < {G4_MIN_DSR} at N_sel {n_sel}"]
    else:
        verdict = "PASS"
    base = [by.get((w, REPRESENTATIVE)) for w in windows]
    parts = [(int(sm["trades"]), sm.get("expectancy"), sm.get("net_sd")) for r in base
             if r is not None and isinstance(sm := r.get("summary"), Mapping)]  # fmt: skip
    pooled_n = sum(p[0] for p in parts)
    pooled_sd = _pooled_sd(parts)
    observations = {str(r["window"]): len((r.get("summary") or {}).get("daily_returns") or {}) for r in base
                    if r is not None and isinstance(r.get("summary"), Mapping)}  # fmt: skip
    r_parts = [(int(sm["r_trades"]), sm.get("r_mean"), sm.get("r_sd")) for r in base
               if r is not None and isinstance(sm := r.get("summary"), Mapping) and sm.get("r_trades")]  # fmt: skip
    r_sd = _pooled_sd(r_parts) if r_parts else None
    rhos = [sm["r_lag1_autocorrelation"] for r in base if r is not None and isinstance(sm := r.get("summary"), Mapping)
            and sm.get("r_lag1_autocorrelation") is not None]  # fmt: skip
    return {"rule": AGGREGATION_RULE["id"], "rule_status": AGGREGATION_RULE["status"], "verdict": verdict,
            "fail_reasons": fail_reasons, "inconclusive_reasons": inconclusive if verdict == "INCONCLUSIVE" else [],
            "windows": windows,
            "pooled": {"trades": pooled_trades, "G5": g5, "G5_min": qualification.G5_MIN_TRADES,
                       "daily_observations": {**observations, "total": sum(observations.values()),
                                              "rule": POOLING_RULE["id"]},
                       "G4": g4_status, "G4_min": G4_MIN_DSR,
                       "dsr": None if g4 is None else {k: g4.get(k) for k in ("available", "dsr_n_sel", "n_sel",
                                                                             "n_raw", "daily_sharpe", "days",
                                                                             "reason")}},
            "power": {"ex_ante": protocol.get("power"),
                      "observed": {"pooled_base_trades": pooled_n,
                                   "pooled_net_sd": None if pooled_sd is None else round(pooled_sd, 6),
                                   "minimum_detectable_expectancy": minimum_detectable_expectancy(pooled_n,
                                                                                                   pooled_sd),
                                   "units": POWER_V1_UNITS},
                      "report": power_report(pooled_n, net_sd=pooled_sd, r_sd=None if r_sd is None else round(r_sd, 6),
                                             rho_observed=max(rhos) if rhos else None),
                      "use": "reported only; never used to pass"}}  # fmt: skip


def pooled_returns(runs: Sequence[Mapping[str, Any]]) -> dict[date, float]:
    """``POOLING_RULE``: the representative (base) daily returns of V1 and V2 as the disjoint union of the two
    window calendars (never concatenated bars, never a filled session between them). A session that does not close
    inside its own window (e.g. one in the coverage exclusion) is refused, so the exclusion never adds an
    observation."""
    bounds = {w: (a, b) for w, a, b in WINDOWS}
    out: dict[date, float] = {}
    for r in runs:
        summary = r.get("summary")
        if (
            r.get("scenario") == REPRESENTATIVE
            and r.get("status") == "complete"
            and isinstance(summary, Mapping)
        ):
            lo, hi = bounds[str(r.get("window"))]
            for d, v in (summary.get("daily_returns") or {}).items():
                day = date.fromisoformat(str(d))
                if day in out:
                    raise ProtocolError("windows_overlap", f"session {d} appears in two windows")
                if not lo < session_close(day) <= hi or any(a < session_close(day) <= b for a, b, _ in
                                                             spans.VALIDATION_EXCLUSIONS):  # fmt: skip
                    raise ProtocolError(
                        "session_outside_window", f"session {d} does not close inside {r['window']}"
                    )
                out[day] = float(v)
    return out
