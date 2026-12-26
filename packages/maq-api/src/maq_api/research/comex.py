"""COMEX gold futures (Databento ``GLBX.MDP3``, GC): the file format, who may use the data for what, and which periods.

``GRANTS`` is one reviewed constant, never a setting: each use is allowed only with the reference of written terms or a written
confirmation. Open since 2026-12-27: research with fixed rules on our own computer (``LICENCE``). Closed: machine learning, any hosted
model (also for derived figures) and live use. Every purchase needs the operator's approval of its own. Synthetic data pass every gate.

The cost of a period is asked with ``tools/research/databento_cost.py`` (metadata only; it cannot buy).
"""

from __future__ import annotations

import csv
from collections.abc import Iterable, Iterator, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from maq_api.features.orderflow import Trade, expiry_key
from maq_api.intelligence.counterfactual import DataGateClosed, check_data_access
from maq_api.research import spans

FORMAT: Final = "techi-comex-trades/1"
DATASET: Final = "GLBX.MDP3"
#: Databento's own words, read 2026-12-27; the operator approved the local use on this basis the same day. The rights end with the
#: account (9.3), and 1.5(e) forbids "any purpose prohibited by the relevant Third-Party Provider": CME names AI and machine learning
LICENCE: Final = ('Databento, market data licensing FAQ 1.1: "You do NOT need a license to access historical (T+1) data"; '
                  'User Agreement 1.1: "solely for its internal business purposes"; operator 2026-12-27')
#: the uses the operator asked about; the value is the reference of the written terms, None = not confirmed
GRANTS: Final[dict[str, str | None]] = {
    "internal_backtest": LICENCE, "local_storage": LICENCE, "machine_learning": None, "derived_figures": None,
    "hosted_ai": None, "automated_trading": None,
}  # fmt: skip
#: the operator's periods (2026-12-26); each window must also pass the span register (``check_data_access``)
PERIODS: Final = ((datetime(2019, 1, 1, tzinfo=UTC), datetime(2021, 1, 1, tzinfo=UTC)),
                  (datetime(2024, 1, 1, tzinfo=UTC), datetime(2026, 1, 1, tzinfo=UTC)))  # fmt: skip
FIELDS: Final = ("ts_recv", "ts_event", "action", "side", "price", "size", "flags", "sequence", "symbol")
SIDES: Final = {"B": 1, "A": -1, "N": 0}  # of the AGGRESSOR: A = a seller hit the bid
BAD_TS_RECV: Final = 8
MAYBE_BAD_BOOK: Final = 4
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
#: a delivery delay to assume before one is measured: the historical files hold the capture time, not our arrival
ASSUMED_DELAY: Final = timedelta(seconds=2)


class ComexClosed(DataGateClosed):
    """No written confirmation covers this use, or the period is not the operator's."""


def require(use: str, *, source: str) -> str | None:
    """The reference that allows ``use``. Synthetic data need none; an unknown use is refused."""
    if use not in GRANTS:
        raise ComexClosed(f"unknown use {use!r}")
    if source == "synthetic":
        return None
    if (reference := GRANTS[use]) is None:
        raise ComexClosed(f"{use}: no written confirmation of Databento / CME is recorded")
    return reference


def check_window(start: datetime, end: datetime, *, source: str, authorization_ref: str | None = None) -> None:
    """Before a row is read: the licence, the operator's periods, the span register and the protected window. Synthetic data need no
    licence but keep to the same dates: "synthetic" is only the caller's word."""
    require("internal_backtest", source=source)
    require("local_storage", source=source)
    if not any(a <= start < end <= b for a, b in PERIODS):
        raise ComexClosed(f"{start.isoformat()} .. {end.isoformat()} is not one of the authorized periods")
    check_data_access(source=source, instrument="XAUUSD (GC)", start=start, end=end, authorization_ref=authorization_ref)
    if (found := spans.classify(start, end)["span_class"]) != "D":  # 2025-09-25 on was used up by the factory: it can only veto
        raise ComexClosed(f"{start.isoformat()} .. {end.isoformat()} is class {found}: a new measurement needs development data")


