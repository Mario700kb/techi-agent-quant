"""CLI-backed agent wrapper.

Phase 3.2a / M2 (B7): every call goes through ``maq_core.process.CliRunner``: no shell on any
OS, an executable pinned at construction (absolute path + SHA-256, never re-resolved), an
approved argument template, the prompt on stdin only, an allowlisted child environment and a
verified process-tree kill on timeout.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from agents.base_agent import AgentConfig, BaseAgent
from agents.json_utils import extract_json_object
from agents.prompt_builder import build_prompt
from agents.schema_validator import validate_signal
from agents.tool_loop import run_tool_loop
from maq_core.process import (
    CliRunError,
    CliRunner,
    ResolutionError,
    ResolvedExecutable,
    Template,
    TemplateError,
    approved_template,
    resolve_executable,
)

MIN_TIMEOUT_SECONDS = 5
MAX_TIMEOUT_SECONDS = 900


class CLICompletionAgent(BaseAgent):
    def __init__(
        self,
        config: AgentConfig,
        schema: dict[str, Any],
        system_prompt: str,
        command: str,
        args: list[str] | None = None,
        timeout_seconds: int = 60,
        response_json_field: str | None = None,
        tool_config: dict[str, Any] | None = None,
        mt5_config: dict[str, Any] | None = None,
        *,
        template: Template | None = None,
        executable: ResolvedExecutable | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(config, schema, system_prompt)
        self.command = command
        self.args = args or []
        self.timeout_seconds = max(
            MIN_TIMEOUT_SECONDS, min(MAX_TIMEOUT_SECONDS, int(timeout_seconds))
        )
        self.response_json_field = response_json_field
        self.tool_config = tool_config or {}
        self.mt5_config = mt5_config or {}
        self.last_prompt: str | None = None
        self.last_raw_response: str | None = None
        # Resolve once, now. A failure is reported on use (the loop records the agent as failed).
        self._setup_error: CliRunError | None = None
        self.template: Template | None = None
        self.runner: CliRunner | None = None
        try:
            self.template = template or approved_template(config.name, self.args)
            resolved = executable or resolve_executable(command)
            self.runner = CliRunner(config.name, resolved, environ=environ)
        except (TemplateError, ResolutionError) as error:
            self._setup_error = CliRunError(error.code, str(error))

    def _run_cli(self, prompt: str) -> str:
        if self._setup_error is not None or self.runner is None or self.template is None:
            raise self._setup_error or CliRunError("cli_error", "CLI agent is not configured")
        result = self.runner.run(
            self.template,
            stdin_text=prompt,
            timeout=self.timeout_seconds,
            model=self.model if self.template.uses_model else None,
            allowed_models={self.model},
        )
        if result.code == "timeout":
            raise CliRunError("timeout", f"CLI timed out after {self.timeout_seconds}s", result)
        if not result.ok:
            raise CliRunError(
                result.code,
                f"CLI command failed ({result.exit_code}): {result.stderr_tail.strip()}",
                result,
            )
        output_text = result.output
        if self.response_json_field:
            try:
                payload = json.loads(output_text)
            except ValueError as error:
                raise CliRunError("invalid_output", "CLI output is not JSON", result) from error
            if not isinstance(payload, dict):
                raise CliRunError("invalid_output", "CLI output is not a JSON object", result)
            output_text = str(payload.get(self.response_json_field, "")).strip()
        return output_text

    def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        prompt = build_prompt(snapshot, self.schema)
        tool_cfg = self.tool_config.get("tool_calls", {})

        def complete(user_prompt: str) -> str:
            full_prompt = f"{self.system_prompt}\n\n{user_prompt}"
            self.last_prompt = full_prompt
            return self._run_cli(full_prompt)

        output, parsed = run_tool_loop(
            complete=complete,
            base_prompt=prompt,
            tool_cfg=tool_cfg,
            mt5_cfg=self.mt5_config,
        )
        self.last_raw_response = output
        signal = parsed if parsed is not None else extract_json_object(output)
        validate_signal(signal, self.schema)
        signal["model"] = self.name
        return signal
