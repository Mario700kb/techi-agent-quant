# Independent validation of SIM_PLAN.md (research method 3), 2027-01-02

**Verdict.** All five criteria C1 to C5 are met in my own program. They are met only for the worlds of the plan.
Outside the plan the same rule gives false GO up to about 50 times its level when losses are rare and large, and 4 to
17 times its level when the average return drifts slowly. The plan does not test the first case at all, and it shows
the second (8d) without a criterion.

Program `validator_sim.py`, all numbers `VALIDATOR_RESULTS.json`. Invented returns only. I did not open the other
program, its results or its logs. My statistic was compared with the repository: p values agree to 1e-12, 2,262
reject/keep decisions and 335 results of `decide()` are identical. The full run was repeated after a clean-up and gave the same numbers.

## 1. Rates of the plan's scenarios (standard error in brackets, all in %)
Level of one claim a_2 = 0.760 %. Budget of claims 2 to 13 = 1.735 %. 20,000 worlds without advantage and for Sharpe 0.5, else 4,000.

| Scenario | GO, route P | GO, route HP | NO-GO P | NO-GO HP | G4-C one look P / HP | G4 chance | Naive |
|---|---|---|---|---|---|---|---|
| 1 no advantage | 0.28 (0.04) | 0.31 (0.04) | 10.7 | 16.2 | 0.40 / 0.40 | 0.0 | 27.6 |
| 2 Sharpe 0.3 | 0.67 (0.13) | 1.30 (0.18) | 5.1 | 6.4 | 1.0 / 1.8 | 0.0 | 58.3 |
| 3 Sharpe 0.5 | 2.1 (0.10) | 4.0 (0.14) | 2.4 (0.11) | 2.6 (0.11) | 2.8 / 5.0 | 0.1 | 78.2 |
| 4 Sharpe 1.0 | 10.0 (0.5) | 20.6 (0.6) | 0.35 | 0.27 | 12.1 / 23.8 | 4.0 | 98.2 |
| 5 Sharpe 1.5 | 27.5 (0.7) | 54.7 (0.8) | 0.03 | 0.00 | 31.5 / 58.2 | 32.9 | 99.8 |
| 6 Sharpe 2.0 | 54.0 (0.8) | 82.9 (0.6) | 0.00 | 0.00 | 57.4 / 85.0 | 79.0 | 100 |
| 7 one good of 50 | 27.2 (0.7) | 54.1 (0.8) | 0.00 | 0.03 | 30.8 / 57.9 | 7.1 | 95.9 |
| 8a good, then 0 | 0.26 (0.04) | 0.29 (0.04) | 11.3 | 16.7 | 0.36 / 0.40 | 34.0 | 99.9 |
| 8b volatility x2 | 0.25 (0.04) | 0.30 (0.04) | 7.3 | 11.6 | 0.37 / 0.36 | 0.0 | 27.4 |
| 8c half-years +2 / 0 | 14.0 (0.6) | 24.2 (0.7) | 1.5 | 0.9 | 15.2 / 25.8 | 7.4 | 94.8 |
| 8d half-years +1.5 / -1.5 | **3.19 (0.12)** | **2.93 (0.12)** | 22.4 | 24.8 | 2.8 / 2.8 | 0.1 | 30.5 |
| 9 AR 0.1, none | 0.27 (0.04) | 0.33 (0.04) | 12.0 | 17.3 | 0.38 / 0.42 | 0.0 | 28.5 |
| 9 AR 0.3, none | 0.42 (0.05) | 0.30 (0.04) | 12.3 | 17.6 | 0.50 / 0.43 | 0.2 | 28.9 |
| 9 AR 0.1, Sharpe 1.5 | 31.1 (0.7) | 57.0 (0.8) | 0.05 | 0.00 | 34.9 / 60.6 | 53.7 | 99.9 |
| 10 500 hidden variants | 0.29 (0.04) | 0.29 (0.04) | 10.7 | 16.9 | 0.36 / 0.40 | 0.0 | 44.7 |
| 14 cost 0 / 0.5 | 9.8 / 1.9 | 21.2 / 3.6 | 0.3 / 2.4 | 0.2 / 2.5 | 11.8, 25.0 / 2.6, 4.6 | 4.2 / 0.1 | 98.2 / 78.2 |
| 14 cost 1.0 (net 0) | 0.33 (0.04) | 0.35 (0.04) | 11.3 | 16.7 | 0.42 / 0.49 | 0.0 | 27.2 |
| 14 cost 1.5 (net -0.5) | 0.01 | 0.01 | 31.3 | 49.7 | 0.03 / 0.01 | 0.0 | 2.2 |

G4-measured passes 0.0 % in every scenario. Whatever is neither GO nor NO-GO ends INCONCLUSIVE.

