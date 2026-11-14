"""Operator-controlled AI analysis. **Analysis is not trading authorization.**

Workflow:

1. ``create`` validates the request (instrument, timeframe, mode, agents).
   *Research* mode (real providers, may cost money) needs
   ``MAQ_API_ENABLE_PAID_ANALYSIS=1``, set by the operator on the server. The
   dashboard cannot set it. The request is stored as ``awaiting_confirmation``
   with a one-time confirmation code (only its SHA-256 is stored), valid for
   10 minutes. **No provider is called at this point.**
2. ``confirm`` needs that code *and* an explicit cost acknowledgement. Only
   then is the run queued. The code is single-use.
3. The run calls each selected agent **exactly once**: no automatic retries
   (SDK retries off), no JSON "repair" call, no tool loops. Then it fuses
   the signals and applies the risk guards.
4. The result is stored like any analysis run (``source=operator``), linked to
   the request. Broker writes stay locked: nothing here can reach an executor.

*Offline simulation* mode uses deterministic simulated agents (labelled
SIMULATED / FIXTURE, never a provider) and needs no enablement or code.

Market data comes from the read-only gateway (DEMO account). A research run is
refused when it is unavailable: stale or invented data is never sent to a paid
provider. Account logins are never put into the snapshot.
"""

from __future__ import annotations

import hashlib
import hmac
import importlib
import logging
import math
import re
import secrets
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import AnalysisRequest
from maq_api.db.session import Database
from maq_api.redaction import redact
from maq_api.services.events import EventRecorder
from maq_api.services.ingest import CycleIngestor
from maq_api.services.market import MarketMonitor, resolve_symbol
from maq_api.status import ConnectionState, DataOrigin, EventCategory, Severity
from maq_core.config import AppConfig
from maq_core.domain import Timeframe

log = logging.getLogger(__name__)

MODES = {"research": True, "offline_simulation": False}  # mode -> may cost money
TIMEFRAMES = ("M5", "M15", "M30", "H1", "H4", "D1")
RESEARCH_AGENTS = ("gpt", "claude", "gemini", "deepseek")
CONFIRMATION_TTL = timedelta(minutes=10)
TERMINAL_STATES = frozenset({"completed", "partial", "failed", "discarded", "expired"})
_SYMBOL = re.compile(r"^[A-Z0-9._#-]{2,20}$")
BARS = 100


