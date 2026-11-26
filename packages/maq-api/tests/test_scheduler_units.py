"""XAUUSD price / point / pip conversions (v03.5.0; scheduling.units)."""

from __future__ import annotations

import pytest

from maq_api.scheduling.units import XAUUSD, Units, plausible_stop
from maq_api.services.stops import pip_size, stop_units


def test_xauusd_point_and_the_techi_pip_are_both_one_cent() -> None:
    assert XAUUSD.point == 0.01 and XAUUSD.digits == 2
    assert XAUUSD.pip == 0.01 and XAUUSD.points_per_pip == 1
    assert pip_size(2, 0.01) == 0.01  # one source of truth with the analysis snapshot


@pytest.mark.parametrize(
    ("distance", "points"),
    [(6.67, 667), (0.01, 1), (1.0, 100), (13.0, 1300), (0.1, 10), (2.35, 235), (0.29, 29)],
)
def test_price_distance_to_points_is_exact(distance: float, points: int) -> None:
    assert XAUUSD.price_to_points(distance) == points
    assert XAUUSD.points_to_price(points) == pytest.approx(distance, abs=1e-12)
    assert XAUUSD.price_to_points(-distance) == points  # a distance has no sign


def test_pips_to_price_for_xauusd_matches_the_model_example() -> None:
    # A production answer (2026-11-26): "A valid stop would need to be at least 667 pips (6.67)".
    assert XAUUSD.pips_to_price(667) == 6.67
    assert XAUUSD.price_to_pips(6.67) == pytest.approx(667)
    # The retail "1 pip = 0.10" convention is NOT used: 66.7 such pips would be 0.67 here.
    assert XAUUSD.pips_to_price(66.7) == 0.67


def test_five_digit_symbols_keep_ten_points_per_pip() -> None:
    eurusd = Units(5, 0.00001)
    assert eurusd.pip == pytest.approx(0.0001) and eurusd.points_per_pip == 10
    assert eurusd.price_to_points(0.0012) == 120
    assert eurusd.pips_to_price(12) == pytest.approx(0.0012)


def test_snapshot_stop_units_describe_the_same_convention() -> None:
    rates = [
        {"high": 3580 + i * 0.5, "low": 3570 + i * 0.5, "close": 3575 + i * 0.5} for i in range(20)
    ]
    units = stop_units(2, 0.01, 3571.60, 3571.75, rates)
    assert units["pip_size"] == 0.01
    assert units["spread_pips"] == 15.0  # 0.15 in price = 15 points = 15 pips
    assert XAUUSD.price_to_points(units["spread_price"]) == 15


def test_rounding_keeps_prices_on_the_point_grid() -> None:
    assert XAUUSD.round_price(3571.6749999) == 3571.67
    assert XAUUSD.round_price(3571.675) == 3571.68  # half-even on the point grid
    with pytest.raises(ValueError):
        Units(2, 0.0)


def test_a_stop_in_the_wrong_unit_is_flagged_against_the_atr() -> None:
    atr = 4.0  # XAUUSD M15 ATR(14) in price
    assert plausible_stop(600, XAUUSD, atr) is None  # 6.00 = 1.5 ATR
    assert "below" in str(plausible_stop(15, XAUUSD, atr))  # 0.15 = 0.04 ATR: "0.10 pips"?
    assert "above" in str(plausible_stop(10_000, XAUUSD, atr))  # 100.00 = 25 ATR
    assert plausible_stop(0, XAUUSD, atr) == "no stop distance"
    assert plausible_stop(600, XAUUSD, None) is None  # nothing to compare with
