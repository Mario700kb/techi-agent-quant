# Multi-terminal, multi-account, multi-strategy attribution

> **State 2026-12-19:** migration 0021 and both terminals are in production; ledger recording is off and the ledgers are empty. The text below is
> the design of 2026-12-01. Open work: [NEXT_ROADMAP_2026-12.md](../roadmap/NEXT_ROADMAP_2026-12.md).

Tracking: GitHub issue #25. Status: 2026-12-01 (v03.7.0-rc1 built 2026-12-02, not deployed). The attribution foundation is deployed (v03.6.0-rc1 / v03.6.1-rc1). **Migration 0021 (revision 2,
operator-accepted baseline) is implemented on development only** (MT-1, MT-2 writers, MT-3 API + dashboard); production
stays at schema 0020. No second MT5 terminal is installed; its architecture and the remaining operator decisions are in
[MT4_SECOND_TERMINAL.md](MT4_SECOND_TERMINAL.md).

## Implementation status (development, 2026-12-01)

- **MT-1 schema** (`0021_trading_terminals`): five tables plus nullable columns; seed `primary` only.
  - Guards: `trading_terminals_guard` and `terminal_account_bindings_guard` (PostgreSQL functions, SQLite RAISE
    triggers). A REAL terminal is never insertable; `role` and `environment` are immutable; `unbound_at` is set once.
  - Append-only: risk limits, orders, deals and snapshots.
  - FKs: `strategy_assignments.gateway_id`, plus `ea_trades` and `ea_assignments` terminal/account. The FK on
    `gateway_id` is checked first: the upgrade refuses on any gateway other than `primary`.
  - Downgrade refuses with data unless `MAQ_ALLOW_DROP_TERMINALS=<count>`.
  - dbroles: 31 probes.
- **MT-2 writers** (`maq_api.execution_ledger`):
  - `bind_account`: audited; DEMO only; one live account per terminal and one live terminal per account.
  - `record_position_snapshot`: needs a verified identity equal to the live binding (60 s freshness; unchanged
    snapshots throttled to one per 5 min).
  - `record_deal`: idempotent per ticket; a conflicting duplicate is refused.
  - `record_order_event`: idempotent `client_order_id` per state.
  - EA importer: fills `magic` only when the EA recorded an integer.
  - Nothing is wired to a broker or an execution path.
- **MT-3 read side:**
  - `GET /terminals` (DB registry plus code-declared terminals);
  - `GET /terminals/{terminal_id}`: binding history, assignments, positions with staleness, deals, performance by
    strategy from recorded deals, declared risk limits next to the current unchanged settings;
  - dashboard page `/terminals`. Missing data is shown as "not available: <reason>", never as zero.
- **Risk:** four separate measures: per-trade risk, aggregate open risk, account drawdown and portfolio exposure
  (lots and positions), scoped per account. `enforced` is false by construction (CHECK constraint). No 0.25 % check
  is applied anywhere, so AI Quant behavior is unchanged. EA limits stay in the EA risk block.
