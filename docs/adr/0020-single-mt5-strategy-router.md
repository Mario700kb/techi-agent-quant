# ADR-0020: A single-MT5 Strategy Router as an append-only assignment record (no execution)

- Status: **Accepted** (2026-11-25, operator authorization of the autonomous production session:
  "accept ADR-0020 if it matches the approved single-MT5 architecture"). Proposed 2026-11-25 (P4);
  shipped in v03.4.6 (techi/sf2c, techi/sf2a-release).
- Scope of the acceptance: the **record-only** router of this ADR (one existing gateway, no new MT5
  or Wine infrastructure, broker/account identity kept apart from the strategy, every assignment
  `disabled` while the locks hold, the global locks authoritative). It authorizes **no** other mode,
  no execution, no change of a lock constant and no financial acceptance policy beyond the existing
  D-E2; each of those stays a separate decision.
- Date: 2026-11-25
- Builds on: ADR-0010 and its Amendment 1 **draft** (execution locks in `maq_core.safety`),
  ADR-0018 (UI-managed credentials, admin reauth), SF_1_FORMAT_REGISTRY.md (immutable strategy
  versions), IC-2a (evidence per broker server), D-E2 (forward PAPER is mandatory).
- Details: [docs/phase-3/SF_ROUTER_SINGLE_MT5.md](../phase-3/SF_ROUTER_SINGLE_MT5.md)

## Context

- The Strategy Factory registers immutable strategy versions and records their evidence and
  backtests per broker server. Nothing yet says *which* version the installation's MT5 gateway is
  meant to run, or in which mode, and nothing records who decided that and why.
- The installation has exactly one MT5 gateway (one terminal, one DEMO account at a time).
- Every broker write is refused in code (`BROKER_WRITES_LOCKED = True`; under it
  `MANUAL_DEMO_WRITES_ENABLED = False`, `AUTO_DEMO_WRITES_ENABLED = False`). Lifting a constant is
  a separate, reviewed decision.
- No version is qualified: the only recorded backtest of `SF-XAU-M5-MOM-001` is a FAIL, there is no
  hold-out evaluation and no forward PAPER record of a strategy version. The research evidence is
  from `ICMarketsSC-Demo`; the gateway's account is on `MetaQuotes-Demo`.

## Options

1. **Do nothing** until execution is approved. The decision trail would start only when it matters
   most, and the qualification rules would be designed under time pressure.
2. **A mutable "active strategy" setting** (a `dashboard_settings` key). Easy, but edits erase who
   chose what and why; it can drift from the audit log.
3. **An append-only assignment record with validation and refusals** (chosen). The mode is stored
   only; no code reads it to trade.

## Decision

1. Migration `0012` adds `strategy_assignments` (append-only: ORM listener + database triggers, as
   the `factory_*` tables): version, `gateway_id` (`primary`), mode
   (`disabled | paper_shadow | demo_manual | demo_auto`), requested_by, reason, created_at, details.
   The current assignment of a version is its latest row; no row means `disabled`.
2. `disabled` can always be recorded. Every other mode is refused, with **all** of its reasons, while
   any of these holds: the master lock `BROKER_WRITES_LOCKED` (read at call time), the mode's own
   lock (`PAPER_SHADOW_ENABLED` in the router, a new code constant that is `False`;
   `MANUAL_DEMO_WRITES_ENABLED`; `AUTO_DEMO_WRITES_ENABLED`), the global kill switch, a version that
   is not qualified, or a broker that is not compatible with the version's evidence.
3. Qualification = backtest PASS recorded **and** hold-out evaluated and passed **and** forward PAPER
   of 8 weeks and 100 trades (D-E2). The last two have no record type yet and are therefore unmet;
   they are never assumed.
4. Broker compatibility = an MT5 engine, a known DEMO gateway account, complete evidence on the
   gateway account's server (IC-2a: never another server's evidence), a PASS backtest on that server,
   the instrument served by the gateway, and the contract equal to the export's symbol specification
   when both are known.
5. Audit: an accepted request is a `strategy_assignments` row **and** a `config_audit_events` event
   (`router.assignment_recorded`); a refused request is a `config_audit_events` event
   (`router.assignment_refused`, reason codes in `details`). The existing hash-chained audit log is
   reused instead of a second refusal table. A request that repeats the latest outcome writes nothing.
6. API: `GET /api/v1/router` (READ) and `POST /api/v1/router/assignments` (CONFIGURE, CSRF, admin
   reauth). The router imports no broker and never calls the gateway; the gateway view is the API's
   cached monitor snapshot. The dashboard can only record `disabled`; its client has no function for
   another mode.

## Consequences

- The decision trail for "which strategy on which gateway" exists before execution does; it is
  tamper-evident (append-only table + hash-chained audit).
- While the locks hold, the router cannot make anything executable: even a qualified, compatible
  version is refused by `phase_lock` and `mode_locked`. Tests prove it, and prove that with the
  constants lifted (`unlocked_boundary`) the router's own lock, qualification and compatibility
  still refuse.
- Accepting a non-disabled assignment later needs, at least: an accepted ADR-0010 Amendment 1, a
  reviewed change of the relevant constant(s), record types for hold-out and forward PAPER, a
  reviewed order-intent service (H3D-8) and per-origin gateway credentials. An accepted row would
  still execute nothing until code reads it, which is a separate review.
- Multi-gateway routing is out of scope: `gateway_id` is fixed to `primary`.
- Downgrading 0012 drops the table only when it is empty. With records it refuses unless
  `MAQ_ALLOW_DROP_STRATEGY_ASSIGNMENTS` equals the row count (export first; v03.4.6, D-1); the audit
  events stay either way.
- v03.4.6 review fixes: the decision "nothing new to record" and the write are serialized by the audit
  chain's advisory lock (two identical concurrent requests record one row, F-4); a refused request by
  another operator or from another address is its own audit event (F-5).
- Known limitation: broker compatibility compares the gateway account's **server** and DEMO kind, not
  its login; two DEMO accounts on one server look the same to the router (evidence is per server).
