# R5-H3-D — Controlled Trading Safety Implementation: Review

- **Date:** 2026-11-16 · **Branch:** `techi/development` · **Baseline:** `342796b` (=
  origin; CI green, Security red only on G-7)
- **Authorization:** H3-D implementation and local tests only; then one local commit (operator
  CONDITIONAL GO, after the commit review in §8). No push.
- **Not done:** no push, no deployment, no server configuration, no broker connection,
  no order, no real credentials, no paid AI call, no database change, no waiver.
- **Governance basis:** this implements the **draft** ADR-0010 and ADR-0012 amendments
  (`H3_B_GOVERNANCE_DRAFTS.md` §5–6) **structurally, with every lock off**. ADR-0010 and ADR-0012
  remain Accepted without the amendments. ADR-0016 and ADR-0017 remain **Proposed**, and nothing
  here assumes them.

## 1. Locks and denials (verified after the change)

| Item | Value | Evidence |
|---|---|---|
| `BROKER_WRITES_LOCKED` | **`True`** | `packages/maq-core/src/maq_core/safety.py:58` |
| Manual DEMO (`MANUAL_DEMO_WRITES_ENABLED`) | **`False` (OFF)** | `safety.py:60` |
| Automated DEMO (`AUTO_DEMO_WRITES_ENABLED`) | **`False` (OFF)** | `safety.py:62` |
| AI direct execution | **DENIED**: `WriteOrigin.AI` is refused under every lock combination, on broker **and** paper venues | `safety.py` `evaluate_write`; tests §4 |
| `HOST_TOTP_ENROLMENT_ACTIVATED` | **`False`** | `packages/maq-api/src/maq_api/security/admin_cli.py:40` |
| Execution policy configured by default | **none**, so every broker write is refused with `no_execution_policy` | `safety.execution_policy() is None` (test) |
| Security waivers | `security/grype-waivers.yaml`: `waivers: []` | unchanged |
| **G-7** (Caddy CVE-2026-4738) | **OPEN, blocking for deployment** | the Caddy pin is unchanged; no image, workflow or policy file was touched |

As shipped, every broker write is refused with at least `phase_lock`, `mode_locked` and
`no_execution_policy`. Lifting **only** the master lock still refuses (test
`test_lifting_only_the_master_lock_still_refuses`).

## 2. Requirements → implementation

