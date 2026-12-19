"""Execution attribution contract (multi-terminal / multi-account / multi-strategy foundation; no migration).

The platform is to grow from one MT5 gateway (the AI Quant terminal) to several terminals (a dedicated EA scalping
terminal), several broker accounts and brokers, several strategies per account, and separate DEMO and REAL
environments. Every trade, evidence record and assignment must then answer: which terminal, which broker account,
which strategy and version, which execution source, which magic number, which environment, which portfolio.

This module fixes that vocabulary over the identifiers that exist today and resolves existing rows into it:

* terminal          ``strategy_assignments.gateway_id`` (``"primary"``: the AI Quant gateway); ``TERMINALS`` below
* broker / account  ``broker_accounts`` (id, server, masked login, ``account_kind``: only ``demo`` may be active)
* strategy          ``factory_strategy_versions`` (``strategy_id``, version id) / evidence ``strategy_version``
* portfolio         ``ea_portfolios.id`` (EA assignments and trades)
* magic             the EA's magic number, where a source records it (EA trade ``raw``)
* environment       paper | demo | real | research | lab

A field a source does not record stays ``None`` and is listed in ``missing``: attribution is never inferred,
defaulted or fabricated (historical rows and sealed evidence are not rewritten). The persistent columns are the
proposal in docs/architecture/MULTI_TERMINAL_ATTRIBUTION.md (migration 0021, not implemented).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Final, Literal

Environment = Literal["paper", "demo", "real", "research", "lab"]
ExecutionSource = Literal[
    "ai_signal_paper",  # the AI Quant PAPER ledger (no broker order)
    "strategy_router",  # a strategy assignment on an MT5 gateway
    "ea",  # a TECHI EA on an MT5 terminal (portfolio, magic)
    "research_docker",  # the Docker research engine
    "research_native",  # a manual native MT5 Strategy Tester run
]
TerminalRole = Literal["ai_quant", "ea_scalping"]


@dataclass(frozen=True)
class Terminal:
    terminal_id: str
    role: TerminalRole
    label: str
    installed: bool  # a planned terminal is declared, never activated by code


#: The terminal registry. ``primary`` is the existing AI Quant MT5 gateway (``gateway_id`` default since 0012). ``installed``
#: opens a terminal for the order routes of ``terminals.resolve_route``; it does not say whether the terminal runs. The EA scalping
#: terminal runs since v03.7.x and stays closed to routes: that is an operator decision, never a correction of this text.
TERMINALS: Final[dict[str, Terminal]] = {
    "primary": Terminal("primary", "ai_quant", "AI Quant MT5 gateway", installed=True),
    "ea-scalping": Terminal(
        "ea-scalping", "ea_scalping", "EA scalping MT5 terminal (planned)", installed=False
    ),
}

FIELDS: Final = ("terminal_id", "broker_server", "account_id", "account_login_masked", "strategy_id",
                 "strategy_version", "execution_source", "magic", "environment", "portfolio_id")  # fmt: skip


@dataclass(frozen=True)
class Attribution:
    execution_source: ExecutionSource
    environment: Environment | None = None
    terminal_id: str | None = None
    broker_server: str | None = None
    account_id: str | None = None
    account_login_masked: str | None = None
    strategy_id: str | None = None
    strategy_version: str | None = None
    magic: int | None = None
    portfolio_id: str | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if self.terminal_id is not None and self.terminal_id not in TERMINALS:
            raise ValueError(f"unknown terminal {self.terminal_id!r}")
        if self.environment == "real":
            raise ValueError("REAL attribution is not supported: REAL trading is prohibited")

    @property
    def missing(self) -> list[str]:
        return [name for name in FIELDS if getattr(self, name) is None]

    def view(self) -> dict[str, Any]:
        return {**asdict(self), "notes": list(self.notes), "missing": self.missing}


def mask_login(login: str | int | None) -> str | None:
    """The one masking of the platform (``redaction.mask_login``): identities compare exactly."""
    from maq_api.redaction import mask_login as canonical

    return canonical(login)


# ---------------------------------------------------------------------------- resolvers over existing rows
def of_research_evidence(row: Any) -> Attribution:
    """Sealed evidence names its strategy version and (native) package; it never names an account: left unknown."""
    native = row.source == "mt5_native_tester"
    return Attribution(
        execution_source="research_native" if native else "research_docker", environment="research",
        strategy_version=row.strategy_version,
        notes=("native tester run on the operator's machine: terminal and account are not part of the evidence",)
        if native else ("Docker research engine: no terminal, no account",),
    )  # fmt: skip


def of_signal_paper(row: Any) -> Attribution:
    """The AI Quant PAPER ledger: a simulated trade, no terminal order and no broker account."""
    return Attribution(execution_source="ai_signal_paper", environment="paper",
                       notes=(f"paper engine {getattr(row, 'engine', None) or 'unknown'}",))  # fmt: skip


def of_strategy_assignment(row: Any) -> Attribution:
    """A strategy assignment names its gateway (terminal) and version; the account is the gateway's, not recorded."""
    return Attribution(execution_source="strategy_router", terminal_id=row.gateway_id,
                       strategy_version=row.strategy_version_id)  # fmt: skip


def of_ea_trade(row: Any, *, environment: Environment | None = None) -> Attribution:
    """An EA trade names its portfolio and version; the magic number only when the EA recorded it in ``raw``."""
    raw = row.raw if isinstance(getattr(row, "raw", None), dict) else {}
    magic = raw.get("magic")
    return Attribution(execution_source="ea", environment=environment, portfolio_id=row.portfolio_id,
                       strategy_version=row.version_id, magic=int(magic) if isinstance(magic, int) else None)  # fmt: skip


def of_broker_account(row: Any, *, terminal_id: str | None = None) -> Attribution:
    """The account side of an attribution (no strategy): server, masked login, environment from ``account_kind``."""
    kind = getattr(row, "account_kind", None)
    environment: Environment | None = (
        "demo" if kind == "demo" else None
    )  # real is never attributed (prohibited)
    return Attribution(execution_source="strategy_router", environment=environment, terminal_id=terminal_id,
                       broker_server=row.server, account_id=row.id, account_login_masked=mask_login(row.login))  # fmt: skip
