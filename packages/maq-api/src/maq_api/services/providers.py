"""AI providers for UI-managed API-key accounts (ADR-0018; CONFIGURATION_CENTER §4).

Two jobs, both bound by the Phase 2.5 rules:

* ``free_test``: prove a key without spending anything. It lists the provider's models (no
  prompt, no tokens). Anthropic, OpenAI and Google answer 401/403 (Google: 400
  ``API_KEY_INVALID``) to a bad key, so a 200 proves the key. NVIDIA's catalogue answers
  without a key, so a 200 there stays ``unverified`` (the ``agent_probe`` rule).
* ``validate_key_shape``: a cheap format check before anything is stored.

A key is never logged, never put into a message, and never returned. Every client is built
with ``max_retries=0``: one request, then a result.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

PROVIDER_IDS = ("claude", "gpt", "gemini", "deepseek", "nvidia")
DEFAULT_TEST_TIMEOUT = 15.0
GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"
DEEPSEEK_API_URL = "https://api.deepseek.com"  # official API (OpenAI-compatible)
NVIDIA_KEY_PREFIX = "nvapi-"
NVIDIA_API_URL = "https://integrate.api.nvidia.com/v1"  # OpenAI-compatible; the fifth agent (v03.25.0)


NVIDIA_UNVERIFIED = (
    "NVIDIA: the catalogue answers without a key, so a listing does not prove it; a real call will"
)


def deepseek_endpoint(key: str, nvidia_base_url: str | None) -> tuple[str, str | None]:
    """("nvidia" | "deepseek", base URL) for a DeepSeek-provider key."""
    if key.startswith(NVIDIA_KEY_PREFIX):
        return "nvidia", nvidia_base_url
    return "deepseek", DEEPSEEK_API_URL


@dataclass(frozen=True)
class ProviderInfo:
    id: str
    label: str
    vendor: str
    default_model: str | None
    key_prefixes: tuple[str, ...]
    key_hint: str
    title: str | None = None  # what the dashboard shows when the recorded ``label`` would mislead

    @property
    def shown(self) -> str:
        return self.title or self.label


PROVIDERS: dict[str, ProviderInfo] = {
    "claude": ProviderInfo("claude", "Anthropic (Claude)", "Anthropic", "claude-opus-5-5",
                           ("sk-ant-",), "starts with sk-ant-"),
    "gpt": ProviderInfo("gpt", "OpenAI (GPT)", "OpenAI", None, ("sk-",), "starts with sk-"),
    # Google issues more than one key format (older keys start with AIza): no prefix check;
    # the free test (models list) decides.
    "gemini": ProviderInfo("gemini", "Google (Gemini)", "Google", None, (),
                           "from Google AI Studio"),
    # Two endpoints: an NVIDIA key (nvapi-) uses NVIDIA NIM (config/deepseek_config.yaml), any
    # other key the official DeepSeek API. ``deepseek_endpoint`` decides. NVIDIA listed no DeepSeek model on
    # 2026-12-17, so the hint names the DeepSeek API only.
    "deepseek": ProviderInfo("deepseek", "DeepSeek (NVIDIA or DeepSeek API)", "DeepSeek",
                             "deepseek-ai/deepseek-v3.2", (),
                             "sk-… (DeepSeek); an NVIDIA key belongs to the NVIDIA card", "DeepSeek"),
    # v03.25.0: the fifth research agent, any chat model of NVIDIA's catalogue, next to DeepSeek
    "nvidia": ProviderInfo("nvidia", "NVIDIA", "NVIDIA", "nvidia/nemotron-3-ultra-550b-a55b",
                           (NVIDIA_KEY_PREFIX,), "starts with nvapi-"),
}  # fmt: skip


class KeyShapeError(ValueError):
    """The key cannot be right for this provider (format only; nothing was sent)."""


def validate_key_shape(provider: str, key: str) -> str:
    """The trimmed key, or ``KeyShapeError``. The message never contains the key."""
    info = PROVIDERS.get(provider)
    if info is None:
        raise KeyShapeError("unknown provider")
    value = key.strip()
    if not 20 <= len(value) <= 512:
        raise KeyShapeError("the key must be 20 to 512 characters long")
    if any(ch.isspace() or not ch.isprintable() for ch in value):
        raise KeyShapeError("the key must not contain spaces or control characters")
    if info.key_prefixes and not value.startswith(info.key_prefixes):
        raise KeyShapeError(f"this does not look like a {info.vendor} key ({info.key_hint})")
    return value


def display_hint(key: str) -> str:
    """The last four characters, the only part of a key the UI ever shows."""
    return f"…{key[-4:]}"


@dataclass
class TestResult:
    state: str  # yes | no | unverified
    detail: str
    latency_ms: float | None = None
    models: list[str] = field(default_factory=list)


def _status_of(error: Exception) -> int | None:
    status = getattr(error, "status_code", None)
    if status is None:
        response = getattr(error, "response", None)
        status = getattr(response, "status_code", None)
    return int(status) if isinstance(status, int) else None


def provider_message(body: Any) -> str | None:
    """The provider's own error type and message (redacted, short), e.g. a billing problem.

    Anthropic, OpenAI and Google put ``{"error": {"type"|"status", "message"}}`` in the body.
    Provider messages do not contain the key; ``redact`` removes anything key-shaped anyway.
    """
    from maq_api.redaction import redact

    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return None
    kind = error.get("type") or error.get("status") or error.get("code")
    message = error.get("message")
    text = ": ".join(str(part) for part in (kind, message) if part)
    return str(redact(text))[:160] or None


def _classify(error: Exception, *, rejected: tuple[int, ...] = (401, 403)) -> TestResult:
    """Map a failed request to a result; adds the provider's (redacted) reason when it gave one."""
    status = _status_of(error)
    reason = provider_message(getattr(error, "body", None))
    suffix = f" ({reason})" if reason else ""
    if status in rejected:
        return TestResult("no", f"key rejected by the provider (HTTP {status}){suffix}")
    if status is not None:
        return TestResult("unverified", f"the provider answered HTTP {status}{suffix}")
    name = type(error).__name__
    if "Timeout" in name:
        return TestResult("unverified", "the provider did not answer in time")
    if "Connection" in name or "Connect" in name:
        return TestResult("unverified", "the provider is not reachable from the server")
    return TestResult("unverified", f"the test could not complete ({name})")


