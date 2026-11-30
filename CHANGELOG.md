# Changelog

TECHI Agent Quant production releases, newest first. This history was recovered on 2026-11-28 (A2a.1 Stage 4) from
the release lines in Git, the deployment reports and the operator session memory.

## Conventions

- **"Deployed"** means the production api (or gateway) container was switched to the image after operator approval.
  Times are UTC.
- **Commits:**
  - *release* commits are on `techi/sf2a-release` (v03 to v03.4.11) or `techi/v0350-release` (v03.5.0), and they
    carry no engine-only files;
  - *dev* commits are the development lines they were ported from.
- **Evidence:**
  - `work/reports/…` and `work/a0-full-system-audit/…` are restricted local paths that are not in Git;
  - *memory only* means the fact comes only from the operator session notes and is not confirmed by Git or a report.
- **NOT VERIFIED** means no evidence was found.
- **No Git tags exist** (`git tag` is empty). The release is identified only by commit, image digest and image label.
- **State and release status:** current state is in [docs/PROJECT_STATE.md](docs/PROJECT_STATE.md); release gates are
  in [docs/RELEASE_STATUS.md](docs/RELEASE_STATUS.md).

## v03.5.0-ui1-perf1-rc1 (2026-11-30): dashboard freeze fix, part 1 (current production API)

- **Deployed** 2026-11-30 13:25 UTC, API only: commit `7199e38` (tag `rc/v03.5.0-ui1-perf1-rc1`, on rc2 `77bec76`),
  image `sha256:594e5c23…`. Schema `0017`.
