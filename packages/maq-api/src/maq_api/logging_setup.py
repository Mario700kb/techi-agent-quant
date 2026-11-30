"""Structured logging for the api (R5-B3).

``MAQ_LOG_FORMAT=json`` (the cloud overlay sets it) writes one JSON object per line to stderr:

``ts``          UTC, ISO 8601 with milliseconds and ``Z``
``level``       ``DEBUG`` … ``CRITICAL``
``component``   the logger name (``maq_api.access``, ``maq_api.lifecycle``, ``uvicorn.error``, …)
``message``     the redacted message
``request_id``  the id of the request being handled (also sent as ``X-Request-ID``)
``error``       for exceptions: ``type``, redacted ``message`` and redacted ``traceback``
other fields    anything passed in ``extra=``; key-based redaction (``maq_api.redaction``)

``MAQ_LOG_FORMAT=text`` (default) is a readable one-line format for local work, with the same
redaction. ``MAQ_LOG_LEVEL`` sets the level (default ``INFO``).

Redaction is a safety net, not a licence: code must not log secrets. It removes passwords in
URLs, ``Bearer``/API-key looking values, ``key=value`` pairs whose key names a secret,
``Cookie``/``Set-Cookie``/``Authorization`` header lines, age secret keys and ``otpauth://``
URIs. The access log records method, **path without the query string**, status, duration and
client address; request and response bodies and headers are never logged.
"""

from __future__ import annotations

import json
import logging
import logging.config
import re
import time
import traceback
import uuid
from collections.abc import Mapping
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from maq_api.redaction import redact

REDACTED = "[redacted]"
request_id_var: ContextVar[str | None] = ContextVar("maq_request_id", default=None)
# AQ #16 pool observability: the route template of the current request (never the query string)
request_path_var: ContextVar[str | None] = ContextVar("maq_request_path", default=None)

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # scheme://user:password@host -> scheme://user:[redacted]@host
    (re.compile(r"(?P<head>\b[a-z][a-z0-9+.\-]*://[^\s/:@]*:)[^\s/@]+@", re.I),
     rf"\g<head>{REDACTED}@"),
    (re.compile(r"(?i)\b(authorization|proxy-authorization|cookie|set-cookie)\s*:\s*[^\r\n]+"),
     rf"\1: {REDACTED}"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=\-]{8,}"), f"Bearer {REDACTED}"),
    (re.compile(r"\b(sk-[A-Za-z0-9_\-]{16,}|nvapi-[A-Za-z0-9_\-]{16,})"), REDACTED),
    (re.compile(r"AGE-SECRET-KEY-1[0-9A-Z]+"), REDACTED),
    (re.compile(r"(?i)otpauth://\S+"), f"otpauth://{REDACTED}"),
    # password=..., "token": "...", api_key: ..., session_key=..., csrf_token=...
    (re.compile(
        r"(?i)(?P<key>[\"']?\b[\w\-]*(?:password|passwd|pwd|secret|token|api[_\-]?key|"
        r"access[_\-]?key|session[_\-]?key|private[_\-]?key|kek)\b[\"']?\s*[=:]\s*)"
        r"(?P<value>\"[^\"]*\"|'[^']*'|[^\s&,;\"']+)"),
     rf"\g<key>{REDACTED}"),
)  # fmt: skip

_RECORD_FIELDS = frozenset(vars(logging.makeLogRecord({})).keys()) | {"message", "asctime"}


