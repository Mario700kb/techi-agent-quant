# G4 qualification resolution (2026-12-04): analysis and proposal for operator decision

- **Status:** APPROVED 2026-12-04 (OD-39 to OD-42) and implemented on `techi/development` (`techi-trial-accounting/2`,
  `techi-qualification-policy/1`, `xau-session-17ny/1`). The analysis below is unchanged.
- **Data read:** aggregate research metadata only, read-only from production (`factory_trials` run statistics:
  OOS daily Sharpe, days, scenario labels; the trial ledger). No price row; no V, C or H data beyond these recorded
  statistics, which the existing G4 already uses.

## 1. Root cause of the "≈ 5.6–5.8 annual Sharpe" G4 bar

**The formula is implemented correctly. The bar comes from the trial-counting definition (OD-17 A).** That definition
counts the 15 cost-stress runs of each strategy as 15 independent selection trials.

| Check | Finding |
|---|---|
| DSR formula (`maq_markets.backtest.metrics.deflated_sharpe`) | Bailey and López de Prado: `Φ((SR − SR0) · √(T−1) / √(1 − γ3·SR + (γ4−1)/4 · SR²))`. **Correct.** |
| Expected maximum Sharpe (`expected_max_sharpe`) | `√V · ((1−γ) Φ⁻¹(1−1/N) + γ Φ⁻¹(1−1/(N·e)))`, with γ the Euler–Mascheroni constant. **Correct.** It assumes a zero-mean null; the trials' mean (−0.046/day) makes it slightly conservative. |
| Skewness and kurtosis | Kurtosis is raw (3 for a normal distribution), which is what `(γ4−1)/4` requires. Skewness is the third standardized moment. **Correct.** |
| Sample length and frequency (factory) | Daily returns come from the last equity mark of each UTC day (the per-bar equity, zero-return days included). OOS T = 274 days for every run. **Consistent.** |
| Annualization | The gate compares daily against daily, so it is unit-consistent. **Reporting only:** "annual" figures use √252, but XAUUSD has bars on about 6 UTC days per week (≈ 312 per year). √252 understates the annual figure by about 10 %. |
| Research trials (`trial_ledger.daily_returns`) | **Defect.** Returns are summed over trade *exit days only*, so days without an exit are dropped. Factory runs include those days. The pool therefore mixes units, which inflates research Sharpe magnitudes and the variance. It is negligible today (1 of 271) but material once worker evidence accumulates. |
| Trial counting (OD-17 A) | **Root cause.** 270 factory "trials" are **18 strategy versions × 15 runs**. Each version's 15 runs are 5 cost profiles (profile_base, profile_stress, flat 0.15/0.20/0.25) × 3 slippage levels (0, 0.1, 0.3) on the same strategy and data. The within-version variance of the run Sharpe ratios is 0.00073; the between-version variance is 0.0080. The runs are near-duplicates, and the factory gate is **conjunctive** ("PASS only if all runs pass"), so no scenario is a selection opportunity. |
| Variants | Parameter variants (B3 V1) are genuine selection trials, but correlated. N_eff is reported (it needs at least 10 shared days); it is never binding. |
| Technical reruns | Not counted (registered `technical_rerun`). **Correct.** |
| Hold-out looks | Counted, and their Sharpe ratios are never read. **Correct.** |

### Reproducible numerical example (T = 274 OOS days, normal returns: γ3 = 0, γ4 = 3)

```python
import math, statistics
from statistics import NormalDist
N_, G = NormalDist(), 0.5772156649015329
emax = lambda n, v: math.sqrt(v) * ((1 - G) * N_.inv_cdf(1 - 1 / n) + G * N_.inv_cdf(1 - 1 / (n * math.e)))
dsr = lambda sr, n, v, T: N_.cdf((sr - emax(n, v)) * math.sqrt(T - 1) / math.sqrt(1 + sr * sr / 2))
def required(n, v, T=274):            # smallest daily SR with DSR >= 0.95
    lo, hi = 0.0, 3.0
    for _ in range(100):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if dsr(mid, n, v, T) < 0.95 else (lo, mid)
    return hi
base = [-0.0948, -0.1379, -0.172, 0.061, -0.0434, -0.0696, 0.033, -0.0766, 0.0521, -0.0132, -0.0437, 0.096,
        -0.0405, 0.0093, 0.08, -0.0927, 0.1036, -0.0489]   # recorded OOS daily SR, base run of each version
for n, v in [(271, 0.00934), (270, 0.00830), (18, statistics.variance(base)), (19, statistics.variance(base))]:
    print(n, round(emax(n, v), 4), round(required(n, v), 4), round(required(n, v) * math.sqrt(252), 2))
```

