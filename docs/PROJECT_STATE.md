# Project state

Last updated 2026-11-26 (overnight integration session). Short snapshot; details live in CLAUDE.md, the ADRs and the
release reports.

## Production (unchanged by this branch)

- api v03.4.11 (`5d909d71`, commit `c1c201a`) + mt5 gateway `33b6eb90` (branch `techi/v0348-gw` `89107cf`), schema 0013.
- Active MT5 account: IC Markets DEMO (`ICMarketsSC-Demo`), one terminal under Wine on the single Hyper-V VM.
- Execution locks: `BROKER_WRITES_LOCKED=True`, `MANUAL_DEMO_WRITES_ENABLED=False`, `AUTO_DEMO_WRITES_ENABLED=False`.
- Strategy Factory: 23 versions, 4 campaigns (1, 2, 4, 5), no qualified candidate, DSR N 270 (family counted once).

## v03.5.0 (branch `techi/v0350`, release line `techi/v0350-release`; release candidate rc1, NOT deployed)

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
  - gateway image and EA overlay not deployed;
  - see `work/reports/OVERNIGHT_INTEGRATED_AUTONOMOUS_TRADING_REPORT.md` §8.
