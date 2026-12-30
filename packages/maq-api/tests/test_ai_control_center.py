"""AI Control Center end to end on synthetic data: one chat, a separate research session, one approval, recommendations, quotas.

The provider client is a fake; the research engine, the campaigns, the registry and the approvals are the real ones."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from maq_api.assistant import config, connection, drafting, service, tasks, tools
from maq_api.db.models import (
    AssistantConversation,
    AssistantMessage,
    AssistantTask,
    ConfigAuditEvent,
    FactoryStrategyVersion,
    StrategyDraft,
)
from maq_api.research import campaigns, knowledge
from maq_api.services import config_versions as cv
from maq_api.services import research_hypotheses

from .test_assistant import (  # noqa: F401
    URL,
    Fake,
    _approve,
    _backtest_task,
    _call,
    _chat,
    _ctx,
    _end,
    _refused,
    _save,
    _say,
    client,
    connected,
)
from .test_crypto_phase0 import reauth
from .test_research_campaigns import _body, _drive, lab  # noqa: F401

CANARY = "CANARY-7f3a"
BRIEF = {"timeframe": "M5", "style": "scalping", "mechanism": "pullback_touch", "new_information": f"The return is measured in ATR, {CANARY}"}
IDEA = {
    "strategy_id": "SF-XAU-M5-CC-001",
    "hypothesis": "A shallow return to the average in a trend is bought by late orders; it is wrong when returns after costs stay below random entries.",
    "indicators": {"ema21": {"kind": "ema", "period": 21, "source": "close"}, "atr2": {"kind": "atr", "period": 2, "source": "close"}},
    "entries": [{"side": "buy", "all": [{"left": "low", "op": "le", "right": "ema21"}, {"left": "close", "op": "gt", "right": "ema21"}]}],
    "exits": {"atr": "atr2", "stop_loss_atr": 1.0, "take_profit_atr": 1.0, "max_bars": 6, "trailing": "none"},
}


@pytest.fixture
def ready(client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:  # noqa: F811
    """The laboratory's synthetic datasets take the place of the registered defaults; its first version is the only template."""
    body = _body(lab)
    monkeypatch.setattr(campaigns, "resolved_defaults", lambda _: {
        "development": body["development"], "robustness": body["robustness"], "limits": {"backtests_per_version": 4}, "problems": []})  # fmt: skip
    monkeypatch.setattr(campaigns, "ai_templates", lambda _: [
        {"template": lab["versions"][0], "strategy_id": "SF-T-A", "instrument": "XAUUSD", "timeframe": "M5"}])  # fmt: skip
    known = {sha: {"source_kind": "thirdparty_ticks", "timeframe": "M5"} for sha in (lab["dev"], lab["rob"])}
    monkeypatch.setattr(drafting, "index_of", lambda _: {**lab["store"].index(), "datasets": known})
    return lab


def _ask(request: connection.TurnRequest, name: str, **arguments: Any) -> dict[str, Any]:
    answer = request.call_tool(name, arguments)
    return dict(json.loads(answer["content"][0]["text"]))


def _operator(client: TestClient, ready: dict[str, Any], chat: str | None = "c") -> tools.Call:  # noqa: F811
    return tools.Call(_ctx(client), "general", chat, ready["actor"])


def _writes(**change: Any) -> Callable[[connection.TurnRequest], Iterator[connection.RuntimeEvent]]:
    """A client that talks in the chat and writes a draft in a research session."""

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        if request.kind == "research":
            template = request.text.split("from: ")[1].split(".")[0]
            seen = [_ask(request, "inspect_strategy", version_id=template), _ask(request, "list_strategies"),
                    _ask(request, "get_learning_insights", version_id=template), _ask(request, "get_test_inputs")]  # fmt: skip
            script.seen = json.dumps(seen)  # type: ignore[attr-defined]
            made = _ask(request, "create_strategy_draft", template_version_id=template, **{**IDEA, **change})
            script.made = made  # type: ignore[attr-defined]
            yield connection.RuntimeEvent("text", "It buys a shallow return in a trend.")
        else:
            yield connection.RuntimeEvent("session", "s-1")
            yield connection.RuntimeEvent("text", "fine")

    return script


def _task(client: TestClient, task_id: str) -> dict[str, Any]:  # noqa: F811
    return dict(client.get(f"{URL}/tasks/{task_id}").json())


def _until(client: TestClient, task_id: str, *states: str) -> dict[str, Any]:  # noqa: F811
    until = time.monotonic() + 15
    while (task := _task(client, task_id))["state"] not in states or client.get(f"{URL}/state").json()["background"] is not None:
        assert time.monotonic() < until, task
        time.sleep(0.02)
    return task


def _confirm(client: TestClient, task: dict[str, Any], **change: Any) -> Any:  # noqa: F811
    return client.post(f"{URL}/tasks/{task['id']}/confirm", json={"params_sha256": task["params_sha256"], **change})


def _brief(client: TestClient, chat: str, **change: Any) -> dict[str, Any]:  # noqa: F811
    made = tools.invoke(_call(client, chat=chat), "propose_research_brief", {**BRIEF, **change})["data"]
    return _task(client, made["task_id"])


# ------------------------------------------------------------------------------------------------------------ from idea to result
def test_from_the_one_chat_to_a_tested_strategy_and_its_lesson(client: TestClient, connected: Callable[..., Fake], ready: dict[str, Any]) -> None:  # noqa: F811
    fake = connected(_writes())
    chat = _chat(client)
    brief = _brief(client, chat)
    assert brief["state"] == "proposal" and brief["actions"][0] == "confirm" and brief["card"]["brief"]["template"]["strategy_id"] == "SF-T-A"
    first = brief["card"]["evidence"]  # the operator reads the studies, the baseline and the closed family before anything is written
    assert brief["card"]["diversity"]["records"] and "(G1)" in first["baseline"] and "(G2)" in first["baseline"] and first["standing"].startswith("Exploratory")
    assert first["closed_family"].startswith("OD-57") and CANARY in first["new_information"] and "evidence.new_information" in brief["ai_text"]
    assert client.post(f"{URL}/tasks/{brief['id']}/approve", json={"params_sha256": brief["params_sha256"], **reauth(client)}).status_code == 409
    assert _confirm(client, brief).status_code == 200
    brief = _until(client, brief["id"], "draft")
    draft = brief["result"]["draft_id"]
    assert brief["card"]["feasibility"]["possible"] is True and brief["card"]["diversity"]["records"]  # the studies of a pullback
    notice = client.get(f"{URL}/conversations/{chat}").json()["messages"][-1]
    assert notice["role"] == "notice" and draft in notice["text"]

    _end(client, client.post(f"{URL}/conversations/{chat}/messages", json={"text": "test it"}).json()["turn_id"])
    assert draft in fake.requests[-1].text and fake.requests[-1].kind == "general"  # the chat's own session learns of it

    made = tools.invoke(_operator(client, ready, chat), "propose_draft_test",
                        {"draft_id": draft, "reason": "A first counted test of a simple pullback idea."})["data"]  # fmt: skip
    task = _task(client, made["task_id"])
    card = task["card"]
    assert card["evidence"]["closed_family"].startswith("OD-57") and card["evidence"]["reason"] == "A first counted test of a simple pullback idea."
    assert CANARY in card["evidence"]["new_information"]  # what the brief said is new
    assert task["state"] == "awaiting_approval" and card["plan"]["runs"] == 4 and card["plan"]["ai_usd"] == 0
    assert card["trials"]["after"]["n_sel"] == card["trials"]["before"]["n_sel"] + 1 and card["risk"] and card["rules"]["exits"]["max_bars"] == 6
    with _ctx(client).database.session() as db:
        versions = db.scalar(select(func.count()).select_from(FactoryStrategyVersion))
    assert versions == 2  # nothing is registered before the approval
    done = _approve(client, task)
    assert done.status_code == 200, done.text
    assert done.json()["state"] == "running" and done.json()["result"]["hypothesis"] == "h-0001"
    with _ctx(client).database.session() as db:
        said = research_hypotheses.listing(db)[0]
    assert said["content"]["status"] == "under_test" and said["content"]["applies_to"] == [done.json()["result"]["version_id"]]

    _drive(client, ready, done.json()["result"]["campaign"])
    ended = _task(client, task["id"])
    assert ended["state"] == "completed" and ended["outcome"] in ("candidate_found", "no_candidate", "inconclusive")
    assert ended["progress"] is None and _task(client, brief["id"])["state"] == "draft"
    seen = tools.invoke(_call(client, chat=chat), "get_research_campaign", {"campaign": done.json()["result"]["campaign"]})["data"]
    assert seen["status"] == "completed" and seen["budget"]["spent_usd"] == 0
    assert client.get(f"{URL}/state").json()["quotas"]["tests"]["used"] == 1


