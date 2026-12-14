"""P1-07: the campaign list's optional pagination, ETag / If-None-Match and the creation form's configuration route
(GET /research/campaigns/config); the default response stays byte for byte the earlier one. Also the change stream's
additive ``domains`` field and HEAD on the dashboard's SPA paths."""

# ruff: noqa: F811 (the imported lab fixture is a test parameter)
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from maq_api.research import campaigns

from .test_research_campaigns import _body, _ctx, lab  # noqa: F401 (the lab fixture)

LIST = "/api/v1/research/campaigns"
CONFIG_KEYS = (
    "preset",
    "defaults",
    "generation",
    "limits_max",
    "styles",
    "statuses",
    "actions",
    "lifecycle_policy",
)


def _earlier_body(client: TestClient) -> bytes:
    """The list exactly as the handler built it before P1-07 (same functions, same key order, same renderer)."""
    from maq_api.factory import research_lab
    from maq_api.research import lifecycle_policy, qualification, styles
    from maq_api.routes.research import _ApiStore, validation_availability

    ctx = _ctx(client)
    with ctx.database.session() as db:
        index = _ApiStore(ctx.settings.research_store_dir).index()
        available, reason = campaigns.generation_status()
        templates = campaigns.ai_templates(db)
        content = jsonable_encoder({
            "campaigns": campaigns.listing(db), "preset": campaigns.b3_preset(index),
            "defaults": campaigns.resolved_defaults(index),
            "generation": {"available": available, "reason": reason, "models": research_lab.research_models(),
                           "templates": templates},
            "limits_max": campaigns.HARD_LIMITS, "styles": styles.availability(db, templates=templates, index=index),
            "trial_accounting": campaigns.trial_view(db),
            # SF2 closure (additive): independent validation availability, right after the trial accounting
            "validation": validation_availability(), "exploratory_label": qualification.EXPLORATORY_LABEL,
            "statuses": list(campaigns.STATUSES), "actions": list(campaigns.ACTIONS),
            "lifecycle_policy": lifecycle_policy.policy()})  # fmt: skip
    return bytes(JSONResponse(content).body)


def _make(client: TestClient, lab: dict[str, Any], n: int) -> list[str]:
    keys = []
    with _ctx(client).database.session() as db:
        for i in range(n):
            keys.append(
                str(campaigns.create(db, lab["actor"], _body(lab, name=f"campaign {i}"))["key"])
            )
    return keys


