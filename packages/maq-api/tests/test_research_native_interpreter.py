"""H8: the native research interpreter techi-spec-interpreter/1 (TechiSpecResearchEA). Synthetic fixtures only.

(a) the Python feature matrix equals the interpreter's declared tables (Features.mqh) and its refusal codes;
(b) the input map is pure and deterministic, the spec file is the version's canonical bytes, the source identity is
    the ea_build tree digest and the allow-list entry is PENDING (no EX5 hash, never usable for evidence);
(c) a Python reference simulation of the interpreter's bar procedure equals research_engine.engine.run trade for
    trade, and the documented native differences are shown, not hidden;
(d) plan -> package -> synthetic native collection -> seal -> compare with an ACCEPTED synthetic copy of the executor
    (the real one stays pending: no native acceptance is claimed).
MQL5 is not compiled here (MetaEditor runs on Windows / an x86-64 lab only); the source is checked by text.
"""

from __future__ import annotations

import dataclasses
import io
import json
import random
import re
import zipfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.factory import indicators as canon
from maq_api.factory import spec as strategy_spec
from maq_api.research import evidence, ex5_allowlist, native
from maq_api.research import native_interpreter as interp
from maq_api.research import windows_package as wp
from maq_api.research.jobs import PROTECTED_FROM

from . import native_interpreter_reference as ref

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tools" / "mt5" / "research" / "fixtures"
MQL5 = interp.SOURCE_ROOT
INCLUDE = MQL5 / "Include" / "TechiSpecResearch"
ALLOWLIST = ROOT / "config" / "research" / "ex5_allowlist.json"


def fixture(name: str) -> dict[str, Any]:
    return dict(json.loads((FIXTURES / f"{name}.json").read_text()))


F1, F2 = fixture("f1_eligible_m15"), fixture("f2_interpreter_extended_m15")
F3, F4, F5 = (fixture("f3_spread_gate_median_rollover_m15"), fixture("f4_unsupported_v2_window_m15"),
              fixture("f5_unsupported_close_and_block_m15"))  # fmt: skip
F6 = fixture("f6_unsupported_realized_basis_m15")


def template(name: str) -> dict[str, Any]:
    import yaml

    return dict(yaml.safe_load((ROOT / "config" / "strategies" / f"{name}.yaml").read_text()))


M15_V04, M5_V05, H1_V05 = (template("SF-XAU-M15-MOM-001.v0.4"), template("SF-XAU-M5-MOM-001.v0.5"),
                           template("SF-XAU-H1-MOM-001.v0.5"))  # fmt: skip
SOURCE_TEXT = {p: (MQL5 / p).read_text(encoding="utf-8") for p in interp.SOURCE_FILES}


# ---------------------------------------------------------------------------- (a) the feature matrix
def test_the_python_matrix_equals_the_interpreters_declared_tables() -> None:
    tables = interp.declared_tables()
    assert tables["features"] == interp.FEATURES
    assert tables["unsupported"] == interp.UNSUPPORTED_CODES
    assert len(set(interp.FEATURES)) == len(interp.FEATURES)


def test_every_refusal_code_is_raised_by_the_native_loader() -> None:
    loader = SOURCE_TEXT["Include/TechiSpecResearch/Spec.mqh"]
    raised = set(re.findall(r'TsrFail\(s, "(unsupported:[a-z_.]+)"\)', loader))
    assert raised == set(interp.UNSUPPORTED_CODES)


def test_fixture_capabilities_and_native_refusals() -> None:
    assert interp.unsupported(F1) == [] and interp.unsupported(F2) == []
    assert set(interp.features_used(F1)) <= set(interp.FEATURES)
    assert set(interp.features_used(F2)) <= set(interp.FEATURES)
    assert "indicator:sma_of_indicator" in interp.features_used(F2)
    assert interp.unsupported(F3) == []
    assert {
        "filters:spread_gate_above_hour_p95",
        "filters:rollover_median_spread_above_multiple",
    } <= set(interp.features_used(F3))
    for name, tpl in (
        ("m15", M15_V04),
        ("m5", M5_V05),
        ("h1", H1_V05),
    ):  # the bundled research templates
        assert interp.unsupported(tpl) == [], name
        assert "filters:rollover_server_session_window" in interp.features_used(tpl), name
        assert set(interp.features_used(tpl)) <= set(interp.FEATURES), name
    assert interp.native_refusal(F4) == "unsupported:format"
    assert interp.native_refusal(F5) == "unsupported:risk.on_daily_loss"
    assert interp.native_refusal(F6) == "unsupported:risk.daily_loss_basis"
    assert interp.native_refusal({"format": "techi-strategy/1"}) == "spec_invalid"
    for spec in (F4, F5, F6):
        assert all(g["code"] in interp.UNSUPPORTED_CODES for g in interp.unsupported(spec))


def test_unsupported_lists_every_element_in_the_loader_order() -> None:
    spec = json.loads(json.dumps(F3))
    spec["engine"] = "gold_bot"
    spec["risk"]["daily_loss_basis"] = "realized"
    spec["risk"]["on_daily_loss"] = "close_and_block"
    spec["indicators"]["ema_of_atr"] = {
        "kind": "ema",
        "period": 5,
        "source": "atr14",
        "exclude_current": False,
    }
    codes = [g["code"] for g in interp.unsupported(spec)]
    assert codes == ["unsupported:indicator_derived_source", "unsupported:risk.daily_loss_basis",
                     "unsupported:risk.on_daily_loss"]  # fmt: skip
    h1 = {**F1, "timeframe": "M30"}
    assert interp.native_refusal(h1) == "unsupported:timeframe"


