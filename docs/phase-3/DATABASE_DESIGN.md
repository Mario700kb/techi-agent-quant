# Phase 3 — Database Design and Migrations

> **Phase 3.1B update (2026-11-14, cloud-first; ADR-0014 accepted at the 3.1B closure, architecture only).** PostgreSQL becomes the authoritative cloud database. The SQLite → PostgreSQL move, the cutover, and cloud changes to migrations 0004–0009 (TOTP columns, `kek_provider`, re-runnable engine backfill, exact cost columns) are in [CLOUD_DATABASE_MIGRATION](CLOUD_DATABASE_MIGRATION.md) (D-37). The schema and rules below still apply.

- Status: **Phase 3.1 final review** (2026-11-14). **No migration has been written or applied.**
- Database: the dashboard DB managed by `packages/maq-api/src/maq_api/db/` (SQLAlchemy 2.0 +
  Alembic; SQLite default `logs/techi_dashboard.db`, PostgreSQL optional).
- Current head: **0003** (`0001_initial_dashboard_schema`, `0002_operator_analysis_and_agent_availability`,
  `0003_simulation_integrity_and_provenance`), all "additive only; frozen once applied".
- The hash-chained trading event log `logs/events.db` (`maq_engine.store`) is **not** changed.

---

## 1. Existing schema (13 tables, as read from `db/models.py`)

`agents`, `analysis_runs`, `agent_outputs`, `analysis_requests`, `fusion_decisions`,
`signals`, `risk_evaluations`, `paper_orders`, `paper_fills`, `paper_equity_points`,
`system_events`, `broker_status`, `market_snapshots`, `dashboard_settings`, plus
`alembic_version`.

Conventions kept: string uuid4-hex ids, `UtcDateTime` (naive datetimes refused), JSON →
`JSONB` on PostgreSQL, redaction before storing free-form JSON, `data_origin` on financial
records, and `simulated` as the authority for "not real AI". Migrations use
`batch_alter_table` (SQLite).

## 2. Migration plan

> **Amendment (D-48 / M0-D6, approved 2026-11-15; implemented in Phase 3.2a M5):** migration
> **0004 `operator_auth`** creates, in this order, `operators` → `operator_sessions` →
> `operator_recovery_codes` → `credentials` → `config_audit_events` (ADR-0015 §14). `credentials`
> and `config_audit_events` therefore **move from 0005 to 0004**; 0005 `config_center` (3.3) keeps
> `trading_engines`, `trading_connections`, `ai_accounts`, `ai_account_tests`. There is **no**
> `operators → credentials` FK and no `totp_secret_ref`/`totp_credential_id` column: the TOTP
> secret is the active `credentials` row (`owner_type='operator'`, `kind='totp_secret'`, partial
> unique index on active owner/kind). Implemented columns: see
> `packages/maq-api/src/maq_api/db/migrations/versions/0004_operator_auth.py`.


| Rev | Subphase | Content | Data changes |
|---|---|---|---|
| **0004** `operator_auth` | 3.2 | `operators`, `operator_sessions` | none |
| **0005** `config_center` | 3.2 | `trading_engines` (seeded), `trading_connections`, `credentials`, `ai_accounts`, `ai_account_tests`, `config_audit_events` | seed `trading_engines`; seed `ai_accounts` from config (disabled where the config disables them) |
| **0006** `engine_provenance` | 3.2 | add nullable `engine_id`, `engine_evidence` (`String(24)`) and `connection_id` to `analysis_runs`, `analysis_requests`, `signals`, `market_snapshots`, `broker_status`; `ai_account_id` to `agent_outputs`; `ai_account_ids` (JSON) to `analysis_requests` | **evidence-based** backfill (§2.1): `engine_id = 'mt5'` only where stored provenance proves an MT5 source; otherwise `NULL` with the reason in `engine_evidence`; `connection_id` stays NULL ("pre-Phase-3, env-managed") |
| **0007** `market_data` | 3.3 | `instruments`, `market_candles`, `provider_status` | none |
| **0008** `spot_paper` | 3.4 | `spot_paper_portfolios`, `spot_paper_settings` (append-only versions), `spot_paper_orders`, `spot_paper_fills`, `spot_paper_positions`, `spot_paper_ledger`, `spot_paper_equity_points` | none |
| **0009** `analysis_dual_engine` | 3.5 | `analysis_runs.paper_order_id` (nullable FK), indexes `(engine_id, started_at)`, `(engine_id, instrument, started_at)`; rewrite `provenance.consensus_basis` for **new** rows only (old values stay, D-12) | none |

