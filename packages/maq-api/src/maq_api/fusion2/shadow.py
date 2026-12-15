"""Shadow PAPER: an isolated virtual ledger for prospective experiments. Nothing runs unless the operator starts it.

Isolation:
* it READS the baseline trades and the quotes the baseline poll already used; it writes only ``shadow_*``,
  ``ai_trade_plans`` and ``fusion2_events``, in its own session after the baseline has committed;
* it holds no broker, no gateway client and no AI provider; its errors are logged and never reach the baseline;
* no risk state, fusion weight, diagnostics total, evidence export or learning input reads these tables.

``SQ-XAU-EXIT-01`` (``exit_pair``): every eligible baseline entry is copied with the same price, size, stop, target and
time limit into arm A0 (the baseline rules, re-evaluated independently on the SAME observed quotes) and arm P4 (A0 plus
one cost-covering breakeven move). A0 is compared with the real close; a pair whose A0 differs is not evaluable.

``SQ-XAU-A0-00`` (A0 alone) comes first: the copy must reproduce the baseline before anything is compared with it.
``SQ-XAU-EXIT-02`` (arm P5, trailing) and ``SQ-XAU-EXIT-03`` (arm P-AI, position intelligence) are separate experiments
with their own A0 copy, so every policy is attributable on its own. An A0 mismatch that missing quotes do not explain
stops its experiment.

``SQ-XAU-ENTRY-01`` (``entry_plan``): the same decision entered the baseline way (E0, MARKET) and as proposed (E1, MARKET
or LIMIT through a local plan). Pairs are independent of each other: no shared balance, no position limit, no reversal.
``SQ-XAU-PLAN-01`` (arm E2) is the earlier technical protocol; ``SQ-XAU-ENTRY-01`` replaces it. ``SQ-XAU-SCALP-01`` is
prepared and cannot start (``activation.s1_gates``).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from maq_api.db.models import (
    AiTradePlan,
    AnalysisRun,
    DashboardSetting,
    Fusion2Event,
    ShadowExperiment,
    ShadowPosition,
    SignalPaperTrade,
)
from maq_api.fusion2 import costs, flags, plans, resources
from maq_api.fusion2 import position_manager as pm
from maq_api.fusion2.contracts import INSTRUMENT, ManagementRecommendation, finite
from maq_api.fusion2.entry import EXECUTION, MAX_GAP, check_arm, observe
from maq_api.fusion2.profiles import ACTIVE
from maq_api.services.ai_accounts import ConfigError
from maq_api.services.signal_paper import INITIAL_BALANCE, Observation, SizedEntry, sized_entry

log = logging.getLogger(__name__)

EXIT_EXPERIMENT: Final = "SQ-XAU-EXIT-01"
PLAN_EXPERIMENT: Final = "SQ-XAU-PLAN-01"
A0_EXPERIMENT: Final = "SQ-XAU-A0-00"
TRAIL_EXPERIMENT: Final = "SQ-XAU-EXIT-02"
AI_EXPERIMENT: Final = "SQ-XAU-EXIT-03"
ENTRY_EXPERIMENT: Final = "SQ-XAU-ENTRY-01"
SCALP_EXPERIMENT: Final = "SQ-XAU-SCALP-01"
PAUSED_KEY: Final = "fusion2_paused"
A0_ACCEPTANCE: Final = 5  # reproduced, comparable baseline trades before any exit policy is compared
FIRST_OBSERVATION_LIMIT: Final = timedelta(seconds=30)
RUN_LOOKBACK: Final = timedelta(minutes=15)
PRICE_EPS: Final = 1e-9
MAX_PAIR_GAP_SECONDS: Final = 30.0  # part of the frozen protocol

PROTOCOLS: Final[dict[str, dict[str, Any]]] = {
    EXIT_EXPERIMENT: {
        "format": "techi-shadow-protocol/1", "key": EXIT_EXPERIMENT, "kind": "exit_pair", "instrument": INSTRUMENT,
        "coverage": f"a pair with more than {MAX_PAIR_GAP_SECONDS:g} s between two observations is not evaluable",
        "question": "Does one cost-covering breakeven move change the net result of the same entries?",
        "arms": {"A0": pm.POLICIES["A0"], "P4": pm.POLICIES["P4"]}, "manager": pm.MANAGER,
        "unit": "the same baseline entry (pair)", "initial_risk": "frozen at entry, identical in both arms",
        "primary_endpoint": "mean of net R(P4) minus net R(A0) over evaluable pairs",
        "minimum_effect_r": 0.10,
        "secondary": ["net P&L", "profit factor", "realized drawdown", "holding time", "win rate", "left tail",
                      "changed exits", "exclusions"],
        "costs": {"spread": "inside the observed prices, charged once", "commission": "the entry's recorded value",
                  "exit_slippage": "observed price, no extra assumption", "swap": "not modelled"},
        "data_use": "prospective quotes after observation_start only; no historical replay",
        "sample_size": {"alpha_two_sided": 0.05, "power": 0.80,
                        "formula": "n = ceil((2.80 x SD(delta R) / 0.10)^2) independent pairs",
                        "sd_status": "unknown; re-estimated blind to the mean after the first 50 pairs",
                        "scenarios": {"sd_0.25": 49, "sd_0.50": 196, "sd_1.076": 908}},
        "uncertainty": "95 % interval from a block bootstrap by UTC day (weekly blocks as a sensitivity check)",
        "stopping": ["any isolation, risk or identity violation", "an unexplained A0 mismatch",
                     "more than 5 % of pairs not evaluable (quality review)", "180 calendar days",
                     "never early for a favourable result"],
        "promotion": "none; a result only supports a separate operator decision",
    },
    PLAN_EXPERIMENT: {
        "format": "techi-shadow-protocol/1", "key": PLAN_EXPERIMENT, "kind": "entry_plan", "instrument": INSTRUMENT,
        "question": "How do LIMIT proposals behave when they are executed as LIMIT plans?",
        "arms": {"E2": f"{EXECUTION}: MARKET at the first fresh quote, LIMIT only when the price reaches it"},
        "unit": "a risk-approved directional decision", "profile": ACTIVE.name,
        "primary_endpoint": "share of plans by terminal state (technical; no profitability claim)",
        "secondary": ["time to trigger", "expired plans with incomplete quote coverage", "rejection reasons"],
        "data_use": "prospective quotes after observation_start only; no historical replay",
        "stopping": ["any isolation or risk violation", "90 calendar days"],
        "promotion": "none; a result only supports a separate operator decision",
    },
}  # fmt: skip
_PAIR: Final[dict[str, Any]] = {
    "format": "techi-shadow-protocol/1", "kind": "exit_pair", "instrument": INSTRUMENT, "manager": pm.MANAGER,
    "coverage": f"a pair with more than {MAX_PAIR_GAP_SECONDS:g} s between two observations is not evaluable",
    "unit": "the same baseline entry (pair)", "initial_risk": "frozen at entry, identical in both arms",
    "costs": {"model": costs.SHADOW_MODEL, "spread": "inside the observed prices, charged once",
              "commission": "the entry's recorded value (configured, not a broker statement)",
              "exit_slippage": "observed price, no extra assumption", "swap": "not modelled; named when the rollover is crossed"},
    "data_use": "prospective quotes after observation_start only; no historical replay",
    "promotion": "none; a result only supports a separate operator decision",
}  # fmt: skip
_COMPARISON: Final[dict[str, Any]] = {
    "minimum_effect_r": 0.10,
    "sample_size": PROTOCOLS[EXIT_EXPERIMENT]["sample_size"], "uncertainty": PROTOCOLS[EXIT_EXPERIMENT]["uncertainty"],
    "blinding": "the mean difference is not shown before 50 evaluable pairs",
    "secondary": PROTOCOLS[EXIT_EXPERIMENT]["secondary"], "stopping": PROTOCOLS[EXIT_EXPERIMENT]["stopping"],
}  # fmt: skip
PROTOCOLS.update({
    A0_EXPERIMENT: {
        **_PAIR, "key": A0_EXPERIMENT,
        "question": "Does the virtual copy reproduce how the baseline closes its own trades?",
        "arms": {"A0": pm.POLICIES["A0"]},
        "primary_endpoint": "close reason, exit price and close time equal to the baseline",
        "acceptance": f"{A0_ACCEPTANCE} comparable trades reproduced and no unexplained mismatch",
        "stopping": ["an unexplained A0 mismatch", "180 calendar days"],
    },
    TRAIL_EXPERIMENT: {
        **_PAIR, **_COMPARISON, "key": TRAIL_EXPERIMENT,
        "question": "Does a trailing stop change the net result of the same entries?",
        "arms": {"A0": pm.POLICIES["A0"], "P5": pm.POLICIES["P5"]},
        "primary_endpoint": "mean of net R(P5) minus net R(A0) over evaluable pairs",
    },
    AI_EXPERIMENT: {
        **_PAIR, **_COMPARISON, "key": AI_EXPERIMENT,
        "question": "Do validated AI management recommendations change the net result of the same entries?",
        "arms": {"A0": pm.POLICIES["A0"], "P-AI": pm.POLICIES["P-AI"]},
        "recommendations": {
            "source": "the scheduled analyses only, asked inside the same request; no extra call",
            "aggregation": "techi-management-fusion/1: 3 agents to close with at most 1 against, 2 equal proposals to protect",
            "validity_minutes": 15, "applied": "once per round, at the next observed quote, only on the expected state version",
            "minimum_proposed_stop_distance_r": pm.MIN_PROPOSED_DISTANCE_R,
        },
        "primary_endpoint": "mean of net R(P-AI) minus net R(A0) over evaluable pairs",
    },
    ENTRY_EXPERIMENT: {
        "format": "techi-shadow-protocol/1", "key": ENTRY_EXPERIMENT, "kind": "entry_plan", "instrument": INSTRUMENT,
        "question": "Does entering the way the AI proposed (MARKET or LIMIT) differ from always entering at MARKET?",
        "arms": {"E0": "the baseline interpretation: MARKET at the first fresh quote after the decision, whatever was proposed",
                 "E1": f"{EXECUTION}: MARKET at the first fresh quote, LIMIT only when the price reaches it"},
        "unit": "a risk-approved directional decision; both arms use the same decision", "profile": ACTIVE.name,
        "isolation": "every pair is sized on the same fixed virtual balance; no position limit and no reversal between pairs",
        "exits": "both arms: the A0 rules (stop loss, take profit, time limit, flatten)",
        "coverage": f"a pair with more than {MAX_PAIR_GAP_SECONDS:g} s between two observations of either position or of "
        "the waiting plan is not compared",
        "primary_endpoint": "share of E1 plans by terminal state (technical)",
        "secondary": ["fill rate", "entry price difference in R", "initial risk difference",
                      "net R(E1) minus net R(E0), an unfilled plan counts 0", "result of E0 where E1 was not filled"],
        "blinding": "results in R are not shown before 50 closed pairs",
        "costs": {"model": costs.SHADOW_MODEL, "spread": "inside the executable prices, charged once",
                  "limit_fill": "the limit price itself, never better", "commission": "configured value",
                  "swap": "not modelled; named when the rollover is crossed"},
        "uncertainty": PROTOCOLS[EXIT_EXPERIMENT]["uncertainty"] + "; decisions overlap in time",
        "data_use": "prospective quotes after observation_start only; no historical replay",
        "stopping": ["any isolation or risk violation", "180 calendar days", "never early for a favourable result"],
        "promotion": "none; a result only supports a separate operator decision",
    },
    SCALP_EXPERIMENT: {
        "format": "techi-shadow-protocol/1", "key": SCALP_EXPERIMENT, "kind": "entry_plan", "instrument": INSTRUMENT,
        "question": "Do time-limited AI scalping plans, triggered locally, execute as specified?",
        "arms": {"S1": f"{EXECUTION} with the SCALPING profile, exits by the A0 rules"},
        "unit": "one structured scalping plan (never a converted Intraday decision)", "profile": "SCALPING",
        "entry_contract": "techi-entry-plan/1, profile SCALPING, valid at most 10 minutes",
        "exit_contract": "stop loss, take profit, time limit, flatten", "max_holding_minutes": 60,
        "initial_risk_fraction": 0.0025, "max_spread_price": 0.40,
        "costs": {"commission_per_lot_round_trip": 7.0, "commission_basis": "assumption: public price, no statement",
                  "slippage_price_per_side": 0.10, "slippage_basis": "assumption, not observed at a broker"},
        "invalidation": ["plan expired", "invalidation price reached", "spread above the limit", "quote not fresh"],
        "primary_endpoint": "share of plans by terminal state (technical; no profitability claim)",
        "data_use": "prospective quotes after observation_start only; no historical replay",
        "stopping": ["any isolation or risk violation", "cumulative -20 R", "60 trading days"],
        "promotion": "none; a result only supports a separate operator decision",
    },
})  # fmt: skip
REQUIRES: Final = {
    A0_EXPERIMENT: (flags.SHADOW_PAPER,),
    EXIT_EXPERIMENT: (flags.SHADOW_PAPER, flags.POSITION_MANAGEMENT),
    TRAIL_EXPERIMENT: (flags.SHADOW_PAPER, flags.POSITION_MANAGEMENT),
    AI_EXPERIMENT: (flags.SHADOW_PAPER, flags.POSITION_MANAGEMENT, flags.POSITION_INTELLIGENCE),
    ENTRY_EXPERIMENT: (flags.SHADOW_PAPER, flags.VERSIONED_ENTRY, flags.LOCAL_PLANS),
    PLAN_EXPERIMENT: (flags.SHADOW_PAPER, flags.VERSIONED_ENTRY, flags.LOCAL_PLANS),
    SCALP_EXPERIMENT: (flags.SHADOW_PAPER, flags.VERSIONED_ENTRY, flags.LOCAL_PLANS),
}  # fmt: skip
NOT_STARTABLE: Final = {
    SCALP_EXPERIMENT: "S1 gates are not met",
    PLAN_EXPERIMENT: "replaced by SQ-XAU-ENTRY-01",
}
MAX_DAYS: Final = {k: 90 if k == PLAN_EXPERIMENT else 180 for k in PROTOCOLS}


def protocol_sha256(key: str) -> str:
    return plans.sha256_json(PROTOCOLS[key])


# ---------------------------------------------------------------- operator actions
def start(db: Session, *, key: str, sha256: str, observation_start: datetime, data_use_reference: str, actor: str | None,
          active: frozenset[str], now: datetime | None = None) -> ShadowExperiment:  # fmt: skip
    """Freeze a protocol and start observing. The caller did the reauth; every other condition is checked here."""
    from maq_api.security import audit

    now = now or datetime.now(UTC)
    if key not in PROTOCOLS:
        raise ConfigError(404, "unknown_experiment", key, "key")
    if key in NOT_STARTABLE:
        raise ConfigError(409, "not_startable", NOT_STARTABLE[key], "key")
    if sha256 != protocol_sha256(key):
        raise ConfigError(
            409, "protocol_changed", "the protocol is not the one you confirmed", "protocol_sha256"
        )
    missing = [c for c in REQUIRES[key] if c not in active]
    if missing:
        raise ConfigError(409, "capability_off", ", ".join(missing), "key")
    if observation_start.tzinfo is None or not now <= observation_start <= now + timedelta(days=14):
        raise ConfigError(
            422, "invalid_start", "a UTC time from now to 14 days ahead", "observation_start"
        )
    if len(data_use_reference.strip()) < 8:
        raise ConfigError(
            422, "data_use_required", "name the written data-use approval", "data_use_reference"
        )
    if db.get(ShadowExperiment, key) is not None:
        raise ConfigError(
            409,
            "already_started",
            "an experiment key runs once; a repeat needs a new protocol",
            "key",
        )
    row = ShadowExperiment(key=key, kind=PROTOCOLS[key]["kind"], protocol=PROTOCOLS[key], protocol_sha256=sha256,
                           status="running", observation_start=observation_start, started_by=actor,
                           data_use_reference=data_use_reference.strip()[:255], created_at=now)  # fmt: skip
    db.add(row)
    db.flush()
    plans.add_event(db, "experiment", key, "started", now, {"protocol_sha256": sha256})
    audit.append(db, action="fusion2.experiment_started", target_type="shadow_experiment", target_id=key, actor=actor,
                 severity="warning", summary=f"shadow experiment {key} started (virtual ledger only)",
                 details={"protocol_sha256": sha256, "observation_start": observation_start.isoformat()})  # fmt: skip
    return row


def stop(
    db: Session, key: str, actor: str | None, reason: str, now: datetime | None = None
) -> bool:
    """Stop one experiment for good: no new observation; open virtual positions stay as they are, unevaluated."""
    from maq_api.security import audit

    now = now or datetime.now(UTC)
    row = db.get(ShadowExperiment, key, with_for_update=True)
    if row is None or row.status != "running":
        return False
    row.status, row.stopped_at, row.stop_reason = "stopped", now, reason[:255]
    plan = plans.active_plan(db, key)
    if plan is not None and plan.state != "TRIGGERED":
        plans.transition(db, plan, "CANCELLED", now, "experiment_stopped")
    plans.add_event(db, "experiment", key, "stopped", now, {"reason": reason[:255]})
    audit.append(db, action="fusion2.experiment_stopped", target_type="shadow_experiment", target_id=key, actor=actor,
                 severity="warning", summary=f"shadow experiment {key} stopped: {reason}"[:250])  # fmt: skip
    return True


def paused(db: Session) -> frozenset[str]:
    """Experiments that take no new pair or plan. Open virtual positions are still observed to their end."""
    row = db.get(DashboardSetting, PAUSED_KEY)
    keys = row.value.get("keys") if row is not None and isinstance(row.value, dict) else None
    return frozenset(keys) if isinstance(keys, dict) else frozenset()


def set_paused(
    db: Session, key: str, pause: bool, actor: str | None, now: datetime | None = None
) -> bool:
    """Pause or resume one running experiment. The baseline and the other experiments are not touched."""
    from maq_api.security import audit

    now = now or datetime.now(UTC)
    exp = db.get(ShadowExperiment, key, with_for_update=True)
    if exp is None or exp.status != "running" or (key in paused(db)) == pause:
        return False
    row = db.get(DashboardSetting, PAUSED_KEY, with_for_update=True)
    keys = dict((row.value or {}).get("keys") or {}) if row is not None else {}
    if pause:
        keys[key] = {"at": now.isoformat(), "by": actor}
        plan = plans.active_plan(db, key)
        if plan is not None and plan.state != "TRIGGERED":
            plans.transition(db, plan, "CANCELLED", now, "experiment_paused")
    else:
        keys.pop(key, None)
    if row is None:
        db.add(DashboardSetting(key=PAUSED_KEY, value={"keys": keys}))
    else:
        row.value = {"keys": keys}
    verb = "paused" if pause else "resumed"
    plans.add_event(db, "experiment", key, verb, now)
    audit.append(db, action=f"fusion2.experiment_{verb}", target_type="shadow_experiment", target_id=key, actor=actor,
                 severity="info", summary=f"shadow experiment {key} {verb}")  # fmt: skip
    return True


# ---------------------------------------------------------------- positions
def position_from(row: ShadowPosition) -> pm.Position:
    return pm.Position(
        position_id=row.id, side=row.side, volume=row.volume, entry_price=row.entry_price,  # type: ignore[arg-type]
        initial_stop=row.initial_stop, stop=row.stop, take_profit=row.take_profit, opened_at=row.opened_at,
        expires_at=row.expires_at, initial_risk=row.initial_risk, money_per_price=row.money_per_price,
        state_version=row.state_version, breakeven_done=row.breakeven_done, stop_moved_at=row.stop_moved_at,
        best_price=row.best_price, worst_price=row.worst_price,
        trail_distance=finite((row.details or {}).get("trail_distance")),
    )  # fmt: skip


def _costs(row: ShadowPosition) -> pm.Costs:
    return pm.Costs(commission_per_lot=finite((row.details or {}).get("commission_per_lot")) or 0.0)


def _update(db: Session, row: ShadowPosition, **values: Any) -> bool:
    """Compare-and-set on (open, state_version)."""
    result = db.execute(update(ShadowPosition).where(
        ShadowPosition.id == row.id, ShadowPosition.status == "open", ShadowPosition.state_version == row.state_version)
        .values(**values).execution_options(synchronize_session=False))  # fmt: skip
    db.refresh(row)
    return bool(result.rowcount == 1)  # type: ignore[attr-defined]


def close_position(db: Session, row: ShadowPosition, price: float, reason: str, at: datetime,
                   extra: Mapping[str, Any] | None = None) -> bool:  # fmt: skip
    """Close once. A second caller (another event, an older version) gets False and changes nothing."""
    position = position_from(row)
    net = pm.net(position, price, _costs(row))
    done = _update(db, row, status="closed", state_version=row.state_version + 1, exit_price=price, closed_at=at,
                   close_reason=reason, gross=pm.gross(position, price), net=net, realized_r=net / row.initial_risk,
                   details={**(row.details or {}), **(extra or {})})  # fmt: skip
    if done:
        plans.add_event(db, "position", row.id, "closed", at, {"reason": reason, "arm": row.arm})
    return done


def observe_position(db: Session, row: ShadowPosition, quote: pm.Quote, *, flatten: bool = False,
                     min_stop_distance: float = 0.0,
                     recommendation: ManagementRecommendation | None = None) -> str | None:  # fmt: skip
    """Apply one fresh quote; returns the close reason when it closed."""
    policy: pm.Policy = row.arm if row.arm in pm.POLICIES else "A0"  # type: ignore[assignment]
    result = pm.step(position_from(row), quote, policy=policy, costs=_costs(row), flatten=flatten,
                     min_stop_distance=min_stop_distance, recommendation=recommendation)  # fmt: skip
    gap = (quote.at - row.last_observed_at).total_seconds() if row.last_observed_at else 0.0
    after = result.position
    version = row.state_version
    seen: dict[str, Any] = {"best_price": after.best_price, "worst_price": after.worst_price,
                            "last_observed_at": quote.at, "max_gap_seconds": max(row.max_gap_seconds or 0.0, gap)}  # fmt: skip
    if after.trail_distance != finite((row.details or {}).get("trail_distance")):
        seen["details"] = {**(row.details or {}), "trail_distance": after.trail_distance}
    if not _update(db, row, **seen, stop=after.stop, state_version=after.state_version,
                   breakeven_done=after.breakeven_done, stop_moved_at=after.stop_moved_at):  # fmt: skip
        return None
    if after.state_version != version and result.stop_moved is not None:
        plans.add_event(db, "position", row.id, "stop_moved", quote.at,
                        {"arm": row.arm, "r_before": pm.gross(position_from(row), result.stop_moved[0]) / row.initial_risk,
                         "r_after": pm.gross(position_from(row), result.stop_moved[1]) / row.initial_risk})  # fmt: skip
    closed = None
    if result.close_reason is not None and result.exit_price is not None:
        if close_position(db, row, result.exit_price, result.close_reason, quote.at):
            closed = result.close_reason
    if recommendation is not None:
        effect = closed or ("stop_moved" if result.stop_moved else "no_change")
        plans.add_event(db, "position", row.id, "management_applied", quote.at,
                        {"action": recommendation.action, "effect": effect, "notes": list(result.notes)})  # fmt: skip
    return closed


def pending_recommendation(
    db: Session, row: ShadowPosition, at: datetime
) -> ManagementRecommendation | None:
    """The newest management outcome of this position that no poll has handled yet. Each round acts at most once."""
    last = db.scalars(select(Fusion2Event).where(
        Fusion2Event.entity_kind == "position", Fusion2Event.entity_id == row.id,
        Fusion2Event.event.in_(("management_outcome", "management_applied")))
        .order_by(Fusion2Event.seq.desc()).limit(1)).first()  # fmt: skip
    if last is None or last.event == "management_applied":
        return None
    rec = ManagementRecommendation.model_validate((last.details or {})["recommendation"])
    return rec if rec.decided_at <= at else None  # an older queued quote: the next one decides


def _copy(experiment: str, arm: str, trade: SignalPaperTrade) -> ShadowPosition | str:
    """A baseline entry as a virtual position, or why the pair is excluded."""
    facts = trade.details or {}
    tick_size, tick_value = finite(facts.get("tick_size")), finite(facts.get("tick_value_used"))
    risk = finite(trade.risk_money)
    if not tick_size or not tick_value or not risk or risk <= 0:
        return "missing_sizing_facts"
    return ShadowPosition(
        experiment_key=experiment, arm=arm, pair_id=trade.id, instrument=trade.instrument, side=trade.side,
        volume=trade.volume, entry_price=trade.entry_price, initial_stop=trade.stop_loss, stop=trade.stop_loss,
        take_profit=trade.take_profit, initial_risk=risk, money_per_price=tick_value / tick_size * trade.volume,
        opened_at=trade.opened_at, expires_at=trade.expires_at, status="open", state_version=1, breakeven_done=False,
        last_observed_at=trade.opened_at,
        details={"commission_per_lot": finite(facts.get("commission_per_lot")) or 0.0, "source": "baseline_entry",
                 "cost_model": costs.SHADOW_MODEL},
    )  # fmt: skip


def _same_time(one: datetime | None, two: datetime | None) -> bool:
    """The baseline's flatten stamps its own clock a few milliseconds after the poll it follows."""
    return one is not None and two is not None and abs(one - two) <= timedelta(seconds=1)