H8_EX5 = "2c7971f834e55402a8b020dbabfaf4c668da27d4b93f956e2ef6e3982937e191"  # H8 Rev3 functional acceptance (2026-12-11)
PENDING_INTERPRETER = dataclasses.replace(
    native.SPEC_INTERPRETER, ex5_sha256=None, state=native.PENDING
)


def test_capability_reports_with_the_accepted_interpreter() -> None:
    assert native.NATIVE_EXECUTORS == {"techi_spec_interpreter": native.SPEC_INTERPRETER}
    assert native.SPEC_INTERPRETER.accepted and native.SPEC_INTERPRETER.ex5_sha256 == H8_EX5
    assert native.SPEC_INTERPRETER.allowlist_role == "research_executor"
    c1 = native.capability_report(F1)
    assert (
        c1["status"] == native.ELIGIBLE
        and c1["native_package"]
        and c1["executor"] == interp.EX5_NAME
    )
    # a pending interpreter (no reviewed EX5) still refuses every version (fail closed)
    pending = {"techi_spec_interpreter": PENDING_INTERPRETER}
    assert native.capability_report(F1, executors=pending)["status"] == native.EXECUTOR_PENDING
    assert c1["executor_candidate"] == interp.EX5_NAME and c1["native_differences"]
    # F2 is outside the D-C1 allow-list (hh10, atr14_avg50): the interpreter computes the canonical formulas itself,
    # so its own matrix decides; the D-C1 result stays reported for the MQL5 execution path
    c2 = native.capability_report(F2)
    assert c2["status"] == native.ELIGIBLE and c2["indicator_rule"] == "canonical_interpreter"
    assert c2["mql5_parity_verified"] is False and c2["gaps"]
    for spec in (F3, M15_V04, M5_V05, H1_V05):
        assert native.capability_report(spec)["status"] == native.ELIGIBLE
        assert (
            native.capability_report(spec, executors=pending)["status"] == native.EXECUTOR_PENDING
        )
    c6 = native.capability_report(F6)
    assert c6["status"] == native.INTERPRETER_UNSUPPORTED
    assert [g["code"] for g in c6["interpreter_gaps"]] == ["unsupported:risk.daily_loss_basis"]
    # an executor that relies on MT5 built-in indicator parity keeps the D-C1 rule exactly as before
    builtin = dataclasses.replace(ACCEPTED, indicator_rule="d_c1_parity")
    assert (
        native.capability_report(F2, executors={"b": builtin})["status"]
        == native.RESEARCH_ENGINE_ONLY
    )
    assert native.capability_report(F1, executors={"b": builtin})["status"] == native.ELIGIBLE
    from maq_api.factory import campaign as factory_campaign
    from maq_api.factory import candidates

    assert (
        candidates.mql5_parity(F2, factory_campaign.PARITY_INDICATORS)["verified"] is False
    )  # unchanged rule
    assert native.capability_report(F4)["status"] == native.RESEARCH_ENGINE_ONLY
    assert native.capability_report(F1, executors={})["status"] == native.NO_EXECUTOR


# ---------------------------------------------------------------------------- (b) inputs, files, identity
def test_input_map_is_pure_and_names_the_version() -> None:
    version = strategy_spec.load(F1).version_id()
    first, again = interp.input_map(F1), interp.input_map(json.loads(json.dumps(F1)))
    assert (
        first
        == again
        == {"InpSpecSha256": version, "InpSpecBytes": len(interp.canonical_bytes(F1))}
    )
    reordered = dict(reversed(list(F1.items())))
    assert interp.input_map(reordered) == first
    data = interp.data_files(F1)[interp.SPEC_DATA_FILE]
    assert evidence.sha256(data) == version == native.spec_sha256(F1)
    assert interp.input_map(F2)["InpSpecSha256"] != version


def test_run_inputs_are_checked() -> None:
    good = {
        "InpTimezoneRule": "gmt2_gmt3_us_dst",
        "InpSizingCommissionPerLot": 7.0,
        **interp.NO_SESSION,
    }
    assert interp.check_run_inputs(F1, good) == []
    assert interp.check_run_inputs(F1, {**good, "InpTimezoneRule": "auto"})
    assert interp.check_run_inputs(F1, {**good, "InpSizingCommissionPerLot": -1})
    assert interp.check_run_inputs(F1, {"InpTimezoneRule": "fixed_utc"})
    # the session form needs the registered profile's session, and only it
    assert interp.check_run_inputs(M15_V04, good)
    session = interp.session_from_session_buckets("a" * 64)
    assert session == {"InpSessionClock": "new_york", "InpSessionCloseMinute": 1020, "InpSessionOpenMinute": 1080,
                       "InpSessionSourceSha256": "a" * 64}  # fmt: skip
    assert interp.check_run_inputs(M15_V04, {**good, **session}) == []
    assert interp.check_run_inputs(F1, {**good, **session})
    server = interp.session_from_spread_profile(
        {"break": {"close_minute": 1435, "open_minute": 60}}, "b" * 64
    )
    assert (
        server["InpSessionClock"] == "server"
        and interp.check_run_inputs(M15_V04, {**good, **server}) == []
    )
    with pytest.raises(interp.InterpreterError):
        interp.session_inputs("server", 1500, 60, "b" * 64)
    with pytest.raises(interp.InterpreterError):
        interp.session_inputs("new_york", 1020, 1080, "not-a-sha")
    from maq_api.factory.evidence import TIMEZONE_RULES

    assert tuple(TIMEZONE_RULES) == interp.TIMEZONE_RULES


