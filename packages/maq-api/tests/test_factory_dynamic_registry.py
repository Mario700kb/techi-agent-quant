"""Phase C: dynamic registration, explicit evidence inheritance, the candidate lifecycle and the
write routes, end to end with MOCKED AI answers (no real AI call, no backtest, no hold-out)."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import (
    FactoryCandidate,
    FactoryCandidateEvent,
    FactoryStrategyVersion,
    FactoryTrial,
)
from maq_api.factory import campaign as campaigns
from maq_api.factory import dynamic_registry as dyn
from maq_api.factory import evidence, lifecycle

from .test_factory_generator import (
    HOLDOUT,
    FakeModel,
    _analysis,
    answer,
    prereg,
    proposal,
    rows,
    run,
    setup_campaign,
)

SERVER = "Test-Demo"


def db(client: TestClient) -> Any:
    return client.app.state.context.database  # type: ignore[attr-defined]


def accepted_ids(client: TestClient) -> list[int]:
    return [c.id for c in rows(client, FactoryCandidate) if c.status == "accepted"]


def test_the_complete_local_workflow_from_eligible_research_to_backtest_readiness(
    make_client: Callable[..., TestClient],
) -> None:
    """Eligible research -> AI generation (mocked) -> validation -> dynamic registration ->
    evidence applicability -> campaign freeze -> backtest readiness. The campaign opts in to filtered
    AI research explicitly (v03.4.1: the default is ai_research excluded)."""
    client, _template, name = setup_campaign(make_client, ai_research="eligible_only")
    after = HOLDOUT[1] + timedelta(hours=14)
    with db(client).session() as s:
        _analysis(
            s, "eligible", after, after + timedelta(hours=12)
        )  # provenance after the hold-out
        _analysis(s, "leaky", HOLDOUT[1] - timedelta(hours=2), HOLDOUT[1] + timedelta(hours=8))
    model = FakeModel(answer(
        proposal(evidence_refs=["ai:o-eligible", "ds:trend_share_ema20_above_ema50"]),       # valid
        proposal(evidence_refs=["ai:o-leaky"]),                                              # contaminated reference
        proposal(indicators=["ema20", "atr14", "sma50"]),                                    # unsafe: unverified
        proposal(hypothesis="Same rules again, other words, to test the duplicate guard here."),  # duplicate
        proposal(risk={"risk_per_trade": 0.02}),                                             # frozen field
    ))  # fmt: skip
    out = run(client, name, model)
    assert [c["status"] for c in out["candidates"]] == [
        "accepted",
        "refused",
        "refused",
        "refused",
        "refused",
    ]
    assert (
        "not in the research context" in out["candidates"][1]["problems"][0]
    )  # the leaky run was never shown
    assert "equivalent" in out["candidates"][3]["problems"][0]
    (cid,) = accepted_ids(client)
    with db(client).session() as s:
        result = dyn.register_campaign(s, name, "op-1")
    (entry,) = result["candidates"]
    assert entry["created"] is True and entry["state"] == "evidence_checked"
    ev = entry["evidence"]
    assert ev["outcomes"] == {"dataset_bid_basis": "INHERITED", "broker_timezone": "INHERITED", "broker_costs": "INHERITED",
                              "cost_profile": "INHERITED", "indicators": "INHERITED",
                              "strategy": "NOT INHERITABLE: own backtest trial required"}  # fmt: skip
    assert ev["backtest_ready"] is True and ev["open"] == []
    with db(client).session() as s:
        camp = campaigns.get(s, name)
        frozen = campaigns.freeze(s, camp, "op-1")
        assert frozen.details["candidates"][0]["version_id"] == entry["version_id"]
        version = s.get(FactoryStrategyVersion, entry["version_id"])
        assert (
            version is not None
            and version.source_file == f"generated:{name}:{cid}"
            and version.status == "RESEARCH"
        )
        assert evidence.status(s, version.id, SERVER)["backtest_ready"] is True  # ready for Phase D
        assert lifecycle.state(s, cid) == "evidence_checked" and lifecycle.frozen(s, camp.id)
        assert evidence.verify_chain(s)["ok"] is True
        assert (
            evidence.prior_backtest_sharpes(s, "SF-XAU-M5-MOM-001")
            and len(evidence.prior_backtest_sharpes(s, "SF-XAU-M5-MOM-001")) == 15
        )
    body = client.get("/api/v1/factory/research").json()
    gen = next(v for v in body["versions"] if v["version_id"] == entry["version_id"])
    assert gen["source"] == "generated" and gen["readiness"]["label"] == "BACKTEST READY"
    assert (
        gen["outcome"]["label"] == "NO BACKTEST" and gen["eligibility"]["label"] == "NOT ELIGIBLE"
    )  # never eligible
    # v03.4.5: read-only provenance fields for the Strategies tab
    assert gen["campaign"] == name and gen["instrument"] == "XAUUSD" and gen["timeframe"] == "M5"
    assert all(v["campaign"] is None for v in body["versions"] if v["source"] == "bundled")
    cand = next(c for c in body["candidates"] if c["id"] == cid)
    assert cand["lifecycle"] == "evidence_checked" and cand["version_id"] == entry["version_id"]
    assert set(cand["evidence"].values()) == {"INHERITED"}


def test_every_inherited_record_names_its_source_checks_and_hashes(
    make_client: Callable[..., TestClient],
) -> None:
    client, template, name = setup_campaign(make_client)
    run(client, name, FakeModel(answer(proposal())))
    with db(client).session() as s:
        dyn.register_campaign(s, name, "op-1")
        inherited = list(
            s.scalars(select(FactoryTrial).where(FactoryTrial.kind == "evidence_inherited"))
        )
        assert len(inherited) == 5
        for row in inherited:
            st = row.settings
            assert st["source_row"] and st["source_kind"].startswith("evidence_") and st["checks"]
            assert all(st["checks"].values()) and row.verdict == "INHERITED"
            assert st["hashes"]["source_row_hash"] == s.get(FactoryTrial, st["source_row"]).row_hash
            assert st["hashes"]["candidate_spec_sha256"] == row.strategy_version_id
            assert (
                s.get(FactoryTrial, st["source_row"]).strategy_version_id == template
            )  # the template's evidence
        indicators = next(r for r in inherited if r.settings["category"] == "indicators")
        assert {
            "ema20_definition_is_parity",
            "rsi14_verified_on_dataset",
            "atr14_verified_on_dataset",
        } <= set(indicators.settings["checks"])
        profile = next(r for r in inherited if r.settings["category"] == "cost_profile")
        assert (
            profile.settings["hashes"]["profile_sha256"]
            and profile.settings["checks"]["same_account_type"]
        )


@pytest.mark.parametrize(("change", "category", "check"), [
    ({"account_type": "raw"}, "cost_profile", "same_account_type"),
    ({"rule": "fixed_+03"}, "broker_timezone", "same_rule"),
])  # fmt: skip
def test_inheritance_is_refused_when_a_dependency_differs(make_client: Callable[..., TestClient], change: dict[str, str],
                                                          category: str, check: str) -> None:  # fmt: skip
    client, template, _ = setup_campaign(make_client)
    with db(client).session() as s:
        dataset = campaigns.get(s, "camp-1").dataset_id
        body = json.loads(prereg(template, dataset, name="camp-diff"))
        if "rule" in change:
            body["research_context"]["rule"] = change["rule"]
        else:
            body.update(change)
        campaigns.create(s, json.dumps(body).encode(), "op")
    run(
        client,
        "camp-diff",
        FakeModel(
            answer(proposal(exits={"stop_loss_atr": 2.0, "take_profit_atr": 3.0, "max_bars": 30}))
        ),
    )
    with db(client).session() as s:
        result = dyn.register_campaign(s, "camp-diff", "op-1")
    ev = result["candidates"][0]["evidence"]
    assert ev["outcomes"][category] == "REFUSED" and ev["backtest_ready"] is False
    with db(client).session() as s:
        row = next(r for r in s.scalars(select(FactoryTrial).where(FactoryTrial.kind == "evidence_inherited"))
                   if r.settings["category"] == category)  # fmt: skip
        assert row.verdict == "REFUSED" and row.settings["checks"][check] is False
        open_items = evidence.status(s, result["candidates"][0]["version_id"], SERVER)["open"]
        assert open_items  # a refused inheritance satisfies nothing: never silently a PASS


def test_registration_revalidates_and_refuses_tampered_or_duplicate_candidates(
    make_client: Callable[..., TestClient],
) -> None:
    client, template, name = setup_campaign(make_client)
    run(client, name, FakeModel(answer(proposal())))
    (cid,) = accepted_ids(client)
    with db(client).session() as s:
        good = s.get(FactoryCandidate, cid)
        assert good is not None
        tampered_spec = json.loads(json.dumps(good.spec))
        tampered_spec["risk"]["risk_per_trade"] = 0.01  # a frozen field changed after generation
        for i, (spec, sha) in enumerate(
            [
                (tampered_spec, good.spec_sha256),  # hash no longer matches
                (good.spec, good.spec_sha256),
            ]
        ):  # an exact duplicate
            s.add(FactoryCandidate(campaign_id=good.campaign_id, generation_run_id=good.generation_run_id, position=50 + i,
                                   status="accepted", strategy_id=good.strategy_id, spec=spec, spec_sha256=sha,
                                   rule_fingerprint=good.rule_fingerprint, research=good.research, problems=[]))  # fmt: skip
        s.flush()
        extra = s.scalars(
            select(FactoryCandidate)
            .where(FactoryCandidate.position >= 50)
            .order_by(FactoryCandidate.id)
        ).all()
        for c in extra:
            lifecycle.transition(s, c, "accepted", "test")
        v, created = dyn.register_candidate(s, cid, "op-1")
        assert created is True
        again, created_again = dyn.register_candidate(s, cid, "op-1")
        assert created_again is False and again.id == v.id  # idempotent
        with pytest.raises(dyn.RegistrationError, match="does not hash"):
            dyn.register_candidate(s, extra[0].id, "op-1")
        with pytest.raises(dyn.RegistrationError, match="exact duplicate"):
            dyn.register_candidate(s, extra[1].id, "op-1")
    # a later campaign proposing the same rules is refused at generation (semantic duplicate)
    with db(client).session() as s:
        campaigns.create(
            s, prereg(template, campaigns.get(s, name).dataset_id, name="camp-2"), "op"
        )
    out = run(
        client,
        "camp-2",
        FakeModel(
            answer(proposal(hypothesis="The same rules proposed by another campaign later on."))
        ),
    )
    assert (
        out["candidates"][0]["status"] == "refused"
        and "equivalent" in out["candidates"][0]["problems"][0]
    )


def test_the_lifecycle_allows_only_its_edges(make_client: Callable[..., TestClient]) -> None:
    client, _template, name = setup_campaign(make_client)
    run(client, name, FakeModel(answer(proposal(), proposal(indicators=["ema21", "atr14"]))))
    cands = rows(client, FactoryCandidate)
    good, bad = (
        (c for c in cands if c.status == "accepted"),
        (c for c in cands if c.status == "refused"),
    )
    good_c, bad_c = next(good), next(bad)
    with db(client).session() as s:
        with pytest.raises(dyn.RegistrationError, match="only an accepted candidate"):
            dyn.register_candidate(s, bad_c.id, "op-1")
        c = s.get(FactoryCandidate, good_c.id)
        assert c is not None
        with pytest.raises(lifecycle.LifecycleError, match="not an allowed transition"):
            lifecycle.transition(s, c, "evidence_checked", "x")  # skipping registration
        with pytest.raises(lifecycle.LifecycleError, match="not an allowed transition"):
            lifecycle.transition(s, c, "accepted", "x")  # recorded already: repeated edge
        with pytest.raises(campaigns.CampaignError, match="not registered"):
            campaigns.freeze(s, campaigns.get(s, name), "op-1")  # freeze needs registration first
        version, _ = dyn.register_candidate(s, c.id, "op-1")
        dyn.inherit_evidence(s, version.id, "op-1")
        with pytest.raises(dyn.RegistrationError, match="checked once"):
            dyn.inherit_evidence(s, version.id, "op-1")
        with pytest.raises(lifecycle.LifecycleError, match="needs a frozen campaign"):
            lifecycle.transition(s, c, "backtested", "x")
        campaigns.freeze(s, campaigns.get(s, name), "op-1")
        with pytest.raises(dyn.RegistrationError, match="frozen"):
            dyn.register_campaign(s, name, "op-1")
        events = [e.event for e in s.scalars(select(FactoryCandidateEvent).where(FactoryCandidateEvent.candidate_id == c.id)
                                               .order_by(FactoryCandidateEvent.id))]  # fmt: skip
        assert events == ["accepted", "registered", "evidence_checked"]
        assert lifecycle.summary(s, campaigns.get(s, name).id) == {
            "evidence_checked": 1,
            "refused": 1,
        }


def _trial_ledger(client: TestClient) -> dict[str, Any]:
    """The public trial accounting (N_raw / N_sel, techi-trial-accounting/2)."""
    from maq_api.research import campaigns as research_campaigns

    with db(client).session() as s:
        return research_campaigns.trial_view(s)


def _assert_legacy(response: Any, route: str) -> None:
    """F6a (soft): a legacy factory campaign route answers with deprecation headers naming Strategy Research and,
    on success, a coded ``deprecation`` field."""
    assert response.headers["Deprecation"] == "true"
    assert response.headers["X-TECHI-Message-Code"] == "factory.legacy_route_deprecated"
    assert "/api/v1/research/campaigns" in response.headers["Link"]
    if response.status_code < 300:
        body = response.json()
        assert body["successor"] == "/api/v1/research/campaigns"
        assert body["deprecation_msg"]["code"] == "factory.legacy_route_deprecated"
        assert route in body["deprecation_msg"]["params"]["route"]


def test_the_write_routes_need_configure_and_reauth(make_client: Callable[..., TestClient]) -> None:
    from maq_api.db.models import OperatorSession
    from tests.auth_support import PASSWORD, fresh_code, stored_totp_secret

    client, _template, name = setup_campaign(make_client)
    run(client, name, FakeModel(answer(proposal())))
    headers: dict[str, str] = {}  # the signed-in client sends its CSRF token
    with db(
        client
    ).session() as s:  # close any open reauth window: a fresh password + TOTP is needed
        for row in s.scalars(select(OperatorSession)):
            row.reauth_at = None
    forged = client.post(
        f"/api/v1/factory/campaigns/{name}/register", json={}, headers={"X-CSRF-Token": "forged"}
    )
    assert forged.status_code == 403 and "csrf" in forged.text
    anonymous = make_client(authenticated=False)
    assert anonymous.post(f"/api/v1/factory/campaigns/{name}/register", json={}).status_code in (
        401,
        403,
    )
    ledger_before = _trial_ledger(
        client
    )  # F6a: the deprecation fields never touch the trial ledger
    no_reauth = client.post(f"/api/v1/factory/campaigns/{name}/register", json={}, headers=headers)
    assert no_reauth.status_code == 403 and "reauth" in no_reauth.text
    bad_body = client.post(
        f"/api/v1/factory/campaigns/{name}/register", json={"code_injection": "x"}, headers=headers
    )
    assert bad_body.status_code == 422  # closed body
    code = fresh_code(client, stored_totp_secret(client))
    ok = client.post(
        f"/api/v1/factory/campaigns/{name}/register",
        json={"password": PASSWORD, "code": code},
        headers=headers,
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["candidates"][0]["state"] == "evidence_checked"
    _assert_legacy(ok, "register")  # F6a: deprecated, still working
    _assert_legacy(no_reauth, "register")  # the headers on a refusal too
    again = client.post(
        f"/api/v1/factory/campaigns/{name}/register", json={}, headers=headers
    )  # inside the reauth window
    assert (
        again.status_code == 200 and again.json()["candidates"][0]["created"] is False
    )  # idempotent
    frozen = client.post(f"/api/v1/factory/campaigns/{name}/freeze", json={}, headers=headers)
    assert frozen.status_code == 200 and len(frozen.json()["frozen"]) == 1
    _assert_legacy(frozen, "freeze")
    assert (
        _trial_ledger(client) == ledger_before
    )  # N_raw / N_sel unchanged by register + freeze (+ F6a fields)
    twice = client.post(f"/api/v1/factory/campaigns/{name}/freeze", json={}, headers=headers)
    assert twice.status_code == 409
    assert client.post(
        "/api/v1/factory/campaigns/bad name!/freeze", json={}, headers=headers
    ).status_code in (404, 422)


def test_a_racing_second_reservation_cannot_take_the_same_call(
    make_client: Callable[..., TestClient],
) -> None:
    """The unique (campaign, slot) index refuses a second reservation of the same call even when
    both processes passed the budget checks (simulated by writing the competing row first)."""
    from maq_api.db.models import FactoryGenerationRun
    from maq_api.factory import generator

    client, _template, name = setup_campaign(make_client)
    with db(client).session() as s:
        camp = campaigns.get(s, name)
        s.add(FactoryGenerationRun(campaign_id=camp.id, kind="completed", provider="claude", model="claude-opus-5-5",
                                   details={}, cost_usd=0.0, reservation_slot=1))  # a competitor's slot 1  # fmt: skip
    with pytest.raises(generator.GenerationError, match="concurrent generation"):
        run(client, name, FakeModel(answer(proposal())))


def test_a_campaign_is_created_from_the_dashboard_only_with_reauth(
    make_client: Callable[..., TestClient],
) -> None:
    from maq_api.db.models import OperatorSession
    from tests.auth_support import PASSWORD, fresh_code, stored_totp_secret

    from .test_factory_generator import prereg

    client, template, _ = setup_campaign(make_client)
    with db(client).session() as s:
        dataset = campaigns.get(s, "camp-1").dataset_id
        for row in s.scalars(select(OperatorSession)):
            row.reauth_at = None
    body = {"preregistration": json.loads(prereg(template, dataset, name="ui-camp"))}
    assert client.post("/api/v1/factory/campaigns", json=body).status_code == 403  # reauth needed
    code = fresh_code(client, stored_totp_secret(client))
    created = client.post(
        "/api/v1/factory/campaigns", json={**body, "password": PASSWORD, "code": code}
    )
    assert created.status_code == 201 and created.json()["prior_runs_at_creation"] == 15
    _assert_legacy(created, "POST /factory/campaigns")
    again = client.post("/api/v1/factory/campaigns", json=body)
    assert again.status_code == 422 and "exists" in again.text
    huge = {"preregistration": {**body["preregistration"], "name": "ui-big", "pad": "x" * 70_000}}
    assert client.post("/api/v1/factory/campaigns", json=huge).status_code == 413
