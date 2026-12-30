# A5 Research Learning Engine (Learning Loop v2)

Status: in production since v03.8.0-rc2 (2026-12-02; reconciled 2026-12-30); the validator is not installed there. Operator decisions OD-09, OD-16, OD-17,
OD-18 and OD-19 were recorded on 2026-12-02 (docs/phase-3/DECISIONS.md). Design source: A0 doc 15 (Strategy Learning Loop
v2). Nothing in A5 reaches a broker, changes a lock, promotes or activates a strategy, or reads the protected hold-out.

## 1. Components

| Component | Module | Contract |
|---|---|---|
| Dataset visibility (OD-18) | `maq_api.research.spans`, `maq_api.research.firewall` | `techi-span/1` |
| Research vs deployment profiles (OD-16) | `maq_api.research.profiles` | replay per profile |
| Strategy diagnostics | `maq_api.research.diagnostics` | `techi-strategy-diagnostics/1`, `techi-failure-taxonomy/1` |
| Trial accounting (OD-17) | `maq_api.research.trial_ledger` | `techi-trial-accounting/1` |
| Experiment registry (OD-17) | `services/research_experiments.py` | `techi-experiment/1` (`config_versions`) |
| Hypothesis registry | `services/research_hypotheses.py` | `techi-hypothesis/1` (`config_versions`) |
| Lesson builder | `maq_api.research.lessons` | `techi-trial-lesson/2` |
| Validator (OD-09) | `research_engine/validator.py`, `compose.research-validator.yaml`, `services/research_validations.py` | `techi-validation-result/1` |
| AI diagnostic agents | `maq_api.research.agents` | `techi-diagnosis/1` |
| Strategy dossier (OD-19) | `routes/research_learning.py` (`GET /research/strategies/{version}`) | read only |
| Dashboard | Research → Learning tab, evidence Diagnostics card | — |

No migration: registries are `config_versions` documents (library mode: immutable versions, audited). Diagnostics and
lessons are computed on read, deterministically, from accepted evidence (`research_evidence`, migration 0020).

## 2. Dataset visibility (OD-18)

| Class | Meaning | Registered spans | Who may see it |
|---|---|---|---|
| D | authorized development | factory IS 2024-01-01 → 2025-09-25T09:40 | generator (Tier-G only), every agent, the operator |
| C | previously exposed (contaminated) | factory OOS 2025-09-25T09:45 → 2026-08-10 (burned) | diagnostics only (Tier-X, quarantined); never validation, never the generator |
| V | independent validation | **none** (A6 data not authorized) | the validator only; results never reach generation, optimization or selection |
| H | protected hold-out | from 2026-08-10T00:00Z | nobody here: never read, never in any payload |
| U | unclassified | everything else | treated as not visible (fail closed) |

Enforcement points:
- **Worker:** `jobs.submit` refuses a development job that touches V or H.
- **Storage:** the importer refuses evidence whose window touches V or H.
- **Validator:** a `validation` purpose needs a V span; `reproduction` never touches H.
- **AI context:** `firewall.check` refuses a generator-facing payload with any non-D span class, a quarantined item, a gate, DSR, verdict or validation key, or a date outside D.
- **Existing factory generator:** unchanged, and recorded campaigns render byte-identical (L-9). It already sees in-sample (= D) values only: the IS-only research context, the FEEDBACK rule (D-1) and the trial-lesson IS blocks.

## 3. Profiles (OD-16)