def test_the_source_identity_is_the_ea_build_tree_digest() -> None:
    from research_engine import ea_build

    files = interp.source_files()
    manifest = interp.source_manifest()
    assert manifest["source_tree"] == ea_build.tree_digest(files) and manifest["ex5_sha256"] is None
    assert set(manifest["files"]) == set(interp.SOURCE_FILES)


def test_the_accepted_allowlist_entry_is_the_h8_ex5_of_the_current_sources() -> None:
    allow = ex5_allowlist.load(ALLOWLIST)
    found = [e for e in allow.entries if e.name == interp.EX5_NAME]
    assert len(found) == 1 and not allow.pending
    entry = found[0]
    manifest = interp.source_manifest()
    assert (
        entry.role == "research_executor"
        and entry.ex5_sha256 == H8_EX5 == native.SPEC_INTERPRETER.ex5_sha256
    )
    assert entry.source_tree == manifest["source_tree"], (
        "the accepted EX5 was compiled from these exact sources"
    )
    assert entry.compiler.metaeditor_build == 6386 and entry.rebuild_verified is False
    assert ex5_allowlist.executor_state(ALLOWLIST, interp.EX5_NAME) == {
        "state": "accepted",
        "ex5_sha256": H8_EX5,
    }
    research = ex5_allowlist.research_package_hashes(ALLOWLIST)
    assert research == ex5_allowlist.hashes(ALLOWLIST) | {H8_EX5}  # research packages only
    assert ex5_allowlist.hashes(ALLOWLIST, role="research_executor") == {H8_EX5}
    assert H8_EX5 not in ex5_allowlist.hashes(ALLOWLIST, role="execution_reference")
    assert not research & ex5_allowlist.hashes(ALLOWLIST, role="execution_reference")
    assert set(native.load_allowlist(ALLOWLIST)) == {e.ex5_sha256 for e in allow.entries}


def test_a_pending_entry_cannot_carry_a_hash_or_be_accepted_twice(tmp_path: Path) -> None:
    data = json.loads(ALLOWLIST.read_text())
    data["entries"] = [e for e in data["entries"] if e["name"] != interp.EX5_NAME]
    data["pending"] = [{"name": interp.EX5_NAME, "role": "research_executor", "status": "pending_windows_acceptance",
                        "ex5_sha256": None, "interpreter": interp.INTERPRETER, "expert_path": interp.EXPERT_PATH,
                        "entry": "Experts/TechiResearch/TechiSpecResearchEA.mq5",
                        "source_tree": interp.source_manifest()["source_tree"],
                        "source_files": interp.source_manifest()["files"], "source_rev": "synthetic",
                        "recorded": "2026-12-07", "evidence": "synthetic pending entry"}]  # fmt: skip
    (tmp_path / "ok.json").write_text(json.dumps(data))
    assert (
        ex5_allowlist.executor_state(tmp_path / "ok.json", interp.EX5_NAME)["state"]
        == "pending_windows_acceptance"
    )
    bad = json.loads(json.dumps(data))
    bad["pending"][0]["ex5_sha256"] = "f" * 64
    (tmp_path / "a.json").write_text(json.dumps(bad))
    with pytest.raises(ValueError):
        ex5_allowlist.load(tmp_path / "a.json")
    twice = json.loads(json.dumps(data))
    twice["entries"].append({"ex5_sha256": "f" * 64, "name": interp.EX5_NAME, "role": "research_executor",
                             "source_rev": "synthetic", "compiler": {"metaeditor_build": 6328},
                             "recorded": "2026-12-07", "evidence": "synthetic test entry only", "rebuild_verified": False})  # fmt: skip
    (tmp_path / "b.json").write_text(json.dumps(twice))
    with pytest.raises(ValueError):
        ex5_allowlist.load(tmp_path / "b.json")


def test_the_plan_refuses_a_pending_executor_and_an_ex5_missing_from_the_allowlist() -> None:
    with pytest.raises(native.NativeError) as error:
        native.plan(F1, **plan_args(PENDING_INTERPRETER, {}))
    assert error.value.code == native.EXECUTOR_PENDING
    # the accepted interpreter is refused when the given allow-list does not list its EX5 (fail closed)
    with pytest.raises(native.NativeError) as error:
        native.plan(F1, **plan_args(native.SPEC_INTERPRETER, ALLOW))
    assert error.value.code == "ex5_not_allow_listed"
    shipped = native.load_allowlist(ALLOWLIST)
    package, record = native.plan(F1, **plan_args(native.SPEC_INTERPRETER, shipped))
    assert record["ex5_sha256"] == H8_EX5 and record["ex5_role"] == "research_executor"
    assert package.data_authorization == "authorized_dev" and package.to_date <= date(2026, 8, 8)


# ---------------------------------------------------------------------------- MQL5 source checks (no compiler here)
FORBIDDEN = re.compile(r"\b(#import|WebRequest|SocketCreate|SocketConnect|ShellExecute|FILE_COMMON|SendMail|"
                       r"SendNotification|SendFTP|MathRand|MathSrand|TimeLocal|GetTickCount|GetMicrosecondCount|"
                       r"TerminalClose|ChartApplyTemplate|AccountInfoInteger\(ACCOUNT_LOGIN\))")  # fmt: skip
