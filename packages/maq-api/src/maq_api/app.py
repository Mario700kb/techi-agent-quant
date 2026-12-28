"""The TECHI Agent Quant dashboard API.

Phase 1 scope: monitoring only. The API reads the engine's outputs (cycle
files, paper state, the event log), watches the MT5 demo account through the
gateway with a read-only broker view, and serves the dashboard. It exposes no
endpoint that can place, close, modify or cancel an order, starts no AI
analysis and calls no AI provider.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.exc import TimeoutError as PoolTimeout

from maq_api import __version__
from maq_api.context import AppContext
from maq_api.ea import service as ea_service
from maq_api.factory import lifecycle as factory_lifecycle
from maq_api.logging_setup import RequestContextMiddleware
from maq_api.research.ledger_cache import DisplayBusy, note_write
from maq_api.routes import (
    ai_config,
    ai_diagnostics,
    analysis,
    assistant,
    auth,
    backup_status,
    config_center,
    control_state,
    crypto,
    ea,
    factory,
    fusion2,
    host_health,
    market_context,
    mt5_accounts,
    operator,
    research,
    research_data,
    research_evidence,
    research_learning,
    scalping,
    scheduler,
    settings,
    strategy_router,
    system,
    trading,
)
from maq_api.routes import research as research_routes
from maq_api.routes import (
    terminals as terminals_routes,
)
from maq_api.routes.deps import authorize
from maq_api.security.auth import AuthError
from maq_api.services.analysis import AgentFactory
from maq_api.services.market import BrokerFactory
from maq_api.settings import ApiSettings
from maq_api.web_security import HostOriginGuard, UploadSizeLimit
from maq_core.safety import add_refusal_listener

log = logging.getLogger(__name__)


def _release_session_after(func: Callable[..., Any]) -> Callable[..., Any]:
    """End the request session's transaction as soon as a read handler returns (AQ #16).

    FastAPI serializes a sync handler's response in the threadpool BEFORE the session dependency
    closes. Under overload every pool thread can be waiting for a database connection, so a
    finished handler waited for a thread while still holding its connection (priority inversion).
    Committing here gives the connection back first; loaded objects stay usable
    (expire_on_commit=False) and the dependency's own commit at exit becomes a no-op. Only GET
    handlers, which have no side effects beyond what get_session commits anyway, are wrapped.
    """
    from sqlalchemy.orm import Session

    @functools.wraps(func)
    def wrapper(**kwargs: Any) -> Any:
        result = func(**kwargs)
        for value in kwargs.values():
            if isinstance(value, Session):
                value.commit()
        return result

    return wrapper


def _release_connection_before_serialization(router: Any) -> None:
    """Wrap the sync GET endpoints of ``router`` BEFORE it is included: FastAPI builds the request
    handler from the route's dependant when the router is included (0.16x)."""
    from fastapi.routing import APIRoute

    for route in router.routes:
        call = getattr(getattr(route, "dependant", None), "call", None)
        if (isinstance(route, APIRoute) and "GET" in (route.methods or set()) and call is not None
                and not asyncio.iscoroutinefunction(call)
                and not getattr(call, "_maq_releases", False)):  # fmt: skip
            wrapped = _release_session_after(call)
            wrapped._maq_releases = True  # type: ignore[attr-defined]
            route.dependant.call = wrapped
            route.endpoint = wrapped  # included copies are rebuilt from the endpoint


lifecycle = logging.getLogger("maq_api.lifecycle")