| # | Requirement | Implementation | Main file(s) |
|---|---|---|---|
| 1 | UNKNOWN state for orders without a confirmed broker outcome | "No broker record after the grace period" is **no longer a rejection**. It records `OrderOutcomeUnknown` and keeps the order open (`needs_review`), and the reconcile report lists it. The only manual exit is `resolve_not_executed(operator=, reason=)`, which first runs a final `find_order` and a positions check (a key found on an open position blocks it). A failed look-up raises and resolves nothing | `packages/maq-engine/src/maq_engine/orders.py` (`_settle`, `resolve_not_executed`), `events.py` |
| 2 | Reconciliation and account-level blocking | While any order on the account is unresolved, new orders are refused (`unresolved_orders`). `reconcile()` settles from broker records. The state is rebuilt from the hash-chained log after a restart | `orders.py` (`_guard_new_order`, `_replay`) |
| 3 | Fresh DEMO verification on every gateway write | Gateway: `AccountGuard.fresh()` reads the account on every write (never the 30 s cache, which it also updates). Adapter: `_confirm_account()` re-reads the account immediately before **every** `order_send` (submit/close via `_send`, modify, cancel). While locked, both refuse **without reading the terminal** | `services/mt5-gateway/src/maq_mt5_gateway/app.py` (`guard`), `packages/maq-brokers/src/maq_brokers/mt5.py` |
| 4 | Server-side account and symbol allowlists | `ExecutionPolicy` (DEMO `(server, login)` pairs, symbols, `max_volume_per_order`), enforced in the boundary for every layer. The gateway loads its own from `--execution-policy` (JSON, validated; a bad file exits 2). Logins never appear in messages or logs | `safety.py`, `cli.py` |
| 5 | Manual and automated DEMO mode locks, both disabled | `MANUAL_DEMO_WRITES_ENABLED` / `AUTO_DEMO_WRITES_ENABLED` (`Final = False`) under the master lock. `WriteOrigin` and `OrderRequest.origin` (default `strategy`) travel to the gateway and the adapter. `relayed` exists only for close/modify/cancel | `safety.py`, `domain.py` |
| 6 | Exposure and order-volume limits | Boundary: `max_volume_per_order` (`volume_limit`). Kernel: new optional `max_symbol_exposure` (same-symbol notional / equity), both as a check (`symbol_exposure`) and as a sizing cap. The existing `max_volume_per_trade`, margin and daily-volume caps are unchanged | `safety.py`, `packages/maq-risk/src/maq_risk/kernel.py`, `limits.py`, `packages/maq-core/src/maq_core/config/models.py` |
| 7 | Order rate limiting and duplicate prevention | `OrderLimits` (6/min, 60/UTC day, 10 s duplicate window). Counted from the log, so a restart does not reset them. An identical ticket (symbol, side, volume, type, price) with a new key is refused (`duplicate_order`). The same key is never sent twice (existing idempotency) | `orders.py` |
| 8 | Kill switch enforced by the API side and the gateway | Engine: the `OrderManager` refuses **new orders** while the canonical kill switch is engaged (an unreadable file counts as engaged). Gateway: a local kill-switch file; **engaged, unreadable or unconfigured → 423 for submit and modify**. **Close and cancel are never blocked** by either switch: they reduce risk, and a flatten needs them (§8.3). The API has no order route at all (`ReadOnlyBroker`); a future order route must use the `OrderManager` | `orders.py`, `app.py`, `cli.py` |
| 9 | Complete audit and fail-closed behaviour | Every refusal is one `ExecutionRefused` event carrying **all** codes (boundary and engine guards combined), plus `OrderOutcomeUnknown`, `OrderResolvedByOperator` and a `ReconciliationIssue(unknown_outcome)`. The hash chain verifies (test). The gateway logs every write attempt (action, client order id, symbol, outcome), never the login or token. Fail-closed cases: no policy, an unknown or empty account identity, an account read failure (`BrokerConnectionError` before any send), an unreadable kill switch, an unconfigured gateway kill switch | all of the above |

## 3. Exact changed files (the one local H3-D commit)

