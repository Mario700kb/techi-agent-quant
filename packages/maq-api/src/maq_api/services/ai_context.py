"""A7 request format of the live AI agents: standard (default) or two experimental options.

Both options are OFF by default (``MAQ_API_AI_COMPACT_CONTEXT``, ``MAQ_API_AI_PROMPT_CACHE``), and with
both off the requests are byte-identical to the shipped prompt builder (pinned by tests). Turning
one on is an operator decision (it changes what the providers receive):

* compact context: the same snapshot, every value kept, as compact JSON with bar series as columns
  (``expand`` restores the original exactly); the output schema moves into the system prompt;
* prompt cache: the system prompt (and, with compact context, the schema) is the stable prefix of
  every request. Claude gets an explicit ephemeral ``cache_control`` on that block; OpenAI, Gemini and
  DeepSeek cache identical prefixes automatically, so nothing else is sent. The cached prefix holds
  only static text (prompt + schema): never market data, an account, a key or a per-call value, and
  provider caches are scoped to the API key that wrote them.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

SERIES: Final = ("rates", "recent_m5")
SCHEMA_INTRO: Final = "\n\nReturn a JSON object that matches this schema exactly:\n"


@dataclass(frozen=True)
class RequestFormat:
    compact_context: bool = False
    prompt_cache: bool = False

    @property
    def label(self) -> dict[str, Any]:
        return {"context": "compact" if self.compact_context else "standard",
                "prompt_cache": self.prompt_cache}  # fmt: skip


STANDARD: Final = RequestFormat()


def live_user_message(snapshot: Mapping[str, Any], schema: Mapping[str, Any]) -> str:
    """Byte-identical to ``agents.prompt_builder.build_prompt`` (pinned by a test)."""
    return ("Market snapshot (JSON):\n" + json.dumps(snapshot, indent=2, sort_keys=True)
            + SCHEMA_INTRO + json.dumps(schema, indent=2, sort_keys=True) + "\n")  # fmt: skip


def _columnar(series: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    columns = list(series[0].keys()) if series else []
    return {"columns": columns, "rows": [[bar.get(c) for c in columns] for bar in series]}


def compact_snapshot(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(snapshot)
    for key in SERIES:
        series = out.get(key)
        if (isinstance(series, list) and series and all(isinstance(b, dict) for b in series)
                and all(list(b) == list(series[0]) for b in series)):  # fmt: skip
            out[key] = _columnar(series)
    return out


def expand(compact: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(compact)
    for key in SERIES:
        block = out.get(key)
        if isinstance(block, dict) and "columns" in block:
            out[key] = [dict(zip(block["columns"], row, strict=True)) for row in block["rows"]]
    return out


def compact_user_message(snapshot: Mapping[str, Any]) -> str:
    body = json.dumps(compact_snapshot(snapshot), separators=(",", ":"), sort_keys=True)
    return ("Market snapshot (compact JSON; bar series are columns: 'columns' names the fields of "
            "each row in 'rows', oldest first):\n" + body + "\n")  # fmt: skip


def cacheable_system(system_prompt: str, schema: Mapping[str, Any]) -> str:
    return (system_prompt.rstrip() + SCHEMA_INTRO
            + json.dumps(schema, separators=(",", ":"), sort_keys=True) + "\n")  # fmt: skip


def build(system_prompt: str, schema: Mapping[str, Any], fmt: RequestFormat = STANDARD
          ) -> tuple[str, Callable[[dict[str, Any]], str]]:  # fmt: skip
    """(system prompt, user-message builder) of one agent in this format."""
    if fmt.compact_context:
        return cacheable_system(system_prompt, schema), compact_user_message
    return system_prompt, lambda snapshot: live_user_message(snapshot, schema)
