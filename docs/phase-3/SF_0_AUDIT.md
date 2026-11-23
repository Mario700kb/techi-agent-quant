# SF-0 — Strategy Factory: focused audit (read only)

Date: 2026-11-23. Scope: what TECHI Agent Quant (this repository), TECHI Gold Bot
(`Mario700kb/techi-gold-bot`, read locally at `codex/issue-41-d10-dataset-mt5-package`) and the
running on-prem server already provide for a Strategy Factory, and what is missing.
Nothing was changed: code, configuration and server were only read. The operator's proposal
("TECHI AI Strategy Factory") is the input; the revised phase order agreed on 2026-11-22 is
SF-0 audit → SF-1 format + registry + cost profile → SF-2 backtest lab → SF-3 isolated PAPER →
SF-4 library/compare in the UI (Gold Bot and Binance read only) → SF-5 AI generator.

Server facts were read on 2026-11-22 23:35 UTC (image `c894a161`, commit `11745f9`).

## 1. Inventory

| Component | Where | State | Reuse for the Factory | Gap |
| --- | --- | --- | --- | --- |
| Backtest engine | `maq_markets.backtest.engine` | Daily bars (`Bar.day: date`), long/flat only, fee as a % of notional, slippage in bps, ATR stop checked on the day's low, fills at the next open | Execution conventions (decide on closed bars, fill on the next open, pessimistic), `Result`/`Trade` shape, benchmarks `buy_and_hold`, `equal_exposure` | No intraday timestamps, no short side, no take profit, no bid/ask spread, no commission per lot, no contract size / tick value, no swap, no session filter |
| Rules | `maq_markets.backtest.rules` | 12 declared D1 rules (SMA, cross, Donchian, TSMOM) as code, `desired(bars, t, long_now) -> bool \| None` | The "declared before testing" discipline | Rules are Python code, not a declarative format; long/flat only |
| Metrics | `maq_markets.backtest.metrics` | Daily-equity metrics (total return, CAGR, volatility, Sharpe, Sortino, max drawdown, Calmar, exposure, trades, win rate, profit factor, fees, skew, kurtosis), `expected_max_sharpe`, `deflated_sharpe` | All of it, after resampling intraday equity to daily marks | Expectancy in R, cost share of gross P&L, per-session breakdown |
| Ensemble / replay | `maq_markets.backtest.ensemble` | `replay()` used by both the backtest and the live crypto service | The principle: one function for backtest and PAPER, so a live decision can be replayed | — |
| Gate script | `scripts/crypto_backtest.py` | Pre-declared gates G1–G3, hold-out used once, DSR | Structure of a study report | Binance-specific download |
| Legacy validation | `validation/*.py` (1 085 lines) | Replays recorded LLM cycles | Nothing | Not a strategy backtester; do not extend |
| AI veto | `services/crypto_strategy.py` (`_start_veto`, `_veto_entry`) | Binance only, once per D1 candle; `decision_context` added to the snapshot; block at 3 of 4 against, halve at 2; veto runs never open the AI-first ledger | The whole mechanism (trigger kind, idempotency prefix, outcome recorded on the trade) | Bound to the crypto strategy; agents are called **sequentially**: a full run takes median 57 s, p95 82 s, max 123 s (104 real runs); one agent median 13 s, p95 34 s |
| PAPER ledger | `services/signal_paper.py`, table `signal_paper_trades` | Compare-and-set close, exit evidence, fees, MT5 contract tick value, Spot rules, per-engine risk state | Everything for SF-3 | `engine` has a CHECK constraint with four values (migration 0009): every new ledger needs a migration unless the model changes (decision D-SF-3) |
| Engine profiles / kill switches | `services/engine_profile.py`, `services/engine_guard.py`, `config/engines/*.yaml` | Per-engine merged risk/fusion/paper/strategy settings validated against the hard limits; one kill switch per engine plus the global one | A `factory` profile and kill switch | — |
| Quote history | table `market_snapshots` | bid/ask every 10 s for 9 MT5 instruments (since 2026-11-20 21:59) and 2 Binance symbols (since 2026-11-22 09:05); 5 097 rows per MT5 instrument | Spread profile per instrument and UTC hour (SF-1) | Only weekend data so far (Friday close, Sunday open): not representative. No retention policy (≈ 35 MB/week for all instruments) |
| Stored candles | table `market_candles` | Binance M15 only (since 2026-11-11) | Dataset storage pattern | No stored MT5 bars |
| MT5 history access | gateway `GET /bars/{symbol}?timeframe=&count=` → `copy_rates_from_pos(symbol, tf, 1, count)` | Up to 10 000 closed bars per call, newest first | Recent windows | 10 000 M5 bars ≈ 5 trading weeks, M1 ≈ 1 week; no date-range paging. The broker server's history depth is unknown |
| Contract specification | `GET /market/specs` | Contract size, tick size, tick value (checked against the contract), volume limits, profit currency | Sizing in the intraday engine | Commission is not reported: `risk_config.yaml` `sizing.commission_per_lot: 0.0`. Swap rates not used |
| Provenance / audit | `AnalysisRun.provenance`, config audit hash chain, `EventRecorder` | Every run records providers, market data, config and code | Trial and approval records | — |
| AI cost | `services/ai_costs.py` (ph2e) | Estimated USD per real call | Veto cost per trade in the "with / without veto" comparison | — |
| Dashboard | `components/crypto.tsx` (StrategyCard, ledger tabs), `components/aiCosts.tsx` | Strategy comparison and ledgers for crypto | Patterns for the Strategy Library and the compare view | — |
| Gold Bot research reference | `techi-gold-bot/scripts/research/techi_ref/` (Python, ~2 500 lines) | Trial registry (append-only JSONL, SHA256 chain), canonical fingerprints, evidence packages, splits / walk-forward / plateau selection, seeded SplitMix64 benchmark, integer-point indicators, dataset register | The design of the registry, fingerprints, evidence and benchmark | Proprietary repository with an explicit "no connection" rule: reuse as design, not as imported code (decision D-SF-5) |
| Gold Bot EA | `techi-gold-bot/MQL5` | Phase 0, `awaiting_owner_review`; tester only; `Execution.mqh` has no order path; research strategies A/B/C on XAUUSD **H1** and benchmark D; 10 stacked draft PRs (D1–D10) unmerged; MetaEditor/MT5 layers not run except an owner-reported smoke test at `980f741` | Journal v5 and evidence packages as the read-only integration surface (SF-4) | No scalping strategy exists |

