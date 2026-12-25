"""Scalping protocol 6 on completed M1 bars (``techi-scalp-replay-p6/1``). LAB only: no job kind reaches this module yet.

``scalp_replay`` replays the frozen study of 2026-12-21: the signals of protocols 1 to 5 (``signals.evaluate`` without ``v2``).
That is its baseline B0 and stays as it is, byte for byte. This module runs the SAME bar loop, fills, exits, breaker and re-pricing
with what protocol 6 changed, always through the production functions:

* ``signals.evaluate(v2=True)``: M5 EMA9/21, the 30-minute context, the true touch;
* ``risk.plan_problem`` before the size is decided (level_lost, entry_chased, stop_too_tight);
* the configuration of the activation (``ScalpingConfig``) and no global limit (``Limits()``), as from protocol 5 on.

What bars cannot show (``LIMITATIONS``) is measured against the real tick engine on synthetic ticks: ``test_scalp_replay_p6.py``.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final

from maq_api.research import jobs
from maq_api.research import scalp_study as study
from maq_api.scalping import config as cfg
from maq_api.scalping import protocol, risk, schedule, signals
from maq_api.scalping.config import INITIAL_BALANCE, ScalpingConfig
from maq_api.scalping.risk import Candidate, Market
from research_engine import backtest, engine, runner, scalp_replay
from research_engine.scalp_replay import ONE_MINUTE

FORMAT: Final = "techi-scalp-replay-p6/1"
LIMITATIONS: Final = (
    "the signal and the fill are judged on one price, the next bar's open: the live engine decides about 1.3 s after the close and "
    "fills about 0.3 s later, so level_lost and entry_chased are asked once here and twice there",
    "a stop inside a bar fills at its level less slippage; the live engine fills at the first tick beyond it",
    "the order inside a bar is unknown: a bar that touches both levels is a stop",
    "the live conditions of the stream (ticks per minute, settled stream, tick age, overload) and the margin rule are not modelled",
    "the spread is the cost file's session spread, not the quote of the moment",
    "cooldowns count from the end of the exit's bar, the breaker is judged on bar closes",
    "M5 and H1 bars are complete buckets of the M1 data: one missing minute drops the bar; the live engine reads the broker's own M5 bars",
)


class ReplayP6(scalp_replay.Replay):
    def __init__(self, bars: Sequence[engine.Bar], m5: Sequence[engine.Bar], h1: Sequence[engine.Bar], start: int,
                 window: jobs.Window, costs: engine.Costs, contract: engine.Contract, config: ScalpingConfig) -> None:  # fmt: skip
        super().__init__(study.VARIANTS["B0"], bars, m5, h1, start, window, costs, contract)
        self.config = config
        self.cost_in_price = risk.costs_in_price(config, self.vpp)

    def decide(self, i: int, now: datetime) -> None:
        """``scalp_replay.Replay.decide`` with the second signals; no variant, every entry at market."""
        b = self.book
        self.regime.advance(now)
        if now + timedelta(seconds=self.config.max_holding_seconds) + ONE_MINUTE > self.window.end:
            return
        if schedule.no_entry(now, self.config.max_holding_seconds) is not None:
            return
        m5 = self.regime.m5_window()
        if not m5 or now - m5[-1].time > scalp_replay.M5_STALE:
            b.skip("m5_stale")
            return
        m1 = self.bars[max(0, i - scalp_replay.LIVE_BARS + 1) : i + 1]
        found = signals.evaluate(m1, m5, self.spread(now), self.vpp, self.config, v2=True)
        if not found:
            return
        b.skip("signals_p6", len(found))
        if len({c.side for c in found}) > 1:
            b.skip("conflicting_signals", len(found))
            return
        self.decisions += [(m1[-1].time, c.strategy, c.side, c.stop_distance, c.target_distance, None) for c in found]
        context = {"atr_m5_percentile": self.regime.atr_percentile(now), "h1_trend": self.regime.h1_trend()}
        self.intents += [(c, {"signal_index": i, "signal_bar": m1[-1].time, **context}) for c in found]

    def enter(self, c: Candidate, i: int, now: datetime, market: Market, facts: dict[str, Any], *, limit: bool) -> bool:
        problem = risk.plan_problem(self.config, c.side, c.facts, c.stop_distance, c.target_distance, self.vpp, market)
        if problem is not None:
            self.book.skip(f"refused:{problem.code}")
            return False
        return super().enter(c, i, now, market, facts, limit=limit)


def identity(config: ScalpingConfig) -> str:
    """This module, the replay it extends with the production files it reads, the protocol and the configuration."""
    parts = (Path(__file__).read_bytes(), scalp_replay.engine_identity().encode(), protocol.PROTOCOL_V6_SHA256.encode(),
             cfg.sha256(config).encode())  # fmt: skip
    return hashlib.sha256(b"\0".join(parts)).hexdigest()


def run_path(bars: Sequence[engine.Bar], window: jobs.Window, path: engine.Costs, contract: engine.Contract, config: ScalpingConfig,
             balance: float = INITIAL_BALANCE) -> ReplayP6:  # fmt: skip
    """The path under the base costs. ``balance``: a study uses a larger account, so that losses never end the sample early."""
    if abs(path.slippage - config.slippage_per_side) > 1e-9 or abs(path.commission_per_lot - config.commission_per_lot) > 1e-9:
        raise runner.RunError("cost_model_mismatch", "the base costs must be those of the scalping configuration")
    used = [b for b in bars if b.time + ONE_MINUTE <= window.end]  # nothing after the window's end is read
    start = next((k for k, b in enumerate(used) if b.time >= window.start), None)
    if start is None:
        raise runner.RunError("empty_window", "no M1 bar inside the window")
    r = ReplayP6(used, backtest.aggregate_m1(used, "M5")[0], backtest.aggregate_m1(used, "H1")[0], start, window, path, contract, config)
    r.book.balance = r.book.peak = balance
    r.run()
    return r


def before_costs(r: ReplayP6, c: scalp_replay.Closed) -> float:
    """The money of the same trade without spread, slippage and commission (bid to bid). Divide it and ``net`` by the SAME
    ``risk_money``: net / planned loss + cost / stop mixes two denominators and is too high (results document, F-1)."""
    p = c.position
    spread = p.spread if p.side == "BUY" else r.spread(r.bars[c.exit_index].time)
    return c.gross + (spread + 2 * r.costs.slippage) * r.vpp * p.volume


def replay(bars: Sequence[engine.Bar], window: jobs.Window, path: engine.Costs, contract: engine.Contract, config: ScalpingConfig,
           scenarios: Mapping[str, engine.Costs] | None = None, balance: float = INITIAL_BALANCE) -> dict[str, Any]:  # fmt: skip
    """One path under the base costs, re-priced under every scenario. The same input gives the same ``digest``."""
    return describe(run_path(bars, window, path, contract, config, balance), scenarios, balance)


def describe(r: ReplayP6, scenarios: Mapping[str, engine.Costs] | None = None, balance: float = INITIAL_BALANCE) -> dict[str, Any]:
    path, config = r.costs, r.config
    closed = sorted(r.book.closed, key=lambda c: (c.position.fill_time, c.position.seq))
    trades: list[dict[str, Any]] = []
    for c in closed:
        p = c.position
        priced = {name: scalp_replay.reprice(c, path, costs, r.vpp) for name, costs in {"base": path, **(scenarios or {})}.items()}
        trades.append({
            "strategy": p.candidate.strategy, "side": p.side, "signal_bar": p.facts["signal_bar"].isoformat(), "fill": p.fill_time.isoformat(),
            "exit": c.exit_time.isoformat(), "reason": c.reason, "evidence": "inconclusive" if c.inconclusive else "reliable",
            "entry": round(p.entry, 6), "stop": round(p.stop_level, 6), "target": round(p.target_level, 6), "volume": p.volume,
            "stop_distance": round(p.candidate.stop_distance, 6), "risk_money": round(p.risk_money, 6),
            "net": {name: round(x.net, 6) for name, x in priced.items()},
            "before_costs": round(before_costs(r, c), 6)})  # fmt: skip
    body = {"format": FORMAT, "identity": identity(config), "protocol_sha256": protocol.PROTOCOL_V6_SHA256, "config_sha256": cfg.sha256(config),
            "window": [r.window.start.isoformat(), r.window.end.isoformat()], "bars": len(r.bars), "balance": balance,
            "decisions": len(r.decisions), "skipped": dict(sorted(r.book.skipped.items())), "trades": trades,
            "limitations": list(LIMITATIONS)}  # fmt: skip
    return {**body, "digest": hashlib.sha256(runner.canonical(body)).hexdigest()}
