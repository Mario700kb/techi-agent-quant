"""Is the GC sample what we need? Fixed checks on files of this computer; no network, no database.

    python tools/research/comex_sample_check.py --sample DIR --gold M5.txt

Prints PASS or FAIL and nothing else: no price, volume or figure of the data, because whoever reads this output may be a hosted AI model
(``research.comex.GRANTS``). The figures go to ``DIR/RESULTS_LOCAL.md``, for a person. The limits (``LIMITS``) were written before the
first row was read. The first run (2026-12-27) failed two of 16: ``trades_are_clean``, because the rule took repeated prints of one message
for duplicates (the order-book file holds the same trades one by one: the rule was wrong and was corrected), and "the continuous file names
its contract" (it does not: ``the_reader_names_the_contract`` now checks the vendor's table instead).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import itertools
import json
import math
import subprocess
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from maq_api.factory import timezone
from maq_api.features import orderflow as of
from maq_api.features.multiseries import Series
from maq_api.research import comex

LIMITS: Final[dict[str, Any]] = {
    "same_trades": 1.0,  # share of the trades of tbbo that mbp-1 holds, and the other way round
    "same_quotes": 0.9999,  # of those, with the same best bid and ask before the trade
    "book_volume": 0.999,  # volume of the order-book file against tbbo, leading contract, one day
    "delay_p99_ms": 2000.0,  # the engine assumes 2 seconds (``comex.ASSUMED_DELAY``)
    "usable_views": 0.95,  # decisions in the open session that get a figure
    "spot_correlation": 0.9,  # five-minute returns of GC and XAUUSD
    "seconds_a_day": 60.0,  # computing one trading day
}
WINDOW: Final = (datetime(2024, 6, 3, tzinfo=UTC), datetime(2024, 6, 8, tzinfo=UTC))
AUTHORIZED: Final = {"source": "authorized_dev", "authorization_ref": "operator 2026-12-27: GC sample, local research"}
RULE: Final = "gmt2_gmt3_us_dst"  # the broker's recorded clock rule
QUOTE: Final = ("bid_px_00", "ask_px_00", "bid_sz_00", "ask_sz_00")


def lines(folder: Path) -> Iterator[str]:
    file = next(folder.glob("*.csv.zst"))
    with subprocess.Popen(["zstd", "-dc", str(file)], stdout=subprocess.PIPE, text=True) as run:  # noqa: S603, S607
        assert run.stdout is not None
        yield from run.stdout
    if run.returncode:
        raise SystemExit(f"{file.name}: cannot be unpacked")


def verify(sample: Path) -> dict[str, Any]:
    """Every file against the hash the vendor gave when it was bought."""
    bad = []
    orders = json.loads((sample / "MANIFEST.json").read_text())["orders"]
    for o in orders:
        for f in o["files"]:
            with (sample / o["schema"] / f["name"]).open("rb") as handle:
                if hashlib.file_digest(handle, "sha256").hexdigest() != f["sha256"]:
                    bad.append(f["name"])
    return {"files": sum(len(o["files"]) for o in orders), "bad": bad, "records": {o["schema"]: int(o["records"]) for o in orders}}


def trades_of(folder: Path) -> dict[str, Any]:
    """Every trade with its quote; in ``mbp-1`` also whether the row before it, of the same contract, left the same quote."""
    reader = csv.reader(lines(folder))
    at = {n: i for i, n in enumerate(next(reader))}
    key = [at[n] for n in ("ts_event", "sequence", "instrument_id", "price", "size", "side")]
    quote = [at[n] for n in QUOTE]
    action, instrument = at["action"], at["instrument_id"]
    found: Counter[tuple[tuple[str, ...], tuple[str, ...]]] = Counter()
    last: dict[str, tuple[str, ...]] = {}
    rows = follows = checked = 0
    for r in reader:
        rows += 1
        now = tuple(r[i] for i in quote)
        if r[action] == "T":
            found[tuple(r[i] for i in key), now] += 1
            if r[instrument] in last:
                checked += 1
                follows += last[r[instrument]] == now
        last[r[instrument]] = now
    return {"rows": rows, "found": found, "follows": follows, "checked": checked}


def book_volume(folder: Path) -> dict[str, Any]:
    reader = csv.reader(lines(folder))
    at = {n: i for i, n in enumerate(next(reader))}
    key = [at[n] for n in ("ts_event", "sequence", "instrument_id", "price", "size", "side")]
    rows, traded, names, trades = 0, defaultdict(int), set(), Counter()  # type: ignore[var-annotated]
    for r in reader:
        rows += 1
        names.add(r[at["symbol"]])
        if r[at["action"]] == "T":
            traded[r[at["instrument_id"]]] += int(r[at["size"]])
            trades[tuple(r[i] for i in key)] += 1
    return {"rows": rows, "trades": trades, "traded": dict(traded), "names": sorted(names)}


def gold_bars(path: Path) -> Series:
    rows = []
    for r in csv.reader(line for line in path.read_text().splitlines() if line and line[0].isdigit()):
        opened = timezone.to_utc(RULE, datetime.strptime(r[0], "%Y.%m.%d %H:%M:%S" if r[0].count(":") == 2 else "%Y.%m.%d %H:%M"))
        rows.append((opened, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])))
    return Series("XAUUSD", 5, tuple(rows))


def engine(sample: Path, gold: Path) -> dict[str, Any]:
    left: dict[str, int] = {}
    begun = time.monotonic()
    trades = list(comex.parse(lines(sample / "tbbo"), start=WINDOW[0], end=WINDOW[1], skipped=left, **AUTHORIZED))
    quality = of.quality(trades)
    volume = of.session_volume(trades)
    front = of.fronts(volume)
    made = {m: of.cells(trades, m, front) for m in (1, 5, 15, 60)}
    front_volume = sum(t.size for t in trades if front.get(of.session_date(t.at)) == t.contract)
    conserved = all(sum(c.volume for c in cs) == front_volume == sum(sum(c.profile.values()) for c in cs) for cs in made.values())
    took = time.monotonic() - begun
    busiest = {d: max(v, key=lambda c: v[c]) for d, v in volume.items()}
    delay = comex.ASSUMED_DELAY
    ones, spot = made[1], gold_bars(gold)
    # a decision every 5 minutes from the first hour of a session on, while the market is open
    first: dict[date, datetime] = {}
    for c in ones:
        first.setdefault(of.session_date(c.start), c.start)
    moments = sorted({c.end + delay for c in made[5] if c.end >= first[of.session_date(c.start)] + timedelta(hours=1)})
    status = Counter(str(of.view(ones, t, delay=delay, window=15)["status"]) for t in moments)
    # the same moment, computed when nothing later exists: identical, or the engine reads the future
    sampled = moments[:: max(1, len(moments) // 40)]
    causal = all(
        of.view(ones, t, delay=delay, window=15) == of.view(of.cells([x for x in trades if x.received + delay <= t], 1, front), t, delay=delay, window=15)
        for t in sampled
    )  # fmt: skip
    fives = made[5]
    gc = [(c.end, c.close) for c in fives]
    xau = [(r[0] + spot.timeframe, float(r[4])) for r in spot.rows]
    shift = of.clock_shift(gc, xau, seconds=300, reach=12)
    ends = dict(xau)
    both = [(t, p, ends[t]) for t, p in gc if t in ends]
    pairs = [(math.log(b[1] / a[1]), math.log(b[2] / a[2])) for a, b in itertools.pairwise(both) if b[0] - a[0] == timedelta(minutes=5)]
    diverged = [of.divergence(of._run(of.known(fives, t, delay)), spot, t) for t in moments[::12]]
    return {"left": left, "quality": quality, "sessions": len(volume), "front": {str(d): c for d, c in front.items()},
            "front_is_busiest": sum(busiest[d] == c for d, c in front.items()), "conserved": conserved, "seconds": took, "status": dict(status),
            "causal": causal, "causal_moments": len(sampled), "shift": shift, "common_bars": len(both), "return_pairs": len(pairs),
            "divergence_given": sum(x is not None for x in diverged), "divergence_asked": len(diverged),
            "front_share": front_volume / sum(sum(v.values()) for v in volume.values())}  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fixed checks of the GC sample; prints PASS or FAIL only")
    parser.add_argument("--sample", type=Path, required=True)
    parser.add_argument("--gold", type=Path, required=True)
    args = parser.parse_args(argv)
    comex.check_window(*WINDOW, **AUTHORIZED)
    with ProcessPoolExecutor(4) as pool:
        jobs = {"files": pool.submit(verify, args.sample), "tbbo": pool.submit(trades_of, args.sample / "tbbo"),
                "mbp": pool.submit(trades_of, args.sample / "mbp-1"), "mbo": pool.submit(book_volume, args.sample / "mbo"),
                "engine": pool.submit(engine, args.sample, args.gold)}  # fmt: skip
        got = {k: j.result() for k, j in jobs.items()}
    files, tbbo, mbp, mbo, e = (got[k] for k in ("files", "tbbo", "mbp", "mbo", "engine"))

    def bare(found: Counter[Any]) -> Counter[Any]:
        out: Counter[Any] = Counter()
        for (key, _), n in found.items():
            out[key] += n
        return out

    a, b = bare(tbbo["found"]), bare(mbp["found"])
    count = sum(a.values())
    trades_same = min(sum((a & b).values()) / max(1, count), sum((a & b).values()) / max(1, sum(b.values())))
    quotes_same = sum((tbbo["found"] & mbp["found"]).values()) / max(1, count)
    day = (int(datetime(2024, 6, 4, tzinfo=UTC).timestamp()) * 10**9, int(datetime(2024, 6, 5, tzinfo=UTC).timestamp()) * 10**9)
    lead = max(mbo["traded"], key=lambda k: mbo["traded"][k])
    printed = sum(int(k[4]) * n for k, n in a.items() if k[2] == lead and day[0] <= int(k[0]) < day[1])
    book = min(printed, mbo["traded"][lead]) / max(printed, mbo["traded"][lead], 1)
    q, shift = e["quality"], e["shift"]
    table = json.loads((args.sample / "CONTRACTS.json").read_text())
    named = {c["instrument_id"]: c["contract"] for c in table}
    checks = {
        "files_match_the_vendor_hashes": not files["bad"],
        "record_counts_are_those_paid_for": files["records"] == {"tbbo": tbbo["rows"], "mbp-1": mbp["rows"], "mbo": mbo["rows"]},
        "mbp1_holds_the_same_trades_as_tbbo": trades_same >= LIMITS["same_trades"],
        "mbp1_holds_the_same_quote_before_the_trade": quotes_same >= LIMITS["same_quotes"],
        "order_book_file_agrees_on_the_volume": book >= LIMITS["book_volume"],
        "trades_are_clean": bool(q["usable"]),
        "delivery_is_faster_than_assumed": q["delay_ms"]["p99"] <= LIMITS["delay_p99_ms"],
        "leading_contract_was_the_busiest_every_day": e["front_is_busiest"] == len(e["front"]) == e["sessions"] - 1,
        "engine_loses_no_volume": e["conserved"],
        "engine_never_reads_the_future": e["causal"],
        "engine_gives_a_figure": e["status"].get("ok", 0) / max(1, sum(e["status"].values())) >= LIMITS["usable_views"],
        "engine_is_fast_enough": e["seconds"] / 5 <= LIMITS["seconds_a_day"],
        "clocks_of_gc_and_xauusd_agree": bool(shift.get("available")) and shift["shift_seconds"] == 0,
        "gc_and_xauusd_move_together": shift.get("correlation_unshifted", 0.0) >= LIMITS["spot_correlation"],
        "divergence_can_be_computed": e["divergence_given"] > 0,
        "order_book_file_holds_every_trade_one_by_one": mbo["trades"] == Counter({k: n for k, n in a.items() if k[2] == lead and day[0] <= int(k[0]) < day[1]}),
        "the_reader_names_the_contract": named.get(lead) == e["front"].get("2024-06-04"),
        "our_contract_is_the_vendors": all(any(c["from"] <= d < c["to"] and c["contract"] == own for c in table) for d, own in e["front"].items()),
    }  # fmt: skip
    shown = {k: "PASS" if v else "FAIL" for k, v in checks.items()}
    detail = {"trades_same": trades_same, "quotes_same": quotes_same, "quote_equals_the_row_before": mbp["follows"] / max(1, mbp["checked"]),
              "tbbo_trades": count, "book_volume": book, "names_in_the_continuous_file": mbo["names"], "engine": e}  # fmt: skip
    text = ["# GC sample: figures of the check", "", "**Local only. Contains figures derived from CME data: do not give this file to a hosted AI model.**",
            "", *(f"- {v} {k}" for k, v in shown.items()), "", "```json", json.dumps({"limits": LIMITS, **detail}, indent=1, default=str), "```", ""]  # fmt: skip
    (args.sample / "RESULTS_LOCAL.md").write_text("\n".join(text))
    print(json.dumps(shown, indent=1))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
