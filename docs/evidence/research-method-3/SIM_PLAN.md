# Simulation plan: research method 3 against the method in use (written 2027-01-02, before any result)
Invented daily returns only. No market data. Script `sim_v3.py`, seeds fixed. The plan and the script are bound by sha256 before the run; nothing is changed after a result.
What is known beforehand: the one aggregate read of the production ledger (N_sel 4,681; true spread between the trials 1.278 a year in Sharpe units).

## Worlds
Heavy-tailed days (Student t, 4 degrees), clusters of volatility (GARCH-like), variants of one family correlated 0.7, optional autocorrelation. Sharpe ratios are yearly, net of costs unless stated.
Each family: 50 variants explored on 1,444 days; the one with the best t statistic becomes the candidate; confirmation on other days.

## Rules compared
* **G4**: the deflated Sharpe ratio of the candidate on the exploration days, N = 4,731, with the measured spread (G4-measured) and with chance spread only (G4-chance). G4 is necessary in the present method, so its pass rate is an upper bound for that method.
* **G4-C**: the existing confirmatory rule, one look at the last day of the same confirmation period, claim k = 2.
* **Method 3**: claim k = 2 (family 1 was used in 2026), level a_k = 0.05 * 6 / (pi^2 k^2). K looks planned beforehand; look j gets the share s_j of a_k: the last look 0.7, the others 0.3 * 2j / (K (K - 1)). At each look p = `confirmatory.hac_t` on all confirmation days so far.
  GO: p <= a_k * s_j, mean >= useful effect, and mean > 0 under stressed costs. NO-GO: the same test on (useful effect - x) has p <= 0.05 * s_j. Otherwise go on; after the last look INCONCLUSIVE. NO-GO is asked first.
  Route P: looks after 126, 252, 378, 504 new sessions. Route HP: 390 unused historical sessions, then after 126, 252, 378, 504 new ones.
* **Naive**: the candidate's exploration p value at 5 %.
Useful effect: 0.5 a year; stress costs take a further 0.25 a year. Both are examples for the simulation, not a decision.

## Scenarios
1 no advantage; 2 to 6 true Sharpe 0.3, 0.5, 1.0, 1.5, 2.0 (all variants of the family share it); 7 one good variant of 50 (Sharpe 1.5), the others 0;
8 regime: a) 1.5 during exploration, 0 afterwards; b) no advantage, volatility doubles half way; c) half-years of +2 and 0 in random order; d) half-years of +1.5 and -1.5 in random order (mean zero: a true null only in the long run; reported, no criterion);
9 autocorrelation 0.1 and 0.3 without advantage, and 0.1 with Sharpe 1.5; 10 overfitting: 500 hidden variants without advantage;
11 adaptive programme: 12 claims one after another (k = 2 to 13), no advantage anywhere, the next family starts from what looked best on all data read so far, each claim on new days;
12 the same programme when somebody breaks the rules: the confirmation days of a failed claim are used again with 10 changed variants; 13 PAPER looked at every 5 sessions with a_k each time instead of the planned looks;
14 costs: gross Sharpe 1.0, costs of 0, 0.5, 1.0 and 1.5 in Sharpe units.

## Criteria (fixed now)
C1 programme: P(at least one false GO in claims 2 to 13) <= its budget, the sum of a_2 to a_13, plus 2 standard errors, in scenario 11, with and without autocorrelation 0.1.
C2 one claim: false GO <= a_2 + 2 standard errors in scenarios 1, 8a, 8b, 9 (both null cases), 10, 14 (net 0), on both routes.
C3 false NO-GO: at most 5 % + 2 standard errors when the true Sharpe is exactly 0.5 and when it is larger.
C4 cost of the looks: GO at most 7 points less often than G4-C at the same last day for Sharpe 1.5 and 2.0.
C5 the misuse in 12 and 13 must show clearly more false GO than C1/C2 allow; otherwise the ban is not supported by this simulation.
A failed criterion is reported as failed. Nothing is tuned; a changed rule needs a new plan.
20,000 worlds without advantage (12 claims each in scenario 11: 240,000 claims), 4,000 with one. The result goes to an independent reproduction by somebody who has this plan but not the numbers.
