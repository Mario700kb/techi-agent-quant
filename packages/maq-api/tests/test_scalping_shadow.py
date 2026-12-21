"""The shadow observation of protocol 4: the same engine on its own database. It never touches the official ledger. Synthetic data only."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import ScalpAccount, ScalpEvent, ScalpExperiment, ScalpPosition
from maq_api.scalping import ledger, protocol, shadow
from maq_api.scalping.tick_engine import TickEngine

from .scalping_support import CONFIG, activate, bind_terminal, candidate
from .test_scalping_engine import Bars, bar
from .test_scalping_ticks import TickRig


def test_it_needs_a_state_directory() -> None:
    assert shadow.path({}) is None and shadow.path({"MAQ_STATE_DIR": "/s"}) == Path("/s") / shadow.FILE


def test_the_shadow_trades_on_its_own_database_only(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    rig = TickRig(make_client(scalping_paper=True, scalping_tick_protocol=True, background_tasks=False), monkeypatch, protocol.PROTOCOL_V4_SHA256)
    monkeypatch.setitem(protocol.LIVE_V4, "ticks_in_window_min", 0)
    monkeypatch.setitem(protocol.LIVE_V4, "settled_s", 0)
    rig.now = datetime(2031, 3, 5, 10, 0, tzinfo=UTC)
    with rig.ctx.database.session() as db:
        bind_terminal(db)
    rig.ctx.markets.refresh_types(rig.ctx.database)
    rig.send(1000, 1, run=False)
    observer = shadow.Shadow(rig.ctx, tmp_path / shadow.FILE)
    observer.engine.clock = lambda: rig.seconds
    monkeypatch.setattr(shadow, "datetime", type("Clock", (), {"now": staticmethod(lambda tz=None: rig.now)}))
    observer.tick()
    assert observer.started and observer.engine.v4 and observer.engine.ticking and isinstance(observer.engine, TickEngine)
    rig.send(1000, 40, run=False)
    closed = rig.now - timedelta(seconds=1)  # a bar that closed a second ago, as the official rig offers it
    observer.engine.bars = Bars((bar(closed - timedelta(minutes=1), 1000),), (bar(closed - timedelta(minutes=5), 1000),), "Synthetic-Demo")
    rig.found = [candidate("shadow", "BUY")]
    observer.engine.last_tick = None
    observer.engine.pump(rig.now)
    with observer.database.session() as db:
        reserved = list(db.scalars(select(ScalpPosition)))
        exp = db.scalar(select(ScalpExperiment))
        assert exp is not None and exp.eligibility["shadow"] == shadow.KEY and exp.protocol_sha256 == protocol.PROTOCOL_V4_SHA256
    with observer.database.session() as db:
        codes = [(e.event, e.code) for e in db.scalars(select(ScalpEvent))]
    assert reserved, (codes, observer.engine.blockers)
    assert rig.rows(ScalpPosition) == [] and rig.rows(ScalpAccount) == [] and rig.rows(ScalpExperiment) == []  # the official ledger is untouched
    report = shadow.report(tmp_path / shadow.FILE)
    assert report["hypothetical"] is True and report["experiment"]["source"]["account_login_masked"] == "*****870"


def test_it_stays_silent_while_an_official_version_4_runs(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    rig = TickRig(make_client(scalping_paper=True, scalping_tick_protocol=True, background_tasks=False), monkeypatch, protocol.PROTOCOL_V4_SHA256)
    with rig.ctx.database.session() as db:
        bind_terminal(db)
        activate(db, CONFIG, rig.now, protocol_sha256=protocol.PROTOCOL_V4_SHA256)
    assert shadow.official_v4_running(rig.ctx)
    observer = shadow.Shadow(rig.ctx, tmp_path / shadow.FILE)
    observer.tick()
    assert not observer.started
    with rig.ctx.database.session() as db:
        assert ledger.account(db) is not None  # the official one, unchanged


def test_its_lines_are_never_read_as_the_official_engines(make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                                           caplog: pytest.LogCaptureFixture) -> None:
    rig = TickRig(make_client(scalping_paper=True, scalping_tick_protocol=True, background_tasks=False), monkeypatch, protocol.PROTOCOL_V4_SHA256)
    observer = shadow.Shadow(rig.ctx, tmp_path / shadow.FILE)
    with caplog.at_level("ERROR"):
        observer.engine.log.error("scalping PAPER halted: %s", "synthetic")
    assert caplog.records[-1].getMessage().startswith("SHADOW (hypothetical, SQ-XAU-SCALP-PAPER-04-SHADOW)")
    with rig.ctx.database.session() as db:
        bind_terminal(db)
        activate(db, CONFIG, rig.now, protocol_sha256=protocol.PROTOCOL_V4_SHA256)
    observer.engine.running = True
    observer.tick()
    assert observer.engine.running is False and observer.engine.bars is None  # silent: no bar is read for it
