"""H7 completion (2026-12-07): the M5 scalping research template and the swap / financing model. SYNTHETIC data only,
mocked provider, no paid call.

* Scalping is available only when its real requirements hold: a generator-ready M5 template (registered, its own
  evidence, a techi-market-research/2 snapshot of the export's own M5 bars), a registered dataset that provides AND can
  run M5 (the one compatibility rule), a cost profile with a session spread model and the combined_stress scenario.
* Swing's financing comes only from a DOCUMENTED broker symbol specification (techi-symbol-spec/1 -> the
  techi-financing-model/2 of a cost profile): a constant current-specification assumption, historical rates
  unavailable, labelled in the cost facts, the style record and the staged costs (evidence); a bare assumption is
  refused. Every specification below is invented for the test (server Test-Demo)."""

from __future__ import annotations

import io
import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.db.models import Operator
from maq_api.factory import research_lab
from maq_api.research import campaigns, datasets, importer, styles
from maq_api.services import config_versions as cv
from maq_api.services import research_costs, research_datasets
from maq_api.services import research_financing as fin
from research_engine import engine, runner

from . import test_research_campaigns as _rc
from .test_factory_generator import FakeModel, answer
from .test_factory_mtf_campaign import _db, family_setup, ready_template, snapshot
from .test_research_engine_external import CONTRACT, PROFILE, PROFILE_SHA
from .test_research_factory_integration import MODEL, _child_pre, _limits, _variant
from .test_research_rc2_corrective import _icm

M5_SCALP_FILE = "SF-XAU-M5-MOM-001.v0.5.yaml"
M5_SCALP_ID = "d000408ce4ac194f3c7c0a7714949da1490fe3b2bf81f00939eec4a99962b30c"
#: an invented MT5 symbol specification in the TechiFactoryExport header form (test only)
HEADER = (
    b"# format=techi-mt5-export/1\n# company=Test Broker Ltd\n# server=Test-Demo\n# account_kind=demo\n"
    b"# symbol=XAUUSD\n# timeframe=PERIOD_M5\n# digits=2\n# point=0.0100000000\n# contract_size=100.0000\n"
    b"# tick_size=0.0100000000\n# tick_value=1.0000000000\n# volume_min=0.0100\n# volume_step=0.0100\n"
    b"# currency_profit=USD\n# swap_mode=1\n# swap_long=-40.000000\n# swap_short=12.500000\n"
    b"# swap_rollover3days=3\n# exported_server_time=2026.11.23 17:45:00\n# exported_gmt=2026.11.23 15:45:00\n"
)
#: costs/2 sha256 of the synthetic profile BEFORE the financing model existed (built with the HEAD runner of
#: 2026-12-07): a profile without financing must stay byte for byte the same
EARLIER_COSTS_SHA = {"base": "9207216cf10b737a261588740104a31990f2b238c0d424c5e3893cee74d3f592",
                     "combined_stress": "08cde9862b11f340c7c16887f9e54fdddf514c98424a134657d9efb65283726f"}  # fmt: skip


def _spec(header: bytes = HEADER) -> dict[str, Any]:
    fields, raw = fin.read_header(io.BytesIO(header + b"time,open,high,low,close\n2024.01.02 01:00:00,1,1,1,1\n"))
    return fin.spec_from_header(fields, raw)


def financed_profile(header: bytes = HEADER) -> dict[str, Any]:
    """The synthetic profile + the financing model of the invented specification (as ``build-profile`` makes it)."""
    return fin.with_financing(PROFILE, fin.model(_spec(header)), name="synthetic financed profile")


# ---------------------------------------------------------------------------- techi-symbol-spec/1
def test_the_specification_is_read_from_the_header_only_never_a_bar_row() -> None:
    def lines() -> Iterator[bytes]:
        yield from io.BytesIO(HEADER)
        yield b"time,open,high,low,close\n"
        raise AssertionError("a line after the header was read")

    fields, raw = fin.read_header(lines())
    spec = fin.spec_from_header(fields, raw)
    assert raw == HEADER and spec["swap"] == {"swap_mode": 1, "swap_long": -40.0, "swap_short": 12.5,
                                              "swap_rollover3days": 3}  # fmt: skip
    assert spec["broker"] == {"company": "Test Broker Ltd", "server": "Test-Demo"} and spec["symbol"] == "XAUUSD"
    assert spec["captured_at"] == {"server_time": "2026.11.23 17:45:00", "gmt": "2026.11.23 15:45:00"}
    assert spec["source"]["kind"] == "mt5_export_header" and len(spec["source"]["sha256"]) == 64
    assert fin.spec_problems(spec) == [] and fin.sha256(spec) == fin.sha256(json.loads(json.dumps(spec)))


