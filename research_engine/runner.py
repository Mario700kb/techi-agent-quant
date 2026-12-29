"""IRE-1: the research-engine runner (one job in, one result out; network none in the container).

Usage inside the ``research-engine`` image (read-only inputs, one writable output directory)::

    python -m research_engine.runner --job /in/job.json --strategy /in/strategy.json \
        --dataset /in/dataset.csv --costs /in/costs.json --out /out/result.json

Every input is bound to the job by its content hash, and the hold-out (``jobs.PROTECTED_FROM``,
2026-08-10T00:00Z, OD-06 A) is enforced at every step:

1. **Job:** ``research.jobs.parse_spec`` refuses a window that ends after the boundary (IRE-2).
2. **Dataset selection:** the file must hash to the job's ``dataset``. A registered research dataset must END before the
   boundary: a dataset holding any bar that opens at or after it is refused as a whole and nothing is run.
3. **Warm-up:** indicators warm up only on bars BEFORE the window start, taken from the same dataset.
4. **Execution:** the engine receives only bars that close at or before the window end. No bar after the window, and
   therefore none after the boundary, ever reaches it.
5. **Result:** every trade and equity time must lie inside the window, or the result is discarded.

The result (``techi-research-result/1``) records the job hash, the strategy version, dataset and cost-model hashes,
the window, the bars used, the engine's result digest and the sha256 of the engine source: the same inputs and the
same engine give the same bytes, in or out of the container.

**Span eligibility (OD-18, fail closed, every job):** before a bar reaches the engine the WHOLE dataset (first ..
last bar) and the range actually read (first warm-up bar .. window end) pass ``spans.assert_job_window`` for the job's
purpose (``development``; the validator passes ``validation``): any bar in U (unclassified), H, or V for development
refuses the whole dataset.

**External historical data (A6 / B4):**

* ``techi-thirdparty-bars/1`` is accepted only with ``time_basis=utc_rule_normalized``, a ``clock_rule`` in
  ``acquisition.clock.APPROVED_RULES`` (else ``clock_unapproved``), a ``timezone_derivation`` that names that rule
  and an ``excluded_duplicate_rows`` count (else ``provenance_incomplete``). ``utc_source_declared`` bars are never
  executable (``clock_unverified``). The header is checked BEFORE any row is parsed. The bars are UTC as normalized;
  their spread column (a source quote minimum) is never read: the engine bars carry 0.0, the fill spread comes only
  from the cost model, and a strategy whose filters read bar spreads is refused (``bar_spread_unsupported``).
* ``techi-research-costs/2`` (``load_costs_v2``) is a CLOSED, canonical document: its file sha256 (the job's
  ``cost_model``) covers the session spread model, the execution assumptions (slippage, commission per lot round turn
  marked modeled/provisional, latency recorded but not simulated), swap, the scenario id and multipliers, the source
  ``techi-cost-profile/3`` key/version/sha256, the contract and the server ``timezone_rule``. Third-party bars need
  it (``modeled_spread_required``). Decision: an MT5 export under costs/2 ALWAYS pays the modeled session spread,
  never its bar column (the column stays a point-in-time filter input only); costs/1 keeps the legacy bar spread
  and its results byte for byte.
* Every costs/2 run applies the engine's data-gap policy (``engine.UNSUPPORTED_GAP_MINUTES``): no entry across an
  unsupported gap, and a position open across one rejects the simulation (``gap_open_position``). The documented
  holiday closures of the export's broker (``research_engine.holidays``, ``techi-xau-holiday-closures/1``; IC
  Markets exports only) are closed time like the weekend; the calendar sha256 is recorded in ``data_gaps``.
* Timeframe resolution (``maq_api.research.resolution``, ``techi-timeframe-resolution/1``): the dataset timeframe
  equals the strategy timeframe, or the strategy timeframe is DERIVED from it into COMPLETE buckets only, after the
  clock and span checks and before warm-up and window slicing: an MT5 M5 export -> M15 / H1 by
  ``maq_api.factory.timeframes`` (``techi-aggregate/1``), third-party M1 -> M5 / M15 / H1 by
  ``backtest.aggregate_m1`` (``techi-aggregate-m1/1``). An incomplete bucket is dropped (missing time for the gap
  rule), never filled. Anything else is refused (``timeframe_mismatch``). The aggregation (source dataset sha256,
  method, derived ``bars_sha256``, dropped buckets, the resolution) is recorded in ``dataset_provenance.aggregation``.
* Gap policy (WA-1 design R, AQ #29): a job spec with ``gap_policy`` ``source_minutes/1`` (costs/2 only, else
  ``gap_policy_unsupported``) derives with ``techi-aggregate/2`` (MT5 M5 -> M15 / H1) or ``techi-aggregate-m1/2``
  (third-party M1): partial buckets reach the engine as exits-only bars, and the engine measures gaps on the source
  timeline (``engine.run(gap_policy=...)``). The result adds ``gap_policy`` and the source-timeline gap counts in
  ``data_gaps``; without the field every result is the earlier one, byte for byte (only ``engine_sha256`` moves
  with the engine identity).
* Engine identity (``engine_sha256``): the research_engine sources (``ENGINE_FILES``) AND the aggregation module
  ``maq_api/factory/timeframes.py`` (``AGGREGATION_FILES``): a change of the derivation changes the recorded identity.
  WS-B1: the ``techi-strategy/3`` indicator module ``maq_api/factory/indicators_ext.py`` (``INDICATOR_FILES``) is
  hashed after them, so a /3 result is bound to the formulas it was computed with.
* A strategy that ``requires_session_clock()`` (techi-strategy/2) needs a verified clock (``clock_unverified``
  otherwise): third-party bars by an approved rule, an MT5 export by a recorded D-SF-9 rule.

A costs/2 run writes ``techi-research-result/2``: the /1 fields plus ``costs``, ``dataset_provenance``, ``span`` and
``data_gaps``.

SF2-04: ``--kind screen`` (``--batch``, ``--costs-base``, ``--costs-stress`` instead of ``--strategy`` / ``--costs``) runs
a screening batch (``research_engine.screening``, ``techi-screen-result/1``, never evidence). The data preparation of
one run is ``prepare_run`` (header -> strategy/source checks -> ``parse_source`` -> ``derive_frame`` -> ``place``); the
screening path calls its parts so the dataset is parsed once per batch and each timeframe derived once.

R1 (operator approval D3, 2026-12-21): a ``backtest`` job whose strategy file is a ``techi-scalp-variant/1`` document of
the frozen scalping preregistration (``maq_api.research.scalp_study``) is run by ``research_engine.scalp_replay``
(``techi-research-result/2`` plus a ``scalping`` block; the same hold-out, span, dataset and cost checks; its
``engine_sha256`` adds the replay and the reused ``maq_api.scalping`` modules). Every other job is unchanged.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final

from maq_api.factory import mt5_export
from maq_api.factory.evidence import TIMEZONE_RULES
from maq_api.factory.spec import StrategySpec
from maq_api.factory.spec import load as load_strategy
from maq_api.research import instruments, jobs, resolution, spans
from maq_api.research.acquisition import clock as acquisition_clock
from research_engine import backtest, engine, excursions, holidays

RESULT_FORMAT: Final = "techi-research-result/1"
RESULT_FORMAT_V2: Final = "techi-research-result/2"
COSTS_FORMAT: Final = "techi-research-costs/1"
COSTS_FORMAT_V2: Final = "techi-research-costs/2"
COST_PROFILE_FORMAT: Final = "techi-cost-profile/3"
SESSION_BUCKETS: Final = (
    "asia",
    "asia_london",
    "london",
    "london_new_york",
    "new_york",
    "off_hours",
)
PURPOSES: Final = ("development", "validation")
EXIT_REFUSED: Final = 3
ENGINE_FILES: Final = ("engine.py", "backtest.py", "protocol.py", "runner.py", "holidays.py", "screening.py",
                            "edge.py", "folds.py", "diagnostics.py", "factors.py", "excursions.py")  # SF2: + screening; SF2.1: + edge; MI: + folds, diagnostics; AD-05: + factors; AQ #38: + excursions
#: WA-1 / A4-03 (AQ #29): the aggregation the runner derives M15 / H1 with is part of the engine identity (paths relative
#: to the ``maq_api`` package; hashed after ``ENGINE_FILES`` under their package path)
AGGREGATION_FILES: Final = ("factory/timeframes.py",)
#: WS-B1: the techi-strategy/3 indicators (same rule as ``AGGREGATION_FILES``; hashed after them)
INDICATOR_FILES: Final = ("factory/indicators_ext.py",
                           # Market Intelligence (v03.19.2): the regime and cross-asset feature code that decides values
                           "factory/indicators_regime.py", "research/regimes.py", "features/crossasset.py",
                           "features/multiseries.py", "features/featurefile.py")


class RunError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def engine_source_sha256() -> str:
    """The engine identity recorded with every result: the research_engine sources (``ENGINE_FILES``), the
    aggregation module (``AGGREGATION_FILES``) and the /3 indicators (``INDICATOR_FILES``, both under ``maq_api/``),
    in a fixed order."""
    import maq_api

    root = Path(__file__).resolve().parent
    package = Path(maq_api.__file__).resolve().parent
    digest = hashlib.sha256()
    for name in ENGINE_FILES:
        digest.update(name.encode() + b"\0" + (root / name).read_bytes() + b"\0")
    for name in (*AGGREGATION_FILES, *INDICATOR_FILES):
        digest.update(f"maq_api/{name}".encode() + b"\0" + (package / name).read_bytes() + b"\0")
    return digest.hexdigest()


def load_costs(raw: bytes) -> tuple[engine.Costs, str]:
    """``techi-research-costs/1``: a closed document of execution costs and the server's recorded time-zone rule."""
    try:
        doc = json.loads(raw)
    except ValueError as error:
        raise RunError("invalid_costs", "not JSON") from error
    keys = {"format", "timezone_rule", "slippage", "commission_per_lot"}
    if not isinstance(doc, dict) or set(doc) != keys or doc.get("format") != COSTS_FORMAT:
        raise RunError(
            "invalid_costs", f"expected exactly {sorted(keys)} with format {COSTS_FORMAT}"
        )
    if doc["timezone_rule"] not in TIMEZONE_RULES:
        raise RunError("invalid_costs", "unknown timezone_rule")
    values = [doc["slippage"], doc["commission_per_lot"]]
    if not all(
        isinstance(v, int | float) and not isinstance(v, bool) and 0 <= v <= 1000 for v in values
    ):
        raise RunError(
            "invalid_costs", "slippage and commission_per_lot must be numbers in [0, 1000]"
        )
    return engine.Costs(
        slippage=float(doc["slippage"]), commission_per_lot=float(doc["commission_per_lot"])
    ), str(doc["timezone_rule"])


