"""The plan of a multi-asset study and the count of its trials (``techi-multi-asset-plan/2``, LAB).

A plan says before any price is read: which mechanism, on which instruments and timeframe, in which windows and cost
scenarios, and how the result will be judged. One plan runs once, by its sha256 (``open_run``); a changed plan is a new
plan, and every unit is added to the programme's total, which never goes down.

One unit = one strategy version on one instrument. The same idea on six instruments is six units (it had six chances to look
good), and it is NOT six independent confirmations: ``research.cross_market`` counts independent markets.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from maq_api.factory.spec import PRICE_FIELDS, Scaled, StrategySpec
from maq_api.research import instrument_spans, instruments, lab_looks, spans
from maq_api.research.regimes import TREND_STATES

#: /1 named one file per instrument; no /1 plan was ever started
FORMAT: Final = "techi-multi-asset-plan/2"
#: the programme's trials before the first multi-asset plan (docs/phase-3/SF_COMEX_EDGE.md): only ever added to
PRIOR_AS_OF: Final = "2026-12-27"
PRIOR: Final[Mapping[str, int]] = {"units": 4787, "executions": 5777}
#: the LAB plans whose units are inside ``PRIOR``; every other line of the record is an earlier trial of the next plan (L5)
PRIOR_PLANS: Final = frozenset({
    "9e7a242f36875e0c83eb3d4dec766f3605868187de4c08296f311af9cea4d870",
    "65ea8424b93848bfa0f28391ddc86dbcf0270d7b21148460745bb77f6189111f",
    "01874e2857aa0e2961a5e5c164ce0019c691ca459beba0f34e019b8548787030",
})
#: the one record of LAB trials (``lab_looks``), whatever study made them; without it no plan is counted and none starts
LEDGER: Final = Path(__file__).resolve().parents[5] / "docs" / "evidence" / "ledger"
KINDS: Final = ("session_momentum", "currency_hours", "trend", "pullback", "reversal", "breakout", "volatility", "carry")
#: a mechanism that IS a time of day: the same time of other days holds its effect, so its doubles start at OTHER times (L1)
CLOCK_KINDS: Final = frozenset({"currency_hours"})
KEYS: Final = frozenset({"format", "name", "mechanisms", "units", "windows", "days", "scenarios", "regimes", "inputs", "criteria",
                         "registry_sha256", "span_register_sha256", "engine_sha256"})  # fmt: skip
#: per instrument and window: the exact files of its runs. A cheaper cost file or another history is another plan
INPUT_KEYS: Final = frozenset({"dataset", "costs", "rates"})
UNIT_KEYS: Final = frozenset({"mechanism", "instrument", "timeframe", "strategy_version", "windows"})
#: every day, or only those on which the home market is open all day and no bar is missing (``market_run.usable_days``)
DAYS: Final = ("all", "home_market_full_days")
_NAME = re.compile(r"^[a-z][a-z0-9_-]{2,47}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
#: indicators on the scale of the instrument's price or of its move: comparing one with a plain number ties a rule to one market
PRICE_KINDS: Final = frozenset({"ema", "sma", "atr", "highest", "lowest", "diff", "session_open", "lowest_since_highest",
                                "highest_since_lowest", "stdev", "bollinger", "session_high", "session_low",
                                "prev_day_high", "prev_day_low"})  # fmt: skip


class PlanRefused(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def instant(value: str) -> datetime:
    return spans._aware(value)


def plan_sha256(plan: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def validate(plan: Mapping[str, Any], *, engine_sha256: str | None = None, marks: Path | None = None) -> dict[str, int]:
    """Refuse an unfit plan; else the trials it costs and, with the folder of marks, the trials before it and the programme's total after it."""
    if set(plan) != KEYS or plan["format"] != FORMAT or not _NAME.match(str(plan["name"])):
        raise PlanRefused("invalid_plan", f"exactly {', '.join(sorted(KEYS))}")
    if plan["registry_sha256"] != instruments.REGISTRY_SHA256 or plan["span_register_sha256"] != instrument_spans.REGISTER_SHA256:
        raise PlanRefused("register_changed", "the instrument or period register is not the one this plan was written for")
    if engine_sha256 is not None and plan["engine_sha256"] != engine_sha256:
        raise PlanRefused("engine_changed", "the engine is not the one this plan was written for")
    kinds = {}
    for m in plan["mechanisms"]:
        if set(m) != {"id", "kind", "why"} or m["kind"] not in KINDS or not str(m["why"]).strip() or m["id"] in kinds:
            raise PlanRefused("invalid_mechanism", "id, a known kind and an economic reason, each id once")
        if m["kind"] == "carry" and not instruments.CARRY_RELEASED:
            raise PlanRefused("carry_locked", "no dated history of financing rates exists")
        kinds[m["id"]] = m["kind"]
    seen: set[tuple[str, str]] = set()
    for u in plan["units"]:
        if set(u) != UNIT_KEYS or u["mechanism"] not in kinds or not _SHA.match(str(u["strategy_version"])):
            raise PlanRefused("invalid_unit", "mechanism, instrument, timeframe, the strategy version and its windows")
        if not u["windows"] or not set(u["windows"]) <= set(plan["windows"]) or len(set(u["windows"])) != len(u["windows"]):
            raise PlanRefused("invalid_unit", "a unit names its windows, each once")
        instruments.symbol_of(u["instrument"])
        if u["timeframe"] not in instruments.SUPPORTED_TIMEFRAMES:
            raise PlanRefused("timeframe_not_supported", str(u["timeframe"]))
        key = (u["instrument"], u["strategy_version"])
        if key in seen:
            raise PlanRefused("unit_twice", " ".join(key)[:40])
        seen.add(key)
    if not seen or not plan["windows"] or not plan["scenarios"]:
        raise PlanRefused("invalid_plan", "a plan has units, windows and cost scenarios")
    if plan["days"] not in DAYS:
        raise PlanRefused("invalid_days", " or ".join(DAYS))
    pairs = {(u["instrument"], w) for u in plan["units"] for w in u["windows"]}
    _check_inputs(plan["inputs"], pairs)
    if set(plan["windows"]) != {w for _, w in pairs}:
        raise PlanRefused("invalid_window", "a window no unit uses")
    for u in plan["units"]:
        spells = sorted((instant(a), instant(b)) for a, b in (plan["windows"][w] for w in u["windows"]))
        if any(a >= b for a, b in spells) or any(later[0] < earlier[1] for earlier, later in itertools.pairwise(spells)):
            raise PlanRefused("windows_overlap", "the same days never count twice for one unit")
    if not set(plan["regimes"]) <= set(TREND_STATES) - {"warmup"} or len(set(plan["regimes"])) != len(plan["regimes"]):
        raise PlanRefused("invalid_regimes", "the trend states to look at are named before the run")
    for name, (start, end) in plan["windows"].items():
        for symbol in sorted(s for s, w in pairs if w == name):
            instrument_spans.assert_window(start, end, instrument=symbol)
        if not _NAME.match(name):
            raise PlanRefused("invalid_window", name)
    if "base" not in plan["scenarios"] or len(set(plan["scenarios"])) != len(plan["scenarios"]) or len(plan["scenarios"]) < 2:
        raise PlanRefused("invalid_scenarios", "base and at least the stress, each once")
    if not isinstance(plan["criteria"], Mapping) or not {"go", "no_go"} <= set(plan["criteria"]):
        raise PlanRefused("no_criteria", "GO and NO-GO are written before the run")
    units, runs = len(seen), sum(len(u["windows"]) for u in plan["units"]) * len(plan["scenarios"])
    if marks is None:
        return {"units": units, "executions": runs}
    own = _marks(marks).get(plan_sha256(plan))
    if own is not None and "earlier_units" in own["trials"]:  # started: the count of its start stands, whatever was tried since
        return {k: int(own["trials"][k]) for k in ("units", "executions", "earlier_units", "programme_units", "programme_executions")}
    if missing := uncounted(marks):
        raise PlanRefused("uncounted_plan", f"started and without a line in {lab_looks.FILE}: {', '.join(missing)}")
    before = [m["trials"] for m in started(marks) if m["plan_sha256"] != plan_sha256(plan)]
    return {"units": units, "executions": runs, "earlier_units": sum(m["units"] for m in before),
            "programme_units": PRIOR["units"] + units + sum(m["units"] for m in before),
            "programme_executions": PRIOR["executions"] + runs + sum(m["executions"] for m in before)}  # fmt: skip


