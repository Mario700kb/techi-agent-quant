"""OD-39 / OD-40 / OD-41 (2026-12-04): techi-trial-accounting/2, the session calendar and the stage policy."""

from __future__ import annotations

import math
import statistics
from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient

from maq_api.db.models import FactoryStrategyVersion, FactoryTrial
from maq_api.research import qualification, trial_ledger
from maq_markets import sessions
from maq_markets.backtest.metrics import expected_max_sharpe

SCENARIOS = [(p, s) for p in ("profile_base", "profile_stress", "flat_0.15", "flat_0.20", "flat_0.25")
             for s in (0.0, 0.1, 0.3)]  # fmt: skip
BASE = [
    -0.0948,
    -0.1379,
    -0.172,
    0.061,
    -0.0434,
    -0.0696,
    0.033,
    -0.0766,
    0.0521,
    -0.0132,
    -0.0437,
    0.096,
    -0.0405,
    0.0093,
    0.08,
    -0.0927,
    0.1036,
    -0.0489,
]  # recorded OOS base-run daily SR of the 18 factory versions


def _required(n: int, v: float, t: int = 274) -> float:
    lo, hi = 0.0, 3.0
    for _ in range(100):
        mid = (lo + hi) / 2
        z = (mid - expected_max_sharpe(n, v)) * math.sqrt(t - 1) / math.sqrt(1 + mid * mid / 2)
        lo, hi = (mid, hi) if statistics.NormalDist().cdf(z) < 0.95 else (lo, mid)
    return hi


def test_the_reported_and_the_corrected_g4_bars_reproduce() -> None:
    """The G4 resolution numbers: N 271 / V 0.00934 -> 6.03 per year; N 19 / base variance -> 4.00 per year."""
    assert round(_required(271, 0.00934) * math.sqrt(252), 2) == 6.03
    assert round(_required(270, 0.00830) * math.sqrt(252), 2) == 5.77
    assert round(_required(19, statistics.variance(BASE)) * math.sqrt(252), 2) == 4.0
    assert round(_required(25, statistics.variance(BASE)) * math.sqrt(252), 2) == 4.16


def _factory(db: Any, n_versions: int = 3) -> None:
    for k in range(n_versions):
        vid = f"{k:064x}"
        db.add(FactoryStrategyVersion(id=vid, strategy_id=f"SF-T-{k}", version_label="0.1", status="RESEARCH",
                                      engine="agent_quant_mt5", instrument="XAUUSD", timeframe="M5", spec={},
                                      source_file="x.yaml"))  # fmt: skip
        runs = [
            {"scenario": p, "slippage": s, "out_of_sample": {"daily_sharpe": BASE[k] - 0.01 * i}}
            for i, (p, s) in enumerate(reversed(SCENARIOS))
        ]  # the base run is the LAST recorded run here
        db.add(
            FactoryTrial(
                strategy_version_id=vid,
                kind="backtest",
                settings={},
                result={"runs": runs},
                verdict="FAIL",
                row_hash=f"{k:064x}"[::-1],
            )
        )
    db.flush()


def test_a_factory_trial_is_one_selection_unit_with_its_base_run(client: TestClient) -> None:
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        _factory(db)
        ledger = trial_ledger.accounting(db, {}, set())
        db.rollback()
    assert ledger["format"] == "techi-trial-accounting/2" and ledger["binding"] == "N_sel"
    assert (
        ledger["n_raw"] == 45 and ledger["components"]["factory_runs"] == 45
    )  # 3 versions x 15 runs: history kept
    assert ledger["n_sel"] == 3 and ledger["selection"]["factory_trials"] == 3
    units = ledger["selection"]["units"]
    assert [u["sharpe"] for u in units] == [
        BASE[0] - 0.14,
        BASE[1] - 0.14,
        BASE[2] - 0.14,
    ]  # the base run, not the best
    assert all(u["representative"] == "profile_base/slippage 0.0" for u in units)
    assert "OD-17 A" in ledger["superseded"]


def _returns(seed: int) -> dict[date, float]:
    base = date(2025, 1, 6)
    return {base + timedelta(days=d): ((d * 7 + seed * 13) % 11 - 5) / 1000 for d in range(40)}


def test_stress_scenarios_and_reruns_are_executions_not_selection_trials(
    client: TestClient,
) -> None:
    gating, stress, rerun, other = "a" * 64, "b" * 64, "c" * 64, "d" * 64
    research = {gating: _returns(1), stress: _returns(2), rerun: _returns(1), other: _returns(3)}
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        ledger = trial_ledger.accounting(db, research, reruns={rerun}, stress={stress})
    assert (
        ledger["components"]["research_trials"] == 3
    )  # N_raw: every execution except a technical rerun
    assert (
        ledger["n_sel"] == 2 and ledger["selection"]["research_units"] == 2
    )  # the gating record and the other one
    assert ledger["selection"]["stress_scenarios_not_counted"] == 1
    dsr = trial_ledger.dsr_at_bases(_returns(4), ledger)
    assert (
        dsr["binding_basis"] == "N_sel"
        and dsr["n_sel"] == 2
        and dsr["methodology"] == "techi-trial-accounting/2"
    )


