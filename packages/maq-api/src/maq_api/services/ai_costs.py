"""AI spend: an estimate from the tokens each provider reported and a per-model list price.

The providers report the tokens of every call (prompt / completion, thinking included); the price
per million tokens comes from a default table (public list prices, ``PRICES_AS_OF``) that the
operator can override in Settings. The result is an ESTIMATE: it ignores cache discounts, batch
rates, free tiers, taxes and price changes, and the invoice in each provider's console is the
real figure. Reading the real billed cost would need each provider's admin/billing key, which this
system does not hold.

``AgentOutput.cost_usd`` holds the estimate of a call at the prices in force when it was last
computed: at the end of the run, and again for every real call when the operator saves prices
(``recompute``). Simulated and fixture runs never get a cost.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.orm import Session, selectinload

from maq_api.db.models import AgentOutput, AnalysisRun, DashboardSetting

PRICES_KEY = "ai_prices"
PRICES_AS_OF = "2026-11-25"
MODEL_NAME = re.compile(r"^[A-Za-z0-9._:/-]{1,64}$")
MAX_PRICE = 1000.0  # USD per million tokens: anything above is a typing error

# Real provider calls only: simulated runs and fixture / synthetic data never cost anything.
REAL = and_(AnalysisRun.simulated.is_(False),
            AnalysisRun.data_origin.not_in(("fixture", "synthetic")))  # fmt: skip


def is_real(run: AnalysisRun) -> bool:
    return not run.simulated and run.data_origin not in ("fixture", "synthetic")


# USD per 1M tokens (input, output), public list prices on PRICES_AS_OF, standard tier, no cache.
# Sources disagreed for some models (DeepSeek most of all): the operator should check them
# against each provider's pricing page and correct them in Settings.
DEFAULT_PRICES: dict[str, tuple[float, float]] = {
    "gpt-6.1-terra": (1.00, 5.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
    # v03.4.9: REPORTING ONLY (an analysis account set to this model is then not shown unpriced). Source:
    # https://platform.claude.com/docs/en/about-claude/pricing, read 2026-11-25 (base input $8, output $40
    # per MTok). The Strategy Factory generator never reads this table (factory/research_models.yaml).
    "claude-fable-5-2": (8.00, 40.00),
    "gemini-3.8-flash": (0.75, 3.75),  # introductory rate; Google lists 1.50 / 7.50 from 2027-01-01
    "gemini-2.5-flash": (0.30, 2.50),
    # P-03 (2026-11-25): Google's Gemini Developer API pricing page (aistudio.google.com/docs/pricing),
    # Standard paid tier, no date-limited rate, output includes thinking tokens. Not counted: the
    # implicit-cache rate ($0.075 input; cached tokens are not reported separately, so the estimate
    # is an upper bound) and the free tier (a free-tier key is billed nothing).
    "gemini-4-hydrogen": (1.50, 7.50),
    "deepseek-flash": (0.30, 1.20),
}


# A7 (2026-12-01): prompt-cache prices, USD per 1M tokens (cache read, 5-minute cache write). Anthropic list
# prices (platform.claude.com/docs/en/about-claude/pricing, read 2026-12-01): a write costs 1.25x the input
# price, a read the listed cache-read price. Anthropic reports cached tokens SEPARATELY from input_tokens
# (cache_read_input_tokens / cache_creation_input_tokens), so they are added on top of tokens_in.
DEFAULT_CACHE_PRICES: dict[str, tuple[float, float]] = {
    "claude-sonnet-5-5": (0.10, 2.50),
    "claude-opus-5-5": (0.20, 5.00),
    "claude-fable-5-2": (0.20, 10.00),
}
# Providers whose cached tokens are reported outside the prompt-token count (added to it). OpenAI, DeepSeek and
# Gemini count cached tokens INSIDE prompt tokens: without a verified cache-read price they stay priced at the
# full input price, so their estimate remains an upper bound.
CACHE_REPORTED_SEPARATELY = frozenset({"claude"})
CACHE_WRITE_FACTOR = 1.25  # a 5-minute write when no cache price is listed for the model


@dataclass(frozen=True)
class Price:
    input_per_mtok: float
    output_per_mtok: float
    source: str  # "default" | "registry" | "operator"
    cache_read_per_mtok: float | None = None
    cache_write_per_mtok: float | None = None

    def cost(self, tokens_in: int | None, tokens_out: int | None, *, cache_read: int = 0,
             cache_write: int = 0) -> float:  # fmt: skip
        """``cache_read`` / ``cache_write``: tokens reported OUTSIDE ``tokens_in`` (Anthropic)."""
        read_price = (
            self.input_per_mtok if self.cache_read_per_mtok is None else self.cache_read_per_mtok
        )
        write_price = (self.input_per_mtok * CACHE_WRITE_FACTOR if self.cache_write_per_mtok is None
                       else self.cache_write_per_mtok)  # fmt: skip
        return ((tokens_in or 0) * self.input_per_mtok + (tokens_out or 0) * self.output_per_mtok
                + cache_read * read_price + cache_write * write_price) / 1_000_000  # fmt: skip


def overrides(session: Session) -> dict[str, dict[str, float]]:
    row = session.get(DashboardSetting, PRICES_KEY)
    raw = (row.value or {}).get("prices", {}) if row else {}
    out: dict[str, dict[str, float]] = {}
    for model, value in raw.items():
        try:
            pin, pout = float(value["input_per_mtok"]), float(value["output_per_mtok"])
        except (KeyError, TypeError, ValueError):
            continue
        if MODEL_NAME.match(str(model)) and 0 <= pin <= MAX_PRICE and 0 <= pout <= MAX_PRICE:
            out[str(model)] = {"input_per_mtok": pin, "output_per_mtok": pout}
    return out


def prices(session: Session) -> dict[str, Price]:
    """default table < AI model registry entry (v03.5.0) < operator override (Settings).

    A registry price equal to the default keeps the label "default" (the imported entries copy
    the table, so nothing changes until the operator edits a price)."""
    from maq_api.services import ai_registry

    def make(model: str, pin: float, pout: float, source: str) -> Price:
        read, write = DEFAULT_CACHE_PRICES.get(model, (None, None))
        if (pin, pout) != DEFAULT_PRICES.get(
            model
        ):  # a changed input price: no listed cache price applies
            read, write = None, None
        return Price(pin, pout, source, read, write)

    table = {m: make(m, i, o, "default") for m, (i, o) in DEFAULT_PRICES.items()}
    for model, (pin, pout) in ai_registry.registry_prices(session).items():
        if DEFAULT_PRICES.get(model) != (pin, pout):
            table[model] = make(model, pin, pout, "registry")
    for model, value in overrides(session).items():
        table[model] = make(model, value["input_per_mtok"], value["output_per_mtok"], "operator")
    return table


def flat_estimates(session: Session) -> dict[str, float]:
    """The older per-call estimate per agent (Settings → analysis), used when a model has no price."""
    row = session.get(DashboardSetting, "analysis")
    raw = (row.value or {}).get("cost_per_call_usd", {}) if row else {}
    return {str(k): float(v) for k, v in raw.items() if isinstance(v, int | float) and v >= 0}


def call_models(run: AnalysisRun) -> dict[str, str]:
    """agent id -> the model the provider said it used (provenance of the run)."""
    calls = (run.provenance or {}).get("calls") or []
    return {str(c["agent"]): str(c["model"]) for c in calls
            if isinstance(c, dict) and c.get("agent") and c.get("model")}  # fmt: skip


def model_of(output: AgentOutput, models: dict[str, str]) -> str | None:
    model = models.get(output.agent_id)
    if model:
        return model
    return output.model if output.model and output.model != output.agent_id else None


def estimate(
    output: AgentOutput, model: str | None, table: dict[str, Price], flat: dict[str, float]
) -> float | None:
    """The estimated cost of one real call, or None when nothing is known."""
    if output.status == "unavailable":
        return None  # never reached the provider
    price = table.get(model) if model else None
    if price is not None and (output.tokens_in is not None or output.tokens_out is not None):
        read = write = 0
        if output.agent_id in CACHE_REPORTED_SEPARATELY:
            meta = (output.payload or {}).get("provider_meta") or {}
            read, write = (
                _count(meta.get("cached_tokens")),
                _count(meta.get("cache_creation_tokens")),
            )
        return round(
            price.cost(output.tokens_in, output.tokens_out, cache_read=read, cache_write=write), 6
        )
    return flat.get(output.agent_id)


def _count(value: Any) -> int:
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return 0


def apply(session: Session, run: AnalysisRun) -> None:
    """Fill model and cost on the outputs of one real run (end of the run)."""
    if not is_real(run):
        return
    table, flat, models = prices(session), flat_estimates(session), call_models(run)
    for output in run.outputs:
        model = model_of(output, models)
        if model:
            output.model = model
        output.cost_usd = estimate(output, model, table, flat)


def recompute(session: Session) -> int:
    """Re-estimate every real call at the current prices; returns how many were updated."""
    table, flat = prices(session), flat_estimates(session)
    runs = session.scalars(select(AnalysisRun).where(REAL)
                           .options(selectinload(AnalysisRun.outputs)))  # fmt: skip
    changed = 0
    for run in runs:
        models = call_models(run)
        for output in run.outputs:
            model = model_of(output, models)
            cost = estimate(output, model, table, flat)
            if model and output.model != model:
                output.model = model
            if output.cost_usd != cost:
                output.cost_usd = cost
                changed += 1
    return changed


def run_cost(run: AnalysisRun) -> tuple[float | None, int | None, int | None]:
    """(estimated USD, tokens in, tokens out) of one run; None when nothing was recorded."""
    if not is_real(run):
        return None, None, None
    costs = [o.cost_usd for o in run.outputs if o.cost_usd is not None]
    ins = [o.tokens_in for o in run.outputs if o.tokens_in is not None]
    outs = [o.tokens_out for o in run.outputs if o.tokens_out is not None]
    return (round(sum(costs), 6) if costs else None, sum(ins) if ins else None,
            sum(outs) if outs else None)  # fmt: skip


def summary(session: Session, now: datetime | None = None, days: int = 30) -> dict[str, Any]:
    """Totals (today UTC, 7 / 30 days, all), per model, per day and the latest analyses."""
    now = now or datetime.now(UTC)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    windows = {"today": today, "last_7_days": today - timedelta(days=6),
               "last_30_days": today - timedelta(days=29), "all_time": None}  # fmt: skip
    table = prices(session)
    runs = list(session.scalars(
        select(AnalysisRun).where(REAL)
        .options(selectinload(AnalysisRun.outputs)).order_by(AnalysisRun.started_at.desc())
    ))  # fmt: skip
    # unpriced_calls: the provider reported usage but the model has no price (P-03);
    # unknown_cost_calls: no usage reported (mostly failed calls): the cost is unknown, never zero.
    totals = {k: {"usd": 0.0, "calls": 0, "analyses": 0, "unpriced_calls": 0,
                  "unknown_cost_calls": 0} for k in windows}  # fmt: skip
    by_model: dict[tuple[str, str], dict[str, Any]] = {}
    by_day: dict[str, dict[str, float]] = defaultdict(lambda: {"usd": 0.0, "calls": 0})
    first_day = today - timedelta(days=days - 1)
    for run in runs:
        started = _aware(run.started_at)
        reached = [o for o in run.outputs if o.status != "unavailable"]
        if not reached:
            continue
        for name, since in windows.items():
            if since is None or started >= since:
                bucket = totals[name]
                bucket["analyses"] += 1
                for o in reached:
                    bucket["calls"] += 1
                    if o.cost_usd is not None:
                        bucket["usd"] += o.cost_usd
                    elif o.tokens_in is None and o.tokens_out is None:
                        bucket["unknown_cost_calls"] += 1
                    else:
                        bucket["unpriced_calls"] += 1
        for o in reached:
            model = o.model if o.model and o.model != o.agent_id else "unknown"
            row = by_model.setdefault((o.agent_id, model), {
                "agent_id": o.agent_id, "model": model, "calls": 0, "tokens_in": 0,
                "tokens_out": 0, "usd": 0.0, "priced": model in table,
                "price": _price_view(table.get(model)),
            })  # fmt: skip
            row["calls"] += 1
            row["tokens_in"] += o.tokens_in or 0
            row["tokens_out"] += o.tokens_out or 0
            row["usd"] += o.cost_usd or 0.0
        if started >= first_day:
            day = by_day[started.date().isoformat()]
            day["calls"] += len(reached)
            day["usd"] += sum(o.cost_usd or 0.0 for o in reached)
    series = []
    for i in range(days):
        d = (first_day + timedelta(days=i)).date().isoformat()
        series.append({"day": d, "usd": round(by_day[d]["usd"], 6) if d in by_day else 0.0,
                       "calls": int(by_day[d]["calls"]) if d in by_day else 0})  # fmt: skip
    latest = []
    for run in runs[:20]:
        usd, tin, tout = run_cost(run)
        latest.append({
            "run_id": run.id, "instrument": run.instrument, "timeframe": run.timeframe,
            "started_at": _aware(run.started_at).isoformat(), "usd": usd,
            "tokens_in": tin, "tokens_out": tout,
            "agents": {o.agent_id: o.cost_usd for o in run.outputs if o.status != "unavailable"},
        })  # fmt: skip
    seen = {r["model"] for r in by_model.values()}
    return {
        "currency": "USD",
        "basis": "estimate: tokens reported by each provider x list price per model",
        "prices_as_of": PRICES_AS_OF,
        # complete: every call in the window has an estimate; otherwise usd is a lower bound
        "totals": {
            k: {
                **v,
                "usd": round(v["usd"], 4),
                "complete": v["unpriced_calls"] == 0 and v["unknown_cost_calls"] == 0,
            }
            for k, v in totals.items()
        },
        "by_model": sorted(
            ({**r, "usd": round(r["usd"], 4)} for r in by_model.values()), key=lambda r: -r["usd"]
        ),
        "by_day": series,
        "latest": latest,
        "prices": [
            {"model": m, **(_price_view(p) or {}), "used": m in seen}
            for m, p in sorted(table.items())
        ],
        # "unknown": an older call without a recorded model; it cannot be priced
        "unpriced_models": sorted(m for m in seen if m not in table and m != "unknown"),
    }


def _price_view(price: Price | None) -> dict[str, Any] | None:
    if price is None:
        return None
    return {"input_per_mtok": price.input_per_mtok, "output_per_mtok": price.output_per_mtok,
            "source": price.source}  # fmt: skip


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)
