"""API settings from environment variables (no secrets are ever returned by the API).

=================================  =====================================================
``MAQ_API_DATABASE_URL``           SQLAlchemy URL. Default: SQLite at
                                   ``<project>/logs/techi_dashboard.db``. PostgreSQL:
                                   ``postgresql+psycopg://user:pass@host/db``
                                   (``uv sync --extra postgres``). A URL with a
                                   password is a secret: use ``MAQ_API_DATABASE_URL_FILE``,
                                   or a password-less URL plus
                                   ``MAQ_API_DATABASE_PASSWORD_FILE`` (Compose).
``MAQ_API_HOST`` / ``_PORT``       Bind address. Default 127.0.0.1:8000 (local only).
``MAQ_API_ALLOWED_HOSTS``          Host header allowlist (comma-separated). Default
                                   ``127.0.0.1,localhost,::1``; others get 400.
``MAQ_API_PUBLIC_ORIGIN``          The one origin that may send non-GET requests, e.g.
                                   ``https://techi.example.org``. Unset: the loopback
                                   origins of this API (and the dev origins below).
``MAQ_API_DEV_ORIGINS``            Extra origins accepted on loopback only. Default the
                                   Vite dev/preview servers on 127.0.0.1/localhost.
``MAQ_API_TRUSTED_PROXIES``        Exact proxy IPs whose ``X-Forwarded-*`` headers are
                                   honoured (never ``*`` or a subnet). Default: none.
``MAQ_API_CORS_ORIGINS``           Cross-origin access (comma-separated). Default: none.
``MAQ_API_ENABLE_DOCS``            ``1`` mounts /api/v1/docs and /openapi.json
                                   (loopback only; refused with ``--behind-proxy``).
``MAQ_API_ENV``                    ``development`` adds the exception class to 500
                                   bodies. Default ``production``.
``MAQ_API_KEK_FILE``               The credential-store master key (32 bytes; M4).
``MAQ_API_SESSION_KEY_FILE``       CSRF/HMAC key (>= 32 characters). Unset on loopback: a
                                   per-process key; required with ``--behind-proxy``.
``MAQ_API_ADMIN_NETWORKS``         CIDRs allowed for TOTP enrolment besides loopback
                                   (D-44; ZeroTier operator members since D-54).
                                   Behind the proxy loopback never counts and the
                                   cloud keeps this empty (R5-D P1-3).
``MAQ_GATEWAY_URL``                MT5 gateway base URL (Windows). Unset: not configured.
``MAQ_TERMINAL_GATEWAYS_FILE``    MT-5: JSON list of further terminal gateways (``terminal_gateways``); unset: primary only.
``MAQ_TERMINAL_LEDGER_RECORDING``  ``1`` records verified terminal snapshots in the 0021 ledger. Default: off.
``MAQ_API_MT5_CANDLE_RECORDING``   ``1`` stores closed MT5 M5/M15 candles (DEMO, read-only) for exploratory PAPER. Default: off.
``MAQ_GATEWAY_TOKEN``              Gateway bearer token (read, never exposed). Prefer
                                   ``MAQ_GATEWAY_TOKEN_FILE`` (D-32).
``MAQ_GATEWAY_CA_BUNDLE``          CA/certificate file for an ``https://`` gateway.
``MAQ_GATEWAY_ADMIN_TOKEN_FILE``   the gateway ADMIN token (account switching, ADR-0018 §5).
``MAQ_GATEWAY_TIMEOUT_SECONDS``    Per-request timeout to the gateway (default 5).
``MAQ_MT5_DEMO_SERVERS``           Exact DEMO trade servers an MT5 account may be stored for and
                                   logged into (comma-separated; default MetaQuotes-Demo,
                                   ICMarketsSC-Demo). Empty or malformed: refused (v03.4.8 F-04).
``MAQ_API_ENABLE_PAID_ANALYSIS``   ``1`` lets the operator start AI analysis runs
                                   (each run still needs its own confirmation).
``MAQ_API_FUSION2_CAPABILITIES``   comma-separated AI Fusion 2.0 capabilities the operator may switch
                                   on (default empty: everything new stays off)
``MAQ_API_SCALPING_PAPER``         ``1`` lets the operator activate Scalping Experimental PAPER (a virtual
                                   account; default off, and the setting alone starts nothing)
``MAQ_API_MARKET_CONTEXT``         ``1`` adds ``market_context`` (sessions, M15 / H1 / H4 trend, dollar, silver, the
                                   release calendar) to every gold analysis (default off: nothing is read)
``MAQ_API_ENABLE_PROMOTION``       ``1`` enables v03.5.1 strategy promotion approvals and the
                                   promotion transitions (OD-10: off; the routes answer 403
                                   ``promotion_disabled``).
``MAQ_RESEARCH_EVIDENCE_DIR``      A4: the content-addressed research evidence store (bundles,
                                   packages, legacy archives). Unset: imports answer 503.
``MAQ_RESEARCH_STORE_DIR``         The research broker's input store (strategies / datasets /
                                   costs), read only, to list the registered job inputs.
``MAQ_RESEARCH_EX5_ALLOWLIST``     ``techi-ex5-allowlist/1`` file (role research) for native
                                   packages and evidence. Unset: native imports answer 503.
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
``MAQ_BUILD_COMMIT`` / ``_BRANCH`` / ``_RELEASE`` Build metadata without ``.git``
                                   (e.g. a copied release). Otherwise read from git.
``MAQ_API_BACKGROUND``             ``0`` disables background tasks (tests).
``MAQ_API_AUTO_MIGRATE``           ``0`` disables ``alembic upgrade head`` at start-up.
``MAQ_API_EVENT_RETENTION``        Max rows kept in ``system_events`` (default 20000).
``MAQ_API_SNAPSHOT_RETENTION``     Max rows kept in ``market_snapshots`` (default 50000).
``MAQ_API_REQUIRE_POSTGRES``       ``1`` (cloud, R5-B2): the settings are refused unless
                                   ``MAQ_API_DATABASE_URL[_FILE]`` is set and names
                                   PostgreSQL. There is never a SQLite fallback then.
``MAQ_API_DB_CONNECT_TIMEOUT``     PostgreSQL connect timeout in seconds (default 5).
``MAQ_API_DB_STATEMENT_TIMEOUT_MS`` PostgreSQL ``statement_timeout`` for the API process (default 60000; 0 = off).
``MAQ_API_DB_LOCK_TIMEOUT_MS``      PostgreSQL ``lock_timeout`` for the API process (default 15000; 0 = off).
``MAQ_API_DB_IDLE_TX_TIMEOUT_MS``   PostgreSQL ``idle_in_transaction_session_timeout`` for the API process
                                   (default 300000; 0 = off). AQ #16 / A0 M-25: host CLI commands
                                   (db upgrade, ingest, seed, clear, readiness) get none, and every
                                   migration lifts them with SET LOCAL.
``MAQ_LOG_FORMAT``                 ``json`` (cloud) or ``text`` (default): see
                                   ``maq_api.logging_setup``.
``MAQ_BINANCE_ENABLED``            ``1`` starts the Binance Spot **public** market-data feed
                                   (Phase 3.4; no key, no account, no orders). Default off.
``MAQ_BINANCE_REACHABILITY_PASSED`` The date the reachability gate T-BINR-01 passed from this
                                   host (e.g. ``2026-11-22``). Unset: the feed refuses to
                                   start (``region_gate_not_passed``, T-BINR-04).
``MAQ_BINANCE_HOST``               Public-data host (default ``data-api.binance.vision``);
                                   only the allowlisted Binance hosts are accepted.
``MAQ_BINANCE_SYMBOLS``            Spot symbols (default ``BTCUSDT,ETHUSDT``).
``MAQ_BINANCE_CANDLE_RETENTION_DAYS`` Closed M15 candles kept (default 90 days).
=================================  =====================================================
"""

