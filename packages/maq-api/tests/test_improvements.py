"""The first improvement cycle (AQ #39): one source of refusal reasons, named limits, kinds of provider failures, the count of the experiments,
and what became of a recommendation. Synthetic rows only."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from maq_api.assistant import improvements, reads, recommend, tasks, tools
from maq_api.db.models import (
    AgentOutput,
    AnalysisRun,
    AssistantTask,
    FusionDecision,
    ScalpEvent,
    Signal,
    SignalPaperTrade,
    SystemEvent,
)
from maq_api.fusion2 import results
from maq_api.scalping import engine as engine_module
from maq_api.scalping import protocol
from maq_api.scheduling import hold_analytics
from maq_api.services import ai_diagnostics, paper_outcome, provider_failures
from maq_api.services.tick_feed import TickFeed
from maq_brokers.tick_stream import Hello

from .test_assistant_reads import ask
from .test_scalping_p4 import utc
from .test_scalping_ticks import TickRig

NOW = datetime.now(UTC)
#: what an analysis stored about its entry, and the one reason every read must give
STORED: list[tuple[Any, str]] = [
    ({"opened": False, "reason_code": "position_already_open", "reason": "any text"}, "position_already_open"),
    ({"opened": False, "reason": "a PAPER BUY XAUUSD position is already open"}, "position_already_open"),  # before the codes existed
    ({"opened": False, "reason": "a text nobody knows"}, "entry_refused"),
    ({"opened": False}, "entry_refused"),
    (None, "not_recorded"),
    ({}, "not_recorded"),
]


@pytest.fixture
def client(make_client: Callable[..., TestClient]) -> TestClient:
    return make_client(assistant=True)


@pytest.fixture
def ctx(client: TestClient) -> Any:
    return client.app.state.context  # type: ignore[attr-defined]


def run(db: Any, name: str, *, at: datetime = NOW - timedelta(hours=2), action: str = "BUY", status: str = "completed", risk: str = "approved", instrument: str = "XAUUSD", **provenance: Any) -> None:
    db.add(AnalysisRun(id=name, source_key=name, source="operator", data_origin="live", instrument=instrument, timeframe="M15", started_at=at,
                       completed_at=at, status=status, simulated=False, provenance=provenance, mode="research"))  # fmt: skip
    db.flush()
    db.add(FusionDecision(run_id=name, instrument="XAUUSD", action=action, details={"counts": {"BUY": 3, "SELL": 1, "HOLD": 0}}))
    db.add(Signal(run_id=name, data_origin="live", research_action=action, final_action=action, risk_outcome=risk, instrument=instrument))


# ---------------------------------------------------------------- 1. refusals of Intraday
def test_every_read_gives_the_same_reasons_for_the_same_decisions(ctx: Any) -> None:
    with ctx.database.session() as db:
        for n, (paper, _) in enumerate(STORED):
            run(db, f"r{n}", **({} if paper is None else {"paper_trade": paper}))
    expected: dict[str, int] = {}
    for _, code in STORED:
        expected[code] = expected.get(code, 0) + 1
    with ctx.database.session() as db:
        since = NOW - timedelta(days=1)
        assert ai_diagnostics.signal_frequency(db, since=since)["refused_entries"] == expected
        body = reads._runs(db, since, NOW + timedelta(minutes=1))
        recorded = {r["code"]: r["n"] for r in body["entry_refusals"]}
        assert {**recorded, "not_recorded": next(s["n"] for s in body["by_stage"] if s["stage"] == "not_recorded")} == expected
        assert body["by_valid_answers"] == [{"valid_answers": 4, "n": len(STORED)}]
    fused = ask(ctx, reads.fusion_diagnostics, reads.FusionArgs())["decisions"]["entry_refusals"]
    assert {r["code"]: r["n"] for r in fused} == expected
    said = json.dumps(tools.invoke(tools.Call(ctx, "general", "c", None), "get_signal_rejections", {}))
    assert all(f'"{code}": {n}' in said for code, n in expected.items()) and "nobody knows" not in said
    with ctx.database.session() as db:  # stopped by the risk layer before any entry: the analysis stores final_hold, no read may call it that
        run(db, "rejected", risk="rejected", paper_trade={"opened": False, "reason_code": "final_hold"})
    with ctx.database.session() as db:
        assert ai_diagnostics.signal_frequency(db, since=since)["refused_entries"]["risk_rejected"] == 1
        assert hold_analytics.compute(db, days=1)["paper"] == {**expected, "risk_rejected": 1}
        assert {"stage": "risk_rejected", "n": 1} in reads._runs(db, since, NOW + timedelta(minutes=1))["by_stage"]


def test_an_opened_or_unreadable_record_is_never_a_refusal() -> None:
    for recorded in ({"opened": True}, "text", None, [], {"reason": "x"}):
        assert paper_outcome.refusal_code(recorded) == "not_recorded"


# ---------------------------------------------------------------- 2. technical refusals of Scalping
@pytest.fixture
def rig(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> TickRig:
    monkeypatch.setitem(protocol.LIVE_V4, "ticks_in_window_min", 0)
    out = TickRig(make_client(scalping_paper=True, scalping_tick_protocol=True, background_tasks=False), monkeypatch, protocol.PROTOCOL_V6_SHA256)
    out.now = utc(2031, 3, 5, 0, 20)
    return out


def last_refusal(rig: TickRig) -> Any:
    return [e for e in rig.rows(ScalpEvent) if e.kind == "decision"][-1]


def test_an_overload_names_its_limit_and_where_the_time_went(rig: TickRig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(protocol.LIVE_V4, "settled_s", 0)
    rig.begin()
    rig.pass_seconds = 0.4  # every read of the clock is 0.4 s later: a pass above the limit
    rig.send(1000, 30, run=False)
    rig.force()
    rig.pass_seconds = 0.0
    assert rig.engine.overload_until == rig.now + engine_module.OVERLOAD_PAUSE  # the limit and the pause are the ones of before
    rig.offer("slow", 1000.0)
    row = last_refusal(rig)
    facts = row.details["overload"]
    assert (row.code, facts["limit"], facts["limit_seconds"]) == ("overload", "pass_seconds", 1.5) and facts["seconds"] > 1.5
    assert set(facts["spans"]) == {"protect", "protect_commit", "entries", "entries_commit"} and "stream_unsettled" not in row.details
    with rig.ctx.database.session() as db:
        found = improvements.technical_refusals(db, rig.now - timedelta(hours=1))
    assert found["cases"] == 1 and found["without_a_named_limit"] == 0
    rig.now, rig.seconds = rig.now + timedelta(seconds=9), rig.seconds + 9
    rig.engine.pump(rig.now)  # type: ignore[attr-defined]
    assert rig.engine.overload["limit"] == "between_passes" and rig.engine.overload["seconds"] == 9.0
    assert rig.engine.overload["pass_seconds"] == facts["seconds"] and set(rig.engine.overload["spans"]) == set(facts["spans"])  # the pass before stays named
    assert len(rig.engine.slow) == 2
    assert reads._passes(rig.ctx)["over_a_limit_since_start"][-1]["limit"] == "between_passes"


@pytest.mark.parametrize(("facts", "word"), [
    ({}, "not_recorded"), ({"limit": "between_passes", "seconds": 9}, "between_passes"),
    ({"limit": "between_passes", "seconds": 10, "pass_seconds": 9, "cpu_seconds": 0.1, "spans": {"protect": 0.2, "protect_commit": 8.7}}, "pass_seconds_commit"),
    ({"limit": "between_passes", "seconds": 60, "pass_seconds": 2, "cpu_seconds": 0.1, "spans": {"protect": 0.2, "protect_commit": 1.7}}, "between_passes"),
    ({"limit": "pass_seconds", "seconds": 2.0, "cpu_seconds": 0.1, "spans": {"protect": 0.2, "protect_commit": 1.6}}, "pass_seconds_commit"),
    ({"limit": "pass_seconds", "seconds": 2.0, "cpu_seconds": 1.5, "spans": {"protect": 1.9, "protect_commit": 0.1}}, "pass_seconds_own_work"),
    ({"limit": "pass_seconds", "seconds": 2.0, "cpu_seconds": 0.1, "spans": {"protect": 1.9, "protect_commit": 0.1}}, "pass_seconds_waiting"),
])  # fmt: skip
def test_the_word_for_a_limit(facts: dict[str, Any], word: str) -> None:
    assert improvements.limit_of("overload", facts) == word


def test_an_unsettled_stream_names_its_cause(rig: TickRig) -> None:
    rig.begin()
    rig.offer("early", 1000.0)
    facts = last_refusal(rig).details["stream_unsettled"]
    assert facts["limit_seconds"] == 300 and facts["seconds"] < 300 and facts["cause"] == "first_connection"
    rig.feed.lost("stream_changed")
    rig.send(1000, 40, run=False)
    rig.offer("lost", 1000.0)
    assert last_refusal(rig).details["stream_unsettled"]["cause"] == "lost: stream_changed"
    rig.feed.heartbeat({"state": "stale", "since_good_read_s": 30, "terminal_connected": True})
    rig.force()
    rig.send(1000, 1, run=False)  # the source lives again
    rig.offer("stale", 1000.0)
    row = last_refusal(rig)
    assert row.details["stream_unsettled"]["cause"] == "source_problem: source stale"
    assert improvements.limit_of("stream_unsettled", row.details["stream_unsettled"]) == "source_problem"


def test_a_connection_says_what_unsettled_it() -> None:
    clock = [0.0]
    feed = TickFeed("ea-scalping", "XAUUSD", monotonic=lambda: clock[0])

    def hello(stream: str) -> str | None:
        feed.hello(Hello(stream, "XAUUSD", "Synthetic-Demo", "*****870", "demo", 0, False))
        return feed.unsettled_by

    assert hello("one") == "first_connection"
    feed.disconnected("silent")
    assert feed.unsettled_by == "disconnected: silent" and hello("one") == "reconnected: silent" and hello("two") == "new_stream"
    feed.meter.loop_ms.extend([0.1, 900.0])
    assert feed.meter.record()["event_loop_late_ms"]["max"] == 900.0


def test_a_released_intent_keeps_the_reason(rig: TickRig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(protocol.LIVE_V4, "settled_s", 0)
    rig.begin()
    rig.send(1000, 40, run=False)
    rig.offer("one", 1000.0)
    assert rig.statuses()[-1] == "reserved", rig.codes()[-3:]
    rig.engine._overloaded(rig.now, "pass_seconds", 1.5, 2.0, cpu_seconds=0.1, spans={"protect": 0.1, "protect_commit": 1.8})
    rig.engine.overload_until = rig.now + timedelta(seconds=60)
    rig.send(1000, 0.2)
    assert rig.statuses()[-1] == "cancelled"
    row = [e for e in rig.rows(ScalpEvent) if e.event == "cancelled"][-1]
    assert (row.code, row.details["overload"]["seconds"]) == ("overload", 2.0)


# ---------------------------------------------------------------- 3. failed calls of the providers
@pytest.mark.parametrize(("error", "kind"), [
    ("APITimeoutError: Request timed out.", "timeout"), ("provider call timed out after 135s (not retried)", "timeout"),
    ("ReadTimeout: The read operation timed out", "timeout"),
    ("ProviderOutputError: the provider answered HTTP 429 (RESOURCE_EXHAUSTED: Your project has exceeded its monthly spending cap", "spending_cap"),
    ("ProviderOutputError: the provider answered HTTP 429 (RESOURCE_EXHAUSTED: Your prepayment credits are depleted.", "no_credit"),
    ("RateLimitError: Error code: 429 - You have no credits remaining.", "no_credit"), ("RateLimitError: Error code: 429", "rate_limit"),
    ("BadRequestError: Error code: 400 - {'message': 'Your credit balance is too low to", "no_credit"),
    ("APIStatusError: Error code: 402 - Insufficient Balance", "no_credit"), ("BadRequestError: Error code: 400", "invalid_request"),
    ("AuthenticationError: Error code: 401 - Your API key has been invalidated.", "auth"), ("NotFoundError: Error code: 404", "not_found"),
    ("ProviderOutputError: the provider answered HTTP 503 (UNAVAILABLE: This model", "provider_unavailable"),
    ("ConnectError: [Errno 101] Network is unreachable", "network"), ("APIConnectionError: Connection error.", "network"),
    ("ProviderOutputError: the answer was cut off (finish_reason: length; completion_tokens: 8000)", "cut_off"),
    ("ProviderOutputError: the provider returned no content", "no_content"),
    ("MalformedResponseError: malformed answer (ValueError): Schema validation failed: <root>: 'volume' is a required property", "invalid_schema"),
    ("MalformedResponseError: malformed answer (ValueError): No complete JSON object found in model output.", "invalid_json"),
    ("ValueError: Failed to parse JSON output. Snippet: {}", "invalid_json"), ("something new", "other"), (None, "other"),
])  # fmt: skip
def test_every_recorded_provider_error_has_its_kind(error: str | None, kind: str) -> None:
    assert provider_failures.kind(error) == kind


def test_partial_runs_and_failed_calls_agree(ctx: Any) -> None:
    def output(run_id: str, agent: str, status: str = "ok", error: str | None = None, tokens: int | None = None) -> AgentOutput:
        return AgentOutput(run_id=run_id, agent_id=agent, status=status, error=error, tokens_out=tokens, created_at=NOW)

    with ctx.database.session() as db:
        run(db, "full")
        run(db, "part", status="partial")
        run(db, "both", status="partial")
        run(db, "odd", status="partial")
        db.add_all([output("full", "gpt"), output("part", "gpt"), output("part", "gemini", "error", "HTTP 429 monthly spending cap SECRET"),
                    output("both", "gemini", "error", "HTTP 429 monthly spending cap"), output("both", "nvidia", "error", "Schema validation failed", 900)])  # fmt: skip
    body = ask(ctx, reads.diagnostics, reads.DiagnosticsArgs())["provider_failures"]
    assert (body["runs"], body["partial_runs"], body["partial_runs_without_a_failed_call"]) == (4, 3, 1) and "SECRET" not in json.dumps(body)
    assert body["partial_runs_by_agent"] == [{"agent": "gemini", "n": 2}, {"agent": "nvidia", "n": 1}]
    first, second = body["failures"]
    assert (first["agent"], first["kind"], first["n"], first["billed"], first["operator_action"]) == ("gemini", "spending_cap", 2, 0, True)
    assert (second["kind"], second["billed"], second["operator_action"]) == ("invalid_schema", 1, False)


# ---------------------------------------------------------------- 4. the experiments' own count
def test_a_release_begins_no_new_count_and_a_changed_request_does(ctx: Any) -> None:
    with ctx.database.session() as db:
        assert results.current_request(db)["request"] is None
        run(db, "old", at=NOW - timedelta(days=3), request_epoch="entry-rules/1", code={"release": "v1"})
        run(db, "a", at=NOW - timedelta(days=2), request_epoch="entry-rules/2", code={"release": "v1"})
        run(db, "b", at=NOW - timedelta(days=1), request_epoch="entry-rules/2", code={"release": "v2"}, config={"fusion_config_sha256": "other"})
    with ctx.database.session() as db:
        found = results.current_request(db)
    assert (found["request"], found["runs"], found["days_with_runs"], found["requests_so_far"]) == ("entry-rules/2", 2, 2, 2)
    assert found["entries"] == 0 and {e["pairs_needed"] for e in found["experiments"]} == {results.MIN_PAIRS}
    shown = ask(ctx, reads.fusion_diagnostics, reads.FusionArgs())["experiments_under_the_present_request"]
    assert shown["request"] == "entry-rules/2"


# ---------------------------------------------------------------- 5. backup and what became of a recommendation
def test_the_backup_part_names_the_restore_proof(ctx: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    register = improvements.load()
    monkeypatch.setattr(improvements, "load", lambda: register.model_copy(update={"restore_proof": None}))
    assert "a restore was not tested" in reads._backup(ctx, NOW)["scope"]
    proof = improvements.RestoreProof(set="20261229T061830Z", verified_at="2026-12-29T12:00:00Z", tables=75, revision="0042", seconds=80.0)
    monkeypatch.setattr(improvements, "load", lambda: register.model_copy(update={"restore_proof": proof}))
    assert "restored in isolation on 2026-12-29T12:00:00Z: 75 tables" in reads._backup(ctx, NOW)["scope"]


def test_the_restore_proof_starts_the_platform_without_network_before_it_passes() -> None:
    script = (Path(__file__).parents[3] / "tools/release/restore_proof.sh").read_text(encoding="utf-8")
    start, live, passed = (script.index(x) for x in ('--network "container:$name" --read-only \\\n  --tmpfs /tmp --tmpfs /restore-state', "/api/v1/livez", '"result": "PASS"'))
    assert start < live < script.index("the platform did not start on the restored database") < passed
    assert "--network none" in script and "--publish" not in script and " -p " not in script.replace("ls -p ", "")


def test_the_register_is_closed_and_names_real_tests() -> None:
    register = improvements.load()
    assert len(register.records) >= 5 and {r.issue for r in register.records} == {"AQ #38", "AQ #39"}
    for r in register.records:
        for name in r.tests:
            file, test = name.split("::")
            assert f"def {test}(" in (Path(__file__).parent / file).read_text(encoding="utf-8"), name
    body = register.records[0].model_dump()
    for bad in ({"outcome": "worked"}, {"release": None}, {"tests": ()}):  # success is never written here, a change names its proof
        with pytest.raises(ValidationError):
            improvements.Improvement.model_validate({**body, **bad})


def stored(db: Any, name: str) -> None:
    said = {"title": "t", "category": "system", "priority": "high", "problem": "p" * 12, "evidence": "e" * 12, "sources": [], "improvement": "i" * 12}
    db.add(AssistantTask(id=name, kind=tasks.RECOMMENDATION, title="A title", summary="s", params=said, params_sha256="0" * 64, status=tasks.OPEN,
                         created_at=NOW, expires_at=NOW + timedelta(days=9)))  # fmt: skip


def test_a_recommendation_shows_what_became_of_it_and_never_that_it_worked(client: TestClient, ctx: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    record = next(r for r in improvements.load().records if r.measurement and r.measurement.key == "refusal_reasons")
    with ctx.database.session() as db:
        stored(db, record.recommendation_id)
        stored(db, "f" * 32)

    def read() -> dict[str, Any]:
        return dict(client.get(f"/api/v1/assistant/tasks/{record.recommendation_id}").json()["examined"])

    before = read()
    assert (before["stage"], before["installed_since"], before["verdict"]) == ("implemented", None, "partly_confirmed") and "measured" not in before
    assert client.get(f"/api/v1/assistant/tasks/{'f' * 32}").json()["examined"] is None
    with ctx.database.session() as db:
        db.add(SystemEvent(ts=NOW - timedelta(hours=5), category="system", severity="info", code="api_started", message="m", source="maq-api", details={"release": record.release}))
        run(db, "early", at=NOW - timedelta(hours=9))  # before the installation: never counted
        run(db, "coded", paper_trade={"opened": False, "reason_code": "stop_too_far"})
        run(db, "silent")
    now = read()
    assert now["stage"] == "measuring" and now["measured"]["enough"] is False
    assert (now["measured"]["refused"], now["measured"]["refused_without_a_reason"]) == (2, 1)
    with ctx.database.session() as db:
        for n in range(record.measurement.needs):  # type: ignore[union-attr]
            run(db, f"m{n}", paper_trade={"opened": False, "reason_code": "stop_too_far"})
    assert read()["stage"] == "measured"
    listed = client.get("/api/v1/assistant/tasks?group=recommendations").json()["tasks"]
    assert "measured" not in next(t for t in listed if t["id"] == record.recommendation_id)["examined"]  # the list stays light
    body = ask(ctx, recommend.earlier, recommend.ListArgs())
    mine = next(r for r in body["recommendations"] if r["id"] == record.recommendation_id)
    assert mine["examined"]["stage"] == "measured" and mine["outcome"] is None and body["outcomes"]["worked"] == 0
    monkeypatch.setattr(improvements, "load", lambda: (_ for _ in ()).throw(ValueError("broken")))
    assert client.get(f"/api/v1/assistant/tasks/{record.recommendation_id}").json()["examined"] is None


def test_every_measurement_can_be_read(ctx: Any) -> None:
    with ctx.database.session() as db:
        for read in improvements._MEASURES.values():
            assert read(db, NOW - timedelta(days=1))["cases"] == 0


def trade(db: Any, name: str, *, status: str = "closed", engine: str = "mt5", evidence: bool = True, at: datetime = NOW - timedelta(hours=1)) -> None:
    db.add(SignalPaperTrade(id=f"t-{name}-{engine}", run_id=name, engine=engine, instrument="XAUUSD", side="BUY", status=status, volume=0.01, entry_price=100.0,
                            stop_loss=99.0, take_profit=102.0, opened_at=at, expires_at=at + timedelta(hours=9), closed_at=at if status == "closed" else None, last_checked_at=at,
                            details={"exit_evidence": {"poll": 1}} if evidence else {}))  # fmt: skip


def test_an_opened_position_answers_nothing_about_refusals_and_exits(ctx: Any) -> None:
    since = NOW - timedelta(days=1)
    with ctx.database.session() as db:
        for name in ("open", "closed", "silent-exit"):
            run(db, name)
        run(db, "refused", paper_trade={"opened": False, "reason_code": "stop_too_far"})
        run(db, "coin", instrument="BTCUSDT", paper_trade={"opened": False, "reason_code": "veto_run"})  # another engine's ledger
    with ctx.database.session() as db:
        trade(db, "open", status="open")
        trade(db, "closed")
        trade(db, "silent-exit", evidence=False)
        trade(db, "closed", engine="binance_spot")
    with ctx.database.session() as db:
        found = improvements._refusals(db, since)
    assert (found["cases"], found["directional_decisions"], found["refused"]) == (3, 4, 1)
    assert (found["closed_trades"], found["closed_without_exit_evidence"], found["refused_without_a_reason"]) == (2, 1, 0)


def test_only_usable_closed_pairs_count_for_the_experiments(ctx: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    body = {"experiments": [{"key": "A", "pairs_started": 60, "pairs_evaluable": 4, "pairs_needed": 50}, {"key": "E", "pairs_started": 70, "pairs_evaluable": None, "pairs_needed": 50}]}
    monkeypatch.setattr(results, "current_request", lambda db: body)
    with ctx.database.session() as db:
        assert improvements._pairs(db, NOW)["cases"] == 4  # many begun pairs are not yet an answer


def test_filtered_signals_never_carry_the_counts_of_everything(ctx: Any) -> None:
    whole = tools.invoke(tools.Call(ctx, "general", "c", None), "get_scalping_signals", {})
    part = tools.invoke(tools.Call(ctx, "general", "c", None), "get_scalping_signals", {"side": "BUY"})
    assert "technical_refusals" in json.dumps(whole) and "technical_refusals" not in json.dumps(part)


def test_a_failed_commit_counts_as_a_commit(rig: TickRig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(protocol.LIVE_V4, "settled_s", 0)
    rig.begin()
    whole, clock = type(rig.ctx.database).session, [0.0]
    monkeypatch.setattr(engine_module, "time", SimpleNamespace(perf_counter=lambda: clock[0], thread_time=lambda: 0.0))

    @contextmanager
    def broken(database: Any) -> Iterator[Any]:
        with whole(database) as db:
            yield db
            clock[0] += 5
            raise RuntimeError("the disk")

    monkeypatch.setattr(type(rig.ctx.database), "session", broken)
    rig.force()
    assert rig.engine.overload["spans"]["protect_commit"] >= 5 and improvements.limit_of("overload", rig.engine.overload) == "pass_seconds_commit"