API_PREFIX = "/api/v1"
# Non-GET routes that exist on purpose. Anything else is a test failure.
# Non-GET routes that exist on purpose (none of them can reach a broker). Anything else is a
# test failure (tests/test_api_security.py).
ALLOWED_WRITE_ROUTES = frozenset(
    {
        ("PUT", f"{API_PREFIX}/settings/preferences"),
        # Strategy Factory SF-1: register a bundled version / store a spread profile (research only)
        ("POST", f"{API_PREFIX}/factory/versions"),
        ("POST", f"{API_PREFIX}/factory/cost-profiles"),
        ("POST", f"{API_PREFIX}/factory/campaigns"),
        ("POST", f"{API_PREFIX}/factory/campaigns/{{name}}/register"),
        ("POST", f"{API_PREFIX}/factory/campaigns/{{name}}/freeze"),
        ("POST", f"{API_PREFIX}/factory/lab/preview"),
        ("POST", f"{API_PREFIX}/factory/lab/campaigns"),
        # v03.5.0 Strategy Manager: lifecycle transitions, bulk archive/restore/disable, research
        # drafts (clone, delete of an eligible draft only); reauth; records only, never a broker
        ("POST", f"{API_PREFIX}/factory/lifecycle/{{version_id}}"),
        ("POST", f"{API_PREFIX}/factory/manager/bulk"),
        ("POST", f"{API_PREFIX}/factory/drafts"),
        ("POST", f"{API_PREFIX}/factory/drafts/{{target_id}}/delete"),
        # v03.5.1 strategy promotion: the two steps of an operator approval (reauth; a decision needs a
        # fresh password + TOTP); an approved decision records a lifecycle transition, never an order
        ("POST", f"{API_PREFIX}/factory/approvals"),
        ("POST", f"{API_PREFIX}/factory/approvals/{{request_id}}/decision"),
        # Strategy Router P4 (ADR-0020 Proposed): records an assignment (only `disabled` while the
        # execution locks hold) or a refusal; reauth; never reaches a broker
        ("POST", f"{API_PREFIX}/router/assignments"),
        # v03.5.0 Trading Control Center (TECHI EA PAPER): portfolios, assignments and control
        # actions write records and EA manifest/command files through the gateway; no broker order
        ("POST", f"{API_PREFIX}/ea/portfolios"),
        ("POST", f"{API_PREFIX}/ea/portfolios/{{portfolio_id}}/archive"),
        ("POST", f"{API_PREFIX}/ea/portfolios/{{portfolio_id}}/assignments"),
        ("POST", f"{API_PREFIX}/ea/portfolios/{{portfolio_id}}/assignments/withdraw"),
        ("POST", f"{API_PREFIX}/ea/portfolios/{{portfolio_id}}/control"),
        ("POST", f"{API_PREFIX}/ea/portfolios/{{portfolio_id}}/restore-prev-state"),
        # v03.5.0 scheduler modes: reauth; never turns the schedule on, never reaches a broker
        ("PUT", f"{API_PREFIX}/scheduler/settings"),
        # v03.23.0 AI Fusion 2.0: switches and virtual experiments only (reauth + server ceiling); stop needs none
        ("PUT", f"{API_PREFIX}/fusion2/flags"),
        ("POST", f"{API_PREFIX}/fusion2/experiments/{{key}}/start"),
        ("POST", f"{API_PREFIX}/fusion2/experiments/{{key}}/stop"),
        ("POST", f"{API_PREFIX}/fusion2/emergency-stop"),
        ("POST", f"{API_PREFIX}/fusion2/experiments/{{key}}/pause"),
        ("POST", f"{API_PREFIX}/fusion2/experiments/{{key}}/resume"),
        ("POST", f"{API_PREFIX}/fusion2/activation/start"),
        ("POST", f"{API_PREFIX}/fusion2/activation/pause"),
        ("POST", f"{API_PREFIX}/fusion2/activation/resume"),
        # v03.26.0 Scalping Experimental PAPER: a virtual account only (activation: new password + code; stops: none)
        ("PUT", f"{API_PREFIX}/scalping/config"),
        ("POST", f"{API_PREFIX}/scalping/activate"),
        ("POST", f"{API_PREFIX}/scalping/stop"),
        ("POST", f"{API_PREFIX}/scalping/emergency-stop"),
        ("PUT", f"{API_PREFIX}/assistant/settings"),
        ("POST", f"{API_PREFIX}/assistant/connection/test"),
        ("POST", f"{API_PREFIX}/assistant/conversations"),
        ("POST", f"{API_PREFIX}/assistant/conversations/{{conversation_id}}/delete"),
        ("POST", f"{API_PREFIX}/assistant/conversations/{{conversation_id}}/messages"),
        ("POST", f"{API_PREFIX}/assistant/turns/{{turn_id}}/stop"),
        ("POST", f"{API_PREFIX}/assistant/tasks/{{task_id}}/approve"),
        ("POST", f"{API_PREFIX}/assistant/tasks/{{task_id}}/reject"),
        ("POST", f"{API_PREFIX}/assistant/tasks/{{task_id}}/withdraw"),
        ("POST", f"{API_PREFIX}/assistant/tasks/{{task_id}}/confirm"),
        ("POST", f"{API_PREFIX}/assistant/tasks/{{task_id}}/archive"),
        ("POST", f"{API_PREFIX}/assistant/tasks/{{task_id}}/outcome"),
        # crypto plan phase 0: stop / resume the crypto engine (stop: no reauth; resume: reauth)
        ("PUT", f"{API_PREFIX}/config/crypto-halt"),
        # OD-47: stop / resume Intraday PAPER only (stop: no reauth; resume: reauth); Scalping has its own stops
        ("PUT", f"{API_PREFIX}/config/intraday-halt"),
        ("PUT", f"{API_PREFIX}/settings/analysis"),
        ("PUT", f"{API_PREFIX}/settings/ai-prices"),
        ("PUT", f"{API_PREFIX}/settings/ai-budget"),  # A7: warnings only, never read by a run
        ("POST", f"{API_PREFIX}/ingest"),
        ("POST", f"{API_PREFIX}/agents/probe"),
        ("POST", f"{API_PREFIX}/analysis/requests"),
        ("POST", f"{API_PREFIX}/analysis/requests/{{request_id}}/confirm"),
        ("POST", f"{API_PREFIX}/analysis/requests/{{request_id}}/discard"),
        ("POST", f"{API_PREFIX}/gateway/diagnostics"),
        # operator authentication (M5); none of them can reach a broker
        ("POST", f"{API_PREFIX}/auth/login"),
        ("POST", f"{API_PREFIX}/auth/totp"),
        ("POST", f"{API_PREFIX}/auth/totp/enrol"),
        ("POST", f"{API_PREFIX}/auth/totp/enrol/confirm"),
        ("POST", f"{API_PREFIX}/auth/logout"),
        ("POST", f"{API_PREFIX}/auth/logout-all"),
        ("POST", f"{API_PREFIX}/auth/recovery-codes"),
        ("POST", f"{API_PREFIX}/auth/passkey/options"),
        ("POST", f"{API_PREFIX}/auth/passkey/verify"),
        ("POST", f"{API_PREFIX}/auth/passkeys/register/options"),
        ("POST", f"{API_PREFIX}/auth/passkeys/register"),
        ("PUT", f"{API_PREFIX}/auth/passkeys/{{passkey_id}}"),
        ("POST", f"{API_PREFIX}/auth/passkeys/{{passkey_id}}/revoke"),
        # Settings → AI Providers (ADR-0018): reauth on every write; none reaches a broker
        ("POST", f"{API_PREFIX}/config/ai-accounts"),
        ("PUT", f"{API_PREFIX}/config/paid-analysis"),
        ("PUT", f"{API_PREFIX}/config/analysis-schedule"),
        # Settings → MT5 accounts (ADR-0018 §5): reauth on every write; login only, no orders
        ("POST", f"{API_PREFIX}/config/mt5-accounts"),
        ("PUT", f"{API_PREFIX}/config/mt5-accounts/{{account_id}}"),
        ("PUT", f"{API_PREFIX}/config/mt5-accounts/{{account_id}}/password"),
        ("POST", f"{API_PREFIX}/config/mt5-accounts/{{account_id}}/activate"),
        ("POST", f"{API_PREFIX}/config/mt5-accounts/{{account_id}}/deactivate"),
        ("POST", f"{API_PREFIX}/config/mt5-accounts/{{account_id}}/delete"),
        ("POST", f"{API_PREFIX}/config/mt5-accounts/{{account_id}}/connect"),
        # Multi-terminal account management: bind / login / unbind per terminal; never an order
        ("POST", f"{API_PREFIX}/terminals/{{terminal_id}}/account"),
        ("POST", f"{API_PREFIX}/terminals/{{terminal_id}}/connect"),
        ("POST", f"{API_PREFIX}/terminals/{{terminal_id}}/disconnect"),
        ("POST", f"{API_PREFIX}/terminals/{{terminal_id}}/restart"),
        ("POST", f"{API_PREFIX}/terminals/{{terminal_id}}/bootstrap"),
        ("PUT", f"{API_PREFIX}/config/ai-accounts/{{account_id}}"),
        ("PUT", f"{API_PREFIX}/config/ai-accounts/{{account_id}}/key"),
        ("POST", f"{API_PREFIX}/config/ai-accounts/{{account_id}}/test"),
        ("POST", f"{API_PREFIX}/config/ai-accounts/{{account_id}}/key/delete"),
        ("POST", f"{API_PREFIX}/config/ai-accounts/{{account_id}}/delete"),
        # v03.5.0 AI Models / AI Profiles / Configuration history: reauth on every write; new
        # versions only (never a broker, never a provider call unless the gated billed test)
        ("POST", f"{API_PREFIX}/config/ai-models"),
        ("PUT", f"{API_PREFIX}/config/ai-models/{{key}}"),
        ("POST", f"{API_PREFIX}/config/ai-models/{{key}}/test"),
        ("POST", f"{API_PREFIX}/config/ai-profiles/{{key}}"),
        ("POST", f"{API_PREFIX}/config/ai-profiles/{{key}}/activate"),
        ("POST", f"{API_PREFIX}/config/ai-prompts/{{key}}"),
        ("POST", f"{API_PREFIX}/config/versions/{{kind}}/{{key}}/{{version}}/activate"),
        ("POST", f"{API_PREFIX}/config/versions/{{kind}}/{{key}}/{{version}}/discard"),
        ("POST", f"{API_PREFIX}/config/versions/{{kind}}/{{key}}/rollback"),
        # UI-4 research (A3/A4): a typed job; evidence and native package uploads (reauth)
        ("POST", f"{API_PREFIX}/research/jobs"),
        # automated research campaigns (2026-12-04): configuration (reauth) and start/pause/resume/cancel
        ("POST", f"{API_PREFIX}/research/campaigns"),
        (
            "POST",
            f"{API_PREFIX}/research/campaigns/validate",
        ),  # P2-02: no side effect (rolled back), CSRF still
        ("POST", f"{API_PREFIX}/research/campaigns/{{key}}/actions"),
        ("POST", f"{API_PREFIX}/research/campaigns/{{key}}/recovery"),
        ("POST", f"{API_PREFIX}/research/campaigns/{{key}}/robustness"),  # H9
        ("POST", f"{API_PREFIX}/research/campaigns/{{key}}/continuation"),
        ("POST", f"{API_PREFIX}/research/evidence/import"),
        ("POST", f"{API_PREFIX}/research/packages"),
        ("POST", f"{API_PREFIX}/research/packages/{{package_id}}/seal"),
        # A5: hypotheses (reauth; new immutable versions only, never a qualification)
        ("POST", f"{API_PREFIX}/research/hypotheses"),
        ("POST", f"{API_PREFIX}/research/hypotheses/{{key}}/status"),
        ("POST", f"{API_PREFIX}/research/experiments"),
        ("POST", f"{API_PREFIX}/research/experiments/{{key}}/trials"),
        ("POST", f"{API_PREFIX}/research/validations"),
        ("POST", f"{API_PREFIX}/research/agents/estimate"),
        ("POST", f"{API_PREFIX}/research/agents/run"),
        # A6: cost profiles and v2 protocol drafts (reauth; immutable versions; never executed)
        ("POST", f"{API_PREFIX}/research/cost-profiles"),
        ("POST", f"{API_PREFIX}/research/protocols"),
        # AD-05 / AD-06: market factor studies (reauth; never a campaign, a strategy or evidence)
        ("POST", f"{API_PREFIX}/research/factor-studies"),
        ("POST", f"{API_PREFIX}/research/factor-studies/{{key}}/actions"),
        ("POST", f"{API_PREFIX}/research/confirmatory"),
        ("POST", f"{API_PREFIX}/research/confirmatory/{{key}}/actions"),
        ("POST", f"{API_PREFIX}/research/confirmatory/activation"),
        ("POST", f"{API_PREFIX}/research/confirmatory/{{key}}/look"),
    }
)

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
        "form-action 'self'; object-src 'none'"
    ),
}


