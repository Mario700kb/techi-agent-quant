"""AQ #16 / A0 M-25: PostgreSQL server timeouts for the API process only."""

from __future__ import annotations

import pytest

from maq_api.db.session import Database, postgres_timeout_options
from maq_api.settings import ApiSettings


def test_options_render_only_positive_known_settings() -> None:
    assert postgres_timeout_options({}) == ""
    assert postgres_timeout_options({"statement_timeout": 0}) == ""
    assert postgres_timeout_options(
        {
            "statement_timeout": 60000,
            "lock_timeout": 15000,
            "idle_in_transaction_session_timeout": 300000,
        }
    ) == (
        "-c statement_timeout=60000 -c lock_timeout=15000 "
        "-c idle_in_transaction_session_timeout=300000"
    )


def test_options_refuse_unknown_or_negative() -> None:
    with pytest.raises(ValueError, match="unknown"):
        postgres_timeout_options({"work_mem": 1})
    with pytest.raises(ValueError, match="negative"):
        postgres_timeout_options({"lock_timeout": -1})


def test_settings_defaults_and_env_overrides() -> None:
    defaults = ApiSettings.from_env({})
    assert (
        defaults.db_statement_timeout_ms,
        defaults.db_lock_timeout_ms,
        defaults.db_idle_tx_timeout_ms,
    ) == (
        60_000,
        15_000,
        300_000,
    )
    custom = ApiSettings.from_env(
        {
            "MAQ_API_DB_STATEMENT_TIMEOUT_MS": "0",
            "MAQ_API_DB_LOCK_TIMEOUT_MS": "5000",
            "MAQ_API_DB_IDLE_TX_TIMEOUT_MS": "120000",
        }
    )
    assert (
        custom.db_statement_timeout_ms,
        custom.db_lock_timeout_ms,
        custom.db_idle_tx_timeout_ms,
    ) == (
        0,
        5000,
        120_000,
    )


def test_postgres_engine_carries_the_options_and_sqlite_ignores_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import maq_api.db.session as session_module

    captured: list[dict[str, object]] = []
    real = session_module.create_engine

    def spy(url: str, **kwargs: object):  # type: ignore[no-untyped-def]
        captured.append(kwargs)
        # Capture the arguments only; a PostgreSQL driver is not needed for this check.
        return real("sqlite://") if str(url).startswith("postgresql") else real(url, **kwargs)

    monkeypatch.setattr(session_module, "create_engine", spy)
    timeouts = {"statement_timeout": 60000, "lock_timeout": 15000}
    Database("postgresql+psycopg://u:p@127.0.0.1:1/x_test", session_timeouts_ms=timeouts)
    assert captured[-1]["connect_args"] == {
        "connect_timeout": 5,
        "options": "-c statement_timeout=60000 -c lock_timeout=15000",
    }
    Database("postgresql+psycopg://u:p@127.0.0.1:1/x_test")  # host commands: no timeouts
    assert captured[-1]["connect_args"] == {"connect_timeout": 5}
    Database("sqlite://", session_timeouts_ms=timeouts)
    assert "options" not in captured[-1]["connect_args"]  # type: ignore[operator]
