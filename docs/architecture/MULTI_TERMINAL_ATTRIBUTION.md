# Multi-terminal, multi-account, multi-strategy attribution

Status: review done 2026-12-01; the foundation is deployed in v03.6.0-rc1 (2026-12-01). A code-level foundation is implemented (`maq_api.attribution`, no migration). The
persistent part is the **migration 0021 proposal** below: **not implemented, awaiting operator approval.** No second
MT5 terminal is installed or activated.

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

## Proposal: migration 0021 (exact; NOT implemented)

```sql
-- 1. terminal registry (gateway_id values become foreign keys later; 'primary' is seeded as the existing gateway)
CREATE TABLE trading_terminals (
  id            varchar(32) PRIMARY KEY,                     -- 'primary', 'ea-scalping', ...
  role          varchar(16) NOT NULL CHECK (role IN ('ai_quant', 'ea_scalping')),
  label         varchar(64) NOT NULL,
  broker_server varchar(128),
  environment   varchar(8)  NOT NULL CHECK (environment IN ('demo', 'lab')),   -- 'real' only by a later ADR
  installed     boolean     NOT NULL DEFAULT false,
  created_at    timestamptz NOT NULL
);
INSERT INTO trading_terminals VALUES ('primary', 'ai_quant', 'AI Quant MT5 gateway', NULL, 'demo', true, now());

-- 2. which account a terminal is logged in to, over time (append-only; no credential, only the account row)
CREATE TABLE terminal_account_bindings (
  id          serial PRIMARY KEY,
  terminal_id varchar(32) NOT NULL REFERENCES trading_terminals(id),
  account_id  varchar(64) NOT NULL REFERENCES broker_accounts(id),
  bound_at    timestamptz NOT NULL,
  unbound_at  timestamptz,
  recorded_by varchar(64)
);  -- trigger terminal_account_bindings_append_only (unbound_at set once, by a guard as in 0017a)

-- 3. nullable attribution columns on the execution ledgers (historical rows stay NULL = unknown; never back-filled)
ALTER TABLE ea_trades           ADD COLUMN terminal_id varchar(32) REFERENCES trading_terminals(id),
                                ADD COLUMN account_id  varchar(64) REFERENCES broker_accounts(id),
                                ADD COLUMN magic       bigint,
                                ADD COLUMN environment varchar(8);
ALTER TABLE ea_assignments      ADD COLUMN terminal_id varchar(32) REFERENCES trading_terminals(id),
                                ADD COLUMN account_id  varchar(64) REFERENCES broker_accounts(id),
                                ADD COLUMN magic       bigint;
ALTER TABLE signal_paper_trades ADD COLUMN execution_source varchar(24) NOT NULL DEFAULT 'ai_signal_paper',
                                ADD COLUMN strategy_version_id varchar(64);
ALTER TABLE strategy_assignments ADD CONSTRAINT fk_strategy_assignments_terminal
                                FOREIGN KEY (gateway_id) REFERENCES trading_terminals(id);
CREATE UNIQUE INDEX uq_ea_assignments_terminal_magic ON ea_assignments (terminal_id, magic)
  WHERE magic IS NOT NULL AND status = 'active';             -- one live magic per terminal
```

**Rules:**
- **Additive and nullable.** No historical row is rewritten. The importer fills the new columns only from what a
  source records; a value that is not recorded stays NULL.
- **`techi-dbroles`:** `terminal_account_bindings` gets `<table>_append_only`, so the role gets SELECT/INSERT only.
  The other new columns follow the existing grants. No new privilege.
- **REAL:** the CHECK keeps a terminal's environment to `demo` / `lab`. REAL needs its own ADR and operator
  decision.
- **Sealed evidence stays unchanged.** A future native package may declare the terminal role it was built for (spec
  field, package revision 3). The account is never part of a package.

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

## Next implementation scope (prepared 2026-12-01; starts only after the 0021 approval)

**MT-1: schema and models** (development):
- migration `0021_trading_terminals` exactly as above: `trading_terminals` seeded with `primary`,
  `terminal_account_bindings` (append-only guard), and nullable attribution columns on `ea_trades`, `ea_assignments`
  and `signal_paper_trades`;
- the FK from `strategy_assignments.gateway_id`, and the partial unique index of the live magic number per terminal;
- the ORM models;
- `techi-dbroles`: append-only detection, plus an optional probe for the bindings table;
- downgrade guarded while rows exist.

**MT-2: attribution writers:**
- the EA importer fills `terminal_id`, `account_id`, `magic` and `environment` only from what the EA reports
  (techi-ea/1), plus the terminal binding valid at the trade time;
- `signal_paper_trades` records its execution source;
- `maq_api.attribution` resolvers read the new columns;
- unknown values stay NULL.

**MT-3: read API and UI:**
- `GET /terminals` (registry and bindings, masked login);
- attribution columns in the trade, EA and evidence views;
- the Research and Control pages show the terminal and account where they are known.

**MT-4, not code: operator decisions before a second terminal:**
- a separate DEMO account (M-09, OD-22);
- host capacity;
- the EA terminal's container and volume;
- per-terminal lock semantics;
- an ADR. Installing the `ea-scalping` terminal is a separate approval.

**Acceptance (MT-1 to MT-3):**
- 0021 inserts only the `primary` row and changes no existing row, verified on PostgreSQL 18.7;
- RC rollback guarded;
- `dbroles` verify passes, including the new probe;
- historical rows stay NULL;
- REAL is refused by CHECK;
- no lock or execution path changes.

**Effort:** about 2–3 days of development plus a consolidated release.
