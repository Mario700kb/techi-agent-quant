"""Bounded, sanitized diagnostics of malformed AI answers (A7, 2026-12-01).

When a provider answers but the text is not a parseable signal, the operator needs to see WHY (cut off, prose
around the JSON, a code fence, unbalanced braces, an invalid token at a position) without a paid test call. This
records only:

* provider, model, error type, the parser message (without the answer snippet), answer length in characters and
  lines, finish reason and output tokens;
* the answer's SHAPE: first and last non-space character, brace / bracket balance, code fences, how many top-level
  JSON objects, the JSON decoder's message and position;
* at most 80 characters around the decoder position, with every digit masked (no price level, stop, size, account
  number or timestamp survives) and credential-like tokens and e-mail addresses redacted.

Nothing else of the answer is kept: no market data and no protected-window evidence. Entries live in one bounded
ring (``dashboard_settings`` key ``ai_malformed_responses``: at most ``MAX_ENTRIES``, none older than
``MAX_AGE_DAYS``) that only an authenticated operator can read (``GET /ai-diagnostics/malformed``).
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy.orm import Session

KEY: Final = "ai_malformed_responses"
MAX_ENTRIES: Final = 200
MAX_AGE_DAYS: Final = 30
CONTEXT_CHARS: Final = 40
_SECRET = re.compile(
    r"(?i)\b(?:sk|pk|key|token|secret|bearer)[-_:=\s]*[A-Za-z0-9_\-]{8,}|[A-Za-z0-9_\-]{32,}"
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_DIGIT = re.compile(r"\d")


def sanitize(text: str) -> str:
    """Credential-like tokens and e-mails redacted, every digit masked, control characters escaped."""
    text = _SECRET.sub("[redacted]", text)
    text = _EMAIL.sub("[email]", text)
    text = _DIGIT.sub("#", text)
    return text.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")


def _top_level_objects(text: str) -> int:
    depth = count = 0
    in_string = escaped = False
    for ch in text:
        if in_string:
            escaped = (not escaped) and ch == "\\"
            if ch == '"' and not escaped:
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            count += depth == 0
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
    return count


def describe(*, text: str, error: BaseException, provider: str, model: str | None,
             finish_reason: str | None, tokens_out: int | None) -> dict[str, Any]:  # fmt: skip
    message = str(error).split(" Snippet:", 1)[0]
    stripped = text.strip()
    entry: dict[str, Any] = {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "provider": provider,
        "model": model,
        "error_type": type(error).__name__,
        "parser_error": sanitize(message)[:160],
        "response_chars": len(text),
        "response_lines": text.count("\n") + 1 if text else 0,
        "finish_reason": finish_reason,
        "tokens_out": tokens_out,
        "shape": {
            "first_char": sanitize(stripped[:1]),
            "last_char": sanitize(stripped[-1:]),
            "brace_balance": text.count("{") - text.count("}"),
            "bracket_balance": text.count("[") - text.count("]"),
            "code_fence": "```" in text,
            "top_level_objects": _top_level_objects(text),
            "text_before_json": bool(stripped) and not stripped.startswith(("{", "```")),
        },
    }
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidate = text[start : end + 1]
        try:
            json.loads(candidate)
        except json.JSONDecodeError as decode:
            low, high = max(decode.pos - CONTEXT_CHARS, 0), decode.pos + CONTEXT_CHARS
            entry["json_error"] = {"message": decode.msg, "position": decode.pos, "line": decode.lineno,
                                   "column": decode.colno, "context": sanitize(candidate[low:high])}  # fmt: skip
    return entry


def remember(session: Session, entry: dict[str, Any], *, now: datetime | None = None) -> None:
    """Append to the bounded ring (newest last); drops entries beyond MAX_ENTRIES or older than MAX_AGE_DAYS."""
    from maq_api.db.models import DashboardSetting

    now = now or datetime.now(UTC)
    row = session.get(DashboardSetting, KEY)
    entries = list((row.value or {}).get("entries", [])) if row is not None else []
    cutoff = (now - timedelta(days=MAX_AGE_DAYS)).isoformat(timespec="seconds")
    entries = [e for e in entries if str(e.get("at", "")) >= cutoff] + [entry]
    entries = entries[-MAX_ENTRIES:]
    if row is None:
        session.add(DashboardSetting(key=KEY, value={"entries": entries}, updated_at=now))
    else:
        row.value = {"entries": entries}
        row.updated_at = now


def recent(session: Session) -> dict[str, Any]:
    from maq_api.db.models import DashboardSetting

    row = session.get(DashboardSetting, KEY)
    entries = list((row.value or {}).get("entries", [])) if row is not None else []
    return {"entries": entries[::-1], "max_entries": MAX_ENTRIES, "max_age_days": MAX_AGE_DAYS}