from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy.engine import make_url

from maq_api.secret_files import SettingsError, secret_setting
from maq_core.demo_servers import DEFAULT_DEMO_SERVERS, DemoServerError, demo_servers_from_env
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


_BINANCE_SYMBOL = re.compile(r"[A-Z0-9]{5,20}")


def _iso_date(value: str | None) -> str | None:
    """A recorded gate date (YYYY-MM-DD); anything else counts as not recorded."""
    if not value:
        return None
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        return None


def _int(env: Mapping[str, str], key: str, default: int, low: int, high: int) -> int:
    try:
        value = int(env.get(key, default))
    except ValueError:
        return default
    return max(low, min(high, value))


def _choice(env: Mapping[str, str], key: str, default: str, choices: tuple[str, ...]) -> str:
    value = (env.get(key) or default).strip().lower()
    return value if value in choices else default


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


LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
DEV_ORIGINS = (
    "http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:4173",
    "http://localhost:4173",
)  # fmt: skip


def normalize_host(value: str) -> str:
    """Lower-case host name; IPv6 without brackets. Raises on wildcards, ports or paths."""
    host = value.strip().lower()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if not host or "*" in host or "/" in host or " " in host:
        raise SettingsError(f"MAQ_API_ALLOWED_HOSTS: {value!r} is not an exact host name")
    if ":" in host:
        try:
            ipaddress.IPv6Address(host)
        except ValueError as error:
            raise SettingsError(
                f"MAQ_API_ALLOWED_HOSTS: {value!r} must not include a port"
            ) from error
    return host