# --------------------------------------------------------------------------- techi-research-costs/2
_SHA = re.compile(r"^[0-9a-f]{64}$")
_KEY = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
_SCENARIO = re.compile(r"^[a-z][a-z0-9_.]{0,31}$")
#: OD-33 C: a modeled Standard account has no separate commission; its trading cost is the spread markup in the profile
STANDARD_ZERO_REASON: Final = "standard_account_cost_in_spread"
V2_KEYS: Final = frozenset({"format", "timezone_rule", "cost_profile", "spread_model", "execution", "swap",
                            "scenario", "contract"})  # fmt: skip
#: H7: a profile's ``financing`` (``techi-financing-model/1``, the swap of one documented broker specification applied as
#: a constant current-specification assumption) adds these to the swap block; absent = the earlier bytes
FINANCING_APPLICATION: Final = "constant_current_specification"
FINANCING_KEYS: Final = ("application", "spec_sha256", "cost_multiplier")
#: OD-55: ``techi-financing-model/2`` adds these: 7 nights a week, three of them on the broker's own day (Monday = 0).
#: Absent = the rule of the recorded results (every server midnight, Wednesday x3)
FINANCING_MODEL_V2: Final = "techi-financing-model/2"
SWAP_NIGHTS: Final = "techi-swap-nights/2"
NIGHTS_KEYS: Final = ("nights", "triple_weekday")
WEEKDAYS: Final = ("monday", "tuesday", "wednesday", "thursday", "friday")
CONTRACT_KEYS: Final = (
    "point",
    "tick_size",
    "tick_value",
    "volume_min",
    "volume_step",
    "contract_size",
)


@dataclass(frozen=True)
class CostsV2:
    """A loaded ``techi-research-costs/2`` document (``doc``) and its canonical sha256."""

    doc: dict[str, Any]
    sha256: str

    @property
    def timezone_rule(self) -> str:
        return str(self.doc["timezone_rule"])

    @property
    def point(self) -> float:
        return float(self.doc["contract"]["point"])

    def contract(self) -> engine.Contract:
        c = self.doc["contract"]
        return engine.Contract(tick_size=float(c["tick_size"]), tick_value=float(c["tick_value"]),
                               volume_min=float(c["volume_min"]), volume_step=float(c["volume_step"]),
                               point=float(c["point"]), contract_size=float(c["contract_size"]))  # fmt: skip

    def engine_costs(self) -> engine.Costs:
        """The engine's costs: the modeled session spread (never a bar column), the scenario applied."""
        d, point = self.doc, self.point
        sc, ex, swap = d["scenario"], d["execution"], d["swap"]
        model = engine.SpreadModel.from_session_buckets(
            {b: float(v["value"]) for b, v in d["spread_model"]["buckets"].items()}, point=point,
            multiplier=float(sc["spread_multiplier"]), scenario=str(sc["id"]), rule=self.timezone_rule,
            profile_sha256=str(d["cost_profile"]["sha256"]))  # fmt: skip
        slippage = (
            float(ex["slippage_points"]["value"]) + float(sc["slippage_add_points"])
        ) * point
        commission = float(ex["commission_per_lot_round_turn"]["value"]) * float(
            sc["commission_multiplier"]
        )
        modelled = swap["basis"] != "unavailable"
        return engine.Costs(slippage=slippage, commission_per_lot=commission, spread_model=model,
                            swap_long_points=float(swap["long_points"]) if modelled else 0.0,
                            swap_short_points=float(swap["short_points"]) if modelled else 0.0,
                            timezone_rule=self.timezone_rule if modelled else None,
                            triple_swap_weekday=int(swap.get("triple_weekday", 2)),
                            swap_weekend_nights="nights" not in swap)  # fmt: skip

    def summary(self) -> dict[str, Any]:
        d = self.doc
        return {"format": COSTS_FORMAT_V2, "sha256": self.sha256, "scenario": d["scenario"],
                "cost_profile": d["cost_profile"], "spread_label": engine.EXECUTION_LABEL,
                "spread_source": "cost_model_session_buckets (never a bar column)",
                "commission_status": d["execution"]["commission_per_lot_round_turn"]["status"],
                "latency_ms": d["execution"]["latency_ms"]["value"], "latency_simulated": False,
                "swap_modelled": d["swap"]["basis"] != "unavailable", "timezone_rule": self.timezone_rule,
                **({"swap_application": d["swap"]["application"], "swap_spec_sha256": d["swap"]["spec_sha256"],
                    "swap_cost_multiplier": d["swap"]["cost_multiplier"]} if "application" in d["swap"] else {}),
                **({"swap_nights": d["swap"]["nights"]} if "nights" in d["swap"] else {}),
                **({"commission_zero_reason": d["execution"]["commission_per_lot_round_turn"]["zero_reason"]}
                   if "zero_reason" in d["execution"]["commission_per_lot_round_turn"] else {})}  # fmt: skip


def _num(value: Any, lo: float, hi: float) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and lo <= value <= hi


def _closed(obj: Any, keys: set[str], where: str) -> dict[str, Any]:
    if not isinstance(obj, dict) or set(obj) != keys:
        raise RunError("invalid_costs", f"{where}: exactly {sorted(keys)}")
    return obj


