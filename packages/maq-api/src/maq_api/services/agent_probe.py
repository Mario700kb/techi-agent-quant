"""Connectivity probes for AI agents: separate from configuration, operator-triggered, free.

"Configured" (``services.agents``) only says the CLI is on PATH or the API-key
variable is set. A probe checks that the provider actually answers, without
spending tokens:

* CLI agents: ``<command> --version`` (no prompt, no model call). It proves the
  CLI runs; it does **not** prove the CLI is signed in, and the result says so.
* NVIDIA NIM (DeepSeek): ``GET {base_url}/models`` with the key -- a listing
  endpoint that consumes no tokens. 200 = reachable and key accepted;
  401/403 = key rejected.

Probes never run automatically: only ``POST /api/v1/agents/probe``. Key values
are read from the environment for the request header only, never returned,
logged or stored.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from maq_api.redaction import redact
from maq_core.config import AppConfig

Runner = Callable[..., subprocess.CompletedProcess[str]]


@dataclass(frozen=True)
class ProbeResult:
    agent_id: str
    available: bool | None  # None: not probed (disabled / not configured)
    detail: str
    latency_ms: float | None
    checked_at: datetime


class AgentProber:
    def __init__(
        self,
        config: AppConfig,
        *,
        environ: Mapping[str, str] | None = None,
        run: Runner = subprocess.run,
        which: Callable[[str], str | None] = shutil.which,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.config = config
        self.environ = os.environ if environ is None else environ
        self._run = run
        self._which = which
        self._transport = transport
        self._timeout = timeout

    def probe_all(self) -> list[ProbeResult]:
        results = [self.probe_cli(name) for name in ("gpt", "claude", "gemini")]
        api = self.probe_nvidia()
        results += [
            api,
            ProbeResult("trading", api.available, api.detail, api.latency_ms, api.checked_at),
        ]
        return results

    def probe_cli(self, name: str) -> ProbeResult:
        now = datetime.now(UTC)
        settings = getattr(self.config.model.cli, name)
        if not settings.enabled:
            return ProbeResult(name, None, "disabled in config/model_config.yaml", None, now)
        parts = shlex.split(settings.command or "")
        if not parts or self._which(parts[0]) is None:
            return ProbeResult(
                name, False, f"CLI `{parts[0] if parts else '?'}` not found on PATH", None, now
            )
        start = time.perf_counter()
        try:
            result = self._run(
                [*parts, "--version"], capture_output=True, text=True, timeout=self._timeout,
                stdin=subprocess.DEVNULL, check=False,
            )  # fmt: skip
        except subprocess.TimeoutExpired:
            return ProbeResult(name, False, f"`{parts[0]} --version` timed out", None, now)
        except OSError as error:
            return ProbeResult(
                name, False, f"`{parts[0]}` could not start: {error.strerror}", None, now
            )
        latency = (time.perf_counter() - start) * 1000
        first = (result.stdout or result.stderr or "").strip().splitlines()[:1]
        version = redact(first[0])[:80] if first else "no version output"
        if result.returncode != 0:
            return ProbeResult(
                name, False, f"`{parts[0]} --version` exited {result.returncode}", latency, now
            )
        return ProbeResult(
            name, True, f"CLI responds ({version}); sign-in not verified", latency, now
        )

    def probe_nvidia(self) -> ProbeResult:
        now = datetime.now(UTC)
        deepseek = self.config.deepseek
        if not deepseek.enabled:
            return ProbeResult(
                "deepseek", None, "disabled in config/deepseek_config.yaml", None, now
            )
        key_env = deepseek.api.api_key_env or ""
        key = self.environ.get(key_env) if key_env else None
        if not key:
            return ProbeResult(
                "deepseek", False, f"API key variable {key_env or '?'} is not set", None, now
            )
        base = (deepseek.api.base_url or "").rstrip("/")
        if not base.startswith("https://"):
            return ProbeResult("deepseek", False, "api.base_url must be an https:// URL", None, now)
        start = time.perf_counter()
        try:
            with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
                response = client.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"})
        except httpx.HTTPError as error:
            return ProbeResult(
                "deepseek", False, f"provider not reachable: {type(error).__name__}", None, now
            )
        latency = (time.perf_counter() - start) * 1000
        if response.status_code in (401, 403):
            return ProbeResult(
                "deepseek", False, f"key rejected (HTTP {response.status_code})", latency, now
            )
        if response.status_code != 200:
            return ProbeResult(
                "deepseek", False, f"provider answered HTTP {response.status_code}", latency, now
            )
        listed = _listed_models(response)
        model = deepseek.api.model
        if listed is not None and model and model not in listed:
            return ProbeResult(
                "deepseek", False, f"key accepted, but model {model!r} is not listed", latency, now
            )
        return ProbeResult(
            "deepseek", True, "endpoint reachable, key accepted (no tokens used)", latency, now
        )


def _listed_models(response: httpx.Response) -> set[str] | None:
    try:
        data: Any = response.json()
    except ValueError:
        return None
    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return None
    return {str(item.get("id")) for item in items if isinstance(item, dict) and item.get("id")}
