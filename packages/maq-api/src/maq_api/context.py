"""Everything a request handler needs, created once per application."""

from __future__ import annotations

import logging
import os
import re
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.orm import Session

from maq_api.db.models import DashboardSetting
from maq_api.db.session import Database
from maq_api.market_source import EA_SCALPING, PRIMARY, MarketSources
from maq_api.schemas import IngestResult, Preferences
from maq_api.security.auth import AuthService
from maq_api.services.agents import (
    AgentDefinition,
    agent_definitions,
    apply_account_readiness,
    provider_accounts,
    sync_agents,
    with_accounts,
)
from maq_api.services.ai_context import RequestFormat
from maq_api.services.analysis import AgentFactory, AnalysisService
from maq_api.services.binance_feed import BinanceFeed
from maq_api.services.events import EventRecorder
from maq_api.services.ingest import CycleIngestor
from maq_api.services.market import BrokerFactory, MarketMonitor
from maq_api.services.paper import PaperIngestor
from maq_api.services.runtime import BuildInfo, HeadWatcher, read_build_info
from maq_api.settings import ApiSettings
from maq_api.status import EventCategory, Severity
from maq_core.config import AppConfig, ConfigError, load_config
from maq_core.safety import RefusalRecord
from maq_risk.kill_switch import KillSwitch

log = logging.getLogger(__name__)

PREFERENCES_KEY = "preferences"
# P1-07: the change stream names the changed domains (additive `domains` field). A domain is the first path segment of
# the API request that recorded the change ("research", "factory", "ea", ...); a change recorded outside a request
# (ingest, PAPER evaluation, schedule, kill switch) is ALL_DOMAINS, so clients refetch everything as before.
ALL_DOMAINS = "*"
CHANGE_LOG_SIZE = 256
_DOMAIN = re.compile(r"^/api/v1/([a-z][a-z0-9-]{0,31})(?:/|$)")


def request_domain() -> str:
    """The domain of the API request being served, or ALL_DOMAINS outside a request."""
    from maq_api.logging_setup import request_path_var

    match = _DOMAIN.match(request_path_var.get() or "")
    return match.group(1) if match else ALL_DOMAINS


