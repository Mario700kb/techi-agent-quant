# SF-1 — Strategy format, version registry and spread profile

Date: 2026-11-23. Follows [SF-0](SF_0_AUDIT.md); operator decisions D-SF-1..8 accepted with the
recommendations on 2026-11-23 (D-SF-4: backtests on the Mac until the on-prem VM is enlarged to
16 vCPU / 32 GB / 500 GB, then in a CPU-limited worker container). SF-1 is **research records
only**: no backtest, no PAPER, no DEMO, no LIVE, no broker or exchange call.

## What exists after SF-1

| Part | Where | Notes |
| --- | --- | --- |
| Format `techi-strategy/1` | `maq_api/factory/spec.py` | Closed set: indicators `ema`, `sma`, `rsi`, `atr`, `highest`, `lowest` (source: a price field or another indicator, `exclude_current` for a window ending at t-1); conditions `gt`, `lt`, `ge`, `le`, `between` (with explicit `bounds`); operands: an id, a number or `factor x id`; exits (ATR stop, ATR target, bar limit, no trailing); risk (capped by `maq_core.config.limits.HARD_LIMITS`); execution (closed bars only, entry at the next executable price, BUY ask/bid, SELL bid/ask, SL first); costs (all four required); `optimisation: none`. Unknown keys, unknown references, cycles and a short side on `binance_spot` are refused |
| Version id | `StrategySpec.version_id()` | SHA-256 of the canonical JSON (sorted keys): same content, same id; any change, a new id |
| Conventions | `conventions[]` in the file | Every point the specification leaves open: question, options, proposal, the fields it affects. While one is `unresolved` the version has `blockers` and cannot be backtested. A decision is written into a **new** version |
| Official specification | `config/strategies/SF-XAU-M5-MOM-001.v0.1.yaml` | The operator's text of 2026-11-23, unchanged in substance; 18 open conventions C-01..C-18 |
| Registry | migration `0010`, tables `factory_strategy_versions`, `factory_datasets`, `factory_trials`, `factory_approvals`, `factory_cost_profiles` | All append-only (ORM listeners + database triggers; TRUNCATE refused on PostgreSQL). Same strategy id and version label with other content: refused (409). Datasets, trials and approvals are created in SF-2/SF-3 |
| Spread profile | `maq_api/factory/costs.py` | From `market_snapshots` (source `mt5-gateway`), last 28 days: a quote repeating the previous broker tick time counts once; per UTC hour n / median / p75 / p95 / max of ask - bid; `representative` only with ticks on all five weekdays. Stored profiles are content-addressed |
| API | `routes/factory.py` | GET `/factory/strategies`, `/factory/versions/{id}`, `/factory/cost-profile`, `/factory/cost-profiles` (READ); POST `/factory/versions` (register a **bundled file** by name only) and `/factory/cost-profiles` (CONFIGURE, CSRF, events `factory_version_registered`, `factory_cost_profile_stored`) |
| Dashboard | Intelligence → Strategy Factory (`pages/Factory.tsx`) | Versions and bundled files, rules as written, open decisions, spread per hour, saved profiles |

Differences from the SF-0 plan: no separate `strategies` table (the strategy id groups the
versions); snapshot retention is not implemented (≈ 35 MB/week; decided with the server upgrade).

## Open decisions on SF-XAU-M5-MOM-001 v0.1 (operator approval needed before SF-2)

| ID | Topic | Proposal in the file |
| --- | --- | --- |
| C-01 | EMA computation | Recursive, SMA seed, warm-up >= 10 x n bars |
| C-02 | RSI computation | Wilder (as MT5 iRSI) |
| C-03 | ATR computation | Simple average of 14 true ranges (as MT5 iATR) |
| C-04 | ATR filter window | 50 values t-49..t (includes the signal bar), strict > |
| C-05 | Breakout level | Highest high / lowest low of t-10..t-1 |
| C-06 | RSI band bounds | Inclusive |
| C-07 | Bar price basis | Bid bars, verified on the history export |
| C-08 | Entry price and time | Open of bar t+1 (+ spread for BUY, + slippage) |
| C-09 | SL/TP levels and triggers | From the entry fill, ATR14 of bar t; BUY on bid, SELL on ask |
| C-10 | Gaps through a level | Stop at the open, target at the target price |
| C-11 | Time limit | Open of bar entry + 12 |
| C-12 | Cooldown | After any exit, 3 closed bars after the exit bar |
| C-13 | Trading day | UTC day; entries counted; realised P&L after costs |
| C-14 | Opposite signal in a position | Ignored |
| C-15 | Position size | Risk includes the commission; floored; no trade below the minimum |
| C-16 | Sessions, rollover, weekend | No filter; costs from the hourly spread |
| C-17 | History gaps and warm-up | Records without filling; full warm-up |
| C-18 | Cost values | Measured spread; broker commission and swap; slippage 0 + stress |

