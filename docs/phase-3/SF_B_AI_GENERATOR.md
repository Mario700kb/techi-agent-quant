# Strategy Factory Phase B: AI strategy generator

> Written before its release (v03.4 candidate); all parts below are in production since v03.6.0-rc1 (2026-12-01) at the
> latest (reconciled 2026-12-30).

Operator decisions of 2026-11-24 (D-B1 to D-B4, D-C1, D-D1, D-D2, D-E1). Nothing here registers a
version, runs a backtest, opens PAPER or reaches a broker. Real AI calls are possible only through
the host command with every gate open; development and tests use mocked answers.

## Flow

1. **`maq-api factory campaign-create < prereg.json`** records the pre-registration, append-only:
   - scope: instrument, server, account type, template version (frozen), dataset;
   - budget: ≤ 10 candidates, ≤ 2 calls, ≤ 2 USD, plus output-token and context limits;
   - the parity indicators (EMA20, EMA50, RSI14, ATR14), the exit bounds and the gates;
   - the trial-count method (raw runs, program-wide) and the planned size;
   - the hold-out window and selection rule;
   - the research context: dataset statistics computed on the Mac from bars **before** the
     hold-out.

   It refuses budgets over the ceilings, statistics that reach the hold-out, an unregistered
   dataset, a template that is not backtest-ready on the server, and a hold-out start other than
   the one used by the recorded trials.
2. **`maq-api factory generate --campaign NAME --confirm-paid-call`** runs only with the server
   ceiling, the panel switch and an enabled Claude API account:
   - `factory/research.py` builds the research context: the `ds:*` statistics, the `tr:*`
     exploratory trials and the `ai:*` eligible research (rules below).
   - `factory/generator.py` checks the budget, estimates the cost conservatively
     (input ≈ characters / 1.5 tokens, output = `max_tokens`, at the registry price: see Research
     models), writes and
     commits a **reservation** row, then makes exactly one call through
     `api_agents.claude_completion` with no retry.
   - It parses strict JSON into closed models and validates every candidate
     (`factory/candidates.py`): the field allow-list, the parity indicators, the semantic rules,
     the exit bounds, stricter-only filters, the frozen template sections (byte-equal), the
     canonical hash, the rule fingerprint, duplicates and equivalents (campaign and every
     registered version), and the evidence references.
   - It records every candidate, accepted or refused with its problems, and the outcome with
     usage and the actual cost.
3. **`maq-api factory campaign-freeze --campaign NAME`** freezes the accepted candidates before any
   evaluation. No generation or addition is possible afterwards.

## Research models (v03.4.9, not part of v03.4.8)

The generator's models, capabilities and prices come from one reviewed file shipped with the code,
`packages/maq-api/src/maq_api/factory/research_models.yaml` (`techi-research-models/1`, validated by
`factory/research_models.py`). It is never read from the environment, a setting or the database, and the
live AI scheduler never reads it (its models come from the AI accounts, its prices from
`services/ai_costs.py`; operator price overrides there never reach the generator).

- **Allow-rule.** `model` must be a registry entry with status `verified` and sourced pricing (an official
  `platform.claude.com/docs` URL and a `verified_on` date). Unknown, `unverified` and `retired` ids are
  refused at `campaign-create`. Entries on 2026-11-25: `claude-opus-5-5` (default) and `claude-fable-5-2`.
- **Effort.** Optional `effort` (`low`, `medium`, `high`, `xhigh`; `max` is not pre-registrable). Sent as
  `output_config.effort` only when pre-registered; otherwise the API default applies (Opus 5.5 `medium`,
  Fable 5.2 `high`).
- **Never sent:** `thinking` (adaptive thinking is always on; a budget or `disabled` returns 400), sampling
  parameters, `tools` / `tool_choice` (forced tool use returns 400), an assistant prefill.
  `api_agents.check_generator_request` refuses each of them before any client exists.
