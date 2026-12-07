"""Dataset -> strategy timeframe resolution (``techi-timeframe-resolution/1``), one rule for the planner and the engine.

A campaign selects ONE development dataset; its strategies may run on different timeframes (B3: H5-VEX on M15,
H1-TSM / H3-SPB on M5). The engine never receives bars of another timeframe: it either uses the dataset's own bars
(``native``) or derives the strategy timeframe by a DETERMINISTIC aggregation of complete buckets:

* MT5 export (``techi-mt5-export/1``, broker server time converted by the recorded rule) M5 -> M15 / H1:
  ``maq_api.factory.timeframes`` (``techi-aggregate/1``, the factory's M5 aggregator, unchanged).
* Third-party M1 (``techi-thirdparty-bars/1``, UTC by an approved clock rule) -> M5 / M15 / H1:
  ``research_engine.backtest.aggregate_m1`` (``techi-aggregate-m1/1``).

Both: UTC buckets from 00:00 UTC (whole-hour broker offsets keep them aligned on the server clock), first open /
max high / min low / last close, a bucket is emitted only when EVERY constituent bar is present (closed candles
only; an incomplete bucket is dropped, never filled, and becomes missing time for the engine's gap rule), and
nothing after the window end or the hold-out boundary is read. Anything else (a coarser dataset, M30 / H4 / D1, an
MT5 M1 export) is refused before a job is scheduled (``timeframe_mismatch``) and again by the engine.
"""

from __future__ import annotations

from typing import Any, Final, Protocol

FORMAT: Final = "techi-timeframe-resolution/1"
MINUTES: Final = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}
#: (source kind, source timeframe) -> {target timeframe: method}
AGGREGATIONS: Final = {
    ("mt5_export", "M5"): {"M15": "techi-aggregate/1", "H1": "techi-aggregate/1"},
    ("third_party", "M1"): {"M5": "techi-aggregate-m1/1", "M15": "techi-aggregate-m1/1",
                            "H1": "techi-aggregate-m1/1"},
}  # fmt: skip


class ResolutionError(ValueError):
    code = "timeframe_mismatch"


def normalize(timeframe: str | None) -> str:
    """``PERIOD_M5`` (MT5 header) or ``M5`` -> ``M5``."""
    value = str(timeframe or "").removeprefix("PERIOD_")
    if value not in MINUTES:
        raise ResolutionError(f"unknown timeframe {timeframe!r}")
    return value


def resolve(
    source_kind: str, dataset_timeframe: str | None, strategy_timeframe: str
) -> dict[str, str]:
    """``{"mode": "native"|"aggregate", "source": tf, "target": tf, "method": ...}`` or ``ResolutionError``."""
    source, target = normalize(dataset_timeframe), normalize(strategy_timeframe)
    if source == target:
        return {
            "format": FORMAT,
            "mode": "native",
            "source": source,
            "target": target,
            "method": "native",
        }
    method = AGGREGATIONS.get((source_kind, source), {}).get(target)
    if method is None:
        why = ("a dataset coarser than the strategy timeframe cannot be used" if MINUTES[source] > MINUTES[target]
               else f"no supported aggregation {source} -> {target} for a {source_kind} dataset")  # fmt: skip
        raise ResolutionError(f"{source} bars for a {target} strategy: {why}")
    return {
        "format": FORMAT,
        "mode": "aggregate",
        "source": source,
        "target": target,
        "method": method,
    }


#: H9 (``techi-dataset-compatibility/1``): what a dataset of each source kind can supply to a strategy. A third-party
#: feed's spread column is a source quote minimum, never a broker spread: it is never read (research engine).
COMPATIBILITY_FORMAT: Final = "techi-dataset-compatibility/1"
CAPABILITIES: Final = {"mt5_export": frozenset({"broker_bar_spread"}), "third_party": frozenset()}
BAR_SPREAD_CAPABILITY: Final = "broker_bar_spread"


class _ReadsBarSpread(Protocol):
    def bar_spread_readers(self) -> list[str]: ...


def compatibility(source_kind: str, spec: _ReadsBarSpread) -> dict[str, Any] | None:
    """None when a dataset of ``source_kind`` can run the strategy, else the missing capability (fail closed for an
    unknown source kind). The one compatibility rule: the campaign planner applies it BEFORE scheduling (no job
    known to fail is created) and the research engine applies it again at run time (``bar_spread_unsupported``)."""
    readers = spec.bar_spread_readers()
    if not readers or BAR_SPREAD_CAPABILITY in CAPABILITIES.get(source_kind, frozenset()):
        return None
    return {"format": COMPATIBILITY_FORMAT, "code": "dataset_incompatible", "capability": BAR_SPREAD_CAPABILITY,
            "source_kind": source_kind, "features": readers,
            "detail": f"the strategy reads the bar spread ({', '.join(readers)}); a {source_kind} dataset has no "
                      "broker bar spread (a third-party spread column is never read): it needs a broker MT5 export"}  # fmt: skip


#: techi-dataset-capabilities/1: the capability view of ONE dataset (what it can supply, which strategy timeframes
#: resolve on it). Read from the same two tables as the planner and the engine (``CAPABILITIES`` / ``AGGREGATIONS``):
#: never a second rule.
VIEW_FORMAT: Final = "techi-dataset-capabilities/1"


def supported_timeframes(source_kind: str, dataset_timeframe: str | None) -> list[str]:
    """The strategy timeframes ``resolve`` accepts on a dataset: its own (native) plus every supported aggregation
    target, shortest first. Unknown or unreadable timeframe: none (fail closed)."""
    try:
        source = normalize(dataset_timeframe)
    except ResolutionError:
        return []
    found = {source, *AGGREGATIONS.get((source_kind, source), {})}
    return sorted(found, key=lambda tf: MINUTES[tf])


def view(source_kind: str, dataset_timeframe: str | None) -> dict[str, Any]:
    """``{format, source_kind, timeframe, capabilities, strategy_timeframes}`` of a dataset of ``source_kind``."""
    return {"format": VIEW_FORMAT, "source_kind": source_kind, "timeframe": dataset_timeframe,
            "capabilities": sorted(CAPABILITIES.get(source_kind, frozenset())),
            "strategy_timeframes": supported_timeframes(source_kind, dataset_timeframe)}  # fmt: skip

