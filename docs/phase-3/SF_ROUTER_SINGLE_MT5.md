# P4: Single-MT5 Strategy Router (records only)

ADR-0020 (**Accepted** 2026-11-25, record only). Shipped in v03.4.6 (`techi/sf2c`), migration head **0012**. Nothing here sends an
order, opens PAPER, logs a terminal in or calls the gateway. Everything defaults to `disabled`, and while
the execution locks of `maq_core.safety` hold, `disabled` is the only mode that can be recorded.

## 1. What the router is

The record of which registered strategy version is assigned to the installation's single MT5 gateway
(`primary`), in which mode, with the validation that would have to pass and the audit trail of every
request. It is not a scheduler or an executor: no code reads `strategy_assignments` to trade.

| Mode | Meaning (future) | Own lock | Today |
|---|---|---|---|
| `disabled` | the version is not run | none | always recordable |
| `paper_shadow` | shadow PAPER of the version's signals | `PAPER_SHADOW_ENABLED` (`services/strategy_router.py`, `False`) | refused |
| `demo_manual` | operator tickets on DEMO | `MANUAL_DEMO_WRITES_ENABLED` (`maq_core.safety`, `False`) | refused |
| `demo_auto` | automated DEMO | `AUTO_DEMO_WRITES_ENABLED` (`maq_core.safety`, `False`) | refused |

Every non-disabled mode also needs the master lock `BROKER_WRITES_LOCKED` lifted (`True` today).
`PAPER_SHADOW_ENABLED` is a code constant like the safety locks: lifting it is a reviewed code change,
and no code exists that would run a shadow.

## 2. Records (migration 0012)

`strategy_assignments` (append-only: ORM listener + triggers refusing UPDATE/DELETE, and TRUNCATE on
PostgreSQL through the 0010 function `techi_factory_append_only()`):

| Column | |
|---|---|
| `id` | integer, primary key |
| `strategy_version_id` | FK `factory_strategy_versions.id` |
| `gateway_id` | `primary` (server default) |
| `mode` | check constraint: `disabled`, `paper_shadow`, `demo_manual`, `demo_auto` |
| `requested_by` | operator id (no FK: a `SET NULL` would rewrite append-only rows) |
| `reason` | the operator's reason (3-500 characters) |
| `created_at` | UTC |
| `details` | previous mode, qualified, compatibility state, gateway server, the locks at the time |

Index `ix_strategy_assignments_version_gateway (strategy_version_id, gateway_id, id)`. The current
assignment of a version is its latest row; a version without a row is `disabled` (shown as
"never assigned").

**Audit.** The existing hash-chained `config_audit_events` (via `security.audit.append`) is reused:

- accepted: a `strategy_assignments` row **and** `router.assignment_recorded` (target
  `strategy_version` / version id, `details.refused = false`, `assignment_id`);
- refused: only `router.assignment_refused` (severity `warning`, `details.refused = true`,
  `details.reasons` = the reason codes, `details.messages`, the requested mode, the locks).

A refusal is never an assignment row, so "latest row = current assignment" stays true.

**Idempotency.** A request whose outcome repeats the latest one writes nothing: the same mode as the
version's current assignment (200, `created: false`), or the same mode with the same reason codes as the
version's latest router audit event when that was a refusal (409, `created: false`). A new reason text
alone does not create a new event.

Downgrade `0012 -> 0011` drops the table and its rows (data-bearing; back up first). The audit events
remain. Existing tables are unchanged (roundtrip test).

## 3. Validation

`request_assignment` collects **every** reason and refuses with all of them:

| Code | When |
|---|---|
| `phase_lock` | `maq_core.safety.BROKER_WRITES_LOCKED` is `True` (read at call time) |
| `mode_locked` | the mode's own lock is off (table above) |
| `kill_switch` | the global kill switch is engaged (an unreadable file counts as engaged) |
| `not_qualified` | any qualification check is not `pass` |
| `broker_incompatible` | any compatibility check is not `pass` (`fail` or `unknown`) |

`disabled` skips all of them (it enables nothing), including under the kill switch.

**Qualification** (every check must pass):

1. *Backtest PASS recorded*: a `factory_trials` row of kind `backtest` with verdict `PASS` for the
   version.
2. *Hold-out evaluated and passed*: **not available** (a backtest trial never contains the hold-out;
   a hold-out run needs a separate operator approval and no record type exists) -> unmet.
3. *Forward PAPER: 8 weeks and 100 trades (D-E2)*: **not available** (the PAPER ledgers hold AI-signal
   trades, not strategy versions) -> unmet.