- **MT-5 (per-terminal monitoring):** `terminal_gateways`, `services.terminal_monitor` and
  `services.terminal_reconcile`.
  - One gateway configuration and one independent read-only monitor per terminal.
  - The heartbeat limit makes a silent terminal `stale`.
  - Identity fails closed (stale, mismatch, unavailable, REAL).
  - Permissions = global locks AND terminal.
  - Positions are attributed by magic; nothing is guessed.
  - Recording is opt-in and off by default.
  - Details: [MT4_SECOND_TERMINAL.md §3](MT4_SECOND_TERMINAL.md#3-mt-5-development-2026-12-01-implemented-with-isolated-development-gateways).
- **Verified:** SQLite and disposable PostgreSQL 18.7 (`--pull never`): upgrade, downgrade, protected rollback,
  concurrent bindings and deals, techi_app append-only, and SQLite trigger preservation.

## Requirement

The platform must later support:
- the existing AI Quant MT5 terminal and a dedicated EA scalping MT5 terminal;
- several broker accounts and brokers, and several strategies per account;
- separate DEMO and REAL environments.

Every trade must carry `terminal_id`, broker and account identity, `strategy_id`, `strategy_version`, the execution
source, the magic number where applicable, the environment and the portfolio identity.

## What already exists (reused, not duplicated)

| Concept | Existing identifier | Where |
|---|---|---|
| Terminal | `gateway_id` (default `primary`, since 0012) | `strategy_assignments`; the strategy router's `GATEWAY_ID` |
| Broker / account | `broker_accounts.id`, `server`, `login`, `account_kind` | 0007; the DB constraint allows only `demo` to be active |
| Strategy, version | `factory_strategy_versions` (`strategy_id`, `id` = content hash) | factory, `ea_assignments.strategy_version_id`, `ea_trades.version_id`, evidence `strategy_version` |
| Portfolio | `ea_portfolios.id` | `ea_assignments`, `ea_trades`, `ea_events`, `ea_status_snapshots` |
| Magic number | inside the EA's records (`ea_trades.raw`) | EA bridge, techi-ea/1 |
| Environment | `ea_environment` setting (`production` / `lab` / `test`), `account_kind`, the paper engine names | settings, `broker_accounts`, `signal_paper_trades.engine` |
| Market data origin | `market_snapshots.broker_server`, `account_kind`, `account_login_masked` | 0013 |

## Gaps

1. **No terminal registry.** `gateway_id` is a free string, and only `primary` exists.
2. **No account on any trade or ledger row.** This covers `ea_trades`, `signal_paper_trades`, `paper_orders` and
   `strategy_assignments`. The account is implicit (the one gateway login).
3. **The environment is not a column on trades.** It is derived from settings or engine names.
4. **The magic number is only inside `raw` JSON.** It is not queryable.
5. **The execution source is implicit in the table.**
6. **Sealed evidence carries no account,** by design. A native run happens on the operator's machine. It is not to
   be back-filled.

## Implemented now (backward compatible, no schema change)

`maq_api.attribution`:
- **Vocabulary:**
  - `Environment`: paper / demo / real / research / lab;
  - `ExecutionSource`: ai_signal_paper / strategy_router / ea / research_docker / research_native.
- **Terminal registry `TERMINALS`:**
  - `primary` = the AI Quant gateway, installed;
  - `ea-scalping` = declared only, `installed=False`.
- **`Attribution`:** a frozen dataclass. Unknown fields stay `None` and are listed in `missing`. An unknown terminal
  is refused, and REAL is refused, because REAL trading is prohibited.
- **Resolvers over existing rows:** research evidence, AI PAPER trades, strategy assignments, EA trades (the magic
  number only when the EA recorded it), broker accounts (masked login).

`GET /research/evidence/{id}` returns `attribution`. For sealed evidence the terminal and account stay unknown, and
nothing is inferred. Tests: `test_attribution.py`.

## Migration 0021 specification (revision 2; implemented on development 2026-12-01, not in production)

`0021_trading_terminals`, on 0020. It is **additive**, every new column is **nullable**, and no historical row is
rewritten. The only row it writes is the seed of the existing `primary` terminal.

### New tables

```sql
-- T1 terminal registry. Mutable only in label/installed/broker fields (guard); never deleted.
CREATE TABLE trading_terminals (
  id             varchar(32)  PRIMARY KEY CHECK (id ~ '^[a-z0-9][a-z0-9-]{1,31}$'),
  role           varchar(16)  NOT NULL CHECK (role IN ('ai_quant', 'ea_scalping')),
  label          varchar(64)  NOT NULL,
  broker_name    varchar(64),
  broker_server  varchar(128),
  environment    varchar(8)   NOT NULL CHECK (environment IN ('demo', 'lab')),   -- 'real' only by a later ADR
  service        varchar(64),                                                    -- compose service name, never a secret
  installed      boolean      NOT NULL DEFAULT false,
  created_at     timestamptz  NOT NULL
);
INSERT INTO trading_terminals (id, role, label, environment, service, installed, created_at)
VALUES ('primary', 'ai_quant', 'AI Quant MT5 gateway', 'demo', 'mt5', true, now());

-- T2 which account a terminal is bound to, over time. Append-only except one unbinding.
CREATE TABLE terminal_account_bindings (
  id             bigserial    PRIMARY KEY,
  terminal_id    varchar(32)  NOT NULL REFERENCES trading_terminals(id),
  account_id     varchar(64)  NOT NULL REFERENCES broker_accounts(id),
  bound_at       timestamptz  NOT NULL,
  unbound_at     timestamptz,
  reason         text         NOT NULL,
  recorded_by    varchar(64),
  audit_event_id integer,
  CHECK (unbound_at IS NULL OR unbound_at > bound_at)
);
CREATE UNIQUE INDEX uq_binding_live_terminal ON terminal_account_bindings (terminal_id) WHERE unbound_at IS NULL;
CREATE UNIQUE INDEX uq_binding_live_account  ON terminal_account_bindings (account_id)  WHERE unbound_at IS NULL;
-- one live account per terminal and one live terminal per account: no cross-account routing by construction

-- T3 account-level risk limits (append-only; the newest row with effective_from <= now applies)
CREATE TABLE account_risk_limits (
  id               bigserial     PRIMARY KEY,
  account_id       varchar(64)   NOT NULL REFERENCES broker_accounts(id),
  max_risk_per_trade numeric(7,6) NOT NULL CHECK (max_risk_per_trade > 0 AND max_risk_per_trade <= 0.0025),
  max_daily_loss   numeric(7,6)  NOT NULL CHECK (max_daily_loss > 0 AND max_daily_loss <= 0.05),
  max_open_lots    numeric(12,2) NOT NULL CHECK (max_open_lots > 0),
  max_positions    integer       NOT NULL CHECK (max_positions BETWEEN 1 AND 50),
  effective_from   timestamptz   NOT NULL,
  recorded_by      varchar(64),
  created_at       timestamptz   NOT NULL
);
CREATE INDEX ix_account_risk_limits_account ON account_risk_limits (account_id, effective_from DESC);

-- T4 account-specific orders and deals (append-only event ledgers; filled by MT-2 readers, never by AI code)
CREATE TABLE execution_orders (
  id                  bigserial    PRIMARY KEY,
  terminal_id         varchar(32)  NOT NULL REFERENCES trading_terminals(id),
  account_id          varchar(64)  NOT NULL REFERENCES broker_accounts(id),
  client_order_id     varchar(64)  NOT NULL,
  ticket              bigint,
  state               varchar(16)  NOT NULL CHECK (state IN ('requested','placed','filled','cancelled','rejected','expired')),
  symbol              varchar(32)  NOT NULL,
  side                varchar(4)   NOT NULL CHECK (side IN ('buy','sell')),
  volume              numeric(18,4) NOT NULL CHECK (volume > 0),
  price               numeric(18,6),
  magic               bigint,
  strategy_version_id varchar(64),
  execution_source    varchar(24)  NOT NULL CHECK (execution_source IN ('strategy_router','ea')),
  environment         varchar(8)   NOT NULL CHECK (environment IN ('demo','lab')),
  portfolio_id        varchar(64)  REFERENCES ea_portfolios(id),
  event_at            timestamptz  NOT NULL,
  raw                 jsonb        NOT NULL DEFAULT '{}',
  UNIQUE (terminal_id, account_id, client_order_id, state)
);
CREATE TABLE execution_deals (
  id                  bigserial    PRIMARY KEY,
  terminal_id         varchar(32)  NOT NULL REFERENCES trading_terminals(id),
  account_id          varchar(64)  NOT NULL REFERENCES broker_accounts(id),
  ticket              bigint       NOT NULL,
  order_ticket        bigint,
  position_id         varchar(64),
  symbol              varchar(32)  NOT NULL,
  side                varchar(4)   NOT NULL CHECK (side IN ('buy','sell')),
  entry               varchar(5)   NOT NULL CHECK (entry IN ('in','out','inout')),
  volume              numeric(18,4) NOT NULL CHECK (volume > 0),
  price               numeric(18,6) NOT NULL,
  profit              numeric(18,2) NOT NULL,
  commission          numeric(18,2) NOT NULL DEFAULT 0,
  swap                numeric(18,2) NOT NULL DEFAULT 0,
  magic               bigint,
  strategy_version_id varchar(64),
  execution_source    varchar(24)  CHECK (execution_source IN ('strategy_router','ea','manual')),
  environment         varchar(8)   NOT NULL CHECK (environment IN ('demo','lab')),
  portfolio_id        varchar(64)  REFERENCES ea_portfolios(id),
  time_utc            timestamptz  NOT NULL,
  recorded_at         timestamptz  NOT NULL,
  raw                 jsonb        NOT NULL DEFAULT '{}',
  UNIQUE (terminal_id, account_id, ticket)
);
CREATE INDEX ix_execution_deals_account_time  ON execution_deals (account_id, time_utc);
CREATE INDEX ix_execution_deals_strategy_time ON execution_deals (strategy_version_id, time_utc);
CREATE INDEX ix_execution_deals_magic         ON execution_deals (terminal_id, magic) WHERE magic IS NOT NULL;

-- T5 positions per account over time (append-only snapshots; exposure history)
CREATE TABLE account_position_snapshots (
  id           bigserial     PRIMARY KEY,
  terminal_id  varchar(32)   NOT NULL REFERENCES trading_terminals(id),
  account_id   varchar(64)   NOT NULL REFERENCES broker_accounts(id),
  observed_at  timestamptz   NOT NULL,
  balance      numeric(18,2),
  equity       numeric(18,2),
  margin       numeric(18,2),
  positions    jsonb         NOT NULL,          -- [{position_id, symbol, side, volume, magic, profit, swap, commission}]
  UNIQUE (terminal_id, account_id, observed_at)
);
CREATE INDEX ix_account_position_snapshots ON account_position_snapshots (account_id, observed_at DESC);
```

Append-only enforcement:
- **Triggers:** T3, T4 and T5 carry `<table>_append_only` / `<table>_no_truncate` (`techi_factory_append_only()`).
- **T2:** a guard refuses DELETE and any change except setting `unbound_at` once, from NULL.
- **T1:** a guard refuses DELETE and any change of `id`, `role`, `environment` and `created_at`.

### Columns on existing tables (all nullable, never back-filled)

```sql
ALTER TABLE broker_accounts      ADD COLUMN broker_company varchar(128);
ALTER TABLE ea_trades            ADD COLUMN terminal_id varchar(32) REFERENCES trading_terminals(id),
                                 ADD COLUMN account_id  varchar(64) REFERENCES broker_accounts(id),
                                 ADD COLUMN magic bigint,
                                 ADD COLUMN environment varchar(8) CHECK (environment IN ('demo','lab'));
ALTER TABLE ea_assignments       ADD COLUMN terminal_id varchar(32) REFERENCES trading_terminals(id),
                                 ADD COLUMN account_id  varchar(64) REFERENCES broker_accounts(id),
                                 ADD COLUMN magic bigint;
CREATE UNIQUE INDEX uq_ea_assignment_live_magic ON ea_assignments (terminal_id, magic)
  WHERE magic IS NOT NULL AND status = 'active';
ALTER TABLE signal_paper_trades  ADD COLUMN execution_source varchar(24),          -- NULL on history; new rows 'ai_signal_paper'
                                 ADD COLUMN strategy_version_id varchar(64);
ALTER TABLE strategy_assignments ADD CONSTRAINT fk_strategy_assignments_terminal
                                 FOREIGN KEY (gateway_id) REFERENCES trading_terminals(id);
```

### Existing-data compatibility

- **Validation first:** before the FK is added, the migration counts `strategy_assignments.gateway_id NOT IN
  ('primary')` and refuses if any exists (production: only `primary`).
- **Attribution stays unknown on history:** `ea_trades` (0 rows in production), `ea_assignments`, `signal_paper_trades`
  and history in general keep NULL attribution. Readers show it as unknown (`maq_api.attribution`), never inferred.
- **No account is bound by the migration:** binding the active DEMO account to `primary` is an MT-2 recorded act
  (audited), not a migration default.
- **No change to existing behavior:** no trigger on an existing table changes behavior, and the `ea_trades`
  append-only trigger stays.

### Permissions (`techi-dbroles`; no new privilege class)

- **Append-only tables:** T3, T4 and T5 are detected automatically, so `techi_app` gets SELECT and INSERT only.
- **`NO_DELETE_TABLES`** add T1 and T2. **`COLUMN_UPDATE_ONLY`** add
  `trading_terminals(label, installed, broker_name, broker_server, service)` and
  `terminal_account_bindings(unbound_at)`. **`OPTIONAL_TABLES`** add all five.
- **New optional verify probes:**
  - `execution_deals` INSERT ok, UPDATE / DELETE refused;
  - `terminal_account_bindings` DELETE refused, `account_id` change refused;
  - `trading_terminals` DELETE and `role` change refused.

  Expected total: 25 → 31.

### Rollback implications

- **Image:** v03.6.x images refuse schema 0021, so a rollback first runs `db downgrade --to 0020_research_evidence`.
- **Data guard:** the downgrade drops the five tables and the new columns. It refuses while any of them holds data
  beyond the `primary` seed, or any new column is non-NULL, unless
  `MAQ_ALLOW_DROP_TERMINALS=<counts>` is given (after an export).
- **Order:** deploy and observe 0021 first; start writing bindings, deals and snapshots (MT-2) only afterwards, so the
  first rollback window is empty.

### MT-1..MT-4 scope

| Step | Content | Needs |
|---|---|---|
| MT-1 | Migration 0021 as above; ORM models; `dbroles` lists and probes; downgrade guard; PostgreSQL 18.7 tests (seed only, refusals, unique live binding, FK validation) | 0021 approval |
| MT-2 | Writers: audited binding of the active DEMO account to `primary` from the MT5-account activation flow; gateway reader → `account_position_snapshots` and `execution_deals` (from the monitor's positions and deals, with magic); EA importer fills `terminal_id` / `account_id` / `magic` / `environment` only from techi-ea/1; `signal_paper_trades.execution_source` on new rows; `terminals.binding()` reads T2 | MT-1 |
| MT-3 | `GET /terminals` from T1/T2; account risk view (T3) and account deals/positions pages; central exposure from T5; the router uses `resolve_route` (explicit terminal, verified identity) when recording assignments; UI | MT-2 |
| MT-4 | Operator decisions and infrastructure, no code: a separate DEMO account for the EA terminal (M-09, OD-22); host capacity; the `ea-scalping` container and volume; per-terminal lock semantics; account risk values; an ADR. Installing the second terminal is a separate approval | operator |

The foundations already in development, without a migration: the `maq_api.attribution` vocabulary, the
`maq_api.terminals` binding, the fail-closed identity check, `resolve_route`, and `GET /terminals` with the dashboard
card. Their behavior stays the same when T1/T2 replace the code registry.

## Execution architecture (proposal; no change made)

- **One gateway per terminal.** The `gateway_id` / `terminal_id` names the container: `techi-mt5-1` = `primary`, a
  future `techi-mt5-ea` = `ea-scalping`. Each terminal has its own prefix volume and its own account binding.
- **Locks per terminal.** Broker writes, autonomous DEMO and REAL stay global locks first; a per-terminal lock can
  only tighten them.
- **The strategy router** assigns `(strategy_version, terminal)`. EA assignments name `(portfolio, terminal, magic)`.
  The ensemble (AI Quant) and the EA never share a magic number or a terminal.
- **Installing the EA terminal** needs:
  - an operator decision;
  - capacity on the host;
  - a separate DEMO account (A0 M-09, OD-22);
  - migration 0021.

The earlier MT-1..MT-4 scope is superseded by the table in the 0021 proposal (revision 2) above.