| Basis | V (daily SR²) | E[max SR] per day (√252/yr) | Required SR for DSR ≥ 0.95 per day (√252/yr; ≈ 312 d/yr) |
|---|---|---|---|
| Reported: N_raw 271 | 0.00934 | 0.2767 (4.39) | 0.3798 (**6.03**; 6.71) |
| Factory runs only: N 270 | 0.00830 | 0.2608 (4.14) | 0.3635 (**5.77**; 6.42) |
| Selection units: N 18 versions (base-run variance) | 0.00647 | 0.1492 (2.37) | 0.2502 (**3.97**; 4.42) |
| N 19 (+1 research trial) | 0.00647 | 0.1511 (2.40) | 0.2522 (**4.00**; 4.46) |
| N 25 (19 + 6 planned B3 versions) | 0.00647 | 0.1607 (2.55) | 0.2619 (**4.16**; 4.63) |

The best recorded run (daily SR 0.1038, 1.65/yr) has DSR 0.002 at N 271 and 0.227 at N 18. **No strategy passes
under either basis.** The correction removes a counting artefact; it does not create a pass.

**Even at the corrected N, the bar remains about 4/yr on a 274-day sample.** Two terms drive it, and both are
properties of the gate rather than defects:
- E[max SR] grows with the dispersion of the trial Sharpe ratios. That dispersion is measured over 274 days, and the
  zero-skill sampling variance alone is 1/T = 0.00365.
- DSR 0.95 adds 1.645/√(T−1) ≈ 0.10 daily SR on 274 observations.

Longer validation samples lower both terms: about 3.5/yr on ≈ 620 days (V unchanged; with V measured on the same horizon the bar falls further). **One methodological rule follows:** V and
the candidate's T must refer to the same sample length.

**Production check with the implemented methodology (2026-12-04, read-only, image `89ee6743`):** N_raw 271, N_sel 19.
The 19 units are 18 factory trials with their base runs plus research unit `a55f0b79` (IRE-7 native S01, daily SR
−0.2263 on `xau-session-17ny/1`). The variance of the 19 units is 0.008306; the 18 factory base runs alone give
0.006473. The G4 bar at N_sel is therefore a daily SR of 0.2725 = **4.33/yr** (√252) on 274 sessions. The 4.00 figure
above used the factory units only. The threshold (0.95) is unchanged.

## 2. Trial-accounting policy (proposed `techi-trial-accounting/2`; supersedes OD-17 A)

| Category | Counted in the binding N_sel? | Rationale |
|---|---|---|
| Independent strategy selection trial (a registered strategy version evaluated on a span family) | **Yes, once** | A selection opportunity |
| Correlated variant (another version of the same hypothesis) | **Yes, once each** (N_eff reported, never binding) | Variants are selection; a correlation discount is not provably safe without enough shared days |
| Mandatory cost-stress scenario (C3*, the stress grid) | **No** | A conjunctive gate: the claim must pass at every pre-registered scenario. It adds no selection freedom; counting it penalizes the same choice several times |
| A scenario used to *select* (the best of several chosen for the claim) | **Yes** | That is selection; the protocol forbids it, and if it happens it is counted |
| Technical rerun (same strategy, data, costs and configuration) | No | Unchanged |
| Hold-out look | Yes | Unchanged |
| Total executed backtests (N_raw) | Reported, immutable, never reset | Execution history, kept in full |

- **The variance V** is computed over one Sharpe ratio per selection unit (its pre-registered gating scenario, C2*), on
  the same sample length as the candidate.
- **History is kept:** today N_raw = 271 (270 runs + 1 research trial) and N_sel = 19 (18 versions + 1).
- **B3 wave 1:** 6 counted selection trials (N_sel 19 → 25) and 12 executed backtests (C2* + C3*; N_raw 271 → 283).