Engine/connection columns are added in 0006 (3.2) rather than with the Binance work, so that
every run recorded from 3.2 onwards already carries `engine_id`, and the 3.5 change only adds
behaviour.

### 2.1 Engine backfill for existing rows (0006): evidence only

Existing history is **not** uniformly MT5. `maq_api/services/ingest.py:176-206` and migration 0003
show at least these sources: engine cycle files (`source = cycle_file`, origin from the
recorded account kind, which may be `unknown`), fixtures (`source = fixture` / origin
`fixture`), operator research on the gateway (`data_source = 'mt5-gateway'`), and offline
simulations on synthetic bars (`data_source = 'synthetic'`, with no market at all). Rows
before 0003 have `data_source = 'simulated'`. The migration therefore assigns an engine only
from evidence:

| Table | Condition (evaluated in this order) | `engine_id` | `engine_evidence` |
|---|---|---|---|
| `analysis_runs` | `source = 'fixture'` or `data_origin = 'fixture'` | `NULL` | `fixture` |
| | `data_source IN ('synthetic', 'simulated')` | `NULL` | `synthetic_no_market` |
| | `data_source = 'mt5-gateway'` (operator runs on the gateway) | `mt5` | `inferred_mt5_gateway` |
| | `source = 'cycle_file'` and `data_origin IN ('demo', 'real', 'contest')` (an account type reported by an MT5 terminal) | `mt5` | `inferred_mt5_account` |
| | anything else (e.g. `data_origin = 'unknown'`, `NULL` data_source on old cycle files) | `NULL` | `unrecorded` |
| `signals` | copied from its run | run's | run's |
| `analysis_requests` | copied from the linked run; without a run: `data_source = 'mt5-gateway'` → `mt5`, else `NULL` | as derived | as derived |
| `market_snapshots` | `source = 'mt5-gateway'` → `mt5`; `fixture` → `NULL` | | `inferred_mt5_gateway` / `fixture` |
| `broker_status` | `venue = 'mt5-gateway'` → `mt5`; else `NULL` | | `inferred_mt5_gateway` / `unrecorded` |
| rows written from 3.2 on | the writer sets the engine | engine | `recorded` |

Legacy `paper_orders` / `paper_fills` / `paper_equity_points` get no engine column. Only the
legacy MT5 paper trader (`validation/paper_trader.py` via `maq_api/services/paper.py`) writes them,
so they are MT5-scoped by construction and stay untouched.

**Reading rules.** Unfiltered views and provider statistics behave exactly as today (they do
not look at `engine_id`). An engine filter (`engine_id = 'mt5'`) returns only proven rows. A
separate "engine not recorded" filter shows the `NULL` rows. Nothing re-labels them silently.

**Before writing 0006, run a read-only census** on a backup of the Windows dashboard DB, so
the rules cover every combination that actually occurs:
```sql
-- sqlite3 "file:<path>/techi_dashboard.db?mode=ro" (or an immutable copy)
SELECT version_num FROM alembic_version;
SELECT source, data_origin, COALESCE(data_source, 'NULL') AS data_source,
       COALESCE(mode, 'NULL') AS mode, simulated, COUNT(*) AS n
  FROM analysis_runs GROUP BY 1, 2, 3, 4, 5 ORDER BY n DESC;
SELECT source, data_origin, COUNT(*) FROM market_snapshots GROUP BY 1, 2;
SELECT venue, COUNT(*) FROM broker_status GROUP BY 1;
```
Any combination not in the table above becomes `unrecorded` until the operator decides
otherwise. (The Mac copy in `logs/` is still at revision 0001 and holds no analysis runs, so it
cannot stand in for the Windows DB.)

**Rules for every migration:** additive only (new tables, nullable columns or columns with a
server default, new indexes); no column drop or rename of existing tables; no data deletion;
`downgrade()` drops only what that revision created; and a round-trip test (upgrade → downgrade
→ upgrade) on SQLite and, when `MAQ_TEST_POSTGRES_URL` is set, on PostgreSQL. This extends the
existing `test_api_database.py`.

