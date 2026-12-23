"""A7: replay RECORDED live answers through deterministic fusion variants (zero AI calls).

Reads the real runs that carry a decision snapshot (A7 V3), takes their recorded V1 answers
(``agent_outputs.payload``) and fuses them again with every V1 variant. ``V1-live`` must reproduce
the recorded decision (an integrity check of the record); the other variants show what a fusion
change alone would have decided. No outcome is computed: live snapshots lie in the protected window,
and scoring them needs the PAPER forward-data policy (OD-07). V2/V3 need V2 answers, which live runs
do not have: reported as incompatible, never approximated. Nothing is written.

``proposed_rules`` (Fusion phase A, 2026-12-23) does the same for two PROPOSED rules that no live path uses: a regime
gate that only tightens, and the next agreeing agent's plan when the first one is refused. Counts only, no outcome.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from datetime import datetime
from typing import Any, Final, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import AgentOutput, AnalysisRun, FusionDecision
from maq_api.intelligence.shadow import OUTSIDE_LIVE_BOUNDS, V1_VARIANTS, _merge

Fuse = Callable[[list[dict[str, Any]], dict[str, Any]], dict[str, Any]]
Extend = Callable[[dict[str, Any], list[str]], dict[str, Any]]

OPPOSITE_TREND: Final = {"BUY": "trending_down", "SELL": "trending_up"}
REGIME_HEADS: Final = (
    3  # already decided for four (3 of 4) and five (3 of 5) valid answers; here for every panel
)
RegimeRule = Literal["shared", "winners"]
#: refusals of ``signal_paper.sized_entry`` that concern the plan itself. Market, data, size and margin refusals are
#: not in it: another plan must never be used to get around one of those.
PLAN_REFUSALS: Final = frozenset({
    "no_stop_loss", "no_take_profit", "stop_too_tight", "stop_too_far", "structure_stop_too_far",
    "target_not_a_price", "reward_risk_below_minimum",
})  # fmt: skip


def tightened(signals: list[dict[str, Any]], action: str, rule: RegimeRule) -> str:
    """Today's fused ``action``, or HOLD when the proposed regime rule refuses it. It can never create a signal.

    ``shared``: three answers of any vote share the label, and an agent that voted the side is one of them.
    ``winners``: three agents that voted the side share it (so a side with two votes never passes).
    Both: the label is not the trend against the side."""
    if action not in OPPOSITE_TREND:
        return "HOLD"
    labels = [(s.get("action") == action, (s.get("context") or {}).get("regime")) for s in signals]
    own = {label for won, label in labels if won and label}
    heads = Counter(label for won, label in labels if label and (won or rule == "shared"))
    agreed = {
        label for label, n in heads.items() if n >= REGIME_HEADS
    }  # at most one of five answers
    return action if agreed & own - {OPPOSITE_TREND[action]} else "HOLD"


def agreeing_plans(signals: list[dict[str, Any]], action: str) -> list[dict[str, Any]]:
    """The answers that voted ``action``, most confident first; ``signals`` in call order decides a tie, as live."""
    return sorted((s for s in signals if s.get("action") == action),
                  key=lambda s: -float(s.get("confidence") or 0.0))  # fmt: skip


def first_valid_plan(
    signals: list[dict[str, Any]], action: str, check: Callable[[dict[str, Any]], Any]
) -> Any:
    """``check`` (the one entry check, ``sized_entry``) on each agreeing plan until one is not refused for the plan
    itself. When all are, the first refusal: the reason the baseline gives. The side is never another one."""
    first: Any = None
    for answer in agreeing_plans(signals, action):
        result = check(answer)
        if not (isinstance(result, str) and getattr(result, "code", None) in PLAN_REFUSALS):
            return result
        first = first if first is not None else result
    return first


def _recorded(session: Session, since: datetime | None, limit: int,
              ) -> tuple[list[AnalysisRun], dict[str, str], dict[str, list[dict[str, Any]]], dict[str, list[str]]]:  # fmt: skip
    """Real runs with a decision snapshot: the runs, their fused action, their valid answers, their extra agents."""
    query = select(AnalysisRun).where(AnalysisRun.simulated.is_(False))
    if since is not None:
        query = query.where(AnalysisRun.started_at >= since)
    runs = [r for r in session.scalars(query.order_by(AnalysisRun.started_at.desc()).limit(limit))
            if isinstance((r.provenance or {}).get("decision_snapshot"), dict)]  # fmt: skip
    ids = [r.id for r in runs]
    extra = {r.id: list(((r.provenance or {}).get("config") or {}).get("fusion_extra_agents") or [])
             for r in runs}  # fmt: skip
    recorded = dict(session.execute(select(FusionDecision.run_id, FusionDecision.action)
                                    .where(FusionDecision.run_id.in_(ids))).all()) if ids else {}  # fmt: skip
    answers: dict[str, list[dict[str, Any]]] = {}
    if ids:
        for out in session.scalars(select(AgentOutput).where(AgentOutput.run_id.in_(ids),
                                                              AgentOutput.status == "ok")):  # fmt: skip
            if isinstance(out.payload, dict) and out.payload.get("action"):
                answers.setdefault(out.run_id, []).append(out.payload)
    return runs, recorded, answers, extra


def replay_recorded(session: Session, fuse: Fuse, base_config: dict[str, Any], *,
                    since: datetime | None = None, limit: int = 500,
                    extend: Extend | None = None,
                    ) -> dict[str, Any]:  # fmt: skip
    """``extend``: the live rule for a run that recorded ``fusion_extra_agents`` (v03.25.0: a fifth agent)."""
    runs, recorded, answers, extra = _recorded(session, since, limit)
    ids = [r.id for r in runs]
    variants: dict[str, Any] = {}
    for name, patch in V1_VARIANTS.items():
        config = _merge(base_config, patch)
        actions: Counter[str] = Counter()
        same = changed = 0
        for run_id in ids:
            signals = answers.get(run_id) or []
            used = extend(config, extra[run_id]) if extend is not None and extra[run_id] else config
            action = fuse(signals, used).get("action", "HOLD") if signals else "HOLD"
            action = action if action in ("BUY", "SELL") else "HOLD"
            actions[action] += 1
            before = recorded.get(run_id)
            if before is not None:
                same += int(before == action)
                changed += int(before != action)
        variants[name] = {"decisions": dict(actions), "same_as_recorded": same,
                          "changed_vs_recorded": changed, "config_patch": patch,
                          "outside_live_bounds": name in OUTSIDE_LIVE_BOUNDS}  # fmt: skip
    live = variants["V1-live"]
    compared = live["same_as_recorded"] + live["changed_vs_recorded"]
    return {
        "schema": "techi-a7-recorded-replay/1",
        "ai_calls": 0,
        "runs_with_snapshot": len(ids),
        "integrity": {
            "v1_live_reproduces_recorded": (live["same_as_recorded"] / compared)
            if compared
            else None,
            "compared": compared,
        },
        "variants": variants,
        "compatibility": {
            "V1 variants": "recorded V1 answers",
            "V2 role fusion / V3": "incompatible: live runs record no V2 answers",
        },
        "outcomes": "not computed: protected window (OD-06 A); scoring needs OD-07",
    }


def proposed_rules(session: Session, fuse: Fuse, base_config: dict[str, Any], *, since: datetime | None = None,
                   limit: int = 500, extend: Extend | None = None) -> dict[str, Any]:  # fmt: skip
    """How often the two proposed rules would have mattered on the recorded XAUUSD decisions. No outcome is read.

    Only decisions that today's fusion reproduces from the record are counted: another configuration decided the rest.
    A plan with a stop of 0 is refused earlier, by the risk guard, and is not in ``plan_fallback``."""
    runs, recorded, answers, extra = _recorded(session, since, limit)
    seen: Counter[str] = Counter()
    kept: dict[RegimeRule, Counter[str]] = {"shared": Counter(), "winners": Counter()}
    refused: Counter[str] = Counter()
    for run in runs:
        signals = answers.get(run.id) or []
        action = recorded.get(run.id)
        if run.instrument != "XAUUSD" or action is None or not signals:
            continue
        seen["decisions"] += 1
        used = (
            extend(base_config, extra[run.id])
            if extend is not None and extra[run.id]
            else base_config
        )
        if fuse(signals, used).get("action") != action:
            seen["not_reproduced"] += 1
            continue
        if action not in OPPOSITE_TREND:
            continue
        votes = sum(s.get("action") == action for s in signals)
        seen["signals"] += 1
        seen["signals_with_two_votes"] += votes == 2
        for rule, count in kept.items():
            passed = tightened(signals, action, rule) == action
            count["kept"] += passed
            count["kept_with_two_votes"] += passed and votes == 2
        paper = (run.provenance or {}).get("paper_trade")
        code = (
            paper.get("reason_code")
            if isinstance(paper, dict) and paper.get("opened") is False
            else None
        )
        if (
            code in PLAN_REFUSALS
        ):  # an upper bound: whether the next plan was valid needs the quote of that moment
            refused["refused_for_the_plan"] += 1
            refused["another_agreeing_plan"] += votes > 1
    return {
        "schema": "techi-fusion-phase-a/1", "ai_calls": 0,
        **{k: seen[k] for k in ("decisions", "not_reproduced", "signals", "signals_with_two_votes")},
        "regime_rules": {rule: {k: count[k] for k in ("kept", "kept_with_two_votes")} for rule, count in kept.items()},
        "plan_fallback": {k: refused[k] for k in ("refused_for_the_plan", "another_agreeing_plan")},
        "outcomes": "not read: scoring needs OD-07",
    }  # fmt: skip
