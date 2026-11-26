"""The operator's open promotion decisions OD-P1..OD-P4 (docs/phase-3/SF_PROMOTION_PIPELINE.md, section 7).

ONE configuration point, a reviewed code constant (never an environment variable, never a web setting):
the operator's decision is a one-line change of ``DECISIONS`` below. The defaults are the behaviour of
v03.5.1 as first built. Every value is validated here, recorded with every approval request and decision
(``promotion.Policy.record``), every hold-out claim and evaluation, and shown in the promotion chain.

* OD-P1 ``holdout_needs_approval``: the one-time hold-out evaluation also needs an APPROVED operator
  approval of ``evaluate_holdout`` (request -> decision, fresh password + TOTP) besides the host
  authorization (``MAQ_HOLDOUT_EVALUATION_AUTHORIZED`` + ``--confirm-version``). Default: False.
* OD-P2 ``holdout_timeframes``: the version timeframes that may be evaluated. M5 versions run on the sealed
  M5 bars; M15/H1 on buckets derived from them (``techi-aggregate/1``, complete buckets only, never
  broker-verified). Default: ("M5",).
* OD-P3 ``holdout_min_trades``: G5 on the hold-out (closed trades of every gate run). It may only be
  STRICTER than the protocol's G5 (``campaign_results.GATES["min_oos_trades"]`` = ``protocol.GATES``, 100,
  pinned by a test; the release image has no ``protocol``): a lower value is refused at
  import, because a gate is never relaxed. Default: 100.
* OD-P4 ``self_approval``: ``allowed`` (default, a single operator), ``forbidden``, or
  ``forbidden_if_multiple_operators`` (forbidden once a second enabled operator exists).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Literal

SelfApproval = Literal["allowed", "forbidden", "forbidden_if_multiple_operators"]
SELF_APPROVAL_RULES: Final = ("allowed", "forbidden", "forbidden_if_multiple_operators")
HOLDOUT_TIMEFRAMES: Final = ("M5", "M15", "H1")  # what this build can evaluate at all


@dataclass(frozen=True)
class Decisions:
    holdout_needs_approval: bool = False  # OD-P1
    holdout_timeframes: tuple[str, ...] = ("M5",)  # OD-P2
    holdout_min_trades: int = 100  # OD-P3 (never below protocol G5)
    self_approval: SelfApproval = "allowed"  # OD-P4

    def __post_init__(self) -> None:
        from maq_api.factory.campaign_results import (
            GATES,
        )  # = protocol.GATES (pinned; release-safe)

        if not isinstance(self.holdout_needs_approval, bool):
            raise ValueError("OD-P1 holdout_needs_approval is True or False")
        if not self.holdout_timeframes or not set(self.holdout_timeframes) <= set(
            HOLDOUT_TIMEFRAMES
        ):
            raise ValueError(
                f"OD-P2 holdout_timeframes is a non-empty subset of {HOLDOUT_TIMEFRAMES}"
            )
        floor = int(GATES["min_oos_trades"])
        if not isinstance(self.holdout_min_trades, int) or self.holdout_min_trades < floor:
            raise ValueError(f"OD-P3 holdout_min_trades may only be stricter than G5 (>= {floor})")
        if self.self_approval not in SELF_APPROVAL_RULES:
            raise ValueError(f"OD-P4 self_approval is one of {SELF_APPROVAL_RULES}")

    def record(self) -> dict[str, Any]:
        return {"holdout_needs_approval": self.holdout_needs_approval,
                "holdout_timeframes": list(self.holdout_timeframes),
                "holdout_min_trades": self.holdout_min_trades, "self_approval": self.self_approval}  # fmt: skip


#: THE operator's decisions (OD-P1..OD-P4). Change this one line after the decision; the tests cover both
#: settings of every point. Example: Decisions(holdout_needs_approval=True, self_approval="forbidden").
DECISIONS: Final = Decisions()


def current() -> Decisions:
    """The decisions in force (read at call time, so a test can replace ``DECISIONS``)."""
    return DECISIONS