def validate_costs_v2(doc: Any) -> dict[str, Any]:
    """The closed ``techi-research-costs/2`` schema; refuses anything unknown, missing or out of range."""
    d = _closed(doc, set(V2_KEYS), "techi-research-costs/2")
    if d["format"] != COSTS_FORMAT_V2:
        raise RunError("invalid_costs", f"format must be {COSTS_FORMAT_V2}")
    if d["timezone_rule"] not in TIMEZONE_RULES:
        raise RunError("invalid_costs", "unknown timezone_rule")
    prof = _closed(d["cost_profile"], {"format", "key", "version", "sha256"}, "cost_profile")
    if (prof["format"] != COST_PROFILE_FORMAT or not (isinstance(prof["key"], str) and _KEY.match(prof["key"]))
            or not (isinstance(prof["version"], int) and not isinstance(prof["version"], bool)
                    and prof["version"] >= 1)
            or not (isinstance(prof["sha256"], str) and _SHA.match(prof["sha256"]))):  # fmt: skip
        raise RunError(
            "invalid_costs",
            f"cost_profile: a registered {COST_PROFILE_FORMAT} key, version, sha256",
        )
    sm = _closed(d["spread_model"], {"kind", "unit", "buckets"}, "spread_model")
    if sm["kind"] != "session_buckets" or sm["unit"] != "points":
        raise RunError("invalid_costs", "spread_model: kind session_buckets, unit points")
    buckets = _closed(sm["buckets"], set(SESSION_BUCKETS), "spread_model.buckets")
    for name, b in buckets.items():
        _closed(b, {"value", "basis"}, f"spread_model.buckets.{name}")
        if b["basis"] not in ("modeled", "observed"):
            raise RunError(
                "spread_bucket_unavailable", f"{name}: an unavailable spread is never estimated"
            )
        if not _num(b["value"], 1e-9, 10_000):
            raise RunError(
                "invalid_costs", f"spread_model.buckets.{name}: a positive number of points"
            )
    ex = _closed(
        d["execution"],
        {"slippage_points", "commission_per_lot_round_turn", "latency_ms"},
        "execution",
    )
    slip = _closed(ex["slippage_points"], {"value", "basis"}, "execution.slippage_points")
    if slip["basis"] not in ("modeled", "observed") or not _num(slip["value"], 0, 1000):
        raise RunError(
            "invalid_costs", "execution.slippage_points: modeled/observed, 0..1000 points"
        )
    com_raw = ex["commission_per_lot_round_turn"]
    com_keys = {"value", "unit", "basis", "status"}
    if isinstance(com_raw, dict) and "zero_reason" in com_raw:
        com_keys = com_keys | {"zero_reason"}  # only an explicit Standard zero carries it (below)
    com = _closed(com_raw, com_keys, "execution.commission_per_lot_round_turn")
    if (com["basis"] not in ("modeled", "observed") or com["status"] not in ("provisional", "verified")
            or com["unit"] != "USD" or not _num(com["value"], 0, 1000)):  # fmt: skip
        raise RunError("invalid_costs", "commission_per_lot_round_turn: USD 0..1000, modeled/observed, "
                                        "provisional/verified")  # fmt: skip
    if "zero_reason" in com and (com["zero_reason"] != STANDARD_ZERO_REASON or com["value"] != 0
                                 or com["basis"] != "modeled"):  # fmt: skip
        raise RunError(
            "invalid_costs",
            f"zero_reason is only {STANDARD_ZERO_REASON!r} on a modeled zero commission",
        )
    if com["basis"] == "modeled" and (
        com["status"] != "provisional" or (com["value"] == 0 and "zero_reason" not in com)
    ):
        raise RunError(
            "invalid_costs",
            "a modeled commission is provisional and never zero (OD-33), unless a Standard profile declares "
            f"zero_reason {STANDARD_ZERO_REASON!r}",
        )
    lat = _closed(ex["latency_ms"], {"value", "basis", "simulated"}, "execution.latency_ms")
    if (
        lat["basis"] not in ("modeled", "observed", "unavailable")
        or lat["simulated"] is not False
        or not (
            (lat["basis"] == "unavailable" and lat["value"] is None)
            or _num(lat["value"], 0, 60_000)
        )
    ):
        raise RunError("invalid_costs", "execution.latency_ms: recorded only (simulated false), 0..60000 or "
                                        "unavailable null")  # fmt: skip
    swap_keys = {"long_points", "short_points", "basis"}
    if isinstance(d["swap"], dict) and "application" in d["swap"]:
        swap_keys |= set(FINANCING_KEYS)  # H7: only a profile's documented financing model carries them (below)
        if "nights" in d["swap"]:
            swap_keys |= set(NIGHTS_KEYS)
    swap = _closed(d["swap"], swap_keys, "swap")
    if "application" in swap and (
        swap["application"] != FINANCING_APPLICATION or swap["basis"] != "modeled"
        or not (isinstance(swap["spec_sha256"], str) and _SHA.match(swap["spec_sha256"]))
        or not _num(swap["cost_multiplier"], 1, 100)
    ):  # fmt: skip
        raise RunError("invalid_costs", f"swap: a modeled {FINANCING_APPLICATION} with its specification sha256 and "
                                        "a cost multiplier >= 1")  # fmt: skip
    if "nights" in swap and (swap["nights"] != SWAP_NIGHTS or type(swap["triple_weekday"]) is not int
                             or swap["triple_weekday"] not in range(5)):  # fmt: skip
        raise RunError("invalid_costs", f"swap: {SWAP_NIGHTS} with the triple day Monday (0) to Friday (4)")
    if swap["basis"] == "unavailable":
        if swap["long_points"] is not None or swap["short_points"] is not None:
            raise RunError("invalid_costs", "swap: unavailable values are null (never estimated)")
    elif swap["basis"] not in ("modeled", "observed") or not all(
        _num(swap[k], -10_000, 10_000) for k in ("long_points", "short_points")
    ):
        raise RunError("invalid_costs", "swap: modeled/observed points or unavailable nulls")
    sc = _closed(d["scenario"], {"id", "spread_multiplier", "slippage_add_points", "commission_multiplier"},
                 "scenario")  # fmt: skip
    if not (isinstance(sc["id"], str) and _SCENARIO.match(sc["id"])):
        raise RunError("invalid_costs", "scenario.id: a scenario name")
    if not (_num(sc["spread_multiplier"], 1, 100) and _num(sc["commission_multiplier"], 1, 100)
            and _num(sc["slippage_add_points"], 0, 1000)):  # fmt: skip
        raise RunError(
            "invalid_costs", "scenario: a stress never lowers a cost (multipliers >= 1, add >= 0)"
        )
    if sc["id"] == "base" and (sc["spread_multiplier"], sc["slippage_add_points"],
                               sc["commission_multiplier"]) != (1, 0, 1):  # fmt: skip
        raise RunError("invalid_costs", "scenario base is the unstressed profile (1, 0, 1)")
    contract = _closed(d["contract"], set(CONTRACT_KEYS), "contract")
    if not all(_num(contract[k], 1e-12, 1e9) for k in CONTRACT_KEYS):
        raise RunError("invalid_costs", "contract: positive numbers")
    return d


def load_costs_v2(raw: bytes) -> CostsV2:
    """``techi-research-costs/2``: the file must BE the canonical JSON of the document, so the job's ``cost_model``
    (the file sha256) is the canonical sha256 and covers every field."""
    try:
        doc = json.loads(raw)
    except ValueError as error:
        raise RunError("invalid_costs", "not JSON") from error
    validate_costs_v2(doc)
    if canonical(doc) != raw:
        raise RunError(
            "invalid_costs", "a techi-research-costs/2 file is its canonical JSON (sorted, compact)"
        )
    return CostsV2(doc=doc, sha256=sha256(raw))


