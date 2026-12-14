"""Market Intelligence feature registry (``techi-market-intelligence/1``): the versioned feature sets a research
campaign may read, their provenance, causality rule and availability. Pure, no I/O except the read-only external
manifest check of :mod:`maq_api.features.external` (absent = disabled, fail closed).

* ``techi-features-regime/1`` (P1, accepted): causal regimes derived from the campaign's own bars
  (:mod:`maq_api.factory.indicators_regime`); always available.
* external sets (P2): available only when :func:`maq_api.features.external.accepted_sets` lists them (a registered,
  integrity-checked, licence-cleared, causally aligned dataset). None is accepted, so ``price_regimes_external`` is
  unavailable and the research schema refuses it.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final

FORMAT: Final = "techi-market-intelligence/1"
INFORMATION_LEVELS: Final = ("price_only", "price_regimes", "price_regimes_external")
REGIME_SET: Final = "techi-features-regime/1"


def _regime_entry() -> dict[str, Any]:
    from maq_api.factory import indicators_regime

    entry = indicators_regime.describe()
    return {"id": entry["id"], "status": "available", "description": "causal market regimes (trend, range, volatility, "
            "transition, directional strength) from the campaign's own bars", "provenance": {
                "definition": entry["definition"], "params_sha256": entry["params_sha256"],
                "source": entry["source"]}, "coverage": "the campaign's dataset (no external data)",
            "warmup_bars": entry["warmup_bars"], "warnings": [
                f"undefined (no signal) during the first {entry['warmup_bars']} bars of the loaded window"]}  # fmt: skip


def external_entries() -> list[dict[str, Any]]:
    from maq_api.features import external

    return external.registry_entries()


def staged_feature_files(index: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """The accepted feature files present in the research store index (``index["features"]``, written by
    ``stage_inputs`` from registered records only)."""
    from maq_api.features import external

    found = (index or {}).get("features") or {}
    return {sha: dict(e) for sha, e in found.items() if isinstance(e, Mapping)
            and e.get("feature_set") in external.ACCEPTED_FEATURE_SETS and e.get("file") in ("written", "kept")}  # fmt: skip


def _when(value: Any) -> datetime:
    t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return t if t.tzinfo is not None else t.replace(tzinfo=UTC)


def _covers(entry: Mapping[str, Any], start: str, end: str) -> bool:
    """A declared span holds the whole [start, end) window (instants compared, never strings)."""
    try:
        a0, b0 = _when(start), _when(end)
        return any(_when(a) <= a0 and b0 <= _when(b) for a, b in entry.get("spans") or [])
    except ValueError:
        return False


def feature_file_for(index: Mapping[str, Any] | None, partition: Mapping[str, Any]) -> str | None:
    """The staged, accepted feature file whose spans cover a campaign's search and selection windows (the lowest sha
    when several do: deterministic), else None."""
    start = str(((partition.get("search") or {}).get("start")) or "")
    end = str(((partition.get("selection") or {}).get("end")) or "")
    if not start or not end:
        return None
    fits = sorted(sha for sha, e in staged_feature_files(index).items() if _covers(e, start, end))
    return fits[0] if fits else None


def option(level: str, index: Mapping[str, Any] | None = None) -> dict[str, Any]:
    for item in market_intelligence_view(index)["options"]:
        if item["id"] == level:
            return dict(item)
    return {"id": level, "available": False, "reason": "unknown information level", "feature_sets": []}


def market_intelligence_view(index: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The operator-facing availability of the information levels and feature sets (read-only). With the research
    store ``index`` the external level is available only when an accepted feature file is actually staged; without
    it (configuration validation) only the code-level acceptance is known and campaign initialisation re-checks."""
    externals = external_entries()
    accepted = [e["id"] for e in externals if e["status"] == "available"]
    reason = None if accepted else ("no external feature set has passed data-quality, licensing and causal-alignment "
                                    "acceptance")  # fmt: skip
    if accepted and index is not None and not staged_feature_files(index):
        accepted, reason = [], "no accepted feature file is staged in the research store (operator: register + stage)"
    for e in externals:
        if e["status"] == "available" and index is not None:
            staged = staged_feature_files(index)
            e["coverage"] = sorted({tuple(span) for f in staged.values() for span in f.get("spans") or []}) or None
            if not staged:
                e["warnings"] = [*e.get("warnings", []), "no feature file staged yet"]
    return {"format": FORMAT, "options": [
        {"id": "price_only", "available": True, "reason": None, "feature_sets": []},
        {"id": "price_regimes", "available": True, "reason": None, "feature_sets": [REGIME_SET]},
        {"id": "price_regimes_external", "available": bool(accepted), "reason": reason,
         "feature_sets": [REGIME_SET, *accepted] if accepted else []}],
        "feature_sets": [_regime_entry(), *externals]}  # fmt: skip


def creation_problem(fields: Mapping[str, Any], index: Mapping[str, Any] | None) -> str | None:
    """The refusal of a campaign body whose information level is not available with the CURRENT research store (an
    external level needs a staged accepted feature file), else None. The create route and the wizard check it."""
    gen = fields.get("generation") if isinstance(fields.get("generation"), Mapping) else {}
    evo = (gen or {}).get("evolution") if isinstance((gen or {}).get("evolution"), Mapping) else {}
    level = (evo or {}).get("information")
    if not isinstance(level, str) or level in ("price_only", "price_regimes"):
        return None
    found = option(level, index)
    return None if found["available"] else f"generation.evolution.information: {level} is not available ({found['reason']})"
