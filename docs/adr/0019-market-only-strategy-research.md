# ADR-0019: Market-only Strategy Research as a separate, in-sample research source

- Status: **Accepted** (operator, 2026-11-25: "Dedicated Market-Only Strategy Research Implementation",
  decisions D-R1..D-R6). Implemented in v03.4.4 (R-1..R-7); not deployed when written.
- Date: 2026-11-25
- Builds on: SF_B_AI_GENERATOR.md (campaign protocol), v03.4.1 research-integrity rule
  (`factory/research.py account_state`), v03.4.3 evidence canonicalization and attestation.

## Context

- The program's protected hold-out of `SF-XAU-M5-MOM-001` is 2026-08-11 01:30 → 2026-11-23 15:40 UTC.
  Every operational AI analysis (since 2026-11-18) and every recorded quote (since 2026-11-20) lies inside
  it, and operational analyses carry account, PAPER and risk state.
- Campaign-1's generation context contained the out-of-sample metrics of an earlier trial (`tr:25`), a
  system-prompt sentence stating an out-of-sample fact, and dataset statistics over the in-sample and the
  out-of-sample bars. Its out-of-sample results are therefore exploratory.

## Decision

1. **Live analyses are not research** for a program whose hold-out covers them. Strategy research for such
   a program is computed offline from the registered historical export only.
2. The research source is a deterministic **market-research snapshot** (`techi-market-research/1`,
   `factory/market_research.py`) of the **in-sample bars only** (protocol split `[0, is_end)`; D-R1),
   with the program's trials reduced to their **in-sample diagnostics** (D-R2). No out-of-sample number,
   verdict, gate, DSR or benchmark of an earlier trial reaches the generator.
3. The snapshot is recorded once as an append-only `evidence_market_research` row (identity = sha256 of
   its canonical JSON; never a backtest run, so DSR N is unchanged) and bound by sha, row and row hash in
   the campaign pre-registration (`research_snapshot`). A campaign with a snapshot keeps
   `ai_research: excluded`, and its `research_context` statistics must be exactly the snapshot's
   in-sample statistics (`window: is_only`).
4. The generator of such a campaign (`techi-generator/3`) receives the in-sample statistics (`ds:*`), the
   snapshot sections (`mr:*`) and the trial diagnostics (`tl:*`), whole sections in a fixed priority order
   within `max_context_bytes`, and a system prompt without any out-of-sample fact. The answer contract,
   grammar, template, costs, gates and budgets are unchanged.
5. The frozen cost profile (quotes of November 2026, inside the hold-out window) is accepted as a cost
   input, labelled **modeled**, with its provenance and residual exposure documented (D-R5).
6. Campaigns without a snapshot keep the v03.4.3 behaviour and the identical pre-registration body.

## Consequences

- Campaign-2 can be pre-registered with a cleaner out-of-sample evaluation (the generator never saw an
  out-of-sample fact of this program); the hold-out stays untouched.
- Residual risks remain and are stated in every snapshot: the model's pre-training knowledge, the modeled
  cost profile's period, descriptive statistics with overlapping samples, and the researcher's knowledge.
- Older releases (v03.4.3) read a database with an `evidence_market_research` row: it is a neutral
  evidence row (no convention coverage) and the chain verifies; they cannot create a snapshot campaign.
- Not decided here: M15/H1 research, the gateway registry and the strategy router (next phases).