## 2. Measurements

- **XAUUSD spread** on the DEMO server, from the quote history: median 0.23 USD/oz, p95 0.23,
  max 8.97 (Sunday re-open). The data cover only the Friday close and the Sunday open, so this
  is **not** a cost estimate. Gold Bot's research context records a median of 34 points
  (0.34 USD/oz) for its own broker. A representative profile needs at least one full trading
  week (target: two).
- **AI veto latency**: median 57 s, p95 82 s per full four-agent run. For an M5 strategy that is
  20–30 % of the bar: the entry must be priced after the veto, and the veto needs a time limit.
- **Server capacity**: 8 vCPU, 7.2 GB RAM (5.5 GB available); api 12–40 % CPU, MT5/Wine 16–33 %,
  PostgreSQL 23 MB. Heavy backtests should not run on this VM during market hours.

## 3. Gaps

1. An **intraday engine**: timestamps, long and short, bid/ask from a spread profile, stop and
   take profit with a pessimistic intrabar rule (stop first when both are inside one bar),
   commission per lot, contract size and tick value, swap, sessions, weekend gaps, risk sizing
   capped at 0.25 % per trade for experiments.
2. A **declarative strategy format** with a closed set of indicators and conditions, validated
   and hashed (an immutable version id). AI may only produce this format, never code.
3. A **registry**: strategies, immutable versions, datasets, trials (append-only, failures
   included), approvals.
