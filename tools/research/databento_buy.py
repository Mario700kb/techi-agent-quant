"""Buys approved lists of GC data from Databento with the account's credit, and checks every file against the vendor's hash.

    python tools/research/databento_buy.py sample                                      the orders, nothing is sent
    python tools/research/databento_buy.py sample --key-file FILE                      asks today's price, orders nothing
    python tools/research/databento_buy.py sample --key-file FILE --out DIR --execute  orders, waits, downloads, verifies

``PURCHASES`` holds each list with the operator's approval and its limit. Another file, period or limit is a new approval and a reviewed
change of this file. An order is never placed twice: the account's own list of jobs is asked first, and an order whose answer was lost is
looked up, not repeated. Only sizes, hashes, prices and contract names are printed, never a row of data.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

sys.path.insert(0, str(Path(__file__).resolve().parent))
from databento_cost import BASE, DATASET, _NoRedirect, read_key

SINCE: Final = "2026-12-26"  # no earlier job of this account can be one of ours


@dataclass(frozen=True)
class Purchase:
    approved: str
    cap_usd: float
    orders: tuple[dict[str, str], ...]


PURCHASES: Final[dict[str, Purchase]] = {
    # a whole trading week of every contract in both schemas (does our choice of the leading contract hold?), one day of the order book
    "sample": Purchase("operator, 2026-12-27: sample of TBBO, MBP-1 and MBO, at most 3 USD of the credit", 3.0, (
        {"schema": "tbbo", "symbols": "GC.FUT", "stype_in": "parent", "start": "2024-06-03", "end": "2024-06-08", "split_duration": "none"},
        {"schema": "mbp-1", "symbols": "GC.FUT", "stype_in": "parent", "start": "2024-06-03", "end": "2024-06-08", "split_duration": "none"},
        {"schema": "mbo", "symbols": "GC.v.0", "stype_in": "continuous", "start": "2024-06-04", "end": "2024-06-05", "split_duration": "none"},
    )),
    # the leading contract of each day; 2025-09-24 is the last day. 2020 is NOT approved: it is kept for the control of the results
    "development": Purchase("operator, 2026-12-27: MBP-1 of GC, January 2024 to 24 September 2025, at most 72 USD of the credit", 72.0, (
        {"schema": "mbp-1", "symbols": "GC.v.0", "stype_in": "continuous", "start": "2024-01-01", "end": "2025-09-25", "split_duration": "month"},
    )),
}  # fmt: skip
FORM: Final = {"encoding": "csv", "compression": "zstd", "pretty_px": "false", "pretty_ts": "false", "map_symbols": "true",
               "stype_out": "instrument_id", "delivery": "download"}  # fmt: skip
POSTED: Final = ("metadata.get_cost", "batch.submit_job", "symbology.resolve")
ASKED: Final = ("batch.list_jobs", "batch.get_job_details", "batch.list_files")
FILES: Final = "https://api.databento.com/v0/batch/download/"
NAME: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
Send = Callable[[str, dict[str, str], str], Any]


def _open(request: urllib.request.Request, key: str, timeout: float) -> Any:
    request.add_header("Authorization", "Basic " + base64.b64encode(f"{key}:".encode()).decode())
    return urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout)


def send(call: str, fields: dict[str, str], key: str) -> Any:
    text = urllib.parse.urlencode(fields)
    if call in POSTED:
        request = urllib.request.Request(BASE + call, data=text.encode())  # noqa: S310 - the fixed https address
    elif call in ASKED:
        request = urllib.request.Request(f"{BASE}{call}?{text}")  # noqa: S310
    else:
        raise ValueError(f"{call} is not one of this command's calls")
    with _open(request, key, 100) as answer:
        return json.load(answer)


def fetch(url: str, target: Path, key: str) -> None:
    """One file. The key goes to the vendor's download address and nowhere else."""
    if not url.startswith(FILES):
        raise SystemExit("a file outside the vendor's download address was offered: refused")
    part = target.with_suffix(target.suffix + ".part")
    with _open(urllib.request.Request(url), key, 600) as answer, part.open("wb") as out:  # noqa: S310
        while chunk := answer.read(1 << 20):
            out.write(chunk)
    part.replace(target)


def prices(buy: Purchase, key: str, sender: Send = send) -> list[float]:
    keep = ("schema", "symbols", "stype_in", "start", "end")
    return [float(sender("metadata.get_cost", {"dataset": DATASET, **{k: o[k] for k in keep}}, key)) for o in buy.orders]


def contracts(key: str, start: str, end: str, sender: Send = send) -> list[dict[str, str]]:
    """Free: which contract ``GC.v.0`` was, from day to day. A file asked for by that name does not say it."""

    def ask(symbols: str, kind: str, wanted: str) -> dict[str, list[dict[str, str]]]:
        fields = {"dataset": DATASET, "symbols": symbols, "stype_in": kind, "stype_out": wanted, "start_date": start, "end_date": end}
        return dict(sender("symbology.resolve", fields, key)["result"])

    days = ask("GC.v.0", "continuous", "instrument_id")["GC.v.0"]
    raw = ask(",".join(sorted({d["s"] for d in days})), "instrument_id", "raw_symbol")
    out = []
    for d in days:
        called = {r["s"] for r in raw[d["s"]] if r["d0"] < d["d1"] and d["d0"] < r["d1"]}
        if len(called) != 1:
            raise SystemExit(f"instrument {d['s']} has no single name from {d['d0']} to {d['d1']}")
        out.append({"from": d["d0"], "to": d["d1"], "instrument_id": d["s"], "contract": called.pop()})
    return out


