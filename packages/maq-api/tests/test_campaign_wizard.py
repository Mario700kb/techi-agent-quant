"""P2-02: the campaign creation wizard's server side (``POST /research/campaigns/validate``, auto allocation, the
compatible robustness default). A validation runs the one create path and never records anything."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from maq_api import permissions
from maq_api.app import ALLOWED_WRITE_ROUTES
from maq_api.db.models import ConfigAuditEvent, ConfigVersion
from maq_api.research import campaigns, styles
from maq_api.services import campaign_wizard
from maq_api.services import config_versions as cv

from .test_research_campaigns import _actor, _body, _ctx, lab  # noqa: F401

ROUTE = "/api/v1/research/campaigns/validate"


def _rows(client: TestClient) -> tuple[int, int]:
    with _ctx(client).database.session() as db:
        return (int(db.scalar(select(func.count()).select_from(ConfigVersion)) or 0),
                int(db.scalar(select(func.count()).select_from(ConfigAuditEvent)) or 0))  # fmt: skip


def _create_error(client: TestClient, actor: str, body: dict[str, Any]) -> dict[str, Any] | None:
    """What ``campaigns.create`` itself reports for ``body`` (rolled back)."""
    with _ctx(client).database.session() as db:
        try:
            campaigns.create(db, actor, body)
        except cv.VersionError as error:
            return error.body()
        finally:
            db.rollback()
    return None


def test_the_route_is_classified_and_csrf_protected_but_needs_no_reauth(client: TestClient) -> None:
    assert permissions.permission_for("POST", ROUTE) == permissions.Permission.CONFIGURE
    assert ("POST", ROUTE) in ALLOWED_WRITE_ROUTES
    forged = client.post(ROUTE, json={}, headers={"X-CSRF-Token": "forged"})
    assert forged.status_code == 403
    refused = client.post(ROUTE, json={"password": "x", "code": "123456"})
    assert refused.status_code == 422  # never takes a credential


def test_a_valid_body_is_valid_and_nothing_is_recorded(
    client: TestClient,
    lab: dict[str, Any],  # noqa: F811
) -> None:
    before = _rows(client)
    answer = client.post(ROUTE, json=_body(lab))
    assert answer.status_code == 200, answer.text
    out = answer.json()
    assert out["valid"] is True and out["problems"] == [] and out["records"] is False
    assert out["format"] == campaign_wizard.FORMAT and out["capacity"]["total"] == 0
    assert _rows(client) == before  # no config version, no audit row
    with _ctx(
        client
    ).database.session() as db:  # no key was reserved: the first real campaign is still rc-0001
        assert campaigns.create(db, lab["actor"], _body(lab))["key"] == "rc-0001"


@pytest.mark.parametrize("change", [
    {"limits": {"max_generated": 0, "max_iterations": 0, "max_backtests": 10_000, "max_duration_hours": 24,
                "max_ai_usd": 0.0}},
    {"limits": {"max_generated": 0, "max_iterations": 0, "max_backtests": 40, "max_duration_hours": 24,
                "max_ai_usd": 0.0, "initial_generated": 1}},
    {"limits": {"max_generated": 1, "max_iterations": 2, "max_backtests": 40, "max_duration_hours": 24,
                "max_ai_usd": 0.0, "initial_generated": 0}},
    {"robustness": {"enabled": True, "dataset": "f" * 64}},
    {"name": ""},
    {"strategies": []},
])  # fmt: skip
def test_the_problem_is_exactly_the_one_create_reports_and_nothing_is_recorded(
    client: TestClient,
    lab: dict[str, Any],  # noqa: F811
    change: dict[str, Any],
) -> None:
    body = _body(lab, **change)
    expected = _create_error(client, lab["actor"], body)
    before = _rows(client)
    out = client.post(ROUTE, json=body).json()
    assert _rows(client) == before
    if out["problems"] and out["problems"][0]["error"] == "invalid_request":
        return  # the create route's request model refuses it before create runs (e.g. an empty name), as create does
    if (
        expected is None
    ):  # create accepts it (an unregistered robustness dataset is refused later, at planning)
        assert out["valid"] is True and out["problems"] == []
        return
    assert out["valid"] is False and out["problems"][0] == expected
    assert all(
        c["message"] not in expected["message"] for c in out["checks"]
    )  # never the same reason twice


def test_a_malformed_body_reports_the_request_problems(client: TestClient) -> None:
    out = client.post(ROUTE, json={"name": "x", "mode": "nonsense"}).json()
    assert out["valid"] is False and {p["error"] for p in out["problems"]} == {"invalid_request"}
    assert any(p["field"] == "mode" for p in out["problems"])


def test_the_robustness_suggestion_is_a_compatible_registered_dataset(
    client: TestClient,
    lab: dict[str, Any],  # noqa: F811
) -> None:
    out = client.post(ROUTE, json=_body(lab)).json()["suggestions"]["robustness"]
    assert (
        out["dataset"]["sha256"] == lab["rob"]
    )  # the only compatible D dataset besides the development one
    assert out["current_compatible"] is True
    assert all(o["sha256"] != lab["dev"] for o in out["options"])  # never the development dataset


def test_an_mt5_export_is_preferred_over_a_third_party_feed() -> None:
    offered = [{"key": "a-histdata", "source_kind": "third_party"}, {"key": "z-icmarkets", "source_kind": "mt5_export"},
               {"key": "b-histdata", "source_kind": "third_party"}]  # fmt: skip
    assert [d["key"] for d in campaign_wizard.rank_robustness(offered)] == [
        "z-icmarkets",
        "a-histdata",
        "b-histdata",
    ]


def _style_timeframes() -> list[tuple[str, str]]:
    return [(s, tf) for s, p in styles.PROFILES.items() for tf in p["timeframes"]]


@pytest.mark.parametrize(("style", "timeframe"), _style_timeframes())
def test_auto_allocation_is_valid_for_every_style_timeframe_size_and_mode(
    style: str, timeframe: str
) -> None:
    """The allocation depends on size, rounds and mode only; every combination the form allows passes the creation
    rules (round capacity, the allocation validation, Hybrid exploration room)."""
    assert timeframe in styles.PROFILES[style]["timeframes"]
    for hybrid in (False, True):
        for total in range(1, int(campaigns.HARD_LIMITS["max_generated"]) + 1):
            for rounds in range(0, int(campaigns.HARD_LIMITS["max_iterations"]) + 1):
                out = campaign_wizard.auto_allocation(total, rounds, hybrid=hybrid)
                limits = {
                    **out["limits"],
                    "max_backtests": 40,
                    "max_duration_hours": 24,
                    "max_ai_usd": 1.0,
                }
                assert out["valid"], (hybrid, total, rounds, out)
                assert campaigns.round_capacity_problem(limits, "generate") is None
                campaigns._validate_allocation("generate", limits)  # raises on a refusal
                assert (
                    1
                    <= limits["initial_generated"]
                    <= limits["max_generated"]
                    <= campaigns.HARD_LIMITS["max_generated"]
                )
                if hybrid:
                    assert campaigns.hybrid_capacity(limits, "generate") >= 1


def test_the_hybrid_defaults_are_valid_out_of_the_box() -> None:
    out = campaign_wizard.auto_allocation(
        6, 2, hybrid=True
    )  # the form's defaults (6 versions, 2 rounds)
    assert out["valid"] and out["notes"] == []
    assert out["limits"] == {"max_generated": 6, "max_iterations": 2, "initial_generated": 2, "max_variants_per_round": 1,
                             "max_optimization_variants": 16}  # fmt: skip
    assert out["python_exploration"] == 2
    raised = campaign_wizard.auto_allocation(2, 3, hybrid=True)
    assert raised["valid"] and raised["limits"]["max_generated"] == 5 and raised["notes"]


def _generate_body(lab: dict[str, Any], **limits: Any) -> dict[str, Any]:  # noqa: F811
    return _body(
        lab, mode="generate", strategies=[], roles={},
        generation={"model": "claude-opus-5-5", "templates": [lab["versions"][0]], "hybrid": True},
        limits={"max_generated": 6, "max_iterations": 2, "max_backtests": 40, "max_duration_hours": 24,
                "max_ai_usd": 1.0, "initial_generated": 2, "max_variants_per_round": 1, **limits},
    )  # fmt: skip


def test_the_chain_lock_is_taken_before_create_inserts_anything(
    client: TestClient,
    lab: dict[str, Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The writers' lock order (audit chain lock, then the rc-N row): a validation can never deadlock a real write."""
    order: list[str] = []
    real = campaigns.create
    monkeypatch.setattr(campaign_wizard, "_lock_chain_briefly", lambda _s: order.append("lock"))
    monkeypatch.setattr(
        campaigns, "create", lambda *a, **k: (order.append("create"), real(*a, **k))[1]
    )
    assert client.post(ROUTE, json=_body(lab)).json()["valid"] is True
    assert order == ["lock", "create"]