def create_app(
    app_settings: ApiSettings | None = None,
    *,
    broker_factory: BrokerFactory | None = None,
    gateway_transport: httpx.AsyncBaseTransport | None = None,
    agent_factory: AgentFactory | None = None,
    behind_proxy: bool | None = None,
    binance_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    app_settings = app_settings or ApiSettings.from_env()
    if behind_proxy is None:  # `maq-api serve --behind-proxy` passes it through the environment
        import os

        behind_proxy = os.environ.get("MAQ_API_BEHIND_PROXY") == "1"
    context = AppContext.create(
        app_settings, broker_factory=broker_factory, gateway_transport=gateway_transport,
        agent_factory=agent_factory, behind_proxy=behind_proxy,
        binance_transport=binance_transport,
    )  # fmt: skip

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        lifecycle.info("api starting", extra={"event": "api_starting",
                       "database": context.database.backend, "commit": context.build.commit,
                       "behind_proxy": behind_proxy})  # fmt: skip
        try:
            context.startup()
        except BaseException as error:
            # A refused start (e.g. an old schema, T-CMP-04) releases what it opened. Only the
            # exception class is logged here; uvicorn reports the (redacted) error itself.
            lifecycle.error("api start refused", extra={"event": "api_start_refused",
                            "error_type": type(error).__name__})  # fmt: skip
            context.analysis.shutdown()
            context.auth.close()
            context.database.dispose()
            raise
        if app_settings.assistant:
            await asyncio.to_thread(context.assistant.recover)
        lifecycle.info("api started", extra={"event": "api_started"})
        remove_listener = add_refusal_listener(context.record_refusal)
        tasks: list[asyncio.Task[None]] = []
        if app_settings.background_tasks:
            tasks.append(
                asyncio.create_task(_repeat(context.ingest, app_settings.ingest_poll_seconds))
            )
            tasks.append(asyncio.create_task(context.monitor.run_forever()))
            # Phase 3.4: returns at once unless MAQ_BINANCE_ENABLED=1 and the gate is recorded
            tasks.append(asyncio.create_task(context.binance.run_forever()))
            # PAPER only: SL / TP / time limit checked as often as the broker link is read
            paper_every = max(2, min(10, app_settings.market_poll_seconds))
            tasks.append(asyncio.create_task(_repeat(context.paper_tick, paper_every)))
            from maq_api.fusion2.flags import SCALPING_S0, SHADOW_PAPER

            if SHADOW_PAPER in app_settings.fusion2_capabilities:  # v03.23.0: never started by default
                tasks.append(asyncio.create_task(_repeat(context.shadow_tick, 1)))
            if SCALPING_S0 in app_settings.fusion2_capabilities:  # v03.23.0: never started by default
                tasks.append(asyncio.create_task(_repeat(context.scalping_s0_tick, paper_every)))
            if app_settings.fusion2_capabilities:  # v03.24.0: the approved activation plan; idle without an approval
                tasks.append(asyncio.create_task(_repeat(context.activation_tick, 60)))
            if app_settings.scalping_paper:  # v03.26.0: idle until the operator activates it
                from maq_api.services import scalping_bars

                tasks.append(asyncio.create_task(scalping_bars.run_forever(context)))
            if app_settings.scalping_paper or context.scalping.unfinished():  # without it: only closes what is still open
                tasks.append(asyncio.create_task(_repeat(context.scalping_tick, paper_every)))
            for further in context.terminal_markets.values():  # OD-47: each terminal's prices in a task of its own
                tasks.append(asyncio.create_task(further.run_forever()))
            tasks.append(asyncio.create_task(_repeat(lambda: context.markets.refresh_types(context.database), 30)))
            if context.tick_feed is not None:  # MT-4: the live ticks of the scalping terminal; reads only
                from maq_api.services import tick_feed

                if app_settings.scalping_tick_protocol:
                    try:
                        place = await asyncio.to_thread(context.scalping.resume_place)
                    except Exception:  # unknown: the stream starts now, and an open position finds the hole by itself
                        logging.getLogger("maq_api").exception("the place in the live ticks could not be read")
                    else:
                        if place is not None:
                            context.tick_client.stream, context.tick_client.last = place
                tasks += [asyncio.create_task(context.tick_client.run()), asyncio.create_task(tick_feed.drive(context, context.tick_feed)),
                          asyncio.create_task(tick_feed.measure(context, context.tick_feed))]  # fmt: skip
                if app_settings.scalping_tick_protocol and app_settings.scalping_paper:  # protocol 4's shadow: its own database only
                    from maq_api.scalping import shadow as scalping_shadow
                    from maq_api.services import scalping_bars as shadow_bars

                    file = scalping_shadow.path()

                    async def shadow_run(found: Path) -> None:
                        """In a task of its own: its migrations never delay the start of anything else."""
                        try:
                            observer = await asyncio.to_thread(scalping_shadow.Shadow, context, found)
                        except Exception:  # never a reason to stop anything else
                            logging.getLogger("maq_api").exception("the shadow observation of protocol 4 could not start")
                            return
                        await asyncio.gather(_repeat(observer.tick, 1), shadow_bars.run_forever(context, engine=observer.engine))

                    if file is not None:
                        tasks.append(asyncio.create_task(shadow_run(file)))
            for meter in context.feed_meters:
                tasks.append(asyncio.create_task(_repeat(meter.tick, paper_every)))
            tasks.append(asyncio.create_task(_schedule_loop(context)))  # off unless enabled
            # crypto plan phase 2: the D1 trend ensemble (decides once per closed daily candle)
            tasks.append(asyncio.create_task(_strategy_loop(context)))
            if (
                app_settings.ea_import_seconds and context.ea_gateway.readable
            ):  # v03.5.0 EA telemetry
                tasks.append(asyncio.create_task(
                    _repeat(context.ea_importer.run_once, app_settings.ea_import_seconds)))  # fmt: skip
            if context.gateway_admin.configured:  # keep the gateway on the active DEMO account
                tasks.append(asyncio.create_task(_repeat(context.mt5_reconciler.tick, 30)))
            # MT-5: one independent read-only monitor per further terminal (+ primary's deal reader if recording)
            if context.terminals.monitors or context.terminals.primary_deal_reader:
                tasks.append(asyncio.create_task(context.terminals.run_forever()))
            if context.terminals is not None:  # also without a further terminal: the last one that left gets its closing row
                tasks.append(asyncio.create_task(
                    _repeat(lambda: context.terminals.record_states(context.database, context.recorder), 5)))  # fmt: skip
            # v03.7.3: a verified terminal's account shows its real last login; primary's binding follows activation
            if context.terminals.configured():
                from maq_api.services.terminal_accounts import sync_observed_logins

                tasks.append(asyncio.create_task(
                    _repeat(lambda: sync_observed_logins(context.database, context.terminals), 30)))  # fmt: skip
            if (
                app_settings.mt5_candle_recording
            ):  # exploratory PAPER input: opt-in, closed candles only
                from maq_api.services import mt5_candles

                tasks.append(asyncio.create_task(mt5_candles.run_forever(context)))
            from maq_api.research import campaigns as research_campaigns

            if research_campaigns.generation_status()[
                0
            ]:  # v03.9.4: answers queued AI requests (released only)
                tasks.append(asyncio.create_task(
                    _repeat(lambda: research_campaigns.ai_loop(context.database, app_settings), 20)))  # fmt: skip
            if app_settings.terminal_ledger_recording:  # MT-5: opt-in; off = nothing is written
                from maq_api.services.terminal_reconcile import record_all

                tasks.append(asyncio.create_task(
                    _repeat(lambda: record_all(context.database, context.terminals), 30)))  # fmt: skip
        try:
            yield
        finally:
            lifecycle.info("api stopping", extra={"event": "api_stopping"})
            remove_listener()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await context.monitor.close()
            for further in context.terminal_markets.values():
                await further.close()
            await context.terminals.close()
            await context.binance.close()
            context.assistant.stop()
            context.analysis.shutdown()
            context.auth.close()
            context.database.dispose()
            lifecycle.info("api stopped", extra={"event": "api_stopped"})

    app = FastAPI(
        title="TECHI Agent Quant API",
        version=__version__,
        description="Phase 1: monitoring only. Trading execution is DISABLED.",
        lifespan=lifespan,
        # B6: FastAPI's own docs routes are never mounted (they would bypass the auth
        # dependency). With MAQ_API_ENABLE_DOCS=1 (loopback only; `serve --behind-proxy`
        # refuses it) session-protected equivalents are added below. The CSP is not relaxed.
        docs_url=None,
        openapi_url=None,
        redoc_url=None,
        # B1: every route passes the authorization gate (public list, sessions, CSRF).
        dependencies=[Depends(authorize)],
    )
    app.state.context = context
    factory_lifecycle.bind_database(
        context.database
    )  # lifecycle_state(version_id) for the EA bridge
    ea_service.register_lifecycle_hooks()  # EA assignments + qualified PAPER trade count
    from maq_api.research import native

    # F2: the reviewed EX5 allow-list native acceptance reads (unset = fail closed)
    native.configure_allowlist(app_settings.research_ex5_allowlist)
    app.state.settings = app_settings
    app.state.behind_proxy = behind_proxy
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(app_settings.cors_origins),  # empty by default: same-origin only
        allow_methods=["GET", "PUT", "POST"],
        allow_headers=["Content-Type", "X-CSRF-Token", "Idempotency-Key"],
        allow_credentials=False,
    )
    # A4 / UI-4: research uploads (base64 in JSON) are bounded before parsing; no other route is limited here.
    app.add_middleware(UploadSizeLimit, limits=research_routes.UPLOAD_ROUTE_LIMITS)
    # B3: Host allowlist and Origin check on every non-GET (ADR-0015 §4).
    app.add_middleware(
        HostOriginGuard,
        allowed_hosts=app_settings.allowed_hosts,
        allowed_origins=app_settings.allowed_origins(behind_proxy=behind_proxy),
    )

    @app.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        if request.method not in ("GET", "HEAD", "OPTIONS") and response.status_code < 400:
            note_write()  # AQ #38: the next display read shows the result of this write (never a stale view)
        for name, value in _SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        if request.url.path.startswith(f"{API_PREFIX}/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    # Request id + access log (R5-B3): inside the proxy-trust middleware, so the logged client
    # is the address it resolved, and outside everything else, so refusals are logged too.
    app.add_middleware(RequestContextMiddleware)

    # Outermost: X-Forwarded-* only from the exact trusted proxies (ADR-0015 §5, T-PROXY-01).
    if app_settings.trusted_proxies:
        from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

        app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=list(app_settings.trusted_proxies))

    @app.exception_handler(AuthError)
    async def refused(_: Request, error: AuthError) -> JSONResponse:
        headers = {"Retry-After": str(error.retry_after)} if error.retry_after else None
        return JSONResponse({"error": error.code}, error.status, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, error: RequestValidationError) -> JSONResponse:
        # 422 bodies never echo the submitted input (SECURITY_AND_RISK §5.3).
        errors = [
            {"loc": list(e.get("loc", ())), "msg": str(e.get("msg", "")), "type": e.get("type")}
            for e in error.errors()
        ]
        return JSONResponse({"error": "invalid_request", "detail": errors}, 422)

    @app.exception_handler(PoolTimeout)
    async def database_busy(_: Request, error: PoolTimeout) -> JSONResponse:
        # AQ #16: no pooled connection within db_pool_timeout. The request fails cleanly and
        # releases everything it held; the client retries (never a hung request or a restart).
        log.warning("database pool busy: request refused with 503", extra={"event": "db_pool_busy"})
        return JSONResponse({"error": "database_busy", "message": "The database is busy; retry shortly."},
                            503, headers={"Retry-After": "2"})  # fmt: skip

    @app.exception_handler(DisplayBusy)
    async def display_busy(_: Request, error: DisplayBusy) -> JSONResponse:
        # AQ #38: every heavy display slot stayed taken; nothing was computed and nothing is held. The client retries.
        log.warning("heavy display read refused with 503", extra={"event": "display_busy"})
        return JSONResponse({"error": "display_busy", "message": "The server is computing other views; retry shortly."},
                            503, headers={"Retry-After": str(DisplayBusy.retry_after)})  # fmt: skip

    @app.exception_handler(Exception)
    async def unexpected(_: Request, error: Exception) -> JSONResponse:
        # Never leak a traceback, a path or a connection string to the browser. The exception
        # class is shown only in development (CLOUD_SECURITY §2.7, T-WEB-06).
        log.exception("unhandled API error")
        body: dict[str, str] = {"error": "internal_error"}
        if app_settings.development:
            body["detail"] = type(error).__name__
        return JSONResponse(body, 500)

    @app.get(f"{API_PREFIX}/livez", include_in_schema=False)
    async def livez() -> dict[str, str]:
        """Liveness only: exactly {"status": "ok"}, no detail (B2, T-LIVE-01)."""
        return {"status": "ok"}

    if app_settings.enable_docs:
        _mount_docs(app)

    for router in (
        auth.router,
        system.router,
        backup_status.router,
        host_health.router,
        ai_diagnostics.router,
        market_context.router,
        control_state.router,
        analysis.router,
        trading.router,
        crypto.router,
        settings.router,
        operator.router,
        config_center.router,
        ai_config.router,
        mt5_accounts.router,
        factory.router,
        strategy_router.router,
        ea.router,
        scheduler.router,
        fusion2.router,
        scalping.router,
        assistant.router,
        research_evidence.router,
        research.router,
        research_learning.router,
        research_data.router,
        terminals_routes.router,
    ):
        _release_connection_before_serialization(router)
        app.include_router(router, prefix=API_PREFIX)

    if app_settings.static_dir is not None:
        _serve_dashboard(app, app_settings.static_dir)
    return app


