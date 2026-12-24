"""The campaign page's N_raw / N_sel (``ledger_cache.counts``) are exactly the ledger's (``trial_ledger.accounting``), and only
a new record's trades are read. The api process gives waiting threads (the engines) their turn early."""

from __future__ import annotations

import sys
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api import cli
from maq_api.db.models import EvolutionGeneration, EvolutionMember
from maq_api.research import campaigns, ledger_cache, trial_ledger
from maq_api.routes import research_learning

from .test_research_campaigns import lab  # noqa: F401 (the lab fixture)
from .test_trial_view_cache import CHANGES, _db, _experiment, _populate, _record


def _both(client: TestClient) -> tuple[dict[str, Any], dict[str, Any]]:
    with _db(client).session() as db:
        full = ledger_cache.compute(db)
        view = campaigns.trial_view(db)
        assert view.keep is ledger_cache.readable(full)  # type: ignore[attr-defined]
        return dict(view), {k: full[k] for k in ("n_raw", "n_sel", "binding", "format")}


@pytest.fixture(autouse=True)
def _empty() -> None:
    ledger_cache.clear()


@pytest.mark.parametrize("change", [None, *CHANGES])
def test_the_counts_are_the_ledgers(client: TestClient, change: str | None) -> None:
    _populate(client)
    before, full = _both(client)
    assert before == full and full["n_raw"] > full["n_sel"] > 0
    with _db(client).session() as db:
        if change == "new methodology re-evaluation":
            _record(db, "e" * 64, "3" * 64)
        if change is not None:
            CHANGES[change](db)
    after, full = _both(client)
    assert after == full


def test_reevaluations_count_once_for_a_version_without_a_unit(client: TestClient) -> None:
    _populate(client)
    with _db(client).session() as db:
        for key in "ef":
            _record(
                db, key * 64, "9" * 64
            )  # two re-evaluations of one version that has no other unit
        _experiment(
            db,
            "exp-r",
            1,
            [{"kind": "methodology_reevaluation", "evidence_id": k * 64} for k in "efa"],
        )
    counts, full = _both(client)
    assert counts == full


def test_evolution_members_and_selection_looks(client: TestClient) -> None:
    _populate(client)
    base, _ = _both(client)
    with _db(client).session() as db:
        db.add(EvolutionGeneration(campaign_key="rc-9001", generation=1, kind="selection", seed="s", ledger={}, stats={},
                                   population=[{"key": "m1", "selected": True}, {"key": "m2"}]))  # fmt: skip
        for campaign, key in (
            ("rc-9001", "m1"),
            ("rc-9001", "m2"),
            ("rc-9002", "m1"),
        ):  # m1 is screened twice
            db.add(EvolutionMember(campaign_key=campaign, member_key=key, version_id=key * 32, generation=0, niche="n",
                                   origin="random", parents=[], spec={}, status="screened", metrics={}))  # fmt: skip
    counts, full = _both(client)
    assert counts == full
    assert counts["n_sel"] == base["n_sel"] + 2 and counts["n_raw"] == base["n_raw"] + 4


def test_an_unreadable_input_is_never_kept(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _populate(client)
    for name in ("_evolution_counts", "_holdout_looks", "_validation_looks_complete", "_factor_looks",
                 "_confirmatory_looks"):  # fmt: skip
        with monkeypatch.context() as m, _db(client).session() as db:
            m.setattr(trial_ledger, name, lambda _session: None)
            assert campaigns.trial_view(db).keep is False, name  # type: ignore[attr-defined]


def test_only_a_new_records_trades_are_read(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _populate(client)
    read: list[str] = []
    real = research_learning._rows

    def rows(db: Any, evidence_id: str) -> Any:
        read.append(evidence_id)
        return real(db, evidence_id)

    monkeypatch.setattr(research_learning, "_rows", rows)
    with _db(client).session() as db:
        campaigns.trial_view(db)
        assert len(read) == 4
        read.clear()
        campaigns.trial_view(db)
        assert read == []
        _record(db, "e" * 64, "3" * 64)
        campaigns.trial_view(db)
        assert read == ["e" * 64]


def test_the_page_never_computes_the_ledgers_statistics(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _populate(client)

    def refused(*_: Any, **__: Any) -> Any:
        raise AssertionError("the campaign list computed the whole ledger")

    monkeypatch.setattr(trial_ledger, "accounting", refused)
    with _db(client).session() as db:
        assert campaigns.trial_view_memo(db)["n_sel"] > 0


def test_the_server_gives_waiting_threads_their_turn_early() -> None:
    assert sys.getswitchinterval() / 5 > cli.SWITCH_INTERVAL_S