@dataclass
class AppContext:
    settings: ApiSettings
    database: Database
    recorder: EventRecorder
    monitor: MarketMonitor
    binance: BinanceFeed = field(init=False)  # Phase 3.4: public market data, off by default
    analysis: AnalysisService = field(init=False)
    gateway_admin: Any = field(init=False)  # services.mt5_accounts.GatewayAdmin (ADR-0018 §5)
    mt5_reconciler: Any = field(init=False)
    ea_gateway: Any = field(init=False)  # ea.gateway.EaGateway (v03.5.0 TECHI EA bridge)
    terminals: Any = field(
        init=False
    )  # services.terminal_monitor.TerminalMonitors (MT-5, one per terminal)
    terminal_accounts: Any = field(
        init=False
    )  # services.terminal_accounts.TerminalAccounts (per-terminal logins)
    terminal_lifecycle: Any = field(
        init=False
    )  # services.terminal_lifecycle.TerminalLifecycle (host restarts)
    terminal_markets: dict[str, MarketMonitor] = field(default_factory=dict)  # OD-47: prices of further terminals
    markets: Any = field(init=False)  # market_source.MarketSources: which terminal's prices an engine uses
    tick_feed: Any = None  # services.tick_feed.TickFeed (MT-4): the live ticks of one further terminal. None: not followed
    tick_client: Any = None  # ... and the connection that fills it
    feed_meters: list[Any] = field(default_factory=list)  # services.feed_meter.FeedMeter, one per further price source
    ea_importer: Any = field(init=False)  # ea.importer.EaImporter
    # ea.context_sender.EaContextSender: the scheduler's ContextSender for techi-ai-context/1
    ea_context_sender: Any = field(init=False)
    # v03.4.8 F-01: the one MT5 account transition state (activation + reconcile share it)
    mt5_transitions: Any = field(init=False)  # services.account_transition.AccountTransitions
    scheduler: Any = field(init=False)  # services.analysis_schedule.AnalysisScheduler
    strategy: Any = field(init=False)  # services.crypto_strategy.CryptoStrategy (crypto phase 2)
    # v03.5.0: the EA bridge's techi-ai-context/1 transport (scheduling.context.ContextSender);
    # the default sends nothing. The bridge branch replaces it with the gateway client.
    context_sender: Any = field(init=False, default=None)
    assistant: Any = field(init=False)  # assistant.service.Assistant (no provider client is shipped)
    scalping: Any = field(init=False)  # scalping.engine.Engine (v03.26.0; idle unless the operator activated it)
    auth: AuthService = field(init=False)
    build: BuildInfo = field(init=False)
    head: HeadWatcher = field(init=False)
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    change_counter: int = 0
    # 2026-11-22: broker-link polls (every 2 s) move only this counter, so the dashboard refetches
    # the broker views on them and everything else only when the data really changed
    market_counter: int = 0
    last_ingest_at: datetime | None = None
    _config: AppConfig | None = None
    _config_error: str | None = None
    _config_mtime: float | None = None
    _kill_state: str | None = None
    # v03.23.0: polls waiting for the shadow ledger. Bounded: when it falls behind, the oldest are lost (a recorded gap)
    _shadow_polls: deque[Any] = field(default_factory=lambda: deque(maxlen=150), repr=False)
    _s0: Any = None  # the running hour of the scalping S0 measurement (v03.23.0, off by default)
    # P1-07: (version, domain) of the latest changes, for the stream's `domains` field
    _changes: deque[tuple[int, str]] = field(
        default_factory=lambda: deque(maxlen=CHANGE_LOG_SIZE), repr=False
    )
    _change_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @classmethod
    def create(
        cls,
        settings: ApiSettings,
        *,
        broker_factory: BrokerFactory | None = None,
        gateway_transport: httpx.AsyncBaseTransport | None = None,
        agent_factory: AgentFactory | None = None,
        behind_proxy: bool = False,
        binance_transport: httpx.AsyncBaseTransport | None = None,
        db_timeouts: bool = True,
        terminal_transports: dict[str, httpx.AsyncBaseTransport] | None = None,
        terminal_broker_factories: dict[str, Any] | None = None,
    ) -> AppContext:
        # AQ #16: server timeouts for the serving API only; host CLI commands pass db_timeouts=False.
        database = Database(
            settings.database_url,
            connect_timeout=settings.db_connect_timeout,
            pool_timeout=settings.db_pool_timeout,
            request_wait_s=settings.db_request_wait_s,
            session_timeouts_ms={
                "statement_timeout": settings.db_statement_timeout_ms,
                "lock_timeout": settings.db_lock_timeout_ms,
                "idle_in_transaction_session_timeout": settings.db_idle_tx_timeout_ms,
            }
            if db_timeouts
            else None,
        )
        recorder = EventRecorder(settings.event_retention)
        context = cls(
            settings=settings,
            database=database,
            recorder=recorder,
            monitor=MarketMonitor(
                settings, database, recorder, broker_factory=broker_factory,
                transport=gateway_transport,
            ),
        )  # fmt: skip
        context.monitor._on_change = context.bump_market
        # MT-5: one monitor per further terminal; primary stays observed by the market monitor (no second poll)
        from maq_api import terminal_gateways
        from maq_api.services.terminal_accounts import TerminalAccounts
        from maq_api.services.terminal_monitor import TerminalMonitors

        gateway_configs = terminal_gateways.load(settings)
        context.terminal_accounts = TerminalAccounts.build(gateway_configs)
        from maq_api.services.terminal_lifecycle import TerminalLifecycle

        context.terminal_lifecycle = TerminalLifecycle(settings.terminal_lifecycle_dir, settings.terminal_lifecycle_terminals,
                                                       public_key=settings.terminal_lifecycle_public_key)  # fmt: skip
        context.terminals = TerminalMonitors.build(
            gateway_configs, lambda: context.monitor.snapshot,
            poll_seconds=max(5, settings.market_poll_seconds), transports=terminal_transports,
            broker_factories=terminal_broker_factories,
            primary_heartbeat_max_age=max(60, 3 * settings.market_poll_seconds) if context.monitor.configured else None,
            primary_deals=settings.terminal_ledger_recording,
        )  # fmt: skip
        context.markets = MarketSources(lambda tid: context.monitor if tid == PRIMARY else context.terminal_markets.get(tid))
        for tid in settings.terminal_market_data:
            context.add_terminal_market(tid, gateway_configs.get(tid), (terminal_transports or {}).get(tid),
                                        (terminal_broker_factories or {}).get(tid))  # fmt: skip
        context.binance = BinanceFeed(settings, database, recorder, transport=binance_transport,
                                      on_change=context.bump_market)  # fmt: skip
        # The commit this process runs, captured once (a later `git pull` shows up as drift).
        context.build = read_build_info(settings.project_root, settings)
        context.head = HeadWatcher(settings.project_root)
        context.auth = AuthService(
            kek_file=settings.kek_file,
            session_key=settings.session_key.encode() if settings.session_key else None,
            admin_networks=settings.admin_networks,
            loopback_is_local=not behind_proxy,  # R5-D P1-3
            passkey_rp=settings.passkey_rp,  # OD-36 A
        )
        from maq_api.services.account_transition import AccountTransitions
        from maq_api.services.mt5_accounts import GatewayAdmin, Mt5Reconciler

        context.gateway_admin = GatewayAdmin(
            url=settings.gateway_url, admin_token=settings.gateway_admin_token,
            read_token=settings.gateway_token, verify=settings.gateway_ca_bundle or True,
        )  # fmt: skip
        from maq_api.ea.gateway import EaGateway
        from maq_api.ea.importer import EaImporter

        # OD-47: the Gold Bot runs on its own terminal; without that terminal's gateway the bridge is not configured
        own = gateway_configs.get(EA_SCALPING)
        context.ea_gateway = EaGateway(
            url=own.url if own else None, admin_token=own.admin_token if own else None,
            read_token=own.token if own else None, verify=own.verify if own else True,
        )  # fmt: skip
        context.ea_importer = EaImporter(database, context.ea_gateway)
        from maq_api.ea.context_sender import EaContextSender

        context.ea_context_sender = EaContextSender(database, context.ea_gateway)
        context.mt5_transitions = AccountTransitions()
        context.mt5_reconciler = Mt5Reconciler(
            database, context.gateway_admin, lambda: context.auth.store(),
            transitions=context.mt5_transitions,
            allowed=lambda: context.settings.mt5_demo_servers,
        )  # fmt: skip
        # F-01/F-03: no market data while an account switch runs, the account state is degraded
        # or the terminal is not on the active DEMO row (fail closed; also after a restart)
        context.monitor.transition_hold = context.mt5_transitions.hold_reason
        context.monitor.account_gate = context.account_hold
        from maq_api.services.analysis_schedule import AnalysisScheduler

        context.scheduler = AnalysisScheduler(context)
        from maq_api.assistant import claude_code
        from maq_api.assistant.service import Assistant
        from maq_api.scalping.engine import Engine as ScalpingEngine
        from maq_api.scalping.tick_engine import TickEngine

        if settings.tick_stream is not None:
            context.add_tick_stream(settings.tick_stream, gateway_configs.get(settings.tick_stream))
        # without the permission nothing of the tick protocol runs, and an experiment of it ends
        context.assistant = Assistant(context, claude_code.client(settings.assistant_url, settings.assistant_state) if settings.assistant else None)
        context.scalping = TickEngine(context) if settings.scalping_tick_protocol else ScalpingEngine(context)
        # v03.5.0 integration: the scheduler's techi-ai-context/1 transport is the EA bridge. It sends
        # nothing unless the gateway admin route is configured AND an active HYBRID EA assignment
        # exists for the symbol (none today); the scheduler's context pass is off by default.
        context.context_sender = context.ea_context_sender
        from maq_api.services.crypto_strategy import CryptoStrategy

        context.strategy = CryptoStrategy(context)
        context.analysis = AnalysisService(
            database=database, recorder=recorder, monitor=context.monitor, config=context.config,
            project_root=str(settings.project_root), paid_enabled=settings.paid_analysis_enabled,
            agent_factory=agent_factory, on_change=context.bump,
            provider_timeouts=settings.provider_timeouts, build_info=context.build.as_dict,
            secret_store=lambda: context.auth.store(), binance=context.binance,
            request_format=RequestFormat(settings.ai_compact_context, settings.ai_prompt_cache,
                                         settings.ai_compact_providers),
            market_context=settings.market_context,
        )  # fmt: skip
        return context

    # ------------------------------------------------------------------ prices of a further terminal (OD-47)
    def add_terminal_market(self, terminal_id: str, config: Any, transport: Any = None, broker_factory: Any = None) -> None:
        """A price monitor of its own for one further terminal: XAUUSD only, read only, through its own gateway and token."""
        from dataclasses import replace

        from maq_api.secret_files import SettingsError
        from maq_api.services.feed_meter import FeedMeter

        if terminal_id == PRIMARY or config is None:
            raise SettingsError(f"MAQ_API_TERMINAL_MARKET_DATA: {terminal_id} is not a configured further terminal")
        own = replace(self.settings, gateway_url=config.url, gateway_token=config.token, gateway_ca_bundle=config.ca_bundle,
                      gateway_timeout_seconds=max(1, round(config.timeout_seconds)), instruments=("XAUUSD",))  # fmt: skip
        monitor = MarketMonitor(own, self.database, self.recorder, terminal_id=terminal_id, transport=transport,
                                broker_factory=broker_factory, on_change=self.bump_market)  # fmt: skip
        monitor.transition_hold = lambda: self.terminal_accounts.busy(terminal_id)
        monitor.account_gate = lambda server, login: self.binding_hold(terminal_id, server, login)
        self.terminal_markets[terminal_id] = monitor
        self.feed_meters.append(FeedMeter(self, terminal_id))

    def add_tick_stream(self, terminal_id: str, config: Any, connect: Any = None) -> None:
        """Follow the live ticks of a further terminal whose prices this process already reads. Read only, its own gateway and token."""
        from maq_api.secret_files import SettingsError
        from maq_api.services.tick_feed import TickFeed
        from maq_brokers.tick_stream import TickStreamClient

        if terminal_id == PRIMARY or config is None or terminal_id not in self.terminal_markets:
            raise SettingsError(f"MAQ_API_TICK_STREAM: {terminal_id} is not a terminal of MAQ_API_TERMINAL_MARKET_DATA")
        self.tick_feed = TickFeed(terminal_id, "XAUUSD")
        self.tick_client = TickStreamClient(config.url, config.token, "XAUUSD", self.tick_feed, verify=config.verify, connect=connect)

    def binding_hold(self, terminal_id: str, server: str | None, login_masked: str | None) -> str | None:
        """Why this terminal's prices must not be used now: it is not on the account the operator bound to it."""
        from maq_api.market_source import bound_account
        from maq_api.redaction import mask_login

        with self.database.session() as db:
            row = bound_account(db, terminal_id)
            if row is None:
                return f"no account is bound to terminal {terminal_id}"
            if row.server != server or mask_login(row.login) != login_masked:
                return f"terminal {terminal_id} is not on its bound account"
        return None

    # ------------------------------------------------------------------ MT5 account
    def account_hold(self, server: str | None, login_masked: str | None) -> str | None:
        """Why the monitor must hold the terminal's data now (None: it may be used).

        A transition in progress or ``degraded`` holds it; so does a terminal that is not on the
        database's active DEMO row (a restart before the reconciler ran, a manual login, the
        gateway's bootstrap account). No active row: the terminal is not managed, nothing held.
        """
        reason = self.mt5_transitions.hold_reason()
        if reason is not None:
            return str(reason)
        from maq_api.redaction import mask_login
        from maq_api.services.mt5_accounts import active

        with self.database.session() as db:
            row = active(db)
            if row is None:
                return None
            if row.server != server or mask_login(row.login) != login_masked:
                return "the terminal is not on the active DEMO account"
        return None

    # ------------------------------------------------------------------ config
    def config(self) -> AppConfig | None:
        """The validated config, reloaded when a file in config/ changes."""
        directory = self.settings.config_dir
        try:
            mtime = max((p.stat().st_mtime for p in directory.glob("*.yaml")), default=0.0)
        except OSError:
            mtime = 0.0
        if self._config_mtime != mtime:
            self._config_mtime = mtime
            try:
                self._config, self._config_error = load_config(directory), None
            except ConfigError as error:
                self._config, self._config_error = None, f"{len(error.issues)} config problem(s)"
            except OSError as error:
                self._config, self._config_error = None, f"config unreadable: {error}"
        return self._config

    @property
    def config_error(self) -> str | None:
        self.config()
        return self._config_error

    def project_path(self, value: str | Path) -> Path:
        path = Path(value)
        return path if path.is_absolute() else self.settings.project_root / path

    @property
    def cycles_dir(self) -> Path:
        config = self.config()
        cycle_dir = config.tool.logging.cycle_dir if config else "logs/cycles"
        return self.project_path(cycle_dir)

    @property
    def paper_state_path(self) -> Path:
        config = self.config()
        path = config.validation.paper_trading.state_path if config else "logs/paper_state.json"
        return self.project_path(path)

    def state_file(self, which: str) -> Path:
        config = self.config()
        defaults = {"daily": "logs/daily_state.json", "account": "logs/account_state.json"}
        if config is not None:
            settings = config.tool.daily_state if which == "daily" else config.tool.account_state
            return self.project_path(settings.path or defaults[which])
        return self.project_path(defaults[which])

    def kill_switch(self) -> KillSwitch:
        return KillSwitch()

    # ------------------------------------------------------------------ preferences
    def preferences(self, session: Session) -> Preferences:
        row = session.get(DashboardSetting, PREFERENCES_KEY)
        defaults = Preferences(instruments=list(self.settings.instruments))
        if row is None:
            return defaults
        try:
            return Preferences.model_validate({**defaults.model_dump(), **row.value})
        except ValueError:
            return defaults

    def save_preferences(self, session: Session, preferences: Preferences) -> None:
        row = session.get(DashboardSetting, PREFERENCES_KEY)
        value = preferences.model_dump()
        if row is None:
            session.add(DashboardSetting(key=PREFERENCES_KEY, value=value))
        else:
            row.value = value
        self.monitor.set_instruments(tuple(preferences.instruments))
        self.bump()

    # ------------------------------------------------------------------ jobs
    def bump(self, domain: str | None = None) -> None:
        """Record a data change. The domain defaults to the current API request's (ALL_DOMAINS outside one)."""
        with self._change_lock:
            self.change_counter += 1
            self._changes.append((self.change_counter, domain or request_domain()))

    def changed_domains(self, since: int) -> list[str]:
        """The domains changed after version ``since`` (sorted): [] when nothing changed; [ALL_DOMAINS] when the log no
        longer covers the gap or ``since`` is not a version of this process (e.g. one from before a restart)."""
        with self._change_lock:
            current = self.change_counter
            if since > current:
                return [ALL_DOMAINS]
            if since == current:
                return []
            entries = [(v, d) for v, d in self._changes if v > since]
        if since < 0 or len(entries) < current - since:
            return [ALL_DOMAINS]
        domains = {d for _, d in entries}
        return [ALL_DOMAINS] if ALL_DOMAINS in domains else sorted(domains)

    def bump_market(self) -> None:
        self.market_counter += 1

    def startup(self) -> None:
        if self.settings.auto_migrate:
            self.database.upgrade()
        else:
            # T-CMP-04: the `migrate` service upgrades explicitly; the api never runs on an
            # older (or unknown) schema and never upgrades it by itself.
            current, head = self.database.current_revision(), self.database.head_revision()
            if current != head:
                raise RuntimeError(
                    f"database schema is at {current or 'none'}, this build needs {head}: "
                    "run `maq-api db upgrade` (the migrate service) first"
                )
        imported: int | None = None
        try:  # v03.5.0: the current AI configuration as versioned documents (once; idempotent)
            from maq_api.services import ai_profiles

            with self.database.session() as session:
                imported = ai_profiles.import_all(session, self.settings.project_root)
        except Exception:  # without the rows the analysis behaves exactly as before
            log.exception("could not import the current AI configuration")
        with self.database.session() as session:
            self.monitor.set_instruments(tuple(self.preferences(session).instruments))
            self.sync_agents(session)
            # Requests a previous process left queued/running are closed, never resumed.
            interrupted = self.analysis.recover_interrupted(session)
            from maq_api.services import ai_costs

            costed = ai_costs.recompute(session)  # every real call at the current prices
            self.recorder.record(
                session, EventCategory.SYSTEM, Severity.INFO, "api_started",
                f"maq-api {self.build.build} started (monitoring and analysis only, execution DISABLED)",
                details={"database": self.database.backend, "commit": self.build.commit, "release": self.build.release,
                         "branch": self.build.branch, "interrupted_requests": interrupted,
                         "ai_costs_updated": costed, "ai_config_imported": imported},
            )  # fmt: skip

    def agent_definitions(self, session: Session) -> list[AgentDefinition]:
        """Configured agents; a research agent with a UI account is shown as its API agent."""
        config = self.config()
        if config is None:
            return []
        return with_accounts(agent_definitions(config, os.environ), provider_accounts(session))

    def paper_tick(self) -> None:
        """Close PAPER positions on SL / TP / time limit from live quotes (plan step 3)."""
        from maq_api.fusion2.shadow import Poll, Runner
        from maq_api.services import signal_paper
        from maq_api.services.engine_guard import halted

        # v03.23.0: None (no shadow work, no extra read) unless the server configuration allows it
        shadow = Runner(self)
        observed: list[signal_paper.Observation] | None = [] if shadow.possible else None
        now = datetime.now(UTC)
        with self.database.session() as session:
            closed = signal_paper.evaluate(session, self.recorder, self.monitor, now=now,
                                           observed=observed)  # fmt: skip
            halt = halted(signal_paper.MT5)
            if halt is not None and halt.flatten:
                closed += signal_paper.flatten(session, self.recorder, self.monitor,
                                               engine=signal_paper.MT5)  # fmt: skip
            crypto = self.analysis.crypto
            if crypto is not None and crypto.feed.active:  # 3.5 + crypto plan phase 2 ledgers
                crypto_halt = halted(signal_paper.BINANCE_SPOT)  # its own name: ``halt`` below is Intraday's
                for ledger in signal_paper.CRYPTO_LEDGERS:
                    closed += signal_paper.evaluate(session, self.recorder, crypto, engine=ledger)
                    if crypto_halt is not None and crypto_halt.flatten:  # crypto plan phase 0
                        closed += signal_paper.flatten(
                            session, self.recorder, crypto, engine=ledger
                        )
            if closed:
                self.bump()
        if observed is not None:  # handed over in memory; ``shadow_tick`` works in its own task, so a slow
            # or blocked shadow statement can never delay the next stop loss check
            self._shadow_polls.append(Poll(tuple(observed), shadow.quote(now), halt is not None and halt.flatten,
                                           halt is not None, now))  # fmt: skip

    def shadow_tick(self) -> None:
        """Process the polls the baseline handed over (its own background task; never started by default)."""
        from maq_api.fusion2.shadow import Runner

        shadow = Runner(self)
        while self._shadow_polls:
            shadow.tick(self._shadow_polls.popleft())

    def scalping_s0_tick(self) -> None:
        """Scalping S0: sample the quote the monitor already holds. Nothing unless the capability is active."""
        from datetime import timedelta

        from sqlalchemy import func, select

        from maq_api.db.models import AiTradePlan
        from maq_api.fusion2 import flags, plans, resources
        from maq_api.fusion2.contracts import INSTRUMENT
        from maq_api.fusion2.s0 import with_load

        if flags.SCALPING_S0 not in self.settings.fusion2_capabilities:
            return
        now = datetime.now(UTC)
        with self.database.session() as session:
            if flags.SCALPING_S0 not in flags.active(self.settings.fusion2_capabilities, session):
                self._s0 = None  # switched off: the unfinished hour is discarded
                return
            if self._s0 is None:
                from maq_api.fusion2.s0 import Collector

                self._s0 = Collector()
                resources.METRICS.drain()
            quote = self.monitor.snapshot.quotes.get(INSTRUMENT)
            verdict = self.monitor.verdict(INSTRUMENT, now=now)
            fresh = quote is not None and verdict.current
            finished = self._s0.sample(now, quote.bid if quote and fresh else None,
                                       quote.ask if quote and fresh else None,
                                       quote.quote_time if quote else None,
                                       market_open=verdict.session.state == "open")  # fmt: skip
            if finished is not None and not resources.collection_paused():
                hour, record = finished
                seen = session.scalar(select(func.count(AiTradePlan.id)).where(
                    AiTradePlan.created_at >= hour, AiTradePlan.created_at < hour + timedelta(hours=1)))  # fmt: skip
                record = with_load(record, resources.METRICS.drain(), resources.memory_mb(), resources.free_gb(),
                                   int(seen or 0))  # fmt: skip
                plans.add_event(session, "measurement", f"s0:{hour:%Y%m%dT%H}", "s0_hour", now, record)

    def scalping_tick(self) -> None:
        """One pass of Scalping Experimental PAPER: its own task, transaction and tables (v03.26.0)."""
        if self.scalping.tick():
            self.bump()

    def activation_tick(self) -> None:
        """Advance the approved activation plan (v03.24.0). Nothing happens without the operator's approval."""
        from maq_api.fusion2 import activation

        if activation.tick(self):
            self.bump()

    def sync_agents(self, session: Session) -> None:
        if self.config() is not None:
            sync_agents(session, self.agent_definitions(session))
            apply_account_readiness(session, provider_accounts(session))

    def ingest(self) -> IngestResult:
        """Read new cycle files and the paper state. Local files only: no AI, no MT5."""
        with self.database.session() as session:
            cycles = CycleIngestor(self.cycles_dir, self.recorder).run(session)
            paper = PaperIngestor(self.paper_state_path).run(session)
            if paper.error:
                self.recorder.record(
                    session, EventCategory.INGEST, Severity.WARNING, "paper_state_unreadable",
                    paper.error,
                )  # fmt: skip
            self.sync_agents(session)
            self.check_kill_switch(session)
        self.last_ingest_at = datetime.now(UTC)
        if cycles.ingested or paper.orders:
            self.bump()
        return IngestResult(
            cycles_scanned=cycles.scanned,
            cycles_ingested=cycles.ingested,
            cycles_failed=cycles.failed,
            paper_available=paper.available,
            paper_orders=paper.orders,
            errors=[*cycles.errors[:20], *([paper.error] if paper.error else [])],
        )

    def check_kill_switch(self, session: Session) -> None:
        state = self.kill_switch().state()
        key = f"{state.mode}:{state.engaged_at.isoformat()}" if state else "released"
        if key == self._kill_state:
            return
        if self._kill_state is not None or state is not None:
            if state is None:
                self.recorder.record(session, EventCategory.KILL_SWITCH, Severity.INFO,
                                     "kill_switch_released", "kill switch released")  # fmt: skip
            else:
                self.recorder.record(
                    session, EventCategory.KILL_SWITCH, Severity.CRITICAL, "kill_switch_engaged",
                    f"kill switch engaged ({state.mode}) by {state.engaged_by}: {state.reason}",
                )  # fmt: skip
            self.bump()
        self._kill_state = key

    def record_refusal(self, record: RefusalRecord) -> None:
        with self.database.session() as session:
            self.recorder.record(
                session, EventCategory.SAFETY, Severity.CRITICAL, "execution_refused",
                record.message,
                source=record.source,
                details={"action": record.action, "venue": record.venue, "codes": list(record.codes)},
                ts=record.at,
            )  # fmt: skip
        self.bump()


def git_commit(root: Path) -> str | None:
    """The checkout's current HEAD (short). Prefer ``AppContext.build``: the running commit."""
    commit = HeadWatcher(root, ttl=0).current()
    return commit[:12] if commit else None


def file_json(path: Path) -> dict[str, Any] | None:
    import json

    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None