def _mount_docs(app: FastAPI) -> None:
    """OpenAPI and Swagger UI as ordinary routes, so they pass the auth dependency."""
    from fastapi.openapi.docs import get_swagger_ui_html

    @app.get(f"{API_PREFIX}/openapi.json", include_in_schema=False)
    async def openapi() -> JSONResponse:
        return JSONResponse(app.openapi())

    @app.get(f"{API_PREFIX}/docs", include_in_schema=False)
    async def docs() -> Response:
        return get_swagger_ui_html(openapi_url=f"{API_PREFIX}/openapi.json", title="TECHI API")


async def _schedule_loop(context: AppContext, seconds: int = 20) -> None:
    """Scheduled real analysis (ADR-0018 Amendment 3): off unless the operator enabled it."""
    while True:
        try:
            await context.scheduler.tick()
        except Exception as error:
            log.exception("scheduled analysis tick failed")
            context.scheduler.record_failure(error)
        await asyncio.sleep(seconds)


async def _strategy_loop(context: AppContext, seconds: int = 60) -> None:
    """Crypto plan phase 2: idle unless the Binance feed runs and the profile enables it."""
    while True:
        try:
            await context.strategy.tick()
        except Exception:
            log.exception("crypto strategy tick failed")
        await asyncio.sleep(seconds)


