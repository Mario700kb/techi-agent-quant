"""API settings from environment variables (no secrets are ever returned by the API).

=================================  =====================================================
``MAQ_API_DATABASE_URL``           SQLAlchemy URL. Default: SQLite at
                                   ``<project>/logs/techi_dashboard.db``. PostgreSQL:
                                   ``postgresql+psycopg://user:pass@host/db``
                                   (``uv sync --extra postgres``).
``MAQ_API_HOST`` / ``_PORT``       Bind address. Default 127.0.0.1:8000 (local only).
``MAQ_API_CORS_ORIGINS``           Comma-separated; default the Vite dev server.
``MAQ_GATEWAY_URL``                MT5 gateway base URL (Windows). Unset: not configured.
``MAQ_GATEWAY_TOKEN``              Gateway bearer token (read, never exposed).
``MAQ_GATEWAY_CA_BUNDLE``          CA/certificate file for an ``https://`` gateway.
``MAQ_GATEWAY_TIMEOUT_SECONDS``    Per-request timeout to the gateway (default 5).
``MAQ_API_ENABLE_PAID_ANALYSIS``   ``1`` lets the operator start AI analysis runs
                                   (each run still needs its own confirmation).
``MAQ_API_INSTRUMENTS``            Default instrument list (comma-separated).
``MAQ_API_SYMBOL_MAP``             Broker names when the automatic match is ambiguous,
                                   e.g. ``XAUUSD=XAUUSD.a,EURUSD=EURUSD.pro``.
``MAQ_API_MARKET_POLL_SECONDS``    Gateway poll interval (default 10).
``MAQ_API_INGEST_POLL_SECONDS``    Cycle-file ingest interval (default 30).
``MAQ_API_STALE_SECONDS``          Quotes older than this are STALE (default 120).
``MAQ_API_BACKGROUND``             ``0`` disables background tasks (tests).
``MAQ_API_AUTO_MIGRATE``           ``0`` disables ``alembic upgrade head`` at start-up.
``MAQ_API_EVENT_RETENTION``        Max rows kept in ``system_events`` (default 20000).
``MAQ_API_SNAPSHOT_RETENTION``     Max rows kept in ``market_snapshots`` (default 50000).
=================================  =====================================================
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from maq_core.paths import project_root

DEFAULT_INSTRUMENTS = (
    "XAUUSD",
    "EURUSD",
    "GBPUSD",
    "USDJPY",
    "USDCHF",
    "AUDUSD",
    "USDCAD",
    "NZDUSD",
)


def _int(env: Mapping[str, str], key: str, default: int, low: int, high: int) -> int:
    try:
        value = int(env.get(key, default))
    except ValueError:
        return default
    return max(low, min(high, value))


def _list(env: Mapping[str, str], key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = env.get(key)
    if not raw:
        return default
    return tuple(item.strip() for item in raw.split(",") if item.strip())


@dataclass(frozen=True)
class ApiSettings:
    project_root: Path
    database_url: str
    config_dir: Path
    logs_dir: Path
    event_db_path: Path
    gateway_url: str | None = None
    gateway_token: str | None = field(default=None, repr=False)
    gateway_ca_bundle: str | None = None
    gateway_timeout_seconds: int = 5
    paid_analysis_enabled: bool = False
    host: str = "127.0.0.1"
    port: int = 8000
    cors_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")
    instruments: tuple[str, ...] = DEFAULT_INSTRUMENTS
    symbol_map: dict[str, str] = field(default_factory=dict)
    market_poll_seconds: int = 10
    ingest_poll_seconds: int = 30
    stale_after_seconds: int = 120
    background_tasks: bool = True
    auto_migrate: bool = True
    event_retention: int = 20_000
    snapshot_retention: int = 50_000
    static_dir: Path | None = None

    @property
    def gateway_configured(self) -> bool:
        return bool(self.gateway_url and self.gateway_token)

    @property
    def database_kind(self) -> str:
        return self.database_url.split(":", 1)[0].split("+", 1)[0]

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> ApiSettings:
        env = os.environ if environ is None else environ
        root = project_root(env)
        logs = root / "logs"
        default_db = f"sqlite:///{(logs / 'techi_dashboard.db').as_posix()}"
        event_db = Path(env.get("MAQ_EVENT_DB") or logs / "events.db")
        static = root / "dashboard" / "dist"
        return cls(
            project_root=root,
            database_url=env.get("MAQ_API_DATABASE_URL") or default_db,
            config_dir=Path(env.get("MAQ_CONFIG_DIR") or root / "config"),
            logs_dir=logs,
            event_db_path=event_db if event_db.is_absolute() else root / event_db,
            gateway_url=env.get("MAQ_GATEWAY_URL") or None,
            gateway_token=env.get("MAQ_GATEWAY_TOKEN") or None,
            gateway_ca_bundle=env.get("MAQ_GATEWAY_CA_BUNDLE") or None,
            gateway_timeout_seconds=_int(env, "MAQ_GATEWAY_TIMEOUT_SECONDS", 5, 1, 60),
            paid_analysis_enabled=env.get("MAQ_API_ENABLE_PAID_ANALYSIS") == "1",
            host=env.get("MAQ_API_HOST", "127.0.0.1"),
            port=_int(env, "MAQ_API_PORT", 8000, 1, 65535),
            cors_origins=_list(
                env, "MAQ_API_CORS_ORIGINS", ("http://localhost:5173", "http://127.0.0.1:5173")
            ),
            instruments=_list(env, "MAQ_API_INSTRUMENTS", DEFAULT_INSTRUMENTS),
            symbol_map={
                k.strip().upper(): v.strip()
                for k, _, v in (
                    item.partition("=") for item in _list(env, "MAQ_API_SYMBOL_MAP", ())
                )
                if k.strip() and v.strip()
            },
            market_poll_seconds=_int(env, "MAQ_API_MARKET_POLL_SECONDS", 10, 2, 3600),
            ingest_poll_seconds=_int(env, "MAQ_API_INGEST_POLL_SECONDS", 30, 5, 3600),
            stale_after_seconds=_int(env, "MAQ_API_STALE_SECONDS", 120, 5, 86_400),
            background_tasks=env.get("MAQ_API_BACKGROUND", "1") != "0",
            auto_migrate=env.get("MAQ_API_AUTO_MIGRATE", "1") != "0",
            event_retention=_int(env, "MAQ_API_EVENT_RETENTION", 20_000, 100, 10_000_000),
            snapshot_retention=_int(env, "MAQ_API_SNAPSHOT_RETENTION", 50_000, 100, 10_000_000),
            static_dir=static if static.is_dir() else None,
        )
