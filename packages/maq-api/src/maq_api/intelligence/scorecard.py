"""A7 decision scorecard (``techi-decision-scorecard/2``): does an AI agent's vote carry information? Offline, pure.

Every recorded vote is measured, traded or not. Three things are kept apart and never added up:

* ``direction``  a FORECAST measure: the move from the first quote after the answers to a fixed time later. It is not a
  trade: nobody holds a position for exactly 60 minutes without a stop.
* ``plan``       a SIMULATION of the agent's own stop, target and time limit (``counterfactual.evaluate``, stop first).
  It is not a trade either: the live entry widens stops, picks one plan and may refuse it.
* PAPER results  are not here at all: ``services.ai_diagnostics`` reads them from the ledger.

Direction, for a vote with side s at decision t0 and horizon h (all in units of ATR14 of M15, computed here):
  gross      = s x (bid[t0 + h] - bid[t0])
  control    = s x (mean move at the same London hour over ALL decisions of OTHER sessions): the drift anybody had
  edge_gross = gross - control
  edge_net   = edge_gross - cost; cost = the spread on the paying side (BUY at the entry, SELL at the exit) + slippage
Primary endpoint: mean ``edge_net`` at 60 minutes. Whole sessions are resampled (``scalp_stats.block_bootstrap``: votes
of one session overlap), Holm over the six subjects (five agents and the fused decision), one-sided 0.025.

Development goes on while it measures: an agent is judged AS OPERATED, all its versions together, and every vote names
its version. Only the rules of the measurement are fixed (``PROTOCOL``, ``protocol_sha256``): a change of them is a new
protocol. Protocol 1 needed fixed versions; the operator refused that (2026-12-26) and it was never started. The live reader and its data gate are in
``scorecard_live``. Nothing here is imported by the live path, and no result may change a prompt, a weight or a strategy.
"""

from __future__ import annotations

import hashlib
import json
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from itertools import combinations
from typing import Any, Final
from zoneinfo import ZoneInfo

from maq_api.intelligence import counterfactual as cf
from maq_api.research.scalp_stats import Rows, block_bootstrap, holm
from maq_api.scalping.schedule import session_date

SCHEMA: Final = "techi-decision-scorecard/2"
AGENTS: Final = ("claude", "deepseek", "gemini", "gpt", "nvidia")
FUSION: Final = "fusion"
SUBJECTS: Final = (*AGENTS, FUSION)
SIDES: Final = {"BUY": 1, "SELL": -1}
LONDON: Final = ZoneInfo("Europe/London")

