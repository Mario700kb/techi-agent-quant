"""A7 cost optimisation (EXPERIMENTAL; nothing here changes a live AI request).

* ``compact_snapshot``: the same market context in fewer tokens. Bar series become columns
  (``{"columns": [...], "rows": [[...], ...]}``) and the JSON loses its indentation. No value is
  dropped or rounded: ``expand`` restores the original series exactly (tested).
* ``cacheable_system``: the system prompt with the output schema appended, so the stable part of
  every request is one prefix a provider can cache; the per-call part is only the snapshot.
* ``estimate``: what those two changes would save per provider, from RECORDED usage (the observed
  input tokens per character of the live request), the price table and the documented cache
  discounts below (assumptions to confirm against each provider's current price list).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, Final

SERIES: Final = ("rates", "recent_m5")
# Fraction of the input price charged for a cache hit (provider documentation; to be re-checked):
CACHE_HIT_FRACTION: Final[dict[str, float]] = {
    "claude": 0.10,  # explicit cache_control breakpoint; a cache write costs 1.25x once
    "gpt": 0.50,  # automatic prefix caching (prefix >= 1024 tokens)
    "gemini": 0.25,  # implicit caching on supported models
    "deepseek": 0.10,  # automatic context caching (disk)
}
MIN_CACHEABLE_TOKENS: Final = 1024


def live_user_message(snapshot: Mapping[str, Any], schema: Mapping[str, Any]) -> str:
    """Byte-identical to ``agents.prompt_builder.build_prompt`` (the live request; pinned by a test)."""
    return ("Market snapshot (JSON):\n" + json.dumps(snapshot, indent=2, sort_keys=True)
            + "\n\nReturn a JSON object that matches this schema exactly:\n"
            + json.dumps(schema, indent=2, sort_keys=True) + "\n")  # fmt: skip


def _columnar(series: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    columns = list(series[0].keys()) if series else []
    return {"columns": columns, "rows": [[bar.get(c) for c in columns] for bar in series]}


def compact_snapshot(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(snapshot)
    for key in SERIES:
        series = out.get(key)
        if isinstance(series, list) and series and all(isinstance(b, dict) for b in series):
            out[key] = _columnar(series)
    return out


def expand(compact: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(compact)
    for key in SERIES:
        block = out.get(key)
        if isinstance(block, dict) and "columns" in block:
            out[key] = [dict(zip(block["columns"], row, strict=True)) for row in block["rows"]]
    return out


def compact_user_message(snapshot: Mapping[str, Any]) -> str:
    body = json.dumps(compact_snapshot(snapshot), separators=(",", ":"), sort_keys=True)
    return ("Market snapshot (compact JSON; bar series are columns: 'columns' names the fields of "
            "each row in 'rows', oldest first):\n" + body + "\n")  # fmt: skip


def cacheable_system(system_prompt: str, schema: Mapping[str, Any]) -> str:
    return (system_prompt.rstrip() + "\n\nReturn a JSON object that matches this schema exactly:\n"
            + json.dumps(schema, separators=(",", ":"), sort_keys=True) + "\n")  # fmt: skip


def estimate(snapshot: Mapping[str, Any], system_prompt: str, schema: Mapping[str, Any],
             observed: Mapping[str, Mapping[str, float]],
             prices: Mapping[str, tuple[float, float]]) -> dict[str, Any]:  # fmt: skip
    """``observed`` = {agent: {"input_tokens", "output_tokens", "model"}} averaged from recorded
    calls on this kind of snapshot; ``prices`` = {model: (input_per_mtok, output_per_mtok)}."""
    live_chars = len(system_prompt) + len(live_user_message(snapshot, schema))
    system_c = cacheable_system(system_prompt, schema)
    compact_chars = len(system_c) + len(compact_user_message(snapshot))
    prefix_share = len(system_c) / compact_chars
    out: dict[str, Any] = {}
    for agent, obs in observed.items():
        tokens_in, tokens_out = float(obs["input_tokens"]), float(obs.get("output_tokens") or 0)
        price_in, price_out = prices.get(str(obs.get("model")), (0.0, 0.0))
        per_char = tokens_in / live_chars
        compact_in = per_char * compact_chars
        prefix = compact_in * prefix_share
        hit = CACHE_HIT_FRACTION.get(agent, 1.0) if prefix >= MIN_CACHEABLE_TOKENS else 1.0
        cached_cost_in = (compact_in - prefix + prefix * hit) * price_in / 1e6
        now_in = tokens_in * price_in / 1e6
        out_cost = tokens_out * price_out / 1e6
        out[agent] = {
            "model": obs.get("model"),
            "input_tokens_now": round(tokens_in),
            "input_tokens_compact": round(compact_in),
            "cacheable_prefix_tokens": round(prefix),
            "cache_applies": hit < 1.0,
            "cost_per_call_now": round(now_in + out_cost, 6),
            "cost_per_call_compact": round(compact_in * price_in / 1e6 + out_cost, 6),
            "cost_per_call_compact_cached": round(cached_cost_in + out_cost, 6),
            "output_share_of_cost": round(out_cost / (now_in + out_cost), 4) if now_in + out_cost else None,
            "per_1k_fewer_output_tokens": round(1000 * price_out / 1e6, 6),
        }  # fmt: skip
    now = sum(v["cost_per_call_now"] for v in out.values())
    best = sum(v["cost_per_call_compact_cached"] for v in out.values())
    return {
        "chars": {"live": live_chars, "compact": compact_chars},
        "input_reduction": round(1 - compact_chars / live_chars, 4),
        "providers": out,
        "analysis_cost_now": round(now, 6),
        "analysis_cost_compact_cached": round(best, 6),
        "saving_per_analysis": round(now - best, 6),
        "saving_share": round((now - best) / now, 4) if now else None,
        "note": "estimate from recorded usage; live requests are unchanged; cache fractions are documented assumptions",
    }


def from_recorded(session: Any, system_prompt: str, schema: Mapping[str, Any],
                  prices: Mapping[str, tuple[float, float]], *, limit: int = 50) -> dict[str, Any]:  # fmt: skip
    """The estimate averaged over the latest real runs that carry their decision snapshot, each run
    paired with its own recorded token usage. Read only; no snapshot body leaves this function."""
    from sqlalchemy import select

    from maq_api.db.models import AgentOutput, AnalysisRun

    runs = [r for r in session.scalars(select(AnalysisRun).where(AnalysisRun.simulated.is_(False))
                                       .order_by(AnalysisRun.started_at.desc()).limit(limit * 4))
            if isinstance((r.provenance or {}).get("decision_snapshot"), dict)][:limit]  # fmt: skip
    results = []
    for run in runs:
        outs = session.scalars(select(AgentOutput).where(AgentOutput.run_id == run.id,
                                                         AgentOutput.tokens_in.is_not(None))).all()  # fmt: skip
        observed = {o.agent_id: {"input_tokens": o.tokens_in, "output_tokens": o.tokens_out or 0,
                                 "model": o.model} for o in outs}  # fmt: skip
        if observed:
            body = run.provenance["decision_snapshot"].get("body") or {}
            results.append(estimate(body, system_prompt, schema, observed, prices))
    if not results:
        return {"runs": 0, "note": "no recorded decision snapshot with token usage yet"}

    def avg(key: str) -> float:
        return round(sum(float(r[key] or 0) for r in results) / len(results), 6)

    return {"runs": len(results), "input_reduction": avg("input_reduction"),
            "analysis_cost_now": avg("analysis_cost_now"),
            "analysis_cost_compact_cached": avg("analysis_cost_compact_cached"),
            "saving_per_analysis": avg("saving_per_analysis"), "saving_share": avg("saving_share"),
            "latest": results[0], "live_requests_changed": False}  # fmt: skip
