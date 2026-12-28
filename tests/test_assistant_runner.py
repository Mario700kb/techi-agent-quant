"""The assistant's container (docker/assistant/runner.py) and the api's client of it, end to end over HTTP with a fake program (OD-59)."""

from __future__ import annotations

import gzip
import importlib.util
import json
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from maq_api.assistant import claude_code, connection
from tests.markers import posix_only
from tools.ci.check_ci_policy import load_compose

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("techi_assistant_runner", ROOT / "docker/assistant/runner.py")
assert spec is not None and spec.loader is not None
runner = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = runner
spec.loader.exec_module(runner)

pytestmark = posix_only
TOKEN = "t" * 64
SID = "203b0c98-4bc1-4401-ad52-26111288eb0b"
SIGNED_IN = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "subscriptionType": "max", "email": "person@example.org",
             "loginExpiresAt": "2027-01-20T10:00:00.000Z"}  # fmt: skip

#: speaks the program's stream format (recorded from version 2.1.353); what it does comes from script.json beside it
FAKE = r"""
import json, os, sys, time, urllib.request
here = os.path.dirname(os.path.abspath(__file__)); a = sys.argv[1:]
script = json.load(open(os.path.join(here, "script.json")))
if a[:1] == ["--version"]: print("2.1.352 (Claude Code)"); sys.exit()
if a[:2] == ["auth", "status"]: print(json.dumps(script["status"])); sys.exit()
json.dump({"argv": a, "env": sorted(os.environ), "stdin": sys.stdin.read(), "pid": os.getpid()}, open(os.path.join(here, "seen.json"), "w"))
def out(d): print(json.dumps(d), flush=True)
for step in script["steps"]:
    if "sleep" in step: time.sleep(step["sleep"])
    elif "call" in step:
        c = json.load(open(a[a.index("--mcp-config") + 1]))["mcpServers"]["techi"]
        def rpc(method, params, n):
            r = urllib.request.Request(c["url"], json.dumps({"jsonrpc": "2.0", "id": n, "method": method, "params": params}).encode(), c["headers"])
            return json.load(urllib.request.urlopen(r))
        names = [t["name"] for t in rpc("tools/list", {}, 1)["result"]["tools"]]
        r = rpc("tools/call", {"name": step["call"], "arguments": {"n": 1}}, 2)
        out({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": json.dumps([names, r.get("result", r.get("error"))])}}})
    else: out(step)
"""


