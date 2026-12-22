# Cost feasibility sheet (`techi-cost-feasibility/1`)

**Status: diagnostic, prepared 2026-12-23. Not a gate.** No campaign, job, gate or engine reads it, and it exits 0 with objections too. Making it mandatory needs an
operator decision.

The study of 2026-12-21 (#38) ran 90 jobs to learn something that arithmetic shows beforehand: at a stop of about 1 USD the costs were 0.4 of the risk. The sheet
puts that arithmetic before the run.

```bash
uv run python -m maq_api.research.feasibility --stop 1.0 --spread 0.20 --slippage 0.10 --commission 0.07 \
  --target-r 1.2 --edge-r 0.10 --sd-r 1.05 --trades 3600
```

It reads no market data. All prices are in units of the instrument; R is the planned loss (stop + exit slippage + commission); `commission` is the round trip as a price
distance (7 USD a lot = 0.07 for XAUUSD).

| Output | Meaning |
|---|---|
| `cost_r`, `cost_r_stress` | Spread, slippage on both sides and commission per trade, in R; the stress doubles spread and slippage |
| `gross_edge_needed_r` | The mean before costs that only reaches zero |
| `win_rate` | Fixed target only: hits without any edge, hits needed for zero, hits needed under the stress. It assumes that every trade ends at stop or target |
| `edge` | The claimed edge after costs, and the trades needed to see it (80 % power, one-sided 5 % divided by the hypotheses). Trades of one session move together, so the real need is higher |
| `objections` | `no_edge_claimed`, `edge_below_cost`, `edge_below_stressed_cost`, `too_few_trades`, `target_cannot_pay_the_stress` |

## Rules of use

- The claimed edge comes from a source that saw no protected data (XAUUSD on or after 2026-08-10), with its reference. Without a claim the sheet says so and never "feasible".
- Spread and stop are those the dataset and the cost profile of the planned stage give, not those of today's market.
- An empty list of objections is no evidence of an edge. It only says that the study could show one.

## The study of 2026-12-21, calculated afterwards

Stop 1.00 (five spreads of 0.20; median ATR(M1) 0.38), target 1.2 R:

| | |
|---|---|
| Cost per trade | 0.40 R; under the stress 0.74 R |
| Hits without an edge / needed / needed under the stress | 27 % / 45 % / 61 % |
| Hits recorded for B0 | 26.1 % |

**45 % and "about 60 %" are two conditions, not an old and a new threshold.** A target of 1.2 R after costs pays 1.2 for each loss of 1, so 1 / 2.2 = 45 % of the trades must
win to end at **zero** with the **normal** costs. With spread and slippage doubled the same trades each lose another 0.34 R, so (1 + 0.34) / 2.2 = 61 % must win to end at zero
**under the stress**. The preregistration of the study asked for a positive result in the stress runs too, so about 60 % was what passing needed. The diagnosis of 2026-12-22 quoted
that second figure. No threshold was changed, and B0 with 26.1 % misses both.

The stress figures are on the safe side: the replay charges no extra spread on a SELL that ends at its level (synthetic comparison: 0.27 R of extra cost instead of
the 0.32 R of the sheet).

`scalping_plan(atr, spread)` gives the same sheet for the frozen scalping rules at any ATR and spread.
