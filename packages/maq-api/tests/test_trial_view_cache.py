"""AQ perf (v03.13.1): GET /research/campaigns keeps ``trial_view`` while its inputs are unchanged
(``campaigns.trial_view_memo``). The kept view equals a fresh ``trial_view``; every kind of input change invalidates
it; the list response stays byte for byte the same."""

# ruff: noqa: F811 (the imported lab fixture is a test parameter)
from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.db.models import (
    ConfigVersion,
    FactoryStrategyVersion,
    FactoryTrial,
    ResearchEvidenceTrade,
    StrategyHoldoutEvaluation,
)
from maq_api.research import campaigns
from maq_api.services import research_experiments as exps

from .test_research_campaigns import lab  # noqa: F401 (the lab fixture)
from .test_research_campaigns_list import LIST, _earlier_body, _make
from .test_trial_accounting_v2 import _evidence, _factory

FIRST_SESSION = datetime(2024, 3, 4, 10, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _empty_memo() -> Iterator[None]:
    campaigns._TRIAL_MEMO.clear()
    yield
    campaigns._TRIAL_MEMO.clear()


@pytest.fixture
def spy(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Counts the computations of ``trial_view`` behind the memo."""
    calls: list[int] = []
    real = campaigns.trial_view

    def counted(session: Any) -> dict[str, Any]:
        calls.append(1)
        return real(session)

    monkeypatch.setattr(campaigns, "trial_view", counted)
    return calls


def _db(client: TestClient) -> Any:
    return client.app.state.context.database  # type: ignore[attr-defined]


def _trade(eid: str, seq: int, side: str = "buy", net: float = 10.0) -> ResearchEvidenceTrade:
    entry = FIRST_SESSION + timedelta(days=seq)
    values = {"trade_id": f"t{seq}", "side": side, "entry_time": entry.isoformat(), "entry_price": "2000",
              "exit_time": (entry + timedelta(hours=2)).isoformat(), "exit_price": "2001", "volume": "0.1",
              "stop": "1990", "target": "2010", "entry_reason": "", "exit_reason": "", "gross": str(net),
              "commission": "0", "swap": "0", "spread_cost": "0", "slippage_cost": "0", "net": str(net),
              "mfe": "", "mae": ""}  # fmt: skip
    return ResearchEvidenceTrade(evidence_id=eid, seq=seq, **values)


def _record(db: Any, eid: str, version: str, trades: int = 12) -> None:
    _evidence(db, eid, version)
    for seq in range(trades):
        db.add(_trade(eid, seq, net=10.0 if (seq * 7 + len(version)) % 3 else -8.0))
    db.flush()


def _experiment(db: Any, key: str, version: int, trials: list[dict[str, str]]) -> None:
    db.add(ConfigVersion(kind=exps.KIND, doc_key=key, version=version, status="published",
                         content={"trials": trials}, content_sha256=f"{version:064x}"))  # fmt: skip
    db.flush()


def _populate(client: TestClient) -> None:
    """A synthetic lab: three factory trials (15 runs each), four research records with trades, one experiment."""
    with _db(client).session() as db:
        _factory(db, 3)
        for k in range(4):  # records a..d ("e" is the new record of the invalidation tests)
            _record(db, f"{k + 10:x}" * 64, f"{k % 2 + 1}" * 64)
        _experiment(db, "exp-a", 1, [{"kind": "stress_scenario", "evidence_id": "b" * 64}])


def _fresh(client: TestClient) -> dict[str, Any]:
    with _db(client).session() as db:
        return campaigns.trial_view(db)


def _memo(client: TestClient) -> dict[str, Any]:
    with _db(client).session() as db:
        return campaigns.trial_view_memo(db)


def test_the_memo_equals_a_fresh_trial_view_and_is_computed_once(
    client: TestClient, spy: list[int]
) -> None:
    _populate(client)
    first = _memo(client)
    assert first == _fresh(client) and first["n_raw"] > 0 and first["n_sel"] > 0
    assert len(spy) == 2  # the memo's computation and the fresh one
    for _ in range(3):
        assert _memo(client) == first
    assert len(spy) == 2  # kept: not recomputed
    returned = _memo(client)
    returned["n_raw"] = -1  # a caller's change never reaches the kept view
    assert _memo(client) == first


Change = Callable[[Any], None]
CHANGES: dict[str, Change] = {
    "new research evidence": lambda db: _record(db, "e" * 64, "3" * 64),
    "new research evidence without trades": lambda db: _evidence(db, "e" * 64, "3" * 64),
    "new factory strategy version": lambda db: db.add(FactoryStrategyVersion(
        id="f" * 64, strategy_id="SF-T-9", version_label="0.1", status="RESEARCH", engine="agent_quant_mt5",
        instrument="XAUUSD", timeframe="M5", spec={}, source_file="x.yaml")),
    "new trade of a record (makes it refuse)": lambda db: db.add(_trade("a" * 64, 99, side="bogus")),
    "new factory trial": lambda db: _factory_trial(db),
    "new technical rerun": lambda db: _experiment(db, "exp-b", 1, [{"kind": "technical_rerun",
                                                                    "evidence_id": "c" * 64}]),
    "new stress scenario version": lambda db: _experiment(db, "exp-a", 2, [
        {"kind": "stress_scenario", "evidence_id": "b" * 64},
        {"kind": "stress_scenario", "evidence_id": "d" * 64}]),
    "new methodology re-evaluation": lambda db: _experiment(db, "exp-c", 1, [
        {"kind": "methodology_reevaluation", "evidence_id": "e" * 64}]),
    "hold-out look": lambda db: db.add(StrategyHoldoutEvaluation(
        strategy_version_id=f"{0:064x}", kind="claimed", actor="test", details={})),
}  # fmt: skip


def _factory_trial(db: Any) -> None:
    runs = [{"scenario": "profile_base", "slippage": 0.0, "out_of_sample": {"daily_sharpe": 0.05}}]
    db.add(FactoryTrial(strategy_version_id=f"{1:064x}", kind="backtest", settings={}, result={"runs": runs},
                        verdict="FAIL", row_hash="9" * 64))  # fmt: skip


@pytest.mark.parametrize("change", list(CHANGES))
def test_every_input_change_invalidates_the_memo(
    client: TestClient, spy: list[int], change: str
) -> None:
    _populate(client)
    if change == "new methodology re-evaluation":
        with _db(client).session() as db:
            _record(db, "e" * 64, "3" * 64)
    before = _memo(client)
    assert _memo(client) == before and len(spy) == 1
    with _db(client).session() as db:
        CHANGES[change](db)
    after = _memo(client)
    assert len(spy) == 2, "the change must invalidate the kept view"
    assert after == _fresh(client)
    assert _memo(client) == after and len(spy) == 3  # the fresh one; the new view is kept


def test_counts_move_with_the_inputs(client: TestClient) -> None:
    """The fixtures above really change the ledger (the invalidation tests are not vacuous)."""
    _populate(client)
    base = _memo(client)
    with _db(client).session() as db:
        _factory_trial(db)
    assert (
        _memo(client)["n_raw"] == base["n_raw"] + 1 and _memo(client)["n_sel"] == base["n_sel"] + 1
    )
    with _db(client).session() as db:
        db.add(_trade("a" * 64, 99, side="bogus"))  # the record now refuses: not a trial any more
    assert _memo(client)["n_raw"] == base["n_raw"]


def test_another_database_never_sees_the_kept_view(
    make_client: Callable[..., TestClient], spy: list[int], tmp_path: Path
) -> None:
    one = make_client()
    _populate(one)
    _memo(one)
    other = make_client(authenticated=False, database_url=f"sqlite:///{tmp_path / 'other.db'}")
    assert _memo(other) == _fresh(other) != _fresh(one)
    assert len(spy) == 4


def test_a_view_is_not_kept_when_an_input_changes_during_its_computation(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _populate(client)
    real = campaigns.trial_view
    calls: list[int] = []

    def racing(session: Any) -> dict[str, Any]:
        calls.append(1)
        view = real(session)
        if len(calls) == 1:  # another request commits a new factory trial meanwhile
            with _db(client).session() as db:
                _factory_trial(db)
        return view

    monkeypatch.setattr(campaigns, "trial_view", racing)
    _memo(client)
    assert campaigns._TRIAL_MEMO.entry is None
    assert _memo(client) == real_view(client, real) and len(calls) == 2


def real_view(client: TestClient, real: Callable[[Any], dict[str, Any]]) -> dict[str, Any]:
    with _db(client).session() as db:
        return real(db)


def test_concurrent_requests_compute_once(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _populate(client)
    real = campaigns.trial_view
    started, release = threading.Event(), threading.Event()
    calls: list[int] = []

    def slow(session: Any) -> dict[str, Any]:
        calls.append(1)
        started.set()
        release.wait(5)
        return real(session)

    monkeypatch.setattr(campaigns, "trial_view", slow)
    results: list[dict[str, Any]] = []
    threads = [threading.Thread(target=lambda: results.append(_memo(client))) for _ in range(4)]
    threads[0].start()
    started.wait(5)
    for t in threads[1:]:
        t.start()
    release.set()
    for t in threads:
        t.join(10)
    assert len(results) == 4 and all(r == results[0] for r in results)
    assert len(calls) == 1


def test_the_list_response_is_byte_identical_with_the_memo(
    client: TestClient, lab: dict[str, Any], spy: list[int]
) -> None:
    _make(client, lab, 2)
    _populate(client)
    cold = client.get(LIST)
    warm = client.get(LIST)
    assert cold.status_code == warm.status_code == 200
    assert (
        cold.content == warm.content == _earlier_body(client)
    )  # _earlier_body: the uncached trial_view
    assert cold.headers["etag"] == warm.headers["etag"]
    assert len(spy) == 2  # the cold request and _earlier_body; the warm one used the kept view
    again = client.get(LIST, headers={"If-None-Match": warm.headers["etag"]})
    assert again.status_code == 304 and len(spy) == 2
    paged = client.get(LIST, params={"limit": 1, "include_config": "false"})
    assert paged.json()["trial_accounting"] == warm.json()["trial_accounting"] and len(spy) == 2
    with _db(client).session() as db:
        _factory_trial(db)
    changed = client.get(LIST)
    assert (
        changed.content == _earlier_body(client) and changed.headers["etag"] != warm.headers["etag"]
    )


def test_an_unknown_holdout_count_is_never_memoised(client: TestClient, spy: list[int],
                                                    monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    """SF21-R1 (R-1): a failed hold-out read (None) must not keep a view: the next request recomputes."""
    from maq_api.research import trial_ledger

    _populate(client)
    monkeypatch.setattr(trial_ledger, "_holdout_looks", lambda session: None)
    _memo(client)
    _memo(client)
    assert len(spy) == 2  # computed twice: nothing was kept
