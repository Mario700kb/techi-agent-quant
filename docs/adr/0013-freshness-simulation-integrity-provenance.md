# ADR-0013: Explicit market-data freshness, simulation integrity and run provenance

- Status: Proposed (2026-11-14, TECHI Agent Quant Phase 2.5; awaiting operator review)
- Date: 2026-11-14

## Context

Phase 2 worked end to end on the Windows MT5 Demo machine, and offline XAUUSD H1/M15 analyses
completed. Reviewing it before any paid run showed four problems:

1. **Time.** MT5 reports the trade server's local time (MetaQuotes-Demo: UTC+2/+3). The gateway
   defaulted to an offset of 0, so ticks looked up to three hours *in the future*; the age was
   clamped to 0 and they showed as FRESH, even on a weekend.
2. **Simulation leaking into real statistics.** Provider statistics excluded only
   `data_origin = fixture`. An offline simulation on Demo bars is stored with origin `demo`, so
   simulated outputs counted as real provider successes, and simulated confidence and
   agreement were presented like model output.
3. **Paid-call safety gaps.** There was no idempotency on create, no atomic claim of a run, no
   per-call timeout of our own, and a request left `running` by a crash stayed `running`.
4. **Misleading metadata.** The commit shown was the checkout's current HEAD, not the running
   commit, and the connection map was a fixed "Mac backend → Windows" diagram.

## Decision

- **One freshness classifier** (`maq_api.services.freshness`) with four states: `fresh`,
  `stale`, `market_closed`, `unavailable`. Only `fresh` is a current price. Thresholds are per
  asset class and per symbol. The FX/metals calendar is computed from US DST rules (no tz
  database is needed on Windows). A future timestamp is `unavailable`, and its price is
  withheld.
- **The gateway reports the trade server's clock** (configured offset, its source, the skew of
  served ticks, a suggested offset). `--server-offset-hours auto` infers the offset only when two
  liquid symbols agree on a half-hour boundary. Otherwise it starts with 0 and labels the
  offset `auto_unverified`.
- **Real analysis requires `fresh`** quotes and current bars, checked before any provider call.
- **`analysis_runs.simulated`** (migration 0003, with a backfill) is the authority for "not real
  AI". Every statistic about providers, the last real success, and the overview's daily counts
  use `simulated = false`. Simulated confidence is labelled `simulated_heuristic`, and
  simulated agreement `simulated_agents_not_independent`. Synthetic bars get their own origin.
- **The analysis pipeline:**
  - create is idempotent (`Idempotency-Key`, unique);
  - `queued → running` is one conditional UPDATE;
  - each provider call runs in its own thread, with its own snapshot copy and timeout;
  - there are no retries;
  - a fusion failure keeps the agent results;
  - full provenance is stored on the run;
  - requests left `queued`/`running` become `interrupted` at start-up and are **never
    resumed**.
- **An approved risk check is not an execution permission.** It is exposed as
  `execution_permitted: false` (a literal).
- **Provider readiness has separate dimensions** (installed, authenticated, reachable, model
  accessible). Anything a free check cannot prove is `unverified`, never `yes`. `--version` is
  not sign-in, and NVIDIA's `/models` 200 is not key validation.
- **Build metadata is captured at start-up** and compared with the checkout's HEAD (`restart
  required`). Without git metadata it shows `UNKNOWN`. The topology (`single_host` / `split` /
  `backend_only`) is detected from the gateway URL and the OS the gateway reports.

## Consequences

- A wrong server offset is visible and explained, but no longer silently "fresh". Operators must
  pass the offset explicitly when starting the gateway on a weekend.
- Earlier simulated runs drop out of provider statistics after the upgrade. This is intended.
- Research runs are refused outside market hours by design.
- Readiness shows more `UNVERIFIED` than before. It is honest: only a (paid) model call can prove
  sign-in for Claude Code and Gemini, or key validity for NVIDIA.
- `BROKER_WRITES_LOCKED` and every Phase 1/2 refusal are unchanged.

## Amendment 1 (2026-11-22): freshness is classified per engine (Phase 3.4, decision B-4)

- Accepted by the operator on 2026-11-22 with the Phase 3.4 decisions B-1..B-6
  ([PHASE_3_4_BINANCE_PLAN](../phase-3/PHASE_3_4_BINANCE_PLAN.md)).
- **Why.** The classifier treated any symbol starting with BTC / ETH / LTC ... as crypto and
  "always open". On MetaQuotes-Demo those names (`BTC`, `ETH`, `GBTC`, `ETHA` ...) are US stocks
  and ETFs, so a weekend quote could have been called current.
- **Decision.** `classify`, `market_session`, `asset_class` and `threshold_for` take an `engine`
  (`mt5` by default, or `binance_spot`).
  - `mt5`: a BTC / ETH name is **not** crypto; its session is `unknown` (age threshold only,
    never `always_open`, never a weekend excuse) — T-FRESH-05.
  - `binance_spot`: the instrument is crypto and `always_open` **only while** Binance's
    `exchangeInfo` reports it `TRADING`; otherwise the session is `closed`, reason `halted`, and
    the quote is `market_closed`, however recent — T-FRESH-03 / T-FRESH-06.
  - An HTTP 200 with old data is `stale`, never fresh — T-FRESH-02. A Binance quote can be
    fresh at the weekend — T-FRESH-04.
- **Consequences.** No change for the instruments monitored on MT5 today (FX majors, metals):
  their classification and thresholds are identical. The threshold factor of an MT5 BTC / ETH
  name stays 2.5 (now as `other`).