def build_costs_v2(profile: dict[str, Any], *, key: str, version: int, profile_sha256: str, scenario: str,
                   timezone_rule: str, contract: dict[str, float]) -> bytes:  # fmt: skip
    """The canonical costs/2 bytes for one scenario of a registered ``techi-cost-profile/3`` (host side, no DB):
    the profile's content must hash to ``profile_sha256`` (``config_versions`` canonical sha256); every spread
    bucket must be given (an unavailable bucket is never estimated); ``base`` = the unstressed profile."""
    if sha256(canonical(profile)) != profile_sha256:
        raise RunError(
            "cost_profile_mismatch", "the profile content does not hash to the recorded sha256"
        )
    if profile.get("format") != COST_PROFILE_FORMAT:
        raise RunError("invalid_costs", f"not a {COST_PROFILE_FORMAT} document")
    spreads, comps = profile.get("spread_by_session") or {}, profile.get("components") or {}
    missing = [b for b in SESSION_BUCKETS if (spreads.get(b) or {}).get("value") is None]
    if missing:
        raise RunError("spread_bucket_unavailable", f"no spread for {', '.join(missing)}")
    if scenario == "base":
        stress: dict[str, Any] = {}
    elif scenario in (profile.get("scenarios") or {}):
        stress = profile["scenarios"][scenario]
    else:
        raise RunError("invalid_costs", f"unknown scenario {scenario!r}")
    com, slip, lat = (comps.get(k) or {} for k in ("commission_per_lot_round_turn", "slippage_points",
                                                   "latency_ms"))  # fmt: skip
    longs, shorts = comps.get("swap_long_points") or {}, comps.get("swap_short_points") or {}
    if com.get("value") is None or slip.get("value") is None:
        raise RunError("invalid_costs", "the profile has no commission or slippage value")
    account_type = str((profile.get("account") or {}).get("type") or "").lower()
    # OD-33 C: only a Standard account's modeled commission may be zero (its cost is in the modeled spread)
    standard_zero = (
        com["value"] == 0 and com.get("basis") == "modeled" and account_type == "standard"
    )
    swap_ok = longs.get("value") is not None and shorts.get("value") is not None
    swap: dict[str, Any] = {"long_points": longs.get("value") if swap_ok else None,
                            "short_points": shorts.get("value") if swap_ok else None,
                            "basis": (longs.get("basis") if swap_ok else "unavailable")}  # fmt: skip
    financing = profile.get("financing")
    if isinstance(financing, dict) and swap_ok:  # H7: the documented financing model, labelled and optionally stressed
        spec_point = ((financing.get("spec") or {}).get("contract") or {}).get("point")
        if spec_point != contract["point"]:
            raise RunError("swap_point_mismatch", f"the swap specification's point {spec_point} is not the contract "
                                                  f"point {contract['point']}: its swap points would be misapplied")  # fmt: skip
        m = float(stress.get("swap_cost_multiplier", 1))
        swap = {"long_points": _stressed(float(longs["value"]), m), "short_points": _stressed(float(shorts["value"]), m),
                "basis": "modeled", "application": financing.get("application"),
                "spec_sha256": financing.get("spec_sha256"), "cost_multiplier": m}  # fmt: skip
        if financing.get("format") == FINANCING_MODEL_V2:
            swap |= {"nights": SWAP_NIGHTS, "triple_weekday": WEEKDAYS.index(str(financing.get("triple_swap_day")))}
    doc = {
        "format": COSTS_FORMAT_V2, "timezone_rule": timezone_rule,
        "cost_profile": {"format": COST_PROFILE_FORMAT, "key": key, "version": version, "sha256": profile_sha256},
        "spread_model": {"kind": "session_buckets", "unit": "points",
                         "buckets": {b: {"value": spreads[b]["value"], "basis": spreads[b]["basis"]}
                                     for b in SESSION_BUCKETS}},
        "execution": {
            "slippage_points": {"value": slip["value"], "basis": slip["basis"]},
            "commission_per_lot_round_turn": {
                "value": com["value"], "unit": "USD", "basis": com["basis"],
                "status": "provisional" if com["basis"] == "modeled" else "verified",
                **({"zero_reason": STANDARD_ZERO_REASON} if standard_zero else {})},
            "latency_ms": {"value": lat.get("value"), "basis": lat.get("basis", "unavailable"), "simulated": False},
        },
        "swap": swap,
        "scenario": {"id": scenario, "spread_multiplier": stress.get("spread_multiplier", 1),
                     "slippage_add_points": stress.get("slippage_add_points", 0),
                     "commission_multiplier": stress.get("commission_multiplier", 1)},
        "contract": {k: contract[k] for k in CONTRACT_KEYS},
    }  # fmt: skip
    validate_costs_v2(doc)
    return canonical(doc)


def _stressed(value: float, multiplier: float) -> float:
    """H7 ``swap_cost_multiplier``: a swap cost (negative) grows by the factor, a credit (positive) shrinks by it (never
    lowers a cost); 1 = the captured value unchanged."""
    if multiplier == 1:
        return value
    return round(value * multiplier if value < 0 else value / multiplier, 6)


def _cost_format(raw: bytes) -> str:
    try:
        doc = json.loads(raw)
    except ValueError as error:
        raise RunError("invalid_costs", "not JSON") from error
    return str(doc.get("format")) if isinstance(doc, dict) else ""


# --------------------------------------------------------------------------- datasets
def header(raw: bytes) -> dict[str, str]:
    """The ``#`` header of a bar file, read BEFORE any row is parsed (provenance first)."""
    out: dict[str, str] = {}
    text = raw[3:] if raw[:3] == b"\xef\xbb\xbf" else raw
    for line in text.split(b"\n"):
        if not line.startswith(b"#"):
            if line.strip():
                break
            continue
        key, _, value = line[1:].decode("latin-1").strip().partition("=")
        out.setdefault(key.strip(), value.strip())
    return out


def check_third_party_clock(meta: dict[str, str]) -> dict[str, Any]:
    """UTC-normalization provenance of ``techi-thirdparty-bars/1``: an approved clock rule, or nothing runs."""
    basis = meta.get("time_basis")
    if basis == "utc_source_declared":
        raise RunError(
            "clock_unverified",
            "utc_source_declared bars (the source's declared clock) are not executable",
        )
    if basis != "utc_rule_normalized":
        raise RunError("clock_unverified", f"unknown time_basis {basis!r}")
    rule = meta.get("clock_rule", "")
    if rule not in acquisition_clock.APPROVED_RULES:
        raise RunError("clock_unapproved", f"clock_rule {rule!r} is not an approved rule")
    excluded = meta.get("excluded_duplicate_rows", "")
    if not excluded.isdigit():
        raise RunError("provenance_incomplete", "excluded_duplicate_rows must be a recorded count")
    if rule not in meta.get("timezone_derivation", ""):
        raise RunError("provenance_incomplete", "timezone_derivation does not name the clock rule")
    return {"format": mt5_export.FORMAT_THIRD_PARTY, "time_basis": basis, "clock_rule": rule,
            "excluded_duplicate_rows": int(excluded), "source_sha256": meta.get("source_sha256"),
            "clock_verified": True}  # fmt: skip


def third_party_bars(export: mt5_export.Export) -> list[engine.Bar]:
    """UTC bars as normalized by the approved clock rule. The spread column is NEVER read (0.0 in every bar)."""
    out: list[engine.Bar] = []
    for i, t in enumerate(export.time):
        utc = t.replace(tzinfo=jobs.PROTECTED_FROM.tzinfo)
        if out and utc <= out[-1].time:
            raise RunError("invalid_dataset", f"bar {i} ({t}) is not after the previous bar")
        out.append(
            engine.Bar(utc, export.open[i], export.high[i], export.low[i], export.close[i], 0.0)
        )
    return out


def reads_bar_spread(spec: StrategySpec) -> bool:
    """Does the strategy read the bar spread column (spread gate, hourly rollover statistics, spread stress)? H9: the
    one rule is ``StrategySpec.bar_spread_readers`` (the planner checks it before scheduling via
    ``resolution.compatibility``)."""
    return bool(spec.bar_spread_readers())


def _span(start: datetime, end: datetime, purpose: str, what: str) -> dict[str, Any]:
    try:
        return spans.assert_job_window(start, end, purpose=purpose)
    except spans.SpanRefused as error:
        raise RunError(error.code, f"{what}: {error}") from error


def _when(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=jobs.PROTECTED_FROM.tzinfo)


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


# --------------------------------------------------------------------------- run preparation (SF2-04: reusable)
@dataclass(frozen=True)
class Costing:
    """One loaded cost file: ``v2`` (None for costs/1), the engine costs and the server time-zone rule."""

    v2: CostsV2 | None
    costs: engine.Costs
    rule: str


def load_costing(costs_raw: bytes, gap_policy: str | None = None) -> Costing:
    """costs/1 or costs/2 by the file's own format; a ``gap_policy`` needs costs/2 (``gap_policy_unsupported``)."""
    v2 = load_costs_v2(costs_raw) if _cost_format(costs_raw) == COSTS_FORMAT_V2 else None
    if gap_policy is not None and v2 is None:
        raise RunError("gap_policy_unsupported",
                       f"gap_policy {gap_policy} needs {COSTS_FORMAT_V2} (the costs/1 path has no gap rule)")  # fmt: skip
    if v2 is None:
        costs, rule = load_costs(costs_raw)
    else:
        costs, rule = v2.engine_costs(), v2.timezone_rule
    return Costing(v2=v2, costs=costs, rule=rule)


