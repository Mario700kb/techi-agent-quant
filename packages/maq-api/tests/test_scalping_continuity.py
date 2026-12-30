"""AQ #36: the scalping protocol is frozen, and the earlier experiments and their evidence stay exactly as they were."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text

from maq_api.db.session import Database, alembic_config
from maq_api.fusion2 import flags, s0, shadow
from maq_api.scalping import ledger, protocol
from maq_api.scalping.config import ScalpingConfig, sha256
from maq_api.services import config_versions as cv

from .scalping_support import CONFIG, NOW, activate, market, open_ladder
from .test_migrations_roundtrip import postgres_guard, reset_postgres

POSTGRES = os.environ.get("MAQ_TEST_POSTGRES_URL", "")
EARLIER = ("shadow_experiments", "shadow_positions", "ai_trade_plans", "fusion2_events", "signal_paper_trades",
           "analysis_runs", "dashboard_settings", "config_versions")  # fmt: skip


def test_the_protocol_and_the_approved_profile_are_frozen() -> None:
    """Another text, limit, signal or cost is another protocol: it needs a new activation, never a silent change."""
    assert protocol.PROTOCOL_V1_SHA256 == "aebd7f1079d1695481202965b34ca3b22a5a3066a21305eb76a82ef8e2255ac9"
    assert protocol.PROTOCOL_SHA256 == "74fc018437b37c86b843798b2eb1f70bce0fcbf865bbe48ce62ce4cb3f7fcebe"
    assert protocol.TERMINALS == {protocol.PROTOCOL_V1_SHA256: "primary", protocol.PROTOCOL_SHA256: "ea-scalping",
                                  protocol.PROTOCOL_V3_SHA256: "ea-scalping", protocol.PROTOCOL_V4_SHA256: "ea-scalping",
                                  protocol.PROTOCOL_V5_SHA256: "ea-scalping", protocol.PROTOCOL_V6_SHA256: "ea-scalping",
                                  protocol.PROTOCOL_V7_SHA256: "ea-scalping"}
    assert protocol.PROTOCOL_V3_SHA256 == "19ddf5edf53dcf288f014bdf1f58b9a512544aaa1ccfb2b3da62c776ee528944"
    assert protocol.PROTOCOL_V4_SHA256 == "06ca8dd90e0aae144b87522919bca59eb36b12caef5250d8f8bdd789071eef98"
    assert protocol.PROTOCOL_V5_SHA256 == "bbf4d9d136130e1a79bcbd63ca6ba8ec44227d98d0cc3dc6291a46f79aaaec6f"
    assert protocol.PROTOCOL_V6_SHA256 == "f5f5d38e2dc565f91898b35991be62dd83b4df3199221f4da273174a63112c73"
    assert protocol.PROTOCOL_V7_SHA256 == "d645bca1888badd9c47d098e46016d564f51efe442f621e9991ff697fbfe3871"
    third, fourth, fifth, sixth_sha, seventh = (protocol.PROTOCOL_V3_SHA256, protocol.PROTOCOL_V4_SHA256, protocol.PROTOCOL_V5_SHA256,
                                                protocol.PROTOCOL_V6_SHA256, protocol.PROTOCOL_V7_SHA256)  # fmt: skip
    assert {third, fourth, fifth, sixth_sha, seventh} == protocol.TICKED
    assert {fourth, fifth, sixth_sha, seventh} == protocol.SESSIONED
    assert {fifth, sixth_sha, seventh} == protocol.OWN_LIMITS == protocol.UNGATED_COVERAGE
    assert {sixth_sha, seventh} == protocol.CHECKED_ENTRY and {seventh} == protocol.AFTER_ORDER
    new = {k for k, v in protocol.PROTOCOL_V7.items() if protocol.PROTOCOL_V6.get(k) != v}
    assert new == {"format", "key", "question", "fills", "order_time", "strategy", "reading", "earlier_experiments"}  # the fill only
    assert {k for k, v in protocol.PROTOCOL_V7["fills"].items() if protocol.PROTOCOL_V6["fills"][k] != v} == {"entry"}
    sixth = {k for k, v in protocol.PROTOCOL_V6.items() if protocol.PROTOCOL_V5.get(k) != v}
    assert sixth == {"format", "key", "question", "signals", "sessions", "entry_check", "strategy", "reading", "earlier_experiments"}
    changed = {k for k, v in protocol.PROTOCOL_V5.items() if protocol.PROTOCOL_V4.get(k) != v}
    assert changed == {"format", "key", "question", "hard_limits", "risk_limits", "coverage_gate", "daily_breaker", "strategy", "reading",
                       "earlier_experiments"}  # version 5 changes whose limits apply; no signal, fill, exit, cost or session
    for key in ("hard_limits", "signals", "sizing", "entry_rules", "fills", "protection", "ambiguity", "evidence", "quotes", "costs", "source"):
        assert protocol.PROTOCOL_V4[key] == protocol.PROTOCOL_V3[key], key  # version 4 changes the sessions and the day only
    assert {protocol.PROTOCOL_V1_SHA256, protocol.PROTOCOL_SHA256} == protocol.POLLED
    same = {k for k, v in protocol.PROTOCOL_V1.items() if protocol.PROTOCOL[k] == v}
    assert {"hard_limits", "signals", "sizing", "sessions", "entry_rules", "fills", "protection", "ambiguity", "evidence",
            "daily_breaker", "coverage_gate", "stopping", "promotion"} <= same  # only the source, its costs and its measurement changed
    assert sha256(ScalpingConfig()) == "ef095f1b97946c5108d37c77730eaee1a366a6e04b2ba0e0c52308f8633c1c7f"
    assert cv.sha256(protocol.PROTOCOL) == protocol.PROTOCOL_SHA256


def test_s0_and_s1_keep_their_own_gates() -> None:
    assert flags.SCALPING_S1_RELEASED is False and shadow.SCALP_EXPERIMENT in shadow.NOT_STARTABLE
    assert s0.LIMITS["complete_trading_days"] == 10 and cv.sha256(s0.PROTOCOL)[:8] == "fb6a14df"
    assert protocol.EXPERIMENT not in shadow.PROTOCOLS  # a protocol of its own, never a renamed S1


def test_the_server_setting_is_off_everywhere_by_default() -> None:
    from maq_api.settings import ApiSettings

    root = Path(__file__).resolve().parents[3]
    text = (root / "compose.onprem.yaml").read_text()
    assert "MAQ_API_SCALPING_PAPER: ${TECHI_SCALPING_PAPER:-0}" in text
    assert "MAQ_API_TERMINAL_MARKET_DATA: ${TECHI_TERMINAL_MARKET_DATA:-}" in text  # OD-47: off until the host sets it
    assert [ApiSettings.from_env(env).scalping_paper for env in (
        {}, {"MAQ_API_SCALPING_PAPER": "0"}, {"MAQ_API_SCALPING_PAPER": "true"}, {"MAQ_API_SCALPING_PAPER": "1"})
    ] == [False, False, False, True]  # fmt: skip


@pytest.fixture(params=["sqlite", "postgresql"])
def earlier(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Database]:
    """A database of the deployed schema (0025) with rows of every earlier experiment."""
    if request.param == "postgresql":
        if not POSTGRES:
            pytest.skip("set MAQ_TEST_POSTGRES_URL (database name *_test)")
        reset_postgres(postgres_guard(POSTGRES))
    db = Database(POSTGRES if request.param == "postgresql" else f"sqlite:///{tmp_path / 'c.db'}")
    with db.engine.begin() as connection:
        config = alembic_config(db.url)
        config.attributes["connection"] = connection
        command.upgrade(config, "0025_nvidia_agent")
    at = "2031-03-01 00:00:00+00:00"
    with db.session() as session:
        for key in (shadow.A0_EXPERIMENT, shadow.ENTRY_EXPERIMENT, shadow.EXIT_EXPERIMENT):
            session.execute(text(
                "INSERT INTO shadow_experiments (key, kind, protocol, protocol_sha256, status, observation_start, "
                "data_use_reference, created_at) VALUES (:k, 'exit_pair', '{}', :s, 'running', :at, 'synthetic', :at)"),
                {"k": key, "s": shadow.protocol_sha256(key), "at": at})  # fmt: skip
            session.execute(text(
                "INSERT INTO shadow_positions (id, experiment_key, arm, pair_id, instrument, side, volume, entry_price, "
                "initial_stop, stop, initial_risk, money_per_price, opened_at, expires_at, status, state_version, "
                "breakeven_done, net) VALUES (:k, :k, 'A0', 'p', 'XAUUSD', 'BUY', 0.1, 1000, 990, 990, 100, 10, :at, :at, "
                "'closed', 2, :no, -12.5)"), {"k": key, "at": at, "no": False})  # fmt: skip
        session.execute(text("INSERT INTO fusion2_events (entity_kind, entity_id, seq, event, at, details) VALUES "
                             "('measurement', 's0:20310301T00', 1, 's0_hour', :at, '{}')"), {"at": at})  # fmt: skip
    yield db
    db.dispose()


def contents(db: Database) -> dict[str, list[Any]]:
    with db.session() as session:
        return {t: sorted(map(str, session.execute(text(f"SELECT * FROM {t}")).all())) for t in EARLIER}  # noqa: S608


def test_the_migration_and_a_full_run_leave_every_earlier_record_unchanged(
    earlier: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = contents(earlier)
    assert len(before["shadow_positions"]) == 3 and len(before["fusion2_events"]) == 1
    earlier.upgrade()
    assert contents(earlier) == before
    with earlier.session() as db:
        activate(db)
        open_ladder(db, 3)
        row = ledger.lock(db)
        assert row is not None
        end = NOW + timedelta(minutes=20)
        for p in ledger.active_positions(db):
            ledger.observe(db, row, p, market(990, end), CONFIG, end)
        assert ledger.active_positions(db) == [] and row.balance < 10_000
    assert contents(earlier) == before

    earlier.downgrade("0026_scalping_paper")  # one step at a time: SQLite keeps the steps before a refused one
    with pytest.raises(ValueError, match=r"MAQ_ALLOW_DROP_SCALPING=1\+1\+1\+3\+"):  # a rollback never drops evidence silently
        earlier.downgrade("0025_nvidia_agent")
    with earlier.session() as db:
        events = db.execute(text("SELECT count(*) FROM scalp_events")).scalar_one()
    monkeypatch.setenv("MAQ_ALLOW_DROP_SCALPING", f"1+1+1+3+{events}")
    earlier.downgrade("0025_nvidia_agent")
    assert earlier.current_revision() == "0025_nvidia_agent" and contents(earlier) == before
