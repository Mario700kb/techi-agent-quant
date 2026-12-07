"""H8: the native MT5 research interpreter ``techi-spec-interpreter/1`` (Python side; no Windows, no MT5 here).

ONE research EA (``TechiSpecResearchEA``, ``tools/mt5/research/MQL5``) executes every SUPPORTED immutable
``techi-strategy/1`` specification through a shared interpreter (``Include/TechiSpecResearch/*.mqh``); it is not one EA
per strategy. This module owns what AQ needs to know about it:

* ``FEATURES``: the declared feature matrix. It must equal the interpreter's own table (``Features.mqh``
  ``TSR_FEATURES``; ``declared_tables`` parses it, a test compares them). ``UNSUPPORTED_CODES`` are the explicit
  refusal codes of the native loader (``TSR_UNSUPPORTED``), in the loader's order.
* ``unsupported(spec)``: the exact reasons a version cannot run natively (empty = fully supported). The native EA
  refuses the same version with the FIRST of these codes (``run.json`` ``refusal``). ``features_used(spec)``: the
  feature keys a version uses (all of them are in ``FEATURES`` when ``unsupported`` is empty).
* ``input_map(spec)``: pure and deterministic: the version id (= sha256 of the canonical bytes) and their size.
  ``RUN_INPUTS`` are the run-level inputs a plan supplies (server clock rule, sizing commission); ``check_run_inputs``
  validates them. ``data_files(spec)``: the specification file (the canonical bytes) shipped as
  ``MQL5\\Files\\techi_research\\spec.json``.
* ``source_manifest()``: the source identity (sha256 of every ``.mq5`` / ``.mqh`` and the ``techi-ea-source/1`` tree
  digest of ``research_engine.ea_build``). The EX5 is compiled on Windows and identified only when accepted; until then
  the allow-list holds a PENDING entry without an EX5 hash (``ex5_allowlist.PendingEntry``) that no evidence path reads.

Nothing here claims a native run or an accepted EX5.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from maq_api.factory import spec as strategy_spec

INTERPRETER: Final = "techi-spec-interpreter/1"
SOURCE_FORMAT: Final = "techi-native-source/1"
TREE_FORMAT: Final = "techi-ea-source/1"  # research_engine.ea_build.TREE_FORMAT
EA_NAME: Final = "TechiSpecResearchEA"
EX5_NAME: Final = "TechiSpecResearchEA.ex5"
EXPERT_PATH: Final = "TechiResearch\\TechiSpecResearchEA.ex5"  # under MQL5\Experts
ENTRY: Final = "Experts/TechiResearch/TechiSpecResearchEA.mq5"
SPEC_DATA_FILE: Final = "spec.json"
SPEC_INSTALL_AS: Final = "techi_research\\spec.json"  # under MQL5\Files (#property tester_file)
RUN_FORMAT: Final = "techi-spec-research-run/1"
SOURCE_FILES: Final = (
    ENTRY,
    "Include/TechiSpecResearch/Broker.mqh",
    "Include/TechiSpecResearch/Clock.mqh",
    "Include/TechiSpecResearch/Features.mqh",
    "Include/TechiSpecResearch/Interpreter.mqh",
    "Include/TechiSpecResearch/Json.mqh",
    "Include/TechiSpecResearch/Report.mqh",
    "Include/TechiSpecResearch/Series.mqh",
    "Include/TechiSpecResearch/Spec.mqh",
)
#: packages/maq-api/src/maq_api/research -> the repository root (absent in the API image: read lazily, tests only)
SOURCE_ROOT: Final = Path(__file__).resolve().parents[5] / "tools" / "mt5" / "research" / "MQL5"
RUN_INPUTS: Final = ("InpTimezoneRule", "InpSizingCommissionPerLot")
#: maq_api.factory.evidence.TIMEZONE_RULES (D-SF-9); a test keeps them equal (that module pulls the database layer)
TIMEZONE_RULES: Final = ("fixed_utc", *(f"fixed_{s}{h:02d}" for s in "+-" for h in range(1, 13)),
                         "gmt2_gmt3_us_dst", "gmt2_gmt3_eu_dst")  # fmt: skip

ENGINES: Final = ("agent_quant_mt5", "gold_bot")
TIMEFRAMES: Final = ("M5", "M15", "H1")
V1_KINDS: Final = ("ema", "sma", "rsi", "atr", "highest", "lowest")

#: THE declared feature matrix (Features.mqh TSR_FEATURES, same order)
FEATURES: Final = (
    "format:techi-strategy/1",
    "engine:agent_quant_mt5",
    "engine:gold_bot",
    "timeframe:M5",
    "timeframe:M15",
    "timeframe:H1",
    "indicator:ema",
    "indicator:sma",
    "indicator:rsi",
    "indicator:atr",
    "indicator:highest",
    "indicator:lowest",
    "indicator:sma_of_indicator",
    "indicator:exclude_current",
    "condition:gt",
    "condition:lt",
    "condition:ge",
    "condition:le",
    "condition:between",
    "operand:price",
    "operand:indicator",
    "operand:number",
    "operand:scaled",
    "exits:stop_loss_atr",
    "exits:take_profit_atr",
    "exits:max_bars",
    "exits:trailing_none",
    "risk:risk_per_trade",
    "risk:single_position",
    "risk:cooldown_bars",
    "risk:max_trades_per_day",
    "risk:max_daily_loss_block_new_entries",
    "risk:daily_loss_basis_realized_and_unrealized",
    "execution:next_open_market_entry",
    "execution:tester_tick_exits",
    "execution:gap_fill_first_executable_price",
    "execution:veto_ignored_strategy_only",
    "filters:weekend_close_buffer_minutes",
    "costs:tester_costs_not_executed",
    "conventions:not_executed",
)
#: THE native refusal codes (Features.mqh TSR_UNSUPPORTED, the loader's order)
UNSUPPORTED_CODES: Final = (
    "unsupported:format",
    "unsupported:engine",
    "unsupported:timeframe",
    "unsupported:indicator_kind",
    "unsupported:indicator_derived_source",
    "unsupported:filters.rollover",
    "unsupported:filters.spread_gate",
    "unsupported:filters.time_window",
    "unsupported:risk.on_daily_loss",
    "unsupported:risk.daily_loss_basis",
)
#: how the native run differs from the research engine BY CONSTRUCTION (reported with every capability and plan)
NATIVE_DIFFERENCES: Final = (
    "fills, spread, commission and swap are the Strategy Tester's (the specification's cost model is not executed)",
    "stop and target trigger on the tester's ticks: no stop-first convention inside a bar; a target crossed by a gap "
    "fills at the tester's price (the engine fills it at the target)",
    "a position open at the end of the test is closed by the tester (exit_reason end_of_test; engine: boundary)",
    "indicators are seeded at the first warm-up bar (3 x (ready + 1) bars before the test start); EMA / RSI values "
    "converge to the engine's but are not bit-identical unless both start at the same bar",
    "the tester's bars are the broker's native bars of the timeframe (M15 / H1 are derived from M5 in the engine)",
    "stops are rounded to the symbol digits; the tester's stops level, volume maximum and margin can skip an entry",
    "the daily loss counts native nets (commission charged at entry is in the balance at the day start)",
)


class InterpreterError(ValueError):
    pass


def load(spec: Mapping[str, Any]) -> strategy_spec.StrategySpec | None:
    try:
        return strategy_spec.load(dict(spec))
    except Exception:  # an invalid document has no native capability (reported as spec_invalid)
        return None


def canonical_bytes(spec: Mapping[str, Any]) -> bytes:
    """The specification file the EA reads: the canonical JSON, whose sha256 is the version id."""
    loaded = load(spec)
    if loaded is None:
        raise InterpreterError("the specification does not load (techi-strategy grammar)")
    return loaded.canonical().encode("utf-8")


def _gap(element: str, code: str, detail: str = "") -> dict[str, str]:
    return {"element": element, "code": code, "detail": detail}


def unsupported(spec: Mapping[str, Any]) -> list[dict[str, str]]:
    """Every element the native interpreter refuses, in the native loader's order (empty = fully supported)."""
    loaded = load(spec)
    if loaded is None:
        return [
            _gap("spec", "spec_invalid", "the document does not load as a techi-strategy version")
        ]
    if loaded.format != strategy_spec.FORMAT:
        return [
            _gap("format", "unsupported:format", ", ".join(loaded.v2_features()) or loaded.format)
        ]
    out: list[dict[str, str]] = []
    if loaded.engine not in ENGINES:
        out.append(_gap("engine", "unsupported:engine", loaded.engine))
    if loaded.timeframe not in TIMEFRAMES:
        out.append(_gap("timeframe", "unsupported:timeframe", loaded.timeframe))
    for name, ind in loaded.indicators.items():
        if ind.kind not in V1_KINDS:
            out.append(_gap(f"indicators.{name}", "unsupported:indicator_kind", ind.kind))
    for name, ind in loaded.indicators.items():
        if ind.kind != "atr" and ind.source in loaded.indicators and ind.kind != "sma":
            out.append(_gap(f"indicators.{name}", "unsupported:indicator_derived_source",
                            f"{ind.kind} of {ind.source}"))  # fmt: skip
    filters = loaded.filters
    if filters is not None:
        if filters.time_window is not None:
            out.append(_gap("filters.time_window", "unsupported:filters.time_window"))
        if filters.rollover is not None:
            out.append(
                _gap("filters.rollover", "unsupported:filters.rollover", filters.rollover.rule)
            )
        if filters.spread_gate is not None:
            out.append(
                _gap("filters.spread_gate", "unsupported:filters.spread_gate", filters.spread_gate)
            )
    risk = loaded.risk
    if risk.daily_loss_basis is not None and risk.daily_loss_basis != "realized_and_unrealized":
        out.append(
            _gap(
                "risk.daily_loss_basis", "unsupported:risk.daily_loss_basis", risk.daily_loss_basis
            )
        )
    if risk.on_daily_loss is not None and risk.on_daily_loss != "block_new_entries":
        out.append(_gap("risk.on_daily_loss", "unsupported:risk.on_daily_loss", risk.on_daily_loss))
    return out