- **Snapshot.** A pre-registration with another model or an explicit effort stores `model_profile`
  (`techi-model-profile/1`): pricing, calibration and request settings copied from the entry. It is part of
  `preregistration_sha256`; later registry edits never change that campaign's arithmetic. A body without
  the new fields (the default model, no effort) is byte-identical to the earlier body and is priced with the
  registry's frozen `legacy_basis` (4 / 20 USD per MTok, 1.5 characters per token, 1 400 tokens per
  candidate), the basis campaign-1/2/3 were budgeted with.
- **Budget.** The default caps are unchanged (≤ 10 candidates, ≤ 2 calls, ≤ 2.00 USD, `max_output_tokens`
  ≤ 32 000); `budget.max_usd` / `budget.max_output_tokens` lower them. `campaign-create` refuses a
  profile whose output alone (max_tokens × output price) exceeds `max_usd`; `reserve` refuses a single call
  whose worst case exceeds the campaign's whole budget, then the remaining budget as before. An
  uncalibrated model (`tokens_per_candidate: null`) is sized with the legacy basis; its cost bound is the
  full max_tokens.
- **Operator budget override (v03.4.9).** A budget above 2.00 USD or 32 000 output tokens is valid only
  with an explicit, pre-registered `budget.operator_override` (`techi-budget-override/1`: `max_usd`,
  `max_output_tokens`, `reason`) that repeats the budget values exactly. It is part of
  `preregistration_sha256`, needs a `model_profile` (never the legacy basis), and is bounded by the
  absolute code ceilings `ABSOLUTE_MAX_USD` 8.00 and `ABSOLUTE_MAX_OUTPUT_TOKENS` 64 000. `max_calls` (2)
  and `max_candidates` (10) are never raised. The operator approves the exact amount at creation:
  `maq-api factory campaign-create --approve-budget-usd 6.00 < prereg.json`; without the flag, or with
  another amount, creation is refused. The HTTP route `POST /factory/campaigns` never approves one; v03.5:
  the research laboratory route `POST /factory/lab/campaigns` takes the exact amount after reauth
  (`approve_budget_usd`, docs/phase-3/SF_RESEARCH_LAB.md). Paid generation stays host-only. `campaign-preview` prints
  `budget_approval_required` and needs no approval (nothing is recorded).
- **Transport.** A profile with `streaming_recommended` (Fable 5.2) sends the same body through
  `messages.stream` and waits for the final message: still one request, `max_retries=0`. Between two stream
  events the client waits up to 30 minutes (`STREAM_READ_TIMEOUT_FLOOR_S`; adaptive thinking with the
  default omitted display streams no thinking text). `messages.create` keeps the account timeout.
- **Accounting.** Profile campaigns record every reported token count (`usage_details`: input, output,
  thinking, cache creation, cache read), the requested effort and transport, and `model_check` (the served
  `response.model` against the pre-registered model; a mismatch is flagged, the call stays priced as
  pre-registered). Cache tokens are priced from the snapshot (writes at the 1-hour price, an upper bound);
  a reported `inference_geo` of `us` is priced at 1.1× (data residency pricing). The reservation of a
  profile call stores the `request_sha256` of the exact request it pays for.
- **Dashboard (read-only).** The Campaigns tab shows per campaign the model, effort, transport, budget
  (with an override and its reason), pricing snapshot and, per paid call, the request sha256, reserved and
  actual cost and thinking tokens (`research_model` of `GET /factory/research`).
- **Preview (free, offline).** `maq-api factory generate-preview --campaign NAME --out-canonical FILE` and,
  for a pre-registration that is not recorded yet, `maq-api factory campaign-preview --out-canonical FILE <
  prereg.json` (created and previewed in a transaction that is always rolled back). FILE holds the exact
  canonical request bytes; their sha256 is `request_sha256`. Nothing is reserved, recorded or sent.

