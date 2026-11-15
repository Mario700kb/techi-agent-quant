"""Request dependencies, including the global authorization gate (ADR-0015 §1, §3, §7).

``authorize`` runs for **every** route (it is an application-level dependency):

* non-``/api/`` paths (the built SPA's static files) are public (D-24);
* ``PUBLIC_ROUTES`` are public; ``ENROLMENT_ROUTES`` accept an enrolment-only or full session;
* every other ``/api/`` route needs a full (password + TOTP) session and a classified
  permission; an unclassified route is refused (fail closed);
* every non-GET needs ``X-CSRF-Token`` = HMAC(session_key, session token). The Origin check
  runs earlier, in ``HostOriginGuard``.
* until an operator exists every protected route answers ``401 auth_not_configured``.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from maq_api.context import AppContext
from maq_api.permissions import ENROLMENT_ROUTES, PUBLIC_ROUTES, permission_for
from maq_api.security.auth import COOKIE, AuthError

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def get_context(request: Request) -> AppContext:
    context: AppContext = request.app.state.context
    return context


def get_session(context: Annotated[AppContext, Depends(get_context)]) -> Iterator[Session]:
    with context.database.session() as session:
        yield session


def client_ip(request: Request) -> str | None:
    """The TCP peer, or the client named by a *trusted* proxy (``ProxyHeadersMiddleware``)."""
    return request.client.host if request.client else None


def _templates(app: Any) -> dict[tuple[str, Any], str]:
    """(method, endpoint) -> full path template, walking nested routers (FastAPI >= 0.16x)."""
    found: dict[tuple[str, Any], str] = {}

    def walk(routes: Any) -> None:
        for route in routes:
            nested = getattr(route, "effective_candidates", None)
            if callable(nested):
                walk(nested())
                continue
            endpoint = getattr(route, "endpoint", None)
            for method in getattr(route, "methods", None) or ():
                found[(method, endpoint)] = route.path

    walk(app.routes)
    return found


def route_template(request: Request) -> str | None:
    route = request.scope.get("route")
    endpoint = getattr(route, "endpoint", None)
    if endpoint is None:
        return None
    method = "GET" if request.method == "HEAD" else request.method
    cache: dict[tuple[str, Any], str] | None = getattr(request.app.state, "route_templates", None)
    if cache is None or (method, endpoint) not in cache:  # routes may be added after start-up
        cache = _templates(request.app)
        request.app.state.route_templates = cache
    return cache.get((method, endpoint))


def authorize(request: Request) -> None:
    if not request.url.path.startswith("/api/"):
        return  # the built SPA's static files (D-24)
    path = route_template(request)
    if path is None:
        raise AuthError(403, "route_not_classified")  # cannot tell which route: fail closed
    if not path.startswith("/api/"):
        return  # the SPA catch-all answers 404 for unknown api/ paths itself
    method = "GET" if request.method == "HEAD" else request.method
    key = (method, path)
    if key in PUBLIC_ROUTES or method == "OPTIONS":
        return
    enrolment = key in ENROLMENT_ROUTES
    if not enrolment and permission_for(method, path) is None:
        raise AuthError(403, "route_not_classified")
    context: AppContext = request.app.state.context
    token = request.cookies.get(COOKIE)
    with context.database.session() as db:
        if not context.auth.configured(db):
            raise AuthError(401, "auth_not_configured")
        row = context.auth.resolve(
            db, token, stages=("enrolment", "full") if enrolment else ("full",)
        )
        if row is None or token is None:
            raise AuthError(401, "authentication_required")
        if method not in SAFE_METHODS and not context.auth.csrf_ok(
            token, request.headers.get("x-csrf-token")
        ):
            raise AuthError(403, "csrf_failed")
        request.state.session_id = row.id
        request.state.operator_id = row.operator_id
        request.state.stage = row.stage


Ctx = Annotated[AppContext, Depends(get_context)]
Db = Annotated[Session, Depends(get_session)]
