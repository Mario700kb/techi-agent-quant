"""Research agents that call a provider's API with a UI-managed key (ADR-0018, plan F3).

One adapter per provider, all with the Phase 2.5 rules: **one** request per call
(``max_retries=0``; httpx never retries), no tools, no repair call, no streaming loop. The
caller (``AnalysisService._call_once``) owns the overall timeout and records the result.

* Claude: the official ``anthropic`` SDK, Messages API. Default model ``claude-opus-5-5``
  (thinking is always on there; ``thinking`` and budgets are not sent). A ``refusal`` or
  ``max_tokens`` stop is an error, never a signal.
* GPT: the ``openai`` SDK, Chat Completions.
* Gemini: the REST ``generateContent`` method (key in the ``x-goog-api-key`` header).
* DeepSeek: the ``openai`` SDK against NVIDIA NIM (``nvapi-`` keys; ``config/deepseek_config.yaml``)
  or the official DeepSeek API (other keys).

The prompt is the legacy one (system prompt + snapshot + schema), the output goes through the
legacy JSON extraction and schema validation, so API and CLI agents produce the same signal.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

CLAUDE_MAX_TOKENS = 16_000
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


@dataclass
class ApiCall:
    text: str
    model: str
    usage: dict[str, int] | None


@dataclass(frozen=True)
class DeepSeekParams:
    base_url: str
    temperature: float | None
    top_p: float | None
    max_tokens: int | None
    thinking: bool


@dataclass(frozen=True)
class ResolvedAccount:
    """An enabled AI account with its key, opened for one analysis run (never persisted)."""

    id: str
    provider: str
    model: str
    timeout_seconds: int
    key: str

    def __repr__(self) -> str:  # never print the key
        return f"ResolvedAccount(id={self.id!r}, provider={self.provider!r}, model={self.model!r})"


Complete = Callable[[str, str], ApiCall]  # (system prompt, user prompt) -> one call


class ProviderOutputError(RuntimeError):
    """The provider answered, but not with a usable signal (refusal, cut-off, empty)."""


def _usage(prompt: Any, completion: Any) -> dict[str, int]:
    return {"prompt_tokens": int(prompt or 0), "completion_tokens": int(completion or 0)}


def claude_completion(key: str, model: str, timeout: float) -> Complete:
    import anthropic

    client = anthropic.Anthropic(api_key=key, max_retries=0, timeout=timeout)

    def complete(system: str, prompt: str) -> ApiCall:
        response = client.messages.create(
            model=model, max_tokens=CLAUDE_MAX_TOKENS, system=system,
            messages=[{"role": "user", "content": prompt}],
        )  # fmt: skip
        if response.stop_reason == "refusal":
            raise ProviderOutputError("the model declined the request (stop_reason: refusal)")
        if response.stop_reason == "max_tokens":
            raise ProviderOutputError(f"the answer was cut off at {CLAUDE_MAX_TOKENS} tokens")
        text = "".join(block.text for block in response.content if block.type == "text")
        usage = _usage(response.usage.input_tokens, response.usage.output_tokens)
        return ApiCall(text, response.model, usage)

    return complete


def openai_completion(key: str, model: str, timeout: float, *, base_url: str | None = None,
                      extra: dict[str, Any] | None = None) -> Complete:  # fmt: skip
    import openai

    client = openai.OpenAI(api_key=key, max_retries=0, timeout=timeout, base_url=base_url)

    def complete(system: str, prompt: str) -> ApiCall:
        response = client.chat.completions.create(
            model=model, stream=False,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            **(extra or {}),
        )  # fmt: skip
        choice = response.choices[0] if response.choices else None
        if choice is None or not choice.message.content:
            raise ProviderOutputError("the provider returned no content")
        if choice.finish_reason == "length":
            raise ProviderOutputError("the answer was cut off (finish_reason: length)")
        usage = response.usage
        tokens = _usage(usage.prompt_tokens, usage.completion_tokens) if usage else None
        return ApiCall(choice.message.content, response.model or model, tokens)

    return complete


def gemini_completion(key: str, model: str, timeout: float) -> Complete:
    import httpx

    def complete(system: str, prompt: str) -> ApiCall:
        response = httpx.post(
            GEMINI_URL.format(model=model), headers={"x-goog-api-key": key}, timeout=timeout,
            json={"systemInstruction": {"parts": [{"text": system}]},
                  "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                  "generationConfig": {"responseMimeType": "application/json"}},
        )  # fmt: skip
        if response.status_code != 200:
            from maq_api.services.providers import provider_message

            try:  # Google says why, e.g. "gemini-2.5-flash is no longer available to new users"
                reason = provider_message(response.json())
            except ValueError:
                reason = None
            raise ProviderOutputError(f"the provider answered HTTP {response.status_code}"
                                      + (f" ({reason})" if reason else ""))  # fmt: skip
        body = response.json()
        candidates = body.get("candidates") or []
        if not candidates:
            reason = (body.get("promptFeedback") or {}).get("blockReason") or "no candidates"
            raise ProviderOutputError(f"the provider returned no answer ({reason})")
        first = candidates[0]
        if first.get("finishReason") not in (None, "STOP"):
            raise ProviderOutputError(f"the answer stopped early ({first.get('finishReason')})")
        parts = (first.get("content") or {}).get("parts") or []
        text = "".join(str(p.get("text", "")) for p in parts if not p.get("thought"))
        meta = body.get("usageMetadata") or {}
        usage = _usage(meta.get("promptTokenCount"), meta.get("candidatesTokenCount"))
        return ApiCall(text, str(body.get("modelVersion") or model), usage)

    return complete


def completion_for(account: ResolvedAccount, deepseek: DeepSeekParams | None) -> Complete:
    timeout = float(account.timeout_seconds)
    if account.provider == "claude":
        return claude_completion(account.key, account.model, timeout)
    if account.provider == "gpt":
        return openai_completion(account.key, account.model, timeout)
    if account.provider == "gemini":
        return gemini_completion(account.key, account.model, timeout)
    if account.provider == "deepseek":
        from maq_api.services.providers import deepseek_endpoint

        endpoint, base_url = deepseek_endpoint(account.key, deepseek.base_url if deepseek else None)
        if endpoint == "nvidia" and deepseek is None:
            raise ValueError("DeepSeek via NVIDIA needs the endpoint from deepseek_config.yaml")
        extra: dict[str, Any] = {}
        if deepseek is not None:
            if endpoint == "nvidia":  # NVIDIA NIM's own switch; the DeepSeek API has none
                extra["extra_body"] = {"chat_template_kwargs": {"thinking": deepseek.thinking}}
            for name in ("temperature", "top_p", "max_tokens"):
                value = getattr(deepseek, name)
                if value is not None:
                    extra[name] = value
        return openai_completion(account.key, account.model, timeout,
                                 base_url=base_url, extra=extra)  # fmt: skip
    raise ValueError(f"unknown provider {account.provider!r}")


class ApiSignalAgent:
    """A ``SignalAgent`` backed by one provider API call per ``generate_signal``."""

    transport = "api"

    def __init__(self, *, name: str, account: ResolvedAccount, provider_label: str,
                 complete: Complete, system_prompt: str,
                 prompt_for: Callable[[dict[str, Any]], str],
                 parse: Callable[[str], dict[str, Any]]) -> None:  # fmt: skip
        self.name = name
        self.model = account.model
        self.ai_account_id = account.id
        self.provider_label = provider_label
        self.last_usage: dict[str, int] | None = None
        self._complete, self._system = complete, system_prompt
        self._prompt_for, self._parse = prompt_for, parse

    def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        call = self._complete(self._system, self._prompt_for(snapshot))
        self.model, self.last_usage = call.model, call.usage
        signal = self._parse(call.text)
        signal["model"] = self.name
        return signal
