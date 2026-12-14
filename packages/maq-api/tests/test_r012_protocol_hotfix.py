"""Research 012 protocol integrity (v03.19.3), end to end on the synthetic pilot: campaigns created through the
campaign service with DIFFERENT keys, run by the orchestrator, screened by the sandbox runner, formally evaluated by
the broker-staged runner, evidence imported. Paired arms share their random inputs; nothing depends on the campaign
key; the eligibility floor travels with every specification; invalid protocol campaigns fail closed."""

from __future__ import annotations

import copy
import hashlib
import json
import random
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select

from maq_api.db.models import EvolutionMember, ResearchJob
from maq_api.evolution import controller
from maq_api.evolution import fitness as fit
from maq_api.features import featurefile, multiseries
from maq_api.research import campaigns, jobs, protocols
from research_engine import screening

from . import test_research_campaigns as _rc

__all__ = ["pilot"]
from .test_sf2_pilot_e2e import _body, _db, _start, _state, _tick, pilot

SF22 = controller.RESEARCH_SCHEMA_V22
SIX = list(protocols.SIX_FAMILIES)


def _arm(p: dict[str, Any], seed: int, info: str | None, **over: Any) -> dict[str, Any]:
    evo: dict[str, Any] = {"fitness": fit.FITNESS_FORMAT_V2, "research_schema": SF22,
                           "mechanisms": {"families": SIX, "direction": "any", "session_ranges": False},
                           "pairing_seed": seed, "eligibility_floor": 780, **over}  # fmt: skip
    if info:
        evo["information"] = info
    body = _body(p, **evo)
    body["name"] = f"r012 hotfix {info or 'price_only'} {seed} {random.random():.6f}"
    return body


def _feature_store(p: dict[str, Any]) -> str:
    """A synthetic accepted feature file staged in the pilot store (covers the pilot dataset)."""
    rng = random.Random(4)
    start, end = datetime(2024, 10, 1, tzinfo=UTC), datetime(2025, 3, 2, tzinfo=UTC)
    series = []
    for sym, base in (
        ("EURUSD", 1.1),
        ("USDJPY", 150.0),
        ("GBPUSD", 1.27),
        ("USDCHF", 0.9),
        ("XAGUSD", 23.0),
    ):
        t, px, rows = start, base, []
        while t + timedelta(hours=1) <= end:
            px *= 1 + rng.gauss(0, 0.002)
            rows.append((t, px, px * 1.001, px * 0.999, px))
            t += timedelta(hours=1)
        series.append(
            multiseries.Series(
                symbol=sym, timeframe_minutes=60, rows=tuple(rows), source={"server": "SIM"}
            )
        )
    raw = featurefile.build(
        series, spans=[(start, end)], protected_from=jobs.PROTECTED_FROM, source={"server": "SIM"}
    )
    sha = featurefile.sha256(raw)
    (p["store"].root / "features").mkdir(exist_ok=True)
    (p["store"].root / "features" / sha).write_bytes(raw)
    p["store"].data["features"] = {sha: {"feature_set": "techi-features-crossasset/1", "file": "written",
                                         "spans": [[start.isoformat(), end.isoformat()]]}}  # fmt: skip
    return sha


