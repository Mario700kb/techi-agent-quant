"""The tool that tells a defect of the data from a real move between futures and spot. Synthetic prices only."""

from __future__ import annotations

import random
from datetime import UTC, date, datetime

import pytest

from research_engine import comex_cells as cc
from tools.research import comex_apart as ca

START = int(datetime(2024, 5, 6, tzinfo=UTC).timestamp())
DAYS = 5


BAD = date(2024, 5, 8)


def world(kind: str, *, studied: bool = False) -> dict[str, dict[str, object]]:
    """Five days of one contract in minutes, and the broker's five-minute closes. ``kind`` says what is wrong."""
    draw = random.Random(3)
    gold, basis = [2000.0], [20.0]
    for _ in range(DAYS * 1440 + 30):
        gold.append(gold[-1] + draw.gauss(0, 0.5))
        basis.append(basis[-1] + (draw.gauss(0, 0.5) if kind == "market" else 0.0))
    minutes = []
    for k in range(DAYS * 1440):
        late = k - 4 if kind == "clock" and k >= 4 else k
        price = gold[late] + basis[late]
        mid = price + (30.0 if kind == "quotes" and k % 60 == 29 else 0.0)
        if kind == "one_day" and ca.day(START + 60 * k) == BAD:
            mid += draw.gauss(0, 15)
        minutes.append(cc.Minute(START + 60 * k - cc.LEAD, "GCM4", mid, mid, mid, mid, trades=1, open=price, high=price, low=price, close=price))
    close = {START + 60 * (k + 1): gold[k] for k in range(4, DAYS * 1440, 5)}
    return ca.measure(minutes, close, lambda d: kind == "one_day" and d == BAD, studied=studied)


@pytest.mark.parametrize(("kind", "cause"), [("nothing", "TOGETHER"), ("market", "MARKET"), ("clock", "TECHNICAL"), ("quotes", "TECHNICAL")])
def test_the_cause_is_named(kind: str, cause: str) -> None:
    (found,) = world(kind).values()
    assert found["cause"] == cause
    if kind == "clock":
        assert "clock" in found["explained_by"] and len(found["wrong_clock_days"]) == DAYS
    if kind == "quotes":
        assert {"single_bad_quotes", "trades_instead_of_quotes"} <= set(found["explained_by"])


def test_a_defect_on_a_left_out_day_is_found_and_does_not_touch_the_days_that_are_read() -> None:
    (whole,), (read,) = world("one_day").values(), world("one_day", studied=True).values()
    assert whole["cause"] == "TECHNICAL" and "days_the_study_leaves_out" in whole["explained_by"] and whole["only_left_out_days"] is True
    assert read["cause"] == "TOGETHER"


def test_the_limit_is_the_one_of_the_dataset_check() -> None:
    assert ca.RULE["limit"] == ca.LIMITS["spot_correlation"] == 0.9