def _text(text: str) -> dict[str, Any]:
    return {"type": "stream_event", "parent_tool_use_id": None, "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}}}


def _init(**change: Any) -> dict[str, Any]:
    return {"type": "system", "subtype": "init", "session_id": SID, "model": "claude-x", "tools": ["mcp__techi__get_x"], "apiKeySource": "none",
            "mcp_servers": [{"name": "techi", "status": "connected"}], **change}  # fmt: skip


OK = {"type": "result", "subtype": "success", "is_error": False, "result": "x"}


class Box:
    def __init__(self, folder: Path) -> None:
        self.folder, self.home = folder, folder / "home" / ".claude"
        self.home.mkdir(parents=True)
        (folder / "claude.py").write_text(FAKE)
        self.runner = runner.Runner([sys.executable, str(folder / "claude.py")], self.home, folder)
        self.api, self.tools = runner.serve(self.runner, "127.0.0.1", 0, lambda: TOKEN)
        self.url = f"http://127.0.0.1:{self.api.server_address[1]}"
        self.client = claude_code.ClaudeCode(self.url, TOKEN)
        self.script()

    def script(self, *steps: dict[str, Any], status: Any = None) -> None:
        (self.folder / "script.json").write_text(json.dumps({"steps": steps, "status": SIGNED_IN if status is None else status}))
        self.runner._status = None

    def seen(self) -> dict[str, Any]:
        return json.loads((self.folder / "seen.json").read_text())  # type: ignore[no-any-return]

    def request(self, call: Callable[..., Any] = lambda *_: {}, **change: Any) -> connection.TurnRequest:
        tool = {"name": "get_x", "title": "X", "description": "d", "inputSchema": {"type": "object"}, "annotations": {}}
        return connection.TurnRequest(**{"turn_id": "a" * 32, "conversation_id": "c", "kind": "general", "text": "hi", "page": None, "instructions": "rules",
                                         "model": None, "reasoning": "high", "resume": None, "tools": [tool], "call_tool": call,
                                         "cancelled": threading.Event(), **change})  # fmt: skip

    def ask(self, *steps: dict[str, Any], **change: Any) -> list[connection.RuntimeEvent]:
        self.script(*steps)
        return list(self.client.run(self.request(**change)))


@pytest.fixture
def box(tmp_path: Path) -> Iterator[Box]:
    made = Box(tmp_path)
    yield made
    for server in (made.api, made.tools):
        server.shutdown()
        server.server_close()


def test_an_answer_with_a_tool_call(box: Box) -> None:
    asked: list[Any] = []

    def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        asked.append((name, arguments))
        return {"content": [{"type": "text", "text": "42"}], "isError": False}

    events = box.ask(_init(), _text("a"), {"call": "get_x"}, _text("b"), OK, call=call, page="/risk", history="old")
    assert [e.type for e in events] == ["session", "text", "text", "text"] and events[0].text == SID and events[0].details == {"model": "claude-x"}
    assert asked == [("get_x", {"n": 1})] and json.loads(events[2].text) == [["get_x"], {"content": [{"type": "text", "text": "42"}], "isError": False}]
    seen = box.seen()
    assert "The operator's new message:\nhi" in seen["stdin"] and "old" in seen["stdin"] and "/risk" in seen["stdin"]
    assert box.client.probe().model == "claude-x"


def test_the_program_gets_no_tool_setting_or_variable_of_its_own(box: Box, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "HTTPS_PROXY", "TECHI_SECRET"):
        monkeypatch.setenv(name, "x")
    box.ask(_init(), OK, model="opus")
    seen = box.seen()
    argv = seen["argv"]
    value = lambda flag: argv[argv.index(flag) + 1]  # noqa: E731
    assert value("--tools") == "" and value("--setting-sources") == "" and value("--permission-mode") == "dontAsk" and value("--model") == "opus"
    assert value("--allowedTools") == "mcp__techi__get_x" and "--strict-mcp-config" in argv and "--fallback-model" not in argv and "--bare" not in argv
    assert not any("dangerously" in x for x in argv)
    box.ask(_init(), OK)
    argv = box.seen()["argv"]
    assert value("--model") == "opus"  # never left to the account: its default could be billed to credits
    # "@/path" in a message would put a file of the container, the sign-in included, into the prompt
    assert {"CLAUDE_CODE_DISABLE_FILE_MENTIONS", "CLAUDE_CODE_DISABLE_ATTACHMENTS"} <= set(seen["env"])
    assert not [n for n in seen["env"] if re.search(r"KEY|TOKEN|SECRET|PROXY", n)]


@pytest.mark.parametrize(("steps", "kind", "code"), [
    ([_init(apiKeySource="ANTHROPIC_API_KEY"), _text("x"), OK], "failed", "api_billing_not_released"),
    ([_init(model="claude-fable-5"), _text("x"), OK], "failed", "model_unavailable"),
    ([_init(tools=["mcp__techi__get_x", "Bash"]), _text("x"), OK], "failed", "runtime_tools"),
    ([_init(mcp_servers=[{"name": "techi", "status": "failed"}]), OK], "failed", "runtime_tools"),
    ([_init(), {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "isUsingOverage": True, "resetsAt": 1798495200}}, OK], "limit", "usage_credits"),
    ([_init(), {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 1798495200}},
      {**OK, "is_error": True, "api_error_status": 429}], "limit", "usage_limit"),
    ([_init(), {**OK, "is_error": True, "result": "You've hit your weekly limit"}], "limit", "usage_limit"),
    ([_init(), {"type": "assistant", "error": "authentication_failed", "message": {}}, {**OK, "is_error": True}], "failed", "login_lost"),
    ([_init(), {**OK, "is_error": True, "api_error_status": 401}], "failed", "login_lost"),
    ([_init(), {"type": "assistant", "error": "billing_error", "message": {}}, {**OK, "is_error": True}], "failed", "subscription_ended"),
    ([_init(), _text("half")], "failed", "runtime_failed"),
])  # fmt: skip
def test_every_other_end_has_its_own_code(box: Box, steps: list[dict[str, Any]], kind: str, code: str) -> None:
    last = box.ask(*steps)[-1]
    assert (last.type, last.code) == (kind, code)
    if len(steps) > 1 and "rate_limit_info" in steps[1]:
        assert last.resets_at is not None and last.resets_at.year == 2026
    assert box.runner.busy.acquire(timeout=8) and box.runner.turn is None  # the last event is read before the program has ended


