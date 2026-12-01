"""Execution attribution contract: existing identifiers only, unknown stays unknown, REAL never attributed."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from maq_api import attribution as a


def test_the_registry_declares_the_ai_quant_gateway_and_a_planned_ea_terminal() -> None:
    assert a.TERMINALS["primary"].installed and a.TERMINALS["primary"].role == "ai_quant"
    assert (
        a.TERMINALS["ea-scalping"].installed is False
    )  # declared for attribution, never activated by code


def test_unknown_fields_stay_none_and_are_listed() -> None:
    native = a.of_research_evidence(
        SimpleNamespace(source="mt5_native_tester", strategy_version="5" * 64)
    )
    assert native.execution_source == "research_native" and native.environment == "research"
    assert native.account_id is None and native.terminal_id is None and native.magic is None
    assert {"terminal_id", "account_id", "magic", "portfolio_id"} <= set(native.missing)
    assert native.view()["missing"] == native.missing


def test_existing_rows_resolve_to_their_recorded_identifiers() -> None:
    assignment = a.of_strategy_assignment(
        SimpleNamespace(gateway_id="primary", strategy_version_id="v" * 64)
    )
    assert assignment.terminal_id == "primary" and assignment.strategy_version == "v" * 64
    trade = a.of_ea_trade(
        SimpleNamespace(portfolio_id="pf1", version_id="v" * 64, raw={"magic": 75000101})
    )
    assert trade.portfolio_id == "pf1" and trade.magic == 75000101 and trade.environment is None
    assert a.of_ea_trade(SimpleNamespace(portfolio_id="pf1", version_id=None, raw={})).magic is None
    paper = a.of_signal_paper(SimpleNamespace(engine="signal_paper_v1"))
    assert paper.environment == "paper" and paper.terminal_id is None
    account = a.of_broker_account(
        SimpleNamespace(id="acc1", server="ICMarketsSC-Demo", login="12345361", account_kind="demo")
    )
    assert account.environment == "demo" and account.account_login_masked == "*****361"
    real = a.of_broker_account(
        SimpleNamespace(id="acc2", server="X-Live", login="1", account_kind="real")
    )
    assert real.environment is None  # never attributed as REAL


def test_unknown_terminals_and_real_are_refused() -> None:
    with pytest.raises(ValueError, match="unknown terminal"):
        a.Attribution(execution_source="ea", terminal_id="nope")
    with pytest.raises(ValueError, match="prohibited"):
        a.Attribution(execution_source="ea", environment="real")