TRADE = re.compile(
    r"\b(OrderSend|OrderSendAsync|PositionClose|PositionModify|CTrade|OrderModify|OrderDelete)\b"
)


def code(text: str) -> str:
    return re.sub(r"//[^\n]*", "", text)


def test_the_ea_is_tester_only_and_has_one_order_call_site() -> None:
    for name, raw in SOURCE_TEXT.items():
        text = code(raw)
        assert not FORBIDDEN.search(text), (name, FORBIDDEN.search(text))
        if name != "Include/TechiSpecResearch/Broker.mqh":
            assert not TRADE.search(text), (name, TRADE.search(text))
    broker = code(SOURCE_TEXT["Include/TechiSpecResearch/Broker.mqh"])
    assert len(re.findall(r"\bOrderSend\(", broker)) == 1
    lines = broker.splitlines()
    send = next(i for i, line in enumerate(lines) if "OrderSend(q, a)" in line)
    assert (
        lines[send - 1].strip().startswith("if(MQLInfoInteger(MQL_TESTER) == 0)")
    )  # the line directly before
    assert 'if(!TsrTesterOnly()) { refusal = "not_strategy_tester"; return false; }' in broker
    ea = SOURCE_TEXT[interp.ENTRY]
    body = ea[ea.index("int OnInit()") :]
    first = body[body.index("{") + 1 :].lstrip()
    assert first.startswith(
        "if(MQLInfoInteger(MQL_TESTER) == 0 || MQLInfoInteger(MQL_OPTIMIZATION) != 0)"
    )
    assert '#property tester_file "techi_research\\\\spec.json"' in ea
    assert "#include <TechiSpecResearch/Interpreter.mqh>" in ea


def test_the_ea_constants_match_aq() -> None:
    features = SOURCE_TEXT["Include/TechiSpecResearch/Features.mqh"]
    assert f"#define TSR_PROTECTED_FROM_UTC {int(PROTECTED_FROM.timestamp())}" in features
    assert f'#define TSR_INTERPRETER "{interp.INTERPRETER}"' in features
    assert f'#define TSR_RUN_FORMAT "{interp.RUN_FORMAT}"' in features
    assert '#define TSR_SPEC_FILE "techi_research\\\\spec.json"' in features
    assert interp.SPEC_INSTALL_AS == "techi_research\\spec.json"
    ea = SOURCE_TEXT[interp.ENTRY]
    for name in ("InpSpecSha256", "InpSpecBytes", *interp.RUN_INPUTS):
        assert re.search(rf"^input \w+ {name} = ", ea, re.M), name
    assert set(interp.input_map(F1)) | set(interp.RUN_INPUTS) == set(
        re.findall(r"^input \w+ (\w+) = ", ea, re.M)
    )


def test_the_ea_writes_what_the_seal_reads() -> None:
    text = SOURCE_TEXT["Include/TechiSpecResearch/Interpreter.mqh"]
    header = re.search(r'text = "trade,dir,([^"]+)"\s*"([^"]+)\\n";', text)
    assert header is not None
    columns = set(("trade,dir," + header[1] + header[2]).split(","))
    need = {"trade", "dir", "entry_utc", "entry_price", "volume", "sl", "tp", "exit_utc", "exit_price",
            "exit_reason", "native_profit", "native_commission", "native_swap", "native_net"}  # fmt: skip
    assert need <= columns
    for key in ("first_m1_bar_utc", "first_tick_utc", "last_tick_utc", "holdout_boundary_reached"):
        assert f'\\"{key}\\":' in text, key
    for name in ("run.json", "trades.csv", "deals.csv", "decisions.csv"):
        assert f'g_tsr_dir + "{name}"' in text, name
    assert (
        'g_tsr_dir = "techi_research\\\\spec_"' in text
    )  # the collector reads techi_research\<run>\


# ---------------------------------------------------------------------------- (c) reference simulation vs the engine
TICK = {"tick_size": 0.01, "tick_value": 1.0, "volume_min": 0.01, "volume_step": 0.01}


def synthetic_bars(n: int, seed: int, minutes: int = 15, hourly_spread: bool = False) -> list[Any]:
    """A deterministic random walk with trend regimes on the CME week (Sunday 23:00 -> Friday 21:00 UTC)."""
    from research_engine import engine

    rng = random.Random(seed)
    out: list[Any] = []
    t = datetime(2024, 3, 3, 23, 0, tzinfo=UTC)  # a Sunday evening
    price, drift = 2050.0, 0.0
    while len(out) < n:
        if t.weekday() == 4 and t.hour >= 21:  # weekend closure
            t = t + timedelta(days=2, hours=2)
            t = t.replace(hour=23, minute=0)
            continue
        if len(out) % 120 == 0:
            drift = rng.choice((-0.35, -0.15, 0.0, 0.15, 0.35))
        o = price + rng.gauss(0, 0.2)
        c = o + drift + rng.gauss(0, 1.6)
        h = max(o, c) + abs(rng.gauss(0, 0.9))
        lo = min(o, c) - abs(rng.gauss(0, 0.9))
        out.append(
            engine.Bar(
                t,
                round(o, 2),
                round(h, 2),
                round(lo, 2),
                round(c, 2),
                round(spread_of(t, rng) if hourly_spread else 0.15 + rng.random() * 0.2, 2),
            )
        )
        price = c
        t += timedelta(minutes=minutes)
    return out


def spread_of(t: datetime, rng: random.Random) -> float:
    """Wider spreads around the daily break and random spikes: the spread gate and the median rule must bite."""
    base = 0.18 + (0.45 if t.hour in (21, 22) else 0.0) + rng.random() * 0.12
    return base * (3.0 if rng.random() < 0.04 else 1.0)


