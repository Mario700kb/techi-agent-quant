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
  or the official DeepSeek API (other keys). ``request_defaults.thinking`` is sent to both, each in
  its own form (NIM ``chat_template_kwargs.thinking``; DeepSeek ``thinking.type``).

The prompt is the legacy one (system prompt + snapshot + schema), the output goes through the
legacy JSON extraction and schema validation, so API and CLI agents produce the same signal.

Every call also reports ``meta`` (F18-C1 diagnostics): the provider's stop/finish reason and,
when the provider gives them, the reasoning (thinking) tokens. A cut-off answer is reported as a
cut-off even when its visible text is empty (an exhausted token budget is not "no content").
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from maq_api.services.providers import NVIDIA_API_URL

CLAUDE_MAX_TOKENS = 16_000
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


@dataclass
class ApiCall:
    text: str
    model: str
    usage: dict[str, int] | None
    meta: dict[str, Any] = field(default_factory=dict)  # finish reason, reasoning tokens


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
    """The provider answered, but not with a usable signal (refusal, cut-off, empty).

    ``usage`` keeps the tokens the provider reported for that answer: a cut-off answer is billed
    like any other, so its tokens must reach the cost estimate (v03.4.8)."""

    def __init__(self, message: str, *, usage: dict[str, int] | None = None) -> None:
        super().__init__(message)
        self.usage = usage


class MalformedResponseError(ProviderOutputError):
    """The provider answered, but the text is not a parseable signal. ``diagnostics``: the bounded, sanitized
    description of the answer (``services.response_diagnostics``); the message never carries the answer itself."""

    def __init__(self, message: str, *, usage: dict[str, int] | None = None,
                 diagnostics: dict[str, Any] | None = None) -> None:  # fmt: skip
        super().__init__(message, usage=usage)
        self.diagnostics = diagnostics


def _usage(prompt: Any, completion: Any) -> dict[str, int]:
    return {"prompt_tokens": int(prompt or 0), "completion_tokens": int(completion or 0)}


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _openai_meta(choice: Any, usage: Any) -> dict[str, Any]:
    """The finish reason and token counts of a Chat Completions answer (reasoning tokens when
    the provider reports them in ``completion_tokens_details``)."""
    details = getattr(usage, "completion_tokens_details", None) if usage is not None else None
    prompt_details = getattr(usage, "prompt_tokens_details", None) if usage is not None else None
    meta = {
        "finish_reason": getattr(choice, "finish_reason", None) if choice is not None else None,
        "completion_tokens": _int_or_none(getattr(usage, "completion_tokens", None)),
        "reasoning_tokens": _int_or_none(getattr(details, "reasoning_tokens", None)),
    }
    # A7: cached input only when reported (OpenAI prompt_tokens_details, DeepSeek prompt_cache_hit);
    # recorded only, nothing in the request changes
    cached = (_int_or_none(getattr(prompt_details, "cached_tokens", None)) if prompt_details is not None
              else _int_or_none(getattr(usage, "prompt_cache_hit_tokens", None)))  # fmt: skip
    if cached is not None:
        meta["cached_tokens"] = cached
    return meta


def _tokens(meta: dict[str, Any]) -> str:
    parts = [f"{k}: {meta[k]}" for k in ("completion_tokens", "reasoning_tokens")
             if meta.get(k) is not None]  # fmt: skip
    return ("; " + ", ".join(parts)) if parts else ""