class AnalysisError(Exception):
    """A request that cannot proceed; ``code`` maps to an HTTP status in the routes."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


class SignalAgent(Protocol):
    name: str
    model: str

    def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]: ...


AgentFactory = Callable[[str, list[str]], list[SignalAgent]]


@dataclass
class MarketContext:
    snapshot: dict[str, Any]
    source: str  # mt5-gateway | simulated
    age_seconds: float | None
    origin: DataOrigin
    positions: list[dict[str, Any]] | None = None
    daily_stats: dict[str, Any] = field(default_factory=dict)


def _hash(code: str) -> str:
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()


def legacy(module: str, root: str) -> Any:
    """Import a legacy top-level module (agents, fusion, risk) from the project root."""
    if root not in sys.path:
        sys.path.insert(0, root)
    return importlib.import_module(module)


class AnalysisService:
    def __init__(
        self,
        *,
        database: Database,
        recorder: EventRecorder,
        monitor: MarketMonitor,
        config: Callable[[], AppConfig | None],
        project_root: str,
        paid_enabled: bool,
        agent_factory: AgentFactory | None = None,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self.database = database
        self.recorder = recorder
        self.monitor = monitor
        self._config = config
        self.project_root = project_root
        self.paid_enabled = paid_enabled
        self._factory = agent_factory or self._default_factory
        self._on_change = on_change
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="analysis")
        self._lock = threading.Lock()
        self.running: dict[str, str] = {}  # agent id -> running | done | failed (current run)

    # ------------------------------------------------------------------ queries
    def disabled_reason(self, mode: str) -> str | None:
        if MODES.get(mode) and not self.paid_enabled:
            return (
                "Paid AI analysis is disabled. To allow it, the operator sets "
                "MAQ_API_ENABLE_PAID_ANALYSIS=1 on the API server after configuring provider access "
                "and accepting possible provider costs. Each run still needs its own confirmation."
            )
        return None

    def active(self, session: Session) -> AnalysisRequest | None:
        return session.scalars(
            select(AnalysisRequest)
            .where(AnalysisRequest.state.in_(["queued", "running"]))
            .order_by(AnalysisRequest.created_at.desc())
            .limit(1)
        ).first()

    def selectable_agents(self) -> dict[str, str | None]:
        """Agent id -> None when it can be selected for research, else the reason it cannot."""
        config = self._config()
        out: dict[str, str | None] = {}
        if config is None:
            return dict.fromkeys(RESEARCH_AGENTS, "configuration is invalid")
        import os
        import shutil

        for name in ("gpt", "claude", "gemini"):
            settings = getattr(config.model.cli, name)
            command = (settings.command or "").split(" ")[0]
            if not settings.enabled:
                out[name] = "disabled in config/model_config.yaml"
            elif not command or shutil.which(command) is None:
                out[name] = f"CLI `{command or '?'}` not found on PATH"
            else:
                out[name] = None
        key_env = config.deepseek.api.api_key_env or ""
        if not config.deepseek.enabled:
            out["deepseek"] = "disabled in config/deepseek_config.yaml"
        elif not key_env or not os.environ.get(key_env):
            out["deepseek"] = f"API key variable {key_env or '?'} is not set"
        else:
            out["deepseek"] = None
        return out

    # ------------------------------------------------------------------ commands
    def create(
        self,
        session: Session,
        *,
        instrument: str,
        timeframe: str,
        mode: str,
        agents: list[str],
        cost_per_call: dict[str, float] | None = None,
    ) -> tuple[AnalysisRequest, str | None]:
        instrument = instrument.strip().upper()
        if not _SYMBOL.match(instrument):
            raise AnalysisError("invalid", f"not an instrument symbol: {instrument!r}")
        if timeframe not in TIMEFRAMES:
            raise AnalysisError("invalid", f"timeframe must be one of {', '.join(TIMEFRAMES)}")
        if mode not in MODES:
            raise AnalysisError("invalid", f"mode must be one of {', '.join(MODES)}")
        chosen = list(dict.fromkeys(a for a in agents if a))
        if not chosen:
            raise AnalysisError("invalid", "select at least one research agent")
        unknown = [a for a in chosen if a not in RESEARCH_AGENTS]
        if unknown:
            raise AnalysisError("invalid", f"not research agents: {', '.join(unknown)} "
                                "(the trading department needs MT5 tools on Windows; Phase 3)")  # fmt: skip
        reason = self.disabled_reason(mode)
        if reason:
            raise AnalysisError("disabled", reason)
        paid = MODES[mode]
        if paid:
            blocked = {a: r for a, r in self.selectable_agents().items() if a in chosen and r}
            if blocked:
                raise AnalysisError("invalid", "; ".join(f"{a}: {r}" for a, r in blocked.items()))
        if self.active(session) is not None:
            raise AnalysisError(
                "busy", "another analysis is queued or running; wait for it to finish"
            )
        costs = cost_per_call or {}
        estimate = (
            sum(costs[a] for a in chosen) if paid and all(a in costs for a in chosen) else None
        )
        request = AnalysisRequest(
            instrument=instrument,
            timeframe=timeframe,
            mode=mode,
            agents={"ids": chosen},
            state="awaiting_confirmation" if paid else "queued",
            paid_calls=len(chosen) if paid else 0,
            estimated_cost_usd=estimate,
            progress={"agents": dict.fromkeys(chosen, "pending")},
        )
        code = None
        if paid:
            code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
            request.confirmation_hash = _hash(code)
            request.confirmation_expires_at = datetime.now(UTC) + CONFIRMATION_TTL
        session.add(request)
        session.flush()
        self.recorder.record(
            session, EventCategory.ANALYSIS, Severity.INFO, "analysis_requested",
            f"{mode} analysis of {instrument} {timeframe} requested ({len(chosen)} agent(s)"
            + (", awaiting confirmation" if paid else "") + ")",
            details={"request_id": request.id, "agents": chosen, "paid_calls": request.paid_calls},
        )  # fmt: skip
        return request, code

    def confirm(
        self, session: Session, request_id: str, *, code: str, acknowledge_costs: bool
    ) -> AnalysisRequest:
        request = self._get(session, request_id)
        if request.state != "awaiting_confirmation":
            raise AnalysisError(
                "conflict", f"request is {request.state}, not awaiting confirmation"
            )
        now = datetime.now(UTC)
        if request.confirmation_expires_at is None or now > request.confirmation_expires_at:
            request.state, request.confirmation_hash = "expired", None
            request.finished_at = now
            raise AnalysisError(
                "expired", "the confirmation code has expired; create a new request"
            )
        reason = self.disabled_reason(request.mode)
        if reason:
            raise AnalysisError("disabled", reason)
        if not acknowledge_costs:
            raise AnalysisError("invalid", "acknowledge the possible provider costs to confirm")
        if not request.confirmation_hash or not hmac.compare_digest(
            request.confirmation_hash, _hash(code)
        ):
            raise AnalysisError("invalid", "wrong confirmation code")
        if self.active(session) is not None:
            raise AnalysisError("busy", "another analysis is queued or running")
        request.confirmation_hash = None  # single use
        request.cost_acknowledged = True
        request.confirmed_at = now
        request.state = "queued"
        self.recorder.record(
            session, EventCategory.ANALYSIS, Severity.WARNING, "analysis_confirmed",
            f"operator confirmed {request.paid_calls} paid AI call(s) for {request.instrument}",
            details={"request_id": request.id},
        )  # fmt: skip
        return request

    def discard(self, session: Session, request_id: str) -> AnalysisRequest:
        request = self._get(session, request_id)
        if request.state != "awaiting_confirmation":
            raise AnalysisError(
                "conflict", f"only an unconfirmed request can be discarded (it is {request.state})"
            )
        request.state, request.confirmation_hash = "discarded", None
        request.finished_at = datetime.now(UTC)
        return request

    def _get(self, session: Session, request_id: str) -> AnalysisRequest:
        request = session.get(AnalysisRequest, request_id)
        if request is None:
            raise AnalysisError("not_found", "unknown analysis request")
        return request

    # ------------------------------------------------------------------ market data
    async def market_context(self, instrument: str, timeframe: str, mode: str) -> MarketContext:
        """Build the snapshot from the read-only gateway; simulated only for offline mode."""
        snap = self.monitor.snapshot
        broker = self.monitor._broker
        live = (
            snap.state in (ConnectionState.CONNECTED, ConnectionState.STALE) and broker is not None
        )
        if live and snap.account is not None and snap.account.kind.value == "demo":
            assert broker is not None
            symbol = resolve_symbol(
                instrument, snap.available_symbols, self.monitor.settings.symbol_map
            )
            if symbol is None:
                if MODES[mode]:
                    raise AnalysisError("no_data", f"{instrument} is not offered by the broker")
            else:
                try:
                    spec = await broker.symbol_spec(symbol)
                    tick = await broker.tick(symbol)
                    bars = await broker.bars(symbol, Timeframe(timeframe), BARS)
                except Exception as error:
                    if MODES[mode]:
                        raise AnalysisError(
                            "no_data", f"market data unavailable: {type(error).__name__}"
                        ) from error
                else:
                    age = max((datetime.now(UTC) - tick.time).total_seconds(), 0.0)
                    if MODES[mode] and age > self.monitor.settings.stale_after_seconds:
                        raise AnalysisError("no_data", f"{instrument} quote is {age:.0f}s old (stale); "
                                            "not sending stale data to paid providers")  # fmt: skip
                    account = snap.account
                    snapshot = {
                        "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                        "symbol": instrument,
                        "broker_symbol": symbol,
                        "timeframe": timeframe,
                        "account": {  # never the login
                            "balance": account.balance, "equity": account.equity,
                            "margin_free": account.margin_free, "leverage": account.leverage,
                            "currency": account.currency,
                        },
                        "symbol_info": {
                            "name": spec.symbol, "digits": spec.digits, "point": spec.point,
                            "spread": round((tick.ask - tick.bid) / spec.point) if spec.point else None,
                            "volume_min": spec.volume_min, "volume_step": spec.volume_step,
                            "volume_max": spec.volume_max,
                        },
                        "tick": {"bid": tick.bid, "ask": tick.ask, "time": tick.time.isoformat()},
                        "rates": [
                            {"time": b.time.isoformat().replace("+00:00", "Z"), "open": b.open,
                             "high": b.high, "low": b.low, "close": b.close, "tick_volume": b.tick_volume}
                            for b in bars
                        ],
                    }  # fmt: skip
                    return MarketContext(snapshot, "mt5-gateway", age, DataOrigin.DEMO,
                                         positions=_legacy_positions(snap.positions),
                                         daily_stats=_daily_stats(snap))  # fmt: skip
        if MODES[mode]:
            raise AnalysisError("no_data", "market data unavailable: the MT5 Demo gateway is not connected "
                                f"({snap.state.value}); research runs need live DEMO data")  # fmt: skip
        return MarketContext(
            _simulated_snapshot(instrument, timeframe), "simulated", None, DataOrigin.FIXTURE
        )

    # ------------------------------------------------------------------ execution
    def submit(self, request_id: str, market: MarketContext) -> None:
        self._executor.submit(self._run_safely, request_id, market)

    def _run_safely(self, request_id: str, market: MarketContext) -> None:
        try:
            self.run(request_id, market)
        except Exception as error:  # the request must not stay "running" forever
            log.exception("analysis run failed")
            with self.database.session() as session:
                request = session.get(AnalysisRequest, request_id)
                if request is not None and request.state not in TERMINAL_STATES:
                    request.state, request.finished_at = "failed", datetime.now(UTC)
                    request.error = redact(f"{type(error).__name__}: {error}")[:2000]
        finally:
            with self._lock:
                self.running = {}
            if self._on_change:
                self._on_change()

    def run(self, request_id: str, market: MarketContext) -> None:
        with self.database.session() as session:
            request = self._get(session, request_id)
            if request.state != "queued":
                return
            request.state, request.started_at = "running", datetime.now(UTC)
            request.data_source, request.data_age_seconds = market.source, market.age_seconds
            agent_ids = list(request.agents.get("ids", []))
            mode, instrument, timeframe = request.mode, request.instrument, request.timeframe
        if self._on_change:
            self._on_change()
        started = time.perf_counter()
        agents = self._factory(mode, agent_ids)
        signals: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        runs: list[dict[str, Any]] = []
        usage: dict[str, dict[str, int]] = {}
        progress = dict.fromkeys(agent_ids, "pending")
        for agent in agents:
            with self._lock:
                self.running = {**progress, agent.name: "running"}
            self._progress(request_id, {**progress, agent.name: "running"})
            t0 = time.perf_counter()
            try:
                signal = agent.generate_signal(market.snapshot)  # exactly once: no retry
                signal["symbol"] = instrument
                signals.append(signal)
                status, error_text = "ok", None
            except Exception as error:  # a provider failure is recorded, never retried
                error_text = redact(f"{type(error).__name__}: {error}")[:500]
                errors.append({"agent": agent.name, "error": error_text})
                status = "error"
            latency = round((time.perf_counter() - t0) * 1000, 1)
            runs.append({"agent": agent.name, "model": agent.model, "status": status,
                         "latency_ms": latency, "error": error_text})  # fmt: skip
            if getattr(agent, "last_usage", None):
                usage[agent.name] = dict(agent.last_usage)  # type: ignore[attr-defined]
            progress[agent.name] = "done" if status == "ok" else "failed"
            self._progress(request_id, progress)
        payload = self._fuse_and_check(instrument, timeframe, market, signals, errors, runs)
        duration = (time.perf_counter() - started) * 1000
        with self.database.session() as session:
            request = self._get(session, request_id)
            run = CycleIngestor(Path(self.project_root), self.recorder).build_run(
                payload, f"{request_id}.json", source="operator", origin=market.origin
            )
            run.mode, run.duration_ms, run.request_id = mode, duration, request_id
            run.data_source, run.data_age_seconds = market.source, market.age_seconds
            run.completed_at = datetime.now(UTC)
            costs = self._costs(session)
            for output in run.outputs:
                tokens = usage.get(output.agent_id)
                if tokens:
                    output.tokens_in = tokens.get("prompt_tokens")
                    output.tokens_out = tokens.get("completion_tokens")
                if MODES[mode] and output.agent_id in costs and output.status != "unavailable":
                    output.cost_usd = costs[output.agent_id]  # operator-entered estimate per call
            session.add(run)
            session.flush()
            request.run_id = run.id
            request.state = "failed" if not signals else ("partial" if errors else "completed")
            request.error = "; ".join(e["error"] for e in errors)[:2000] or None
            request.finished_at = datetime.now(UTC)
            request.duration_ms = duration
            request.progress = {"agents": progress}
            self.recorder.record(
                session, EventCategory.ANALYSIS,
                Severity.INFO if request.state == "completed" else Severity.WARNING,
                f"analysis_{request.state}",
                f"{mode} analysis of {instrument} {timeframe}: {request.state} "
                f"({len(signals)} ok, {len(errors)} failed) in {duration / 1000:.1f}s",
                details={"request_id": request_id, "run_id": run.id},
            )  # fmt: skip

    def _progress(self, request_id: str, progress: dict[str, str]) -> None:
        with self.database.session() as session:
            request = session.get(AnalysisRequest, request_id)
            if request is not None:
                request.progress = {"agents": dict(progress)}
        if self._on_change:
            self._on_change()

    def _costs(self, session: Session) -> dict[str, float]:
        from maq_api.db.models import DashboardSetting

        row = session.get(DashboardSetting, "analysis")
        raw = (row.value or {}).get("cost_per_call_usd", {}) if row else {}
        return {str(k): float(v) for k, v in raw.items() if isinstance(v, int | float) and v >= 0}

    def _fuse_and_check(
        self,
        instrument: str,
        timeframe: str,
        market: MarketContext,
        signals: list[dict[str, Any]],
        errors: list[dict[str, Any]],
        runs: list[dict[str, Any]],
    ) -> dict[str, Any]:
        root = self.project_root
        meta = {
            "symbol": instrument,
            "timeframe": timeframe,
            "timestamp": market.snapshot.get("timestamp"),
        }
        base: dict[str, Any] = {
            "snapshot_meta": meta, "signals": signals, "errors": errors, "agent_runs": runs,
            "account_kind": "demo" if market.origin is DataOrigin.DEMO else None,
            "trading": {}, "execution": None, "risk_notes": [],
        }  # fmt: skip
        if not signals:
            return {**base, "error": "no agent produced a signal"}
        tools = legacy("tools.config_loader", root)
        config_dir = self.monitor.settings.config_dir
        fusion = legacy("fusion.fusion_engine", root)
        fused = fusion.fuse_signals(signals, tools.load_yaml(config_dir / "fusion_config.yaml"))
        final = fusion.decision_signal(fused)
        risk_cfg = tools.load_yaml(config_dir / "risk_config.yaml")
        notes: list[str] = []
        if risk_cfg.get("enforcement", {}).get("enabled", True):
            final, notes = legacy("risk.risk_guard", root).apply_basic_risk(final, risk_cfg)
            account_level = risk_cfg.get("account_level", {})
            if market.positions is None:
                if final.get("action") in ("BUY", "SELL"):
                    notes.append("exposure_unchecked:positions_unknown")
                    final = {**final, "action": "HOLD"}
            else:
                exposure = legacy("risk.exposure_guard", root).check_exposure_limits(
                    final, market.positions, account_level
                )
                if exposure:
                    final, notes = {**final, "action": "HOLD"}, notes + exposure
            daily = legacy("risk.daily_guard", root).check_daily_limits(
                final, market.daily_stats, risk_cfg.get("daily_level", {})
            )
            if daily:
                final, notes = {**final, "action": "HOLD"}, notes + daily
        return {**base, "fusion": fused, "final_signal": final, "risk_notes": notes,
                "daily_stats": market.daily_stats or None}  # fmt: skip

    # ------------------------------------------------------------------ agents
    def _default_factory(self, mode: str, agent_ids: list[str]) -> list[SignalAgent]:
        if mode == "offline_simulation":
            return [SimulatedAgent(name) for name in agent_ids]
        return build_provider_agents(self._config(), agent_ids, self.project_root)

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)


def build_provider_agents(
    config: AppConfig | None, agent_ids: list[str], root: str
) -> list[SignalAgent]:
    """Real agents with every paid-call amplifier switched off: no retries, no repair, no tools."""
    if config is None:
        raise AnalysisError("invalid", "configuration is invalid")
    loader = legacy("agents.prompt_loader", root)
    schema, system_prompt = loader.load_output_schema(), loader.load_system_prompt()
    base = legacy("agents.base_agent", root)
    no_tools = {"tool_calls": {"enabled": False}}
    agents: list[SignalAgent] = []
    cli = config.model.cli
    for name in agent_ids:
        if name in ("gpt", "claude", "gemini"):
            settings = getattr(cli, name)
            module = legacy("agents.cli_agent", root)
            agents.append(
                module.CLICompletionAgent(
                    config=base.AgentConfig(name=name, model=settings.model or name),
                    schema=schema, system_prompt=system_prompt, command=settings.command,
                    args=list(settings.args if settings.args is not None else cli.defaults.args),
                    timeout_seconds=settings.timeout_seconds or cli.defaults.timeout_seconds,
                    response_json_field=settings.response_json_field or cli.defaults.response_json_field,
                    tool_config=no_tools, mt5_config={},
                )
            )  # fmt: skip
        elif name == "deepseek":
            api, defaults = config.deepseek.api, config.deepseek.request_defaults
            module = legacy("agents.deepseek_agent", root)
            agents.append(
                module.DeepSeekAgent(
                    config=base.AgentConfig(name="deepseek", model=api.model),
                    schema=schema, system_prompt=system_prompt, base_url=api.base_url,
                    api_key_env=api.api_key_env, temperature=defaults.temperature,
                    top_p=defaults.top_p, max_tokens=defaults.max_tokens, thinking=defaults.thinking,
                    stream=False,  # usage (tokens) is only reported for non-streamed responses
                    repair_enabled=False,  # a repair is a second paid call
                    tool_config=no_tools, mt5_config={},
                    max_retries=0,  # no SDK retries: one confirmed call, one charge
                    request_timeout=180.0,
                )
            )  # fmt: skip
    return agents


class SimulatedAgent:
    """Deterministic stand-in for offline simulation. Never calls anything; labelled simulated."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.model = f"simulated-{name}"
        self.last_usage: dict[str, int] | None = None

    def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        closes = [float(r["close"]) for r in snapshot.get("rates", []) if "close" in r]
        bias = (
            sum(map(ord, self.name)) % 7 - 3
        ) / 10_000  # each agent "reads" a little differently
        if len(closes) >= 20:
            mean = sum(closes[-20:]) / 20
            momentum = (closes[-1] - mean) / mean if mean else 0.0
        else:
            momentum = 0.0
        momentum += bias
        action = "BUY" if momentum > 0.0005 else "SELL" if momentum < -0.0005 else "HOLD"
        confidence = round(min(0.9, 0.45 + abs(momentum) * 200), 2)
        return {
            "model": self.name,
            "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "symbol": snapshot.get("symbol"),
            "timeframe": snapshot.get("timeframe"),
            "action": action,
            "volume": 0.0,
            "confidence": confidence,
            "horizon": "intra",
            "entry": {"type": "market", "price": None},
            "risk": {"stop_loss_pips": 25, "take_profit_pips": 50, "risk_fraction_of_initial": 0.005},
            "analysis": {"basis": "technical", "time_horizon": "short_term",
                         "setup": f"SIMULATED offline analysis ({self.name}): momentum {momentum:+.4%}.",
                         "sl_tp_rationale": "simulated"},
            "context": {"regime": "trending_up" if action == "BUY" else "trending_down" if action == "SELL" else "ranging",
                        "key_levels": {"support": [], "resistance": []}},
            "reason_codes": ["SIMULATED"],
            "invalidation": [],
            "ttl_minutes": 15,
        }  # fmt: skip