def test_the_host_command_reads_stdin_unbuffered_and_stops_at_the_first_bar_byte(tmp_path: Path) -> None:
    import os

    path = tmp_path / "export.csv"
    path.write_bytes(HEADER + b"time,open,high,low,close\n2024.01.02 01:00:00,1,1,1,1\n")
    fd = os.open(path, os.O_RDONLY)
    try:
        fields, raw = fin.read_header(fin.unbuffered_lines(fd))
        assert raw == HEADER and fields["swap_long"] == "-40.000000"
        assert os.lseek(fd, 0, os.SEEK_CUR) == len(HEADER) + 1  # the header and ONE byte of the next line
    finally:
        os.close(fd)


def test_a_missing_or_unsupported_field_is_refused_never_estimated() -> None:
    with pytest.raises(fin.FinancingError, match="swap_short") as missing:
        _spec(HEADER.replace(b"# swap_short=12.500000\n", b""))
    assert missing.value.code == "spec_incomplete"
    money = _spec(HEADER.replace(b"# swap_mode=1", b"# swap_mode=4"))
    assert "SYMBOL_SWAP_MODE_CURRENCY_DEPOSIT" in fin.spec_problems(money)[0]
    friday = _spec(HEADER.replace(b"# swap_rollover3days=3", b"# swap_rollover3days=5"))
    assert "friday" in fin.spec_problems(friday, fin.MODEL_V1)[0] and fin.spec_problems(friday) == []  # /2 knows every weekday
    sunday = _spec(HEADER.replace(b"# swap_rollover3days=3", b"# swap_rollover3days=0"))
    assert "sunday" in fin.spec_problems(sunday)[0]
    with pytest.raises(fin.FinancingError) as unsupported:
        fin.model(money)
    assert unsupported.value.code == "spec_unsupported"
    disabled = _spec(HEADER.replace(b"# swap_mode=1", b"# swap_mode=0"))
    assert fin.points(disabled) == (0.0, 0.0)  # a disabled swap charges nothing


def test_the_financing_model_states_its_provenance_and_limitation() -> None:
    spec = _spec()
    block = fin.model(spec)
    assert block["application"] == "constant_current_specification" and block["historical_rates"] == "unavailable"
    assert block["spec_sha256"] == fin.sha256(spec) and block["triple_swap_day"] == "wednesday"
    assert "Test Broker Ltd Test-Demo captured 2026.11.23 15:45:00 GMT" in block["limitation"]
    assert "historical swap rates are unavailable and never estimated" in block["limitation"]
    comps = fin.components(block)
    assert comps["swap_long_points"]["value"] == -40.0 and comps["swap_short_points"]["value"] == 12.5
    assert block["spec_sha256"][:12] in comps["swap_long_points"]["assumption"]


# ---------------------------------------------------------------------------- the cost-profile register
def test_the_register_accepts_only_a_documented_financing_of_its_own_server(
        world_db: tuple[Callable[[], Any], str]) -> None:  # fmt: skip
    session, actor = world_db
    with session() as db:
        bare = json.loads(json.dumps({k: v for k, v in PROFILE.items() if k != "format"}))
        bare["components"]["swap_long_points"] = {"value": -40.0, "unit": "points", "basis": "modeled",
                                                  "assumption": "an assumed financing for the test"}  # fmt: skip
        bare["components"]["swap_short_points"] = {**bare["components"]["swap_long_points"], "value": 12.5}
        with pytest.raises(cv.VersionError, match="documented broker symbol specification"):
            research_costs.create(db, actor, bare)
        stress_only = {**{k: v for k, v in PROFILE.items() if k != "format"},
                       "scenarios": {"swap_stress": {"swap_cost_multiplier": 2.0}}}  # fmt: skip
        with pytest.raises(cv.VersionError, match="swap_cost_multiplier needs a financing model"):
            research_costs.create(db, actor, stress_only)
        other = financed_profile(HEADER.replace(b"server=Test-Demo", b"server=Other-Demo"))
        with pytest.raises(cv.VersionError, match="never used for another"):
            research_costs.create(db, actor, other)
        tampered = financed_profile()
        tampered["financing"]["historical_rates"] = "observed"
        with pytest.raises(cv.VersionError, match="exactly the model of its specification"):
            research_costs.create(db, actor, tampered)
        drifted = financed_profile()
        drifted["components"]["swap_long_points"]["value"] = -20.0
        with pytest.raises(cv.VersionError, match="swap_long_points"):
            research_costs.create(db, actor, drifted)
        weak = financed_profile()
        weak["scenarios"]["swap_stress"] = {"swap_cost_multiplier": 0.5}
        with pytest.raises(cv.VersionError, match="never lowers a cost"):
            research_costs.create(db, actor, weak)
        research_costs.create(db, actor, financed_profile())
        facts = campaigns.cost_facts(db, "cp-0001")
    assert facts["swap_modelled"] is True and facts["swap_application"] == "constant_current_specification"
    assert facts["swap_historical_rates"] == "unavailable" and facts["swap_stress_scenarios"] == ["swap_stress"]
    assert facts["swap_spec"]["server"] == "Test-Demo" and "never estimated" in facts["swap_limitation"]
    assert "swap_stress" in facts["scenarios"]


