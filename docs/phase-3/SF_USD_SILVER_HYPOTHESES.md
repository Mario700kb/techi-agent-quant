# Two intraday hypotheses with the dollar and silver (`techi-cross-asset-study/1`)

**Status 2026-12-23: implemented for the LAB, tested on synthetic prices only. No backtest has been run.** A run needs the operator's approval of the plan's sha256.
Nothing here is in production, reaches a campaign, a generator, Fusion, Intraday or Scalping, or changes a gate.

The rules were written by an isolated author before any test and frozen (rules text sha256 `984acd5c…`). A third hypothesis (C, dollar news hour) was dropped by the
operator. No number may be changed after a result is seen; a change is a new plan and a new hypothesis.

## Rules

Common: XAUUSD H1; decision at a bar's close, entry at the next bar's open; no target; at most one trade a day; no trade on days when CME metals close early or stay
closed; every dollar or silver bar must close exactly at the decision (age 0), else no trade that day. G, U and S are the log returns of gold, of the dollar proxy
(`techi-usd-proxy/2`) and of silver.

| | B: unconfirmed gold move (first) | A: unfinished dollar pass-through (second) |
|---|---|---|
| Idea | A gold move that neither the dollar nor silver explains is more often order pressure than news, and part of it returns | Buyers outside the dollar area react late to a dollar move |
| Decision | 14:00 UTC | 08:00 UTC |
| Estimate | Least squares of G on U and S over 500 hours, no intercept: explained move F, residual deviation s | beta of G on U over 500 hours, no intercept; no trade unless beta < 0 |
| Entry | Against the six-hour gold move when the unexplained part is at least 1.0 x sqrt(6) x s and F is at most half of the move | With the dollar-implied direction when the 24-hour dollar move is at least 1.0 standard deviation and gold has made less than the implied move |
| Stop | 1.5 x ATR14 | 2.0 x ATR14 |
| Exit | 20:00 UTC | 16:00 UTC |
| Control 1 | Fade moves of that size that ARE mostly explained | Gold has already made the implied move |
| Control 2 | Dollar and silver returns of the day before | Dollar return of the day before |

**Hours with missing minutes:** no input reads one. Entry and exit use the first price of the hour, so a missing minute does not move the 20:00 exit past the daily
break. ATR14 includes such hours. The result counts late exits, signals without an entry price and trades held across 30 or more missing minutes.

**One wording to confirm before A runs:** its dollar threshold uses the existing `usd_ret_z`, which compares with the 500 decisions *before* this one and subtracts their
mean. The rules text describes it as including this one, mean not subtracted.

**Costs:** 0.37 USD per ounce and round trip (spread 0.20, slippage 0.10, commission 0.07); the stress doubles all three. The spread of 2018-2021 is an assumption.

**Pass rules, all required:** mean net R above zero (one-sided, Holm over the two hypotheses at 5 %); above zero at doubled cost; buys and sells each zero or more; above
zero in 2018-2021 and in 2024-2025; above both controls (a control without trades is not beaten); B not positive in London summer alone. G1-G5 stay as they are and come on top. A pass is a reason to test on
unseen data, not a proof.

## Code

- `maq_api.features.confirmation` (`techi-features-confirmation/1`): the four inputs. Strictly trailing, `None` when anything is missing.
- `factory.spec.STUDY_FEATURES`: a `techi-strategy/4` specification may read them. They are not in the generator's catalog, and the campaign runner supplies no values for
  them, so such a specification cannot run in a campaign.
- `research_engine.cross_asset_study`: the plan, the specifications, the controls and the pass rules on top of the ordinary `engine.run`. It is not a new engine.

```bash
uv run python -m research_engine.cross_asset_study plan                      # the plan and its sha256
uv run python -m research_engine.cross_asset_study readiness --store DIR     # days with complete inputs; no decision, no price
MAQ_CROSS_ASSET_STUDY_AUTHORIZED=<sha256> uv run python -m research_engine.cross_asset_study run B --store DIR --out B.json
```

`run` refuses without the exact sha256 (exit 3), as does every function that would trade on the real files; it refuses A before B and never overwrites a result. The
result also states the median stop in USD (expected 8-12; the 2025 stops seen while freezing were wider: B 13.3, A 16.2), and whether the lead over control 1 is
significant: a pass without it is "profitable, mechanism not shown". The sha256 covers the plan, the engine and every source file that decides
a value, so an edit needs a new approval.

## Data

| Period | Gold | Dollar and silver | Use |
|---|---|---|---|
| 2018-01 to 2021-11 | HistData M1 | IC Markets H1 | Development |
| 2024-01 to 2025-09-25 | IC Markets M5 | IC Markets H1 | Development |
| 2022-2023 | reserved | not in the store | Validation, only after a pass |
| 2010-2017 | HistData M1 | none | Cannot be used here |
| From 2026-08-10 | protected | - | Never read |

After a run the executions are recorded in the trial ledger as development looks (one per hypothesis; the controls and the stress are executions of it); N is never reset.
