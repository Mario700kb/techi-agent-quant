# ADR-0022: Multi-terminal, multi-account execution architecture (one platform, explicit routing, fail closed)

- **Status:** **Proposed**, completed 2026-12-02 under operator decision D-6. It records the operator decisions
  D-1..D-8 of 2026-12-01/02 ([DECISIONS.md OD-37](../phase-3/DECISIONS.md#od-37)). Accepting this ADR is an
  operator action.
- **Accepting it does not authorize:**
  - any execution, or any change to a lock constant;
  - REAL trading;
  - installing the second terminal (D-7);
  - production migration 0021 (D-5: a separate approval of the exact digest).
- **Date:** 2026-12-02
- **Builds on:**
  - ADR-0010 and its Amendment 1 draft (execution locks);
  - ADR-0012 (DEMO-only read-only gateway link);
  - ADR-0016 (MT5 under Wine);
  - ADR-0018 (UI-managed credentials);
  - ADR-0020 (single-MT5 strategy router).
- **Extends:** ADR-0020 from one gateway to many. ADR-0021 (automated DEMO execution) stays Proposed and superseded
  in practice.
- **Details:**
  - [MULTI_TERMINAL_ATTRIBUTION.md](../architecture/MULTI_TERMINAL_ATTRIBUTION.md);
  - [MT4_SECOND_TERMINAL.md](../architecture/MT4_SECOND_TERMINAL.md);
  - [migration-0021.md](../../deploy/runbooks/migration-0021.md);
  - [ea-scalping-terminal-install.md](../../deploy/runbooks/ea-scalping-terminal-install.md).

## Context

- **One MT5 terminal today.** TECHI runs `primary`, the AI Quant gateway. AI Quant trades PAPER only. The terminal
  is logged in to one DEMO account.
- **Several terminals later.** The platform must support several terminals, accounts, brokers and strategies, such
  as the TECHI Gold Bot EA on its own terminal and account, without a second platform.
- **Attribution.** Every trade must say which terminal, account, strategy version, magic number and execution
  source it belongs to. History must never be inferred.
- **Locks.** Every broker write is refused in code (`BROKER_WRITES_LOCKED = True`; manual and automatic DEMO writes
  off), and REAL is prohibited.

## Decision

1. **One platform, one gateway per terminal.**
   - Each MT5 terminal is its own container: its own Wine prefix volume, user, secrets, TLS identity, internal link
     network, filtered egress network and resource limits.
   - `terminal_id` names the terminal (`trading_terminals`, migration 0021). `primary` is the existing gateway.
   - Terminals never share an account, a volume, a secret or a live magic number.
2. **One active account per terminal, one active terminal per account.**
   - Bindings are recorded and audited (`terminal_account_bindings`); they are never inferred.
   - A REAL terminal can be represented structurally, but it is refused as a row (`environment = real`), as a binding
     and as a route.
3. **Explicit routing, fail closed.**
   - With more than one terminal there is no implicit default.
   - A route needs:
     - a named terminal;
     - its live binding;
     - a verified DEMO identity: live, with a fresh heartbeat, and equal to the binding;
     - for EA routes, a magic number;
     - a strategy version.
   - It is refused on an unknown terminal, a terminal that is not installed or not configured, a missing binding, a
     stale identity, an identity mismatch, a cross-account request or REAL. There is no fallback to `primary`.
   - Routing is not wired into any execution path.
4. **Lock precedence (D-3).**
   - Effective permission = the global locks AND the terminal.
   - A terminal can only tighten: by its restrictions (`halt_new`, `read_only`, `no_ea`, `no_strategy_router`), by
     its kill-switch file, or by having no kill-switch file configured (halted).
   - No terminal setting can grant anything. This is exhaustively tested.
5. **Independent monitoring (MT-5).**
   - Every further terminal has its own read-only client and monitor (heartbeat, health, disconnection, account
     identity re-confirmed after each read). A failure on one terminal never touches another.
   - Primary is observed by the existing market monitor, so it is never polled twice.
6. **Append-only, idempotent ledger.**
   - Orders, deals, position snapshots and risk declarations are append-only (triggers plus `techi_app` grants).
   - Deals are unique per terminal, account and broker ticket. A conflicting duplicate is refused, never
     overwritten.
   - Recording is opt-in (`MAQ_TERMINAL_LEDGER_RECORDING`, off) and needs a verified identity.
7. **Read-only deal history (v03.7.0 gateway).**
   - The gateway's `/deals` serves the broker's own deal and order tickets, position ids, magic numbers and fees.
   - The sync is incremental (cursor minus overlap) and is reconciled against the ledger.
   - A deal ticket is never derived from a position id. Strategy attribution comes only from an active assignment's
     magic number on the same terminal.
8. **Risk is declarative (D-4).**
   - `account_risk_limits` records per-trade risk, open risk, drawdown and exposure per account, with
     `enforced = false` by constraint.
   - AI Quant keeps its settings (PAPER 1 %). The proposed EA Scalping profile is 0.25 % per trade.
   - Nothing activates execution or changes behavior.
9. **Assignments (D-8).** AI Quant stays on `primary`. The TECHI Gold Bot is assigned to the future `ea-scalping`
   terminal. No strategy is activated.

## Consequences

- **Good:**
  - attribution is explicit and auditable;
  - a second terminal changes no behavior of the first;
  - rollback of each terminal and of the gateway image is independent.
- **Cost:**
  - one more container: 1.5 CPU / 2.5 GB RAM (D-2), monitored at runtime;
  - one more secret set and certificate;
  - a gateway image update for `/deals`.
- **Watch:**
  - stale identities and heartbeats keep the data unverified;
  - deals of an older gateway are "unsupported", never empty;
  - binding history must be recorded before any route can resolve.
- **Not decided here:**
  - lifting any lock;
  - DEMO execution;
  - enforcing risk limits;
  - REAL. Each needs its own reviewed decision.
