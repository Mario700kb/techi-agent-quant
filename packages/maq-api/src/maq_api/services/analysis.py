"""Operator-controlled AI analysis. **Analysis is not trading authorization.**

Workflow:

1. ``create`` validates the request (instrument, timeframe, mode, agents).
   *Research* mode (real providers, may cost money) needs
   ``MAQ_API_ENABLE_PAID_ANALYSIS=1``, set by the operator on the server. The
   dashboard cannot set it. The request is stored as ``awaiting_confirmation``
   with a one-time confirmation code (only its SHA-256 is stored), valid for
   10 minutes. **No provider is called at this point.** An optional
   idempotency key makes a repeated create return the first request.
2. ``confirm`` needs that code *and* an explicit cost acknowledgement. Only
   then is the run queued. The code is single-use.
3. The run is *claimed* atomically (``queued -> running`` in one UPDATE), so a
   request runs at most once. Each selected agent is called **exactly once**:
   no automatic retries (SDK retries off), no JSON "repair" call, no tool
   loops, each call behind its own timeout. A failing or hanging provider is
   recorded and does not affect the others. Then the signals are fused and
   the risk guards applied.
4. The result is stored like any analysis run (``source=operator``), linked to
   the request, with full provenance (providers, market data, config hashes,
   code version). Broker writes stay locked: nothing here can reach an
   executor, and an approved risk check is not an execution permission.
5. A request that was queued or running when the API stopped is marked
   ``interrupted`` at the next start-up. It is never resumed: resuming could
   call (and charge) a provider a second time.

*Offline simulation* uses deterministic simulated agents (never a provider)
and needs no enablement or code. Its data is either **historical Demo bars**
from the gateway (labelled with their freshness) or **synthetic bars**; the
run is stored with ``simulated = True`` and never counts towards provider
statistics. Simulated confidence is a heuristic, and agreement between
simulated agents is not independent model consensus.

Market data for *research* comes from the read-only gateway (DEMO account)
and must be FRESH (``services.freshness``): stale, closed-market or
future-dated quotes are refused before any provider is called. Account
logins are never put into the snapshot.
"""

from __future__ import annotations

import asyncio
import copy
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
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from maq_api.db.models import (
    Agent,
    AgentOutput,
    AiAccount,
    AnalysisRequest,
    AnalysisRun,
    DashboardSetting,
)
from maq_api.db.session import Database
from maq_api.fusion2.costs import entry_record
from maq_api.fusion2.entry import baseline_semantics
from maq_api.market_provenance import AccountIdentity
from maq_api.redaction import redact
from maq_api.security.envelope import CredentialError
from maq_api.services import ai_accounts, ai_context, ai_costs, ai_profiles, ai_registry, api_agents
from maq_api.services import providers as ai_providers
from maq_api.services.events import EventRecorder
from maq_api.services.freshness import Verdict, bars_current, classify
from maq_api.services.ingest import CycleIngestor
from maq_api.services.market import MarketMonitor, resolve_symbol
from maq_api.status import ConnectionState, DataOrigin, EventCategory, Severity
from maq_core.config import AppConfig
from maq_core.domain import Timeframe

if TYPE_CHECKING:
    from maq_api.security.envelope import SecretStore

log = logging.getLogger(__name__)

MODES = {"research": True, "offline_simulation": False}  # mode -> may cost money
TIMEFRAMES = ("M5", "M15", "M30", "H1", "H4", "D1")
CORE_AGENTS = ("gpt", "claude", "gemini", "deepseek")  # ``models`` of fusion_config.yaml
EXTRA_AGENTS = ("nvidia",)  # v03.25.0: in the fusion of a run only when that run selected it
#: the entry decisions of a run that selected the fifth agent are their own baseline epoch (diagnostics, experiments)
FIVE_AGENT_EPOCH = "five-agent-entry/1"
#: runs whose request states the live entry rules, defines the regimes and asks for a HOLD reason: results before and
#: after are never pooled (``fusion2.results``)
#: /2 (2026-12-24): also the closest stop of each side, and DeepSeek and NVIDIA are asked for the reason once more
ENTRY_RULES_EPOCH = "entry-rules/2"
#: a request with the section ``market_context`` is another request again (``request_epoch``)
#: agents that often left ``hold_reason`` out (2026-12-24: 15 of 26 HOLDs): their request ends with ``hold_reminder``
HOLD_REMINDED = ("deepseek", "nvidia")
#: 2026-12-27: every agent is also asked for its probability of a higher bid in 60 minutes, for BUY, SELL and HOLD alike.
#: Only the A7 decision scorecard reads it: no vote, regime, size, stop, risk or schedule does
PROBABILITY_KEY = "p_up_60m"
PROBABILITY_EPOCH = "direction-probability/1"
#: operator decision 2026-12-17: with five valid answers three agents must agree on the regime. Four or fewer keep the
#: 0.66 ratio of fusion_config.yaml (3 of 4, 2 of 3, 2 of 2), which is never lowered.
FIVE_AGENT_REGIME = {5: 3}
RESEARCH_AGENTS = (*CORE_AGENTS, *EXTRA_AGENTS)
PROVIDERS = {
    "gpt": ("OpenAI (Codex CLI)", "cli"),
    "claude": ("Anthropic (Claude Code CLI)", "cli"),
    "gemini": ("Google (Gemini CLI)", "cli"),
    "deepseek": ("NVIDIA NIM (DeepSeek)", "api"),
    "nvidia": ("NVIDIA API", "api"),
}
CONFIRMATION_TTL = timedelta(minutes=10)
PAID_SWITCH_KEY = "paid_analysis_switch"  # dashboard_settings row; absent or unreadable = off
TERMINAL_STATES = frozenset(
    {"completed", "partial", "failed", "discarded", "expired", "interrupted"}
)
DEFAULT_TIMEOUT_SECONDS = 180
SIMULATED_TIMEOUT_SECONDS = 10
TIMEOUT_GRACE_SECONDS = 15  # the provider's own timeout should fire first
MAX_PARALLEL_PROVIDERS = 5  # v03.23.0: one thread per configured provider, never more
_SYMBOL = re.compile(r"^[A-Z0-9._#-]{2,20}$")
_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_ACTIONS = {"BUY", "SELL", "HOLD"}
BARS = 100  # synthetic bars (offline simulation)
# F17-B2 (operator decision 2026-11-19): 50 completed bars of the analysed timeframe go to the
# models (was 100), plus the forming bar, the last M5 bars and the levels (bar_context).
PROMPT_BARS = 50

# v03.26.0 (AQ #35): a scheduled run goes on without a provider that cannot be called at all, as it does when a call fails.
# It needs this many agents left; with fewer the whole run is refused before anything is paid. Votes, weights, the quorum of
# 2 and the regime rule are unchanged: an agent left out abstains exactly like one whose call failed.
MIN_SCHEDULED_AGENTS = 3

EXECUTION_NOTE = (
    "Analysis only. Broker writes are locked; a risk approval is not an execution permission "
    "and no order was or can be sent from this run."
)


def extra_agents(selected: Sequence[str]) -> list[str]:
    return [a for a in EXTRA_AGENTS if a in selected]


def schema_for(name: str, schema: dict[str, Any]) -> dict[str, Any]:
    """The output schema of one agent. The shared file lists the four original names; a fifth agent gets a copy that names
    it, for its prompt and its validation, so the requests of the other four stay byte for byte."""
    if name not in EXTRA_AGENTS:
        return schema
    own = copy.deepcopy(schema)
    own["properties"]["model"]["enum"] = [name]
    return own


#: Answer fields that no vote, regime, price, size, risk or time limit is taken from. A fifth agent is asked for them like
#: the others, but its answer is not refused over them. Every other field stays mandatory and strictly checked, except the
#: ``ttl_minutes`` of a HOLD: it only shortens how long the scheduler keeps that HOLD, and without it the operator's own
#: limit holds.
UNUSED_ANSWER_FIELDS = ("timestamp", "volume", "horizon", "analysis", "reason_codes", "invalidation")


def accepted_schema(name: str, schema: dict[str, Any]) -> dict[str, Any]:
    """What an answer must satisfy. For the four original agents the schema they are sent. For a fifth agent the same rules
    without the fields the system does not use; ``ttl_minutes`` (the time limit of a position) only for BUY and SELL."""
    own = schema_for(name, schema)
    if name not in EXTRA_AGENTS:
        return own
    own["required"] = [f for f in own["required"] if f not in (*UNUSED_ANSWER_FIELDS, "ttl_minutes")]
    context = own["properties"]["context"]
    context["required"] = [f for f in context["required"] if f != "key_levels"]
    own["if"] = {"properties": {"action": {"enum": ["BUY", "SELL"]}}, "required": ["action"]}
    own["then"] = {"required": ["ttl_minutes"]}
    return own


def hold_reminder() -> str:
    """The last lines of the request of a ``HOLD_REMINDED`` agent. An answer without the reason stays valid."""
    from maq_api.services.ai_diagnostics import AGENT_HOLD_REASONS

    return ("\nCheck before you answer: when `action` is \"HOLD\", the JSON object also has the top-level field "
            f"`hold_reason`, with exactly one of: {', '.join(AGENT_HOLD_REASONS)}. Leave it out for BUY and SELL.\n")  # fmt: skip


def probability_question(snapshot: Mapping[str, Any]) -> str:
    """The lines that ask for ``PROBABILITY_KEY``: gold requests that state the entry rules, so that ``request_epoch`` names
    them. Any other request stays byte for byte."""
    if snapshot.get("symbol") != "XAUUSD" or not snapshot.get("entry_rules"):
        return ""
    return (f"\nOne separate number, only for measurement. Decide first, exactly as specified above. Then add the top-level field "
            f"`{PROBABILITY_KEY}` to the same JSON object, for BUY, SELL and HOLD alike: your probability, a decimal from 0.0 to 1.0, that "
            "the bid 60 minutes from now is higher than the bid now. 0.5 means you have no view; use two decimals. It is not `confidence`, "
            "nothing is traded on it, and it must not change your decision.\n")  # fmt: skip


def drop_bad_probability(signal: dict[str, Any]) -> None:
    """A ``PROBABILITY_KEY`` that is no number from 0 to 1 is removed and named in ``ignored_fields``, never repaired; the
    answer stays valid. A missing one is simply missing (counted by ``scorecard_live.status``)."""
    value = signal.get(PROBABILITY_KEY, 0.5)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
        del signal[PROBABILITY_KEY]
        signal["ignored_fields"] = [*(signal.get("ignored_fields") or []), PROBABILITY_KEY]


def without_written_probability(text: str) -> str | None:
    """``text`` with the value of its top-level ``PROBABILITY_KEY`` replaced by null; None when the key is not there.

    Used only after the answer could not be read (``.55``, ``55%``, ``0,55`` are no JSON): the measurement must not cost the
    vote. The value ends at its line, at the closing brace or before the next key; ``drop_bad_probability`` then names it."""
    at = api_agents.top_level_key(text, PROBABILITY_KEY)
    if at is None:
        return None
    value = text.index(":", at + len(PROBABILITY_KEY) + 2) + 1
    written = re.compile(r'\s*[^\s,}][^\n}]*?(?=\s*(?:,\s*"|\n|\}|$))').match(text, value)
    rest = text[written.end() if written else value :]
    return text[:value] + " null" + ("," if rest.lstrip().startswith('"') else "") + rest


def drop_unused(signal: dict[str, Any], schema: dict[str, Any]) -> None:
    """Remove the unused fields of an answer that do not fit their own description, and name the ones that are missing or
    were removed in ``ignored_fields``. Nothing is repaired or filled in."""
    from jsonschema import Draft7Validator  # type: ignore[import-untyped]

    fields = schema["properties"]
    ignored = []
    for name in (*UNUSED_ANSWER_FIELDS, *(("ttl_minutes",) if signal.get("action") == "HOLD" else ())):
        if name not in signal or not Draft7Validator(fields[name]).is_valid(signal[name]):
            signal.pop(name, None)
            ignored.append(name)
    context, levels = signal.get("context"), fields["context"]["properties"]["key_levels"]
    if isinstance(context, dict) and ("key_levels" not in context
                                      or not Draft7Validator(levels).is_valid(context["key_levels"])):  # fmt: skip
        context.pop("key_levels", None)
        ignored.append("context.key_levels")
    signal.pop("ignored_fields", None)  # the server's own note, never the model's
    if ignored:
        signal["ignored_fields"] = ignored


