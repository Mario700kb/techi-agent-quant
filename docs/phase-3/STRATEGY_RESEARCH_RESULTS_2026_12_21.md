# Scalping study techi-scalp-study/1: development results (2026-12-21)

Preregistration `da0ad45a2d73…`, experiment `x-0031`, 90 of 90 jobs succeeded, 0 failed, evidence registered (90 links). No AI call. Research only.

**Decision: no development candidate. NO-GO for all 17 variants. The robustness stage is not submitted.**

| Variant | Trades | Mean net R | PF | Win % | Max DD USD | MFE / MAE (median R) | Delta vs B0 (R) | 95 % bootstrap CI | Holm p | G2 | Combined stress R | R before costs | Same trades as B0 | Last trade |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| B0 | 3636 | -0.393 | 0.27 | 26.1 | 9533 | 0.21 / 0.90 | n/a | n/a … n/a | n/a | fail | -0.679 | +0.056 | 100 % | 2018-11-15 |
| S2-m1-1.0 | 3636 | -0.395 | 0.27 | 25.9 | 9532 | 0.21 / 0.91 | -0.002 | -0.007 … +0.002 | 1.0 | fail | -0.683 | +0.057 | 94 % | 2018-11-14 |
| S2-m1-1.5 | 3636 | -0.393 | 0.27 | 26.1 | 9533 | 0.21 / 0.90 | +0.000 | +0.000 … +0.000 | 1.0 | fail | -0.679 | +0.056 | 100 % | 2018-11-15 |
| S2-m1-2.0 | 3724 | -0.386 | 0.28 | 26.3 | 9532 | 0.20 / 0.88 | +0.007 | -0.000 … +0.014 | 0.365358 | pass | -0.669 | +0.052 | 80 % | 2018-11-26 |
| S2-m1-2.5 | 3807 | -0.379 | 0.27 | 26.6 | 9532 | 0.21 / 0.84 | +0.014 | +0.004 … +0.024 | 0.0528 | pass | -0.654 | +0.042 | 61 % | 2018-12-11 |
| S2-m5-0.5 | 3635 | -0.396 | 0.27 | 25.9 | 9533 | 0.21 / 0.91 | -0.003 | -0.007 … +0.002 | 1.0 | fail | -0.683 | +0.057 | 94 % | 2018-11-15 |
| S2-m5-0.75 | 3665 | -0.390 | 0.28 | 26.2 | 9532 | 0.21 / 0.90 | +0.003 | -0.002 … +0.008 | 1.0 | fail | -0.676 | +0.057 | 88 % | 2018-11-16 |
| S2-m5-1.0 | 3776 | -0.382 | 0.28 | 26.4 | 9532 | 0.20 / 0.86 | +0.011 | +0.002 … +0.019 | 0.106485 | pass | -0.661 | +0.048 | 67 % | 2018-12-07 |
| S3 | 4143 | -0.347 | 0.28 | 26.7 | 9532 | 0.19 / 0.75 | +0.046 | +0.031 … +0.061 | 0.0017 | pass | -0.606 | +0.036 | 24 % | 2019-03-01 |
| S4-0.1 | 3657 | -0.395 | 0.27 | 26.0 | 9532 | 0.20 / 0.89 | -0.002 | -0.015 … +0.012 | 1.0 | pass | -0.685 | +0.055 | 79 % | 2019-01-02 |
| S4-0.25 | 3654 | -0.395 | 0.28 | 26.2 | 9532 | 0.20 / 0.89 | -0.002 | -0.017 … +0.012 | 1.0 | pass | -0.685 | +0.054 | 75 % | 2019-01-17 |
| S5-3 | 3419 | -0.423 | 0.24 | 24.7 | 9532 | 0.16 / 0.91 | -0.030 | -0.045 … -0.014 | 1.0 | fail | -0.697 | +0.026 | 72 % | 2018-12-21 |
| S5-5 | 3359 | -0.431 | 0.24 | 24.3 | 9533 | 0.15 / 0.92 | -0.038 | -0.053 … -0.023 | 1.0 | fail | -0.701 | +0.018 | 73 % | 2018-12-03 |
| S6-0.3 | 2501 | -0.575 | 0.15 | 17.1 | 9533 | 0.00 / 1.03 | -0.183 | -0.207 … -0.158 | 1.0 | fail | -0.775 | -0.126 | 25 % | 2018-12-10 |
| S6-0.5 | 2477 | -0.584 | 0.14 | 16.6 | 9533 | 0.00 / 1.02 | -0.191 | -0.217 … -0.164 | 1.0 | fail | -0.786 | -0.133 | 15 % | 2019-03-06 |
| S8 | 3709 | -0.391 | 0.28 | 25.9 | 9541 | 0.20 / 0.86 | +0.002 | -0.020 … +0.024 | 1.0 | pass | -0.685 | +0.062 | 56 % | 2019-07-24 |
| S9-h1-off | 3918 | -0.364 | 0.28 | 26.5 | 9532 | 0.20 / 0.84 | +0.029 | -0.001 … +0.059 | 0.393861 | pass | -0.650 | +0.073 | 34 % | 2019-11-13 |
| S9-h1-on | 2164 | -0.363 | 0.31 | 26.0 | 8369 | 0.19 / 0.83 | +0.030 | -0.007 … +0.067 | 0.62634 | pass | -0.649 | +0.071 | 28 % | 2019-12-27 |

