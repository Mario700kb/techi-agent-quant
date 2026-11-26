"""Price distance, points and pips (XAUUSD and every MT5 symbol of the analysis path).

Conventions (one source of truth: ``services.stops.pip_size``, used by the analysis snapshot, the
PAPER sizer and ``risk/position_sizer.py``):

* **point** = the symbol's ``point`` (MT5 ``SYMBOL_POINT``). XAUUSD on the DEMO servers: digits 2,
  point **0.01**.
* **pip (TECHI)** = 10 points on 3/5-digit symbols (EURUSD 0.0001, USDJPY 0.01), otherwise **one
  point**. XAUUSD: **1 pip = 0.01 = 1 point**, so ``stop_loss_pips: 667`` means 6.67 in price.
* Not used here: the retail-gold habit "1 pip = 0.10" (10 points). A model that writes pips in
  that convention is off by a factor 10; ``plausible_stop`` flags such values against the ATR.

All conversions go through ``Decimal`` so that 6.67 / 0.01 is exactly 667, never 666.999...
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal

from maq_api.services.stops import pip_size

XAUUSD_POINT = 0.01
XAUUSD_DIGITS = 2
# A stop below 0.05 ATR or above 20 ATR is not a plausible XAUUSD stop: the unit is probably wrong.
MIN_PLAUSIBLE_ATR, MAX_PLAUSIBLE_ATR = 0.05, 20.0


def _d(value: float) -> Decimal:
    return Decimal(repr(float(value)))


@dataclass(frozen=True)
class Units:
    digits: int
    point: float

    def __post_init__(self) -> None:
        if not self.point > 0:
            raise ValueError("point must be positive")
        if self.digits < 0:
            raise ValueError("digits must be >= 0")

    @property
    def pip(self) -> float:
        return pip_size(self.digits, self.point)

    @property
    def points_per_pip(self) -> int:
        return int((_d(self.pip) / _d(self.point)).to_integral_value(ROUND_HALF_EVEN))

    def price_to_points(self, distance: float) -> int:
        """A price distance in whole points (half-even; a price is always on the point grid)."""
        return int((_d(abs(distance)) / _d(self.point)).to_integral_value(ROUND_HALF_EVEN))

    def points_to_price(self, points: float) -> float:
        return float((_d(points) * _d(self.point)).quantize(_d(self.point)))

    def pips_to_price(self, pips: float) -> float:
        return float((_d(pips) * _d(self.pip)).quantize(_d(self.point)))

    def price_to_pips(self, distance: float) -> float:
        return float(_d(abs(distance)) / _d(self.pip))

    def round_price(self, price: float) -> float:
        return float(_d(price).quantize(_d(self.point), ROUND_HALF_EVEN))


XAUUSD = Units(XAUUSD_DIGITS, XAUUSD_POINT)


def plausible_stop(stop_pips: float, units: Units, atr_price: float | None) -> str | None:
    """None when ``stop_pips`` (TECHI pips) is a plausible stop for the ATR, else the reason."""
    if not stop_pips or stop_pips <= 0:
        return "no stop distance"
    if atr_price is None or atr_price <= 0:
        return None  # nothing to compare with: not judged
    ratio = units.pips_to_price(stop_pips) / atr_price
    if ratio < MIN_PLAUSIBLE_ATR:
        return f"stop {stop_pips:g} pips is {ratio:.3f} ATR: below {MIN_PLAUSIBLE_ATR} ATR (unit?)"
    if ratio > MAX_PLAUSIBLE_ATR:
        return (
            f"stop {stop_pips:g} pips is {ratio:.1f} ATR: above {MAX_PLAUSIBLE_ATR:g} ATR (unit?)"
        )
    return None