## 3. New tables

Types: `str64` = `String(64)`, `ts` = `UtcDateTime`, `json` = JSON/JSONB, `dec` =
`Numeric(38, 18)` (crypto quantities and prices; never `Float`).

### 3.1 `operators`, `operator_sessions` (0004)

```
operators: id str64 PK, username String(64) UNIQUE (case-folded), password_hash Text,
           role String(16) default 'admin' CHECK in ('admin')   -- Phase 3: one role; a later
                                                               -- additive migration widens it
           disabled bool default false,
           failed_logins int default 0, locked_until ts NULL, password_changed_at ts,
           created_at ts, updated_at ts, totp_secret_ref str64 NULL (future)
operator_sessions: id str64 PK, operator_id FK operators ON DELETE CASCADE,
           token_hash String(64) UNIQUE, csrf_secret_hash String(64), created_at ts,
           last_seen_at ts, expires_at ts, absolute_expires_at ts, reauth_at ts NULL,
           ip String(64), user_agent String(255), revoked_at ts NULL
           INDEX (operator_id), INDEX (expires_at)
```

`csrf_secret_hash`: the CSRF token is derived as `HMAC(session_token, "csrf")`, so only the
hash needs storing, for audit linkage. Expired sessions are purged by the existing retention
job pattern.

### 3.2 `trading_engines`, `trading_connections` (0005)

```
trading_engines: id String(32) PK  -- 'mt5' | 'binance_spot'
                 display_name, market_kind ('cfd_fx' | 'crypto_spot'), live_orders_supported bool
                 (seeded FALSE for both; informational only, the lock is in code)
trading_connections: id str64 PK, engine_id FK trading_engines, name String(64),
                 provider String(32) ('mt5-gateway' | 'binance'), environment String(32)
                 ('demo' | 'production_public' | 'production_account' | 'testnet'),
                 enabled bool default false, read_only bool default true CHECK (read_only = true),
                 settings json (validated per provider: URL, timeouts, instruments, symbol map, ...),
                 gateway_token_credential_id FK credentials NULL,
                 api_key_credential_id FK credentials NULL, api_secret_credential_id FK credentials NULL,
                 permission_report json NULL, status String(16), status_detail String(255),
                 last_success_at ts, last_error Text, last_checked_at ts,
                 paper_portfolio_id str64 NULL (FK added in 0008),
                 version int default 1, created_at, updated_at, updated_by FK operators,
                 deleted_at ts NULL
                 UNIQUE (engine_id, name)
```

`CHECK (read_only = true)` makes a writable connection unrepresentable in Phase 3.

### 3.3 `credentials` (0005)

```
credentials: id str64 PK, kind String(32) ('mt5_gateway_token' | 'binance_api_key' |
             'binance_api_secret' | 'binance_ed25519_private_key' | 'ai_api_key' | ...),
             owner_type String(32) ('trading_connection' | 'ai_account'), owner_id str64,
             key_version int, nonce LargeBinary(12), ciphertext LargeBinary,
             display_hint String(16) NULL, fingerprint String(16),
             created_at ts, created_by FK operators, rotated_at ts NULL, last_used_at ts NULL,
             deleted_at ts NULL
             INDEX (owner_type, owner_id)
```

There is no plaintext column, so a plaintext fallback cannot exist. The API never serialises
`nonce` or `ciphertext`. A test asserts that no response schema contains them.

### 3.4 `ai_accounts`, `ai_account_tests` (0005)

