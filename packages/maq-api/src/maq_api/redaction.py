"""Keep secrets, prompts and private account details out of stored and served JSON.

Applied to every payload before it is written to the dashboard database and
again before API responses that carry free-form JSON. It is a safety net, not a
licence: code should not put secrets into payloads in the first place.
"""

from __future__ import annotations

import json
import re
from typing import Any

REDACTED = "[redacted]"

# Keys whose values are never stored or served (case-insensitive substring match).
_SECRET_KEYS = re.compile(
    r"(api[_-]?key|secret|password|passwd|token|authorization|bearer|credential|private[_-]?key)",
    re.IGNORECASE,
)
# Agent prompts can be large and reveal the strategy; they stay in logs/agent_outputs.
_PROMPT_KEYS = frozenset({"prompt", "system_prompt", "last_prompt", "messages"})
# Values that look like credentials wherever they appear.
_SECRET_VALUES = re.compile(
    r"(sk-[A-Za-z0-9_\-]{16,}|nvapi-[A-Za-z0-9_\-]{16,}|AIza[A-Za-z0-9_\-]{20,}"
    r"|Bearer\s+[A-Za-z0-9._\-]{12,})"
)
_ACCOUNT_KEYS = frozenset({"login", "account_login", "account_number"})

MAX_STRING = 4_000
MAX_ITEMS = 500
MAX_DEPTH = 12


def mask_login(login: object) -> str | None:
    """``12345678`` -> ``****678``; the full account number is never served."""
    if login is None or login == "":
        return None
    text = str(login)
    return "*" * max(len(text) - 3, 1) + text[-3:]


def redact(value: Any, *, depth: int = 0) -> Any:
    """A JSON-safe copy of ``value`` with secrets, prompts and long blobs removed."""
    if depth > MAX_DEPTH:
        return "[truncated: too deep]"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= MAX_ITEMS:
                out["_truncated"] = f"{len(value) - MAX_ITEMS} more keys"
                break
            name = str(key)
            lowered = name.lower()
            if _SECRET_KEYS.search(name) and not lowered.endswith(("_env", "_configured")):
                out[name] = REDACTED
            elif lowered in _PROMPT_KEYS:
                out[name] = "[omitted: prompt]"
            elif lowered in _ACCOUNT_KEYS:
                out[name] = mask_login(item)
            else:
                out[name] = redact(item, depth=depth + 1)
        return out
    if isinstance(value, list | tuple):
        items = [redact(item, depth=depth + 1) for item in list(value)[:MAX_ITEMS]]
        if len(value) > MAX_ITEMS:
            items.append(f"[truncated: {len(value) - MAX_ITEMS} more items]")
        return items
    if isinstance(value, str):
        text = _SECRET_VALUES.sub(REDACTED, value)
        if len(text) > MAX_STRING:
            return text[:MAX_STRING] + "...[truncated]"
        return text
    if value is None or isinstance(value, bool | int | float):
        if isinstance(value, float) and value != value:  # NaN is not JSON
            return None
        return value
    return redact(str(value), depth=depth + 1)


def json_size(value: Any) -> int:
    return len(json.dumps(value, default=str))
