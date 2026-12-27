"""Turn the cycle files the existing engine writes into normalized dashboard records.

``scripts/run_loop.py``, ``run_cycle.py`` and ``run_portfolio.py`` save one JSON
file per symbol and cycle in ``logs/cycles/`` (``data.cycle_store.save_cycle``).
Ingest reads them -- it never runs an agent, calls a provider or touches MT5 --
and stores, per file, one ``AnalysisRun`` with its agent outputs, the fusion
decision, the resulting signal and the risk evaluation.

* Idempotent: a file is identified by its name (files are never rewritten).
* Bounded: at most ``max_files`` new files per pass, newest first; files over
  ``max_bytes`` are skipped with a warning event.
* Redacted: payloads go through ``maq_api.redaction`` before they are stored.
* Honest: nothing is invented. Missing fields stay ``None``; an account type that
  was not recorded makes the run's origin ``unknown``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import (
    AgentOutput,
    AnalysisRun,
    FusionDecision,
    RiskEvaluation,
    Signal,
)
from maq_api.redaction import redact
from maq_api.services.events import EventRecorder
from maq_api.status import (
    AgentState,
    DataOrigin,
    EventCategory,
    RiskOutcome,
    RunStatus,
    Severity,
    origin_of_account_kind,
)

_FILE_STAMP = re.compile(r"^(\d{8}T\d{6}Z)_")
_ACTIONS = {"BUY", "SELL", "HOLD"}


@dataclass
class IngestReport:
    scanned: int = 0
    ingested: int = 0
    skipped: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)


def parse_time(value: Any) -> datetime | None:
    """ISO-8601 (with or without ``Z``) or epoch seconds -> aware UTC; None if unusable."""
    if value is None or value == "":
        return None
    if isinstance(value, int | float):
        try:
            return datetime.fromtimestamp(float(value), UTC)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        match = re.fullmatch(r"(\d{8}T\d{6})Z?", text)
        if not match:
            return None
        parsed = datetime.strptime(match.group(1), "%Y%m%dT%H%M%S")
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None  # drop NaN


def _action(value: Any) -> str | None:
    text = str(value or "").upper()
    return text if text in _ACTIONS else None


def classify_agent_error(message: str) -> AgentState:
    lowered = message.lower()
    if "timed out" in lowered or "timeout" in lowered:
        return AgentState.TIMEOUT
    unavailable = ("not found", "no such file", "api key", "api_key", "not installed", "401")
    if any(word in lowered for word in unavailable):
        return AgentState.UNAVAILABLE
    return AgentState.ERROR


def _account_kind(payload: dict[str, Any]) -> str | None:
    if payload.get("account_kind"):  # written by run_loop / run_once since Phase 1
        return str(payload["account_kind"])
    for holder in (payload.get("account"), payload.get("account_state"), payload.get("snapshot")):
        if isinstance(holder, dict):
            if isinstance(holder.get("account"), dict):
                holder = holder["account"]
            kind = holder.get("kind") or holder.get("account_kind")
            if kind:
                return str(kind)
            mode = holder.get("trade_mode")
            if mode is not None:
                return {0: "demo", 1: "contest", 2: "real"}.get(int(mode))
    return None


class CycleIngestor:
    def __init__(
        self,
        cycles_dir: Path,
        recorder: EventRecorder,
        *,
        max_files: int = 500,
        max_bytes: int = 5_000_000,
    ) -> None:
        self.cycles_dir = cycles_dir
        self.recorder = recorder
        self.max_files = max_files
        self.max_bytes = max_bytes

    def run(self, session: Session) -> IngestReport:
        report = IngestReport()
        if not self.cycles_dir.is_dir():
            return report
        files = sorted(self.cycles_dir.glob("*.json"), reverse=True)
        report.scanned = len(files)
        known = set(
            session.scalars(
                select(AnalysisRun.source_key).where(AnalysisRun.source == "cycle_file")
            )
        )
        todo = [path for path in files if f"cycle:{path.name}" not in known][: self.max_files]
        for path in todo:
            try:
                if path.stat().st_size > self.max_bytes:
                    report.skipped += 1
                    self.recorder.record(
                        session, EventCategory.INGEST, Severity.WARNING, "cycle_file_too_large",
                        f"skipped {path.name}: larger than {self.max_bytes} bytes",
                    )  # fmt: skip
                    continue
                payload = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("not a JSON object")
                with session.begin_nested():
                    session.add(self.build_run(payload, path.name))
                report.ingested += 1
            except (OSError, ValueError) as error:
                report.failed += 1
                report.errors.append(f"{path.name}: {error}")
                self.recorder.record(
                    session, EventCategory.INGEST, Severity.WARNING, "cycle_file_unreadable",
                    f"could not ingest {path.name}: {error}",
                )  # fmt: skip
        if report.ingested:
            self.recorder.record(
                session, EventCategory.INGEST, Severity.INFO, "cycles_ingested",
                f"ingested {report.ingested} cycle file(s)",
                details={"scanned": report.scanned, "failed": report.failed},
            )  # fmt: skip
        return report

    # ------------------------------------------------------------------ mapping
    def build_run(self, payload: dict[str, Any], name: str, *, source: str = "cycle_file",
                  origin: DataOrigin | None = None, simulated: bool | None = None) -> AnalysisRun:  # fmt: skip
        """One run from a cycle payload. ``simulated``: the agents were not real AI providers
        (default: true for fixtures, false for engine cycle files)."""
        meta = _obj(payload.get("snapshot_meta"))
        instrument = str(meta.get("symbol") or payload.get("symbol") or "UNKNOWN")[:32]
        stamp = _FILE_STAMP.match(name)
        saved_at = parse_time(stamp.group(1)) if stamp else None
        started = parse_time(meta.get("timestamp")) or saved_at or datetime.now(UTC)
        origin = origin or origin_of_account_kind(_account_kind(payload))

        signals = [s for s in payload.get("signals") or [] if isinstance(s, dict)]
        errors = [e for e in payload.get("errors") or [] if isinstance(e, dict)]
        fused = _obj(payload.get("fusion")) or None
        run = AnalysisRun(
            source_key=f"{source.split('_')[0]}:{name}",
            source=source,
            source_ref=name[:255],
            data_origin=origin.value,
            instrument=instrument,
            timeframe=(str(meta["timeframe"])[:8] if meta.get("timeframe") else None),
            started_at=started,
            completed_at=saved_at,
            agents_ok=len(signals),
            agents_failed=len([e for e in errors if e.get("agent") != "database"]),
            simulated=(
                simulated
                if simulated is not None
                else source == "fixture" or origin is DataOrigin.FIXTURE
            ),
        )
        if fused is None:
            run.status = RunStatus.FAILED.value
            run.error = str(payload.get("error") or "no fusion decision recorded")[:2000]
        else:
            run.status = (RunStatus.PARTIAL if run.agents_failed else RunStatus.COMPLETED).value

        # Per-agent timing written by run_loop / run_once (``agent_runs``); older files lack it.
        timings = {
            str(r.get("agent")): r for r in payload.get("agent_runs") or [] if isinstance(r, dict)
        }
        for signal in signals:
            timing = _obj(timings.get(str(signal.get("model"))))
            risk = _obj(signal.get("risk"))
            context = _obj(signal.get("context"))
            analysis = _obj(signal.get("analysis"))
            usage = _obj(signal.get("usage"))
            run.outputs.append(
                AgentOutput(
                    agent_id=str(signal.get("model") or "unknown")[:64],
                    model=str(signal.get("model_name") or signal.get("model") or "")[:128] or None,
                    status=AgentState.OK.value,
                    action=_action(signal.get("action")),
                    confidence=_float(signal.get("confidence")),
                    regime=(str(context["regime"])[:32] if context.get("regime") else None),
                    stop_loss_pips=_float(risk.get("stop_loss_pips")),
                    take_profit_pips=_float(risk.get("take_profit_pips")),
                    rationale=(
                        redact(str(analysis["setup"]))[:2000] if analysis.get("setup") else None
                    ),
                    # the measured time first: ``latency_ms`` inside an answer is what a model wrote
                    latency_ms=_float(signal.get("latency_ms") if timing.get("latency_ms") is None else timing["latency_ms"]),
                    tokens_in=_int(usage.get("prompt_tokens")),
                    tokens_out=_int(usage.get("completion_tokens")),
                    cost_usd=_float(usage.get("cost_usd")),
                    payload=redact(signal),
                    created_at=parse_time(signal.get("timestamp")) or started,
                )
            )
        for error in errors:
            agent = str(error.get("agent") or "unknown")
            if agent == "database":
                continue
            message = str(error.get("error") or "unknown error")
            run.outputs.append(
                AgentOutput(
                    agent_id=agent[:64],
                    status=classify_agent_error(message).value,
                    error=redact(message)[:2000],
                    latency_ms=_float(_obj(timings.get(agent)).get("latency_ms")),
                    created_at=started,
                )
            )

        if fused is not None:
            run.fusion = FusionDecision(
                instrument=instrument,
                action=_action(fused.get("action")) or "HOLD",
                agreement_ratio=_float(fused.get("agreement_ratio")),
                directional_score=_float(fused.get("directional_score")),
                average_confidence=_float(fused.get("average_confidence")),
                regime_ok=(bool(fused["regime_ok"]) if "regime_ok" in fused else None),
                regime=(str(fused["regime"])[:32] if fused.get("regime") else None),
                details=redact(
                    {
                        k: fused.get(k)
                        for k in (
                            "counts",
                            "scores",
                            "regime_agreement_ratio",
                            "thresholds",
                            "weights",
                            "regime_required",
                            "regime_min_agreement_ratio",
                            "regime_min_agreeing",
                            "quorum",
                        )
                        if k in fused
                    }
                ),
                created_at=started,
            )
            run.signal = self._signal(payload, fused, instrument, origin, started)
        return run

    @staticmethod
    def _signal(payload: dict[str, Any], fused: dict[str, Any], instrument: str,
                origin: DataOrigin, created: datetime) -> Signal:  # fmt: skip
        research = _action(fused.get("action")) or "HOLD"
        final = _obj(payload.get("final_signal"))
        final_action = _action(final.get("action")) or research
        notes = [str(n) for n in payload.get("risk_notes") or []]
        if research == "HOLD":
            outcome = RiskOutcome.NOT_APPLICABLE
        elif final_action == research:
            outcome = RiskOutcome.APPROVED
        else:
            outcome = RiskOutcome.REJECTED
        trading = _obj(payload.get("trading"))
        execution = _obj(payload.get("execution"))
        execution_status = str(execution["status"])[:32] if execution.get("status") else None
        warnings: list[str] = list(notes)
        if final.get("fusion_override"):
            warnings.append("representative_signal_overridden_by_fusion")
        if execution.get("errors"):
            warnings.extend(f"execution:{e}" for e in execution["errors"][:10])
        lifecycle = [
            {"stage": "research", "status": "done", "detail": f"{len(payload.get('signals') or [])} agent signal(s)"},
            {"stage": "fusion", "status": research.lower(), "detail": None},
            {"stage": "risk", "status": outcome.value, "detail": ", ".join(notes) or None},
            {"stage": "trading", "status": (str(trading.get("decision")).lower()
                                            if trading.get("decision") else "not_recorded"),
             "detail": (str(trading.get("reason"))[:300] if trading.get("reason") else None)},
            {"stage": "execution", "status": execution_status or "not_executed",
             "detail": "Not executed: broker writes are locked; analysis is not a trading authorization"},
        ]  # fmt: skip
        signal = Signal(
            instrument=instrument,
            research_action=research,
            final_action=final_action,
            confidence=_float(fused.get("average_confidence")),
            risk_outcome=outcome.value,
            trading_decision=(str(trading["decision"])[:16] if trading.get("decision") else None),
            execution_status=execution_status,
            lifecycle=redact({"stages": lifecycle}),
            warnings=redact({"items": warnings}) if warnings else None,
            data_origin=origin.value,
            created_at=created,
        )
        daily = _obj(payload.get("daily_stats")) or None
        signal.risk = RiskEvaluation(
            instrument=instrument,
            outcome=outcome.value,
            notes={"notes": notes},
            daily_stats=redact(daily) if daily else None,
            created_at=created,
        )
        return signal


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _int(value: Any) -> int | None:
    number = _float(value)
    return int(number) if number is not None else None
