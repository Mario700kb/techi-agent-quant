"""R013 final readiness: build the FROZEN R013-EV confirmatory protocol (``techi-r013ev-protocol/1``) and the G4-C claim
body, deterministically, from reviewed inputs only (the event registry, the E partition manifests, the engine identity
and the calibrated cost scenarios). Reads NO market observation (manifests are sha256 / row counts only).

    uv run python tools/research/r013ev_protocol.py --store <acquisition store> --out-dir docs/evidence/r013ev
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from maq_api.research import confirmatory as g4c
from maq_api.research import confirmatory_spans as cs
from maq_api.research import econ_calendar as ec
from research_engine import r013ev_look as look

CLAIM = "g4c-0001"
FAMILY = "r013-ev"
#: frozen before any E read (R013_EV_READINESS.md, 2026-12-14); never optimized
PARAMETERS = {"lead_s": 120, "atr_bars": 14, "bar_minutes": 5, "entry_k": 0.5, "sl_atr": 1.0, "tp_atr": 2.0,
              "expiry_s": 300, "hold_s": 1800, "max_gap_s": 180}  # fmt: skip
READ_WINDOW = {"pre_s": 7200, "post_s": 2400}
_COMMON = {"point": 0.01, "gap_threshold_s": 300, "event_spread_window": {"start_s": -60, "end_s": 120}}
#: EXECUTION_COST_CALIBRATION.md (2026-12-14): measured IC Markets bar-minimum spreads (lower bound) x the HistData
#: event inflation ratios (2019-2021 D); everything else modeled and labelled so
COST_SCENARIOS = {
    "base": {**_COMMON, "rebuild_ask_spread_points": 25, "event_spread_add_points": 25, "slippage_points": 5,
             "latency_ms": 250, "cancel_latency_ms": 500, "commission_per_side_price": 0.035},
    "stress": {**_COMMON, "rebuild_ask_spread_points": 50, "event_spread_add_points": 100, "slippage_points": 30,
               "latency_ms": 500, "cancel_latency_ms": 1000, "commission_per_side_price": 0.042},
    "double_stress": {**_COMMON, "rebuild_ask_spread_points": 50, "event_spread_add_points": 200,
                      "slippage_points": 60, "latency_ms": 1000, "cancel_latency_ms": 2000,
                      "commission_per_side_price": 0.042},
}  # fmt: skip
ENDPOINT_SCENARIO = "stress"


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def control_time(when: datetime) -> datetime:
    """The fixed null control: the same UTC clock time on the previous business day (Monday -> Friday)."""
    back = 3 if when.weekday() == 0 else 1
    return when - timedelta(days=back)


def events() -> list[dict[str, Any]]:
    out = []
    for e in ec.between(cs.E_SPAN.start, cs.E_SPAN.end):
        if e["unscheduled"]:  # the mechanism needs a pre-announced release time (rule fixed before any read)
            continue
        when = datetime.fromisoformat(e["utc"])
        if not (cs.E_SPAN.start <= when - timedelta(seconds=READ_WINDOW["pre_s"] + 4 * 86400)
                and when + timedelta(seconds=READ_WINDOW["post_s"]) < cs.E_SPAN.end):  # fmt: skip
            continue
        out.append({"id": e["id"], "kind": e["kind"], "utc": e["utc"], "role": "primary",
                    "time_basis": e["time_basis"]})  # fmt: skip
        out.append({"id": f"ctl-{e['id']}", "kind": e["kind"], "utc": control_time(when).isoformat(),
                    "role": "control", "of": e["id"]})  # fmt: skip
    return out


def dataset(store: Path) -> dict[str, Any]:
    parts = []
    for p in sorted((store / "histdata" / "XAUUSD").glob("*/partition.json")):
        st = json.loads(p.read_text())
        if not ("2010-01" <= st["partition"] <= "2017-11"):
            continue
        if st["state"] != "verified" or not st.get("parquet"):
            raise SystemExit(f"{st['partition']}: not a verified Parquet partition")
        parts.append({"partition": st["partition"], "filename": st["parquet"]["filename"],
                      "parquet_sha256": st["parquet"]["sha256"], "rows": st["parquet"]["rows"],
                      "original_sha256": st["original"]["sha256"],
                      "manifest_sha256": st["manifest"]["sha256"]})  # fmt: skip
    if len(parts) != 95:
        raise SystemExit(f"expected the 95 E partitions 2010-01..2017-11, found {len(parts)}")
    body = {"source": "histdata", "symbol": "XAUUSD", "clock_rule": "techi-histdata-clock/1", "partitions": parts}
    return {**body, "dataset_id": "tds-" + hashlib.sha256(canonical(body)).hexdigest()[:16]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    a = ap.parse_args()
    ev = events()
    costs_sha = hashlib.sha256(canonical(COST_SCENARIOS)).hexdigest()
    proto = {"format": "techi-r013ev-protocol/1", "claim": CLAIM, "family": FAMILY,
             "frozen_at": "2026-12-14", "engine_sha256": look.engine_sha256(), "engine_files": list(look.ENGINE_FILES),
             "mechanism": "OCO buy-stop/sell-stop placed before a scheduled US macro release (CPI, NFP, FOMC), "
                          "techi-r013ev/1 (research_engine/event_breakout.py) on techi-tick-replay/1",
             "parameters": PARAMETERS, "read_window": READ_WINDOW,
             "event_registry": {"format": ec.FORMAT, "data_sha256": ec.DATA_SHA256},
             "eligibility": "scheduled CPI/NFP/FOMC releases with release UTC in E = [2010-01-01, 2017-12-01), read "
                            "window [-2 h, +40 min] and the 4-day control look-back inside E; unscheduled actions "
                            "excluded; refused at run time (listed, never dropped silently): no tick before placement, "
                            "fewer than 15 complete M5 bars, a tick gap > 3 min in [placement, event + 30 min]",
             "events": ev, "dataset": dataset(a.store),
             "span": {"register": cs.register()["sha256"], "e": cs.E_SPAN.view(),
                      "embargo": [cs.EMBARGO[0].isoformat(), cs.EMBARGO[1].isoformat()],
                      "embargo_days_needed": cs.embargo_days(1, 0.1)},
             "cost_scenarios": COST_SCENARIOS, "cost_scenarios_sha256": costs_sha, "endpoint_scenario": ENDPOINT_SCENARIO,
             "endpoint": {"statistic": "mean_r_per_event", "direction": "positive", "min_t": g4c.MIN_T,
                          "unit": "sum of R of the event's fills (an OCO race counts both legs), stress costs"},
             "null_control": {"id": "previous-business-day", "fixed": True, "influences_selection": False,
                              "acceptance_route": False, "role": "diagnostic only, never in the endpoint sample"},
             "statistics": {"rule": g4c.FORMAT, "hac_method": g4c.HAC_METHOD, "dsr_threshold": g4c.DSR_THRESHOLD,
                            "family_index_expected": 1, "family_size": 1,
                            "alpha": g4c.alpha_for_family(1), "lifetime_alpha": g4c.LIFETIME_ALPHA,
                            "n_conf_after_approval": 1},
             "decisions": {"pass": "G4-C decide(): DSR >= 0.95 at the cumulative N_conf with V = 1/T_eff AND "
                                   "max(HAC p, batch-means p) <= alpha_1 / 1 AND mean > 0 AND T >= 100",
                           "fail": "any other evaluated outcome",
                           "inconclusive": "more than 20 % of the primary events refused, or T < 100: recorded as a "
                                           "failed look (counted in N_conf and N_raw), never retried; E stays burned"},
             "one_look": "claim_look() commits before any E read; the runner refuses without the authorization, a "
                         "different protocol or engine, a changed partition or an existing result; the whole of E is "
                         "the claim's window and is burned by the look"}  # fmt: skip
    a.out_dir.mkdir(parents=True, exist_ok=True)
    raw = canonical(proto)
    proto_sha = hashlib.sha256(raw).hexdigest()
    (a.out_dir / "R013_EV_PROTOCOL.json").write_bytes(raw)
    claim = {"hypothesis": "Scheduled US macro releases (CPI, NFP, FOMC) start a directional XAUUSD move that a "
                           "pre-placed OCO stop pair captures with a positive mean R per event after stressed costs.",
             "family": FAMILY, "mechanism": "techi-r013ev/1 OCO event breakout; protocol sha256 " + proto_sha,
             "strategy_version": proto["engine_sha256"], "parameters_sha256": proto_sha,
             "cost_model_sha256": costs_sha,
             "primary_endpoint": {"statistic": "mean_r_per_event", "direction": "positive", "min_t": g4c.MIN_T},
             "horizons": {"lookback_sessions": 1, "holding_sessions": 0.1},
             "windows": [{"start": cs.E_SPAN.start.isoformat(), "end": cs.E_SPAN.end.isoformat()}],
             "null_controls": [{"id": "previous-business-day", "fixed": True, "influences_selection": False,
                                "acceptance_route": False}],
             "data": {"source": "histdata", "dataset_id": proto["dataset"]["dataset_id"]}}  # fmt: skip
    (a.out_dir / "R013_EV_CLAIM_BODY.json").write_text(json.dumps(claim, indent=1) + "\n")
    print(json.dumps({"protocol_sha256": proto_sha, "engine_sha256": proto["engine_sha256"],
                      "cost_scenarios_sha256": costs_sha, "dataset_id": proto["dataset"]["dataset_id"],
                      "primary_events": sum(e["role"] == "primary" for e in ev),
                      "controls": sum(e["role"] == "control" for e in ev)}))  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
