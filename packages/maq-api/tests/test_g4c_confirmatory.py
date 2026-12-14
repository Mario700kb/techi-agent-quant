"""MCI: G4-C confirmatory governance (techi-g4c/1): statistics, N_conf ledger, one look, burned windows, embargo,
fresh approval, binding OFF (synthetic values only; no market observation)."""

from __future__ import annotations

import math
import random
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import Operator
from maq_api.research import confirmatory as g4c
from maq_api.research import trial_ledger
from tests.auth_support import PASSWORD, fresh_code

API = "/api/v1/research/confirmatory"
H = "a" * 64


def reauth(client: TestClient) -> dict[str, str]:
    return {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]


def body(client: TestClient | None = None, **over: Any) -> dict[str, Any]:
    out = {"hypothesis": "XAUUSD moves away from the pre-event range after US CPI releases (synthetic).",
           "family": "r013-ev", "mechanism": "event breakout", "strategy_version": H, "parameters_sha256": "b" * 64,
           "cost_model_sha256": "c" * 64,
           "primary_endpoint": {"statistic": "mean_r_per_event", "direction": "positive", "min_t": 100},
           "horizons": {"lookback_sessions": 14, "holding_sessions": 0.1},
           "windows": [{"start": "2010-01-04T00:00:00+00:00", "end": "2014-01-01T00:00:00+00:00"}],
           "null_controls": [{"id": "shifted-time", "fixed": True, "influences_selection": False,
                              "acceptance_route": False}],
           "data": {"source": "histdata", "dataset_id": "tds-0000000000000000"}}  # fmt: skip
    out.update(over)
    return {**out, **(reauth(client) if client else {})}


# ------------------------------------------------------------------ statistics
def test_alpha_spending_sums_to_the_lifetime_alpha() -> None:
    assert g4c.alpha_for_family(1) == pytest.approx(0.05 * 6 / math.pi**2)
    assert sum(g4c.alpha_for_family(k) for k in range(1, 200_000)) == pytest.approx(0.05, abs=1e-6)
    assert g4c.expected_max(1) == 0.0 and g4c.expected_max(10) > g4c.expected_max(2) > 0


def test_hac_shrinks_the_effective_sample_under_positive_autocorrelation_only() -> None:
    rng = random.Random(7)
    iid = [rng.gauss(0, 1) for _ in range(1000)]
    ar = [0.0]
    for _ in range(999):
        ar.append(0.6 * ar[-1] + rng.gauss(0, 1))
    assert g4c.hac_t(iid)["t_eff"] == pytest.approx(1000, rel=0.15)
    assert g4c.hac_t(ar)["t_eff"] < 500
    alt = [(-1) ** i + rng.gauss(0, 0.1) for i in range(1000)]
    assert g4c.hac_t(alt)["t_eff"] == 1000  # never above T


def test_decision_needs_both_the_dsr_and_the_hac_test() -> None:
    rng = random.Random(1)
    strong = [0.25 + rng.gauss(0, 1) for _ in range(400)]
    got = g4c.decide(strong, n_conf=2, family_index=1, family_size=2)
    assert got["decision"] == "pass" and got["status"] == "advisory" and got["binding"] is False
    assert g4c.decide(strong, n_conf=2, family_index=1, family_size=2, binding=True)["status"] == "binding"
    null = [rng.gauss(0, 1) for _ in range(400)]
    assert g4c.decide(null, n_conf=2, family_index=1, family_size=2)["decision"] == "fail"
    assert g4c.decide(strong[:50], n_conf=1, family_index=1, family_size=1)["reason"] == "sample_below_minimum"
    # a later family spends less alpha: the same data can fail there
    weak = [0.13 + rng.gauss(0, 1) for _ in range(400)]
    first, late = (g4c.decide(weak, n_conf=1, family_index=k, family_size=1) for k in (1, 40))
    assert late["alpha"] < first["alpha"]
    assert not (late["decision"] == "pass" and first["decision"] == "fail")


