# Project state

Last updated 2026-11-26 09:40 UTC (gateway and EA acceptance). Short snapshot; details live in CLAUDE.md, the ADRs and the
release reports.

## Production (updated 2026-11-26 after the v03.5.0 api + gateway deployments)

- **api v03.5.0** image `sha256:d615606b...` (release commit `52ebfc2`, branch `techi/v0350-release`), deployed
  2026-11-26 08:48 UTC; schema `0017_scheduler_context`. Rollback: `~/incoming/v0350/techi-api-rollback-v0350.sh`
  (back to v03.4.11 `5d909d71`, schema 0013).
- **mt5 gateway v03.5.0** `techi-mt5:f397d0bfd24f` (`sha256:b455c49a...`, commit `f397d0b`), deployed 2026-11-26
  09:24 UTC (first attempt 09:18 rolled back automatically: MT5 LiveUpdate restarted the terminal for build 6328 ->
  6331 during start-up). Rollback: `~/incoming/v0350gw/techi-mt5-update-v0350.sh --rollback` (back to `33b6eb90`).
  The EA file bridge is present but inert: no HMAC key, EA overlay not enabled, `/ea/status` = configured, 0 portfolios,
  writes refused.
- MT5 terminal build 6331 (auto-updated by MetaQuotes LiveUpdate). Active account IC Markets DEMO
  (`ICMarketsSC-Demo`, company Raw Trading Ltd). Every terminal restart first logs into the MetaQuotes-Demo bootstrap
  account (`TECHI_MT5_SERVER`) and the api reconciler re-logs the active IC Markets account within ~60 s; market data
  is held meanwhile (no snapshot is recorded under the bootstrap account).
- Execution locks unchanged: `BROKER_WRITES_LOCKED=True`, `MANUAL_DEMO_WRITES_ENABLED=False`,
  `AUTO_DEMO_WRITES_ENABLED=False`.
- No EA installed in the production terminal; no EA portfolio exists in production (`ea_portfolios` = 0).
- Strategy Factory unchanged: 23 versions, 134 trials, 4 campaigns, no qualified candidate, DSR N 270.

## v03.5.1 (PREPARED on the release line `techi/v0351-release`; NOT built, NOT deployed)

- Port of `techi/v0350` `65f62c9` (experimental PAPER risk 0.25 % default) and of `techi/v0351-promotion`
  (`403f788..38a957e`) without the engine-only files.
- Contents: the strategy promotion pipeline, migration `0018_strategy_promotion` (downgrade guard
  `MAQ_ALLOW_DROP_STRATEGY_PROMOTION=<datasets>+<requests>+<decisions>`), the operator decisions OD-P1..OD-P4 at their
  defaults, and the OD-P5 procedure. See docs/phase-3/RELEASE_NOTES_v0351.md.
- On this build the hold-out evaluation refuses (`promotion.engine_not_in_build`: the image has no research engine).
  Production v03.5.0 (below) is unchanged.

## Confirmed functional gaps (production v03.5.0; not cosmetic)

- No hold-out evaluation engine (request is recordable, nothing evaluates), no protected hold-out dataset integration,
  hence Qualified PAPER eligibility is unreachable; no operator Approvals; no controlled promotion service.
  Planned for the next local release (branch `techi/v0351-promotion`, synthetic fixtures only).
- Experimental PAPER risk rule (operator decision 2026-11-26): default 0.25 %, increases up to 1 % only with explicit
  confirmation + reauth, audited. Implemented in `techi/v0350` commit `65f62c9`, NOT in production (production stays
  tighten-only above the version; C07-01/C07-06 are registered at 0.25 %).

## v03.5.0 (branch `techi/v0350`, release line `techi/v0350-release`; api + gateway DEPLOYED 2026-11-26; EA not installed)

- **Execution architecture:** the TECHI Strategy EA (Gold Bot repository, `MQL5/Experts/TechiStrategyEA.mq5`) is the
  single future execution authority. This repository is the control plane. Protocol:
  `work/specs/TECHI_EA_PROTOCOL_V1.md` (`techi-ea-manifest/1`, canonical JSON, digest, HMAC-SHA256, seq). The gateway
  signs manifest, command and context files.
- **New pages:**
  - Trading Control Center (EA portfolios, Experimental / Qualified PAPER, DEMO locked, REAL unavailable);
  - Strategy Manager and lifecycle;
  - Research Lab and Cost Profiles (IC Raw);
  - AI Models, AI Profiles and Configuration history;
  - AI Scheduler (FIXED_INTERVAL default, EVENT_DRIVEN / ADAPTIVE_HYBRID in dry run, HOLD analytics).
- **Migrations:** 0014_ea_portfolios → 0015_strategy_lifecycle → 0016_ai_model_registry → 0017_scheduler_context
  (additive). The rollback to 0013 refuses to drop rows unless the counts are confirmed.
- **Trading modes:** AI_FUSION (api PAPER, never in the EA), STRATEGY_ONLY and HYBRID (EA; HYBRID needs a valid
  `techi-ai-context/1`; WATCH/HOLD never authorize). Only STRATEGY_ONLY qualified-PAPER trades count towards
  qualification. Experimental PAPER never counts.
- **Open items:**
  - no real hold-out source;
  - EA Strategy Tester (layer M) not run;
  - EA overlay / HMAC key not enabled and EA not installed (approval gate);
  - see `work/reports/OVERNIGHT_INTEGRATED_AUTONOMOUS_TRADING_REPORT.md` §8.