AI_AGENTS: frozenset[str] = frozenset({"gpt", "claude", "gemini", "deepseek", "nvidia"})


def parse_compact_providers(value: str | None) -> frozenset[str] | None:
    """``claude,gemini,deepseek`` -> that set; unset or blank -> None (the global switch applies)."""
    if value is None or not value.strip():
        return None
    names = frozenset(part.strip().lower() for part in value.split(",") if part.strip())
    unknown = sorted(names - AI_AGENTS)
    if unknown:
        raise SettingsError(
            f"MAQ_API_AI_COMPACT_PROVIDERS: unknown agent(s) {unknown}; use {sorted(AI_AGENTS)}"
        )
    return names


def _fusion2_capabilities(value: str | None) -> frozenset[str]:
    if not (value or "").strip():
        return frozenset()
    from maq_api.fusion2.flags import parse_ceiling

    try:
        return parse_ceiling(value)
    except ValueError as error:
        raise SettingsError(f"MAQ_API_FUSION2_CAPABILITIES: {error}") from None


def normalize_origin(value: str, key: str) -> str:
    """``scheme://host[:port]`` with no path, query or credentials."""
    parts = urlsplit(value.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SettingsError(f"{key}: {value!r} is not an http(s) origin")
    if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username:
        raise SettingsError(f"{key}: {value!r} must be an origin (no path, query or user)")
    if "*" in value:
        raise SettingsError(f"{key}: wildcards are not allowed")
    host = parts.hostname
    rendered = f"[{host}]" if ":" in host else host
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{rendered}{port}"


def parse_trusted_proxies(env: Mapping[str, str]) -> tuple[str, ...]:
    out: list[str] = []
    for item in _list(env, "MAQ_API_TRUSTED_PROXIES", ()):
        if "/" in item or "*" in item:
            raise SettingsError(
                f"MAQ_API_TRUSTED_PROXIES: {item!r} must be one exact address (no subnet, no *)"
            )
        try:
            out.append(str(ipaddress.ip_address(item)))
        except ValueError as error:
            raise SettingsError(
                f"MAQ_API_TRUSTED_PROXIES: {item!r} is not an IP address"
            ) from error
    return tuple(dict.fromkeys(out))


def is_loopback_host(host: str) -> bool:
    if host.strip().lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip().strip("[]")).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True)
