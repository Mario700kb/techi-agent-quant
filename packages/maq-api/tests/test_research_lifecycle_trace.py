"""Priority G: the read-only lifecycle trace per strategy version (synthetic campaign fixtures)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.research import lifecycle_trace, qualification

from . import test_research_campaigns as rc
from .test_research_campaigns import _ctx, _drive, _start, lab  # noqa: F401  (fixture)


def _versions(client: TestClient, key: str) -> list[str]:
    with _ctx(client).database.session() as db:
        return list(rc.campaigns.latest(db, key)[1]["outcome"]["evaluations"])


def test_trace_of_a_passing_version(client: TestClient, lab: dict[str, Any],  # noqa: F811
                                    monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setattr(qualification, "gates", lambda r: {"G1": "pass", "G2": "pass", "G3": "pass", "G5": "pass"})
    key = _start(client, lab)
    _drive(client, lab, key)
    version = _versions(client, key)[0]
    with _ctx(client).database.session() as db:
        t = lifecycle_trace.trace(db, version)
    assert t["format"] == lifecycle_trace.FORMAT and t["read_only"] and t["promotes"] is False
    assert [s["id"] for s in t["steps"]] == list(lifecycle_trace.STEPS)
    assert t["by_step"]["development"] == "done" and t["by_step"]["robustness"] == "done"
    assert t["by_step"]["candidate"] == "done" and t["by_step"]["demo"] != "done"
    assert "formal qualification not run" in t["next_required_action"]
    assert t["native"]["native_execution_claimed"] is False


def test_failed_version_and_unknown_version(client: TestClient, lab: dict[str, Any],  # noqa: F811
                                            monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setattr(qualification, "gates", lambda r: {"G1": "fail", "G2": "pass", "G3": "pass", "G5": "pass"})
    key = _start(client, lab)
    _drive(client, lab, key)
    version = _versions(client, key)[0]
    with _ctx(client).database.session() as db:
        t = lifecycle_trace.trace(db, version)
        assert t["by_step"]["development"] == "failed" and t["next_required_action"].startswith("none")
        u = lifecycle_trace.trace(db, "f" * 64)
    assert u["by_step"]["campaign"] == "unavailable" and u["native"] is None
    assert u["next_required_action"].startswith("operator: add the version")
