# Strategy Factory Phase B: AI strategy generator (local, v03.4 candidate; not deployed)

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
     (input ≈ characters / 3 tokens, output = `max_tokens`, at the model's list price), writes and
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