def native_refusal(spec: Mapping[str, Any]) -> str | None:
    """The code the native EA writes as ``refusal`` for this version (None: it runs)."""
    gaps = unsupported(spec)
    return gaps[0]["code"] if gaps else None


def _operand(value: Any) -> str:
    if isinstance(value, strategy_spec.Scaled):
        return "operand:scaled"
    if isinstance(value, float | int):
        return "operand:number"
    return "operand:price" if value in strategy_spec.PRICE_FIELDS else "operand:indicator"


def features_used(spec: Mapping[str, Any]) -> list[str]:
    """The feature keys of the matrix a version uses (sorted). Meaningful only when ``unsupported`` is empty."""
    loaded = load(spec)
    if loaded is None:
        return []
    used = {f"format:{loaded.format}", f"engine:{loaded.engine}", f"timeframe:{loaded.timeframe}",
            "exits:stop_loss_atr", "exits:trailing_none", "risk:risk_per_trade", "risk:single_position",
            "execution:next_open_market_entry", "execution:tester_tick_exits", "costs:tester_costs_not_executed"}  # fmt: skip
    for ind in loaded.indicators.values():
        used.add(f"indicator:{ind.kind}")
        if ind.kind != "atr" and ind.source in loaded.indicators:
            used.add("indicator:sma_of_indicator")
        if ind.exclude_current:
            used.add("indicator:exclude_current")
    for entry in loaded.entries:
        for cond in entry.all:
            used.add(f"condition:{cond.op}")
            used.add(_operand(cond.left))
            if cond.right is not None:
                used.add(_operand(cond.right))
    ex, risk = loaded.exits, loaded.risk
    if ex.take_profit_atr is not None:
        used.add("exits:take_profit_atr")
    if ex.max_bars is not None:
        used.add("exits:max_bars")
    if risk.cooldown_bars:
        used.add("risk:cooldown_bars")
    if risk.max_trades_per_day is not None:
        used.add("risk:max_trades_per_day")
    if risk.max_daily_loss is not None:
        used.add("risk:max_daily_loss_block_new_entries")
    if risk.daily_loss_basis == "realized_and_unrealized":
        used.add("risk:daily_loss_basis_realized_and_unrealized")
    if loaded.execution.gap_fill is not None:
        used.add("execution:gap_fill_first_executable_price")
    if loaded.execution.veto is not None:
        used.add("execution:veto_ignored_strategy_only")
    if loaded.filters is not None and loaded.filters.weekend_close_buffer_minutes is not None:
        used.add("filters:weekend_close_buffer_minutes")
    if loaded.conventions:
        used.add("conventions:not_executed")
    return sorted(used)