- **Content (AQ #16, A0 M-25):**
  - the session row is written at most once per 60 s, without blocking;
  - PostgreSQL timeouts of 60 s statement, 15 s lock and 300 s idle-in-transaction for the serving API only (not for
    migrations or host commands).
- **Evidence:**
  - Offline PostgreSQL: p95 243 → 190 ms; with the session row locked, p95 8034 → 113 ms.
  - Production logs before the change: every statement of 20 s or more was the session touch.
- **Approvals:** independent QA PASS after one fix round; operator-approved narrow A2 P0 exception. Deferred:
  `log_lock_waits`, the research cache and a production load test.
- **Rollback:** API image `sha256:e685717c…` (v03.5.0-ui1-rc2).
- **Accepted** by the operator on 2026-11-30 under the five-minute observation policy.

## v03.5.0-ui1-rc2 (2026-11-30): UI-1 Control Center increment

- **Deployed** 2026-11-30 12:38 UTC, API only: commit `77bec76` (tag `rc/v03.5.0-ui1-rc2`, on `52ebfc2`), image
  `sha256:e685717c…`. Gateway unchanged (`b455c49a`). Schema `0017`, no migration.
- **Content:**
  - read-only `/control-state` with the effective-state ribbon;
  - scheduler banner and mirrored master switch;
  - agent unavailable/disabled counts;
  - manifest or assignment expiry;
  - INERT reasons for start/resume;
  - mobile sign-out;
  - release identity in the image.
- **Approvals and evidence:** OD-26 deployment approval; independent QA PASS WITH NITS (RC1 failed one functional
  check, fixed in RC2); fresh verified backup `20261130T123623Z`; see RELEASE_STATUS §6a.
- **Rollback:** API image `sha256:d615606b…` (v03.5.0).
- **Accepted** by the operator on 2026-11-30 under the five-minute observation policy.

## Unreleased: v03.5.1 RC (prepared 2026-11-26; NOT built, NOT deployed)

- **Branch:** `techi/v0351-release` 1a21bd9, on `techi/v0350-release` 8cb2d5d. Dev lines: `techi/v0350` 65f62c9 and
  `techi/v0351-promotion` 403f788..38a957e.
- **Part A, 274f05c:**
  - EA experimental PAPER risk rule: the default is `min(version risk, 0.25 %)`;
  - an increase up to 1 % needs `confirm_risk_increase` + reauth and is audited;
  - the change is 9 files and migration-free;
  - AI-signal PAPER sizing is unchanged (up to 1 %).
- **Part B, d06a66b:**
  - strategy promotion pipeline: sealed hold-out descriptors, two-step TOTP approvals, promotion service, Approvals
    UI, `holdout-*` host commands;
  - OD-P1..OD-P4 ship at their defaults.
  - Degraded on a release image: `holdout-evaluate` refuses with `promotion.engine_not_in_build`.
- **Schema:** head would become `0018_strategy_promotion` (Part B only); Part A has no migration.
- **Tests:** scratch SQLite run on 1a21bd9: 3204 passed / 84 skipped / 0 failed. PostgreSQL tests: NOT VERIFIED.
- **Status:**
  - no image, bundle or rollback script exists;
  - the A0 recommendation is to split (ship Part A as v03.5.1-a), and that is **OD-10, OPEN**;
  - see [docs/RELEASE_STATUS.md](docs/RELEASE_STATUS.md).
- **Evidence:** [RELEASE_NOTES_v0351](docs/phase-3/RELEASE_NOTES_v0351.md); `work/a0-full-system-audit/10_V0350_V0351_RELEASE_COMPARISON.md` §3, §5.

## v03.5.0 (2026-11-26): EA control plane (gateway still current; API superseded by v03.5.0-ui1-rc2)

- **api:**
  - deployed commit 52ebfc2 (on `techi/v0350-release`; the branch tip 8cb2d5d is docs-only and not deployed), image `d615606b`;
  - deployed 08:48 UTC (container started 08:49:50);
  - rollback target v03.4.11 (commit c1c201a, image `5d909d71`, schema 0013).
- **gateway:**
  - deployed commit f397d0b (the parent of 52ebfc2), image `b455c49a` (`techi-mt5:f397d0bfd24f`);
  - deployed 09:24 UTC, after an automatic rollback at 09:18 caused by an MT5 LiveUpdate restart (build 6328 → 6331);
  - rollback target `33b6eb90`.
- **Key changes:**
  - EA file bridge (signed `techi-ea-manifest/1`, HMAC, seq) with the TECHI Strategy EA as the single future
    execution authority;
  - Trading Control Center (EA portfolios, Experimental / Qualified PAPER);
  - Strategy Manager and lifecycle;
  - Research Lab and Cost Profiles;
  - AI Models, Profiles and Configuration history;
  - AI Scheduler modes (FIXED_INTERVAL / EVENT_DRIVEN / ADAPTIVE_HYBRID);
  - trading modes AI_FUSION / STRATEGY_ONLY / HYBRID;
  - the gateway merges the v03.4.8 gateway work.
- **Schema:** 0013 → `0014_ea_portfolios` → `0015_strategy_lifecycle` → `0016_ai_model_registry` →
  `0017_scheduler_context` (additive).
- **After deployment:**
  - The EA bridge is inert (no key, overlay off) and the EA is not installed.
  - The 65f62c9 risk rule is **not** included. It moved to v03.5.1.
  - The operator switched ADAPTIVE_HYBRID live (`dry_run=false`) on 2026-11-27 (doc 02 row SCH).
- **Open item:** a base-image exception for this deploy is *memory only*, NOT VERIFIED.
- **Evidence:**
  - PROJECT_STATE 2026-11-26 lines 6–22 and 44–65 (8cb2d5d);
  - `work/reports/V0350_GATEWAY_AND_EA_ACCEPTANCE_REPORT.md` §0, §1, §4;
  - `work/reports/OVERNIGHT_INTEGRATED_AUTONOMOUS_TRADING_REPORT.md`;
  - A0 doc 10 §1.

## v03.4.11 (2026-11-26): canonical `allowed_values` order

- **Commits:** release c1c201a (tip of `techi/sf2a-release`; dev `techi/v03410-gen5` 230b4b4); image `5d909d71`; deployed about 00:17 UTC. Now the rollback reference of v03.5.0.
- **Schema:** 0013.
- **Change:** `allowed_of()` returns keys in canonical order. PostgreSQL JSONB had reordered them, so the Campaign-5
  request differed from the approved preview.
- **Deploy note:** the update script stopped after the switch on a stale label assertion (it expected 2 results; there
  were 3). The read-only postcheck was OK and no rollback was needed.
- **Rollback image:** still kept on the host.
- **Evidence:** `work/reports/OPERATIONAL_PROGRESS_REPORT.md` §9; `work/reports/v0348_artifacts/v03411_update.log`;
  the deploy time is *memory only*.

## v03.4.10 (2026-11-25): Strategy Factory `techi-generator/5`

- **Commits:** release db9f9e2 (dev 5f90361); image `60568dbd`; deployed 23:39:45 UTC.
- **Schema:** 0013.
- **Change:** generator v5 adds explicit bounds for filters, exits, operands and text lengths. It fixes the Campaign-4
  refusals.
- **Evidence:** `work/reports/V03410_GENERATOR5_RELEASE.md`; `OPERATIONAL_PROGRESS_REPORT.md` §8.

## v03.4.9 (2026-11-25): premium research models

- **Commits:** release 8553d5d (dev `techi/v0349-premium` a3c403e); image `5000be51`; deployed 22:22 UTC.
- **Schema:** 0013.
- **Changes:** premium model registry (Fable 5.2), operator budget override, dashboard view and accounting, MT5
  reconcile fix (D1).
- **Base image:** the one-time base-image exception was extended to this digest.
- **Evidence:** `work/reports/V0349_PREMIUM_RELEASE_AND_CAMPAIGN4_PREVIEW.md`; `OPERATIONAL_PROGRESS_REPORT.md` §1.

## v03.4.8 (2026-11-25): MT5 account-switch safety, provenance (api) + gateway `33b6eb90`

- **api:** release 55220ed (dev `techi/v0348` 4efead0); image `0d6e0e31`; deployed 20:39:17 UTC.
- **gateway:**
  - image `33b6eb90` (dev `techi/v0348-gw` 89107cf);
  - deployed 21:50 UTC (C1–C4, attempt 2), with the merged server list;
  - IC Markets DEMO was activated at 22:06 UTC (C5).
- **Schema:** 0012 → **0013** (market snapshot provenance, additive).
- **Changes:**
  - F-01 single account-transition state;
  - F-03 failed-activation recovery;
  - F-04 DEMO server allowlist before credential decryption;
  - F-02 quote provenance;
  - risk decision checks size against broker margin and never raises to the minimum lot;
  - scheduler call reserve;
  - 27 Fusion degraded-provider tests.
- **Config approved at deploy:** daily AI limit 48; DeepSeek thinking off.
- **Evidence:**
  - `work/reports/V0348_PRODUCTION_DEPLOYMENT_REPORT.md`;
  - `V0348_RELEASE_CANDIDATE_AUDIT.md` §2;
  - `OPERATIONAL_PROGRESS_REPORT.md` §1.

## v03.4.7 (2026-11-25): localization, generator v4, Debian 13.8 base

- **Commits:** release 0fc6c5a (dev `techi/sf2c` 90babce); image `7c1909f6`; deployed 14:31:12 UTC (attempt 1).
- **Schema:** 0012.
- **Changes:**
  - complete Albanian localization and server message codes;
  - defects P-01..P-03 and others;
  - generator v4 (M5/M15/H1);
  - program-family DSR;
  - Debian 13.8 base under a one-time operator-approved exception.
- **Deploy note:** the script stopped after the switch on a false positive; the read-only checks passed.
- **Evidence:** `work/reports/V0347_PRODUCTION_DEPLOYMENT_REPORT.md`; `V0347_FINAL_RELEASE_AUDIT.md` §2;
  `BASE_IMAGE_POLICY_EXCEPTION_2026-11-25.md`.

## v03.4.6 (2026-11-25): v03.4.5 with review fixes

- **Commits:** release bfb73f9 (same change as `techi/sf2c` 76d49c1); image `6cb71663`; deployed 04:58 UTC with
  migration 0012.
- **Schema:** 0011 → **0012** (`strategy_assignments`, with a count-confirmed downgrade).
- **Changes:**
  - everything in v03.4.5;
  - the audit-chain deadlock fix (F-1);
  - the guarded 0012 downgrade (D-1).
- **ADR:** ADR-0020 (single-MT5 Strategy Router, record-only) was accepted.
- **Evidence:** `work/reports/AUTONOMOUS_PRODUCTION_SESSION_REPORT.md`; `AUTONOMOUS_REMEDIATION_REPORT.md`.

## v03.4.5 (2026-11-25): NEVER DEPLOYED (superseded by v03.4.6)

- **Commits:** release 644242e; image `34793f4e`.
- **Content:**
  - SEC-01, ENG-01, ENG-05;
  - seven-tab Strategy Factory;
  - M15/H1 research support;
  - single-MT5 Strategy Router (record-only).
- **Outcome:** the independent review gave NO-GO (F-1 HIGH, audit-chain deadlock on PostgreSQL).
- **Evidence:** `work/reports/V0345_INDEPENDENT_RELEASE_AUDIT.md`; A0 doc 02 row v03.4.5.

## v03.4.4 (2026-11-25): market-only Strategy Research

- **Commits:** release 8de03e1 (dev `techi/sf2c` 4dee917); image `53074f49`; deployed 01:16:03 UTC.
- **Schema:** 0011.
- **Change:** an IS-only market research snapshot (ADR-0019).
- **Known defect:** a date-dependent crypto contract test fails (also on v03.4.3).
- **Evidence:** `work/reports/V0344_PRODUCTION_DEPLOYMENT_REPORT.md`.

## v03.4.3 (2026-11-24): evidence integrity hotfix

- **Commits:** release 770e271 (dev afcdd8d); image `70901bdd`; deployed 23:46:04 UTC.
- **Schema:** 0011.
- **Change:** an integrity hotfix, then attestation of the known evidence-chain break at row 56 (attestation row 59).
- **Evidence:** `work/reports/V0343_PRODUCTION_DEPLOYMENT_REPORT.md`; `EVIDENCE_CHAIN_RECOVERY_REPORT.md`.

## v03.4.2 (2026-11-24): AI generator contract hotfix

- **Commits:** release 0f8ef93 (dev f38ef27); image `0660405d`; deployed 21:56:20 UTC.
- **Schema:** 0011.
- **Change:** a JSON answer schema for the generator.
- **Deploy note:** the script stopped after the switch on its own check bug; the read-only checks passed.
- **Evidence:** `work/reports/V0342_PRODUCTION_DEPLOYMENT_REPORT.md`.

## v03.4.1 (2026-11-24): research-integrity hotfix

- **Commits:** release a574373 (dev d6b3bef); image `795a269f`; deployed 20:29:21 UTC.
- **Schema:** 0011.
- **Change:** a research filter fix; `ai_research` was excluded from the pre-registration.
- **Evidence:** `work/reports/V0341_PRODUCTION_DEPLOYMENT_REPORT.md`.

## v03.4 (2026-11-24): AI Strategy Factory, Phases B, C and D

- **Commits:** release 1f4fae8; image `551db981`; deployed 19:31:20 UTC.
- **Schema:** 0010 → **0011** (factory campaigns).
- **Changes:** campaigns, generation runs, candidates, dynamic registry, lifecycle, campaign results.
- **Rollback image:** `techi/v033-compat` 1a1e916, image `31478f9e` (app rollback without a downgrade).
- **Evidence:** `work/reports/V034_PRODUCTION_DEPLOYMENT_REPORT.md`; `PHASE_B/C/D_COMPLETION_REPORT.md`.

## v03.3 (2026-11-24): backtest trial registration (Phase A)

- **Commits:** release 809fcb2; image `79e5d30e`, recorded as "engine absent".
- **Deployed:** 17:27 UTC (*memory only*). It was running before v03.4 (`V034_RELEASE_READINESS.md`).
- **Schema:** 0010.
- **Change:** trial registration with corrected DSR evidence.
- **Evidence:** `work/reports/PHASE_A_COMPLETION_AND_PLAN_B_F_2026-11-24.md`.

## v03.2 (2026-11-24): gate scenarios (C-19) and markup spread profile (C-16)

- **Commits:** release e92c42b; image `26be485d`; deployed about 16:01 UTC.
- **Schema:** 0010.
- **Change:** enables strategy v0.3.1.
- **Evidence:** `work/reports/BACKTEST_READY_FINAL_2026-11-24.md`.

## v03.1 (2026-11-24): evidence robustness

- **Commits:** release 04c53c1 (with c4f263e, 9047ac7); image `e49fb0e5`; deployed 15:07 UTC (*memory only*).
- **Schema:** 0010.
- **Changes:**
  - an over-long evidence source is refused, never cut;
  - streamed tick evidence;
  - rollback compatibility for newer formats.
- **Evidence:** `work/reports/BACKTEST_READINESS_2026-11-24.md`.

## v03 (2026-11-24): SF-2C execution-cost model

- **Commits:** release 861fcae; image `17b155f8`; deployed 12:16 UTC.
- **Schema:** 0010.
- **Changes:** v0.3 cost model, streamed spread profile, C-16 evidence.
- **Rollback line:** `techi/ic2b-compat` 606c23d.
- **Evidence:** image and date are *memory only*; NOT VERIFIED in a report.

## Before v03 (summary; mostly *memory only*)

| Date (2026) | Release / image | Content | Schema | Evidence |
|---|---|---|---|---|
| 11-23 | ic2b `e1ec8b45` (5a61efe) | IC Markets evidence per broker server | 0010 | *memory only* |
| 11-23 | SF-1 `9eaa52b0` (5265028); sf1d `c5c273e2` (d15499a); SF-2A `fef4d61f` (6445617); sf2d `f5d8758d` (4bcbb6c) | Strategy Factory format, registry, spread profile; indicators, MT5 exporter, C-07 evidence | 0010 | *memory only*; A0 doc 02 rows SF-1, SF-2A |
| 11-22 | 3.4a `f31d11fe`, 3.5 `4d732f33`, crypto phases 0/2/2c/2d (`eba6ce92`, `05a3123a`, `ee5d0161`, `49d07485`), AI spend `c894a161` | Binance public data, crypto PAPER, crypto strategy ledgers, AI spend estimate | 0007–0009 | *memory only*; A0 doc 02 §4.5 |
| 11-21 → 11-22 | UI v3, v3b, v3c, v3d (sq), v3e (live broker), v3g (logo + PWA, `dcd55cc5`) | Dashboard UI v3; PR #1 merged into `techi/development` (862d625) | 0006 | *memory only*; A0 doc 02 §4.4 |
| 11-21 | F18-C1 `ac9b6c91` (b81f00e) | PAPER close compare-and-set, exit evidence | 0006 | *memory only* |
| 11-19 | F17 `b2410d0e` (c709ac7), F17.1 `082b3b24` (a0ac1f8) | PAPER risk isolation, UTC clock. The "F17 final safe point" rule is now obsolete (M-22, OD-13 OPEN) | 0006 | *memory only*; A0 doc 02 rows F17, F17-BL |
| 11-17 → 11-19 | F1–F16 (MT5 page, UI-managed AI keys, MT5 DEMO accounts, Fusion quorum, egress filter, AI-signal PAPER) | First features on the on-prem stack | 0005–0006 | A0 doc 02 §4.4 |
| 11-16 → 11-17 | On-prem stack: edge `448b5f3` (D-59), PostgreSQL 18.7, MT5 under Wine (P2, 04c5b41) | One Hyper-V Ubuntu VM replaces the Linode / Windows-gateway plans | 0004a (NOT VERIFIED) | container start times in `work/reports/v0348_artifacts/v0349_update.log`; [DECISIONS](docs/phase-3/DECISIONS.md) D-59, D-60 |
| 11-14 → 11-16 | Phase 1, 2, 2.5, 3.1B, 3.2a, R4/R5, H1–H3 | Lockdown, read-only API + dashboard, security foundation, safety behind the locks (H3-D db03163) | 0001–0004a | `docs/phase-3/*REPORT*`, `PROGRESS.md`; A0 doc 02 §4.2–4.3 |