def load_strategy_bytes(strategy_raw: bytes) -> StrategySpec:
    try:
        return load_strategy(json.loads(strategy_raw))
    except ValueError as error:
        raise RunError("invalid_strategy", str(error)[:200]) from error


def check_engine_support(strategy: StrategySpec) -> None:
    """A techi-strategy/2 element the engine lacks: refused before any read."""
    try:
        engine.check_supported(strategy)
    except engine.UnsupportedFeature as error:
        raise RunError("unsupported_strategy_feature", str(error)) from error


def check_header(dataset_raw: bytes, costing: Costing) -> tuple[bool, dict[str, Any]]:
    """Provenance before any row is parsed: (third party?, the dataset provenance)."""
    meta = header(dataset_raw)
    third_party = meta.get("format") == mt5_export.FORMAT_THIRD_PARTY
    if third_party:
        provenance = check_third_party_clock(meta)
        if costing.v2 is None:
            raise RunError("modeled_spread_required",
                           f"third-party bars need {COSTS_FORMAT_V2}: their spread column is never a cost")  # fmt: skip
    else:
        provenance = {"format": mt5_export.FORMAT, "time_basis": "broker_server_time", "timezone_rule": costing.rule,
                      "clock_verified": costing.rule in TIMEZONE_RULES}  # fmt: skip
    return third_party, provenance


def check_strategy_source(
    strategy: StrategySpec, third_party: bool, provenance: dict[str, Any]
) -> None:
    """The strategy against the dataset's capabilities (H9 bar spread rule) and its clock."""
    if strategy.instrument != instruments.GOLD:
        raise RunError("instrument_not_gold", f"the strategy trades {strategy.instrument}")
    # H9: the planner's rule
    if third_party and resolution.compatibility("third_party", strategy) is not None:
        raise RunError(
            "bar_spread_unsupported",
            "a third-party spread column is never read (filters included)",
        )
    if (
        getattr(strategy, "requires_session_clock", lambda: False)()
        and not provenance["clock_verified"]
    ):
        raise RunError(
            "clock_unverified",
            "the strategy reads the session clock; the dataset clock is unverified",
        )


@dataclass(frozen=True)
class Source:
    """A dataset parsed and checked once (hold-out, contract, whole-dataset span); strategy independent."""

    export: mt5_export.Export
    bars: list[engine.Bar]
    third_party: bool
    provenance: dict[str, Any]
    data_step: timedelta
    dataset_span: dict[str, Any]


def parse_source(dataset_raw: bytes, costing: Costing, third_party: bool, provenance: dict[str, Any],
                 purpose: str) -> Source:  # fmt: skip
    export = mt5_export.parse(
        dataset_raw, formats=(mt5_export.FORMAT, mt5_export.FORMAT_THIRD_PARTY)
    )
    # this path holds gold's periods, sessions and money rules: another market is a LAB run (``research_engine.market_run``)
    symbol = export.meta.get("symbol")
    if symbol != instruments.GOLD:
        raise RunError("instrument_not_gold", f"{symbol}: gold's periods and costs are never applied to another instrument")
    bars = third_party_bars(export) if third_party else backtest.load_bars(export, costing.rule)
    # 2. dataset selection: a research dataset ends before the protected boundary, or nothing runs
    if not bars:
        raise RunError("empty_dataset")
    if any(bar.time >= jobs.PROTECTED_FROM for bar in bars):
        raise RunError(
            "holdout_refused", f"the dataset holds bars at or after {_iso(jobs.PROTECTED_FROM)}"
        )
    data_step = timedelta(minutes=export.timeframe_minutes)
    v2 = costing.v2
    if v2 is not None:
        if abs(float(export.meta["point"]) - v2.point) > 1e-12:
            raise RunError("contract_mismatch", "the cost model's point differs from the dataset's")
        if not third_party:
            header_contract = backtest.contract_from(export)
            if header_contract != v2.contract():
                raise RunError(
                    "contract_mismatch", "the cost model's contract differs from the export header"
                )
    # OD-18 fail closed: the WHOLE dataset (any bar in U, H, or V for development refuses it as a whole) ...
    dataset_span = _span(bars[0].time, bars[-1].time + data_step, purpose, "dataset")
    return Source(export=export, bars=bars, third_party=third_party, provenance=provenance,
                  data_step=data_step, dataset_span=dataset_span)  # fmt: skip


@dataclass(frozen=True)
class Frame:
    """The source at one strategy timeframe (native, or derived into complete buckets)."""

    bars: list[engine.Bar]
    step: timedelta
    aggregation: dict[str, Any] | None
    source_minutes: int


def derive_frame(
    source: Source, costing: Costing, strategy: StrategySpec, gap_policy: str | None
) -> Frame:
    """Timeframe resolution: after the clock and span checks, before warm-up and window slicing. Depends only on
    the strategy's TIMEFRAME (and the gap policy): a batch derives each timeframe once."""
    export, bars = source.export, source.bars
    step = timedelta(minutes=engine.bar_step_minutes(strategy))
    aggregation: dict[str, Any] | None = None
    source_minutes = export.timeframe_minutes  # the source bar length (gap policy source_minutes/1)
    if costing.v2 is not None and source.data_step != step:
        try:
            found = resolution.resolve("third_party" if source.third_party else "mt5_export",
                                       export.meta.get("timeframe"), strategy.timeframe)  # fmt: skip
        except resolution.ResolutionError as error:
            raise RunError("timeframe_mismatch", str(error)) from error
        if found["method"] == backtest.M1_METHOD:
            bars, aggregation = backtest.aggregate_m1(
                bars, strategy.timeframe, partial=gap_policy is not None
            )
            source_minutes = 1
        else:
            bars, aggregation = aggregate_export(export, costing.rule, strategy.timeframe,
                                                 partial=gap_policy is not None)  # fmt: skip
            # the EFFECTIVE method (gap policy: techi-aggregate/2); the legacy record is unchanged without it
            aggregation["resolution"] = found if gap_policy is None else {
                **found, "method": aggregation["method"], "rule_method": found["method"]}  # fmt: skip
        if not bars:
            raise RunError(
                "empty_dataset", f"no complete bucket after the {found['method']} aggregation"
            )
    return Frame(bars=bars, step=step, aggregation=aggregation, source_minutes=source_minutes)


@dataclass(frozen=True)
class Prepared:
    """Everything one engine run reads: the bars up to the window end (warm-up first), the window start index, the
    contract, the server and its documented closures."""

    source: Source
    frame: Frame
    used: list[engine.Bar]
    start: int
    read_span: dict[str, Any]
    contract: engine.Contract
    server: str | None
    closures: list[tuple[datetime, datetime]]


def place(
    source: Source, frame: Frame, costing: Costing, window: jobs.Window, purpose: str
) -> Prepared:
    """Warm-up and window slicing on one frame, the read-range span check and the run context."""
    bars, step = frame.bars, frame.step
    start = next((i for i, bar in enumerate(bars) if bar.time >= window.start), None)
    end = next((i for i, bar in enumerate(bars) if bar.time + step > window.end), len(bars))
    if start is None or end <= start:
        raise RunError("empty_window", "the dataset has no complete bar inside the window")
    used = bars[
        :end
    ]  # 3. warm-up = bars[:start] (before the window); 4. nothing after the window end
    # ... and the range actually read: the first warm-up bar .. the window end
    read_span = _span(used[0].time, window.end, purpose, "read range")
    contract = (
        backtest.contract_from(source.export) if costing.v2 is None else costing.v2.contract()
    )
    server = None if source.third_party else source.export.meta.get("server")
    closures = holidays.closures(server) if costing.v2 is not None else []
    return Prepared(source=source, frame=frame, used=used, start=start, read_span=read_span,
                    contract=contract, server=server, closures=list(closures))  # fmt: skip


