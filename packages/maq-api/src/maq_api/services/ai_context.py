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
    """``compact_providers`` (2026-12-01): when set, compact context applies to exactly these agents and
    ``compact_context`` is ignored; when None (the default, and the earlier behaviour) ``compact_context`` applies
    to every agent. GPT stays standard in the operator's target configuration (its answers broke under compact)."""

    compact_context: bool = False
    prompt_cache: bool = False
    compact_providers: frozenset[str] | None = None

    def for_agent(self, agent: str) -> RequestFormat:
        """The effective format of one agent's requests."""
        if self.compact_providers is None:
            return RequestFormat(self.compact_context, self.prompt_cache)
        return RequestFormat(agent in self.compact_providers, self.prompt_cache)

    @property
    def label(self) -> dict[str, Any]:
        out: dict[str, Any] = {"context": "compact" if self.compact_context else "standard",
                               "prompt_cache": self.prompt_cache}  # fmt: skip
        if self.compact_providers is not None:
            out["context"] = "per_provider"
            out["compact_providers"] = sorted(self.compact_providers)
        return out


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


TABLE_KEYS: Final = frozenset({"columns", "rows"})
INDEXED_TABLE_KEYS: Final = frozenset({"index", "columns", "rows"})


def _uniform(records: Sequence[Any]) -> list[str] | None:
    """The shared (sorted) keys of two or more non-empty records, or None."""
    if len(records) < 2 or not all(isinstance(r, dict) and r for r in records):
        return None
    keys = sorted(records[0])
    if any(sorted(r) != keys for r in records) or set(keys) in (TABLE_KEYS, INDEXED_TABLE_KEYS):
        return None
    return keys


def columnar_deep(value: Any) -> Any:
    """v03.9.9 (H5): records as tables, at any depth: a list of two or more records with the same keys becomes
    ``{"columns": [...], "rows": [[...], ...]}`` and a mapping of three or more such records becomes
    ``{"index": [...], "columns": [...], "rows": [[...], ...]}``. Lossless: ``expand_deep`` restores the same data
    (no value dropped, rounded or changed; key order inside a record is not data)."""
    if isinstance(value, Mapping):
        inner = {k: columnar_deep(v) for k, v in value.items()}
        keys = _uniform(list(inner.values())) if len(inner) >= 3 else None
        if keys is not None:
            return {"index": list(inner), "columns": keys, "rows": [[r[c] for c in keys] for r in inner.values()]}
        return inner
    if isinstance(value, list):
        items = [columnar_deep(v) for v in value]
        keys = _uniform(items)
        if keys is not None:
            return {"columns": keys, "rows": [[r[c] for c in keys] for r in items]}
        return items
    return value


def expand_deep(value: Any) -> Any:
    """The inverse of ``columnar_deep``."""
    if isinstance(value, Mapping):
        if set(value) == INDEXED_TABLE_KEYS:
            return {k: dict(zip(value["columns"], (expand_deep(c) for c in row), strict=True))
                    for k, row in zip(value["index"], value["rows"], strict=True)}  # fmt: skip
        if set(value) == TABLE_KEYS and isinstance(value["rows"], list):
            return [dict(zip(value["columns"], (expand_deep(c) for c in row), strict=True)) for row in value["rows"]]
        return {k: expand_deep(v) for k, v in value.items()}
    if isinstance(value, list):
        return [expand_deep(v) for v in value]
    return value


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