| File | Change |
|---|---|
| `packages/maq-core/src/maq_core/safety.py` | mode constants; `WriteOrigin`; new refusal codes; `ExecutionPolicy` (+`from_mapping`); `set_execution_policy`/`execution_policy`/`mode_enabled`; AI refused (incl. paper); allowlist, symbol and volume checks; **MODIFY must keep a stop**; stricter `broker_writes_permitted`; `describe()` keys |
| `packages/maq-core/src/maq_core/domain.py` | `OrderRequest.origin` (default `strategy`; `relayed` refused on orders) |
| `packages/maq-core/src/maq_core/config/models.py` | `pre_trade.max_symbol_exposure` (optional, `None`) |
| `packages/maq-brokers/src/maq_brokers/safety.py` | `authorize()` passes origin and account identity |
| `packages/maq-brokers/src/maq_brokers/mt5.py` | `_authorize` (locked → refuse, no IO) + `_confirm_account` (fresh read before each `order_send`); account server/login tracked in memory only; modify passes its stop |
| `packages/maq-brokers/src/maq_brokers/gateway.py` | the client refuses before any HTTP while locked; origin and modify stop passed |
| `services/mt5-gateway/src/maq_mt5_gateway/app.py` | write guard: lock-first, fresh account, boundary with identity, `GatewayKillSwitch` (423), write audit log |
| `services/mt5-gateway/src/maq_mt5_gateway/cli.py` | `--kill-switch-file` / `--execution-policy` (and env equivalents); validated policy loading |
| `packages/maq-engine/src/maq_engine/orders.py` | unknown-outcome state, `resolve_not_executed`, guards (kill switch, unresolved, duplicate, rate), `OrderLimits`, combined refusal audit, origin (flatten = `kill_switch`) |
| `packages/maq-engine/src/maq_engine/events.py`, `__init__.py` | `OrderOutcomeUnknown`, `OrderResolvedByOperator`, `IssueKind.UNKNOWN_OUTCOME`; exports |
| `packages/maq-risk/src/maq_risk/kernel.py`, `limits.py` | `symbol_exposure` check and cap; `max_symbol_exposure` limit |
| `conftest.py` | `simulated_broker_writes` also lifts the mode constants; new `unlocked_boundary` fixture (constants lifted, every rule kept; refuses the real MetaTrader5) |
| `tests/factories.py` | synthetic DEMO account constants (invented server name, placeholder login) |
| `tests/test_execution_lockdown.py` | expects the stricter shipped refusals; the "rules hold without the lock" tests now use `unlocked_boundary` |
| `packages/maq-engine/tests/test_order_manager.py` | **two tests rewritten on purpose**: they asserted the old unsafe auto-REJECTED behaviour (H2-F04) |
| `services/mt5-gateway/tests/test_gateway.py` | the contract harness configures a released kill switch |
| `tests/test_trading_safety_h3d.py` | **new**: 94 positive, negative and adversarial tests |
| `CLAUDE.md` | "R5-H3-D additions" (invariants for future work) |
| `docs/phase-3/H3_D_REVIEW.md` | this review |

Totals: 19 modified files (+957 / −103), plus 2 new (`tests/test_trading_safety_h3d.py` and
this review). Untouched (verified with `git diff --quiet`): `.github/`, `compose*.yaml`,
`deploy/`, `docker/`, `security/`, `config/*.yaml`, `dashboard/`, `packages/maq-api/`.

## 4. Tests and evidence

All broker interactions are synthetic: `PaperBroker`, the simulated MT5 trade server
(`tests/fakes/mt5_server.py`), and in-process flaky wrappers. Every test that unlocks
something refuses to run if the real MetaTrader5 package is loaded.