PROTOCOL: Final[dict[str, Any]] = {
    "schema": SCHEMA, "instrument": "XAUUSD", "timeframe": "M15",
    "runs": "real scheduled runs; a run started by hand is left out (its time was chosen by a person)",
    "period": {"start": "2027-01-04T00:00:00+00:00", "end": "2027-04-05T00:00:00+00:00", "weeks": 13,
               "looks": 1, "look_not_before": "2027-04-06T00:00:00+00:00"},
    "subjects": list(SUBJECTS), "horizons_minutes": [15, 60, 240], "primary_horizon_minutes": 60,
    "entry": {"from": "completion of the run (every answer is known)", "max_wait_seconds": 60},
    "exit": {"max_wait_seconds": 120, "missing": "the decision has no outcome at that horizon; counted, never filled"},
    "costs": {"spread": "observed, on the paying side", "slippage_per_side": 0.05, "commission": 0.0,
              "note": "price units per ounce; the Intraday account has no commission"},
    "unit": "ATR14 of M15: the mean of the last 14 true ranges of the completed bars recorded with the run; never the "
            "number shown to the agents, whose definition may change",
    "control": "same London hour, all decisions of other sessions; fewer than 20 of them: every hour of other sessions",
    "statistics": {"resampling": "whole sessions", "resamples": 10000, "ci": 0.95, "correction": "Holm over 6 subjects",
                   "alpha_one_sided": 0.025, "min_votes": 200, "min_sessions": 40, "min_share_per_third": 0.15,
                   "version_min_votes": 100, "version_min_sessions": 20},
    "verdicts": {
        "carries_information": "adjusted p of edge_net <= 0 is at most alpha: may be PROPOSED for a shadow experiment. It "
                               "is about the agent as operated in the period, not about its latest version",
        "does_not_pay": "adjusted p of edge_net >= 0 is at most alpha: its calls, taken alone, do not pay their costs; "
                        "leaving the agent out of the fusion needs its own test",
        "inconclusive": "neither; reported as such, never as 'almost'",
        "not_enough_votes": "fewer votes or sessions than the minimum: no test",
        "votes_not_spread": "a third of the period, by date, holds less than min_share_per_third of the votes: no test (an agent "
                            "silenced or added because of how it did would create false verdicts)",
    },
    "secondary": "15 and 240 minutes, hit rate, confidence, HOLD quality, fusion contribution, pairs, plans, "
                 "versions and baselines describe; they carry no verdict and no p-value",
    "fusion_contribution": "only decisions whose recorded rules can be replayed, count these five agents alone and give "
                           "the recorded decision again",
    "changes": "models, prompts, schemas, snapshot fields, fusion rules and settings may change at any time. Every valid "
               "answer counts for its agent and names its version; no change may follow from this measurement, which is "
               "blind until its one look",
    "versions": "one version = model, prompt, schema, request format, request epoch and snapshot fields of an answer; of a "
                "fused decision its fusion configuration. A version with version_min_votes calls in version_min_sessions "
                "sessions is described on its own. Two versions lived in different markets: their difference is no test",
    "forbidden_use": ["prompt changes or tuning", "fusion weights, thresholds or quorum", "strategy research",
                      "Learning", "risk settings", "hold-out evaluation"],
}  # fmt: skip
PRIMARY: Final[int] = PROTOCOL["primary_horizon_minutes"]
HORIZONS: Final[tuple[int, ...]] = tuple(PROTOCOL["horizons_minutes"])
MAX_PLAN_MINUTES: Final = 240
MIN_CONTROL: Final = 20
MIN_PAIR: Final = 30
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

    @property
    def edge_gross(self) -> float:
        return self.gross - self.control

    @property
    def edge_net(self) -> float:
        return self.edge_gross - self.cost


class Market:
    """The moves of every decision and the same-hour control, once for all subjects."""

    def __init__(self, decisions: Sequence[Decision]) -> None:
        self.decisions = [d for d in decisions if d.atr > 0]
        self._hour: dict[tuple[int, int], dict[str, tuple[float, int]]] = {}
        self._all: dict[int, dict[str, tuple[float, int]]] = {}
        for h in HORIZONS:
            for d in self.decisions:
                move = self.move(d, h)
                if move is None:
                    continue
                for cell in (self._hour.setdefault((h, d.hour), {}), self._all.setdefault(h, {})):
                    total, n = cell.get(d.session, (0.0, 0))
                    cell[d.session] = (total + move, n + 1)
        self._sums = {id(c): (sum(t for t, _ in c.values()), sum(n for _, n in c.values()))
                      for c in (*self._hour.values(), *self._all.values())}  # fmt: skip

    @staticmethod
    def move(d: Decision, h: int) -> float | None:
        after = d.exits.get(h)
        return None if after is None else (after[0] - d.bid) / d.atr

    def control(self, d: Decision, h: int) -> float:
        """The mean move at this hour in OTHER sessions (every hour when there are too few)."""
        for cell in (self._hour.get((h, d.hour)), self._all.get(h)):
            if not cell:
                continue
            total, n = self._sums[id(cell)]
            own, k = cell.get(d.session, (0.0, 0))
            if n - k >= MIN_CONTROL or (cell is self._all.get(h) and n > k):
                return (total - own) / (n - k)
        return 0.0

    def row(self, d: Decision, side: int, h: int) -> Row | None:
        after = d.exits.get(h)
        if after is None or side == 0:
            return None
        spread = (d.ask - d.bid) if side > 0 else (after[1] - after[0])
        costs = PROTOCOL["costs"]
        cost = spread + 2 * costs["slippage_per_side"] + costs["commission"]
        return Row(d, side, side * (after[0] - d.bid) / d.atr, side * self.control(d, h), cost / d.atr)

    def rows(self, side_of: Callable[[Decision], int], h: int) -> list[Row]:
        return [r for d in self.decisions if (r := self.row(d, side_of(d), h)) is not None]


def _boot(rows: Rows, seed: str, resamples: int, baseline: Rows | None = None) -> dict[str, Any]:
    out = block_bootstrap(rows, baseline, resamples=resamples, seed=f"scorecard:{seed}")
    return {k: out[k] for k in ("available", "estimate", "ci_low", "ci_high", "p_le_zero", "sessions", "reason") if k in out}


