"""v03.4.8: the legacy executor never raises a size to the minimum lot and checks the margin.

Against the fake MT5 terminal with a realistic XAUUSD (contract 100 oz, so 0.01 lot = 1 oz;
tick 0.01 = 1.00 USD per lot; volume_min 0.01, step 0.01) at an illustrative 4,000.00 ask.
The margin is MT5's own ``order_calc_margin`` (the fake: volume x contract x price / leverage).
"""

from __future__ import annotations

from typing import Any

import pytest

from execution.mt5_executor import _clamp_volume, _close_volume, execute_signal
from maq_risk.sizing import RefusalCode, SizingRefused
from tests.fakes.mt5 import POSITION_TYPE_SELL, FakeMT5
from tests.test_mt5_executor import exec_cfg

ASK, BID = 4_000.00, 3_999.80
XAU = {"digits": 2, "point": 0.01, "trade_tick_size": 0.01, "trade_tick_value": 1.0,
       "trade_contract_size": 100.0, "volume_min": 0.01, "volume_step": 0.01,
       "volume_max": 100.0, "spread": 20, "bid": BID, "ask": ASK}  # fmt: skip


def account(mt5: FakeMT5, capital: float, leverage: int = 500, **extra: Any) -> None:
    mt5.account = {**(mt5.account or {}), "balance": capital, "equity": capital, "margin": 0.0,
                   "margin_free": capital, "leverage": leverage, **extra}  # fmt: skip


def gold(stop: float) -> dict[str, Any]:
    return {"symbol": "XAUUSD", "action": "BUY", "volume": 5.0,
            "entry": {"type": "market", "price": None},
            "risk": {"stop_loss_pips": round(stop / 0.01, 6),
                     "take_profit_pips": round(2 * stop / 0.01, 6),
                     "risk_fraction_of_initial": 0.01}}  # fmt: skip


def cfg(**overrides: Any) -> dict[str, Any]:
    return exec_cfg(max_spread_pips=None, **overrides)


@pytest.fixture
def mt5(fake_mt5: FakeMT5) -> FakeMT5:
    fake_mt5.add_symbol("XAUUSD", **XAU)
    return fake_mt5


@pytest.mark.usefixtures("simulated_broker_writes")
class TestCapitalTable:
    @pytest.mark.parametrize(
        ("capital", "stop", "expected"),
        [
            (200.0, 2.00, 0.01),
            (200.0, 4.72, None),  # 0.0042 lot: before v03.4.8 this became 0.01 (2.36 % risk)
            (200.0, 9.30, None),
            (800.0, 4.72, 0.01),
            (800.0, 9.30, None),
            (1_000.0, 4.72, 0.02),
            (1_000.0, 9.30, 0.01),
            (2_000.0, 4.72, 0.04),
            (2_000.0, 6.30, 0.03),
            (10_000.0, 4.72, 0.21),
            (10_000.0, 9.30, 0.10),
        ],
    )
    def test_size_or_rejection(self, mt5: FakeMT5, mt5_cfg: dict[str, Any], capital: float,
                               stop: float, expected: float | None) -> None:  # fmt: skip
        account(mt5, capital)
        result = execute_signal(gold(stop), cfg(), mt5_cfg, positions=[])
        if expected is None:
            assert result.status == "invalid", result
            assert result.errors and result.errors[0].startswith("volume_below_minimum:")
            assert mt5.sent_requests == []
            return
        assert result.status == "submitted", result
        (request,) = mt5.sent_requests
        assert request["volume"] == expected
        assert request["sl"] == pytest.approx(ASK - stop)  # the strategy stop, never moved
        assert request["volume"] * stop * 100 <= capital * 0.01 + 1e-9


