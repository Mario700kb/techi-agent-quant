"""Host, Origin and proxy-trust enforcement (ADR-0015 §4-5; B3, B4; T-WEB-01/02, T-PROXY-01).

* An unknown or missing ``Host`` gets **400** (IPv6 literals handled, port ignored).
* Every request that is not GET/HEAD/OPTIONS needs an ``Origin`` in the allowlist; when the
  browser sends no ``Origin``, a ``Referer`` with an allowed origin is accepted. Otherwise
  **403**. This includes login (M5).
* ``X-Forwarded-*`` are honoured **only** when the TCP peer is one of the exact trusted proxy
  addresses (uvicorn's ``ProxyHeadersMiddleware``, applied here once; uvicorn's own default
  trust of 127.0.0.1 is switched off by ``maq-api serve``). Without a trusted proxy the client
  address is the TCP peer.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

from starlette.types import ASGIApp, Message, Receive, Scope, Send
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def host_of(header: str) -> str | None:
    """The host part of a ``Host`` header, lower-cased, without port or IPv6 brackets."""
    value = header.strip().lower()
    if not value or any(c in value for c in " /\\@"):
        return None
    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            return None
        rest = value[end + 1 :]
        if rest and not (rest.startswith(":") and rest[1:].isdigit()):
            return None
        return value[1:end]
    host, _, port = value.partition(":")
    if port and not port.isdigit():
        return None
    return host or None


def origin_of(url: str) -> str | None:
    """``scheme://host[:port]`` of an Origin or Referer value; None if it is not http(s)."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    host = parts.hostname
    rendered = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{rendered}{f':{port}' if port else ''}"


async def _reject(send: Send, status: int, error: str) -> None:
    body = json.dumps({"error": error}).encode()
    await send({
        "type": "http.response.start", "status": status,
        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                    (b"cache-control", b"no-store")],
    })  # fmt: skip
    await send({"type": "http.response.body", "body": body})


class HostOriginGuard:
    def __init__(self, app: ASGIApp, *, allowed_hosts: Iterable[str],
                 allowed_origins: Iterable[str]) -> None:  # fmt: skip
        self.app = app
        self.allowed_hosts = frozenset(h.lower() for h in allowed_hosts)
        self.allowed_origins = frozenset(allowed_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = _headers(scope)
        host = host_of(headers.get("host", ""))
        if host is None or host not in self.allowed_hosts:
            await _reject(send, 400, "invalid_host")
            return
        method = str(scope.get("method", "GET")).upper()
        if scope["type"] == "websocket" or method not in SAFE_METHODS:
            if not self.origin_allowed(headers):
                await _reject(send, 403, "origin_refused")
                return
        await self.app(scope, receive, send)

    def origin_allowed(self, headers: dict[str, str]) -> bool:
        origin = headers.get("origin")
        if origin is not None:
            return origin_of(origin) in self.allowed_origins  # "null" -> None -> refused
        referer = headers.get("referer")
        return referer is not None and origin_of(referer) in self.allowed_origins


def _headers(scope: Scope) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw_name, raw_value in scope.get("headers", ()):
        name = raw_name.decode("latin-1").lower()
        if name in out:  # a repeated Host/Origin is ambiguous: keep a value that fails checks
            out[name] = "\0"
        else:
            out[name] = raw_value.decode("latin-1")
    return out


def with_proxy_trust(app: Any, trusted_proxies: Iterable[str]) -> Any:
    """Honour X-Forwarded-* only from the exact trusted proxy addresses (never ``*``)."""
    trusted = [p for p in trusted_proxies if p and p != "*"]
    if not trusted:
        return app
    return ProxyHeadersMiddleware(app, trusted_hosts=trusted)


class UploadSizeLimit:
    """Refuse an oversized request body on the listed path prefixes BEFORE the application parses it (413).

    Checks ``Content-Length`` and also counts the streamed bytes (a chunked body cannot pass the limit). Other paths
    are untouched (no behaviour change for the rest of the API)."""

    def __init__(self, app: ASGIApp, *, limits: Iterable[tuple[str, int]]) -> None:
        self.app = app
        self.limits = tuple(limits)

    def _limit(self, path: str) -> int | None:
        for prefix, limit in self.limits:
            if path.startswith(prefix):
                return limit
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        limit = self._limit(str(scope.get("path", ""))) if scope["type"] == "http" else None
        if limit is None:
            await self.app(scope, receive, send)
            return
        declared = _headers(scope).get("content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > limit):
            await _reject(send, 413, "upload_too_large")
            return
        seen = 0
        started = False

        async def counted() -> Message:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    raise _TooLarge
            return message

        async def tracked(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, counted, tracked)
        except _TooLarge:
            if not started:
                await _reject(send, 413, "upload_too_large")


class _TooLarge(Exception):
    pass
