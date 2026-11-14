"""Sample analysis data for UI development, clearly labelled as FIXTURE.

``maq-api fixtures seed`` stores a handful of analysis runs whose source is
``fixture`` and whose ``data_origin`` is ``fixture``; the dashboard shows a
FIXTURE badge on every one of them. Fixtures never include account balances,
broker quotes, positions or paper P&L: those are only ever shown from real
sources. ``maq-api fixtures clear`` removes them again.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from maq_api.db.models import AnalysisRun
from maq_api.services.events import EventRecorder
from maq_api.services.ingest import CycleIngestor
from maq_api.status import DataOrigin

_AGENTS = ("gpt", "claude", "gemini", "deepseek")
_PLAN: list[tuple[str, list[tuple[str, float] | None], str, list[str], str | None]] = [
    # instrument, votes (action, confidence) per agent, final action, risk notes, trading
    ("XAUUSD", [("BUY", 0.71), ("BUY", 0.64), ("HOLD", 0.42), ("BUY", 0.58)], "BUY", [], "REJECT"),
    ("EURUSD", [("SELL", 0.55), ("HOLD", 0.40), ("SELL", 0.61), ("SELL", 0.52)], "HOLD",
     ["daily_loss_limit_reached"], None),
    ("GBPUSD", [("HOLD", 0.35), ("HOLD", 0.44), ("BUY", 0.51), None], "HOLD", [], None),
    ("USDJPY", [("BUY", 0.62), ("SELL", 0.58), ("HOLD", 0.40), ("BUY", 0.49)], "HOLD", [], None),
]  # fmt: skip


def _payload(index: int, now: datetime) -> tuple[str, dict[str, Any]]:
    instrument, votes, final, notes, trading = _PLAN[index % len(_PLAN)]
    ts = now - timedelta(minutes=15 * index)
    signals: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    confidences: list[float] = []
    for agent, vote in zip(_AGENTS, votes, strict=True):
        if vote is None:
            errors.append({"agent": agent, "error": "fixture: provider timed out"})
            continue
        action, confidence = vote
        confidences.append(confidence)
        signals.append(
            {
                "model": agent, "symbol": instrument, "timeframe": "M15", "action": action,
                "confidence": confidence, "timestamp": ts.isoformat(),
                "risk": {"stop_loss_pips": 25, "take_profit_pips": 50,
                         "risk_fraction_of_initial": 0.005},
                "context": {"regime": "trending_up" if action == "BUY" else "ranging"},
                "analysis": {"setup": f"FIXTURE sample rationale ({agent}, {action})."},
            }
        )  # fmt: skip
    actions = [str(s["action"]) for s in signals]
    fused = max(set(actions), key=actions.count) if actions else "HOLD"
    research = fused if actions.count(fused) >= 3 else "HOLD"
    payload = {
        "snapshot_meta": {"symbol": instrument, "timeframe": "M15", "timestamp": ts.isoformat()},
        "signals": signals,
        "errors": errors,
        "fusion": {
            "action": research,
            "agreement_ratio": round(actions.count(fused) / max(len(actions), 1), 2),
            "average_confidence": round(sum(confidences) / max(len(confidences), 1), 2),
            "directional_score": 0.4 if research == "BUY" else 0.0,
            "regime_ok": research != "HOLD",
            "regime": "trending_up" if research == "BUY" else "ranging",
        },
        "final_signal": {"action": final if research != "HOLD" else "HOLD"},
        "risk_notes": notes,
        "trading": {"decision": trading, "reason": "FIXTURE: Phase 1 never executes"} if trading else {},
        "execution": {"status": "not_executed"} if research != "HOLD" else None,
    }  # fmt: skip
    return f"fixture_{index:03d}_{instrument}.json", payload


def seed(session: Session, recorder: EventRecorder, count: int = 12) -> int:
    ingestor = CycleIngestor(Path("."), recorder)  # only build_run is used
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    known = set(
        session.scalars(select(AnalysisRun.source_key).where(AnalysisRun.source == "fixture"))
    )
    added = 0
    for index in range(count):
        name, payload = _payload(index, now)
        run = ingestor.build_run(payload, name, source="fixture", origin=DataOrigin.FIXTURE)
        if run.source_key in known:
            continue
        session.add(run)
        added += 1
    return added


def clear(session: Session) -> int:
    result = session.execute(delete(AnalysisRun).where(AnalysisRun.source == "fixture"))
    return int(getattr(result, "rowcount", 0) or 0)