def test_cost_facts_without_financing_are_unchanged(world_db: tuple[Callable[[], Any], str]) -> None:
    session, actor = world_db
    with session() as db:
        research_costs.create(db, actor, {k: v for k, v in PROFILE.items() if k != "format"})
        facts = campaigns.cost_facts(db, "cp-0001")
    assert set(facts) == {"profile", "registered", "account_type", "spread_model", "spread_bases", "swap_modelled",
                          "swap_basis", "commission_basis", "scenarios", "staged_scenarios", "latency_simulated"}  # fmt: skip
    assert facts["swap_modelled"] is False and facts["swap_basis"] == "unavailable"


# ---------------------------------------------------------------------------- staged costs (the engine's input)
def test_a_profile_without_financing_stages_the_earlier_bytes() -> None:
    for scenario, digest in EARLIER_COSTS_SHA.items():
        doc = runner.build_costs_v2(PROFILE, key="cp-0001", version=1, profile_sha256=PROFILE_SHA, scenario=scenario,
                                    timezone_rule="gmt2_gmt3_us_dst", contract=CONTRACT)  # fmt: skip
        assert runner.sha256(doc) == digest


def test_the_financing_is_staged_labelled_and_stressed_for_the_existing_engine() -> None:
    content = {**financed_profile(), "format": research_costs.FORMAT}
    sha = runner.sha256(runner.canonical(content))

    def staged(scenario: str, **contract: float) -> runner.CostsV2:
        raw = runner.build_costs_v2(content, key="cp-0002", version=1, profile_sha256=sha, scenario=scenario,
                                    timezone_rule="gmt2_gmt3_us_dst", contract={**CONTRACT, **contract})  # fmt: skip
        return runner.load_costs_v2(raw)

    base, stress = staged("base"), staged("swap_stress")
    assert base.doc["swap"] == {"long_points": -40.0, "short_points": 12.5, "basis": "modeled",
                                "application": "constant_current_specification",
                                "spec_sha256": content["financing"]["spec_sha256"], "cost_multiplier": 1.0,
                                "nights": "techi-swap-nights/2", "triple_weekday": 2}  # fmt: skip
    assert (stress.doc["swap"]["long_points"], stress.doc["swap"]["short_points"]) == (-80.0, 6.25)  # never cheaper
    costs = stress.engine_costs()
    assert (costs.swap_long_points, costs.swap_short_points) == (-80.0, 6.25)
    assert costs.timezone_rule == "gmt2_gmt3_us_dst"  # the engine's rollover rule (server midnight, Wednesday x3)
    summary = base.summary()
    assert summary["swap_modelled"] is True and summary["swap_application"] == "constant_current_specification"
    assert summary["swap_spec_sha256"] == content["financing"]["spec_sha256"]
    with pytest.raises(runner.RunError) as mismatch:
        staged("base", point=0.001)
    assert mismatch.value.code == "swap_point_mismatch"
    with pytest.raises(runner.RunError, match="constant_current_specification"):
        runner.validate_costs_v2({**base.doc, "swap": {**base.doc["swap"], "application": "historical"}})


# ---------------------------------------------------------------------------- the host command
def test_inspect_prints_the_specification_and_refuses_an_unsupported_one(monkeypatch: pytest.MonkeyPatch,
                                                                       capsys: Any) -> None:  # fmt: skip
    from maq_api import cli

    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(HEADER + b"time,open\n1,2\n")))
    assert cli.main(["research-financing", "inspect"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["problems"] == [] and out["financing"]["spec_sha256"] == out["spec_sha256"]
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(HEADER.replace(b"swap_mode=1", b"swap_mode=5"))))
    assert cli.main(["research-financing", "inspect"]) == 3
    assert json.loads(capsys.readouterr().out)["financing"] is None