## 3. Qualification stages (existing G1–G5)

The gates: G1 expectancy > 0; G2 net > p95 of 200 random strategies; G3 max DD ≤ 10 %; G4 DSR ≥ 0.95; G5 ≥ 100 trades.

| Stage | Evidence | G1 | G2 | G3 | G4 | G5 | Execution |
|---|---|---|---|---|---|---|---|
| Research eligible | registered version, modeled costs, no V/H | — | — | — | — | — | none |
| Development candidate | D screen (IS ICMarkets), C2* and C3* | required | required (C3*) | required | **diagnostic** (DSR at N_sel and N_raw, PSR(0)) | required | none |
| Robustness candidate | second independent D source (HistData 2018–2021, C-02), sub-periods, full stress grid; factory OOS only as a veto | required | required | required | **diagnostic** | required | none |
| Exploratory PAPER eligible | robustness candidate + operator approval | — | — | — | diagnostic | — | **non-executing** `experimental_paper`, labeled `not_qualification`, never a qualification input |
| Formally qualified PAPER | pre-registered confirmation on an eligible V span (OD-08 B), the existing lifecycle (`qualification_passed`, hold-out) | required | required | required | **mandatory, binding at N_sel** | required | PAPER only |
| Controlled DEMO eligible | `paper_completed` (≥ 8 weeks, ≥ 100 closed trades) + forward G1/G3 + operator approval; locks are lifted only by their own reviewed decision | required (forward) | — | required (forward) | **mandatory** (forward PSR/DSR on the PAPER record) | required | DEMO after separate approval |
| REAL eligible | prohibited (GOVERNANCE §2) | — | — | — | — | — | none |

## 4. Options

| | A. Correct the implementation | B. Keep DSR, use stage gates | C. Alternative methodology (e.g. White Reality Check / Hansen SPA) |
|---|---|---|---|
| What | N_sel accounting (stress scenarios not counted), one SR per unit for V, the research daily-return unit fix | G4 mandatory only for formal PAPER and DEMO; diagnostic before | Replace or complement DSR with a bootstrap test against the benchmark |
| Effect on the bar | 6.0 → about 4.0/yr (justified, not a lowering of 0.95) | Lets candidates progress to robustness and exploratory PAPER without weakening formal qualification | Comparable rigour; heavier to implement; G2 already approximates a reality check |
| Risk | Low; it needs a versioned decision superseding OD-17 A | Low; the formal gates are unchanged | Medium; it is a new method |

**Recommendation: A + B.** A fixes a real methodological defect, the counting definition and the research units.
B gives a practical lifecycle without touching formal qualification. C is not needed now.

## 5. Minimum code changes (after approval)

1. `research/trial_ledger.py`: format `techi-trial-accounting/2`: N_sel (one per strategy version per span family;
   stress scenarios, technical reruns and synthetic evidence excluded); V over the gating-scenario SR per unit;
   N_raw still reported; DSR reported at N_sel (binding) and N_raw (reference). Targeted tests.
2. `research/trial_ledger.daily_returns`: a trading-day calendar (zero-return days included), as the factory computes.
3. `services/research_experiments`: trial kind `stress_scenario` (not counted); the worker evidence links its
   scenario role. Targeted tests.
4. Stage labels in the research diagnostics and the dashboard (development / robustness / exploratory PAPER), with G4
   shown as diagnostic before formal PAPER. The existing promotion path is unchanged.
5. Reporting: annualize with the sampled trading days per year (≈ 312 for XAUUSD UTC days); the gate is unchanged.

## 6. Operator decisions needed

- **OD-39:** accept the root cause and adopt `techi-trial-accounting/2` (N_sel binding for G4, stress scenarios and
  technical reruns not counted, variants counted, N_raw immutable and reported). This supersedes OD-17 A.
- **OD-40:** adopt the stage matrix in §3. G4 is diagnostic up to exploratory PAPER and mandatory for formally
  qualified PAPER and controlled DEMO; REAL stays prohibited.
- **OD-41:** fix the research daily-return unit (trading-day calendar) before worker evidence enters the pool.
- **OD-42:** B3 wave 1 runs at C2* (gating) and C3* (mandatory stress): 6 counted trials and 12 executed backtests.