def test_default_list_is_byte_identical_and_carries_an_etag(
    client: TestClient, lab: dict[str, Any]
) -> None:
    _make(client, lab, 3)
    response = client.get(LIST)
    assert response.status_code == 200
    assert response.content == _earlier_body(client)
    assert "next_cursor" not in response.json()
    etag = response.headers["etag"]
    assert etag.startswith('"') and response.headers["cache-control"] == "no-store"
    again = client.get(LIST, headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.content == b"" and again.headers["etag"] == etag
    assert client.get(LIST, headers={"If-None-Match": f'"other", W/{etag}'}).status_code == 304
    assert client.get(LIST, headers={"If-None-Match": '"other"'}).status_code == 200
    _make(client, lab, 1)  # a change gives another tag
    assert client.get(LIST, headers={"If-None-Match": etag}).status_code == 200


def test_pagination_walks_every_campaign_once_newest_first(
    client: TestClient, lab: dict[str, Any]
) -> None:
    keys = _make(client, lab, 5)
    seen: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 2, "include_config": "false"}
        if cursor:
            params["cursor"] = cursor
        page = client.get(LIST, params=params).json()
        assert not set(CONFIG_KEYS) & set(page)  # the static parts are left out on request
        assert page["trial_accounting"]["binding"] == "N_sel" and page["exploratory_label"]
        seen += [c["key"] for c in page["campaigns"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == sorted(keys, reverse=True)
    full = client.get(LIST, params={"limit": 200}).json()
    assert full["next_cursor"] is None and set(CONFIG_KEYS) <= set(full)
    assert client.get(LIST, params={"limit": 0}).status_code == 422
    assert client.get(LIST, params={"cursor": "x'; drop"}).status_code == 422


def test_config_route_serves_the_list_static_parts(client: TestClient, lab: dict[str, Any]) -> None:
    _make(client, lab, 2)
    listing = client.get(LIST).json()
    response = client.get(f"{LIST}/config")
    assert response.status_code == 200
    config = response.json()
    assert list(config) == [*CONFIG_KEYS, "market_intelligence"]  # MI: the config route only (list bytes unchanged)
    assert all(config[k] == listing[k] for k in CONFIG_KEYS)
    assert "market_intelligence" not in listing
    assert (
        client.get(
            f"{LIST}/config", headers={"If-None-Match": response.headers["etag"]}
        ).status_code
        == 304
    )
    assert client.get(f"{LIST}/rc-9999").status_code == 404  # the detail route is unaffected


def test_response_sizes(client: TestClient, lab: dict[str, Any]) -> None:
    """Measured bytes (printed with -s; P1-07 report): the list without its configuration and one page are smaller."""
    _make(client, lab, 12)
    full = len(client.get(LIST).content)
    without = len(client.get(LIST, params={"include_config": "false"}).content)
    page = len(client.get(LIST, params={"limit": 5, "include_config": "false"}).content)
    config = len(client.get(f"{LIST}/config").content)
    print(json.dumps({"campaigns": 12, "list_default": full, "list_without_config": without,
                      "page_of_5_without_config": page, "config": config, "not_modified": 0}))  # fmt: skip
    assert page < without < full
    # the configuration travels once: the list's embedded configuration is exactly the config route's keys except the
    # config-route-only market_intelligence view (structural check: robust to payload growth, unlike a byte margin)
    listed, cfg = client.get(LIST).json(), client.get(f"{LIST}/config").json()
    embedded = {k: v for k, v in listed.items() if k in cfg}
    assert "market_intelligence" in cfg and "market_intelligence" not in listed
    assert embedded == {k: v for k, v in cfg.items() if k != "market_intelligence"}
    assert "market_intelligence" not in client.get(LIST, params={"include_config": "false"}).json()


# ---------------------------------------------------------------------------- the change stream's domains
def _tick(client: TestClient, since: int | None = None) -> dict[str, Any]:
    params: dict[str, Any] = {"once": "true"}
    if since is not None:
        params["since"] = since
    with client.stream("GET", "/api/v1/stream", params=params) as response:
        text = "".join(response.iter_text())
    return json.loads(text.split("data: ", 1)[1])


def test_stream_names_the_changed_domains(client: TestClient) -> None:
    ctx = _ctx(client)
    first = _tick(client)
    assert first["domains"] == ["*"]  # no earlier tick: everything
    start = first["version"]
    assert _tick(client, since=start)["domains"] == []
    ok = client.put("/api/v1/settings/preferences", json={"refresh_seconds": 30})
    assert ok.status_code == 200
    assert _tick(client, since=start)["domains"] == ["settings"]
    ctx.bump("research")
    tick = _tick(client, since=start)
    assert tick["domains"] == ["research", "settings"] and tick["changed"] is True
    ctx.bump()  # outside a request (ingest, PAPER evaluation, schedule): everything
    assert _tick(client, since=start)["domains"] == ["*"]
    later = _tick(client)["version"]
    ctx.bump("factory")
    assert _tick(client, since=later)["domains"] == ["factory"]
    for _ in range(300):  # the history no longer covers the gap: everything
        ctx.bump("research")
    assert _tick(client, since=later)["domains"] == ["*"]
    # a version this process never had (a client from before a restart): an unknown gap, everything
    assert ctx.changed_domains(ctx.change_counter + 5) == ["*"]
    assert _tick(client, since=ctx.change_counter + 5)["domains"] == ["*"]
    assert ctx.changed_domains(ctx.change_counter) == []


# ---------------------------------------------------------------------------- HEAD on the SPA paths
@pytest.fixture
def spa(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    from fastapi import FastAPI

    from maq_api.app import _serve_dashboard

    (tmp_path / "index.html").write_text("<!doctype html><title>t</title>")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    app = FastAPI()
    _serve_dashboard(app, tmp_path)
    return TestClient(app)


def test_spa_answers_head_like_get_without_a_body(spa: TestClient) -> None:
    for path in ("/", "/strategies/abc", "/assets/app.js"):
        get = spa.get(path)
        head = spa.head(path)
        assert get.status_code == 200 and head.status_code == 200, path
        assert (
            head.content == b"" and head.headers["content-type"] == get.headers["content-type"]
        ), path
        assert head.headers["content-length"] == get.headers["content-length"], path
    assert spa.get("/api/v1/nothing").status_code == 404
    assert (
        spa.head("/api/v1/nothing").status_code == 405
    )  # API paths keep their earlier answer to HEAD


def test_head_on_api_routes_stays_405_with_the_dashboard_served(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    (tmp_path / "index.html").write_text("<!doctype html><title>t</title>")
    client = make_client(static_dir=tmp_path)
    assert client.get("/api/v1/health").status_code == 200
    head = client.head("/api/v1/health")
    assert head.status_code == 405 and head.headers["allow"] == "GET"
    assert client.head("/api/v1/no-such-route").status_code == 405
    assert client.head("/").status_code == 200 and client.head("/strategies/x").status_code == 200
