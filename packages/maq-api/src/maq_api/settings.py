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
``MAQ_API_STALE_SECONDS``          Base freshness threshold (default 120 s); scaled per
                                   asset class (``services.freshness``).
``MAQ_API_STALE_SECONDS_MAP``      Per-symbol thresholds, e.g. ``XAUUSD=60,EURGBP=300``.
``MAQ_API_PROVIDER_TIMEOUTS``      Per-provider call timeouts in seconds for operator
                                   analysis, e.g. ``claude=120,deepseek=90`` (default:
                                   the CLI timeout from config, 180 s for DeepSeek).
``MAQ_DEPLOYMENT_TOPOLOGY``        ``single_host`` or ``split`` to override detection.
``MAQ_BUILD_COMMIT`` / ``_BRANCH`` Build metadata when the checkout has no ``.git``
                                   (e.g. a copied release). Otherwise read from git.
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


def _int_map(env: Mapping[str, str], key: str, low: int, high: int) -> dict[str, int]:
    out: dict[str, int] = {}
    for item in _list(env, key, ()):
        name, _, raw = item.partition("=")
        try:
            out[name.strip().upper()] = max(low, min(high, int(raw)))
        except ValueError:
            continue
    return {k: v for k, v in out.items() if k}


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
    stale_overrides: dict[str, int] = field(default_factory=dict)
    provider_timeouts: dict[str, int] = field(default_factory=dict)
    topology_override: str | None = None
    build_commit: str | None = None
    build_branch: str | None = None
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
            stale_overrides=_int_map(env, "MAQ_API_STALE_SECONDS_MAP", 5, 86_400),
            provider_timeouts={
                k.lower(): v for k, v in _int_map(env, "MAQ_API_PROVIDER_TIMEOUTS", 5, 900).items()
            },
            topology_override=(
                env.get("MAQ_DEPLOYMENT_TOPOLOGY")
                if env.get("MAQ_DEPLOYMENT_TOPOLOGY") in ("single_host", "split")
                else None
            ),
            build_commit=env.get("MAQ_BUILD_COMMIT") or None,
            build_branch=env.get("MAQ_BUILD_BRANCH") or None,
            background_tasks=env.get("MAQ_API_BACKGROUND", "1") != "0",
            auto_migrate=env.get("MAQ_API_AUTO_MIGRATE", "1") != "0",
            event_retention=_int(env, "MAQ_API_EVENT_RETENTION", 20_000, 100, 10_000_000),
            snapshot_retention=_int(env, "MAQ_API_SNAPSHOT_RETENTION", 50_000, 100, 10_000_000),
            static_dir=static if static.is_dir() else None,
        )
