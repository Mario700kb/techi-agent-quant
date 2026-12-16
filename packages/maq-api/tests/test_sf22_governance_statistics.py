"""SF2.2 WP-A (independent audit 2026-12-13): F03 validation authorization, F09 fail-closed trial accounting, F08 common
daily series, F11 power units, F12 burn register. SYNTHETIC fixtures only: never market data, never a real
validation run, never the hold-out."""

from __future__ import annotations

import statistics
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from maq_api.db.models import ConfigVersion, FactoryStrategyVersion, FactoryTrial, ResearchJob
from maq_api.research import burn_register, daily_series, spans, trial_ledger
from maq_api.research import validation_protocol as vp
from maq_api.services import config_versions as cv
from maq_api.services import validation_authorization as authz
from maq_api.services import validation_evaluations as vals

from .test_trial_accounting_v2 import _factory
from .test_validation_g11_g14 import (
    V1_END,
    V2_END,
    _activate,
    _actor,
    _authorize,
    _costs,
    _ctx,
    _dev_evidence,
    _export,
    _protocol,
    _register_version,
    _strategy,
)


@pytest.fixture
def activated(monkeypatch: pytest.MonkeyPatch) -> None:
    _activate(monkeypatch)


def _setup(client: TestClient) -> tuple[str, dict[str, Any], bytes, bytes]:
    v1, v2 = _export(V1_END, 200), _export(V2_END, 200)
    p = _protocol(v1, v2)
    vid, spec, _ = _strategy()
    _register_version(client, vid, spec, "evolution:test")
    return vid, p, v1, v2


def _claim_code(client: TestClient, p: dict[str, Any], **kw: Any) -> str:
    with _ctx(client).database.session() as db, pytest.raises(vals.ValidationRefused) as refused:
        vals.claim(db, _actor(client), p, **kw)
    return refused.value.code


def _nothing_claimed(client: TestClient, vid: str) -> None:
    with _ctx(client).database.session() as db:
        assert vals.records(db, vid) == []
        assert trial_ledger.accounting(db, {}, set())["components"]["validation_looks"] == 0


# ============================================================================ F03
def test_f03_a_claim_without_an_approval_is_refused_and_records_nothing(
    client: TestClient, activated: None
) -> None:
    vid, p, v1, v2 = _setup(client)
    assert _claim_code(client, p) == "validation_not_authorized"
    _nothing_claimed(client, vid)
    _, _, raw = _strategy()
    with pytest.raises(
        vals.ValidationRefused
    ) as refused:  # the whole evaluation: refused before any window
        vals.evaluate(_ctx(client).database, p, strategy_raw=raw, datasets={"V1": v1, "V2": v2}, costs=_costs(),
                      actor=_actor(client))  # fmt: skip
    assert refused.value.code == "validation_not_authorized"
    _nothing_claimed(client, vid)


def test_f03_a_correct_approval_allows_exactly_one_claim_and_is_consumed(
    client: TestClient, activated: None
) -> None:
    vid, p, v1, v2 = _setup(client)
    approval = _authorize(client, p, v1, v2)
    bound = approval["content"]["validation"]["binding"]
    assert (
        set(authz.BOUND) <= set(bound)
        and bound["benchmark_methodology"] == "techi-random-benchmark/1"
    )
    assert bound["datasets"]["V1"]["dataset_sha256"] == vp.window_bounds(p, "V1")[2]
    assert [e["evidence_id"] for e in bound["evidence"]] == [f"dev-{vid[:40]}"]
    with _ctx(client).database.session() as db:
        row = vals.claim(db, _actor(client), p)
    assert row["content"]["format"] == vals.FORMAT == "techi-validation-evaluation/2"
    used = row["content"]["validation"]["authorization"]
    assert used["approval_version"] == 1 and used["consumed_version"] == 2
    with _ctx(client).database.session() as db:
        assert [r["record"] for r in authz.records(db, vid)] == ["approval", "consumed"]
        assert vals.authorized_claim(db, vid)["protocol_sha256"] == p["protocol_sha256"]
        with pytest.raises(authz.AuthorizationRefused) as again:
            authz.check(db, p)
        assert trial_ledger.accounting(db, {}, set())["components"]["validation_looks"] == 1
    assert again.value.code == "authorization_consumed"
    assert (
        _claim_code(client, p) == "validation_already_claimed"
    )  # one-attempt enforcement unchanged