def claude_completion(key: str, model: str, timeout: float, *,
                      max_tokens: int = CLAUDE_MAX_TOKENS, cache_system: bool = False) -> Complete:  # fmt: skip
    """One Messages call, no retry. ``max_tokens`` bounds the billed output (thinking included).

    ``cache_system`` (A7, off by default): the system prompt is sent as one text block with an ephemeral
    ``cache_control`` (the static prefix); off, the request is exactly as before."""
    import anthropic

    client = anthropic.Anthropic(api_key=key, max_retries=0, timeout=timeout)

    def complete(system: str, prompt: str) -> ApiCall:
        system_param: Any = (
            [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
            if cache_system else system
        )  # fmt: skip
        response = client.messages.create(
            model=model, max_tokens=max_tokens, system=system_param,
            messages=[{"role": "user", "content": prompt}],
        )  # fmt: skip
        usage = _usage(response.usage.input_tokens, response.usage.output_tokens)
        if response.stop_reason == "refusal":
            raise ProviderOutputError("the model declined the request (stop_reason: refusal)",
                                      usage=usage)  # fmt: skip
        if response.stop_reason == "max_tokens":
            raise ProviderOutputError(f"the answer was cut off at {max_tokens} tokens", usage=usage)
        text = "".join(block.text for block in response.content if block.type == "text")
        meta: dict[str, Any] = {"finish_reason": response.stop_reason}
        # A7: cache counters only when the provider reports them (recorded only)
        for key, attr in (("cached_tokens", "cache_read_input_tokens"),
                          ("cache_creation_tokens", "cache_creation_input_tokens")):  # fmt: skip
            value = _int_or_none(getattr(response.usage, attr, None))
            if value is not None:
                meta[key] = value
        return ApiCall(text, response.model, usage, meta)

    return complete


# v03.4.9 (research-model registry): what the generator request may never carry. Thinking is adaptive and
# always on for the registered models (``thinking.disabled`` and ``budget_tokens`` return 400), sampling
# parameters and forced tool use return 400, and a prefilled assistant turn returns 400: none is ever sent.
FORBIDDEN_GENERATOR_KEYS = ("thinking", "temperature", "top_p", "top_k", "tool_choice", "tools")
GENERATOR_EFFORTS = ("low", "medium", "high", "xhigh", "max")
STREAM_READ_TIMEOUT_FLOOR_S = (
    1800.0  # 30 min between two stream events (never applied to messages.create)
)


class GeneratorRequestError(ValueError):
    """The generator request would carry a parameter it must never send (nothing was sent)."""


def check_generator_request(body: dict[str, Any]) -> dict[str, Any]:
    """Refuse a request that carries thinking, sampling, tools/tool_choice or a prefill (fail closed)."""
    bad = [k for k in FORBIDDEN_GENERATOR_KEYS if k in body]
    if bad:
        raise GeneratorRequestError(f"the generator request must not send {bad}")
    messages = body.get("messages") or []
    if len(messages) != 1 or messages[0].get("role") != "user":
        raise GeneratorRequestError(
            "the generator request is exactly one user message (no prefill)"
        )
    effort = (body.get("output_config") or {}).get("effort")
    if effort is not None and effort not in GENERATOR_EFFORTS:
        raise GeneratorRequestError(f"unknown effort {effort!r}")
    return body


def structured_request(model: str, max_tokens: int, system: str, prompt: str,
                       schema: dict[str, Any] | None, effort: str | None = None, *,
                       prompt_cache: bool = False) -> dict[str, Any]:  # fmt: skip
    """The keyword arguments of the generator's Messages call (v03.4.7: one place, so an offline preview
    renders exactly what is sent): model, max_tokens, system, one user message and, with ``schema``, the
    structured-output format. v03.4.9: ``output_config.effort`` only when the pre-registration names one;
    without it the body is exactly the earlier one (same keys, same bytes)."""
    body: dict[str, Any] = {"model": model, "max_tokens": max_tokens, "system": system,
                            "messages": [{"role": "user", "content": prompt}]}  # fmt: skip
    # v03.9.9 (H5): with ``prompt_cache`` a research-layout prompt (factory.generator.PROMPT_LAYOUT_V2) is sent as two
    # text blocks; the explicit 1-hour breakpoint ends its stable part, so system + stable sections form the cached
    # prefix (identical bytes only: a cache entry can never serve other content). Without it: the earlier body.
    if prompt_cache:
        from maq_api.factory.generator import split_prompt

        parts = split_prompt(prompt)
        if parts is not None:
            body["messages"] = [{"role": "user", "content": [
                {"type": "text", "text": parts[0], "cache_control": {"type": "ephemeral", "ttl": "1h"}},
                {"type": "text", "text": parts[1]}]}]  # fmt: skip
    if schema is not None:
        body["output_config"] = {"format": {"type": "json_schema", "schema": schema}}
    if effort is not None:
        body.setdefault("output_config", {})["effort"] = effort
    return check_generator_request(body)


def _usage_details(usage: Any) -> dict[str, int | str | None]:
    """Every token count the Messages API reports (thinking tokens are inside output_tokens)."""
    details = getattr(usage, "output_tokens_details", None)
    return {
        "input_tokens": _int_or_none(getattr(usage, "input_tokens", None)),
        "output_tokens": _int_or_none(getattr(usage, "output_tokens", None)),
        "thinking_tokens": _int_or_none(getattr(details, "thinking_tokens", None)),
        "cache_creation_input_tokens": _int_or_none(
            getattr(usage, "cache_creation_input_tokens", None)
        ),
        "cache_read_input_tokens": _int_or_none(getattr(usage, "cache_read_input_tokens", None)),
        # v03.9.9 (H5): the cache writes by duration (their sum is cache_creation_input_tokens)
        "cache_creation_5m_input_tokens": _int_or_none(getattr(getattr(usage, "cache_creation", None),
                                                               "ephemeral_5m_input_tokens", None)),
        "cache_creation_1h_input_tokens": _int_or_none(getattr(getattr(usage, "cache_creation", None),
                                                               "ephemeral_1h_input_tokens", None)),
        # where inference ran (US-only inference is billed at 1.1x); None when not reported
        "inference_geo": _str_or_none(getattr(usage, "inference_geo", None)),
    }


def _str_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def claude_structured_completion(key: str, model: str, timeout: float, *, max_tokens: int,
                                 schema: dict[str, Any] | None, effort: str | None = None,
                                 stream: bool = False, usage_details: bool = False,
                                 prompt_cache: bool = False) -> Complete:  # fmt: skip
    """The Strategy Factory generator's call (v03.4.2): one Messages call, no retry, with the response
    contract as a structured-output format when ``schema`` is given. It never raises on a refusal or a
    cut-off answer: the caller keeps the text and records the stop reason. The meta carries the
    provider's message id and request id (never a header or a key).

    v03.4.9 (research-model registry; the defaults keep the earlier call exactly): ``effort`` is sent as
    ``output_config.effort``; ``stream`` sends the SAME body through ``messages.stream`` and waits for the
    final message (still one request, no retry; long turns do not hit a read timeout); ``usage_details``
    adds every reported token count (thinking, cache) and the requested/served model to the meta."""
    import anthropic

    # fail closed before any client exists
    structured_request(model, max_tokens, "", "", schema, effort)
    # a streamed long turn (adaptive thinking with the default omitted display streams no thinking text) can
    # be silent for minutes between events: the per-read timeout gets a floor so a paid answer is not dropped
    # by the client while the model is still thinking (still one request, max_retries 0)
    client = anthropic.Anthropic(api_key=key, max_retries=0,
                                 timeout=max(timeout, STREAM_READ_TIMEOUT_FLOOR_S) if stream else timeout)  # fmt: skip

    def complete(system: str, prompt: str) -> ApiCall:
        request = structured_request(model, max_tokens, system, prompt, schema, effort, prompt_cache=prompt_cache)
        stream_request_id: str | None = None
        if stream:
            with client.messages.stream(**request) as events:
                response = events.get_final_message()
                stream_request_id = getattr(events, "request_id", None)
        else:
            response = client.messages.create(**request)
        text = "".join(block.text for block in response.content if block.type == "text")
        usage = _usage(response.usage.input_tokens, response.usage.output_tokens)
        meta = {
            "finish_reason": response.stop_reason,
            "response_id": getattr(response, "id", None),
            "request_id": getattr(response, "_request_id", None) or stream_request_id,
            "structured_output": schema is not None,
        }
        if usage_details:
            meta.update({"usage_details": _usage_details(response.usage), "requested_model": model,
                         "effort": effort, "transport": "messages.stream" if stream else "messages.create"})  # fmt: skip
        return ApiCall(text, response.model, usage, meta)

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
        usage = response.usage
        tokens = _usage(usage.prompt_tokens, usage.completion_tokens) if usage else None
        meta = _openai_meta(choice, usage)
        # The cut-off check comes first: a reasoning model that spends the whole token budget on
        # thinking returns empty content with finish_reason "length" (F17 audit: DeepSeek).
        if meta["finish_reason"] == "length":
            raise ProviderOutputError(
                f"the answer was cut off (finish_reason: length{_tokens(meta)})", usage=tokens
            )
        if choice is None or not choice.message.content:
            raise ProviderOutputError(
                f"the provider returned no content (finish_reason: {meta['finish_reason']}"
                f"{_tokens(meta)})",
                usage=tokens,
            )
        return ApiCall(choice.message.content, response.model or model, tokens, meta)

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
        meta = body.get("usageMetadata") or {}
        # Gemini bills its thinking tokens as output; the other providers already include them
        thoughts = _int_or_none(meta.get("thoughtsTokenCount")) or 0
        usage = _usage(meta.get("promptTokenCount"),
                       int(meta.get("candidatesTokenCount") or 0) + thoughts)  # fmt: skip
        if first.get("finishReason") not in (None, "STOP"):
            raise ProviderOutputError(f"the answer stopped early ({first.get('finishReason')})",
                                      usage=usage)  # fmt: skip
        parts = (first.get("content") or {}).get("parts") or []
        text = "".join(str(p.get("text", "")) for p in parts if not p.get("thought"))
        # P-03 follow-up: keep what was asked for and what Google answered with, so an alias
        # (a configured name served by a dated model) is visible per call; None = not reported.
        version = body.get("modelVersion")
        info = {"finish_reason": first.get("finishReason"),
                "reasoning_tokens": _int_or_none(meta.get("thoughtsTokenCount")),
                "requested_model": model,
                "response_model_version": str(version) if version else None}  # fmt: skip
        cached = _int_or_none(meta.get("cachedContentTokenCount"))
        if cached is not None:  # A7: recorded only when Google reports it
            info["cached_tokens"] = cached
        return ApiCall(text, str(version or model), usage, info)

    return complete


def nvidia_request(model: str) -> dict[str, Any]:
    """Request settings of the NVIDIA agent (v03.25.0): the sampling of NVIDIA's own samples and the output limit DeepSeek
    has. Nemotron 3 reasons unless told not to; like DeepSeek it answers directly, so reasoning cannot use up the
    output limit or the timeout. Other models have other switches: none is sent for them."""
    out: dict[str, Any] = {"temperature": 1.0, "top_p": 0.95, "max_tokens": 8192}
    if model.startswith("nvidia/nemotron-3"):
        out["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
    return out


def completion_for(account: ResolvedAccount, deepseek: DeepSeekParams | None, *,
                   prompt_cache: bool = False) -> Complete:  # fmt: skip
    """``prompt_cache`` (A7, off by default) only adds Claude's explicit cache marker; the other providers
    cache identical prefixes on their own, so their requests never change."""
    timeout = float(account.timeout_seconds)
    if account.provider == "claude":
        if prompt_cache:
            return claude_completion(account.key, account.model, timeout, cache_system=True)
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
            if endpoint == "nvidia":  # NVIDIA NIM's own switch
                extra["extra_body"] = {"chat_template_kwargs": {"thinking": deepseek.thinking}}
            else:
                # v03.4.8 (S-01): the official DeepSeek API has its own switch, and thinking is ON
                # there unless it is turned off. Without it the configured ``thinking: false`` was
                # ignored and deepseek-flash spent the whole max_tokens budget on reasoning
                # (finish_reason length, no answer) in ~10 % of the calls.
                extra["extra_body"] = {
                    "thinking": {"type": "enabled" if deepseek.thinking else "disabled"}
                }
            for name in ("temperature", "top_p", "max_tokens"):
                value = getattr(deepseek, name)
                if value is not None:
                    extra[name] = value
        return openai_completion(account.key, account.model, timeout,
                                 base_url=base_url, extra=extra)  # fmt: skip
    if account.provider == "nvidia":
        return openai_completion(account.key, account.model, timeout, base_url=NVIDIA_API_URL,
                                 extra=nvidia_request(account.model))  # fmt: skip
    raise ValueError(f"unknown provider {account.provider!r}")


def top_level_key(text: str, key: str) -> int | None:
    """Where the top-level ``"key":`` of the first object in ``text`` begins; None when it is not there."""
    start = text.find("{")
    if start < 0:
        return None
    depth, i, quoted = 0, start, False
    token = json.dumps(key)
    while i < len(text):
        char = text[i]
        if quoted:
            if char == "\\":
                i += 1
            elif char == '"':
                quoted = False
        elif char == '"':
            if depth == 1 and text.startswith(token, i) and text[i + len(token) :].lstrip().startswith(":"):
                return i
            quoted = True
        elif char in "{[":
            depth += 1
        elif char in "}]":
            depth -= 1
        i += 1
    return None


def without_top_level_key(text: str, key: str) -> str | None:
    """``text`` cut before its top-level ``"key"`` and closed again; None when that key is not there.

    Used only after the whole answer could not be parsed: what stands before the second question's block is the complete
    entry answer (the block was asked for last). Nothing is repaired or guessed; the normal validation follows."""
    at = top_level_key(text, key)
    return None if at is None else text[text.index("{") : at].rstrip().rstrip(",") + "}"


class ApiSignalAgent:
    """A ``SignalAgent`` backed by one provider API call per ``generate_signal``."""

    transport = "api"

    def __init__(self, *, name: str, account: ResolvedAccount, provider_label: str,
                 complete: Complete, system_prompt: str,
                 prompt_for: Callable[[dict[str, Any]], str],
                 parse: Callable[[str], dict[str, Any]]) -> None:  # fmt: skip
        self.name = name
        self.model = account.model
        self.provider = account.provider
        self.ai_account_id = account.id
        self.provider_label = provider_label
        self.last_usage: dict[str, int] | None = None
        self.last_diagnostics: dict[str, Any] | None = None
        # v03.24.0: a second question appended to the unchanged request, and its raw answer (``fusion2.position_advice``)
        self.extra_section: str | None = None
        self.extra_key: str | None = None
        self.last_extra: Any = None
        self._complete, self._system = complete, system_prompt
        self._prompt_for, self._parse = prompt_for, parse

    def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        try:
            call = self._complete(self._system, self._prompt_for(snapshot) + (self.extra_section or ""))
        except ProviderOutputError as error:  # billed, but no signal: keep the tokens for the cost
            self.last_usage = error.usage
            raise
        self.model, self.last_usage = call.model, call.usage
        try:
            signal = self._parse_answer(call.text)
        except (
            ValueError
        ) as error:  # billed, unusable: describe it without keeping the answer; never retried
            from maq_api.services import response_diagnostics

            meta = call.meta or {}
            self.last_diagnostics = response_diagnostics.describe(
                text=call.text, error=error, provider=self.provider, model=call.model,
                finish_reason=meta.get("finish_reason"), tokens_out=(call.usage or {}).get("completion_tokens"),
            )  # fmt: skip
            reason = self.last_diagnostics["parser_error"]
            raise MalformedResponseError(f"malformed answer ({type(error).__name__}): {reason}",
                                         usage=call.usage, diagnostics=self.last_diagnostics) from error  # fmt: skip
        if self.extra_key is not None:  # never part of the entry answer
            self.last_extra = signal.pop(self.extra_key, None)
        signal["model"] = self.name
        if call.meta:  # kept in AgentOutput.payload (no schema change, after validation)
            signal["provider_meta"] = dict(call.meta)
        return signal

    def _parse_answer(self, text: str) -> dict[str, Any]:
        """The entry answer. With a second question, its unreadable block is dropped instead of the whole answer."""
        try:
            return self._parse(text)
        except ValueError:
            rest = without_top_level_key(text, self.extra_key) if self.extra_key is not None else None
            if rest is None:
                raise
            try:
                return self._parse(rest)
            except ValueError:
                pass
            raise
