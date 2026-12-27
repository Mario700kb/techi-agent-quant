"""A7 decision scorecard (``techi-decision-scorecard/5``): does an AI agent's vote carry information? Offline, pure.

Every recorded vote is measured, traded or not. Three things are kept apart and never added up:

* ``direction``  a FORECAST measure: the move from the first quote after the answers to a fixed time later. It is not a
  trade: nobody holds a position for exactly 60 minutes without a stop.
* ``plan``       a SIMULATION of the agent's own stop, target and time limit (``counterfactual.evaluate``, stop first).
  It is not a trade either: the live entry widens stops, picks one plan and may refuse it.
* PAPER results  are not here at all: ``services.ai_diagnostics`` reads them from the ledger.

Direction, for a vote with side s at decision t0 and horizon h (all in units of ATR14 of M15, computed here):
  gross      = s x (bid[t0 + h] - bid[t0])
  control    = s x (mean move at the same London hour over ALL decisions of EARLIER sessions whose move had ended): the drift
               anybody had
  edge_gross = gross - control
  edge_every = gross - s x (the same mean over EVERY hour) - cost
  edge_net   = edge_gross - cost; cost = the spread on the paying side (BUY at the entry, SELL at the exit) + slippage
The figure of a session is therefore final once the session is over: nothing later changes it.

It never ends and may be read every day. The verdict is about three sums over the sessions, ``edge_net``, ``edge_every`` and the plain result
gross - cost, against a boundary (``boundary``) that holds at EVERY look together: looking often does not make a chance result
likelier. ALL must cross it. ``edge_net`` alone would reward a call against the past mean (the error of the control is known
before the call); the plain result alone a rising market; these two together a BUY only at the hours that LOOK weaker than the
others while the market rises: those hours are mostly weak by chance, and ``edge_every`` takes the rise away. What the past says
about an hour lies between its own mean and the mean of every hour, so somebody who knows only the past beats one of them, not both. The votes of one
session count as one observation. An agent is judged AS OPERATED, all its versions together, and every vote names its
version. Models, prompts, context and fusion may change at any time, also after somebody read this: what a session adds is
compared with nothing but the past, so a change cannot turn luck into a verdict. Only the rules of the measurement are fixed
(``PROTOCOL``, ``protocol_sha256``): a change of them is a new protocol. Protocols 1 (fixed versions) and 2 (one look on a
fixed date) were never started: the operator refused a freeze and a waiting date (2026-12-26). Nor was 3 (two sums): a check
found that it could call an agent informed that knew nothing, in a steadily rising market.

Two questions, never added up (protocol 5, 2026-12-27; protocol 4 had only the second and was never started):

* ``skill``   does the agent know the direction? Every answer, HOLD included, states the probability p of a higher bid after 60 minutes
  (``p_up_60m``). Weight w = 2p - 1; four sums over the sessions, without costs: w x (move - control), w x (move - every hour),
  w x move, and (w - its own mean w of earlier sessions) x move. The last takes a standing lean away: "always up" is lucky, not
  knowing, when a market begins to rise (a synthetic check found this before anything was registered). A few calls a day cannot answer this in a year, a number in every answer can. Beside it the calibration, the Brier score and
  the Brier score of the base probability (the share of rises in EARLIER sessions).
* the verdict on the calls (above): do BUY and SELL pay their costs?

The live reader and its data gate are in ``scorecard_live``. Nothing here is imported by the live path, and no result changes
a prompt, a weight or a strategy by itself.
"""

from __future__ import annotations

import hashlib
import json
import math
import statistics
from bisect import bisect_left
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from itertools import combinations
from typing import Any, Final
from zoneinfo import ZoneInfo

from maq_api.intelligence import counterfactual as cf
from maq_api.research.scalp_stats import Rows, block_bootstrap, session_interval
from maq_api.scalping.schedule import session_date

SCHEMA: Final = "techi-decision-scorecard/5"
AGENTS: Final = ("claude", "deepseek", "gemini", "gpt", "nvidia")
FUSION: Final = "fusion"
SUBJECTS: Final = (*AGENTS, FUSION)
SIDES: Final = {"BUY": 1, "SELL": -1}
LONDON: Final = ZoneInfo("Europe/London")

