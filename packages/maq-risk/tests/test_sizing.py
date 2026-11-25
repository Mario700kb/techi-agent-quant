"""v03.4.8: volume rounding and margin checks shared by every sizing path (maq_risk.sizing)."""

from __future__ import annotations

import math
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from maq_risk.sizing import (
    RefusalCode,
    SizingRefused,
    VolumeGrid,
    check_margin,
    contract_margin,
    floor_steps,
    floor_to_step,
    risk_volume,
)

# Realistic XAUUSD grid: 0.01 lot = 1 oz (contract 100), step 0.01.
XAU_GRID = VolumeGrid(volume_min=0.01, volume_step=0.01, volume_max=100.0)
XAU_SPEC: dict[str, Any] = {"volume_min": 0.01, "volume_step": 0.01, "volume_max": 100.0}
PRICE = 4_000.0  # illustrative gold price, USD/oz (not a verified quote)
CONTRACT = 100.0


def refused(code: RefusalCode, fn: Any, *args: Any, **kwargs: Any) -> SizingRefused:
    with pytest.raises(SizingRefused) as caught:
        fn(*args, **kwargs)
    assert caught.value.code is code, caught.value
    return caught.value


class TestFloorToStep:
    @pytest.mark.parametrize(
        ("volume", "expected"),
        [
            (0.07, 0.07),  # exact multiple
            (0.07000000001, 0.07),  # float artefact just above a step
            (0.06999999999999999, 0.07),  # float artefact just below (0.1 - 0.03)
            (0.1 - 0.03, 0.07),
            (0.0699999, 0.06),  # truly below the step: rounds down
            (0.0799999, 0.07),
            (0.0700001, 0.07),  # just above: never up to 0.08
            (0.3, 0.3),  # 0.3 / 0.1 = 2.9999999999999996 in floats
            (0.01, 0.01),
            (0.00999, 0.0),
            (1.0, 1.0),
        ],
    )
    def test_rounds_down_onto_the_grid_without_float_artefacts(
        self, volume: float, expected: float
    ) -> None:
        assert floor_to_step(volume, 0.01 if volume != 0.3 else 0.1) == expected

    def test_counts_whole_steps(self) -> None:
        assert floor_steps(0.07, 0.01) == 7
        assert floor_steps(0.0699999, 0.01) == 6
        assert floor_steps(0.07000000001, 0.01) == 7

    @pytest.mark.parametrize("step", [0.0, -0.01, math.nan, math.inf])
    def test_a_bad_step_is_refused(self, step: float) -> None:
        with pytest.raises(ValueError, match="step"):
            floor_to_step(1.0, step)

    @given(st.floats(min_value=0, max_value=1e5, allow_nan=False),
           st.sampled_from([0.01, 0.1, 1.0, 0.05, 0.001]))  # fmt: skip
    @settings(max_examples=500)
    def test_never_above_the_value_and_always_on_the_grid(self, value: float, step: float) -> None:
        result = floor_to_step(value, step)
        assert result <= value + step * 1e-9 + 1e-12
        assert value - result < step + 1e-9
        assert math.isclose(result / step, round(result / step), abs_tol=1e-6)