def redact_text(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _extra_fields(record: logging.LogRecord) -> dict[str, Any]:
    extra = {k: v for k, v in vars(record).items() if k not in _RECORD_FIELDS and k[0] != "_"}
    cleaned = redact(extra)
    out: dict[str, Any] = {}
    for key, value in cleaned.items():
        out[key] = redact_text(value) if isinstance(value, str) else value
    return out


def _error(record: logging.LogRecord) -> dict[str, Any] | None:
    if not record.exc_info or record.exc_info[0] is None:
        return None
    kind, value, tb = record.exc_info
    text = "".join(traceback.format_exception(kind, value, tb))
    return {"type": kind.__name__, "message": redact_text(str(value))[:2000],
            "traceback": redact_text(text)[-8000:]}  # fmt: skip


def _timestamp(record: logging.LogRecord) -> str:
    moment = datetime.fromtimestamp(record.created, UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        body: dict[str, Any] = {
            "ts": _timestamp(record),
            "level": record.levelname,
            "component": record.name,
            "message": redact_text(record.getMessage()),
        }
        request_id = getattr(record, "request_id", None) or request_id_var.get()
        if request_id:
            body["request_id"] = request_id
        extra = _extra_fields(record)
        extra.pop("request_id", None)
        body.update({k: v for k, v in extra.items() if k not in body})
        error = _error(record)
        if error:
            body["error"] = error
        return json.dumps(body, default=str, ensure_ascii=False)


class TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        request_id = request_id_var.get()
        rid = f" [{request_id}]" if request_id else ""
        extra = _extra_fields(record)
        fields = "".join(f" {k}={v}" for k, v in extra.items() if k != "request_id")
        line = (f"{_timestamp(record)} {record.levelname:<8} {record.name}{rid}: "
                f"{redact_text(record.getMessage())}{fields}")  # fmt: skip
        error = _error(record)
        if error:
            line += "\n" + error["traceback"].rstrip()
        return line


def log_format(env: Mapping[str, str]) -> str:
    value = (env.get("MAQ_LOG_FORMAT") or "text").strip().lower()
    return "json" if value == "json" else "text"


def log_level(env: Mapping[str, str]) -> str:
    value = (env.get("MAQ_LOG_LEVEL") or "INFO").strip().upper()
    return value if value in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL") else "INFO"


def logging_config(fmt: str = "text", level: str = "INFO") -> dict[str, Any]:
    """A ``dictConfig`` for the whole process, also handed to ``uvicorn.run(log_config=…)``.

    uvicorn's own access logger is silenced: it would print the query string. The api's
    ``RequestContextMiddleware`` writes the access log instead.
    """
    formatter = "maq_api.logging_setup.JsonFormatter" if fmt == "json" else (
        "maq_api.logging_setup.TextFormatter")  # fmt: skip
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {"maq": {"()": formatter}},
        "handlers": {
            "stderr": {
                "class": "logging.StreamHandler",
                "formatter": "maq",
                "stream": "ext://sys.stderr",
            }
        },
        "root": {"handlers": ["stderr"], "level": level},
        "loggers": {
            "uvicorn": {"handlers": [], "propagate": True, "level": level},
            "uvicorn.error": {"handlers": [], "propagate": True, "level": level},
            "uvicorn.access": {"handlers": [], "propagate": False, "level": "CRITICAL"},
            "httpx": {"level": "WARNING"},
            "httpcore": {"level": "WARNING"},
        },
    }


def configure(env: Mapping[str, str]) -> dict[str, Any]:
    config = logging_config(log_format(env), log_level(env))
    logging.config.dictConfig(config)
    return config


_REQUEST_ID = re.compile(r"^[A-Za-z0-9._\-]{8,64}$")
access_log = logging.getLogger("maq_api.access")
QUIET_PATHS = frozenset({"/api/v1/livez"})  # Docker polls it every 15 s: DEBUG only


class RequestContextMiddleware:
    """A request id per request (``X-Request-ID``) and one access-log line per response.

    The id is always generated here: a client-supplied ``X-Request-ID`` is recorded as
    ``upstream_request_id`` only when it has a safe shape, never adopted (a client must not be
    able to make its requests share an id with someone else's).
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = uuid.uuid4().hex[:16]
        token = request_id_var.set(request_id)
        path_token = request_path_var.set(str(scope.get("path", ""))[:120])
        start = time.perf_counter()
        status = {"code": 500}

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode()))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            path = str(scope.get("path", ""))
            fields: dict[str, Any] = {
                "method": scope.get("method"), "path": path, "status": status["code"],
                "duration_ms": round((time.perf_counter() - start) * 1000, 1),
                "client": (scope.get("client") or (None,))[0],
            }  # fmt: skip
            upstream = _header(scope, b"x-request-id")
            if upstream and _REQUEST_ID.match(upstream):
                fields["upstream_request_id"] = upstream
            level = logging.DEBUG if path in QUIET_PATHS and status["code"] < 400 else logging.INFO
            access_log.log(level, "%s %s %s", fields["method"], path, status["code"], extra=fields)
            request_id_var.reset(token)
            request_path_var.reset(path_token)


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", ()):
        if key.lower() == name:
            return str(value.decode("latin-1"))
    return None
