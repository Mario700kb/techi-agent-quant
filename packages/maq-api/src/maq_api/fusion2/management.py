"""Aggregation of position-management recommendations. Its own rules, not the entry vote.

An action needs strictly more evidence than doing nothing:

* CLOSE / INVALIDATE: at least ``min_exit`` (3) usable agents want out and no more than one usable agent says KEEP
  or PROTECT. INVALIDATE is the result only when a majority of those agents say the thesis is invalid.
* PROTECT: at least ``min_protect`` (2) usable agents propose the SAME kind, nobody wants to keep the stop
  unchanged more than protect it, and the least aggressive proposal is used (breakeven: the manager computes the
  level; trail: the widest distance; stop: the level farthest from the price). The largest group of one kind decides;
  two groups of the same size are a conflict and nothing happens.
* Anything else: no action. The deterministic stop, target and time limit stay exactly as they are.

AF21-04 (v03.24.1): the frozen text of SQ-XAU-EXIT-03 asks for "2 equal proposals to protect". Up to v03.24.0 this module
wanted EVERY protection proposal to be of one kind, so a third, different proposal blocked two or three equal ones. The
protocol and its sha256 are unchanged; ``PROTECT_RULE`` in every record tells which rule judged a round.

Missing, invalid, stale or misaddressed answers never count for any side and are reported with the reason.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final

from pydantic import ValidationError

from maq_api.fusion2.contracts import (
    POSITION_INTELLIGENCE,
    ManagementAction,
    ManagementRecommendation,
    Protection,
)
from maq_api.fusion2.position_manager import Position, unusable

AGGREGATION: Final = "techi-management-fusion/1"
PROTECT_RULE: Final = "largest-equal-group/1"  # absent in a record: judged before v03.24.1 (all proposals of one kind)
MIN_EXIT: Final = 3
MIN_PROTECT: Final = 2
MAX_DISSENT: Final = 1
VALIDITY: Final = timedelta(minutes=15)  # of one round: shorter than the distance between two analyses


@dataclass(frozen=True)
class Outcome:
    action: str | None  # CLOSE | INVALIDATE | PROTECT | KEEP | None (no consensus)
    code: str
    recommendation: ManagementRecommendation | None = None
    counts: dict[str, int] = field(default_factory=dict)
    refused: dict[str, str] = field(default_factory=dict)

    def record(self) -> dict[str, Any]:
        rec = self.recommendation
        return {"aggregation": AGGREGATION, "protect_rule": PROTECT_RULE, "action": self.action, "code": self.code, "counts": self.counts,
                "refused": self.refused, "recommendation": rec.model_dump(mode="json") if rec else None}  # fmt: skip


def parse(agent: str, raw: Any) -> ManagementRecommendation | str:
    """A raw answer as a recommendation, or why not. A legacy entry signal is never reinterpreted."""
    if not isinstance(raw, Mapping):
        return "missing_response"
    if raw.get("contract") != POSITION_INTELLIGENCE:
        return "not_a_management_answer"
    try:
        rec = ManagementRecommendation.model_validate(dict(raw))
    except ValidationError:
        return "invalid_response"
    return rec if rec.agent == agent else "agent_mismatch"


def from_answer(agent: str, raw: Any, decided_at: datetime) -> dict[str, Any] | None:
    """One provider's ``position_management`` block as a contract candidate. The server adds who and when: a model's own
    clock or name is never trusted. Every other key must belong to the contract (``parse`` refuses the rest)."""
    if not isinstance(raw, Mapping):
        return None
    body = {k: v for k, v in raw.items() if v is not None or k != "protection"}
    body["model_score"] = body.pop("confidence", None)
    if body.get("protection") is not None and isinstance(body["protection"], Mapping):
        body["protection"] = {k: v for k, v in body["protection"].items() if v is not None}
    return {**body, "contract": POSITION_INTELLIGENCE, "agent": agent, "decided_at": decided_at,
            "valid_until": decided_at + VALIDITY}  # fmt: skip


def _combined(action: ManagementAction, chosen: Sequence[ManagementRecommendation],
              protection: Protection | None = None) -> ManagementRecommendation:  # fmt: skip
    first = chosen[0]
    return ManagementRecommendation(
        contract="techi-position-intelligence/1", agent="management_fusion", position_id=first.position_id,
        expected_state_version=first.expected_state_version, action=action,
        decided_at=max(r.decided_at for r in chosen), valid_until=min(r.valid_until for r in chosen),
        reason=f"{len(chosen)} agreeing agents: " + ", ".join(sorted(r.agent for r in chosen)),
        model_score=sum(r.model_score for r in chosen) / len(chosen), protection=protection,
    )  # fmt: skip


def aggregate(answers: Mapping[str, Any], expected_agents: Sequence[str], position: Position | None,
              at: datetime) -> Outcome:  # fmt: skip
    """Combine one round of answers for ``position`` (None: it is already closed or was replaced)."""
    if position is None:
        return Outcome(None, "position_not_open")
    usable: list[ManagementRecommendation] = []
    refused: dict[str, str] = {a: "unexpected_agent" for a in answers if a not in expected_agents}
    for agent in dict.fromkeys(expected_agents):
        parsed = parse(agent, answers.get(agent))
        why = parsed if isinstance(parsed, str) else unusable(parsed, position, at)
        if why is not None:
            refused[agent] = why
        elif not isinstance(parsed, str):
            usable.append(parsed)
    counts: dict[str, int] = dict(Counter(str(r.action) for r in usable))
    out = [r for r in usable if r.action in ("CLOSE", "INVALIDATE")]
    stay = len(usable) - len(out)

    def result(
        action: str | None, code: str, rec: ManagementRecommendation | None = None
    ) -> Outcome:
        return Outcome(action, code, rec, counts, refused)

    if not usable:
        return result(None, "no_usable_response")
    if len(out) >= MIN_EXIT and stay <= MAX_DISSENT:
        invalid = sum(r.action == "INVALIDATE" for r in out)
        action: ManagementAction = "INVALIDATE" if invalid * 2 > len(out) else "CLOSE"
        overlap = _overlaps(out)
        return (
            result(action, "consensus", _combined(action, out))
            if overlap
            else result(None, "validity_disjoint")
        )
    if out:
        return result(None, "exit_without_consensus")
    protect = [r for r in usable if r.action == "PROTECT"]
    keep = len(usable) - len(protect)
    if len(protect) >= MIN_PROTECT and keep <= len(protect):
        ranked = Counter(r.protection.kind for r in protect if r.protection).most_common()
        kind, size = ranked[0]
        if size < MIN_PROTECT or (len(ranked) > 1 and ranked[1][1] == size):
            return result(None, "conflicting_protection")
        protect = [r for r in protect if r.protection and r.protection.kind == kind]
        if not _overlaps(protect):
            return result(None, "validity_disjoint")
        proposals = [r.protection for r in protect if r.protection]
        distances = [p.distance for p in proposals if p.distance is not None]
        levels = [p.price for p in proposals if p.price is not None]
        if distances:
            proposal = Protection(kind="trail", distance=max(distances))
        elif levels:  # the level farthest from the price
            proposal = Protection(kind="stop", price=min(levels) if position.side == "BUY" else max(levels))
        else:
            proposal = Protection(kind="breakeven")
        return result("PROTECT", "consensus", _combined("PROTECT", protect, proposal))
    if protect:
        return result(None, "protect_without_consensus")
    return result("KEEP", "consensus") if keep >= MIN_PROTECT else result(None, "too_few_responses")


def _overlaps(chosen: Sequence[ManagementRecommendation]) -> bool:
    start: datetime = max(r.decided_at for r in chosen)
    return start < min(r.valid_until for r in chosen)