```
ai_accounts: id str64 PK, agent_id FK agents.id (provider-level: gpt | claude | gemini | deepseek),
             name String(64) UNIQUE, auth_method ('cli_subscription' | 'api_key'),
             billing_mode ('subscription' | 'api_metered'), enabled bool default false,
             default_model String(64), allowed_models json, timeout_seconds int,
             max_concurrency int default 1, daily_call_limit int NULL,
             monthly_token_limit int NULL, monthly_cost_budget_usd Numeric(12,4) NULL,
             credential_id FK credentials NULL, credential_source String(64) NULL
             ('environment:NVIDIA_API_KEY' for the migrated DeepSeek account),
             cli_profile String(255) NULL, capabilities json, readiness json,
             status, status_detail, last_success_at, last_error, last_checked_at,
             version, created_at, updated_at, updated_by, deleted_at
ai_account_tests: id str64 PK, ai_account_id FK, kind ('probe' | 'inference'),
             state (awaiting_confirmation → running → ok | failed | expired | interrupted),
             confirmation_hash String(64) NULL, confirmation_expires_at ts NULL,
             model String(64), latency_ms Float, tokens_in int, tokens_out int,
             cost_usd Numeric(12,6) NULL, error Text, result json, created_by, created_at, finished_at
```

Usage history per account is derived from `agent_outputs` (`ai_account_id`, real runs only)
plus `ai_account_tests`. It is not duplicated.

### 3.5 `instruments`, `market_candles`, `provider_status` (0007)

```
instruments: id str64 PK, engine_id, connection_id FK, symbol String(32), broker_symbol String(32),
             asset_class String(16), base_asset String(16), quote_asset String(16),
             status String(16), filters json, metadata_fetched_at ts
             UNIQUE (connection_id, symbol)
market_candles: id Integer PK autoincrement, connection_id FK, symbol String(32),
             timeframe String(8), open_time ts, close_time ts,
             open dec, high dec, low dec, close dec, volume dec, quote_volume dec NULL, trades int NULL,
             source String(8) ('rest' | 'ws'), received_at ts
             UNIQUE (connection_id, symbol, timeframe, open_time)
             INDEX (connection_id, symbol, timeframe, open_time DESC)
provider_status: id Integer PK, ts, connection_id FK, component ('rest' | 'ws' | 'account' | 'clock'),
             state String(16), detail Text, latency_ms Float, rate_limit json NULL
```

`market_candles` holds **closed** candles only. The forming candle is kept in memory and
served live. Retention is configurable (default 90 days of M15 ≈ 8,640 rows per symbol).
Existing `market_snapshots` (MT5 quotes) keeps working. Binance quotes are also written there
(with `engine_id` and `connection_id`), so the existing history endpoint serves both engines.

### 3.6 `config_audit_events` (0005)

```
config_audit_events: id Integer PK, ts, actor_operator_id FK NULL ('system' when NULL),
             actor_ip String(64), action String(48) (e.g. credential.created, connection.enabled,
             auth.login_failed), target_type String(32), target_id str64 NULL,
             summary String(255), details json (redacted; never secret values),
             prev_hash String(64), hash String(64) UNIQUE
             INDEX (ts), INDEX (target_type, target_id, ts), INDEX (action, ts)
```

Append-only: the ORM model has no update path, and a SQLAlchemy `before_update` /
`before_delete` listener raises. Retention pruning is **disabled** for this table (unlike
`system_events`). If size ever matters, archive with a signed checkpoint row rather than
deleting.

### 3.7 Spot paper tables (0008)

```
spot_paper_portfolios: id str64 PK, connection_id FK trading_connections, name,
             quote_asset String(8) default 'USDT',
             current_settings_version int, epoch int default 1, epoch_started_at ts,
             breaker_tripped_at ts NULL, breaker_reason String(64) NULL,
             version int, created_at, updated_at
spot_paper_settings: portfolio_id FK, settings_version int, PK (portfolio_id, settings_version),
             initial_capital dec default 10000, fee_rate dec default 0.001,
             slippage_bps dec default 5, instruments json default ["BTCUSDT","ETHUSDT"],
             timeframe String(8) default 'M15', limits json (validated ≤ hard caps),
             auto_paper_from_analysis bool default false,
             created_at ts, created_by FK operators, audit_event_id FK config_audit_events
             -- append-only (no UPDATE/DELETE listener); a change = a new version
spot_paper_orders: id str64 PK, portfolio_id FK, epoch int, settings_version int,
             client_order_id String(64) UNIQUE,
             analysis_run_id str64 NULL UNIQUE (one paper order per run),
             symbol, side ('BUY' | 'SELL'), type ('MARKET'), requested_quote_amount dec NULL,
             requested_quantity dec NULL, status ('accepted' | 'filled' | 'rejected'),
             reject_reason String(48) NULL, risk_checks json, created_by ('operator:<id>' | 'analysis'),
             created_at ts
spot_paper_fills: id str64 PK, order_id FK, price dec, quantity dec, quote_amount dec,
             fee_rate dec, fee_amount dec, fee_asset String(8), slippage_bps dec,
             quote_bid dec, quote_ask dec, quote_time ts, quote_source String(16),
             filled_at ts
spot_paper_positions: portfolio_id FK, asset String(16), quantity dec, avg_cost dec,
             realized_pnl dec, updated_at ts      PK (portfolio_id, asset)
spot_paper_ledger: id Integer PK, portfolio_id FK, ts, kind ('deposit' | 'fill' | 'fee' | 'reset'),
             asset, delta dec, balance_after dec, ref_id str64, prev_hash, hash
spot_paper_equity_points: id Integer PK, portfolio_id FK, ts, cash dec, positions_value dec,
             equity dec, peak_equity dec, drawdown dec, valuation_state ('fresh' | 'stale'),
             UNIQUE (portfolio_id, ts)
```

