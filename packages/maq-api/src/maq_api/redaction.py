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
# Token COUNTS (``reasoning_tokens``, ``prompt_tokens``, ``tokens_out``…) are usage numbers, not
# credentials: a number under such a key is kept; any string under it is still redacted.
_TOKEN_COUNT_KEY = re.compile(
    r"^((\w+_)?tokens(_(count|in|out|total))?|(\w+_)?token_count)$", re.IGNORECASE
)

MAX_STRING = 4_000
MAX_ITEMS = 500
MAX_DEPTH = 12


def mask_login(login: object) -> str | None:
    """``12345678`` -> ``****678``; the full account number is never served."""
    if login is None or login == "":
        return None
    text = str(login)
    return "*" * max(len(text) - 3, 1) + text[-3:]


_ACCOUNT_NUMBER = re.compile(r"(?<![\d.:])\d{5,12}(?![\d.:])")


def mask_account_numbers(text: str) -> str:
    """Mask every account-number-like run of 5-12 digits in free text (MT5 journal lines quote the full login:
    ``'12345678': authorization on X failed``). Prices, times and short codes are kept."""
    return _ACCOUNT_NUMBER.sub(lambda m: mask_login(m.group()) or "", text)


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
            if (
                _TOKEN_COUNT_KEY.match(name)
                and isinstance(item, int | float)
                and not isinstance(item, bool)
            ):
                out[name] = item
            elif _SECRET_KEYS.search(name) and not lowered.endswith(("_env", "_configured")):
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