class TestVolumeGrid:
    def test_reads_a_valid_spec(self) -> None:
        assert VolumeGrid.from_spec(XAU_SPEC) == XAU_GRID

    @pytest.mark.parametrize(
        ("change", "fragment"),
        [
            ({"volume_step": 0}, "volume_step"),
            ({"volume_step": -0.01}, "volume_step"),
            ({"volume_step": math.nan}, "volume_step"),
            ({"volume_step": None}, "volume_step is missing"),
            ({"volume_min": 0}, "volume_min"),
            ({"volume_min": -0.01}, "volume_min"),
            ({"volume_max": math.inf}, "volume_max"),
            ({"volume_step": "0.01x"}, "not a number"),
            ({"volume_step": True}, "not a number"),
            ({"volume_min": 2.0, "volume_max": 1.0}, "above volume_max"),
            ({"volume_min": 0.5, "volume_max": 0.55, "volume_step": 1.0}, "no volume"),
        ],
    )
    def test_an_invalid_spec_is_refused(self, change: dict[str, Any], fragment: str) -> None:
        error = refused(
            RefusalCode.INVALID_SYMBOL_SPEC, VolumeGrid.from_spec, {**XAU_SPEC, **change}
        )
        assert fragment in error.detail

    @pytest.mark.parametrize("missing", ["volume_min", "volume_step", "volume_max"])
    def test_a_missing_field_is_refused(self, missing: str) -> None:
        spec = {k: v for k, v in XAU_SPEC.items() if k != missing}
        error = refused(RefusalCode.INVALID_SYMBOL_SPEC, VolumeGrid.from_spec, spec)
        assert f"{missing} is missing" in error.detail

    def test_below_the_minimum_is_refused_never_raised(self) -> None:
        error = refused(RefusalCode.VOLUME_BELOW_MINIMUM, XAU_GRID.floor, 0.0042)
        assert "below the broker minimum 0.01" in error.detail
        refused(RefusalCode.VOLUME_BELOW_MINIMUM, XAU_GRID.floor, 0.00999999)

    def test_exactly_the_minimum_is_allowed(self) -> None:
        assert XAU_GRID.floor(0.01) == 0.01
        assert XAU_GRID.floor(0.01 + 1e-15) == 0.01
        assert XAU_GRID.floor(0.019999) == 0.01

    @pytest.mark.parametrize("volume", [0.0, -0.01, math.nan, math.inf])
    def test_an_invalid_volume_is_refused(self, volume: float) -> None:
        refused(RefusalCode.INVALID_VOLUME, XAU_GRID.floor, volume)

    def test_volume_max_caps_on_the_grid(self) -> None:
        grid = VolumeGrid(volume_min=0.1, volume_step=0.1, volume_max=0.35)
        assert grid.floor(5.0) == 0.3  # 0.35 is off the grid: the cap is 0.3, not 0.35
        assert grid.floor(0.3) == 0.3

    def test_a_minimum_off_the_grid_is_respected(self) -> None:
        grid = VolumeGrid(volume_min=0.015, volume_step=0.01, volume_max=10.0)
        refused(RefusalCode.VOLUME_BELOW_MINIMUM, grid.floor, 0.019)  # 0.01 < 0.015
        assert grid.floor(0.02) == 0.02

    @given(volume=st.floats(min_value=1e-6, max_value=1e6, allow_nan=False),
           step=st.sampled_from([0.01, 0.1, 1.0, 0.05]),
           min_steps=st.integers(min_value=1, max_value=10))  # fmt: skip
    @settings(max_examples=500)
    def test_never_increases_and_is_always_tradable(
        self, volume: float, step: float, min_steps: int
    ) -> None:
        grid = VolumeGrid(volume_min=min_steps * step, volume_step=step, volume_max=1000.0)
        try:
            lots = grid.floor(volume)
        except SizingRefused as error:
            assert error.code is RefusalCode.VOLUME_BELOW_MINIMUM
            assert volume < grid.volume_min + step * 1e-9
            return
        assert lots <= volume + step * 1e-9
        assert grid.volume_min - 1e-12 <= lots <= grid.volume_max
        assert math.isclose(lots / step, round(lots / step), abs_tol=1e-6)


#: (capital, stop distance in USD) -> expected lots, or None for a rejection; 1 % risk.
#: Matches FUTURE_ADAPTIVE_CAPITAL_ROADMAP.md section C.2 (XAUUSD, contract 100).
CAPITAL_TABLE = [
    (200.0, 2.00, 0.01),  # exactly one minimum lot: the boundary
    (200.0, 4.72, None),
    (200.0, 6.30, None),
    (200.0, 9.30, None),
    (800.0, 4.72, 0.01),
    (800.0, 6.30, 0.01),
    (800.0, 9.30, None),
    (1_000.0, 4.72, 0.02),
    (1_000.0, 6.30, 0.01),
    (1_000.0, 9.30, 0.01),
    (2_000.0, 4.72, 0.04),
    (2_000.0, 6.30, 0.03),
    (2_000.0, 9.30, 0.02),
    (10_000.0, 4.72, 0.21),
    (10_000.0, 6.30, 0.15),
    (10_000.0, 9.30, 0.10),
]


class TestCapitalTable:
    @pytest.mark.parametrize(("capital", "stop", "expected"), CAPITAL_TABLE)
    def test_risk_sized_volume(self, capital: float, stop: float, expected: float | None) -> None:
        budget, loss_per_lot = capital * 0.01, stop * CONTRACT
        if expected is None:
            refused(RefusalCode.VOLUME_BELOW_MINIMUM, risk_volume, budget, loss_per_lot, XAU_GRID)
            return
        lots = risk_volume(budget, loss_per_lot, XAU_GRID)
        assert lots == expected
        assert lots * loss_per_lot <= budget + 1e-9  # never above the 1 % budget

    @pytest.mark.parametrize(("capital", "stop", "expected"), CAPITAL_TABLE)
    @pytest.mark.parametrize("leverage", [500, 200, 100])
    def test_margin_fits_every_accepted_size(
        self, capital: float, stop: float, expected: float | None, leverage: int
    ) -> None:
        if expected is None:
            return
        margin = contract_margin(volume=expected, price=PRICE, contract_size=CONTRACT,
                                 leverage=leverage)  # fmt: skip
        assert margin == pytest.approx(expected * CONTRACT * PRICE / leverage)
        check_margin(margin, free_margin=capital, equity=capital, max_usage=0.5)

    @pytest.mark.parametrize(("budget", "loss"), [(0.0, 100.0), (2.0, 0.0), (math.nan, 1.0),
                                                  (2.0, -1.0), (2.0, math.inf)])  # fmt: skip
    def test_invalid_inputs_are_refused(self, budget: float, loss: float) -> None:
        refused(RefusalCode.INVALID_VOLUME, risk_volume, budget, loss, XAU_GRID)