def engine_run(spec: dict[str, Any], bars: list[Any], start: int, commission: float = 0.0) -> Any:
    from research_engine import engine

    contract = engine.Contract(
        tick_size=0.01, tick_value=1.0, volume_min=0.01, volume_step=0.01, point=0.01
    )
    return engine.run(strategy_spec.load(spec), bars, contract, engine.Costs(commission_per_lot=commission),
                      balance=10_000.0, start=start)  # fmt: skip


def trade_rows(trades: list[Any]) -> list[tuple[Any, ...]]:
    return [(t.side, t.signal_index, t.entry_index, t.entry_price, t.volume, t.stop, t.target, t.exit_index,
             t.exit_price, t.reason, round(t.net, 9)) for t in trades]  # fmt: skip


@pytest.mark.parametrize("spec", [F1, F2], ids=["f1", "f2"])
@pytest.mark.parametrize("commission", [0.0, 7.0])
def test_the_interpreter_procedure_equals_the_research_engine(
    spec: dict[str, Any], commission: float
) -> None:
    bars = synthetic_bars(6000, seed=7)
    loaded = strategy_spec.load(spec)
    warmup = 3 * (ref.Series(loaded).ready + 1)
    native_like = ref.run(loaded, bars, warmup=warmup, commission_per_lot=commission, **TICK)
    py = engine_run(spec, bars, warmup, commission)
    assert len(py.trades) >= 20, "the fixture must exercise entries, exits and guards"
    assert trade_rows(native_like.trades) == trade_rows(py.trades)
    guards = {k: v for k, v in py.skipped.items() if k in ("cooldown", "max_trades_per_day", "daily_loss",
                                                           "weekend_buffer", "weekend_close_unknown",
                                                           "below_min_volume")}  # fmt: skip
    assert native_like.skipped == guards
    assert {t.reason for t in py.trades} >= {"stop", "target", "time"}


GATE_GUARDS = ("cooldown", "max_trades_per_day", "daily_loss", "weekend_buffer", "weekend_close_unknown",
               "below_min_volume", "rollover_window", "rollover_hour", "no_spread_statistics", "spread_gate")  # fmt: skip


def run_both(spec: dict[str, Any], bars: list[Any], *, model: Any = None, session: tuple[str, int, int] | None = None,
             rule: str = "", commission: float = 7.0) -> tuple[Any, Any]:  # fmt: skip
    from research_engine import engine

    loaded = strategy_spec.load(spec)
    warmup = 3 * (ref.Series(loaded).ready + 1)
    contract = engine.Contract(
        tick_size=0.01, tick_value=1.0, volume_min=0.01, volume_step=0.01, point=0.01
    )
    py = engine.run(loaded, bars, contract, engine.Costs(commission_per_lot=commission, spread_model=model),
                    balance=10_000.0, start=warmup)  # fmt: skip
    fill = None if model is None else (lambda i: model.at(bars[i].time)[0])
    native_like = ref.run(loaded, bars, warmup=warmup, commission_per_lot=commission, fill_spread=fill,
                          session=session, timezone_rule=rule, **TICK)  # fmt: skip
    return py, native_like


def assert_same(py: Any, native_like: Any, gates: set[str]) -> None:
    assert len(py.trades) >= 10, len(py.trades)
    assert trade_rows(native_like.trades) == trade_rows(py.trades)
    assert native_like.skipped == {k: v for k, v in py.skipped.items() if k in GATE_GUARDS}
    assert gates <= set(py.skipped), (gates, py.skipped)


def test_spread_gate_and_median_rollover_equal_the_research_engine() -> None:
    bars = synthetic_bars(7000, seed=5, hourly_spread=True)
    py, native_like = run_both(F3, bars)
    assert_same(py, native_like, {"spread_gate", "rollover_hour"})


def session_bucket_model(bars_rule: str = "gmt2_gmt3_us_dst") -> Any:
    from maq_api.factory.market_research import BUCKETS
    from research_engine import engine

    points = {b: 20.0 + 3.0 * k for k, b in enumerate(sorted(BUCKETS))}
    return engine.SpreadModel.from_session_buckets(points, point=0.01, multiplier=1.0, scenario="base",
                                                   rule=bars_rule, profile_sha256="d" * 64)  # fmt: skip


def server_profile_model(rule: str) -> Any:
    from research_engine import engine

    profile = {"break": {"close_minute": 1435, "open_minute": 60},
               "windows": {"pre_break": {"window_minutes": 20, "p95": 0.6}, "post_open": {"window_minutes": 60, "p95": 0.5}},
               "hours": {str(h): {"p50": 0.2 + 0.01 * h, "p95": 0.35 + 0.01 * h} for h in range(24)}}  # fmt: skip
    scenario = strategy_spec.SpreadScenario(name="profile_base", rule="bucket_p50")
    return engine.SpreadModel.from_profile(profile, "e" * 64, scenario, rule), profile


def test_session_rollover_new_york_form_equals_the_research_engine_on_the_m15_template() -> None:
    bars = synthetic_bars(7000, seed=13, hourly_spread=True)
    model = session_bucket_model()
    inputs = interp.session_from_session_buckets("d" * 64)
    session = (
        str(inputs["InpSessionClock"]),
        int(inputs["InpSessionCloseMinute"]),
        int(inputs["InpSessionOpenMinute"]),
    )
    py, native_like = run_both(M15_V04, bars, model=model, session=session)
    assert_same(py, native_like, {"rollover_window", "spread_gate"})


