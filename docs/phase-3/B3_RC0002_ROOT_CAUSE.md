# B3 campaign rc-0002: root cause and corrective release v03.9.3-rc2

Date: 2026-12-04. Scope: the operator brief "B3 Production Campaign Corrective Release". Production data were read
only (campaign document, job rows, evidence rows and bundles, the registered IS dataset's bar times).

## 1. What happened

rc-0002 (B3 wave 1, OD-42) was created 15:43:56Z, started 15:44:17Z and completed 15:46:57Z. Of 12 backtests:

| Versions | Jobs | Result |
|---|---|---|
| SF-XAU-B3-H5-VEX, -V1 (M15) | 4 | failed `timeframe_mismatch: PERIOD_M5 bars for a M15 strategy` |
| SF-XAU-B3-H1-TSM, -V1 (M5) | 4 | failed `gap_open_position` 2024-05-27T18:25Z -> 22:00Z (150 "missing" minutes) |
| SF-XAU-B3-H3-SPB, -V1 (M5) | 4 | succeeded; G1, G2, G3 fail, G5 pass (nets -1651.61 / -2215.59 and -1040.45 / -2154.62) |

The campaign recorded `NO_QUALIFIED_CANDIDATE`. That is a financial conclusion that 8 failed runs cannot support.

## 2. Root causes

1. **Timeframe resolution.** The runner aggregated only third-party M1 bars. The ICMarkets IS dataset is an MT5 M5
   export, so the M15 versions were refused. The planner did not check compatibility before scheduling. The factory
   already had a reviewed M5 -> M15 / H1 aggregator (`techi-aggregate/1`); the research runner did not use it.
2. **Holiday closure classified as missing data.** IC Markets published an early close for XAU/USD on Memorial Day,
   27 May 2024, at 21:30 platform time (GMT+3), which is 18:30 UTC. The market reopened at the normal 18:00 New York
   open (22:00 UTC). The engine's closed-market rule knew only the CME daily break and the weekend. Across the whole IS
   dataset, 18 gaps exceed 30 open minutes. All 18 are US holiday sessions, and every one matches an IC Markets notice
   to the minute (`docs/evidence/b3/HOLIDAY_CLOSURES_ICMARKETS_2024_2025.json`). None is genuine missing data.
3. **Outcome semantics.** `rank` returned `NO_QUALIFIED_CANDIDATE` whenever no version passed, even when versions
   were incomplete for technical reasons.

## 3. Trial accounting (production, read only)

N_raw went from 271 to 275 and N_sel from 19 to 21. Only the four H3 records count:

- 2 gating records, `independent_hypothesis` and `variant`, which are selection units;
- 2 `stress_scenario` executions, which count in N_raw only.

The 8 failed jobs produced no evidence and count nothing. Recovering them adds +4 N_sel and +8 N_raw, which gives
25 / 283, exactly the OD-42 wave totals.

## 4. Learning (production, read only)

Each H3 record has structured lessons:

- the failure pattern `no_pre_cost_edge` ("negative before costs: costs cannot be the cause");
- for one record, a positive-subgroup observation.

All lessons are tier X: they are not reproduced, so they are not visible to the generator. The technical failures
produced no evidence, so no lesson came from them.

A defect was found: `campaigns.learning_context` read lesson keys that do not exist, and it passed lessons that are
not visible to the generator. Generation is unreleased, so nothing was exposed. It now uses the `lessons.tier_g`
projection and counts the excluded technical failures.

## 5. Corrections (v03.9.3-rc2, OD-43)

- **Timeframe resolution** (`maq_api.research.resolution`, used by the planner and by the engine):
  - MT5 M5 -> M15 / H1 through `techi-aggregate/1`;
  - M1 -> M5 / M15 / H1 through `techi-aggregate-m1/1`;
  - complete buckets only, never filled;
  - provenance records the source dataset sha256, the method, the derived `bars_sha256`, dropped buckets and the
    tick-volume sum;
  - an unsupported combination is refused before scheduling.
- **Holiday calendar** `techi-xau-holiday-closures/1` (`research_engine/holidays.py`):
  - closed time like the weekend, for IC Markets exports only;
  - the calendar sha256 is recorded in `data_gaps`;
  - an undocumented gap, including the HistData robustness data, keeps the fail-closed rule;
  - a position across a closure is priced at the reopening bar (`stop_gap` at the open);
  - the H3 records are unaffected: they show `entries_blocked` 0 and no rejection.
- **Outcome semantics:** the outcome is `INCONCLUSIVE` unless the evaluation was complete, and `evaluation` names the
  state. Technical failures carry readable reasons and are listed apart from financial reasons. rc-0002 is not
  rewritten: it reads `INCONCLUSIVE` (derived at read time).
- **Recovery:** `POST /research/campaigns/{key}/recovery` (reauth) creates a linked draft campaign containing only
  the technically failed jobs. Each job is submitted as `attempt` 2 of the same evaluation, so the window, data,
  costs and seed are unchanged. Successful jobs are reused, the experiment is the parent's, and a changed evaluation
  is refused.
- **Planner 2:** the warm-up counts an indicator's own timeframe. Recorded campaigns keep planner 1, so rc-0002
  re-plans to its recorded jobs, and the recovery keeps its windows.

## 6. Known limits

- The calendar covers 2024-01..2025-09 (the IS dataset) for IC Markets only.
- HistData 2018-2021 holiday gaps were not verified. A robustness run holding a position across one still fails
  closed, as a readable technical failure.