class TestMargin:
    def test_one_minimum_lot_of_gold(self) -> None:
        # 0.01 lot = 1 oz: 4,000 / 500 = 8; / 100 = 40 (20 % of a 200 account)
        assert contract_margin(volume=0.01, price=PRICE, contract_size=CONTRACT,
                               leverage=500) == pytest.approx(8.0)  # fmt: skip
        assert contract_margin(volume=0.01, price=PRICE, contract_size=CONTRACT,
                               leverage=100) == pytest.approx(40.0)  # fmt: skip

    def test_base_currency_symbols_ignore_the_price(self) -> None:
        assert contract_margin(volume=1.0, price=150.0, contract_size=100_000, leverage=100,
                               price_in_account_currency=False) == pytest.approx(1_000.0)  # fmt: skip

    def test_margin_rate_scales(self) -> None:
        assert contract_margin(volume=0.01, price=PRICE, contract_size=CONTRACT, leverage=500,
                               margin_rate=2.0) == pytest.approx(16.0)  # fmt: skip

    @pytest.mark.parametrize(
        ("field", "code"),
        [
            ("contract_size", RefusalCode.INVALID_SYMBOL_SPEC),
            ("margin_rate", RefusalCode.INVALID_SYMBOL_SPEC),
            ("leverage", RefusalCode.ACCOUNT_DATA_UNAVAILABLE),
            ("price", RefusalCode.INVALID_VOLUME),
        ],
    )
    @pytest.mark.parametrize("bad", [0.0, -1.0, math.nan])
    def test_bad_inputs_are_refused(self, field: str, code: RefusalCode, bad: float) -> None:
        args: dict[str, Any] = {"volume": 0.01, "price": PRICE, "contract_size": CONTRACT,
                                "leverage": 500, "margin_rate": 1.0, field: bad}  # fmt: skip
        refused(code, contract_margin, **args)

    def test_insufficient_free_margin(self) -> None:
        # $200 account, 0.20 lot at 1:100 = 800 margin
        error = refused(RefusalCode.INSUFFICIENT_MARGIN, check_margin, 800.0, free_margin=200.0)
        assert "needs 800.00" in error.detail and "free margin is 200.00" in error.detail

    def test_existing_exposure_counts(self) -> None:
        check_margin(100.0, free_margin=100.0)  # exactly fits
        refused(RefusalCode.INSUFFICIENT_MARGIN, check_margin, 100.01, free_margin=100.0)
        refused(RefusalCode.MARGIN_USAGE_LIMIT, check_margin, 60.0, free_margin=1_000.0,
                equity=200.0, used_margin=50.0, max_usage=0.5)  # fmt: skip
        check_margin(50.0, free_margin=1_000.0, equity=200.0, used_margin=50.0, max_usage=0.5)

    @pytest.mark.parametrize("required", [None, math.nan, -1.0])
    def test_an_unknown_margin_is_refused(self, required: float | None) -> None:
        refused(RefusalCode.MARGIN_UNAVAILABLE, check_margin, required, free_margin=1_000.0)

    @pytest.mark.parametrize("free", [None, math.nan])
    def test_unknown_account_data_is_refused(self, free: float | None) -> None:
        refused(RefusalCode.ACCOUNT_DATA_UNAVAILABLE, check_margin, 1.0, free_margin=free)

    def test_a_usage_limit_needs_equity(self) -> None:
        refused(RefusalCode.ACCOUNT_DATA_UNAVAILABLE, check_margin, 1.0, free_margin=10.0,
                equity=None, max_usage=0.5)  # fmt: skip

    def test_the_message_carries_the_code(self) -> None:
        error = SizingRefused(RefusalCode.INSUFFICIENT_MARGIN, "x")
        assert str(error) == "insufficient_margin: x" and error.code == "insufficient_margin"


class TestKernelCapitalTable:
    """The risk kernel (shared Risk Decision) gives the same sizes on the same integer grid."""

    @pytest.mark.parametrize(("capital", "stop", "expected"), CAPITAL_TABLE)
    def test_kernel(self, capital: float, stop: float, expected: float | None) -> None:
        from maq_core.domain import SymbolSpec, Tick
        from maq_risk import RiskKernel, RiskLimits
        from maq_risk.testing import T0, make_account, make_context, make_proposal

        spec = SymbolSpec(symbol="XAUUSD", digits=2, point=0.01, tick_size=0.01, tick_value=1.0,
                          contract_size=100.0, currency_base="XAU", currency_profit="USD")  # fmt: skip
        ctx = make_context(
            account=make_account(balance=capital, equity=capital, leverage=500),
            spec=spec, tick=Tick(symbol="XAUUSD", time=T0, bid=PRICE - 0.2, ask=PRICE),
            initial_balance=capital, day_start_balance=capital, atr=stop,
        )  # fmt: skip
        proposal = make_proposal(symbol="XAUUSD", stop_loss=PRICE - stop,
                                 take_profit=PRICE + 2 * stop)  # fmt: skip
        decision = RiskKernel(RiskLimits()).evaluate(proposal, ctx)
        if expected is None:
            assert not decision.approved and decision.volume == 0.0
            assert any(c.name == "volume" and not c.passed for c in decision.checks)
            return
        assert decision.approved, decision.reasons
        assert decision.volume == expected and decision.stop_loss == PRICE - stop