4. **History**: multi-year XAUUSD M5 (later M1) with a dataset register entry (hash, source,
   span, quality). The gateway alone cannot provide it.
5. A **cost profile** per instrument and hour from our own quotes, plus the broker's
   commission and swap.
6. A **ledger model** for many strategies without one migration per strategy.

## 4. Decisions needed from the operator

| ID | Question | Recommendation |
| --- | --- | --- |
| D-SF-1 | Which broker's costs apply (the DEMO's, or the broker for real money)? Commission per lot? | Measure the DEMO's spread now; record the real broker's commission and swap when chosen |
| D-SF-2 | Source of multi-year history | A one-off terminal export (CSV) registered with SHA256; a paging read-only gateway route only if exports become routine |
| D-SF-3 | Ledger model | One `factory` engine value plus a `strategy_version` column (one migration), instead of one engine value per strategy |
| D-SF-4 | Where backtests run | On the Mac (or a CPU-limited worker container run outside market hours), never inside the API process |
| D-SF-5 | Gold Bot code | Reuse its design only; no import across repositories |
| D-SF-6 | Short side for XAUUSD strategies | Allowed (MT5 PAPER already supports SELL); Binance stays long only |
| D-SF-7 | Veto agents in parallel | Keep sequential for now (one call per agent, no retries); measure, then decide |
| D-SF-8 | Specification SF-XAU-M5-MOM-001 | The operator's proposal names it; its full text (every parameter value and exit rule) is not in this repository and must be supplied or written and approved in SF-1 |

## 5. SF-1 plan (no trading)

| WP | Content | Acceptance |
| --- | --- | --- |
| SF1-1 | Strategy format (pydantic, YAML/JSON): instrument, timeframe, indicators {EMA, SMA, RSI, ATR, highest/lowest of N, z-score}, conditions (compare, cross, all/any), sides, exits (ATR stop, ATR take profit, time stop, opposite signal), sizing (risk fraction, capped by the risk configuration), sessions, cost profile reference. Canonical JSON → SHA256 = version id | Unknown keys refused; same content gives the same id; any change gives a new id |
| SF1-2 | Migration 0010: `strategies`, `strategy_versions` (immutable), `datasets`, `trials` (append-only; triggers refuse UPDATE/DELETE as for the config audit), `approvals` | Round trip on SQLite and PostgreSQL; a trial row cannot be edited or deleted |
| SF1-3 | Cost profile: aggregate `market_snapshots` spreads per instrument and UTC hour (median, p95) into a stored profile; snapshot retention (raw 90 days) | Profile reproducible from the raw rows; retention never deletes the profile |
| SF1-4 | Read-only API and a "Strategy Library" page (versions, trials, cost profiles) | No write route except registering a version (CONFIGURE, audited) |

## 6. SF-2 plan (no trading)

| WP | Content | Acceptance |
| --- | --- | --- |
| SF2-1 | XAUUSD M5 history export (as many years as the server holds), dataset register entry | Hash re-verifies; gaps and weekend handling reported |
| SF2-2 | Intraday engine (section 3.1), pure and deterministic | Hand-computed test vectors; same input gives the same trades bit for bit |
| SF2-3 | SF-XAU-M5-MOM-001 written in the format and approved before the first run | The version id is recorded before any result exists |
| SF2-4 | Protocol: in-sample / out-of-sample split and a hold-out declared before the first run; walk-forward; cost stress (spread × 1.5 and × 2); deflated Sharpe with the full trial count; benchmarks: seeded random entries with the same frequency and holding time, flat, the same rules on H1 | Every run is a trial row, failures included; the hold-out is used once |
| SF2-5 | Report and evidence package; compare view in the Library | The report states PASS / FAIL / INCONCLUSIVE per pre-declared gate |

## 7. Unchanged

F17.1 / F18-C1 PAPER logic and history, the risk engine, `BROKER_WRITES_LOCKED = True`, the
Binance engines and their ledgers, and TECHI Gold Bot (its own repository and phase gates).
SF-1 and SF-2 add no write path to any broker or exchange.
