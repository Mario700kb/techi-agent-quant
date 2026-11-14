# ADR-0010: One execution authorization boundary, locked in code for Phase 1

- Status: Accepted (2026-11-14, TECHI Agent Quant Phase 1)
- Date: 2026-11-14

## Context

An audit of commit `c794ff5` found that several entry points could reach a broker write path:

- `execution_config.yaml` (`enabled: true`, `dry_run: false`);
- `run_loop.py --live`;
- the legacy executor's position management;
- the kill-switch FLATTEN path;
- `Mt5Broker`, the gateway's HTTP routes and the `OrderManager`.

Each was guarded by a different flag, if at all. Two further problems: position-read errors were treated as "no positions", and failed sizing fell back to a default lot. Phase 1 must be monitoring and paper only.

## Decision

1. **One boundary.** `maq_core.safety.require_broker_write(WriteRequest)` decides every broker write. Each write site calls it immediately before writing:
   - the legacy executor's single `_order_send` helper;
   - `Mt5Broker` submit/close/modify/cancel;
   - the `Mt5GatewayBroker` client;
   - the gateway's write routes (403 `execution_locked`);
   - the `OrderManager`, which checks *before* it persists `OrderRequested`.
2. **Locked in code.** `BROKER_WRITES_LOCKED = True` is a constant, not configuration. No YAML value, `MAQ_*` variable or CLI flag can change it. `run_loop.py --live` refuses to start.
3. **Rules beyond the lock** are evaluated as well, and every refusal lists all of its reasons:
   - DEMO accounts only; REAL, CONTEST and unknown account types are refused;
   - an order needs a positive stop loss and volume.

   The legacy executor also refuses fallback sizing and missing or wrong-side stops before building an order.
4. **Venues.** Only the in-process `PaperBroker` (exact type) is a simulated venue and allowed. Everything else counts as a broker.
5. **Unknown is not empty.** Position and order read failures raise `PortfolioUnavailableError`. The kill-switch flatten is postponed, not skipped.
6. **One kill switch file**, resolved against the project root (`maq_core.paths`), shared by the CLI, the loop, the pipeline and the API.
7. **Tests.** `tests/test_execution_lockdown.py` proves every path refuses without any override. Adapter-mechanics tests opt in explicitly with the `simulated_broker_writes` fixture, which refuses to run with the real MetaTrader5 package. Tests replace MetaTrader5 with a fake unless `MT5_INTEGRATION=1` is set.

## Consequences

- Enabling Demo execution (a later phase) is a reviewed code change. It also needs the account-type evidence wired in at each write site; only flipping the constant still leaves non-DEMO and unknown accounts refused.
- Refusals are visible: as `safety.execution_refused` events in the hash-chained log (via the OrderManager), as `refused` statuses in cycle files, and on the dashboard.
- The kill switch's FLATTEN mode can only record its intent in Phase 1. Since nothing can open a position, there is nothing of ours to close.
