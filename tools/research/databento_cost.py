"""What GC data of Databento would cost. Metadata only: this command cannot buy or download (``CALLS`` is all it may call).

    python tools/research/databento_cost.py                      the plan, nothing is sent
    python tools/research/databento_cost.py --key-file FILE      asks the price of every line of the plan

The key is read from a file that only its owner can read. It is never an argument, never printed and never stored in a result.
"""

from __future__ import annotations

import argparse
import base64
import json
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

BASE: Final = "https://hist.databento.com/v0/"
CALLS: Final = ("metadata.get_cost", "metadata.get_billable_size", "metadata.get_record_count")
DATASET: Final = "GLBX.MDP3"
#: start inclusive, end exclusive (UTC). The last period of the operator is also priced up to the end of our development data
PERIODS: Final = (
    ("one day", "2024-06-04", "2024-06-05"), ("one week", "2024-06-03", "2024-06-08"), ("one month", "2024-06-01", "2024-07-01"),
    ("2019-2020", "2019-01-01", "2021-01-01"), ("2024-2025", "2024-01-01", "2026-01-01"),
    ("2024 to 2025-09-25 (development data only)", "2024-01-01", "2025-09-25"),
)  # fmt: skip
#: every contract and spread. Not the continuous ``GC.v.0``: our reader needs the name of the contract
SYMBOLS: Final = (("GC.FUT", "parent"),)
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
    request = urllib.request.Request(BASE + call,  # noqa: S310 - the fixed https address above
                                     data=urllib.parse.urlencode({**fields, "stype_out": "instrument_id"}).encode(),
                                     headers={"Authorization": "Basic " + base64.b64encode(f"{key}:".encode()).decode()})  # fmt: skip
    with urllib.request.build_opener(_NoRedirect).open(request, timeout=100) as answer:
        return json.load(answer)


def ask(rows: list[dict[str, str]], key: str, sender: Send = send, pause: float = 0.2) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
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
        out.append(found)
        time.sleep(pause)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Price of COMEX gold data (metadata only, cannot buy)")
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--tbbo", action="store_true", help="also price trades with the quote before each of them")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    rows = plan(("trades", "tbbo") if args.tbbo else ("trades",))
    if args.key_file is None:
        print(json.dumps({"sent": False, "plan": rows}, indent=1))
        return 0
    found = ask(rows, read_key(args.key_file))
    report = {"sent": True, "asked_at": datetime.now(UTC).isoformat(timespec="seconds"), "bought": False, "rows": found}
    text = json.dumps(report, indent=1)
    if args.out:
        args.out.write_text(text + "\n")
    print(text)
    return 1 if any("error" in r for r in found) else 0


if __name__ == "__main__":
    sys.exit(main())