| Programme and misuse | at least one false GO |
|---|---|
| 11, 12 claims, route P / HP, no autocorrelation | 0.49 (0.05) / 0.54 (0.05) |
| 11, 12 claims, route P / HP, autocorrelation 0.1 | 0.71 (0.06) / 0.67 (0.06) |
| 12, failed claim's days used again, 10 changed variants | 3.80 (0.14) (claim 2 alone 1.98) |
| 13, PAPER looked at every 5 sessions, from session 100 / 20 | 2.81 (0.12) / 3.80 (0.14) |

## 2. Criteria
| | Result | Worst case against limit |
|---|---|---|
| C1 programme | **passed** | 0.71 % against 1.74 % |
| C2 one claim | **passed** (14 of 14) | 0.42 % (AR 0.3, P) against 0.76 % |
| C3 false NO-GO | **passed** (14 of 14) | 2.6 % (Sharpe 0.5, HP) against 5 % |
| C4 cost of the looks | **passed** | 4.0 points (Sharpe 1.5, P) against 7; HP 3.4; at Sharpe 2.0: 3.4 and 2.1 |
| C5 misuse visible | **passed** | 12: 3.8 % against 1.74 %; 13: 2.8 to 3.8 % against 0.76 % |

## 3. Attacks (ALL OUTSIDE THE PLAN; no criterion; claim 2, no advantage, 40,000 worlds, level 0.76 %)
| Noise | false GO P | HP | times the level (P) | 12 such claims, P |
|---|---|---|---|---|
| normal; t4; Student t3 | 0.35; 0.24; 0.17 | 0.30; 0.25; 0.21 | below 1 | 0.4 (t4) |
| autocorrelation 0.5 | 0.42 | 0.40 | below 1 | |
| volatility x4 or x0.25 after 126 sessions | 0.19; 0.05 | 0.19; 0.17 | below 1 | |
| trades on 5 % / 2 % of days, symmetric | 0.14 / 0.03 | 0.23 / 0.09 | below 1 | |
| **option-like, loss once in 100 days, noise 0.5** | **3.5** | 2.0 | 4.5 | 13 |
| **option-like, once in 250 days, noise 0.5** | **5.9** | 4.6 | 7.8 | 21 |
| **option-like, once in 250 days, noise 0.2** | **37** | 21 | 49 | 98 |
| **trades on 5 % of days, 95 % small wins, 5 % losses of 19** | **41** | 32 | 54 | 99 |
| same, trades on 2 % of days | 27 | 28 | 36 | |
| **slow drift of the mean (1 % of the variance, AR 0.99)** | **4.6** | 4.7 | 6 | 17 |
| **regimes +1.5 / -1.5, length 126** (random start) | 2.8 | 2.8 | 3.7 | 9 |
| **length 252 / 504** | **6.0 / 9.6** | 6.7 / 12.8 | 8 / 13 | 20 (252) |
| **length 252, claim starts inside a good regime** | **9.9** | 12.5 | 13 | |

Standard errors: at most 0.25 points (40,000 worlds), 12-claim column at most 0.3 points.
* **First look after 126 sessions.** With plan-like noise it is safe: the p value falls below its share 0.038 % in 0.003 %
  (t4), 0.006 % (normal), 0.023 % (AR 0.5) of 200,000 paths. This is thanks to the batch-means half; the Newey-West half
  alone gives 0.12 % at AR 0.5. With option-like returns it fails: 10.9 % of paths. Early looks then make things worse than one look
  at the end (37 % against 13 % for G4-C), because the rule may stop before the first big loss.
* **Wrong planned spread.** False GO does not change (0.27 to 0.31 % on P). If the true spread is half the planned one, the
  fixed useful effect is really Sharpe 1.0, and a strategy of true Sharpe 0.5 gets NO-GO in 11.6 % (P) and 16.6 % (HP);
  correct in return units, but not "at most 5 %" in Sharpe units. At double spread it is 0.8 % / 0.7 %.
* **Six looks.** False GO 0.27 % (every 84) and 0.25 % (every 126). GO at Sharpe 1.5 falls by 3.8 and 4.3 points against one look.
* **Slow drift also breaks C3**: true long-run Sharpe 0.5 gets NO-GO in 12.2 % (P) and 12.7 % (HP).

## 4. Findings, by importance
1. **Rare large losses break the rule, and nothing in the plan looks for it.** Before the first big loss the series looks
   excellent and its measured spread is far too small; neither the t statistic, nor the useful effect, nor stressed costs
   see it. This is a property of the repository's statistic, so G4-C has it too. Short-volatility, grid, averaging-down,
   carry and wide-stop/small-target strategies are of this kind. The 0.05 promise should not be given for them
   without a separate condition on the loss side (a new plan; I propose none of the numbers here).
2. **The error promise is about the average over the confirmation days, not the long run.** With slowly changing
   conditions the p value is not valid and the level is exceeded 4 to 17 times. No test on 504 days can repair this; the
   report of a GO should say so. Scenario 8d deserves a criterion or an open statement next to C2.