def test_sessions_close_at_17_new_york_and_sunday_opens_count_for_monday() -> None:
    assert sessions.session_date(datetime(2025, 3, 2, 23, 0, tzinfo=UTC)) == date(
        2025, 3, 3
    )  # Sunday open -> Monday
    assert sessions.session_date(datetime(2025, 3, 3, 22, 30, tzinfo=UTC)) == date(
        2025, 3, 4
    )  # 17:30 EST
    assert sessions.session_date(datetime(2025, 3, 3, 21, 30, tzinfo=UTC)) == date(
        2025, 3, 3
    )  # 16:30 EST
    assert sessions.last_session_before(datetime(2025, 3, 7, 23, 59, tzinfo=UTC)) == date(
        2025, 3, 7
    )  # Friday night
    assert sessions.session_date(datetime(2025, 7, 7, 20, 30, tzinfo=UTC)) == date(
        2025, 7, 7
    )  # 16:30 EDT
    assert sessions.ANNUALIZATION_SESSIONS == 252


def test_research_daily_returns_include_sessions_without_exits() -> None:
    trades = [{"exit": datetime(2025, 3, 3, 14, tzinfo=UTC), "net": 100.0},
              {"exit": datetime(2025, 3, 6, 14, tzinfo=UTC), "net": -50.0}]  # fmt: skip
    window = (datetime(2025, 3, 3, tzinfo=UTC), datetime(2025, 3, 8, tzinfo=UTC))
    out = trial_ledger.daily_returns(trades, window=window)
    assert list(out) == [
        date(2025, 3, d) for d in (3, 4, 5, 6, 7)
    ]  # Monday to Friday, no weekend session
    assert out[date(2025, 3, 4)] == 0.0 and out[date(2025, 3, 5)] == 0.0
    assert math.isclose(out[date(2025, 3, 3)], 0.01) and math.isclose(
        out[date(2025, 3, 6)], -50 / 10_100
    )


def _record(eid: str, span: str, expectancy: float = 2.0, drawdown: float = 500.0, trades: int = 150,
            parent: str | None = None, g2: float | None = None) -> dict[str, Any]:  # fmt: skip
    return {"evidence_id": eid, "metrics": {"expectancy": expectancy, "max_drawdown": drawdown}, "trades": trades,
            "net": 300.0, "data_authorization": "authorized_dev", "spans": [span], "parent": parent,
            "benchmark_p95": g2}  # fmt: skip


def test_stages_need_every_required_gate_and_g4_is_diagnostic_before_formal_paper() -> None:
    dev, stress = "a" * 64, "b" * 64
    common = {"stress": {stress}, "executions": 2, "selection_trials": 1, "dsr": {"dsr_n_sel": 0.2}}
    no_g2 = qualification.assess(
        "v", [_record(dev, "xauusd-factory-is")], lifecycle_state="registered", **common
    )
    assert (
        no_g2["stage"] == "research_eligible"
        and no_g2["next_blocked_by"] == "development: incomplete"
    )
    ok = qualification.assess("v", [_record(dev, "xauusd-factory-is", g2=100.0),
                                    _record(stress, "xauusd-factory-is", parent=dev, g2=100.0)],
                              lifecycle_state="registered", **common)  # fmt: skip
    assert ok["stage"] == "development_candidate" and ok["g4"]["role"] == "diagnostic"
    assert (
        ok["exploratory_paper"]["eligible"] is False
        and ok["qualification"] == "not financially qualified"
    )
    failing_stress = qualification.assess("v", [_record(dev, "xauusd-factory-is", g2=100.0),
                                                _record(stress, "xauusd-factory-is", expectancy=-1.0, parent=dev,
                                                        g2=100.0)], lifecycle_state="registered", **common)  # fmt: skip
    assert (
        failing_stress["stage"] == "research_eligible"
    )  # conjunctive: the stress scenario must pass too
    robust = qualification.assess("v", [_record(dev, "xauusd-factory-is", g2=100.0),
                                        _record("c" * 64, "xauusd-histdata-d", g2=100.0)],
                                  lifecycle_state="registered", **{**common, "stress": set()})  # fmt: skip
    assert (
        robust["stage"] == "exploratory_paper_eligible"
        and robust["exploratory_paper"]["eligible"] is True
    )
    assert "never submits broker orders" in robust["exploratory_paper"]["label"]
    formal = qualification.assess("v", [], lifecycle_state="qualified_paper_eligible", **common)
    assert formal["stage"] == "formally_qualified_paper" and formal["g4"]["role"] == "mandatory"
    assert qualification.POLICY["controlled_demo_eligible"]["G4"].startswith("mandatory")
    assert all(not a["real_eligible"] for a in (no_g2, ok, robust, formal))
    assert qualification.POLICY["real_eligible"]["execution"] == "prohibited"
