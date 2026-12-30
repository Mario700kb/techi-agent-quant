"""Every read of the assistant on PostgreSQL, the production database, beside the trading engines. Synthetic data.

``MAQ_ASSISTANT_LOAD=<positions>`` seeds more rows and prints how long each read took and how long another thread had to wait.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.assistant import tools
from maq_api.cli import SWITCH_INTERVAL_S
from maq_api.db.models import SystemEvent
from maq_api.scalping import period as sp

from .scalping_support import activate
from .test_ai_diagnostics import add_trade
from .test_assistant_reads import close, decide
from .test_migrations_roundtrip import POSTGRES_URL, postgres_guard, reset_postgres

LOAD = int(os.environ.get("MAQ_ASSISTANT_LOAD") or 0)
POSITIONS = LOAD or 300
TODAY = datetime.now(UTC)
#: a named thing that the synthetic database does not hold is a proper refusal; ``tool_failed`` never is
NOT_THERE = {"refused", "unknown_strategy", "unknown_campaign", "unknown_draft", "not_found"}
READS = [t.name for t in tools.TOOLS if not t.name.startswith(("propose_", "prepare_", "save_", "create_"))]


@pytest.fixture
def pg(make_client: Callable[..., TestClient]) -> Iterator[TestClient]:
    url = postgres_guard(str(POSTGRES_URL))
    reset_postgres(url)
    client = make_client(database_url=url, background_tasks=False, assistant=True)
    yield client
    client.app.state.context.database.engine.dispose()  # type: ignore[attr-defined]
    reset_postgres(url)


def _finished(back: int) -> datetime:
    """Noon in New York of a finished session, ``back`` sessions before the latest one."""
    day: date = sp.latest_finished(TODAY)
    for _ in range(back):
        day = sp.latest_finished(sp.span(day).end - timedelta(minutes=1))
    return sp.span(day).end - timedelta(hours=5)


def _seed(ctx: Any) -> None:
    four = {"claude": "BUY", "gpt": "BUY", "gemini": "SELL", "deepseek": "HOLD"}
    days = [_finished(n) for n in range(20)]
    with ctx.database.session() as db:
        experiment = activate(db, at=days[-1] - timedelta(days=2)).experiment_id
        for n in range(POSITIONS):
            close(db, experiment, n, at=days[n % 20] + timedelta(seconds=n % 7200), net=(-10.0, 14.0)[n % 2], side=("BUY", "SELL")[n % 3 == 0])
        db.flush()
        for n in range(POSITIONS * 10):  # events are numbered in the order of their time
            decide(db, days[19 - n * 20 // (POSITIONS * 10)] + timedelta(seconds=n % 7200), event=("refused", "reserved")[n % 9 == 0])
        for n in range(max(POSITIONS // 10, 30)):
            add_trade(db, n, opened=days[n % 20] - timedelta(minutes=n % 200), side="BUY", votes=four, profit=(-50.0, 70.0)[n % 2], reason="stop_loss")
        db.add_all(SystemEvent(ts=days[n % 20], category="system", severity="error", source="t", code="t_code", message="m") for n in range(POSITIONS))


class Beside:
    """A thread that wants to run every 5 ms, as an engine does: ``worst`` is its longest delay in milliseconds."""

    def __enter__(self) -> Beside:
        self.worst, self._end, self._before = 0.0, threading.Event(), sys.getswitchinterval()
        sys.setswitchinterval(SWITCH_INTERVAL_S)  # as ``maq-api serve`` does
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def _run(self) -> None:
        while not self._end.is_set():
            began = time.perf_counter()
            time.sleep(0.005)
            self.worst = max(self.worst, (time.perf_counter() - began - 0.005) * 1000)

    def __exit__(self, *_: Any) -> None:
        self._end.set()
        self._thread.join()
        sys.setswitchinterval(self._before)


@pytest.mark.skipif(not POSTGRES_URL, reason="set MAQ_TEST_POSTGRES_URL to run on PostgreSQL")
def test_every_read_answers_on_the_production_database(pg: TestClient) -> None:
    ctx = pg.app.state.context  # type: ignore[attr-defined]
    _seed(ctx)
    call = tools.Call(ctx, "general", "chat", None)
    first, last = _finished(19).date().isoformat(), _finished(0).date().isoformat()
    period = {"from_session": first, "to_session": last}
    given: dict[str, dict[str, Any]] = {
        "get_scalping_period": period, "get_scalping_trades": {**period, "outcome": "lost"}, "get_scalping_signals": period,
        "get_intraday_results": {"from_date": first, "to_date": last}, "get_session_review": {"session": last}, "read_study": {"id": "scalping.p6-replay"},
        "search_studies": {"text": "opening range"}, "inspect_strategy": {"version_id": "a" * 64}, "get_research_campaign": {"campaign": "rc-0001"},
        "get_learning_insights": {"version_id": "a" * 64}, "check_strategy_feasibility": {"draft_id": "b" * 32},
        "check_idea_economics": {"holding_minutes": 5, "style": "scalping"}, "get_strategy_status": {"version_id": "a" * 64},
    }  # fmt: skip
    answers: dict[str, Any] = {}
    for name in READS:
        began = time.perf_counter()
        with Beside() as beside:
            try:
                answers[name] = tools.invoke(call, name, given.get(name, {}))["data"]
            except tools.ToolRefused as error:
                answers[name] = error.code
                assert error.code in NOT_THERE, (name, error.code, error.message)
        if LOAD:
            print(f"{name:32} {(time.perf_counter() - began) * 1000:8.0f} ms   another thread waited {beside.worst:6.1f} ms   {answers[name] if isinstance(answers[name], str) else ''}")
    assert sum(t["n"] for t in answers["get_scalping_period"]["totals"]) == POSITIONS
    assert answers["get_scalping_trades"]["total"] == POSITIONS // 2
    refused = {name for name, answer in answers.items() if isinstance(answer, str)}
    assert refused <= {"inspect_strategy", "get_research_campaign", "get_learning_insights", "check_strategy_feasibility", "get_strategy_status"}, refused
    assert answers["check_idea_economics"]["ended_families"]
