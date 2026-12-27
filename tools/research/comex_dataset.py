"""The whole GC history (``mbp-1``): fixed checks, and the one-minute cells the study reads. Files of this computer only; no network.

    python tools/research/comex_dataset.py --data DIR --store DIR_OF_REGISTERED_EXPORTS

Prints PASS or FAIL, counts of files and the days that fail; never a price, a volume or a derived figure, because whoever reads this output may
be a hosted AI model (``research.comex.GRANTS``). Figures go to ``DIR/RESULTS_LOCAL.md``, the cells to ``DIR/cells.csv`` (written once; only its
sha256 is printed). The limits were written before the first row was read. Nothing is repaired and no signal is looked for.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import statistics
import subprocess
import sys
from collections import defaultdict
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from maq_api.features import orderflow as of
from maq_api.research import comex, rule_screen
from maq_markets.sessions import session_date
from research_engine import comex_cells as cc
from research_engine import comex_edge_study as study
from research_engine import scalp_edge_study as base
from research_engine.factors import LONDON

LIMITS: Final[dict[str, Any]] = {
    "slow_trades": 0.01,  # share of trades that took longer than the 2 seconds the reader assumes
    "unnamed_volume": 0.2,  # without the side of the aggressor
    "unreliable_rows": 0.001,  # of every single day the study reads
    "crossed_quotes": 0.001,
    "bars_with_flow": 0.98,  # of the gold bars between 07:00 and 20:00 London
    "session_with_flow": 0.9,  # the same, for each single session
    "spot_correlation": 0.9,  # five-minute returns of GC and XAUUSD, every month
    # the second at which GC agrees best with the broker's five-minute closes, every month. Below 0 the broker's bar would open before the time it
    # names, and the study could read flow that came after its entry; above 0 it opens later, which only costs
    "broker_clock_seconds": [0, 10],
}
WINDOW: Final = (datetime(2024, 1, 1, tzinfo=UTC), datetime(2025, 9, 25, tzinfo=UTC))
AUTHORIZED: Final = {"source": "authorized_dev", "authorization_ref": "operator 2026-12-27: GC MBP-1 2024-01 to 2025-09-24, local research"}


def lines(file: Path) -> Iterator[str]:
    with subprocess.Popen(["zstd", "-dc", str(file)], stdout=subprocess.PIPE, text=True, bufsize=1 << 20) as run:  # noqa: S603, S607
        assert run.stdout is not None
        yield from run.stdout
    if run.returncode:
        raise SystemExit(f"{file.name}: cannot be unpacked")


def one(file: Path, table: list[dict[str, str]]) -> tuple[list[cc.Minute], cc.Report, str]:
    with file.open("rb") as handle:
        sha = hashlib.file_digest(handle, "sha256").hexdigest()
    made, report = cc.add(lines(file), cc.contract_of(table))
    return made, report, sha


def months(minutes: list[cc.Minute], gold: rule_screen.Frame) -> dict[str, Any]:
    """Per month: the shift of -60 .. +60 minutes at which the five-minute returns of both prices agree best, and how well they agree without one.
    A return has one contract at both ends: the step between two contracts is no move of the price."""
    mids = {end: (m.contract, m.mid_close) for m in minutes if (end := m.start + 60 + cc.LEAD) % 300 == 0}
    close = {int(t.timestamp()) + 300: c for t, c in zip(gold.times, gold.prices["close"], strict=True)}
    moves = {end: math.log(c / close[end - 300]) for end, c in close.items() if end - 300 in close}
    pairs: dict[str, dict[int, list[tuple[float, float]]]] = defaultdict(lambda: defaultdict(list))
    for end, (contract, mid) in mids.items():
        old = mids.get(end - 300)
        if old is None or old[0] != contract:
            continue
        for shift in range(-12, 13):
            if (moved := moves.get(end + 300 * shift)) is not None:
                pairs[f"{datetime.fromtimestamp(end, UTC):%Y-%m}"][shift].append((math.log(mid / old[1]), moved))
    out: dict[str, Any] = {}
    for month, found in sorted(pairs.items()):
        agree = {s: statistics.correlation([x for x, _ in rows], [y for _, y in rows]) for s, rows in found.items() if len(rows) >= 240}
        best = max(agree, key=lambda s: agree[s], default=0)
        out[month] = {"available": len(agree) == 25, "shift_seconds": 300 * best, "correlation": agree.get(best, 0.0), "correlation_unshifted": agree.get(0, 0.0)}
    return out


def broker_clock(reports: list[cc.Report], gold: rule_screen.Frame) -> dict[str, dict[str, float]]:
    """Per month: the shift of -30 .. +30 seconds at which the five-minute returns of GC agree best with those of the broker's closes."""
    seen = {t: v for r in reports for t, v in r.clock.items()}
    close = {int(t.timestamp()) + 300: c for t, c in zip(gold.times, gold.prices["close"], strict=True)}
    rows: dict[str, list[tuple[float, list[float]]]] = defaultdict(list)
    for end, (contract, now) in seen.items():
        old = seen.get(end - 300)
        if old is not None and old[0] == contract and end in close and end - 300 in close and 0.0 not in now and 0.0 not in old[1]:
            rows[f"{datetime.fromtimestamp(end, UTC):%Y-%m}"].append((close[end] - close[end - 300], [a - b for a, b in zip(now, old[1], strict=True)]))
    out = {}
    for month, found in sorted(rows.items()):
        agree = [statistics.correlation([y for y, _ in found], [xs[k] for _, xs in found]) for k in range(len(found[0][1]))]
        best = max(range(len(agree)), key=lambda k: agree[k])
        out[month] = {"seconds": best * cc.GRID - cc.REACH, "bars": len(found), **{f"at_{k * cc.GRID - cc.REACH}": round(a, 5) for k, a in enumerate(agree)}}
    return out


