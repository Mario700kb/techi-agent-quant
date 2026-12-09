"""F4 (wave 4): the operator actions inbox ``GET /api/v1/operator/actions`` (read only, derived on read)."""

from __future__ import annotations

import hashlib
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api import permissions
from maq_api.db.models import (
    ConfigVersion,
    EaAssignment,
    EaEvent,
    EaPortfolio,
    FactoryStrategyVersion,
    StrategyApprovalRequest,
    StrategyLifecycleEvent,
)
from maq_api.ea import lifecycle as ea_lifecycle
from maq_api.research import lifecycle_policy
from maq_api.services import operator_actions

ROUTE = "/api/v1/operator/actions"
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
V_PAPER, V_RUNNING, V_APPROVAL, V_XP = ("a" * 64, "b" * 64, "c" * 64, "d" * 64)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _campaign(db: Any, key: str, content: dict[str, Any], version: int = 1) -> None:
    body = {"name": key.upper(), "mode": "existing", "strategies": [], "events": [], **content}
    db.add(ConfigVersion(kind="research_campaign", doc_key=key, version=version, status="published", content=body,
                         content_sha256=_sha(f"{key}{version}"), created_at=NOW - timedelta(hours=1)))  # fmt: skip


AUTO = {"automatic": True, "policy": lifecycle_policy.FORMAT}


def _settled(*waiting: tuple[str, str]) -> dict[str, Any]:
    return {"at": "2026-12-09T10:00:00+00:00", "event": lifecycle_policy.SETTLED, "actor": lifecycle_policy.ACTOR,
            "final": True, "datasets": "x", "waiting": [{"step": s, "gate": g, "detail": f"{g} detail"}
                                                        for s, g in waiting]}  # fmt: skip


def _version(db: Any, vid: str, sid: str) -> None:
    db.add(FactoryStrategyVersion(id=vid, strategy_id=sid, version_label="0.1", status="registered",
                                  engine="agent_quant_mt5", instrument="XAUUSD", timeframe="M15", spec={},
                                  source_file=None))  # fmt: skip


def _lifecycle(db: Any, vid: str, to_state: str, n: int) -> None:
    db.add(StrategyLifecycleEvent(strategy_version_id=vid, action="mark_paper_eligible", from_state="qualification_passed",
                                  to_state=to_state, reason="test", actor=None, audit_event_id=None, details={},
                                  created_at=NOW, prev_hash=None if n == 0 else _sha(f"h{n - 1}"),
                                  row_hash=_sha(f"h{n}")))  # fmt: skip


def _portfolio(db: Any, pid: str, *actions: str) -> None:
    db.add(EaPortfolio(id=pid, name=pid.upper(), kind="qualified_paper", initial_capital=1000.0, currency="USD",
                       created_by=None))  # fmt: skip
    db.flush()
    for i, action in enumerate(actions):
        db.add(EaEvent(portfolio_id=pid, kind="control", action=action, outcome="delivered", seq=i + 1, reason="t",
                       valid_until=NOW + timedelta(days=30) if action == "start" else None,
                       created_at=NOW - timedelta(minutes=10 - i)))  # fmt: skip


