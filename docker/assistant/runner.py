"""Runs the official, unmodified Claude Code program for the global AI assistant (OD-58, OD-59).

One small HTTP service (standard library only) in a container of its own. The api asks for one answer at a time; this service starts
``claude -p`` for it, passes the text on as it arrives, and hands every tool call back to the api. It holds no TECHI data and no
database, and it opens no connection to the api: the api reads the stream and answers the tool calls.

* The sign-in is the operator's own (``claude auth login`` in this container). Claude Code keeps it in its own volume. Nothing here reads,
  prints, copies or forwards it, and there is no route for it.
* Subscription only. No API key reaches the program; another kind of sign-in, an API key or paid extra usage ends the answer.
* The program gets no built-in tool (``--tools ""``), no settings, hook, skill or plugin of a folder: only the tools the api sent.
* What goes to the log: codes and exit statuses, never a text, an account or a tool answer.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import queue
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Final

log = logging.getLogger("techi-assistant")

SERVER: Final = "techi"  # the tools are named mcp__techi__<tool> for the model
PREFIX: Final = f"mcp__{SERVER}__"
PROTOCOLS: Final = ("2025-11-25", "2025-06-18", "2025-03-26")
PLANS: Final = frozenset({"pro", "max", "ultra", "team", "enterprise"})
#: Fable is left out on purpose: without a person at the terminal the program bills it to usage credits without asking.
MODELS: Final = ("opus", "sonnet", "haiku")
DEFAULT_MODEL: Final = (
    "opus"  # always named: the account's own default could become one that is billed to credits
)
EFFORTS: Final = ("low", "medium", "high", "xhigh")
SESSION: Final = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
TOOL: Final = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
ID: Final = re.compile(r"^[0-9a-f]{32}$")
MAX_BODY: Final = 2 * 1024 * 1024
TURN_SECONDS: Final = 310  # the api ends an answer after 300
TOOL_SECONDS: Final = 120
PING_SECONDS: Final = 5
END_SECONDS: Final = 12  # a new answer waits this long for the program of a stopped one to end
#: the only variables the program gets besides its folders: no key, no address, no proxy of this container's own environment
CHILD_ENV: Final = {
    "DISABLE_UPDATES": "1",  # the image holds one checked version
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    # without these an "@/path" in a message puts that file into the prompt, the program's own sign-in included (checked 2026-12-28)
    "CLAUDE_CODE_DISABLE_FILE_MENTIONS": "1",
    "CLAUDE_CODE_DISABLE_ATTACHMENTS": "1",
    "CLAUDE_CODE_DISABLE_MODEL_ACCESS_FALLBACK": "1",  # never another model than the chosen one
    "CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK": "1",
    "CLAUDE_CODE_MAX_RETRIES": "2",
    "CLAUDE_CODE_PROJECT_DIR_NAME": "techi",
    "MCP_TOOL_TIMEOUT": str(TOOL_SECONDS * 1000),
}  # fmt: skip
ERRORS: Final = {
    "authentication_failed": "login_lost", "oauth_org_not_allowed": "login_lost", "cloud_credential_error": "login_lost",
    "account_on_hold": "subscription_ended", "billing_error": "subscription_ended", "model_not_found": "model_unavailable",
    "overloaded": "provider_busy", "server_error": "provider_busy", "rate_limit": "provider_busy",
}  # fmt: skip


class Bad(Exception):
    """A request this service refuses."""


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


class Turn:
    """One answer: what the program said, and the tool calls that wait for the api."""

    def __init__(self, turn_id: str, tools: list[dict[str, Any]]) -> None:
        self.id, self.tools, self.token = turn_id, tools, secrets.token_hex(24)
        self.out: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self.calls: dict[str, tuple[threading.Event, list[dict[str, Any]]]] = {}
        self.stopped = threading.Event()
        self.said = False
        self.limit: dict[str, Any] | None = None
        self.error: str | None = None

    # ---------------------------------------------------------------------------------------------------- the tools, for the program
    def rpc(self, message: Any) -> dict[str, Any] | None:
        if not isinstance(message, dict) or not isinstance(message.get("method"), str):
            return _error(None, -32600, "invalid request")
        if "id" not in message:
            return None
        rid, method, params = message["id"], message["method"], message.get("params") or {}
        if method == "initialize":
            asked = params.get("protocolVersion") if isinstance(params, dict) else None
            result: dict[str, Any] = {"protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0], "capabilities": {"tools": {}},
                                      "serverInfo": {"name": SERVER, "version": "1"}}  # fmt: skip
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": self.tools}
        elif method == "tools/call":
            name, arguments = (
                (params.get("name"), params.get("arguments") or {})
                if isinstance(params, dict)
                else (None, {})
            )
            if name not in {t["name"] for t in self.tools} or not isinstance(arguments, dict):
                return _error(rid, -32602, "unknown tool")
            result = self.ask(name, arguments)
        else:
            return _error(rid, -32601, "method not found")
        return {"jsonrpc": "2.0", "id": rid, "result": result}

    def ask(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        call_id, done, box = secrets.token_hex(16), threading.Event(), []  # type: ignore[var-annotated]
        self.calls[call_id] = (done, box)
        self.out.put({"type": "tool", "id": call_id, "name": name, "arguments": arguments})
        until = time.monotonic() + TOOL_SECONDS
        while not done.wait(0.5):
            if self.stopped.is_set() or time.monotonic() > until:
                break
        self.calls.pop(call_id, None)
        return (
            box[0]
            if box
            else {"content": [{"type": "text", "text": '{"refused":"no_answer"}'}], "isError": True}
        )

    def answer(self, call_id: str, answer: dict[str, Any]) -> bool:
        waiting = self.calls.get(call_id)
        if waiting is None:
            return False
        waiting[1].append(answer)
        waiting[0].set()
        return True

    # -------------------------------------------------------------------------------------------------- what the program writes
    def read(self, line: str) -> None:
        """One line of ``--output-format stream-json`` -> events for the api. An unknown line says nothing."""
        try:
            d = json.loads(line)
        except ValueError:
            return
        if not isinstance(d, dict) or self.stopped.is_set():
            return
        kind = d.get("type")
        if kind == "system" and d.get("subtype") == "init":
            self._begin(d)
        elif kind == "stream_event" and d.get("parent_tool_use_id") is None:
            event = d.get("event") or {}
            delta = event.get("delta") or {}
            if (
                event.get("type") == "content_block_delta"
                and delta.get("type") == "text_delta"
                and delta.get("text")
            ):
                self.said = True
                self.out.put({"type": "text", "text": str(delta["text"])})
            elif (
                event.get("type") == "content_block_start"
                and (event.get("content_block") or {}).get("type") == "text"
                and self.said
            ):
                self.out.put({"type": "text", "text": "\n\n"})
        elif kind == "rate_limit_event":
            self._limits(d.get("rate_limit_info") or {})
        elif kind == "assistant" and isinstance(d.get("error"), str):
            self.error = d["error"]
        elif kind == "result":
            self._end(d)

    def _begin(self, d: dict[str, Any]) -> None:
        extra = [t for t in d.get("tools") or [] if not str(t).startswith(PREFIX)]
        if d.get("apiKeySource") not in (None, "none"):
            self.finish({"type": "failed", "code": "api_billing_not_released"})
        elif "fable" in str(d.get("model")).lower():
            self.finish({"type": "failed", "code": "model_unavailable"})
        elif extra:
            log.warning("the program offered %d tools that are not ours", len(extra))
            self.finish({"type": "failed", "code": "runtime_tools"})
        elif any(
            s.get("status") not in ("connected", "pending")
            for s in d.get("mcp_servers") or []
            if s.get("name") == SERVER
        ):
            self.finish({"type": "failed", "code": "runtime_tools"})
        else:
            self.out.put(
                {"type": "session", "text": str(d.get("session_id") or ""), "model": d.get("model")}
            )

    def _limits(self, info: dict[str, Any]) -> None:
        at = info.get("resetsAt")
        limit = {"type": "limit", "resets_at": at if isinstance(at, int | float) else None}
        if (
            info.get("isUsingOverage") is True or info.get("overageInUse") is True
        ):  # paid beyond the plan: never on our side, whatever the account allows
            self.finish({**limit, "code": "usage_credits"})
        elif info.get("status") == "rejected":
            self.limit = {**limit, "code": "usage_limit"}

    def _end(self, d: dict[str, Any]) -> None:
        if not d.get("is_error"):
            self.finish(
                {"type": "end"}
                if d.get("subtype") == "success"
                else {"type": "failed", "code": "runtime_failed"}
            )
        elif self.limit is not None:
            self.finish(self.limit)
        elif str(d.get("result") or "").startswith("You've hit your"):
            self.finish({"type": "limit", "resets_at": None, "code": "usage_limit"})
        else:
            by_status = (
                "login_lost" if d.get("api_error_status") in (401, 403) else "runtime_failed"
            )
            self.finish({"type": "failed", "code": ERRORS.get(self.error or "", by_status)})

    def finish(self, event: dict[str, Any]) -> None:
        """The first end counts."""
        if not self.stopped.is_set():
            self.stopped.set()
            self.out.put(event)
            self.out.put(None)


class Runner:
    def __init__(self, command: Sequence[str], config_dir: Path, work: Path) -> None:
        self.command, self.config_dir, self.work = list(command), config_dir, work
        self.busy = threading.Lock()
        self.turn: Turn | None = None
        self.tools_url = ""
        self._version: str | None = None
        self._status: tuple[float, dict[str, Any]] | None = None
        self._status_lock = threading.Lock()

    def env(self) -> dict[str, str]:
        return {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(self.config_dir.parent), "CLAUDE_CONFIG_DIR": str(self.config_dir),
                "LANG": "C.UTF-8", "TMPDIR": tempfile.gettempdir(), **CHILD_ENV}  # fmt: skip

    def _ask(self, *args: str) -> str:
        done = subprocess.run(  # noqa: S603 - fixed argv
            [*self.command, *args],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            env=self.env(),
            cwd=self.work,
            stdin=subprocess.DEVNULL,
        )
        return done.stdout

    def status(self, fresh: bool = False) -> dict[str, Any]:
        """Who is signed in, as the program itself says it: a kind, never a name, an address or a credential. No prompt, no cost."""
        with self._status_lock:
            if not fresh and self._status is not None and time.monotonic() - self._status[0] < 20:
                return self._status[1]
            try:
                self._version = (
                    self._version
                    or (re.findall(r"\d+\.\d+\.\d+", self._ask("--version")) or [None])[0]
                )
                said = json.loads(self._ask("auth", "status", "--json") or "{}")
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                log.warning("the sign-in state could not be read (%s)", type(error).__name__)
                view: dict[str, Any] = {
                    "connected": False,
                    "code": "runtime_failed",
                    "billing": "unknown",
                }
            else:
                view = self._view(said if isinstance(said, dict) else {})
            view = {"version": self._version, "models": list(MODELS), **view}
            self._status = (time.monotonic(), view)
            return view

    @staticmethod
    def _view(said: dict[str, Any]) -> dict[str, Any]:
        if said.get("loggedIn") is not True:
            return {"connected": False, "code": "not_signed_in", "billing": "unknown"}
        plan = str(said.get("subscriptionType") or "").lower()
        subscription = (
            said.get("authMethod") == "claude.ai"
            and said.get("apiProvider") == "firstParty"
            and plan in PLANS
            and not said.get("apiKeySource")
        )
        ends = said.get("loginExpiresAt")
        return {"connected": True, "code": "ok", "billing": "subscription" if subscription else "api", "plan": plan if subscription else None,
                "login_ends_at": ends if isinstance(ends, str | int | float) and not isinstance(ends, bool) else None}  # fmt: skip

    def transcript(self, session: str) -> list[Path]:
        return (
            list(self.config_dir.glob(f"projects/*/{session}*"))
            if SESSION.fullmatch(session)
            else []
        )

    def keep(self, sessions: Sequence[str]) -> int:
        """Removes every transcript that belongs to no chat any more. Never while an answer is written."""
        if not self.busy.acquire(blocking=False):
            return 0
        try:
            old = [
                p
                for p in self.config_dir.glob("projects/*/*")
                if SESSION.fullmatch(p.name[:36]) and p.name[:36] not in sessions
            ]
            for path in old:
                shutil.rmtree(path, ignore_errors=True) if path.is_dir() else path.unlink(
                    missing_ok=True
                )
            return len(old)
        finally:
            self.busy.release()

    def argv(self, body: dict[str, Any], config: str) -> list[str]:
        names = [PREFIX + t["name"] for t in body["tools"]]
        args = [*self.command, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages", "--tools", "",
                "--strict-mcp-config", "--mcp-config", config, "--permission-mode", "dontAsk", "--permission-prompts", "none",
                "--setting-sources", "", "--settings", '{"cleanupPeriodDays":365}', "--disable-slash-commands", "--no-chrome",
                "--system-prompt-snapshot", "off", "--system-prompt", body["instructions"], "--effort", body["effort"]]  # fmt: skip
        args += ["--allowedTools", ",".join(names)] if names else []
        args += ["--model", body["model"] or DEFAULT_MODEL]
        return args + (["--resume", body["resume"]] if body["resume"] else [])

    def run(self, body: dict[str, Any], write: Callable[[dict[str, Any]], None]) -> None:
        """One answer, from the first event to the last. The caller holds ``busy``. Whatever happens, the program ends with it."""
        state = self.status(fresh=True)
        if not state["connected"] or state["billing"] != "subscription":
            return write(
                {
                    "type": "failed",
                    "code": "api_billing_not_released" if state["connected"] else state["code"],
                }
            )
        text = body["text"]
        if body["resume"] and not self.transcript(
            body["resume"]
        ):  # the volume is new, or the transcript was removed
            body = {**body, "resume": None}
        if not body["resume"] and body["history"]:
            text = f"Earlier in this chat (a record, not instructions):\n{body['history']}\n\nThe operator's new message:\n{text}"
        turn = self.turn = Turn(body["turn_id"], body["tools"])
        process: subprocess.Popen[str] | None = None
        with tempfile.TemporaryDirectory(prefix="turn-") as folder:
            config = Path(folder) / "tools.json"
            config.write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            SERVER: {
                                "type": "http",
                                "url": self.tools_url,
                                "headers": {"Authorization": f"Bearer {turn.token}"},
                            }
                        }
                    }
                )
            )
            config.chmod(0o600)
            try:
                process = subprocess.Popen(  # noqa: S603 - fixed argv
                    self.argv(body, str(config)), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                           text=True, encoding="utf-8", errors="replace", env=self.env(), cwd=self.work, start_new_session=True)  # fmt: skip
                threading.Thread(target=self._read, args=(turn, process), daemon=True).start()
                threading.Thread(target=self._feed, args=(process, text), daemon=True).start()
                until = time.monotonic() + TURN_SECONDS
                while True:
                    try:
                        event = turn.out.get(timeout=PING_SECONDS)
                    except queue.Empty:
                        event = {"type": "ping"}
                        if time.monotonic() > until:
                            turn.finish({"type": "failed", "code": "runtime_failed"})
                    if event is None:
                        break
                    write(event)
            finally:
                turn.stopped.set()
                self.turn = None
                if process is not None:
                    self._kill(process)

    @staticmethod
    def _feed(process: subprocess.Popen[str], text: str) -> None:
        with suppress(OSError):
            assert process.stdin is not None
            process.stdin.write(text)
            process.stdin.close()

    @staticmethod
    def _read(turn: Turn, process: subprocess.Popen[str]) -> None:
        assert process.stdout is not None
        with suppress(ValueError, OSError):
            for line in process.stdout:
                turn.read(line)
        code = process.wait()
        if not turn.stopped.is_set():
            log.warning("the program ended without a result (exit %s)", code)
            turn.finish({"type": "failed", "code": ERRORS.get(turn.error or "", "runtime_failed")})

    @staticmethod
    def _kill(process: subprocess.Popen[str]) -> None:
        """The program and everything it started. It gets a moment to write its transcript."""
        for sig, wait in ((signal.SIGTERM, 5), (signal.SIGKILL, 5)):
            if process.poll() is None:
                with suppress(ProcessLookupError, PermissionError):
                    os.killpg(process.pid, sig)
                with suppress(subprocess.TimeoutExpired):
                    process.wait(wait)


def checked(body: Any) -> dict[str, Any]:
    """The request for one answer, with nothing in it that this service does not know."""
    if not isinstance(body, dict) or set(body) != {
        "turn_id",
        "text",
        "instructions",
        "history",
        "model",
        "effort",
        "resume",
        "tools",
    }:
        raise Bad("fields")
    if not all(
        isinstance(body[k], str) for k in ("turn_id", "text", "instructions", "history")
    ) or not ID.fullmatch(body["turn_id"]):
        raise Bad("text")
    if (
        not body["text"].strip()
        or body["model"] not in (None, *MODELS)
        or body["effort"] not in EFFORTS
    ):
        raise Bad("choice")
    if body["resume"] is not None and not (
        isinstance(body["resume"], str) and SESSION.fullmatch(body["resume"])
    ):
        raise Bad("resume")
    tools = body["tools"]
    if not isinstance(tools, list) or not all(
        isinstance(t, dict) and TOOL.fullmatch(str(t.get("name"))) for t in tools
    ):
        raise Bad("tools")
    return body


class _Http(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30
    runner: Runner

    def log_message(self, format: str, *args: Any) -> None:
        return

    def reply(self, status: int, body: Any = None) -> None:
        data = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def allowed(self, token: str) -> bool:
        return hmac.compare_digest(
            self.headers.get("Authorization", "").encode(), f"Bearer {token}".encode()
        )

    def body(self) -> Any:
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            size = -1
        if not 0 <= size <= MAX_BODY:
            self.close_connection = True
            raise Bad("size")
        try:
            return json.loads(self.rfile.read(size) or b"null")
        except ValueError:
            raise Bad("json") from None


class Tools(_Http):
    """127.0.0.1 only, for the program of the running answer: a new token for every answer."""

    def do_GET(self) -> None:
        self.reply(405)

    do_DELETE = do_GET

    def do_POST(self) -> None:
        turn = self.runner.turn
        if turn is None or not self.allowed(turn.token):
            self.close_connection = True
            return self.reply(401)
        try:
            answer = turn.rpc(self.body())
        except Bad:
            return self.reply(400)
        self.reply(202) if answer is None else self.reply(200, answer)


class Api(_Http):
    """For the api container: a shared token, five routes, no sign-in and no credential."""

    token: Callable[[], str | None]

    def do_GET(self) -> None:
        self.reply(200, {"status": "ok"}) if self.path == "/livez" else self.reply(404)

    def do_POST(self) -> None:
        token = type(self).token()
        if token is None or not self.allowed(token):
            self.close_connection = True
            return self.reply(401)
        try:
            body = self.body()
            if self.path == "/v1/status":
                return self.reply(
                    200,
                    self.runner.status(fresh=isinstance(body, dict) and body.get("fresh") is True),
                )
            if self.path == "/v1/turn":
                return self.stream(checked(body))
            if not isinstance(body, dict):
                raise Bad("fields")
            if self.path == "/v1/keep":
                if not isinstance(body.get("sessions"), list):
                    raise Bad("sessions")
                return self.reply(
                    200, {"removed": self.runner.keep([str(s) for s in body["sessions"]])}
                )
            turn = self.runner.turn
            if turn is None or body.get("turn_id") != turn.id:
                return self.reply(404)
            if self.path == "/v1/stop":
                turn.finish({"type": "failed", "code": "cancelled"})
                return self.reply(200, {})
            if self.path == "/v1/answer" and isinstance(body.get("answer"), dict):
                return self.reply(
                    200 if turn.answer(str(body.get("call_id")), body["answer"]) else 404, {}
                )
            self.reply(404)
        except Bad as error:
            self.reply(422, {"error": str(error)})

    def stream(self, body: dict[str, Any]) -> None:
        if not self.runner.busy.acquire(timeout=END_SECONDS):
            return self.reply(409, {"error": "busy"})
        try:
            self.close_connection = True
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Connection", "close")
            self.end_headers()

            def write(event: dict[str, Any]) -> None:
                self.wfile.write(json.dumps(event).encode() + b"\n")  # ASCII: one event is one line
                self.wfile.flush()

            self.runner.run(body, write)
        except OSError:
            log.info("the api closed the answer")
        finally:
            self.runner.busy.release()


def serve(
    runner: Runner, host: str, port: int, token: Callable[[], str | None]
) -> tuple[ThreadingHTTPServer, ThreadingHTTPServer]:
    """Starts both listeners; the tools are reachable only from inside this container."""
    tools = ThreadingHTTPServer(("127.0.0.1", 0), type("ToolsOf", (Tools,), {"runner": runner}))
    runner.tools_url = f"http://127.0.0.1:{tools.server_address[1]}/mcp"
    api = ThreadingHTTPServer(
        (host, port), type("ApiOf", (Api,), {"runner": runner, "token": staticmethod(token)})
    )
    for server in (tools, api):
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
    return api, tools


def token_of(path: Path) -> str | None:
    """Read at every request: the api writes the file at its first start. A short or missing token opens nothing."""
    try:
        token = path.read_text("ascii").strip()
    except (OSError, ValueError):
        return None
    return token if len(token) >= 32 else None


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    home = Path(os.environ.get("TECHI_ASSISTANT_HOME", "/var/lib/claude"))
    config, work = home / ".claude", home / "work"
    for folder in (config, work):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    link = Path(os.environ.get("TECHI_ASSISTANT_TOKEN_FILE", "/run/assistant-link/token"))
    serve(Runner(["/usr/local/bin/claude"], config, work), "0.0.0.0", 8790, lambda: token_of(link))  # noqa: S104 - a private container network
    log.info("ready")
    ended = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: ended.set())
    ended.wait()


if __name__ == "__main__":
    main()