def coverage(minutes: list[cc.Minute], gold: rule_screen.Frame) -> dict[date, tuple[int, int]]:
    """Per session: gold bars between 07:00 and 20:00 London, and those with five cells of one contract."""
    by = {m.start: m.contract for m in minutes}
    out: dict[date, list[int]] = defaultdict(lambda: [0, 0])
    first, last = study.PLAN["hours_london"]
    for t in gold.times:
        if first <= t.astimezone(LONDON).hour < last and WINDOW[0] <= t < WINDOW[1]:
            names = [by.get(int(t.timestamp()) - cc.LEAD + 60 * k) for k in range(5)]
            seen = out[session_date(t)]
            seen[0] += 1
            seen[1] += None not in names and len(set(names)) == 1
    return {d: (a, b) for d, (a, b) in out.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fixed checks of the GC history; prints PASS or FAIL only")
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--store", type=Path, required=True)
    args = parser.parse_args(argv)
    comex.check_window(*WINDOW, source=AUTHORIZED["source"], authorization_ref=AUTHORIZED["authorization_ref"])
    order = json.loads((args.data / "MANIFEST.json").read_text())["orders"][0]
    table = json.loads((args.data / "CONTRACTS.json").read_text())
    paid = sorted((f for f in order["files"] if f["name"].endswith(".csv.zst")), key=lambda f: f["name"])
    files = [args.data / order["schema"] / f["name"] for f in paid]
    raw = (args.store / study.XAU_M5).read_bytes()
    gold = rule_screen.frame(raw, sha256=study.XAU_M5, rule=base.CLOCK, timeframe="M5")
    with ProcessPoolExecutor(4) as pool:
        got = list(pool.map(one, files, itertools.repeat(table)))
    minutes, reports = cc.join(m for m, _, _ in got), [r for _, r, _ in got]

    def total(name: str) -> int:
        return sum(getattr(r, name) for r in reports)

    ns = [int(t.timestamp()) * cc.NS for t in WINDOW]
    spans = [(datetime.fromtimestamp(r.first // cc.NS, UTC), datetime.fromtimestamp(r.last // cc.NS, UTC)) for r in reports]
    held = [(c, datetime.fromtimestamp(first // cc.NS, UTC).date()) for r in reports for c, first in r.contracts]
    changes = [next(same) for _, same in itertools.groupby(held, key=lambda x: x[0])]  # a change back is a change too
    used = [c for c, _ in changes]
    expiries = [of.expiry_key(c, first) for c, first in changes]
    second = broker_clock(reports, gold)
    earliest, latest = LIMITS["broker_clock_seconds"]
    clock, covered = months(minutes, gold), coverage(minutes, gold)
    away, known = study.left_out(study.PLAN), study.PLAN["data"]["failed_check"]
    counted = {d: n for d, n in covered.items() if not away(d)}
    # every day that is left, for itself, never an average over the days
    studied = {d: n for r in reports for d, n in r.days.items() if not away(date.fromisoformat(d))}
    early = sorted(d for d, (_, _, n) in studied.items() if n)
    doubtful = sorted(d for d, (rows, n, _) in studied.items() if n > LIMITS["unreliable_rows"] * rows)
    apart = [k for k, c in clock.items() if c["correlation_unshifted"] < LIMITS["spot_correlation"]]
    thin = sorted(str(d) for d, (n, ok) in counted.items() if ok < LIMITS["session_with_flow"] * n)
    checks = {
        "files_match_the_vendor_hashes": [sha for _, _, sha in got] == [f["sha256"] for f in paid],
        "every_paid_record_is_there": total("rows") == int(order["records"]),
        "one_file_a_month_without_a_hole": len({(a.year, a.month) for a, _ in spans}) == len(files) == 21
        and all((a.year, a.month) == (b.year, b.month) for a, b in spans),
        "nothing_outside_the_approved_window": min(r.first for r in reports) >= ns[0] and max(r.last for r in reports) < ns[1],
        "arrival_never_goes_backwards": total("backwards") == 0,
        "nothing_arrives_before_it_happened": not early,
        "delivery_is_faster_than_assumed": total("slow") <= LIMITS["slow_trades"] * total("trades"),
        "no_duplicates_and_no_impossible_trades": total("duplicates") == 0 and total("bad_trades") == 0,
        "the_side_of_the_aggressor_is_known": total("unnamed") <= LIMITS["unnamed_volume"] * total("volume"),
        "few_unreliable_rows": not doubtful and {str(d) for d in counted} <= set(studied),
        "few_crossed_quotes": total("crossed") <= LIMITS["crossed_quotes"] * total("quotes"),
        "every_row_is_of_the_vendors_contract": total("wrong_contract") == 0,
        "contracts_only_roll_forward": None not in expiries and all(b > a for a, b in itertools.pairwise(expiries)),  # type: ignore[operator]
        "no_minute_mixes_two_contracts": sum(len(m) for m, _, _ in got) - len(minutes) <= 2 * (len(files) - 1) and total("mixed_minutes") <= len(used),
        "gold_bars_have_their_flow": sum(b for _, b in counted.values()) >= LIMITS["bars_with_flow"] * sum(a for a, _ in counted.values()),
        "every_session_has_its_flow": not thin,
        "clocks_agree_every_month": len(clock) == 21 and all(c.get("available") and c["shift_seconds"] == 0 for c in clock.values()),
        "gc_and_xauusd_move_together_every_month": bool(clock) and not apart,
        "the_brokers_bars_open_when_they_say": len(second) == 21 and all(earliest <= c["seconds"] <= latest for c in second.values()),
    }  # fmt: skip
    out = args.data / "cells.csv"
    if not out.exists():
        cc.write(out, minutes)
    elif cc.read(out.read_text().splitlines()) != minutes:
        raise SystemExit("cells.csv exists and holds other cells: nothing was written")
    said = {k: "PASS" if v else "FAIL" for k, v in checks.items()}
    figures = {"limits": LIMITS, "clock": clock, "broker_clock": second, "coverage": {str(d): n for d, n in sorted(covered.items())},
               "files": [{"name": f.name, **{k: getattr(r, k) for k in r.__dataclass_fields__ if k != "clock"}} for f, r in zip(files, reports, strict=True)]}  # fmt: skip
    (args.data / "RESULTS_LOCAL.md").write_text("\n".join([
        "# GC history: figures of the check", "", "**Local only. Contains figures derived from CME data: do not give this file to a hosted AI model.**", "",
        *(f"- {v} {k}" for k, v in said.items()), "", "```json", json.dumps(figures, indent=1, default=str), "```", ""]))  # fmt: skip
    print(json.dumps({"checks": said, "files": len(files), "contracts": used, "sessions": len(covered), "sessions_with_too_little_flow": thin,
                      "days_with_early_rows": early, "days_with_doubtful_rows": doubtful, "months_apart": apart,
                      "months_with_a_wrong_clock": [k for k, c in clock.items() if not c["available"] or c["shift_seconds"]],
                      "left_out": {"days": study.PLAN["data"]["left_out_days"], "sessions_left": len(counted)},
                      "months_with_a_wrong_second": [k for k, c in second.items() if not earliest <= c["seconds"] <= latest],
                      "operator_decision_on_the_failed_check": known["decision"],
                      # named only when nothing fails but the one check the plan names, in exactly the months it names
                      "cells_sha256": None if any(not ok and (k != known["name"] or apart != known["months"]) for k, ok in checks.items()) else hashlib.sha256(out.read_bytes()).hexdigest()}, indent=1))  # fmt: skip
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:  # its message could hold a value of the data
        print(f"FAILED {type(error).__name__}", file=sys.stderr)
        sys.exit(1)