def _where(text: str, word: str) -> str:
    at = text.find(word)
    return f"{word}: ...{text[max(0, at - 90):at + 90]}..."


def test_nothing_of_the_chat_reaches_the_research_session(client: TestClient, connected: Callable[..., Fake], ready: dict[str, Any]) -> None:  # noqa: F811
    script = _writes()
    fake = connected(script)
    chat = client.post(f"{URL}/conversations", json={"kind": "general", "title": f"title {CANARY}"}).json()["id"]
    _end(client, client.post(f"{URL}/conversations/{chat}/messages", json={"text": f"it lost on 2026-08-20, {CANARY}"}).json()["turn_id"])
    advice = _advice(client, chat, title=f"Study the pullback {CANARY}", evidence=f"Lost 9 of 10 positions, {CANARY}")
    brief = _brief(client, chat, recommendation_id=advice)
    assert _confirm(client, brief).status_code == 200
    _until(client, brief["id"], "draft")
    request = next(r for r in fake.requests if r.kind == "research")
    everything = json.dumps([request.text, request.instructions, request.history, request.page, request.tools]) + script.seen  # type: ignore[attr-defined]
    for marker in (CANARY, chat, advice, brief["id"], "2026-08", "propose_recommendation", "Lost 9"):
        assert everything.find(marker) < 0, _where(everything, marker)
    assert request.resume is None and request.history == "" and request.page is None and request.conversation_id != chat
    assert {t["name"] for t in request.tools} == set(tools.BRIEF_TOOLS)
    for name in ("get_scalping_period", "propose_draft_test", "propose_backtest", "search_studies", "list_recommendations"):
        assert request.call_tool(name, {})["isError"]
    assert request.instructions.count("development evidence only") == 1
    with _ctx(client).database.session() as db:  # and the session leaves no chat behind
        assert db.scalar(select(func.count()).select_from(AssistantConversation)) == 1


@pytest.mark.parametrize(("change", "code"), [
    ({"entries": [{"side": "buy", "all": [{"left": "close", "op": "gt", "right": "open"}]}]}, "other_mechanism"),
    ({"exits": {**IDEA["exits"], "max_bars": 200}}, "outside_style"),  # type: ignore[dict-item]
])  # fmt: skip
def test_the_draft_must_be_the_idea_of_the_brief(client: TestClient, connected: Callable[..., Fake], ready: dict[str, Any],  # noqa: F811
                                                 change: dict[str, Any], code: str) -> None:  # fmt: skip
    script = _writes(**change)
    connected(script)
    brief = _brief(client, _chat(client))
    _confirm(client, brief)
    ended = _until(client, brief["id"], "failed")
    assert script.made["refused"] == code and ended["reason"] == "no_draft" and ended["result"]["explanation"]  # type: ignore[attr-defined]
    assert client.get(f"{URL}/state").json()["quotas"]["drafts"]["used"] == 0


def test_a_brief_takes_no_free_text(client: TestClient, ready: dict[str, Any]) -> None:  # noqa: F811
    call = _call(client)
    for wrong in ({"note": "buy at 4123"}, {"mechanism": "buy after a loss"}, {"style": "swing"}, {"timeframe": "M1"}, {"instrument": "EURUSD"}):
        assert _refused(call, "propose_research_brief", **{**BRIEF, **wrong}) == "invalid_arguments"
    assert _refused(call, "propose_research_brief", **{**BRIEF, "timeframe": "H1"}) == "style_timeframe"
    assert _refused(call, "propose_research_brief", **{**BRIEF, "timeframe": "M15", "style": "intraday"}) == "no_template"