@pytest.fixture
def loaded(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """One pending instance of every gate type."""
    monkeypatch.setitem(
        lifecycle_policy.GATES, "native_evidence", "operator runs the Windows package"
    )
    from maq_api.research import native

    monkeypatch.setattr(native, "accepted", lambda _s, v: {"accepted": False, "reason": "executor_not_accepted"},
                        raising=False)  # fmt: skip
    ea_lifecycle.set_provider(
        lambda _db, v: "qualified_paper_eligible" if v in (V_PAPER, V_RUNNING) else "registered"
    )
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        _campaign(db, "rc-0001", {"status": "draft"})
        _campaign(db, "rc-0002", {"status": "paused"})
        _campaign(
            db,
            "rc-0003",
            {
                "status": "completed",
                "lifecycle": AUTO,
                "events": [
                    _settled(
                        ("recovery", "operator_recovery"),
                        ("robustness_resumption", "dataset_admission"),
                        ("continuation", "operator_ai_budget"),
                        ("validation", "protected_validation"),
                    )
                ],
            },
        )
        # superseded by a continuation: its recorded waits are no longer the operator's
        _campaign(
            db,
            "rc-0004",
            {
                "status": "completed",
                "lifecycle": AUTO,
                "events": [_settled(("continuation", "operator_ai_budget"))],
            },
        )
        _campaign(db, "rc-0005", {"status": "running", "continuation": {"of": "rc-0004"}})
        # legacy (no automatic lifecycle), evaluation incomplete -> review; and an exploratory eligible version
        _campaign(
            db,
            "rc-0006",
            {
                "status": "completed",
                "outcome": {
                    "result": "INCONCLUSIVE",
                    "evaluation": "incomplete",
                    "candidates": [],
                    "rejected": [],
                    "incomplete": [],
                    "exploratory_paper": [{"strategy_version": V_XP, "eligible": True}],
                },
            },
        )
        _campaign(db, "rc-0007", {"status": "cancelled"})
        for vid, sid in (
            (V_PAPER, "SF-PAPER"),
            (V_RUNNING, "SF-RUNNING"),
            (V_APPROVAL, "SF-APPROVAL"),
        ):
            _version(db, vid, sid)
        db.flush()
        _lifecycle(db, V_PAPER, "qualified_paper_eligible", 0)
        _lifecycle(db, V_RUNNING, "qualified_paper_eligible", 1)
        db.add(StrategyApprovalRequest(strategy_version_id=V_APPROVAL, action="mark_paper_eligible",
                                       from_state="qualification_passed", to_state="qualified_paper_eligible",
                                       evidence={}, evidence_sha256="e" * 64, reason="test", requested_by=None,
                                       policy={}, audit_event_id=None, created_at=NOW))  # fmt: skip
        _portfolio(db, "ea-stop", "start", "emergency_stop")
        _portfolio(db, "ea-run", "start")
        _portfolio(db, "ea-busy", "start")
        db.add(EaAssignment(portfolio_id="ea-busy", strategy_version_id=V_RUNNING, mode="qualified_paper",
                            trading_mode="STRATEGY_ONLY", status="active", symbol="XAUUSD", risk_policy={},
                            sessions={}, costs={}, qualification="qualified", reason="t"))  # fmt: skip
    yield client
    ea_lifecycle.set_provider(None)


def _by(actions: list[dict[str, Any]], **match: Any) -> list[dict[str, Any]]:
    return [a for a in actions if all(a.get(k) == v for k, v in match.items())]


def test_the_route_is_classified_read_only_and_the_empty_install_is_empty(
    client: TestClient,
) -> None:
    assert permissions.permission_for("GET", ROUTE) == permissions.Permission.READ
    body = client.get(ROUTE).json()
    assert (
        body["format"] == operator_actions.FORMAT and body["actions"] == [] and body["count"] == 0
    )
    assert {g["id"] for g in body["gates"]} >= {*lifecycle_policy.GATES, "ea_control"}
    assert body["notice_msg"]["code"] == "operator_actions.notice"
    assert set(body["sources"].values()) <= {"ok", "unavailable"}


def test_every_gate_type_appears_once_with_a_deep_link(loaded: TestClient) -> None:
    body = loaded.get(ROUTE).json()
    actions = body["actions"]
    assert len({a["id"] for a in actions}) == len(actions)  # exactly once
    assert {a["gate"] for a in actions} == {
        "operator_start", "operator_recovery", "dataset_admission", "operator_ai_budget", "protected_validation",
        "promotion_approval", "trading_activation", "native_evidence", "ea_control"}  # fmt: skip
    assert all(a["link"].startswith("/") and a["title"] and a["title_msg"]["code"].startswith("operator_actions.")
               for a in actions)  # fmt: skip
    start = _by(actions, kind="campaign_start")[0]
    assert start["link"] == "/research?campaign=rc-0001" and start["target"] == {
        "type": "campaign",
        "id": "rc-0001",
        "label": "RC-0001",
    }
    assert _by(actions, kind="campaign_resume")[0]["target"]["id"] == "rc-0002"
    auto = _by(actions, target={"type": "campaign", "id": "rc-0003", "label": "RC-0003"})
    assert {a["gate"] for a in auto} == {"operator_recovery", "dataset_admission", "operator_ai_budget",
                                         "protected_validation"}  # fmt: skip
    assert _by(auto, gate="dataset_admission")[0]["performed_by"] == "host_command"
    assert _by(auto, gate="protected_validation")[0]["performed_by"] == "host_command"
    assert _by(auto, gate="operator_recovery")[0]["performed_by"] == "dashboard"
    # an optional continuation never blocks progress: listed as info, never in the badge count
    assert _by(auto, gate="operator_ai_budget")[0]["severity"] == "info"
    assert _by(auto, gate="operator_recovery")[0]["detail"] == "operator_recovery detail"
    assert not [
        a for a in actions if a["target"]["id"] in ("rc-0004", "rc-0005", "rc-0007")
    ]  # superseded / running
    review = _by(actions, kind="campaign_review")[0]
    assert review["target"]["id"] == "rc-0006" and review["severity"] == "info"  # legacy: optional
    approval = _by(actions, gate="promotion_approval")[0]
    assert approval["link"] == f"/strategies?tab=manager&version={V_APPROVAL}"
    assert approval["severity"] == "blocked" and approval["blocked_msg"]["code"].endswith(
        "promotion_disabled"
    )
    paper = _by(actions, kind="paper_enrolment")
    assert [a["target"]["id"] for a in paper] == [
        V_PAPER
    ]  # V_RUNNING has an active qualified_paper assignment
    xp = _by(actions, kind="exploratory_enrolment")[0]
    assert (
        xp["target"]["id"] == V_XP and xp["severity"] == "blocked"
    )  # EXPLORATORY_PAPER_RELEASED is False
    native = _by(actions, gate="native_evidence")
    assert {a["target"]["id"] for a in native} == {V_PAPER, V_RUNNING} and native[0][
        "detail"
    ] == "executor_not_accepted"
    stop = _by(actions, kind="ea_emergency_stopped")[0]
    assert (
        stop["severity"] == "critical"
        and stop["target"]["id"] == "ea-stop"
        and stop["link"] == "/control"
    )
    stale = {a["target"]["id"] for a in _by(actions, kind="ea_heartbeat_stale")}
    assert stale == {"ea-run", "ea-busy"}  # running without EA telemetry
    assert actions[0]["severity"] == "critical"  # ordered by severity
    assert body["blocked_count"] == 2 and body["optional_count"] == 2
    assert body["count"] == len(actions) - body["blocked_count"] - body["optional_count"]
    assert body["truncated"] is False and body["truncated_sources"] == []
    counts = {g["id"]: g["count"] for g in body["gates"]}
    optional = {g["id"]: g["optional"] for g in body["gates"]}
    assert counts["operator_ai_budget"] == 0 and optional["operator_ai_budget"] == 1
    assert (
        counts["promotion_approval"] == 0
        and counts["operator_start"] == 2
        and counts["ea_control"] == 3
    )


def test_no_gate_is_ever_actionable_without_reauth(loaded: TestClient) -> None:
    """The endpoint never executes anything, and every lifecycle-policy gate is resolved only behind a fresh
    re-authentication (or a host command). Only the risk-reducing EA heartbeat check is free of reauth."""
    actions = loaded.get(ROUTE).json()["actions"]
    assert actions and all(a["executable"] is False for a in actions)
    for a in actions:
        if a["gate"] in lifecycle_policy.GATES:
            assert a["reauth_required"] is True, a["id"]
    assert all(a["reauth_required"] is False for a in _by(actions, kind="ea_heartbeat_stale"))
    assert _by(actions, kind="ea_emergency_stopped")[0]["reauth_required"] is True


def test_promotion_enabled_makes_the_approval_actionable(loaded: TestClient) -> None:
    database = loaded.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        body = operator_actions.collect(db, ea_latest={}, promotion_enabled=True, now=NOW)
    approval = _by(body["actions"], gate="promotion_approval")[0]
    assert approval["severity"] == "action" and approval["blocked"] is None


def test_the_native_gate_is_consumed_generically(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delitem(lifecycle_policy.GATES, "native_evidence", raising=False)
    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        assert operator_actions.native_actions(db, {}) is None
    assert client.get(ROUTE).json()["sources"]["native_evidence"] == "unavailable"


def test_a_failing_source_never_hides_the_others(
    loaded: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(operator_actions, "ea_actions", boom)
    body = loaded.get(ROUTE).json()
    assert body["sources"]["ea_control"] == "error"
    assert _by(body["actions"], kind="campaign_start")


def test_the_get_writes_nothing(loaded: TestClient) -> None:
    database = loaded.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        before = db.query(ConfigVersion).count(), db.query(EaEvent).count()
    loaded.get(ROUTE)
    with database.session() as db:
        assert (db.query(ConfigVersion).count(), db.query(EaEvent).count()) == before


def test_latency_with_many_campaign_versions(
    client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    """Measured on the throw-away test database (SQLite): 300 campaigns x 20 versions each (6 000 rows); only the
    latest version of each is read, and only the waiting ones in full."""
    database = client.app.state.context.database  # type: ignore[attr-defined]
    big = {
        "events": [{"at": "2026-12-09T00:00:00+00:00", "event": "tick", "detail": "x" * 200}] * 50
    }
    with database.session() as db:
        for i in range(300):
            status = ("draft", "running", "completed", "paused", "cancelled")[i % 5]
            for v in range(1, 21):
                done = status == "completed" and v == 20
                extra = {"lifecycle": AUTO, "events": [*big["events"], _settled(
                    ("recovery", "operator_recovery"))]} if done else big  # fmt: skip
                _campaign(
                    db,
                    f"rc-{i:04d}",
                    {"status": status if v == 20 else "running", **extra},
                    version=v,
                )
    client.get(ROUTE)  # warm-up
    timings = []
    for _ in range(5):
        t0 = time.perf_counter()
        body = client.get(ROUTE).json()
        timings.append((time.perf_counter() - t0) * 1000)
    with capsys.disabled():
        print(
            f"\n[operator/actions latency] 6000 campaign versions: median {sorted(timings)[2]:.1f} ms, "
            f"max {max(timings):.1f} ms, actions {len(body['actions'])}"
        )
    assert len(_by(body["actions"], kind="campaign_start")) == 60
    assert len(_by(body["actions"], kind="campaign_recovery")) == 60
    assert sorted(timings)[2] < 2000


def test_a_legacy_factory_campaign_route_logs_a_coded_deprecation(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """F6a (soft): every call of a legacy factory campaign route is logged with its message code (here a refused
    call without reauth: the route still works and still refuses exactly as before)."""
    from maq_api.db.models import OperatorSession

    database = client.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        for row in db.query(OperatorSession):
            row.reauth_at = None
    with caplog.at_level("WARNING", logger="maq_api.routes.factory"):
        refused = client.post("/api/v1/factory/campaigns", json={"preregistration": {}})
    assert refused.status_code == 403 and refused.headers["Deprecation"] == "true"
    record = next(r for r in caplog.records if getattr(r, "event", None) == "factory_legacy_route")
    assert (
        record.code == "factory.legacy_route_deprecated"
        and record.route == "POST /factory/campaigns"
    )  # type: ignore[attr-defined]


def test_campaign_keys_sort_numerically_and_every_capped_source_reports_its_cut(
    loaded: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert sorted(["rc-9999", "rc-10000", "rc-0002"], key=operator_actions.key_order) == [
        "rc-0002", "rc-9999", "rc-10000"]  # fmt: skip
    database = loaded.app.state.context.database  # type: ignore[attr-defined]
    with database.session() as db:
        _campaign(db, "rc-9999", {"status": "draft"})
        _campaign(db, "rc-10000", {"status": "draft"})
    monkeypatch.setattr(operator_actions, "MAX_CAMPAIGN_KEYS", 1)
    monkeypatch.setattr(operator_actions, "MAX_ROWS", 1)
    body = loaded.get(ROUTE).json()
    starts = [a["target"]["id"] for a in _by(body["actions"], kind="campaign_start")]
    assert starts == ["rc-10000"]  # the newest key by number, not by string order
    assert body["truncated"] is True
    assert {"campaigns", "paper_versions", "native_versions", "ea_portfolios"} <= set(
        body["truncated_sources"]
    )
    assert "approvals" not in body["truncated_sources"]  # one pending request: not cut at 1