def prepare_run(strategy: StrategySpec, dataset_raw: bytes, costing: Costing, window: jobs.Window, *,
                purpose: str, gap_policy: str | None) -> Prepared:  # fmt: skip
    """The data preparation of one backtest, in the runner's order of checks."""
    third_party, provenance = check_header(dataset_raw, costing)
    check_strategy_source(strategy, third_party, provenance)
    source = parse_source(dataset_raw, costing, third_party, provenance, purpose)
    frame = derive_frame(source, costing, strategy, gap_policy)
    return place(source, frame, costing, window, purpose)


#: Market Intelligence: a secondary bar older than this many decision bars is stale at a decision (None, fail closed)
FEATURE_STALENESS_BARS: Final = 3


def load_features(job: Any, features_raw: bytes | None) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """The job's verified feature file (``techi-feature-file/1``) or None when the job names none. A job that names a
    file it was not given, a file given to a job that names none, a hash mismatch, tampered rows or a bar in a
    protected period refuse the run."""
    from maq_api.features import featurefile

    wanted = getattr(job, "features", None)
    if wanted is None:
        if features_raw is not None:
            raise RunError("unexpected_features", "a feature file was staged for a job that names none")
        return None
    if features_raw is None:
        raise RunError("features_missing", "the job names a feature file that was not staged")
    try:
        return featurefile.parse(features_raw, expected_sha256=wanted, protected_from=jobs.PROTECTED_FROM)
    except featurefile.FeatureFileError as error:
        raise RunError(error.code, str(error)[:200]) from error


def external_for(strategy: StrategySpec, p: Prepared, features: tuple[dict[str, Any], dict[str, Any]] | None,
                 cache: dict[Any, Any] | None = None) -> dict[str, list[float | None]] | None:  # fmt: skip
    """The aligned external columns a strategy reads (None when it reads none). Decisions are the closes of the
    prepared bars; a strategy that reads an external feature without a feature file is refused."""
    from maq_api.features import featurefile

    reads = any(i.kind == "external" for i in strategy.indicators.values())
    if not reads:
        return None
    if features is None:
        raise RunError("features_missing", "the strategy reads external features and the job names no feature file")
    key = (id(p), "external")
    if cache is not None and key in cache:
        return dict(cache[key])
    step = p.frame.step
    decisions = [b.time + step for b in p.used]
    cols = featurefile.external_columns(decisions, [b.close for b in p.used], features[1],
                                        max_staleness=step * FEATURE_STALENESS_BARS)  # fmt: skip
    if cache is not None:
        cache[key] = cols
    return cols


def features_provenance(features: tuple[dict[str, Any], dict[str, Any]] | None, sha: str | None) -> dict[str, Any]:
    header = features[0] if features else {}
    return {"sha256": sha, "format": header.get("format"), "feature_set": header.get("feature_set"),
            "params_sha256": header.get("params_sha256"), "proxy_format": header.get("proxy_format"),
            "instruments": {k: v.get("rows_sha256") for k, v in (header.get("instruments") or {}).items()},
            "staleness_bars": FEATURE_STALENESS_BARS}  # fmt: skip


def execute_run(strategy: StrategySpec, p: Prepared, costing: Costing, gap_policy: str | None, *,
                benchmark_context: bool | None = None,
                external: Mapping[str, Sequence[float | None]] | None = None) -> engine.Result:  # fmt: skip
    """``engine.run`` on prepared bars; the engine's refusals as run errors. ``benchmark_context`` defaults to the
    backtest rule (costs/2)."""
    v2 = costing.v2 is not None
    try:
        return engine.run(strategy, p.used, p.contract, costing.costs, start=p.start,
                          reject_unsupported_gaps=v2, clock_rule=costing.rule,
                          holiday_closures=p.closures, benchmark_context=v2 if benchmark_context is None
                          else benchmark_context, gap_policy=gap_policy,
                          source_minutes=p.frame.source_minutes if gap_policy else None,
                          external=external)  # fmt: skip
    except engine.GapRejected as error:
        raise RunError("gap_open_position", str(error)) from error
    except engine.UnsupportedFeature as error:
        raise RunError("unsupported_strategy_feature", str(error)) from error


def check_inside_window(result: engine.Result, window: jobs.Window) -> None:
    """5. result generation: every recorded time lies inside the window."""
    stamps = [t.entry_time for t in result.trades] + [
        t.exit_time for t in result.trades if t.exit_time
    ]
    stamps += [when for when, _ in result.equity]
    if any(_when(s) >= window.end for s in stamps if s):
        raise RunError("result_outside_window")


def run_backtest(job_raw: Any, strategy_raw: bytes, dataset_raw: bytes, costs_raw: bytes, *,
                 purpose: str = "development", features_raw: bytes | None = None) -> dict[str, Any]:  # fmt: skip
    if purpose not in PURPOSES:
        raise RunError("invalid_purpose", purpose)
    job = jobs.parse_spec(job_raw)  # 1. the window ends at or before the boundary
    if not isinstance(job, jobs.BacktestJob):
        raise RunError("wrong_kind", job.kind)
    if sha256(dataset_raw) != job.dataset:
        raise RunError("dataset_mismatch", "the dataset file does not hash to the job's dataset")
    if sha256(costs_raw) != job.cost_model:
        raise RunError("cost_model_mismatch", "the cost file does not hash to the job's cost_model")
    from research_engine import scalp_replay

    if scalp_replay.is_scalp_strategy(strategy_raw):  # R1 (D3 2026-12-21): a preregistered scalping study variant
        return scalp_replay.run_job(job, strategy_raw, dataset_raw, costs_raw, purpose=purpose)
    strategy = load_strategy_bytes(strategy_raw)
    if strategy.version_id() != job.strategy_version:
        raise RunError("strategy_mismatch", "the strategy is not the job's strategy version")
    check_engine_support(strategy)
    gap_policy = job.gap_policy  # WA-1 design R; None = the legacy techi-aggregate/1 semantics
    costing = load_costing(costs_raw, gap_policy)
    v2, costs = costing.v2, costing.costs
    p = prepare_run(
        strategy, dataset_raw, costing, job.window, purpose=purpose, gap_policy=gap_policy
    )
    used, start, contract, closures = p.used, p.start, p.contract, p.closures
    features = load_features(job, features_raw)
    result = execute_run(strategy, p, costing, gap_policy, external=external_for(strategy, p, features))
    check_inside_window(result, job.window)
    window_end = _iso(job.window.end)
    trades = [_trade_row(i, t) for i, t in enumerate(result.trades)]
    out: dict[str, Any] = {
        "format": RESULT_FORMAT if v2 is None else RESULT_FORMAT_V2,
        "job_sha256": jobs.spec_sha256(job),
        "kind": job.kind,
        "strategy_version": job.strategy_version,
        "dataset": job.dataset,
        "cost_model": job.cost_model,
        "window": {"start": _iso(job.window.start), "end": window_end},
        "holdout_boundary": _iso(jobs.PROTECTED_FROM),
        "bars": {
            "first": _iso(used[0].time),
            "last": _iso(used[-1].time),
            "count": len(used),
            "warmup": start,
        },
        "trades": len(result.trades),
        "net": round(sum(t.net for t in result.trades), 2),
        "skipped": dict(sorted(result.skipped.items())),
        "result_digest": result.digest(),
        "engine_sha256": engine_source_sha256(),
        "trades_sha256": sha256(canonical(trades)),
        "trade_list": trades,
    }
    if job.features is not None:  # Market Intelligence: the feature file's identity (absent = the earlier document)
        out["features"] = features_provenance(features, job.features)
    if v2 is None:
        return out  # techi-research-result/1: the costs/1 document, byte for byte as before
    server, aggregation, source_minutes = p.server, p.frame.aggregation, p.frame.source_minutes
    step = p.frame.step
    if gap_policy is None:
        gaps = engine.unsupported_gaps(used, step, closures)
    else:
        gaps = engine.source_gaps(used, engine.bar_step_minutes(strategy), source_minutes, closures)
    in_window = sorted(i for i in gaps if i >= start)
    calendar = holidays.summary(
        server, [c for c in closures if used[0].time <= c[0] <= used[-1].time]
    )
    g2_nets: list[float] = []
    out["benchmark"] = g2_benchmark(used, result, contract, costs, start=start, net=out["net"], nets_out=g2_nets)
    # v03.9.7: techi-random-benchmark/2, a separately identified NON-GATING diagnostic (G2 stays the v1 above)
    out["benchmark_v2"] = benchmark_v2_diagnostic(used, result, contract, costs, start=start, net=out["net"],
                                                  risk_per_trade=float(strategy.risk.risk_per_trade))  # fmt: skip
    # Market Intelligence P0: development folds and diagnostics (NON-GATING, never generator-facing)
    out["development_diagnostics"] = development_diagnostics(used, result, contract, strategy, start=start,
                                                             window=job.window, benchmark_nets=g2_nets)  # fmt: skip
    # techi-dev-excursions/1 (NON-GATING): how far each trade went before it ended; read from the finished result only
    moved = excursions.rows(result.trades, used, costs, contract, step, timedelta(minutes=source_minutes), closures)
    out["excursion_list"], out["development_diagnostics"]["excursions"] = moved, excursions.summary(moved)
    out.update({
        "costs": v2.summary(),
        "dataset_provenance": {**p.source.provenance, "aggregation": aggregation},
        "span": {"purpose": purpose, "dataset": _span_view(p.source.dataset_span),
                 "read": _span_view(p.read_span)},
        "data_gaps": {"policy": "no_entry_across_gap; open_position_across_gap_rejects_simulation",
                      "unsupported_gap_minutes": engine.UNSUPPORTED_GAP_MINUTES,
                      "closed_market": "CME daily break 17:00-18:00 and Fri 17:00 -> Sun 18:00 America/New_York",
                      "unsupported_gaps_read": len(gaps), "unsupported_gaps_in_window": len(in_window),
                      "entries_blocked": int(result.skipped.get("gap_blocked_entries", 0)),
                      "first_in_window": [_iso(used[i].time) for i in in_window[:10]]},
    })  # fmt: skip
    if gap_policy is not None:  # WA-1 design R (absent: the earlier keys, byte for byte)
        out["gap_policy"] = gap_policy
        holes = engine.source_holes(
            used, engine.bar_step_minutes(strategy), source_minutes, closures
        )
        out["data_gaps"].update({
            "policy": "no_entry_across_gap; open_position_across_gap_rejects_simulation; gaps measured on the source "
                      "timeline; partial buckets never signal (exits on their source bars); missing source minutes "
                      "below the threshold: stop at worse(stop, next open), target only when observed",
            "gap_policy": gap_policy, "measured_on": "source_timeline", "source_minutes": source_minutes,
            "partial_bars_read": sum(1 for b in used if b.partial),
            "partial_bars_in_window": sum(1 for b in used[start:] if b.partial),
            "missing_source_stretches_in_window": sum(1 for (i, _p) in holes if i >= start),
            "missing_data_exits": sum(1 for t in result.trades if t.reason == engine.MISSING_DATA_STOP),
            "aggregation_dropped_minutes": None if aggregation is None else aggregation.get("aggregation_dropped_minutes"),
        })  # fmt: skip
    if (
        calendar is not None
    ):  # only for the documented broker (other v2 results keep their keys byte for byte)
        out["data_gaps"]["holiday_calendar"] = calendar
        out["data_gaps"]["closed_market"] += (
            f"; documented holiday closures {holidays.FORMAT} ({holidays.VENUE})"
        )
    return out