def test_an_idea_tested_before_needs_a_written_reason_and_no_idea_needs_a_positive_study(client: TestClient, ready: dict[str, Any],  # noqa: F811
                                                                                         monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    call, plain = _call(client), {k: v for k, v in BRIEF.items() if k != "new_information"}
    with pytest.raises(tools.ToolRefused, match=r"tested before: scalping\.") as refused:  # the studies are named
        tools.invoke(call, "propose_research_brief", plain)
    assert refused.value.code == "new_information_needed"
    assert _refused(call, "propose_research_brief", **{**plain, "new_information": "better"}) == "invalid_arguments"
    monkeypatch.setattr(drafting, "related", lambda *_: [])  # nothing is known about it: it passes without a study and without a reason
    made = tools.invoke(call, "propose_research_brief", plain)["data"]
    card = _task(client, made["task_id"])["card"]
    assert card["diversity"]["level"] == "new" and card["evidence"]["new_information"] is None


def test_a_session_waits_for_the_answer_and_is_stopped_with_its_task(client: TestClient, connected: Callable[..., Fake], ready: dict[str, Any]) -> None:  # noqa: F811
    hold, inside, write = threading.Event(), threading.Event(), threading.Event()

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        if request.kind == "research":
            inside.set()
        (write if request.kind == "research" else hold).wait(10)
        yield connection.RuntimeEvent("text", "x")

    connected(script)
    chat = _chat(client)
    turn = client.post(f"{URL}/conversations/{chat}/messages", json={"text": "hello"}).json()["turn_id"]
    brief = _brief(client, chat)
    assert _confirm(client, brief).json()["state"] == "approved" and not inside.wait(0.2)
    hold.set()
    _end(client, turn)
    assert inside.wait(10)
    state = client.get(f"{URL}/state").json()
    assert state["background"]["task_id"] == brief["id"] and state["active_turn"] is None
    busy = client.post(f"{URL}/conversations/{chat}/messages", json={"text": "and now?"})
    assert busy.json()["error"] == "turn_running"
    assert client.post(f"{URL}/tasks/{brief['id']}/withdraw").json()["state"] == "cancelled"
    assert client.get(f"{URL}/state").json()["background"] is None
    write.set()
    assert _task(client, brief["id"])["state"] == "cancelled"


def test_a_restart_never_repeats_a_session_and_a_limit_only_pauses_it(client: TestClient, connected: Callable[..., Fake], ready: dict[str, Any]) -> None:  # noqa: F811
    limit = [True]

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        if limit[0]:
            yield connection.RuntimeEvent("limit", resets_at=datetime.now(UTC) + timedelta(hours=1))
            return
        yield from _writes()(request)

    fake = connected(script)
    brief = _brief(client, _chat(client))
    _confirm(client, brief)
    paused = _until(client, brief["id"], "blocked")
    assert paused["reason"] == "usage_limit" and len(fake.requests) == 1
    limit[0], me = False, _ctx(client).assistant
    me.write_next_draft()
    assert len(fake.requests) == 1  # still limited: nothing is sent
    me._limited_until = None
    me.write_next_draft()
    _until(client, brief["id"], "draft")

    with _ctx(client).database.session() as db:
        db.execute(update(AssistantTask).where(AssistantTask.id == brief["id"]).values(status="running", result=None))
    me.recover()
    assert (_task(client, brief["id"])["state"], _task(client, brief["id"])["reason"]) == ("failed", "interrupted")
    assert len([r for r in fake.requests if r.kind == "research"]) == 2


# -------------------------------------------------------------------------------------------------------------------- approvals
def test_an_approval_belongs_to_one_release_and_one_version_of_the_settings(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    task = _backtest_task(client, lab)
    assert _save(client, language="sq").status_code == 200
    seen = _task(client, task["id"])
    assert seen["state"] == "blocked" and seen["reason"] == "platform_changed" and "approve" not in seen["actions"]
    assert _approve(client, task).json()["error"] == "platform_changed"
    with _ctx(client).database.session() as db:
        said = [r.summary for r in db.scalars(select(ConfigAuditEvent).where(ConfigAuditEvent.action == "assistant.approval_refused"))]
        assert said == ["approval refused: platform_changed"] and campaigns.listing(db) == []


def test_two_approvals_at_the_same_time_run_the_work_once(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    task, ctx, answers = _backtest_task(client, lab), _ctx(client), []

    def decide() -> None:
        try:
            with ctx.database.session() as db:
                answers.append(tasks.approve(db, ctx, task["id"], task["params_sha256"], lab["actor"])["state"])
        except Exception as error:
            answers.append(getattr(error, "code", type(error).__name__))

    threads = [threading.Thread(target=decide) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert answers.count("running") == 1 and len(answers) == 4, answers
    with ctx.database.session() as db:
        assert len(campaigns.listing(db)) == 1


def test_a_changed_draft_and_a_paid_campaign_are_refused(client: TestClient, connected: Callable[..., Fake], ready: dict[str, Any],  # noqa: F811
                                                         monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    connected(_writes())
    brief = _brief(client, _chat(client))
    _confirm(client, brief)
    draft = _until(client, brief["id"], "draft")["result"]["draft_id"]
    call = _operator(client, ready)
    made = tools.invoke(call, "propose_draft_test", {"draft_id": draft, "reason": "A first counted test of this idea."})["data"]
    with _ctx(client).database.session() as db:
        row = db.get(StrategyDraft, draft)
        assert row is not None
        row.spec_sha256 = "0" * 64
    assert _approve(client, _task(client, made["task_id"])).json()["error"] == "draft_changed"
    monkeypatch.setattr(tasks, "may_spend", lambda _: True)
    key = _started(client, ready)
    with _ctx(client).database.session() as db:
        campaigns.act(db, ready["actor"], key, "pause")
    assert _refused(call, "propose_campaign_action", campaign=key, action="resume") == "paid_campaign"


def _started(client: TestClient, lab: dict[str, Any]) -> str:  # noqa: F811
    with _ctx(client).database.session() as db:
        key = str(campaigns.create(db, lab["actor"], _body(lab))["key"])
        campaigns.act(db, lab["actor"], key, "start")
    return key


def test_a_paused_campaign_reads_paused_and_goes_on_after_an_approval(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    done = _approve(client, _backtest_task(client, lab)).json()
    key, call = done["result"]["campaign"], _call(client)
    for action, state in (("pause", "blocked"), ("resume", "running")):
        made = tools.invoke(call, "propose_campaign_action", {"campaign": key, "action": action})["data"]
        assert _approve(client, _task(client, made["task_id"])).status_code == 200
        assert _task(client, done["id"])["state"] == state
    assert _refused(call, "propose_campaign_action", campaign=key, action="resume") == "not_possible"
    assert _refused(call, "propose_campaign_action", campaign=key, action="recovery") == "not_finished"


# --------------------------------------------------------------------------------------------------------- quotas and permissions
def test_the_operator_chooses_the_quotas_and_nothing_gives_them_back(client: TestClient, connected: Callable[..., Fake], ready: dict[str, Any]) -> None:  # noqa: F811
    connected(_writes())
    first = client.get(f"{URL}/settings").json()
    assert (first["settings"]["drafts_per_day"], first["settings"]["tests_per_week"]) == (5, 5)
    assert _save(client, drafts_per_day=1, tests_per_week=0).status_code == 200
    assert _save(client, drafts_per_day=99).json()["error"] == "invalid_settings"
    chat = _chat(client)
    brief, second = _brief(client, chat), _brief(client, chat, mechanism="band_fade")
    _confirm(client, brief)
    draft = _until(client, brief["id"], "draft")["result"]["draft_id"]
    with _ctx(client).database.session() as db:
        db.delete(db.get(StrategyDraft, draft))
    assert client.get(f"{URL}/state").json()["quotas"]["drafts"] == {"used": 1, "limit": 1, "window": "24h"}
    assert _confirm(client, second).json()["error"] == "draft_quota"
    assert _refused(_call(client), "propose_research_brief", **{**BRIEF, "mechanism": "failed_break"}) == "draft_quota"
    with pytest.raises(tools.ToolRefused) as full:
        tools.invoke(_call(client), "propose_backtest",
                     {"name": "again", "version_ids": ready["versions"][:1], "reason": "Worth one more counted trial."})  # fmt: skip
    assert full.value.code == "test_quota"
    task = _backtest_task(client, ready)
    assert _approve(client, task).json()["error"] == "test_quota"


def test_settings_from_before_the_modules_keep_what_was_closed(client: TestClient) -> None:  # noqa: F811
    old = {"monitoring": "allowed", "drafts": "off", "research": "approval", "paper": "off"}
    assert _save(client, permissions=old).status_code == 200
    now = client.get(f"{URL}/settings").json()
    assert now["settings"]["permissions"] == {"system": "allowed", "trading": "allowed", "record": "allowed", "drafts": "off",
                                              "recommendations": "off", "research": "approval", "paper": "off"}  # fmt: skip
    assert now["profile"] == "custom"
    for name, values in now["options"]["profiles"].items():
        assert _save(client, permissions=values).json()["profile"] == name
    with _ctx(client).database.session() as db:  # the stored document of the installed release
        row = db.scalar(select(cv.ConfigVersion).where(cv.ConfigVersion.kind == config.KIND).order_by(cv.ConfigVersion.version).limit(1))
        assert row is not None
        config.AssistantSettings.model_validate({**row.content, "permissions": {**old, "monitoring": "off"}})


def test_each_module_closes_only_its_own_tools(client: TestClient) -> None:  # noqa: F811
    closed = {**config.PROFILES["operator"], "trading": "off"}
    assert _save(client, permissions=closed).status_code == 200
    call = _call(client)
    for tool in tools.TOOLS:
        if "general" in tool.kinds and tool.args is tools.NoArgs:
            if tool.permission == "trading":
                assert _refused(call, tool.name) == "permission_off"
            else:
                tools.invoke(call, tool.name, {})
    observer = {t.name for t in tools.offered("general", config.AssistantSettings(permissions=config.Permissions(**config.PROFILES["observer"])))}  # type: ignore[arg-type]
    assert not observer & {"propose_research_brief", "propose_draft_test", "propose_backtest", "propose_campaign_action", "prepare_paper_candidate"}


# -------------------------------------------------------------------------------------------------------------- recommendations
ADVICE: dict[str, Any] = {
    "title": "Read the refusals of the tick stream", "category": "system", "priority": "medium",
    "problem": "Refused signals are not followed after a reconnect.", "evidence": "One status read, no sample of its own.",
    "sources": [{"kind": "tool", "ref": "get_system_status"}], "cause": {"text": "The counter restarts.", "certainty": "suspected"},
    "improvement": "Keep the counter over a reconnect of the stream.", "expected_effect": "The reason of a quiet hour can be read.",
    "uncertainty": "high", "technical_risk": "Low, one counter.", "effort": "small", "cost": "No AI cost.",
    "test_method": "Reconnect in a test and compare the counters.", "operator_action": "Decide if it is worth a change.",
}  # fmt: skip


def _advice(client: TestClient, chat: str | None = "c", **change: Any) -> str:  # noqa: F811
    call = _call(client, chat=chat)
    tools.invoke(call, "get_system_status", {})
    return str(tools.invoke(call, "propose_recommendation", {**ADVICE, **change})["data"]["task_id"])


def test_a_recommendation_is_decided_and_followed_to_its_end(client: TestClient) -> None:  # noqa: F811
    advice = _advice(client)
    assert client.get(f"{URL}/tasks").json()["tasks"] == []
    listed = client.get(f"{URL}/tasks", params={"group": "recommendations"}).json()["tasks"][0]
    assert listed["id"] == advice and listed["state"] == "proposal" and listed["recommendation"]["sources"][0]["title"] == "System status"
    state = client.get(f"{URL}/state").json()
    assert (state["waiting_approval"], state["open_recommendations"]) == (0, 1)
    assert client.post(f"{URL}/tasks/{advice}/outcome", json={"outcome": "worked"}).json()["error"] == "not_accepted"
    assert _confirm(client, listed).json()["state"] == "accepted"
    ended = client.post(f"{URL}/tasks/{advice}/outcome", json={"outcome": "did_not_work", "note": "The counter was not the cause."}).json()
    assert ended["recommendation"]["result"]["source"] == "operator"
    before = tools.invoke(_call(client), "list_recommendations", {})["data"]
    assert before["outcomes"]["did_not_work"] == 1 and before["recommendations"][0]["outcome_note"] == "The counter was not the cause."
    with pytest.raises(tools.ToolRefused, match="did_not_work"):  # the same advice again, slightly reworded
        _advice(client, title="Read the refusals of the tick streams")
    assert client.post(f"{URL}/tasks/{advice}/archive").json()["state"] == "archived"


def test_a_recommendation_without_checked_evidence_is_refused(client: TestClient) -> None:  # noqa: F811
    call = _call(client)
    assert _refused(call, "propose_recommendation", **ADVICE) == "unknown_source"  # the tool never answered in this chat
    tools.invoke(call, "get_system_status", {})
    for sources in ([{"kind": "knowledge", "ref": "no-such-study"}], [{"kind": "campaign", "ref": "rc-9999"}], [{"kind": "task", "ref": "0" * 32}]):
        assert _refused(call, "propose_recommendation", **{**ADVICE, "sources": sources}) == "unknown_source"
    wrong = ({"sources": []}, {"uncertainty": "insufficient_evidence", "cause": {"text": "It is so.", "certainty": "confirmed"}},
             {"category": "strategy"}, {"category": "trading", "priority": "high", "uncertainty": "insufficient_evidence"})  # fmt: skip
    for change in wrong:
        assert _refused(call, "propose_recommendation", **{**ADVICE, **change}) == "invalid_arguments"
    assert _refused(call, "propose_recommendation", **{**ADVICE, "evidence": "gc_volume was high in the sample"}) == "licensed_data"
    weak = tools.invoke(call, "propose_recommendation", {**ADVICE, "sources": [], "uncertainty": "insufficient_evidence"})["data"]
    assert _task(client, weak["task_id"])["recommendation"]["uncertainty"] == "insufficient_evidence"


def test_a_closed_idea_needs_a_difference(client: TestClient) -> None:  # noqa: F811
    call = _call(client)
    tools.invoke(call, "get_system_status", {})
    idea = {**ADVICE, "title": "Try an opening range break again", "category": "strategy", "mechanism": "session_range_break", "timeframe": "M5"}
    assert _refused(call, "propose_recommendation", **idea) == "tested_and_failed"
    made = tools.invoke(call, "propose_recommendation", {**idea, "difference": "It trades the failure of the break and not the break, with another exit."})
    closed = _task(client, made["data"]["task_id"])["recommendation"]["related_studies"]
    assert any(r["status"] in ("NO_GO", "REJECTED", "FAIL") for r in closed)


def test_a_test_ends_the_recommendation_it_came_from(client: TestClient, connected: Callable[..., Fake], ready: dict[str, Any]) -> None:  # noqa: F811
    connected(_writes())
    chat = _chat(client)
    advice = _advice(client, chat)
    brief = _brief(client, chat, recommendation_id=advice)
    _confirm(client, brief)
    draft = _until(client, brief["id"], "draft")["result"]["draft_id"]
    made = tools.invoke(_operator(client, ready, chat), "propose_draft_test", {"draft_id": draft, "reason": "The test of the recommendation."})["data"]
    done = _approve(client, _task(client, made["task_id"])).json()
    assert done["related"]["recommendation_id"] == advice
    assert _task(client, advice)["recommendation"]["result"] is None and _task(client, advice)["related"]["task_ids"] == [done["id"], brief["id"]]
    _drive(client, ready, done["result"]["campaign"])
    end, test = _task(client, advice)["recommendation"]["result"], _task(client, done["id"])["outcome"]
    assert end["source"] == "campaign" and end["outcome"] == ("did_not_work" if test == "no_candidate" else "undetermined")


def test_the_review_of_a_session_is_the_operators_click(client: TestClient, connected: Callable[..., Fake]) -> None:  # noqa: F811
    review = {"session": "2026-12-24", "facts": [{"text": "No position was opened.", "source": "get_session_review"}], "hypotheses": [],
              "defects": [], "insufficient": [{"text": "Results of the day", "n": 0}], "learned": [], "improvements": [],
              "next_step": "Look again after a session with trades."}  # fmt: skip
    said: list[Any] = []

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        said.append(_ask(request, "save_session_review", **review))
        said.append(_ask(request, "get_session_review"))
        said.append(_ask(request, "save_session_review", **review))
        yield connection.RuntimeEvent("text", "done")

    fake = connected(script)
    chat = _chat(client)
    sent = client.post(f"{URL}/conversations/{chat}/messages", json={"text": "Review the day", "intent": "session_review", "session": "2026-12-24"})
    _end(client, sent.json()["turn_id"])
    assert said[0]["refused"] == "unknown_source" and "data" in said[1] and said[2]["data"]["stored"] is True, said
    assert "get_session_review" in fake.requests[0].text and "2026-12-24" in fake.requests[0].text
    messages = client.get(f"{URL}/conversations/{chat}").json()["messages"]
    assert messages[0]["text"] == "Review the day" and messages[1]["refused"] == ["save_session_review"]
    stored = client.get(f"{URL}/tasks", params={"group": "recommendations"}).json()["tasks"][0]
    assert stored["kind"] == "session_review" and stored["state"] == "completed" and stored["review"]["next_step"] == review["next_step"]
    assert client.get(f"{URL}/state").json()["open_tasks"] == 0


def test_a_task_can_be_talked_about(client: TestClient, connected: Callable[..., Fake]) -> None:  # noqa: F811
    fake = connected(_say("x"))
    advice, chat = _advice(client), _chat(client)
    body = {"text": "why?", "about": advice, "focus": "rc-0042"}
    _end(client, client.post(f"{URL}/conversations/{chat}/messages", json=body).json()["turn_id"])
    told = fake.requests[0].text
    assert "Keep the counter over a reconnect" in told and "rc-0042" in told and told.endswith("why?")
    assert client.post(f"{URL}/conversations/{chat}/messages", json={**body, "about": "0" * 32}).status_code == 404


def test_older_tasks_can_be_read(client: TestClient) -> None:  # noqa: F811
    for n in range(3):
        tools.invoke(_call(client), "prepare_configuration_change",
                     {"title": f"Change number {n}", "page": "/settings", "proposal": f"The proposal with the number {n}."})  # fmt: skip
    first = client.get(f"{URL}/tasks", params={"limit": 2}).json()
    rest = client.get(f"{URL}/tasks", params={"limit": 2, "before": first["tasks"][-1]["created_at"]}).json()
    assert first["more"] is True and rest["more"] is False and [t["title"][-1] for t in (*first["tasks"], *rest["tasks"])] == ["2", "1", "0"]


def test_the_review_keeps_the_research_record_closed_when_it_is(client: TestClient) -> None:  # noqa: F811
    ask = {"session": "2026-12-24"}
    assert "unavailable" not in tools.invoke(_call(client), "get_session_review", ask)["data"]["research"]
    assert _save(client, permissions={**config.PROFILES["operator"], "record": "off"}).status_code == 200
    seen = tools.invoke(_call(client), "get_session_review", ask)["data"]
    assert seen["research"] == {"unavailable": "permission_off"} and {"part": "research", "code": "permission_off"} in seen["unavailable"]


# ------------------------------------------------------------------------------------------------ findings of the independent review
def test_an_earlier_research_chat_can_only_be_read(client: TestClient, connected: Callable[..., Fake]) -> None:  # noqa: F811
    fake = connected(_say("x"))
    assert client.post(f"{URL}/conversations", json={"kind": "research"}).status_code == 422
    with _ctx(client).database.session() as db:
        old = service.create(db, None, "research", "Old")["id"]
    for body in ({"text": "write a draft"}, {"text": "write a draft", "about": _advice(client)}, {"text": "x", "intent": "session_review"}):
        assert client.post(f"{URL}/conversations/{old}/messages", json=body).json()["error"] == "chat_closed"
    assert fake.requests == [] and client.get(f"{URL}/conversations/{old}").json()["messages"] == []


def test_a_brief_that_waited_too_long_holds_nothing(client: TestClient, connected: Callable[..., Fake], ready: dict[str, Any]) -> None:  # noqa: F811
    def limited(_: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        yield connection.RuntimeEvent("limit", resets_at=datetime.now(UTC) + timedelta(hours=30))

    connected(limited)
    assert _save(client, drafts_per_day=1).status_code == 200
    chat = _chat(client)
    brief = _brief(client, chat)
    _confirm(client, brief)
    _until(client, brief["id"], "blocked")
    assert _refused(_call(client), "propose_research_brief", **BRIEF) == "draft_quota"
    with _ctx(client).database.session() as db:
        db.execute(update(AssistantTask).where(AssistantTask.id == brief["id"]).values(expires_at=datetime.now(UTC) - timedelta(minutes=1)))
    assert _task(client, brief["id"])["state"] == "expired"
    assert _brief(client, chat)["state"] == "proposal"


def test_one_draft_has_one_first_test(client: TestClient, connected: Callable[..., Fake], ready: dict[str, Any]) -> None:  # noqa: F811
    connected(_writes())
    brief = _brief(client, _chat(client))
    _confirm(client, brief)
    draft, call = _until(client, brief["id"], "draft")["result"]["draft_id"], _operator(client, ready)
    made = tools.invoke(call, "propose_draft_test", {"draft_id": draft, "reason": "A first counted test of this idea."})["data"]
    first = _task(client, made["task_id"])
    assert _refused(call, "propose_draft_test", draft_id=draft, reason="The same test with another reason.") == "already_prepared"
    with _ctx(client).database.session() as db:  # the same work that got past the preparation
        row = db.get(AssistantTask, first["id"])
        assert row is not None
        again = tasks.add(db, call, row.kind, "Again", "s", {**row.params, "reason": "again"}, tasks.OPEN, row.expires_at).id
    assert _approve(client, first).status_code == 200
    _drive(client, ready, _task(client, first["id"])["result"]["campaign"])
    assert _approve(client, _task(client, again)).json()["error"] == "already_registered"
    with _ctx(client).database.session() as db:
        assert len(research_hypotheses.listing(db)) == 1 and len(campaigns.listing(db)) == 1


def test_a_later_cancelled_test_hides_no_result(monkeypatch: pytest.MonkeyPatch) -> None:
    ends = {"rc-0001": ("completed", campaigns.NO_CANDIDATE), "rc-0002": ("cancelled", None), "rc-0003": ("completed", "INCONCLUSIVE"), "rc-0004": ("stopped_limit", None)}
    monkeypatch.setattr(tasks, "_campaign", lambda _, key: ends[key])
    rows = [AssistantTask(kind="register_and_test", params={}, result={"campaign": k}) for k in ("rc-0004", "rc-0003", "rc-0002", "rc-0001")]
    advice = AssistantTask(kind="recommendation", params={}, result=None)
    assert [tasks._verdict(None, advice, r)["outcome"] for r in (rows, rows[:3], rows[2:3])] == ["did_not_work", "undetermined", "not_tested"]  # type: ignore[arg-type, index]


def test_a_session_that_cannot_start_ends_and_blocks_nothing(client: TestClient, connected: Callable[..., Fake], ready: dict[str, Any],  # noqa: F811
                                                             monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    connected(_say("still here"))

    def broken(_: Any) -> str:
        raise ValueError("a mechanism this release does not have")

    monkeypatch.setattr(drafting, "session_text", broken)
    chat = _chat(client)
    brief = _brief(client, chat)
    _confirm(client, brief)
    assert _until(client, brief["id"], "failed")["reason"] == "runtime_failed"
    assert client.post(f"{URL}/conversations/{chat}/messages", json={"text": "hello"}).status_code == 202


@pytest.mark.parametrize("drafted", [False, True])
def test_a_restart_of_the_api_is_not_the_operators_word(client: TestClient, connected: Callable[..., Fake], ready: dict[str, Any], drafted: bool) -> None:  # noqa: F811
    inside, hold = threading.Event(), threading.Event()

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        if drafted:
            yield from _writes()(request)
        inside.set()
        hold.wait(10)
        yield connection.RuntimeEvent("text", "late")

    connected(script)
    brief = _brief(client, _chat(client))
    _confirm(client, brief)
    assert inside.wait(10)
    _ctx(client).assistant.stop()
    hold.set()
    seen = _task(client, brief["id"])
    if drafted:
        assert seen["state"] == "draft" and seen["result"]["draft_id"] and seen["card"]["diversity"]["level"] == "not_checked"
    else:
        assert (seen["state"], seen["reason"]) == ("failed", "interrupted")


def test_a_draft_is_kept_when_the_register_cannot_be_read(client: TestClient, connected: Callable[..., Fake], ready: dict[str, Any],  # noqa: F811
                                                          monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from maq_api.research import knowledge

    connected(_writes())
    brief = _brief(client, _chat(client))

    def broken(*_: Any, **__: Any) -> Any:
        raise knowledge.KnowledgeError("broken")

    monkeypatch.setattr(knowledge, "related_to", broken)
    _confirm(client, brief)
    seen = _until(client, brief["id"], "draft")
    assert seen["result"]["draft_id"] and seen["card"]["diversity"]["level"] == "not_checked"


def test_a_closed_idea_needs_a_difference_in_every_category(client: TestClient) -> None:  # noqa: F811
    call = _call(client)
    tools.invoke(call, "get_system_status", {})
    idea = {**ADVICE, "title": "Study the opening range again", "category": "research", "mechanism": "session_range_break", "timeframe": "M5"}
    assert _refused(call, "propose_recommendation", **idea) == "tested_and_failed"


def test_events_of_a_closed_module_stay_out_of_the_review(client: TestClient) -> None:  # noqa: F811
    assert _save(client, permissions={**config.PROFILES["operator"], "system": "off"}).status_code == 200
    seen = tools.invoke(_call(client), "get_session_review", {"session": "2026-12-24"})["data"]
    assert seen["system_events"] == {"unavailable": "permission_off"}


@pytest.mark.parametrize("text", ["4123.5", "4,123.25", "4123.123456", "104123.50"])
def test_a_price_in_a_text_is_replaced(text: str) -> None:
    assert tools._texts({"m": f"the swing at {text} held"}) == {"m": "the swing at [price] held"}


# ------------------------------------------------------------------------------------------------ findings of the second review
def _named(ready: dict[str, Any], client: TestClient, **change: Any) -> Any:  # noqa: F811
    from maq_api.factory.spec import load

    with _ctx(client).database.session() as db:
        template = campaigns._spec_of(db, ready["versions"][0])
    return load({**template, "strategy_id": "SF-XAU-M5-CC-009", **{k: IDEA[k] for k in ("indicators", "entries", "exits")}, **change})


def test_rules_are_compared_by_what_they_compute(client: TestClient, ready: dict[str, Any]) -> None:  # noqa: F811
    first = drafting.rules_identity(_named(ready, client))
    text = json.dumps({k: IDEA[k] for k in ("indicators", "entries", "exits")})
    renamed = json.loads(text.replace("ema21", "avg").replace("atr2", "vol"))
    assert drafting.rules_identity(_named(ready, client, **renamed, strategy_id="SF-XAU-M5-CC-010", description="Other words, long enough.")) == first
    turned = [{"side": "buy", "all": [{"left": "ema21", "op": "lt", "right": "close"}, {"left": "ema21", "op": "ge", "right": "low"}]}]
    assert drafting.rules_identity(_named(ready, client, entries=turned)) == first  # a > b is b < a, in any order
    unread = {**IDEA["indicators"], "atr2": {"kind": "atr", "period": 2, "source": "high"}}  # an ATR reads the bar, not its source
    assert drafting.rules_identity(_named(ready, client, indicators=unread)) == first
    slower = {**IDEA["indicators"], "ema21": {"kind": "ema", "period": 200, "source": "close"}}  # the old name with another meaning
    assert drafting.rules_identity(_named(ready, client, indicators=slower)) != first
    assert drafting.rules_identity(_named(ready, client, entries=[{**IDEA["entries"][0], "side": "sell"}])) != first
    for odd in ("none", "ema", "above"):  # an indicator called like a word of the grammar changes nothing
        assert drafting.rules_identity(_named(ready, client, indicators={**IDEA["indicators"], odd: IDEA["indicators"]["ema21"]})) == first


def test_rules_of_an_exit_are_compared_too(client: TestClient, ready: dict[str, Any]) -> None:  # noqa: F811
    def made(name: str, period: int, turned: bool = False) -> str:
        leave = [{"left": "close", "op": "lt", "right": name}, {"left": "high", "op": "lt", "right": "ema21"}]
        exits = {**IDEA["exits"], "stop_level": {"buy": name}, "exit_when": {"buy": leave[::-1] if turned else leave},
                 "max_stop_distance": {"factor": 3.0, "of": name}}  # fmt: skip
        found = {**IDEA["indicators"], name: {"kind": "lowest", "period": period, "source": "low"}}
        return drafting.rules_identity(_named(ready, client, format="techi-strategy/3", indicators=found, exits=exits))

    assert made("floor", 20) == made("bottom", 20) == made("floor", 20, turned=True)
    assert made("floor", 20) != made("floor", 50)


def test_shared_indicators_are_hashed_once(client: TestClient, ready: dict[str, Any]) -> None:  # noqa: F811
    chain = {**IDEA["indicators"], "d0": {"kind": "diff", "period": 1, "source": "ema21", "subtrahend": "close"}}
    for n in range(1, 28):  # written out in full this would be 2 ** 27 definitions
        chain[f"d{n}"] = {"kind": "diff", "period": 1, "source": f"d{n - 1}", "subtrahend": f"d{n - 1}"}
    spec = _named(ready, client, format="techi-strategy/2", indicators=chain, entries=[{"side": "buy", "all": [{"left": "d27", "op": "gt", "right": 0.0}]}])
    began = time.perf_counter()
    assert len(drafting.rules_identity(spec)) == 64 and time.perf_counter() - began < 1


def test_the_same_rules_under_two_names_get_one_first_test(client: TestClient, connected: Callable[..., Fake], ready: dict[str, Any]) -> None:  # noqa: F811
    chat, waiting = _chat(client), []
    for n, avg in enumerate(("ema21", "avg")):
        rules = json.loads(json.dumps({k: IDEA[k] for k in ("indicators", "entries", "exits")}).replace("ema21", avg))
        connected(_writes(strategy_id=f"SF-XAU-M5-CC-02{n}", **rules), enable=n == 0)
        brief = _brief(client, chat)
        _confirm(client, brief)
        draft = _until(client, brief["id"], "draft")["result"]["draft_id"]
        waiting.append(tools.invoke(_operator(client, ready, chat), "propose_draft_test", {"draft_id": draft, "reason": "A first counted test of the idea."})["data"])
    first = _approve(client, _task(client, waiting[0]["task_id"]))
    assert first.status_code == 200
    _drive(client, ready, first.json()["result"]["campaign"])
    assert _approve(client, _task(client, waiting[1]["task_id"])).json()["error"] == "already_registered"
    with _ctx(client).database.session() as db:
        assert len(campaigns.listing(db)) == 1 and len(research_hypotheses.listing(db)) == 1


def test_a_withdrawn_brief_never_starts_again(client: TestClient, connected: Callable[..., Fake], ready: dict[str, Any]) -> None:  # noqa: F811
    connected(_say("x"))
    brief = _brief(client, _chat(client))
    keep = _ctx(client).assistant._keep_brief
    for state, new, end in (("cancelled", tasks.QUEUED, "cancelled"), ("cancelled", tasks.FAILED, "cancelled"), ("cancelled", tasks.DONE, "cancelled"),
                            ("running", tasks.QUEUED, tasks.QUEUED)):  # fmt: skip
        with _ctx(client).database.session() as db:
            db.execute(update(AssistantTask).where(AssistantTask.id == brief["id"]).values(status=state))
        keep(brief["id"], new, {"reason": "plan_limit"})
        with _ctx(client).database.session() as db:
            assert db.get(AssistantTask, brief["id"]).status == end  # type: ignore[union-attr]


@pytest.mark.parametrize("lost", ["killed", "unchecked"])
def test_a_stored_draft_is_never_lost(client: TestClient, connected: Callable[..., Fake], ready: dict[str, Any], lost: str, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    connected(_writes())
    if lost == "unchecked":
        monkeypatch.setattr(drafting, "brief_result", lambda *_, **__: 1 / 0)
    chat = _chat(client)
    brief = _brief(client, chat)
    _confirm(client, brief)
    seen = _until(client, brief["id"], "draft", "failed")
    with _ctx(client).database.session() as db:
        draft = db.scalar(select(StrategyDraft).where(StrategyDraft.note.like("assistant %")))
        assert draft is not None
        if lost == "killed":  # the process ended before the brief was written
            db.execute(update(AssistantTask).where(AssistantTask.id == brief["id"]).values(status=tasks.RUNNING, result={"session": draft.note[10:]}))
        wanted = draft.id
    if lost == "killed":
        _ctx(client).assistant.recover()
        seen = _task(client, brief["id"])
    assert (seen["state"], seen["reason"]) == ("failed", "interrupted" if lost == "killed" else "runtime_failed")
    assert seen["result"]["draft_id"] == wanted and seen["link"] == "/strategies"
    assert wanted in client.get(f"{URL}/conversations/{chat}").json()["messages"][-1]["text"]


# ------------------------------------------------------------------------------------------------ the limit of tool calls (AQ #39)
ADVICE_STUDY = "scalping.p6-replay"


def _limits(client: TestClient, **change: Any) -> None:  # noqa: F811
    assert _save(client, **change).status_code == 200


def test_reading_never_uses_up_the_calls_kept_for_recommendations(client: TestClient, connected: Callable[..., Fake]) -> None:  # noqa: F811
    said: list[Any] = []

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        for n in range(30):
            said.append(_ask(request, "search_studies", text=f"word{n}"))
        said.append(_ask(request, "read_study", ids=[ADVICE_STUDY, "not.a-study"]))
        for _ in range(8):  # not valid, so nothing is stored: only the counting is looked at
            said.append(_ask(request, "propose_recommendation"))
        yield connection.RuntimeEvent("text", "part one")

    fake = connected(script)
    _limits(client, calls_per_answer=20, kept_calls=6)
    chat = _chat(client)
    _end(client, client.post(f"{URL}/conversations/{chat}/messages", json={"text": "study everything"}).json()["turn_id"])
    reads, stores = said[:31], said[31:]
    assert ["data" in x for x in reads] == [True] * 14 + [False] * 17  # 20 calls, 6 of them kept
    assert reads[14]["refused"] == "tool_limit" and "6 calls are left for propose_recommendation" in reads[14]["message"]
    assert [x["refused"] for x in stores] == ["invalid_arguments"] * 6 + ["tool_limit"] * 2  # and never more than 20 in all
    message = client.get(f"{URL}/conversations/{chat}").json()["messages"][-1]
    assert message["limit"] == {"kind": "calls", "calls": 20, "read": [], "unread": [ADVICE_STUDY]} and len(message["tools"]) == 14
    assert message["refused"].count("search_studies") == 16 and len(message["refused"]) <= service.MAX_REFUSED + 6  # those 6 were calls of the answer

    # the next message goes on from there, once the operator asks for it
    sent = client.post(f"{URL}/conversations/{chat}/messages", json={"text": "Continue the analysis.", "intent": "continue"})
    _end(client, sent.json()["turn_id"])
    told = fake.requests[1].text
    assert f"Still to read: {ADVICE_STUDY}." in told and "The operator's question was: study everything" in told and told.endswith("Continue the analysis.")


def test_only_an_answer_that_was_cut_short_can_go_on(client: TestClient, connected: Callable[..., Fake]) -> None:  # noqa: F811
    connected(_say("x"))
    chat = _chat(client)
    for _ in range(2):
        refused = client.post(f"{URL}/conversations/{chat}/messages", json={"text": "go on", "intent": "continue"})
        assert refused.status_code == 409 and refused.json()["error"] == "nothing_to_continue"
        assert client.get(f"{URL}/state").json()["active_turn"] is None  # the refusal holds nothing
        _end(client, client.post(f"{URL}/conversations/{chat}/messages", json={"text": "hello"}).json()["turn_id"])
    assert client.get(f"{URL}/conversations/{chat}").json()["messages"][-1]["limit"] is None


def test_what_was_read_is_carried_over_several_answers(client: TestClient, connected: Callable[..., Fake]) -> None:  # noqa: F811
    ids = [r.id for r in knowledge.load()][:3]

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        _ask(request, "read_study", ids=[ids[len(fake.requests) - 1]])
        for n in range(25):
            _ask(request, "search_studies", text=f"word{n}")
        _ask(request, "read_study", id=ids[2])
        yield connection.RuntimeEvent("session", "s1")
        yield connection.RuntimeEvent("text", "part")

    fake = connected(script)
    _limits(client, calls_per_answer=20, kept_calls=0)
    chat = _chat(client)
    for body in ({"text": "a"}, {"text": "b", "intent": "continue"}):
        _end(client, client.post(f"{URL}/conversations/{chat}/messages", json=body).json()["turn_id"])
    assert client.get(f"{URL}/conversations/{chat}").json()["messages"][-1]["limit"] == {"kind": "calls", "calls": 20, "read": ids[:2], "unread": [ids[2]]}


def test_nothing_is_kept_when_recommendations_are_off(client: TestClient, connected: Callable[..., Fake]) -> None:  # noqa: F811
    said: list[Any] = []

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        said.extend(_ask(request, "search_studies", text=f"word{n}") for n in range(21))
        raw = request.call_tool("search_studies", {"text": "more"})
        said.append(json.loads(raw["content"][0]["text"]))
        yield connection.RuntimeEvent("text", "x")

    connected(script)
    _limits(client, calls_per_answer=20, permissions={**config.PROFILES["operator"], "recommendations": "off"})
    _end(client, client.post(f"{URL}/conversations/{_chat(client)}/messages", json={"text": "a"}).json()["turn_id"])
    assert ["data" in x for x in said] == [True] * 20 + [False] * 2 and "propose" not in said[-1]["message"]


def test_the_model_is_told_when_few_calls_are_left(client: TestClient, connected: Callable[..., Fake]) -> None:  # noqa: F811
    seen: list[Any] = []

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        seen.extend(request.call_tool("search_studies", {"text": "same"})["content"] for _ in range(14))
        yield connection.RuntimeEvent("text", "x")

    connected(script)
    _limits(client, calls_per_answer=20, kept_calls=6)
    _end(client, client.post(f"{URL}/conversations/{_chat(client)}/messages", json={"text": "a"}).json()["turn_id"])
    told = [json.loads(c[1]["text"]) if len(c) > 1 else {} for c in seen]
    assert [x.get("calls_left_for_reading") for x in told] == [None] * 3 + list(range(10, -1, -1))
    assert "6 calls are left for propose_recommendation" in told[-1]["note"] and told[-2]["note"] is None


def test_the_limits_have_a_ceiling_in_code(client: TestClient) -> None:  # noqa: F811
    for wrong in ({"calls_per_answer": 81}, {"calls_per_answer": 19}, {"kept_calls": 11}, {"kept_calls": -1}, {"calls_per_answer": True}):
        assert _save(client, **wrong).json()["error"] == "invalid_settings", wrong
    old = config.AssistantSettings().model_dump()
    del old["calls_per_answer"], old["kept_calls"]  # a document saved before these two settings
    assert (config.AssistantSettings.model_validate(old).calls_per_answer, config.AssistantSettings.model_validate(old).kept_calls) == (40, 6)


def test_studies_are_read_in_groups(client: TestClient) -> None:  # noqa: F811
    call = _call(client)
    ids = [r.id for r in knowledge.load()][:14]
    got = tools.invoke(call, "read_study", {"ids": [*ids[:3], "no.such-study"]})["data"]
    assert [r["id"] for r in got["records"]] == ids[:3] and got["unknown"] == ["no.such-study"] and got["not_read"] == []
    assert got["records"][0] == tools.invoke(call, "read_study", {"id": ids[0]})["data"]
    assert _refused(call, "read_study", ids=["no.such-study"]) == "unknown_record"
    for wrong in ({}, {"id": ids[0], "ids": ids[:2]}, {"ids": ids[:13]}, {"ids": []}):
        assert _refused(call, "read_study", **wrong) == "invalid_arguments", wrong
    found = tools.invoke(call, "search_studies", {"instrument": "xauusd", "timeframe": ["M1", "M5"], "status": ["NO_GO", "REJECTED"], "detail": "summary"})
    assert found["data"]["rows"] and all(r["status"] in ("NO_GO", "REJECTED") and "status_text" in r for r in found["data"]["rows"])
    assert _refused(call, "search_studies", instrument="GBPUSD") == "invalid_search"


def _answers(client: TestClient, chat: str, **body: Any) -> dict[str, Any]:  # noqa: F811
    sent = client.post(f"{URL}/conversations/{chat}/messages", json={"text": "Continue the analysis.", **body})
    assert sent.status_code in (200, 201, 202), sent.text
    _end(client, sent.json()["turn_id"])
    return dict(client.get(f"{URL}/conversations/{chat}").json()["messages"][-1])


def test_an_answer_that_stops_at_the_last_call_can_go_on_too(client: TestClient, connected: Callable[..., Fake]) -> None:  # noqa: F811
    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        for n in range(14):  # it obeys the countdown and never asks a fifteenth time
            _ask(request, "search_studies", text=f"word{n}")
        yield connection.RuntimeEvent("text", "part")

    connected(script)
    _limits(client, calls_per_answer=20, kept_calls=6)
    message = _answers(client, _chat(client), text="a")
    assert message["limit"] == {"kind": "calls", "calls": 14, "read": [], "unread": []} and message["refused"] == []


@pytest.mark.parametrize("end", ["failed", "limit", "raise"])
def test_a_continuation_that_fails_keeps_the_offer(client: TestClient, connected: Callable[..., Fake], end: str) -> None:  # noqa: F811
    ids = [r.id for r in knowledge.load()][:3]

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        if len(fake.requests) == 1:
            _ask(request, "read_study", id=ids[0])
            for n in range(25):
                _ask(request, "search_studies", text=f"word{n}")
            _ask(request, "read_study", id=ids[1])
            yield connection.RuntimeEvent("session", "s1")
            yield connection.RuntimeEvent("text", "part")
            return
        _ask(request, "read_study", id=ids[2])  # lost with this answer
        if end == "raise":
            raise RuntimeError("gone")
        yield connection.RuntimeEvent(end, code="runtime_failed", resets_at=datetime.now(UTC)) if end == "limit" else connection.RuntimeEvent(end, code="runtime_failed")

    fake = connected(script)
    _limits(client, calls_per_answer=20, kept_calls=0)
    chat = _chat(client)
    first = _answers(client, chat, text="compare them", intent="session_review", session="2026-12-22")
    assert (first["limit"]["read"], first["limit"]["unread"]) == ([ids[0]], [ids[1]])
    second = _answers(client, chat, intent="continue")
    assert second["status"] != "complete" and (second["limit"]["read"], second["limit"]["unread"]) == ([ids[0]], [ids[1], ids[2]])
    _answers(client, chat, intent="continue")
    for told in (fake.requests[1].text, fake.requests[2].text):  # still the first request, however often it is taken up again
        assert "2026-12-22" in told and "save_session_review" in told and "The operator's question was: compare them" in told


def test_a_restart_during_a_continuation_keeps_the_offer(client: TestClient, connected: Callable[..., Fake]) -> None:  # noqa: F811
    connected(_say("x"))
    chat = _chat(client)
    _answers(client, chat, text="a")
    limit = {"kind": "calls", "calls": 40, "read": [], "unread": [ADVICE_STUDY], "asked": 1, "intent": None, "session": None}
    with _ctx(client).database.session() as db:
        db.execute(update(AssistantMessage).where(AssistantMessage.role == "assistant").values(status="streaming", details={"limit": limit}))
    _ctx(client).assistant.recover()
    message = client.get(f"{URL}/conversations/{chat}").json()["messages"][-1]
    assert message["status"] == "failed" and message["limit"]["unread"] == [ADVICE_STUDY]
    # it read nothing: the study is still named, and the offer says why
    assert _answers(client, chat, intent="continue")["limit"] == {"kind": "studies", "calls": 0, "read": [], "unread": [ADVICE_STUDY]}


def test_what_a_timed_out_answer_read_is_read_again(client: TestClient, connected: Callable[..., Fake], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(service, "TURN_SECONDS", 1.0)

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        if len(fake.requests) == 1:
            _ask(request, "read_study", id=ADVICE_STUDY)
            request.cancelled.wait(20)
        yield connection.RuntimeEvent("text", "x")

    fake = connected(script)
    chat = _chat(client)
    assert _answers(client, chat, text="why?")["limit"] == {"kind": "time", "calls": 1, "read": [], "unread": [ADVICE_STUDY]}
    _answers(client, chat, intent="continue")
    assert f"Still to read: {ADVICE_STUDY}." in fake.requests[1].text and "The operator's question was: why?" in fake.requests[1].text


def test_every_unread_study_is_named(client: TestClient, connected: Callable[..., Fake]) -> None:  # noqa: F811
    ids = [r.id for r in knowledge.load()][:36]

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        for n in range(20):
            _ask(request, "search_studies", text=f"word{n}")
        for n in range(0, 36, 12):
            _ask(request, "read_study", ids=[*ids[n : n + 11], ids[n + 11]])
        yield connection.RuntimeEvent("text", "x")

    connected(script)
    _limits(client, calls_per_answer=20, kept_calls=0)
    assert _answers(client, _chat(client), text="a")["limit"]["unread"] == ids


def test_the_setting_does_not_reach_the_session_that_writes_a_draft(client: TestClient) -> None:  # noqa: F811
    assistant = _ctx(client).assistant
    settings = config.AssistantSettings(calls_per_answer=20)
    turn = service.Turn("t", "c", "m", None, datetime.now(UTC), brief="b")
    chat = service.AssistantConversation(id="c", kind="research", title="")
    request = assistant._request(settings, chat, turn, "x", None, brief={"template_version_id": "0" * 64})
    got = [request.call_tool("get_test_inputs", {"n": n}) for n in range(service.BRIEF_CALLS + 1)]
    assert all(len(a["content"]) == 1 for a in got) and [json.loads(a["content"][0]["text"]).get("refused") == "tool_limit" for a in got].index(True) == 40
    assert "operator" not in got[-1]["content"][0]["text"]


def _use_up(request: connection.TurnRequest, *studies: str) -> None:
    """Every call for reading, then a refused question for ``studies``."""
    for n in range(20):
        _ask(request, "search_studies", text=f"word{n}")
    for study in studies:
        _ask(request, "read_study", id=study)


def test_a_study_stays_named_until_it_is_read(client: TestClient, connected: Callable[..., Fake]) -> None:  # noqa: F811
    ids = [r.id for r in knowledge.load()][:2]

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        if len(fake.requests) == 1:
            _use_up(request, *ids)
        elif len(fake.requests) == 2:
            _ask(request, "read_study", id=ids[0])
        elif len(fake.requests) == 3:
            _ask(request, "read_study", id=ids[1])
        yield connection.RuntimeEvent("text", "x")

    fake = connected(script)
    _limits(client, calls_per_answer=20, kept_calls=0)
    chat = _chat(client)
    assert _answers(client, chat, text="a")["limit"]["unread"] == ids
    assert _answers(client, chat, intent="continue")["limit"] == {"kind": "studies", "calls": 1, "read": [ids[0]], "unread": [ids[1]]}
    assert _answers(client, chat, intent="continue")["limit"] is None


def test_only_the_last_answer_can_go_on(client: TestClient, connected: Callable[..., Fake]) -> None:  # noqa: F811
    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        if len(fake.requests) == 1:
            _use_up(request)
        yield connection.RuntimeEvent("text", "x")

    fake = connected(script)
    _limits(client, calls_per_answer=20, kept_calls=0)
    chat = _chat(client)
    assert _answers(client, chat, text="a")["limit"] and _answers(client, chat, text="b")["limit"] is None
    assert client.post(f"{URL}/conversations/{chat}/messages", json={"text": "c", "intent": "continue"}).status_code == 409


def test_a_continuation_knows_its_task_its_page_and_what_was_stored(client: TestClient, connected: Callable[..., Fake]) -> None:  # noqa: F811
    advice = _advice(client, title="Marker of the task the operator speaks about")
    review = {"session": "2026-12-22", "facts": [], "hypotheses": [], "defects": [], "insufficient": [], "learned": [], "improvements": []}

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        if len(fake.requests) < 3:
            _use_up(request, ADVICE_STUDY)
        if len(fake.requests) == 1:
            stored.append(_ask(request, "save_session_review", **review)["data"]["task_id"])
        yield connection.RuntimeEvent("text", "x")

    stored: list[str] = []
    fake = connected(script)
    _limits(client, calls_per_answer=20, kept_calls=2)
    chat = _chat(client)
    older = _advice(client, chat=chat, title="Stored before this analysis began", problem="Another problem.", improvement="Write the reason of every closed day into the log.")
    _answers(client, chat, text="Is this right?", about=advice, focus="rc-0042")
    for n in (1, 2):  # however often it is taken up again
        _answers(client, chat, intent="continue")
        told = fake.requests[n].text
        assert "Marker of the task the operator speaks about" in told and "rc-0042" in told
        assert f"never store it again: session_review {stored[0]}." in told and older not in told
    assert "never store it again" not in fake.requests[0].text


def test_a_running_continuation_holds_the_offer_in_its_row(client: TestClient, connected: Callable[..., Fake]) -> None:  # noqa: F811
    rows: list[Any] = []

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        if len(fake.requests) == 1:
            _use_up(request, ADVICE_STUDY)
        else:
            with _ctx(client).database.session() as db:
                rows.append(db.scalar(select(AssistantMessage.details).where(AssistantMessage.status == "streaming")))
        yield connection.RuntimeEvent("text", "x")

    fake = connected(script)
    _limits(client, calls_per_answer=20, kept_calls=0)
    chat = _chat(client)
    _answers(client, chat, text="a")
    _answers(client, chat, intent="continue")
    assert rows[0]["limit"]["unread"] == [ADVICE_STUDY]


def test_storing_first_takes_nothing_from_reading_and_a_list_is_reading(client: TestClient, connected: Callable[..., Fake]) -> None:  # noqa: F811
    said: list[Any] = []

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        for _ in range(6):
            _ask(request, "propose_recommendation")  # not valid: only the counting is looked at
        said.extend("data" in _ask(request, "search_studies", text=f"word{n}") for n in range(30))
        yield connection.RuntimeEvent("text", "x")

    def lists(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        for n in range(14):
            _ask(request, "search_studies", text=f"word{n}")
        said.append(_ask(request, "list_recommendations").get("refused"))  # six kept calls are left, and none of them is for a list
        yield connection.RuntimeEvent("text", "x")

    connected(script)
    _limits(client, calls_per_answer=20, kept_calls=6)
    _answers(client, _chat(client), text="a")
    assert said == [True] * 14 + [False] * 16
    said.clear()
    connected(lists)
    _answers(client, _chat(client), text="a")
    assert said == ["tool_limit"]


def test_a_stopped_answer_calls_nothing_any_more(client: TestClient, connected: Callable[..., Fake]) -> None:  # noqa: F811
    said: list[Any] = []

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        running.set()
        request.cancelled.wait(10)
        said.append(_ask(request, "search_studies", text="late").get("refused"))
        yield connection.RuntimeEvent("text", "x")

    running = threading.Event()
    connected(script)
    turn = client.post(f"{URL}/conversations/{_chat(client)}/messages", json={"text": "a"}).json()["turn_id"]
    assert running.wait(10)
    client.post(f"{URL}/turns/{turn}/stop", json={})
    _end(client, turn)
    until = time.monotonic() + 5
    while not said and time.monotonic() < until:
        time.sleep(0.01)
    assert said == ["cancelled"]


def test_what_did_not_fit_into_an_answer_is_named_in_the_offer(client: TestClient, connected: Callable[..., Fake], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    ids = [r.id for r in knowledge.load()][:6]
    missing: list[Any] = []

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        for n in range(19):
            _ask(request, "search_studies", text=f"word{n}")
        missing.extend(_ask(request, "read_study", ids=ids)["data"]["not_read"])
        yield connection.RuntimeEvent("session", "s1")
        yield connection.RuntimeEvent("text", "x")

    monkeypatch.setattr(knowledge, "MAX_BYTES", 6000)
    connected(script)
    _limits(client, calls_per_answer=20, kept_calls=0)
    limit = _answers(client, _chat(client), text="a")["limit"]
    assert missing and limit["unread"] == missing and limit["read"] == [i for i in ids if i not in missing]


def test_a_draft_session_has_only_its_own_tools(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    call = tools.Call(_ctx(client), tools.RESEARCH, None, None, None, {"instrument": "XAUUSD"})
    for name in {t.name for t in tools.TOOLS} - set(tools.BRIEF_TOOLS):
        assert _refused(call, name) == "unknown_tool", name
    assert "data" in tools.invoke(call, "list_strategies", {})
    monkeypatch.setattr(tools, "BRIEF_TOOLS", ())  # its own list decides, not only the kind of the tool
    assert _refused(call, "list_strategies") == "unknown_tool"


def test_settings_at_their_usual_limits_can_be_read_by_an_older_release(client: TestClient) -> None:  # noqa: F811
    def document() -> dict[str, Any]:
        with _ctx(client).database.session() as db:
            return dict(cv.active_content(db, config.KIND, config.KEY) or {})

    _limits(client, language="sq")
    assert not {"calls_per_answer", "kept_calls"} & set(document())
    _limits(client, calls_per_answer=60)
    assert document()["calls_per_answer"] == 60 and "kept_calls" not in document()
    now = client.get(f"{URL}/settings").json()["settings"]
    assert (now["calls_per_answer"], now["kept_calls"]) == (60, 6)


def test_a_study_read_by_the_continuation_is_not_left_when_its_calls_end(client: TestClient, connected: Callable[..., Fake]) -> None:  # noqa: F811
    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        yield connection.RuntimeEvent("session", "s1")
        if len(fake.requests) == 1:
            _use_up(request, ADVICE_STUDY)
        else:
            _ask(request, "read_study", id=ADVICE_STUDY)
            _use_up(request)
        yield connection.RuntimeEvent("text", "x")

    fake = connected(script)
    _limits(client, calls_per_answer=20, kept_calls=0)
    chat = _chat(client)
    _answers(client, chat, text="a")
    limit = _answers(client, chat, intent="continue")["limit"]
    assert (limit["kind"], limit["read"], limit["unread"]) == ("calls", [ADVICE_STUDY], [])


def test_a_study_read_earlier_is_not_left_when_it_did_not_fit_again(client: TestClient, connected: Callable[..., Fake], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    first, second = [r.id for r in knowledge.load()][:2]
    left: list[Any] = []

    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        yield connection.RuntimeEvent("session", "s1")
        if len(fake.requests) == 1:
            _ask(request, "read_study", id=first)
            _use_up(request, second)
        else:
            monkeypatch.setattr(knowledge, "MAX_BYTES", 1)  # room for one study
            left.extend(_ask(request, "read_study", ids=[second, first])["data"]["not_read"])
        yield connection.RuntimeEvent("text", "x")

    fake = connected(script)
    _limits(client, calls_per_answer=20, kept_calls=0)
    chat = _chat(client)
    assert _answers(client, chat, text="a")["limit"]["unread"] == [second]
    assert _answers(client, chat, intent="continue")["limit"] is None and left == [first]


def test_a_study_that_left_the_register_does_not_keep_the_offer(client: TestClient, connected: Callable[..., Fake], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    def script(request: connection.TurnRequest) -> Iterator[connection.RuntimeEvent]:
        if len(fake.requests) == 1:
            _use_up(request, ADVICE_STUDY)
        yield connection.RuntimeEvent("text", "x")

    fake = connected(script)
    _limits(client, calls_per_answer=20, kept_calls=0)
    chat = _chat(client)
    assert _answers(client, chat, text="a")["limit"]["unread"] == [ADVICE_STUDY]
    rest = tuple(r for r in knowledge.load() if r.id != ADVICE_STUDY)
    monkeypatch.setattr(knowledge, "load", lambda: rest)
    assert _answers(client, chat, intent="continue")["limit"] is None
    assert ADVICE_STUDY not in fake.requests[1].text


def test_a_long_list_of_studies_is_read_to_its_end(client: TestClient) -> None:  # noqa: F811
    call, found, at = _call(client), [], 0
    while at is not None:
        data = tools.invoke(call, "search_studies", {"offset": at})["data"]
        found += [r["id"] for r in data["rows"]]
        assert data["next_offset"] is None or data["next_offset"] > at
        at = data["next_offset"]
    assert len(found) > 30 and sorted(found) == sorted(r.id for r in knowledge.load())
