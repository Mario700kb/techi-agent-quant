"""A7: replay RECORDED live answers through deterministic fusion variants (zero AI calls).

Reads the real runs that carry a decision snapshot (A7 V3), takes their recorded V1 answers
(``agent_outputs.payload``) and fuses them again with every V1 variant. ``V1-live`` must reproduce
the recorded decision (an integrity check of the record); the other variants show what a fusion
change alone would have decided. No outcome is computed: live snapshots lie in the protected window,
and scoring them needs the PAPER forward-data policy (OD-07). V2/V3 need V2 answers, which live runs
do not have: reported as incompatible, never approximated. Nothing is written.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import AgentOutput, AnalysisRun, FusionDecision
from maq_api.intelligence.shadow import OUTSIDE_LIVE_BOUNDS, V1_VARIANTS, _merge

Fuse = Callable[[list[dict[str, Any]], dict[str, Any]], dict[str, Any]]


def replay_recorded(session: Session, fuse: Fuse, base_config: dict[str, Any], *,
                    since: datetime | None = None, limit: int = 500,
                    extend: Callable[[dict[str, Any], list[str]], dict[str, Any]] | None = None,
                    ) -> dict[str, Any]:  # fmt: skip
    """``extend``: the live rule for a run that recorded ``fusion_extra_agents`` (v03.25.0: a fifth agent)."""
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