def test_a_busy_chain_lock_is_reported_as_busy_never_invalid(
    client: TestClient,
    lab: dict[str, Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy.exc import OperationalError

    def busy(
        _session: Any,
    ) -> None:  # PostgreSQL: "canceling statement due to lock timeout" after LOCK_WAIT
        raise OperationalError("SELECT pg_advisory_xact_lock(:k)", {}, Exception("lock timeout"))

    monkeypatch.setattr(campaign_wizard, "_lock_chain_briefly", busy)
    before = _rows(client)
    out = client.post(ROUTE, json=_body(lab)).json()
    assert out["valid"] is None and out["busy"] is True and out["problems"] == []
    assert _rows(client) == before


@pytest.mark.parametrize("change", [
    {"development": {"dataset": {"x": 1}, "cost_profile": "cp-0001", "gating_scenario": "base",
                     "stress_scenarios": ["combined_stress"]}},
    {"development": {"dataset": ["a"], "cost_profile": "cp-0001", "gating_scenario": "base",
                     "stress_scenarios": ["combined_stress"]}},
    {"limits": {"max_generated": 0, "max_iterations": 0, "max_backtests": 40, "max_duration_hours": 24,
                "max_ai_usd": 0.0, "max_optimization_variants": "abc"}},
])  # fmt: skip
def test_a_malformed_body_is_a_request_problem_never_a_500(
    client: TestClient,
    lab: dict[str, Any],  # noqa: F811
    change: dict[str, Any],
) -> None:
    answer = client.post(ROUTE, json=_body(lab, **change))
    assert answer.status_code == 200, answer.text
    out = answer.json()
    assert out["valid"] is False and out["problems"][0]["error"] in (
        "invalid_request",
        "invalid_campaign",
    )


def test_an_out_of_bound_optimization_cap_is_refused_and_never_suggested(
    client: TestClient,
    lab: dict[str, Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(campaigns, "generation_status", lambda: (True, "test"))
    body = _generate_body(lab, max_optimization_variants=999)
    expected = _create_error(client, lab["actor"], body)
    out = client.post(ROUTE, json=body).json()
    assert expected is not None and out["valid"] is False and out["problems"][0] == expected
    suggestion = out["suggestions"]["allocation"]
    assert (
        suggestion["limits"]["max_optimization_variants"]
        == campaigns.HARD_LIMITS["max_optimization_variants"]
    )
    assert suggestion["valid"] and suggestion["notes"]


def test_generation_unavailable_is_exactly_the_create_routes_answer(
    client: TestClient,
    lab: dict[str, Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        campaigns, "generation_status", lambda: (False, "paid generation is not released")
    )
    out = client.post(ROUTE, json=_generate_body(lab)).json()
    assert out["valid"] is False
    assert out["problems"] == [
        {
            "error": "generation_unavailable",
            "field": "mode",
            "message": "paid generation is not released",
        }
    ]


def test_suggest_false_skips_the_robustness_scan(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    out = client.post(f"{ROUTE}?suggest=false", json=_body(lab)).json()
    assert out["valid"] is True and out["suggestions"]["robustness"] is None


def test_create_takes_the_chain_lock_before_any_read_or_insert(
    client: TestClient,
    lab: dict[str, Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every campaign writer (route, linked bodies, lifecycle automation, the validation) takes the audit chain lock
    first, then computes rc-N and inserts it: the PostgreSQL lock order that rules out a cycle (scenario B)."""
    from maq_api.security import audit

    order: list[str] = []
    real_lock, real_propose, real_count = audit.lock_chain, cv.propose, cv.document_count
    monkeypatch.setattr(audit, "lock_chain", lambda s: (order.append("lock"), real_lock(s))[1])
    monkeypatch.setattr(
        cv, "document_count", lambda *a, **k: (order.append("key"), real_count(*a, **k))[1]
    )
    monkeypatch.setattr(
        cv, "propose", lambda *a, **k: (order.append("insert"), real_propose(*a, **k))[1]
    )
    with _ctx(client).database.session() as db:
        assert campaigns.create(db, lab["actor"], _body(lab))["key"] == "rc-0001"
    assert order[0] == "lock" and order.index("key") < order.index("insert")
    assert order.count("lock") == 1 or order.index("lock") < order.index("key")


def test_document_count_equals_the_number_of_documents(
    client: TestClient,
    lab: dict[str, Any],  # noqa: F811
) -> None:
    """The campaign key is computed from a content-free count that equals len(documents()) (QA P2-02: the audit lock
    is held while the key is computed, so it must not load every version)."""
    with _ctx(client).database.session() as db:
        assert cv.document_count(db, campaigns.KIND) == len(cv.documents(db, campaigns.KIND)) == 0
        first = campaigns.create(db, lab["actor"], _body(lab))["key"]
        second = campaigns.create(db, lab["actor"], _body(lab))["key"]
        assert (first, second) == ("rc-0001", "rc-0002")
        assert cv.document_count(db, campaigns.KIND) == len(cv.documents(db, campaigns.KIND)) == 2
