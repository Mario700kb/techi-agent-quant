"""WP5: read-only Binance public market-data routes (PHASE_3_4_BINANCE_PLAN)."""

from __future__ import annotations

import time
from collections.abc import Callable

from fastapi.testclient import TestClient

from maq_markets.binance.testing import FakeBinance

from .test_api_security import api_routes

GATE = {"binance_enabled": True, "binance_reachability_passed": "2026-11-22"}


def live_fake() -> FakeBinance:
    return FakeBinance(lambda: int(time.time() * 1000))


def started(make_client: Callable[..., TestClient]) -> tuple[TestClient, FakeBinance]:
    fake = live_fake()
    client = make_client(binance_transport=fake.transport(), **GATE)
    feed = client.app.state.context.binance  # type: ignore[attr-defined]
    client.portal.call(feed.poll_once)  # type: ignore[union-attr]
    return client, fake


def test_with_the_feed_off_everything_says_unavailable(client: TestClient) -> None:
    rows = client.get("/api/v1/crypto/instruments").json()
    assert [r["symbol"] for r in rows] == ["BTCUSDT", "ETHUSDT"]
    assert all(r["bid"] is None and r["origin"] == "unavailable" for r in rows)
    assert rows[0]["freshness"]["state"] == "unavailable"
    bars = client.get("/api/v1/crypto/BTCUSDT/bars").json()
    assert (
        bars["available"] is False
        and bars["bars"] == []
        and "MAQ_BINANCE_ENABLED" in bars["detail"]
    )
    ticks = client.get("/api/v1/crypto/ticks").json()
    assert ticks["origin"] == "unavailable" and not any(t["available"] for t in ticks["ticks"])
    health = client.get("/api/v1/crypto/health").json()
    assert health["enabled"] is False and health["state"] == "not_configured"
    assert client.get("/api/v1/crypto/DOGEUSDT/bars").status_code == 404


def test_live_public_data_with_rules_freshness_and_candles(
    make_client: Callable[..., TestClient],
) -> None:
    client, fake = started(make_client)
    btc = client.get("/api/v1/crypto/instruments").json()[0]
    assert btc["status"] == "TRADING" and btc["tick_size"] == 0.01 and btc["min_notional"] == 5.0
    assert btc["freshness"]["state"] == "fresh" and btc["freshness"]["session"] == "always_open"
    assert btc["origin"] == "market" and btc["bid"] > 0 and btc["open_gaps"] == 0
    bars = client.get(
        "/api/v1/crypto/BTCUSDT/bars", params={"timeframe": "H1", "count": 120}
    ).json()
    assert bars["available"] and bars["origin"] == "market" and len(bars["bars"]) == 120
    assert bars["forming"] is not None and bars["forming"]["time"] > bars["bars"][-1]["time"]
    sent = len(fake.requests)
    client.get("/api/v1/crypto/BTCUSDT/bars", params={"timeframe": "H1", "count": 120})
    assert len(fake.requests) == sent  # the same series within 2 s comes from the cache
    ticks = client.get("/api/v1/crypto/ticks").json()
    assert {t["freshness"] for t in ticks["ticks"] if t["available"]} == {"fresh"}  # the chart shows nothing else as live
    assert ticks["origin"] == "market" and all(t["available"] for t in ticks["ticks"])
    health = client.get("/api/v1/crypto/health").json()
    assert health["state"] == "connected" and health["rate_limit"]["limit"] == 6000
    assert health["rate_limit"]["used_share"] < 0.05 and health["gate_passed_on"] == "2026-11-22"


def test_a_binance_refusal_is_explained_not_drawn(make_client: Callable[..., TestClient]) -> None:
    client, fake = started(make_client)
    fake.force(429, retry_after=90)
    bars = client.get("/api/v1/crypto/ETHUSDT/bars", params={"timeframe": "M5"}).json()
    assert bars["available"] is False and "429" in bars["detail"] and bars["bars"] == []


def test_only_get_routes_and_sign_in_required(make_client: Callable[..., TestClient]) -> None:
    anonymous = make_client(authenticated=False)
    for path in ("/api/v1/crypto/instruments", "/api/v1/crypto/ticks", "/api/v1/crypto/health",
                 "/api/v1/crypto/BTCUSDT/bars"):  # fmt: skip
        assert anonymous.get(path).status_code == 401
    crypto = [r for r in api_routes(anonymous) if r.path.startswith("/api/v1/crypto")]
    assert len(crypto) == 5 and all(
        r.methods <= {"GET", "HEAD"} for r in crypto
    )  # + strategy (phase 2)