@pytest.mark.parametrize(("status", "code", "billing"), [
    ({"loggedIn": False}, "not_signed_in", "unknown"),
    ({**SIGNED_IN, "authMethod": "console"}, "ok", "api"),
    ({**SIGNED_IN, "apiKeySource": "ANTHROPIC_API_KEY"}, "ok", "api"),
    ({**SIGNED_IN, "subscriptionType": None}, "ok", "api"),
])  # fmt: skip
def test_only_the_subscription_may_answer(box: Box, status: dict[str, Any], code: str, billing: str) -> None:
    box.script(_init(), _text("x"), OK, status=status)
    probe = box.client.probe()
    assert (probe.code, probe.billing, probe.plan) == (code, billing, None)
    events = list(box.client.run(box.request()))
    assert [e.code for e in events] == ["not_signed_in" if billing == "unknown" else "api_billing_not_released"]
    assert not (box.folder / "seen.json").exists()  # the program was never asked


def test_the_state_names_no_person(box: Box) -> None:
    body = httpx.post(f"{box.url}/v1/status", json={}, headers={"Authorization": f"Bearer {TOKEN}"}).text
    assert "example.org" not in body and "email" not in body
    probe = box.client.probe()
    assert probe.connected and probe.plan == "max" and probe.runtime_version == "2.1.352" and probe.login_ends_at is not None
    assert "fable" not in probe.models


def test_a_stop_ends_the_program(box: Box, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "END_SECONDS", 0.2)
    box.script(_init(), _text("a"), {"sleep": 60}, OK)
    request = box.request()
    answer = box.client.run(request)
    assert [next(answer).type, next(answer).type] == ["session", "text"]
    pid = box.seen()["pid"]
    busy = list(box.client.run(box.request(turn_id="b" * 32)))
    assert [e.code for e in busy] == ["runtime_busy"]
    request.cancelled.set()
    box.client.stop(request.turn_id)
    began = time.monotonic()
    assert list(answer) == [] and time.monotonic() - began < 2  # at once, not at the next sign of life
    assert box.runner.busy.acquire(timeout=8)
    time.sleep(0.1)
    with pytest.raises(ProcessLookupError):
        import os

        os.kill(pid, 0)


def test_a_chat_goes_on_and_a_lost_transcript_does_not_stop_it(box: Box) -> None:
    kept = box.home / "projects" / "techi" / f"{SID}.jsonl"
    box.ask(_init(), OK, resume=SID, history="old")
    assert "--resume" not in box.seen()["argv"] and "old" in box.seen()["stdin"]
    kept.parent.mkdir(parents=True)
    kept.write_text("{}")
    box.ask(_init(), OK, resume=SID, history="old")
    assert box.seen()["argv"][-2:] == ["--resume", SID] and box.seen()["stdin"] == "hi"
    other = kept.with_name("303b0c98-4bc1-4401-ad52-26111288eb0b.jsonl")
    other.write_text("{}")
    (box.home / ".credentials.json").write_text("x")
    box.runner.busy.acquire(timeout=8) and box.runner.busy.release()
    box.client.keep([SID])
    assert kept.exists() and not other.exists() and (box.home / ".credentials.json").exists()