def aggregate_export(
    export: mt5_export.Export, rule: str, target: str, *, partial: bool = False
) -> tuple[list[engine.Bar], dict[str, Any]]:
    """An MT5 M5 export -> ``target`` (M15 / H1) by ``techi-aggregate/1`` (complete buckets only), as engine bars;
    ``partial`` (gap policy source_minutes/1): ``techi-aggregate/2``, a partial bucket becomes a ``partial`` engine bar
    carrying its M5 source bars (the same price and spread conversion).

    The spread column stays the bucket's MINIMUM spread (a filter input; costs/2 always pays the modeled spread).
    Tick volume is the sum of the constituent M5 tick volumes, recorded for provenance only (the engine reads no
    volume); a bucket with an unreported volume makes the sum unavailable, never estimated."""
    from maq_api.factory import timeframes

    method = timeframes.METHOD_V2 if partial else timeframes.METHOD
    try:
        source = timeframes.source_bars(export, rule)
        agg = timeframes.aggregate(
            source, target, dataset_sha256=export.sha256, rule=rule, method=method
        )
    except timeframes.AggregationError as error:
        raise RunError("timeframe_mismatch", f"aggregation refused: {error}") from error
    point = float(export.meta["point"])

    def m5(s: timeframes.SourceBar) -> engine.Bar:
        return engine.Bar(s.time, s.open, s.high, s.low, s.close, s.spread_points * point)

    bars: list[engine.Bar] = []
    for b in agg.bars:
        present = source[b.source_first : b.source_first + b.source_bars]
        m5_bars = tuple(m5(s) for s in present) if b.partial else None
        spread = b.spread_points * point
        bars.append(engine.Bar(b.time, b.open, b.high, b.low, b.close, spread, b.partial, m5_bars))
    volumes: list[int | None] = []
    for b in agg.bars:
        part = (
            export.tick_volume[b.source_first : b.source_first + b.source_bars]
            if export.tick_volume
            else []
        )
        known = [v for v in part if v is not None]
        volumes.append(sum(known) if part and len(known) == len(part) else None)
    provenance = dict(agg.provenance)
    provenance["tick_volume_sum"] = {
        "rule": "sum of the constituent M5 tick volumes (provenance only: the engine reads no volume)",
        "buckets_unavailable": sum(1 for v in volumes if v is None),
        "sha256": sha256(
            canonical([[b.time.isoformat(), v] for b, v in zip(agg.bars, volumes, strict=True)])
        ),
    }
    return bars, provenance


G2_METHOD: Final = (
    "techi-random-benchmark/1: research_engine.protocol.benchmark (the factory G2), 200 random strategies with "
    "seeds 0..199, the strategy's trade count, side mix, holding times and volumes, the same costs (modeled spread, "
    "slippage, commission), entries at bar opens and exits at later opens strictly inside the job window; "
    "techi-benchmark-financing/1: every random trade pays the strategy's swap model for the time it holds"
)


def g2_benchmark(bars: Sequence[engine.Bar], result: engine.Result, contract: engine.Contract,
                 costs: engine.Costs, *, start: int, net: float,
                 nets_out: list[float] | None = None) -> dict[str, Any]:  # fmt: skip
    """G2 (net above the p95 of 200 seeded random strategies) on the window bars only (no warm-up bar, nothing
    after the window): deterministic and reproducible from the recorded seeds. No trade = no edge (fail closed)."""
    from research_engine import protocol

    nets = [
        round(x, 6)
        for x in protocol.benchmark(bars, result, contract, costs, start=start, end=len(bars))
    ]
    if nets_out is not None:
        nets_out.extend(nets)  # the same nets (Market Intelligence P0 diagnostics read them; G2 is unchanged)
    p95 = protocol.percentile(nets, 0.95) if nets else 0.0
    trades = sum(1 for t in result.trades if t.exit_index is not None)
    return {"method": G2_METHOD, "financing": protocol.FINANCING, "seeds": protocol.BENCHMARK_SEEDS, "seed_first": 0,
            "seed_last": protocol.BENCHMARK_SEEDS - 1, "window_bars": len(bars) - start, "trades": trades,
            "p95": round(p95, 6), "median": round(statistics.median(nets), 6) if nets else 0.0,
            "strategy_net": round(net, 6), "g2_pass": bool(trades > 0 and net > p95),
            "nets_sha256": sha256(canonical(nets))}  # fmt: skip


G2_V2_METHOD: Final = (
    "techi-random-benchmark/2 (diagnostic, non-gating): research_engine.protocol.benchmark_v2, 200 random strategies "
    "with seeds 0..199, the strategy's trade count and (side, holding time) pairs, entries only where the strategy's "
    "exogenous rules permit one (time window, session / rollover, weekend buffer, spread gate, gap rules), risk-sized "
    "from the decision bar's ATR stop, the same costs; variants: side and holding time drawn independently, and the "
    "strategy's stop / target bracket"
)


