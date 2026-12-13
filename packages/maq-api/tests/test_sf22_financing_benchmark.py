"""SF2.2 / audit F01: every random-entry null pays the strategy's financing (``techi-benchmark-financing/1``).

The strategy has always paid swap (``engine.run``); the official G2 null (``protocol.benchmark``), the SF2.1 screening
and confirmation banks (``protocol.benchmark_trades``) and the v2 diagnostic (``protocol._random_trade``) did not.
They now charge ``engine.swap_charge`` (the engine's own rule) for exactly the interval each random trade holds.
Without a modelled swap the nulls are bit-identical to the earlier ones."""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace as NS
from typing import Any

import pytest

from research_engine import engine as eng
from research_engine import protocol

START = dt.datetime(2020, 1, 6, tzinfo=dt.UTC)  # a Monday
BARS = [eng.Bar(START + dt.timedelta(hours=i), 100, 102, 98, 100 + (1 if i % 2 else -1), 0.02) for i in range(480)]
CONTRACT = eng.Contract(0.01, 1, 0.01, 0.01, 0.01, 100)


def _fixture(*trades: tuple[str, int, int]) -> Any:
    return NS(trades=[NS(entry_index=e, exit_index=x, side=s, volume=0.1) for s, e, x in trades])


def _costs(long: float = 0.0, short: float = 0.0, rollover: dt.time | None = dt.time(0, 0)) -> eng.Costs:
    return eng.Costs(swap_long_points=long, swap_short_points=short, rollover_utc=rollover)


def _expected_carry(result: Any, costs: eng.Costs, seed: int) -> float:
    """Re-derive the random trades of one seed (same draws) and add their carry independently."""
    plain = protocol.benchmark_trades(BARS, result, CONTRACT, costs, start=0, end=len(BARS), seeds=[seed],
                                      financing=False)[0]  # fmt: skip
    with_carry = protocol.benchmark_trades(BARS, result, CONTRACT, costs, start=0, end=len(BARS), seeds=[seed])[0]
    assert [t for t, _ in plain] == [t for t, _ in with_carry]  # the same placements
    return sum(n for _, n in with_carry) - sum(n for _, n in plain)


def test_zero_swap_is_bit_identical_to_the_earlier_null() -> None:
    fix = _fixture(("buy", 2, 30), ("sell", 40, 70))
    for costs in (_costs(), _costs(rollover=None), _costs(long=-60, short=10, rollover=None)):
        assert protocol.benchmark(BARS, fix, CONTRACT, costs, start=0, end=len(BARS)) == \
            protocol.benchmark(BARS, fix, CONTRACT, costs, start=0, end=len(BARS), financing=False)  # fmt: skip
        assert protocol.benchmark_trades(BARS, fix, CONTRACT, costs, start=0, end=len(BARS), seeds=[1, 2]) == \
            protocol.benchmark_trades(BARS, fix, CONTRACT, costs, start=0, end=len(BARS), seeds=[1, 2],
                                      financing=False)  # fmt: skip


def test_the_audit_reproduction_now_moves_the_null() -> None:
    """Audit probe: swap 0 -> -60 changed the strategy's swap (0 -> -20.4) but not the benchmark digests."""
    fix = _fixture(("buy", 2, 30))
    flat = protocol.benchmark(BARS, fix, CONTRACT, _costs(), start=0, end=len(BARS))
    debit = protocol.benchmark(BARS, fix, CONTRACT, _costs(long=-60), start=0, end=len(BARS))
    assert flat != debit
    assert sum(debit) < sum(flat)


@pytest.mark.parametrize("long,short", [(-60.0, 0.0), (25.0, 0.0), (0.0, -40.0), (0.0, 15.0), (-30.0, 12.0)])
def test_long_and_short_carry_sign_and_magnitude(long: float, short: float) -> None:
    for side in ("buy", "sell"):
        fix = _fixture((side, 2, 30))
        carry = _expected_carry(fix, _costs(long=long, short=short), seed=7)
        rate = long if side == "buy" else short
        if rate == 0:
            assert carry == 0.0
        else:
            assert carry != 0.0 and (carry > 0) == (rate > 0)  # credit stays a credit, debit a debit


def test_the_null_pays_exactly_the_engines_charge_for_each_placed_trade() -> None:
    fix = _fixture(("buy", 2, 30))
    costs = _costs(long=-60)
    seed = 3
    plain = protocol.benchmark_trades(BARS, fix, CONTRACT, costs, start=0, end=len(BARS), seeds=[seed],
                                      financing=False)[0]  # fmt: skip
    carried = protocol.benchmark_trades(BARS, fix, CONTRACT, costs, start=0, end=len(BARS), seeds=[seed])[0]
    hold = 28  # the fixture's only holding time (hours)
    for (closed_at, a), (_, b) in zip(plain, carried, strict=True):
        opened = closed_at - dt.timedelta(hours=hold)
        assert b - a == pytest.approx(eng.swap_charge("buy", 0.1, opened, closed_at, costs, CONTRACT), abs=1e-9)
    assert sum(n for _, n in carried) == pytest.approx(
        protocol.benchmark(BARS, fix, CONTRACT, costs, start=0, end=len(BARS), seeds=seed + 1)[seed], abs=1e-9)


