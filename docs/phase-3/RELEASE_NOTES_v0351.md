# v03.5.1 release note (prepared on the release line; NOT built, NOT deployed)

Branch `techi/v0351-release`, created from `techi/v0350-release` `8cb2d5d` (production runs `52ebfc2`). It is a port of
`techi/v0350` `65f62c9` and of `techi/v0351-promotion` `403f788..38a957e` without the engine-only files. No image has
been built.

## Contents

- **Experimental PAPER risk** (`65f62c9`): the default is 0.25 %. Increases up to 1 % need `confirm_risk_increase`
  plus reauth, and are audited.
- **Strategy promotion pipeline** (docs/phase-3/SF_PROMOTION_PIPELINE.md):
  - sealed hold-out descriptors, with a single loader;
  - two-step, append-only operator approvals; a decision needs a fresh password + TOTP and the evidence sha256;
  - the promotion service and the gating chain view;
  - dashboard: Strategy Manager chain and Approvals panel;
  - host commands `holdout-seal`, `holdout-register`, `holdout-status`, `holdout-evaluate`.
- **OD-P5 operator procedure:** docs/phase-3/SF_PROTECTED_HOLDOUT_PROCEDURE.md.

## Migration 0018_strategy_promotion (after 0017_scheduler_context)

- The upgrade is additive only: three new append-only tables.
  - `strategy_holdout_datasets`
  - `strategy_approval_requests` (action ∈ mark_paper_eligible / mark_demo_eligible / evaluate_holdout)
  - `strategy_approval_decisions` (UNIQUE request id)
- Triggers refuse UPDATE/DELETE (and TRUNCATE on PostgreSQL), as on the earlier factory tables. No existing table or
  row changes.
- Downgrade to 0017: refused while any of the three tables holds a row, unless
  `MAQ_ALLOW_DROP_STRATEGY_PROMOTION=<datasets>+<requests>+<decisions>` (the exact counts) is set. Export the rows
  first.
- An older api refuses to start on head 0018, so a rollback downgrades first, as before.

## Operator decisions OD-P1..OD-P4

The defaults below are the shipped behaviour. They live in `packages/maq-api/src/maq_api/factory/promotion_decisions.py`
(`DECISIONS`); a decision is a one-line change there and is recorded with every approval, claim and evaluation.

| Decision | Default | Meaning of the default |
| --- | --- | --- |
| OD-P1 `holdout_needs_approval` | `False` | the hold-out evaluation needs the host authorization (env + `--confirm-version`), no dashboard approval |
| OD-P2 `holdout_timeframes` | `("M5",)` | only M5 versions can be evaluated |
| OD-P3 `holdout_min_trades` | `100` | the hold-out G5 equals the protocol G5 (it may only be raised) |
| OD-P4 `self_approval` | `"allowed"` | a single operator may decide its own request (recorded as `self_approval: true`) |

## Degraded on this build (no research engine)

- The release image has no `factory/engine.py`, `backtest.py`, `protocol.py` or `holdout_eval.py`.
- `maq-api factory holdout-evaluate` (dry run and `--execute`) refuses with `promotion.engine_not_in_build`. Nothing is
  claimed and nothing is read; a sealed source is refused before the one-time claim.
- Sealing, registration, `holdout-status`, the promotion chain and the approvals work.
- Consequence: on this build no hold-out can be evaluated, so Qualified PAPER eligibility stays unreachable in
  production until a build with the engine is reviewed.

## Not changed

- Execution locks: `BROKER_WRITES_LOCKED=True`; manual/auto DEMO writes are disabled.
- `demo_eligible` is a record only.
- Protocol gates, DSR N and the protected window (2026-08-11T01:30Z).
