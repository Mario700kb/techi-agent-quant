"""SF-2D: the first real-data backtest, LOCAL (Mac), from a read-only evidence snapshot.

Nothing is written to any database; the result is a JSON file. It refuses without the operator's
written approval, unless every input is the recorded one (spec id, dataset sha, server, PASS
profile, recorded costs and time-zone rule) and unless the version is ready on that server.

  uv run python tools/factory/run_backtest.py --snapshot snapshot.json --export techi_factory_XAUUSD_M5.csv \
      --operator-approval "<who, date, what>" --code-commit <commit> --out trial.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from maq_api.factory import backtest, mt5_export
from maq_api.factory.spec import load


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--snapshot", required=True)
    p.add_argument("--export", required=True)
    p.add_argument("--operator-approval", default="")
    p.add_argument(
        "--check-only",
        action="store_true",
        help="the guards and the configuration; evaluate nothing",
    )
    p.add_argument("--code-commit", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--balance", type=float, default=10_000.0)
    p.add_argument("--margin-leverage", type=float, default=200.0)  # the broker's HMR 1:200
    a = p.parse_args(argv)
    if not a.check_only and len(a.operator_approval.strip()) < 10:
        print("REFUSED: give the operator's written approval (who, date, what)", file=sys.stderr)
        return 2
    raw = Path(a.snapshot).read_bytes()
    snap = json.loads(raw)
    try:
        spec = load(snap["spec"])
        if spec.version_id() != snap["version_id"]:
            raise backtest.BacktestError(
                "the snapshot's specification does not hash to its version id"
            )
        export = mt5_export.parse(Path(a.export).read_bytes())
        for key in ("indicators", "bid_basis", "timezone", "costs", "spread_profile"):
            if not snap.get(key):
                raise backtest.BacktestError(f"no recorded {key} evidence for {snap['server']}")
        if export.sha256 != snap["indicators"]["dataset"]:
            raise backtest.BacktestError("the export is not the dataset of the recorded evidence")
        costs, prof = snap["costs"], snap["spread_profile"]
        swap = costs["result"]["swap"]
        if a.check_only:
            ready = backtest.readiness(spec, export, server=snap["server"], status=snap["status"],
                                       rule=snap["timezone"]["settings"]["rule"],
                                       profile_server=prof["settings"]["server"])  # fmt: skip
            ready.update({"version_id": snap["version_id"], "dataset": export.sha256,
                          "profile_sha256": prof["result"]["profile_sha256"],
                          "commission_per_lot_round_trip": float(costs["settings"]["commission_per_lot_round_trip"]),
                          "swap_points": [float(swap["swap_long"]), float(swap["swap_short"])],
                          "balance": a.balance, "margin_leverage": a.margin_leverage,
                          "evidence_trials": {k: snap[k]["trial"] for k in ("indicators", "bid_basis", "timezone",
                                                                            "costs", "spread_profile")}})  # fmt: skip
            print(json.dumps(ready, indent=1, sort_keys=True))
            return 0
        trial = backtest.run_trial(
            spec, snap["version_id"], export, server=snap["server"], status=snap["status"],
            rule=snap["timezone"]["settings"]["rule"], profile_result=prof["result"],
            profile_server=prof["settings"]["server"],
            commission_per_lot=float(costs["settings"]["commission_per_lot_round_trip"]),
            swap_long_points=float(swap["swap_long"]), swap_short_points=float(swap["swap_short"]),
            code_commit=a.code_commit, balance=a.balance, margin_leverage=a.margin_leverage,
            prior_trial_sharpes=snap.get("prior_backtest_sharpes", []),
        )  # fmt: skip
    except (backtest.BacktestError, mt5_export.ExportError, KeyError, ValueError) as error:
        print(f"REFUSED: {error}", file=sys.stderr)
        return 2
    trial["inputs"] = {"snapshot_sha256": hashlib.sha256(raw).hexdigest(), "operator_approval": a.operator_approval,
                       "evidence_trials": {k: snap[k]["trial"] for k in ("indicators", "bid_basis", "timezone",
                                                                         "costs", "spread_profile")}}  # fmt: skip
    Path(a.out).write_text(json.dumps(trial, indent=1, sort_keys=True, default=str))
    print(json.dumps({"verdict": trial["verdict"], "runs": len(trial["runs"]), "out": a.out}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