def test_build_profile_needs_the_exact_approval_and_never_changes_the_source(
        scalp: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:  # fmt: skip
    from maq_api import cli

    client = scalp["client"]
    settings = client.app.state.context.settings
    monkeypatch.setattr(cli.ApiSettings, "from_env", classmethod(lambda cls: settings))
    with _db(client).session() as db:
        research_costs.create(db, scalp["actor"], {k: v for k, v in PROFILE.items() if k != "format"})
        source = cv.get_version(db, research_costs.KIND, "cp-0001", 1).content
        operator = db.get(Operator, scalp["actor"]).username  # type: ignore[union-attr]
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(HEADER)))
    args = ["research-financing", "build-profile", "--profile", "cp-0001"]
    assert cli.main(args) == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["dry_run"] is True and dry["content"]["financing"]["application"] == "constant_current_specification"
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(HEADER)))
    assert cli.main([*args, "--execute", "--operator", operator, "--approve-sha256", "0" * 64]) == 2
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(HEADER)))
    assert cli.main([*args, "--execute", "--operator", operator, "--approve-sha256", dry["sha256"]]) == 0
    capsys.readouterr()
    # a registered dataset whose header carries no capture time: refused, nothing estimated
    assert cli.main([*args, "--dataset", research_datasets.key_for(scalp["dev"])]) == 3
    assert "capture time" in capsys.readouterr().err
    dated = _icm(n=300, end=datetime(2024, 3, 1, 20, 0, tzinfo=UTC)).replace(
        b"# server_minus", b"# exported_server_time=2024.03.01 23:00:00\n# server_minus")
    with _db(client).session() as db:
        manifest = datasets.build(dated, source="synthetic", provenance="test", timezone_rule="fixed_+02")
        research_datasets.register(db, scalp["actor"], manifest)
        research_costs.create(db, scalp["actor"], {**{k: v for k, v in PROFILE.items() if k != "format"},
                                                   "account": {**PROFILE["account"], "server": "ICMarketsSC-Demo"}})  # fmt: skip
    key = research_datasets.key_for(manifest["sha256"])
    # the dataset is of ICMarketsSC-Demo, cp-0001's account of Test-Demo: one broker's swap never serves another
    assert cli.main([*args, "--dataset", key]) == 3
    assert "never used for another" in capsys.readouterr().err
    assert cli.main(["research-financing", "build-profile", "--profile", "cp-0003", "--dataset", key]) == 0
    built = json.loads(capsys.readouterr().out)["content"]["financing"]
    assert built["spec"]["source"] == {"kind": "research_dataset_manifest", "sha256": manifest["sha256"],
                                       "dataset_key": key, "exporter": "TechiFactoryExport 1.00", "terminal_build": "4755"}  # fmt: skip
    assert built["spec"]["swap"]["swap_long"] == -45.5 and "2024.03.01 23:00:00 server time" in built["limitation"]
    with _db(client).session() as db:
        assert cv.get_version(db, research_costs.KIND, "cp-0001", 1).content == source  # unchanged
        new = cv.get_version(db, research_costs.KIND, "cp-0002", 1)
        assert cv.view(new)["sha256"] == dry["sha256"]
        assert campaigns.cost_facts(db, "cp-0002")["swap_modelled"] is True


# ---------------------------------------------------------------------------- scalping (the M5 template)
@pytest.fixture
def world_db(make_client: Callable[..., TestClient]) -> tuple[Callable[[], Any], str]:
    client = make_client()
    return (lambda: _db(client).session()), str(_rc._actor(client))


