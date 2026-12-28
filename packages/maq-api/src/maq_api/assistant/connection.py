"""The connection to the model provider: what is allowed, and what is really connected.

Two constants, like the trading locks: a reviewed code change with the operator's written decision, never a setting.

* ``CONNECTION_RELEASED``: no process, request or sign-in to a provider exists for the assistant while it is False. Released by the
  operator's decision OD-59 for one route: the official Claude Code program with the operator's own subscription, in a container of its own.
* ``API_BILLING_RELEASED``: the assistant never uses an API key. No automatic change to paid use, whatever the settings say.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from threading import Event
from typing import Any, Final, Protocol

CONNECTION_RELEASED: Final = True
API_BILLING_RELEASED: Final = False
NOT_RELEASED_REASON: Final = "provider_terms_open"

METHODS: Final = ("claude_code_subscription", "mcp_client", "anthropic_api")


@dataclass(frozen=True)
class TurnRequest:
    """All a runtime gets: no credential, no address, no database."""

    turn_id: str
    conversation_id: str
    kind: str
    text: str
    page: str | None
    instructions: str
    model: str | None
    reasoning: str
    resume: str | None
    tools: list[dict[str, Any]]
    #: (tool name, arguments) -> the tool's answer; the server checks every call again
    call_tool: Callable[[str, dict[str, Any]], dict[str, Any]]
    cancelled: Event
    #: the last messages of the chat, used only when the client no longer holds its session
    history: str = ""


@dataclass(frozen=True)
class RuntimeEvent:
    """``text`` | ``session`` | ``limit`` (with ``resets_at``) | ``failed`` (with a ``code``)."""

    type: str
    text: str = ""
    code: str | None = None
    resets_at: datetime | None = None
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Probe:
    """The result of a free check: never a prompt."""

    connected: bool
    code: str
    runtime_version: str | None = None
    model: str | None = None
    models: tuple[str, ...] = ()
    billing: str = "unknown"  # subscription | api | unknown
    plan: str | None = None
    login_ends_at: datetime | None = None


class Runtime(Protocol):
    """A provider client (``claude_code.ClaudeCode``). It runs only while ``CONNECTION_RELEASED``."""

    def probe(self, fresh: bool = False) -> Probe: ...

    def run(self, request: TurnRequest) -> Iterator[RuntimeEvent]: ...

    def keep(self, sessions: list[str]) -> None: ...

    def stop(self, turn_id: str) -> None: ...