| Required scenario | Tests (in `tests/test_trading_safety_h3d.py` unless noted) |
|---|---|
| Duplicate requests | `TestGuards::test_duplicate_requests` (same key → one send; new key + identical ticket → `duplicate_order`; allowed after the window) |
| Gateway timeouts | `TestUnknownOutcomes::test_a_timeout_is_never_a_rejection`, `…test_new_orders_are_blocked_while_an_outcome_is_unknown` |
| Broker disconnects | `…test_a_broker_disconnect_never_turns_into_a_decision`; `TestAdapter::test_an_account_read_failure_at_write_time_sends_nothing`; resolution while disconnected raises |
| Stale account cache | `TestAdapter::test_a_stale_account_cache_never_authorizes_a_write` (REAL, CONTEST, other login, other server; submit, modify and close refused after the switch); `TestGateway::test_a_switch_to_a_real_account_inside_the_cache_window_is_refused` |
| Live-account rejection | the above, plus `TestBoundaryBehindTheLocks::test_a_real_account_is_refused_even_when_allowlisted`; existing lockdown matrix |
| Invalid symbols and volumes | `…test_only_allowlisted_symbols_can_be_opened`, `…test_volume_limits` (over the cap, 0, negative, NaN, inf) |
| Kill-switch activation | `TestGuards::test_the_kill_switch_stops_new_orders_but_not_closes`, `…test_an_unreadable_kill_switch_file_counts_as_engaged`; `TestGateway::test_writes_go_through_only_with_a_released_kill_switch` (unconfigured / engaged / released), `…test_an_unreadable_kill_switch_counts_as_engaged` |
| Restart and recovery | `TestUnknownOutcomes::test_unresolved_state_and_blocking_survive_a_restart` (hash chain verified); `TestGuards::test_rate_limits_count_from_the_log`; `test_order_manager.py::TestRestart::test_order_persisted_but_never_sent` |
| Unknown order reconciliation | `…test_operator_resolution_looks_again_and_cannot_fail_open` (broker down → no resolution; key on an open position → refused; a late record wins), `…test_a_resolution_needs_an_operator_and_a_reason` |
| Mode separation and AI | `TestBoundaryBehindTheLocks::test_manual_and_automated_modes_are_separate`, `…test_ai_origin_is_refused_even_with_every_lock_lifted` (broker + paper), `TestGuards::test_ai_orders_are_refused_even_on_paper`, `TestGateway::test_ai_origin_orders_are_refused_by_the_gateway`, `test_the_analysis_service_loads_no_write_path` (clean interpreter: no `maq_engine.orders`, `maq_engine.pipeline` or legacy executor is loaded) |
| Fail-closed defaults | `TestShippedState` (all origins refused; master-only unlock refuses), `…test_without_a_policy_nothing_is_written`, `TestExecutionPolicy` (8 malformed policies), `TestGateway::test_the_cli_refuses_a_bad_policy_file`, `…test_locked_gateway_answers_403_without_reading_the_terminal`, `TestAdapter::test_locked_writes_do_not_even_read_the_terminal` |
| Audit | `TestGuards::test_every_reason_is_logged_together`, `TestGateway::test_write_attempts_are_logged_without_the_login` |
| Exposure | `TestExposure` (6 tests: none, cap, reject at limit, other symbols, bad limits, equity bound) |
| Structural | `TestAdapter::test_every_order_send_is_preceded_by_a_fresh_account_check` (AST) |

**Mutation check (scratch copy only, never the repository).** Each mechanism was disabled in turn,
and the H3-D and engine tests were run. **Every mutation was caught:**

| Mutation | Result |
|---|---|
| M1 the adapter trusts the cached account (no fresh read) | 5 failed |
| M2 the OrderManager auto-settles "not found" as REJECTED again | 7 failed |
| M3 the boundary no longer refuses AI origin | 4 failed |
| M4 the gateway ignores its kill switch | 1 failed |
| M5 the engine guards are disabled | 7 failed |
| M6 the account allowlist always passes | 7 failed |
| M7 a modify may remove the stop | 5 failed |
| M8 the symbol exposure cap is removed | 2 failed |
| M9 (commit review) the gateway kill switch blocks close/cancel again | 2 failed |
| M10 (commit review) flatten cancels without engine authorization | 1 failed |
| restored copy | all passed |

**Checks (macOS, local):**

| Check | Result |
|---|---|
| `uv run ruff check .` / `ruff format --check .` | all checks passed / 292 files formatted |
| `uv run mypy` (strict, packages) | no issues, 113 source files |
| `uv run maq config validate` | config is valid |
| `uv run pytest` (full) | **1600 passed, 19 skipped** (baseline 1506 + 94 new; no existing test removed) |
| `tests/test_execution_lockdown.py` (no override fixture) | 71 passed |
| `tools/ci/check_ci_policy.py .` | 0 violations |
| `tools/ci/check_commit_hygiene.py` | 0 problems |
| `gitleaks dir` on all 20 changed/new files | no leaks |
| GitHub CI (Ubuntu 3.11/3.13, **Windows** 3.13) | **not run**: it needs a push, which is not authorized |

## 5. Security findings (this phase)