def with_extra_agents(config: dict[str, Any], extra: Sequence[str]) -> dict[str, Any]:
    """The fusion configuration of a run that also selected ``extra`` agents: the same rules, one more equal voice, and
    the explicit regime count for five valid answers.

    The agent joins ``models`` (a failed answer then abstains like any other) with the mean weight of the configured
    models; the fusion engine would count a voter without a weight as 1.0. An AI profile that asks for MORE regime
    agreement than 3 of 4 keeps its own ratio. Nothing selected: ``config`` itself."""
    models = list(config.get("models") or [])
    new = [a for a in extra if a not in models]
    if not new:
        return config
    voting = dict(config.get("voting") or {})
    weights = dict(voting.get("default_weights") or {})
    known = [float(weights.get(m, 1.0)) for m in models]
    share = sum(known) / len(known) if known else 1.0
    voting["default_weights"] = {**weights, **dict.fromkeys(new, share)}
    out = {**config, "models": [*models, *new], "voting": voting}
    regime = dict(config.get("regime_agreement") or {})
    if float(regime.get("min_agreement_ratio", 1.0)) <= 3 / 4:
        out["regime_agreement"] = {**regime, "min_agreeing_by_valid": dict(FIVE_AGENT_REGIME)}
    return out


class AnalysisError(Exception):
    """A request that cannot proceed; ``code`` maps to an HTTP status in the routes."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


class UnavailableAgent:
    """An agent whose enabled account cannot be used. Nothing is sent: it is recorded as failed and abstains.

    It exists so that the agent never falls back to another transport or key (v03.26.0, AQ #35)."""

    transport = "none (nothing was sent)"

    def __init__(self, name: str, problem: Exception) -> None:
        self.name, self.model = name, "unavailable"
        self._reason = str(problem) if isinstance(problem, AnalysisError) else "the stored key could not be opened"

    def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError(f"not called: {self._reason}")


class SignalAgent(Protocol):
    name: str
    model: str

    def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]: ...


AgentFactory = Callable[[str, list[str]], list[SignalAgent]]


@dataclass
class ProviderResult:
    """The one call of one agent in one run."""

    agent: SignalAgent
    status: str
    signal: dict[str, Any] | None
    error: str | None
    called_at: datetime
    latency_ms: float
    queue_ms: float  # from the start of the provider stage to this call
    timeout: float
    # read when the call ends: an abandoned (timed out) thread may still change its agent later
    model: str | None = None
    usage: dict[str, int] | None = None
    diagnostics: dict[str, Any] | None = None
    extra: Any = None  # v03.24.0: the raw ``position_management`` block of this answer

    @property
    def progress(self) -> str:
        return {"ok": "done", "timeout": "timeout"}.get(self.status, "failed")


@dataclass
class MarketContext:
    snapshot: dict[str, Any]
    source: str  # mt5-gateway | synthetic
    age_seconds: float | None
    origin: DataOrigin
    positions: list[dict[str, Any]] | None = None
    daily_stats: dict[str, Any] = field(default_factory=dict)
    provenance: dict[str, Any] = field(default_factory=dict)


def _hash(code: str) -> str:
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()


def _iso(when: datetime | None) -> str | None:
    return when.isoformat().replace("+00:00", "Z") if when else None


def legacy(module: str, root: str) -> Any:
    """Import a legacy top-level module (agents, fusion, risk) from the project root."""
    if root not in sys.path:
        sys.path.insert(0, root)
    return importlib.import_module(module)


