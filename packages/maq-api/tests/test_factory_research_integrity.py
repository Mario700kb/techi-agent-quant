"""v03.4.1 research-integrity hotfix (operator decision 2026-11-24), MOCKED AI answers only.

Reproduces the contamination found before campaign-1: every MT5 analysis snapshot shows the PAPER
account, and its balance contained 18 PAPER trades closed inside the protected hold-out window, so
analyses whose market data lay after the hold-out still carried hold-out information. Covers the
fail-closed account-state rule, missing provenance, the explicit pre-registered exclusion of AI
research (down to the serialized model request), the snapshot's research sources, and the
diversity instructions of the generator prompt."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from maq_api.db.models import AnalysisRun, FactoryCandidate, FactoryGenerationRun, SignalPaperTrade
from maq_api.factory import campaign as campaigns
from maq_api.factory import campaign_results as cr
from maq_api.factory import candidates as cands
from maq_api.factory import dynamic_registry, generator, research

from .test_factory_generator import HOLDOUT, FakeModel, _analysis, answer, prereg, proposal, run
from .test_factory_trial_record import raw, ready_version, record, trial_file

AFTER = HOLDOUT[1] + timedelta(hours=14)  # market data entirely after the hold-out end
REASON = "its snapshot's PAPER account includes trading activity in the hold-out window"


def _trade(opened: datetime, closed: datetime | None, profit: float = -6.777) -> SignalPaperTrade:
    return SignalPaperTrade(instrument="XAUUSD", side="BUY", volume=0.1, entry_price=3500, stop_loss=3490,
                            opened_at=opened, expires_at=opened + timedelta(days=3),
                            status="closed" if closed else "open", closed_at=closed,
                            profit=profit if closed else None, engine="mt5")  # fmt: skip


def _run(snapshot_at: datetime | None) -> AnalysisRun:
    market: dict[str, Any] = {"source": "mt5-gateway", "first_bar_time": (AFTER - timedelta(hours=12)).isoformat(),
                              "last_bar_time": AFTER.isoformat(), "quote_time": AFTER.isoformat()}  # fmt: skip
    if snapshot_at is not None:
        market["snapshot_taken_at"] = snapshot_at.isoformat()
    return AnalysisRun(id="r", source_key="r", source="operator", data_origin="demo", instrument="XAUUSD",
                       timeframe="M15", started_at=AFTER, status="completed", simulated=False,
                       provenance={"market_data": market})  # fmt: skip


def _campaign(make_client: Callable[..., TestClient], **over: Any) -> tuple[TestClient, str]:
    client, version, _data, base = ready_version(make_client)
    record(client, version, raw(trial_file(version, base)))
    with client.app.state.context.database.session() as db:  # type: ignore[attr-defined]
        camp = campaigns.create(db, prereg(version, base["dataset"], **over), "op")
        client.app.state.test_template = (version, base["dataset"])  # type: ignore[attr-defined]
        return client, camp.name


# --------------------------------------------------------------------------- account-state rule
def test_cumulative_account_state_excludes_a_run_whose_market_data_lie_after_the_holdout() -> None:
    run_at = AFTER + timedelta(minutes=1)
    inside = HOLDOUT[1] - timedelta(days=2)
    cases = [
        (
            [_trade(inside, inside + timedelta(hours=2))],
            False,
        ),  # closed inside: in balance and cumulative P&L
        (
            [_trade(HOLDOUT[0] - timedelta(days=1), HOLDOUT[0] + timedelta(hours=1))],
            False,
        ),  # spans the start
        (
            [_trade(inside, None)],
            False,
        ),  # opened inside, still open at the run: a position in the snapshot
        ([_trade(inside, run_at + timedelta(hours=1))], False),  # open at the run, closed later
        (
            [_trade(HOLDOUT[0] - timedelta(days=9), HOLDOUT[0] - timedelta(days=8))],
            True,
        ),  # entirely before
        (
            [_trade(HOLDOUT[1] + timedelta(hours=1), HOLDOUT[1] + timedelta(hours=3))],
            True,
        ),  # entirely after
        (
            [_trade(run_at + timedelta(hours=1), None)],
            True,
        ),  # opened after the run: not in its snapshot
        ([], True),
    ]
    for paper, expected in cases:
        ok, why = research.account_state(run_at, HOLDOUT, paper)
        assert ok is expected, (paper[0].opened_at if paper else None, why)
        if not expected:
            assert why == REASON


def test_missing_or_unprovable_account_provenance_fails_closed() -> None:
    clean: list[SignalPaperTrade] = []
    assert research.account_state(None, HOLDOUT, clean) == (
        False, "account-state provenance not established (no snapshot time)")  # fmt: skip
    before = research.PAPER_ACCOUNT_SNAPSHOT_SINCE - timedelta(minutes=1)
    assert (
        research.account_state(before, HOLDOUT, clean)[0] is False
    )  # DEMO account in the snapshot
    assert research.account_state(AFTER, HOLDOUT, None) == (
        False, "account-state provenance not established (PAPER ledger unreadable)")  # fmt: skip
    # the whole record goes: market-data provenance alone is not enough
    assert research.eligible(_run(None), HOLDOUT, clean, "XAUUSD") == (
        False,
        "market-data provenance not established",
    )  # fmt: skip  (the earlier check already refuses)
    assert (
        research.eligible(_run(AFTER + timedelta(minutes=1)), HOLDOUT, None, "XAUUSD")[0] is False
    )
    assert research.eligible(_run(AFTER + timedelta(minutes=1)), HOLDOUT, clean, "XAUUSD") == (
        True,
        "eligible",
    )


def test_the_eighteen_closed_paper_trades_exclude_every_later_analysis(
    make_client: Callable[..., TestClient],
) -> None:
    """The production case of 2026-11-24: 18 PAPER trades closed inside the hold-out window
    (-121.98 USD in total) sit in the balance every later snapshot showed."""
    client, name = _campaign(make_client, ai_research="eligible_only")
    db = client.app.state.context.database  # type: ignore[attr-defined]
    with db.session() as s:
        _analysis(
            s, "clean-text", AFTER, AFTER + timedelta(hours=12), text="Uptrend holds above EMA50."
        )
        _analysis(
            s,
            "mentions",
            AFTER,
            AFTER + timedelta(hours=13),
            text="Existing SELL remains valid; balance 9774.70.",
        )
        s.flush()
        before = research.build(s, campaigns.get(s, name))["context"]
    # without hold-out trading in the ledger both are eligible: no keyword decides
    assert {a["ref"] for a in before["ai_research"]} == {"ai:o-clean-text", "ai:o-mentions"}
    start = HOLDOUT[1] - timedelta(days=5)
    with db.session() as s:
        for i in range(18):
            opened = start + timedelta(hours=6 * i)
            s.add(_trade(opened, opened + timedelta(hours=2), profit=-121.98 / 18))
        s.flush()
        assert round(sum(p.profit for p in s.scalars(select(SignalPaperTrade))), 2) == -121.98
        after = research.build(s, campaigns.get(s, name))["context"]
    assert after["ai_research"] == [] and after["ai_research_excluded"][REASON] == 2


# --------------------------------------------------------------------------- explicit exclusion
def test_the_preregistered_exclusion_is_the_default_immutable_and_auditable(
    make_client: Callable[..., TestClient],
) -> None:
    client, version, _data, base = ready_version(make_client)
    db = client.app.state.context.database  # type: ignore[attr-defined]
    with db.session() as s:
        a = campaigns.create(s, prereg(version, base["dataset"], name="camp-a"), "op")
        b = campaigns.create(
            s, prereg(version, base["dataset"], name="camp-b", ai_research="eligible_only"), "op"
        )
        assert a.preregistration["ai_research"] == "excluded"  # default, stored explicitly
        assert b.preregistration["ai_research"] == "eligible_only"
        assert a.preregistration_sha256 == campaigns.canonical_sha(a.preregistration)
        assert research.ai_research_policy(a) == "excluded"
        with pytest.raises(campaigns.CampaignError):
            campaigns.create(
                s, prereg(version, base["dataset"], name="camp-c", ai_research="all"), "op"
            )
    body = client.get("/api/v1/factory/research").json()
    view = {c["name"]: c for c in body["campaigns"]}
    assert (
        view["camp-a"]["ai_research"] == "excluded"
        and view["camp-a"]["ai_research_effective"] == "excluded"
    )
    assert view["camp-b"]["ai_research_effective"] == "eligible_only"


def test_an_excluded_campaign_sends_no_analysis_and_nothing_derived_from_one(
    make_client: Callable[..., TestClient],
) -> None:
    client, name = _campaign(make_client)  # ai_research: excluded (default)
    db = client.app.state.context.database  # type: ignore[attr-defined]
    marker = "UNIQUE-ANALYSIS-MARKER-7f3a"
    with db.session() as s:
        _analysis(
            s, "clean", AFTER, AFTER + timedelta(hours=12), text=f"{marker} uptrend above EMA50"
        )
        s.flush()
        assert research.eligible(s.get(AnalysisRun, "clean"), HOLDOUT, [], "XAUUSD")[
            0
        ]  # eligible by itself
    model = FakeModel(answer(proposal(), proposal(family="trend_following", evidence_refs=["ai:o-clean"],
                                                  entries=[{"side": "buy", "all": [{"op": "gt", "left": "close", "right": "ema20"}]}])))  # fmt: skip
    out = run(client, name, model)
    system, prompt = model.prompts[0]
    request = system + "\n" + prompt  # the exact text handed to the provider call
    for forbidden in (
        marker,
        "ai:o-clean",
        "o-clean",
        "ai_research_excluded",
        "uptrend above EMA50",
    ):
        assert forbidden not in request
    assert (
        '\\"ai_research\\":\\"excluded\\"' in prompt
        and "ds:trend_share_ema20_above_ema50" in prompt
    )
    statuses = {c["status"] for c in out["candidates"]}
    assert statuses == {"accepted", "refused"}  # citing the excluded analysis refuses the candidate
    with db.session() as s:
        res = s.scalars(
            select(FactoryGenerationRun).where(FactoryGenerationRun.kind == "reserved")
        ).one()
        assert not any(r.startswith("ai:") for r in res.details["refs"])
        assert (
            "ai_research" not in res.details["context"]
            and "ai_research_excluded" not in res.details["context"]
        )
        refused = s.scalars(
            select(FactoryCandidate).where(FactoryCandidate.status == "refused")
        ).one()
        assert any("ai:o-clean" in p for p in refused.problems), refused.problems
    # control: the same analysis does reach an eligible_only campaign
    version, dataset = client.app.state.test_template  # type: ignore[attr-defined]
    with db.session() as s:
        other = campaigns.create(
            s, prereg(version, dataset, name="camp-open", ai_research="eligible_only"), "op"
        )
        prompt2, _ctx, refs2 = generator.build_prompt(s, other)
    assert marker in prompt2 and "ai:o-clean" in refs2


# --------------------------------------------------------------------------- snapshot
def _two() -> list[dict[str, Any]]:
    return [proposal(), proposal(family="trend_following", entries=[{"side": "buy", "all": [
        {"op": "gt", "left": "close", "right": "ema20"}, {"op": "gt", "left": "ema20", "right": "ema50"}]}],
        exits={"stop_loss_atr": 2.0, "take_profit_atr": 3.0, "max_bars": 36})]  # fmt: skip


def _frozen(make_client: Callable[..., TestClient]) -> tuple[Any, Any]:
    """An excluded (default) campaign, generated with mocked answers, registered and frozen."""
    client, name = _campaign(make_client)
    db = client.app.state.context.database  # type: ignore[attr-defined]
    with db.session() as s:
        _analysis(
            s, "clean", AFTER, AFTER + timedelta(hours=12)
        )  # eligible by itself, still never sent
    assert run(client, name, FakeModel(answer(*_two())))["kind"] == "completed"
    with db.session() as s:
        dynamic_registry.register_campaign(s, name, "op")
        campaigns.freeze(s, campaigns.get(s, name), "op")
    return db, name


def test_the_snapshot_records_the_research_sources(make_client: Callable[..., TestClient]) -> None:
    db, name = _frozen(make_client)
    with db.session() as s:
        cr.take_snapshot(s, name, "enginetest0000", "op")
        stored = cr.snapshot_of(s, name)
    src = stored["snapshot"]["research_sources"]
    assert src["ai_research"] == "excluded" and src["ai_research_refs"] == []
    assert len(src["dataset_statistics"]) == 4 and all(
        r.startswith("ds:") for r in src["dataset_statistics"]
    )
    assert src["exploratory_trials"] and all(r.startswith("tr:") for r in src["exploratory_trials"])
    assert len(src["generation_contexts"]) == 1 and src["generation_contexts"][0]["context_sha256"]
    assert stored["sha256"] == campaigns.canonical_sha(
        stored["snapshot"]
    )  # part of the immutable hash
    body = next(c for c in _overview(db) if c["name"] == name)
    assert body["snapshot"]["research_sources"]["ai_research"] == "excluded"


def _overview(db: Any) -> list[dict[str, Any]]:
    from maq_api.factory import overview

    with db.session() as s:
        return list(overview.build(s)["campaigns"])


def test_a_snapshot_is_refused_when_an_excluded_campaign_holds_ai_research(
    make_client: Callable[..., TestClient],
) -> None:
    db, name = _frozen(make_client)
    with db.session() as s:
        camp = campaigns.get(s, name)
        # a context that held AI research (as an older generator would have sent) cannot be snapshotted
        s.add(FactoryGenerationRun(campaign_id=camp.id, kind="reserved", provider="claude", model="claude-opus-5-5",
                                   details={"refs": ["ai:o-x", "ds:a"], "context": {"ai_research": [{"ref": "ai:o-x"}]}},
                                   cost_usd=0.0, reservation_slot=99))  # fmt: skip
        s.flush()
        with pytest.raises(cr.CampaignRunError, match="excludes AI research"):
            cr.take_snapshot(s, name, "enginetest0000", "op")


# --------------------------------------------------------------------------- diversity
def test_the_generator_asks_for_diverse_hypotheses_within_the_frozen_grammar() -> None:
    system = generator.SYSTEM
    assert "Diversity:" in system
    for direction in ("trend continuation", "momentum", "mean reversion", "volatility-conditioned entries",
                      "session-conditioned entries"):  # fmt: skip
        assert direction in system
    assert "never force a family" in system and "superficial variants" in system
    assert "no other indicators, operators or fields" in system
    # the grammar and the frozen parts are unchanged
    assert set(campaigns.PARITY_INDICATORS) == {"ema20", "ema50", "rsi14", "atr14"}
    assert cands.FAMILIES == ("trend_following", "momentum", "mean_reversion", "pullback", "breakout",
                              "volatility_filtered")  # fmt: skip
    assert campaigns.MAX_CANDIDATES == 10 and campaigns.MAX_CALLS == 2 and campaigns.MAX_USD == 2.0
    assert datetime(2026, 11, 20, tzinfo=UTC) == research.PAPER_ACCOUNT_SNAPSHOT_SINCE
