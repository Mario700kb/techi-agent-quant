# Synthetic test of the research method: plan, frozen before the first run (2027-01-02)
Only invented returns. No market data, no recorded result is read. Nothing here changes a gate.

World: daily returns of a strategy, 252 a year, Student-t (4 df) with slowly changing volatility (GARCH-like, persistence 0.97), a true yearly Sharpe ratio S. Variants of one family share a correlation of 0.7 when nothing else is said.

Questions and what counts as an answer
- E1 What does "DSR >= 0.95 at N = 4,814" mean? False positive rate of the whole programme with no skill anywhere, for independent trials and for trials correlated 0.5 and 0.9; the true S passed in 50 % and 80 % of the cases on 7.7 years. Same for Bonferroni at 5 %.
- E2 How does the bar move when the recorded trials differ by more than chance (true spread 0, 0.5, 1.0 a year), also when the spread comes only from bad losers?
- E3 The best any rule can do: S seen with 80 % power at 5 % one-sided without any correction, for 1.5, 3, 7.7, 20 and 37.6 years.
- E4 A staged method ("ladder") against the current one:
  stage 1 exploration on 7.7 years: M = 10 declared variants, the best one goes on, its p-value is multiplied by M;
  stage 2 confirmation on 1.5 untouched years; stage 3 forward PAPER, 1 or 2 years.
  Evidence of the stages is joined by the inverse normal rule with weights fixed beforehand (square root of the planned years). Levels: 5 % for the whole life of the programme, shared over families by 0.05 x 6 / (pi^2 k^2), and as an alternative 0.05 / 10 for ten planned families.
  Reference A: current bar on stage 1 plus confirmation at 5 % one-sided. Reference B: stages 2 and 3 only (data splitting). Reference C: G4-C of the repository on stages 2 and 3.
- E5 Controls that MUST fail: (a) the best of 10 variants judged as if it were one; (b) stage 1 counted although the idea was chosen after 500 undeclared looks at the same years; (c) stage 2 used again until something passes (20 tries). The simulation is worthless if it does not show their false positives.
- E6 Forward evidence in PAPER with looks every half year for 3 years under a fixed O'Brien-Fleming limit: false positive rate and power.

Acceptance, fixed now: a method is called VALID only if its false positive rate without skill is at most its stated level plus two simulation errors, in every no-skill world, autocorrelation 0.1 and heavy tails included. It is called BETTER only if it is valid and finds S = 1.0 or S = 1.5 more often than reference A by at least 10 points at the same lifetime level. At least 20,000 worlds for a false positive rate, 4,000 for power. The first complete run counts; a correction of a programming error is written down with its reason.
