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
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from maq_api import __version__
from maq_api.context import AppContext
from maq_api.routes import analysis, operator, settings, system, trading
from maq_api.services.analysis import AgentFactory
from maq_api.services.market import BrokerFactory
from maq_api.settings import ApiSettings
from maq_core.safety import add_refusal_listener

log = logging.getLogger(__name__)

API_PREFIX = "/api/v1"
# Non-GET routes that exist on purpose. Anything else is a test failure.
# Non-GET routes that exist on purpose (none of them can reach a broker). Anything else is a
# test failure (tests/test_api_security.py).
ALLOWED_WRITE_ROUTES = frozenset(
    {
        ("PUT", f"{API_PREFIX}/settings/preferences"),
        ("PUT", f"{API_PREFIX}/settings/analysis"),
        ("POST", f"{API_PREFIX}/ingest"),
        ("POST", f"{API_PREFIX}/agents/probe"),
        ("POST", f"{API_PREFIX}/analysis/requests"),
        ("POST", f"{API_PREFIX}/analysis/requests/{{request_id}}/confirm"),
        ("POST", f"{API_PREFIX}/analysis/requests/{{request_id}}/discard"),
    }
)

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self'; frame-ancestors 'none'"
    ),
}


def create_app(
    app_settings: ApiSettings | None = None,
    *,
    broker_factory: BrokerFactory | None = None,
    gateway_transport: httpx.AsyncBaseTransport | None = None,
    agent_factory: AgentFactory | None = None,
) -> FastAPI:
    app_settings = app_settings or ApiSettings.from_env()
    context = AppContext.create(
        app_settings, broker_factory=broker_factory, gateway_transport=gateway_transport,
        agent_factory=agent_factory,
    )  # fmt: skip

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        context.startup()
        remove_listener = add_refusal_listener(context.record_refusal)
        tasks: list[asyncio.Task[None]] = []
        if app_settings.background_tasks:
            tasks.append(
                asyncio.create_task(_repeat(context.ingest, app_settings.ingest_poll_seconds))
            )
            tasks.append(asyncio.create_task(context.monitor.run_forever()))
        try:
            yield
        finally:
            remove_listener()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await context.monitor.close()
            context.analysis.shutdown()
            context.database.dispose()

    app = FastAPI(
        title="TECHI Agent Quant API",
        version=__version__,
        description="Phase 1: monitoring only. Trading execution is DISABLED.",
        lifespan=lifespan,
        docs_url=f"{API_PREFIX}/docs",
        openapi_url=f"{API_PREFIX}/openapi.json",
        redoc_url=None,
    )
    app.state.context = context
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(app_settings.cors_origins),
        allow_methods=["GET", "PUT", "POST"],
        allow_headers=["Content-Type"],
        allow_credentials=False,
    )

    @app.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        for name, value in _SECURITY_HEADERS.items():
            if name == "Content-Security-Policy" and request.url.path.startswith(
                f"{API_PREFIX}/docs"
            ):
                continue  # Swagger UI loads its assets from a CDN
            response.headers.setdefault(name, value)
        return response

    @app.exception_handler(Exception)
    async def unexpected(_: Request, error: Exception) -> JSONResponse:
        # Never leak a traceback, a path or a connection string to the browser.
        log.exception("unhandled API error")
        return JSONResponse({"error": "internal_error", "detail": type(error).__name__}, 500)

    for router in (
        system.router,
        analysis.router,
        trading.router,
        settings.router,
        operator.router,
    ):
        app.include_router(router, prefix=API_PREFIX)

    if app_settings.static_dir is not None:
        _serve_dashboard(app, app_settings.static_dir)
    return app


async def _repeat(job: Callable[[], object], seconds: int) -> None:
    while True:
        try:
            await asyncio.to_thread(job)
        except Exception:
            log.exception("background job failed")
        await asyncio.sleep(seconds)


def _serve_dashboard(app: FastAPI, root: Path) -> None:
    """Serve the built dashboard (``dashboard/dist``) with SPA fallback to index.html."""
    root = root.resolve()
    index = root / "index.html"

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> Response:
        if path.startswith("api/"):
            return JSONResponse({"error": "not_found"}, 404)
        candidate = (root / path).resolve()
        with contextlib.suppress(ValueError):
            candidate.relative_to(root)  # no path traversal out of dist/
            if candidate.is_file():
                return FileResponse(candidate)
        return FileResponse(index)