@pytest.mark.usefixtures("simulated_broker_writes")
class TestMargin:
    def test_insufficient_margin_blocks_the_order(self, mt5: FakeMT5,
                                                  mt5_cfg: dict[str, Any]) -> None:  # fmt: skip
        # $200, 0.10 stop: 0.20 lot = 20 oz x 4,000 / 100 = 800 margin > 200 free
        account(mt5, 200.0, leverage=100)
        result = execute_signal(gold(0.10), cfg(enforce_safety=False), mt5_cfg, positions=[])
        assert result.status == "blocked"
        assert result.errors == ["insufficient_margin:the position needs 800.00 margin, the free "
                                 "margin is 200.00"]  # fmt: skip
        assert mt5.sent_requests == []

    def test_existing_exposure_reduces_the_free_margin(self, mt5: FakeMT5,
                                                       mt5_cfg: dict[str, Any]) -> None:  # fmt: skip
        account(mt5, 10_000.0, margin_free=50.0, margin=9_950.0)
        result = execute_signal(gold(4.72), cfg(), mt5_cfg, positions=[])
        assert result.status == "blocked" and result.errors[0].startswith("insufficient_margin:")

    def test_a_dry_run_is_checked_too(self, mt5: FakeMT5, mt5_cfg: dict[str, Any]) -> None:
        account(mt5, 200.0, leverage=100)
        result = execute_signal(gold(0.10), cfg(dry_run=True, enforce_safety=False), mt5_cfg,
                                positions=[])  # fmt: skip
        assert result.status == "blocked"

    def test_no_margin_from_mt5_is_refused(self, mt5: FakeMT5, mt5_cfg: dict[str, Any],
                                           monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
        account(mt5, 10_000.0)
        monkeypatch.setattr(mt5, "order_calc_margin", lambda *args: None)
        mt5.error = (-2, "Terminal: Invalid params")
        result = execute_signal(gold(4.72), cfg(), mt5_cfg, positions=[])
        assert result.status == "blocked"
        assert result.errors == ["margin_unavailable:-2:Terminal: Invalid params"]
        assert mt5.sent_requests == []

    def test_a_broker_error_is_refused(self, mt5: FakeMT5, mt5_cfg: dict[str, Any],
                                       monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
        def boom(*args: Any) -> float:
            raise RuntimeError("IPC timeout")

        account(mt5, 10_000.0)
        monkeypatch.setattr(mt5, "order_calc_margin", boom)
        result = execute_signal(gold(4.72), cfg(), mt5_cfg, positions=[])
        assert result.errors == ["margin_unavailable:RuntimeError"] and mt5.sent_requests == []

    @pytest.mark.parametrize("free", [None, "n/a", float("nan")])
    def test_no_free_margin_is_refused(self, mt5: FakeMT5, mt5_cfg: dict[str, Any],
                                       free: Any) -> None:  # fmt: skip
        account(mt5, 10_000.0, margin_free=free)
        result = execute_signal(gold(4.72), cfg(), mt5_cfg, positions=[])
        assert result.status == "blocked"
        assert result.errors[0].startswith("account_data_unavailable:")


@pytest.mark.usefixtures("simulated_broker_writes")
class TestSpec:
    @pytest.mark.parametrize(
        "change",
        [{"volume_step": 0.0}, {"volume_step": -0.01}, {"volume_min": 0.0}, {"volume_max": 0.0}],
    )
    def test_an_invalid_grid_is_refused(self, mt5: FakeMT5, mt5_cfg: dict[str, Any],
                                        change: dict[str, Any]) -> None:  # fmt: skip
        mt5.symbols["XAUUSD"].update(change)
        result = execute_signal(gold(4.72), cfg(), mt5_cfg, positions=[])
        assert result.status == "invalid"
        assert result.errors[0].startswith("invalid_symbol_spec:")
        assert mt5.sent_requests == []

    def test_a_missing_grid_field_is_refused(self, mt5: FakeMT5, mt5_cfg: dict[str, Any]) -> None:
        del mt5.symbols["XAUUSD"]["volume_step"]
        result = execute_signal(gold(4.72), cfg(), mt5_cfg, positions=[])
        assert result.errors == ["invalid_symbol_spec:volume_step is missing"]

    def test_a_zero_tick_value_never_falls_back(self, mt5: FakeMT5,
                                                mt5_cfg: dict[str, Any]) -> None:  # fmt: skip
        mt5.symbols["XAUUSD"]["trade_tick_value"] = 0.0
        result = execute_signal(gold(4.72), cfg(), mt5_cfg, positions=[])
        assert result.status == "invalid" and result.errors == ["sizing_failed:missing_tick_value"]

    def test_signal_volume_mode_never_rounds_up(self, mt5: FakeMT5,
                                                mt5_cfg: dict[str, Any]) -> None:  # fmt: skip
        result = execute_signal({**gold(4.72), "volume": 0.005}, cfg(use_signal_volume=True),
                                mt5_cfg, positions=[])  # fmt: skip
        assert result.status == "invalid" and result.errors[0].startswith("volume_below_minimum")
        execute_signal({**gold(4.72), "volume": 0.0799999}, cfg(use_signal_volume=True), mt5_cfg,
                       positions=[])  # fmt: skip
        assert mt5.sent_requests[-1]["volume"] == 0.07


GRID = {"volume_min": 0.01, "volume_step": 0.01, "volume_max": 100.0}


class TestClampHelpers:
    SPEC = GRID

    @pytest.mark.parametrize(
        ("volume", "expected"),
        [(0.07, 0.07), (0.07000000001, 0.07), (0.1 - 0.03, 0.07), (0.0799999, 0.07),
         (0.0700001, 0.07), (250.0, 100.0)],
    )  # fmt: skip
    def test_rounds_down_and_caps(self, volume: float, expected: float) -> None:
        assert _clamp_volume(volume, self.SPEC) == expected

    def test_below_the_minimum_is_refused(self) -> None:
        with pytest.raises(SizingRefused) as caught:
            _clamp_volume(0.0042, self.SPEC)
        assert caught.value.code is RefusalCode.VOLUME_BELOW_MINIMUM

    def test_a_close_keeps_the_position_volume(self) -> None:
        assert _close_volume(0.3, self.SPEC) == 0.3
        assert _close_volume(0.005, self.SPEC) == 0.005  # never refused: it reduces exposure
        assert _close_volume(0.3, {"volume_step": 0.0}) == 0.3


@pytest.mark.usefixtures("simulated_broker_writes")
def test_closing_an_opposite_position_is_never_blocked(mt5: FakeMT5,
                                                       mt5_cfg: dict[str, Any]) -> None:  # fmt: skip
    account(mt5, 10_000.0, margin_free=0.0)
    position = mt5.add_position("XAUUSD", type=POSITION_TYPE_SELL, volume=0.3, ticket=7,
                                price_open=3_990.0)  # fmt: skip
    management = {"enabled": True, "close_on_opposite": True, "allow_reverse": False,
                  "allow_scale_in": False, "update_stops_on_same_direction": False,
                  "update_stops_on_hold": False, "sl_tp_reference": "current"}  # fmt: skip
    result = execute_signal(gold(4.72), cfg(position_management=management), mt5_cfg,
                            positions=[position])  # fmt: skip
    assert result.status == "managed"
    assert mt5.sent_requests[0]["position"] == 7 and mt5.sent_requests[0]["volume"] == 0.3


def test_while_locked_a_sized_order_that_fits_is_still_refused(mt5: FakeMT5,
                                                              mt5_cfg: dict[str, Any]) -> None:  # fmt: skip
    """The margin check is read-only; it never opens a path past BROKER_WRITES_LOCKED."""
    account(mt5, 10_000.0)
    result = execute_signal(gold(4.72), cfg(), mt5_cfg, positions=[])
    assert result.status == "refused"
    assert any(e.startswith("execution_refused:") for e in result.errors or [])
    assert mt5.sent_requests == []