@dataclass(frozen=True)
class Poll:
    """One finished baseline poll, handed over in memory."""

    observed: tuple[Observation, ...]
    quote: pm.Quote | None
    flatten: bool
    halted: bool
    now: datetime


@dataclass
class Runner:
    """The in-process driver. ``ctx`` is the AppContext; the baseline only hands over what it already observed."""

    ctx: Any

    def active(self, db: Session) -> frozenset[str]:
        return flags.active(self.ctx.settings.fusion2_capabilities, db)

    @property
    def possible(self) -> bool:
        """Cheap test on every poll: with an empty server ceiling nothing here reads the database."""
        return flags.SHADOW_PAPER in self.ctx.settings.fusion2_capabilities

    def tick(self, poll: Poll) -> None:
        """One baseline poll, in order. Never raises. Each experiment is its own transaction and holds its
        experiment row, so a stop waits for a fill in progress and no plan is created after it."""
        started = time.perf_counter()
        if resources.collection_paused():  # low disk: nothing is written; the gap makes open pairs not comparable
            return
        try:
            with self.ctx.database.session() as db:
                running = set(
                    db.scalars(
                        select(ShadowExperiment.key).where(ShadowExperiment.status == "running")
                    )
                )
        except Exception:
            log.exception("shadow experiments: this observation was lost")
            return
        for key in PROTOCOLS:
            if key not in running:
                continue
            try:
                with self.ctx.database.session() as db:
                    row = db.get(ShadowExperiment, key, with_for_update=True)
                    if row is None or row.status != "running" or poll.now < row.observation_start:
                        continue
                    if not set(REQUIRES[key]) <= self.active(db):
                        continue
                    hold = key in paused(db)
                    if row.kind == "exit_pair":
                        self._exit_pair(db, row, poll, hold)
                    else:
                        self._entry_plan(db, row, poll, hold)
            except Exception:
                log.exception("shadow experiment %s: this observation was lost", key)
        if running:
            resources.METRICS.add("tick_ms", (time.perf_counter() - started) * 1000)

    # ------------------------------------------------------------ SQ-XAU-EXIT-01
    def _exclude(self, db: Session, key: str, trade_id: str, reason: str, at: datetime) -> None:
        entity = f"{key}:x:{trade_id}"[:64]
        seen = select(func.count()).where(
            Fusion2Event.entity_kind == "position", Fusion2Event.entity_id == entity
        )
        if not db.scalar(seen):
            plans.add_event(
                db, "position", entity, "excluded", at, {"experiment": key, "reason": reason}
            )

    def _pair(self, db: Session, exp: ShadowExperiment, trade: SignalPaperTrade, seen_at: datetime,
              hold: bool) -> list[ShadowPosition]:  # fmt: skip
        rows = list(db.scalars(select(ShadowPosition).where(
            ShadowPosition.experiment_key == exp.key, ShadowPosition.pair_id == trade.id)))  # fmt: skip
        if rows:
            return rows
        if hold:
            self._exclude(db, exp.key, trade.id, "experiment_paused", seen_at)
            return []
        if trade.opened_at < exp.observation_start:
            self._exclude(db, exp.key, trade.id, "opened_before_observation_start", seen_at)
            return []
        if seen_at - trade.opened_at > FIRST_OBSERVATION_LIMIT:
            self._exclude(db, exp.key, trade.id, "first_observation_late", seen_at)
            return []
        for arm in exp.protocol["arms"]:
            copy = _copy(exp.key, arm, trade)
            if isinstance(copy, str):
                self._exclude(db, exp.key, trade.id, copy, seen_at)
                return []
            rows.append(copy)
        db.add_all(rows)
        db.flush()
        for row in rows:
            plans.add_event(
                db, "position", row.id, "opened", seen_at, {"arm": row.arm, "pair": trade.id}
            )
        return rows

    def _exit_pair(self, db: Session, exp: ShadowExperiment, poll: Poll, hold: bool) -> None:
        for seen in poll.observed:
            trade = db.get(SignalPaperTrade, seen.trade_id)
            if trade is None or trade.instrument != INSTRUMENT:
                continue
            quote = pm.Quote(seen.bid, seen.ask, seen.at, seen.quote_time)
            spec = self.ctx.monitor.snapshot.specs.get(trade.instrument) or {}
            distance = (finite(spec.get("stops_level")) or 0.0) * (finite(spec.get("point")) or 0.0)
            for row in self._pair(db, exp, trade, seen.at, hold):
                if row.status == "open":
                    advice = (
                        pending_recommendation(db, row, quote.at) if row.arm == "P-AI" else None
                    )
                    observe_position(db, row, quote, flatten=poll.flatten, min_stop_distance=distance,
                                     recommendation=advice)  # fmt: skip
        self._settle(db, exp.key, poll.now)

    def _settle(self, db: Session, key: str, now: datetime) -> None:
        """Pairs whose baseline trade closed up to this poll: mirror a reversal, then judge the pair.

        A trade that closed later than ``now`` is left alone: its closing quote is still in the queue."""
        rows = db.execute(
            select(ShadowPosition, SignalPaperTrade)
            .join(SignalPaperTrade, SignalPaperTrade.id == ShadowPosition.pair_id)
            .where(ShadowPosition.experiment_key == key, SignalPaperTrade.status == "closed",
                   SignalPaperTrade.closed_at <= now,
                   (ShadowPosition.status == "open") | (ShadowPosition.arm == "A0"))
            .order_by(SignalPaperTrade.closed_at.desc()).limit(50)
        ).all()  # fmt: skip
        for row, trade in rows:
            if (
                row.status == "open"
                and trade.exit_price is not None
                and trade.closed_at is not None
            ):
                # a reversal is an event of the baseline's entry path, the same for both arms; any other close
                # means the closing quote was lost (a restart): the pair is closed but never compared
                mirrored = trade.close_reason == "opposite_signal"
                close_position(db, row, trade.exit_price, "opposite_signal" if mirrored else "unobserved",
                               trade.closed_at)  # fmt: skip
            if row.arm != "A0" or "reproduced" in (row.details or {}):
                continue
            same = (row.close_reason == trade.close_reason and row.exit_price is not None
                    and trade.exit_price is not None and abs(row.exit_price - trade.exit_price) < PRICE_EPS
                    and _same_time(row.closed_at, trade.closed_at))  # fmt: skip
            covered = (
                row.close_reason != "unobserved"
                and (row.max_gap_seconds or 0.0) <= MAX_PAIR_GAP_SECONDS
                # the baseline's flatten reads the quote once more after its poll: another price is not a wrong copy
                and not (not same and trade.close_reason == row.close_reason == "kill_switch")
            )
            db.execute(update(ShadowPosition).where(ShadowPosition.id == row.id)
                       .values(details={**(row.details or {}), "reproduced": same, "evaluable": same and covered})
                       .execution_options(synchronize_session=False))  # fmt: skip
            db.refresh(row)
            if not same:
                plans.add_event(db, "position", row.id, "a0_mismatch" if covered else "coverage_lost",
                                trade.closed_at or row.opened_at,
                                {"baseline": trade.close_reason, "shadow": row.close_reason})  # fmt: skip
                if covered:  # nothing can be compared with a copy that is not the baseline
                    stop(db, key, None, "automatic: A0 did not reproduce the baseline", now)
                    return

    # ------------------------------------------------------------ entry experiments
    def quote(self, now: datetime) -> pm.Quote | None:
        """The monitor's fresh quote at the poll (memory only)."""
        from maq_api.services.freshness import Freshness

        monitor = self.ctx.monitor
        state = monitor.snapshot.quotes.get(INSTRUMENT)
        if state is None or not state.bid or not state.ask or state.ask < state.bid:
            return None
        if monitor.verdict(INSTRUMENT).state is not Freshness.FRESH:
            return None
        return pm.Quote(float(state.bid), float(state.ask), now, state.quote_time)

    def _new_plans(self, db: Session, exp: ShadowExperiment, risk: Any, now: datetime) -> None:
        since = max(exp.observation_start, now - RUN_LOOKBACK)
        runs = db.scalars(select(AnalysisRun).where(
            AnalysisRun.instrument == INSTRUMENT, AnalysisRun.simulated.is_(False), AnalysisRun.completed_at >= since,
            AnalysisRun.completed_at <= now)
            .order_by(AnalysisRun.completed_at))  # fmt: skip
        for run in runs:
            entity = f"{exp.key}:{run.id}"[:64]
            done = select(func.count()).where(
                Fusion2Event.entity_kind == "plan", Fusion2Event.entity_id == entity
            )
            if db.scalar(done):
                continue
            plan = plans.plan_from_run(
                db, run, profile=ACTIVE, per_trade_risk=risk.trade_level.per_trade_risk,
                commission_per_lot=risk.sizing.commission_per_lot,
                min_reward_risk=max(risk.paper_entry.min_reward_risk, 1.0), now=now,
            )  # fmt: skip
            if isinstance(plan, str):
                plans.add_event(db, "plan", entity, "not_planned", now, {"reason": plan})
                continue
            row = plans.create(db, exp.key, plan, now)
            plans.add_event(db, "plan", entity, "planned" if row else "not_planned", now,
                            {"plan": row.id} if row else {"reason": "conflict"})  # fmt: skip

    def _market_arm(self, db: Session, exp: ShadowExperiment, quote: pm.Quote, risk: Any, now: datetime) -> None:
        """E0: the same decision at the first fresh quote after it, as the baseline would. One attempt per plan."""
        rows = db.scalars(select(AiTradePlan).where(
            AiTradePlan.experiment_key == exp.key, AiTradePlan.created_at >= now - 4 * FIRST_OBSERVATION_LIMIT))  # fmt: skip
        for row in rows:
            entity = f"E0:{row.id}"[:64]
            done = select(func.count()).where(
                Fusion2Event.entity_kind == "plan", Fusion2Event.entity_id == entity
            )
            if db.scalar(done):
                continue
            if quote.quote_time is None or quote.quote_time <= row.created_at:
                continue
            if now - row.created_at > FIRST_OBSERVATION_LIMIT:
                plans.add_event(db, "plan", entity, "e0_not_entered", now, {"reason": "no_fresh_quote_in_time"})
                continue
            plan = plans.load(row)
            sized = self._sized(db, plan, quote.ask if plan.side == "BUY" else quote.bid, risk, INITIAL_BALANCE, now)
            if isinstance(sized, str):
                plans.add_event(db, "plan", entity, "e0_not_entered", now, {"reason": str(sized)[:255]})
                continue
            position = self._open(db, exp.key, "E0", row.id, plan, sized, now)
            plans.add_event(db, "plan", entity, "e0_entered", now, {"position": position.id})

    def _entry_plan(self, db: Session, exp: ShadowExperiment, poll: Poll, hold: bool = False) -> None:
        now, quote = poll.now, poll.quote
        config = self.ctx.config()
        if config is None:
            return  # no readable risk configuration: no plan, no fill
        if not poll.halted:
            if not hold:
                self._new_plans(db, exp, config.risk, now)
            if quote is not None and not hold and "E0" in exp.protocol["arms"]:
                self._market_arm(db, exp, quote, config.risk, now)
        for row in db.scalars(select(ShadowPosition).where(ShadowPosition.experiment_key == exp.key,
                                                           ShadowPosition.status == "open")):  # fmt: skip
            if quote is not None:
                observe_position(db, row, quote, flatten=poll.flatten)
        plan = plans.active_plan(db, exp.key)
        if plan is None:
            return
        if poll.halted:
            plans.transition(db, plan, "CANCELLED", now, "kill_switch")
        elif now >= plan.valid_until:
            gap = plan.max_gap_seconds or 0.0
            if plan.last_observed_at is not None:
                gap = max(gap, (plan.valid_until - plan.last_observed_at).total_seconds())
            full = plan.last_observed_at is not None and gap <= MAX_GAP.total_seconds()
            if plan.state in ("VALIDATED", "ARMED"):
                plans.transition(db, plan, "EXPIRED", now,
                                 "plan_expired" if full else "plan_expired_incomplete_coverage")  # fmt: skip
            else:
                plans.transition(db, plan, "REJECTED", now, "never_validated")
        elif quote is not None:
            self._advance(db, exp, plan, quote, config.risk, now)

    def _advance(self, db: Session, exp: ShadowExperiment, row: AiTradePlan, quote: pm.Quote, risk: Any,
                 now: datetime) -> None:  # fmt: skip
        try:
            plan = plans.load(row)
        except ValueError:
            plans.transition(db, row, "CANCELLED", now, "plan_body_changed")
            return
        if row.state == "CREATED" and not plans.transition(db, row, "VALIDATED", now):
            return
        if row.state == "VALIDATED":
            check = check_arm(plan, quote)
            to = {"reject": "REJECTED", "expire": "EXPIRED", "invalidate": "INVALIDATED"}.get(
                check.state
            )
            if to is not None:
                plans.transition(db, row, to, now, check.reason)
                return
            plans.transition(db, row, "ARMED", now, armed_at=now, last_observed_at=now)
            return  # only a later quote may trigger it
        if row.state != "ARMED" or row.armed_at is None:
            return
        check = observe(plan, row.armed_at, quote)
        gap = (now - row.last_observed_at).total_seconds() if row.last_observed_at else 0.0
        row.last_observed_at, row.max_gap_seconds = now, max(row.max_gap_seconds or 0.0, gap)
        db.flush()
        if check.state == "expire":
            plans.transition(db, row, "EXPIRED", now, check.reason)
        elif check.state == "invalidate":
            plans.transition(db, row, "INVALIDATED", now, check.reason)
        elif check.state == "trigger" and check.fill_price is not None:
            if quote.quote_time is not None:  # from the quote's market time to this decision
                resources.METRICS.add("trigger_s", (datetime.now(UTC) - quote.quote_time).total_seconds())
            self._execute(db, exp, row, plan, check.fill_price, risk, now)

    def _execute(self, db: Session, exp: ShadowExperiment, row: AiTradePlan, plan: Any, fill: float, risk: Any,
                 now: datetime) -> None:  # fmt: skip
        if not plans.transition(db, row, "TRIGGERED", now):
            return
        arm = next(a for a in exp.protocol["arms"] if a != "E0")
        balance = INITIAL_BALANCE
        if "E0" not in exp.protocol["arms"]:  # one virtual account; paired decisions are independent instead
            busy = db.scalar(select(func.count()).select_from(ShadowPosition).where(
                ShadowPosition.experiment_key == exp.key, ShadowPosition.status == "open"))  # fmt: skip
            if busy:  # never an implicit close or reversal
                plans.transition(db, row, "REJECTED", now, "shadow_position_open")
                return
            balance += float(db.scalar(select(func.sum(ShadowPosition.net)).where(
                ShadowPosition.experiment_key == exp.key, ShadowPosition.status == "closed")) or 0.0)  # fmt: skip
        sized = self._sized(db, plan, fill, risk, balance, now)
        if isinstance(sized, str):
            plans.transition(db, row, "REJECTED", now, str(sized)[:255])
            return
        self._open(db, exp.key, arm, row.id, plan, sized, now)
        if not plans.transition(db, row, "EXECUTED", now):
            raise RuntimeError("the plan changed during its own transaction")  # rolls the fill back

    def _sized(self, db: Session, plan: Any, fill: float, risk: Any, balance: float,
               now: datetime) -> SizedEntry | str:  # fmt: skip
        """The baseline's own entry checks and sizing, evaluated again at this moment and this fill."""
        started = time.perf_counter()
        run = db.get(AnalysisRun, plan.run_id)
        body = (((run.provenance if run else None) or {}).get("decision_snapshot") or {}).get(
            "body"
        ) or {}
        bars = [
            *(body.get("rates") or []),
            *([body["forming_bar"]] if body.get("forming_bar") else []),
        ]
        sized = sized_entry(
            db, self.ctx.monitor, side=plan.side, instrument=plan.instrument,
            final_signal={"risk": {"stop_loss_pips": plan.stop_loss_pips, "take_profit_pips": plan.take_profit_pips,
                                   "risk_fraction_of_initial": plan.max_risk_fraction}},
            per_trade_risk=risk.trade_level.per_trade_risk, atr_value=plan.atr_at_decision, structure_bars=bars,
            structure_cfg=risk.structure_stop.model_dump(mode="json"),
            checks={"require_take_profit": True, "min_reward_risk": plan.min_reward_risk,
                    "commission_per_lot": plan.commission_per_lot},
            now=now, engine="shadow", max_margin_usage=risk.pre_trade.max_margin_usage, entry_price=fill,
            account_balance=balance,
        )  # fmt: skip
        resources.METRICS.add("risk_ms", (time.perf_counter() - started) * 1000)
        return sized

    @staticmethod
    def _open(db: Session, key: str, arm: str, plan_id: str, plan: Any, sized: SizedEntry,
              now: datetime) -> ShadowPosition:  # fmt: skip
        tick = float(sized.details["tick_value_used"]) / float(sized.spec["tick_size"])
        position = ShadowPosition(
            experiment_key=key, arm=arm, pair_id=plan_id, instrument=plan.instrument, side=plan.side,
            volume=sized.volume, entry_price=sized.entry, initial_stop=sized.stop, stop=sized.stop,
            take_profit=sized.target, initial_risk=sized.risk_money, money_per_price=tick * sized.volume,
            opened_at=now, expires_at=now + timedelta(minutes=plan.position_ttl_minutes), status="open",
            state_version=1, breakeven_done=False, last_observed_at=now,
            details={"commission_per_lot": plan.commission_per_lot, "entry_type": plan.entry_type,
                     "engine": EXECUTION, "source": "local_plan", "cost_model": costs.SHADOW_MODEL},
        )  # fmt: skip
        db.add(position)
        db.flush()
        plans.add_event(db, "position", position.id, "opened", now, {"arm": arm, "plan": plan_id})
        return position