**Broker compatibility** (IC-2a: evidence of one broker server is never counted for another):

1. *MT5 strategy*: `engine = agent_quant_mt5`.
2. *Gateway DEMO account known*: the server the terminal is logged into (cached monitor snapshot) or,
   without one, the active DEMO `broker_accounts` row. Both known and different -> fail.
3. *Evidence of the gateway's server*: the gateway server is in `evidence.status(version).ready_servers`.
4. *Backtest PASS on the gateway's server*.
5. *Instrument served by the gateway*: the version's instrument is monitored and its broker symbol
   resolved (`unknown` until resolved).
6. *Contract matches the evidence*: `contract_size`, `digits`, `volume_min`, `volume_step` of the
   export's `symbol_spec` against the gateway's live spec, only when both exist (else `unknown`).

**Today** (`SF-XAU-M5-MOM-001` v0.3.1): evidence ready on `ICMarketsSC-Demo`, gateway account on
`MetaQuotes-Demo` -> check 3 fails with `INCOMPATIBLE: the evidence is from ICMarketsSC-Demo; the gateway
account is on MetaQuotes-Demo ...`; the only backtest is a FAIL; hold-out and forward PAPER unmet. Every
non-disabled request answers `phase_lock, mode_locked, not_qualified, broker_incompatible`.

## 4. API

| Route | Permission | Notes |
|---|---|---|
| `GET /api/v1/router` | READ | no side effect; gateway (server, connection, source; never a login or credential), locks (+ `activation_available`, `activation_blocked_reason` = "Execution locks are enabled"), per version: assignment, qualification, compatibility, `blocked` codes per mode; history (20), recent refusals (10); `reauth_expires_at` |
| `POST /api/v1/router/assignments` | CONFIGURE | in `ALLOWED_WRITE_ROUTES`; Origin + `X-CSRF-Token`; admin reauth (password + TOTP, or the 5-minute window). Body `{version_id, mode, reason, password?, code?}` (extra keys refused). 201 recorded, 200 unchanged, 409 refused (`reasons: [{code, message}]`), 404 unknown version, 403 `reauth_required` |

The public route list stays exactly four. The gateway view is read from `ctx.monitor.snapshot` (memory);
the router module imports no broker, no `httpx` and never calls `require_broker_write` (tested).

## 5. Dashboard

`/router` ("Strategy Router", Infrastructure, next to MT5): gateway card (server, connection, execution
locks), strategies table (assignment, qualification n/3, broker compatibility), per version the two
checklists and a form that records a DISABLED assignment with a reason, and the audit trail. The
PAPER shadow / DEMO manual / DEMO automatic buttons are visible and **always disabled**; their title is
"Execution locks are enabled" while `BROKER_WRITES_LOCKED` is `True`. `routerApi` has `status()` and
`recordDisabled()` only.

The page is tested against `dashboard/src/test/fixtures/router.json`, captured from the API by
`test_strategy_router.py::test_the_dashboard_router_fixture_matches_the_api`
(`UPDATE_DASHBOARD_FIXTURES=1` regenerates it). The general `empty`/`loaded` contract fixtures are not
changed.

## 6. Tests

- `packages/maq-api/tests/test_strategy_router.py`: default disabled; refusals with all reasons for each
  mode, audited, idempotent; kill switch as an extra reason; a qualified (monkeypatched hold-out / forward
  PAPER) and compatible version refused by `phase_lock` + `mode_locked`; under `unlocked_boundary` the
  router lock, qualification and compatibility still refuse; no broker is constructed, polled or asked
  for a write; append-only (ORM + SQLite triggers); reauth, CSRF, anonymous; route classification; the
  dashboard fixture shape; IC vs MetaQuotes incompatibility; no login in the status.
- `test_migrations_roundtrip.py::test_0012_...`: schema unchanged, append-only, server default, check
  constraint, rollback keeps factory rows (PostgreSQL part runs with `MAQ_TEST_POSTGRES_URL`).
- `dashboard/src/test/router.test.tsx`.

## 7. Not done / open

- No record type for hold-out evaluations or forward PAPER of a strategy version (both unmet by design).
- No code reads an assignment to run anything; `paper_shadow` has no implementation.
- The PostgreSQL trigger part (UPDATE/DELETE/TRUNCATE refused) runs with `MAQ_TEST_POSTGRES_URL`:
  passed on PostgreSQL 18.7 on 2026-11-25 (`test_migrations_roundtrip.py`, `test_strategy_router.py`).
- Multi-gateway routing is out of scope (`gateway_id` is always `primary`).
