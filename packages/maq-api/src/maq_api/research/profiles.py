"""OD-16 (operator decision 2026-12-02, option B; G3 unchanged): RESEARCH vs DEPLOYMENT_PARITY.

Two named, separate measurements of the same trade path. Neither changes G3 or a live limit.

* ``RESEARCH``: isolated simulation only. The latch is RECORD-ONLY: the path runs on (uncapped) and every risk
  threshold breach is recorded with its time and trade. Uncapped results alone are never promotion-eligible and never
  reach a broker. A research run is uncapped only when its experiment declares the profile explicitly.
* ``DEPLOYMENT_PARITY``: the live semantics replayed: the equity drawdown latch fires at its limit from the
  account-wide peak and every later trade is NOT TAKEN (no reset inside the path: the reset is an operator start). The
  research G3 gate keeps its frozen threshold (``protocol.GATES['max_drawdown']``).

Granularity: research evidence gives closed-trade equity (the Docker engine and the trade list); intrabar and open
profit are not observed, so a parity replay on it is labelled ``closed_trade`` (a lower bound on the live drawdown).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Final, Literal

Profile = Literal["RESEARCH", "DEPLOYMENT_PARITY"]
PROFILES: Final = ("RESEARCH", "DEPLOYMENT_PARITY")
#: Frozen copies of the existing limits (never configurable here; a change is a reviewed commit).
PARITY_LIMITS: Final = {
    "latch_drawdown_fraction": 0.03,  # the live equity latch (TechiDemoRiskLimits, OD-16 option A semantics)
    "g3_max_drawdown_fraction": 0.10,  # research_engine.protocol.GATES["max_drawdown"] (G3, unchanged)
    "daily_loss_fraction": 0.02,  # a day losing more than this of its starting equity is a breach
}
DEFAULT_BALANCE: Final = 10_000.0  # the research engine's default balance; named in every replay
NOTICE: Final = (
    "RESEARCH results are diagnostics: uncapped, never promotion-eligible and never executed; DEPLOYMENT_PARITY "
    "replays the live latch on closed-trade equity (a lower bound on the live drawdown)"
)


def replay(
    trades: Sequence[dict[str, Any]], profile: Profile, *, balance: float = DEFAULT_BALANCE
) -> dict[str, Any]:
    """``trades``: ordered by exit, each with ``net`` and ``exit`` (datetime) and an optional ``trade_id``."""
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile}")
    equity = peak = balance
    day, day_start = None, balance
    breaches: list[dict[str, Any]] = []
    seen: set[str] = set()
    taken, latch = 0, None
    max_dd = 0.0
    for i, t in enumerate(trades):
        when = t["exit"]
        if day != when.date():
            day, day_start = when.date(), equity
        equity += float(t["net"])
        peak = max(peak, equity)
        dd = (peak - equity) / peak if peak > 0 else 0.0
        max_dd = max(max_dd, dd)
        taken += 1
        for code, limit, value in (
            ("latch_drawdown", PARITY_LIMITS["latch_drawdown_fraction"], dd),
            ("g3_drawdown", PARITY_LIMITS["g3_max_drawdown_fraction"], dd),
            (
                "daily_loss",
                PARITY_LIMITS["daily_loss_fraction"],
                (day_start - equity) / day_start if day_start else 0,
            ),
        ):
            key = f"{code}:{when.date()}" if code == "daily_loss" else code
            if value >= limit and key not in seen:
                seen.add(key)
                breaches.append({"code": code, "limit": limit, "value": round(value, 6), "trade_index": i,
                                 "at": when.isoformat()})  # fmt: skip
        if profile == "DEPLOYMENT_PARITY" and dd >= PARITY_LIMITS["latch_drawdown_fraction"]:
            latch = {
                "fired": True,
                "trade_index": i,
                "at": when.isoformat(),
                "drawdown": round(dd, 6),
            }
            break
    return {
        "profile": profile, "balance": balance, "balance_basis": "research engine default balance",
        "granularity": "closed_trade", "limits": PARITY_LIMITS, "trades_total": len(trades), "trades_taken": taken,
        "trades_not_taken": len(trades) - taken, "net_taken": round(equity - balance, 6),
        "max_drawdown_fraction": round(max_dd, 6),
        "latch": latch or {"fired": False},
        "breaches": breaches if profile == "RESEARCH" else [b for b in breaches if b["trade_index"] <= taken - 1],
        "promotion_eligible": False, "executes": False,
    }  # fmt: skip


def both(trades: Sequence[dict[str, Any]], *, balance: float = DEFAULT_BALANCE) -> dict[str, Any]:
    return {"RESEARCH": replay(trades, "RESEARCH", balance=balance),
            "DEPLOYMENT_PARITY": replay(trades, "DEPLOYMENT_PARITY", balance=balance), "notice": NOTICE}  # fmt: skip


def evidence_profile(source: str) -> Profile:
    """The profile an evidence record was PRODUCED under: neither the Docker engine nor a native tester run applies the
    deployment latch inside its own path, so both are RESEARCH artifacts; parity exists only as the replay above."""
    return "RESEARCH"