# ---------------------------------------------------------------------------- inputs and files of a run
def input_map(spec: Mapping[str, Any]) -> dict[str, bool | int | float | str]:
    """Pure and deterministic: the EA inputs that come from the version itself."""
    data = canonical_bytes(spec)
    return {"InpSpecSha256": hashlib.sha256(data).hexdigest(), "InpSpecBytes": len(data)}


def data_files(spec: Mapping[str, Any]) -> dict[str, bytes]:
    return {SPEC_DATA_FILE: canonical_bytes(spec)}


def check_run_inputs(values: Mapping[str, Any]) -> list[str]:
    """Problems of the run-level inputs a plan supplies (empty = valid)."""
    problems = []
    if set(values) != set(RUN_INPUTS):
        problems.append(f"run inputs must be exactly {', '.join(RUN_INPUTS)}")
    rule = values.get("InpTimezoneRule")
    if rule not in TIMEZONE_RULES:
        problems.append(f"InpTimezoneRule must be a recorded D-SF-9 rule, not {rule!r}")
    commission = values.get("InpSizingCommissionPerLot")
    if (
        isinstance(commission, bool)
        or not isinstance(commission, int | float)
        or not 0 <= commission <= 1000
    ):
        problems.append("InpSizingCommissionPerLot must be a number in [0, 1000]")
    return problems