def _check_inputs(inputs: Any, pairs: set[tuple[str, str]]) -> None:
    if not isinstance(inputs, Mapping) or {(s, w) for s, given in inputs.items() for w in given} != pairs:
        raise PlanRefused("invalid_inputs", "the files of every instrument and window of the plan, and of no other")
    for given in (files for windows in inputs.values() for files in windows.values()):
        if set(given) != INPUT_KEYS or not all(_SHA.match(str(x)) for x in (given["dataset"], given["costs"], *given["rates"].values())):
            raise PlanRefused("invalid_inputs", "dataset, costs and rates by sha256")


def _record() -> list[dict[str, Any]]:
    try:
        return lab_looks.read((LEDGER / lab_looks.FILE).read_text(encoding="utf-8").splitlines())
    except (OSError, ValueError) as error:
        raise PlanRefused("no_record_of_trials", f"{lab_looks.FILE} cannot be read: {type(error).__name__}") from error


def _marks(marks: Path) -> dict[str, dict[str, Any] | None]:
    """The start marks of multi-asset plans by the plan's sha256; None: the start broke while its mark was written."""
    out: dict[str, dict[str, Any] | None] = {}
    for path in sorted(p for place in (marks, LEDGER) for p in place.glob("multi_asset_*.started.json")):
        try:
            mark = json.loads(path.read_text())
            out[mark["plan_sha256"]] = {**mark, "trials": {k: int(v) for k, v in mark["trials"].items()}}
        except (ValueError, TypeError, KeyError, AttributeError):
            out.setdefault(path.name.removeprefix("multi_asset_").split(".")[0], None)
    return out


