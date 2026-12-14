"""R013 final readiness (2026-12-14): the ONE confirmatory look of R013-EV, ``techi-r013ev-look/1``.

Runs ONLY with every gate below (fail closed, nothing read before they pass):

* ``MAQ_CONFIRMATORY_LOOK_AUTHORIZED`` names the claim (``g4c-NNNN``) whose look was CLAIMED (committed) in the
  control plane by ``confirmatory.claim_look`` after the operator's G4-C activation and fresh approval;
* the protocol file's sha256 equals ``--expect-protocol-sha256`` (the claim's sealed ``parameters_sha256``) and the
  engine sources equal the protocol's ``engine_sha256`` (``event_breakout.py`` + ``tick_replay.py`` + this file);
* every event window lies inside the reserved confirmatory span E and outside its embargo;
* only the ticks of [event - pre_window, event + post_window] of the frozen eligible events are read, from the
  verified Parquet partitions listed in the protocol's dataset manifest (sha256 checked before any read).

Output: one result file (write-once) with the per-event R under every frozen cost scenario, the refusals with their
reasons and a digest; the binding endpoint sample is the protocol's ``endpoint_scenario``. It never touches a
database: the control plane records the result (``confirmatory.record_result``).

    MAQ_CONFIRMATORY_LOOK_AUTHORIZED=g4c-0001 python -m research_engine.r013ev_look \\
        --protocol P.json --expect-protocol-sha256 <sha> --store /store --out /out/result.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from .event_breakout import EventParams, run_event
from .tick_replay import ExecConfig, Tick

FORMAT: Final = "techi-r013ev-look/1"
ENV: Final = "MAQ_CONFIRMATORY_LOOK_AUTHORIZED"
ENGINE_FILES: Final = ("event_breakout.py", "tick_replay.py", "r013ev_look.py")
E_START: Final = datetime(2010, 1, 1, tzinfo=UTC)
E_END: Final = datetime(2017, 12, 1, tzinfo=UTC)


class LookRefused(RuntimeError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def engine_sha256() -> str:
    here = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for name in ENGINE_FILES:
        digest.update(name.encode() + b"\0" + (here / name).read_bytes())
    return digest.hexdigest()


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def params_of(p: dict[str, Any]) -> EventParams:
    return EventParams(lead=timedelta(seconds=p["lead_s"]), atr_bars=p["atr_bars"], bar_minutes=p["bar_minutes"],
                       entry_k=p["entry_k"], sl_atr=p["sl_atr"], tp_atr=p["tp_atr"],
                       expiry=timedelta(seconds=p["expiry_s"]), hold=timedelta(seconds=p["hold_s"]),
                       max_gap=timedelta(seconds=p["max_gap_s"]))  # fmt: skip


def config_of(c: dict[str, Any], event: datetime) -> ExecConfig:
    """A frozen cost scenario; ``event_spread_add_points`` applies inside [event + start_s, event + end_s)."""
    w = c.get("event_spread_window") or {}
    windows = ((event + timedelta(seconds=w["start_s"]), event + timedelta(seconds=w["end_s"]),
                float(c.get("event_spread_add_points", 0.0))),) if w else ()  # fmt: skip
    return ExecConfig(point=c["point"], latency=timedelta(milliseconds=c["latency_ms"]),
                      cancel_latency=timedelta(milliseconds=c["cancel_latency_ms"]),
                      slippage_points=c["slippage_points"], slippage_spread_frac=c.get("slippage_spread_frac", 0.0),
                      spread_multiplier=c.get("spread_multiplier", 1.0), spread_windows=windows,
                      commission_per_side=c["commission_per_side_price"],
                      gap_threshold=timedelta(seconds=c.get("gap_threshold_s", 300)))  # fmt: skip


def _replace_spread(ticks: list[Tick], spread_points: float | None, point: float) -> list[Tick]:
    """HistData's ask is a constant markup in most months: when the protocol says so, the ask is REBUILT as
    bid + the scenario's measured broker spread (never the source markup)."""
    if spread_points is None:
        return ticks
    return [Tick(t.time, t.bid, t.bid + spread_points * point, t.seq) for t in ticks]