def same(job: dict[str, Any], order: dict[str, str]) -> bool:
    symbols = job.get("symbols")
    named = ",".join(symbols) if isinstance(symbols, list) else str(symbols)
    return (job.get("dataset") == DATASET and named == order["symbols"] and job.get("encoding") == FORM["encoding"]
            and all(str(job.get(k)) == order[k] for k in ("schema", "stype_in"))
            and str(job.get("split_duration")).lower() == order["split_duration"]  # the vendor answers "none" with null
            and all(str(job.get(k))[:19] in (order[k], order[k] + "T00:00:00") for k in ("start", "end")))  # fmt: skip


def placed(key: str, sender: Send = send) -> list[dict[str, Any]]:
    """The jobs of the account since the approval, in full."""
    listed = sender("batch.list_jobs", {"states": "queued,processing,done,expired", "since": SINCE}, key)
    return [j if "schema" in j else sender("batch.get_job_details", {"job_id": str(j["id"])}, key) for j in listed]


def order_all(buy: Purchase, key: str, sender: Send = send) -> list[str]:
    """The job of each order, placed now only when the account has none for it and the price of ALL orders is inside the limit."""
    jobs = placed(key, sender)
    found = [next((str(j["id"]) for j in jobs if same(j, o)), None) for o in buy.orders]
    total = sum(prices(buy, key, sender)) if None in found else 0.0
    if total > buy.cap_usd:
        raise SystemExit(f"this list costs {total:.2f} USD now, above the approved {buy.cap_usd:.2f}: nothing was ordered")
    out: list[str] = []
    for order, job in zip(buy.orders, found, strict=True):
        if job is None:
            try:
                job = str(sender("batch.submit_job", {"dataset": DATASET, **order, **FORM}, key)["id"])
            except (OSError, ValueError, KeyError, TypeError) as error:  # it may have arrived: look, never repeat
                again = next((str(j["id"]) for j in placed(key, sender) if same(j, order)), None)
                if again is None:
                    raise SystemExit(f"{order['schema']}: no confirmed order ({type(error).__name__}). Check the account before a retry") from None
                job = again
        out.append(job)
    return out


def collect(job: str, order: dict[str, str], folder: Path, key: str, sender: Send = send, fetcher: Callable[[str, Path, str], None] = fetch,
            wait: float = 5.0, tries: int = 240) -> dict[str, Any]:  # fmt: skip
    for _ in range(tries):
        details = sender("batch.get_job_details", {"job_id": job}, key)
        if details.get("state") == "done":
            break
        if details.get("state") == "expired":
            raise SystemExit(f"{job} has expired")
        time.sleep(wait)
    else:
        raise SystemExit(f"{job} is not ready yet: run the same command again, nothing is ordered twice")
    folder.mkdir(parents=True, exist_ok=True)
    files = []
    for f in sender("batch.list_files", {"job_id": job}, key):
        name, (kind, _, digest) = str(f["filename"]), str(f["hash"]).partition(":")
        if not NAME.fullmatch(name) or kind != "sha256":
            raise SystemExit("an unexpected file name or hash: refused")
        target = folder / name
        if not (target.exists() and _sha(target) == digest):
            fetcher(str(f["urls"]["https"]), target, key)
        if _sha(target) != digest or target.stat().st_size != int(f["size"]):
            raise SystemExit(f"{name}: the file is not the one the vendor describes")
        files.append({"name": name, "bytes": int(f["size"]), "sha256": digest})
    return {**order, "job": job, "usd": details.get("cost_usd"), "records": details.get("record_count"),
            "uncompressed": details.get("billed_size"), "files": files}  # fmt: skip


def _sha(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def main(argv: list[str] | None = None, sender: Send = send, fetcher: Callable[[str, Path, str], None] = fetch) -> int:
    parser = argparse.ArgumentParser(description="An approved list of GC data, paid with the credit")
    parser.add_argument("purchase", choices=sorted(PURCHASES))
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    buy = PURCHASES[args.purchase]
    if args.key_file is None:
        print(json.dumps({"sent": False, "cap_usd": buy.cap_usd, "orders": buy.orders}, indent=1))
        return 0
    key = read_key(args.key_file)
    if not args.execute or args.out is None:
        cost = prices(buy, key, sender)
        print(json.dumps({"ordered": False, "usd": [round(c, 4) for c in cost], "total": round(sum(cost), 4), "cap_usd": buy.cap_usd}))
        return 0
    jobs = order_all(buy, key, sender)
    done = [collect(j, o, args.out / o["schema"], key, sender, fetcher) for j, o in zip(jobs, buy.orders, strict=True)]
    manifest = {"approved": buy.approved, "dataset": DATASET, "verified_at": datetime.now(UTC).isoformat(timespec="seconds"), "orders": done}
    (args.out / "MANIFEST.json").write_text(json.dumps(manifest, indent=1) + "\n")
    named = contracts(key, min(o["start"] for o in buy.orders), max(o["end"] for o in buy.orders), sender)
    (args.out / "CONTRACTS.json").write_text(json.dumps(named, indent=1) + "\n")
    print(json.dumps(manifest, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