def test_session_rollover_server_form_equals_the_research_engine_on_the_m5_template() -> None:
    rule = "gmt2_gmt3_us_dst"
    bars = synthetic_bars(9000, seed=17, minutes=5, hourly_spread=True)
    model, profile = server_profile_model(rule)
    inputs = interp.session_from_spread_profile(profile, "e" * 64)
    session = (
        str(inputs["InpSessionClock"]),
        int(inputs["InpSessionCloseMinute"]),
        int(inputs["InpSessionOpenMinute"]),
    )
    py, native_like = run_both(M5_V05, bars, model=model, session=session, rule=rule)
    assert_same(py, native_like, {"rollover_window", "spread_gate"})


def test_session_rollover_equals_the_research_engine_on_the_h1_template() -> None:
    bars = synthetic_bars(6000, seed=19, minutes=60, hourly_spread=True)
    py, native_like = run_both(
        H1_V05, bars, model=session_bucket_model(), session=("new_york", 1020, 1080)
    )
    assert_same(py, native_like, {"rollover_window"})


def test_the_interpreter_calls_no_builtin_indicator() -> None:
    """Why the D-C1 indicator list does not bind the interpreter: no MT5 built-in indicator is used anywhere; the
    values come from Series.mqh (the canonical formulas, proven equal to factory.indicators by the reference model)."""
    builtin = re.compile(
        r"\b(iMA|iRSI|iATR|iBands|iStdDev|iCustom|iMACD|iStochastic|IndicatorCreate|CopyBuffer)\b"
    )
    for name, raw in SOURCE_TEXT.items():
        assert not builtin.search(code(raw)), (name, builtin.search(code(raw)))


def test_incremental_series_equal_the_canonical_indicators_bit_for_bit() -> None:
    bars = synthetic_bars(1500, seed=11)
    loaded = strategy_spec.load(F2)
    series = ref.Series(loaded)
    for b in bars:
        series.append(b.open, b.high, b.low, b.close)
    closes, highs, lows = [b.close for b in bars], [b.high for b in bars], [b.low for b in bars]
    assert series.v["ema20"] == canon.ema(closes, 20)
    assert series.v["rsi14"] == canon.rsi(closes, 14)
    assert series.v["atr14"] == canon.atr(highs, lows, closes, 14)
    assert series.v["atr14_avg50"] == canon.sma_series(canon.atr(highs, lows, closes, 14), 50)
    assert series.v["hh10"] == canon.highest(highs, 10, True)
    assert series.v["ll10"] == canon.lowest(lows, 10, True)


def test_documented_difference_warmup_anchor() -> None:
    """Native indicators start at the first warm-up bar; the engine at the dataset's bar 0. EMA / RSI converge."""
    bars = synthetic_bars(4000, seed=3)
    loaded = strategy_spec.load(F1)
    late = ref.Series(loaded)
    for b in bars[1000:]:
        late.append(b.open, b.high, b.low, b.close)
    full = canon.ema([b.close for b in bars], 50)[1000:]
    seeded = late.v["ema50"]
    offset = 3 * (late.ready + 1)
    diffs = [
        abs(a - b)
        for a, b in zip(seeded[offset:], full[offset:], strict=True)
        if a is not None and b is not None
    ]
    assert diffs and max(diffs) < 1e-6 and any(d > 0 for d in seeded[:60] if d is not None)


def test_documented_difference_target_gap_and_end_of_test() -> None:
    bars = synthetic_bars(6000, seed=7)
    loaded = strategy_spec.load(F1)
    warmup = 3 * (ref.Series(loaded).ready + 1)
    engine_like = ref.run(loaded, bars, warmup=warmup, fills="engine", **TICK)
    tester_like = ref.run(loaded, bars, warmup=warmup, fills="tester", **TICK)
    assert [t.entry_index for t in engine_like.trades][:5] == [
        t.entry_index for t in tester_like.trades
    ][:5]
    assert all(t.reason != "boundary" for t in tester_like.trades)


# ---------------------------------------------------------------------------- (d) plan -> package -> seal -> compare
EX5 = b"MQL5-EX5 synthetic spec research expert (not a compiled binary) " * 16
EX5_SHA = evidence.sha256(EX5)
ACCEPTED = dataclasses.replace(native.SPEC_INTERPRETER, ex5_sha256=EX5_SHA, state=native.ACCEPTED)
RUN_INPUTS = {
    "InpTimezoneRule": "gmt2_gmt3_us_dst",
    "InpSizingCommissionPerLot": 7.0,
    **interp.NO_SESSION,
}
NONCE = "synthetic-nonce-h8-native-000001"


def plan_args(executor: native.Executor, allow: dict[str, Any]) -> dict[str, Any]:
    return {"version_id": strategy_spec.load(F1).version_id(), "executor": executor, "allowlist": allow,
            "package_id": "h8-native-synth-001", "symbol": "XAUUSD", "period": "M15",
            "d_window": (date(2024, 1, 1), date(2025, 9, 25)), "from_date": date(2024, 3, 1),
            "to_date": date(2024, 6, 1), "run_inputs": RUN_INPUTS}  # fmt: skip


ALLOW = {EX5_SHA: {"name": interp.EX5_NAME, "role": "research_executor"}}