@pytest.fixture
def scalp(make_client: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The research world of ``test_research_factory_integration.world`` plus the M5 scalping template made
    generator-ready through the existing path: registered, its own evidence rows, a techi-market-research/2 snapshot
    of the export's own M5 bars."""
    client, _m5, m15, data, _ = family_setup(make_client)
    snapshot(client, m15, data, "M15")
    actor = _rc._actor(client)
    store = _rc.Store(tmp_path / "store")
    dev = _icm(n=1500, end=datetime(2024, 3, 8, 20, 0, tzinfo=UTC))
    with _db(client).session() as db:
        manifest = datasets.build(dev, source="synthetic", provenance="test", timezone_rule="fixed_+02")
        research_datasets.register(db, actor, manifest)
    (store.root / "datasets" / manifest["sha256"]).write_bytes(dev)
    for scenario in ("base", "combined_stress"):
        doc = runner.build_costs_v2(PROFILE, key="cp-0001", version=1, profile_sha256=PROFILE_SHA, scenario=scenario,
                                    timezone_rule="fixed_+02", contract=CONTRACT)  # fmt: skip
        sha = runner.sha256(doc)
        (store.root / "costs" / sha).write_bytes(doc)
        store.data["costs"][sha] = {"profile": "cp-0001", "scenario": scenario}
    monkeypatch.setattr(research_lab, "PAID_GENERATION_FROM_UI", True)
    m5, _ = ready_template(client, data, M5_SCALP_FILE)
    snapshot(client, m5, data, "M5")  # techi-market-research/2 of the export's own bars
    return {"client": client, "m15": m15, "m5": m5, "actor": actor, "store": store, "dev": manifest["sha256"],
            "ev": importer.EvidenceStore(tmp_path / "evidence")}  # fmt: skip


def _body(w: dict[str, Any], **change: Any) -> dict[str, Any]:
    from .test_research_factory_integration import _body as base

    return base(w, generation={"model": MODEL, "templates": [w["m5"]], "style": "scalping"}, **change)


def test_the_m5_template_is_generator_ready_and_scalping_becomes_available(scalp: dict[str, Any]) -> None:
    assert scalp["m5"] == M5_SCALP_ID
    with _db(scalp["client"]).session() as db:
        tpl = campaigns.ai_template(db, scalp["m5"])
        assert tpl is not None and tpl["timeframe"] == "M5"
        before = {p["id"]: p for p in styles.availability(db)["profiles"]}
        assert before["scalping"]["status"] == "unavailable"  # no registered cost profile yet
        assert {r["capability"] for r in before["scalping"]["reasons"]} == {"cost_profile"}
        research_costs.create(db, scalp["actor"], {k: v for k, v in PROFILE.items() if k != "format"})
        by = {p["id"]: p for p in styles.availability(db, index=scalp["store"].index())["profiles"]}
    scalping = by["scalping"]
    assert scalping["status"] == "available" and scalping["reasons"] == [] and scalping["cost_profiles"] == ["cp-0001"]
    m5 = scalping["timeframe_status"]["M5"]
    assert m5["available"] and m5["templates"] == [scalp["m5"]] and m5["exit_bounds"] == {"max_bars": [1, 24]}
    assert [r["code"] for r in scalping["timeframe_status"]["M1"]["reasons"]][:1] == ["generator_timeframe"]
    assert scalping["limitations"] == []  # no financing model in this profile
    assert by["swing"]["status"] == "unavailable"


def test_availability_names_an_incompatible_dataset(scalp: dict[str, Any]) -> None:
    with _db(scalp["client"]).session() as db:
        assert styles._incompatible(db, [scalp["m5"]], ["mt5_export"]) is None
        found = styles._incompatible(db, [scalp["m5"]], ["third_party"])
    assert found is not None and found["capability"] == "broker_bar_spread"


def test_a_scalping_campaign_generates_m5_versions_inside_the_holding_bounds(scalp: dict[str, Any]) -> None:
    from maq_api.factory import generator as fgen

    from .test_research_factory_integration import _drive, _state

    w = scalp
    with _db(w["client"]).session() as db:
        research_costs.create(db, w["actor"], {k: v for k, v in PROFILE.items() if k != "format"})
        key = str(campaigns.create(db, w["actor"], _body(w, limits=_limits(max_generated=3, initial_generated=3)))["key"])
        campaigns.act(db, w["actor"], key, "start")
    inside = _variant(0)  # max_bars 2 = 10 minutes
    too_long = {**_variant(9), "exits": {**_variant(9)["exits"], "max_bars": 30}}  # 150 minutes: not scalping
    model = FakeModel(answer(inside, too_long))
    state = _drive(w, key, model)
    pre = _child_pre(w, key)
    assert pre["template_version_id"] == w["m5"] and pre["exit_bounds"]["max_bars"] == [1, 24]
    assert pre["style"]["id"] == "scalping" and pre["style"]["timeframe"] == "M5"
    assert pre["style"]["evaluated_with"]["stress_scenarios"] == ["combined_stress"]
    stable, _dynamic = fgen.split_prompt(model.prompts[0][1])  # type: ignore[misc]
    assert fgen.STYLE_LINE in stable and "TIMEFRAME" in stable
    assert len(state["generated"]) == 1 and state["generated"][0]["style"] == "scalping"
    with _db(w["client"]).session() as db:
        view = campaigns.summary(db, key, w["store"].index())
        spec = campaigns._spec_of(db, state["generated"][0]["version"]) or {}
        content = campaigns.latest(db, key)[1]
        assert campaigns.variant_problems(db, content, {**spec, "exits": {**spec["exits"], "max_bars": 30}})
    assert spec["timeframe"] == "M5" and spec["exits"]["max_bars"] == 2
    assert view["style"]["unmet"] == [] and view["style"]["limitations"] == []
    assert _state(w, key)["status"] in campaigns.TERMINAL


def test_scalping_needs_the_combined_stress_among_the_campaign_scenarios(scalp: dict[str, Any]) -> None:
    w = scalp
    with _db(w["client"]).session() as db:
        research_costs.create(db, w["actor"], {k: v for k, v in PROFILE.items() if k != "format"})
        body = _body(w)
        body["development"] = {**body["development"], "stress_scenarios": []}
        with pytest.raises(cv.VersionError, match="combined_stress"):
            campaigns.create(db, w["actor"], body)


# ---------------------------------------------------------------------------- swing (the H1 template)
H1_SWING_FILE = "SF-XAU-H1-MOM-001.v0.5.yaml"
H1_SWING_ID = "638d3b80bb19d129a12216a1ca6ca0530cdd153c29c3fee21126c26990af07a8"


def _h1_ready(client: TestClient) -> str:
    """The H1 swing template registered and backtest-ready on the test server (its own evidence rows, on an M5 export
    long enough for > 200 complete in-sample H1 buckets) with its recorded derived H1 snapshot, as the operator's host
    commands make them (``factory evidence-mt5 / broker-costs / timezone / spread-profile``, ``market-research
    --timeframe H1``)."""
    from maq_api.db.models import BrokerAccount
    from maq_api.factory import evidence, mt5_export
    from maq_api.factory import market_research as mr
    from maq_api.factory.registry import register

    from .test_factory_evidence import _record_quotes, export_bytes
    from .test_factory_sf2c import WEEK, tick_lines
    from .test_factory_trial_record import RULE, SERVER

    ctx = client.app.state.context  # type: ignore[attr-defined]
    data, quotes = export_bytes(n=6000)
    with ctx.database.session() as db:
        version, _ = register(db, Path(ctx.settings.config_dir), H1_SWING_FILE, "op")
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
        g = mr.gather(db, template_version_id=version.id, server=SERVER, program="SF-XAU-H1-MOM-001",
                      include_family=True)  # fmt: skip
        snap = mr.build_aggregated(mt5_export.parse(data), g["rule"], "H1", server=SERVER,
                                   template_version_id=version.id, spec=g["spec"], profile_row=g["profile_row"],
                                   broker_costs_row=g["broker_costs_row"], trials=g["trials"])  # fmt: skip
        mr.record(db, snap, template_version_id=version.id, operator="op")
        return str(version.id)


@pytest.fixture
def swing(make_client: Callable[..., TestClient], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A registered MT5 M5 development dataset and the H1 swing template made generator-ready through the existing
    path. No cost profile yet."""
    client = make_client()
    actor = _rc._actor(client)
    store = _rc.Store(tmp_path / "store")
    dev = _icm(n=1500, end=datetime(2024, 3, 8, 20, 0, tzinfo=UTC))
    with _db(client).session() as db:
        manifest = datasets.build(dev, source="synthetic", provenance="test", timezone_rule="fixed_+02")
        research_datasets.register(db, actor, manifest)
    (store.root / "datasets" / manifest["sha256"]).write_bytes(dev)
    monkeypatch.setattr(research_lab, "PAID_GENERATION_FROM_UI", True)
    h1 = _h1_ready(client)
    return {"client": client, "h1": h1, "m15": h1, "actor": actor, "store": store, "dev": manifest["sha256"],
            "ev": importer.EvidenceStore(tmp_path / "evidence")}  # fmt: skip


def _stage(w: dict[str, Any], content: dict[str, Any], key: str, scenarios: tuple[str, ...]) -> None:
    doc = {**content, "format": research_costs.FORMAT}
    sha = runner.sha256(runner.canonical(doc))
    for scenario in scenarios:
        raw = runner.build_costs_v2(doc, key=key, version=1, profile_sha256=sha, scenario=scenario,
                                    timezone_rule="fixed_+02", contract=CONTRACT)  # fmt: skip
        digest = runner.sha256(raw)
        (w["store"].root / "costs" / digest).write_bytes(raw)
        w["store"].data["costs"][digest] = {"profile": key, "scenario": scenario}


def test_the_h1_template_holds_multi_session_inside_the_swing_bounds() -> None:
    import yaml

    from maq_api.factory import spec as spec_mod

    root = Path(__file__).resolve().parents[3]
    data = yaml.safe_load((root / "config" / "strategies" / H1_SWING_FILE).read_text(encoding="utf-8"))
    spec = spec_mod.load(data)
    assert spec.version_id() == H1_SWING_ID and spec.timeframe == "H1" and spec.exits.max_bars == 48
    assert styles.max_bars_range("swing", "H1") == (24, 168) and styles.spec_problems("swing", data) == []
    assert not [c for c in spec.conventions if c.status != "resolved"]  # no decision pending or invented
    assert spec.filters is not None and spec.filters.weekend_close_buffer_minutes == 60  # entries only (C-16)
    assert styles.ENGINE["gap_fills_at_open"] and styles.ENGINE["swap_financing"]


def test_swing_becomes_available_only_with_template_dataset_and_financing(swing: dict[str, Any]) -> None:
    w = swing
    with _db(w["client"]).session() as db:
        tpl = campaigns.ai_template(db, w["h1"])
        assert tpl is not None and tpl["timeframe"] == "H1" and w["h1"] == H1_SWING_ID
        research_costs.create(db, w["actor"], {k: v for k, v in PROFILE.items() if k != "format"})
        before = next(p for p in styles.availability(db)["profiles"] if p["id"] == "swing")
        research_costs.create(db, w["actor"], financed_profile())
        after = next(p for p in styles.availability(db)["profiles"] if p["id"] == "swing")
    # template and dataset are there; only the financing is missing
    assert before["status"] == "unavailable" and before["timeframe_status"]["H1"]["available"]
    assert {r["capability"] for r in before["reasons"]} == {"swap_financing", "swap_stress"}
    assert after["status"] == "available" and after["reasons"] == [] and after["cost_profiles"] == ["cp-0002"]
    h1 = after["timeframe_status"]["H1"]
    assert h1["templates"] == [w["h1"]] and h1["exit_bounds"] == {"max_bars": [24, 168]}
    assert {r["code"] for r in after["timeframe_status"]["H4"]["reasons"]} >= {"generator_timeframe"}
    [limit] = after["limitations"]
    assert limit["code"] == "swap_constant_current_specification" and limit["historical_rates"] == "unavailable"


def test_a_swing_campaign_needs_the_financing_stress_and_generates_inside_the_bounds(swing: dict[str, Any]) -> None:
    from .test_research_factory_integration import _ai, _body, _tick

    w = swing
    content = financed_profile()
    with _db(w["client"]).session() as db:
        research_costs.create(db, w["actor"], content)
    _stage(w, content, "cp-0001", ("base", "combined_stress", "swap_stress"))
    gen = {"model": MODEL, "templates": [w["h1"]], "style": "swing"}
    with _db(w["client"]).session() as db:
        with pytest.raises(cv.VersionError, match="swap_stress"):
            campaigns.create(db, w["actor"], _body(w, generation=gen))  # combined_stress only
        body = _body(w, generation=gen, limits=_limits(max_generated=3, initial_generated=3))
        body["development"] = {**body["development"], "stress_scenarios": ["combined_stress", "swap_stress"]}
        key = str(campaigns.create(db, w["actor"], body)["key"])
        campaigns.act(db, w["actor"], key, "start")
    inside = {**_variant(0), "exits": {**_variant(0)["exits"], "max_bars": 48}}
    intraday = {**_variant(9), "exits": {**_variant(9)["exits"], "max_bars": 10}}  # 10 hours: not swing
    _tick(w, key)
    _ai(w, key, FakeModel(answer(inside, intraday)))
    pre = _child_pre(w, key)
    assert pre["template_version_id"] == w["h1"] and pre["exit_bounds"]["max_bars"] == [24, 168]
    assert pre["style"]["id"] == "swing" and pre["style"]["evaluated_with"]["stress_scenarios"] == ["swap_stress"]
    with _db(w["client"]).session() as db:
        state = campaigns.latest(db, key)[1]
        [entry] = state["generated"]
        spec = campaigns._spec_of(db, entry["version"]) or {}
        view = campaigns.summary(db, key, w["store"].index())
    assert entry["style"] == "swing" and spec["timeframe"] == "H1" and spec["exits"]["max_bars"] == 48
    assert view["style"]["unmet"] == [] and view["style"]["limitations"][0]["cost_profile"] == "cp-0001"
    assert view["capability_view"]["cost_model"]["swap_application"] == "constant_current_specification"


# ---------------------------------------------------------------------------- OD-55: 7 swap nights a week, not 9
RULE = "gmt2_gmt3_us_dst"


def _costs(**change: Any) -> engine.Costs:
    return engine.Costs(**{"swap_long_points": -40.0, "swap_short_points": 12.5, "timezone_rule": RULE, **change})


def _nights(first: datetime, last: datetime, side: str = "buy", **change: Any) -> float:
    points = -40.0 if side == "buy" else 12.5
    gold = engine.Contract(tick_size=0.01, tick_value=1.0, volume_min=0.01, volume_step=0.01, point=0.01, contract_size=100.0)
    return round(engine.swap_charge(side, 1.0, first, last, _costs(**change), gold) / points, 9)


@pytest.mark.parametrize("start", [datetime(2024, 1, 8, 12, tzinfo=UTC), datetime(2024, 3, 6, 12, tzinfo=UTC),
                                   datetime(2024, 10, 30, 12, tzinfo=UTC), datetime(2024, 12, 23, 12, tzinfo=UTC)])  # fmt: skip
@pytest.mark.parametrize("side", ["buy", "sell"])
def test_a_week_has_seven_nights_and_the_recorded_rule_still_gives_nine(start: datetime, side: str) -> None:
    """Also across both clock changes and the Christmas week (the broker's holiday shifts have no history: not modelled)."""
    week = start + timedelta(days=7)
    assert _nights(start, week, side, swap_weekend_nights=False) == 7
    assert _nights(start, week, side) == 9  # what the recorded results paid


def test_only_a_weekend_makes_a_difference() -> None:
    monday, friday = datetime(2024, 1, 8, 12, tzinfo=UTC), datetime(2024, 1, 12, 12, tzinfo=UTC)
    assert _nights(monday, friday, swap_weekend_nights=False) == _nights(monday, friday) == 6  # Mon 1, Tue 1, Wed 3, Thu 1
    over = friday + timedelta(days=3)
    assert (_nights(friday, over, swap_weekend_nights=False), _nights(friday, over)) == (1, 3)
    assert _nights(friday, over, swap_weekend_nights=False, triple_swap_weekday=4) == 3  # a contract with its triple on Friday


def test_the_new_model_takes_the_triple_day_of_the_contract_and_the_old_one_keeps_its_bytes() -> None:
    old = fin.model(_spec(), fin.MODEL_V1)
    assert old["format"] == "techi-financing-model/1" and set(fin.model(_spec())) - set(old) == {"nights", "nights_per_week", "holidays"}
    assert fin.sha256(old) == "f55e6e48e6eccac3ee113c5163798e6fee66c43f38196bf53d909784ddc211e4"
    friday = _spec(HEADER.replace(b"# swap_rollover3days=3", b"# swap_rollover3days=5"))
    assert fin.model(friday)["triple_swap_day"] == "friday"
    with pytest.raises(fin.FinancingError, match="wednesday"):
        fin.model(friday, fin.MODEL_V1)

    def staged(block: dict[str, Any]) -> runner.CostsV2:
        content = {**fin.with_financing(PROFILE, block, name="n"), "format": research_costs.FORMAT}
        return runner.load_costs_v2(runner.build_costs_v2(
            content, key="cp-0002", version=1, profile_sha256=runner.sha256(runner.canonical(content)), scenario="base",
            timezone_rule=RULE, contract=CONTRACT))  # fmt: skip

    before, now = staged(old), staged(fin.model(friday))
    assert "nights" not in before.doc["swap"] and before.engine_costs().swap_weekend_nights is True
    assert (now.doc["swap"]["nights"], now.doc["swap"]["triple_weekday"]) == ("techi-swap-nights/2", 4)
    costs = now.engine_costs()
    assert (costs.swap_weekend_nights, costs.triple_swap_weekday) == (False, 4) and now.summary()["swap_nights"] == "techi-swap-nights/2"
    for wrong in ({"nights": "techi-swap-nights/1"}, {"triple_weekday": 5}, {"triple_weekday": True}):
        with pytest.raises(runner.RunError, match="techi-swap-nights/2"):
            runner.validate_costs_v2({**now.doc, "swap": {**now.doc["swap"], **wrong}})


def test_a_superseded_profile_starts_no_new_campaign_and_keeps_its_recorded_ones(world_db: tuple[Callable[[], Any], str], monkeypatch: pytest.MonkeyPatch) -> None:
    session, actor = world_db
    with session() as db:
        research_costs.create(db, actor, fin.with_financing(PROFILE, fin.model(_spec(), fin.MODEL_V1), name="earlier"))
        research_costs.create(db, actor, financed_profile())
        old, new = campaigns.cost_facts(db, "cp-0001"), campaigns.cost_facts(db, "cp-0002")
        assert old["swap_superseded"] is True and new["swap_superseded"] is False
        stress = ["combined_stress", "swap_stress"]
        assert "9 nights" in str(styles.cost_problems("swing", old, stress)) and styles.cost_problems("swing", new, stress) == []
        assert styles.cost_problems("swing", old, stress, recorded=True) == []
        for stage in ("development", "robustness"):
            assert "9 swap nights" in str(campaigns.superseded_costs_problem(db, {stage: {"cost_profile": "cp-0001"}}))
        assert campaigns.superseded_costs_problem(db, {"development": {"cost_profile": "cp-0002"}}) is None
        # an observed swap without a financing block runs under the old rule: nothing new starts with it
        for facts, refused in (({"swap_modelled": True, "swap_basis": "observed"}, True), ({"swap_modelled": False}, False)):
            monkeypatch.setattr(campaigns, "cost_facts", lambda *_, answer=facts: answer)
            assert (campaigns.superseded_costs_problem(db, {"development": {"cost_profile": "cp-0003"}}) is not None) is refused