All paper rows are implicitly `data_origin = paper`, and views and responses label them so.
`spot_paper_ledger` is hash-chained like the audit table, so a replay of the ledger must
reproduce `spot_paper_positions` and cash exactly (TEST_MATRIX T-PAPER-09). A "reset" never
deletes rows: it writes a `reset` ledger entry, increments `epoch`, and deposits the
current settings' `initial_capital`.

**Non-retroactive parameters (Q4).** Settings are versioned and append-only. An order stores
the `settings_version` it was created under, and a fill stores the `fee_rate` and
`slippage_bps` actually applied. So a fee or slippage change affects only later orders, and
P&L for past fills is never recalculated. A new `initial_capital` affects only the next
epoch. Margin, leverage and short selling have no columns: they cannot be configured.

## 4. Compatibility

### 4.1 Existing readers

- Every new column on an existing table is nullable or has a default, so old code and old
  rows keep working. `engine_id` is backfilled only from evidence (§2.1). `engine_id = 'mt5'`
  returns proven MT5 history, and rows without proof stay visible under "engine not
  recorded" and in every unfiltered view.
- Statistics (`maq_api/services/agents.py::_REAL`) keep `simulated = false`. They gain an optional
  engine filter, with no change to existing numbers.
- The dashboard fixtures (`dashboard/src/test/fixtures/*.json`, regenerated with
  `UPDATE_DASHBOARD_FIXTURES=1`) get the new nullable fields.

### 4.2 Env-managed MT5 link (no regression)

If `MAQ_GATEWAY_URL` and `MAQ_GATEWAY_TOKEN` are set and no DB MT5 connection is enabled, the
engine registry builds the MT5 engine from `ApiSettings` exactly as today. Runs get
`engine_id = 'mt5'` and `connection_id = NULL`, and provenance says
`"connection": "environment"`. After `import-environment`, the DB row is used and runs carry
its id.

## 5. Rollback

| Situation | Procedure |
|---|---|
| Before upgrading | stop the API; copy `logs/techi_dashboard.db` (plus `-wal`/`-shm`) or `pg_dump`; note `uv run maq-api db current` (existing command, `maq_api/cli.py:27`) |
| Code rollback, schema kept | safe: the old code ignores new tables and nullable columns. Exception: rows with `engine_id = 'binance_spot'` appear in old views as MT5-like runs. Mitigation: `git checkout <prev>` only together with a DB downgrade below 0009, or accept the mixed view |
| Schema rollback | `uv run maq-api db downgrade <rev> --i-have-a-backup`. The existing `db` command offers only `upgrade` / `current`; `downgrade` is new in 3.2 and refuses without the flag. There is no `alembic.ini`; the CLI builds the Alembic config the same way `Database.upgrade()` does |
| Data-bearing downgrade (0008 / 0005) | dropping `spot_paper_*` / `credentials` loses paper history / encrypted secrets. The CLI exports them first (`maq-api db export --tables ...`, redacted for secrets except ciphertext) |
| Restore | stop the API, replace the DB file / `pg_restore`, start the API with `MAQ_API_AUTO_MIGRATE=0`, check `maq-api db current`, then start normally |

Production data is never deleted by a migration. Downgrades are operator actions with a
backup.
