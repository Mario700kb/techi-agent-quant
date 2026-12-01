"""A7 (2026-12-01): cost estimates count prompt-cache writes and reads where the provider reports them apart.

Production evidence: a Claude call with a 992-token cache write was estimated without it (Anthropic reports
cache tokens outside input_tokens), which understated the cost and would have overstated any saving.
"""

from __future__ import annotations

import pytest

from maq_api.db.models import AgentOutput
from maq_api.services import ai_costs
from maq_api.services.ai_costs import DEFAULT_CACHE_PRICES, DEFAULT_PRICES, Price, estimate


def output(agent: str, tokens_in: int, tokens_out: int, **meta: int) -> AgentOutput:
    return AgentOutput(agent_id=agent, status="ok", tokens_in=tokens_in, tokens_out=tokens_out,
                       payload={"provider_meta": {"finish_reason": "end_turn", **meta}})  # fmt: skip


def table() -> dict[str, Price]:
    def make(model: str) -> Price:
        read, write = DEFAULT_CACHE_PRICES.get(model, (None, None))
        return Price(*DEFAULT_PRICES[model], "default", read, write)

    return {m: make(m) for m in DEFAULT_PRICES}


def test_claude_cache_write_and_read_are_added_at_their_prices() -> None:
    # the production call: 7358 input, 664 output, 992 written to the cache
    cost = estimate(output("claude", 7358, 664, cached_tokens=0, cache_creation_tokens=992),
                    "claude-sonnet-5-5", table(), {})  # fmt: skip
    expected = (7358 * 2.00 + 664 * 10.00 + 992 * 2.50) / 1e6
    assert cost == pytest.approx(expected, abs=1e-6)
    assert cost - (7358 * 2.00 + 664 * 10.00) / 1e6 == pytest.approx(
        0.00248, abs=1e-6
    )  # was missing
    read = estimate(
        output("claude", 7358, 664, cached_tokens=992), "claude-sonnet-5-5", table(), {}
    )
    assert read == pytest.approx((7358 * 2.00 + 664 * 10.00 + 992 * 0.10) / 1e6, abs=1e-6)


def test_without_cache_tokens_the_estimate_is_unchanged() -> None:
    plain = estimate(output("claude", 8353, 897), "claude-sonnet-5-5", table(), {})
    assert plain == pytest.approx((8353 * 2.00 + 897 * 10.00) / 1e6, abs=1e-6)


def test_providers_counting_cache_inside_prompt_tokens_stay_an_upper_bound() -> None:
    # DeepSeek / OpenAI / Gemini report cached tokens INSIDE prompt tokens: nothing is added on top
    ds = estimate(output("deepseek", 6873, 551, cached_tokens=640), "deepseek-flash", table(), {})
    assert ds == pytest.approx((6873 * 0.30 + 551 * 1.20) / 1e6, abs=1e-6)


def test_an_unlisted_cache_price_falls_back_to_input_and_a_125_percent_write() -> None:
    price = Price(
        3.0, 15.0, "operator"
    )  # an operator price: the listed cache price no longer applies
    assert price.cost(1000, 0, cache_read=1000, cache_write=1000) == pytest.approx(
        (1000 * 3.0 + 1000 * 3.0 + 1000 * 3.75) / 1e6
    )


def test_a_changed_input_price_drops_the_listed_cache_price(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from maq_api.services import ai_registry

    monkeypatch.setattr(ai_registry, "registry_prices", lambda session: {})
    monkeypatch.setattr(ai_costs, "overrides",
                        lambda session: {"claude-sonnet-5-5": {"input_per_mtok": 3.0, "output_per_mtok": 15.0}})  # fmt: skip
    prices = ai_costs.prices(None)  # type: ignore[arg-type]
    assert prices["claude-sonnet-5-5"].cache_read_per_mtok is None
    assert prices["claude-opus-5-5"].cache_read_per_mtok == 0.20