def test_binding_needs_the_operators_fresh_activation_and_can_be_withdrawn(client: TestClient) -> None:
    view = client.get(API).json()
    assert view["binding_active"] is False and view["activation"] is None
    assert view["acceptance"]["sha256"] == g4c.ACCEPTANCE_SHA256
    stale = client.post(f"{API}/activation", json={"action": "activate"})  # no credentials: refused
    assert stale.status_code == 403 and stale.json()["error"] in ("reauth_required", "fresh_reauth_required")
    client.post(f"{API}/{client.post(API, json=body(client)).json()['key']}/actions",
                json={"action": "cancel", **reauth(client)})  # opens the session's reauth window
    windowed = client.post(f"{API}/activation", json={"action": "activate"})  # the window never activates
    assert windowed.status_code == 403 and windowed.json()["error"] == "fresh_reauth_required"
    ok = client.post(f"{API}/activation", json={"action": "activate", "note": "accepted", **reauth(client)})
    assert ok.status_code == 201, ok.text
    view = client.get(API).json()
    assert view["binding_active"] is True and view["ledger"]["binding_active"] is True
    assert view["activation"]["acceptance_sha256"] == g4c.ACCEPTANCE_SHA256 and view["activation"]["activated_by"]
    again = client.post(f"{API}/activation", json={"action": "activate", **reauth(client)})
    assert again.status_code == 409
    off = client.post(f"{API}/activation", json={"action": "deactivate", **reauth(client)})
    assert off.status_code == 201 and client.get(API).json()["binding_active"] is False


def test_the_pinned_acceptance_evidence_exists() -> None:
    import hashlib
    from pathlib import Path

    data = (Path(__file__).resolve().parents[3] / g4c.ACCEPTANCE_EVIDENCE).read_bytes()
    assert hashlib.sha256(data).hexdigest() == g4c.ACCEPTANCE_SHA256


# ------------------------------------------------------------------ lifecycle
def _actor(client: TestClient) -> str:
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        return str(db.scalars(select(Operator.id).where(Operator.username == "operator")).one())


def test_n_conf_counts_from_approval_never_resets_and_keeps_cancellations(client: TestClient) -> None:
    made = client.post(API, json=body(client))
    assert made.status_code == 201, made.text
    key = made.json()["key"]
    assert client.get(API).json()["ledger"]["n_conf"] == 0
    reg = client.post(f"{API}/{key}/actions", json={"action": "register", **reauth(client)})
    assert reg.status_code == 201 and len(reg.json()["preregistration_sha256"]) == 64
    assert client.get(API).json()["ledger"]["n_conf"] == 0  # registered, not approved: nothing counted
    stale = client.post(f"{API}/{key}/actions", json={"action": "approve"})  # reauth window only: refused
    assert stale.status_code == 403 and stale.json()["error"] == "fresh_reauth_required"
    ok = client.post(f"{API}/{key}/actions", json={"action": "approve", **reauth(client)})
    assert ok.status_code == 201, ok.text
    led = client.get(API).json()["ledger"]
    assert led["n_conf"] == 1 and led["families"][0]["index"] == 1  # the fixed, non-selecting control is excluded
    cancel = client.post(f"{API}/{key}/actions", json={"action": "cancel", **reauth(client)})
    assert cancel.status_code == 201
    assert client.get(API).json()["ledger"]["n_conf"] == 1  # an approved claim stays counted after cancellation
    # a control that could influence selection counts as a hypothesis
    k2 = client.post(API, json=body(client, family="other-family", null_controls=[
        {"id": "x", "fixed": True, "influences_selection": True, "acceptance_route": False}],
        windows=[{"start": "2014-01-01T00:00:00+00:00", "end": "2015-01-01T00:00:00+00:00"}])).json()["key"]  # fmt: skip
    for action in ("register", "approve"):
        assert client.post(f"{API}/{k2}/actions", json={"action": action, **reauth(client)}).status_code == 201
    led = client.get(API).json()["ledger"]
    assert led["n_conf"] == 3 and [f["index"] for f in led["families"]] == [1, 2]
    assert led["alpha_spent"] == pytest.approx(g4c.alpha_for_family(1) + g4c.alpha_for_family(2))