PROTOCOL: Final[dict[str, Any]] = {
    "schema": SCHEMA, "instrument": "XAUUSD", "timeframe": "M15",
    "runs": "real scheduled runs; a run started by hand is left out (its time was chosen by a person)",
    "period": {"start": "the first session after the registration", "end": None,
               "looks": "any number, at any time; every look reads the same sessions the same way"},
    "subjects": list(SUBJECTS), "horizons_minutes": [15, 60, 240], "primary_horizon_minutes": 60,
    "entry": {"from": "completion of the run (every answer is known)", "max_wait_seconds": 60},
    "exit": {"max_wait_seconds": 120, "missing": "the decision has no outcome at that horizon; counted, never filled"},
    "costs": {"spread": "observed, on the paying side", "slippage_per_side": 0.05, "commission": 0.0,
              "note": "price units per ounce; the Intraday account has no commission"},
    "unit": "ATR14 of M15: the mean of the last 14 true ranges of the completed bars recorded with the run; never the "
            "number shown to the agents, whose definition may change",
    "control": "same London hour, all decisions of EARLIER sessions whose move had ended before this decision; fewer than 20 of them: every hour of earlier sessions; still "
               "fewer: the decision only warms the control up and is not measured. The mean of every hour is the second control",
    "probability": {
        "field": "p_up_60m", "means": "probability that the bid is higher 60 minutes after the entry quote", "answers": "every valid answer that "
        "gives it, HOLD included; a missing one is counted, never filled",
        "sums": "(2p - 1) x (move - control), (2p - 1) x (move - mean of every hour), (2p - 1) x move, (2p - 1 - its own mean "
                "over the answers of EARLIER sessions, at least 20) x move; no costs; all four must cross",
        "brier": "mean of (p - rise)^2; rise = 1 when the bid is higher, else 0",
        "base": "the share of rises in EARLIER sessions, ended before the answer; the fixed 0.5 is shown beside it",
        "describes_only": ["brier", "calibration", "agreement with the call"],
    },
    "statistics": {"unit": "the sum over one session of edge_net, of edge_every and of gross - cost: all three must cross", "boundary": "normal mixture, valid at every look together",
                   "spread": "the larger of: the squared session sums; the squared single answers times the most answers whose 60 minutes run at the same time in that session (an agent may size an answer by how its earlier ones went, so session sums alone are not enough)",
                   "mixture_sessions": 10, "alpha_one_sided": 0.025, "correction": "alpha / 11 tests: the calls of 6 subjects, the probability of 5 agents", "min_sessions": 20,
                   "resamples": 2000, "ci": 0.95, "version_min_votes": 100, "version_min_sessions": 20},
    "verdicts": {
        "carries_information": "all three sums crossed the upper boundary: may be PROPOSED for a shadow experiment. It is about the "
                               "agent as operated so far, not about its latest version",
        "does_not_pay": "all three sums crossed the lower boundary: its calls, taken alone, do not pay their costs; leaving the agent out "
                        "of the fusion needs its own test",
        "not_known_yet": "neither; reported as such, never as 'almost'",
        "too_few_sessions": "calls (or probabilities) in fewer sessions than the minimum",
        "knows_direction": "skill only: all four sums crossed the upper boundary. It says nothing about costs",
        "wrong_direction": "skill only: all four sums crossed the lower boundary. The numbers are never turned round for use",
    },
    "verdict_stands": "a verdict carries the session it was reached in and stays until the other boundary is crossed; the present "
                      "strength is shown beside it",
    "views": ["day", "week", "month", "cumulative"],
    "views_note": "only the cumulative view has a verdict; day, week and month describe",
    "secondary": "15 and 240 minutes, hit rate, confidence, Brier score, calibration, HOLD quality, fusion contribution, pairs, plans, "
                 "versions, views and baselines describe; they carry no verdict and no p-value",
    "fusion_contribution": "only decisions whose recorded rules can be replayed, count these five agents alone and give "
                           "the recorded decision again",
    "changes": "models, prompts, schemas, snapshot fields, fusion rules and settings may change at any time and for any reason. "
               "Every valid answer counts for its agent and names its version",
    "versions": "one version = model, prompt, schema, request format, request epoch and snapshot fields of an answer; of a "
                "fused decision its fusion configuration. A version with version_min_votes calls in version_min_sessions "
                "sessions is described on its own. Two versions lived in different markets: their difference is no test",
    "forbidden_use": ["automatic change of a prompt, a weight, a threshold or the quorum", "strategy research", "Learning",
                      "risk settings", "hold-out evaluation"],
}  # fmt: skip
PRIMARY: Final[int] = PROTOCOL["primary_horizon_minutes"]
HORIZONS: Final[tuple[int, ...]] = tuple(PROTOCOL["horizons_minutes"])
MAX_PLAN_MINUTES: Final = 240
MIN_CONTROL: Final = 20
MIN_PAIR: Final = 30
KEPT: Final = {"day": 10, "week": 8, "month": 12}
TESTS: Final = len(SUBJECTS) + len(AGENTS)
PROBABILITY_BINS: Final = ((0.0, 0.35), (0.35, 0.45), (0.45, 0.55), (0.55, 0.65), (0.65, 1.0001))
CONFIDENCE_BINS: Final = ((0.0, 0.5), (0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 1.0001))

Fuse = Callable[[list[dict[str, Any]]], str]
#: the fusion rules a run recorded -> their replay, or None when they cannot be replayed
Replay = Callable[[Mapping[str, Any]], Fuse | None]