def test_plan_with_an_accepted_executor_is_deterministic_and_binds_the_spec_file() -> None:
    package, record = native.plan(F1, **plan_args(ACCEPTED, ALLOW))
    _again, record2 = native.plan(F1, **plan_args(ACCEPTED, ALLOW))
    assert record == record2 and record["ex5_role"] == "research_executor"
    assert package.inputs["InpSpecSha256"] == strategy_spec.load(F1).version_id()
    assert package.inputs["InpTimezoneRule"] == "gmt2_gmt3_us_dst"
    assert package.data_files["spec.json"].install_as == interp.SPEC_INSTALL_AS
    assert record["data_files"]["spec.json"] == package.inputs["InpSpecSha256"]
    for change, code in (({"period": "H1"}, "period_mismatch"), ({"symbol": "XAGUSD"}, "symbol_mismatch"),
                         ({"run_inputs": {}}, "run_inputs"),
                         ({"run_inputs": {**RUN_INPUTS, "InpTimezoneRule": "auto"}}, "run_inputs"),
                         ({"allowlist": {EX5_SHA: {"name": "x", "role": "research"}}}, "ex5_not_allow_listed"),
                         ({"allowlist": {EX5_SHA: {"name": "x", "role": "execution_reference"}}}, "ex5_not_allow_listed")):  # fmt: skip
        with pytest.raises(native.NativeError) as error:
            native.plan(F1, **{**plan_args(ACCEPTED, ALLOW), **change})
        assert error.value.code == code, change
    with pytest.raises(native.NativeError) as error:
        native.plan(F6, **plan_args(ACCEPTED, ALLOW))
    assert error.value.code == native.INTERPRETER_UNSUPPORTED
    # the session template: refused without the profile's session, planned with it (the inputs carry its sha256)
    tpl_args = {
        **plan_args(ACCEPTED, ALLOW),
        "version_id": strategy_spec.load(M15_V04).version_id(),
    }
    with pytest.raises(native.NativeError) as error:
        native.plan(M15_V04, **tpl_args)
    assert error.value.code == "run_inputs"
    session = interp.session_from_session_buckets("c" * 64)
    package, _ = native.plan(M15_V04, **{**tpl_args, "run_inputs": {**RUN_INPUTS, **session}})
    assert (
        package.inputs["InpSessionSourceSha256"] == "c" * 64
        and package.inputs["InpSessionClock"] == "new_york"
    )