def started(marks: Path) -> list[dict[str, Any]]:
    """The trials of every plan started since ``PRIOR``, each plan once: those of the record, whatever study made them, and those a
    multi-asset mark names; where both exist, the larger. Until L5 only the marks of this folder were counted."""
    found: dict[str, dict[str, int]] = {}
    for row in _record():
        if row["plan_sha256"] not in PRIOR_PLANS:
            mine = found.setdefault(row["plan_sha256"], {"units": 0, "executions": 0})
            mine["units"] += row["n_sel"]
            mine["executions"] += row["n_raw"]
    for sha, mark in _marks(marks).items():
        if mark is not None:
            line = found.get(sha, {})
            found[sha] = {k: max(line.get(k, 0), mark["trials"].get(k, 0)) for k in ("units", "executions")}
    return [{"plan_sha256": sha, "trials": trials} for sha, trials in found.items()]


def uncounted(marks: Path) -> list[str]:
    """The starts whose trials nobody knows: a mark of another study, or a broken one, that no line records. The next plan waits for the line."""
    others = {p.name: "" for place in (marks, LEDGER) for p in place.glob("*.started*") if not p.name.startswith("multi_asset_")}
    broken = {f"multi_asset_{sha}.started.json": "" for sha, mark in _marks(marks).items() if mark is None}
    return lab_looks.uncounted(_record(), others | broken)


def earlier_units(marks: Path, approved: str = "") -> int:
    """The units tried before a plan. A plan that was started keeps the number of its start, so that a line written meanwhile neither
    changes its sha256 nor its judgement. A study puts this number into its plan."""
    own = _marks(marks).get(approved)
    if own is not None and "earlier_units" in own["trials"]:
        return int(own["trials"]["earlier_units"])
    return sum(int(m["trials"]["units"]) for m in started(marks) if m["plan_sha256"] != approved)


def open_run(plan: Mapping[str, Any], *, authorization: str, marks: Path, engine_sha256: str) -> dict[str, int]:
    """The one start of a plan: approved by its exact sha256, marked on disk BEFORE a price is read."""
    counted = validate(plan, engine_sha256=engine_sha256, marks=marks)
    sha = plan_sha256(plan)
    if authorization != sha:
        raise PlanRefused("not_authorized", "the operator approves one plan by its sha256")
    if sha in _marks(marks):  # beside the record counts as well: another folder is no second start
        raise PlanRefused("already_run", sha)
    try:
        with (marks / f"multi_asset_{sha}.started.json").open("x") as fh:
            json.dump({"plan": dict(plan), "plan_sha256": sha, "trials": counted}, fh, indent=1, sort_keys=True)
    except FileExistsError as error:
        raise PlanRefused("already_run", sha) from error
    return counted


def marked(plan_sha: str, marks: Path) -> bool:
    return (marks / f"multi_asset_{plan_sha}.started.json").is_file()