# ---------------------------------------------------------------- read model
def report(db: Session, active: frozenset[str]) -> list[dict[str, Any]]:
    """Every protocol with its status and counts. Results in R stay withheld as the protocol says (``results``)."""
    from maq_api.fusion2 import results

    held = paused(db)
    out = []
    for key, protocol in PROTOCOLS.items():
        row = db.get(ShadowExperiment, key)
        status = "not_started" if row is None else "paused" if row.status == "running" and key in held else row.status
        item: dict[str, Any] = {
            "key": key, "kind": protocol["kind"], "question": protocol["question"], "arms": protocol["arms"],
            "primary_endpoint": protocol["primary_endpoint"], "protocol_sha256": protocol_sha256(key),
            "status": status, "startable": key not in NOT_STARTABLE, "blocked_by": NOT_STARTABLE.get(key),
            "requires": list(REQUIRES[key]), "capabilities_active": set(REQUIRES[key]) <= active,
            "observation_start": row.observation_start.isoformat() if row else None,
            "stopped_at": row.stopped_at.isoformat() if row and row.stopped_at else None,
            "stop_reason": row.stop_reason if row else None, "counts": None, "evidence": None,
        }  # fmt: skip
        if row is not None:
            rows = db.execute(select(ShadowPosition.arm, ShadowPosition.status, func.count()).where(
                ShadowPosition.experiment_key == key).group_by(ShadowPosition.arm, ShadowPosition.status)).all()  # fmt: skip
            states = db.execute(select(AiTradePlan.state, func.count()).where(AiTradePlan.experiment_key == key)
                                .group_by(AiTradePlan.state)).all()  # fmt: skip
            item["counts"] = {
                "positions": [{"arm": a, "status": s, "n": int(n)} for a, s, n in rows],
                "plans": {s: int(n) for s, n in states}, **pair_counts(db, key),
            }  # fmt: skip
            item["evidence"] = (results.exit_pairs if protocol["kind"] == "exit_pair" else results.entry_pairs)(db, key)
        out.append(item)
    return out


def pair_counts(db: Session, key: str) -> dict[str, int]:
    a0 = [d or {} for d in db.scalars(select(ShadowPosition.details).where(
        ShadowPosition.experiment_key == key, ShadowPosition.arm == "A0"))]  # fmt: skip
    mismatched = select(func.count(func.distinct(Fusion2Event.entity_id))).join(
        ShadowPosition, ShadowPosition.id == Fusion2Event.entity_id).where(
        ShadowPosition.experiment_key == key, Fusion2Event.event == "a0_mismatch")  # fmt: skip
    return {
        "pairs_reproduced": sum(d.get("reproduced") is True for d in a0),
        "pairs_evaluable": sum(d.get("evaluable") is True for d in a0),
        "pairs_not_evaluable": sum(d.get("evaluable") is False for d in a0),
        "pairs_mismatched": int(db.scalar(mismatched) or 0),
        "excluded": int(db.scalar(select(func.count()).select_from(Fusion2Event).where(
            Fusion2Event.event == "excluded", Fusion2Event.entity_id.startswith(f"{key}:x:"))) or 0),
    }  # fmt: skip