| ID | Sev. | Finding | Status |
|---|---|---|---|
| H3D-1 | High | H2-F04: "not found after 60 s" settled as **REJECTED / not executed**, so a timeout could be presented as a failure | **fixed** (unknown state + operator resolution with a final look-up and a positions check) |
| H3D-2 | Medium | H2-F01/F02/F03: gateway writes lacked a DEMO check and used a cached kind; the adapter used the last account read | **fixed** (fresh read before every write and before every `order_send`) |
| H3D-3 | **High (new)** | `modify_position(sl=None)` sends `sl=0.0`, which **deletes the stop** in MT5. The gateway `ModifyRequest` allowed it, and the boundary checked stops on SUBMIT only | **fixed** (the boundary refuses a MODIFY without a positive stop, at every layer) |
| H3D-4 | Medium (new) | No notion of origin: nothing distinguished AI, strategy and operator writes; paper accepted anything | **fixed** (`WriteOrigin`; AI refused everywhere, including paper) |
| H3D-5 | Medium (found while implementing) | A first adapter design refused valid writes, or could have used a stale identity, because its cheap pre-check evaluated the **cached** account | **fixed** before review: the pre-check only refuses while locked; the account decision is fresh-only (tests caught it) |
| H3D-6 | Medium | No gateway kill switch, no allowlists, no rate, duplicate or exposure limits (H2-F06/F07/F08) | **fixed** (§2) |
| H3D-7 | Low | `broker_writes_permitted()` was `not BROKER_WRITES_LOCKED`; lifting one constant would have made entry points (e.g. `run_loop`) treat writes as permitted | **fixed** (also requires an enabled mode) |
| **H3D-8** | **High (precondition for any unlock)** | **The order origin is trusted, not proven.** `OrderRequest.origin` is stated by the caller. Any process holding the gateway token, or any in-process code, can claim `operator_ticket` and so pass the manual-mode lock | **documented + guarded** (§8.4). It cannot be exploited today (every lock is off). A static test forbids any production module from constructing `operator_ticket`. **Remediation required before any mode lock is lifted** |
| H3D-9 | Medium (commit review) | The gateway kill switch refused **every** write, including close and cancel. An engine flatten through the gateway would have been refused while the switch was engaged | **fixed**: submit and modify only; close and cancel allowed (still behind every lock, the policy and the fresh DEMO check) |
| H3D-10 | Medium (commit review) | `OrderManager.flatten` cancelled working orders with no engine-level authorization: no `ExecutionRefused` audit, and a refusal escaped `flatten()` when only working orders existed | **fixed**: each cancel goes through `_authorize(CANCEL, origin=kill_switch)`; a refusal is audited and stops the cancels cleanly |

## 6. Remaining risks (not fixed in H3-D)

| ID | Risk | Mitigation / next step |
|---|---|---|
| RR-1 | **H3D-8**: the gateway and adapters trust the stated origin | **required remediation in §8.4 before any unlock**; today: every lock off, token secrecy, allowlists, kill switches, the static guard test |
| RR-2 | A direct `Mt5Broker`/gateway caller bypasses the **engine** guards (kill switch, unresolved, rate). The boundary still applies | rule: orders only through `OrderManager` (CLAUDE.md). The gateway applies no rate limit yet (H2 design: a second layer) |
| RR-3 | Rate and duplicate limits are per `OrderManager` instance (single process, single writer to the log) | the api is single-worker by design; two writers on one account would not share counts |
| RR-4 | The legacy Windows executor passes no account server or login, so it would be refused with `account_not_allowlisted` even if AUTO were enabled (fail closed) | wire the identity only if the legacy path is ever unlocked (D-41: it stays local) |
| RR-5 | Gateway secrets still come from environment variables (H2-F09) | `*_FILE` support (WS-4), not in the H3-D scope |
| RR-6 | No API process loads an `ExecutionPolicy` yet, so manual DEMO via the api is impossible (fail closed) | an api-side policy source (and login HMAC) when the order routes are built |
| RR-7 | Exposure is same-symbol, marked at the current entry price; no cross-symbol or currency aggregation; `max_symbol_exposure` is not set in `config/risk_config.yaml` (optional, `None`) | the operator chooses a value before any unlock |
| RR-8 | No dashboard route to **engage** the kill switch yet | H3-E (dashboard) |
| RR-9 | `OrderManager`'s default kill switch is the canonical file (`MAQ_KILL_SWITCH_FILE` or `logs/kill_switch.json`) | on-prem: set it to the state volume (D-41) at deployment |
| RR-10 | Windows CI has not run on these changes | first push (needs approval) |
| RR-11 | The ADR-0010/0012 amendments are still drafts | operator acceptance (OD-H3-11) |
| G-7 | Caddy CVE-2026-4738 | **open, blocking for deployment** |