3. **C1, 8a and 10 hardly test anything.** On new days the candidate is a fresh null path, whatever was explored
   before, so these scenarios repeat scenario 1. They check the program, not the assumption. The assumption that can
   fail is "the days are really new and the p value is valid".
4. **Most claims end without an answer.** Without advantage 89 % (P) and 84 % (HP) end INCONCLUSIVE; with Sharpe 1.0 90 % and 79 %;
   with Sharpe 1.5 72 % on P after two years. Good control here is partly a consequence of little power.
5. **k = 2 is the best case for method 3.** GO at Sharpe 1.5 on P / HP: k = 3: 18 / 44 %, k = 5: 11 / 31 %, k = 8: 6 / 22 %, k = 13: 3 / 13 %.
   The plan shows only k = 2; anyone who plans several claims needs this table.
6. **Useful effect and stressed costs never decide a GO.** Mean >= 0.5 already implies mean > 0 after a further 0.25, so the cost
   condition is empty by arithmetic. And the p value needs an observed yearly Sharpe of roughly 1.8 (P) or 1.4 (HP)
   at the last look: dropping both conditions changed no single result in 80,000 worlds. GO therefore means "above zero", not "at least useful".
7. **The effect seen at a GO is too large**: 2.36 (P) and 1.98 (HP) on average when the truth is 1.5, and 2.2 / 1.7 when it is 0.5.
8. **The rule is conservative in the plan's worlds**: it uses 28 to 41 % of the budget, as the larger of two p values is taken.

## 5. Logic of the plan
* **"The sum of a_k limits the whole programme, whatever the dependence": right, with conditions.** It is the union bound and needs no
  independence between claims. It does need, for every claim: candidate and rule fixed before its days are seen; a valid p value given all that was known
  (fails in findings 1 and 2); numbers k given at registration and never returned, also for abandoned claims; one
  candidate per claim, else a_k is split. It limits false GO only. The remaining lifetime budget after family 1 is 1.96 %.
* **Bonferroni over looks with overlapping data: right.** The same union bound; overlap only makes it cautious. The shares
  add up to 1 for 4 and for 5 looks. Number and days of the looks must be fixed beforehand, and a look that is
  postponed or added because of what was seen is not covered (scenario 13).
* **NO-GO before GO: harmless.** At one look both can never hold: GO needs mean >= useful, NO-GO then has t <= 0. Zero cases in
  all runs. An early NO-GO can only remove a later GO, so false GO cannot rise; leaving NO-GO out changed no GO rate.
  But the 5 % for a false NO-GO is per claim and has no programme budget: over 12 claims up to 46 % (independent claims, level fully used).
* **Comparison with G4: not quite fair, in both directions.**
  (a) G4-measured needs about Sharpe 5.6 on 1,444 days (bar 4.9), so 0 % up to Sharpe 2 is arithmetic, not a result. The
  spread 1.278 comes from a ledger with very different trials, while the 50 simulated variants share one truth; if true
  Sharpe ratios do spread that much, strong candidates are also more frequent than in these worlds.
  (b) G4 reads the exploration days, method 3 needs 504 further sessions (two years): GO rates alone hide that price.
  (c) Method 3 is shown at k = 2 only, while G4 carries all 4,731 trials.
  (d) The fair partner is G4-C on the same days: there method 3 is 2 to 4 points **weaker**. What it buys is earlier decisions (28 % of GO on P
  and 52 % on HP come before the last look at Sharpe 1.5) and a NO-GO verdict, not more power.
* **Route HP can be used once.** The 390 old sessions are spent after one claim; the HP version of scenario 11 is a
  thought experiment. Whether they are really unread cannot be shown by simulation.

## 6. My choices where the plan is open
GARCH(1,1) 0.05 / 0.92 on the common factor; one Student factor per day for the whole family; the winner chosen by mean
(variants share the spread; 4,000 worlds with 50 explicit variants and choice by t gave the same: mean Sharpe 0.522 against 0.517).
Sharpe means daily mean over long-run spread, also for the useful effect. HP has five looks, 390 being the first; with four
looks the rates are the same (GO at 1.5: 55.3 against 55.2 %). G4-C with N_conf = 2. 8b doubles after 252 new sessions. Regimes: independent coin per
block. Scenario 11: children correlate 0.84 with the best strategy so far; unread days are never used. Scenario 12: changed
variants correlate 0.7 with the failed candidate; each gets the complete rule.

## 7. Not checked
Real returns (not allowed), so I cannot say how skewed or how drifting the real candidates are. The true numbers behind
4,681 and 1.278. Whether exploration, or a model used in it, has already seen the "unused" sessions. Several markets or claims running at the
same time. Scenarios with advantage have 4,000 worlds (error up to 0.8 points), enough for C4 but not for finer ranking.
