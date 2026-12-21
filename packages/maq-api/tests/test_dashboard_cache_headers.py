"""P1 component deployment: cache headers of the served dashboard and a release switch without an API restart."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maq_api.app import (
    _SECURITY_HEADERS,
    DASHBOARD_IMMUTABLE,
    DASHBOARD_REVALIDATE,
    _serve_dashboard,
)

ASSET = "assets/index-AbC123xy.js"


def release(root: Path, name: str, marker: str) -> Path:
    directory = root / "releases" / name
    (directory / "assets").mkdir(parents=True)
    (directory / "index.html").write_text(f"<!doctype html><title>{marker}</title>")
    (directory / ASSET.replace("AbC123xy", marker)).write_text(f"console.log('{marker}')")
    (directory / "sw.js").write_text("self.addEventListener('fetch', () => {});")
    return directory


def test_index_and_spa_fallback_revalidate_and_hashed_assets_are_immutable(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    dist = release(tmp_path, "a", "AbC123xy")
    client = make_client(static_dir=dist)
    for path in ("/", "/index.html", "/research", "/strategies/abc"):
        response = client.get(path)
        assert response.status_code == 200 and "AbC123xy" in response.text, path
        assert response.headers["cache-control"] == DASHBOARD_REVALIDATE == "no-cache", path
    asset = client.get(f"/{ASSET}")
    assert asset.headers["cache-control"] == DASHBOARD_IMMUTABLE == "public, max-age=31536000, immutable"
    # un-hashed files at the root (the service worker, the manifest, icons) are revalidated, never immutable
    assert client.get("/sw.js").headers["cache-control"] == "no-cache"
    # a missing asset falls back to index.html: revalidated, never cached for a year
    assert client.get("/assets/gone-123.js").headers["cache-control"] == "no-cache"
    assert client.head(f"/{ASSET}").headers["cache-control"] == DASHBOARD_IMMUTABLE


def test_security_headers_csp_and_api_no_store_are_unchanged(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> None:
    client = make_client(static_dir=release(tmp_path, "a", "AbC123xy"))
    for path in ("/", f"/{ASSET}", "/sw.js"):
        headers = client.get(path).headers
        for name, value in _SECURITY_HEADERS.items():
            assert headers[name] == value, (path, name)
    assert client.get("/api/v1/health").headers["cache-control"] == "no-store"
    assert client.get("/api/v1/nothing").headers["cache-control"] == "no-store"


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_a_switched_symlink_is_served_at_once_and_traversal_stays_closed(tmp_path: Path) -> None:
    """techi-deploy dashboard renames the `dist` symlink to another release: the next request serves it."""
    release(tmp_path, "a", "AAAAAAAA")
    release(tmp_path, "b", "BBBBBBBB")
    (tmp_path / "secret.txt").write_text("do not serve")
    dist = tmp_path / "dist"
    dist.symlink_to("releases/a")
    app = FastAPI()
    _serve_dashboard(app, dist)
    client = TestClient(app)
    assert "AAAAAAAA" in client.get("/").text
    tmp = tmp_path / "dist.tmp"
    tmp.symlink_to("releases/b")
    os.replace(tmp, dist)  # the atomic switch of techi-deploy dashboard
    assert "BBBBBBBB" in client.get("/").text
    assert client.get("/assets/index-BBBBBBBB.js").status_code == 200
    for path in ("/../../secret.txt", "/%2e%2e/%2e%2e/secret.txt", "/../a/index.html"):
        assert "do not serve" not in client.get(path).text
        assert "AAAAAAAA" not in client.get(path).text  # never a file outside the current release