def test_one_look_burns_the_windows_and_seals_the_family(client: TestClient) -> None:
    key = client.post(API, json=body(client)).json()["key"]
    for action in ("register", "approve"):
        assert client.post(f"{API}/{key}/actions", json={"action": action, **reauth(client)}).status_code == 201
    actor = _actor(client)
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        with pytest.raises(g4c.ConfirmatoryError) as inactive:  # never a look for an advisory result
            g4c.claim_look(db, actor, key)
        assert inactive.value.code == "g4c_not_active"
    assert client.post(f"{API}/activation", json={"action": "activate", **reauth(client)}).status_code == 201
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        g4c.claim_look(db, actor, key)
        db.commit()
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        with pytest.raises(g4c.ConfirmatoryError) as again:
            g4c.claim_look(db, actor, key)
        assert again.value.code == "already_looked"
        rng = random.Random(3)
        done = g4c.record_result(db, actor, key, [rng.gauss(0, 1) for _ in range(300)])
        assert done["status"] == "evaluated" and done["result"]["status"] == "binding"
        assert done["effect"] == "none"  # a null result has no effect
        ledger = trial_ledger.accounting(db, {}, set())
        assert ledger["components"]["confirmatory_looks"] == 1
        db.commit()
    # the same window (any provider) is burned for every later claim
    burned = client.post(API, json=body(client, family="new-family", data={"source": "dukascopy", "dataset_id": "x"}))
    assert burned.status_code == 422 and burned.json()["error"] == "window_burned"
    # a new member of the looked family is refused at approval (a new hypothesis is a new family)
    k2 = client.post(API, json=body(client, windows=[{"start": "2015-01-01T00:00:00+00:00",
                                                      "end": "2016-01-01T00:00:00+00:00"}])).json()["key"]  # fmt: skip
    client.post(f"{API}/{k2}/actions", json={"action": "register", **reauth(client)})
    sealed = client.post(f"{API}/{k2}/actions", json={"action": "approve", **reauth(client)})
    assert sealed.status_code == 409 and sealed.json()["error"] == "family_sealed"


@pytest.mark.parametrize(("over", "code"), [
    ({"windows": [{"start": "2018-02-01T00:00:00+00:00", "end": "2018-03-01T00:00:00+00:00"}]}, "window_outside_e"),
    ({"windows": [{"start": "2017-11-01T00:00:00+00:00", "end": "2017-12-15T00:00:00+00:00"}]}, "window_outside_e"),
    ({"horizons": {"lookback_sessions": 40, "holding_sessions": 2}}, "embargo_too_short"),
    ({"primary_endpoint": {"statistic": "best_of", "direction": "positive"}}, "invalid_claim"),
])  # fmt: skip
def test_claims_outside_e_or_with_a_short_embargo_are_refused(client: TestClient, over: dict[str, Any],
                                                              code: str) -> None:  # fmt: skip
    got = client.post(API, json=body(client, **over))
    assert got.status_code == 422 and got.json()["error"] == code


def test_a_failed_look_stays_counted_and_is_never_retried(client: TestClient) -> None:
    key = client.post(API, json=body(client)).json()["key"]
    for action in ("register", "approve"):
        client.post(f"{API}/{key}/actions", json={"action": action, **reauth(client)})
    client.post(f"{API}/activation", json={"action": "activate", **reauth(client)})
    actor = _actor(client)
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        g4c.claim_look(db, actor, key)
        assert g4c.record_result(db, actor, key, None, failure="engine crash")["status"] == "failed"
        with pytest.raises(g4c.ConfirmatoryError):
            g4c.claim_look(db, actor, key)
        assert g4c.ledger(db)["n_conf"] == 1
        db.commit()


def test_the_recorded_statistical_evidence_meets_the_acceptance_criteria() -> None:
    """The bounded Monte Carlo of 2026-12-14 (activation of the binding stays an operator decision)."""
    import json
    from pathlib import Path

    sim = json.loads((Path(__file__).resolve().parents[3] / "docs/evidence/g4c/G4C_SIMULATION_2026-12-14.json")
                     .read_text())  # fmt: skip
    assert sim["crosscheck"]["same_decision"] == sim["crosscheck"]["paths"]
    assert all(r["rejection_rate"] <= r["alpha_per_test"] + 3 * r["mc_se"] for r in sim["size_single_test"])
    assert all(life["lifetime_fwer"] <= 0.05 for life in sim["lifetime"])