def unzip(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {i.filename: archive.read(i) for i in archive.infolist()}


def native_collection(pkg: bytes, package_id: str) -> bytes:
    """What the collector would capture from a TechiSpecResearchEA run (synthetic, built in Python)."""
    p = unzip(pkg)
    sha = strategy_spec.load(F1).version_id()
    run = {"format": interp.RUN_FORMAT, "status": "completed", "refusal": None,
           "ea": {"name": interp.EA_NAME, "interpreter": interp.INTERPRETER, "features": list(interp.FEATURES)},
           "spec": {"sha256": sha, "sha256_verified": True}, "first_m1_bar_utc": "2024-02-13T10:00:00Z",
           "first_tick_utc": "2024-03-01T00:00:00Z", "last_tick_utc": "2024-05-31T20:59:00Z",
           "holdout_boundary_reached": False}  # fmt: skip
    trades = (b"trade,dir,signal_utc,entry_utc,entry_price,volume,sl,tp,exit_utc,exit_price,exit_reason,native_profit,"
              b"native_commission,native_swap,native_net,position_id,requested_price\n"
              b"1,buy,2024-03-04T09:45:00Z,2024-03-04T10:00:00Z,2101.25,0.50,2096.75,2107.25,2024-03-04T11:15:00Z,"
              b"2107.25,target,300.00,-3.50,0.00,296.50,2,2101.25\n"
              b"2,sell,2024-03-05T13:00:00Z,2024-03-05T13:15:00Z,2120.10,0.40,2125.70,2112.70,2024-03-05T14:00:00Z,"
              b"2125.90,stop_gap,-232.00,-2.80,0.00,-234.80,4,2120.10\n")  # fmt: skip
    deals = (b"ticket,order,position_id,time_server,time_utc,time_msc,type,entry,volume,price,commission,swap,profit,fee,"
             b"magic,reason,symbol,comment\n"
             b"2,2,2,0,2024-03-04T10:00:00Z,0,buy,in,0.50,2101.25,-1.75,0.00,0.00,0.00,77320001,expert,XAUUSD,\n")  # fmt: skip
    journal = b"\xff\xfe" + "MetaTester 5 x64 build 4755 started\r\n".encode("utf-16-le")
    found = {"run.json": json.dumps(run).encode(), "deals.csv": deals, "ea_trades.csv": trades,
             "report.htm": b"<html>synthetic</html>", "journal.log": journal, "tester.ini": p["tester.ini"],
             wp.PACKAGE_MANIFEST: p[wp.PACKAGE_MANIFEST], "decisions.csv": b"signal_utc,side,outcome,detail\n"}  # fmt: skip
    items = {n: ({"status": "captured", "required": n in wp.REQUIRED_ITEMS, "source": n,
                  "sha256": evidence.sha256(found[n]), "bytes": len(found[n]), "note": None} if n in found else
                 {"status": "missing", "required": n in wp.REQUIRED_ITEMS, "source": n, "sha256": None,
                  "bytes": None, "note": "not found"}) for n in (*wp.REQUIRED_ITEMS, *wp.OPTIONAL_ITEMS)}  # fmt: skip
    body = {"format": wp.COLLECTION_FORMAT, "package_id": package_id, "nonce": NONCE,
            "collector_sha256": evidence.sha256(p[wp.COLLECTOR]), "items": items,
            "terminal": {"build": 4755, "source": "journal.log"}, "expert": {"status": "match", "sha256": EX5_SHA},
            "preset": {"status": "match"},
            "history": [{"path": "bases/Synthetic-Demo/history/XAUUSD/2024.hcc", "bytes": 1, "sha256": "d" * 64}]}  # fmt: skip
    files = {**found, "collection.json": json.dumps(body).encode()}
    files[wp.SUMS] = wp._sums(files)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return out.getvalue()


def test_package_seal_and_compare_flow_with_synthetic_native_evidence() -> None:
    package, record = native.plan(F1, **plan_args(ACCEPTED, ALLOW))
    allow = frozenset({EX5_SHA})
    pkg = wp.build_package(package, EX5, ex5_allowlist=allow, data_files=native.package_files(F1, ACCEPTED),
                           nonce=NONCE, created_at=datetime(2026, 12, 7, tzinfo=UTC))  # fmt: skip
    manifest = wp.check_package(pkg, ex5_allowlist=allow)
    assert (
        manifest["files"]["files/spec.json"]["install_as"]
        == "MQL5\\Files\\techi_research\\spec.json"
    )
    assert unzip(pkg)["files/spec.json"] == interp.canonical_bytes(F1)
    assert evidence.sha256(unzip(pkg)["tester.ini"]) == record["tester_ini_sha256"]
    bundle, report = wp.seal_collection(native_collection(pkg, package.package_id), pkg, ex5_allowlist=allow,
                                        generated_at=datetime(2026, 12, 7, 1, tzinfo=UTC))  # fmt: skip
    assert report["trades"] == 2
    checked = native.validate_native_evidence(bundle, issued_nonces=frozenset({NONCE}), used_nonces=frozenset(),
                                              ex5_allowlist=allow)  # fmt: skip
    assert checked["ok"], checked
    nat = checked["manifest"]
    assert (
        nat["identity"]["strategy_version"] == package.strategy_version
        and nat["metrics"]["net"] == 61.7
    )
    python = {"source": "docker_engine", "evidence_id": "p" * 64, "identity": {"strategy_version": package.strategy_version},
              "dataset": dict(nat["dataset"]), "metrics": {"trades": 2, "net": 60.0, "max_drawdown": 230.0}}  # fmt: skip
    comparison = native.compare(python, nat)
    assert comparison["verdict"] == "within_tolerance" and comparison["gate_effect"] == "none"
    # the real executor's EX5 is not in this synthetic allow-list: refused before any package exists
    with pytest.raises(native.NativeError):
        native.plan(F1, **plan_args(native.SPEC_INTERPRETER, ALLOW))


def test_cli_executor_and_blocked_plan(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from maq_api import cli

    assert cli.main(["research", "native", "executor", "--allowlist", str(ALLOWLIST)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["registered_state"] == native.ACCEPTED
    assert out["allowlist_state"] == {"state": "accepted", "ex5_sha256": H8_EX5}
    assert out["source"]["source_tree"] == interp.source_manifest()["source_tree"]
    spec = tmp_path / "f1.json"
    spec.write_text(json.dumps(F1))
    assert cli.main(["research", "native", "capability", "--spec-file", str(spec)]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == native.ELIGIBLE
    args = ["research", "native", "plan", "--spec-file", str(spec), "--ex5-sha256", EX5_SHA, "--package-id", "p-1",
            "--from", "2024-03-01", "--to", "2024-06-01", "--period", "M15", "--timezone-rule", "gmt2_gmt3_us_dst",
            "--out", str(tmp_path / "o")]  # fmt: skip
    assert cli.main(args) == 3
    blocked = json.loads(capsys.readouterr().out)
    assert blocked["status"] == "BLOCKED" and not (tmp_path / "o").exists()
    assert any(
        "no ACCEPTED research executor for this EX5" in r for r in blocked["reasons"]
    )  # a synthetic EX5


def test_the_acceptance_package_is_deterministic_and_agrees_with_the_matrix(tmp_path: Path) -> None:
    import importlib.util

    path = ROOT / "tools" / "mt5" / "research" / "make_acceptance_package.py"
    module_spec = importlib.util.spec_from_file_location("h8_acceptance", path)
    assert module_spec is not None and module_spec.loader is not None
    builder = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(builder)
    first, sums = builder.build(tmp_path / "a")
    second, _ = builder.build(tmp_path / "b")
    assert first.read_bytes() == second.read_bytes()
    files = unzip(first.read_bytes())
    assert {f"MQL5/{p}" for p in interp.SOURCE_FILES} <= set(files) and not any(
        n.endswith(".ex5") for n in files
    )
    expected = json.loads(files["expected.json"])
    assert expected["source_tree"] == interp.source_manifest()["source_tree"]
    for run in expected["runs"]:
        if run["refusal"] is None or run["refusal"].startswith("unsupported:"):
            assert run["refusal"] == run["python_native_refusal"], run["run"]
        ini = files[f"runs/{run['run']}/tester.ini"].decode("ascii")
        wp._check_ini(files[f"runs/{run['run']}/tester.ini"])
        assert "FromDate=2026.05.01" in ini and "ToDate=2026.08.01" in ini  # Rev3 window (C span)
        assert "Expert=TechiResearch\\TechiSpecResearchEA.ex5" in ini
    assert expected["window"] == ["2026-05-01", "2026-08-01"]
    assert sums[first.name] == evidence.sha256(first.read_bytes())
