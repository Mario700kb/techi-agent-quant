"""The client of the assistant's Claude Code container (``docker/assistant/runner.py``; docs/phase-3/AI_ASSISTANT.md, section 2).

The api asks, reads the answer as it arrives and answers the tool calls itself; the container opens no connection to the api. No
credential passes here: the operator signs in inside the container, in the provider's own program.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import time
from collections.abc import Callable, Iterator
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import httpx

from maq_api.assistant.connection import Probe, RuntimeEvent, TurnRequest

log = logging.getLogger(__name__)

#: a name inside the Docker network and a port: never an address, a path or another host
URL: Final = re.compile(r"^http://(techi-assistant|127\.0\.0\.1):[0-9]{2,5}$")
QUIET_SECONDS: Final = 30.0  # the container writes at least every 5 seconds
#: the api runs the engines: whatever the container sends, an answer ends in time and stays small
STREAM_SECONDS: Final = 320.0
ASK_SECONDS: Final = 45.0
STOP_SECONDS: Final = 5.0
MAX_LINE: Final = 1024 * 1024
MAX_STREAM: Final = 8 * 1024 * 1024
MAX_REPLY: Final = 64 * 1024
LINK: Final = "assistant-link"
MODELS: Final = frozenset({"opus", "sonnet", "haiku"})


def link_token(state: Path) -> str:
    """The shared token of the two containers, made once: the runner reads this one folder and nothing else of the state."""
    folder = state / LINK
    folder.mkdir(mode=0o750, parents=True, exist_ok=True)
    path = folder / "token"
    if not path.exists():  # written beside it and put in place whole: an interrupted start leaves no half token
        new = folder / f".token-{secrets.token_hex(4)}"
        try:
            with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640), "w") as handle:
                handle.write(secrets.token_hex(32))
            new.chmod(0o640)  # whatever the umask says: the runner reads it through its group
            with suppress(FileExistsError):
                os.link(new, path)
        finally:
            new.unlink(missing_ok=True)
    token = path.read_text("ascii").strip()
    if len(token) < 32:
        raise ValueError("the link token is damaged")
    return token


def when(value: Any) -> datetime | None:
    """ISO text, or seconds / milliseconds since 1970."""
    try:
        if isinstance(value, str):
            at = datetime.fromisoformat(value)
            return at if at.tzinfo else at.replace(tzinfo=UTC)
        if isinstance(value, int | float) and not isinstance(value, bool):
            return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, UTC)
    except (ValueError, OverflowError, OSError):
        pass
    return None


class TooMuch(ValueError):
    """The container sent more, or for longer, than an answer can be."""


def lines(answer: httpx.Response, cancelled: Callable[[], bool], seconds: float, line: int = MAX_LINE, total: int = MAX_STREAM) -> Iterator[bytes]:
    """The lines of an answer, with a limit for one line, for all of them and for the time. Ends without a word once it is cancelled."""
    if answer.headers.get("Content-Encoding", "identity") != "identity":  # a small compressed body could unfold past every limit
        raise TooMuch("a compressed answer")
    until, rest, size = time.monotonic() + seconds, bytearray(), 0
    for chunk in answer.iter_raw():
        if cancelled():
            return
        size += len(chunk)
        rest += chunk
        if size > total or time.monotonic() > until:
            raise TooMuch("the answer is too long")
        while (end := rest.find(b"\n")) >= 0:
            yield bytes(rest[:end])
            del rest[: end + 1]
        if len(rest) > line:
            raise TooMuch("a line is too long")
    if rest:
        yield bytes(rest)


class ClaudeCode:
    def __init__(self, url: str, token: str, transport: httpx.BaseTransport | None = None) -> None:
        if not URL.fullmatch(url):
            raise ValueError("the assistant's address must be its container's name and port")
        self._http = httpx.Client(base_url=url, headers={"Authorization": f"Bearer {token}", "Accept-Encoding": "identity"}, timeout=httpx.Timeout(40.0, connect=5.0),
                                  trust_env=False, follow_redirects=False, transport=transport)  # fmt: skip
        self.model: str | None = None

    def _ask(self, path: str, body: dict[str, Any], seconds: float | None = None) -> Any:
        """One small question. Raises when the container refuses it, or answers too much or too slowly."""
        seconds = seconds or ASK_SECONDS
        with self._http.stream("POST", path, json=body, timeout=httpx.Timeout(seconds, connect=5.0)) as answer:
            answer.raise_for_status()
            said = b"".join(lines(answer, lambda: False, seconds, MAX_REPLY, MAX_REPLY))
        return json.loads(said or b"null")

    def probe(self, fresh: bool = False) -> Probe:
        try:
            d = self._ask("/v1/status", {"fresh": fresh})
            if not isinstance(d, dict):
                raise ValueError("not a state")
        except (httpx.HTTPError, ValueError) as error:
            log.info("the assistant's container did not answer (%s)", type(error).__name__)
            return Probe(False, "runtime_unreachable")
        offered = d.get("models")
        version, plan = (str(d[key])[:40] if d.get(key) else None for key in ("version", "plan"))
        return Probe(d.get("connected") is True, str(d.get("code"))[:40], version, self.model,
                     tuple(m for m in offered if isinstance(m, str) and m in MODELS) if isinstance(offered, list) else (),
                     str(d.get("billing"))[:40], plan, when(d.get("login_ends_at")))  # fmt: skip

    def keep(self, sessions: list[str]) -> None:
        """Transcripts of deleted chats leave the container too."""
        with suppress(httpx.HTTPError, ValueError):
            self._ask("/v1/keep", {"sessions": sessions})

    def stop(self, turn_id: str) -> None:
        """Ends the program of this answer now; an answer that has ended already is no error."""
        with suppress(httpx.HTTPError, ValueError):
            self._ask("/v1/stop", {"turn_id": turn_id}, STOP_SECONDS)

    def run(self, request: TurnRequest) -> Iterator[RuntimeEvent]:
        body = {"turn_id": request.turn_id, "text": request.text if request.page is None else f"{request.text}\n\n(Open page: {request.page})",
                "instructions": request.instructions, "history": request.history, "model": request.model, "effort": request.reasoning,
                "resume": request.resume, "tools": [{k: t[k] for k in ("name", "title", "description", "inputSchema", "annotations")} for t in request.tools]}  # fmt: skip
        ended = False
        try:
            with self._http.stream(
                "POST", "/v1/turn", json=body, timeout=httpx.Timeout(QUIET_SECONDS, connect=5.0)
            ) as answer:
                if answer.status_code != 200:
                    ended = True
                    yield RuntimeEvent(
                        "failed",
                        code="runtime_busy" if answer.status_code == 409 else "runtime_failed",
                    )
                    return
                for line in lines(answer, request.cancelled.is_set, STREAM_SECONDS):
                    if request.cancelled.is_set():
                        return
                    event = json.loads(line) if line.strip() else {}
                    if not isinstance(event, dict):
                        raise ValueError("not an event")
                    kind = event.get("type")
                    if kind == "text":
                        yield RuntimeEvent("text", str(event.get("text") or ""))
                    elif kind == "tool":
                        given = event.get("arguments")
                        result = request.call_tool(str(event.get("name")), given if isinstance(given, dict) else {})
                        with suppress(httpx.HTTPStatusError):  # the program no longer waits for it
                            self._ask("/v1/answer", {"turn_id": request.turn_id, "call_id": event.get("id"), "answer": result})
                    elif kind == "session":
                        self.model = str(event["model"])[:64] if event.get("model") else None
                        yield RuntimeEvent(
                            "session", str(event.get("text") or ""), details={"model": self.model}
                        )
                    elif kind == "limit":
                        ended = True
                        yield RuntimeEvent(
                            "limit",
                            code=str(event.get("code")),
                            resets_at=when(event.get("resets_at")),
                        )
                        return
                    elif kind == "failed":
                        ended = True
                        yield RuntimeEvent("failed", code=str(event.get("code")))
                        return
                    elif kind == "end":
                        ended = True
                        return
                if not request.cancelled.is_set():
                    yield RuntimeEvent("failed", code="runtime_failed")  # cut off without an end
        except httpx.HTTPError as error:
            log.warning("the assistant's container broke off (%s)", type(error).__name__)
            yield RuntimeEvent("failed", code="runtime_unreachable")
        except ValueError as error:  # it is there, but what it says makes no sense
            log.warning("the assistant's container sent a wrong answer (%s)", type(error).__name__)
            yield RuntimeEvent("failed", code="runtime_failed")
        finally:
            if not ended:  # stopped here: the program must not go on alone
                self.stop(request.turn_id)


def client(url: str | None, state: Path | None) -> ClaudeCode | None:
    """None whenever something is missing or wrong: the assistant never stops the api, which runs the engines, from starting."""
    if url is None or state is None:
        return None
    try:
        return ClaudeCode(url, link_token(state))
    except (OSError, ValueError) as error:
        log.error("the assistant's client is off (%s)", type(error).__name__)
        return None