def _shown(boot: dict[str, Any]) -> dict[str, Any]:
    """A secondary figure: its interval, never its p-value."""
    return {k: v for k, v in boot.items() if k != "p_le_zero"}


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
        "hit_rate": _shown(_boot(_series(rows, lambda r: float(r.gross > 0)), f"{seed}:hit", resamples)),
        "hit_rate_to_pay_costs": round(0.5 + cost / (2 * size), 4) if size > 0 else None,
        "gross_atr": _mean([r.gross for r in rows]), "control_atr": _mean([r.control for r in rows]),
        "cost_atr": round(cost, 6),
        "edge_gross_atr": _shown(_boot(_series(rows, lambda r: r.edge_gross), f"{seed}:gross", resamples)),
        "edge_net_atr": _shown(_boot(_series(rows, lambda r: r.edge_net), f"{seed}:net", resamples)),
    }  # fmt: skip


def _shares(rows: Sequence[Row], period: tuple[date, date]) -> list[float]:
    """The share of the votes in each third of the period BY DATE: days without any run count, or an outage (or a
    schedule stopped because of the results) would shrink the period and pass. ``period``: first day, day after the last."""
    start, days = period[0], max(1, (period[1] - period[0]).days)
    seen = Counter(min(2, max(0, (date.fromisoformat(r.decision.session) - start).days * 3 // days)) for r in rows)
    return [round(seen[k] / len(rows), 4) if rows else 0.0 for k in range(3)]


def verdicts(primary: Mapping[str, Sequence[Row]], resamples: int,
             period: tuple[date, date]) -> dict[str, dict[str, Any]]:  # fmt: skip
    """The only tests of the scorecard. A subject that is not tested still counts in the correction (p = 1)."""
    rule = PROTOCOL["statistics"]
    p_up: dict[str, float] = {}
    p_down: dict[str, float] = {}
    refused: dict[str, str | None] = {}
    shares: dict[str, list[float]] = {}
    for s in SUBJECTS:
        rows = primary.get(s) or []
        shares[s] = _shares(rows, period)
        few = len(rows) < rule["min_votes"] or len({r.decision.session for r in rows}) < rule["min_sessions"]
        uneven = min(shares[s]) < rule["min_share_per_third"]
        refused[s] = "not_enough_votes" if few else "votes_not_spread" if uneven else None
        p_up[s] = p_down[s] = 1.0
        if refused[s] is None:
            p_up[s] = _boot(_series(rows, lambda r: r.edge_net), f"{s}:up", resamples)["p_le_zero"]
            p_down[s] = _boot(_series(rows, lambda r: -r.edge_net), f"{s}:down", resamples)["p_le_zero"]
    up, down = holm(p_up), holm(p_down)
    out = {}
    for s in SUBJECTS:
        if (reason := refused[s]) is not None:
            verdict = reason
        elif up[s] <= rule["alpha_one_sided"]:
            verdict = "carries_information"
        elif down[s] <= rule["alpha_one_sided"]:
            verdict = "does_not_pay"
        else:
            verdict = "inconclusive"
        out[s] = {"verdict": verdict, "p_adjusted_positive": up[s], "p_adjusted_negative": down[s],
                  "votes_by_third": shares[s]}  # fmt: skip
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
                row[name] = _shown(_boot(_series(own, value), f"{subject}:{version}:{name}", resamples))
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
        "difference_atr": _shown(_boot(held, f"{agent}:hold", resamples, called)) if held and called else None,
        "calls_of_others_not_joined": {"votes": len(against),
            "edge_net_atr": _shown(_boot(against, f"{agent}:against", resamples)) if against else None},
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


def plans(market: Market, agent: str, resamples: int) -> dict[str, Any]:
    """The agent's own stop, target and time limit, simulated on minute bars (cut at 240 minutes), in R of its stop."""
    results: list[tuple[str, cf.HorizonResult]] = []
    skipped: Counter[str] = Counter()
    for d in market.decisions:
        side = _side(d, agent)
        if not side:
            continue
        v = d.votes[agent]
        if not v.stop or v.stop <= 0 or not v.target or v.target <= 0 or not v.ttl_minutes or v.ttl_minutes < 1:
            skipped["no_usable_plan"] += 1
            continue
        horizon = int(min(v.ttl_minutes, MAX_PLAN_MINUTES))
        costs = cf.Costs(spread=d.ask - d.bid, slippage=PROTOCOL["costs"]["slippage_per_side"],
                         commission=PROTOCOL["costs"]["commission"])  # fmt: skip
        r = _walk_plan("BUY" if side > 0 else "SELL", d, costs, cf.Plan(v.stop, v.target), horizon)
        if r is None:
            skipped["not_enough_minutes"] += 1
            continue
        results.append((d.session, r))
    rows = [(s, float(r.net_r or 0.0)) for s, r in results]
    return {
        "kind": "simulated plan, not a PAPER or real trade", "plans": len(rows), "skipped": dict(skipped),
        "exits": dict(Counter(str(r.exit) for _, r in results)), "ambiguous": sum(r.ambiguous for _, r in results),
        "net_r": _shown(_boot(rows, f"{agent}:plan", resamples)) if rows else None,
    }  # fmt: skip


# --------------------------------------------------------------------------- fusion and pairs
def rules_replay(replay: Replay | None, rules: Mapping[str, Any]) -> Fuse | None:
    """None also when building it fails: a secondary figure must never cost the one look."""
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
            k: _shown(_boot(rows, f"{agent}:{k}", resamples)) for k, rows in sorted(groups.items())}}  # fmt: skip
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


def evaluate(decisions: Sequence[Decision], *, replay: Replay | None = None, period: tuple[date, date] | None = None,
             resamples: int = PROTOCOL["statistics"]["resamples"]) -> dict[str, Any]:  # fmt: skip
    """``period``: first day and day after the last; an offline dataset without one is judged over its own days."""
    if len({d.run_id for d in decisions}) != len(decisions):
        raise ValueError("a decision is listed twice")
    decisions = sorted(decisions, key=lambda d: (d.t0, d.run_id))
    market = Market(decisions)
    primary = {s: market.rows(lambda d, s=s: _side(d, s), PRIMARY) for s in SUBJECTS}  # type: ignore[misc]
    if period is None:
        days = sorted(date.fromisoformat(d.session) for d in decisions) or [date.min]
        period = (days[0], days[-1] + timedelta(days=1))
    verdict = verdicts(primary, resamples, period)
    subjects: dict[str, Any] = {}
    for s in SUBJECTS:
        block: dict[str, Any] = {"frequency": frequency(decisions, s), **verdict[s], "direction": {
            str(h): direction(primary[s] if h == PRIMARY else market.rows(lambda d, s=s: _side(d, s), h), f"{s}:{h}", resamples)  # type: ignore[misc]
            for h in HORIZONS}, "versions": versions(market, s, primary[s], resamples)}  # fmt: skip
        if s != FUSION:
            block |= {"confidence": confidence(primary[s], s), "hold": hold_quality(market, s, resamples),
                      "plan": plans(market, s, resamples)}  # fmt: skip
        subjects[s] = block
    same = {s: [r for r in market.rows(lambda d: d.trend, PRIMARY) if _side(r.decision, s)] for s in SUBJECTS}
    return {
        "schema": SCHEMA, "protocol_sha256": protocol_sha256(),
        "measure": "fixed-horizon forecast; NOT a trading result. 'plan' is a simulation. PAPER results are elsewhere",
        "decisions": len(decisions), "sessions": len({d.session for d in decisions}),
        "without_outcome": {str(h): sum(d.exits.get(h) is None for d in decisions) for h in HORIZONS},
        "without_atr": len(decisions) - len(market.decisions),
        "subjects": subjects,
        "baselines": {
            "last_hour_trend": direction(market.rows(lambda d: d.trend, PRIMARY), "trend", resamples),
            "always_buy": direction(market.rows(lambda d: 1, PRIMARY), "buy", resamples),
            "agent_minus_trend_at_its_own_calls": {
                s: _shown(_boot(_series(primary[s], lambda r: r.edge_net), f"{s}:vs", resamples,
                                _series(same[s], lambda r: r.edge_net))) if primary[s] and same[s] else None
                for s in SUBJECTS}},
        "fusion_contribution": fusion_contribution(market, replay, resamples),
        "pairs": pairs(market),
        "restrictions": {"prompt_tuning": False, "learning": False, "strategy_research": False, "fusion_change": False},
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