class ApiSettings:
    project_root: Path
    database_url: str = field(repr=False)  # may carry a password
    config_dir: Path
    logs_dir: Path
    event_db_path: Path
    gateway_url: str | None = None
    gateway_token: str | None = field(default=None, repr=False)
    gateway_ca_bundle: str | None = None
    gateway_admin_token: str | None = field(default=None, repr=False)
    gateway_timeout_seconds: int = 5
    # v03.4.8 F-04: exact DEMO trade servers an MT5 credential may be stored for and sent to
    # (MAQ_MT5_DEMO_SERVERS; maq_core.demo_servers). Never a suffix rule.
    mt5_demo_servers: frozenset[str] = DEFAULT_DEMO_SERVERS
    paid_analysis_enabled: bool = False
    host: str = "127.0.0.1"
    port: int = 8000
    cors_origins: tuple[str, ...] = ()
    allowed_hosts: tuple[str, ...] = LOOPBACK_HOSTS
    allowed_hosts_configured: bool = False  # MAQ_API_ALLOWED_HOSTS was set explicitly
    public_origin: str | None = None
    # OD-36 A: passkey sign-in, active only when public_origin is an https origin on a domain name
    # (WebAuthn refuses IP addresses); MAQ_API_PASSKEYS=0 turns it off without a rebuild.
    passkeys_enabled: bool = True
    dev_origins: tuple[str, ...] = DEV_ORIGINS
    trusted_proxies: tuple[str, ...] = ()
    enable_docs: bool = False
    development: bool = False
    kek_file: Path | None = None
    session_key: str | None = field(default=None, repr=False)
    admin_networks: tuple[str, ...] = ()
    # Where each secret came from ("file" / "env" / "unset"); never the value itself.
    secret_sources: dict[str, str] = field(default_factory=dict)
    instruments: tuple[str, ...] = DEFAULT_INSTRUMENTS
    symbol_map: dict[str, str] = field(default_factory=dict)
    # 2026-11-22: the broker link (account, positions, quotes) is read every 2 s; the 7-day deal
    # history every 30 s; quotes are written to the database at most every 10 s (as before).
    market_poll_seconds: int = 2
    deals_poll_seconds: int = 30
    snapshot_persist_seconds: int = 10
    ingest_poll_seconds: int = 30
    stale_after_seconds: int = 120
    stale_overrides: dict[str, int] = field(default_factory=dict)
    provider_timeouts: dict[str, int] = field(default_factory=dict)
    topology_override: str | None = None
    build_commit: str | None = None
    build_branch: str | None = None
    build_release: str | None = None
    background_tasks: bool = True
    # v03.5.0 TECHI EA bridge: telemetry import every N s (0 = off) and the manifest environment
    ea_import_seconds: int = 10
    ea_environment: str = "lab"
    # MT-5 (development): extra terminal gateways (JSON file, file secrets only; unset = primary only) and the
    # opt-in recording of verified terminal snapshots into the 0021 ledger (off: nothing is written).
    terminal_gateways_file: str | None = None
    terminal_ledger_recording: bool = False
    # OD-47: further terminals whose quotes this process reads with a monitor of their own (default none)
    terminal_market_data: tuple[str, ...] = ()
    # MT-4 MAQ_API_TICK_STREAM: the one of them whose live ticks this process follows (its gateway must serve them). Reads only.
    tick_stream: str | None = None
    mt5_candle_recording: bool = False
    # v03.26.0 MAQ_API_SCALPING_PAPER=1: the operator MAY activate Scalping Experimental PAPER. It starts nothing.
    scalping_paper: bool = False
    #: the global AI assistant (docs/phase-3/AI_ASSISTANT.md): its pages and tools
    assistant: bool = False
    #: MAQ_API_ASSISTANT_URL: the container with the official Claude Code program (OD-59). Unset = the chat cannot answer.
    assistant_url: str | None = None
    assistant_state: Path | None = None
    # MT-4 MAQ_API_SCALPING_TICK_PROTOCOL=1: the NEXT activation offers the tick protocol (3) instead of protocol 2. It starts nothing.
    scalping_tick_protocol: bool = False
    # v03.23.0 MAQ_API_FUSION2_CAPABILITIES: what the operator MAY switch on (maq_api.fusion2.flags). Empty = nothing.
    fusion2_capabilities: frozenset[str] = frozenset()
    # v03.7.1: the host lifecycle request directory (api_state) and the terminals the host may restart
    terminal_lifecycle_dir: str | None = None
    terminal_lifecycle_terminals: tuple[str, ...] = ()
    terminal_lifecycle_public_key: str | None = (
        None  # host RSA public key (PEM) for the first-login envelope
    )
    auto_migrate: bool = True
    event_retention: int = 20_000
    snapshot_retention: int = 50_000
    static_dir: Path | None = None
    backup_status_file: Path | None = None
    promotion_enabled: bool = (
        False  # OD-10: v03.5.1 promotion stays off in the consolidated release
    )
    research_evidence_dir: Path | None = None
    research_store_dir: Path | None = None
    research_acquisition_dir: Path | None = None  # A6 acquisition store (read only by the API)
    research_ex5_allowlist: Path | None = None
    host_health_file: Path | None = None
    scorecard_view_file: Path | None = None  # written by the host command only (services/scorecard_view.py)
    # A7 experimental request formats (off: requests byte-identical to the shipped builder)
    ai_compact_context: bool = False
    # 2026-12-26 MAQ_API_MARKET_CONTEXT=1: gold analyses also carry ``market_context`` (services/market_context.py)
    market_context: bool = False
    ai_prompt_cache: bool = False
    # MAQ_API_AI_COMPACT_PROVIDERS="claude,gemini,deepseek": compact context per agent (overrides the global switch);
    # unset or empty keeps the global MAQ_API_AI_COMPACT_CONTEXT behaviour.
    ai_compact_providers: frozenset[str] | None = None
    # MAQ_API_DATABASE_URL or its _FILE was set (False: the SQLite default is in use).
    database_url_configured: bool = False
    db_connect_timeout: int = 5
    # AQ #16: the longest a request waits for a pooled connection; then a clean 503 (never a hang)
    db_pool_timeout: int = 10
    # AQ #16: a request waits at most this long for a pooled connection (background work: db_pool_timeout)
    db_request_wait_s: float = 2.0
    db_statement_timeout_ms: int = 60_000
    db_lock_timeout_ms: int = 15_000
    db_idle_tx_timeout_ms: int = 300_000
    # Phase 3.4: Binance Spot public market data (no key, no account, no order path)
    binance_enabled: bool = False
    binance_reachability_passed: str | None = None
    binance_host: str = "data-api.binance.vision"
    binance_symbols: tuple[str, ...] = ("BTCUSDT", "ETHUSDT")
    binance_candle_retention_days: int = 90

    @property
    def passkey_rp(self) -> tuple[str, str] | None:
        """(RP ID, the one allowed origin) for passkeys, or None when they cannot work here."""
        import ipaddress

        if not self.passkeys_enabled or not self.public_origin:
            return None
        parts = urlsplit(self.public_origin)
        host = (parts.hostname or "").lower()
        # https everywhere; plain http only on "localhost" (a secure context for WebAuthn), which is what the local
        # development environment uses. Production origins are https by construction (behind the proxy).
        if not host or (
            parts.scheme != "https" and not (parts.scheme == "http" and host == "localhost")
        ):
            return None
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return host, self.public_origin
        return None  # an IP address can never be an RP ID

    @property
    def gateway_configured(self) -> bool:
        return bool(self.gateway_url and self.gateway_token)

    def allowed_origins(self, *, behind_proxy: bool = False) -> frozenset[str]:
        """Origins that may send non-GET requests (ADR-0015 §4)."""
        origins: set[str] = {self.public_origin} if self.public_origin else set()
        if not behind_proxy:
            # Loopback use: this API's own origins and the configured development origins.
            for host in ("127.0.0.1", "localhost", "[::1]"):
                origins.add(f"http://{host}:{self.port}")
            origins.update(self.dev_origins)
        return frozenset(origins)

    @property
    def secrets_from_env(self) -> list[str]:
        return sorted(name for name, source in self.secret_sources.items() if source == "env")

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
        database = secret_setting(env, "MAQ_API_DATABASE_URL")
        db_password = secret_setting(env, "MAQ_API_DATABASE_PASSWORD")
        database_url = database.value or default_db
        # An unparsable URL (e.g. a bad port) escapes as a bare ValueError/ArgumentError with a
        # traceback; turn it into a SettingsError that names only the setting, never the URL.
        database_backend(database_url)
        if env.get("MAQ_API_REQUIRE_POSTGRES") == "1":
            require_postgres(database.value)
        url_source = database.source
        if database.source == "env" and make_url(database_url).password is None:
            url_source = "config"  # a password-less URL is configuration, not a secret
        if db_password.value is not None:
            if make_url(database_url).password is not None:
                raise SettingsError(
                    "MAQ_API_DATABASE_PASSWORD_FILE is set but the URL has a password"
                )
            database_url = (
                make_url(database_url)
                .set(password=db_password.value)
                .render_as_string(hide_password=False)
            )
        gateway_token = secret_setting(env, "MAQ_GATEWAY_TOKEN")
        gateway_admin = secret_setting(env, "MAQ_GATEWAY_ADMIN_TOKEN")
        if gateway_admin.value is not None and (
            len(gateway_admin.value) < 16 or gateway_admin.value == gateway_token.value
        ):
            raise SettingsError("MAQ_GATEWAY_ADMIN_TOKEN_FILE: at least 16 characters and not "
                                "the read token")  # fmt: skip
        try:
            mt5_demo_servers = demo_servers_from_env(env)
        except DemoServerError as error:
            raise SettingsError(str(error)) from None
        hosts_raw = _list(env, "MAQ_API_ALLOWED_HOSTS", ())
        public_origin = env.get("MAQ_API_PUBLIC_ORIGIN") or None
        kek_file = env.get("MAQ_API_KEK_FILE") or None
        session_key = secret_setting(env, "MAQ_API_SESSION_KEY")
        if session_key.value is not None and len(session_key.value) < 32:
            raise SettingsError("MAQ_API_SESSION_KEY_FILE: the key must have >= 32 characters")
        admin_networks = _list(env, "MAQ_API_ADMIN_NETWORKS", ())
        for network in admin_networks:
            try:
                ipaddress.ip_network(network, strict=False)
            except ValueError as error:
                raise SettingsError(
                    f"MAQ_API_ADMIN_NETWORKS: {network!r} is not a network"
                ) from error
        return cls(
            project_root=root,
            database_url=database_url,
            config_dir=Path(env.get("MAQ_CONFIG_DIR") or root / "config"),
            logs_dir=logs,
            event_db_path=event_db if event_db.is_absolute() else root / event_db,
            gateway_url=env.get("MAQ_GATEWAY_URL") or None,
            gateway_token=gateway_token.value,
            gateway_ca_bundle=env.get("MAQ_GATEWAY_CA_BUNDLE") or None,
            gateway_admin_token=gateway_admin.value,
            gateway_timeout_seconds=_int(env, "MAQ_GATEWAY_TIMEOUT_SECONDS", 5, 1, 60),
            mt5_demo_servers=mt5_demo_servers,
            paid_analysis_enabled=env.get("MAQ_API_ENABLE_PAID_ANALYSIS") == "1",
            host=env.get("MAQ_API_HOST", "127.0.0.1"),
            port=_int(env, "MAQ_API_PORT", 8000, 1, 65535),
            cors_origins=tuple(
                normalize_origin(o, "MAQ_API_CORS_ORIGINS")
                for o in _list(env, "MAQ_API_CORS_ORIGINS", ())
            ),
            allowed_hosts=tuple(dict.fromkeys(normalize_host(h) for h in hosts_raw))
            or LOOPBACK_HOSTS,
            allowed_hosts_configured=bool(hosts_raw),
            public_origin=(
                normalize_origin(public_origin, "MAQ_API_PUBLIC_ORIGIN") if public_origin else None
            ),
            dev_origins=tuple(
                normalize_origin(o, "MAQ_API_DEV_ORIGINS")
                for o in _list(env, "MAQ_API_DEV_ORIGINS", DEV_ORIGINS)
            ),
            trusted_proxies=parse_trusted_proxies(env),
            enable_docs=env.get("MAQ_API_ENABLE_DOCS") == "1",
            passkeys_enabled=env.get("MAQ_API_PASSKEYS", "1") != "0",
            development=env.get("MAQ_API_ENV", "production").lower() == "development",
            kek_file=Path(os.path.expanduser(kek_file)) if kek_file else None,
            session_key=session_key.value,
            admin_networks=admin_networks,
            secret_sources={
                "MAQ_API_DATABASE_URL": url_source,
                "MAQ_API_DATABASE_PASSWORD": db_password.source,
                "MAQ_GATEWAY_TOKEN": gateway_token.source,
                "MAQ_GATEWAY_ADMIN_TOKEN": gateway_admin.source,
                "MAQ_API_SESSION_KEY": session_key.source,
            },
            instruments=_list(env, "MAQ_API_INSTRUMENTS", DEFAULT_INSTRUMENTS),
            symbol_map={
                k.strip().upper(): v.strip()
                for k, _, v in (
                    item.partition("=") for item in _list(env, "MAQ_API_SYMBOL_MAP", ())
                )
                if k.strip() and v.strip()
            },
            market_poll_seconds=_int(env, "MAQ_API_MARKET_POLL_SECONDS", 2, 2, 3600),
            deals_poll_seconds=_int(env, "MAQ_API_DEALS_POLL_SECONDS", 30, 2, 3600),
            snapshot_persist_seconds=_int(env, "MAQ_API_SNAPSHOT_PERSIST_SECONDS", 10, 1, 3600),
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
            build_release=env.get("MAQ_BUILD_RELEASE") or None,
            background_tasks=env.get("MAQ_API_BACKGROUND", "1") != "0",
            ea_import_seconds=_int(env, "MAQ_EA_IMPORT_SECONDS", 10, 0, 3600),
            ea_environment=_choice(env, "MAQ_EA_ENVIRONMENT", "lab", ("production", "lab", "test")),
            terminal_gateways_file=env.get("MAQ_TERMINAL_GATEWAYS_FILE") or None,
            terminal_ledger_recording=env.get("MAQ_TERMINAL_LEDGER_RECORDING") == "1",
            terminal_market_data=tuple(t for t in env.get("MAQ_API_TERMINAL_MARKET_DATA", "").replace(" ", "").split(",") if t),
            mt5_candle_recording=env.get("MAQ_API_MT5_CANDLE_RECORDING") == "1",
            scalping_paper=env.get("MAQ_API_SCALPING_PAPER") == "1",
            assistant=env.get("MAQ_API_ASSISTANT") == "1",
            assistant_url=env.get("MAQ_API_ASSISTANT_URL", "").strip() or None,
            assistant_state=Path(v) if (v := env.get("MAQ_STATE_DIR")) else None,
            tick_stream=env.get("MAQ_API_TICK_STREAM", "").strip() or None,
            scalping_tick_protocol=env.get("MAQ_API_SCALPING_TICK_PROTOCOL") == "1",
            fusion2_capabilities=_fusion2_capabilities(env.get("MAQ_API_FUSION2_CAPABILITIES")),
            terminal_lifecycle_dir=env.get("MAQ_TERMINAL_LIFECYCLE_DIR") or None,
            terminal_lifecycle_terminals=_list(env, "MAQ_TERMINAL_LIFECYCLE_TERMINALS", ()),
            terminal_lifecycle_public_key=env.get("MAQ_TERMINAL_LIFECYCLE_PUBLIC_KEY") or None,
            auto_migrate=env.get("MAQ_API_AUTO_MIGRATE", "1") != "0",
            event_retention=_int(env, "MAQ_API_EVENT_RETENTION", 20_000, 100, 10_000_000),
            snapshot_retention=_int(env, "MAQ_API_SNAPSHOT_RETENTION", 50_000, 100, 10_000_000),
            static_dir=static if static.is_dir() else None,
            backup_status_file=(
                Path(status_file) if (status_file := env.get("MAQ_BACKUP_STATUS_FILE")) else None
            ),
            promotion_enabled=env.get("MAQ_API_ENABLE_PROMOTION") == "1",
            research_evidence_dir=Path(v) if (v := env.get("MAQ_RESEARCH_EVIDENCE_DIR")) else None,
            research_store_dir=Path(v) if (v := env.get("MAQ_RESEARCH_STORE_DIR")) else None,
            research_acquisition_dir=Path(v)
            if (v := env.get("MAQ_RESEARCH_ACQUISITION_DIR"))
            else None,
            research_ex5_allowlist=Path(v)
            if (v := env.get("MAQ_RESEARCH_EX5_ALLOWLIST"))
            else None,
            host_health_file=(
                Path(health_file) if (health_file := env.get("MAQ_HOST_HEALTH_FILE")) else None
            ),
            scorecard_view_file=Path(v) / "scorecard-display.json" if (v := env.get("MAQ_STATE_DIR")) else None,
            ai_compact_context=env.get("MAQ_API_AI_COMPACT_CONTEXT") == "1",
            market_context=env.get("MAQ_API_MARKET_CONTEXT") == "1",
            ai_prompt_cache=env.get("MAQ_API_AI_PROMPT_CACHE") == "1",
            ai_compact_providers=parse_compact_providers(env.get("MAQ_API_AI_COMPACT_PROVIDERS")),
            database_url_configured=database.value is not None,
            db_connect_timeout=_int(env, "MAQ_API_DB_CONNECT_TIMEOUT", 5, 1, 60),
            db_pool_timeout=_int(env, "MAQ_API_DB_POOL_TIMEOUT", 10, 1, 60),
            db_request_wait_s=float(_int(env, "MAQ_API_DB_REQUEST_WAIT_MS", 2000, 100, 30000))
            / 1000,
            db_statement_timeout_ms=_int(
                env, "MAQ_API_DB_STATEMENT_TIMEOUT_MS", 60_000, 0, 600_000
            ),
            db_lock_timeout_ms=_int(env, "MAQ_API_DB_LOCK_TIMEOUT_MS", 15_000, 0, 600_000),
            db_idle_tx_timeout_ms=_int(env, "MAQ_API_DB_IDLE_TX_TIMEOUT_MS", 300_000, 0, 3_600_000),
            binance_enabled=env.get("MAQ_BINANCE_ENABLED", "0") == "1",
            binance_reachability_passed=_iso_date(env.get("MAQ_BINANCE_REACHABILITY_PASSED")),
            binance_host=(env.get("MAQ_BINANCE_HOST") or "data-api.binance.vision").strip().lower(),
            binance_symbols=tuple(
                s.upper()
                for s in _list(env, "MAQ_BINANCE_SYMBOLS", ("BTCUSDT", "ETHUSDT"))
                if _BINANCE_SYMBOL.fullmatch(s.upper())
            )
            or ("BTCUSDT", "ETHUSDT"),
            binance_candle_retention_days=_int(
                env, "MAQ_BINANCE_CANDLE_RETENTION_DAYS", 90, 7, 3650
            ),
        )


def database_backend(url: str) -> str:
    """``postgresql`` / ``sqlite`` / ... of a SQLAlchemy URL; raises ``SettingsError``."""
    try:
        return make_url(url).get_backend_name()
    except Exception as error:  # ArgumentError and friends; the URL itself is never echoed
        raise SettingsError(f"MAQ_API_DATABASE_URL is not a valid database URL "
                            f"({type(error).__name__})") from None  # fmt: skip


def require_postgres(url: str | None) -> None:
    """R5-B2: the cloud mode has no SQLite fallback. The URL is never part of the message."""
    if not url:
        raise SettingsError(
            "MAQ_API_REQUIRE_POSTGRES=1 but MAQ_API_DATABASE_URL(_FILE) is not set "
            "(there is no SQLite fallback in this mode)"
        )
    backend = database_backend(url)
    if backend != "postgresql":
        raise SettingsError(
            f"MAQ_API_REQUIRE_POSTGRES=1 but the database is {backend!r}, not PostgreSQL"
        )
