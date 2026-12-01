"""Per-provider compact context and malformed-answer diagnostics (A7, 2026-12-01). Synthetic answers only.

Production evidence: under global compact context GPT returned 5/16 unparseable answers while Claude, Gemini and
DeepSeek stayed valid; the operator's target is compact for Claude, Gemini and DeepSeek, GPT standard.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maq_api.services import ai_context, api_agents, response_diagnostics
from maq_api.services.ai_context import RequestFormat
from maq_api.settings import SettingsError, parse_compact_providers

TARGET = frozenset({"claude", "gemini", "deepseek"})


# ---------------------------------------------------------------------------- configuration
def test_per_provider_overrides_the_global_switch_and_unset_keeps_it() -> None:
    fmt = RequestFormat(compact_context=False, prompt_cache=False, compact_providers=TARGET)
    assert [fmt.for_agent(a).compact_context for a in ("claude", "gemini", "deepseek", "gpt")] == [
        True,
        True,
        True,
        False,
    ]
    assert fmt.label == {"context": "per_provider", "prompt_cache": False,
                         "compact_providers": ["claude", "deepseek", "gemini"]}  # fmt: skip
    legacy = RequestFormat(compact_context=True)
    assert all(
        legacy.for_agent(a).compact_context for a in ("gpt", "claude")
    )  # the earlier global behaviour
    assert legacy.label == {"context": "compact", "prompt_cache": False}
    assert ai_context.STANDARD.for_agent("gpt") == ai_context.STANDARD


def test_the_setting_parses_and_refuses_unknown_agents() -> None:
    assert parse_compact_providers("claude, Gemini,deepseek") == TARGET
    assert parse_compact_providers(None) is None and parse_compact_providers("  ") is None
    with pytest.raises(SettingsError, match="unknown agent"):
        parse_compact_providers("claude,grok")


def test_gpt_keeps_the_byte_identical_standard_request() -> None:
    schema = {"type": "object", "properties": {"action": {"type": "string"}}}
    snapshot = {
        "symbol": "XAUUSD",
        "rates": [{"time": 1, "close": 2650.1}, {"time": 2, "close": 2651.2}],
    }
    fmt = RequestFormat(compact_providers=TARGET)
    gpt_system, gpt_prompt = ai_context.build("SYSTEM", schema, fmt.for_agent("gpt"))
    assert gpt_system == "SYSTEM" and gpt_prompt(snapshot) == ai_context.live_user_message(
        snapshot, schema
    )
    claude_system, claude_prompt = ai_context.build("SYSTEM", schema, fmt.for_agent("claude"))
    assert claude_system != "SYSTEM" and "columns" in claude_prompt(snapshot)


# ---------------------------------------------------------------------------- diagnostics
SECRET = "sk-live-" + "A1b2C3d4E5f6G7h8I9j0"


@pytest.mark.parametrize(
    "text",
    [
        '{"model":"gpt","action":"HOLD","entry":{"price":2650.45},"risk":{"stop_loss_pips":509,"take_profit',  # cut
        'Here is my analysis:\n```json\n{"action":"HOLD","confidence":0.42\n```\nThanks',  # prose + fence, unclosed
        '{"action":"HOLD" "confidence":0.42} trailing {"second":1}',  # missing comma, two objects
        f'{{"action":"HOLD","note":"key {SECRET} mail ops@example.com acct 51234567","entry":2650.45,,}}',
    ],
)
def test_diagnostics_keep_the_shape_never_the_numbers_or_secrets(text: str) -> None:
    try:
        api_agents_parse(text)
    except ValueError as error:
        entry = response_diagnostics.describe(text=text, error=error, provider="openai", model="gpt-6-luna",
                                              finish_reason="stop", tokens_out=812)  # fmt: skip
    else:  # pragma: no cover - every case is malformed
        raise AssertionError("parsed")
    flat = repr(entry)
    for leaked in ("2650", "509", "51234567", "0.42", SECRET, "ops@example.com"):
        assert leaked not in flat, leaked
    assert entry["provider"] == "openai" and entry["model"] == "gpt-6-luna"
    assert (
        entry["response_chars"] == len(text)
        and entry["finish_reason"] == "stop"
        and entry["tokens_out"] == 812
    )
    assert set(entry["shape"]) >= {
        "brace_balance",
        "code_fence",
        "top_level_objects",
        "text_before_json",
    }
    assert len(flat) < 1500


def api_agents_parse(text: str) -> dict[str, Any]:
    from agents.json_utils import extract_json_object

    return extract_json_object(text)


def test_an_unparseable_answer_raises_a_sanitized_error_keeps_usage_and_diagnostics() -> None:
    account = api_agents.ResolvedAccount(id="acc-1", provider="gpt", model="gpt-6-luna", key="x",
                                         timeout_seconds=30)  # fmt: skip
    text = '{"action":"HOLD","entry":{"price":2650.45},"risk":{"stop_loss_pips":509'
    agent = api_agents.ApiSignalAgent(
        name="gpt", account=account, provider_label="OpenAI API",
        complete=lambda system, prompt: api_agents.ApiCall(text, "gpt-6-luna", {"prompt_tokens": 4164,
                                                           "completion_tokens": 868}, {"finish_reason": "stop"}),
        system_prompt="SYSTEM", prompt_for=lambda snapshot: "PROMPT", parse=api_agents_parse,
    )  # fmt: skip
    with pytest.raises(api_agents.MalformedResponseError) as raised:
        agent.generate_signal({})
    assert "2650" not in str(raised.value) and "Snippet" not in str(raised.value)
    assert raised.value.usage == {
        "prompt_tokens": 4164,
        "completion_tokens": 868,
    }  # billed: kept for the cost
    assert agent.last_diagnostics is not None and agent.last_diagnostics["tokens_out"] == 868


def test_the_ring_is_bounded_in_size_and_age(monkeypatch: pytest.MonkeyPatch) -> None:
    class Row:
        def __init__(self) -> None:
            self.value: dict[str, Any] = {}
            self.updated_at: datetime | None = None

    store: dict[str, Any] = {}

    class FakeSession:
        def get(self, model: Any, key: str) -> Any:
            return store.get(key)

        def add(self, row: Any) -> None:
            store[row.key] = row

    session: Any = FakeSession()
    now = datetime(2026, 12, 1, tzinfo=UTC)
    old = {"at": (now - timedelta(days=31)).isoformat(timespec="seconds"), "provider": "gpt"}
    response_diagnostics.remember(session, old, now=now - timedelta(days=31))
    for i in range(response_diagnostics.MAX_ENTRIES + 5):
        response_diagnostics.remember(
            session, {"at": now.isoformat(timespec="seconds"), "n": i}, now=now
        )
    entries = response_diagnostics.recent(session)["entries"]
    assert len(entries) == response_diagnostics.MAX_ENTRIES
    assert all(e.get("provider") != "gpt" for e in entries)  # the 31-day-old entry is gone
    assert entries[0]["n"] == response_diagnostics.MAX_ENTRIES + 4  # newest first
