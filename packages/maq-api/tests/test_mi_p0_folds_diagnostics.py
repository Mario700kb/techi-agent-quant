"""MI-P0: chronological development folds (``techi-dev-folds/1``) and trade diagnostics (``techi-dev-diagnostics/1``).

Synthetic fixtures only; every expected number is computed by hand in the comments."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from research_engine import diagnostics as dg
from research_engine import engine, folds, protocol


def at(day: int, hour: int = 0, minute: int = 0, month: int = 1) -> datetime:
    return datetime(2024, month, day, hour, minute, tzinfo=UTC)


def trade(entry: datetime, exit_: datetime | None, net: float, side: str = "buy",
          r: float | None = None) -> dict[str, Any]:  # fmt: skip
    return {"entry_time": entry.isoformat(), "exit_time": None if exit_ is None else exit_.isoformat(),
            "side": side, "net": net, "r": r}  # fmt: skip


# --------------------------------------------------------------------------- boundaries
class TestBoundaries:
    def test_equal_split_at_utc_midnights(self) -> None:
        blocks = folds.boundaries(at(1), at(9), 4)
        assert blocks == [(at(1), at(3)), (at(3), at(5)), (at(5), at(7)), (at(7), at(9))]

    def test_uneven_split_rounds_half_up(self) -> None:
        # 10 days / 4: cuts at round(2.5)=3, round(5)=5, round(7.5)=8 days
        blocks = folds.boundaries(at(1), at(11), 4)
        assert [hi for _, hi in blocks] == [at(4), at(6), at(9), at(11)]

    def test_unaligned_start_cuts_stay_on_midnight(self) -> None:
        blocks = folds.boundaries(at(1, 12), at(9), 4)
        assert blocks[0] == (at(1, 12), at(3))
        assert all(lo.hour == 0 for lo, _ in blocks[1:])

    def test_end_is_exclusive(self) -> None:
        blocks = folds.boundaries(at(1), at(9), 4)
        placed = folds.assign([trade(at(3), at(3, 1), 1.0)], blocks, max_hold=None)
        assert [len(b["trades"]) for b in placed["blocks"]] == [0, 1, 0, 0]
        late = folds.assign([trade(at(9), at(9, 1), 1.0)], blocks, max_hold=None)
        assert late["counts"]["outside"] == 1

    @pytest.mark.parametrize(
        ("start", "end", "n"),
        [
            (datetime(2024, 1, 1), at(9), 4),  # naive start
            (at(1), datetime(2024, 1, 9), 4),  # naive end
            (at(9), at(1), 4),
            (at(1), at(1), 1),
            (at(1), at(9), 0),
            (at(1), at(3), 4),  # blocks shorter than one day
        ],
    )
    def test_refusals(self, start: datetime, end: datetime, n: int) -> None:
        with pytest.raises(ValueError):
            folds.boundaries(start, end, n)

    def test_naive_trade_time_refused(self) -> None:
        with pytest.raises(ValueError, match="naive"):
            folds.view(
                {"entry_time": "2024-01-02T10:00:00", "exit_time": None, "side": "buy", "net": 1.0}
            )


# --------------------------------------------------------------------------- assign: purge / embargo
BLOCKS = folds.boundaries(at(1), at(9), 4)


def fixture_trades() -> list[dict[str, Any]]:
    return [
        trade(at(1, 10), at(1, 12), 10.0, r=1.0),            # A block 0, kept
        trade(at(2, 20), at(3, 6), 99.0, r=2.0),             # B block 0, crosses Jan 3 -> purged
        trade(at(3, 4), at(3, 5), -5.0, "sell", r=-0.5),     # C block 1, entered before B's exit -> embargoed
        trade(at(3, 8), at(3, 10), 7.0, "sell", r=0.7),      # D block 1, kept
        trade(at(10), at(10, 1), 1.0),                       # E after every block -> outside
        trade(datetime(2023, 12, 31, tzinfo=UTC), datetime(2023, 12, 31, 1, tzinfo=UTC), 2.0),  # F outside
        trade(at(6, 1), None, 3.0),                          # G block 2, still open
    ]  # fmt: skip


def statuses(placed: dict[str, Any]) -> list[list[str]]:
    return [[t["status"] for t in b["trades"]] for b in placed["blocks"]]


class TestAssign:
    def test_purge_and_embargo(self) -> None:
        placed = folds.assign(fixture_trades(), BLOCKS, max_hold=None)
        assert statuses(placed) == [["kept", "purged"], ["embargoed", "kept"], ["open"], []]
        boundary = placed["boundaries"][0]
        assert boundary["crossing"] == 1
        assert boundary["latest_exit"] == boundary["embargo_end"] == "2024-01-03T06:00:00Z"
        assert boundary["capped"] is False
        assert "cross" in boundary["justification"]
        assert placed["blocks"][1]["embargo_end"] == "2024-01-03T06:00:00Z"
        assert placed["boundaries"][1]["embargo_end"] is None
        assert "no embargo" in placed["boundaries"][1]["justification"]
        assert placed["counts"] == {
            "kept": 2,
            "purged": 1,
            "embargoed": 1,
            "open": 1,
            "outside": 2,
            "total": 7,
        }
        assert placed["outside"]["trades"] == 2 and placed["outside"]["net"] == 3.0
        assert placed["format"] == "techi-dev-folds/1"
        json.dumps(placed)

    def test_embargo_capped_by_max_hold(self) -> None:
        placed = folds.assign(fixture_trades(), BLOCKS, max_hold=timedelta(hours=2))
        boundary = placed["boundaries"][0]
        assert boundary["embargo_end"] == "2024-01-03T02:00:00Z" and boundary["capped"] is True
        assert boundary["latest_exit"] == "2024-01-03T06:00:00Z"
        # C entered at 04:00, after the capped embargo end -> kept
        assert statuses(placed)[1] == ["kept", "kept"]
        assert placed["max_hold_seconds"] == 7200.0

    def test_exit_exactly_at_block_end_is_purged_without_embargo_effect(self) -> None:
        placed = folds.assign(
            [trade(at(2, 23), at(3), 1.0), trade(at(3), at(3, 1), 2.0)], BLOCKS, max_hold=None
        )
        assert statuses(placed)[:2] == [["purged"], ["kept"]]

    def test_multi_block_crossing_embargoes_every_later_boundary(self) -> None:
        placed = folds.assign(
            [trade(at(2), at(5, 3), 1.0), trade(at(5, 1), at(5, 2), 2.0)], BLOCKS, max_hold=None
        )
        assert [b["embargo_end"] for b in placed["boundaries"]][:2] == ["2024-01-05T03:00:00Z"] * 2
        assert statuses(placed)[:3] == [["purged"], [], ["embargoed"]]

    def test_block_stats(self) -> None:
        stats = folds.block_stats(folds.assign(fixture_trades(), BLOCKS, max_hold=None))
        b0, b1, b2, b3 = stats
        assert (b0["trades"], b0["net"], b0["expectancy_r"], b0["purged"]) == (1, 10.0, 1.0, 1)
        assert (b1["trades"], b1["net"], b1["embargoed"], b1["short"]) == (
            1,
            7.0,
            1,
            {"trades": 1, "net": 7.0},
        )
        assert b1["long"] == {"trades": 0, "net": 0.0} and b1["win_share"] == 1.0
        assert (b2["trades"], b2["open"], b2["win_share"], b2["expectancy_r"]) == (0, 1, None, None)
        assert b3["trades"] == 0
        assert all(s["sufficient"] is False and s["min_trades"] == 10 for s in stats)
        loose = folds.block_stats(
            folds.assign(fixture_trades(), BLOCKS, max_hold=None), min_trades=1
        )
        assert [s["sufficient"] for s in loose] == [True, True, False, False]
        assert all(s["format"] == "techi-dev-folds/1" for s in stats)

    def test_sufficiency_counts_bars_never_fills(self) -> None:
        bars = [at(1) + timedelta(hours=h) for h in range(96)]  # Jan 1 .. Jan 4 only
        rows = folds.sufficiency(bars, BLOCKS, min_bars=40)
        assert [r["bars"] for r in rows] == [48, 48, 0, 0]
        assert [r["sufficient"] for r in rows] == [True, True, False, False]

    def test_determinism(self) -> None:
        first = folds.assign(fixture_trades(), BLOCKS, max_hold=timedelta(hours=3))
        again = folds.assign(list(reversed(fixture_trades())), BLOCKS, max_hold=timedelta(hours=3))
        assert first == again
        assert json.dumps(first, sort_keys=True) == json.dumps(again, sort_keys=True)
        assert folds.block_stats(first) == folds.block_stats(again)

    def test_future_perturbation_never_changes_earlier_blocks(self) -> None:
        base = fixture_trades()
        future = [
            *base[:6],
            trade(at(5, 3), at(5, 4), -500.0, "sell", r=-5.0),   # new trades after block 1's end
            trade(at(7, 9), at(8, 9), 900.0, r=9.0),
            trade(at(6, 1), at(6, 2), -3.0),                     # G now closed, with another net
            trade(at(8, 23), at(9, 5), 40.0),                    # crossing the last block's end
        ]  # fmt: skip
        bars = [at(1) + timedelta(hours=h) for h in range(96)]
        more_bars = [*bars, *(at(5) + timedelta(minutes=5 * k) for k in range(500))]
        a = folds.block_stats(folds.assign(base, BLOCKS, max_hold=None))
        b = folds.block_stats(folds.assign(future, BLOCKS, max_hold=None))
        assert a[:2] == b[:2]
        assert a[2:] != b[2:]
        sa = folds.sufficiency(bars, BLOCKS, min_bars=10)
        sb = folds.sufficiency(more_bars, BLOCKS, min_bars=10)
        assert sa[:2] == sb[:2]
        # the documented exception: a block-0 trade's exit after its block end purges it
        moved = [trade(at(1, 10), at(3, 1), 10.0, r=1.0), *base[1:]]
        c = folds.block_stats(folds.assign(moved, BLOCKS, max_hold=None))
        assert c[0]["purged"] == 2 and c[0]["trades"] == 0

    def test_engine_trade_adapter(self) -> None:
        t = engine.Trade(side="buy", signal_index=0, entry_index=1, entry_time=at(2, 1).isoformat(),
                         entry_price=2000.0, volume=0.1, stop=1995.0, target=None,
                         exit_time=at(2, 2).isoformat(), net=25.0)  # fmt: skip
        v = folds.view(t, value_per_price=100.0)  # risk = 5 x 0.1 x 100 = 50 -> R 0.5
        assert (v.entry, v.exit, v.side, v.net, v.r) == (at(2, 1), at(2, 2), "buy", 25.0, 0.5)
        assert folds.view(t).r is None
        assert folds.view({**trade(at(2), at(2, 1), 30.0), "risk": 60.0, "side": "short"}).r == 0.5
        with pytest.raises(ValueError, match="side"):
            folds.view({**trade(at(2), at(2, 1), 1.0), "side": "flat"})


# --------------------------------------------------------------------------- diagnostics
def concentration_trades() -> list[dict[str, Any]]:
    return [
        trade(at(2, 10), at(2, 11), 100.0, r=2.0),
        trade(at(2, 12), at(2, 13), -20.0, "sell", r=-0.4),
        trade(at(15, 10), at(15, 11), 50.0, r=1.0),
        trade(at(5, 10, month=2), at(5, 11, month=2), 30.0, "sell", r=0.6),
        trade(at(10, 10, month=4), at(10, 11, month=4), -10.0, r=-0.2),
        trade(at(11, 10, month=4), at(11, 11, month=4), 50.0, r=1.0),
    ]


class TestDiagnostics:
    def test_concentration_and_sensitivity(self) -> None:
        # total 200; sorted 100, 50, 50, 30, -10, -20; best day Jan 2 = 80
        c = dg.diagnostics(concentration_trades())["concentration"]
        assert c["total_net"] == 200.0
        assert c["top1_share"] == 0.5
        assert c["top5_share"] == 1.1  # 220 / 200
        assert c["top1_day_share"] == 0.4
        assert c["best_day"] == {"date": "2024-01-02", "net": 80.0}
        # months |130|, |30|, |40| of 200: .65^2 + .15^2 + .2^2 = .485; quarters 160, 40: .8^2 + .2^2 = .68
        assert c["month_herfindahl"] == {"value": 0.485, "periods": 3}
        assert c["quarter_herfindahl"] == {"value": 0.68, "periods": 2}
        assert c["sensitivity"] == {"net_without_best_trade": 100.0, "net_without_best_5_trades": -20.0,
                                    "trades_removed_for_best_5": 5, "net_without_best_day": 120.0}  # fmt: skip

    def test_shares_need_positive_net(self) -> None:
        c = dg.diagnostics([trade(at(2), at(2, 1), -5.0), trade(at(3), at(3, 1), 2.0)])[
            "concentration"
        ]
        assert c["top1_share"] is None and c["top5_share"] is None and c["top1_day_share"] is None
        assert "not positive" in c["share_reason"]
        assert c["sensitivity"]["net_without_best_trade"] == -5.0

    def test_exposure(self) -> None:
        e = dg.diagnostics(concentration_trades())["exposure"]
        assert e["long"] == {"trades": 4, "net": 190.0, "expectancy_r": 0.95, "r_trades": 4}
        assert e["short"] == {"trades": 2, "net": 10.0, "expectancy_r": 0.1, "r_trades": 2}
        tim = e["time_in_market"]
        assert tim["held_seconds"] == 6 * 3600.0
        span = (at(11, 11, month=4) - at(2, 10)).total_seconds()
        assert tim["value"] == round(6 * 3600 / span, 6)

    def test_benchmark_empirical_percentile_with_ties(self) -> None:
        trades = [trade(at(2), at(2, 1), 1.0), trade(at(3), at(3, 1), 2.0)]  # strategy net 3
        nets = [4.0, 3.0, 1.0, 3.0, 2.0]
        b = dg.diagnostics(trades, benchmark_nets=nets)["benchmark"]
        assert b["empirical"] is True and b["normal_assumption"] is False
        assert b["percentile_rank"] == 0.6  # (2 below + 0.5 x 2 ties) / 5
        assert b["median"] == 3.0 and b["p95"] == 4.0
        assert b["median"] == protocol.percentile(nets, 0.5)
        assert b["p95"] == protocol.percentile(nets, protocol.GATES["benchmark_percentile"])
        assert b["excess_over_median_per_trade"] == 0.0
        for q in (0.01, 0.25, 0.5, 0.9, 0.95, 1.0):
            values = [float(v) for v in range(17)]
            assert dg.percentile(values, q) == protocol.percentile(values, q)
        assert dg.diagnostics(trades)["benchmark"]["value"] is None

    def test_mde_hand_calculation(self) -> None:
        # (z_.95 + z_.8) x 1 / sqrt(100) = (1.644854 + 0.841621) / 10
        assert dg._mde(0.05, 0.8, 1.0, 100.0) == pytest.approx(0.2486, abs=5e-5)

    def test_power_with_positive_rho(self) -> None:
        # R = 1,1,1,1,-1,-1,-1,-1: mean 0, rho = (3 - 1 + 3) / 8 = 0.625, n_eff = 8 x .375 / 1.625
        rs = [1.0] * 4 + [-1.0] * 4
        trades = [trade(at(1 + i), at(1 + i, 1), r, r=r) for i, r in enumerate(rs)]
        p = dg.diagnostics(trades)["power"]
        assert p["n"] == 8 and p["mean_r"] == 0.0
        assert p["sd_r"] == round(math.sqrt(8 / 7), 6)
        assert p["rho"] == 0.625 and p["rho_used"] == 0.625
        n_eff = 8 * 0.375 / 1.625
        assert p["n_eff"] == round(n_eff, 6)
        expected = (1.6448536269514722 + 0.8416212335729143) * math.sqrt(8 / 7) / math.sqrt(n_eff)
        assert p["mde_r"]["value"] == pytest.approx(expected, abs=1e-6)
        assert p["mde_r_burden"] is None
        assert any("NOT a universal constant" in a for a in p["assumptions"])
        assert p["limitations"]

    def test_rho_clamped_and_negative_rho_caps_n_eff(self) -> None:
        rs = [1.0] * 20 + [-1.0] * 20  # rho = 37 / 40 = 0.925 -> 0.9
        p = dg.diagnostics([trade(at(1) + timedelta(hours=i), at(1) + timedelta(hours=i, minutes=5), r, r=r)
                            for i, r in enumerate(rs)])["power"]  # fmt: skip
        assert p["rho"] == 0.925 and p["rho_used"] == 0.9
        assert p["n_eff"] == round(40 * 0.1 / 1.9, 6)
        alt = [1.0, -1.0] * 4  # rho = -7/8 -> n_eff 120 -> capped at n = 8
        q = dg.diagnostics([trade(at(1 + i), at(1 + i, 1), r, r=r) for i, r in enumerate(alt)])[
            "power"
        ]
        assert q["rho"] == -0.875 and q["n_eff"] == 8.0

    def test_burden_lowers_alpha(self) -> None:
        trades = [
            trade(at(1 + i), at(1 + i, 1), r, r=r)
            for i, r in enumerate([1.0, -0.5, 2.0, 0.3, -1.0, 0.8])
        ]
        p = dg.diagnostics(trades, burden=10)["power"]
        assert p["mde_r_burden"]["alpha"] == 0.005
        assert p["mde_r_burden"]["value"] > p["mde_r"]["value"]
        with pytest.raises(ValueError):
            dg.diagnostics(trades, burden=0)

    def test_insufficient_inputs_give_reasons(self) -> None:
        one = dg.diagnostics([trade(at(2), at(2, 1), 1.0, r=1.0)])["power"]
        assert one["mde_r"] is None and "fewer than 2" in one["reason"]
        two = dg.diagnostics(
            [trade(at(2), at(2, 1), 1.0, r=1.0), trade(at(3), at(3, 1), 2.0, r=2.0)]
        )["power"]
        assert two["sd_r"] is not None and two["mde_r"] is None and "3 trades" in two["reason"]
        flat = dg.diagnostics([trade(at(1 + i), at(1 + i, 1), 1.0, r=1.0) for i in range(4)])[
            "power"
        ]
        assert flat["mde_r"] is None and "dispersion" in flat["reason"]
        empty = dg.diagnostics([])
        assert empty["trades"] == 0 and empty["exposure"]["time_in_market"]["value"] is None
        assert empty["concentration"]["top1_share"] is None
        json.dumps(empty)

    def test_regime_buckets_with_unavailable(self) -> None:
        trades = [trade(at(2), at(2, 1), 10.0, r=1.0), trade(at(3), at(3, 1), -4.0, r=-0.4),
                  trade(at(4), at(4, 1), 6.0)]  # fmt: skip
        labels = [
            {"trend_state": "trend_up", "volatility_state": "high"},
            {"trend_state": "range"},
            {},
        ]
        r = dg.diagnostics(trades, regimes_at_entry=labels)["regimes"]
        assert r["trend_state"] == {
            "range": {"trades": 1, "net": -4.0, "expectancy_r": -0.4, "r_trades": 1},
            "trend_up": {"trades": 1, "net": 10.0, "expectancy_r": 1.0, "r_trades": 1},
            "unavailable": {"trades": 1, "net": 6.0, "expectancy_r": None, "r_trades": 0},
        }
        assert r["volatility_state"]["high"]["trades"] == 1
        assert r["volatility_state"]["unavailable"] == {"trades": 2, "net": 2.0, "expectancy_r": -0.4,
                                                         "r_trades": 1}  # fmt: skip
        with pytest.raises(ValueError):
            dg.diagnostics(trades, regimes_at_entry=labels[:2])

    def test_open_trades_excluded_and_deterministic(self) -> None:
        trades = [*concentration_trades(), trade(at(20, month=4), None, 999.0)]
        first = dg.diagnostics(trades, benchmark_nets=[1.0, 2.0, 300.0], burden=3)
        again = dg.diagnostics(trades, benchmark_nets=[1.0, 2.0, 300.0], burden=3)
        assert first == again and first["format"] == "techi-dev-diagnostics/1"
        assert first["trades"] == 6 and first["excluded_open"] == 1
        assert json.dumps(first, sort_keys=True) == json.dumps(again, sort_keys=True)
