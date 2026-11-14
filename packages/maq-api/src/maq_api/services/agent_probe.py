"""Provider readiness probes: operator-triggered, free, and honest about what they prove.

Readiness has separate dimensions; each is ``yes`` / ``no`` (a free check ran)
or ``unverified`` (no free check can prove it -- never assumed to be yes):

=================  ============================================================
installed          CLI agents: the command is on PATH and ``--version`` exits 0.
                   ``--version`` proves the binary runs, nothing more.
authenticated      Codex: ``codex login status`` (reads the local login, no
                   model call). Claude Code / Gemini: no free check exists ->
                   UNVERIFIED, with a hint when credentials are present.
                   NVIDIA: 401/403 from ``/models`` -> no; a 200 does *not*
                   prove the key (the catalogue answers without one) ->
                   UNVERIFIED.
reachable          An unauthenticated GET to the provider's API host; any HTTP
                   answer (even 401/404) proves the network path. No
                   credentials, no prompt, no tokens.
model_accessible   NVIDIA: the configured model is listed -> UNVERIFIED (listed
                   is not the same as usable with this key); not listed -> no.
                   CLI agents: UNVERIFIED (only an inference could tell).
=================  ============================================================

"Enabled" comes from the config, "running" from the analysis service and the
last *real* success from recorded outputs (``services.agents``); they are not
probed here.

Probes never run automatically: only ``POST /api/v1/agents/probe``. Key values
are read from the environment for the NVIDIA request header only, never
returned, logged or stored. No probe ever sends a prompt.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from maq_api.redaction import redact
from maq_core.config import AppConfig

Runner = Callable[..., subprocess.CompletedProcess[str]]

# API hosts used only for an unauthenticated reachability GET (no credentials are sent).
PROVIDER_HOSTS = {
    "gpt": "https://api.openai.com/",
    "claude": "https://api.anthropic.com/",
    "gemini": "https://generativelanguage.googleapis.com/",
}
# Free, local sign-in checks known to exist and never to start a model call.
AUTH_STATUS_ARGS = {"codex": ["login", "status"]}
# Where a CLI keeps its sign-in, to explain an UNVERIFIED result (presence only; never read).
_CREDENTIAL_HINTS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "claude": (("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"), (".claude/.credentials.json",)),
    "gemini": (("GEMINI_API_KEY", "GOOGLE_API_KEY"), (".gemini/oauth_creds.json",)),
    "gpt": (("OPENAI_API_KEY", "CODEX_API_KEY"), (".codex/auth.json",)),
}


def dimension(state: str, detail: str) -> dict[str, str]:
    return {"state": state, "detail": redact(detail)[:200]}


@dataclass(frozen=True)
class ProbeResult:
    agent_id: str
    available: bool | None  # None: not probed (disabled / not configured)
    detail: str
    latency_ms: float | None
    checked_at: datetime
    # installed / authenticated / reachable / model_accessible -> {"state", "detail"}
    readiness: dict[str, dict[str, str]] | None = None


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
        home: Path | None = None,
    ) -> None:
        self.config = config
        self.environ = os.environ if environ is None else environ
        self._run = run
        self._which = which
        self._transport = transport
        self._timeout = timeout
        self._home = home if home is not None else Path.home()

    def probe_all(self) -> list[ProbeResult]:
        results = [self.probe_cli(name) for name in ("gpt", "claude", "gemini")]
        api = self.probe_nvidia()
        results += [
            api,
            ProbeResult(
                "trading", api.available, api.detail, api.latency_ms, api.checked_at, api.readiness
            ),
        ]
        return results

    # ------------------------------------------------------------------ CLI agents
    def _process(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        kwargs: dict[str, Any] = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return self._run(
            argv, capture_output=True, text=True, timeout=self._timeout,
            stdin=subprocess.DEVNULL, check=False, **kwargs,
        )  # fmt: skip

    def probe_cli(self, name: str) -> ProbeResult:
        now = datetime.now(UTC)
        settings = getattr(self.config.model.cli, name)
        if not settings.enabled:
            return ProbeResult(name, None, "disabled in config/model_config.yaml", None, now)
        parts = shlex.split(settings.command or "", posix=sys.platform != "win32")
        program = parts[0] if parts else "?"
        resolved = self._which(program) if parts else None
        if resolved is None:
            detail = f"CLI `{program}` not found on PATH"
            return ProbeResult(name, False, detail, None, now, {
                "installed": dimension("no", detail),
                "authenticated": dimension("not_checked", "CLI not installed"),
                "reachable": self._reach(name),
                "model_accessible": dimension("not_checked", "CLI not installed"),
            })  # fmt: skip
        start = time.perf_counter()
        try:
            result = self._process([resolved, *parts[1:], "--version"])
        except subprocess.TimeoutExpired:
            detail = f"`{program} --version` timed out"
            return ProbeResult(name, False, detail, None, now, {
                "installed": dimension("no", detail),
                "authenticated": dimension("not_checked", "CLI did not answer"),
                "reachable": self._reach(name),
                "model_accessible": dimension("not_checked", "CLI did not answer"),
            })  # fmt: skip
        except OSError as error:
            detail = f"`{program}` could not start: {error.strerror}"
            return ProbeResult(name, False, detail, None, now,
                               {"installed": dimension("no", detail)})  # fmt: skip
        latency = (time.perf_counter() - start) * 1000
        first = (result.stdout or result.stderr or "").strip().splitlines()[:1]
        version = redact(first[0])[:80] if first else "no version output"
        if result.returncode != 0:
            detail = f"`{program} --version` exited {result.returncode}"
            return ProbeResult(name, False, detail, latency, now,
                               {"installed": dimension("no", detail)})  # fmt: skip
        readiness = {
            "installed": dimension("yes", f"`{program} --version`: {version}"),
            "authenticated": self._auth(name, program, resolved, parts[1:]),
            "reachable": self._reach(name),
            "model_accessible": dimension(
                "unverified", "only a model call could prove access; none is made by a probe"
            ),
        }
        auth = readiness["authenticated"]["state"]
        sign_in = {"yes": "signed in", "no": "NOT signed in"}.get(auth, "sign-in not verified")
        return ProbeResult(name, True, f"CLI responds ({version}); {sign_in}", latency, now,
                           readiness)  # fmt: skip

    def _auth(self, name: str, program: str, resolved: str, extra: list[str]) -> dict[str, str]:
        base = Path(program).name.lower().removesuffix(".cmd").removesuffix(".exe")
        args = AUTH_STATUS_ARGS.get(base)
        if args is not None and not extra:
            try:
                result = self._process([resolved, *args])
            except (subprocess.TimeoutExpired, OSError):
                return dimension("unverified", f"`{program} {' '.join(args)}` did not answer")
            text = f"{result.stdout}\n{result.stderr}".strip().lower()
            if "not logged in" in text or "not signed in" in text:
                return dimension("no", f"`{program} {' '.join(args)}`: not logged in")
            if result.returncode == 0 and ("logged in" in text or "signed in" in text):
                return dimension("yes", f"`{program} {' '.join(args)}`: logged in (local check)")
            return dimension(
                "unverified", f"`{program} {' '.join(args)}` gave no recognisable answer"
            )
        return dimension("unverified", self._credential_hint(name))

    def _credential_hint(self, name: str) -> str:
        variables, files = _CREDENTIAL_HINTS.get(name, ((), ()))
        set_vars = [v for v in variables if self.environ.get(v)]
        present = [f for f in files if (self._home / f).is_file()]
        if set_vars:
            hint = f"{', '.join(set_vars)} is set"
        elif present:
            hint = "a local sign-in file is present"
        else:
            hint = "no credentials found in the usual places (the OS keychain is not inspected)"
        return f"no free sign-in check exists for this CLI; {hint} (not verified)"

    def _reach(self, name: str) -> dict[str, str]:
        url = PROVIDER_HOSTS.get(name)
        if url is None:
            return dimension("unverified", "no reachability check for this provider")
        try:
            with httpx.Client(timeout=self._timeout, transport=self._transport,
                              headers={"User-Agent": "techi-agent-quant-probe"}) as client:  # fmt: skip
                response = client.get(url)
        except httpx.HTTPError as error:
            return dimension("no", f"{httpx.URL(url).host} not reachable: {type(error).__name__}")
        return dimension(
            "yes",
            f"{httpx.URL(url).host} answered HTTP {response.status_code} "
            "(network path only; no credentials sent)",
        )

    # ------------------------------------------------------------------ NVIDIA NIM
    def probe_nvidia(self) -> ProbeResult:
        now = datetime.now(UTC)
        deepseek = self.config.deepseek
        na = dimension("not_applicable", "HTTP API: nothing to install")
        if not deepseek.enabled:
            return ProbeResult(
                "deepseek", None, "disabled in config/deepseek_config.yaml", None, now
            )
        key_env = deepseek.api.api_key_env or ""
        key = self.environ.get(key_env) if key_env else None
        if not key:
            detail = f"API key variable {key_env or '?'} is not set"
            return ProbeResult("deepseek", False, detail, None, now, {
                "installed": na, "authenticated": dimension("no", detail),
                "reachable": dimension("not_checked", "no key: no request made"),
                "model_accessible": dimension("not_checked", "no key: no request made"),
            })  # fmt: skip
        base = (deepseek.api.base_url or "").rstrip("/")
        if not base.startswith("https://"):
            detail = "api.base_url must be an https:// URL"
            return ProbeResult("deepseek", False, detail, None, now,
                               {"installed": na, "reachable": dimension("no", detail)})  # fmt: skip
        start = time.perf_counter()
        try:
            with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
                response = client.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"})
        except httpx.HTTPError as error:
            detail = f"provider not reachable: {type(error).__name__}"
            return ProbeResult("deepseek", False, detail, None, now, {
                "installed": na, "authenticated": dimension("not_checked", "provider not reachable"),
                "reachable": dimension("no", detail),
                "model_accessible": dimension("not_checked", "provider not reachable"),
            })  # fmt: skip
        latency = (time.perf_counter() - start) * 1000
        reachable = dimension("yes", f"/models answered HTTP {response.status_code}")
        if response.status_code in (401, 403):
            detail = f"key rejected (HTTP {response.status_code})"
            return ProbeResult("deepseek", False, detail, latency, now, {
                "installed": na, "authenticated": dimension("no", detail), "reachable": reachable,
                "model_accessible": dimension("not_checked", "key rejected"),
            })  # fmt: skip
        if response.status_code != 200:
            detail = f"provider answered HTTP {response.status_code}"
            return ProbeResult("deepseek", False, detail, latency, now, {
                "installed": na, "authenticated": dimension("unverified", detail),
                "reachable": reachable, "model_accessible": dimension("unverified", detail),
            })  # fmt: skip
        authenticated = dimension(
            "unverified",
            "/models answers without a valid key, so a 200 does not prove the key; "
            "only a (paid) model call could",
        )
        listed = _listed_models(response)
        model = deepseek.api.model
        if listed is not None and model and model not in listed:
            detail = f"endpoint reachable, but model {model!r} is not listed"
            return ProbeResult("deepseek", False, detail, latency, now, {
                "installed": na, "authenticated": authenticated, "reachable": reachable,
                "model_accessible": dimension("no", f"{model} is not in the provider's catalogue"),
            })  # fmt: skip
        model_state = dimension(
            "unverified",
            f"{model} is listed in the catalogue (listed is not proof of access with this key)"
            if listed is not None
            else "the catalogue could not be read",
        )
        return ProbeResult(
            "deepseek", True,
            "endpoint reachable and model listed (no tokens used); key not verified",
            latency, now,
            {"installed": na, "authenticated": authenticated, "reachable": reachable,
             "model_accessible": model_state},
        )  # fmt: skip


def _listed_models(response: httpx.Response) -> set[str] | None:
    try:
        data: Any = response.json()
    except ValueError:
        return None
    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return None
    return {str(item.get("id")) for item in items if isinstance(item, dict) and item.get("id")}