def run(protocol_path: Path, expect_sha: str, store: Path, out: Path) -> dict[str, Any]:
    claim = os.environ.get(ENV, "")
    raw = protocol_path.read_bytes()
    proto = json.loads(raw)
    if not claim or claim != proto.get("claim"):
        raise LookRefused("not_authorized", f"{ENV} must name the protocol's claim")
    if hashlib.sha256(raw).hexdigest() != expect_sha:
        raise LookRefused("protocol_changed", "the protocol file is not the sealed one")
    if proto["engine_sha256"] != engine_sha256():
        raise LookRefused("engine_changed", "the engine sources differ from the frozen identity")
    if out.exists():
        raise LookRefused("already_looked", "a result file exists: one look only")
    events = [(e["id"], datetime.fromisoformat(e["utc"])) for e in proto["events"]]
    role = {e["id"]: e.get("role", "primary") for e in proto["events"]}
    pre, post = timedelta(seconds=proto["read_window"]["pre_s"]), timedelta(seconds=proto["read_window"]["post_s"])
    for eid, when in events:
        if not (when - pre >= E_START and when + post < E_END):
            raise LookRefused("outside_e", f"{eid}: the read window leaves span E")
    parts = {p["partition"]: p for p in proto["dataset"]["partitions"]}
    by_month: dict[str, list[tuple[str, datetime]]] = defaultdict(list)
    for eid, when in events:
        for edge in (when - pre, when + post):
            by_month[edge.strftime("%Y-%m")].append((eid, when))
    from maq_api.research.acquisition import parquet_store as pqs

    ticks_of: dict[str, list[Tick]] = defaultdict(list)
    for month in sorted(by_month):
        meta = parts.get(month)
        if meta is None:
            raise LookRefused("partition_missing", month)
        path = store / proto["dataset"]["source"] / proto["dataset"]["symbol"] / month / "parquet" / meta["filename"]
        if _sha(path) != meta["parquet_sha256"]:
            raise LookRefused("partition_changed", month)
        wanted = sorted({(eid, w) for eid, w in by_month[month]}, key=lambda x: x[1])
        for utc, bid, ask in pqs.read_ticks(path):
            for eid, when in wanted:
                if when - pre <= utc <= when + post:
                    ticks_of[eid].append(Tick(utc, bid, ask, len(ticks_of[eid])))
    params = params_of(proto["parameters"])
    rows = []
    for eid, when in events:
        seq = sorted(ticks_of[eid], key=lambda t: (t.time, t.seq))
        per = {}
        for name, scen in proto["cost_scenarios"].items():
            res = run_event(when, _replace_spread(seq, scen.get("rebuild_ask_spread_points"), scen["point"]), params,
                            config_of(scen, when), event_id=eid)  # fmt: skip
            per[name] = {"status": res["status"], "r": res["r"], "reason": res.get("reason"),
                         "fills": res.get("fills"), "counters": res.get("counters")}  # fmt: skip
        rows.append({"event": eid, "role": role[eid], "utc": when.isoformat(), "ticks": len(seq), "scenarios": per})
    endpoint = proto["endpoint_scenario"]
    primary = [r for r in rows if r["role"] == "primary"]
    sample = [r["scenarios"][endpoint]["r"] for r in primary if r["scenarios"][endpoint]["status"] == "evaluated"]
    control = [r["scenarios"][endpoint]["r"] for r in rows
               if r["role"] == "control" and r["scenarios"][endpoint]["status"] == "evaluated"]  # diagnostic only
    body = {"format": FORMAT, "claim": claim, "protocol_sha256": expect_sha, "engine_sha256": engine_sha256(),
            "endpoint_scenario": endpoint, "events": rows, "sample": sample, "evaluated": len(sample),
            "primary_events": len(primary), "control_sample": control,
            "refused": [{"event": r["event"], "reason": r["scenarios"][endpoint]["reason"]} for r in primary
                        if r["scenarios"][endpoint]["status"] != "evaluated"]}  # fmt: skip
    body["digest"] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    out.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o440)
    with os.fdopen(fd, "w") as fh:
        json.dump(body, fh, indent=1)
    return body


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="r013ev_look")
    ap.add_argument("--protocol", type=Path, required=True)
    ap.add_argument("--expect-protocol-sha256", required=True)
    ap.add_argument("--store", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    try:
        body = run(a.protocol, a.expect_protocol_sha256, a.store, a.out)
    except LookRefused as error:
        print(json.dumps({"refused": error.code, "detail": str(error)}), file=sys.stderr)
        return 3
    print(json.dumps({"claim": body["claim"], "evaluated": body["evaluated"], "refused": len(body["refused"]),
                      "digest": body["digest"]}))  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
