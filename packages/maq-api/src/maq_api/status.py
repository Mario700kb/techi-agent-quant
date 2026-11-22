"""The status vocabulary the API and the dashboard share.

Every value is documented in ``docs/operations/dashboard.md``; the dashboard
renders each one with a fixed colour and label, so a new value must be added
in both places.
"""

from __future__ import annotations

from enum import StrEnum


class ConnectionState(StrEnum):
    """A link to something outside the API (the MT5 gateway, a data feed)."""

    CONNECTED = "connected"  # answered recently
    DISCONNECTED = "disconnected"  # configured, but not reachable right now
    STALE = "stale"  # reachable, but its data is older than the stale threshold
    ERROR = "error"  # reachable, but it answered with an error (e.g. wrong token)
    NOT_CONFIGURED = "not_configured"  # nothing to connect to (no URL / no token)
    REJECTED = "rejected"  # connected, but the account is not DEMO: no data is kept (Phase 2)


class ServiceState(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"
    DOWN = "down"
    NOT_CONFIGURED = "not_configured"


class DataOrigin(StrEnum):
    """Where a number came from. The dashboard labels every value with it."""

    DEMO = "demo"  # read from a broker account that reported itself as DEMO
    REAL = "real"  # read from a REAL account (display only; never traded)
    CONTEST = "contest"
    PAPER = "paper"  # simulated locally (PaperTrader / PaperBroker)
    SYNTHETIC = "synthetic"  # generated bars for an offline simulation (no broker data at all)
    FIXTURE = "fixture"  # sample data seeded on purpose for UI development
    MARKET = "market"  # public exchange market data (Binance Spot), no account behind it
    UNKNOWN = "unknown"  # recorded by a cycle whose account type was not recorded
    UNAVAILABLE = "unavailable"  # there is no data


class AgentState(StrEnum):
    OK = "ok"  # last analysis produced a valid signal
    ERROR = "error"  # last analysis failed
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"  # provider not configured (missing CLI / API key)
    DISABLED = "disabled"  # switched off in config/model_config.yaml or deepseek_config.yaml
    NEVER_RUN = "never_run"  # enabled, but no recorded analysis yet


class RunStatus(StrEnum):
    COMPLETED = "completed"  # at least one agent answered and fusion ran
    FAILED = "failed"  # the cycle produced no fusion decision
    PARTIAL = "partial"  # fusion ran, but some agents failed


class ReadinessState(StrEnum):
    """One dimension of AI provider readiness (installed, authenticated, reachable, ...)."""

    YES = "yes"  # verified by a free check that ran
    NO = "no"  # a free check ran and failed
    UNVERIFIED = "unverified"  # no free check can prove it (never assumed to be yes)
    NOT_CHECKED = "not_checked"  # no check has been run yet
    NOT_APPLICABLE = "not_applicable"  # e.g. "installed" for an HTTP API


class RiskOutcome(StrEnum):
    APPROVED = "approved"  # the risk layer let the fused BUY/SELL through
    REJECTED = "rejected"  # the risk layer turned a BUY/SELL into HOLD
    NOT_APPLICABLE = "not_applicable"  # the ensemble said HOLD; nothing to check


class Severity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class EventCategory(StrEnum):
    SAFETY = "safety"
    KILL_SWITCH = "kill_switch"
    BROKER = "broker"
    INGEST = "ingest"
    ANALYSIS = "analysis"
    SYSTEM = "system"
    CONFIG = "config"
    MARKET_DATA = "market_data"  # Phase 3.4: the Binance public market-data feed


def origin_of_account_kind(kind: str | None) -> DataOrigin:
    return {
        "demo": DataOrigin.DEMO,
        "real": DataOrigin.REAL,
        "contest": DataOrigin.CONTEST,
        "paper": DataOrigin.PAPER,
    }.get((kind or "").lower(), DataOrigin.UNKNOWN)