# ---------------------------------------------------------------------------- source identity
def source_files(root: Path = SOURCE_ROOT) -> dict[str, bytes]:
    files = {}
    for rel in SOURCE_FILES:
        path = root / rel
        if not path.is_file():
            raise InterpreterError(f"missing interpreter source {rel}")
        files[rel] = path.read_bytes()
    extra = sorted(
        p.relative_to(root).as_posix() for p in root.rglob("*") if p.suffix in (".mq5", ".mqh")
    )
    if extra != sorted(SOURCE_FILES):
        raise InterpreterError(
            f"the source folder holds other files: {sorted(set(extra) - set(SOURCE_FILES))}"
        )
    return files


def tree_digest(files: Mapping[str, bytes]) -> str:
    """``research_engine.ea_build.tree_digest`` (same canonical form; a test keeps them equal)."""
    body = {
        "format": TREE_FORMAT,
        "files": {p: hashlib.sha256(d).hexdigest() for p, d in sorted(files.items())},
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode()).hexdigest()  # fmt: skip


def source_manifest(root: Path = SOURCE_ROOT) -> dict[str, Any]:
    files = source_files(root)
    return {"format": SOURCE_FORMAT, "interpreter": INTERPRETER, "ea": EA_NAME, "entry": ENTRY,
            "expert_path": EXPERT_PATH, "files": {p: hashlib.sha256(d).hexdigest() for p, d in sorted(files.items())},
            "source_tree": tree_digest(files), "ex5_sha256": None,
            "ex5_note": "compiled on Windows (MetaEditor); identified only by a reviewed acceptance"}  # fmt: skip


_TABLE = re.compile(r"// TECHI-(FEATURES|UNSUPPORTED)-BEGIN\n(.*?)// TECHI-\1-END", re.S)


def declared_tables(root: Path = SOURCE_ROOT) -> dict[str, tuple[str, ...]]:
    """The interpreter's own declared tables (Features.mqh), as written in the MQL5 source."""
    text = (root / "Include/TechiSpecResearch/Features.mqh").read_text(encoding="utf-8")
    return {
        m[1].lower(): tuple(re.findall(r'^\s*"([^"]+)",?\s*$', m[2], re.M))
        for m in _TABLE.finditer(text)
    }