def _test_anthropic(key: str, timeout: float) -> TestResult:
    import anthropic

    client = anthropic.Anthropic(api_key=key, max_retries=0, timeout=timeout)
    page = client.models.list(limit=100)
    return TestResult("yes", "key accepted (models listed; no prompt sent)",
                      models=[m.id for m in page.data])  # fmt: skip


def _test_openai(key: str, timeout: float, *, base_url: str | None = None) -> list[str]:
    import openai

    client = openai.OpenAI(api_key=key, max_retries=0, timeout=timeout, base_url=base_url)
    return [m.id for m in client.models.list().data]


def _test_gemini(key: str, timeout: float) -> TestResult:
    import httpx

    response = httpx.get(GEMINI_MODELS_URL, headers={"x-goog-api-key": key},
                         params={"pageSize": 200}, timeout=timeout)  # fmt: skip
    if response.status_code != 200:
        try:
            reason = provider_message(response.json())
        except ValueError:
            reason = None
        suffix = f" ({reason})" if reason else ""
        if response.status_code in (400, 401, 403):
            return TestResult(
                "no", f"key rejected by the provider (HTTP {response.status_code}){suffix}"
            )
        return TestResult(
            "unverified", f"the provider answered HTTP {response.status_code}{suffix}"
        )
    models = [
        str(m.get("name", "")).removeprefix("models/")
        for m in response.json().get("models", [])
        if "generateContent" in (m.get("supportedGenerationMethods") or [])
    ]
    return TestResult("yes", "key accepted (models listed; no prompt sent)", models=models)


def free_test(provider: str, key: str, *, deepseek_base_url: str | None = None,
              timeout: float = DEFAULT_TEST_TIMEOUT) -> TestResult:  # fmt: skip
    """Prove ``key`` for ``provider`` without a prompt. Never raises for provider errors."""
    started = time.monotonic()
    try:
        if provider == "claude":
            result = _test_anthropic(key, timeout)
        elif provider == "gpt":
            result = TestResult("yes", "key accepted (models listed; no prompt sent)",
                                models=_test_openai(key, timeout))  # fmt: skip
        elif provider == "gemini":
            result = _test_gemini(key, timeout)
        elif provider == "deepseek":
            endpoint, base_url = deepseek_endpoint(key, deepseek_base_url)
            models = _test_openai(key, timeout, base_url=base_url)
            if endpoint == "nvidia":
                result = TestResult("unverified", NVIDIA_UNVERIFIED, models=models)
            else:  # api.deepseek.com answers 401 to a bad key: a listing proves it
                result = TestResult("yes", "DeepSeek API: key accepted (models listed; no prompt "
                                    "sent)", models=models)  # fmt: skip
        elif provider == "nvidia":
            result = TestResult("unverified", NVIDIA_UNVERIFIED,
                                models=_test_openai(key, timeout, base_url=NVIDIA_API_URL))  # fmt: skip
        else:
            result = TestResult("no", "unknown provider")
    except Exception as error:  # classified; never re-raised with key material
        result = _classify(error)
    result.latency_ms = round((time.monotonic() - started) * 1000, 1)
    result.models = sorted(dict.fromkeys(result.models))[:200]
    return result


def info_view(provider: str) -> dict[str, Any]:
    info = PROVIDERS[provider]
    return {"id": info.id, "label": info.shown, "vendor": info.vendor,
            "default_model": info.default_model, "key_hint": info.key_hint}  # fmt: skip
