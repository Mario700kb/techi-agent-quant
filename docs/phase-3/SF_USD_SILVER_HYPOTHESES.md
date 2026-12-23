# Two intraday hypotheses with the dollar and silver (`techi-cross-asset-study/1`)

**Status 2026-12-23: CLOSED. B and A were each run once and failed: NO-GO (results below). The operator closed this family: no variant of either rule is to be created.** Nothing here is in production, reaches a campaign, a generator, Fusion,
Intraday or Scalping, or changes a gate.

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

**The dollar threshold of A, exactly as coded** (`features/crossasset.py`, `usd_ret_z`), documented before A ran:

- `P(t)` = the dollar proxy (`techi-usd-proxy/2`, a log index; up = stronger dollar); `U24(t) = P(t) - P(t-24)`, counted in gold H1 decisions.
- `m` = mean of `U24` over the 500 decisions `t-500 ... t-1`; `sd = sqrt(sum((U24(k) - m)^2) / (n - 1))` over the same decisions (at least 100 defined).
- `z(t) = U24(t) / sd`. Buy when `z <= -1.0`, sell when `z >= 1.0`. The mean is subtracted inside `sd` only, **not** from the dollar move itself.

The rules text says: the 500 decisions ending at `t`, deviation around zero. The rule itself names `usd_ret_z`. The economic idea is unchanged: the same 24-hour dollar move,
the same direction (it is the sign of `U24` in both), the same "at least one ordinary move" size. Checked before the run on dollar inputs only, with the criterion fixed first
(same direction always, same answer on at least 95 % of complete days in each period): same direction on all 1 361 days; same answer on 944 of 952 days (99.2 %) in 2018-2021 and
405 of 409 (99.0 %) in 2024-2025. **Not material**, so A ran under the unchanged plan. Evidence: `docs/evidence/cross-asset-study/A_THRESHOLD_CHECK_20261223.json`.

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

## Result of B (2026-12-23): NO-GO

One run in the LAB under plan `9e7a242f36875e0c83eb3d4dec766f3605868187de4c08296f311af9cea4d870`, commit `e51ea5a`, after full CI and Security. Every pass rule failed, and the
rule loses before costs as well. No parameter was changed.

| | Trades | Win rate | Profit factor | R before costs | Net R | Net R, doubled costs | Max drawdown | Sharpe (year) |
|---|---|---|---|---|---|---|---|---|
| All | 224 | 38.4 % | 0.73 | -0.084 | **-0.142** (t -2.05) | -0.191 | 34.7 R | - |
| 2018-2021 | 140 | 36.4 % | 0.74 | -0.066 | -0.138 | -0.197 | 19.3 R / 4.7 % | -0.74 |
| 2024-2025 | 84 | 41.7 % | 0.70 | -0.113 | -0.148 | -0.181 | 16.2 R / 4.2 % | -1.06 |
| Buys | 96 | 41.7 % | 0.84 | -0.016 | -0.076 | - | 11.0 R | - |
| Sells | 128 | 35.9 % | 0.65 | -0.134 | -0.191 | - | 28.5 R | - |

R before costs = net R plus spread, slippage and commission over the stop. Percent drawdown is on an account that risks 0.25 % a trade.

| Gate | 2018-2021 | 2024-2025 |
|---|---|---|
| G1 expectancy above zero | fail | fail |
| G2 above 95 % of random strategies | fail (above 28 %) | fail (above 20 %) |
| G3 drawdown at most 10 % | pass (4.7 %) | pass (4.2 %) |
| G4 | not computed: G1 and G2 fail | same |
| G5 at least 100 trades | pass (140) | fail (84) |

- **Controls:** fading moves that ARE explained gave -0.089 R, and the confirmation of the day before gave -0.093 R. B is worse than both, so the idea "an unexplained move
  returns" is not supported by these data.
- **Season:** -0.117 R in London summer, -0.186 R in winter. Entry one hour later: -0.150 R.
- **Execution:** no late exit, no trade held across 30 or more missing minutes, no signal without a price. Median stop 6.2 USD (2018-2021) and 10.2 USD (2024-2025).
- **Not a reason to trade the opposite:** that would be a new hypothesis chosen after seeing this result.
- **Trial accounting:** see below.

Evidence: `docs/evidence/cross-asset-study/B_20261223.json` (the result with every trade) and `B_20261223_FIGURES.json`. The profit factor, win rate, Sharpe and random-strategy figures
were read from the same run by a listener outside the study's code; it leaves the result byte-identical on synthetic prices.

## Result of A (2026-12-23): NO-GO

One run in the LAB under the same plan `9e7a242f36875e0c83eb3d4dec766f3605868187de4c08296f311af9cea4d870`; the execution code is identical to `e51ea5a`, so full CI was not repeated.
Level 2.5 %, because B had failed. All five pass rules failed, and the rule loses before costs as well.

| | Trades | Win rate | Profit factor | R before costs | Net R | Net R, doubled costs | Max drawdown | Sharpe (year) |
|---|---|---|---|---|---|---|---|---|
| All | 211 | 33.2 % | 0.74 | -0.093 | **-0.160** (t -1.77) | -0.207 | 33.7 R | - |
| 2018-2021 | 160 | 33.1 % | 0.73 | -0.090 | -0.166 | -0.222 | 26.6 R / 6.4 % | -0.80 |
| 2024-2025 | 51 | 33.3 % | 0.77 | -0.105 | -0.139 | -0.161 | 10.5 R / 2.8 % | -0.56 |
| Buys | 99 | 33.3 % | 0.70 | -0.117 | -0.182 | - | 18.2 R | - |
| Sells | 112 | 33.0 % | 0.77 | -0.072 | -0.140 | - | 23.3 R | - |

| Gate | 2018-2021 | 2024-2025 |
|---|---|---|
| G1 expectancy above zero | fail | fail |
| G2 above 95 % of random strategies | fail (above 26 %) | fail (above 35 %) |
| G3 drawdown at most 10 % | pass (6.4 %) | pass (2.8 %) |
| G4 | not computed: G1 and G2 fail | same |
| G5 at least 100 trades | pass (160) | fail (51) |

- **Controls:** the same dollar move when gold had already followed gave +0.041 R (229 trades, t 0.46, not distinguishable from zero); the dollar of the day before gave -0.179 R.
  A is 0.20 R behind the first. Gold that has not followed the dollar did not catch up in these data.
- **The +0.041 R is not a finding:** it is a control, far from significant, and seen only after the run. The family is closed.
- **Execution:** no late exit, no trade held across 30 or more missing minutes, no signal without a price. Median stop 5.5 USD (2018-2021) and 11.1 USD (2024-2025).

Evidence: `docs/evidence/cross-asset-study/A_20261223.json` (every trade) and `A_20261223_FIGURES.json`.

## Trial accounting

Both looks are recorded in `docs/evidence/ledger/LAB_LOOKS.jsonl` (append-only): two selection trials (N_sel +2) and 18 executions (N_raw +18: B 10, A 8). The production ledger
is derived from the production database, which was not touched, and **no code reads this file**. Until the looks are registered there, whoever computes a DSR for a strategy of this
programme must add them by hand.
