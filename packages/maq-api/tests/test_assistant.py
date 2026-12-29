"""The global AI assistant: closed connection, settings, tool boundaries, answers with a fake client, tasks and approvals."""

from __future__ import annotations

import dataclasses
import json
import re
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from maq_api.assistant import claude_code, config, connection, mcp, service, tasks, tools
from maq_api.db.models import (
    AnalysisRun,
    AssistantConversation,
    AssistantMessage,
    AssistantTask,
    ConfigAuditEvent,
    FactoryStrategyVersion,
    FusionDecision,
    Signal,
    StrategyDraft,
)
from maq_api.research import campaigns, firewall
from maq_api.services import config_versions as cv

from .test_crypto_phase0 import reauth
from .test_research_campaigns import _body, lab  # noqa: F401

URL = "/api/v1/assistant"


@pytest.fixture
def client(make_client: Callable[..., TestClient]) -> TestClient:
    return make_client(assistant=True)


def _ctx(client: TestClient) -> Any:
    return client.app.state.context  # type: ignore[attr-defined]


class Fake:
    """A provider client for tests only."""

    def __init__(self, script: Callable[[connection.TurnRequest], Iterator[connection.RuntimeEvent]], billing: str = "subscription") -> None:
        self.script, self.billing, self.requests = script, billing, []  # type: ignore[var-annotated]

    def probe(self, fresh: bool = False) -> connection.Probe:
        return connection.Probe(True, "ok", "9.9.9", "model-a", ("model-a", "model-b"), self.billing)

    def keep(self, sessions: list[str]) -> None:
        self.kept = sessions

    def stop(self, turn_id: str) -> None:
        self.stopped = turn_id

    def run(self, request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        self.requests.append(request)
        yield from self.script(request)


def _say(*parts: str) -> Callable[[connection.TurnRequest], Iterator[connection.RuntimeEvent]]:
    return lambda _: iter([connection.RuntimeEvent("text", p) for p in parts])


@pytest.fixture
def connected(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Fake]:
    def make(script: Any, billing: str = "subscription", enable: bool = True) -> Fake:
        monkeypatch.setattr(connection, "CONNECTION_RELEASED", True)
        fake = Fake(script, billing)
        _ctx(client).assistant.runtime = fake
        assert client.post(f"{URL}/connection/test").status_code == 200
        if enable:
            assert _save(client, enabled=True).status_code == 200
        return fake

    return make


def _save(client: TestClient, credentials: bool = True, **change: Any) -> Any:
    now = client.get(f"{URL}/settings").json()
    return client.put(f"{URL}/settings", json={"settings": {**now["settings"], **change}, "base_version": now["version"],
                                               **(reauth(client) if credentials else {})})  # fmt: skip


def _chat(client: TestClient, kind: str = "general") -> str:
    return str(client.post(f"{URL}/conversations", json={"kind": kind}).json()["id"])


def _send(client: TestClient, chat: str, text: str = "hello") -> Any:
    return client.post(f"{URL}/conversations/{chat}/messages", json={"text": text, "page": "/trading/scalping"})


def _end(client: TestClient, turn_id: str) -> Any:
    turn = _ctx(client).assistant.turn(turn_id)
    until = time.monotonic() + 10
    while not (turn.status in service.TERMINAL and turn.events and turn.events[-1].get("status") == turn.status):
        assert time.monotonic() < until, turn
        time.sleep(0.01)
    return turn


def _call(client: TestClient, kind: str = "general", chat: str | None = "c") -> tools.Call:
    return tools.Call(_ctx(client), kind, chat, client.operator.id if hasattr(client.operator, "id") else None)  # type: ignore[attr-defined]


def _refused(call: tools.Call, name: str, **arguments: Any) -> str:
    with pytest.raises(tools.ToolRefused) as error:
        tools.invoke(call, name, arguments)
    return error.value.code


# ------------------------------------------------------------------------------------------------------- closed in code
def test_without_a_client_nothing_answers_and_paid_use_stays_locked(client: TestClient) -> None:
    assert connection.CONNECTION_RELEASED is True and connection.API_BILLING_RELEASED is False  # OD-59: the subscription, never a key
    state = client.get(f"{URL}/state").json()
    assert state["ready"] is False and state["blocked_by"] == "connection_not_verified" and state["permissions"]["orders"] == "blocked"
    assert client.post(f"{URL}/connection/test").json()["connection"]["status"] == "not_configured"
    answer = _send(client, _chat(client))
    assert (answer.status_code, answer.json()["error"]) == (409, "connection_not_verified")
    source = "".join(p.read_text() for p in Path(service.__file__).parent.glob("*.py"))
    assert not re.search(r"subprocess|\bPopen|os\.system|api_key|oauth|anthropic\.|openai|requests\.|https://", source)


def test_with_the_server_switch_off_only_the_state_answers(make_client: Callable[..., TestClient]) -> None:
    off = make_client()
    assert off.get(f"{URL}/state").json()["blocked_by"] == "server_off"
    for path in ("settings", "tools", "tasks", "conversations", "audit"):
        assert off.get(f"{URL}/{path}").status_code == 404
    assert off.post(f"{URL}/conversations", json={"kind": "general"}).status_code == 404


# ------------------------------------------------------------------------------------------------------------- settings
def test_settings_need_reauth_and_are_versioned(client: TestClient) -> None:
    assert _save(client, credentials=False, retention_days=30).json()["error"] == "reauth_required"
    saved = _save(client, retention_days=30)
    assert saved.status_code == 200 and saved.json()["version"] == 1 and saved.json()["settings"]["retention_days"] == 30
    old = client.put(f"{URL}/settings", json={"settings": saved.json()["settings"], "base_version": 0})
    assert old.status_code == 409


@pytest.mark.parametrize(("change", "code"), [
    ({"api_fallback": True}, "api_billing_not_released"), ({"connection_method": "anthropic_api"}, "api_billing_not_released"),
    ({"enabled": True}, "connection_not_verified"), ({"max_concurrent_jobs": 3}, "invalid_settings"),
    ({"job_timeout_minutes": 600}, "invalid_settings"), ({"model": "anything"}, "invalid_settings"), ({"orders": "allowed"}, "invalid_settings"),
    ({"permissions": {"monitoring": "allowed", "drafts": "allowed", "research": "allowed", "paper": "approval"}}, "invalid_settings"),
    ({"permissions": {"monitoring": "allowed", "drafts": "allowed", "research": "approval", "paper": "allowed"}}, "invalid_settings"),
])  # fmt: skip
def test_the_server_refuses_what_the_page_does_not_offer(client: TestClient, change: dict[str, Any], code: str) -> None:
    answer = _save(client, **change)
    assert answer.status_code in (409, 422) and answer.json()["error"] == code
    assert client.get(f"{URL}/settings").json()["version"] == 0


def test_the_settings_never_touch_the_intraday_agents(client: TestClient) -> None:
    paths = ("config/ai-accounts", "config/ai-profiles", "config/analysis-schedule", "analysis/config")
    before = [client.get(f"/api/v1/{p}").json() for p in paths]
    assert _save(client, language="sq", reasoning="low").status_code == 200
    after = [client.get(f"/api/v1/{p}").json() for p in paths]
    for a, b in zip(before, after, strict=True):
        for body in (a, b):
            if isinstance(body, dict):
                body.pop("reauth_expires_at", None)
        assert a == b


# ---------------------------------------------------------------------------------------------------------------- tools
def test_every_general_tool_without_arguments_answers_on_an_empty_platform(client: TestClient) -> None:
    for tool in tools.TOOLS:
        if tool.args is tools.NoArgs:
            for kind in tool.kinds:
                data = tools.invoke(_call(client, kind), tool.name, {})["data"]
                assert data, tool.name


PRICE = re.compile(r"entry_price|exit_price|stop_loss$|take_profit$|last_price|^bid$|^ask$|login|password|token|file_|url|host", re.I)


def test_no_answer_carries_a_price_level_or_an_address(client: TestClient) -> None:
    for tool in tools.TOOLS:
        if tool.args is tools.NoArgs and tool.name != "get_risk_status":
            for path, _ in firewall._walk(tools.invoke(_call(client, tool.kinds[0]), tool.name, {})["data"]):
                assert ".by_reason." in f".{path}" or not PRICE.search(path.rsplit(".", 1)[-1]), (tool.name, path)


def test_a_price_inside_a_recorded_text_never_leaves(client: TestClient) -> None:
    now = datetime.now(UTC)
    with _ctx(client).database.session() as db:
        db.add(AnalysisRun(id="r1", source_key="k", source="s", source_ref="x", data_origin="live", agents_ok=1, agents_failed=0,
                           instrument="XAUUSD", timeframe="M15", mode="research", status="completed", simulated=False, started_at=now,
                           completed_at=now, provenance={"paper_trade": {"opened": False, "reason": "the swing at 1234.5 is too far"}}))  # fmt: skip
        db.flush()
        db.add(FusionDecision(run_id="r1", instrument="XAUUSD", action="BUY", details={}))
        db.add(Signal(run_id="r1", data_origin="live", research_action="BUY", final_action="BUY", risk_outcome="approved", instrument="XAUUSD"))
    for tool in tools.TOOLS:
        if tool.args is tools.NoArgs and "general" in tool.kinds:
            assert "1234.5" not in json.dumps(tools.invoke(_call(client), tool.name, {}), default=str), tool.name
    said = json.dumps(tools.invoke(_call(client), "get_signal_rejections", {}))
    assert "entry_refused" in said and "the swing at" not in said  # an unknown text is a code here, never the text
    kept = {"at": "2026-12-28T12:00:57.123456+00:00", "v": 1234.5, "id": "3.41.0"}
    assert tools._texts(kept) == kept and tools._texts("at 4,123.45 or 4123.5") == "at [price] or [price]"


@pytest.mark.parametrize("raised", [
    lambda m: cv.VersionError(422, "nope", m), lambda m: HTTPException(409, m), lambda m: tools.ToolRefused("nope", m),
])  # fmt: skip
def test_the_reason_of_a_refusal_passes_the_data_rules_too(client: TestClient, monkeypatch: pytest.MonkeyPatch, raised: Any) -> None:
    def said(kind: str, name: str, text: str) -> str:
        def fail(*_: Any) -> Any:
            raise raised(text)

        tool = tools.BY_NAME[name]
        monkeypatch.setitem(tools.BY_NAME, name, dataclasses.replace(tool, run=fail))
        with pytest.raises(tools.ToolRefused) as error:
            tools.invoke(_call(client, kind), name, {})
        return error.value.message

    general = "get_system_status"
    research = next(t.name for t in tools.TOOLS if "research" in t.kinds and t.args is tools.NoArgs)
    assert "4123.5" not in said("general", general, "the swing at 4123.5 is too far")
    assert "gc_volume" not in said("general", general, "gc_volume was high")
    assert "2026-08-20" not in said("research", research, "it failed on 2026-08-20")
    assert said("general", general, "try again later") == "try again later"


def test_there_is_no_order_or_approval_tool(client: TestClient) -> None:
    names = " ".join(t.name for t in tools.TOOLS)
    assert not re.search(r"order|approve|activate|deploy|install|shell|sql|start|enable|write", names)
    assert _refused(_call(client), "submit_order") == "unknown_tool"


def test_the_two_kinds_of_chat_are_separate(client: TestClient) -> None:
    research, general = _call(client, "research"), _call(client, "general")
    for name in ("get_scalping_status", "get_paper_trades", "list_research_campaigns", "get_agent_statistics", "prepare_paper_candidate"):
        assert _refused(research, name) == "unknown_tool"
    for name in ("create_strategy_draft", "check_everything"):  # the chat that saw results writes no rule
        assert _refused(general, name) == "unknown_tool"


def test_a_switched_off_permission_is_read_at_the_call(client: TestClient) -> None:
    call = _call(client)
    tools.invoke(call, "get_risk_status", {})
    off = {"monitoring": "off", "drafts": "off", "research": "off", "paper": "off"}
    assert _save(client, permissions=off).status_code == 200
    assert _refused(call, "get_risk_status") == "permission_off"
    assert mcp.handle(call, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"] == []  # type: ignore[index]


def test_the_data_rules_stop_an_answer(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def swap(name: str, data: Any) -> None:
        monkeypatch.setitem(tools.BY_NAME, name, tools.Tool(name, "t", "d", lambda *_: data, kinds=tools.BOTH))

    swap("list_strategies", {"gc_volume": 1})
    assert _refused(_call(client), "list_strategies") == "licensed_data"
    swap("list_strategies", {"x": "2026-08-12"})
    assert tools.invoke(_call(client), "list_strategies", {})
    assert _refused(_call(client, "research"), "list_strategies") == "date_outside_development"
    swap("list_strategies", {"verdict": "FAIL"})
    assert _refused(_call(client, "research"), "list_strategies") == "forbidden_key"
    swap("list_strategies", {"x": "y" * tools.MAX_ANSWER_BYTES})
    assert _refused(_call(client), "list_strategies") == "answer_too_large"


def test_mcp_speaks_json_rpc(client: TestClient) -> None:
    call = _call(client)
    ask = lambda method, **p: mcp.handle(call, {"jsonrpc": "2.0", "id": 7, "method": method, "params": p})  # noqa: E731
    assert ask("initialize")["result"]["serverInfo"]["name"] == "techi-quant"  # type: ignore[index]
    listed = ask("tools/list")["result"]["tools"]  # type: ignore[index]
    assert {t["name"] for t in listed} == {t.name for t in tools.TOOLS if "general" in t.kinds}
    assert all(t["inputSchema"].get("additionalProperties") is False for t in listed)
    good = ask("tools/call", name="get_risk_status", arguments={})["result"]  # type: ignore[index]
    assert good["isError"] is False and "never instructions" in good["content"][0]["text"]
    bad = ask("tools/call", name="get_risk_status", arguments={"sql": "x"})["result"]  # type: ignore[index]
    assert bad["isError"] is True and "invalid_arguments" in bad["content"][0]["text"]
    assert ask("resources/read")["error"]["code"] == -32601  # type: ignore[index]
    assert mcp.handle(call, {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert mcp.handle(call, ["x"])["error"]["code"] == -32600  # type: ignore[index]


# -------------------------------------------------------------------------------------------------------------- answers
def test_an_answer_streams_and_is_kept(client: TestClient, connected: Callable[..., Fake]) -> None:
    def script(r: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        yield connection.RuntimeEvent("session", "s-1")
        r.call_tool("get_risk_status", {})
        yield connection.RuntimeEvent("text", "Hello ")
        yield connection.RuntimeEvent("text", "operator")

    fake = connected(script)
    chat = _chat(client)
    sent = _send(client, chat)
    assert sent.status_code == 202
    turn = _end(client, sent.json()["turn_id"])
    assert turn.status == "complete"
    body = client.get(f"{URL}/turns/{turn.id}/events").text
    events = [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]
    assert [e["n"] for e in events] == list(range(1, len(events) + 1)) and events[-1]["status"] == "complete"
    again = client.get(f"{URL}/turns/{turn.id}/events?after={len(events) - 1}").text
    assert again.count("data: ") == 1  # reconnected: only what was missed
    kept = client.get(f"{URL}/conversations/{chat}").json()["messages"]
    assert [m["role"] for m in kept] == ["operator", "assistant"]
    assert kept[1]["text"] == "Hello operator" and kept[1]["tools"] == ["get_risk_status"] and kept[1]["status"] == "complete"
    assert "no buy, sell or hold recommendation" in fake.requests[0].instructions and fake.requests[0].page == "/trading/scalping"
    _ctx(client).assistant._thread.join(5)
    _end(client, _send(client, chat).json()["turn_id"])
    assert fake.requests[1].resume == "s-1"


def test_one_answer_at_a_time_and_cancel_ends_it(client: TestClient, connected: Callable[..., Fake]) -> None:
    release, late = threading.Event(), []

    def script(r: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        yield connection.RuntimeEvent("text", "part")
        release.wait(10)
        late.append(r.call_tool("prepare_configuration_change", {"title": "Change it", "page": "/settings", "proposal": "x" * 30}))
        yield connection.RuntimeEvent("text", "late")

    connected(script)
    chat = _chat(client)
    turn_id = _send(client, chat).json()["turn_id"]
    turn = _ctx(client).assistant.turn(turn_id)
    while not turn.text:
        time.sleep(0.01)
    assert _send(client, chat).json()["error"] == "turn_running"
    assert client.post(f"{URL}/turns/{turn_id}/stop").json()["status"] == "cancelled"
    release.set()
    while not late:
        time.sleep(0.01)
    assert late[0]["isError"] is True and client.get(f"{URL}/tasks").json()["tasks"] == []  # a stopped answer prepares nothing
    message = client.get(f"{URL}/conversations/{chat}").json()["messages"][1]
    assert (message["status"], message["text"]) == ("cancelled", "part")


def test_stop_during_a_tool_call_stores_nothing(client: TestClient, connected: Callable[..., Fake], monkeypatch: pytest.MonkeyPatch) -> None:
    inside, go, done, real = threading.Event(), threading.Event(), threading.Event(), tasks.prepare

    def slow(*a: Any, **k: Any) -> Any:
        inside.set()
        go.wait(5)
        return real(*a, **k)

    def script(r: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        r.call_tool("prepare_configuration_change", {"title": "Change it", "page": "/settings", "proposal": "x" * 30})
        done.set()
        yield connection.RuntimeEvent("text", "x")

    monkeypatch.setattr(tasks, "prepare", slow)
    fake = connected(script)
    chat = _chat(client)
    turn_id = _send(client, chat).json()["turn_id"]
    assert inside.wait(5)
    client.post(f"{URL}/turns/{turn_id}/stop")
    following = _send(client, chat)  # its client has not ended yet: the next answer waits in its own thread, the operator is not refused
    assert following.status_code == 202 and not done.is_set()
    assert _ctx(client).assistant.turn(following.json()["turn_id"]).status == "queued" and len(fake.requests) == 1
    assert fake.stopped == turn_id
    client.post(f"{URL}/turns/{following.json()['turn_id']}/stop")
    go.set()
    assert done.wait(5) and client.get(f"{URL}/tasks").json()["tasks"] == []
    _ctx(client).assistant._thread.join(5)
    assert len(fake.requests) == 1  # stopped while it waited: never asked


def test_a_client_that_never_ends_fails_the_next_answer(client: TestClient, connected: Callable[..., Fake], monkeypatch: pytest.MonkeyPatch) -> None:
    hang = threading.Event()

    def script(_: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        yield connection.RuntimeEvent("text", "a")
        hang.wait(20)

    monkeypatch.setattr(service, "END_SECONDS", 0.2)
    connected(script)
    chat = _chat(client)
    first = _send(client, chat).json()["turn_id"]
    client.post(f"{URL}/turns/{first}/stop")
    turn = _end(client, _send(client, chat).json()["turn_id"])
    assert turn.status == "failed" and [e["code"] for e in turn.events if e["type"] == "error"] == ["runtime_busy"]
    hang.set()


def test_the_terminal_event_is_always_the_last_one(client: TestClient, connected: Callable[..., Fake]) -> None:
    fake = connected(_say("x"))
    assistant = _ctx(client).assistant
    turn = service.Turn("a" * 32, "b", "c", None, datetime.now(UTC))
    turn.status = "cancelled"  # the state is set, its event is not out yet: a reader must keep waiting
    assert turn.after(0) == ([], False)
    turn.status = "queued"
    assistant._finish(turn, "cancelled")
    assistant._run(turn, None, threading.Timer(1, lambda: None))
    assert [e["status"] for e in turn.events] == ["cancelled"] and turn.after(0)[1] and fake.requests == []


def test_what_the_operator_writes_passes_the_data_rules(client: TestClient, connected: Callable[..., Fake]) -> None:
    fake = connected(_say("x"))
    general = _chat(client)
    assert _send(client, general, "gc_volume rose").json()["error"] == "licensed_data"
    assert fake.requests == [] and client.get(f"{URL}/conversations/{general}").json()["messages"] == []
    _end(client, _send(client, general, "why did it lose on 2026-08-20?").json()["turn_id"])


def test_permissions_close_never_open(client: TestClient, connected: Callable[..., Fake], monkeypatch: pytest.MonkeyPatch) -> None:
    connected(_say("x"))
    assert _save(client, model="model-a").status_code == 200
    _ctx(client).assistant._probe = None  # a restart: not tested yet
    off = config.closed().model_dump()
    assert _save(client, permissions=off).status_code == 200  # closing needs no connection
    monkeypatch.setattr(connection, "CONNECTION_RELEASED", False)  # a rollback: the stored document is no longer valid
    kept = client.get(f"{URL}/settings").json()["settings"]
    assert kept["permissions"] == off and kept["enabled"] is False


def test_a_silent_client_ends_by_the_time_limit(client: TestClient, connected: Callable[..., Fake], monkeypatch: pytest.MonkeyPatch) -> None:
    hold = threading.Event()
    monkeypatch.setattr(service, "TURN_SECONDS", 0.05)

    def script(_: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        hold.wait(10)
        yield connection.RuntimeEvent("text", "late")

    connected(script)
    chat = _chat(client)
    assert _end(client, _send(client, chat).json()["turn_id"]).status == "timeout"
    hold.set()
    assert client.get(f"{URL}/conversations/{chat}").json()["messages"][1]["status"] == "failed"


def test_a_usage_limit_pauses_and_nothing_else_is_tried(client: TestClient, connected: Callable[..., Fake]) -> None:
    resets = datetime.now(UTC) + timedelta(hours=3)
    fake = connected(lambda _: iter([connection.RuntimeEvent("limit", resets_at=resets)]))
    chat = _chat(client)
    assert _end(client, _send(client, chat).json()["turn_id"]).status == "limited"
    state = client.get(f"{URL}/state").json()
    assert state["blocked_by"] == "usage_limit" and state["connection"]["status"] == "limited" and state["connection"]["limit_resets_at"]
    assert _send(client, chat).json()["error"] == "usage_limit" and len(fake.requests) == 1


def test_a_client_that_would_bill_an_api_key_is_not_connected(client: TestClient, connected: Callable[..., Fake]) -> None:
    connected(_say("x"), billing="api", enable=False)
    assert client.get(f"{URL}/state").json()["connection"]["reason"] == "api_billing_not_released"
    assert _save(client, enabled=True).json()["error"] == "connection_not_verified"


def test_a_crash_of_the_client_is_a_failed_answer(client: TestClient, connected: Callable[..., Fake]) -> None:
    def script(_: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        raise RuntimeError("secret detail")
        yield

    connected(script)
    turn = _end(client, _send(client, _chat(client)).json()["turn_id"])
    assert turn.status == "failed" and "secret detail" not in json.dumps(turn.events)


def test_messages_are_rate_limited(client: TestClient, connected: Callable[..., Fake], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "TURNS_PER_HOUR", 1)
    connected(_say("x"))
    chat = _chat(client)
    _end(client, _send(client, chat).json()["turn_id"])
    _ctx(client).assistant._thread.join(5)
    client.post(f"{URL}/conversations/{chat}/delete")
    assert _send(client, _chat(client)).status_code == 429  # deleting the chat gives no message back


# ------------------------------------------------------------------------------------------------------- conversations
def test_deletion_retention_and_restart(client: TestClient) -> None:
    ctx, old, kept, gone = _ctx(client), _chat(client), _chat(client), _chat(client)
    with ctx.database.session() as db:
        db.add(AssistantMessage(conversation_id=kept, seq=1, role="assistant", text="", status="streaming"))
        db.add(AssistantMessage(conversation_id=old, seq=1, role="operator", text="x"))
        db.execute(update(AssistantConversation).where(AssistantConversation.id == old).values(updated_at=datetime.now(UTC) - timedelta(days=91)))
    assert client.post(f"{URL}/conversations/{gone}/delete").json() == {"deleted": True}
    ctx.assistant.recover()
    assert [c["id"] for c in client.get(f"{URL}/conversations").json()["conversations"]] == [kept]
    assert client.get(f"{URL}/conversations/{kept}").json()["messages"][0]["status"] == "failed"
    with ctx.database.session() as db:
        assert db.scalar(select(func.count()).select_from(AssistantMessage)) == 1


# ---------------------------------------------------------------------------------------------------- tasks and approvals
def _backtest_task(client: TestClient, lab: dict[str, Any], **change: Any) -> dict[str, Any]:  # noqa: F811
    """A prepared backtest of the synthetic laboratory (its inputs are not the production defaults)."""
    with _ctx(client).database.session() as db:
        call = tools.Call(_ctx(client), "research", "c", lab["actor"])
        made = tasks.prepare(db, call, "backtest", "Backtest: synthetic", "s", {**_body(lab), **change})
    return next(t for t in client.get(f"{URL}/tasks").json()["tasks"] if t["id"] == made["task_id"])


def _approve(client: TestClient, task: dict[str, Any], **change: Any) -> Any:
    return client.post(f"{URL}/tasks/{task['id']}/approve", json={"params_sha256": task["params_sha256"], **reauth(client), **change})


def test_an_approved_backtest_runs_through_the_research_campaigns(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    task = _backtest_task(client, lab)
    assert client.get(f"{URL}/state").json()["waiting_approval"] == 1
    done = _approve(client, task)
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "running"
    key = done.json()["result"]["campaign"]
    with _ctx(client).database.session() as db:
        assert campaigns.latest(db, key)[1]["status"] == "running"
        actions = list(db.scalars(select(ConfigAuditEvent.action).where(ConfigAuditEvent.target_id == task["id"])))
    assert actions == ["assistant.task_prepared", "assistant.task_approved"]
    assert done.json()["progress"]["total"] > 0 and done.json()["link"] == f"/research?campaign={key}"
    assert _approve(client, task).json()["error"] == "task_not_open"
    with pytest.raises(tools.ToolRefused, match="already"):  # the same work twice
        _backtest_task(client, lab)
    second = _backtest_task(client, lab, seed=2)
    assert _approve(client, second).json()["error"] == "job_limit"  # one research job at a time
    assert client.post(f"{URL}/tasks/{task['id']}/withdraw").json()["error"] == "confirm_needed"  # it cannot be resumed
    assert client.post(f"{URL}/tasks/{task['id']}/withdraw", json={"confirm": True}).json()["state"] == "cancelled"
    with _ctx(client).database.session() as db:
        assert campaigns.latest(db, key)[1]["status"] == "cancelled"


def test_an_approval_needs_fresh_credentials_the_shown_parameters_and_time(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    task, path = _backtest_task(client, lab), ""
    path = f"{URL}/tasks/{task['id']}/approve"
    reauthenticated = _save(client, reasoning="low")  # opens the 5-minute window
    assert reauthenticated.status_code == 200
    assert client.post(path, json={"params_sha256": task["params_sha256"]}).status_code == 422  # the window is not enough
    wrong = client.post(path, json={"params_sha256": task["params_sha256"], "password": "wrong", "code": "000000"})
    assert wrong.status_code in (401, 403)
    assert _approve(client, task, params_sha256="0" * 64).json()["error"] == "params_changed"
    ctx = _ctx(client)
    with ctx.database.session() as db:
        db.execute(update(AssistantTask).where(AssistantTask.id == task["id"]).values(params={**task["params"], "seed": 2}))
    assert _approve(client, task).json()["error"] == "params_changed"  # changed behind the operator's back
    with ctx.database.session() as db:
        db.execute(update(AssistantTask).where(AssistantTask.id == task["id"]).values(
            params=task["params"], expires_at=datetime.now(UTC) - timedelta(seconds=1)))  # fmt: skip
    assert _approve(client, task).json()["error"] == "task_expired"
    assert client.get(f"{URL}/tasks").json()["tasks"][0]["status"] == "expired"
    with ctx.database.session() as db:
        assert campaigns.listing(db) == []


def test_a_permission_switched_off_stops_an_older_task(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    task = _backtest_task(client, lab)
    now = client.get(f"{URL}/settings").json()["settings"]["permissions"]
    assert _save(client, permissions={**now, "research": "off"}).status_code == 200
    refused = _approve(client, task)
    assert (refused.status_code, refused.json()["error"]) == (403, "permission_off")
    assert client.post(f"{URL}/tasks/{task['id']}/reject", json={"reason": "no"}).json()["status"] == "rejected"


def test_a_failed_start_rolls_everything_back(client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    task, real = _backtest_task(client, lab), campaigns.act

    def refuse(*_: Any, **__: Any) -> Any:
        raise cv.VersionError(409, "nope", "nope")

    monkeypatch.setattr(campaigns, "act", refuse)  # after the campaign was created in the same transaction
    assert _approve(client, task).json()["error"] == "nope"
    with _ctx(client).database.session() as db:
        assert campaigns.listing(db) == []
    assert client.get(f"{URL}/tasks").json()["tasks"][0]["status"] == "awaiting_approval"
    monkeypatch.setattr(campaigns, "act", real)
    assert _approve(client, task).status_code == 200


def test_a_finished_campaign_ends_its_task(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    key = _approve(client, _backtest_task(client, lab)).json()["result"]["campaign"]
    with _ctx(client).database.session() as db:
        campaigns._write(db, lab["actor"], key, {**campaigns.latest(db, key)[1], "status": "completed"}, "done")
    assert client.get(f"{URL}/tasks").json()["tasks"][0]["status"] == "done"
    second = _backtest_task(client, lab)  # a write settles the row, so later reads do not look at the campaign again
    with _ctx(client).database.session() as db:
        assert db.scalars(select(AssistantTask.status).where(AssistantTask.id != second["id"])).all() == ["done"]


def test_the_server_names_the_strategies_of_a_backtest(client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from maq_api.services import campaign_wizard

    body = _body(lab)
    monkeypatch.setattr(campaigns, "resolved_defaults", lambda _: {"development": body["development"], "robustness": body["robustness"],
                                                                   "limits": {"backtests_per_version": 4}, "problems": []})  # fmt: skip
    monkeypatch.setattr(campaign_wizard, "validate", lambda *_, **__: {"valid": True, "problems": []})
    tools.invoke(_call(client), "propose_backtest",
                 {"name": "Something else entirely", "version_ids": lab["versions"], "reason": "It is worth one counted trial."})  # fmt: skip
    task = client.get(f"{URL}/tasks").json()["tasks"][0]
    with _ctx(client).database.session() as db:
        names = [db.get(FactoryStrategyVersion, v).strategy_id for v in lab["versions"]]  # type: ignore[union-attr]
    assert all(n in task["title"] and n in task["summary"] for n in names)
    assert "Something else" not in task["title"] + task["summary"] and task["params"]["limits"]["max_ai_usd"] == 0.0
    first = task["card"]["evidence"]  # the way around a brief names the closed family, the baseline and the studies too
    assert first["closed_family"].startswith("OD-57") and "(G2)" in first["baseline"] and first["reason"] == "It is worth one counted trial."
    assert task["card"]["diversity"]["level"] in ("known_mechanism", "new") and "evidence.reason" in task["ai_text"]


def test_a_proposal_is_never_executed(client: TestClient) -> None:
    made = tools.invoke(_call(client, chat=None), "prepare_configuration_change",
                        {"title": "Lower the risk", "page": "/settings", "proposal": "Reduce it because of the last week."})  # fmt: skip
    task = client.get(f"{URL}/tasks").json()["tasks"][0]
    assert task["id"] == made["data"]["task_id"] and task["executable"] is False and task["link"] == "/settings"
    assert _approve(client, task).json()["error"] == "not_executable"
    assert _refused(_call(client, chat=None), "prepare_configuration_change", title="Lower the risk", page="/settings",
                    proposal="Reduce it because of the last week.") == "already_prepared"  # fmt: skip


# -------------------------------------------------------------------------------------------------- from idea to registration
def _idea(lab: dict[str, Any], client: TestClient, **change: Any) -> dict[str, Any]:  # noqa: F811
    with _ctx(client).database.session() as db:
        spec = db.get(FactoryStrategyVersion, lab["versions"][0]).spec
    exits = {**spec["exits"], "max_bars": int(spec["exits"].get("max_bars") or 10) + 1}
    return {"template_version_id": lab["versions"][0], "strategy_id": "SF-XAU-M5-AI-001",
            "hypothesis": "Momentum after a quiet hour continues, because late orders follow the first move.",
            "indicators": spec["indicators"], "entries": spec["entries"], "exits": exits, **change}  # fmt: skip


def test_a_draft_copies_the_frozen_sections_and_is_registered_only_by_the_operator(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    call = tools.Call(_ctx(client), "research", "c", lab["actor"])
    idea = _idea(lab, client)
    assert _refused(call, "create_strategy_draft", **{**idea, "risk": {"per_trade": 1}}) == "invalid_arguments"
    assert _refused(call, "create_strategy_draft", **{**idea, "hypothesis": "It worked so well since 2026-08-12 that we should repeat it."}) \
        == "date_outside_development"  # fmt: skip
    made = tools.invoke(call, "create_strategy_draft", idea)["data"]
    with call.ctx.database.session() as db:
        draft, template = db.get(StrategyDraft, made["draft_id"]), db.get(FactoryStrategyVersion, lab["versions"][0])
        for frozen in ("risk", "costs", "execution", "filters", "conventions", "engine", "instrument", "timeframe"):
            assert draft.spec[frozen] == template.spec[frozen]
        before = db.scalar(select(func.count()).select_from(FactoryStrategyVersion))
    assert _refused(call, "create_strategy_draft", **idea) == "name_taken"
    copy = {**idea, "strategy_id": "SF-XAU-M5-AI-002", "exits": template.spec["exits"]}
    assert _refused(call, "create_strategy_draft", **copy) == "same_rules"
    assert tools.invoke(call, "check_strategy_feasibility", {"draft_id": made["draft_id"]})["data"]["stages"]
    with call.ctx.database.session() as db:  # a waiting registration of the kind the installed release prepares
        tasks.prepare(db, call, "strategy_registration", "Register it", "s", {"draft_id": made["draft_id"], "spec_sha256": draft.spec_sha256,
                                                                              "card": {"rules": {"exits": draft.spec["exits"]}}})  # fmt: skip
    task = client.get(f"{URL}/tasks").json()["tasks"][0]
    assert task["card"]["rules"]["exits"] == draft.spec["exits"]  # the operator sees what is registered
    with call.ctx.database.session() as db:
        assert db.scalar(select(func.count()).select_from(FactoryStrategyVersion)) == before
    done = _approve(client, task)
    assert done.status_code == 200 and done.json()["status"] == "done"
    with call.ctx.database.session() as db:
        assert db.get(FactoryStrategyVersion, made["would_be_version_id"]).source_file.startswith("generated:")


def test_an_unqualified_version_is_no_paper_candidate(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    assert _refused(_call(client), "prepare_paper_candidate", version_id=lab["versions"][0]) == "not_qualified"


def test_recorded_tasks_guard_the_downgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from maq_api.db.session import Database

    db = Database(f"sqlite:///{tmp_path / 'a.db'}")
    db.upgrade()
    with db.session() as s:
        s.add(AssistantTask(kind="backtest", title="t", params={}, params_sha256="0" * 64, expires_at=datetime.now(UTC)))
    with pytest.raises(ValueError, match="MAQ_ALLOW_DROP_ASSISTANT_TASKS=1"):
        db.downgrade("0027_account_type_ea_magic")
    monkeypatch.setenv("MAQ_ALLOW_DROP_ASSISTANT_TASKS", "1")
    db.downgrade("0027_account_type_ea_magic")
    db.upgrade()
    assert db.current_revision() == "0028_ai_assistant"
    db.dispose()


def test_the_audit_log_shows_the_assistants_own_entries(client: TestClient) -> None:
    client.post(f"{URL}/connection/test")
    _save(client, language="sq")
    actions = [e["action"] for e in client.get(f"{URL}/audit").json()["entries"]]
    assert "assistant.connection_tested" in actions and any(a.startswith("config.version") for a in actions)
    assert config.KIND == "assistant_settings"


# ---------------------------------------------------------------------------------------------- the client on the server (OD-59)
def test_a_lost_sign_in_shows_until_a_new_one_and_a_model_is_named(client: TestClient, connected: Callable[..., Fake]) -> None:
    events = iter([connection.RuntimeEvent("session", "s-1", details={"model": "model-b"}), connection.RuntimeEvent("failed", code="login_lost")])
    fake = connected(lambda _: events)
    _end(client, _send(client, _chat(client)).json()["turn_id"])
    me = _ctx(client).assistant
    me.test(asked=False)  # the program still says "signed in": the failed answer knows better
    view = client.get(f"{URL}/state").json()
    assert (view["ready"], view["blocked_by"], view["connection"]["reason"]) == (False, "connection_not_verified", "login_lost")
    ends = datetime.now(UTC) + timedelta(days=30)
    old, why = fake.probe, me._lost
    fake.probe = lambda fresh=False: connection.Probe(True, "ok", "9.9.9", None, ("model-a",), "subscription", "max", ends)  # type: ignore[method-assign]
    me.test(asked=False)  # a new sign-in ends it without a click
    assert me.verified()
    fake.probe, me._lost = old, (why[0], why[1], datetime.now(UTC) - timedelta(hours=2))  # type: ignore[method-assign]
    me.test(asked=False)  # the same sign-in, for example a renewed subscription: tried again after an hour
    assert me.verified()
    fake.probe = lambda fresh=False: connection.Probe(True, "ok", "9.9.9", None, ("model-a",), "subscription", "max", ends)  # type: ignore[method-assign]
    me.test(asked=False)
    view = client.get(f"{URL}/state").json()["connection"]
    assert view["status"] == "connected" and view["plan"] == "max" and view["login_ends_at"] is not None


def test_paid_extra_usage_pauses_the_chat(client: TestClient, connected: Callable[..., Fake]) -> None:
    connected(lambda _: iter([connection.RuntimeEvent("limit", code="usage_credits")]))
    _end(client, _send(client, _chat(client)).json()["turn_id"])
    view = client.get(f"{URL}/state").json()
    assert (view["blocked_by"], view["connection"]["status"], view["connection"]["reason"]) == ("usage_limit", "limited", "usage_credits")


def test_a_lost_session_gets_the_end_of_the_chat_back(client: TestClient, connected: Callable[..., Fake]) -> None:
    fake = connected(_say("the first answer"))
    chat = _chat(client)
    _end(client, _send(client, chat, "the first question").json()["turn_id"])
    _end(client, _send(client, chat, "the second question").json()["turn_id"])
    assert fake.requests[0].history == ""
    assert fake.requests[1].history == "Operator: the first question\n\nAssistant: the first answer"
    client.post(f"{URL}/conversations/{chat}/delete")
    fake.probe = lambda fresh=False: connection.Probe(False, "not_signed_in")  # type: ignore[method-assign]
    _ctx(client).assistant.test()
    _ctx(client).assistant.tidy()  # a deleted chat leaves the container, signed in or not
    assert fake.kept == []


def test_a_wrong_address_or_folder_never_stops_the_api(tmp_path: Path) -> None:
    assert claude_code.client(None, tmp_path) is None and claude_code.client("http://techi-assistant:8790", None) is None
    for bad in ("https://api.example.org", "http://10.0.0.1:80", "http://techi-assistant:8790/x", "http://postgres:5432"):
        assert claude_code.client(bad, tmp_path) is None
    assert claude_code.client("http://techi-assistant:8790", tmp_path) is not None
    token = tmp_path / claude_code.LINK / "token"
    assert len(token.read_text()) == 64 and claude_code.link_token(tmp_path) == token.read_text()
    token.write_text("short")
    assert claude_code.client("http://techi-assistant:8790", tmp_path) is None


def test_another_client_cannot_be_chosen(client: TestClient) -> None:
    refused = _save(client, connection_method="mcp_client")
    assert (refused.status_code, refused.json()["error"]) == (422, "method_not_available")