Every variant fails G1 and G3 and has a negative mean in every cost scenario, every session and on both sides.
S3 (structure stop) is the only variant that is better than B0 after Holm (+0.046 R, p 0.0017) *(not established, see the correction below)*; it still loses 0.35 R per trade and misses the preregistered minimum improvement.

> **Correction 2026-12-23 (F-1, F-5).** Two statements of this report are wrong. The decision (NO-GO for all 17 variants) does not change.
>
> 1. **"R before costs" is not a gross result.** The column fits net / planned loss + cost / stop. The planned loss is the stop plus exit slippage and commission, so the two
>    parts have different denominators and the sum is too high (formula inferred: the script that made the column was not found). A driftless synthetic path gives +0.064 with it and
>    +0.014 (se 0.011) with one denominator. The recorded stress runs of the same trades bound the mean before costs (R = planned loss):
>
>    | Variant | R before costs | Variant | R before costs | Variant | R before costs |
>    |---|---|---|---|---|---|
>    | B0 | -0.051 … +0.005 | S2-m5-0.75 | -0.049 … +0.008 | S5-5 | -0.105 … -0.033 |
>    | S2-m1-1.0 | -0.051 … +0.005 | S2-m5-1.0 | -0.050 … +0.008 | S6-0.3 | -0.319 … -0.176 |
>    | S2-m1-1.5 | -0.051 … +0.005 | S3 | -0.039 … +0.023 | S6-0.5 | -0.325 … -0.184 |
>    | S2-m1-2.0 | -0.049 … +0.007 | S4-0.1 | -0.048 … +0.004 | S8 | -0.041 … +0.010 |
>    | S2-m1-2.5 | -0.050 … +0.007 | S4-0.25 | -0.049 … +0.004 | S9-h1-on | -0.023 … +0.023 |
>    | S2-m5-0.5 | -0.051 … +0.004 | S5-3 | -0.092 … -0.024 | S9-h1-off | -0.025 … +0.025 |
>
>    So no variant shows an edge before costs. Lower costs alone would bring these rules to about zero, not to a profit. These are bounds of the mean, not confidence intervals.
> 2. **"S3 is better than B0 after Holm" is not established.** B0's account ran out in 2018-11 and S3's in 2019-03, so the difference compares different periods. With identical
>    synthetic rules and a cost level that changes over time, that comparison found a difference in 54 of 100 cases, and in 2 of 100 on common sessions. S3 was rejected either way.

## Is the study valid? What it can and cannot say

1. **Costs against the volatility of the period.** The median modeled round-trip cost is 0.41-0.47 of the stop: the median stop is 1.0-1.25 USD at a median ATR(M1) of 0.38 USD. Before costs the rules earn
   about +0.02 to +0.07 R (S6: -0.13 R) *(wrong, see the correction above: about zero, S5 and S6 below zero)*. The modeled costs therefore decide the result. In December 2026 the cost was estimated at 16-20 % of the stop: today's market is not the one tested.
2. **Minimum-stop floor.** The stop must be at least five spreads. In 2018-2019 that floor decides most stops, so the ATR variants are nearly one test: S2-m1-1.5 = B0 (100 %), S2-m1-1.0 and S2-m5-0.5 share 94 % of their trades,
   S2-m5-0.75 88 %, S2-m1-2.0 80 %.
3. **Capital exhaustion.** Every variant except S9-h1-on (-8,368 USD) loses the account down to the minimum lot. B0 lost half of it by 2018-02-13 and trades last on 2018-11-15, so 2019 is hardly tested and the net result (about -9,533 USD) is a floor, not a
   comparison. The mean R, not the net, is the comparable figure.
4. The fills are bar based on third-party M1 data; the order of events inside a bar is unknown (stop first). S7 needs ticks and stays blocked.

What follows: the study rejects these rules under these costs in 2018-2019. It does not show that they work or fail at today's volatility. No criterion was changed and nothing was re-tuned.

## 989f6590 (M15), robustness with unchanged parameters

Dataset `0722d296…`, 2019-01-13 to 2020-12-01. Base costs: 332 trades, net -84.09 USD, G2 fail (random p95 1,245.27). Combined stress: 337 trades, net -567.94 USD, G2 fail (p95 552.62). **Robustness failed.**
