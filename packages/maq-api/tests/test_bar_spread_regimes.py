"""Diagnostic of abrupt zero bar-spread regimes (techi-bar-spread-regimes/1): visible in new manifests, never a gate."""

from __future__ import annotations

from datetime import datetime, timedelta

from maq_api.research import datasets

from .test_research_a6 import export_2019


def _series(
    day_shares: list[float], bars_per_day: int = 100, base: int = 4
) -> tuple[list[datetime], list[int]]:
    times: list[datetime] = []
    spreads: list[int] = []
    day = datetime(2020, 11, 2)
    for share in day_shares:
        while day.weekday() >= 5:
            day += timedelta(days=1)
        zeros = round(share * bars_per_day)
        for i in range(bars_per_day):
            times.append(day + timedelta(minutes=5 * i))
            spreads.append(0 if i < zeros else base)
        day += timedelta(days=1)
    return times, spreads


def test_no_regime_in_a_clean_series_and_isolated_zero_days_are_ignored() -> None:
    t, s = _series([0.0] * 20 + [0.5] * 2 + [0.0] * 20)
    block = datasets.bar_spread_regimes(t, s)
    assert block["format"] == datasets.REGIMES_FORMAT == "techi-bar-spread-regimes/1"
    assert (
        block["status"] == "none_found" and block["regimes"] == [] and block["regimes_total"] == 0
    )
    assert block["zero_share_overall"] == round(100 / 4200, 4)


def test_an_abrupt_regime_is_reported_with_its_bounds() -> None:
    t, s = _series([0.0] * 10 + [0.6] * 8 + [0.0] * 10)
    block = datasets.bar_spread_regimes(t, s)
    assert block["status"] == "regimes_found" and block["regimes_total"] == 1
    (r,) = block["regimes"]
    assert r["trading_days"] == 8 and r["bars"] == 800 and r["zero_share"] == 0.6
    assert r["from_server_day"] == t[1000].date().isoformat()
    assert r["to_server_day"] == t[1799].date().isoformat()
    assert "open_at_data_end" not in r
    assert block["zero_share_outside_regimes"] == 0.0


def test_a_regime_reaching_the_end_of_the_export_is_open() -> None:
    t, s = _series([0.0] * 10 + [0.4] * 6)
    (r,) = datasets.bar_spread_regimes(t, s)["regimes"]
    assert r["open_at_data_end"] is True and r["trading_days"] == 6


def test_short_dips_inside_a_regime_do_not_split_it() -> None:
    t, s = _series([0.0] * 5 + [0.5] * 6 + [0.0, 0.0] + [0.5] * 6 + [0.0] * 5)
    (r,) = datasets.bar_spread_regimes(t, s)["regimes"]
    assert r["trading_days"] == 14 and r["bars"] == 1400


def test_new_manifests_carry_the_block_and_nothing_else_changes() -> None:
    m = datasets.build(
        export_2019(), source="operator export", provenance="IC Markets demo terminal"
    )
    block = m["prices"]["bar_spread_points"]
    assert block["regimes"]["format"] == "techi-bar-spread-regimes/1"
    assert block["semantics"] == datasets.BAR_SPREAD_SEMANTICS  # the spread contract is unchanged
    assert "never corrected, filled or used as a cost" in block["regimes"]["meaning"]