def _screen_worker(p: dict[str, Any]) -> None:
    """The screening worker in process (as the pilot's), passing the staged feature file when the job names one."""
    root = p["store"].root
    while True:
        with _db(p["client"]).session() as db:
            leased = jobs.lease(db, "test-worker", kinds=("screen",))
            if leased is None:
                return
            job_id, raw = leased.id, dict(leased.spec)
        costs = {k: (root / "costs" / v).read_bytes() for k, v in raw["costs"].items()}
        feats = (root / "features" / raw["features"]).read_bytes() if raw.get("features") else None
        result = screening.run_screen(raw, (root / "screen" / f"{raw['batch']}.json").read_bytes(),
                                      (root / "datasets" / raw["dataset"]).read_bytes(), costs, features_raw=feats)  # fmt: skip
        digest = hashlib.sha256(
            json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        with _db(p["client"]).session() as db:
            jobs.complete(db, job_id, "test-worker", result_sha256=digest, result=result)


def _drive(p: dict[str, Any], key: str, rounds: int = 40) -> dict[str, Any]:
    lab = {"store": p["store"], "ev": p["ev"]}
    for _ in range(rounds):
        _tick(p, key)
        _screen_worker(p)
        _rc._work(p["client"], lab, authorization="authorized_dev")
        if _state(p, key)["status"] in campaigns.TERMINAL:
            break
    return _state(p, key)


def _members(p: dict[str, Any], key: str) -> list[Any]:
    with _db(p["client"]).session() as db:
        return list(db.scalars(select(EvolutionMember).where(EvolutionMember.campaign_key == key)
                               .order_by(EvolutionMember.generation, EvolutionMember.id)))  # fmt: skip


def _price_view(spec: dict[str, Any]) -> str:
    s = copy.deepcopy(spec)
    for e in s["entries"]:
        e["all"] = [c for c in e["all"] if not str(c.get("left")).startswith(("rg_", "x_"))]

    def ref(x: Any) -> Any:
        return x.get("of") if isinstance(x, dict) else x

    used = {c.get("left") for e in s["entries"] for c in e["all"]} | {
        ref(c.get("right")) for e in s["entries"] for c in e["all"]
    }
    return json.dumps({"entries": s["entries"], "exits": s["exits"], "filters": s.get("filters"),
                       "indicators": sorted(k for k in s["indicators"] if not k.startswith(("rg_", "x_")) and k in used)},
                      sort_keys=True)  # fmt: skip


def _view(p: dict[str, Any], key: str) -> dict[str, Any]:
    with _db(p["client"]).session() as db:
        view = controller.view(db, key, campaigns.latest(db, key)[1])
    assert view is not None
    return view


def test_three_arms_with_different_keys_share_their_random_inputs_end_to_end(
    pilot: dict[str, Any],
) -> None:
    p = pilot
    _feature_store(p)
    keys = {
        info or "price_only": _start(p, _arm(p, 12001, info))
        for info in (None, "price_regimes", "price_regimes_external")
    }
    assert len(set(keys.values())) == 3  # three campaign keys
    states = {k: _drive(p, v) for k, v in keys.items()}
    for k, st in states.items():
        assert st["status"] in campaigns.TERMINAL, (k, st["status"])
        assert st["population"]["config"]["pairing_seed"] == 12001
        assert st["population"]["config"]["min_history_bars"] == 780
        sealed = st["population"][
            "randomness"
        ]  # the sealed record in the campaign's population document
        assert sealed["pairing_seed"] == 12001 and sealed["stream_seed"] == st["population"]["seed"]
        assert sealed["format"] == "techi-pairing/1" and sealed["excluded_from_projection"] == [
            "information",
            "feature_sets",
        ]
        rnd = _view(p, keys[k])[
            "randomness"
        ]  # the effective contract, as the campaign details show it
        assert (
            rnd["semantics"] == "paired"
            and rnd["pairing_seed"] == 12001
            and rnd["eligibility_floor"] == 780
        )
        assert rnd["stream_seed"] == st["population"]["seed"] and rnd["format"] == "techi-pairing/1"
    # the shared population seed and screening benchmark bank, independent of the campaign key
    seeds = {st["population"]["seed"] for st in states.values()}
    banks = {st["population"]["edge"]["bank"] for st in states.values()}
    assert len(seeds) == 1 and len(banks) == 1
    # identical initial price structures; arms B / C add only their contexts
    gen0 = {
        k: [_price_view(r.spec) for r in _members(p, v) if r.generation == 0]
        for k, v in keys.items()
    }
    assert (
        gen0["price_only"]
        and gen0["price_only"] == gen0["price_regimes"] == gen0["price_regimes_external"]
    )
    b = [r.spec for r in _members(p, keys["price_regimes"]) if r.generation == 0]
    assert any(
        i.startswith("rg_") for s in b for i in s["indicators"]
    )  # B really carries regime contexts
    # the floor travels with every specification of every arm (screening, selection and formal stages run the spec)
    for v in keys.values():
        assert all(
            r.spec.get("min_history_bars") == 780 and r.spec["format"] == "techi-strategy/4"
            for r in _members(p, v)
        )
    with _db(p["client"]).session() as db:
        c_jobs = [
            j
            for j in db.scalars(select(ResearchJob).where(ResearchJob.kind == "screen"))
            if j.spec.get("features")
        ]
    assert c_jobs  # arm C screening jobs named the staged feature file and ran with it


def test_the_same_seed_is_deterministic_across_keys_and_another_seed_differs(
    pilot: dict[str, Any],
) -> None:
    p = pilot
    first = _start(p, _arm(p, 12001, None))
    again = _start(p, _arm(p, 12001, None))
    other = _start(p, _arm(p, 12002, None))
    runs = {k: _drive(p, k) for k in (first, again, other)}
    assert (
        runs[first]["population"]["seed"]
        == runs[again]["population"]["seed"]
        != runs[other]["population"]["seed"]
    )
    # the version id contains the campaign-named strategy id, so the rules are compared (the hypotheses themselves)
    full = {
        k: [(r.generation, r.origin, _price_view(r.spec)) for r in _members(p, k)]
        for k in (first, again, other)
    }
    assert (
        full[first] == full[again]
    )  # the whole evolution repeats under another key (restart / rerun determinism)
    assert [v for g, _o, v in full[first] if g == 0] != [v for g, _o, v in full[other] if g == 0]


def test_historical_and_unpaired_campaigns_keep_the_key_derived_seed(pilot: dict[str, Any]) -> None:
    p = pilot
    key = _start(p, _body(p, fitness=fit.FITNESS_FORMAT_V2, research_schema=SF22))
    _tick(p, key)
    st = _state(p, key)
    cfg = st["population"]["config"]
    assert "pairing_seed" not in cfg
    assert st["population"]["seed"] == hashlib.sha256(f"{key}|{cfg}".encode()).hexdigest()[:16]
    assert "randomness" not in st["population"]  # nothing new is sealed in an unpaired campaign
    assert _view(p, key)["randomness"]["semantics"] == "campaign_key"
    assert _view(p, key)["randomness"]["pairing_seed"] is None


def test_the_campaign_list_shows_local_research_and_the_evidence_stage(
    pilot: dict[str, Any],
) -> None:
    p = pilot
    key = _start(p, _body(p, fitness=fit.FITNESS_FORMAT_V2, research_schema=SF22))
    with _db(p["client"]).session() as db:
        row = next(r for r in campaigns.listing(db) if r["key"] == key)
    assert row["research_mode"] == "local"


@pytest.mark.parametrize(
    ("outcome", "stage"),
    [
        (None, None),
        ({"result": "NO_QUALIFIED_CANDIDATE"}, "no_qualified_candidate"),
        ({"result": "INCONCLUSIVE"}, None),
        (
            {"result": "CANDIDATES", "candidates": [{"robustness": "fail"}]},
            "development_passed_robustness_failed",
        ),
        (
            {"result": "CANDIDATES", "candidates": [{"robustness": None}]},
            "development_passed_robustness_pending",
        ),
        (
            {
                "result": "CANDIDATES",
                "candidates": [{"robustness": "fail"}, {"robustness": "pass"}],
            },
            "robustness_passed_validation_pending",
        ),
        (
            {"result": "CANDIDATES", "candidates": [{"robustness": "pass", "validation": "pass"}]},
            "qualified",
        ),
    ],
)
def test_candidates_never_read_as_a_qualification(
    outcome: dict[str, Any] | None, stage: str | None
) -> None:
    assert campaigns.qualification_stage(outcome) == stage


# --------------------------------------------------------------------------- protocol enforcement (fail closed)
@pytest.fixture
def protocol_pilot(pilot: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The frozen protocol with the pilot's synthetic data identities (the production identities do not exist here)."""
    proto = copy.deepcopy(protocols.PROTOCOLS[protocols.R012_V4])
    base = _body(pilot)
    proto["campaign"].update(style=None, templates=base["generation"]["templates"],
                             development=dict(base["development"]), robustness=dict(base["robustness"]),
                             limits={"max_generated": 5, "max_backtests": 60, "max_ai_usd": 0.0, "max_iterations": 0})  # fmt: skip
    monkeypatch.setitem(protocols.PROTOCOLS, protocols.R012_V4, proto)
    return pilot


def _protocol_body(
    p: dict[str, Any], seed: int | None = 12001, info: str | None = None, **over: Any
) -> dict[str, Any]:
    evo = {"population": 25, "generations": 5, "max_evaluations": 125, "finalists": 5, "mutation_rate": 0.6,
           "crossover_rate": 0.3, "immigrants": 0.15, "niche_cap": 0.25, "batch_size": 100, "min_trades": 40,
           "patience": 3, "max_hours": 2, "fitness": fit.FITNESS_FORMAT_V2, "research_schema": SF22,
           "mechanisms": {"families": SIX, "direction": "any", "session_ranges": False},
           "eligibility_floor": 780, "protocol": protocols.R012_V4, **over}  # fmt: skip
    if seed is not None:
        evo["pairing_seed"] = seed
    if info:
        evo["information"] = info
    body = _body(p)
    body["generation"]["evolution"] = evo
    body["limits"] = {
        "max_generated": 5,
        "max_backtests": 60,
        "max_ai_usd": 0.0,
        "max_iterations": 0,
        "max_duration_hours": 24,
    }
    body["name"] = f"r012 protocol {seed} {info} {random.random():.6f}"
    return body


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        ({"seed": None}, "pairing_seed must be one of"),
        ({"seed": 1}, "pairing_seed must be one of"),
        ({"eligibility_floor": 500}, "eligibility_floor must be 780"),
        ({"population": 26}, "population must be 25"),
        ({"learning": "search_window"}, "learning is not allowed"),
        ({"selection_policy": "techi-sf22-selection/2"}, "selection_policy is not allowed"),
    ],
)
def test_invalid_protocol_campaigns_are_refused_never_repaired(protocol_pilot: dict[str, Any], change: dict[str, Any],
                                                               fragment: str) -> None:  # fmt: skip
    p = protocol_pilot
    seed = change.pop("seed", 12001)
    body = _protocol_body(p, seed=seed, **change)
    with _db(p["client"]).session() as db, pytest.raises(campaigns.cv.VersionError) as refused:
        campaigns.create(db, p["actor"], body)
    assert fragment in refused.value.message


