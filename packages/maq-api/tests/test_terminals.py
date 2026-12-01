"""Multi-terminal foundations: fail-closed identity verification, explicit routing and the read-only view."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from maq_api import attribution, terminals
from maq_api.terminals import Binding, IdentityCheck, RouteRequest, RoutingRefused

BOUND = Binding("primary", "acc-1", "ICMarketsSC-Demo", "*****361", "demo")
VERIFIED = {"primary": IdentityCheck("verified", "ok")}


def check(**kw: Any) -> str:
    args = {"installed": True, "connected": True, "observed_server": "ICMarketsSC-Demo",
            "observed_login_masked": "*****361", "observed_kind": "demo", **kw}  # fmt: skip
    expected = kw.pop("expected", BOUND) if "expected" in kw else BOUND
    args.pop("expected", None)
    return terminals.verify_identity(expected, **args).status


def test_identity_is_verified_only_for_the_live_bound_demo_account() -> None:
    assert check() == "verified"
    assert check(connected=False) == "unobserved"
    assert check(observed_server=None) == "unobserved"
    assert check(observed_login_masked=None) == "unobserved"
    assert check(observed_server="ICMarketsSC-Demo02") == "mismatch"
    assert check(observed_login_masked="*****999") == "mismatch"
    assert check(observed_kind="real") == "rejected"
    assert check(installed=False) == "not_installed"
    assert check(expected=None) == "unbound"


def route(**kw: Any) -> attribution.Attribution:
    request = RouteRequest(
        **{"execution_source": "strategy_router", "strategy_version": "v" * 64, **kw}
    )
    return terminals.resolve_route(request, bindings={"primary": BOUND}, identities=VERIFIED)


def test_a_route_carries_the_full_attribution() -> None:
    r = route(magic=None, strategy_id="S01")
    assert (r.terminal_id, r.account_id, r.broker_server, r.account_login_masked) == (
        "primary",
        "acc-1",
        "ICMarketsSC-Demo",
        "*****361",
    )
    assert r.environment == "demo" and r.strategy_version == "v" * 64


@pytest.mark.parametrize(
    ("kw", "code"),
    [
        ({"environment": "real"}, "real_prohibited"),
        ({"terminal_id": "nope"}, "unknown_terminal"),
        ({"terminal_id": "ea-scalping"}, "terminal_not_installed"),
        ({"account_id": "acc-2"}, "cross_account_refused"),
        ({"execution_source": "ea", "magic": None}, "magic_required"),
        ({"strategy_version": None}, "strategy_version_required"),
    ],
)
def test_routes_fail_closed(kw: dict[str, Any], code: str) -> None:
    with pytest.raises(RoutingRefused) as error:
        route(**kw)
    assert error.value.code == code


def test_an_unverified_identity_or_a_missing_binding_never_routes() -> None:
    request = RouteRequest(execution_source="strategy_router", strategy_version="v" * 64)
    for identities, bindings, code in (
        ({"primary": IdentityCheck("mismatch", "x")}, {"primary": BOUND}, "identity_unverified"),
        ({}, {"primary": BOUND}, "identity_unverified"),
        (VERIFIED, {"primary": None}, "terminal_unbound"),
    ):
        with pytest.raises(RoutingRefused) as error:
            terminals.resolve_route(request, bindings=bindings, identities=identities)
        assert error.value.code == code


def test_no_implicit_route_once_two_terminals_are_installed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    two = {
        **attribution.TERMINALS,
        "ea-scalping": attribution.Terminal("ea-scalping", "ea_scalping", "EA", installed=True),
    }
    monkeypatch.setattr(terminals, "TERMINALS", two)
    with pytest.raises(RoutingRefused) as error:
        route()
    assert error.value.code == "explicit_terminal_required"
    assert route(terminal_id="primary").terminal_id == "primary"


def snapshot(**kw: Any) -> Any:
    position = SimpleNamespace(symbol="XAUUSD", side=SimpleNamespace(value="buy"), volume=0.1, profit=12.0, swap=0.0,
                               commission=-0.35, magic=75000101)  # fmt: skip
    base = {"state": SimpleNamespace(value="connected"), "checked_at": datetime(2026, 12, 1, tzinfo=UTC),
            "last_ok_at": datetime(2026, 12, 1, tzinfo=UTC), "latency_ms": 12.0, "positions": [position],
            "identity": SimpleNamespace(server="ICMarketsSC-Demo", login_masked="*****361", account_kind="demo")}  # fmt: skip
    return SimpleNamespace(**{**base, **kw})


def test_the_view_shows_identity_health_and_exposure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(terminals, "binding", lambda s, t: BOUND if t == "primary" else None)
    monkeypatch.setattr(terminals, "legacy_active_account", lambda s: None)
    monkeypatch.setattr(terminals, "registry", lambda s: [
        {"terminal_id": "primary", "role": "ai_quant", "label": "AI Quant MT5 gateway", "installed": True,
         "environment": "demo", "broker_name": None, "broker_server": None, "registered": True},
        {"terminal_id": "ea-scalping", "role": "ea_scalping", "label": "EA", "installed": False,
         "environment": "demo", "broker_name": None, "broker_server": None, "registered": False}])  # fmt: skip
    live = datetime(2026, 12, 1, 0, 0, 30, tzinfo=UTC)
    data = terminals.view(None, snapshot(), now=live)  # type: ignore[arg-type]
    primary, ea = data["terminals"]
    assert primary["identity"]["status"] == "verified" and primary["exposure"]["magics"] == [
        75000101
    ]
    assert primary["exposure"]["by_symbol"]["XAUUSD"] == {
        "long": 0.1,
        "short": 0.0,
        "floating": 11.65,
    }
    assert ea["identity"]["status"] == "not_installed" and ea["exposure"] is None
    assert data["central_exposure"] == {
        "complete": True,
        "by_symbol": {"XAUUSD": {"long": 0.1, "short": 0.0, "floating": 11.65}},
    }
    assert data["routing"]["implicit_route"] == "primary"
    mismatch = terminals.view(
        None,
        snapshot(
            identity=SimpleNamespace(server="Other", login_masked="*****361", account_kind="demo")
        ),
        now=live,
    )  # type: ignore[arg-type]
    assert (
        mismatch["terminals"][0]["exposure"] is None
        and mismatch["central_exposure"]["complete"] is False
    )
    assert mismatch["routing"]["implicit_refusal"] == "identity_unverified"
    # MT-5: the same live account with a heartbeat older than its limit is stale, never verified
    stale = terminals.view(None, snapshot(), now=datetime(2026, 12, 1, 0, 5, tzinfo=UTC))  # type: ignore[arg-type]
    assert stale["terminals"][0]["identity"]["status"] == "stale"
    assert (
        stale["terminals"][0]["monitor"]["state"] == "stale"
        and stale["terminals"][0]["exposure"] is None
    )
    assert stale["routing"]["implicit_refusal"] == "identity_unverified"


def test_the_endpoint_is_read_only_and_fails_closed_without_a_live_terminal(client: Any) -> None:
    data = client.get("/api/v1/terminals").json()
    assert [t["terminal_id"] for t in data["terminals"]] == ["primary", "ea-scalping"]
    assert data["routing"]["implicit_route"] is None and data["routing"]["implicit_refusal"] in {
        "terminal_unbound",
        "identity_unverified",
    }
    assert "read only" in data["execution"]
    assert client.post("/api/v1/terminals", json={}).status_code in {403, 405}
