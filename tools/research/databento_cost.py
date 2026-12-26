"""What GC data of Databento would cost. Metadata only: this command cannot buy or download (``CALLS`` is all it may call).

    python tools/research/databento_cost.py                      the plan, nothing is sent
    python tools/research/databento_cost.py --key-file FILE      asks what exists, then the price of every line of the plan

The key is read from a file that only its owner can read. It is never an argument, never printed and never stored in a result.
"""

from __future__ import annotations

import argparse
import base64
import json
import stat
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

BASE: Final = "https://hist.databento.com/v0/"
CALLS: Final = ("metadata.get_cost", "metadata.get_billable_size", "metadata.get_record_count", "metadata.get_dataset_range",
                "metadata.get_dataset_condition", "metadata.list_unit_prices")  # fmt: skip
DATASET: Final = "GLBX.MDP3"
SCHEMAS: Final = ("trades", "tbbo", "mbp-1", "mbo")
#: start inclusive, end exclusive (UTC), each inside the authorized periods. From 2025-09-25 on the data were used up by the factory
PERIODS: Final = (
    ("one day", "2024-06-04", "2024-06-05"), ("one week", "2024-06-03", "2024-06-08"), ("one month", "2024-06-01", "2024-07-01"),
    ("2019", "2019-01-01", "2020-01-01"), ("2020", "2020-01-01", "2021-01-01"), ("2024", "2024-01-01", "2025-01-01"),
    ("2025 to 09-25", "2025-01-01", "2025-09-25"),
)  # fmt: skip
#: every contract and spread; and only the contract with the most volume of the day before, which is what our figures read. The files of
#: the second name an ``instrument_id``: the free symbology turns it into the contract
SYMBOLS: Final = (("GC.FUT", "parent"), ("GC.v.0", "continuous"))
ASKED_WITH_GET: Final = CALLS[3:]
Send = Callable[[str, dict[str, str], str], Any]


def plan(schemas: tuple[str, ...]) -> list[dict[str, str]]:
    return [{"period": name, "dataset": DATASET, "symbols": symbol, "stype_in": kind, "schema": schema, "start": start, "end": end}
            for schema in schemas for name, start, end in PERIODS for symbol, kind in SYMBOLS]  # fmt: skip


def read_key(path: Path) -> str:
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise SystemExit(f"{path} can be read by others: chmod 600 first")
    key = path.read_text().strip()
    if not key.startswith("db-"):
        raise SystemExit(f"{path} does not hold a Databento key")
    return key


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The key goes to the address above and nowhere else."""

    def redirect_request(self, *_: Any, **__: Any) -> None:
        return None


def send(call: str, fields: dict[str, str], key: str) -> Any:
    if call not in CALLS:
        raise ValueError(f"{call} is not a metadata question")
    head = {"Authorization": "Basic " + base64.b64encode(f"{key}:".encode()).decode()}
    text = urllib.parse.urlencode(fields)
    if call in ASKED_WITH_GET:
        request = urllib.request.Request(f"{BASE}{call}?{text}", headers=head)  # noqa: S310 - the fixed https address above
    else:
        request = urllib.request.Request(BASE + call, data=text.encode(), headers=head)  # noqa: S310
    with urllib.request.build_opener(_NoRedirect).open(request, timeout=100) as answer:
        return json.load(answer)


def ask(rows: list[dict[str, str]], key: str, sender: Send = send, workers: int = 4) -> list[dict[str, Any]]:
    def one(row: dict[str, str]) -> dict[str, Any]:
        fields = {k: v for k, v in row.items() if k != "period"}
        found: dict[str, Any] = dict(row)
        try:
            found["usd"] = round(float(sender("metadata.get_cost", fields, key)), 4)
            found["bytes"] = int(sender("metadata.get_billable_size", fields, key))
            found["records"] = int(sender("metadata.get_record_count", fields, key))
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                raise SystemExit("Databento refused the key") from None
            found["error"] = f"HTTP {error.code}"
        except (OSError, ValueError, TypeError) as error:
            found["error"] = type(error).__name__
        return found

    with ThreadPoolExecutor(workers) as pool:
        return list(pool.map(one, rows))


def available(key: str, sender: Send = send) -> dict[str, Any]:
    """From when to when each schema exists, days of the authorized periods with a problem, and the list prices."""
    out: dict[str, Any] = {}
    for name, call, fields in (
        ("range", "metadata.get_dataset_range", {}), ("prices", "metadata.list_unit_prices", {}),
        *((f"days {a} to {b}", "metadata.get_dataset_condition", {"start_date": a, "end_date": b})
          for a, b in (("2019-01-01", "2020-12-31"), ("2024-01-01", "2025-09-24"))),
    ):  # fmt: skip
        try:
            found = sender(call, {"dataset": DATASET, **fields}, key)
            if name.startswith("days "):
                found = {"days": len(found), "not_available": [d for d in found if d.get("condition") != "available"]}
            out[name] = found
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                raise SystemExit("Databento refused the key") from None
            out[name] = {"error": f"HTTP {error.code}"}
        except (OSError, ValueError, TypeError, AttributeError) as error:
            out[name] = {"error": type(error).__name__}
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Price of COMEX gold data (metadata only, cannot buy)")
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--schema", action="append", choices=SCHEMAS, help="only this one; may be repeated (default: all four)")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    rows = plan(tuple(args.schema or SCHEMAS))
    if args.key_file is None:
        print(json.dumps({"sent": False, "plan": rows}, indent=1))
        return 0
    key = read_key(args.key_file)
    exists, found = available(key), ask(rows, key)
    report = {"sent": True, "asked_at": datetime.now(UTC).isoformat(timespec="seconds"), "bought": False, "available": exists, "rows": found}
    text = json.dumps(report, indent=1)
    if args.out:
        args.out.write_text(text + "\n")
    print(text)
    return 1 if any("error" in r for r in [*found, *exists.values()]) else 0


if __name__ == "__main__":
    sys.exit(main())
