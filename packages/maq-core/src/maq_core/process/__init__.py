"""Safe execution of provider CLIs (Phase 3.2a / M2, ADR-0015 §11-13)."""

from maq_core.process.environment import child_environment, is_forbidden
from maq_core.process.resolve import (
    ResolutionError,
    ResolvedExecutable,
    find_on_path,
    resolve_executable,
    sha256_file,
)
from maq_core.process.runner import CliResult, CliRunError, CliRunner, classify_failure, redact_text
from maq_core.process.templates import (
    PROBE_CODEX_LOGIN,
    PROBE_VERSION,
    PROVIDER_TEMPLATES,
    Template,
    TemplateError,
    approved_template,
)

__all__ = [
    "PROBE_CODEX_LOGIN",
    "PROBE_VERSION",
    "PROVIDER_TEMPLATES",
    "CliResult",
    "CliRunError",
    "CliRunner",
    "ResolutionError",
    "ResolvedExecutable",
    "Template",
    "TemplateError",
    "approved_template",
    "child_environment",
    "classify_failure",
    "find_on_path",
    "is_forbidden",
    "redact_text",
    "resolve_executable",
    "sha256_file",
]
