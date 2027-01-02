# Independent validation of the synthetic method test (2027-01-02)

Checked: `SIM_PLAN.md`, `sim.py`, `out/*.json`. Own code: `validator_sim.py` (imports nothing from `sim.py`; only its `g4c` part imports the repository's `decide()`). Nothing in `sim.py`, `SIM_PLAN.md` or `out/` was changed. No market data was used.

## Verdict
1. **The arithmetic can be trusted.** I found no programming error that changes a number in `out/e1-e6.json`. My own implementation agrees with every key row of e4.
2. **The ladder's headline gain cannot be used on history the programme has already searched.** It holds only if the 10 declared variants are the only looks ever taken at the 7.7 years. With 500 earlier looks a no-skill idea passes in 54 % of the cases, with 4,814 independent looks in 90 %, against a stated 3 %. The guard only lowers this to 10 %.
3. **E6 at 5 % fails the plan's acceptance rule**, in both no-skill worlds. E6 at the first-family level passes by a hair and fails in my larger run.
4. **On searched history, two things are valid:** evidence from fresh data only, or the joined evidence with stage 1 multiplied by the full true count of looks.

## Findings by severity

### HIGH
**H1. The ladder is charged for 10 looks, the current bar for 4,824** (`sim.py:88` against `sim.py:92`). Most of the gain in e4 comes from this and from the looser level, not from joining the evidence. Verified by giving the ladder the same count, and separately the same strictness (20,000 worlds, 1 forward year):

| Power | Current bar | Ladder x10, first family | Ladder x4,824, first family | Ladder x10 at level 1.2e-5 |
|---|---|---|---|---|
| One good of 10, S = 1.0 | 0.3 % | 66.2 % | 9.7 % | 6.2 % |
| One good of 10, S = 1.5 | 8.3 % | 97.0 % | 56.4 % | 50.7 % |
| All 10 good, S = 1.0 | 1.1 % | 91.0 % | 29.5 % | 19.9 % |
| All 10 good, S = 1.5 | 20.9 % | 99.8 % | 85.9 % | 79.9 % |

Level 1.2e-5 is the current bar's approximate real false positive rate over the whole programme (0.00025 from e1, times 0.05 for confirmation). A real gain remains at S = 1.5. At S = 1.0 with one good variant it is under 10 points.

**H2. Hidden looks destroy the ladder, and the guard does not repair it** (`sim.py:117-126`, `sim.py:110`). False positives at the stated level of 3.04 % (200,000 worlds, independent looks, normal scores):

| Earlier looks at the history | Ladder x10 | With guard | Ladder x true count | Fresh data only |
|---|---|---|---|---|
| 10 (all declared) | 3.0 % | 1.3 % | 3.0 % | 3.0 % |
| 50 | 12.7 % | 4.7 % | 3.0 % | 3.1 % |
| 500 | 53.8 % (original 53.8 %) | 10.0 % (original 9.7 %) | 2.9 % | 3.0 % (original 3.0 %) |
| 4,814 | 90.2 % | 9.9 % | 2.9 % | 3.0 % |

Correlated looks would give lower figures than independent ones; the direction does not change. The "VALID" result for the ladder in e4 therefore describes a never-searched history only.

**H3. E6 at 5 % fails; the first-family level is not safely valid** (`sim.py:129-144`).

| E6, no skill | Original (20,000) | Limit | Result | Mine (200,000) | Limit | Result |
|---|---|---|---|---|---|---|
| 5 %, no autocorrelation | 0.05330 | 0.05318 | **FAIL** | 0.05237 | 0.0510 | **FAIL** |
| 5 %, autocorrelation 0.1 | 0.05460 | 0.05321 | **FAIL** | 0.05329 | 0.0510 | **FAIL** |
| First family, none | 0.03280 | 0.03292 | pass | 0.03190 | 0.0312 | **FAIL** |
| First family, 0.1 | 0.03290 | 0.03292 | pass | 0.03240 | 0.0312 | **FAIL** |
| One of ten, none | 0.00485 | 0.00598 | pass | 0.00511 | 0.0053 | pass |
| One of ten, 0.1 | 0.00575 | 0.00607 | pass | 0.00545 | 0.0053 | **FAIL** |

The excess is real but small (about 2 to 9 % of the level). Cause: the limits are right (my constant 1.763 gives 0.0497 with known variance), but the variance is estimated anew at each look (0.0513 with plain normal returns), and heavy tails, changing volatility and autocorrelation add the rest. A slightly stricter limit would cure it, but that needs a new plan and a new run.

### MEDIUM
**M1. Reference C (G4-C) was only partly run** (`sim.py:112-115`). The plan asks for 4,000 worlds for power; it got 200 (error about 3.5 points). It has no no-skill row, so e4 cannot call it valid. I filled the gap: false positives 2.11 % without and 2.44 % with autocorrelation 0.1 (40,000 worlds each, level 3.04 %: pass); power 33.8 % at S = 1.0 and 64.0 % at S = 1.5 (8,000 worlds; original 32.5 % and 58.5 %).

**M2. The joined evidence does not show that an edge is alive now.** History carries 75 % of the squared weight. If the edge existed in the history and is dead afterwards, the ladder (first family, 1 forward year) still passes 43 % at S = 1.0 and 85 % at S = 1.5. With guard: 7 % and 10 %. Fresh data only: about 3 %. Even the ladder with the full count passes 34 % at S = 1.5.

**M3. "At the same lifetime level" was never tested.** The plan requires it for BETTER. The current bar has no matched level in `sim.py`; its real rate is far below the ladder's. The ladder also uses 1 or 2 forward years that reference A does not get. This does not rescue A: its history part alone passes only 0.7 % (S = 1.0) and 13.9 % (S = 1.5) with one good variant, so more forward data cannot lift it above that.

**M4. The acceptance rule depends on the number of worlds.** With a 10-day block the test understates the error by about 1 % at autocorrelation 0.1, so the true rate of the fresh-only method there is about 3.17 %, not 3.04 %. It passes with 20,000 worlds and would fail with enough worlds. Practically harmless, but "VALID" means "no excess visible at this size".

### LOW
- **L1.** Small smoke runs divide the G4-C count by a fixed 200 although only 80 series were judged (`sim.py:112-115`), so `smoke_e4.json` understates it 2.5 times. The full run is right (5 x 40 = 200).
- **L2.** Volatility is driven by a separate random shock, not by the strategy's own move (`sim.py:18-21`), and clipping makes the persistence 0.966, not 0.97. I repeated the key rows with volatility driven by the own move: no material change (ladder 1.7 % false, 67.0 % and 97.2 % power).
- **L3.** The scale is estimated, not exact (`sim.py:31`): 0.9414 against 0.9402 by integration. The delivered Sharpe is 0.1 % too low. Harmless.
- **L4.** If the best p-value times M reaches 1, stage 1 becomes z = -7.9 (`sim.py:45, 92`) and no later evidence can save the family. Valid, but an undeclared veto.
- **L5.** Reference A uses no true spread between trials (`sim.py:46, 88`), the mildest version of the repository's bar. By e2 the real bar is higher if the recorded trials truly differ. The ledger's real spread was not read.
- **L6.** In e2 the "losers" are the first trials in the list, so the best trial can be among them (`sim.py:78`), against the comment on line 77. This does not affect the message.

## Departures from the plan
- **Planned, not run or short:** no-skill row for G4-C; 4,000 worlds for its power; a comparison at the same lifetime level; the acceptance rule is not computed anywhere.
- **Run, not planned:** the guard (`ladder_guard_*`, and in E5); the single 5 % level; the third-family level as a separate row; the "5 % at every look" row; spread 0.25 in E2. The guard must not be presented as a pre-registered method.
- **Placed elsewhere:** control E5(a) is in e4 (`naive_best_of_10`). E5(b) and (c) use normal scores, not the return model.
- **Not fixed in the plan:** the 10-day block t-test and the volatility clipping.
- Everything else follows the plan. All three controls fail as they must: 18-19 %, 54 %, 64 %.

## Acceptance rule applied to every no-skill row
Limit = level + 2 errors. e4 has four no-skill worlds (autocorrelation 0 and 0.1; 1 and 2 forward years).

| Method | Levels | Result | Range seen |
|---|---|---|---|
| Ladder | 3.04 %, 0.34 %, 0.5 %, 5 % | PASS in all 16 rows | 1.45-1.71 %; 0.16-0.23 %; 0.27-0.32 %; 2.3-2.7 % |
| Ladder with guard (unplanned) | same | PASS in all 16 rows | 0.58-0.66 %; 0.08-0.14 %; 0.14-0.18 %; 0.8-0.95 % |
| Fresh data only (split) | same | PASS in all 16 rows | 2.89-3.17 %; 0.31-0.36 %; 0.49-0.58 %; 4.9-5.2 % |
| Current bar | 5 % | PASS | 0 of 20,000 in each |
| Best of 10 judged as one | 5 % | **FAIL** (intended) | 18.2-19.4 % |
| G4-C | 3.04 % | **NOT TESTED** in e4 | mine: passes |
| E6 at 5 % | 5 % | **FAIL, both worlds** | 5.33 %, 5.46 % |
| E6 first family | 3.04 % | pass, by 0.0001 and 0.00002 | 3.28 %, 3.29 % |
| E6 one of ten | 0.5 % | PASS | 0.49 %, 0.58 % |
| E6, 5 % at every look | 5 % | **FAIL** (expected) | 15 % |

If the error is computed at the stated level instead of at the observed rate, the only change is that E6 first family with autocorrelation 0.1 also fails (limit 0.03282).

BETTER: every ladder and split level finds S = 1.0 and S = 1.5 at least 10 points more often than reference A. The "same lifetime level" condition is not shown (M3), so the label is not fully earned.

## My numbers next to the original (1 forward year)
| Row | Method | Original e4 | Mine |
|---|---|---|---|
| No skill | Current bar | 0.00000 | 0.00000 (80,000 worlds) |
| | Fresh only, first family | 0.02890 ± 0.0012 | 0.02998 ± 0.0006 |
| | Ladder, first family | 0.01580 ± 0.0009 | 0.01626 ± 0.0005 |
| No skill, autocorrelation 0.1 | Fresh only | 0.03170 ± 0.0012 | 0.03100 ± 0.0006 |
| | Ladder | 0.01625 ± 0.0009 | 0.01808 ± 0.0005 |
| One good, S = 1.0 | Current bar | 0.0020 | 0.0026 |
| | Fresh only | 0.3968 | 0.3972 |
| | Ladder | 0.6705 | 0.6623 |
| One good, S = 1.5 | Current bar | 0.0805 | 0.0827 |
| | Fresh only | 0.6753 | 0.6934 |
| | Ladder | 0.9698 | 0.9704 |
| All good, S = 1.0 | Current bar / fresh / ladder | 0.0138 / 0.4090 / 0.9125 | 0.0110 / 0.3884 / 0.9102 |
| All good, S = 1.5 | Current bar / fresh / ladder | 0.2090 / 0.6983 / 0.9985 | 0.2088 / 0.6907 / 0.9980 |

Largest gap among 48 comparisons: 3.0 combined errors (fresh only at 5 %, all good, S = 1.0: 0.505 against 0.479). I read it as chance: the fresh-only test has almost the same true power in the "one good" row, where the original gives 0.482 and mine 0.487. Power errors: about 0.8 points in the original, 0.35 in mine.

Also verified: e1, e2, e3, e5 and e6 rerun to identical files; e4 rerun at smoke size is identical to `smoke_e4.json` (the full e4 was not rerun). The p-value table matches the repository's exact Student tail and my own integration to 1e-8 in log10. The DSR formula, expected maximum (3.678) and family levels match the repository. The joint weights square to 1. The chosen variant is carried correctly: a wrong variant accounts for under 0.1 % of the ladder's passes at S = 1.0. Methods share the same worlds, so comparisons between them are paired and their errors are not independent. Standard errors are right.

## What the simulation leaves out
- **History already searched.** The biggest gap. An idea shaped by earlier results on the same years counts as a look even if nobody wrote it down.
- **Availability of untouched data.** The plan assumes 1.5 untouched years. The repository marks its reserved span 2010-2017 as consumed (`confirmatory_spans.py:20`). I did not establish that any untouched span exists. Without one, only forward data is left.
- **Fading edges** (M2). Power falls strongly: fresh-only at S = 1.5 falls from 69 % to 25 % if half the edge remains.
- **Costs and fills.** S must be read as Sharpe after all real costs. PAPER fills can flatter it.
- **Few trades.** Daily returns with a move every day are assumed. A strategy with few trades has many zero days and a less reliable t-test.
- **Several families at once.** The lifetime levels stay valid if every family is counted, even on the same forward period. Results would be correlated, and choosing the best of several candidates after the forward period needs its own correction. Later families get much smaller levels: fresh-only power at S = 1.0 falls from 40 % to 13 % by the third family.
- **Stronger dependence**, regime changes, and stopping or editing a strategy during PAPER.

## What may be concluded
- The current bar is extremely strict: near zero false positives, and it almost never finds S = 1.0. About S = 2.2 is needed for 80 % on 7.7 years.
- Fresh-only testing and G4-C are valid on any history, searched or not, if the fresh data is really untouched and each test is counted and looked at once. Power with 2.5 fresh years is modest: 34-40 % at S = 1.0, 64-69 % at S = 1.5.
- Joined evidence is valid on searched history only with the complete count of looks. It then gains clearly at S = 1.5 but little at S = 1.0.

## What may not be concluded
- That the ladder finds 67 % of S = 1.0 edges on the programme's existing history at a 3 % error.
- That the guard makes undeclared looks harmless.
- That E6 holds 5 %.
- That any past verdict was wrong, or that any real strategy has an edge.
