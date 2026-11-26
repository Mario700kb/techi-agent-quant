"""Trading modes at the analysis / strategy layer (TECHI EA protocol v1, section 8).

* ``AI_FUSION``: the existing Python pipeline (analysis -> Fusion -> risk -> ``signal_paper``). It
  never runs in the EA and is unchanged by this module.
* ``STRATEGY_ONLY`` and ``HYBRID``: EA-side modes of an assignment / manifest (``trading_mode``;
  the bridge branch implements them). This module is the backend's own copy of the two rules that
  must hold whatever the EA does:

  1. **HYBRID needs a fresh, valid context.** ``hybrid_entry_check`` refuses an entry with the EA's
     codes (``ai_context_missing``, ``ai_context_expired``, ``ai_context_direction``,
     ``ai_context_invalidated``, ``ai_context_state``) plus ``ai_context_invalid`` (the body fails
     ``context.validate``) and ``ai_context_symbol``. WATCH and HOLD never pass.
  2. **Qualification is per mode.** A result counts only toward the qualification of the mode it
     was produced in: HYBRID results never qualify a version for STRATEGY_ONLY (and vice versa);
     AI_FUSION PAPER results qualify no strategy version; a result without a known mode counts for
     nothing (``qualification_split``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from maq_api.scheduling import context as ctx


class TradingMode(StrEnum):
    AI_FUSION = "AI_FUSION"
    STRATEGY_ONLY = "STRATEGY_ONLY"
    HYBRID = "HYBRID"


EA_MODES = frozenset({TradingMode.STRATEGY_ONLY, TradingMode.HYBRID})
QUALIFIABLE = frozenset({TradingMode.STRATEGY_ONLY, TradingMode.HYBRID})


def hybrid_entry_check(body: Mapping[str, Any] | None, *, symbol: str, side: str, now: datetime,
                       price: float | None = None) -> str | None:  # fmt: skip
    """None when a HYBRID rule-based entry on ``side`` (buy/sell) may proceed, else the code."""
    if body is None:
        return "ai_context_missing"
    if ctx.validate(body, signed=True):
        return "ai_context_invalid"
    if body["symbol"] != symbol:
        return "ai_context_symbol"
    if not ctx.is_live(body, now):
        return "ai_context_expired"
    if body["state"] != "ACTIONABLE":
        return "ai_context_state"
    if side not in body["allowed_directions"]:
        return "ai_context_direction"
    if price is not None:
        inv = body["invalidation"]
        if (inv["price_above"] is not None and price >= inv["price_above"]) or (
            inv["price_below"] is not None and price <= inv["price_below"]
        ):
            return "ai_context_invalidated"
    return None


def mode_of(row: Mapping[str, Any]) -> TradingMode | None:
    value = row.get("trading_mode")
    try:
        return TradingMode(str(value)) if value is not None else None
    except ValueError:
        return None


@dataclass
class QualificationSplit:
    by_mode: dict[TradingMode, list[Mapping[str, Any]]] = field(default_factory=dict)
    excluded: list[tuple[Mapping[str, Any], str]] = field(default_factory=list)

    def for_mode(self, mode: TradingMode) -> list[Mapping[str, Any]]:
        return list(self.by_mode.get(mode, []))


def qualification_split(
    rows: Iterable[Mapping[str, Any]], *, version_id: str
) -> QualificationSplit:
    """Results of ``version_id`` grouped by the mode that produced them. Only STRATEGY_ONLY and
    HYBRID results are qualifiable, each for its own mode only."""
    out = QualificationSplit()
    for row in rows:
        if row.get("version_id") != version_id:
            out.excluded.append((row, "other_version"))
            continue
        mode = mode_of(row)
        if mode is None:
            out.excluded.append((row, "trading_mode_unknown"))
        elif mode not in QUALIFIABLE:
            out.excluded.append((row, "ai_fusion_never_qualifies_a_strategy"))
        else:
            out.by_mode.setdefault(mode, []).append(row)
    return out


def counts_toward(row: Mapping[str, Any], target: TradingMode) -> bool:
    """True only when ``row`` was produced in ``target`` (an EA mode)."""
    return target in QUALIFIABLE and mode_of(row) is target
