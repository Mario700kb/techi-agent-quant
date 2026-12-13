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


def option(level: str) -> dict[str, Any]:
    for item in market_intelligence_view()["options"]:
        if item["id"] == level:
            return dict(item)
    return {"id": level, "available": False, "reason": "unknown information level", "feature_sets": []}


def market_intelligence_view() -> dict[str, Any]:
    """The operator-facing availability of the information levels and feature sets (read-only)."""
    externals = external_entries()
    accepted = [e["id"] for e in externals if e["status"] == "available"]
    reason = None if accepted else ("no external feature set has passed data-quality, licensing and causal-alignment "
                                    "acceptance")  # fmt: skip
    return {"format": FORMAT, "options": [
        {"id": "price_only", "available": True, "reason": None, "feature_sets": []},
        {"id": "price_regimes", "available": True, "reason": None, "feature_sets": [REGIME_SET]},
        {"id": "price_regimes_external", "available": bool(accepted), "reason": reason,
         "feature_sets": [REGIME_SET, *accepted] if accepted else []}],
        "feature_sets": [_regime_entry(), *externals]}  # fmt: skip
