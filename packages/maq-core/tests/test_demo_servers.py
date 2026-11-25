"""v03.4.8 F-04: the explicit DEMO trade server allowlist (exact names, fail closed)."""

from __future__ import annotations

import pytest

from maq_core.demo_servers import (
    DEFAULT_DEMO_SERVERS,
    DemoServerError,
    demo_servers_from_env,
    is_allowed,
    parse_demo_servers,
)


def test_the_default_is_the_two_demo_servers_in_use() -> None:
    assert frozenset({"MetaQuotes-Demo", "ICMarketsSC-Demo"}) == DEFAULT_DEMO_SERVERS
    assert demo_servers_from_env({}) == DEFAULT_DEMO_SERVERS
    assert parse_demo_servers(None) == DEFAULT_DEMO_SERVERS


def test_a_configured_list_replaces_the_default() -> None:
    env = {"MAQ_MT5_DEMO_SERVERS": " MetaQuotes-Demo , ICMarketsSC-Demo02 "}
    assert demo_servers_from_env(env) == frozenset({"MetaQuotes-Demo", "ICMarketsSC-Demo02"})


@pytest.mark.parametrize("value", ["", " ", ",", "Meta*", "-Demo*", "a" * 200, "x;y"])
def test_an_unusable_value_is_refused_never_widened(value: str) -> None:
    with pytest.raises(DemoServerError, match="MAQ_MT5_DEMO_SERVERS"):
        demo_servers_from_env({"MAQ_MT5_DEMO_SERVERS": value})


@pytest.mark.parametrize(
    "server",
    ["ICMarketsSC-MT5-3", "ICMarketsSC-Live-Demo", "metaquotes-demo", "MetaQuotes-Demo ",
     "Evil-Demo", "", None],
)  # fmt: skip
def test_membership_is_exact_never_a_suffix_or_case_rule(server: str | None) -> None:
    assert not is_allowed(server, DEFAULT_DEMO_SERVERS)


def test_the_allowed_servers_match() -> None:
    assert is_allowed("MetaQuotes-Demo", DEFAULT_DEMO_SERVERS)
    assert is_allowed("ICMarketsSC-Demo", DEFAULT_DEMO_SERVERS)