@pytest.mark.parametrize("change", ["evidence", "engine", "exposure"])
def test_f03_a_stale_approval_is_refused_when_a_bound_input_changed(
    client: TestClient, activated: None, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    vid, p, v1, v2 = _setup(client)
    _authorize(client, p, v1, v2)
    if (
        change == "evidence"
    ):  # new development / robustness evidence of the version after the approval
        with _ctx(client).database.session() as db:
            _dev_evidence(db, "dev-later-" + vid[:30], vid)
    elif change == "engine":
        monkeypatch.setattr(authz, "_engine_sha256", lambda: "e" * 64)
    else:  # a new recorded read overlapping V (the exposure scan changes)
        with _ctx(client).database.session() as db:
            db.add(ResearchJob(kind="backtest", spec={"window": {"start": "2022-03-01T00:00:00+00:00",
                               "end": "2022-03-02T00:00:00+00:00"}}, spec_sha256="9" * 64, state="succeeded"))  # fmt: skip
    with _ctx(client).database.session() as db, pytest.raises(vals.ValidationRefused) as refused:
        vals.claim(db, _actor(client), p)
    assert refused.value.code == "authorization_stale"
    if change == "evidence":
        assert "evidence" in str(refused.value)
    if change == "engine":
        assert "engine_sha256" in str(refused.value)
    _nothing_claimed(client, vid)


def test_f03_a_wrong_version_or_protocol_approval_is_refused(
    client: TestClient, activated: None
) -> None:
    vid, p, v1, v2 = _setup(client)
    _authorize(client, p, v1, v2)
    other = _protocol(v1, v2, seed=7)  # the same version, another frozen protocol
    assert _claim_code(client, other) == "authorization_wrong_version"
    _nothing_claimed(client, vid)
    # an approval of version A never authorizes version B
    from .test_research_engine_engine import simple_spec

    model = simple_spec(cooldown_bars=5)
    spec_b, vid_b = model.model_dump(mode="json", exclude_none=True), model.version_id()
    _register_version(client, vid_b, spec_b, "evolution:test")
    p_b = vp.build(strategy_version=vid_b, parameters=spec_b, cost_profile=p["cost_profile"], costs=p["costs"],
                   datasets={"V1": vp.window_bounds(p, "V1")[2], "V2": vp.window_bounds(p, "V2")[2]},
                   warmup_bars=vp.canonical_warmup_bars(spec_b), seed=1, development=p["development"],
                   bar_spread_usable=p["evaluation"]["bar_spread_usable"])  # fmt: skip
    assert _claim_code(client, p_b) == "validation_not_authorized"


def test_f03_an_expired_or_revoked_approval_is_refused(client: TestClient, activated: None) -> None:
    vid, p, v1, v2 = _setup(client)
    past = datetime.now(UTC) - timedelta(days=5)
    _authorize(client, p, v1, v2, now=past)  # 72 h validity ended two days ago
    assert _claim_code(client, p) == "authorization_expired"
    _authorize(client, p, v1, v2)  # a new approval (a new version)
    late = datetime.now(UTC) + authz.DEFAULT_TTL + timedelta(minutes=1)
    assert _claim_code(client, p, now=late) == "authorization_expired"
    with _ctx(client).database.session() as db:
        authz.revoke(db, _actor(client), vid, "operator withdrew the decision")
    assert _claim_code(client, p) == "authorization_revoked"
    _nothing_claimed(client, vid)
    with _ctx(client).database.session() as db, pytest.raises(authz.AuthorizationRefused) as long:
        authz.approve(db, _actor(client), p, {}, ttl=authz.MAX_TTL + timedelta(hours=1))
    assert long.value.code == "invalid_expiry"


def test_f03_an_ineligible_or_foreign_assessment_cannot_be_approved(
    client: TestClient, activated: None
) -> None:
    _, p, v1, v2 = _setup(client)
    approval = _authorize(client, p, v1, v2)
    assessed = approval["content"]["validation"]["assessment"]
    with _ctx(client).database.session() as db:
        for bad, code in (({**assessed, "failing": ["V1.coverage_acceptable"],
                            "eligible_for_operator_review": False}, "eligibility_not_eligible"),
                          ({**assessed, "protocol_sha256": "0" * 64}, "eligibility_wrong_protocol"),
                          (None, "eligibility_missing")):  # fmt: skip
            with pytest.raises(authz.AuthorizationRefused) as refused:
                authz.approve(db, _actor(client), p, bad)  # type: ignore[arg-type]
            assert refused.value.code == code


def test_f03_concurrent_claims_one_wins_the_other_is_refused_atomically(
    client: TestClient, activated: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Interleaving: claim B passes every read (unclaimed, authorization open), then claim A runs to its commit, then
    B writes. B's conditional inserts fail; nothing of B is recorded."""
    vid, p, v1, v2 = _setup(client)
    _authorize(client, p, v1, v2)
    actor = _actor(client)
    real_check = authz.check
    state = {"raced": False}

    def racing_check(session: Any, protocol: Any, **kw: Any) -> dict[str, Any]:
        ref = real_check(session, protocol, **kw)
        if not state["raced"]:
            state["raced"] = True
            with _ctx(client).database.session() as other:  # claim A commits in between
                vals.claim(other, actor, protocol)
        return ref

    monkeypatch.setattr(authz, "check", racing_check)
    with _ctx(client).database.session() as db, pytest.raises(vals.ValidationRefused) as refused:
        vals.claim(db, actor, p)
    assert refused.value.code in ("authorization_changed", "validation_already_claimed")
    with _ctx(client).database.session() as db:
        assert [r["record"] for r in vals.records(db, vid)] == ["claim"]
        assert [r["record"] for r in authz.records(db, vid)] == ["approval", "consumed"]
        assert trial_ledger.accounting(db, {}, set())["components"]["validation_looks"] == 1
        # the primitive: a consumption against a stale approval version is refused
        stale = {"key": authz.key_for(vid), "approval_version": 1, "binding_sha256": "x"}
        with pytest.raises(authz.AuthorizationRefused) as changed:
            authz.consume(db, actor, stale, vals.key_for(vid))
    assert changed.value.code == "authorization_changed"


def test_f03_service_level_direct_calls_cannot_bypass_the_authorization(
    client: TestClient, activated: None
) -> None:
    vid, p, v1, _ = _setup(client)
    actor = _actor(client)
    _, _, raw = _strategy()
    with pytest.raises(
        vals.ValidationRefused
    ) as run:  # an engine run without an authorized claim reads nothing
        vals.run_window(
            p, "V1", "base", strategy_raw=raw, dataset_raw=v1, costs_raw=_costs()["base"]
        )
    assert run.value.code == "validation_not_authorized"
    # a claim written straight through config_versions with an invented authorization reference
    forged = {"format": vals.FORMAT, "record": "claim", "validation": {
        "strategy_version": vid, "protocol_sha256": p["protocol_sha256"], "protocol": p, "development": {},
        "authorization": {"approval_version": 1, "consumed_version": 2, "binding_sha256": "f" * 64}}}  # fmt: skip
    with _ctx(client).database.session() as db:
        cv.propose(db, actor, vals.KIND, vals.key_for(vid), forged, base_version=0)
    body = {
        "protocol_sha256": p["protocol_sha256"],
        "window": "V1",
        "scenario": "base",
        "status": "complete",
    }
    for call in (lambda db: vals.record_run(db, actor, vid, body),
                 lambda db: vals.record_verdict(db, actor, vid, {"strategy_version": vid, "verdict": "PASS",
                                                                 "protocol_sha256": p["protocol_sha256"]}),
                 lambda db: vals.decide(db, actor, vid),
                 lambda db: vals.authorized_claim(db, vid)):  # fmt: skip
        with (
            _ctx(client).database.session() as db,
            pytest.raises(vals.ValidationRefused) as refused,
        ):
            call(db)
        assert refused.value.code == "validation_not_authorized"
    with _ctx(client).database.session() as db:
        assert [r["record"] for r in vals.records(db, vid)] == ["claim"] and vals.passed(
            db, vid
        ) is False


def test_f03_a_legacy_v1_claim_stays_readable_but_authorizes_nothing_new(
    client: TestClient, activated: None
) -> None:
    vid, p, _, _ = _setup(client)
    with _ctx(
        client
    ).database.session() as db:  # a record as written before SF2.2 (never rewritten)
        content = {"format": "techi-validation-evaluation/1", "record": "claim",
                   "validation": {"strategy_version": vid, "protocol_sha256": p["protocol_sha256"], "protocol": p,
                                  "development": {"status": "pass"}}}  # fmt: skip
        db.add(ConfigVersion(kind=vals.KIND, doc_key=vals.key_for(vid), version=1, status="published",
                             content=content, content_sha256=cv.sha256(content)))  # fmt: skip
    with _ctx(client).database.session() as db:
        assert vals.records(db, vid)[0]["record"] == "claim"  # readable as recorded
        assert (
            trial_ledger.accounting(db, {}, set())["components"]["validation_looks"] == 1
        )  # still counted
        with pytest.raises(vals.ValidationRefused) as refused:
            vals.record_run(db, None, vid, {"protocol_sha256": p["protocol_sha256"], "window": "V1",
                                            "scenario": "base"})  # fmt: skip
    assert refused.value.code == "validation_not_authorized"


# ============================================================================ F09
def _broken_factory(db: Any, kind: str) -> None:
    vid = "e" * 64
    db.add(FactoryStrategyVersion(id=vid, strategy_id="SF-T-X", version_label="0.1", status="RESEARCH",
                                  engine="agent_quant_mt5", instrument="XAUUSD", timeframe="M5", spec={},
                                  source_file="x.yaml"))  # fmt: skip
    runs: list[dict[str, Any]] = (
        [{"scenario": "profile_base", "slippage": 0.0, "out_of_sample": {"daily_sharpe": 0.01}},
         {"scenario": "profile_stress", "slippage": 0.0, "out_of_sample": {}}]
        if kind == "run" else [{"scenario": "profile_base", "slippage": 0.0}]
    )  # fmt: skip
    db.add(FactoryTrial(strategy_version_id=vid, kind="backtest", settings={}, result={"runs": runs}, verdict="FAIL",
                        row_hash="d" * 64))  # fmt: skip
    db.flush()


def test_f09_complete_data_keep_the_exact_totals(client: TestClient) -> None:
    with _ctx(client).database.session() as db:
        _factory(db)
        ledger = trial_ledger.accounting(db, {}, set())
        assert trial_ledger._factory(db)[0] == trial_ledger._factory_complete(db)[0]
        db.rollback()
    assert ledger["status"] == "complete" and ledger["incomplete"] == []
    assert ledger["n_raw"] == 45 and ledger["n_sel"] == 3  # techi-trial-accounting/2, unchanged
    assert (
        ledger["attempted"]["factory_runs"] == ledger["attempted"]["factory_runs_with_sharpe"] == 45
    )
    assert trial_ledger.binding_n_sel(ledger) == 3


@pytest.mark.parametrize("kind", ["run", "trial"])
def test_f09_a_missing_factory_sharpe_makes_the_binding_basis_incomplete(
    client: TestClient, kind: str
) -> None:
    with _ctx(client).database.session() as db:
        _factory(db)
        _broken_factory(db, kind)
        ledger = trial_ledger.accounting(db, {}, set())
        db.rollback()
    assert ledger["status"] == "incomplete" and ledger["completeness"] == trial_ledger.COMPLETENESS
    assert ledger["attempted"]["factory_runs"] == 45 + (
        2 if kind == "run" else 1
    )  # attempted, tracked separately
    if kind == "run":
        assert (
            ledger["attempted"]["factory_runs_missing_sharpe"]
            and "daily Sharpe" in ledger["incomplete"][0]
        )
    else:
        assert ledger["attempted"]["factory_trials_without_sharpe"]
    with pytest.raises(trial_ledger.IncompleteAccounting):
        trial_ledger.binding_n_sel(ledger)
    dsr = trial_ledger.dsr_at_bases({date(2025, 1, 6) + timedelta(days=d): (d % 5 - 2) / 100 for d in range(30)},
                                    ledger)  # fmt: skip
    assert dsr["available"] is False and dsr["status"] == "incomplete"


def test_f09_a_missing_table_is_incomplete_never_zero_and_never_rolls_back_the_caller(
    client: TestClient,
) -> None:
    with _ctx(client).database.session() as db:
        _factory(db)
        db.execute(text("ALTER TABLE evolution_members RENAME TO evolution_members_gone"))
        ledger = trial_ledger.accounting(db, {}, set())
        assert (
            db.get(FactoryStrategyVersion, f"{0:064x}") is not None
        )  # the caller's work is still there
        db.rollback()
    assert (
        ledger["status"] == "incomplete" and "evolution members unreadable" in ledger["incomplete"]
    )
    assert ledger["n_sel"] == 3  # a lower bound, flagged; never a binding basis


@pytest.mark.parametrize(
    ("target", "reasons"),
    [
        ("evolution_members", 1),
        ("config_versions", 3),  # v03.24.1: validation, factor and confirmatory looks all read it by column
        ("strategy_holdout_evaluations", 1),
    ],
)
def test_f09_a_transient_read_error_is_incomplete(client: TestClient, target: str, reasons: int) -> None:
    with _ctx(client).database.session() as db:
        real = db.execute

        def flaky(statement: Any, *args: Any, **kw: Any) -> Any:
            if target in str(statement):
                raise OperationalError(
                    str(statement), {}, Exception("server closed the connection")
                )
            return real(statement, *args, **kw)

        db.execute = flaky  # type: ignore[method-assign]
        ledger = trial_ledger.accounting(db, {}, set())
    assert ledger["status"] == "incomplete" and len(ledger["incomplete"]) == reasons
    assert trial_ledger.dsr_at_bases({date(2025, 1, 6) + timedelta(days=d): (d % 5 - 2) / 100 for d in range(30)},
                                     ledger)["available"] is False  # fmt: skip


def test_f09_an_incomplete_ledger_makes_the_validation_g4_unavailable() -> None:
    """The verdict path: G4 unavailable -> INCONCLUSIVE, never a pass at a reduced burden."""
    ledger = {"status": "incomplete", "incomplete": ["evolution members unreadable"], "n_sel": 5}
    g4 = trial_ledger.dsr_at_bases(
        {date(2022, 1, 3) + timedelta(days=d): 0.01 * (d % 3) for d in range(20)}, ledger
    )
    assert g4["available"] is False and "incomplete" in g4["reason"]


# ============================================================================ F08
def _path() -> list[tuple[datetime, float]]:
    """A synthetic trade path: a Sunday-evening exit (Monday's session), two exits in one session, an exit after the
    17:00 New York close (next session), a weekend gap and flat sessions."""
    t = lambda s: datetime.fromisoformat(s).replace(tzinfo=UTC)  # noqa: E731
    return [(t("2024-03-03T23:30:00"), 12.0), (t("2024-03-04T14:00:00"), -5.0), (t("2024-03-04T15:00:00"), 7.5),
            (t("2024-03-05T22:30:00"), -20.0), (t("2024-03-08T20:00:00"), 3.0),
            (t("2024-03-13T10:00:00"), 9.0)]  # fmt: skip


def test_f08_the_same_trade_path_gives_the_same_daily_series_from_every_source() -> None:
    start, end = datetime(2024, 3, 1, tzinfo=UTC), datetime(2024, 3, 16, tzinfo=UTC)
    path = _path()
    evidence_rows = [
        {"exit_time": w.isoformat(), "net": f"{n}", "net_value": n, "entry_price": "1"}
        for w, n in path
    ]
    runner_rows = [{"exit_time": w.isoformat().replace("+00:00", "Z"), "net": n} for w, n in path]
    engine_trades = [SimpleNamespace(exit_time=w.isoformat(), net=n) for w, n in path]
    plain = [{"exit": w, "net": n} for w, n in path]
    out = [daily_series.series(src, start=start, end=end) for src in (evidence_rows, runner_rows, engine_trades,
                                                                      plain)]  # fmt: skip
    assert out[0] == out[1] == out[2] == out[3]
    s = out[0]
    assert (
        min(s) == date(2024, 3, 1) and max(s) == date(2024, 3, 15) and len(s) == 11
    )  # Mon-Fri sessions only
    zeros = [d for d, v in s.items() if v == 0.0]
    assert {date(2024, 3, 1), date(2024, 3, 5), date(2024, 3, 7)} <= set(zeros) and len(
        zeros
    ) == 7  # flat = zero
    assert s[date(2024, 3, 4)] == pytest.approx(
        14.5 / 10_000
    )  # Sunday 23:30Z + Monday exits: Monday's session
    assert s[date(2024, 3, 6)] == pytest.approx(
        -20.0 / 10_014.5
    )  # 22:30Z after the 17:00 EST close: next session
    # validation's pooled series IS the common series (frozen techi-validation-pooling/1 output unchanged)
    assert vp.window_daily_returns(plain, first_bar=start, window_end=end) == s
    # the legacy evolution basis differs: money by UTC exit date, exit dates only, no zero sessions
    legacy = daily_series.legacy_utc_net(plain)
    assert len(legacy) == 5 and "2024-03-03" in legacy and all(v != 0 for v in legacy.values())
    report = daily_series.sensitivity(plain, start=start, end=end)
    assert (
        report["common"]["stats"]["observations"] == 11
        and report["legacy"]["stats"]["observations"] == 5
    )
    assert report["common"]["zero_sessions"] == 7 and report["use"].startswith("diagnostic only")


def test_f08_a_capital_basis_scales_returns_but_flat_days_change_the_sharpe() -> None:
    start, end = datetime(2024, 3, 1, tzinfo=UTC), datetime(2024, 3, 16, tzinfo=UTC)
    plain = [{"exit": w, "net": n} for w, n in _path()]
    a = daily_series.series(plain, start=start, end=end, capital=10_000.0)
    b = daily_series.series(
        [{"exit": w, "net": 2 * n} for w, n in _path()], start=start, end=end, capital=20_000.0
    )
    assert a == pytest.approx(b)  # the stated capital basis: scale-free in equity returns
    legacy = daily_series.stats(list(daily_series.legacy_utc_net(plain).values()))
    common = daily_series.stats(list(a.values()))
    assert (
        legacy is not None
        and common is not None
        and legacy["sharpe"] != pytest.approx(common["sharpe"], rel=0.05)
    )
    sens = daily_series.evolution_sensitivity({"m1": daily_series.legacy_utc_net(plain),
                                               "m2": {"2024-03-05": 4.0, "2024-03-12": -1.0, "2024-03-14": 2.5}},
                                              start=start, end=end, n_sel=100)  # fmt: skip
    assert sens["legacy"]["members"] == sens["common_approximate"]["members"] == 2
    assert sens["common_approximate"]["approximation"] == daily_series.APPROXIMATION


# ============================================================================ F11
def _known_risk_trades(scale: float, rs: list[float]) -> list[dict[str, Any]]:
    """Every trade risks ``scale`` account currency: entry 2000, stop 1995 (5 price units), volume 0.1 lot, money per
    price unit per lot = scale / 0.5; gross = net (no costs)."""
    vpp = scale / 0.5
    out = []
    for r in rs:
        move = r * 5.0
        out.append({"entry_price": 2000.0, "stop": 1995.0, "exit_price": 2000.0 + move, "volume": 0.1,
                    "gross": move * 0.1 * vpp, "net": r * scale})  # fmt: skip
    return out


def test_f11_a_known_risk_scale_distinguishes_currency_from_r() -> None:
    rs = [(-1.0 if k % 3 == 0 else 1.0) * (1 + (k % 4) / 4) for k in range(120)]
    small, large = _known_risk_trades(50.0, rs), _known_risk_trades(200.0, rs)
    assert vp.r_multiples(small) == pytest.approx(rs) == vp.r_multiples(large)
    assert vp.r_multiples(small, value_per_price=100.0) == pytest.approx(
        rs
    )  # explicit contract money per price
    r_sd = statistics.stdev(rs)
    rep_small = vp.power_report(100, net_sd=statistics.stdev(t["net"] for t in small), r_sd=r_sd)
    rep_large = vp.power_report(100, net_sd=statistics.stdev(t["net"] for t in large), r_sd=r_sd)
    assert rep_small["r"]["mde"] == rep_large["r"]["mde"]  # R is scale free
    assert rep_large["currency"]["mde"] == pytest.approx(4 * rep_small["currency"]["mde"], rel=1e-4)
    assert (
        rep_small["currency"]["units"] == "account currency per trade"
        and rep_small["r"]["units"] == "R per trade"
    )
    # the audit's reference values at s = 1R: n = 100 -> about 0.251 R
    assert vp.power_report(100, net_sd=None, r_sd=1.0)["r"]["mde"] == pytest.approx(
        0.251, abs=0.002
    )


def test_f11_dependence_lowers_the_effective_sample_and_raises_the_mde() -> None:
    rep = vp.power_report(200, net_sd=50.0, r_sd=1.0, rho_observed=0.3)
    rows = {row["rho"]: row for row in rep["dependence"]["sensitivity"]}
    assert set(vp.DEPENDENCE_RHOS) | {0.3} == set(rows)
    assert rows[0.0]["n_eff"] == 200 and rows[0.5]["n_eff"] == 66 and rows[0.3]["n_eff"] == 107
    assert rows[0.0]["mde_r"] < rows[0.25]["mde_r"] < rows[0.5]["mde_r"]
    assert rep["use"] == "reported only; never used to pass"
    xs = [1.0, 1.0, -1.0, -1.0] * 10
    assert vp.lag1_autocorrelation(xs) is not None and vp.lag1_autocorrelation([1.0] * 3) is None


def test_f11_the_recorded_protocol_power_block_is_unchanged_and_labelled() -> None:
    p = _protocol(b"a", b"b")
    assert set(p["power"]) == {
        "trades_per_open_market_day",
        "windows",
        "expected_pooled_trades",
        "minimum_detectable_expectancy",
        "test",
        "use",
    }  # protocol/1 bytes unchanged
    assert "currency" in vp.POWER_V1_UNITS and "not R" in vp.POWER_V1_UNITS


# ============================================================================ F12
def test_f12_the_burn_register_tags_reused_windows_and_checks_disjointness(
    client: TestClient,
) -> None:
    from maq_api.evolution import controller

    assert burn_register.SEARCH_END == controller.SEARCH_END
    with _ctx(client).database.session() as db:
        empty = burn_register.register(db)
        for k, (a, b) in enumerate((("2025-02-03", "2025-03-03"), ("2025-04-01", "2025-05-01"),
                                    ("2024-05-01", "2024-06-01"))):  # fmt: skip
            db.add(ResearchJob(kind="screen", spec={"purpose": "selection" if k < 2 else "search",
                               "window": {"start": f"{a}T00:00:00+00:00", "end": f"{b}T00:00:00+00:00"}},
                               spec_sha256=f"{k:064x}", state="succeeded"))  # fmt: skip
        db.flush()
        view = burn_register.register(db)
        db.rollback()
    tags = burn_register.tags(view)
    assert (
        tags["dev-selection-2025"] == "repeatedly_used" and tags["dev-search-2024"] == "used_once"
    )
    assert tags["factory-oos-burned"] == "burned" and tags["V1"] == tags["V2"] == "independent"
    assert burn_register.tags(empty)["dev-selection-2025"] == "unused"
    sel = next(e for e in view["windows"] if e["id"] == "dev-selection-2025")
    assert sel["reads_by_kind"]["selection"] == 2 and sel["looks"] == {"sf2_selection_looks": 0}
    assert (
        view["disjointness"]["disjoint"] is True and view["disjointness"]["static_overlaps"] == []
    )
    assert all(
        e["independent_read_eligible"]
        for e in view["windows"]
        if e["role"] == "independent_validation"
    )
    assert "dev-selection-2025" in burn_register.repeated(view) and len(view["sha256"]) == 64
    assert view["register_sha256"] == spans.active_register_sha256()


def test_f12_a_selection_read_inside_v_is_listed_as_a_disjointness_failure(
    client: TestClient,
) -> None:
    with _ctx(client).database.session() as db:
        db.add(ResearchJob(kind="screen", spec={"purpose": "selection", "window": {
            "start": "2022-06-01T00:00:00+00:00", "end": "2022-07-01T00:00:00+00:00"}},
            spec_sha256="7" * 64, state="succeeded"))  # fmt: skip
        db.flush()
        view = burn_register.register(db)
        db.rollback()
    v1 = next(e for e in view["windows"] if e["id"] == "V1")
    assert v1["tag"] == "exposed" and v1["independent_read_eligible"] is False
    assert (
        view["disjointness"]["disjoint"] is False
        and "V1" in view["disjointness"]["selection_reads_in_independent_windows"]
    )


def test_the_shipped_thresholds_are_unchanged() -> None:
    assert trial_ledger.G4_MIN_DSR == vp.G4_MIN_DSR == 0.95
    assert vp.MIN_WINDOW_TRADES == 30 and vp.G3_MAX_DRAWDOWN == 0.10
