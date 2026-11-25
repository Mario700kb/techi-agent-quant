"""Final verification of ``techi-generator/4`` (2026-11-25): MOCKED provider only, SYNTHETIC data only.

* H1 end to end: pre-registration -> preview -> reservation -> mocked answer -> candidate validation (the H1 exit
  bound, an extra ``timeframe`` key) -> registration -> freeze, every binding recorded, and the frozen records
  immutable (ORM listener and database trigger);
* M15: a mocked answer that sets a timeframe or a time limit outside one M15 day is refused;
* fail closed at pre-registration with nothing written: v4 without a snapshot, v4 with an unrecorded snapshot,
  a research context of another dataset, an H1 template with the M15 snapshot.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from maq_api.db.models import (
    BrokerAccount,
    FactoryCampaign,
    FactoryCandidate,
    FactoryCandidateEvent,
    FactoryGenerationRun,
)
from maq_api.factory import campaign as campaigns
from maq_api.factory import dynamic_registry, evidence, generator, mt5_export
from maq_api.factory import market_research as mr
from maq_api.factory.registry import register

from .test_factory_evidence import _record_quotes, export_bytes
from .test_factory_generator import FakeModel, answer, proposal, run
from .test_factory_mtf_campaign import M15, _db, family_setup, prereg, ready_template, snapshot
from .test_factory_sf2c import WEEK, tick_lines
from .test_factory_trial_record import RULE, SERVER

H1 = "SF-XAU-H1-MOM-001"
H1_FILE = "SF-XAU-H1-MOM-001.v0.4.yaml"


def _h1_setup(make_client: Callable[..., TestClient]) -> tuple[TestClient, str, dict[str, Any]]:
    """The H1 v0.4 template, backtest-ready on the test server, and its recorded derived H1 snapshot (an export
    long enough for more than 200 complete in-sample H1 buckets)."""
    client = make_client()
    ctx = client.app.state.context  # type: ignore[attr-defined]
    data, quotes = export_bytes(n=6000)
    with ctx.database.session() as db:
        version, _ = register(db, Path(ctx.settings.config_dir), H1_FILE, "op")
        db.add(BrokerAccount(label="gw", server=SERVER, login="1000001", account_kind="demo",
                             is_active=True, status="connected"))  # fmt: skip
        _record_quotes(db, quotes)
        evidence.mt5_evidence(db, version.id, data, "op")
        evidence.broker_costs(db, version.id, server=SERVER, commission_per_lot=0.0, currency="USD",
                              source="broker contract page, test", operator="op")  # fmt: skip
        evidence.timezone_rule(db, version.id, server=SERVER, rule=RULE, source="broker statement, test",
                               operator="op")  # fmt: skip
        evidence.spread_profile_evidence(db, version.id, tick_lines(WEEK), server=SERVER, account_type="standard",
                                         representativeness="confirmed", source="live quote log, test",
                                         operator="op")  # fmt: skip
        assert evidence.status(db, version.id, SERVER)["backtest_ready"] is True
        g = mr.gather(
            db, template_version_id=version.id, server=SERVER, program=H1, include_family=True
        )
        snap = mr.build_aggregated(mt5_export.parse(data), g["rule"], "H1", server=SERVER,
                                   template_version_id=version.id, spec=g["spec"], profile_row=g["profile_row"],
                                   broker_costs_row=g["broker_costs_row"], trials=g["trials"])  # fmt: skip
        mr.record(db, snap, template_version_id=version.id, operator="op")
        return client, version.id, snap


def _campaigns(client: TestClient) -> int:
    with _db(client).session() as db:
        return int(db.scalar(select(func.count()).select_from(FactoryCampaign)) or 0)


def test_an_h1_campaign_runs_end_to_end_bound_frozen_and_immutable(
    make_client: Callable[..., TestClient],
) -> None:
    client, h1_version, snap = _h1_setup(make_client)
    with _db(client).session() as db:
        camp = campaigns.create(db, prereg(h1_version, snap, name="camp-h1", program=H1), "op")
        pre = camp.preregistration
        g = pre["generator"]
        assert (g["version"], g["timeframe"], g["bar_minutes"], g["research_format"], g["strategy_format"]) == (
            "techi-generator/4", "H1", 60, "techi-market-research/2", "techi-strategy/1")  # fmt: skip
        assert g["bars_basis"] == "derived_from_m5_not_broker_verified"
        assert g["bars_sha256"] == snap["source"]["aggregation"]["bars_sha256"]
        assert (
            g["system_prompt_sha256"]
            == hashlib.sha256(generator.system_mtf("H1").encode()).hexdigest()
        )
        assert pre["exit_bounds"]["max_bars"] == [1, 24]  # one day of H1 bars
        assert (
            pre["research_snapshot"]["sha256"] == mr.sha256(snap)
            and pre["research_snapshot"]["row"]
        )
        assert pre["dsr_accounting"]["members"] == list(
            campaigns.PROGRAM_FAMILIES["SF-XAU-MOM-001"]
        )
        assert camp.preregistration_sha256 == campaigns.canonical_sha(pre)
    with _db(client).session() as db:
        pv = generator.preview(db, campaigns.get(db, "camp-h1"))
        db.rollback()
    with _db(client).session() as db:
        assert (
            db.scalar(select(func.count()).select_from(FactoryGenerationRun)) == 0
        )  # the preview wrote nothing
    ok = proposal(
        evidence_refs=["mr:directional_balance"]
    )  # max_bars 24: one H1 day, inside the bound
    too_long = proposal(evidence_refs=["mr:horizons"], exits={"stop_loss_atr": 1.5, "max_bars": 25},
                        entries=[{"side": "sell", "all": [{"op": "lt", "left": "ema20", "right": "ema50"}]}])  # fmt: skip
    other_tf = {**proposal(evidence_refs=["mr:sessions"],
                           entries=[{"side": "buy", "all": [{"op": "gt", "left": "close", "right": "ema50"}]}]),
                "timeframe": "M5"}  # fmt: skip
    model = FakeModel(answer(ok, too_long, other_tf))
    out = run(client, "camp-h1", model)
    assert out["kind"] == "completed" and model.calls == 1
    system, prompt = model.prompts[0]
    assert pv["request"]["system"] == system == generator.system_mtf("H1")
    assert (
        pv["request"]["messages"] == [{"role": "user", "content": prompt}] and pv["sent"] is False
    )
    assert prompt.startswith('TIMEFRAME = "H1"\nBAR_MINUTES = 60\nBARS_PER_DAY = 24\n')
    assert [c["status"] for c in out["candidates"]] == ["accepted", "refused", "refused"]
    assert any(
        "max_bars outside the campaign bounds [1, 24]" in p
        for p in out["candidates"][1]["problems"]
    )
    assert any(p.startswith("format: timeframe:") for p in out["candidates"][2]["problems"])
    with _db(client).session() as db:
        camp = campaigns.get(db, "camp-h1")
        cand = db.scalars(
            select(FactoryCandidate).where(FactoryCandidate.status == "accepted")
        ).one()
        b = cand.research["binding"]
        assert b == {
            **pv["binding"],
            "indicator_definitions": b["indicator_definitions"],
        }  # the preview's binding
        assert (b["generator_version"], b["strategy_format"], b["timeframe"], b["bar_minutes"], b["bars_basis"]) == (
            "techi-generator/4", "techi-strategy/1", "H1", 60, "derived_from_m5_not_broker_verified")  # fmt: skip
        assert b["template_version_id"] == h1_version and b["dataset_sha256"] == camp.dataset_id
        assert (
            b["research_snapshot_sha256"] == mr.sha256(snap)
            and b["research_format"] == mr.FORMAT_V2
        )
        assert b["bars_sha256"] == snap["source"]["aggregation"]["bars_sha256"]
        assert b["cost_profile"] == snap["source"]["cost_profile"]
        assert b["indicator_definitions_sha256"] == campaigns.canonical_sha(
            campaigns.PARITY_INDICATORS
        )
        assert b["indicator_definitions"] == campaigns.PARITY_INDICATORS
        assert b["preregistration_sha256"] == camp.preregistration_sha256
        assert b["schema_sha256"] == generator.schema_sha256("techi-generator/4")
        assert cand.spec["timeframe"] == "H1" and cand.strategy_id.startswith(H1 + "-C")
        assert (
            cand.spec["filters"]["rollover"]["before_break_minutes"] >= 60
        )  # the H1 template floor kept
        reg = dynamic_registry.register_campaign(db, "camp-h1", "op")
        assert [c["state"] for c in reg["candidates"]] == ["evidence_checked"], reg
        campaigns.freeze(db, camp, "op")
    # frozen: no second freeze, no further generation, nothing editable
    with _db(client).session() as db:
        camp = campaigns.get(db, "camp-h1")
        with pytest.raises(campaigns.CampaignError, match="already frozen"):
            campaigns.freeze(db, camp, "op")
        with pytest.raises(generator.GenerationError, match="frozen"):
            generator.reserve(db, camp)
    for table, column, value in (("factory_campaigns", "preregistration_sha256", "'" + "0" * 64 + "'"),
                                 ("factory_candidates", "status", "'refused'"),
                                 ("factory_candidate_events", "event", "'unfrozen'")):  # fmt: skip
        with _db(client).session() as db, pytest.raises(Exception, match="append-only"):
            db.execute(text(f"UPDATE {table} SET {column} = {value}"))  # noqa: S608 (constants; the trigger)
    with _db(client).session() as db:
        camp = campaigns.get(db, "camp-h1")
        camp.preregistration = {
            **camp.preregistration,
            "budget": {**camp.preregistration["budget"], "max_calls": 9},
        }
        with pytest.raises(RuntimeError, match="append-only"):
            db.flush()  # the ORM listener
        db.rollback()
    with _db(client).session() as db:
        camp = campaigns.get(db, "camp-h1")
        assert camp.preregistration_sha256 == campaigns.canonical_sha(camp.preregistration)
        assert camp.preregistration["budget"]["max_calls"] == 2
        events = [e.event for e in db.scalars(select(FactoryCandidateEvent).where(
            FactoryCandidateEvent.campaign_id == camp.id, FactoryCandidateEvent.candidate_id.is_(None)))]  # fmt: skip
        assert events == ["frozen"]


def test_an_m15_answer_with_a_timeframe_or_a_time_limit_beyond_one_m15_day_is_refused(
    make_client: Callable[..., TestClient],
) -> None:
    client, _m5, m15_version, data, _ = family_setup(make_client)
    snap = snapshot(client, m15_version, data, "M15")
    with _db(client).session() as db:
        campaigns.create(db, prereg(m15_version, snap), "op")
    sell = [{"side": "sell", "all": [{"op": "lt", "left": "ema20", "right": "ema50"}]}]
    cases = [
        ({**proposal(evidence_refs=["mr:directional_balance"]), "timeframe": "M15"}, "format: timeframe:"),
        ({**proposal(evidence_refs=["mr:horizons"]), "max_bars": 4}, "format: max_bars:"),
        (proposal(evidence_refs=["mr:horizons"], entries=sell, exits={"stop_loss_atr": 1.5, "max_bars": 288}),
         "max_bars outside the campaign bounds [1, 96]"),
        (proposal(evidence_refs=["mr:sessions"], entries=sell, exits={"stop_loss_atr": 1.5, "max_bars": 0}),
         "max_bars outside the campaign bounds [1, 96]"),
    ]  # fmt: skip
    out = run(client, "camp-3", FakeModel(answer(*(c for c, _ in cases))))
    assert [c["status"] for c in out["candidates"]] == ["refused"] * len(cases)
    for result, (_c, why) in zip(out["candidates"], cases, strict=True):
        assert any(p.startswith(why) or why in p for p in result["problems"]), (
            why,
            result["problems"],
        )
    assert out["budget"]["candidates_accepted"] == 0


def test_v4_preregistrations_without_their_own_snapshot_or_dataset_are_refused_and_write_nothing(
    make_client: Callable[..., TestClient],
) -> None:
    client, _m5, m15_version, data, _ = family_setup(make_client)
    snap15 = snapshot(client, m15_version, data, "M15")
    h1_id, _ = ready_template(client, data, H1_FILE)  # backtest-ready: only the snapshot is wrong
    ctx = client.app.state.context  # type: ignore[attr-defined]
    with ctx.database.session() as db:
        other, _ = evidence.register_dataset(db, mt5_export.parse(export_bytes(n=900)[0]), "op")
        other_id = other.id
        # a snapshot that is valid but was never recorded (a dry run)
        g = mr.gather(
            db, template_version_id=m15_version, server=SERVER, program=M15, include_family=True
        )
        dry = mr.build_aggregated(mt5_export.parse(data), g["rule"], "M15", server=SERVER,
                                  template_version_id=m15_version, spec=g["spec"], profile_row=g["profile_row"],
                                  broker_costs_row=g["broker_costs_row"], trials=g["trials"][:0])  # fmt: skip
        assert mr.find(db, mr.sha256(dry)) is None
    pre_holdout = {k: v for k, v in mr.research_context(snap15).items()
                   if k not in ("window", "oos_from_utc", "statistics_bars", "statistics_last_bar_utc")}  # fmt: skip
    before = _campaigns(client)
    cases = [
        # v4 without any snapshot: never the legacy (techi-research-context) research
        (prereg(m15_version, snap15, research_snapshot=None, research_context=pre_holdout),
         "reads a recorded techi-market-research/2 snapshot"),
        (prereg(m15_version, dry), "no recorded market-research snapshot"),
        (prereg(m15_version, snap15, research_context={**mr.research_context(snap15), "dataset": other_id}),
         "not a registered dataset of the server|does not match the pre-registration: dataset"),
        (prereg(h1_id, snap15, program=H1), "does not match the pre-registration: template, timeframe"),
    ]  # fmt: skip
    for body, match in cases:
        with _db(client).session() as db, pytest.raises(campaigns.CampaignError, match=match):
            campaigns.create(db, body, "op")
    assert _campaigns(client) == before  # nothing was recorded
    # the context of another (registered) dataset of the same server is refused by the snapshot check
    with _db(client).session() as db:
        assert evidence.dataset_server(db.get(type(other), other_id)) == SERVER
    assert json.loads(prereg(m15_version, snap15))["generator"] == "techi-generator/4"