def benchmark_v2_diagnostic(bars: Sequence[engine.Bar], result: engine.Result, contract: engine.Contract,
                            costs: engine.Costs, *, start: int, net: float, risk_per_trade: float) -> dict[str, Any]:  # fmt: skip
    """The v03.9.7 benchmark v2 diagnostic of one run (``protocol.benchmark_v2``): the risk- and session-matched null
    (joint side / holding time, exit at a later open), the same with side and holding time drawn independently, and
    with the strategy's bracket. The percentile is G2's (p95, unchanged); never a gate (``gating: false``)."""
    from research_engine import protocol

    trades = sum(1 for t in result.trades if t.exit_index is not None)
    window = [k for k in ((result.context or {}).get("entries") or {}) if k >= start]
    out: dict[str, Any] = {"method": G2_V2_METHOD, "format": protocol.BENCHMARK_V2, "financing": protocol.FINANCING,
                           "gating": False,
                           "seeds": protocol.BENCHMARK_SEEDS, "seed_first": 0, "seed_last": protocol.BENCHMARK_SEEDS - 1,
                           "trades": trades, "window_bars": len(bars) - start, "eligible_entry_bars": len(window),
                           "strategy_net": round(net, 6), "percentile": protocol.GATES["benchmark_percentile"]}  # fmt: skip
    for name, joint, bracket in (("risk_matched", True, False), ("independent_side_hold", False, False),
                                 ("bracketed", True, True)):  # fmt: skip
        nets, skipped = protocol.benchmark_v2(bars, result, contract, costs, start=start, end=len(bars),
                                              risk_per_trade=risk_per_trade, joint=joint, bracket=bracket)  # fmt: skip
        nets = [round(x, 6) for x in nets]
        p95 = protocol.percentile(nets, protocol.GATES["benchmark_percentile"]) if nets else 0.0
        out[name] = {"median": round(statistics.median(nets), 6) if nets else 0.0, "p95": round(p95, 6),
                     "strategy_above_p95": bool(trades > 0 and net > p95), "skipped_trades": skipped,
                     "nets_sha256": sha256(canonical(nets))}  # fmt: skip
    out["skipped_trades"] = out["risk_matched"]["skipped_trades"]
    out["limitations"] = list(protocol.V2_LIMITATIONS)
    return out


def _span_view(found: dict[str, Any]) -> dict[str, Any]:
    return {k: found[k] for k in ("span_class", "spans", "register_sha256")}


DEV_DIAGNOSTICS_FORMAT: Final = "techi-dev-run-diagnostics/1"
#: a fold block needs this many window bars to be read as sufficient (H1: about 4 weeks of open market)
FOLD_MIN_BARS: Final = 400


def development_diagnostics(bars: Sequence[engine.Bar], result: engine.Result, contract: engine.Contract,
                            strategy: StrategySpec, *, start: int, window: Any,
                            benchmark_nets: Sequence[float]) -> dict[str, Any]:  # fmt: skip
    """Market Intelligence P0 (``techi-dev-folds/1`` + ``techi-dev-diagnostics/1``): four chronological blocks of the
    job window with purge / embargo, per-block statistics, exposure, causal regime attribution at the DECISION bar
    (the signal bar's close; ``techi-regime/1`` causal features), concentration, sensitivity, the empirical rank among
    the G2 random nets and the power / effective sample size in R. Descriptive and non-gating: no official gate reads
    it; it is never evidence about unseen data (the development window is reused research data)."""
    from maq_api.research import regimes as rg
    from research_engine import diagnostics as dg
    from research_engine import folds

    closed = [t for t in result.trades if t.exit_index is not None]
    out: dict[str, Any] = {"format": DEV_DIAGNOSTICS_FORMAT, "gating": False,
                           "scope": "reused development data: descriptive only, never independent evidence"}  # fmt: skip
    try:
        blocks = folds.boundaries(window.start, window.end)
        step = timedelta(minutes=engine.bar_step_minutes(strategy))
        max_bars = strategy.exits.max_bars
        assigned = folds.assign(closed, blocks, max_hold=step * max_bars if max_bars else None,
                                value_per_price=contract.value_per_price)  # fmt: skip
        out["folds"] = {"format": folds.FORMAT, "blocks": folds.block_stats(assigned),
                        "sufficiency": folds.sufficiency([b.time for b in bars[start:]], blocks, min_bars=FOLD_MIN_BARS),
                        "boundaries": assigned.get("boundaries"), "counts": assigned.get("counts")}  # fmt: skip
    except ValueError as error:
        out["folds"] = {"format": folds.FORMAT, "unavailable": str(error)[:200]}
    labels: list[dict[str, str]] | None
    try:
        feats = rg.causal_features(rg.Bars(time=[b.time for b in bars], open=[b.open for b in bars],
                                           high=[b.high for b in bars], low=[b.low for b in bars],
                                           close=[b.close for b in bars], clock="utc"))  # fmt: skip
        labels = [{"trend_state": feats.trend_state[t.signal_index], "volatility_state":
                   feats.volatility_state[t.signal_index]} for t in closed]  # fmt: skip
    except (rg.RegimeError, IndexError):
        labels = None
    out["trades"] = dg.diagnostics(closed, regimes_at_entry=labels, benchmark_nets=list(benchmark_nets) or None,
                                   value_per_price=contract.value_per_price)  # fmt: skip
    out["regime_definition"] = {"format": rg.FORMAT, "at": "signal bar close (decision time)", "causal": True}
    return out


def _trade_row(index: int, trade: engine.Trade) -> dict[str, Any]:
    """One trade in the evidence trade schema (techi-research-evidence/1 trades.csv columns)."""
    return {
        "trade_id": index + 1, "side": trade.side, "entry_time": trade.entry_time,
        "entry_price": trade.entry_price, "exit_time": trade.exit_time, "exit_price": trade.exit_price,
        "volume": trade.volume, "stop": trade.stop, "target": trade.target, "entry_reason": f"entry_{trade.side}",
        "exit_reason": trade.reason, "gross": round(trade.gross, 6), "commission": round(trade.commission, 6),
        "swap": round(trade.swap, 6), "net": round(trade.net, 6),
    }  # fmt: skip


def result_sha256(result: dict[str, Any]) -> str:
    return sha256(canonical(result))


#: the inputs of each job kind (``--kind``, default ``backtest``: the earlier command line, unchanged)
KIND_INPUTS: Final = {"backtest": ("strategy", "costs"),
                      "screen": ("batch", "costs_base", "costs_stress")}  # fmt: skip


def _features_beside(dataset: Path) -> bytes | None:
    """The optional ``features.json`` staged in the same read-only input folder as the dataset (fixed name: the
    launcher's argument set is unchanged)."""
    path = dataset.parent / "features.json"
    return path.read_bytes() if path.is_file() and not path.is_symlink() else None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="research-engine")
    parser.add_argument("--kind", choices=tuple(KIND_INPUTS), default="backtest")
    for name in ("job", "dataset", "out"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    for name in ("strategy", "costs", "batch", "costs-base", "costs-stress"):
        parser.add_argument(f"--{name}", type=Path)
    args = parser.parse_args(argv)
    for kind, names in KIND_INPUTS.items():
        for name in names:
            given = getattr(args, name) is not None
            if given != (kind == args.kind):
                flag = "--" + name.replace("_", "-")
                need = "required" if not given else "not accepted"
                parser.error(f"{flag} is {need} for --kind {args.kind}")
    try:
        if args.kind == "screen":  # SF2-04: one batch, one result (never evidence)
            from research_engine import screening

            result = screening.run_screen(json.loads(args.job.read_bytes()), args.batch.read_bytes(),
                                          args.dataset.read_bytes(),
                                          {"base": args.costs_base.read_bytes(),
                                           "combined_stress": args.costs_stress.read_bytes()},
                                          features_raw=_features_beside(args.dataset))  # fmt: skip
        else:
            result = run_backtest(json.loads(args.job.read_bytes()), args.strategy.read_bytes(),
                                  args.dataset.read_bytes(), args.costs.read_bytes(),
                                  features_raw=_features_beside(args.dataset))  # fmt: skip
    except (RunError, jobs.JobError, mt5_export.ExportError, backtest.BacktestError) as error:
        code = getattr(error, "code", "invalid_dataset")
        args.out.write_bytes(canonical({"error": code, "detail": str(error)[:300]}))
        print(f"research-engine: refused: {code}", file=sys.stderr)
        return EXIT_REFUSED
    args.out.write_bytes(canonical({"result": result, "result_sha256": result_sha256(result)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