def result_sha256(result: Mapping[str, Any]) -> str:
    body = {k: v for k, v in result.items() if k != "sha256"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def result_key(result: Mapping[str, Any]) -> tuple[str, str, str, str]:
    return str(result["instrument"]), str(result["strategy_version"]), "|".join(result["window"]), str(result["scenario"])


def _result_mark(plan_sha: str, key: tuple[str, str, str, str], marks: Path) -> Path:
    return marks / f"multi_asset_{plan_sha}.{hashlib.sha256('|'.join(key).encode()).hexdigest()[:24]}.result.json"


def record_result(result: Mapping[str, Any], marks: Path) -> None:
    """One result per planned run, kept by its sha256. The same run gives the same bytes (its files and its engine are in the
    plan), so a repeat changes nothing and a different result is refused."""
    path, sha = _result_mark(str(result["plan_sha256"]), result_key(result), marks), result_sha256(result)
    try:
        with path.open("x") as fh:
            json.dump({"key": result_key(result), "result_sha256": sha}, fh)
    except FileExistsError as error:
        if json.loads(path.read_text())["result_sha256"] != sha:
            raise PlanRefused("another_result", "this planned run already has its result") from error


def recorded(result: Mapping[str, Any], marks: Path) -> bool:
    path, sha = _result_mark(str(result["plan_sha256"]), result_key(result), marks), result_sha256(result)
    return result.get("sha256") == sha and path.is_file() and json.loads(path.read_text())["result_sha256"] == sha


def check_unit(plan: Mapping[str, Any], spec: StrategySpec, *, window: tuple[datetime, datetime], scenario: str) -> tuple[str, str]:
    """The mechanism and the window's name of a planned run; anything the plan does not name is refused."""
    version = spec.version_id()
    for u in plan["units"]:
        if (u["strategy_version"], u["instrument"], u["timeframe"]) == (version, spec.instrument, spec.timeframe):
            break
    else:
        raise PlanRefused("unit_not_planned", f"{spec.instrument} {spec.timeframe} {version[:12]}")
    name = next((w for w in u["windows"] if tuple(instant(x) for x in plan["windows"][w]) == window), None)
    if name is None or scenario not in plan["scenarios"]:
        raise PlanRefused("run_not_planned", "the window or the cost scenario is not in the plan")
    return str(u["mechanism"]), name


# ---------------------------------------------------------------------------- one mechanism, several instruments
def market_bound(spec: StrategySpec) -> list[str]:
    """The rules that hold a price, or a distance in price, as a plain number: they mean something on one market only."""
    scale = {*PRICE_FIELDS, "spread"} | {n for n, i in spec.indicators.items() if i.kind in PRICE_KINDS}
    for name, ind in spec.indicators.items():
        if ind.kind in ("ema", "sma", "highest", "lowest") and ind.source in spec.indicators and ind.source not in scale:
            scale.discard(name)  # the average of an RSI is on the RSI's scale
    found = [f"{n} reads gold's own series" for n, i in spec.indicators.items() if i.kind == "external"]
    if spec.exits.min_stop_distance is not None:
        found.append("exits.min_stop_distance is a plain distance in price")
    when = spec.exits.exit_when
    exits = [*((when.buy or []) if when else []), *((when.sell or []) if when else [])]
    for cond in [*(c for e in spec.entries for c in e.all), *exits]:
        plain = cond.op == "between" or (cond.right is not None and not isinstance(cond.right, str | Scaled))
        if cond.left in scale and plain:
            found.append(f"{cond.left} {cond.op} a plain number")
    return found


def on_instrument(spec: StrategySpec, symbol: str) -> StrategySpec:
    """The same rules on another instrument, as a version of its own. Only rules in the market's own units (ATR multiples,
    ratios, times) can move: a gold price or a gold distance never does. What gold's file says about costs (its slippage and
    flat spreads in dollars, its verified sources, its decisions) stays behind: the cost file of the run brings its own."""
    instruments.symbol_of(symbol)
    if symbol == spec.instrument:
        return spec
    bound = market_bound(spec)
    if bound:
        raise PlanRefused("rule_bound_to_a_market", "; ".join(bound))
    body = spec.model_dump(mode="json", exclude_none=True)
    costs = {k: v for k, v in body["costs"].items() if k in ("spread", "commission", "slippage", "swap", "spread_statistics")}
    if "execution_spread" in body["costs"]:  # the rollover filter needs it: the broker's session, not a value
        profile = {k: v for k, v in body["costs"]["execution_spread"].items() if k != "gate_scenarios"}
        costs["execution_spread"] = {**profile, "scenarios": [{"name": "profile_base", "rule": "bucket_p50"}]}
    tail = spec.strategy_id.removeprefix("SF-").removeprefix("XAU-")
    return StrategySpec.model_validate({**body, "instrument": symbol, "strategy_id": f"SF-{symbol}-{tail}", "costs": costs,
                                        "conventions": [], "status": "RESEARCH",
                                        "description": f"{spec.strategy_id} {spec.version} on {symbol} (LAB)"})  # fmt: skip


def template(name: str, mechanisms: Sequence[Mapping[str, str]], units: Sequence[Mapping[str, Any]], windows: Mapping[str, tuple[str, str]],
             scenarios: Sequence[str], criteria: Mapping[str, str], engine_sha256: str, inputs: Mapping[str, Mapping[str, Any]],
             regimes: Sequence[str] = (), days: str = "all") -> dict[str, Any]:  # fmt: skip
    return {"format": FORMAT, "name": name, "mechanisms": [dict(m) for m in mechanisms], "units": [dict(u) for u in units],
            "days": days, "windows": {k: list(v) for k, v in windows.items()}, "scenarios": list(scenarios), "criteria": dict(criteria),
            "inputs": {k: {w: dict(f) for w, f in v.items()} for k, v in inputs.items()}, "regimes": list(regimes),
            "registry_sha256": instruments.REGISTRY_SHA256, "span_register_sha256": instrument_spans.REGISTER_SHA256,
            "engine_sha256": engine_sha256}  # fmt: skip