- **RESEARCH:** an isolated simulation.
  - The drawdown latch is record-only: the path runs on, and every threshold breach is recorded with its time and trade (latch 3 %, G3 10 %, daily loss 2 %).
  - Uncapped only by explicit declaration (the experiment's `profile`).
  - Never promotion-eligible, never executed.
- **DEPLOYMENT_PARITY:** the live latch is replayed.
  - The latch fires at 3 % from the account-wide peak, and every later trade is not taken; there is no reset inside the path.
  - All existing limits, the latch and G3 (10 %, `protocol.GATES`) are unchanged.
- **Granularity:** closed-trade equity (a lower bound on the live drawdown). Tick or equity-sample parity needs native evidence.
- **Evidence profile:** both evidence sources produce RESEARCH artifacts, because neither applies the live latch inside its own path. Parity exists only as the replay.

## 4. Statistical methodology (OD-17)

**Binding trial count: `N_raw`.** It is never reset and never reduced, and it covers every selection-relevant evaluation of the program:

1. every recorded factory backtest run (`factory_trials` kind `backtest`, all programs, failures included);
2. every accepted research evidence record on market data, whether or not it is registered in an experiment;
   - synthetic data say nothing about a market and are excluded;
   - a registered `technical_rerun` (same strategy version, configuration and dataset as its parent) is counted once;
3. every hold-out evaluation claim (its count only).

**Trial kinds.** These are recorded per experiment: `independent_hypothesis`, `variant`, `optimization`, `correlated` and `technical_rerun`. Every kind except `technical_rerun` counts. Optimization trials count individually: selection over parameters is selection.

**DSR.** The formula is the factory G4 one (`maq_markets.backtest.metrics`, Bailey and López de Prado): the expected maximum Sharpe ratio of N trials with the variance of the recorded trial Sharpe ratios, adjusted for skew and kurtosis over T daily observations. It is reported at:
- `N_raw`, which binds;
- `N_eff = N / (1 + (N - 1)·ρ̄)`, where ρ̄ is the mean pairwise correlation of the research trials' daily returns (pairs with at least 10 shared days). N_eff is reported only.

A pass only at N_eff is **CONDITIONAL**, never a pass. The G4 threshold (DSR ≥ 0.95) is unchanged.

**Limitations.**
- Hold-out looks are counted but their Sharpe ratios are not read.
- Research returns come from closed trades on a 10,000 balance basis.
- N_eff assumes a homogeneous correlation.
- The factory's own G4 keeps its recorded per-trial basis. N_raw binds every new research qualification claim; switching the factory's own G4 basis to the combined N_raw is a pre-registration change (`techi-prereg/2`) for the next campaign, never a rewrite of recorded trials.

## 5. Lessons

- **Built:** deterministically, from one accepted evidence record, its diagnostics, its span and its validator result.
- **Content:** each lesson states:
  - its evidence references, strategy version, source, profile and span class;
  - the observed pattern: a failure tag, or a pre-declared success group (sessions, sides, at least 20 trades);
  - the supporting metrics and the sample size;
  - the uncertainty: the standard error and a 95 % interval of the mean per-trade result; fewer than 30 trades is labelled insufficient;
  - its limitations, a proposed hypothesis and the validation it would need.
- **Not a proven improvement:** a lesson is an observation, never a proven trading improvement.
- **Tier-G** (the only generator-visible tier) needs all of:
  - span D;
  - learning-eligible, non-synthetic evidence;
  - a `reproduced` validator result.
- **Tier-X:** everything else is diagnostic only.

### Results without the market's own move (`techi-market-adjusted/1`, 2026-12-23)

- **Why:** in a rising market random long entries win and random short entries lose. Read alone, that looks like "trade the long side only".
- **What:** `research.directional.from_fills` splits each record's gross into the market part (side x market move per open-market minute x time held x volume) and the strategy part, in total and per side. It uses the recorded fills only; nothing is re-run or stored.
- **Benchmark:** the recorded median of the random strategies with the same trade count, sides, holding times, volumes and costs (`protocol.benchmark`, unchanged).
- **Where:** `GET /research/learning`, `development.records[].market` and `development.market_adjusted` (per timeframe, the gating development record of each version), and the Learning page.
- **Not a gate.** The generator never reads this view itself; since lesson policy 3 (below) the lessons are built on it.
- **Limits:** one straight line over the whole span; the first and last fill stand for the market price; holidays count as open.

### Lesson policy 3 (`techi-dev-learning-policy/3`, 2026-12-23)

**Deployment:** the api has it since v03.33.0-rc1 (2026-12-23). The research worker, which writes the lessons into a generation
request, has it since 2026-12-24 14:21 UTC (image of `4da895e`, [record](../evidence/ops/RESEARCH_WORKER_20261224.json)). No
campaign has run under policy 3 yet.

The generator's lessons no longer turn past net into advice.

| Lesson | Policy 2 | Policy 3 |
|---|---|---|
| Side | "Trade the buy side only" when buys were positive and sells negative | Only when the sides differ **without the market's move** and by at least 2.0 standard errors; else the figures without advice |
| Session | "Skip the worst session" on its net | The same test, 2.9 standard errors (the extremes of six sessions are compared) |
| Random entries | Net against the median of random strategies | The median moved to the strategy's own exposure: a strategy that holds its longs longer than its shorts holds more of the market than random entries do |
| Exits | "Revise the stop" because stops hold the losses | No advice: a stop always holds the losses. The payoff advice needs an edge before commission that is lost after it |
| Entry signal, turnover, cost stress | On gross, net or stressed net | The same questions on the strategy's part: a loss that a falling market explains is no reason to change the entries |
| Months | "Add a regime condition" when most months lost | No advice: a month's net follows the market's month |
| New: `market_adjusted_result` | - | Net, the market's part, the strategy's part; advises a new entry rule when the gross is the market's alone |

- Without the market view a lesson states the facts and advises nothing; it never falls back to net.
- The lineage memory (`research_memory`) still lists net and the plain random median as facts; its rules tell the generator not to read a positive net as a reason.
- Two pre-declared limits: the split is one straight line over the span, and trades cluster, so the true standard errors are larger.
- Policy 2 is kept (`POLICY_V2`, `build(version=2)`, same bytes and ids). Recorded lessons and campaigns are never rewritten; the Learning page still recognises them.
- Eligibility, spans, the firewall, the benchmark and G1-G5 are unchanged.

## 6. Validator (OD-09)

- **Image:** the `research-engine` image, with the entry point `python -m research_engine.validator`.
- **Isolation:** network none, read-only root, every capability dropped, no-new-privileges, non-root, CPU, memory and pids limits, a tmpfs `/tmp`. No secrets, no Docker socket, no production service and no hold-out store.
- **Inputs:** read-only `job.json`, `strategy.json`, `dataset.csv`, `costs.json` and `expected.json`, where `expected.json` is the evidence's `result.json`.
- **Limits:**
  - CPU seconds and address space (`setrlimit`);
  - a wall-clock alarm, with resource accounting (wall, CPU, max RSS).
- **Output:** `validation-<inputs sha>.json` (`techi-validation-result/1`), written once (O_EXCL).
- **Verdicts:** `reproduced`, `mismatch`, `refused`, `timeout` or `resource_exceeded`.
- **Recording:** `POST /research/validations` binds a result to its evidence. The `validation_id` must recompute, and `expected.json` and `job.json` must hash to that evidence's manifest entries. A re-validation is a new version.
- **Scope:** prepared and tested in development. Production installation needs a capacity check and operator authorization. Native Windows MT5 testing stays a manual fallback.

### Development test (2026-12-02)

`techi-research-engine:a5-dev` (local arm64 build, `ef2103c6`) was run through `compose.research-validator.yaml` on the
synthetic fixture inputs:
- **Verdict:** `reproduced` (span C, wall 0.05 s, max RSS 78 MB).
- **Rerun:** a second run was refused (exit 3, never overwritten).
- **Isolation probes inside the container:** network unreachable (errno 101), `/in` read-only, root read-only, uid 10001, effective capabilities 0, no Docker socket.

## 7. AI diagnostic agents

- **Roles:** strategy diagnostics, failure analysis, hypothesis generation, independent critique and risk review.
- **Output:** a closed schema with claims, hypotheses and risks. Every item cites payload field paths, and an unresolved citation refuses the answer (L-7).
- **What each role sees:**
  - hypothesis generation sees Tier-G lessons only, through the firewall;
  - the other roles see Tier-X, and their outputs are quarantined (`generator_visible: false`).
- **Cost:** estimated from the payload size and the role's output cap, with the existing price table (`ai_costs`). An unpriced model is refused, and the per-run budget is at most 2.00 USD.
- **Paid calls are disabled:** `PAID_RESEARCH_AGENTS_RELEASED = False`. A paid run would also need:
  - the server ceiling;
  - the panel switch;
  - a fresh operator authorization;
  - a price;
  - a budget that covers the estimate.
- **Tests and routes:** tests use deterministic fakes only. `POST /research/agents/run` answers 403 `paid_research_disabled`.

## 8. Blocked (genuine)

| Item | Needs |
|---|---|
| Independent validation (V spans), power at V, the first v2 iteration | A6: authorized 2018–2023 data (operator export, timezone verdicts, cost register) |
| Validator in production | a capacity check on techi-bot and a deployment authorization |
| Paid AI diagnosis / QA runs | a separate approval to release the constant, plus a budget |
| External R6 trial import | evidence in the verified `techi-research-evidence/1` contract only (no other path) |
| Factory G4 on combined N_raw, `techi-prereg/2`, generator v6 with Tier-G lessons | the next campaign's pre-registration (operator sign-off) |
| Hold-out evaluation | OD-07 (custody and budget) |
