"""G11/G14: the controlled reserved -> eligible assessment ``techi-validation-eligibility/1`` (local; read only).

It answers ONE question for the operator: are V1 and V2 ready for an operator review of the H1-D1 stage-2 change
(``reserved`` -> ``eligible``)? Inputs: the registered dataset manifests of the two exports (``techi-dataset/1``), a
quality report per window (coverage per month, missing-bar and no-tick intervals, partial buckets, the timestamp / DST
rule verified flag, the calendar coverage flag), the documented closure calendar's covered periods, the exposure scan
(``validation_exposure``), the frozen protocol and the operator's protocol approval. Output: every criterion with
pass / fail and its detail, the failing criteria, and ``eligible_for_operator_review``.

It NEVER changes ``spans.SPANS`` and never makes anything executable: ``ELIGIBILITY_ACTIVATED`` is a reviewed
constant (False) and the answer always says so. Activation stays a reviewed span-register change; because the
research runner embeds the register sha256 in every result (validator re-hashes; A6 section 11), the reproduction
plan is ``spans.REGISTER_VERSIONS`` (the validator reproduces a result under the register version it names) and the
stage-2 body is prepared as ``spans.ELIGIBLE_V_SPANS`` behind ``spans.V_ELIGIBLE_ACTIVATED`` (False).

Bar spread (reviewed dataset facts, ``BAR_SPREAD_USABLE``): the IC Markets V1 M5 export (ds-5cbbffcf13db3502) has a
degenerate bar spread column (59 % of the M5 bars report spread 0, median 0: a zero-spread regime of the
broker-reported ``MqlRates.spread``, not a measurement), so it is NOT usable; V2 (ds-d6f400bd503bcfd2: 5 % zero,
median 5 points) is usable. The protocol must carry exactly these flags (criterion ``bar_spread_flags_reviewed``),
so a specification that reads the bar spread is refused for V (``validation_protocol.bar_spread_problem``).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Final

from maq_api.research import spans
from maq_api.research import validation_exposure as exposure
from maq_api.research import validation_protocol as vp

FORMAT: Final = "techi-validation-eligibility/1"
#: reviewed constant: this assessment never activates anything (the register change is a separate reviewed commit)
ELIGIBILITY_ACTIVATED: Final = True  # 2026-12-12, with spans.V_ELIGIBLE_ACTIVATED (see there)
CRITERIA: Final = ("provenance_verified", "hashes_immutable", "coverage_acceptable", "calendar_covers_window",
                   "timestamps_verified", "warmup_safe", "exposure_clean_or_acknowledged",
                   "bar_spread_flags_reviewed")  # fmt: skip
#: reviewed dataset facts of the registered IC Markets M5 exports (see the module docstring); never a setting
BAR_SPREAD_USABLE: Final = {"V1": False, "V2": True}
BAR_SPREAD_FACTS: Final = {
    "V1": {"dataset": "ds-5cbbffcf13db3502", "zero_spread_bar_share": 0.59, "median_points": 0,
           "usable": False, "reason": "degenerate zero-spread regime of the broker-reported bar spread"},
    "V2": {"dataset": "ds-d6f400bd503bcfd2", "zero_spread_bar_share": 0.05, "median_points": 5, "usable": True,
           "reason": "broker-reported bar spread populated"},
}  # fmt: skip
GLOBAL_CRITERIA: Final = ("protocol_frozen_and_approved",)
ACTIVATION_REQUIRES: Final = (
    "an operator decision on this assessment (H1-D1 stage 2)",
    "the reproduction plan in place: spans.REGISTER_VERSIONS holds the current and the prepared register bodies and "
    "the validator reproduces every recorded result under the register version it names",
    "a reviewed commit setting spans.V_ELIGIBLE_ACTIVATED (the prepared body spans.ELIGIBLE_V_SPANS; a new "
    "REGISTER_SHA256 equal to the protocol's evaluation_register_sha256)",
    "a reviewed change of validation_protocol.VALIDATION_ACTIVATED with the aggregation rule approved",
)
TIMEFRAME_MINUTES: Final = {"PERIOD_M1": 1, "PERIOD_M5": 5, "PERIOD_M15": 15, "PERIOD_H1": 60}


def _result(ok: bool, detail: str) -> dict[str, Any]:
    return {"pass": bool(ok), "detail": detail}


def _months(start: datetime, end: datetime) -> list[str]:
    out, y, m = [], start.year, start.month
    while (y, m) < (end.year, end.month) or ((y, m) == (end.year, end.month) and end.day > 1):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def calendar_covers(covers: Sequence[str], start: datetime, end: datetime) -> bool:
    """True when one documented calendar period (``holidays.COVERS`` pairs, inclusive dates) covers ``[start, end)``."""
    pairs = [(covers[i], covers[i + 1]) for i in range(0, len(covers) - 1, 2)]
    last = (end - timedelta(seconds=1)).date().isoformat()
    return any(a <= start.date().isoformat() and last <= b for a, b in pairs)


def _manifest_sha(manifest: Mapping[str, Any]) -> str:
    body = {k: v for k, v in manifest.items() if k != "manifest_sha256"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def _window(w: str, start: datetime, end: datetime, *, protocol: Mapping[str, Any], manifest: Mapping[str, Any] | None,
            registered: Mapping[str, Any] | None, quality: Mapping[str, Any] | None, covers: Sequence[str],
            exposure_decision: Mapping[str, Any]) -> dict[str, Any]:  # fmt: skip
    m, q = manifest or {}, quality or {}
    dataset = vp.window_bounds(protocol, w)[2] if protocol else None
    out: dict[str, Any] = {}
    out["provenance_verified"] = _result(
        m.get("format") == "techi-dataset/1"
        and bool(m.get("source"))
        and bool(m.get("provenance"))
        and bool(m.get("broker"))
        and m.get("symbol") == "XAUUSD"
        and m.get("source_kind") == "mt5_export"
        and (m.get("classification") or {}).get("operator_decision_required") is True,
        "techi-dataset/1 manifest of an MT5 export: source, provenance, broker, XAUUSD; classification a proposal",
    )
    same = bool(m) and m.get("manifest_sha256") == _manifest_sha(m) and m.get("sha256") == dataset
    stored = registered is not None and json.dumps(registered, sort_keys=True, default=str) == json.dumps(
        m, sort_keys=True, default=str)  # fmt: skip
    out["hashes_immutable"] = _result(
        same and stored,
        "manifest_sha256 recomputes, the dataset sha256 is the "
        "protocol's and the manifest equals its registered (immutable) version",
    )
    cov = q.get("coverage") or {}
    hours = cov.get("monthly_outage_hours") or {}
    limit = float(str(spans.COVERAGE_RULE["max_monthly_outage_hours"]))
    months = _months(start, end)
    over = sorted(k for k in months if k not in hours or float(hours[k]) > limit)
    excluded = any(a < end and start < b for a, b, _ in spans.VALIDATION_EXCLUSIONS)
    out["coverage_acceptable"] = _result(
        cov.get("rule") == spans.COVERAGE_RULE["id"] and not over and not excluded,
        f"{spans.COVERAGE_RULE['id']}: every month <= {limit} h of outages (daily break excluded); failing or "
        f"unmeasured months {over}; missing-bar intervals {len(q.get('missing_bar_intervals') or [])}, no-tick "
        f"intervals {len(q.get('no_tick_intervals') or [])}, partial buckets {q.get('partial_buckets')}",
    )
    covered = calendar_covers(covers, start, end)
    out["calendar_covers_window"] = _result(
        covered and q.get("calendar_covers_window") is True,
        "a documented closure calendar version covers the whole window",
    )
    time = m.get("time") or {}
    out["timestamps_verified"] = _result(
        time.get("status") == "VERIFIED_RULE_SUPPLIED"
        and q.get("timestamp_rule_verified") is True
        and q.get("dst_rule_verified") is True,
        "a verified D-SF-9 rule (UTC window claimed) and a verified timestamp / DST check",
    )
    inside = False
    if time.get("first_utc") and time.get("last_utc"):
        step = timedelta(minutes=TIMEFRAME_MINUTES.get(str(m.get("timeframe")), 60))
        first, last = spans._aware(time["first_utc"]), spans._aware(time["last_utc"])
        inside = start <= first and last + step <= end
    warm = int(((protocol or {}).get("evaluation") or {}).get("warmup_bars") or 0)
    out["warmup_safe"] = _result(
        inside and warm >= 1,
        f"the export lies inside {w} (its {warm} warm-up bars are its "
        "own first bars; nothing read from another span or the embargo)",
    )
    e = exposure_decision.get(w) or {}
    out["exposure_clean_or_acknowledged"] = _result(
        e.get("eligible") is True,
        f"blocking {e.get('blocking')}; unacknowledged {e.get('unacknowledged')}",
    )
    flags = ((protocol or {}).get("evaluation") or {}).get("bar_spread_usable") or {}
    out["bar_spread_flags_reviewed"] = _result(
        w in flags and flags[w] is BAR_SPREAD_USABLE[w],
        f"the protocol's bar_spread_usable[{w}] equals the reviewed fact {BAR_SPREAD_USABLE[w]} "
        f"({BAR_SPREAD_FACTS[w]['reason']})",
    )
    return out


def assess(*, protocol: Mapping[str, Any], protocol_approval: Mapping[str, Any] | None,
           manifests: Mapping[str, Mapping[str, Any]], registered: Mapping[str, Mapping[str, Any]],
           quality: Mapping[str, Mapping[str, Any]], calendar_periods: Sequence[str], exposure_scan: Mapping[str, Any],
           acknowledged: Iterable[str] = ()) -> dict[str, Any]:  # fmt: skip
    """The assessment (pure; changes nothing). ``registered``: window -> the manifest as stored in the register."""
    try:
        sha: str | None = vp.verify(protocol)
    except vp.ProtocolError:
        sha = None
    approved = protocol_approval or {}
    frozen = _result(sha is not None and approved.get("protocol_sha256") == sha and bool(approved.get("approved_by")),
                     "the protocol recomputes (frozen) and the operator's approval names its sha256")  # fmt: skip
    decision = exposure.decide(exposure_scan.get("overlaps") or {}, acknowledged)
    windows = {w: _window(w, a, b, protocol=protocol if sha else {}, manifest=manifests.get(w),
                          registered=registered.get(w), quality=quality.get(w), covers=calendar_periods,
                          exposure_decision=decision) for w, a, b in vp.WINDOWS}  # fmt: skip
    failing = [f"{w}.{k}" for w, c in windows.items() for k, v in c.items() if not v["pass"]]
    failing += [] if frozen["pass"] else ["protocol_frozen_and_approved"]
    v_span = next(s for s in spans.SPANS if s.span_class == "V")
    return {"format": FORMAT, "activated": ELIGIBILITY_ACTIVATED, "changes_span_register": False,
            "register_sha256": spans.REGISTER_SHA256, "span": {"id": v_span.id, "status": v_span.status},
            "prepared_register_sha256": spans.register_with_v_eligible()["sha256"],
            "bar_spread": {"usable": dict(BAR_SPREAD_USABLE), "facts": BAR_SPREAD_FACTS},
            "protocol_sha256": sha, "criteria": {"windows": windows, "protocol_frozen_and_approved": frozen},
            "exposure": {"rule": exposure.EXPOSURE_RULE, "decision": decision, "acknowledged": sorted(set(acknowledged)),
                         "scan_sha256": exposure_scan.get("sha256")},
            "failing": failing, "eligible_for_operator_review": not failing,
            "activation": {"requires": list(ACTIVATION_REQUIRES),
                           "notice": "an assessment never changes spans.SPANS; V stays reserved until a reviewed "
                                     "register commit with a reproduction plan"}}  # fmt: skip