## 7. GO / NO-GO

| Decision | Verdict | Condition |
|---|---|---|
| **Commit** (local, then push separately) | **GO after operator review** | every local check is green and mutation-tested. Recommended: one commit of the 19 modified files plus `tests/test_trading_safety_h3d.py` and this review, then a push so that **Windows CI** runs (RR-10). Push needs separate approval |
| **H3-E** (dashboard and AI, order actions disabled or synthetic) | **CONDITIONAL GO** | after the H3-D commit and green CI (Ubuntu + Windows); `lightweight-charts` only after its D-06 review; no paid AI call; no live order button; the ticket stays locked/preview-only |
| **Deployment** | **NO-GO** | G-7 open; no TLS terminator passes the gate (H3C-1); PG pin not before 2026-11-22T04:08Z; ADR-0015/0016/0017 Proposed; ADR-0010/0012 amendments not accepted; no restore drill; no Wine PoC; no server prepared |

## 8. Commit review (pre-commit, 2026-11-16)

### 8.1 Every reachable broker-write path (production code; tests excluded)

Found with a repository-wide search for `order_send` and for broker write-method calls
(`.submit(`, `.close_position(`, `.modify_position(`, `.cancel(`):

| # | Path | Entry | Boundary checks before any send |
|---|---|---|---|
| P1 | legacy executor | `execution/mt5_executor.py` `_order_send` (the only legacy `mt5.order_send`, line 75) | `require_broker_write` at line 64 (origin `strategy`); dry run forced by `run_loop` (`broker_writes_permitted()`) |
| P2 | MT5 adapter, direct | `Mt5Broker.submit / close_position / modify_position / cancel` | `_authorize` (refuses while locked, no IO) + `_confirm_account` (fresh read + boundary) before **each** `order_send` (lines 511, 595, 739) |
| P3 | gateway HTTP routes | `POST /orders`, `DELETE /orders/{id}`, `POST /positions/{id}/close` and `/modify` | `await guard(...)` before `await broker.…` in every route (AST test); then P2 again inside the gateway |
| P4 | gateway client | `Mt5GatewayBroker.submit / cancel / close_position / modify_position` | `self._authorize(...)` before `self._request(...)` in every method (AST test); then P3 |
| P5 | engine | `OrderManager.submit / close_position / flatten` (flatten's cancels **now included**, H3D-10) | `_authorize` (boundary + engine guards, audited), then the broker's own checks (P2–P4) |
| P6 | pipeline | `ExecutionPipeline.handle` → `OrderManager.submit` | via P5 |
| — | simulated | `PaperBroker` (exact type) | `Venue.PAPER`: allowed by design, **except AI origin** (refused) |
| — | maq-api | none: the api holds only a `ReadOnlyBroker`; its `.submit(` calls are thread-pool executors for analysis | — |

**Direct calls** (P2 without P5, or P3/P4 without P5) skip the engine-only guards (kill switch,
unresolved orders, duplicates, rate). They **do not** skip the master lock, the mode locks, the
policy (allowlists, volume), DEMO-only or the fresh account check. The gateway adds its own kill
switch. This stays RR-2: orders must go through `OrderManager`.

### 8.2 Master lock on every reachable boundary (verified)

`mode_enabled(origin)` is `not BROKER_WRITES_LOCKED and …`, so while the master lock is `True`
no layer reaches its fresh-read path, and each calls `require_broker_write` first, which lists
`phase_lock`. New tests in `TestMasterLockOnEveryBoundary` assert `phase_lock` **by code**, with
nothing sent: P2 (all 4 methods), P4 (all 4, no HTTP request), P3 (all 4 routes → 403), P5
(submit, close; flatten cancel in `TestKillSwitchSemantics`). P1 is covered by
`tests/test_execution_lockdown.py::TestLegacyExecutor`. The same file (71 tests, no override
fixture) passes. At runtime: `BROKER_WRITES_LOCKED True`, `MANUAL False`, `AUTO False`,
`execution_policy() None`, `broker_writes_permitted() False`. The only production code able to
install a policy is the gateway CLI, and only with an explicit `--execution-policy`.

### 8.3 Kill-switch semantics for close, modify and cancel

| Action | Engine kill switch (`OrderManager`) | Gateway kill switch | Reason |
|---|---|---|---|
| submit (new order) | **refused** (`kill_switch`) | **refused** (423) | adds risk |
| modify (SL/TP) | no engine modify path exists | **refused** (423) | could widen a stop; stops stay as they are |
| close | allowed | allowed | removes risk; flatten needs it |
| cancel | allowed (flatten cancels, now audited) | allowed | removes pending risk |
| engaged / unreadable / unconfigured | engaged = unreadable (fail closed) | all three refuse submit and modify | — |

Every allowed close or cancel still passes the master lock, the mode locks, the policy and the
fresh DEMO check. As shipped, these refuse everything. Tests:
`TestKillSwitchSemantics` (3), `TestGuards::test_the_kill_switch_stops_new_orders_but_not_closes`.

### 8.4 Untrusted order origin (H3D-8) and the required remediation

**Issue.** The origin is a field of the request. Nothing proves who set it:
1. any holder of the gateway bearer token can send `"origin": "operator_ticket"`;
2. any in-process code can construct an `OrderRequest(origin=OPERATOR_TICKET)`.

If `MANUAL_DEMO_WRITES_ENABLED` were lifted while `AUTO_DEMO_WRITES_ENABLED` stayed off, an
automated or compromised caller could pass the manual lock by claiming the manual origin. It is
not exploitable today, because every constant is off and no policy exists.

**Guard added now.** `test_no_production_code_claims_an_operator_ticket_yet`: no production module
outside `maq_core/safety.py` may contain `OPERATOR_TICKET` or `operator_ticket`. Adding the future
order-intent service means extending that allowlist in a reviewed change.

**Required remediation: all before any mode lock is lifted** (add to the ADR-0010 Amendment 1
unlock criteria):
1. **Per-origin gateway credentials.** The gateway holds a token → permitted-origins map
   (file secrets). The manual-ticket token lives only in the api's order-intent service, the
   strategy token only in the engine process, and AI code paths never receive a token. A
   mismatch → 403 `origin_not_permitted`, audited.
2. **Operator tickets bound to an operator action.** `operator_ticket` orders are created only by
   the order-intent service from a stored intent (preview id, TOTP step-up, idempotency key;
   H2_DEMO_TRADING_DESIGN §3–5). The intent id travels with the order, and the gateway logs it.
3. **Optional, stronger:** an HMAC signature over the intent fields with a key the gateway can
   verify, with replay protection by client order id. It makes a stolen strategy token useless
   for manual tickets.
4. Tests: a strategy-token caller claiming `operator_ticket` is refused; a replayed signed intent
   is refused; the static guard keeps holding.

## 9. Stop

H3-D is complete and recorded in **one local commit** (explicitly staged paths, after the commit
review in §8). **It is not pushed:** Windows CI runs only after a separately approved push. H3-E
waits for the operator's review and explicit approval.