def test_triple_day_and_weekday_rule() -> None:
    costs = _costs(long=-10)
    wed = dt.datetime(2020, 1, 8, 20, tzinfo=dt.UTC)  # crosses Thursday 00:00 (no triple) or Wednesday 00:00
    one = eng.swap_charge("buy", 1.0, wed, wed + dt.timedelta(hours=5), costs, CONTRACT)
    tue = dt.datetime(2020, 1, 7, 20, tzinfo=dt.UTC)  # crosses Wednesday 00:00: triple (weekday 2)
    three = eng.swap_charge("buy", 1.0, tue, tue + dt.timedelta(hours=5), costs, CONTRACT)
    assert three == pytest.approx(3 * one)
    assert eng.swap_charge("buy", 1.0, wed, wed + dt.timedelta(hours=1), costs, CONTRACT) == 0.0  # no rollover passed


def test_the_strategy_and_its_null_share_one_rule() -> None:
    """The engine's trade swap equals ``swap_charge`` for the trade's own interval (one implementation)."""
    from .test_research_engine_engine import FLAT, GOLD, UP, bars_from, simple_spec, warm

    start = dt.datetime(2026, 11, 2, 21, 50, tzinfo=dt.UTC)
    bars = bars_from([*warm(), UP, FLAT, FLAT, FLAT, FLAT], start=start)
    costs = eng.Costs(swap_long_points=-50, rollover_utc=dt.time(22, 20))
    res = eng.run(simple_spec(), bars, GOLD, costs)
    assert res.trades and all(t.swap for t in res.trades)
    for t in res.trades:
        opened = bars[t.entry_index].time
        closed = dt.datetime.fromisoformat(t.exit_time)
        assert t.swap == pytest.approx(eng.swap_charge(t.side, t.volume, opened, closed, costs, GOLD))


def test_determinism() -> None:
    fix = _fixture(("buy", 2, 30), ("sell", 50, 120))
    costs = _costs(long=-60, short=20)
    assert protocol.benchmark(BARS, fix, CONTRACT, costs, start=0, end=len(BARS)) == \
        protocol.benchmark(BARS, fix, CONTRACT, costs, start=0, end=len(BARS))  # fmt: skip


def test_the_v2_random_trade_pays_carry_only_with_the_contract() -> None:
    costs = _costs(long=-60)
    vpp = CONTRACT.value_per_price
    plain = protocol._random_trade(BARS, costs, vpp, "buy", 2, 28, 0.1, None, None)
    carried = protocol._random_trade(BARS, costs, vpp, "buy", 2, 28, 0.1, None, None, CONTRACT)
    assert carried - plain == pytest.approx(
        eng.swap_charge("buy", 0.1, BARS[2].time, BARS[30].time, costs, CONTRACT))
    assert protocol._random_trade(BARS, _costs(), vpp, "buy", 2, 28, 0.1, None, None, CONTRACT) == \
        protocol._random_trade(BARS, _costs(), vpp, "buy", 2, 28, 0.1, None, None)  # fmt: skip


def test_results_name_the_financing_version() -> None:
    from research_engine import runner

    fix = _fixture(("buy", 2, 30))
    out = runner.g2_benchmark(BARS, fix, CONTRACT, _costs(long=-60), start=0, net=1.0)
    assert out["financing"] == protocol.FINANCING == "techi-benchmark-financing/1"
    assert "techi-benchmark-financing/1" in out["method"]
    assert any("techi-benchmark-financing/1" in x for x in protocol.V2_LIMITATIONS)


def test_marked_drawdown_sees_a_recovering_open_loss() -> None:
    """Audit F10: a position that falls 30 then recovers to +5 before its exit: closed drawdown 0, marked 30."""
    from research_engine import screening

    t0 = dt.datetime(2024, 1, 2, tzinfo=dt.UTC)
    equity = [(t0 + dt.timedelta(hours=i), v) for i, v in enumerate([10_000, 9_990, 9_970, 9_985, 10_005])]
    trade = NS(net=5.0, entry_price=100.0, stop=99.0, volume=0.1, side="buy", gross=5.0, exit_time=equity[-1][0],
               entry_time=equity[0][0])
    result = NS(trades=[trade], equity=equity)
    assert screening.marked_drawdown(result) == 30.0
    closed = 0.0  # one winning trade: the closed-trade equity never falls
    assert screening.marked_drawdown(result) > closed
