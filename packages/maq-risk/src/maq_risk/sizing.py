"""Volume rounding and margin checks shared by every sizing path (v03.4.8).

Every place that turns a risk budget into lots uses these helpers: the legacy MT5 executor
(``execution/mt5_executor.py``), the API PAPER ledger (``maq_api.services.signal_paper``), the
legacy validation paper trader, the trading-department lot tool and the engine pipeline. The
risk kernel's grid (``SymbolSpec.floor_volume``) uses the same integer-step floor from
``maq_core.domain``.

Volume rules:

1. A size is never increased: not to the broker's minimum volume, not to the next step.
2. The size is rounded DOWN onto the ``volume_step`` grid by counting whole steps in decimal
   arithmetic (``maq_core.domain.floor_steps``). A float artefact within ``STEP_TOLERANCE``
   (10^-9 of one step) of a grid point counts as that point, so ``0.07000000001`` and
   ``0.06999999999999999`` are both 0.07 lot; ``0.0699999`` is 0.06.
3. ``volume_max`` (floored onto the grid) caps the size.
4. A result below ``volume_min`` is rejected (``volume_below_minimum``): no position.
5. A symbol specification without a usable grid (missing, zero, negative, NaN or infinite
   ``volume_min`` / ``volume_step`` / ``volume_max``, or ``volume_min > volume_max``) is
   rejected (``invalid_symbol_spec``): the grid is never guessed.

Margin rules (``check_margin``): the margin a new position needs must fit the free margin left
after every open position, and (when a usage limit is configured) the margin in use after the
trade must stay within that share of the equity. A required margin that cannot be computed, or
account data that are missing or stale, reject the trade. The stop loss is never moved to make
a trade fit: only the size can shrink, and only before these checks.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from maq_core.domain import STEP_TOLERANCE, floor_steps, floor_to_step

__all__ = [
    "MARGIN_EPSILON",
    "STEP_TOLERANCE",
    "RefusalCode",
    "SizingRefused",
    "VolumeGrid",
    "check_margin",
    "contract_margin",
    "floor_steps",
    "floor_to_step",
    "positive_field",
    "risk_volume",
]

#: Money noise only (cents are 1e-2): never a tolerance above the free margin.
MARGIN_EPSILON: Final = 1e-9
STEP_TOLERANCE_FLOAT: Final = float(STEP_TOLERANCE)


class RefusalCode(StrEnum):
    """Machine-readable reasons a size or margin check refuses a position."""

    INVALID_SYMBOL_SPEC = "invalid_symbol_spec"
    INVALID_VOLUME = "invalid_volume"
    VOLUME_BELOW_MINIMUM = "volume_below_minimum"
    INSUFFICIENT_MARGIN = "insufficient_margin"
    MARGIN_USAGE_LIMIT = "margin_usage_limit"
    MARGIN_UNAVAILABLE = "margin_unavailable"
    MARGIN_MODEL_UNSUPPORTED = "margin_model_unsupported"
    ACCOUNT_DATA_UNAVAILABLE = "account_data_unavailable"
    ACCOUNT_DATA_STALE = "account_data_stale"


class SizingRefused(ValueError):
    """A position that must not be opened; ``code`` says why, ``detail`` gives the numbers."""

    def __init__(self, code: RefusalCode, detail: str) -> None:
        super().__init__(f"{code.value}: {detail}")
        self.code = code
        self.detail = detail


def positive_field(spec: Mapping[str, Any], name: str, *, label: str | None = None) -> float:
    """``spec[name]`` as a finite positive float, else ``invalid_symbol_spec`` (never a default)."""
    raw = spec.get(name)
    shown = label or name
    if raw is None:
        raise SizingRefused(RefusalCode.INVALID_SYMBOL_SPEC, f"{shown} is missing")
    if isinstance(raw, bool):
        raise SizingRefused(RefusalCode.INVALID_SYMBOL_SPEC, f"{shown} is not a number")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise SizingRefused(RefusalCode.INVALID_SYMBOL_SPEC, f"{shown} is not a number") from None
    if not math.isfinite(value) or value <= 0:
        raise SizingRefused(
            RefusalCode.INVALID_SYMBOL_SPEC, f"{shown} must be a positive number, got {raw!r}"
        )
    return value


@dataclass(frozen=True)
class VolumeGrid:
    """The broker's volume grid of one symbol: ``[volume_min, volume_max]`` in ``volume_step``."""

    volume_min: float
    volume_step: float
    volume_max: float

    def __post_init__(self) -> None:
        for name in ("volume_min", "volume_step", "volume_max"):
            value = getattr(self, name)
            if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
                raise SizingRefused(
                    RefusalCode.INVALID_SYMBOL_SPEC, f"{name} must be a positive number"
                )
        if self.volume_min > self.volume_max:
            raise SizingRefused(
                RefusalCode.INVALID_SYMBOL_SPEC,
                f"volume_min {self.volume_min:g} is above volume_max {self.volume_max:g}",
            )
        if self.upper < self.volume_min - self.volume_step * STEP_TOLERANCE_FLOAT:
            raise SizingRefused(
                RefusalCode.INVALID_SYMBOL_SPEC,
                f"no volume on the {self.volume_step:g} grid between volume_min "
                f"{self.volume_min:g} and volume_max {self.volume_max:g}",
            )

    @classmethod
    def from_spec(
        cls,
        spec: Mapping[str, Any],
        *,
        min_key: str = "volume_min",
        step_key: str = "volume_step",
        max_key: str = "volume_max",
    ) -> VolumeGrid:
        """Read the grid from a symbol specification; missing or bad fields are refused."""
        return cls(
            volume_min=positive_field(spec, min_key, label="volume_min"),
            volume_step=positive_field(spec, step_key, label="volume_step"),
            volume_max=positive_field(spec, max_key, label="volume_max"),
        )

    @property
    def upper(self) -> float:
        """The largest volume on the grid not above ``volume_max``."""
        return floor_to_step(self.volume_max, self.volume_step)

    def below_minimum(self, lots: float) -> bool:
        """Whether ``lots`` (already on the grid) is below ``volume_min``, float noise aside."""
        return lots <= 0 or lots < self.volume_min - self.volume_step * STEP_TOLERANCE_FLOAT

    def floor(self, volume: float) -> float:
        """``volume`` rounded down onto the grid and capped at ``volume_max``.

        Raises ``SizingRefused``: ``invalid_volume`` for a non-finite or non-positive input,
        ``volume_below_minimum`` when the rounded size is below ``volume_min`` (the size is
        never raised to the minimum).
        """
        if isinstance(volume, bool) or not math.isfinite(volume) or volume <= 0:
            raise SizingRefused(RefusalCode.INVALID_VOLUME, f"cannot size {volume!r} lots")
        lots = min(floor_to_step(volume, self.volume_step), self.upper)
        if self.below_minimum(lots):
            raise SizingRefused(
                RefusalCode.VOLUME_BELOW_MINIMUM,
                f"the risk-sized volume {volume:.6g} rounds down to {lots:g}, below the "
                f"broker minimum {self.volume_min:g} (step {self.volume_step:g})",
            )
        return lots


