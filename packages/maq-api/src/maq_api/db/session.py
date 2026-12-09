"""Engine and session handling, plus programmatic Alembic migrations."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

MIGRATIONS = Path(__file__).with_name("migrations")


def alembic_config(url: str) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    # Escape % for configparser interpolation (URL-encoded passwords).
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


TIMEOUT_SETTINGS = ("statement_timeout", "lock_timeout", "idle_in_transaction_session_timeout")


def postgres_timeout_options(timeouts_ms: Mapping[str, int]) -> str:
    """libpq ``options`` for the given server timeouts in milliseconds; 0 or absent = server default."""
    unknown = set(timeouts_ms) - set(TIMEOUT_SETTINGS)
    if unknown:
        raise ValueError(f"unknown timeout setting(s): {sorted(unknown)}")
    parts = []
    for name in TIMEOUT_SETTINGS:
        value = int(timeouts_ms.get(name, 0))
        if value < 0:
            raise ValueError(f"{name} must not be negative")
        if value:
            parts.append(f"-c {name}={value}")
    return " ".join(parts)


def disable_session_timeouts(connection: Any) -> None:
    """Inside a migration transaction: lift the API's server timeouts for this transaction only.

    AQ #16 QA finding 1: a migration (index build, backfill, lock wait) must never be cut off by the API
    process's ``statement_timeout``/``lock_timeout``; ``SET LOCAL`` ends with the transaction, so the
    pooled connection keeps its settings afterwards.
    """
    if connection.dialect.name != "postgresql":
        return
    for name in TIMEOUT_SETTINGS:
        connection.execute(text(f"SET LOCAL {name} = 0"))


class Database:
    def __init__(self, url: str, *, connect_timeout: int = 5,
                 session_timeouts_ms: Mapping[str, int] | None = None,
                 pool_timeout: float | None = None, request_wait_s: float = 2.0) -> None:  # fmt: skip
        self.url = url
        self._head_revision: str | None = None
        self._head_known = False
        parsed = make_url(url)
        # R5-D P2-6: SQLAlchemy errors never carry bound values ([parameters: …]) into logs or
        # tracebacks (token hashes, sealed secrets, audit details).
        kwargs: dict[str, Any] = {"pool_pre_ping": True, "hide_parameters": True}
        if parsed.get_backend_name() == "sqlite":
            database = parsed.database
            if database and database != ":memory:":
                Path(database).parent.mkdir(parents=True, exist_ok=True)
            kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
        elif parsed.get_backend_name() == "postgresql":
            # R5-B2: an unreachable server fails within seconds instead of hanging start-up,
            # the readiness check or a request (libpq's default is to wait indefinitely).
            kwargs["connect_args"] = {"connect_timeout": connect_timeout}
            # AQ #16 / A0 M-25: per-connection server timeouts for the API process only, so a stuck
            # statement, lock wait or open transaction cannot block every request indefinitely.
            options = postgres_timeout_options(session_timeouts_ms or {})
            if options:
                kwargs["connect_args"]["options"] = options
            if pool_timeout is not None:  # AQ #16: a bounded wait, then a clean 503 (never a hang)
                kwargs["pool_timeout"] = pool_timeout
        self.engine: Engine = create_engine(url, **kwargs)
        from maq_api.db.pool_monitor import PoolMonitor

        self.pool_monitor = PoolMonitor(self.engine, request_wait_s=request_wait_s)
        if parsed.get_backend_name() == "sqlite":
            event.listen(self.engine, "connect", _sqlite_pragmas)
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)

    @property
    def backend(self) -> str:
        return self.engine.dialect.name

    @contextmanager
    def session(self) -> Iterator[Session]:
        session = self._sessions()
        try:
            yield session
            session.commit()
        except BaseException:
            session.rollback()
            raise
        finally:
            session.close()

    def upgrade(self) -> None:
        """``alembic upgrade head`` on this database."""
        with self.engine.begin() as connection:
            disable_session_timeouts(connection)
            config = alembic_config(self.url)
            config.attributes["connection"] = connection
            command.upgrade(config, "head")

    def downgrade(self, target: str) -> None:
        """``alembic downgrade <target>``: only to a known, older revision (PHASE_3_4 §4 rollback).

        Used before switching back to an older image, which refuses a newer schema.
        """
        script = ScriptDirectory.from_config(alembic_config(self.url))
        known = [rev.revision for rev in script.walk_revisions("base", "heads")]
        if target not in known:
            raise ValueError(f"unknown revision {target!r}")
        current = self.current_revision()
        if current is None or current == target:
            return
        if known.index(target) < known.index(current):  # walk_revisions lists newest first
            raise ValueError(f"{target} is newer than the current revision {current}")
        with self.engine.begin() as connection:
            disable_session_timeouts(connection)
            config = alembic_config(self.url)
            config.attributes["connection"] = connection
            command.downgrade(config, target)

    def current_revision(self, session: Session | None = None) -> str | None:
        """``session``: a request's session, whose connection is reused (AQ #16: no second
        pooled connection while the request holds one)."""
        if session is not None:
            return MigrationContext.configure(session.connection()).get_current_revision()
        with self.engine.connect() as connection:
            return MigrationContext.configure(connection).get_current_revision()

    def head_revision(self) -> str | None:
        """The migration head this build ships. P1-07: read once per process (the migration scripts are part of the
        installed code and never change while it runs); /health and /runtime asked for it on every request, which
        parsed every migration file each time."""
        if not self._head_known:
            self._head_revision = ScriptDirectory.from_config(
                alembic_config(self.url)
            ).get_current_head()
            self._head_known = True
        return self._head_revision

    def ping(self, session: Session | None = None) -> float:
        """Round-trip time of ``SELECT 1`` in milliseconds; raises when unreachable. ``session``: a
        request's session, whose connection is reused (AQ #16)."""
        import time

        start = time.perf_counter()
        if session is not None:
            session.execute(text("SELECT 1"))
        else:
            with self.engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        return (time.perf_counter() - start) * 1000

    def dispose(self) -> None:
        self.engine.dispose()
        self.pool_monitor.attach()  # the engine has a new pool


def _sqlite_pragmas(dbapi_connection: Any, _: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.close()