def test_the_doors(box: Box) -> None:
    assert httpx.post(f"{box.url}/v1/status", json={}).status_code == 401
    assert httpx.post(box.runner.tools_url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401
    mine = {"Authorization": f"Bearer {TOKEN}"}
    for body in ({}, {"turn_id": "x"}, [], {**dict.fromkeys(("turn_id", "text", "instructions", "history", "effort"), ""), "model": "fable", "resume": None, "tools": []}):
        assert httpx.post(f"{box.url}/v1/turn", json=body, headers=mine).status_code == 422
    assert httpx.post(f"{box.url}/v1/login", json={}, headers=mine).status_code == 404
    assert httpx.get(f"{box.url}/livez").json() == {"status": "ok"}


def test_any_character_arrives(box: Box) -> None:
    text = "a\u2028b\u0085c\ud800d ë"
    events = box.ask(_init(), _text(text), OK)
    assert [e.type for e in events] == ["session", "text"] and events[1].text == text


def test_the_operators_own_test_is_never_an_old_state(box: Box) -> None:
    box.script(status={"loggedIn": False})
    assert box.client.probe().code == "not_signed_in"
    (box.folder / "script.json").write_text(json.dumps({"steps": [], "status": SIGNED_IN}))
    assert box.client.probe().code == "not_signed_in" and box.client.probe(fresh=True).connected


class _Endless(httpx.SyncByteStream):
    def __init__(self, chunk: bytes, wait: float = 0.0) -> None:
        self.chunk, self.wait, self.sent = chunk, wait, 0

    def __iter__(self) -> Iterator[bytes]:
        while True:
            self.sent += len(self.chunk)
            yield self.chunk
            time.sleep(self.wait)


@pytest.mark.parametrize("chunk", [b"x" * 65536, b'{"type":"ping"}\n' * 4096, b"[]\n"])
def test_a_wild_container_cannot_fill_the_api(box: Box, chunk: bytes) -> None:
    body = _Endless(chunk)
    client = claude_code.ClaudeCode("http://127.0.0.1:99", TOKEN, httpx.MockTransport(lambda r: httpx.Response(200, stream=body)))
    assert [e.code for e in client.run(box.request())] == ["runtime_failed"]
    assert body.sent <= 2 * claude_code.MAX_STREAM and client.probe().code == "runtime_unreachable"


def test_a_compressed_answer_is_not_unfolded(box: Box) -> None:
    body = gzip.compress(gzip.compress(b"x" * 50_000_000))
    asked: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return httpx.Response(200, headers={"Content-Encoding": "gzip, gzip"}, stream=httpx.ByteStream(body))

    client = claude_code.ClaudeCode("http://127.0.0.1:99", TOKEN, httpx.MockTransport(handler))
    assert [e.code for e in client.run(box.request())] == ["runtime_failed"] and client.probe().code == "runtime_unreachable"
    assert {r.headers["Accept-Encoding"] for r in asked} == {"identity"}


def test_a_slow_drip_ends_in_time_and_at_a_stop(box: Box, monkeypatch: pytest.MonkeyPatch) -> None:
    client = claude_code.ClaudeCode("http://127.0.0.1:99", TOKEN, httpx.MockTransport(lambda r: httpx.Response(200, stream=_Endless(b"x", 0.02))))
    monkeypatch.setattr(claude_code, "STOP_SECONDS", 0.2)
    request = box.request()
    threading.Timer(0.2, request.cancelled.set).start()
    began = time.monotonic()
    assert list(client.run(request)) == []
    monkeypatch.setattr(claude_code, "STREAM_SECONDS", 0.2)
    assert [e.code for e in client.run(box.request())] == ["runtime_failed"]
    assert time.monotonic() - began < 4


def test_a_missing_container_is_a_state_not_an_error() -> None:
    client = claude_code.ClaudeCode("http://127.0.0.1:99", TOKEN)
    assert client.probe().code == "runtime_unreachable"


def test_the_container_is_closed_in() -> None:
    compose = load_compose(ROOT / "compose.assistant.yaml")
    service = compose["services"]["assistant"]
    assert service["user"] == "10004:10001" and service["read_only"] is True and service["cap_drop"] == ["ALL"]
    assert service["security_opt"] == ["no-new-privileges:true"] and "ports" not in service and "environment" not in service and "build" not in service
    assert service["networks"] == ["egress"] and service["oom_score_adj"] > 500
    mounts = service["volumes"]
    assert [m for m in mounts if isinstance(m, dict)] == [{"type": "volume", "source": "api_state", "target": "/run/assistant-link", "read_only": True,
                                                           "volume": {"subpath": claude_code.LINK}}]  # fmt: skip
    text = (ROOT / "docker/assistant/Dockerfile").read_text()
    assert re.search(r"CLAUDE_SHA256_AMD64=[0-9a-f]{64}", text) and "sha256sum -c" in text and "USER 10004:10004" in text