def protocol_sha256() -> str:
    return hashlib.sha256(json.dumps(PROTOCOL, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Vote:
    """One agent in one run. ``status``: ok | invalid | not_asked."""

    status: str
    action: str | None = None
    confidence: float | None = None
    stop: float | None = None  # distances in price units
    target: float | None = None
    ttl_minutes: float | None = None
    payload: Mapping[str, Any] | None = None  # the recorded answer, for the fusion replay only
    version: str = ""
    p_up: float | None = None  # the stated probability of a higher bid after 60 minutes


@dataclass(frozen=True)
class Decision:
    run_id: str
    t0: datetime
    bid: float
    ask: float
    atr: float
    votes: Mapping[str, Vote]
    exits: Mapping[int, tuple[float, float] | None]  # horizon -> (bid, ask)
    trend: int = 0  # +1 / -1: the sign of the last hour of completed bars; the naive baseline
    bars: Sequence[cf.Bar] = field(default_factory=tuple)  # minute bid bars after t0, for the plans
    session: str = ""
    rules: Mapping[str, Any] = field(default_factory=dict)  # the fusion rules of this run, for the replay only
    planned: Mapping[str, Mapping[str, Any]] | None = None  # agent -> its simulated plan, when the bars are not kept

    def __post_init__(self) -> None:
        if self.t0.tzinfo is None:
            raise ValueError("a decision time needs a time zone")
        if not self.session:
            object.__setattr__(self, "session", str(session_date(self.t0)))

    @property
    def hour(self) -> int:
        return self.t0.astimezone(LONDON).hour


# --------------------------------------------------------------------------- direction
@dataclass(frozen=True)
class Row:
    decision: Decision
    side: int
    gross: float
    control: float
    cost: float
    every_hour: float  # the control over every hour

    @property
    def edge_gross(self) -> float:
        return self.gross - self.control

    @property
    def edge_net(self) -> float:
        return self.edge_gross - self.cost

    @property
    def edge_every(self) -> float:
        return self.gross - self.every_hour - self.cost

    @property
    def result(self) -> float:
        """Without the control: what the call itself brought after its costs."""
        return self.gross - self.cost


class Market:
    """The moves of every decision and the same-hour control of the sessions before it, once for all subjects. ``costs``: slippage
    and commission in price units; the spread is the decision's own."""

    def __init__(self, decisions: Sequence[Decision], *, horizons: Sequence[int] = HORIZONS,
                 costs: Mapping[str, float] | None = None) -> None:  # fmt: skip
        self.decisions = [d for d in decisions if d.atr > 0]
        used = PROTOCOL["costs"] if costs is None else costs
        self.fee = 2 * float(used["slippage_per_side"]) + float(used["commission"])
        cells: dict[tuple[int, int | str | None], dict[str, tuple[float, int]]] = {}
        #: moves of a session by the time they ended: the long ones can end in the next session
        self._ends: dict[tuple[int, int | str | None, str], list[tuple[datetime, float]]] = defaultdict(list)
        for h in horizons:
            for d in self.decisions:
                if (move := self.move(d, h)) is None:
                    continue
                for hour, value in ((d.hour, move), (None, move), ("rises", float(move > 0))):
                    cell = cells.setdefault((h, hour), {})
                    total, n = cell.get(d.session, (0.0, 0))
                    cell[d.session] = (total + value, n + 1)
                    self._ends[(h, hour, d.session)].append((d.t0 + timedelta(minutes=h), value))
        self._past: dict[tuple[int, int | str | None], tuple[list[str], list[tuple[float, int]]]] = {}
        for key, cell in cells.items():
            days, sums = sorted(cell), [(0.0, 0)]
            for day in days:
                sums.append((sums[-1][0] + cell[day][0], sums[-1][1] + cell[day][1]))
            self._past[key] = (days, sums)

    @staticmethod
    def move(d: Decision, h: int) -> float | None:
        after = d.exits.get(h)
        return None if after is None else (after[0] - d.bid) / d.atr

    def control(self, d: Decision, h: int) -> float | None:
        """The mean move at this hour in EARLIER sessions, ended before this decision (every hour when there are too few); None = still warming up."""
        own = self._mean_before(d, h, d.hour)
        return self.every_hour(d, h) if own is None else own

    def every_hour(self, d: Decision, h: int) -> float | None:
        return self._mean_before(d, h, None)

    def rises(self, d: Decision, h: int) -> float | None:
        """The base probability: the share of moves that went up in EARLIER sessions, ended before this decision."""
        return self._mean_before(d, h, "rises")

    def _mean_before(self, d: Decision, h: int, hour: int | str | None) -> float | None:
        days, sums = self._past.get((h, hour), ([], [(0.0, 0)]))
        k = bisect_left(days, d.session)
        total, n = sums[k]
        for ended, move in self._ends.get((h, hour, days[k - 1]), ()) if k else ():
            if ended > d.t0:
                total, n = total - move, n - 1
        return total / n if n >= MIN_CONTROL else None

    def outcome(self, d: Decision, side: int, h: int) -> tuple[float, float] | None:
        """(gross move, cost) of a call, in ATR."""
        after = d.exits.get(h)
        if after is None or side == 0:
            return None
        spread = (d.ask - d.bid) if side > 0 else (after[1] - after[0])
        return side * (after[0] - d.bid) / d.atr, (spread + self.fee) / d.atr

    def row(self, d: Decision, side: int, h: int) -> Row | None:
        found, control, every = self.outcome(d, side, h), self.control(d, h), self.every_hour(d, h)
        return None if found is None or control is None or every is None else Row(d, side, found[0], side * control, found[1], side * every)

    def rows(self, side_of: Callable[[Decision], int], h: int) -> list[Row]:
        return [r for d in self.decisions if (r := self.row(d, side_of(d), h)) is not None]


def _boot(rows: Rows, seed: str, resamples: int, baseline: Rows | None = None) -> dict[str, Any]:
    out = block_bootstrap(rows, baseline, resamples=resamples, seed=f"scorecard:{seed}")
    return {k: out[k] for k in ("available", "estimate", "ci_low", "ci_high", "sessions", "reason") if k in out}


def _series(rows: Sequence[Row], value: Callable[[Row], float]) -> Rows:
    return [(r.decision.session, value(r)) for r in rows]


def _mean(values: Sequence[float]) -> float | None:
    return round(statistics.fmean(values), 6) if values else None


def direction(rows: Sequence[Row], seed: str, resamples: int) -> dict[str, Any]:
    if not rows:
        return {"votes": 0}
    size = statistics.fmean(abs(r.gross) for r in rows)
    cost = statistics.fmean(r.cost for r in rows)
    return {
        "votes": len(rows), "sessions": len({r.decision.session for r in rows}),
        "hit_rate": _boot(_series(rows, lambda r: float(r.gross > 0)), f"{seed}:hit", resamples),
        "hit_rate_to_pay_costs": round(0.5 + cost / (2 * size), 4) if size > 0 else None,
        "gross_atr": _mean([r.gross for r in rows]), "control_atr": _mean([r.control for r in rows]),
        "cost_atr": round(cost, 6),
        "edge_gross_atr": _boot(_series(rows, lambda r: r.edge_gross), f"{seed}:gross", resamples),
        "edge_net_atr": _boot(_series(rows, lambda r: r.edge_net), f"{seed}:net", resamples),
    }  # fmt: skip


def boundary(squares: float, sessions: int, alpha: float) -> float:
    """How far a sum of session totals gets from 0 by chance, at ANY session, with probability ``alpha`` on one side. ``squares``: the
    sum of the squared totals. A normal mixture: tight where the evidence is about ``mixture_sessions`` old, valid everywhere."""
    if sessions <= 0:
        return 0.0
    mix = PROTOCOL["statistics"]["mixture_sessions"]
    return math.sqrt(squares * (1 + mix / sessions) * (math.log((sessions + mix) / mix) + 2 * math.log(1 / (2 * alpha))))


def _at_once(times: Sequence[datetime]) -> int:
    """The most answers whose primary horizon runs at the same time."""
    seen, most = deque[datetime](), 0
    for t in sorted(times):
        while seen and t - seen[0] >= timedelta(minutes=PRIMARY):
            seen.popleft()
        seen.append(t)
        most = max(most, len(seen))
    return most


def _anytime(rows: Sequence[tuple[Decision, tuple[float, ...]]], upper: str, lower: str, *, tracks: int = 3) -> dict[str, Any]:
    """The only test of the scorecard: the session totals of the ``tracks`` sums in order, against the boundary at each of them.
    Session totals alone would do only for an agent that ignores its own day: many small winning days and a few large losing ones have
    too small squares. Single answers cannot be sized by their own outcome, so their squares count too (``_at_once``: moves overlap).
    ``strength`` is that of the weakest sum, 0 while they disagree."""
    rule = PROTOCOL["statistics"]
    alpha = rule["alpha_one_sided"] / TESTS
    totals: dict[str, list[float]] = defaultdict(lambda: [0.0] * tracks)
    single: dict[str, list[float]] = defaultdict(lambda: [0.0] * tracks)
    times: dict[str, list[datetime]] = defaultdict(list)
    for d, values in rows:
        times[d.session].append(d.t0)
        for i, value in enumerate(values):
            totals[d.session][i] += value
            single[d.session][i] += value * value
    found, since = "not_known_yet", None
    sums, squares, answers, limits, strength = [0.0] * tracks, [0.0] * tracks, [0.0] * tracks, [0.0] * tracks, 0.0
    for k, day in enumerate(sorted(totals), 1):
        sums = [s + x for s, x in zip(sums, totals[day], strict=True)]
        squares = [s + x * x for s, x in zip(squares, totals[day], strict=True)]
        together = _at_once(times[day])
        answers = [s + together * x for s, x in zip(answers, single[day], strict=True)]
        limits = [boundary(max(s, a), k, alpha) for s, a in zip(squares, answers, strict=True)]
        each = [s / limit if limit > 0 else 0.0 for s, limit in zip(sums, limits, strict=True)]
        strength = min(each) if min(each) > 0 else max(each) if max(each) < 0 else 0.0
        if k >= rule["min_sessions"] and abs(strength) >= 1:
            now = upper if strength > 0 else lower
            if now != found:
                found, since = now, day
    if len(totals) < rule["min_sessions"]:
        found = "too_few_sessions"
    n, limit = len(rows), limits[0]
    return {"verdict": found, "since": since, "sessions": len(totals),
            "strength": round(strength, 4) if limit > 0 else None,  # 1 or -1 = at the boundary
            "means": [round(s / n, 6) if n else None for s in sums],
            "range_at_every_look": [round((sums[0] - limit) / n, 6), round((sums[0] + limit) / n, 6)] if n and limit > 0 else None}  # fmt: skip


def verdict(rows: Sequence[Row]) -> dict[str, Any]:
    """Do the calls of one subject pay their costs?"""
    out = _anytime([(r.decision, (r.edge_net, r.edge_every, r.result)) for r in rows], "carries_information", "does_not_pay")
    net, every, plain = out.pop("means")
    return {**out, "calls": len(rows), "edge_net_atr": net, "edge_every_hour_atr": every, "result_atr": plain}


# --------------------------------------------------------------------------- the stated probability
def skill(market: Market, agent: str, resamples: int) -> dict[str, Any]:
    """Does the probability in every answer know the direction? The verdict is about the four sums; the rest describes."""
    answered = 0
    sums: list[tuple[Decision, tuple[float, ...]]] = []
    lean, today, day = [0.0, 0.0], [0.0, 0.0], ""  # total and count of its own weights: earlier sessions, this session
    brier, against_base, against_half = list[tuple[str, float]](), list[tuple[str, float]](), list[tuple[str, float]]()
    said: list[tuple[float, float, float]] = []  # p, rise, move
    agree = called = 0
    for d in market.decisions:
        vote = d.votes.get(agent)
        if vote is None or vote.status != "ok":
            continue
        answered += 1
        if (p := vote.p_up) is None or not 0 <= p <= 1:
            continue
        w = 2 * p - 1
        if d.session != day:
            lean, today, day = [lean[0] + today[0], lean[1] + today[1]], [0.0, 0.0], d.session
        today = [today[0] + w, today[1] + 1]
        if side := _side(d, agent):
            called += 1
            agree += side * (p - 0.5) > 0
        move, control, every, base = market.move(d, PRIMARY), market.control(d, PRIMARY), market.every_hour(d, PRIMARY), market.rises(d, PRIMARY)
        if move is None or control is None or every is None or base is None or lean[1] < MIN_CONTROL:
            continue
        rise = float(move > 0)
        own = round(w - lean[0] / lean[1], 9)  # rounded: a constant weight leaves exactly 0, or its rounding noise would be judged
        sums.append((d, (w * (move - control), w * (move - every), w * move, own * move)))
        said.append((p, rise, move))
        brier.append((d.session, (p - rise) ** 2))
        against_base.append((d.session, (base - rise) ** 2 - (p - rise) ** 2))
        against_half.append((d.session, 0.25 - (p - rise) ** 2))
    given = sum((v := d.votes.get(agent)) is not None and v.status == "ok" and v.p_up is not None for d in market.decisions)
    out: dict[str, Any] = {"answers": answered, "with_probability": given, "measured": len(sums), "calls_on_the_stated_side": [agree, called]}
    test = _anytime(sums, "knows_direction", "wrong_direction", tracks=4)
    out |= {**{k: test[k] for k in ("verdict", "since", "sessions", "strength", "range_at_every_look")},
            **dict(zip(("skill_atr", "skill_every_hour_atr", "skill_plain_atr", "skill_without_its_lean_atr"), test["means"], strict=True))}  # fmt: skip
    if not said:
        return out
    score = statistics.fmean(v for _, v in brier)
    base_score = score + statistics.fmean(v for _, v in against_base)
    bins, gap = [], 0.0
    for lo, hi in PROBABILITY_BINS:
        if part := [x for x in said if lo <= x[0] < hi]:
            stated, rose = statistics.fmean(x[0] for x in part), statistics.fmean(x[1] for x in part)
            gap += abs(stated - rose) * len(part) / len(said)
            bins.append({"from": lo, "to": min(hi, 1.0), "answers": len(part), "stated": round(stated, 4), "rose": round(rose, 4)})
    return out | {
        "distinct_values": len({round(x[0], 4) for x in said}), "rose": round(statistics.fmean(x[1] for x in said), 4),
        "brier": round(score, 4), "brier_of_the_base_probability": round(base_score, 4), "brier_of_one_half": 0.25,
        "brier_skill": round(1 - score / base_score, 4) if base_score > 0 else None,
        "better_than_the_base_by": _boot(against_base, f"{agent}:brier", resamples),
        "better_than_one_half_by": _boot(against_half, f"{agent}:half", resamples),
        "calibration_gap": round(gap, 4), "calibration": bins,
        "rank_correlation_with_the_move": correlation(_ranks([x[0] for x in said]), _ranks([x[2] for x in said])),
    }  # fmt: skip


def _bucket(session: str, view: str) -> str:
    day = date.fromisoformat(session)
    return session if view == "day" else (day - timedelta(days=day.weekday())).isoformat() if view == "week" else session[:7]


def views(primary: Mapping[str, Sequence[Row]]) -> dict[str, list[dict[str, Any]]]:
    """The latest days, weeks (their Monday) and months of every subject. They describe: no verdict."""
    out: dict[str, list[dict[str, Any]]] = {}
    for view, keep in KEPT.items():
        cells: dict[str, dict[str, list[Row]]] = defaultdict(lambda: defaultdict(list))
        for s, rows in primary.items():
            for r in rows:
                cells[_bucket(r.decision.session, view)][s].append(r)
        out[view] = [{"from": key, "subjects": {s: {
            "calls": len(rows), "sessions": len({r.decision.session for r in rows}),
            "hit_rate": _mean([float(r.gross > 0) for r in rows]), "edge_net_atr": session_interval(_series(rows, lambda r: r.edge_net)),
        } for s, rows in sorted(cells[key].items())}} for key in sorted(cells)[-keep:]]  # fmt: skip
    return out


def versions(market: Market, subject: str, rows: Sequence[Row], resamples: int) -> dict[str, Any]:
    """What each version of an agent did. Description only: a later version met another market."""
    rule = PROTOCOL["statistics"]
    answers: dict[str, list[Decision]] = {}
    for d in market.decisions:
        vote = d.votes.get(subject)
        if vote is not None and vote.status == "ok":
            answers.setdefault(vote.version, []).append(d)
    out = []
    for version, seen in answers.items():  # in the order of their first answer
        own = [r for r in rows if r.decision.votes[subject].version == version]
        days = len({r.decision.session for r in own})
        row: dict[str, Any] = {"version": version, "first": seen[0].t0.isoformat(), "last": seen[-1].t0.isoformat(),
                               "answers": len(seen), "votes": len(own), "sessions": days}  # fmt: skip
        if len(own) >= rule["version_min_votes"] and days >= rule["version_min_sessions"]:
            for name, value in (("hit_rate", lambda r: float(r.gross > 0)), ("edge_net_atr", lambda r: r.edge_net)):
                row[name] = _boot(_series(own, value), f"{subject}:{version}:{name}", resamples)
        out.append(row)
    latest = max(out, key=lambda x: str(x["last"]), default=None)
    return {"count": len(out), "latest": latest and latest["version"],
            "latest_share_of_votes": round(latest["votes"] / len(rows), 4) if latest and rows else None, "each": out}  # fmt: skip


# --------------------------------------------------------------------------- confidence, HOLD, plans
def _ranks(values: Sequence[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return out


def correlation(a: Sequence[float], b: Sequence[float]) -> float | None:
    if len(a) < 3 or len(set(a)) < 2 or len(set(b)) < 2:
        return None
    return round(statistics.correlation(a, b), 4)


def confidence(rows: Sequence[Row], agent: str) -> dict[str, Any]:
    """The live prompt does not define ``confidence`` as a probability: the Brier score reads it as one, the rank
    correlation only asks whether a higher number was followed by a better result."""
    pairs = [(float(c), float(r.gross > 0), r.edge_net) for r in rows
             if (c := r.decision.votes[agent].confidence) is not None]  # fmt: skip
    if not pairs:
        return {"votes": 0}
    base = statistics.fmean(w for _, w, _ in pairs)
    brier = statistics.fmean((c - w) ** 2 for c, w, _ in pairs)
    reference = base * (1 - base)
    bins = []
    gap = 0.0
    for lo, hi in CONFIDENCE_BINS:
        part = [p for p in pairs if lo <= p[0] < hi]
        if part:
            said, right = statistics.fmean(p[0] for p in part), statistics.fmean(p[1] for p in part)
            gap += abs(said - right) * len(part) / len(pairs)
            bins.append({"from": lo, "to": min(hi, 1.0), "votes": len(part), "stated": round(said, 4),
                         "right": round(right, 4), "edge_net_atr": _mean([p[2] for p in part])})  # fmt: skip
    return {
        "votes": len(pairs), "brier": round(brier, 4), "brier_of_the_base_rate": round(reference, 4),
        "skill": round(1 - brier / reference, 4) if reference > 0 else None, "calibration_gap": round(gap, 4),
        "rank_correlation_with_edge": correlation(_ranks([p[0] for p in pairs]), _ranks([p[2] for p in pairs])),
        "bins": bins,
    }  # fmt: skip


def _side(d: Decision, agent: str) -> int:
    vote = d.votes.get(agent)
    return SIDES.get(vote.action or "", 0) if vote is not None and vote.status == "ok" else 0


def _held(d: Decision, agent: str) -> bool:
    vote = d.votes.get(agent)
    return vote is not None and vote.status == "ok" and vote.action == "HOLD"


def hold_quality(market: Market, agent: str, resamples: int) -> dict[str, Any]:
    """Some move could have been traded after almost every HOLD, in hindsight: that number alone says nothing. A good
    HOLD shows (1) smaller moves after it than after the agent's own calls and (2) that the calls of the others which it
    did not join lost."""
    held, called, against = [], [], []
    for d in market.decisions:
        move = Market.move(d, PRIMARY)
        if move is None:
            continue
        if _held(d, agent):
            held.append((d.session, abs(move)))
            others = sum(_side(d, a) for a in AGENTS if a != agent)
            row = market.row(d, (others > 0) - (others < 0), PRIMARY)
            if row is not None:
                against.append((d.session, row.edge_net))
        elif _side(d, agent):
            called.append((d.session, abs(move)))
    return {
        "holds": len(held), "move_after_hold_atr": _mean([v for _, v in held]),
        "move_after_call_atr": _mean([v for _, v in called]),
        "difference_atr": _boot(held, f"{agent}:hold", resamples, called) if held and called else None,
        "calls_of_others_not_joined": {"votes": len(against),
            "edge_net_atr": _boot(against, f"{agent}:against", resamples) if against else None},
    }  # fmt: skip


def _walk_plan(side: cf.Side, d: Decision, costs: cf.Costs, plan: cf.Plan, horizon: int) -> cf.HorizonResult | None:
    """None when the minutes end (the daily break, a gap) before the plan did. A stop or target met before counts."""
    r = cf.evaluate(side, d.t0, d.bid, d.bars, costs, plan, (horizon,)).horizons[0]
    if r.status == "ok":
        return r
    run: list[cf.Bar] = []
    for bar in d.bars:
        if bar.time - (run[-1].time if run else d.t0) > timedelta(minutes=1):
            break
        run.append(bar)
    if not run:
        return None
    r = cf.evaluate(side, d.t0, d.bid, run, costs, plan, (min(horizon, len(run)),)).horizons[0]
    return r if r.status == "ok" and r.exit in ("stop", "target") else None


def plan_result(d: Decision, agent: str) -> dict[str, Any] | None:
    """The agent's own stop, target and time limit on the minute bars of the decision; None = it called nothing."""
    side = _side(d, agent)
    if not side:
        return None
    v = d.votes[agent]
    if not v.stop or v.stop <= 0 or not v.target or v.target <= 0 or not v.ttl_minutes or v.ttl_minutes < 1:
        return {"skipped": "no_usable_plan"}
    costs = cf.Costs(spread=d.ask - d.bid, slippage=PROTOCOL["costs"]["slippage_per_side"],
                     commission=PROTOCOL["costs"]["commission"])  # fmt: skip
    r = _walk_plan("BUY" if side > 0 else "SELL", d, costs, cf.Plan(v.stop, v.target), int(min(v.ttl_minutes, MAX_PLAN_MINUTES)))
    if r is None:
        return {"skipped": "not_enough_minutes"}
    return {"net_r": float(r.net_r or 0.0), "exit": str(r.exit), "ambiguous": bool(r.ambiguous)}


def plans(market: Market, agent: str, resamples: int) -> dict[str, Any]:
    """The agent's own plans, simulated (cut at 240 minutes), in R of their stop."""
    found = [(d.session, r) for d in market.decisions
             if (r := plan_result(d, agent) if d.planned is None else d.planned.get(agent)) is not None]  # fmt: skip
    results = [(s, r) for s, r in found if "skipped" not in r]
    rows = [(s, float(r["net_r"])) for s, r in results]
    return {
        "kind": "simulated plan, not a PAPER or real trade", "plans": len(rows),
        "skipped": dict(Counter(str(r["skipped"]) for _, r in found if "skipped" in r)),
        "exits": dict(Counter(str(r["exit"]) for _, r in results)), "ambiguous": sum(bool(r["ambiguous"]) for _, r in results),
        "net_r": _boot(rows, f"{agent}:plan", resamples) if rows else None,
    }  # fmt: skip


# --------------------------------------------------------------------------- fusion and pairs
def rules_replay(replay: Replay | None, rules: Mapping[str, Any]) -> Fuse | None:
    """None also when building it fails: a secondary figure must never cost the report."""
    if replay is None:
        return None
    try:
        return replay(rules)
    except Exception:
        return None


def _fused_again(fuse: Fuse, answers: Sequence[dict[str, Any]]) -> str | None:
    try:
        return fuse(list(answers))
    except Exception:
        return None


def fusion_contribution(market: Market, replay: Replay | None, resamples: int) -> dict[str, Any]:
    """Each decision fused again without one agent, under the rules its run recorded. ``only_with``: signals this agent
    made possible; ``only_without``: signals it prevented. Decisions whose rules are gone or which the replay does not
    reproduce are counted and left out."""
    if replay is None:
        return {"available": False, "reason": "no fusion replay handed in"}
    usable: list[tuple[Decision, dict[str, dict[str, Any]], str, Fuse]] = []
    not_reproduced = no_rules = 0
    for d in market.decisions:
        recorded = d.votes.get(FUSION)
        answers = {a: dict(v.payload) for a in AGENTS if (v := d.votes.get(a)) and v.status == "ok" and v.payload}
        if recorded is None or recorded.status != "ok" or not answers:
            continue
        fuse = rules_replay(replay, d.rules)
        if fuse is None:
            no_rules += 1
            continue
        if _fused_again(fuse, list(answers.values())) != recorded.action:
            not_reproduced += 1
            continue
        usable.append((d, answers, str(recorded.action), fuse))
    out: dict[str, Any] = {"available": True, "decisions": len(usable), "not_reproduced": not_reproduced,
                           "rules_not_available": no_rules, "agents": {}}  # fmt: skip
    for agent in AGENTS:
        groups: dict[str, Rows] = defaultdict(list)
        counts: Counter[str] = Counter()
        for d, answers, action, fuse in usable:
            if agent not in answers:
                continue
            rest = [a for k, a in answers.items() if k != agent]
            without = _fused_again(fuse, rest) if rest else "HOLD"
            if without is None:
                counts["not_replayable"] += 1
                continue
            if without == action:
                counts["unchanged"] += 1
                continue
            kind = "only_without" if action == "HOLD" else "only_with" if without == "HOLD" else "flipped"
            counts[kind] += 1
            row = market.row(d, SIDES[without if kind == "only_without" else action], PRIMARY)
            if row is not None:
                groups[kind].append((d.session, row.edge_net))
        out["agents"][agent] = {"counts": dict(counts), "edge_net_atr": {
            k: _boot(rows, f"{agent}:{k}", resamples) for k, rows in sorted(groups.items())}}  # fmt: skip
    return out


def pairs(market: Market) -> list[dict[str, Any]]:
    """Do two agents fail together? Two calls on the same side at the same moment are right or wrong together by
    construction, so the error correlation is read beside the share of equal sides and the correlation of the results
    over every decision both answered (a HOLD counts 0)."""
    out = []
    for a, b in combinations(AGENTS, 2):
        both = [d for d in market.decisions if Market.move(d, PRIMARY) is not None
                and all((v := d.votes.get(x)) is not None and v.status == "ok" for x in (a, b))]  # fmt: skip
        actions = [(str(d.votes[a].action), str(d.votes[b].action)) for d in both]
        n = len(both)
        called = [d for d in both if _side(d, a) and _side(d, b)]
        row: dict[str, Any] = {"pair": [a, b], "decisions": n, "both_called": len(called)}
        if n >= MIN_PAIR:
            seen = sum(x == y for x, y in actions) / n
            left, right = Counter(x for x, _ in actions), Counter(y for _, y in actions)
            chance = sum(left[k] * right[k] for k in left) / (n * n)
            row["same_answer"] = round(seen, 4)
            row["agreement_beyond_chance"] = round((seen - chance) / (1 - chance), 4) if chance < 1 else None
            move = {id(d): Market.move(d, PRIMARY) or 0.0 for d in both}
            row["result_correlation"] = correlation([_side(d, a) * move[id(d)] for d in both],
                                                    [_side(d, b) * move[id(d)] for d in both])  # fmt: skip
        if len(called) >= MIN_PAIR:
            row["same_side"] = round(sum(_side(d, a) == _side(d, b) for d in called) / len(called), 4)
            wrong = [[float(_side(d, x) * (Market.move(d, PRIMARY) or 0.0) <= 0) for d in called] for x in (a, b)]
            row["error_correlation"] = correlation(*wrong)
        out.append(row)
    return out


# --------------------------------------------------------------------------- the report
def frequency(decisions: Sequence[Decision], subject: str) -> dict[str, Any]:
    status: Counter[str] = Counter()
    action: Counter[str] = Counter()
    for d in decisions:
        vote = d.votes.get(subject) or Vote("not_asked")
        status[vote.status] += 1
        if vote.status == "ok":
            action[str(vote.action)] += 1
    n = sum(action.values())
    return {"decisions": len(decisions), "status": dict(status), "actions": {k: action[k] for k in ("BUY", "SELL", "HOLD")},
            "share": {k: round(action[k] / n, 4) if n else None for k in ("BUY", "SELL", "HOLD")}}  # fmt: skip


def evaluate(decisions: Sequence[Decision], *, replay: Replay | None = None,
             resamples: int = PROTOCOL["statistics"]["resamples"]) -> dict[str, Any]:  # fmt: skip
    if len({d.run_id for d in decisions}) != len(decisions):
        raise ValueError("a decision is listed twice")
    decisions = sorted(decisions, key=lambda d: (d.t0, d.run_id))
    market = Market(decisions)
    primary = {s: market.rows(lambda d, s=s: _side(d, s), PRIMARY) for s in SUBJECTS}  # type: ignore[misc]
    subjects: dict[str, Any] = {}
    for s in SUBJECTS:
        block: dict[str, Any] = {"frequency": frequency(decisions, s), **verdict(primary[s]), "direction": {
            str(h): direction(primary[s] if h == PRIMARY else market.rows(lambda d, s=s: _side(d, s), h), f"{s}:{h}", resamples)  # type: ignore[misc]
            for h in HORIZONS}, "versions": versions(market, s, primary[s], resamples)}  # fmt: skip
        if s != FUSION:
            block |= {"skill": skill(market, s, resamples), "confidence": confidence(primary[s], s), "hold": hold_quality(market, s, resamples),
                      "plan": plans(market, s, resamples)}  # fmt: skip
        subjects[s] = block
    same = {s: [r for r in market.rows(lambda d: d.trend, PRIMARY) if _side(r.decision, s)] for s in SUBJECTS}
    return {
        "schema": SCHEMA, "protocol_sha256": protocol_sha256(),
        "measure": "fixed-horizon forecast; NOT a trading result. 'plan' is a simulation. PAPER results are elsewhere",
        "decisions": len(decisions), "sessions": len({d.session for d in decisions}),
        "without_outcome": {str(h): sum(d.exits.get(h) is None for d in decisions) for h in HORIZONS},
        "without_atr": len(decisions) - len(market.decisions),
        "warming_up": sum(market.control(d, PRIMARY) is None for d in market.decisions),
        "subjects": subjects, "views": views(primary),
        "baselines": {
            "last_hour_trend": direction(market.rows(lambda d: d.trend, PRIMARY), "trend", resamples),
            "always_buy": direction(market.rows(lambda d: 1, PRIMARY), "buy", resamples),
            "agent_minus_trend_at_its_own_calls": {
                s: _boot(_series(primary[s], lambda r: r.edge_net), f"{s}:vs", resamples,
                         _series(same[s], lambda r: r.edge_net)) if primary[s] and same[s] else None
                for s in SUBJECTS}},
        "fusion_contribution": fusion_contribution(market, replay, resamples),
        "pairs": pairs(market),
        "restrictions": {"automatic_change": False, "learning": False, "strategy_research": False},
    }  # fmt: skip


# --------------------------------------------------------------------------- an offline dataset
def from_dataset(dataset: Mapping[str, Any]) -> list[Decision]:
    """``{"instrument", "source", "authorization_ref", "decisions": [...]}``: synthetic or explicitly authorized data
    only (``counterfactual.check_data_access``: nothing on or after 2026-08-10)."""
    times = [_time(raw["t0"]) for raw in dataset["decisions"]]
    if times:  # the gate comes before any price is read
        cf.check_data_access(source=str(dataset.get("source")), instrument=str(dataset.get("instrument")),
                             start=min(times), end=max(times) + timedelta(minutes=max(HORIZONS)),
                             authorization_ref=dataset.get("authorization_ref"))  # fmt: skip
    out = []
    for t0, raw in zip(times, dataset["decisions"], strict=True):
        out.append(Decision(
            run_id=str(raw["run_id"]), t0=t0, bid=float(raw["bid"]), ask=float(raw["ask"]), atr=float(raw["atr"]),
            trend=int(raw.get("trend") or 0),
            votes={k: Vote(**v) for k, v in raw["votes"].items()},
            exits={int(h): None if e is None else (float(e[0]), float(e[1])) for h, e in raw["exits"].items()},
            rules=dict(raw.get("rules") or {}),
            bars=tuple(cf.Bar(t0 + timedelta(minutes=i), *map(float, b)) for i, b in enumerate(raw.get("bars") or [])),
        ))  # fmt: skip
    return out


def _time(value: Any) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
