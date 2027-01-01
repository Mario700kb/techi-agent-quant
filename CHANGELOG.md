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
- **Git tags:** 73 local tags on 2026-12-22 (27 `rc/*` release tags, 46 `archive/*` tags; 74 on `origin`). A release is
  identified by its commit, image digest and image label; the deployment record names them. *(Until Stage 3,
  2026-11-28, `git tag` was empty.)*
- **State and release status:** current state is in [docs/PROJECT_STATE.md](docs/PROJECT_STATE.md); release gates are
  in [docs/RELEASE_STATUS.md](docs/RELEASE_STATUS.md).

## v03.6.0-rc1 … v03.46.0-rc1 (2026-12-01 … 2026-12-31): one entry per deployment record

Generated on 2026-12-22 from [`docs/evidence/deploy/*_DEPLOYMENT.json`](docs/evidence/deploy/) and checked by hand on a
sample; the record is the authority for every detail (images, backups, QA, observation, rollback). Newest first. The
current production state is the generated block in [docs/PROJECT_STATE.md](docs/PROJECT_STATE.md).

- **Date:** UTC day of the deployment (from the record's pre-deployment backup or deployment time).
- **Commit:** the release commit the images were built from.
- **Migration:** as stated in the record; "not stated" means the record names none.
- **Scope:** the record's `release` text, shortened; where the record names only the version, the RELEASE_STATUS §6
  heading or the release commit's subject (quoted).
- **Approval:** the date of the written operator approval quoted in the record (`approval`, `authorization` or
  `authorized_by`); the full wording is in the record.
- Operations that are not deployments (activations, host operations, storage cleanup) are recorded in the same folder,
  e.g. [the Scalping protocol 4 activation of 2026-12-22](docs/evidence/deploy/SCALPING_P4_ACTIVATION_2026-12-22.json),
  [the larger partition of the scalping terminal of 2026-12-24](docs/evidence/deploy/TERMINAL_EA_STORAGE_2026-12-24.json),
  [the MT5 gateway `437a684d` on both terminals of 2026-12-31](docs/evidence/deploy/GATEWAY_437a684d_2026-12-31.json),
  [the activation of Scalping protocol 7 as a technical experiment](docs/evidence/deploy/SCALPING_P7_ACTIVATION_2026-12-31.json),
  [the host outage and the terminal repair of 2026-12-28](docs/evidence/deploy/HOST_OUTAGE_2026-12-28.json).

| Release | Date (UTC) | Commit | Migration | Scope | Approval | Record |
|---|---|---|---|---|---|---|
| v03.46.0-rc1 | 2026-12-31 | `8f04427` | none (0028) | The real state of the gold market instead of holiday dates: Scalping protocols 4 to 7 follow the broker's hours and the word of their own terminal, unknown blocks with its reason; state and reason on Scalping, Intraday and in the assistant; API, dashboard `89b34273a49f` | operator, 2026-12-31 | [V03460_RC1](docs/evidence/deploy/V03460_RC1_DEPLOYMENT.json) |
| v03.45.0-rc2 | 2026-12-31 | `f646329` | none (0028) | Edge discovery, cycle 2: what the platform knows about an idea (cost, closed families, reasons of a refusal), criteria of a hypothesis before its strategy, T2 recorded as NO-GO; Scalping protocol 7 offered, not activated: no entry at a price from before its decision; ticks of the future refused, event replay corrected; API, dashboard `b867cda912dc` | operator, 2026-12-31 | [V03450_RC2](docs/evidence/deploy/V03450_RC2_DEPLOYMENT.json) |
| v03.44.0-rc1 | 2026-12-30 | `e4d8836` | none (0028) | Tool calls of the AI assistant: up to 12 studies in one call with filters, calls of one answer and kept calls for recommendations as settings, an analysis cut short goes on by the operator's click; result of the feasibility map in the register; API, dashboard `67126553984a` | operator, 2026-12-30 | [V03440_RC1](docs/evidence/deploy/V03440_RC1_DEPLOYMENT.json) |
| v03.43.0-rc1 | 2026-12-29 | `fd139eb` | none (0028) | Research intelligence, cycle 1: MFE/MAE of every new backtest as a diagnosis; the recorded studies, the baseline and what is new on the card before a strategy is written; the judging code corrected (L1 to L6); T1 recorded as NO-GO; API, research worker and engine, dashboard `f3c994f991c2` | operator, 2026-12-30 local time | [V03430_RC1](docs/evidence/deploy/V03430_RC1_DEPLOYMENT.json) |
| v03.42.0-rc1 | 2026-12-29 | `2e53f82` | none (0028) | First improvement cycle: the assistant's five recommendations audited and followed to a measurement; one rule for the reason of a refusal; Scalping pauses keep limit, value and cause; failed provider calls by kind; one real backup restored in isolation by the operator; API, dashboard `77fa9ed41485` | operator, 2026-12-29 | [V03420_RC1](docs/evidence/deploy/V03420_RC1_DEPLOYMENT.json) |
| v03.41.0-rc1 | 2026-12-28 | `2329859` | none (0028) | AI Control Center: isolated drafts, one approval for register and test, progress and result in the same chat, whole periods instead of the last 30 positions, 74 recorded studies, recommendations with outcome, review of a session, quotas in the settings; the open drawer never covers a stop on a desktop or tablet; API, dashboard `66b429ce58e7` | operator, 2026-12-29 local time | [V03410_RC1](docs/evidence/deploy/V03410_RC1_DEPLOYMENT.json) |
| v03.40.0-rc1 | 2026-12-28 | `54c1987` | 0028 | Global AI assistant: one AI button with a drawer on every page, Settings page, 22 typed tools, approvals with password and code; the official Claude Code in a container of its own with the operator's subscription, no paid API use; API, dashboard `3819c5abde8a`, new container | operator, 2026-12-28 | [V03400_RC1](docs/evidence/deploy/V03400_RC1_DEPLOYMENT.json) |
| v03.39.0-rc1 | 2026-12-28 | `342a393` | none (0027) | AI & Fusion, Controls in six sections; progress and recorded results of the OD-07 scorecard shown read-only, written every hour by the host command; API and dashboard `e7ee46c19e7c` | operator, 2026-12-27 | [V03390_RC1](docs/evidence/deploy/V03390_RC1_DEPLOYMENT.json) |
| v03.38.1-rc1 | 2026-12-27 | `c56bf7e` | none (0027) | OD-07 decided for the A7 decision scorecard only: the continuous measurement of the five agents is registered (protocol 5) and starts with the session of 2026-12-27 22:00 UTC; API only | operator, 2026-12-27 | [V03381_RC1](docs/evidence/deploy/V03381_RC1_DEPLOYMENT.json) |
| v03.38.0-rc2 | 2026-12-27 | `1fb7916` | none (0027) | A probability of a rise in every gold answer, read by the closed scorecard only (OD-56); corrected Intraday statistics; mechanism classifier 4 and 7 swap nights in API, worker and engine; a badly written probability never costs a vote; research images without Perl; API, dashboard `04d3cf5d3dfe`, research worker and engine | operator, 2026-12-27 | [V03380_RC2](docs/evidence/deploy/V03380_RC2_DEPLOYMENT.json) |
| v03.37.1-rc1 | 2026-12-26 | `820577b` | none (0027) | Market context 2: the agents read what the release calendar leaves out, and the first hour of the week is no longer called stale; the R of a PAPER trade belongs to the fused decision, no win rate for one agent; scorecard protocol 4 (closed, OD-07); API, dashboard `6589dc54b84d` | operator, 2026-12-26 | [V03371_RC1](docs/evidence/deploy/V03371_RC1_DEPLOYMENT.json) |
| v03.37.0-rc1 | 2026-12-26 | `3b26a5e` | none (0027) | Market, COMEX and decision intelligence (OD-53): the Intraday agents get sessions, M15/H1/H4 trend, dollar, silver and the release calendar (`TECHI_MARKET_CONTEXT=1`); statistics of the agents by version; COMEX stays closed for real data; API, dashboard `e57c78876c64` | operator, 2026-12-26 | [V03370_RC1](docs/evidence/deploy/V03370_RC1_DEPLOYMENT.json) |
| v03.36.1-rc1 | 2026-12-25 | `6997d99` | none (0027) | techi-generator/9 answers in a schema the provider accepts (`techi-wire-v9/2`; rc-0060 was refused); API and research worker | operator, 2026-12-25 | [V03361_RC1](docs/evidence/deploy/V03361_RC1_DEPLOYMENT.json) |
| v03.36.0-rc1 | 2026-12-25 | `50f6c3e` | none (0027) | techi-generator/9: learning by mechanism across timeframes, feasibility checks before cost, explained empty slots; API, dashboard `7c3ee1da68e3` and research worker | operator, 2026-12-25 | [V03360_RC1](docs/evidence/deploy/V03360_RC1_DEPLOYMENT.json) |
| v03.35.0-rc1 | 2026-12-24 | `f443a31` | none (0027) | A closed market is no alarm, no bar read and no start (SCH-1..3); holiday closure of gold; host health check; dashboard `c17840fa353d`; terminal *****361 on the gateway image of *****870; history limit of *****870 raised to 1,200,000 bars | operator, 2026-12-25 | [V03350_RC1](docs/evidence/deploy/V03350_RC1_DEPLOYMENT.json) |
| v03.34.2-rc1 | 2026-12-24 | `09fb552` | none (0027) | The campaign page counts N_raw and N_sel without the ledger's statistics, and a heavy page no longer slows a Scalping pass; API only | operator, 2026-12-24 | [V03342_RC1](docs/evidence/deploy/V03342_RC1_DEPLOYMENT.json) |
| v03.34.1-rc1 | 2026-12-24 | `857735c` | none (0027) | Scalping protocol 6 trades the shortened session of 24 December 2026 until 18:00 UTC (OD-52); dashboard `e2130877b093` | operator, 2026-12-24 | [V03341_RC1](docs/evidence/deploy/V03341_RC1_DEPLOYMENT.json) |
| v03.34.0-rc1 | 2026-12-24 | `eddf0bd` | none (0027) | Scalping protocol 6 offered: quicker M5 trend, 30-minute context, checked entry price (OD-52); Intraday request states the closest stop per side and reminds two agents of the HOLD reason (OD-51); dashboard `ebd83d9cc36e` | operator, 2026-12-24 | [V03340_RC1](docs/evidence/deploy/V03340_RC1_DEPLOYMENT.json) |
| v03.33.0-rc1 | 2026-12-23 | `3774730` | none (0027) | Intraday (OD-51): usable NVIDIA answers and a pause after three permanent errors, live entry rules and HOLD reasons in the request, a reserve plan through the same checks; a drawdown throttle of 0 refuses; lesson policy 3 (results without the market's own move; api only; the research worker, which writes the lessons into a generation request, followed on 2026-12-24: [record](docs/evidence/ops/RESEARCH_WORKER_20261224.json)); dashboard `63051850ff0a` | operator, 2026-12-23 | [V03330_RC1](docs/evidence/deploy/V03330_RC1_DEPLOYMENT.json) |
| v03.32.1-rc1 | 2026-12-23 | `3885310` | none (0027) | Scalping PAPER protocol 5 can be activated without a coverage history (OD-49); activated by the operator at 16:02 UTC; dashboard `26105d99a974` | operator, 2026-12-23 | [V03321_RC1](docs/evidence/deploy/V03321_RC1_DEPLOYMENT.json) |
| v03.32.0-rc1 | 2026-12-23 | `96fcfec` | none (0027) | Scalping PAPER protocol 5: the operator's own risk values (OD-49), offered, not activated; dashboard `082843903eb7` | operator, 2026-12-23 | [V03320_RC1](docs/evidence/deploy/V03320_RC1_DEPLOYMENT.json) |
| v03.31.1-rc1 | 2026-12-23 | `3169a16` | none (0027) | the scheduler modes wait while the market is closed, the HOLD reason names the deciding rule, opposite-signal PAPER exits keep their quote evidence; API only | operator, 2026-12-23 | [V03311_RC1](docs/evidence/deploy/V03311_RC1_DEPLOYMENT.json) |
| v03.31.0-rc1 | 2026-12-22 | `d11f977` | none (0027) | display views of the heavy dashboard reads (B14-B16), the scheduled-analysis daily maximum 1-100 with a quota check, the next Scalping configuration prepared during an experiment; dashboard `5b9c56ab352b` (commit `c22a89b`) | operator, 2026-12-21 | [V03310_RC1](docs/evidence/deploy/V03310_RC1_DEPLOYMENT.json) |
| v03.30.0-rc1 | 2026-12-21 | `6e2e490` | none (0027) | scalping study in Strategy Research, independent dashboard; dashboard V3.1 releases `cf4847743fa6`, `5135fae629fd` and `42c517e65c2c` (UI only) | operator, 2026-12-21 | [V03300_RC1](docs/evidence/deploy/V03300_RC1_DEPLOYMENT.json) |
| v03.29.0-rc1 | 2026-12-21 | `5b3f341` | none (0027) | Scalping protocol 4 offered, not activated; its shadow observation | operator, 2026-12-21 | [V03290_RC1](docs/evidence/deploy/V03290_RC1_DEPLOYMENT.json) |
| v03.28.1-rc1 | 2026-12-20 | `8827740` | none (0027_account_type_ea_magic) | the overview shows Scalping beside Intraday PAPER; gateway and settings of v03.28.0-rc1 unchanged | operator, 2026-12-20 | [V03281_RC1](docs/evidence/deploy/V03281_RC1_DEPLOYMENT.json) |
| v03.28.0-rc1 | 2026-12-20 | `71561b5` | none (0027_account_type_ea_magic) | live ticks of the scalping terminal are read and measured; scalping protocol 3 is not offered; MT5 gateway MT-3 + MT-4 on `ea-scalping` | operator, 2026-12-20 | [V03280_RC1](docs/evidence/deploy/V03280_RC1_DEPLOYMENT.json) |
| v03.27.0-rc3 | 2026-12-20 | `8be9bd8` | 0027_account_type_ea_magic, applied with the owner role … | two terminals, two engines: OD-46, OD-47; an Intraday emergency stop of its own | operator, 2026-12-19 | [V03270_RC3](docs/evidence/deploy/V03270_RC3_DEPLOYMENT.json) |
| v03.26.3-rc1 | 2026-12-19 | `1fc897f` | none (0026_scalping_paper) | both terminals watched, honest chart prices: MT-1, CH-1 | operator, 2026-12-19 | [V03263_RC1](docs/evidence/deploy/V03263_RC1_DEPLOYMENT.json) |
| v03.26.2-rc1 | 2026-12-19 | `076bf10` | none (0026_scalping_paper) | maintenance, AQ #14, #15, #16, #18, #30 | operator, 2026-12-19 | [V03262_RC1](docs/evidence/deploy/V03262_RC1_DEPLOYMENT.json) |
| v03.26.1-rc1 | 2026-12-19 | `958da47` | none (0026_scalping_paper) | Phase B: the corrected rule for prices after a quote gap, and the server permission for Scalping Experimental PAPER; NOT activated | operator, 2026-12-19 | [V03261_RC1](docs/evidence/deploy/V03261_RC1_DEPLOYMENT.json) |
| v03.26.0-rc1 | 2026-12-19 | `b8f2501` | 0025_nvidia_agent -> 0026_scalping_paper: five new tables … | Phase A: the isolated Scalping Experimental PAPER code and its five empty tables, deployed OFF and not allowed; provider isolation for scheduled runs | operator, 2026-12-19 | [V03260_RC1](docs/evidence/deploy/V03260_RC1_DEPLOYMENT.json) |
| primary MT5 gateway (with v03.25.0-rc1) | 2026-12-18 | `8ae453d` | not stated | D3 clock correction on the primary MT5 gateway (gateway commit `3423d23`); host maintenance | operator, 2026-12-18 | [V03250_WEEKEND1](docs/evidence/deploy/V03250_WEEKEND1_DEPLOYMENT.json) |
| v03.25.0-rc1 | 2026-12-17 | `8ae453d` | not stated | NVIDIA as a provider and fifth research agent of its own, deployed disabled: no NVIDIA account exists; explicit regime rule for five valid answers (3 … | operator, 2026-12-17 | [V03250_RC1](docs/evidence/deploy/V03250_RC1_DEPLOYMENT.json) |
| v03.24.1-rc1 | 2026-12-16 | `8310682` | not stated | AI Fusion 2.1.1 corrective release: bounded memory of the research, diagnostics and balance reads with identical results, the protection rule of … | operator, 2026-12-16 | [V03241_RC1](docs/evidence/deploy/V03241_RC1_DEPLOYMENT.json) |
| v03.24.0-rc1 | 2026-12-15 | `50f0c4b` | not stated | AI Fusion 2.1: position intelligence inside the scheduled AI request for all four agents, controlled activation with one operator approval and … | operator, 2026-12-15 | [V03240_RC1](docs/evidence/deploy/V03240_RC1_DEPLOYMENT.json) |
| v03.23.0-rc1 | 2026-12-15 | `0b02fb7` | not stated | AI Fusion 2.0 and intelligent trade management: dashboard AI Fusion overview, decision funnel, position intelligence, local plans, performance and … | operator, 2026-12-15 | [V03230_RC1](docs/evidence/deploy/V03230_RC1_DEPLOYMENT.json) |
| v03.22.0-rc1 | 2026-12-15 | `dafe6ff` | not stated | overnight observability and research recovery: unified execution monitor techi-execution-monitor/1 (/monitor, /monitor/active, header indicator … | operator, 2026-12-15 | [V03220_RC1](docs/evidence/deploy/V03220_RC1_DEPLOYMENT.json) |
| v03.21.2-rc1 | 2026-12-14 | `1caa2c4` | not stated | R013-EV execution workflow closure: confirmatory_exec techi-g4c-exec/1 - look-preflight / fresh-TOTP look authorization with the exact identities … | operator, 2026-12-14 | [V03212_RC1](docs/evidence/deploy/V03212_RC1_DEPLOYMENT.json) |
| v03.21.1-rc1 | 2026-12-14 | `007d93f` | not stated | R013 final readiness: G4-C binding = the operator's activation record (research_g4c_activation; fresh password + TOTP; pinned acceptance a7ac9b28... … | operator, 2026-12-14 | [V03211_RC1](docs/evidence/deploy/V03211_RC1_DEPLOYMENT.json) |
| v03.21.0-rc1 | 2026-12-14 | `f3abf23` | not stated | Master Confirmatory Implementation: reserved confirmatory span E techi-confirm-span/1 (2010-01-01..2017-12-01, embargo to 2018-01-01; techi-span/1 … | operator, 2026-12-14 | [V03210_RC1](docs/evidence/deploy/V03210_RC1_DEPLOYMENT.json) |
| v03.20.0-rc1 | 2026-12-14 | `90d3d5c` | not stated | Master Alpha Implementation: G4 inputs techi-trial-accounting/3 (canonical evolution series, selection variance at the candidate's T); Dukascopy … | operator, 2026-12-14 | [V03200_RC1](docs/evidence/deploy/V03200_RC1_DEPLOYMENT.json) |
| v03.19.3-rc1 | 2026-12-14 | `897f297` | not stated | Research 012 protocol integrity: explicit paired randomness techi-pairing/1 independent of the campaign key; independent context stream and the … | operator, 2026-12-14 | [V03193_RC1](docs/evidence/deploy/V03193_RC1_DEPLOYMENT.json) |
| v03.19.2-rc1 | 2026-12-14 | `c1e30a9` | not stated | Market Intelligence final integration: immutable techi-feature-file/1 delivered to the research sandbox (job features sha, worker staging, launcher … | operator, 2026-12-14 | [V03192_RC1](docs/evidence/deploy/V03192_RC1_DEPLOYMENT.json) |
| v03.19.1-rc1 | 2026-12-14 | `68bbe49` | not stated | Market Intelligence completion: common eligibility floor min_history_bars (MI-02), paired-arm independent random streams (MI-01), multi-series … | operator, 2026-12-14 | [V03191_RC1](docs/evidence/deploy/V03191_RC1_DEPLOYMENT.json) |
| v03.19.0-rc1 | 2026-12-13 | `d0c8513` | not stated | Market Intelligence P0/P1 + zero-cost P2 infrastructure: development folds techi-dev-folds/1 and diagnostics techi-dev-diagnostics/1 (non-gating) … | operator, 2026-12-14 | [V03190_RC1](docs/evidence/deploy/V03190_RC1_DEPLOYMENT.json) |
| v03.18.0-rc1 | 2026-12-13 | `28465c7` | not stated | Strategy Factory 2.2 + master remediation of the 2026-12-13 independent audit: financing-aware random nulls techi-benchmark-financing/1 … | operator, 2026-12-13 | [V03180_RC1](docs/evidence/deploy/V03180_RC1_DEPLOYMENT.json) |
| v03.17.1-rc1 | 2026-12-13 | `7b20fec` | not stated | Strategy Factory 2.1.1 corrective release after Research 010 / rc-0043: finalist admission rule techi-sf21-finalist-rule/1 (F2) and behavioural … | operator, 2026-12-13 | [V03171_RC1](docs/evidence/deploy/V03171_RC1_DEPLOYMENT.json) |
| v03.17.0-rc1 | 2026-12-13 | `712c4f0` | not stated | Strategy Factory 2.1: edge-aware screening fitness techi-sf2-fitness/2 opt-in per campaign, finalist-aware version allocation (RC-0042 fix) … | operator, 2026-12-12 | [V03170_RC1](docs/evidence/deploy/V03170_RC1_DEPLOYMENT.json) |
| v03.16.0-rc2 | 2026-12-12 | `e4d4730` | not stated | historical calendar techi-xau-holiday-closures/4, G11/G14 validation workflow, frozen V1/V2 protocol, validation span V eligible and validation … | operator, 2026-12-12 | [V03160_RC2](docs/evidence/deploy/V03160_RC2_DEPLOYMENT.json) |
| v03.15.2-rc1 | 2026-12-12 | `1613174` | not stated | read-only historical date-range export GET /bars/{symbol}/range in the MT5 gateway; deployed to the EA terminal service mt5-ea ONLY; api, worker … | operator, 2026-12-12 | [V03152_RC1](docs/evidence/deploy/V03152_RC1_DEPLOYMENT.json) |
| v03.15.1-rc1 | 2026-12-12 | `d7eb9bf` | not stated | Strategy Factory 2.0 corrections: screening uses the campaign's evaluation gap policy source_minutes/1, live N_raw / N_sel, research director and … | operator, 2026-12-12 | [V03151_RC1](docs/evidence/deploy/V03151_RC1_DEPLOYMENT.json) |
| v03.15.0-rc1 | 2026-12-12 | `f04cb3f` | not stated | Strategy Factory 2.0: local algorithmic research, batched screening, evolution controller, research director, conservative trial accounting; api + … | operator, 2026-12-12 | [V03150_RC1](docs/evidence/deploy/V03150_RC1_DEPLOYMENT.json) |
| v03.14.1-rc1 | 2026-12-12 | `4ec8d4c` | not stated | hotfix rc-0035: techi-wire-v8/1 provider response contract for techi-generator/8, honest AI cost reporting, generation-failure summary, no … | operator, 2026-12-12 | [V03141_RC1](docs/evidence/deploy/V03141_RC1_DEPLOYMENT.json) |
| v03.14.0-rc1 | 2026-12-11 | `b79c0b3` | not stated | Research Intelligence program: campaign allocation and continuation defects D-1..D-6, techi-strategy/3 Python research engine capabilities, regime / … | operator, 2026-12-12 | [V03140_RC1](docs/evidence/deploy/V03140_RC1_DEPLOYMENT.json) |
| v03.13.4-rc1 | 2026-12-11 | `478c699` | not stated | operational release: H8 native research executor EX5 accepted as research_executor; api only; worker, sandbox, mt5, proxy, postgres unchanged; no … | operator, 2026-12-11 | [V03134_RC1](docs/evidence/deploy/V03134_RC1_DEPLOYMENT.json) |
| v03.13.3-rc1 | 2026-12-10 | `aec6bf9` | not stated | System Health corrective: host health backup_offsite check + Backup & Recovery status record, option A; api + host tools; worker, sandbox, mt5, proxy … | operator, 2026-12-10 | [V03133_RC1](docs/evidence/deploy/V03133_RC1_DEPLOYMENT.json) |
| v03.13.2-rc1 | 2026-12-09 | `757a862` | 0021_trading_terminals -> 0022_campaign_jobs | campaign-list trial accounting memo + P1-10 campaign_jobs, migration 0022; api + worker; sandbox, mt5, proxy unchanged | operator, 2026-12-09 | [V03132_RC1](docs/evidence/deploy/V03132_RC1_DEPLOYMENT.json) |
| v03.13.1-rc1 | 2026-12-09 | `f5a47f4` | not stated | lifecycle recovery consistency + campaign wizard + P1-07; api + worker; sandbox, mt5 gateway, postgres, proxy unchanged | operator, 2026-12-09 | [V03131_RC1](docs/evidence/deploy/V03131_RC1_DEPLOYMENT.json) |
| v03.13.0-rc1 | 2026-12-09 | `d7f39f1` | not stated | overnight wave: api + worker; sandbox v03.12.6-rc1 unchanged; mt5 gateway and Tier 2 host tooling deferred | operator, 2026-12-09 | [V03130_RC1](docs/evidence/deploy/V03130_RC1_DEPLOYMENT.json) |
| v03.12.9-rc1 | 2026-12-08 | `7f647f0` | not stated | AQ #30 learning performance: api + worker; sandbox v03.12.6-rc1 unchanged | operator, 2026-12-08 | [V03129_RC1](docs/evidence/deploy/V03129_RC1_DEPLOYMENT.json) |
| v03.12.8-rc1 | 2026-12-08 | `a942074` | not stated | Wave 2: api + worker; sandbox v03.12.6-rc1 unchanged; release commit "fix(release): delivery plan rebuilds the research worker when maq-api code it … | operator, 2026-12-08 | [V03128_RC1](docs/evidence/deploy/V03128_RC1_DEPLOYMENT.json) |
| v03.12.7-rc1 | 2026-12-08 | `2c1c5e9` | not stated | api + worker; sandbox v03.12.6-rc1 unchanged; release commit "fix(research): a recovery re-runs failed robustness jobs as attempt N (recovery scope … | operator, 2026-12-08 | [V03127_RC1](docs/evidence/deploy/V03127_RC1_DEPLOYMENT.json) |
| v03.12.6-rc1 | 2026-12-08 | `60aae51` | not stated | sandbox only: holiday calendar v3; release commit "feat(research): holiday calendar v3 - 2020-01-20 MLK early close documented (AQ #29)" | operator, 2026-12-08 | [V03126_RC1](docs/evidence/deploy/V03126_RC1_DEPLOYMENT.json) |
| v03.12.5-rc1 | 2026-12-08 | `6e21808` | not stated | api + worker + sandbox; release commit "feat(research): WA-1 design R - source-minute gaps and partial-bucket exit evaluation (techi-aggregate/2) (AQ … | operator, 2026-12-08 | [V03125_RC1](docs/evidence/deploy/V03125_RC1_DEPLOYMENT.json) |
| v03.12.4-rc1 | 2026-12-08 | `e9c12e8` | not stated | api + worker; sandbox v03.12.1-rc1 unchanged; release commit "fix(research): candidate verdict never shows 'qualified' while robustness is incomplete … | operator, 2026-12-08 | [V03124_RC1](docs/evidence/deploy/V03124_RC1_DEPLOYMENT.json) |
| v03.12.3-rc1 | 2026-12-07 | `ffa1d64` | not stated | api + worker; sandbox v03.12.1-rc1 unchanged; release commit "fix(research): a job another campaign withdrew is recoverable (rc-0023); own … | not in the record | [V03123_RC1](docs/evidence/deploy/V03123_RC1_DEPLOYMENT.json) |
| v03.12.0-rc1 | 2026-12-07 | `cb14040` | none (schema 0021_trading_terminals before and after) | release commit "feat(research): native interpreter executes spread gate and both rollover rules; canonical indicator rule" | operator, 2026-12-07 | [V03120_RC1](docs/evidence/deploy/V03120_RC1_DEPLOYMENT.json) |
| v03.11.0-rc1 | 2026-12-07 | `3548c79` | not stated | overnight sprint consolidation | operator, 2026-12-07 | [V03110_RC1](docs/evidence/deploy/V03110_RC1_DEPLOYMENT.json) |
| v03.10.1-rc1 | 2026-12-07 | `e4c5cc1` | not stated | H9 dataset compatibility | operator, 2026-12-07 | [V03101_RC1](docs/evidence/deploy/V03101_RC1_DEPLOYMENT.json) |
| v03.10.0-rc1 | 2026-12-06 | `730cff1` | not stated | hybrid research H2-H6 | operator, 2026-12-06 | [V03100_RC1](docs/evidence/deploy/V03100_RC1_DEPLOYMENT.json) |
| v03.9.8-rc1 | 2026-12-06 | `7ed4696` | not stated | AI improvement failure recovery | operator, 2026-12-06 | [V0398_RC1](docs/evidence/deploy/V0398_RC1_DEPLOYMENT.json) |
| v03.9.7-rc1 | 2026-12-05 | `25ce5b1` | not stated | research evolution corrections D1-D5 | operator, 2026-12-05 | [V0397_RC1](docs/evidence/deploy/V0397_RC1_DEPLOYMENT.json) |
| v03.9.6-rc2 | 2026-12-05 | `2bb2006` | not stated | research continuation; campaign AI ceiling 25 USD | operator, 2026-12-05 | [V0396_RC2](docs/evidence/deploy/V0396_RC2_DEPLOYMENT.json) |
| v03.9.5-rc2 | 2026-12-05 | `c4d292c` | not stated | adaptive AI output budget | operator, 2026-12-05 | [V0395_RC2](docs/evidence/deploy/V0395_RC2_DEPLOYMENT.json) |
| v03.9.5-rc1 | 2026-12-05 | `84607f7` | not stated | research intelligence | operator, 2026-12-05 | [V0395_RC1](docs/evidence/deploy/V0395_RC1_DEPLOYMENT.json) |
| v03.9.4-rc1 … rc5 | 2026-12-04/05 | `bfd093b` (rc1) … `609bc9a` (rc5) | not stated | rc1; rc2 paid generation activation; rc3 campaign creation hotfix; rc4 worker gate, INCONCLUSIVE, hide cancelled; rc5 rc-0012 generation incident | operator, 2026-12-04 | [V0394](docs/evidence/deploy/V0394_DEPLOYMENT.json) |
| v03.9.3-rc2 | 2026-12-04 | `1a593ec` | not stated | release commit "B3 rc-0002 corrective: timeframe resolution, documented holiday closures, outcome semantics, recovery (v03.9.3-rc2)" | operator, 2026-12-04 | [V0393_RC2](docs/evidence/deploy/V0393_RC2_DEPLOYMENT.json) |
| v03.9.3-rc1 | 2026-12-04 | `57d790d` | not stated | release commit "Automated strategy lifecycle: G2 in the research engine, persistent campaigns, learning loop, exploratory PAPER adapter" | operator, 2026-12-04 | [V0393_RC1](docs/evidence/deploy/V0393_RC1_DEPLOYMENT.json) |
| v03.9.2-rc1 | 2026-12-04 | `91c15a4` | not stated | release commit "G4 qualification: techi-trial-accounting/2, session calendar, stage policy (OD-39..OD-42)" | operator, 2026-12-04 | [V0392_RC1](docs/evidence/deploy/V0392_RC1_DEPLOYMENT.json) |
| v03.9.1-rc1 | 2026-12-04 | `27ee76a` | not stated | release commit "Research operational completion: named dashboard inputs, Standard costs, host launcher" | operator, 2026-12-04 | [V0391_RC1](docs/evidence/deploy/V0391_RC1_DEPLOYMENT.json) |
| research worker (OD-09) | 2026-12-04 | `97355f8` | not stated | release commit "OD-09: production research worker (control plane loop, input staging, compose, limits)" | operator, 2026-12-04 | [OD09_RESEARCH_WORKER](docs/evidence/deploy/OD09_RESEARCH_WORKER_DEPLOYMENT.json) |
| v03.9.0-rc3 | 2026-12-04 | `56849cf` | not stated | release commit "A6/B4: research engine runs approved third-party bars with modeled costs, fail closed" | operator, 2026-12-04 | [V0390_RC3](docs/evidence/deploy/V0390_RC3_DEPLOYMENT.json) |
| v03.8.0-rc2 | 2026-12-02 | `7a4b82c` | not stated | release commit "fix(a5): diagnose native evidence with MT5 direction codes (1 / -1)" | operator, 2026-12-02 | [V0380_RC2](docs/evidence/deploy/V0380_RC2_DEPLOYMENT.json) |
| v03.8.0-rc1 | 2026-12-02 | `d0a9fbf` | not stated | release commit "docs: A5 complete (OD decisions, methodology, validator dev test, state)" | operator, 2026-12-02 | [V0380_RC1](docs/evidence/deploy/V0380_RC1_DEPLOYMENT.json) |
| v03.7.3-rc3 | 2026-12-02 | `e546a35` | not stated | release commit "v03.7.3: primary's binding follows its activation once observed live" | operator, 2026-12-02 | [V0373_RC3](docs/evidence/deploy/V0373_RC3_DEPLOYMENT.json) |
| v03.7.3-rc2 | 2026-12-02 | `1e23cf9` | not stated | release commit "fix(v03.7.3): primary's connection phase comes from its activation" | operator, 2026-12-02 | [V0373_RC2](docs/evidence/deploy/V0373_RC2_DEPLOYMENT.json) |
| v03.7.3-rc1 | 2026-12-02 | `769e324` | not stated | release commit "v03.7.3: terminal account status reconciliation and connection phases" | operator, 2026-12-02 | [V0373_RC1](docs/evidence/deploy/V0373_RC1_DEPLOYMENT.json) |
| v03.7.2-rc1 | 2026-12-02 | `9eb307a` | not stated | release commit "One place to connect MT5 accounts: terminal tabs and a single connect (v03.7.2 dev)" | operator, 2026-12-02 | [V0372_RC1](docs/evidence/deploy/V0372_RC1_DEPLOYMENT.json) |
| v03.7.1-rc1 | 2026-12-02 | `fa3d95f` | not stated | release commit "v03.7.1 development: dashboard account management per terminal, lifecycle service, retry control, redaction" | operator, 2026-12-02 | [V0371_RC1](docs/evidence/deploy/V0371_RC1_DEPLOYMENT.json) |
| v03.7.0-rc1 | 2026-12-01/02 | `c64440d` | 0021_trading_terminals | release commit "v03.7.0 development: read-only deal history, second terminal package, ADR-0022 (#21)" | operator, 2026-12-02 | [V0370_RC1](docs/evidence/deploy/V0370_RC1_DEPLOYMENT.json) |
| v03.6.1-rc1 | 2026-12-01 | `abdd107` | 0020_research_evidence (unchanged; no migration) | research overlay added; schema unchanged | not in the record | [V0361_RC1](docs/evidence/deploy/V0361_RC1_DEPLOYMENT.json) |
| v03.6.0-rc1 | 2026-12-01 | `79889b8` | 0020_research_evidence | release commit "UI-4 research dashboard, OD-10 promotion switch, attribution foundation" | operator, 2026-12-01 | [V0360_RC1](docs/evidence/deploy/V0360_RC1_DEPLOYMENT.json) |

## v03.5.0-ui1-perf1-rc1 (2026-11-30): dashboard freeze fix, part 1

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

## v03.5.1 RC (prepared 2026-11-26; shipped through the development line)

- **State (checked 2026-12-22):** the v03.5.1 RC was never built or deployed as its own release, but Part A `274f05c`,
  Part B `d06a66b` and the release tip `1a21bd9` are ancestors of the v03.6.0-rc1 release commit `79889b8` and of
  `techi/development`, so every production image from v03.6.0-rc1 on contains them. Migration `0018_strategy_promotion` is below the production schema head. Whether
  promotion is switched on is a separate setting. The text below is the record of 2026-11-26.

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

## v03.5.0 (2026-11-26): EA control plane (API superseded by v03.5.0-ui1-rc2; gateway superseded by later gateway deployments)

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
