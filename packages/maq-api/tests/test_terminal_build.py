"""MT5 terminal self-updates are noticed (LiveUpdate; ADR-0016 Decision 8)."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import DashboardSetting, SystemEvent


def test_a_build_change_is_recorded_once_and_survives_restarts(client: TestClient) -> None:
    context = client.app.state.context  # type: ignore[attr-defined]
    monitor = context.monitor

    def observe(build: object) -> None:
        with context.database.session() as session:
            monitor._note_terminal_build(session, SimpleNamespace(terminal={"build": build}))

    def updates() -> list[SystemEvent]:
        with context.database.session() as session:
            rows = session.scalars(
                select(SystemEvent).where(SystemEvent.code == "mt5_terminal_updated")
            ).all()
            session.expunge_all()
            return list(rows)

    observe(6323)  # first sight: the baseline only
    observe(6323)
    assert updates() == []
    observe(6400)
    events = updates()
    assert len(events) == 1 and "6323 -> 6400" in events[0].message
    assert events[0].severity == "warning"
    monitor._known_build = None  # an api restart: the stored build is the reference
    observe(6400)
    assert len(updates()) == 1
    observe("not-a-number")
    observe(None)
    with context.database.session() as session:
        assert session.get(DashboardSetting, "mt5_terminal_build").value["build"] == 6400  # type: ignore[union-attr]