async def _repeat(job: Callable[[], object], seconds: int) -> None:
    while True:
        try:
            await asyncio.to_thread(job)
        except Exception:
            log.exception("background job failed")
        await asyncio.sleep(seconds)


#: Cache policy of the dashboard files (P1 component deployment). index.html, the SPA fallback and every un-hashed
#: file (sw.js, manifest.json, icons) are revalidated on every load, so a new dashboard release is picked up by the
#: next navigation; Vite's ``assets/`` files carry a content hash in their name and never change.
DASHBOARD_REVALIDATE = "no-cache"
DASHBOARD_IMMUTABLE = "public, max-age=31536000, immutable"


def _serve_dashboard(app: FastAPI, root: Path) -> None:
    """Serve the built dashboard (``dashboard/dist``) with SPA fallback to index.html.

    The root is resolved on every request, not once at start-up: on the VM ``dashboard/dist`` may be a symlink that
    ``techi-deploy dashboard`` switches atomically to another release directory (compose.onprem.dashboard.yaml), and
    the next request must serve the new release without an API restart. A request resolves it once, so every file of
    one answer comes from one release."""

    # P1-07: HEAD on the dashboard's paths answers like GET without a body (monitors and proxies probe with HEAD; it
    # was 405). API paths keep their earlier answer to HEAD: 405 (the API routes are GET only).
    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def spa(path: str, request: Request) -> Response:
        if path.startswith("api/"):
            if request.method == "HEAD":
                raise HTTPException(405, detail="Method Not Allowed", headers={"Allow": "GET"})
            return JSONResponse({"error": "not_found"}, 404)
        base = root.resolve()
        candidate = (base / path).resolve()
        with contextlib.suppress(ValueError):
            candidate.relative_to(base)  # no path traversal out of dist/
            if candidate.is_file():
                hashed = candidate.is_relative_to(base / "assets")
                cache = DASHBOARD_IMMUTABLE if hashed else DASHBOARD_REVALIDATE
                return FileResponse(candidate, headers={"Cache-Control": cache})
        return FileResponse(base / "index.html", headers={"Cache-Control": DASHBOARD_REVALIDATE})