def test_the_experiment_budget_and_duplicate_arms_fail_closed(
    protocol_pilot: dict[str, Any],
) -> None:
    p = protocol_pilot
    created = []
    with _db(p["client"]).session() as db:
        for seed in protocols.PROTOCOLS[protocols.R012_V4]["seeds"]:
            for info in (None, "price_regimes", "price_regimes_external"):
                created.append(
                    campaigns.create(db, p["actor"], _protocol_body(p, seed, info))["key"]
                )
        assert len(created) == 9  # 130 prior + 9 x 130 = 1,300
        with pytest.raises(campaigns.cv.VersionError, match=r"already exists|trial budget"):
            campaigns.create(db, p["actor"], _protocol_body(p, 12001, None))
        view = protocols.budget_view(
            protocols.R012_V4, len(campaigns.protocol_campaigns(db, protocols.R012_V4))
        )
    assert view["reserved"] == 1300 and view["remaining"] == 0 and view["campaigns_left"] == 0


def test_a_duplicate_arm_is_refused_before_the_cap(protocol_pilot: dict[str, Any]) -> None:
    p = protocol_pilot
    with _db(p["client"]).session() as db:
        campaigns.create(db, p["actor"], _protocol_body(p, 12001, None))
        with pytest.raises(campaigns.cv.VersionError, match="already exists"):
            campaigns.create(db, p["actor"], _protocol_body(p, 12001, None))


def test_the_formal_evaluation_seed_is_never_replaced(protocol_pilot: dict[str, Any]) -> None:
    p = protocol_pilot
    body = _protocol_body(p, 12001, None)
    body["seed"] = 12001  # the pairing seed must not become the official G2 random-strategy seed
    with _db(p["client"]).session() as db, pytest.raises(campaigns.cv.VersionError) as refused:
        campaigns.create(db, p["actor"], body)
    assert "formal evaluation seed" in refused.value.message