Approving them (as proposed or changed) produces `SF-XAU-M5-MOM-001.v0.2.yaml` with every
convention `resolved`; only that version can enter SF-2.

## Version 0.2 (operator decisions, 2026-11-23)

`config/strategies/SF-XAU-M5-MOM-001.v0.2.yaml`: the same rules as v0.1, every convention
resolved. The operator accepted the proposals except:

| ID | Decision |
| --- | --- |
| C-01/02/03 | Formulas and initialisation fixed in the decision text (EMA SMA seed and 10 x n warm-up, Wilder RSI with its edge cases, ATR = simple mean of TR); equality with MT5 iMA/iRSI/iATR is **verified, not assumed** (evidence: MT5 values exported over the test window, tolerances 0.01 USD/oz, 0.1 RSI point, 0.01 USD/oz; an ATR difference is documented, never hidden) |
| C-08 | Without veto: open of t+1. With veto: the first executable quote after the answer, if it arrives within **120 s** of the close of t; later: no trade (`execution.veto`) |
| C-10 | A gap fills at the first real executable price after it (bar open; first tick with ticks), never at the theoretical level (`execution.gap_fill`) |
| C-13 | UTC day; daily loss = realised after costs **+ unrealised** of the open position; at -2 % only new entries are blocked, the open position keeps SL/TP/time (`risk.daily_loss_basis`, `risk.on_daily_loss`) |
| C-16 | Costs: the spread at the moment of the fill (stress: the hour's p95), not the hour's mean. Entry filter: no entry in the rollover hours (median spread > 2 x the overall median of the representative profile), in the last 30 min before the weekend close, or with the current spread above its hour's p95 (`filters`) |
| C-18 | Slippage scenarios 0 / 0.10 / 0.30 USD/oz per fill; 0 is a technical baseline only, performance is judged on the stress scenarios; commission and swap verified from the broker (`costs`) |

Operator CONDITIONAL GO (2026-11-23, before the first registration of v0.2, so v0.2 carries it):
tolerances EMA 0.01 USD/oz and RSI 0.1 approved; the MT5 historical spread is used only as an
approximate model, **point in time** (a bar's own spread; hourly statistics for the stress, the
rollover hours and the spread gate from the 28 days before each decision only), and every
result based on it is labelled `modeled_spread` (`costs.history_spread`, `history_label`,
`spread_statistics`). The format refuses a version that declares these rules without the
point-in-time source or without the label.

Deploy gate (verified before the deploy, 2026-11-23): migration 0010 and its rollback were
tested on SQLite and on PostgreSQL 18.7 (the production image, by digest): every existing table,
column, index, constraint and trigger is identical before and after 0010 and after the rollback,
existing rows survive the rollback, and the rollback drops only the five `factory_*` tables and
their records (`test_0010_changes_no_existing_table_and_its_rollback_keeps_existing_data`).

Six items still need **recorded evidence** before SF-2 may backtest (the version's `blockers`):
the MT5 comparison for EMA, RSI and ATR (C-01..03), the bid basis (C-07), the rollover hours
from a representative profile (C-16) and the broker's commission and swap (C-18). The format
gained optional fields for these decisions; the canonical JSON leaves absent (None) fields out,
so adding an optional field later never changes the id of a version that does not use it.

## Not changed

F17.1 / F18-C1 PAPER logic and history, the risk engine, `BROKER_WRITES_LOCKED = True`, the
Binance engines, TECHI Gold Bot. No write path to a broker or an exchange exists in SF-1.