def _file_sha256(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


START_LOCK = 724003  # pg advisory lock key: one paid analysis is confirmed at a time (audit chains: 724001, 724002)


def _claim_start(session: Session) -> bool:
    """AF21-12 (v03.24.1): the check "nothing is running and the daily limit has room" and the confirmation that follows
    are one step. Without this, two confirmations at the same moment both passed the check (reproduced on PostgreSQL), so
    two analyses ran together and the limit could be passed by one. Held until the caller's transaction ends; never
    waits. SQLite has one writer, so the second confirmation there already sees the first."""
    if session.get_bind().dialect.name != "postgresql":
        return True
    return bool(session.scalar(select(func.pg_try_advisory_xact_lock(START_LOCK))))


def request_epoch(snapshot: Mapping[str, Any], not_asked: Sequence[str] = ()) -> str:
    """The epoch of a request that states the entry rules: ``ENTRY_RULES_EPOCH``, whether it carried market context and
    whether it asked for the probability. ``not_asked``: agents on the old transport, whose request has no such question;
    a run with one of them is a kind of its own."""
    from maq_api.services import market_context

    parts = [ENTRY_RULES_EPOCH]
    if "market_context" in snapshot:
        parts.append(market_context.EPOCH)
    if probability_question(snapshot):
        parts.append(PROBABILITY_EPOCH + (f" without {','.join(sorted(not_asked))}" if not_asked else ""))
    return "+".join(parts)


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
        provider_timeouts: dict[str, int] | None = None,
        build_info: Callable[[], dict[str, Any]] | None = None,
        secret_store: Callable[[], SecretStore | None] | None = None,
        binance: Any = None,
        request_format: ai_context.RequestFormat = ai_context.STANDARD,
        market_context: bool = False,
    ) -> None:
        self.database = database
        self.with_market_context = market_context  # 2026-12-26: off = nothing read, the request byte for byte
        self.request_format = request_format  # A7: standard unless the operator enabled an option
        # Phase 3.5: BTCUSDT / ETHUSDT ... are analysed on Binance public data and traded on the
        # separate crypto PAPER ledger (long only); every other instrument stays on MT5.
        from maq_api.services.crypto_market import CryptoMarket

        self.crypto = CryptoMarket(binance) if binance is not None else None
        self._secret_store = secret_store
        self.recorder = recorder
        self.monitor = monitor
        self._config = config
        self.project_root = project_root
        self.paid_allowed = paid_enabled  # the server switch: the ceiling (ADR-0018 Amendment 2)
        self._factory = agent_factory or self._default_factory
        self._on_change = on_change
        self._timeout_overrides = dict(provider_timeouts or {})
        self._build_info = build_info
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="analysis")
        self._lock = threading.Lock()
        self.running: dict[str, str] = {}  # agent id -> running | done | failed (current run)
        # v03.5.0: the live AI profile one run uses from start to end (runs are serial: one worker)
        self._run_profile: ai_profiles.LiveProfile | None = None

    # ------------------------------------------------------------------ AI profile (v03.5.0)
    def live_profile(self, session: Session | None = None) -> ai_profiles.LiveProfile:
        """The AI profile in force: the current run's, else the live one. The imported default
        changes nothing (account model, shipped prompt, fusion_config.yaml as it is).
        ``session``: a request's session (AQ #16: no second pooled connection)."""
        if self._run_profile is not None:
            return self._run_profile
        if session is not None:
            return ai_profiles.live(session)
        with self.database.session() as own:
            return ai_profiles.live(own)

    # ------------------------------------------------------------------ paid switch
    def paid_switch(self, session: Session | None = None) -> dict[str, Any]:
        """The panel's on/off switch for real AI analysis (default off; ADR-0018 Amendment 2).
        ``session``: a request's session (AQ #16: no second pooled connection)."""
        try:
            if session is not None:
                row = session.get(DashboardSetting, PAID_SWITCH_KEY)
                value = dict(row.value) if row is not None else {}
            else:
                with self.database.session() as own:
                    row = own.get(DashboardSetting, PAID_SWITCH_KEY)
                    value = dict(row.value) if row is not None else {}
        except Exception:  # unreadable means off, never on
            log.exception("could not read the paid-analysis switch")
            value = {}
        return {"enabled": value.get("enabled") is True, "updated_at": value.get("updated_at"),
                "updated_by": value.get("updated_by")}  # fmt: skip

    @property
    def paid_enabled(self) -> bool:
        """Real (paid) analysis runs only with the server switch AND the panel switch on."""
        return self.paid_allowed and self.paid_switch()["enabled"]

    def set_paid_switch(self, session: Session, enabled: bool, actor: str | None) -> None:
        """Turn the panel switch on or off. Callers check reauth; this records the audit event."""
        from maq_api.security import audit

        if enabled and not self.paid_allowed:
            raise AnalysisError("disabled", "the server does not allow paid analysis "
                                "(MAQ_API_ENABLE_PAID_ANALYSIS is not 1)")  # fmt: skip
        row = session.get(DashboardSetting, PAID_SWITCH_KEY)
        before = row is not None and dict(row.value).get("enabled") is True
        value = {
            "enabled": enabled,
            "updated_at": datetime.now(UTC).isoformat(),
            "updated_by": actor,
        }
        if row is None:
            session.add(DashboardSetting(key=PAID_SWITCH_KEY, value=value))
        else:
            row.value = value
        if before != enabled:
            audit.append(session, action="config.paid_analysis_" + ("enabled" if enabled else "disabled"),
                         target_type="analysis", target_id=PAID_SWITCH_KEY, actor=actor,
                         severity="warning", summary="real AI analysis turned " + ("ON" if enabled else "OFF"),
                         details={"enabled": enabled})  # fmt: skip

    # ------------------------------------------------------------------ queries
    def disabled_reason(self, mode: str, session: Session | None = None) -> str | None:
        if MODES.get(mode) and not self.paid_allowed:
            return (
                "Paid AI analysis is disabled on the server. To allow it, the operator sets "
                "MAQ_API_ENABLE_PAID_ANALYSIS=1 on the API server after configuring provider access "
                "and accepting possible provider costs. Each run still needs its own confirmation."
            )
        if MODES.get(mode) and not self.paid_switch(session)["enabled"]:
            return (
                "Real AI analysis is turned off in Settings → AI Providers. An admin turns it on "
                "there (password + code). Each run still needs its own confirmation."
            )
        return None

    def active(self, session: Session) -> AnalysisRequest | None:
        return session.scalars(
            select(AnalysisRequest)
            .where(AnalysisRequest.state.in_(["queued", "running"]))
            .order_by(AnalysisRequest.created_at.desc())
            .limit(1)
        ).first()

    def find_by_key(self, session: Session, key: str | None) -> AnalysisRequest | None:
        if not key:
            return None
        return session.scalars(
            select(AnalysisRequest).where(AnalysisRequest.idempotency_key == key)
        ).first()

    def provider_timeouts(self) -> dict[str, int]:
        """Seconds each provider call may take (config, then ``MAQ_API_PROVIDER_TIMEOUTS``)."""
        config = self._config()
        out: dict[str, int] = {}
        for name in ("gpt", "claude", "gemini"):
            seconds = DEFAULT_TIMEOUT_SECONDS
            if config is not None:
                settings = getattr(config.model.cli, name)
                seconds = int(
                    settings.timeout_seconds
                    or config.model.cli.defaults.timeout_seconds
                    or DEFAULT_TIMEOUT_SECONDS
                )
            out[name] = seconds
        out["deepseek"] = out["nvidia"] = DEFAULT_TIMEOUT_SECONDS
        for name, seconds in self._timeout_overrides.items():
            if name in out:
                out[name] = int(seconds)
        try:  # an enabled UI account sets its provider's timeout (Settings → AI Providers)
            with self.database.session() as session:
                accounts = self.enabled_accounts(session)
                for name, account in accounts.items():
                    out[name] = int(account.timeout_seconds)
            # v03.5.0: a registry entry the live AI profile selects may set its own timeout
            live = self.live_profile()
            for name in accounts:
                plan = live.slots.get(name)
                if plan is not None and plan.timeout_seconds:
                    out[name] = int(plan.timeout_seconds)
        except Exception:
            log.exception("could not read AI account timeouts")
        return out

    # ------------------------------------------------------------------ UI-managed accounts
    @staticmethod
    def enabled_accounts(session: Session) -> dict[str, AiAccount]:
        """Provider -> its enabled API-key account (ADR-0018). At most one per provider."""
        rows = session.scalars(select(AiAccount).where(
            AiAccount.enabled.is_(True), AiAccount.deleted_at.is_(None),
            AiAccount.credential_id.is_not(None), AiAccount.auth_method == "api_key",
        ).order_by(AiAccount.updated_at)).all()  # fmt: skip
        return {row.provider: row for row in rows}

    def usage_limits(self, session: Session, agent_ids: list[str], *,
                     scheduled: bool = True) -> dict[str, str]:  # fmt: skip
        """Agent id -> reason, for selected agents whose account reached its daily limit.

        ``scheduled=False`` (a manual run, a crypto veto: anything the schedule did not start) also
        keeps the calls of the scheduled runs still planned today (``analysis_schedule.
        reserved_calls``; v03.4.8, S-02): such a run may only use what is left after that reserve,
        so it can never starve the schedule. The limit itself is never raised."""
        reserved: dict[str, int] = {}
        if not scheduled:
            from maq_api.services import analysis_schedule

            reserved = analysis_schedule.reserved_calls(session)
        out: dict[str, str] = {}
        live = ai_profiles.live(session) if self._run_profile is None else self._run_profile
        for name, account in self.enabled_accounts(session).items():
            if name not in agent_ids:
                continue
            # v03.5.0: the model's USD budgets (AI Models) apply alongside the call limit
            plan = live.slots.get(name)
            model = (plan.model if plan is not None else None) or getattr(
                account, "default_model", None
            )
            budget = ai_registry.budget_refusal(session, name, model)
            if budget:
                out[name] = budget
                continue
            used = ai_accounts.calls_today(session, account.id)
            limit = account.daily_call_limit
            keep = reserved.get(name, 0)
            if used >= limit:
                out[name] = (f"daily limit reached ({used}/{limit} real calls "
                             "today, UTC); change it in Settings → AI Providers")  # fmt: skip
            elif used + keep >= limit:
                out[name] = (f"the {limit - used} call(s) left of the daily limit ({used}/{limit} "
                             f"used today, UTC) are reserved for the {keep} scheduled run(s) still "
                             "planned today; lower the schedule's daily maximum or raise the "
                             "limit in Settings → AI Providers")  # fmt: skip
        return out

    def schedule_quotas(self, session: Session, agent_ids: list[str]) -> dict[str, dict[str, Any]]:
        """Agent -> what bounds its scheduled runs a day (read only): its enabled account, the account's daily call
        limit and calls used today (UTC), the model's daily USD budget and the estimated cost of one call of THAT model
        (mean of its last 7 days' real priced calls; None from fewer than ``analysis_schedule.MIN_PRICED_CALLS``)."""
        from maq_api.services import analysis_schedule

        accounts = self.enabled_accounts(session)
        out: dict[str, dict[str, Any]] = {}
        live = ai_profiles.live(session) if self._run_profile is None else self._run_profile
        since = datetime.now(UTC) - timedelta(days=7)
        for name in dict.fromkeys(agent_ids):
            account = accounts.get(name)
            if account is None:
                out[name] = {"account": False, "daily_call_limit": None, "calls_today": None, "model": None,
                             "daily_budget_usd": None, "per_call_usd": None, "priced_calls": 0}  # fmt: skip
                continue
            plan = live.slots.get(name)
            model = (plan.model if plan is not None else None) or getattr(account, "default_model", None)
            found = ai_registry.entry_for(session, name, model)
            budget = found[1].budgets.daily_usd if found is not None else None
            n, total = session.execute(select(func.count(AgentOutput.id), func.sum(AgentOutput.cost_usd))
                                       .join(AnalysisRun, AnalysisRun.id == AgentOutput.run_id)
                                       .where(AgentOutput.agent_id == name, AgentOutput.model == model,  # this model's price only
                                              AgentOutput.cost_usd.is_not(None),
                                              AnalysisRun.simulated.is_(False), AgentOutput.created_at >= since)).one()  # fmt: skip
            out[name] = {"account": True, "daily_call_limit": int(account.daily_call_limit),
                         "calls_today": ai_accounts.calls_today(session, account.id), "model": model,
                         "daily_budget_usd": budget, "priced_calls": int(n or 0),
                         "per_call_usd": round(float(total) / n, 6) if n and n >= analysis_schedule.MIN_PRICED_CALLS
                         and total is not None else None}  # fmt: skip
        return out

    def scheduled_panel(self, session: Session, chosen: list[str]) -> tuple[list[str], dict[str, str]]:
        """The agents a scheduled run calls, and the ones it leaves out with the reason.

        An original agent is left out only while ``MIN_SCHEDULED_AGENTS`` remain; otherwise it stays in the list, so the
        normal checks refuse the run and name it. A fifth agent is always left out when it is unavailable."""
        refused = {**self.selectable_agents(session), **self.usage_limits(session, chosen)}
        out = {a: str(refused[a]) for a in chosen if refused.get(a)}
        if len(chosen) - len(out) < MIN_SCHEDULED_AGENTS:
            out = {a: why for a, why in out.items() if a in EXTRA_AGENTS}
        return [a for a in chosen if a not in out], out

    @staticmethod
    def provider_label(name: str, account: AiAccount | None) -> str:
        if account is None:
            return PROVIDERS[name][0]
        return f"{ai_providers.PROVIDERS[name].label} API ({account.name})"

    def selectable_agents(self, session: Session | None = None) -> dict[str, str | None]:
        """Agent id -> None when it can be selected for research, else the reason it cannot.

        ``session``: a request's session; without one, ONE own session serves every read (AQ #16:
        a request never holds two pooled connections)."""
        if session is None:
            with self.database.session() as own:
                return self.selectable_agents(own)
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
        out["nvidia"] = "needs an enabled NVIDIA account (Settings → AI Providers)"  # no other transport
        # A free readiness check that *failed* (not signed in, key rejected, unreachable) blocks
        # selection; UNVERIFIED does not (it cannot be proven for free), but is shown to the user.
        try:
            with session.begin_nested():  # a failed read leaves the caller's transaction usable
                for agent in session.scalars(select(Agent).where(Agent.id.in_(list(out)))):
                    if out.get(agent.id) is None:
                        failed = _failed_readiness(agent.readiness)
                        if failed:
                            out[agent.id] = failed
        except Exception:  # the readiness cache must never make the page fail
            log.exception("could not read agent readiness")
        try:  # an enabled API-key account makes its provider selectable, within its daily limit
            with session.begin_nested():
                accounts = self.enabled_accounts(session)
                limits = self.usage_limits(session, list(accounts))
            for name in accounts:
                if name != "nvidia":
                    out[name] = limits.get(name)
                else:  # refused until the stored confirmation was read (a failed read keeps the refusal)
                    out[name] = "its terms of use are not confirmed (Settings → AI Providers)"
                    if ai_accounts.usage_approval(session) is not None:
                        paused = ai_accounts.pause(session, accounts[name])
                        out[name] = limits.get(name) or (paused.reason if paused else None)
        except Exception:
            log.exception("could not read AI accounts")
        try:  # v03.5.0: the live AI profile can switch a slot off or point it at a registry model
            with session.begin_nested():
                live = ai_profiles.live(session)
                accounts = self.enabled_accounts(session)
                for name in list(out):
                    plan = live.slots.get(name)
                    if plan is None:
                        continue
                    account = accounts.get(name)
                    reason = ai_profiles.slot_refusal(
                        session, plan, live, account_model=account.default_model if account else None,
                        has_account=account is not None)  # fmt: skip
                    if reason:
                        out[name] = reason
        except Exception:  # an unreadable profile never lets a paid call through: fail closed
            log.exception("could not read the live AI profile")
            out = dict.fromkeys(out, "the live AI profile could not be read")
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
        idempotency_key: str | None = None,
        scheduled: bool = False,
    ) -> tuple[AnalysisRequest, str | None]:
        """``scheduled``: started by ``AnalysisScheduler`` (its runs draw on the calls the other
        runs must leave to it, see ``usage_limits``)."""
        instrument = instrument.strip().upper()
        if not _SYMBOL.match(instrument):
            raise AnalysisError("invalid", f"not an instrument symbol: {instrument!r}")
        if timeframe not in TIMEFRAMES:
            raise AnalysisError("invalid", f"timeframe must be one of {', '.join(TIMEFRAMES)}")
        if mode not in MODES:
            raise AnalysisError("invalid", f"mode must be one of {', '.join(MODES)}")
        if idempotency_key is not None and not _IDEMPOTENCY_KEY.match(idempotency_key):
            raise AnalysisError("invalid", "idempotency key: 8-64 letters, digits, '-' or '_'")
        chosen = list(dict.fromkeys(a for a in agents if a))  # no agent twice
        if not chosen:
            raise AnalysisError("invalid", "select at least one research agent")
        unknown = [a for a in chosen if a not in RESEARCH_AGENTS]
        if unknown:
            raise AnalysisError("invalid", f"not research agents: {', '.join(unknown)}")
        reason = self.disabled_reason(mode, session)
        if reason:
            raise AnalysisError("disabled", reason)
        paid = MODES[mode]
        left_out: dict[str, str] = {}
        if paid and scheduled:  # the schedule never waits for one provider that cannot be called
            chosen, left_out = self.scheduled_panel(session, chosen)
            if not chosen:
                raise AnalysisError("invalid", "; ".join(f"{a}: {r}" for a, r in left_out.items()))
        if paid:
            from maq_api.services.engine_guard import halted

            halt = halted(self.market_for(instrument)[0])
            if halt is not None:  # crypto plan phase 0: no paid call for a stopped engine
                raise AnalysisError("halted", halt.reason())
        if paid:
            limited = self.usage_limits(session, chosen, scheduled=scheduled)
            if limited:
                raise AnalysisError(
                    "usage_limit", "; ".join(f"{a}: {r}" for a, r in limited.items())
                )
            blocked = {a: r for a, r in self.selectable_agents(session).items() if a in chosen and r}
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
        timeouts = self.provider_timeouts()
        accounts = self.enabled_accounts(session) if paid else {}
        request = AnalysisRequest(
            instrument=instrument,
            timeframe=timeframe,
            mode=mode,
            agents={"ids": chosen},
            state="awaiting_confirmation" if paid else "queued",
            paid_calls=len(chosen) if paid else 0,
            estimated_cost_usd=estimate,
            progress={"agents": dict.fromkeys(chosen, "pending")},
            idempotency_key=idempotency_key,
            provenance={
                "simulated": not paid,
                "agents": [
                    {
                        "agent": a,
                        "provider": (
                            self.provider_label(a, accounts.get(a))
                            if paid
                            else "simulated (no provider)"
                        ),
                        "ai_account_id": accounts[a].id if a in accounts else None,
                        "timeout_seconds": timeouts[a] if paid else SIMULATED_TIMEOUT_SECONDS,
                    }
                    for a in chosen
                ],
                "retries": 0,
                "cost_estimate_usd": estimate,
                **({"agents_left_out": left_out} if left_out else {}),
            },
        )
        code = None
        if paid:
            code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
            request.confirmation_hash = _hash(code)
            request.confirmation_expires_at = datetime.now(UTC) + CONFIRMATION_TTL
        try:
            with session.begin_nested():
                session.add(request)
                session.flush()
        except IntegrityError:
            # Two identical creates raced on the same idempotency key: the first one wins.
            raise AnalysisError("duplicate", "a request with this idempotency key exists") from None
        self.recorder.record(
            session, EventCategory.ANALYSIS, Severity.INFO, "analysis_requested",
            f"{mode} analysis of {instrument} {timeframe} requested ({len(chosen)} agent(s)"
            + (", awaiting confirmation" if paid else "") + ")"
            + "".join(f"; left out: {a}: {r}" for a, r in left_out.items()),
            details={"request_id": request.id, "agents": chosen, "paid_calls": request.paid_calls},
        )  # fmt: skip
        return request, code

    def confirm(
        self,
        session: Session,
        request_id: str,
        *,
        code: str,
        acknowledge_costs: bool,
        scheduled: bool = False,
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
        reason = self.disabled_reason(request.mode, session)
        if reason:
            raise AnalysisError("disabled", reason)
        if not acknowledge_costs:
            raise AnalysisError("invalid", "acknowledge the possible provider costs to confirm")
        if not request.confirmation_hash or not hmac.compare_digest(
            request.confirmation_hash, _hash(code)
        ):
            raise AnalysisError("invalid", "wrong confirmation code")
        if not _claim_start(session):
            raise AnalysisError("busy", "another analysis is being started")
        if self.active(session) is not None:
            raise AnalysisError("busy", "another analysis is queued or running")
        limited = self.usage_limits(session, list(request.agents.get("ids", [])),
                                    scheduled=scheduled)  # fmt: skip
        if limited:  # requests waiting for confirmation are not counted until they run
            raise AnalysisError("usage_limit", "; ".join(f"{a}: {r}" for a, r in limited.items()))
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

    def recover_interrupted(self, session: Session) -> int:
        """Mark requests left queued/running by a previous process ``interrupted`` (never resumed).

        Resuming could call -- and charge -- a provider a second time. Agents marked ``running``
        at the stop may or may not have been billed; the record says so.
        """
        rows = list(
            session.scalars(
                select(AnalysisRequest).where(AnalysisRequest.state.in_(["queued", "running"]))
            )
        )
        now = datetime.now(UTC)
        for request in rows:
            agents = dict((request.progress or {}).get("agents", {}))
            in_flight = [a for a, s in agents.items() if s == "running"]
            request.progress = {
                "agents": {a: ("interrupted" if s in ("running", "pending") else s)
                           for a, s in agents.items()}
            }  # fmt: skip
            request.state, request.finished_at = "interrupted", now
            request.error = (
                f"the API stopped while this request was {'running' if in_flight or request.started_at else 'queued'}; "
                "it was not resumed (no automatic paid calls)"
                + (f". Call in flight, outcome unknown: {', '.join(in_flight)}" if in_flight else "")
            )  # fmt: skip
            self.recorder.record(
                session, EventCategory.ANALYSIS, Severity.WARNING, "analysis_interrupted",
                f"analysis {request.id[:8]} of {request.instrument} was interrupted by a restart "
                "and not resumed", details={"request_id": request.id, "in_flight": in_flight},
            )  # fmt: skip
        return len(rows)

    def _get(self, session: Session, request_id: str) -> AnalysisRequest:
        request = session.get(AnalysisRequest, request_id)
        if request is None:
            raise AnalysisError("not_found", "unknown analysis request")
        return request

    # ------------------------------------------------------------------ markets (Phase 3.5)
    def market_for(self, instrument: str) -> tuple[str, Any]:
        """(PAPER ledger, market) of an instrument: Binance Spot symbols, else MT5."""
        from maq_api.services.signal_paper import BINANCE_SPOT, MT5

        if self.crypto is not None and self.crypto.handles(instrument):
            return BINANCE_SPOT, self.crypto
        return MT5, self.monitor

    def _profile(self, engine: str) -> Any:
        """The engine profile for Binance Spot (crypto plan phase 0); None: MT5 reads the shared
        files exactly as before. An invalid crypto profile raises (no silent fallback)."""
        from maq_api.services.engine_profile import BINANCE_SPOT, load_profile

        if engine != BINANCE_SPOT:
            return None
        return load_profile(self.monitor.settings.config_dir, engine)

    def verdict(self, instrument: str, *, now: datetime | None = None) -> Verdict:
        verdict: Verdict = self.market_for(instrument)[1].verdict(instrument, now=now)
        return verdict

    def instruments(self) -> list[str]:
        """What can be analysed: the MT5 instruments, plus Binance symbols while the feed runs."""
        names = list(self.monitor.instruments)
        if self.crypto is not None and self.crypto.feed.active:
            names += [s for s in self.crypto.feed.symbols if s not in names]
        return names

    # ------------------------------------------------------------------ market data
    async def market_context(self, instrument: str, timeframe: str, mode: str) -> MarketContext:
        """Build the snapshot from the read-only gateway; synthetic only for offline simulation.

        Research needs a FRESH quote and current bars. Offline simulation uses the Demo bars
        whatever their freshness (labelled), or synthetic bars when there is no Demo link.
        """
        paid = MODES[mode]
        if self.crypto is not None and self.crypto.handles(instrument):
            crypto = await self._crypto_context(instrument, timeframe, paid)
            if crypto is not None:
                return crypto
            return self._synthetic_context(
                instrument, timeframe, "the Binance feed is not connected"
            )
        snap = self.monitor.snapshot
        broker = self.monitor._broker
        hold = self.monitor.held()  # v03.4.8: an MT5 account switch runs or failed
        if hold is not None and paid:
            raise AnalysisError("no_data", f"market data unavailable: {hold}")
        live = (
            snap.state in (ConnectionState.CONNECTED, ConnectionState.STALE)
            and broker is not None
            and hold is None
        )
        why_synthetic = hold or f"the MT5 Demo gateway is {snap.state.value.replace('_', ' ')}"
        if live and snap.account is not None and snap.account.kind.value == "demo":
            assert broker is not None
            symbol = resolve_symbol(
                instrument, snap.available_symbols, self.monitor.settings.symbol_map
            )
            if symbol is None:
                if paid:
                    raise AnalysisError("no_data", f"{instrument} is not offered by the broker")
                why_synthetic = f"{instrument} is not offered by the broker"
            else:
                try:
                    spec = await broker.symbol_spec(symbol)
                    tick = await broker.tick(symbol)
                    bars = await broker.bars(symbol, Timeframe(timeframe), PROMPT_BARS)
                except Exception as error:
                    if paid:
                        raise AnalysisError(
                            "no_data", f"market data unavailable: {type(error).__name__}"
                        ) from error
                    why_synthetic = f"Demo market data unavailable ({type(error).__name__})"
                else:
                    extra = await self._fresh_extras(broker, symbol, timeframe)
                    # F-02/F-07: the data must come from the account the monitor observed; a
                    # switch during the reads (or an unconfirmable account) yields no run data.
                    observed = snap.identity
                    confirmed = await self.monitor.read_identity()
                    if (
                        observed is not None
                        and confirmed is not None
                        and confirmed.same_account(observed)
                    ):
                        # last: whatever happens here, the analysis already has its data
                        around = await self._context_reads(broker, instrument, symbol, snap.available_symbols)
                        if around is not None:
                            tick, around = await self._after_context(broker, symbol, tick, around, confirmed)
                        extra["around"] = around
                        return self._demo_context(instrument, timeframe, paid, symbol, spec, tick,
                                                  bars, extra, identity=confirmed)  # fmt: skip
                    if paid:
                        raise AnalysisError("no_data", "market data unavailable: the MT5 account "
                                            "changed or could not be confirmed while the data "
                                            "were read; nothing was sent to a provider")  # fmt: skip
                    why_synthetic = "the MT5 account could not be confirmed during the read"
        if paid:
            raise AnalysisError("no_data", "market data unavailable: the MT5 Demo gateway is not connected "
                                f"({snap.state.value}); research runs need live, fresh DEMO data")  # fmt: skip
        return self._synthetic_context(instrument, timeframe, why_synthetic)

    @staticmethod
    def _synthetic_context(instrument: str, timeframe: str, why_synthetic: str) -> MarketContext:
        snapshot = _synthetic_snapshot(instrument, timeframe)
        return MarketContext(
            snapshot, "synthetic", None, DataOrigin.SYNTHETIC,
            provenance={
                "kind": "synthetic", "label": "Synthetic bars (no market data)",
                "source": "synthetic", "origin": DataOrigin.SYNTHETIC.value,
                "reason": why_synthetic, "bars": len(snapshot["rates"]),
                "freshness": "not_applicable", "snapshot_taken_at": snapshot["timestamp"],
            },
        )  # fmt: skip

    async def _context_reads(self, broker: Any, instrument: str, symbol: str, available: Any) -> dict[str, Any] | None:
        """The bars of ``services.market_context``, or None while it is off or the run is not about gold."""
        from maq_api.services import market_context

        if not self.with_market_context or instrument != market_context.INSTRUMENT:
            return None
        return await market_context.read(broker, available, self.monitor.settings.symbol_map, symbol)

    async def _after_context(self, broker: Any, symbol: str, tick: Any, around: dict[str, Any], observed: Any) -> tuple[Any, dict[str, Any]]:
        """The quote again, because it aged meanwhile, and the account again. If either fails the first quote stays; bars whose
        account is not confirmed are left out."""
        from maq_api.services.market_context import CONFIRM_SECONDS

        try:
            async with asyncio.timeout(CONFIRM_SECONDS):
                newer, account = await broker.tick(symbol), await self.monitor.read_identity()
        except Exception:
            newer, account = None, None
        if newer is None or account is None or not account.same_account(observed):
            wanted = {*around["bars"], *around["errors"]}
            return tick, {"bars": {}, "errors": {**dict.fromkeys(wanted, "the account could not be confirmed afterwards"), **around["errors"]}}
        return newer, around

    @staticmethod
    async def _fresh_extras(broker: Any, symbol: str, timeframe: str) -> dict[str, Any]:
        """F17-B2: the M1 bars for the forming bar and the last completed M5 bars.

        Context only: a failure leaves them out (recorded) and never stops the run.
        """
        from maq_api.services import bar_context

        out: dict[str, Any] = {"m1": [], "m5": [], "errors": []}
        minutes = bar_context.timeframe_minutes(timeframe)
        if minutes and 1 < minutes <= bar_context.MAX_FORMING_MINUTES:
            try:
                out["m1"] = await broker.bars(symbol, Timeframe.M1, minutes)
            except Exception as error:
                out["errors"].append(f"M1 bars unavailable ({type(error).__name__})")
        if minutes and minutes > 5:
            try:
                out["m5"] = await broker.bars(symbol, Timeframe.M5, bar_context.RECENT_M5)
            except Exception as error:
                out["errors"].append(f"M5 bars unavailable ({type(error).__name__})")
        return out

    def _paper_account(self, currency: str | None, engine: str = "mt5") -> dict[str, Any]:
        from maq_api.services import signal_paper

        with self.database.session() as session:
            state = signal_paper.risk_state(session, engine=engine)
            # F18-C1: which ones, not a count
            positions = signal_paper.open_positions_view(session, engine=engine)
        spot = engine == signal_paper.BINANCE_SPOT
        return {
            "kind": "paper", "balance": state["balance"], "currency": currency,
            "open_positions": state["open_positions"], "positions": positions,
            "open_risk": state["open_risk"],
            "pnl_today": state["pnl_today"],
            **({"free_cash": round(state["balance"] - state["open_notional"], 2)} if spot else {}),
            "note": ("Crypto PAPER account (USDT): positions are simulated on Binance public prices "
                     "under Binance Spot rules (long only, no leverage, 0.1 % fee per side) and "
                     "sized by the system (at most 1 % risk at the stop); never an exchange order."
                     if spot else
                     "PAPER account: positions are simulated from live DEMO quotes and sized by "
                     "the system (at most 1 % risk at the stop); never a broker order."),
        }  # fmt: skip

    async def _crypto_context(self, instrument: str, timeframe: str,
                              paid: bool) -> MarketContext | None:  # fmt: skip
        """Binance Spot public data for the models (Phase 3.5); None: use synthetic bars (free).

        The same gates as the DEMO path: a FRESH quote and current completed bars, otherwise a
        real analysis is refused before any provider call.
        """
        from types import SimpleNamespace

        from maq_api.services import bar_context
        from maq_api.services.crypto_market import LEDGER_CURRENCY, spot_spec
        from maq_api.services.signal_paper import BINANCE_SPOT, SPOT_FEE_RATE
        from maq_api.services.stops import stop_units
        from maq_markets.binance import BinanceError

        assert self.crypto is not None
        feed = self.crypto.feed
        snap = feed.snapshot
        if not feed.active or snap.state is not ConnectionState.CONNECTED:
            if paid:
                raise AnalysisError("no_data", f"market data unavailable: the Binance feed is "
                                    f"{snap.state.value.replace('_', ' ')} ({snap.detail}); "
                                    "nothing was sent to a provider")  # fmt: skip
            return None
        rule = snap.rules.get(instrument)
        spec = spot_spec(rule) if rule is not None else None
        quote = snap.quotes.get(instrument)
        if spec is None or quote is None:
            if paid:
                raise AnalysisError("no_data", f"{instrument}: no Binance rules or quote for the "
                                    f"{LEDGER_CURRENCY} PAPER ledger yet")  # fmt: skip
            return None

        def bar(c: Any) -> Any:
            return SimpleNamespace(time=c.open_time, open=float(c.open), high=float(c.high),
                                   low=float(c.low), close=float(c.close),
                                   tick_volume=float(c.volume))  # fmt: skip

        minutes = bar_context.timeframe_minutes(timeframe)
        extra: dict[str, Any] = {"m1": [], "m5": [], "errors": []}
        try:
            closed, _ = await feed.live_bars(instrument, timeframe, PROMPT_BARS)
            if minutes and 1 < minutes <= bar_context.MAX_FORMING_MINUTES:
                m1, _ = await feed.live_bars(instrument, "M1", minutes)
                extra["m1"] = [bar(c) for c in m1]
            if minutes and minutes > 5:
                m5, _ = await feed.live_bars(instrument, "M5", bar_context.RECENT_M5)
                extra["m5"] = [bar(c) for c in m5]
        except BinanceError as error:
            if paid:
                raise AnalysisError("no_data", f"Binance candles unavailable: {error}") from error
            return None
        bars = [bar(c) for c in closed]
        now = datetime.now(UTC)
        tick = SimpleNamespace(bid=quote.bid, ask=quote.ask, time=quote.time)
        verdict = feed.verdict(instrument, now=now)
        last_bar = bars[-1].time if bars else None
        if verdict.current:
            bars_ok, bars_why = bars_current(instrument, timeframe, last_bar, now=now)
        else:
            bars_ok, bars_why = False, "quote not current"
        label = verdict.state.value.replace("_", " ").upper()
        if paid and not verdict.current:
            raise AnalysisError("no_data", f"real AI analysis refuses stale market data: the "
                                f"{instrument} quote is {label} ({verdict.detail}); nothing was "
                                "sent to a provider")  # fmt: skip
        if paid and not bars_ok:
            raise AnalysisError("no_data", f"real AI analysis refuses stale market data: "
                                f"{instrument} {timeframe} candles are not current ({bars_why}); "
                                "nothing was sent to a provider")  # fmt: skip
        rates = [{"time": _iso(b.time), "open": b.open, "high": b.high, "low": b.low,
                  "close": b.close, "tick_volume": b.tick_volume} for b in bars]  # fmt: skip
        snapshot: dict[str, Any] = {
            "timestamp": _iso(now), "symbol": instrument, "broker_symbol": instrument,
            "timeframe": timeframe,
            "market": {"venue": "Binance Spot", "data": "public market data (no account)",
                       "trades": "24/7"},
            "account": self._paper_account(LEDGER_CURRENCY, BINANCE_SPOT),
            # Binance Spot rules the PAPER ledger applies (operator decisions 2026-11-22)
            "trading_rules": {
                "long_only": True,
                "meaning_of_BUY": "open a long position (buy the coin)",
                "meaning_of_SELL": ("close an open long position; with no open position a SELL "
                                    "opens nothing (no short selling on Binance Spot)"),
                "leverage": "none: a position never exceeds the free cash",
                "fee_per_side": SPOT_FEE_RATE,
                "min_order_value": spec["min_notional"], "quantity_step": spec["volume_step"],
            },
            "symbol_info": {
                "name": instrument, "digits": spec["digits"], "point": spec["point"],
                "spread": round((tick.ask - tick.bid) / spec["point"]) if spec["point"] else None,
                "volume_min": spec["volume_min"], "volume_step": spec["volume_step"],
                "volume_max": spec["volume_max"],
            },
            "tick": {"bid": tick.bid, "ask": tick.ask, "time": _iso(tick.time)},
            "rates": rates,
        }  # fmt: skip
        snapshot["stop_units"] = stop_units(spec["digits"], spec["point"], tick.bid, tick.ask,
                                            [{"high": b.high, "low": b.low, "close": b.close}
                                             for b in bars])  # fmt: skip
        snapshot.update(_fresh_context(instrument, timeframe, rates, last_bar, tick, extra, now))
        snapshot["entry_rules"] = self._entry_rules(
            instrument, snapshot, tick, spec["stops_level"], spec["point"]
        )
        current = verdict.current and bars_ok
        provenance = {
            "kind": "live_market" if current else "historical_market",
            "label": "Live Binance public market data" if current
            else f"Binance candles (not current: {label.lower()})",
            "source": "binance", "origin": DataOrigin.MARKET.value, "broker_symbol": instrument,
            "account_kind": "paper", "ledger": BINANCE_SPOT,
            "quote_time": _iso(tick.time), "quote_age_seconds": verdict.age_seconds,
            "freshness": verdict.state.value, "freshness_detail": verdict.detail,
            "threshold_seconds": verdict.threshold_seconds, "session": verdict.session.state,
            "bars": len(bars), "first_bar_time": _iso(bars[0].time) if bars else None,
            "last_bar_time": _iso(last_bar), "bars_current": bars_ok, "bars_detail": bars_why,
            "snapshot_taken_at": _iso(now),
        }  # fmt: skip
        return MarketContext(
            snapshot, "binance", verdict.age_seconds, DataOrigin.MARKET, provenance=provenance
        )

    def _demo_context(
        self, instrument: str, timeframe: str, paid: bool, symbol: str, spec: Any, tick: Any,
        bars: list[Any], extra: dict[str, Any] | None = None,
        identity: AccountIdentity | None = None,
    ) -> MarketContext:  # fmt: skip
        snap = self.monitor.snapshot
        now = datetime.now(UTC)
        verdict = classify(
            instrument,
            tick.time,
            now=now,
            threshold_seconds=self.monitor.threshold(instrument),
            server_offset_hours=self.monitor.server_offset_hours(),
        )
        last_bar = bars[-1].time if bars else None
        if verdict.current:
            bars_ok, bars_why = bars_current(instrument, timeframe, last_bar, now=now)
        else:
            bars_ok, bars_why = False, "quote not current"
        label = verdict.state.value.replace("_", " ").upper()
        if paid and not verdict.current:
            raise AnalysisError(
                "no_data",
                f"real AI analysis refuses stale market data: the {instrument} quote is {label} "
                f"({verdict.detail}); nothing was sent to a provider",
            )
        if paid and not bars_ok:
            raise AnalysisError(
                "no_data",
                f"real AI analysis refuses stale market data: {instrument} {timeframe} bars are "
                f"not current ({bars_why}); nothing was sent to a provider",
            )
        account = snap.account
        if account is None:  # the monitor saw an account switch while the market context was read
            raise AnalysisError("no_data", "market data unavailable: the MT5 account changed while the data were read; "
                                "nothing was sent to a provider")  # fmt: skip
        snapshot_rates: list[dict[str, Any]] = [
            {"time": _iso(b.time), "open": b.open, "high": b.high, "low": b.low,
             "close": b.close, "tick_volume": b.tick_volume}
            for b in bars
        ]  # fmt: skip
        snapshot = {
            "timestamp": _iso(now),
            "symbol": instrument,
            "broker_symbol": symbol,
            "timeframe": timeframe,
            # F17-B1: the PAPER account the system trades, never the MT5 DEMO account (the
            # operator also trades that one by hand); the DEMO account only supplies the quotes.
            "account": self._paper_account(account.currency),
            "symbol_info": {
                "name": spec.symbol, "digits": spec.digits, "point": spec.point,
                "spread": round((tick.ask - tick.bid) / spec.point) if spec.point else None,
                "volume_min": spec.volume_min, "volume_step": spec.volume_step,
                "volume_max": spec.volume_max,
            },
            "tick": {"bid": tick.bid, "ask": tick.ask, "time": _iso(tick.time)},
            "rates": snapshot_rates,
        }  # fmt: skip
        from maq_api.services.stops import stop_units

        # The unit of stop_loss_pips / take_profit_pips, the spread and the ATR (2026-11-18).
        rates = [{"high": b.high, "low": b.low, "close": b.close} for b in bars]
        units = stop_units(spec.digits, spec.point, tick.bid, tick.ask, rates)
        snapshot.update(stop_units=units, **_fresh_context(instrument, timeframe, snapshot_rates, last_bar, tick,
                                                           extra or {}, now))  # fmt: skip
        snapshot["entry_rules"] = self._entry_rules(
            instrument, snapshot, tick, spec.stops_level, spec.point
        )
        around = (extra or {}).get("around")
        if around is not None:
            from maq_api.services import market_context

            snapshot["market_context"] = market_context.build(around, now)
        current = verdict.current and bars_ok
        provenance = {
            "kind": "live_demo" if current else "historical_demo",
            "label": "Live DEMO market data" if current
            else f"Historical DEMO bars (not current: {label.lower()})",
            "source": "mt5-gateway", "origin": DataOrigin.DEMO.value,
            "broker_symbol": symbol, "account_kind": "demo",
            "quote_time": _iso(tick.time), "quote_age_seconds": verdict.age_seconds,
            "freshness": verdict.state.value, "freshness_detail": verdict.detail,
            "threshold_seconds": verdict.threshold_seconds, "session": verdict.session.state,
            "bars": len(bars), "first_bar_time": _iso(bars[0].time) if bars else None,
            "last_bar_time": _iso(last_bar), "bars_current": bars_ok, "bars_detail": bars_why,
            "server_time": snap.server_time, "snapshot_taken_at": _iso(now),
        }  # fmt: skip
        if identity is not None:  # v03.4.8 F-07: the broker account the data were read under
            provenance.update(broker_server=identity.server, broker_company=identity.company,
                              account_login_masked=identity.login_masked)  # fmt: skip
        return MarketContext(snapshot, "mt5-gateway", verdict.age_seconds, DataOrigin.DEMO,
                             positions=_legacy_positions(snap.positions),
                             daily_stats=_daily_stats(snap), provenance=provenance)  # fmt: skip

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

    def _claim(self, request_id: str) -> bool:
        """``queued -> running`` in one conditional UPDATE: a request runs at most once."""
        with self.database.session() as session:
            result = session.execute(
                update(AnalysisRequest)
                .where(AnalysisRequest.id == request_id, AnalysisRequest.state == "queued")
                .values(state="running", started_at=datetime.now(UTC))
            )
            return bool(getattr(result, "rowcount", 0) == 1)

    def run(self, request_id: str, market: MarketContext) -> None:
        if not self._claim(request_id):
            return  # already running, finished, or never confirmed
        with self.database.session() as session:
            request = self._get(session, request_id)
            request.data_source, request.data_age_seconds = market.source, market.age_seconds
            agent_ids = list(dict.fromkeys(request.agents.get("ids", [])))
            mode, instrument, timeframe = request.mode, request.instrument, request.timeframe
            confirmed_at, acknowledged = request.confirmed_at, request.cost_acknowledged
            trigger = ((request.provenance or {}).get("trigger") or {}).get("kind")
            request.provenance = {**(request.provenance or {}), "market_data": market.provenance}
        if self._on_change:
            self._on_change()
        paid = MODES[mode]
        started = time.perf_counter()
        try:
            self._run_profile = None
            self._run_profile = self.live_profile()
        except Exception:  # never run on a profile that cannot be read
            log.exception("could not read the live AI profile")
            self._run_profile = None
            if paid:
                with self.database.session() as session:
                    request = self._get(session, request_id)
                    request.state, request.finished_at = "failed", datetime.now(UTC)
                    request.error = "the live AI profile could not be read; nothing was called"
                return
        try:
            self._run_with_profile(request_id, market, agent_ids, mode, instrument, timeframe,
                                   confirmed_at, acknowledged, trigger, paid, started)  # fmt: skip
        finally:
            self._run_profile = None

    def _run_with_profile(self, request_id: str, market: MarketContext, agent_ids: list[str],
                          mode: str, instrument: str, timeframe: str, confirmed_at: datetime | None,
                          acknowledged: bool, trigger: str | None, paid: bool,
                          started: float) -> None:  # fmt: skip
        timeouts = self.provider_timeouts()
        agents = self._factory(mode, agent_ids)
        signals: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        runs: list[dict[str, Any]] = []
        calls: list[dict[str, Any]] = []
        usage: dict[str, dict[str, int]] = {}
        malformed: list[dict[str, Any]] = []  # sanitized diagnostics of unparseable answers (A7)
        progress = dict.fromkeys(agent_ids, "pending")
        called: set[str] = set()
        unique: list[SignalAgent] = []
        for agent in agents:
            if agent.name in called or agent.name not in progress:
                continue  # never call a provider twice, never call one that was not selected
            called.add(agent.name)
            unique.append(agent)
        ask, asked = self._management_question(instrument, unique) if paid else (None, None)
        parallel = paid and len(unique) > 1 and self._parallel_ai()
        providers_started = time.perf_counter()
        if parallel:
            results = self._call_parallel(request_id, unique, market, timeouts, progress)
        else:
            results = []
            for agent in unique:
                with self._lock:
                    self.running = {**progress, agent.name: "running"}
                self._progress(request_id, {**progress, agent.name: "running"})
                result = self._timed_call(agent, market, self._timeout(timeouts, agent, paid), paid,
                                          providers_started)  # fmt: skip
                results.append(result)
                progress[agent.name] = result.progress
                self._progress(request_id, progress)
        providers_wall = (time.perf_counter() - providers_started) * 1000
        # One order for both paths (the call order): fusion ties, records and costs are the same.
        for result in results:
            agent, status, signal, error_text = result.agent, result.status, result.signal, result.error
            if signal is not None:
                signal["symbol"] = instrument
                if not paid:
                    signal["simulated"] = True
                signals.append(signal)
            else:
                errors.append({"agent": agent.name, "error": error_text})
            runs.append({"agent": agent.name, "model": result.model, "status": status,
                         "latency_ms": result.latency_ms, "error": error_text})  # fmt: skip
            calls.append({
                "agent": agent.name, "model": result.model,
                "provider": (getattr(agent, "provider_label", None) or PROVIDERS[agent.name][0]
                             if paid else "simulated (no provider)"),
                "transport": (getattr(agent, "transport", None) or PROVIDERS[agent.name][1]
                              if paid else "in-process"),
                "ai_account_id": getattr(agent, "ai_account_id", None) if paid else None,
                "timeout_seconds": result.timeout if paid else SIMULATED_TIMEOUT_SECONDS,
                "called_at": _iso(result.called_at), "latency_ms": result.latency_ms, "status": status,
                "attempts": 1, "error": error_text,
            })  # fmt: skip
            if result.usage:
                usage[agent.name] = result.usage
            if paid and result.diagnostics:
                malformed.append(result.diagnostics)
        stages: dict[str, float] = {}
        try:
            payload = self._fuse_and_check(instrument, timeframe, market, signals, errors, runs, stages,
                                           selected=agent_ids)  # fmt: skip
        except Exception as error:  # agent results are kept even if fusion/risk fails
            log.exception("fusion or risk check failed")
            payload = {**self._base_payload(instrument, timeframe, market, signals, errors, runs),
                       "error": redact(f"fusion/risk failed: {type(error).__name__}: {error}")[:500]}  # fmt: skip
        duration = (time.perf_counter() - started) * 1000
        provenance = self._provenance(mode, request_id, market, calls, confirmed_at, acknowledged)
        extra = extra_agents(agent_ids)
        if extra:  # the fusion configuration of this run is the file plus these agents: its own cohort
            config = provenance["config"]
            config["fusion_extra_agents"], config["decision_epoch"] = extra, FIVE_AGENT_EPOCH
            config["fusion_config_sha256"] = hashlib.sha256(
                f"{config['fusion_config_sha256']}+{','.join(extra)}+{FIVE_AGENT_EPOCH}".encode()).hexdigest()  # fmt: skip
        if market.snapshot.get("entry_rules"):  # the request states the entry rules and defines the regimes
            provenance["request_epoch"] = request_epoch(market.snapshot, [
                r.agent.name for r in results if paid and getattr(r.agent, "transport", None) is None])  # fmt: skip
        # v03.23.0, record only: where the time of this cycle went, and whose plan the decision uses
        provenance["timing"] = timing = {
            "schema": "techi-analysis-timing/1", "providers_mode": "parallel" if parallel else "sequential",
            "quote_age_at_snapshot_s": market.age_seconds,
            "snapshot_taken_at": market.provenance.get("snapshot_taken_at"),
            "provider_queue_ms": {r.agent.name: r.queue_ms for r in results},
            "providers_wall_ms": round(providers_wall, 1), **stages,
        }  # fmt: skip
        if asked is not None:  # v03.24.0: this request also carried (or had to leave out) the management question
            provenance["position_management"] = asked
        source = (payload.get("fusion") or {}).get("representative_signal") or {}
        asked_model = {r.agent.name: r.model for r in results}  # an API answer does not name its model
        if source:
            provenance["plan_source"] = {"agent": source.get("model"), "model": source.get("model_name") or asked_model.get(str(source.get("model"))),
                                         "action": source.get("action"),
                                         **baseline_semantics(source)}  # fmt: skip
        with self.database.session() as session:
            request = self._get(session, request_id)
            run = CycleIngestor(Path(self.project_root), self.recorder).build_run(
                payload, f"{request_id}.json", source="operator", origin=market.origin,
                simulated=not paid,
            )  # fmt: skip
            run.mode, run.duration_ms, run.request_id = mode, duration, request_id
            run.data_source, run.data_age_seconds = market.source, market.age_seconds
            run.completed_at = datetime.now(UTC)
            run.provenance = redact(provenance)
            account_of = {a.name: getattr(a, "ai_account_id", None) for a in agents} if paid else {}
            for output in run.outputs:
                output.ai_account_id = account_of.get(output.agent_id)  # counts the daily limit
                output.created_at = run.started_at  # the server's time: never the ``timestamp`` a model wrote
                tokens = usage.get(output.agent_id)
                if tokens:
                    output.tokens_in = tokens.get("prompt_tokens")
                    output.tokens_out = tokens.get("completion_tokens")
            if paid:  # tokens x the model's list price (ai_costs); simulated runs cost nothing
                ai_costs.apply(session, run)
            # sanitized diagnostics of unparseable answers: bounded ring, operator-only read
            for entry in malformed:
                from maq_api.services import response_diagnostics

                response_diagnostics.remember(session, {**entry, "request_id": request_id})
            session.add(run)
            session.flush()
            request.run_id = run.id
            if not signals:
                request.state = "failed"
            elif errors or payload.get("error"):
                request.state = "partial"
            else:
                request.state = "completed"
            request.error = (
                "; ".join(str(e["error"]) for e in errors) or str(payload.get("error") or "")
            )[:2000] or None
            request.finished_at = datetime.now(UTC)
            request.duration_ms = duration
            request.progress = {"agents": progress}
            request.provenance = {**(request.provenance or {}), "calls": redact(calls)}
            if paid and not payload.get("error") and trigger != "veto":
                entry_started = time.perf_counter()
                paper = self._open_paper(session, run.id, request_id, instrument, payload,
                                         market.snapshot)  # fmt: skip
                timing["paper_entry_ms"] = round((time.perf_counter() - entry_started) * 1000, 1)
                run.provenance = {**(run.provenance or {}), "timing": dict(timing)}
                fallback = paper.get("plan_fallback")
                if fallback:  # the leading plan was refused: the record names and describes the plan that opened
                    used = next(s for s in signals if s.get("model") == fallback["agent"])
                    run.provenance = {**run.provenance, "plan_source": {
                        "agent": fallback["agent"], "model": fallback["model"] or asked_model.get(fallback["agent"]), "action": used.get("action"),
                        **baseline_semantics(used), "instead_of": source.get("model")}}  # fmt: skip
                request.provenance = {**request.provenance, "paper_trade": paper}
                run.provenance = {**(run.provenance or {}), "paper_trade": paper}
            elif trigger == "veto":  # crypto plan phase 2: the trend ledgers act on the votes
                paper = {"opened": False, "reason": "veto run: the trend ledgers decide", "reason_code": "veto_run"}
                request.provenance = {**request.provenance, "paper_trade": paper}
                run.provenance = {**(run.provenance or {}), "paper_trade": paper}
            if ask is not None:  # after the baseline has acted: advice about the position as it is now
                self._record_management(session, run, ask, results, [a.name for a in unique])
            self.recorder.record(
                session, EventCategory.ANALYSIS,
                Severity.INFO if request.state == "completed" else Severity.WARNING,
                f"analysis_{request.state}",
                f"{'SIMULATED ' if not paid else ''}{mode} analysis of {instrument} {timeframe}: "
                f"{request.state} ({len(signals)} ok, {len(errors)} failed) in {duration / 1000:.1f}s",
                details={"request_id": request_id, "run_id": run.id, "simulated": not paid},
            )  # fmt: skip

    def _entry_settings(self, engine: str) -> tuple[
            float | None, dict[str, Any] | None, dict[str, Any] | None, dict[str, Any]]:  # fmt: skip
        """(risk per trade, stop rules, entry checks, other limits) of one PAPER ledger, as configured now. The entry and the
        rules stated to the agents (``_entry_rules``) both read this."""
        profile, config = self._profile(engine), self._config()
        # crypto plan phase 0: the crypto ledger reads its own (merged, validated) risk values
        risk_model = profile.risk_model if profile is not None else (
            config.risk if config is not None else None)  # fmt: skip
        paper_cfg: dict[str, Any] = ({
            "max_position_fraction": profile.paper.max_position_fraction,
            "default_ttl_minutes": profile.paper.default_ttl_minutes,
        } if profile is not None else {})  # fmt: skip
        if risk_model is None:  # strict defaults when the config cannot be read
            return None, None, None, {**paper_cfg, "max_margin_usage": 0.5}
        # v03.4.8: the margin in use after the trade, as a share of the PAPER equity
        paper_cfg["max_margin_usage"] = risk_model.pre_trade.max_margin_usage
        # Release gate: valid SL and TP and reward/risk >= 1 for every position
        entry_cfg = {**risk_model.paper_entry.model_dump(mode="json"),
                     "commission_per_lot": risk_model.sizing.commission_per_lot}  # fmt: skip
        return (risk_model.trade_level.per_trade_risk, risk_model.structure_stop.model_dump(mode="json"),
                entry_cfg, paper_cfg)  # fmt: skip

    def _entry_rules(self, instrument: str, snapshot: dict[str, Any], tick: Any, stops_level: Any,
                     point: Any) -> dict[str, Any]:  # fmt: skip
        """The entry limits of this instrument's ledger as the agents read them (snapshot ``entry_rules``); empty when they
        cannot be read: the request then states none, as before."""
        from maq_api.services import signal_paper

        engine = self.market_for(instrument)[0]
        try:
            _, structure_cfg, entry_cfg, _ = self._entry_settings(engine)
            units = snapshot["stop_units"]
            closest = signal_paper.closest_stops(tick.bid, tick.ask, units.get("atr14_price"), _structure_bars(snapshot),
                                                 structure_cfg, stops_level=stops_level, point=point, engine=engine)  # fmt: skip
            return signal_paper.stated_rules(
                structure_cfg, entry_cfg, units, engine=engine, price=tick.ask, closest=closest
            )
        except Exception:  # an invalid engine profile: the entry itself refuses it
            log.exception("the entry rules could not be read")
            return {}

    def _open_paper(self, session: Session, run_id: str, request_id: str, instrument: str,
                    payload: dict[str, Any],
                    snapshot: dict[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
        """Plan step 3: an approved BUY/SELL opens a PAPER position (never a broker order)."""
        from maq_api.services import signal_paper

        final = payload.get("final_signal") or {}
        if str(final.get("action") or "").upper() not in ("BUY", "SELL"):
            return {"opened": False, "reason": "the final signal is HOLD", "reason_code": "final_hold"}
        from maq_api.services.engine_guard import halted

        halt = halted(self.market_for(instrument)[0])
        if halt is not None:  # engaged while the agents were answering
            return {"opened": False, "reason": halt.reason(), "reason_code": "kill_switch"}
        try:
            engine, market = self.market_for(instrument)
            per_trade, structure_cfg, entry_cfg, paper_cfg = self._entry_settings(engine)
            # F17-B3: the swing levels come from the completed bars and the forming bar.
            bars = _structure_bars(snapshot)
            # MT5 only: the plans of the other agents that voted this side, for a leading plan refused as a plan
            leading = ((payload.get("fusion") or {}).get("representative_signal") or {}).get("model")
            others = (signal_paper.agreeing_plans(payload.get("signals") or [], str(final["action"]).upper(), leading)
                      if engine == signal_paper.MT5 else [])  # fmt: skip
            throttle = payload.get("risk_multiplier")
            throttle = 1.0 if throttle is None else float(throttle)
            if throttle <= 0:  # a throttle of 0 leaves no risk to give to another plan
                others = []
            with session.begin_nested():
                from maq_api.services.stops import atr

                result = signal_paper.open_from_signal(
                    session, self.recorder, market, run_id=run_id, request_id=request_id, engine=engine,
                    instrument=instrument, final_signal=final, per_trade_risk=per_trade,
                    atr_value=atr((snapshot or {}).get("rates") or []),
                    timeframe=(snapshot or {}).get("timeframe"),
                    last_bar_time=_last_bar_time(snapshot),
                    structure_bars=bars, structure_cfg=structure_cfg, entry_cfg=entry_cfg,
                    entry_semantics={**baseline_semantics(final), **entry_record(snapshot)},
                    alternates=others, throttle=throttle, **paper_cfg,
                )  # fmt: skip
        except Exception as error:  # paper trading never breaks a run
            log.exception("paper trade could not be opened")
            return {"opened": False, "reason": f"error: {type(error).__name__}", "reason_code": "entry_error"}
        if isinstance(result, str):
            code, facts = getattr(result, "code", None), getattr(result, "facts", None)
            tried = getattr(result, "plans_refused", None)
            from maq_api.services.paper_outcome import refusal_code

            found = refusal_code({"opened": False, "reason": str(result), "reason_code": code})  # no refusal is stored without a code
            return {"opened": False, "reason": str(result), "reason_code": found,
                    **({"plans_refused": tried} if tried else {}),
                    **({"facts": {k: round(float(v), 10) for k, v in facts.items()}} if facts else {})}  # fmt: skip
        used = (result.details or {}).get("plan_fallback")
        return {"opened": True, "trade_id": result.id, **({"plan_fallback": used} if used else {})}

    def _management_question(self, instrument: str,
                             agents: list[SignalAgent]) -> tuple[Any, dict[str, Any] | None]:  # fmt: skip
        """v03.24.0: (the question or None, its provenance). Any problem sends the baseline request unchanged."""
        from maq_api.fusion2 import flags, position_advice

        ceiling: frozenset[str] = getattr(self.monitor.settings, "fusion2_capabilities", frozenset())
        if flags.POSITION_INTELLIGENCE not in ceiling:
            return None, None
        # v03.25.0: the approved plan and the frozen SQ-XAU-EXIT-03 ask "all four agents"; a fifth one is not asked
        agents = [a for a in agents if a.name in position_advice.AGENTS]
        if not agents:
            return None, None
        try:
            with self.database.session() as session:
                found = position_advice.prepare(session, self.monitor, instrument, [a.model for a in agents])
        except Exception:
            log.exception("the management question could not be built; sending the baseline request")
            return None, position_advice.skipped("not_built")
        if found is None or isinstance(found, dict):
            return None, found
        if not all(hasattr(a, "extra_section") for a in agents):  # one question for all, or none
            return None, position_advice.skipped("transport_unsupported")
        for agent in agents:
            agent.extra_section, agent.extra_key = found.section, position_advice.KEY  # type: ignore[attr-defined]
        return found, found.record()

    def _record_management(self, session: Session, run: Any, ask: Any, results: list[ProviderResult],
                           expected: list[str]) -> None:  # fmt: skip
        """Store one round of management advice. It never changes the run's decision or a baseline position."""
        from maq_api.fusion2 import position_advice

        try:
            with session.begin_nested():
                expected = [a for a in expected if a in position_advice.AGENTS]
                answers = {r.agent.name: r.extra for r in results
                           if r.status == "ok" and r.agent.name in expected}  # fmt: skip
                outcome = position_advice.record(session, ask, run.id, answers, expected)
                facts = run.provenance or {}
                run.provenance = {**facts, position_advice.KEY: {**(facts.get(position_advice.KEY) or {}), **outcome}}
        except Exception:
            log.exception("the management advice of this analysis was not recorded")

    def _parallel_ai(self) -> bool:
        """Parallel provider calls: only when the server AND the operator switched them on."""
        from maq_api.fusion2 import flags

        ceiling: frozenset[str] = getattr(self.monitor.settings, "fusion2_capabilities", frozenset())
        if flags.PARALLEL_AI not in ceiling:
            return False
        try:
            with self.database.session() as session:
                return flags.PARALLEL_AI in flags.active(ceiling, session)
        except Exception:  # an unreadable switch is off
            log.exception("could not read the parallel AI switch; calling the agents one after another")
            return False

    @staticmethod
    def _timeout(timeouts: dict[str, int], agent: SignalAgent, paid: bool) -> float:
        return float(timeouts.get(agent.name, DEFAULT_TIMEOUT_SECONDS) if paid
                     else SIMULATED_TIMEOUT_SECONDS)  # fmt: skip

    def _timed_call(self, agent: SignalAgent, market: MarketContext, timeout: float, paid: bool,
                    queued_at: float) -> ProviderResult:  # fmt: skip
        called_at, t0 = datetime.now(UTC), time.perf_counter()
        status, signal, error = self._call_once(agent, market.snapshot, timeout, paid)
        return ProviderResult(agent, status, signal, error, called_at, round((time.perf_counter() - t0) * 1000, 1),
                              round((t0 - queued_at) * 1000, 1), timeout, agent.model,
                              dict(getattr(agent, "last_usage", None) or {}) or None,
                              dict(getattr(agent, "last_diagnostics", None) or {}) or None,
                              getattr(agent, "last_extra", None) if status == "ok" else None)  # fmt: skip

    def _call_parallel(self, request_id: str, agents: list[SignalAgent], market: MarketContext,
                       timeouts: dict[str, int], progress: dict[str, str]) -> list[ProviderResult]:  # fmt: skip
        """Call every agent once at the same time; returns the results in ``agents`` order.

        Each agent keeps its own timeout, thread and snapshot copy (``_call_once``): a slow or failed
        provider neither cancels nor repeats another. Fusion runs only after the last one ended.
        """
        progress.update({a.name: "running" for a in agents})
        with self._lock:
            self.running = dict(progress)
        self._progress(request_id, progress)
        started = time.perf_counter()
        done: dict[str, ProviderResult] = {}
        with ThreadPoolExecutor(min(len(agents), MAX_PARALLEL_PROVIDERS), thread_name_prefix="provider") as pool:
            futures = [pool.submit(self._timed_call, a, market, self._timeout(timeouts, a, True), True, started)
                       for a in agents]  # fmt: skip
            for future in as_completed(futures):
                result = future.result()  # _call_once never raises for a provider failure
                done[result.agent.name] = result
                progress[result.agent.name] = result.progress
                with self._lock:
                    self.running = dict(progress)
                self._progress(request_id, progress)
        return [done[a.name] for a in agents]

    def _call_once(
        self, agent: SignalAgent, snapshot: dict[str, Any], timeout: float, paid: bool
    ) -> tuple[str, dict[str, Any] | None, str | None]:
        """Call one agent once, isolated: its own thread, its own copy of the snapshot, a timeout.

        A provider that hangs past its timeout is abandoned (its thread finishes on its own,
        its result is discarded) and recorded as a timeout. It is never called again.
        """
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"agent-{agent.name}")
        future = pool.submit(agent.generate_signal, copy.deepcopy(snapshot))
        limit = timeout + (TIMEOUT_GRACE_SECONDS if paid else 0)
        try:
            signal = future.result(timeout=limit)
        except FutureTimeout:
            return "timeout", None, f"provider call timed out after {limit:.0f}s (not retried)"
        except Exception as error:  # a provider failure is recorded, never retried
            if getattr(error, "code", None) == "timeout":  # the CLI runner killed the tree
                return "timeout", None, redact(f"{error} (process tree killed; not retried)")[:500]
            return "error", None, redact(f"{type(error).__name__}: {error}")[:500]
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        if not isinstance(signal, dict) or str(signal.get("action", "")).upper() not in _ACTIONS:
            return "error", None, "invalid output: no BUY/SELL/HOLD action (not retried)"
        return "ok", signal, None

    def _provenance(
        self, mode: str, request_id: str, market: MarketContext, calls: list[dict[str, Any]],
        confirmed_at: datetime | None, acknowledged: bool,
    ) -> dict[str, Any]:  # fmt: skip
        paid = MODES[mode]
        config_dir = self.monitor.settings.config_dir
        return {
            "schema": 1,
            "request_id": request_id,
            "mode": mode,
            "simulated": not paid,
            "agents_kind": "real_providers" if paid else "simulated",
            "confidence_basis": "model_self_reported" if paid else "simulated_heuristic",
            "consensus_basis": "independent_providers" if paid else "simulated_agents_not_independent",
            "paid": paid,
            "confirmed_at": _iso(confirmed_at),
            "cost_acknowledged": bool(acknowledged),
            "retries": 0,
            "calls": calls,
            "market_data": market.provenance,
            "config": {
                "fusion_config_sha256": _file_sha256(config_dir / "fusion_config.yaml"),
                "risk_config_sha256": _file_sha256(config_dir / "risk_config.yaml"),
                "model_config_sha256": _file_sha256(config_dir / "model_config.yaml"),
            },
            "code": self._build_info() if self._build_info else None,
            "execution": {"authorized": False, "broker_writes_locked": True, "note": EXECUTION_NOTE},
            # v03.5.0: the AI profile version this run used (models, prompts, fusion overrides)
            "ai_profile": self._run_profile.provenance() if self._run_profile is not None else None,
            # A7 V3: the exact input of this decision (record only; nothing the agents see changes)
            "decision_snapshot": self._decision_snapshot(market, calls),
        }  # fmt: skip

    def _decision_snapshot(self, market: MarketContext,
                           calls: list[dict[str, Any]]) -> dict[str, Any] | None:  # fmt: skip
        from maq_api.services import decision_snapshot

        try:
            loader = legacy("agents.prompt_loader", self.project_root)
            shipped, schema = loader.load_system_prompt(), loader.load_output_schema()
            live = self.live_profile().system_prompts() or {}
            agents = [str(c.get("agent")) for c in calls if isinstance(c, dict) and c.get("agent")]
            prompts = {a: ai_context.build(live.get(a, shipped), schema_for(a, schema),
                                           self.request_format.for_agent(a))[0]
                       for a in agents}  # fmt: skip
        except Exception:  # the record is best effort; it never blocks or changes a run
            log.exception("could not hash the prompts of the decision snapshot")
            prompts, schema = {}, None
        record = decision_snapshot.record(market.snapshot, prompts=prompts, schema=schema)
        if record is not None:
            own = {a: decision_snapshot.sha256_json(schema_for(a, schema)) for a in extra_agents(list(prompts))}
            if own:  # the shared hash above is the one of the four original agents
                record["output_schema_sha256_by_agent"] = own
            record["request_format"] = self.request_format.label
            # the effective format of every agent of this run (per-provider compact context, 2026-12-01)
            record["request_format_by_agent"] = {
                a: self.request_format.for_agent(a).label for a in prompts
            }
        return record

    def _progress(self, request_id: str, progress: dict[str, str]) -> None:
        with self.database.session() as session:
            request = session.get(AnalysisRequest, request_id)
            if request is not None:
                request.progress = {"agents": dict(progress)}
        if self._on_change:
            self._on_change()

    @staticmethod
    def _base_payload(
        instrument: str, timeframe: str, market: MarketContext, signals: list[dict[str, Any]],
        errors: list[dict[str, Any]], runs: list[dict[str, Any]],
    ) -> dict[str, Any]:  # fmt: skip
        meta = {
            "symbol": instrument,
            "timeframe": timeframe,
            "timestamp": market.snapshot.get("timestamp"),
        }
        return {
            "snapshot_meta": meta, "signals": signals, "errors": errors, "agent_runs": runs,
            "account_kind": "demo" if market.origin is DataOrigin.DEMO else None,
            "trading": {}, "execution": None, "risk_notes": [],
        }  # fmt: skip

    def _fuse_and_check(
        self,
        instrument: str,
        timeframe: str,
        market: MarketContext,
        signals: list[dict[str, Any]],
        errors: list[dict[str, Any]],
        runs: list[dict[str, Any]],
        stages: dict[str, float] | None = None,
        selected: Sequence[str] = (),
    ) -> dict[str, Any]:
        root = self.project_root
        base = self._base_payload(instrument, timeframe, market, signals, errors, runs)
        if not signals:
            return {**base, "error": "no agent produced a signal"}
        tools = legacy("tools.config_loader", root)
        config_dir = self.monitor.settings.config_dir
        fusion = legacy("fusion.fusion_engine", root)
        engine = self.market_for(instrument)[0]
        profile = self._profile(engine)  # crypto plan phase 0: per-engine fusion / risk values
        fusion_cfg = (profile.fusion if profile is not None
                      else tools.load_yaml(config_dir / "fusion_config.yaml"))  # fmt: skip
        patch = self.live_profile().fusion_patch if profile is None else None
        if (
            patch
        ):  # v03.5.0: the live AI profile's Fusion overrides (MT5 engine; bounded, validated)
            fusion_cfg = ai_profiles.merged_fusion(fusion_cfg, patch)
        fusion_cfg = with_extra_agents(fusion_cfg, extra_agents(selected))
        stage = time.perf_counter()
        fused = fusion.fuse_signals(signals, fusion_cfg)
        final = fusion.decision_signal(fused)
        if stages is not None:
            stages["fusion_ms"] = round((time.perf_counter() - stage) * 1000, 3)
            stage = time.perf_counter()
        voting, regime_cfg = fusion_cfg.get("voting", {}), fusion_cfg.get("regime_agreement", {})
        fused = {  # recorded so the dashboard can explain the decision
            **fused,
            "thresholds": voting.get("thresholds") or {"buy": 0.35, "sell": -0.35},
            # dynamic weights are read inside the fusion engine; record only what is certain
            "weights": None
            if (fusion_cfg.get("dynamic_weighting") or {}).get("enabled")
            else voting.get("default_weights") or {},
            "regime_required": bool(regime_cfg.get("required", False)),
            "regime_min_agreement_ratio": regime_cfg.get("min_agreement_ratio"),
        }
        risk_cfg = (profile.risk if profile is not None
                    else tools.load_yaml(config_dir / "risk_config.yaml"))  # fmt: skip
        notes: list[str] = []
        # F17-B1 (operator decision 2026-11-19): the only consumer of a BUY/SELL is the PAPER
        # account (broker writes are locked), so every guard reads the PAPER ledger: its open
        # positions, today's paper trades and P&L, its open risk and drawdown. Trades placed by
        # hand on the MT5 DEMO account never enter a PAPER decision.
        from maq_api.services import signal_paper

        with self.database.session() as session:
            paper = signal_paper.risk_state(session, engine=engine)
        final = {**final, "symbol": final.get("symbol") or instrument}
        multiplier = 1.0
        if risk_cfg.get("enforcement", {}).get("enabled", True):
            final, notes = legacy("risk.risk_guard", root).apply_basic_risk(final, risk_cfg)
            account_level = risk_cfg.get("account_level", {}) or {}
            exposure = legacy("risk.exposure_guard", root).check_exposure_limits(
                final, paper["positions"], account_level
            )
            if exposure:
                final, notes = {**final, "action": "HOLD"}, notes + exposure
            daily = legacy("risk.daily_guard", root).check_daily_limits(
                final, paper, risk_cfg.get("daily_level", {}) or {}
            )
            if daily:
                final, notes = {**final, "action": "HOLD"}, notes + daily
            if final.get("action") in ("BUY", "SELL"):
                per_trade = float((risk_cfg.get("trade_level") or {}).get("per_trade_risk") or 0.01)
                limit = (risk_cfg.get("daily_level") or {}).get("daily_loss_limit")
                account, multiplier = signal_paper.account_checks(
                    paper, account_level, per_trade,
                    float(limit) if limit is not None else None)  # fmt: skip
                if account:
                    final, notes = {**final, "action": "HOLD"}, notes + account
                elif multiplier < 1.0:
                    risk = dict(final.get("risk") or {})
                    wanted = float(risk.get("risk_fraction_of_initial") or per_trade)
                    risk["risk_fraction_of_initial"] = min(wanted, per_trade) * multiplier
                    final = {**final, "risk": risk}
                    notes.append(f"drawdown_throttle:{multiplier:g}")
        ledger = {k: v for k, v in paper.items() if k != "positions"}
        if stages is not None:
            stages["risk_ms"] = round((time.perf_counter() - stage) * 1000, 3)
        return {**base, "fusion": fused, "final_signal": final, "risk_notes": notes,
                "daily_stats": ledger, "risk_ledger": "paper" if engine == "mt5" else f"paper:{engine}",
                "risk_multiplier": multiplier,
                "demo_daily_stats": market.daily_stats or None}  # fmt: skip

    # ------------------------------------------------------------------ agents
    def _default_factory(self, mode: str, agent_ids: list[str]) -> list[SignalAgent]:
        if mode == "offline_simulation":
            return [SimulatedAgent(name) for name in agent_ids]
        failed: dict[str, Exception] = {}
        accounts = self.resolve_accounts(agent_ids, failed)
        if failed and len(failed) == len(set(agent_ids)):
            raise next(iter(failed.values()))
        built = build_provider_agents(
            self._config(),
            [a for a in agent_ids if a not in failed],
            self.project_root,
            timeouts=self.provider_timeouts(),
            accounts=accounts,
            system_prompts=self.live_profile().system_prompts(),
            request_format=self.request_format,
        )
        by_name: dict[str, SignalAgent] = {a.name: a for a in built}
        by_name |= {a: UnavailableAgent(a, failed[a]) for a in failed}
        return [by_name[a] for a in dict.fromkeys(agent_ids) if a in by_name]

    def resolve_accounts(self, agent_ids: list[str],
                         failed: dict[str, Exception] | None = None) -> dict[str, api_agents.ResolvedAccount]:  # fmt: skip
        """Open the keys of the selected agents' enabled accounts for this one run.

        ``failed`` collects the accounts whose key or model cannot be used, so one of them does not stop the others;
        without it the first problem is raised."""
        store = self._secret_store() if self._secret_store else None
        with self.database.session() as session:
            accounts = {name: account for name, account in self.enabled_accounts(session).items()
                        if name in agent_ids}  # fmt: skip
            if accounts and store is None:
                raise AnalysisError("disabled", "the credential store is unavailable")
            sealed = {name: (account, ai_accounts.sealed_key(session, account))
                      for name, account in accounts.items()}  # fmt: skip
            # v03.5.0: a registry entry the live AI profile selects sets the model (and its own
            # timeout when it has one); the imported profile keeps the account's (as before)
            live = self._run_profile or ai_profiles.live(session)
            facts = {}
            for name, (a, _) in sealed.items():
                plan = live.slots.get(name)
                model = (plan.model if plan is not None else None) or a.default_model
                timeout = (plan.timeout_seconds if plan is not None else None) or a.timeout_seconds
                facts[name] = (a.id, model, timeout, a.provider)
        out: dict[str, api_agents.ResolvedAccount] = {}
        for name, (_, secret) in sealed.items():
            assert store is not None
            account_id, model, timeout, provider = facts[name]
            try:
                if not model:
                    raise AnalysisError("invalid", f"{name}: the enabled account has no model")
                with store.use(secret) as value:
                    out[name] = api_agents.ResolvedAccount(account_id, provider, model, timeout,
                                                           bytes(value).decode())  # fmt: skip
            except (AnalysisError, CredentialError, UnicodeDecodeError) as error:
                if failed is None:
                    raise
                log.warning("%s: the enabled account cannot be used (%s)", name, type(error).__name__)
                failed[name] = error
        return out

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)


def _fresh_context(instrument: str, timeframe: str, rates: list[dict[str, Any]],
                   last_bar: datetime | None, tick: Any, extra: dict[str, Any],
                   now: datetime) -> dict[str, Any]:  # fmt: skip
    """F17-B2: the forming bar, the last M5 bars, the quote and the levels for the models."""
    from maq_api.services import bar_context

    m1 = [b for b in extra.get("m1") or [] if b is not None]
    forming = bar_context.forming_bar(last_bar, timeframe, m1, tick.bid, now)
    m5 = list(extra.get("m5") or [])
    m5_current = bool(m5) and bars_current(instrument, "M5", m5[-1].time, now=now)[0]
    notes = list(extra.get("errors") or [])
    if m5 and not m5_current:
        notes.append("M5 bars not current: left out")
    if forming is None and bar_context.timeframe_minutes(timeframe):
        notes.append("no forming bar (session gap, bars behind, or timeframe above H4)")
    return {
        "forming_bar": forming,
        "recent_m5": bar_context.recent_closed(m5, m5_current),
        "quote": {"bid": tick.bid, "ask": tick.ask, "spread_price": round(tick.ask - tick.bid, 10),
                  "time": _iso(tick.time),
                  "age_seconds": round((now - tick.time).total_seconds(), 1)},
        "levels": bar_context.levels(rates, forming, tick.bid, now),
        "context_notes": notes or None,
    }  # fmt: skip


def _structure_bars(snapshot: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The bars the swing rule reads: the completed ones and the forming one."""
    bars = list((snapshot or {}).get("rates") or [])
    forming = (snapshot or {}).get("forming_bar")
    return [*bars, forming] if forming else bars


def _last_bar_time(snapshot: dict[str, Any] | None) -> datetime | None:
    """Open time of the last completed bar the analysis saw (for the paper re-check)."""
    from maq_api.services.ingest import parse_time

    rates = (snapshot or {}).get("rates") or []
    return parse_time(rates[-1].get("time")) if rates and isinstance(rates[-1], dict) else None


def _failed_readiness(readiness: dict[str, Any] | None) -> str | None:
    """The reason a free readiness check failed, or None (unverified is not a failure)."""
    labels = {"installed": "CLI not installed", "authenticated": "not signed in / key rejected",
              "reachable": "provider not reachable", "model_accessible": "model not available"}  # fmt: skip
    for dimension, label in labels.items():
        entry = (readiness or {}).get(dimension) or {}
        if entry.get("state") == "no":
            return f"{label} (last readiness check: {entry.get('detail') or 'failed'})"
    return None


def build_provider_agents(
    config: AppConfig | None,
    agent_ids: list[str],
    root: str,
    *,
    timeouts: dict[str, int] | None = None,
    accounts: dict[str, api_agents.ResolvedAccount] | None = None,
    system_prompts: dict[str, str] | None = None,
    request_format: ai_context.RequestFormat = ai_context.STANDARD,
) -> list[SignalAgent]:
    """Real agents with every paid-call amplifier switched off: no retries, no repair, no tools.

    A provider with an enabled UI account (``accounts``) is called through its API with that
    key; the others keep the legacy transport (CLI, or the NVIDIA key from the environment).
    ``system_prompts`` (v03.5.0): a stored prompt version per agent from the live AI profile;
    an agent without one gets the shipped prompt, exactly as before.
    """
    if config is None:
        raise AnalysisError("invalid", "configuration is invalid")
    timeouts, accounts = timeouts or {}, accounts or {}
    loader = legacy("agents.prompt_loader", root)
    schema, shipped_prompt = loader.load_output_schema(), loader.load_system_prompt()
    prompts = system_prompts or {}
    base = legacy("agents.base_agent", root)
    no_tools = {"tool_calls": {"enabled": False}}
    agents: list[SignalAgent] = []
    cli = config.model.cli
    if accounts:
        build_prompt = legacy("agents.prompt_builder", root).build_prompt
        extract = legacy("agents.json_utils", root).extract_json_object
        validate = legacy("agents.schema_validator", root).validate_signal

        def parser(name: str, own: dict[str, Any]) -> Callable[[str], dict[str, Any]]:
            def parse(text: str) -> dict[str, Any]:
                try:
                    signal: dict[str, Any] = extract(text)
                except ValueError:
                    if (readable := without_written_probability(text)) is None:
                        raise
                    signal = extract(readable)
                if name in EXTRA_AGENTS and isinstance(signal, dict):
                    signal["model"] = name  # the server knows who answered; a model's own name is never trusted
                    drop_unused(signal, own)
                elif isinstance(signal, dict):
                    signal.pop("ignored_fields", None)
                if isinstance(signal, dict):
                    drop_bad_probability(signal)
                validate(signal, own)
                return signal

            return parse

        def prompter(own: dict[str, Any]) -> Callable[[dict[str, Any]], str]:
            return lambda snapshot: build_prompt(snapshot, own)

        def with_probability(
            build: Callable[[dict[str, Any]], str],
        ) -> Callable[[dict[str, Any]], str]:
            return lambda snapshot: build(snapshot) + probability_question(snapshot)

        def with_hold_reminder(
            build: Callable[[dict[str, Any]], str],
        ) -> Callable[[dict[str, Any]], str]:
            return lambda snapshot: build(snapshot) + hold_reminder()

        api, defaults = config.deepseek.api, config.deepseek.request_defaults
        deepseek = api_agents.DeepSeekParams(api.base_url, defaults.temperature, defaults.top_p,
                                             defaults.max_tokens, bool(defaults.thinking))  # fmt: skip
    for name in dict.fromkeys(agent_ids):
        system_prompt = prompts.get(name, shipped_prompt)
        if name in accounts:
            account = accounts[name]
            own = schema_for(name, schema)
            prompt_for = prompter(own)
            effective = request_format.for_agent(name)  # per-provider compact context (2026-12-01)
            if effective.compact_context:  # A7 experimental, off by default
                system_prompt, prompt_for = ai_context.build(system_prompt, own, effective)
            prompt_for = with_probability(prompt_for)
            if name in HOLD_REMINDED:
                prompt_for = with_hold_reminder(prompt_for)
            agents.append(api_agents.ApiSignalAgent(
                name=name, account=account,
                provider_label=f"{ai_providers.PROVIDERS[name].label} API",
                complete=api_agents.completion_for(account, deepseek,
                                                   prompt_cache=effective.prompt_cache),
                system_prompt=system_prompt, prompt_for=prompt_for, parse=parser(name, accepted_schema(name, schema)),
            ))  # fmt: skip
        elif name in ("gpt", "claude", "gemini"):
            settings = getattr(cli, name)
            module = legacy("agents.cli_agent", root)
            agents.append(
                module.CLICompletionAgent(
                    config=base.AgentConfig(name=name, model=settings.model or name),
                    schema=schema, system_prompt=system_prompt, command=settings.command,
                    args=list(settings.args if settings.args is not None else cli.defaults.args),
                    timeout_seconds=timeouts.get(name) or settings.timeout_seconds or cli.defaults.timeout_seconds,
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
                    request_timeout=float(timeouts.get("deepseek") or DEFAULT_TIMEOUT_SECONDS),
                )
            )  # fmt: skip
    return agents


class SimulatedAgent:
    """Deterministic stand-in for offline simulation. Never calls anything; labelled SIMULATED.

    Its "confidence" is a heuristic from momentum, not a model's estimate, and every simulated
    agent reads the same bars with the same rule: their agreement is not independent consensus.
    """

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
            "model_name": self.model,
            "simulated": True,
            "confidence_basis": "simulated_heuristic",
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
                         "setup": f"SIMULATED offline analysis ({self.name}): momentum {momentum:+.4%}. "
                                  "Heuristic confidence, not a model estimate.",
                         "sl_tp_rationale": "simulated"},
            "context": {"regime": "trending_up" if action == "BUY" else "trending_down" if action == "SELL" else "ranging",
                        "key_levels": {"support": [], "resistance": []}},
            "reason_codes": ["SIMULATED"],
            "invalidation": [],
            "ttl_minutes": 15,
        }  # fmt: skip


def _synthetic_snapshot(instrument: str, timeframe: str) -> dict[str, Any]:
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
            "simulated": True, "synthetic": True, "rates": rates}  # fmt: skip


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