## Hold-out contamination filter (D-B2)

A persisted AI research record is shown to the generator only if all of these hold:

- its run is real and completed, of the campaign's instrument, from the MT5 gateway;
- its provenance holds the market-data interval (first bar, last bar, quote time and snapshot time).
  Missing provenance excludes the record.
- that interval lies entirely outside the protected hold-out window;
- its snapshot held no MT5 PAPER state derived from the hold-out: no position opened before the
  hold-out end that was still open at the run, or closed on the run's UTC day;
- its text matches no instruction-like pattern (prompt-injection guard).

Kept text comes from fixed fields only, cleaned and truncated, and is passed as quoted JSON data.
Hold-out runs and results are never read. Residual risk: pretrained models may know the hold-out
period, so forward PAPER is mandatory (D-E2).

## Records (migration 0011, append-only)

- `factory_campaigns`
- `factory_generation_runs`: `reserved`, then `completed` or `failed`
- `factory_candidates`
- `factory_candidate_events`

Trials keep the `factory_trials` hash chain. A verified analysis reconstruction is recorded with
`record-analysis` as kind `analysis_reconstruction`, bound to the trial sha256 and its run
digests; it is never a trial and never counts towards N. Future trials persist daily equity and
drawdown, monthly net and the cost breakdown per run (`protocol.series`).

## Phase C: dynamic registry, evidence inheritance, lifecycle

### Registration

`dynamic_registry.register_candidate` turns an accepted candidate into an immutable
`factory_strategy_versions` row (`source_file = generated:<campaign>:<candidate>`). No bundled file
and no image rebuild are needed.

- **It re-validates first:** the spec loads; the canonical hash equals the recorded one; the frozen
  sections equal the campaign template; the indicators are parity definitions; the rule fingerprint
  equals the recorded one; there is no exact duplicate (same id) and no semantic duplicate (same
  rules).
- **It is idempotent:** a concurrent registration collides on the primary key.
- **Access:** host CLI `factory register-candidates --campaign`, or
  `POST /factory/campaigns/{name}/register` (CONFIGURE + CSRF + reauth).

### Evidence inheritance

There is one `evidence_inherited` row per category, each naming its source row, hashes and every
applicability check:

| Category | Covers | Checks |
|---|---|---|
| `dataset_bid_basis` | C-07 | same server and dataset, instrument and timeframe |
| `broker_timezone` | D-SF-9 | same server and rule |
| `broker_costs` | C-18 | same server and dataset, costs section frozen |
| `cost_profile` | C-16 | same server and account type, the template's latest PASS profile, execution spread frozen |
| `indicators` | C-01/02/03 | each definition is a parity definition and verified on the dataset |

A row is `INHERITED` only when every check holds; otherwise it is `REFUSED`, and `evidence.status`
counts it for nothing. Strategy evidence is never inherited: each candidate needs its own trial.

### Lifecycle

```
accepted → registered → evidence_checked → (frozen campaign) → backtested | abandoned
refused (terminal)
```

- Every event happens once per candidate and the freeze once per campaign (partial unique indexes).
- The freeze needs every accepted candidate to be `evidence_checked`.
- `POST /factory/campaigns/{name}/freeze` needs CONFIGURE + reauth.

### Concurrency (PostgreSQL)

- A reservation takes a unique slot per campaign, after `SELECT … FOR UPDATE` on the campaign row.
- `append_trial` takes a transaction advisory lock, so the chain never forks.
- PostgreSQL 18.7 race tests: `tests/test_factory_postgres.py`.

### Rollback

- **Downgrading 0011** drops the four campaign tables (their rows are lost unless restored from the
  backup). Versions registered from a campaign and `evidence_inherited` rows stay: they live in
  0010 tables and are append-only.
- **v03.3 refuses to start on schema 0011.** Return to v03.3 with a downgrade, or restore the
  pre-upgrade backup to recover the exact earlier state.