def _time(text: str) -> datetime:
    """Nanoseconds since 1970 (batch files) or ISO 8601 (the client's ``to_csv``); cut to microseconds."""
    if text.isdigit():
        return _EPOCH + timedelta(microseconds=int(text) // 1000)
    whole, _, fraction = text.replace("Z", "+00:00").partition(".")
    if fraction:
        digits, sign, zone = fraction.partition("+")
        whole = f"{whole}.{digits[:6].ljust(6, '0')}{sign}{zone}"
    parsed = datetime.fromisoformat(whole)
    if parsed.tzinfo is None:
        raise ValueError(f"a time without a zone: {text!r}")
    return parsed.astimezone(UTC)


def _price(text: str) -> float:
    return int(text) / 1e9 if text.lstrip("-").isdigit() else float(text)


def parse(lines: Iterable[str], *, source: str, start: datetime, end: datetime, authorization_ref: str | None = None,
          skipped: dict[str, int] | None = None, names: Mapping[str, str] | None = None) -> Iterator[Trade]:  # fmt: skip
    """The trades of a CSV of schema ``trades``, ``tbbo`` or ``mbp-1``. ``names``: instrument id -> contract, for a file that was asked
    for by a continuous symbol and does not name its contracts (the vendor's free symbology gives them). The window is that of the vendor's files: the time of capture. A row
    outside it refuses the whole file: a file that is not what it says is not read. ``skipped`` counts the rows left out: spreads, rows
    that are no trade, unreliable times, names that are no contract (a continuous symbol such as ``GC.v.0``)."""
    check_window(start, end, source=source, authorization_ref=authorization_ref)
    left = skipped if skipped is not None else {}
    reader = csv.DictReader(lines)
    missing = [f for f in FIELDS if f not in (reader.fieldnames or [])]
    if missing:
        raise ValueError(f"not a trades file: {', '.join(missing)} missing")

    def leave(reason: str) -> None:
        left[reason] = left.get(reason, 0) + 1

    for row in reader:
        symbol = row["symbol"] if names is None else names.get(row["instrument_id"], "")
        at, received = _time(row["ts_event"]), _time(row["ts_recv"])
        if not start <= received < end or at >= end:
            raise ComexClosed(f"a trade outside the declared window ({received.date()}): nothing of the file may be used")
        flags = int(row["flags"])
        if row["action"] != "T" or row["side"] not in SIDES or not row["price"]:
            leave("not_a_trade")
        elif "-" in symbol or " " in symbol or ":" in symbol:
            leave("spread")
        elif flags & (BAD_TS_RECV | MAYBE_BAD_BOOK):
            leave("unreliable")
        elif at < start:  # matched just before the window, captured in it
            leave("before_the_window")
        elif expiry_key(symbol, at.date()) is None:
            leave("not_a_contract")
        else:
            yield Trade(at, received, symbol, SIDES[row["side"]], round(_price(row["price"]), 6),
                        int(row["size"]), int(row["sequence"]))  # fmt: skip


def context_item(found: dict[str, Any], *, source: str) -> dict[str, Any]:
    """The form a view would have in ``market_context`` for the agents. A hosted model is a third party: its own permission."""
    require("derived_figures", source=source)
    require("hosted_ai", source=source)
    keys = ("status", "reason", "as_of", "window_minutes", "imbalance", "session_net_volume", "absorption", "exhaustion", "divergence")
    return {"source": f"COMEX GC trades ({DATASET}), derived figures only", **{k: found[k] for k in keys if k in found}}


def status() -> dict[str, Any]:
    return {"format": FORMAT, "dataset": DATASET, "real_data": "none", "grants": dict(GRANTS),
            "periods": [[a.date().isoformat(), b.date().isoformat()] for a, b in PERIODS]}  # fmt: skip