def risk_volume(budget: float, loss_per_lot: float, grid: VolumeGrid) -> float:
    """Lots whose loss at the stop stays within ``budget``, rounded down onto ``grid``.

    ``loss_per_lot`` is the money one lot loses at the stop (costs included). The size is
    ``floor(budget / loss_per_lot)`` on the grid; below the minimum lot it is refused.
    """
    for name, value in (("budget", budget), ("loss_per_lot", loss_per_lot)):
        if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
            raise SizingRefused(
                RefusalCode.INVALID_VOLUME, f"{name} must be positive, got {value!r}"
            )
    return grid.floor(budget / loss_per_lot)


def contract_margin(
    *,
    volume: float,
    price: float,
    contract_size: float,
    leverage: float,
    margin_rate: float = 1.0,
    price_in_account_currency: bool = True,
) -> float:
    """Initial margin in the account currency, MT5's Forex / CFD-leverage formula.

    ``volume x contract_size x price x margin_rate / leverage`` when the symbol's profit
    currency is the account currency (XAUUSD on a USD account: 0.01 lot = 1 oz, so one
    minimum lot at 4,000 needs 4,000 / leverage). When only the base currency is the account
    currency (USDJPY on a USD account) the price drops out: ``volume x contract_size x
    margin_rate / leverage``. Anything else needs a conversion rate and is not modelled.
    """
    for name, value in (("volume", volume), ("price", price), ("contract_size", contract_size),
                        ("leverage", leverage), ("margin_rate", margin_rate)):  # fmt: skip
        if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
            raise SizingRefused(
                RefusalCode.INVALID_SYMBOL_SPEC
                if name in ("contract_size", "margin_rate")
                else RefusalCode.ACCOUNT_DATA_UNAVAILABLE
                if name == "leverage"
                else RefusalCode.INVALID_VOLUME,
                f"{name} must be a positive number for the margin, got {value!r}",
            )
    units = volume * contract_size * margin_rate / leverage
    return units * price if price_in_account_currency else units


def check_margin(
    required: float | None,
    *,
    free_margin: float | None,
    equity: float | None = None,
    used_margin: float = 0.0,
    max_usage: float | None = None,
) -> None:
    """Refuse a position whose margin does not fit; returns None when it does.

    ``required`` is the new position's initial margin (None: it could not be computed),
    ``free_margin`` what is left after every open position, ``used_margin`` the margin those
    positions hold. With ``max_usage`` the margin in use after the trade must also stay within
    ``max_usage x equity``. Every missing or invalid number refuses (fail closed).
    """
    if required is None or not math.isfinite(required) or required < 0:
        raise SizingRefused(
            RefusalCode.MARGIN_UNAVAILABLE, "the margin of the position could not be computed"
        )
    if free_margin is None or not math.isfinite(free_margin):
        raise SizingRefused(RefusalCode.ACCOUNT_DATA_UNAVAILABLE, "no free margin")
    if not math.isfinite(used_margin) or used_margin < 0:
        raise SizingRefused(RefusalCode.ACCOUNT_DATA_UNAVAILABLE, "no used margin")
    if required > free_margin + MARGIN_EPSILON:
        raise SizingRefused(
            RefusalCode.INSUFFICIENT_MARGIN,
            f"the position needs {required:.2f} margin, the free margin is {free_margin:.2f}",
        )
    if max_usage is not None:
        if equity is None or not math.isfinite(equity) or equity <= 0:
            raise SizingRefused(RefusalCode.ACCOUNT_DATA_UNAVAILABLE, "no equity")
        limit = max_usage * equity
        if used_margin + required > limit + MARGIN_EPSILON:
            raise SizingRefused(
                RefusalCode.MARGIN_USAGE_LIMIT,
                f"margin in use would be {used_margin + required:.2f}, above "
                f"{max_usage:.0%} of the equity ({limit:.2f})",
            )