def _simulated_snapshot(instrument: str, timeframe: str) -> dict[str, Any]:
    """Synthetic bars for offline simulation only (labelled; never shown as market data)."""
    seed = sum(map(ord, instrument))
    base = 2000.0 if instrument.startswith("XAU") else 1.1
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    rates = []
    for i in range(BARS):
        price = base * (
            1 + 0.002 * math.sin((i + seed) / 9) + 0.0004 * ((seed * (i + 1)) % 5 - 2) / 2
        )
        rates.append({"time": (now - timedelta(minutes=15 * (BARS - i))).isoformat().replace("+00:00", "Z"),
                      "open": price, "high": price * 1.0005, "low": price * 0.9995, "close": price,
                      "tick_volume": 100})  # fmt: skip
    return {"timestamp": now.isoformat().replace("+00:00", "Z"), "symbol": instrument, "timeframe": timeframe,
            "simulated": True, "rates": rates}  # fmt: skip


def _legacy_positions(positions: list[Any] | None) -> list[dict[str, Any]] | None:
    if positions is None:
        return None  # unknown, not empty
    return [
        {"symbol": p.symbol, "type": 0 if p.side.value == "BUY" else 1, "volume": p.volume}
        for p in positions
    ]


def _daily_stats(snap: Any) -> dict[str, Any]:
    """Today's closed trades from the gateway; without them the daily-loss check fails closed."""
    account, deals = snap.account, snap.deals
    if account is None or deals is None:
        return {}
    today = datetime.now(UTC).date()
    closed = [d for d in deals if d.close_time.date() == today]
    pnl = sum(d.profit for d in closed)
    return {
        "trades_today": len(closed),
        "pnl_today": pnl,
        "pnl_today_fraction": pnl / account.balance if account.balance else None,
        "volume_today": sum(d.volume for d in closed),
        "source": "mt5-gateway closed trades",
    }
