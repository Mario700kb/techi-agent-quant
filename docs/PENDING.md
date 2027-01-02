# Pending work: Agent Quant and Gold Bot programme

**Date:** 2026-11-28 · **Status:** planning document. It approves nothing.
- **Roadmap:** [roadmap/README.md](roadmap/README.md)
- **Critical path and gates:** [roadmap/CRITICAL_PATH.md](roadmap/CRITICAL_PATH.md)
- **Machine-readable:** [roadmap/PHASE_REGISTRY.json](roadmap/PHASE_REGISTRY.json)
- **Decisions:** [phase-3/DECISIONS.md](phase-3/DECISIONS.md). The A0 source is `work/a0-full-system-audit/19_OPERATOR_DECISION_REGISTER.md`.

**Ground rules:**
- The decision register records approvals and their scope. OD-25 A covers Wave 1 local code and synthetic tests.
- A0 is a **PASS with waivers**: the waiver of I-01, I-03 and I-04 was granted on 2026-11-30 ([DECISIONS](phase-3/DECISIONS.md#operator-decisions-2026-12-11), "Record correction (2026-12-11)").
- **A2, A1 D3 and A8 UI-1 have started.** Their Wave 1 implementations are integrated in development. **B5 is BLOCKED**.
- **Locks are unchanged:**
  - `BROKER_WRITES_LOCKED=True`;
  - MANUAL and AUTO DEMO writes False;
  - REAL locked;
  - autonomous DEMO locked.

> **State 2026-12-19.** Production and releases: [PROJECT_STATE.md](PROJECT_STATE.md). Decisions and what is already implemented:
> [DECISIONS.md, implementation state](phase-3/DECISIONS.md#state-20261219). Where an older section below differs, those win.

## 00. Global AI assistant (OD-58, AQ #39; installed 2026-12-28 with v03.40.0-rc1)

[AI_ASSISTANT.md](phase-3/AI_ASSISTANT.md). What waits:

- **Signed in** on 2026-12-28 with the operator's subscription; the first real answers used the platform's tools. The sign-in ends on 2027-01-25 and is
  repeated by the operator: [assistant-claude-code.md](../deploy/runbooks/assistant-claude-code.md). Not confirmed yet: an answer with the operator's computer switched off.
- **AI Control Center** ([AI_CONTROL_CENTER.md](phase-3/AI_CONTROL_CENTER.md), [OD-60](phase-3/DECISIONS.md#od-60)): installed on 2026-12-28 (UTC) with v03.41.0-rc1
  ([record](evidence/deploy/V03410_RC1_DEPLOYMENT.json)). Not confirmed yet: the new functions used by the operator with the real model.
- **First improvement cycle** ([OD-61](phase-3/DECISIONS.md#od-61)): the five recommendations of the assistant are audited; installed on 2026-12-29 with v03.42.0-rc1 ([record](evidence/deploy/V03420_RC1_DEPLOYMENT.json)).
  The restore of one real set passed on 2026-12-29 ([record](evidence/deploy/RESTORE_PROOF_2026-12-29.json)). Open: the measurements since the installation; the operator records how each recommendation ended.
  Operator's choice: a faster disk for the database of the server; the pauses of Scalping go together with its slow writes.
- **Feasibility map and the assistant's tool calls** ([OD-63](phase-3/DECISIONS.md#od-63), AQ #38, AQ #39): both developed on 2026-12-30; the assistant's part was installed the same day with v03.44.0-rc1 ([record](evidence/deploy/V03440_RC1_DEPLOYMENT.json)). The
  [feasibility map](phase-3/SF_FEASIBILITY_MAP.md#result-2026-12-30) ran once the same day as approved: a DIAGNOSIS, no trial follows. Open: the operator tries the new functions with the real Claude from the dashboard; after it this development cycle ends.
- **Edge discovery, cycle 2** ([OD-64](phase-3/DECISIONS.md#od-64), AQ #38, AQ #39): [SF_EDGE_DISCOVERY_2.md](phase-3/SF_EDGE_DISCOVERY_2.md), installed on 2026-12-31 with v03.45.0-rc2 ([record](evidence/deploy/V03450_RC2_DEPLOYMENT.json)). No qualified candidate. What waits for the operator:
  three proposals about gates (section 6). T2 ran once on 2026-12-30 as approved: NO-GO in all 4 units ([result](phase-3/SF_EDGE_DISCOVERY_2.md#result-of-t2-2026-12-30)). Champion and challenger: rules only, until there is a candidate.
- **Adaptive market intelligence, research and plan** ([OD-71](phase-3/DECISIONS.md#od-71), AQ #38, AQ #39): [SF_ADAPTIVE_MARKET_INTELLIGENCE_RESEARCH.md](phase-3/SF_ADAPTIVE_MARKET_INTELLIGENCE_RESEARCH.md), 2027-01-02. No qualified candidate, no hypothesis ready for a plan, nothing P0, nothing to buy. Open for the operator (section 15): a LAB plan sheet with a check on random walks, the free letters, and how the gap in the last PAPER step is closed with the first candidate.
- **Research method 3** ([OD-70](phase-3/DECISIONS.md#od-70), AQ #38): [SF_RESEARCH_METHODOLOGY_V3.md](phase-3/SF_RESEARCH_METHODOLOGY_V3.md), 2027-01-02. Built and tested in LAB, switched off. Decision A approved the same day: three verdicts, useful effect, power and criteria in every new LAB study (section 10). B to E are not approved and wait for a candidate. Inventory of the recorded studies: [SF_STUDY_INVENTORY.md](phase-3/SF_STUDY_INVENTORY.md); the one look at version 9eb2ce6a is done: it stays closed. Not built: the record of claims and a reader for protected days.
- **Audit of the research method** ([OD-69](phase-3/DECISIONS.md#od-69), AQ #38): [SF_RESEARCH_METHODOLOGY_AUDIT.md](phase-3/SF_RESEARCH_METHODOLOGY_AUDIT.md), 2027-01-02. Nothing changed. Its four proposals were developed as OD-70. Open for the operator: the two letters of cycle 3, an application to LBMA, and the replacement of 192 release dates taken from ALFRED (section 8). Myfxbook refuses automatic reading; a person would have to look.
- **Edge discovery, cycle 3** ([OD-68](phase-3/DECISIONS.md#od-68), AQ #38): [SF_EDGE_DISCOVERY_3.md](phase-3/SF_EDGE_DISCOVERY_3.md), 2027-01-01. No qualified candidate, nothing to run. Open for the operator, both free and optional: a letter to the broker (swap rates of past dates) and one to the Bank of England (use of its daily gold series).
- **Technical closure of Scalping and research reorientation** ([OD-67](phase-3/DECISIONS.md#od-67), AQ #31, AQ #38): [SCALPING_TECHNICAL_CLOSURE.md](phase-3/SCALPING_TECHNICAL_CLOSURE.md), [SF_RESEARCH_REORIENTATION.md](phase-3/SF_RESEARCH_REORIENTATION.md). What waits for the operator:
  the stop of P7 at the end its plan names (first possible session 2027-01-04, 10 sessions and 300 entries); three read-only looks at the virtualisation host. Done on 2026-12-31: P6 stopped (11:43 UTC) and P7 activated (11:50 UTC, [record](evidence/deploy/SCALPING_P7_ACTIVATION_2026-12-31.json)) by the operator, the gateway installed on both terminals ([record](evidence/deploy/GATEWAY_437a684d_2026-12-31.json)); its 15-minute check of the live ticks is open until the market opens on 2027-01-03, 23:00 UTC. The corrected note of the activation gate comes with the next API release. No mechanism is ready for a counted run.
- **Scalping protocol 7 and the data chain** ([OD-65](phase-3/DECISIONS.md#od-65), AQ #31, AQ #38): installed on 2026-12-31 with v03.45.0-rc2 ([record](evidence/deploy/V03450_RC2_DEPLOYMENT.json)), protocol 7 activated by the operator on 2026-12-31. At its end 67 of the 223 PAPER entries of protocol 6 had used a quote from before the decision (59 of 199 when first counted). Protocol 6 ended on 2026-12-31.
  The gateway's correction was installed the same day. The PAPER eligibility rule for synthetic data also runs in the research worker, whose image changes with its next update.
- **The check of v03.44.0-rc1 with the real Claude** (operator, about ten minutes, no approval needed; grouped reading already seen on 2026-12-30): [AI_CONTROL_CENTER.md, section 12](phase-3/AI_CONTROL_CENTER.md#12-check-with-the-real-claude-v03440).
- **Experiment T1** (AQ #38, [result](phase-3/SF_RESEARCH_INTELLIGENCE_1.md#result-2026-12-29)): run once on 2026-12-29 as approved, NO-GO in all 4 units. S7 is closed and no collection of ticks is built.
- **Real market state instead of holiday dates** ([OD-66](phase-3/DECISIONS.md#od-66), AQ #31, AQ #39): installed on 2026-12-31 with v03.46.0-rc1 ([record](evidence/deploy/V03460_RC1_DEPLOYMENT.json)). Before every holiday the broker's notice should be entered in `services/market_status.PUBLISHED`; without it entries pause around a possible early close.
- **Gemini was without credit** on the evening of 2026-12-30 (UTC); the operator added credit, and the run of 2026-12-31 01:05 UTC ended `completed` with all five agents.
- **Gemini answered again** since 2026-12-28 23:00 UTC (hour): the operator raised its spending cap. `parallel_ai` is still off; the operator can switch it on again on the
  Controls page. The improvement register no longer waits for the cap since v03.43.0-rc1.
- **Research intelligence, cycle 1** ([OD-62](phase-3/DECISIONS.md#od-62), AQ #38): four recommendations of the assistant, installed on 2026-12-29 (UTC) with v03.43.0-rc1 ([record](evidence/deploy/V03430_RC1_DEPLOYMENT.json)). Result and answers:
  [SF_RESEARCH_INTELLIGENCE_1.md](phase-3/SF_RESEARCH_INTELLIGENCE_1.md). The first real MFE/MAE figures come with the next approved backtest. Defects L5 (the count of earlier trials) and L6 (the cap of the shared risk) were corrected on 2026-12-29.

## 000. AI Scheduler: SCH-1, SCH-2, SCH-3 corrected (deployed 2026-12-24, v03.35.0-rc1)

Found by the reviews of A04-01. None started a paid call or changed a trading rule. Corrected, with tests, and deployed
(API, dashboard and host check): `docs/evidence/deploy/V03350_RC1_DEPLOYMENT.json`.

- **SCH-1.** The scanner read three bar series every 20 s through a whole closure. It now reads none while the session is closed and no
  price is current (`freshness.closed`, the rule the start uses).
- **SCH-2.** The Scheduler page showed "Started" for a refused start. The last decision and the event list now name the result.
- **SCH-3.** The state-aware measurement counted refused starts. Only a run that started counts. The count begins again; the earlier
  numbers stay apart under `earlier` and are no evidence of real starts.
- **False alarm on a holiday.** The host check knew the weekend only. It now accepts the scheduler's own, repeated statement that the
  market is closed; a stopped scheduler, a hanging analysis or runs missing after the opening are reported as before.
- **Calendar.** Gold is closed for the whole trading day of 25 December and 1 January, from the evening before, and on 24 December from
  13:45 New York time. `market_session`, which Scalping reads, is unchanged. Other shortened days (e.g. Thanksgiving) are not known to
  the classifier: an old quote counts as stale there, and the check warns.

## 000a. OD-DATA-4: activation of 2010-2017 as development data (2026-12-23, prepared, needs approval)

Decided and prepared ([DECISIONS](phase-3/DECISIONS.md#od-data-4), [A6 §13](phase-3/A6_HISTORICAL_DATA.md)). Open: the activation
commit (register constant, engine calendar version, V protocol frozen again), its release, and the registration of the two
datasets and the cost profile. Not useful before a new hypothesis exists; that hypothesis needs an independent author.

## 00. Weekend audit backlog (recorded 2026-12-07; not approved for implementation)

### WA-1. Aggregated bars: separate signal aggregation from execution-price evaluation (rc-0021 / rc-0023 / rc-0024)

- **Observed.**
  - Both rc-0021 candidates (0773f5bd, 989f6590) fail robustness on `ds-0722d296b781cbef` with `gap_open_position`
    at 2019-05-01 13:45Z→14:30Z.
  - The IC Markets M5 export lacks the bars 17:10, 17:15 and 17:20 (server time). That is 15 minutes, and the gap is
    present in the source `6d7b2db1` too.
  - `techi-aggregate/1` keeps complete M15 buckets only, so the buckets 17:00 and 17:15 are dropped. That leaves 30
    missing open-market minutes, which reaches `UNSUPPORTED_GAP_MINUTES`.
  - The same hole on M5 counts as 15 minutes and stays under the threshold.
  - The dropped buckets also hide the real prices of the bars that exist. The 17:00 bar has a range of about 4.6 USD,
    where a stop could have triggered.
- **Option 2, as proposed, not implemented:**
  - Build signals on complete aggregated bars only (unchanged).
  - Evaluate open positions (stops, targets, gap fills) on the native M5 bars that exist, including those of an
    incomplete bucket.
  - Measure missing market time on the native data.
  - The 30-minute threshold and every gate stay unchanged.
- **Implications to settle:**
  - Partial-bar semantics: a bucket marked partial is never a signal bar.
  - Whether a stop can trigger inside a partial bucket.
  - A new aggregation format and a new engine identity. Earlier evidence keeps its own identity.
  - The effect on native-parity comparisons (the MT5 tester uses native M15 bars).
  - The trial accounting of any re-run.
- **Decision 2026-12-07 (operator): Option 1.**
  - Both candidates and all their evidence are preserved.
  - Robustness is recorded as **incomplete due to historical data quality** (rc-0023, recovery rc-0024: both
    `gap_open_position` at the same undocumented broker data hole). Evidence of rc-0021, rc-0023 and rc-0024 is
    unchanged.
  - No aggregation, gate or dataset change. No further recovery.
- **Decision 2026-12-08 (operator): WA-1 reopened; design R approved** (supersedes Option 1 above; full-system
  audit `tasks/full-system-audit-20261208`, finding F-02; issue AQ #29).
  - Design R is a GENERAL methodology rule for every future evaluation: no candidate exception, no date exclusion;
    `UNSUPPORTED_GAP_MINUTES` (30) and every gate unchanged.
  - Signals and indicators on complete buckets only (a partial bucket is never a signal bar); unsupported gaps
    measured on the source M5 timeline; open positions evaluated on the available M5 bars of a partial bucket;
    conservative bound for truly missing minutes (`stop_gap_missing_data`); targets only on observed prices.
  - New aggregation method `techi-aggregate/2` selected by the job field `gap_policy`; specs without it replay
    unchanged; the aggregation module joins the engine identity; trial kind `methodology_reevaluation`.
  - The rc-0021 development evidence is re-run under the new policy before robustness; a robustness pass on the
    class-D 2019–2020 dataset is not validation. Status: in production since v03.12.8-rc1 (2026-12-08; reconciled 2026-12-30).
  - Implementation details (lead decisions after independent QA, for operator review):
    - entries keep the legacy behaviour: a pending entry is dropped when a partial bucket lies between its signal
      and the next complete bucket (never filled late); only exits change;
    - bound (d) also pays the stop slippage; on native M5 data it gives the stop_gap price, so the change there is
      the exit label only (`stop_gap_missing_data`);
    - a continuation of a campaign recorded under the legacy policy stays legacy (evidence reuse needs identical
      job specs): an explicit exception to "every future evaluation"; new campaigns and methodology recoveries use
      `source_minutes/1`;
    - an existing N_sel unit keeps its recorded Sharpe; `methodology_reevaluation` is accepted only when two
      records differ in `gap_policy` alone.
  - Deployed as v03.12.5-rc1 (2026-12-08). Methodology recovery rc-0026 (of rc-0024): 0773f5bd development PASS
    under `source_minutes/1` (unchanged numbers); 989f6590 development FAIL (G2 base, like-for-like benchmark);
    0773f5bd robustness stopped at 2020-01-20 18:10Z→23:00Z (225 min, Martin Luther King Jr. Day), the only
    unsupported gap left in `ds-0722d296` under the new policy.
  - **Decision 2026-12-08 (operator): option A.** Holiday calendar version 3 (`techi-xau-holiday-closures/3`) adds
    2020-01-20 as a documented early close at the PUBLISHED time (IC Markets notice "XAUUSD Early Close at 20:00",
    GMT+2), with the recorded difference that the bars continue to 20:10 server. Every other entry unchanged; the
    calendar is part of the engine identity (new sandbox image). Next: operator recovery of rc-0026.
  - Recovery rc-0027 (of rc-0026) submitted no job (planner defect: robustness failures were never re-run);
    fixed in v03.12.7-rc1 (recovery scope `all_stages`). Recovery rc-0028 (of rc-0027, attempt 2, 2026-12-08):
    both robustness jobs of 0773f5bd succeeded on `ds-0722d296` with no unsupported gap. **Robustness FAIL**:
    base net -173.19 (320 trades, PF 0.94, G1 + G2 fail), combined stress net -503.68 (323 trades, PF 0.82,
    G1 + G2 fail); development PASS unchanged (base 1415.32, stress 1196.56). Evaluation complete, no technical
    failure. 0773f5bd is not robust on 2019–2020 and is not eligible for exploratory PAPER. WA-1 is closed: both
    rc-0021 candidates are fully evaluated (989f6590 development FAIL, 0773f5bd robustness FAIL). No eligible
    candidate exists; the next step is new research (operator decision).
  - Campaign rc-0029 `TECHI-XAU-RESEARCH-09` (2026-12-08, H1 intraday, hybrid, robustness `0722d296`): evaluation
    complete, 40/40 jobs succeeded, 20 versions (5 AI initial, 6 AI improvement in 2 rounds, 9 Python), AI cost
    2.66 USD. **NO_QUALIFIED_CANDIDATE**: every version failed development; 14 were profitable but below the
    random-benchmark p95 (G2), the best two also below the G5 sample (94 and 98 trades). Robustness was not reached.
  - **Decision 2026-12-08 (operator): option 3.** rc-0029 is accepted as a completed campaign with
    NO_QUALIFIED_CANDIDATE; all evidence is preserved. Paid strategy research is paused temporarily: no continuation
    and no new paid campaign until the operator decides again. Next: implementation wave P1-01..P1-04, H1
    methodology review, P0-02/P0-03 preparation and P0-09 independent QA.
  - **Decision 2026-12-08 (operator): Wave 2 (v03.12.8-rc1) and Wave 3 (v03.12.9-rc1) accepted operationally.**
    The /research/learning acceptance target (< 10 s) is met; the sub-second interactive target is a future UI/UX
    improvement (no additional caching or precomputation now; AQ #30). Paid research and M5 research stay paused;
    c07-06 is not reactivated. H1-D1 option A is the proposed validation span (2022-01-03T00:00Z to
    2024-01-01T00:00Z, existing `xauusd-histdata-v-candidate`); no export, registration or evaluation yet. Next:
    Wave 4 (Tier 2 backup tooling and QNAP preparation, dataset-isolation gaps G1..G13, Gold Bot R6.4.3 QA-1/QA-2
    only with D-DUR-1 separate, Quant / Gold Bot fusion plan).
  - **Decision 2026-12-09 (operator): v03.13.0-rc1 accepted operationally** (overnight wave + D5; api + worker;
    record `docs/evidence/deploy/V03130_RC1_DEPLOYMENT.json`). The mt5 gateway (G3) waits for Gold Bot D-DUR-1 and the
    Tier 2 backup tooling for P0-08. Next: operator steps P0-03, P0-08 (QNAP), Gold Bot R6.4.3 A0 / Phase A, H1-D1.
  - **P0-03, 2026-12-09 (operator decision):** instead of rotating in place, the techi-agent was removed completely
    from the VM (service stopped and disabled, unit, binaries and the agent configuration directory deleted; no copy kept
    because it held the old token; no process or connection left; the TECHI stack unaffected). Pending (operator): revoke
    the old token / remove the old device in the provider console, then reinstall with a new token using the hardened
    unit and the one-shot enrolment of deploy/runbooks/techi-agent-hardening.md (token never in the unit), and sign OD-04.
  - 2026-12-09: the operator reinstalled the techi-agent with a new token (connected, heartbeat ok, 0 auth errors);
    the new unit again carries the token option and is world-readable (0644), exposure 9.6 UNSAFE: the Phase 1
    hardening (token-free unit) is pending approval. RustDesk (remote support, not needed) was removed at the operator's
    request: service stopped and disabled, package purged, its configuration and logs deleted; no process left.
  - **P0-03 completed technically 2026-12-09** (record `docs/evidence/ops/P003_AGENT_TOKEN_REMOVAL_20261209.json`):
    enrollment token removed from the unit and the process arguments; G1-G5 PASS; device identity unchanged; operator
    verified the device online. By operator requirement (full RMM functionality) NoNewPrivileges and ProtectSystem
    were NOT applied (exposure 9.6 before and after). RustDesk stays uninstalled. Open before closing OD-04: (1) the
    operator checks in the provider console whether the previous and current enrollment tokens are single-use,
    per-device or shared (no automatic revocation); (2) a trace of the token remains in the binary system journal
    (root/adm only): accept, or rotate the token at the provider; (3) delete the 0600 rollback copy after acceptance.
  - **OD-04 DECIDED 2026-12-09** (docs/phase-3/DECISIONS.md#od-04): P0-03 technically complete and accepted; residual
    risk accepted (full RMM, exposure 9.6, journal preserved, RustDesk stays uninstalled); rollback copy with the token
    shredded after the stability check. Open TECHI Platform security actions PS-1 (still-valid exposed enrollment
    tokens, not shared ones revoked) and PS-2 (Linux installer token handling). Earlier proposal kept for reference:
  - **OD-04 proposed acceptance text (superseded by the decision above):** "The TECHI
    RMM agent is required for infrastructure management and runs on the production VM as root without systemd
    sandboxing, with a persistent outbound command channel that can execute any command as root and update its own
    binary. Accepted residual risk: compromise of the RMM provider, of the agent update channel or of the operator's RMM
    account gives full control of the VM. Mitigations: the enrollment token is not stored in the unit, the process
    arguments or the agent configuration; the agent identity is persistent; RustDesk is not installed and the agent's
    RustDesk management is disabled; the RMM account uses strong authentication; the token is rotated at the provider
    if it is reusable and not shared with other devices. Self-update policy: (a) allowed, reviewed after each update by
    the agent check (G1-G5). Review: at every infrastructure audit or provider change."
  - **P0-08 technically complete 2026-12-09** (record `docs/evidence/ops/P008_OFFSITE_NAS_20261209.json`): OD-02 = the
    existing WD My Cloud EX2 Ultra NAS (NFSv3 only; operator chose NFSv3 with compensating controls and restricted the
    export to the TECHI VM). Tier 2 installed, NFSv3 mount of the Quant subdirectory with identity guard, first off-VM set
    sha256-verified, failure and offsite-defer tests passed, offsite prune DRY RUN only. Open: NAS snapshots / SMB
    restriction on the share (operator), drill D1 (prepared separately, scratch VM, never production), prune --apply and
    backup-mode decisions later.
  - **Decision 2026-12-09 (operator): P0-08 and OD-02 accepted as complete; backup implementation phase CLOSED.** The
    operator visually verified the files on the NAS. Automated local + NAS backups stay operational (*later: the NAS copy is
    disabled by operator policy since 2026-12-13; verified local backups only, [OD-02](phase-3/DECISIONS.md#state-20261219)*); local retention
    unchanged; offsite pruning stays a dry run; encryption, sha256 verification and identity checks preserved. **D1 is
    DEFERRED by explicit operator decision (not passed)**: no test VM, no further backup or restore tests. Residual risks
    and NAS limitations recorded in DECISIONS.md#od-02. Next: P0-10 (dedicated DEMO account isolation, OD-28).
  - **P0-10 / P0-09 adapted 2026-12-09 (operator):** keep the two dedicated IC Markets DEMO accounts (`*****361` =
    `primary` terminal, AI Quant; `*****870` = `ea-scalping` terminal, Gold Bot); no third account. The two independent
    broker-write authorities (Quant locks; Gold Bot EA DEMO authorization) and the rule "one execution authority per
    account" are documented in docs/GOVERNANCE.md §2.1 and the Gold Bot W15 checklist (GOLD_BOT_PENDING §4 item 6a).
    Gold Bot R6.4.3 native acceptance: offline compile + Strategy Tester first; account `*****870` on Windows only when a
    broker connection is needed (investor password, Algo Trading off), with the Docker `ea-scalping` session switched to
    investor or temporarily disconnected for that window (operator approval). Read-only findings 2026-12-09: the Docker
    `ea-scalping` session of `*****870` is trading-capable (master password, issue #25) but has no EA attached and Quant
    writes are locked; the same account was also authorized the same day from another location (likely the operator's
    Windows terminal), i.e. two sessions exist today. Quant holds no REAL credential: the `ICMarketsSC-MT5-3` row
    (`*****393`) is deleted and has no stored password. Open: OD-28 declaration (operator), issue #25 session choice.
  - **Decision 2026-12-09 (operator):** isolation option B: the Docker `ea-scalping` terminal is disconnected only when
    broker connectivity is actually required for native Windows acceptance AND after a separate explicit approval;
    credentials are not changed permanently; final architecture 361 = primary / AI Quant, 870 = ea-scalping / Gold Bot.
    **R6.4.3 stage A0 / Phase A offline acceptance AUTHORIZED** for Gold Bot commit `5a1def57b9da6b075a2e983d17320209b62b9200` and the source package
    sha256 `1f1e6ac29a05824433b9e40822665f3ae11e198c8acee37e26deb9e7a6b74312` (offline compilation and Strategy Tester
    first). When connectivity is needed: no EA or execution authority active on the Docker terminal (verified first),
    account 870 with investor-only access on Windows, Algo Trading disabled, no broker orders. Issue #25 stays open until
    the final execution-authority configuration is verified; OD-28 pending the operator's own verification. Phase B,
    W15 and DEMO trading need separate approval.
  - **Decision 2026-12-09 (operator): v03.13.1-rc1 deployed** (api + worker: `3b302cb` lifecycle recovery consistency,
    `f5a47f4` campaign wizard `/research/new` + P1-07 live domains, paged list, ETag, `/research/campaigns/config`, HEAD;
    record `docs/evidence/deploy/V03131_RC1_DEPLOYMENT.json`). Preflight verified read-only in production (no row,
    job, AI request or order); historical campaigns unchanged (fingerprint identical); locks True / False / False.
    Corrective follow-up: the campaign list still costs about 4.7 s server time because the trial-ledger / DSR basis
    (`trial_view`, D5) is computed on every list request (pre-existing; payload 30.5 kB -> 6.2 kB per page).
  - **Decision 2026-12-09 (operator): Gold Bot R6.4.4 / D-DUR-1 deferred until R6.4.3 Phase A acceptance**
    (DECISIONS.md, "Operator decisions 2026-12-09 (afternoon)"). Nothing was implemented in the Gold Bot repository; the
    preparation is preserved outside Git; frozen PAPER / R5 baselines and the R6.4.3 package unchanged; protocol `/2`
    not activated. Scope rule: stabilization and completion of the December 8 MASTER_COMPLETION_ROADMAP only.
  - **Decision 2026-12-09 (operator): v03.13.1-rc1 accepted as the production baseline**, with the documented limitation
    that the authenticated SSE `domains` check is pending. Final stabilization (roadmap corrective items only):
    committed in development (all of it deployed the same day, next entry; reconciled 2026-12-30): campaign-list trial accounting memo + P1-10 `campaign_jobs` (migration 0022,
    `d845eb6`), P1-08 alert-mail readiness (sender BLOCKED until configured) + P1-09 memory limits (MT5 2048m from the
    measured 1362 / 1398 MiB peaks, OOM priorities) + sanitized NPM overlay (`79d7b94`). Awaiting approval: release
    with migration 0022 and backfill (294 links expected), the memory-limit recreate (MT5 restart window), the alert
    sender inputs, P2-08 network items, P2-09 cleanup (33 image IDs), P1-14 tool installation (syft) and approvals.
  - **Final stabilization executed 2026-12-09 (operator approval C1-C6):** v03.13.2-rc1 deployed (migration 0022, 294
    campaign-job links, list response byte-identical, N 493/128 unchanged, warm list 0.2 s vs about 5 s); memory limits
    applied to launcher, worker, postgres and the primary terminal (ea-scalping deferred: dashboard reconnect needed);
    stale UFW 8443 rule removed; 35 obsolete images removed (root 69 % -> 51 %); syft / gitleaks / age in the release
    attest step. SMTP alerting deferred. Remaining: Windows acceptance, operator decisions and explicitly deferred items
    (DECISIONS.md "final stabilization C1-C6").
  - **Decision 2026-12-09 (operator): v03.13.2-rc1 accepted; stabilization phase CLOSED** (DECISIONS.md "stabilization
    phase closed"). Scope frozen; next work only when the operator is available on Windows, from the consolidated
    checklist (mandatory gates: R6.4.3 A0 compile + package, Phase A native on a new folder with the investor login, W14;
    OD-28; #25 execution-authority configuration and closing any foreign *****870 session before Phase B; H8 A1-A11 for
    research native acceptance; R6.4.4 / PAPER v1.1 before Phase B / W15; OD-22 + written W15 approval; OD-07, c07-06
    segment and H1-D1 for qualification). Deferred: SMTP, D1, ea-scalping limits, sandbox peak, VM resources.
  - **Residual low-severity findings (OPEN; not fixed, not waived):**
    - R-1 campaign-list memo: a transient failure of the hold-out count inside `trial_view` (`_holdout_looks` returns
      None, counted as 0) while the fingerprint reads succeed keeps an understated N_raw / N_sel until the next input
      change (earlier: one response only). Present impact none (0 hold-out evaluations in production); an api restart
      clears it; a fix needs a release decision. This is a statistical-correctness requirement, not a waiver.
    - R-2 the memo's engine-identity check has no test (single engine per process in production).
    - R-3 `techi-deploy observe` reports a static container restart count as unhealthy in every sample.
    - R-4 `campaign_jobs` writer failures on running / paused campaigns appear only as `pending` until the campaign ends.
    - R-5 research sandbox backtest memory peak not measured (limit stays 3072 MiB).
    - R-6 pre-existing hygiene: mypy `withdrawn` error in `campaigns.tick`, ruff format drift in campaigns.py /
      routes/research.py, dashboard fixtures naming head 0021, stale OD-12 / production-head sentences in CLAUDE.md.
    - R-7 authenticated SSE `domains` behaviour verified by tests only.
  - **Gold Bot R6.4.3, 2026-12-09:** stage A0 CLOSED (A0-DEV-1 accepted; EX5 of record recorded in DECISIONS.md); A1
    package `TECHI-EA-Windows-ProScalping-R6.4.3.zip` sha256 14ee6386…7d34 (check PASS 411; R6.4.2 frozen 14/14).
    **2026-12-11: Windows Phase A CLOSED, accepted with documented limitations** (rev3 `0ed830fc…`; PA-DEV-1 / PA-DEV-2
    accepted; FC-8 skipped; DECISIONS 2026-12-11 (final)). Pending before Phase B / W15: R6.4.4 (D-DUR-1, needs
    development authorization), OD-28, #25, *****870 session exclusivity, W11-B / W13-B (W12 optional), W15 under OD-22.
  - **2026-12-11 operations:** AI-signal PAPER scheduler reactivation approved (operator dashboard switch with reauth);
    H8 EX5 allow-list applied locally (`76183ba`), release + deploy pending approval.

## 0a. v03.9.4 finalization (2026-12-05; [procedures](phase-3/V0394_RC1_OPERATOR_PROCEDURES.md))

Closed:
- C1–C3 implementation (OD-45): v03.9.4-rc1..rc5 deployed (rc5 at 2026-12-05 00:46 UTC). Paid generation is
  released, with the same release in the api and the worker.
- Autonomous research functional acceptance: rc-0011 ran AI generation through the factory, two improvement-round
  versions, base + stress development screens and ranking for 0.55 USD; the result was NO_QUALIFIED_CANDIDATE.
- Incidents: rc-0010 (stale worker gate) and rc-0012 (Fable answer cut off at 12 000 tokens) are corrected. Both
  now read INCONCLUSIVE, and their records are not rewritten.
- FEATURE FREEZE and FINALIZATION MODE are recorded.
- v03.9.6-rc2 research continuation deployed 2026-12-05 12:40 UTC (campaign AI ceiling 25 USD, per call 8 USD). Next:
  the operator's Continue Research on rc-0016 from C69-01 (dashboard).
- v03.9.7-rc1 research evolution corrections D1-D5 deployed 2026-12-05 22:27 UTC (api `78672d63`, worker `6ec8b15d`,
  sandbox `7a27f51b`). Next: the operator's next research campaign (dashboard).
- v03.9.8-rc1 AI improvement failure recovery deployed 2026-12-06 00:05 UTC (api `ec12faf8`, worker `b49e0d9a`,
  sandbox unchanged). Next: the operator's continuation of rc-0019 from C85-01 (dashboard; evidence reused).
- v03.10.0-rc1 hybrid research H2-H6 deployed 2026-12-06 23:48 UTC (api `70121676`, worker `0c6d0a79`, sandbox
  unchanged; no migration; observation clean). Next: the operator's hybrid pilot (continuation of rc-0020 from C89-01,
  docs/evidence/hybrid/H6_PILOT_PLAN.json) started from the dashboard.
- v03.10.1-rc1 H9 dataset compatibility deployed 2026-12-07 01:29 UTC (api `fcf89dd5`, worker `1ad9b586`, sandbox
  `30fec9d8`). rc-0021 (hybrid pilot) robustness unavailable for its 2 candidates. Next: the operator's IC Markets January
  2018 depth probe (deploy/runbooks/h9-icmarkets-robustness-export.md); full export, registration and robustness need approval.
- v03.11.0-rc1 overnight sprint deployed 2026-12-07 03:23 UTC (api `be0cb415`, worker `0a9ca6e8`, sandbox `53624f2b`).
  Next (operator): H9 full TechiFactoryExport 2018-2021 (tasks/overnight-sprint-20261207/h9-full-export-package), calendar
  evidence and spread comparability decision before any registration; new campaigns with the spread-gated template
  need the explicit robustness-unavailable acknowledgement; Gold Bot r642 (N1) and Phase A authorization.
- Operator decision open: the lineage elite is C68-06 (stress net -372, normalized excess 0.593) because the merit order
  puts the normalized random-median excess first and a replacement must beat both metrics; C74-01 (stress net +401)
  does not replace it. Keep, or order the elite by stress net / require a positive stress net (a reviewed change).
- v03.9.5-rc2 adaptive AI output budget deployed 2026-12-05 10:53 UTC (Fable xhigh 64 000 output tokens; full-cost check
  before any paid call; opt-in single retry after a cut-off).
- v03.9.5-rc1 research intelligence deployed 2026-12-05 10:06 UTC (operator-approved freeze exception): merit
  selection, campaign-wide and cross-campaign learning, lesson policy 2, techi-generator/6, MQL5 parity guard.
- Standard research model: Claude Opus 5.5, effort medium (the registry default). Fable 5.2 stays available with
  the unchanged 12 000-token answer cap. For Fable, choose effort medium or fewer versions.

Open, kept separate:
- **Financial qualification:** no candidate has qualified so far (rc-0001..rc-0012). No gate changes.
- **Production robustness acceptance:** the robustness stage has never run in production, because no development
  pass exists yet. HistData holiday gaps fail closed (known limitation).

Remaining operator actions:
1. **Register the three B3 hypotheses.** None is registered; production lists only h-0001, an rc-0011
   improvement-round hypothesis.
   - Sign in to the dashboard and open the reauth window.
   - Run `docs/phase-3/b3/registration/register_b3_hypotheses.console.js` once in the browser console.
   - Expected keys are h-0002..h-0004. OK requires the stored sha256 to be `b68673a5…` / `10b3fad7…` / `6fd98dd4…`.
   - Claude then verifies read-only.
2. **Next research campaigns:** Strategy Research > New campaign > AI generation, with Opus 5.5 medium by default.

## 0b. Next mandatory executable task: PAPER and Gold Bot EA integration

**B1 R6.4.1 safety remediation**, Gold Bot repository. Done so far:
- F-3 Fix A + F-4 + F-2 (default off) committed in `techi-gold-bot` `76216a5`;
- verify.py rc 0;
- mutation suite 33/33 detected.

To finish B1, in order:
1. **Lab MetaEditor compile** of `76216a5` on the EA lab image. This needs the operator's lab-compile approval.
2. Package with SHA-256.
3. Independent QA.

Then:
- B2, W9–W13 on the operator's Windows laptop;
- v03.5.1 Part A (#19, the 0.25 % EA experimental PAPER rule). This must precede any EA enablement, and OD-10 is
  open.

The EA bridge stays inert: no HMAC key, 0 portfolios. Exploratory PAPER waits for an eligible candidate.

## 0. Post-release backlog (v03.9.0-rc3, 2026-12-04; non-blocking)

- **Research engine in production:** DONE 2026-12-04 (worker running, RELEASE_STATUS §6p).
- **(DONE, v03.9.1-rc1 deployed) Standard cost profile:** `research_engine/runner.py` refuses a modeled zero commission (OD-33 rule) while
  `services/research_costs.py` accepts it for a Standard account (OD-33 C). Align the runner (Standard only) in the
  next research-engine build; until then cp-0002 is not staged.
- **(DONE, v03.9.1-rc1 deployed) Dashboard input lists:** set `MAQ_RESEARCH_STORE_DIR` and mount `/srv/techi/research-store` read-only in the api
  with the next api deployment; until then Research > Backtests takes sha256 values.
- **B3 specification files:** registered from the frozen files (version ids equal); bundle them in
  `config/strategies/` with the next API image so the dashboard lists them as bundled files.
- **Host registration commands:** cost profiles and strategy versions have no host CLI (web route needs reauth);
  rc3 registrations used host-side service calls. A `maq-api research-costs register` style command would make this
  auditable through the CLI.
- **CLAUDE.md:** stale "research engine runner stays format 1" note under A6 (runner accepts techi-thirdparty-bars/1
  since `56849cf`).
- **(DONE 2026-12-04, `ds-1a6e3a55e5c10bfa`) Initial-screen dataset (D 2024-2025):** the research store held HistData D 2018-2021 only. The factory IS
  exports run to 2026-11-23 (hold-out inside): an IS-trimmed research dataset needs an explicit operator authorization
  (stream cut at 2025-09-25T09:40Z, no later row read), then registration.
- **(DONE, v03.9.3-rc1 deployed) MANDATORY dependency of automated Strategy Factory orchestration: G2 in the research engine.** The research
  engine result (`techi-research-result/2`) carries no random-strategy benchmark, so OD-40's G2 (net above the p95 of
  200 seeded random strategies) is `not_evaluated` for every research record and no version can reach
  `development_candidate`. Orchestration must not start promoting candidates until the runner records the benchmark
  p95 (the factory protocol's `benchmark` exists) and the evidence carries it. Recorded 2026-12-04; not started.
- **Automated lifecycle: remaining release gates (2026-12-04).** (1) AI generation and AI improvement in campaigns stay
  unavailable while `factory.research_lab.PAID_GENERATION_FROM_UI` is False (a reviewed constant): a campaign in mode
  `generate` is refused and improvement iterations do not run; mode `existing` runs fully. (2) Exploratory PAPER stays
  unavailable while `research.exploratory_paper.EXPLORATORY_PAPER_RELEASED` is False and needs closed MT5 candles
  (`MAQ_API_MT5_CANDLE_RECORDING=1`). (3) DONE: robustness dataset `ds-de3dd4a1e426080f` registered and staged (bytes on the host: above the 64 MiB
  evidence-store limit). Each needs its own operator approval.
- **(FIXED, v03.9.3-rc1 deployed) Dashboard class tag of MT5-export datasets:** `/research/inputs` reads the header's broker-server times as UTC, so the
  IS ICMarkets dataset shows class C (its last bar 12:35 server looks later than the 09:40Z IS end). The registered
  class is D and the runner converts with the recorded rule. Fix with the next api image (read the registered UTC range).
- **Counted trials per cost scenario:** every accepted non-synthetic evidence record counts in N_raw, so a strategy run
  at C2* and C3* is two counted trials (the B3 manifests count one per strategy version).
- **(DONE 2026-12-04 16:56 UTC, rc-0003: 8/8 succeeded, NO_QUALIFIED_CANDIDATE after a complete evaluation, N_raw 283 / N_sel 25)** **B3 rc-0002 corrective release v03.9.3-rc2 (OD-43): DEPLOYED 16:43 UTC.** rc-0002
  ran 12 backtests: 4 H3 succeeded (G1/G2/G3 fail; preserved), 8 H5/H1 failed technically (M15 on M5 data; Memorial
  Day 2024 IC Markets early close counted as missing data). After approval the operator prepares the linked recovery
  campaign from the rc-0002 detail (8 jobs as attempt 2; expected N_sel 21 -> 25, N_raw 275 -> 283 if all succeed:
  the OD-42 totals) and starts it. Root cause: `docs/phase-3/B3_RC0002_ROOT_CAUSE.md`.
- **HistData D 2018-2021 holiday closures (robustness):** not documented in `techi-xau-holiday-closures/1` (IC Markets
  2024-2025 only). A robustness run holding a position across a 2018-2021 holiday gap still fails closed
  (`gap_open_position`, shown as a technical failure). A documented calendar for the HistData source would be a new
  version (needs the source's own closure evidence). Recorded as a known limitation of v03.9.3-rc2.
- **(RESOLVED in development, OD-44) Generator firewall vs the B3 specs (observation, 2026-12-04):** the generator now
  receives the executable spec fields only (`campaigns.executable_spec`).
- **Unified architecture C1 (OD-45, 2026-12-04): in production since v03.9.4-rc1 (2026-12-04; reconciled 2026-12-30).** C2 (UI consolidation) and C3 (PAPER
  compatibility) DONE in development. Open: the EA-side acceptance of AI-generated agent_quant_mt5 versions (MQL5
  interpreter, Windows Phase A), the decision to release paid generation, registering the B3 hypotheses
  (preregistered criteria), a techi-market-research/2 snapshot for the M5 template (only the M15 template is generator-ready).
- **Development learning eligibility (OD-44, 2026-12-04): in production since v03.9.4-rc1 (2026-12-04; reconciled 2026-12-30).** Before it, a read-only
  preview on production (no AI, no rerun) found the 12 B3 IS records eligible: 89 development lessons, every generator
  context firewall-clean. Paid generation for research campaigns was released by the operator with v03.9.4-rc2 (2026-12-04).
- **Previous wording:** the campaign learning context includes the strategy
  spec, and the B3 specs' `conventions` text holds a validation-span date, so `firewall.check` refuses it (fail closed).
  No effect while AI generation is unreleased; before releasing it, decide how the spec is presented to the generator.
- **Gold Bot N1:** mandatory safety correction before autonomous DEMO (see GOLD_BOT_PENDING.md).

## 1. How to read this

Each phase in §3 lists:
- objective;
- status;
- dependencies;
- required implementation;
- acceptance criteria;
- minimum tests;
- recommended model;
- parallel work;
- approvals.

**Tests are deliberately minimal:** only the tests that prove the acceptance criterion and protect a lock or the hold-out. Full-suite runs happen once per release candidate, not per change.

**Model guidance:**

| Model | Use for |
|---|---|
| **Opus 5.5** | architecture, security, trust boundaries, methodology (hold-out, trial counting, experiment design), release-gate and acceptance reviews |
| **Sonnet 5.5** | routine implementation (Python, TypeScript, MQL5, PowerShell), migrations, runbooks, documentation |
| **Haiku 5.5** | mechanical work: hash and manifest checks, i18n keys, closure records, table updates, collector ZIP checklists |

Secret rotation, credentials, Windows execution and broker-account actions are **operator-only**. No model performs them.

## 2. Summary

| Phase | Status | Next concrete action | Blocking gate (see CRITICAL_PATH §5) |
|---|---|---|---|
| A0 | COMPLETE (PASS with waivers of I-01/I-03/I-04, 2026-11-30) | Done: waiver recorded (waiver granted 2026-11-30: [DECISIONS](phase-3/DECISIONS.md#operator-decisions-2026-12-11), "Record correction (2026-12-11)") | G0 |
| A1 | STARTED (D3 in production on both gateways: primary 2026-12-18, second terminal 2026-12-24; Part A and the Part B schema in production since v03.6.0-rc1, promotion off; reconciled 2026-12-30) | Operator's acceptance of D3 (AQ #10); closing the superseded phases (OD-30) | G3 |
| A2 | STARTED (partial) | P0 track: host remote access, remote management and agent privileges (M-04..M-06), off-VM backup + restore drill, hold-out boundary | G0, G1 |
| A3 | COMPLETE (CONDITIONAL PASS) 2026-12-01; research worker in production since 2026-12-04 (OD-09; reconciled 2026-12-30) | Condition: IRE-1 campaign-digest reproduction on seen data stays open | G6 |
| A4 | STARTED (A4-1 and UI-4 cards DEPLOYED in v03.6.0-rc1; storage integration DEPLOYED in v03.6.1-rc1, 2026-12-01; reconciled 2026-12-30) | DEMO / Live PAPER imports wait for a contract-bound source (B1/B2) | — |
| A5 | IMPLEMENTED; unblocked parts in production since v03.8.0-rc2 (2026-12-02; reconciled 2026-12-30) | The validator is not installed in production; paid agents stay closed; both need the operator's decision | G7 |
| A6 | STARTED; in production since v03.9.0-rc3 (2026-12-04; reconciled 2026-12-30); clock rule techi-histdata-clock/1; 72/72 HistData partitions verified, 6 incomplete in 2023-02..07; Dukascopy blocked | V 2022-2023 stays reserved; any use of it is the operator's decision | OD-34, operator approval |
| A7 | STARTED (partial): diagnostics and offline tools in production; the OD-07 scorecard measures since 2026-12-27 (reconciled 2026-12-30) | The measurement goes on; no action | G8 |
| A8 | STARTED (UI-1 accepted 2026-11-30; dashboard V3.1 in production since 2026-12-22; AI assistant since 2026-12-28; reconciled 2026-12-30) | Refine in place only | G9 |
| A9 | NOT STARTED | — | G12 |
| B1 | COMPLETE (CONDITIONAL PASS), see [PHASE_REGISTRY](roadmap/PHASE_REGISTRY.json) and the closure of Phase A on 2026-12-11 (reconciled 2026-12-30; before: OD-14 = A; R6.4.1 F-3 Fix A + F-4 + F-2 default off committed `techi-gold-bot` `76216a5` on 2026-12-03; verify.py rc 0, host only) | — (no install on a terminal is approved) | install approval |
| B2 | NOT STARTED | Record the terminal state; then W9–W13 after B1 | G2 + B1 QA |
| B3 | STARTED (partial): the B3 hypotheses ran in rc-0002 / rc-0003, no qualified candidate (reconciled 2026-12-30) | None open; the closed families stay closed (OD-57) | G7 |
| B4 | STARTED (partial): research campaigns run in production since v03.9.3-rc1 (2026-12-04), no qualified strategy (reconciled 2026-12-30) | A new campaign needs the operator's start | G10 |
| B5 | **BLOCKED** | — | G11 (explicit written approval) |
| B6 | NOT STARTED | EA location decision (OD-20) | — |

## 3. Program phases

### A0 Full System Audit: acceptance only

| Field | Content |
|---|---|
| Objective | Turn CONDITIONAL PASS into PASS, or record that it stays conditional |
| Status | COMPLETE, CONDITIONAL PASS (doc 21 §1); PASS with waivers since 2026-11-30 (waiver granted 2026-11-30: [DECISIONS](phase-3/DECISIONS.md#operator-decisions-2026-12-11), "Record correction (2026-12-11)") |
| Pending | (1) Operator waiver of I-01 (hold-out rows displayed), I-03 (remote-access credential material displayed in a session) and I-04 (a full MT5 login displayed). (2) Host remote-access credentials rotated or the tool removed (OD-03, M-04; owner: operator). (3) Canonical hold-out boundary (OD-06) and the AI PAPER forward-data policy (OD-23). (4) Optional: delete local agent transcripts that may hold that material. Whether those transcripts exist is NOT VERIFIED (doc 21 §6) |
| Acceptance | Written waiver, or written refusal, recorded in the decision log |
| Model | Operator decision. No model work |
| Approvals | Waiver; OD-03, OD-06, OD-23 |

### A1 Pending Release Completion

| Field | Content |
|---|---|
| Objective | Ship what is built but not released, in the smallest safe releases, and meet the D3 deadline |
| Status | STARTED. **Reconciled 2026-12-30:** D3 (`3423d23`) is in production on the primary gateway since 2026-12-18 and on the second since 2026-12-24; the operator's acceptance is open (AQ #10). Parts A and B of v03.5.1 went to production inside v03.6.0-rc1 (2026-12-01), promotion switched off. Record of 2026-11-28: production v03.5.0. The v03.5.1 RC (`techi/v0351-release` 1a21bd9) is **not built and not deployed** (doc 10; `RELEASE_NOTES_v0351.md`) |
| Historical ids | `MT5-D3`, `MT5-D2`, `MT5-LU`, `v0351`, `RISK-025`, `SF-2B` (host decision), `OD-P5` (sealing), `LC`, `3.2a`, `P2.5/ADR-0013`, `3.7/ADR-0016`, `H3-B`, `H3-C`; closure records for the 17 phases **recommended** for closure as superseded (only after the operator decides OD-30) |
| Dependencies | A2 P0 track (doc 17). Part B also needs the A2 stabilization track (DB role split) and PostgreSQL test evidence. Recommendation: if the P0 track slips past 2027-02-14, ship D3 as an exception ([CRITICAL_PATH §2](roadmap/CRITICAL_PATH.md#2-critical-path)) |
| Required implementation | Step 1 below is time-critical. Each release needs its own deploy approval |
| Acceptance | Gateway with D3 live before **2027-03-14**: the DST-gap simulation gives the IC rule, and a 2027-03-15 dry run refuses no quote (`pending_phases.json` `MT5-D3`). Part A live: an assignment above 0.25 % is refused without confirmation. Runbooks name the new rollback baseline. ADR statuses match production. Closures recorded once OD-30 is decided (until then they stay recommendations). Part B gate written down |
| Minimum tests | Unit: refusal above 0.25 % without confirmation. Unit/simulation: offset re-detection across 2027-03-14..03-28. One rehearsal per release on an isolated production-like copy. Post-deploy smoke + 24 h watch, with locks confirmed True/False/False |
| Model | **Sonnet 5.5** for the implementation, scripts and ADR text. **Opus 5.5** for the D3 time-offset design review, the release-gate review and the Part B gate. **Haiku 5.5** for the closure records |
| Parallel | B1, A6, the A7 counterfactual, A8 UI-1. Inside A1, the D3 gateway work runs in parallel with Part A (different images) |
| Approvals | OD-25, OD-10, OD-12, OD-13, OD-31, OD-30. Part B: OD-08, OD-09, OD-11, OD-32. Deploy approval per release |

A1 required implementation, in order:

1. **Gateway release (deadline-bound).**
   - Re-detect the server-time offset after the account login (OD-25 option A).
   - `broker_company` taken from the account (D2).
   - After an MT5 LiveUpdate, restart only the terminal (`MT5-LU`).
2. **v03.5.1 Part A alone.**
   - Ship 274f05c, which is the same patch as 65f62c9: 9 files, migration-free.
   - It affects EA experimental PAPER only. AI-signal PAPER stays at 1 % unless OD-12 = A (doc 20 §6 item 5).
3. **Rollback baseline.**
   - The previous release image with a forward-only schema replaces "F17 final safe point" (OD-13 recommendation; M-22).
   - Update the runbooks.
   - F17 images become archive-only.
4. **ADR and governance sync** (OD-31).
   - Statuses of ADR-0013, 0015, 0016 Rev. 2 and 0017 Rev. 2.
   - Mark ADR-0014 and ADR-0021 superseded.
   - Re-draft H3-B for the EA execution path.
   - Commit the preserved uncommitted doc edits ([evidence/UNCOMMITTED_WORK_REGISTER.md](evidence/UNCOMMITTED_WORK_REGISTER.md)).
5. **Closure records** for the 17 phases recommended as *close as superseded*, written only after the operator decides OD-30 (OD-31 for the ADR items, OD-13 for `F17-BL`). Until then they are recommended, not accepted, closures. Deleting the Linode VM and closing Gold Bot PRs or issues are operator actions.
6. **Part B gate.**
   - Covers migration 0018, the sealed hold-out and TOTP approvals.
   - Preconditions: OD-08, OD-09, OD-11, OD-32 decided; the role split live; PostgreSQL tests run; 0018 up/down rehearsed on a production copy.
   - Seal the hold-out (`OD-P5`) only after Part B.
   - `LC` is exercised by the first real lifecycle transition.

### A2 Core Platform Stabilization

| Field | Content |
|---|---|
| Objective | Remove single points of loss and remote-control paths (P0 track). Then make tamper evidence binding and failures visible (stabilization track) |
| Status | **STARTED (partial)**: the P0 track was partly executed by A2a.1 Stages 1–3. The stabilization track is NOT STARTED. Item status is in [roadmap/README.md §3](roadmap/README.md#3-a2-how-the-a0-a2aa2b-split-is-represented) |
| Historical ids | P0 track: `GH-SYNC` (done, closure pending), `BK-9`, `SEC-ROT`, `OD-P5` (custody), `3.8` (restore drill). Stabilization track: `CI-BILL`, `SCH` (retention), `H2`, `B-2` (kept deferred), `BASE`, `3.8` (monitoring) |
| Dependencies | A0. The stabilization track depends on the P0 track |
| Model | **Opus 5.5** for security, the hold-out boundary and the role split design. **Sonnet 5.5** for the healthcheck, CI, retention and runbooks. **Haiku 5.5** for checksum and manifest checks. **Secret rotation is operator-only** |
| Parallel | B1 and A8 UI-1 alongside the P0 track. A1 alongside the stabilization track (one release at a time) |

**A2 P0 continuity & security track** (A0 label "A2a"). Decisions: OD-01, OD-02, OD-03, OD-04, OD-05, OD-06, OD-07, OD-28.

| Work item | Required implementation | Acceptance | Minimum test |
|---|---|---|---|
| Source off the Mac | **Done** by Stage 3. Record the closure of `GH-SYNC` and OD-01 (both still OPEN). Fix the Gold Bot origin transport (operator) | Remote contains 52ebfc2, f397d0b, 1a21bd9, dc32283, 883cfa0 | `git log --remotes=origin` check (done 2026-11-28) |
| Mac backup on HDD | **Done, CONDITIONAL**. Decide whether to keep it unencrypted. Record where the excluded secret-bearing items are held (the operator states the KEK and recovery keys are recorded separately: NOT VERIFIED) | Decision recorded | — |
| Off-VM production backup | The off-VM (NAS) copy ran 2026-12-09 to 2026-12-13 and is disabled by operator policy since 2026-12-13; verified local backups only (OD-02). Earlier text: pull the sealed backups to an off-VM target with retention | Backups survive the loss of the VM | Backup prune unit test |
| Restore drill | **NOT PLANNED** (operator, 2026-12-22, OD-02): never done, risk accepted | — | — |
| Host remote access (M-04) | RustDesk removal completed and verified; exact rollback package and encrypted configuration preserved. OD-03 closed. | The A0 acceptance criterion of M-04 (`findings.json` → `master_findings` → `acceptance`, restricted) | Read-only host check defined in the restricted evidence |
| Host remote management (M-05) | OD-04 retains required `techi-agent.service`; running as root with an established connection. Privilege and command capability remain open risk items. Configuration changes need approval. Owner: operator | The A0 acceptance criterion of M-05 (restricted) | Read-only host check defined in the restricted evidence |
| Agent host privileges (M-06) | OD-05 preserves existing key-based SSH and administrative access. Additional accounts and policy changes require separate approval. Owner: operator | The decided privilege scope is in effect (M-06 acceptance, restricted) | Privilege audit + app smoke |
| Hold-out | One canonical boundary constant for AQ, EA and docs (OD-06). Custody per OD-07: sealed storage; post-boundary files removed from the Mac with recorded hashes; every look counted | Boundary record + test plan; custody record | Constant test in AQ and EA (implemented later via A1/B1/B3) |
| REAL credentials | Operator statement that no live credentials exist on any TECHI terminal (OD-28) | Statement recorded | — |
| GitHub access hygiene | Review third-party app access and deploy-key permissions (A2a.1 Stage 3 finding; S4-D6 DEFERRED); enable secret scanning and dependency alerts if wanted. Settings changes are operator actions | Settings recorded | — |
| Test fixtures ending in 361 | Operator confirms whether the two 8-digit fixture numbers are real logins; if real, replace them | Statement recorded | — |

**A2 stabilization track** (A0 label "A2b"). Decisions: OD-27, OD-29, OD-32, OD-35.

| Work item | Required implementation | Acceptance | Minimum test |
|---|---|---|---|
| DB role split (M-07) | Non-login owner role; least-privilege application role; migration-free grants (OD-32) | The append-only guarantees bind the application role (M-07 acceptance) | Existing suite once under the app role; negative grant test |
| DB timeouts, session lock (M-25) | Statement and lock timeouts, lock logging, session-touch throttle | Dashboard no longer freezes on the session row lock | Throttle unit test |
| Monitoring (M-20, `SCH`, `3.8`) | Healthcheck with outbox + alert channel (OD-27); scheduler-event retention | An alert fires on a forced failure | One forced-failure drill; retention test |
| CI (M-24, `CI-BILL`) | CI runs on GitHub Actions again since 2026-12-19 ([record](evidence/release/CI_PERFORMANCE_2026_12_20.json); OD-29 recorded closure awaits the operator); still open: CVE review | CI + Security green on the synced head | First CI run |
| Edge, egress, terminal (M-28) | api egress allowlist; edge identity; MT5 terminal build pin and alert | Egress denied outside the allowlist | One deny check |
| Maintenance | Backup prune; log retention; next base-image bump (`BASE`, ≥ 2026-12-01, 7-day rule); release signing stays deferred while LAN-only (`B-2`); map the H2 findings H2-F01..F16 (`H2`) | Records exist | Grype gate on the base bump |
| Home access path (M-28) | Per OD-35; owner: operator (router change) | The edge allowlist identifies individual clients (M-28 acceptance) | Access test from one client |
| NPM client address (M-28, found 2026-11-30) | Stop NPM honouring a client-sent `X-Real-IP` on the `quant.techi.com.al` proxy host (OD-35 record); owner: operator (NPM change) | A probe with `X-Real-IP: 198.51.100.8` is logged with the real client or router address | One header probe |
| Passkey sign-in (OD-36 A) | **Done**: RC8 in production, accepted on a real device 2026-12-01 (AQ #23 closed) | Met | Met |

### A3 Integrated Research Engine

> **IRE-1 and IRE-2 implemented on development (2026-12-01).**
>
> - **IRE-2 (062432f):** closed job specs, hold-out refusal, and the `research_jobs` queue (migration 0019,
>   development line only).
> - **IRE-1:**
>   - `research_engine/` holds the engine, backtest and protocol, reused unchanged from
>     `archive/techi/v03410-gen5`, plus a runner and a broker.
>   - The image is `docker/research-engine`: network none, read-only, non-root, CPU / memory / pids limits, no
>     broker credential. It is never in the API image (tested).
>   - The runner enforces the hold-out at five steps: the job window, the dataset (a dataset holding any bar at or
>     after 2026-08-10T00:00Z is refused as a whole), warm-up (only bars before the window), execution (only bars
>     closing by the window end) and the result (times inside the window).
>   - The broker leases from `research_jobs`, checks every staged input against its sha256 and records the result
>     sha256.
>   - A synthetic golden job (181 trades, pinned digest) is reproduced byte for byte in the container.
>   - **Limitation:** the recorded campaign trials all end at the 2026-08-11T01:15Z bar (A0 M-10), inside the
>     protected window. Reproducing them needs an operator decision under OD-07; IRE-1 acceptance therefore rests on
>     the pinned synthetic digest.
>
> **IRE-5 implemented on development (2026-12-01):**
>
> - `techi-research-evidence/1` ([format](architecture/RESEARCH_EVIDENCE_FORMAT.md),
>   `maq_api.research.evidence`, JSON schema in `docs/schemas/`) has two sources that are never equivalent:
>   Docker engine and native MT5 tester.
> - The bundle carries identity and provenance, engine and configuration hashes, the dataset and its window, the
>   trade-level schema and metrics, eligibility and limitations.
> - Integrity: evidence id, per-file sha256 and a duplicate key.
> - Every §5.3 negative test is refused.
> - The broker writes a validated bundle for container runs.
>
> **IRE-4 implemented on development (2026-12-01)** ([package](architecture/WINDOWS_TEST_PACKAGE.md),
> `maq_api.research.windows_package`, collector `Collect-TechiEvidence.ps1`):
>
> - **Package builder and checker.** `techi-windows-test-package/1` comes from a closed spec:
>   - the tester `.ini` / `.set` are generated (local agents only, no `[Common]` or login, no optimization, cloud,
>     forward, live or DLL);
>   - EX5 allow-list, one-time nonce, SHA-256 manifest and `SHA256SUMS`;
>   - `ToDate` <= 2026-08-08 (server offset and `ToDate` semantics margin).
> - **Collector (PowerShell 5.1).** Read-only, no network or process start. It captures the native report, deals,
>   trades, logs, configuration, terminal build, installed EX5 hash and history fingerprints, and lists missing
>   evidence.
> - **Seal.** The collection becomes a `techi-research-evidence/1` bundle of source `mt5_native_tester`. Missing
>   required evidence, tampering, another nonce, credential markers and any warm-up, tick, deal or trade time on or
>   after 2026-08-10 are refused.
> - **QA.** Package checker PASS and collector lint PASS (synthetic tests). Windows acceptance is manual (operator).
>
> IRE-4 was accepted by the operator at `f181397` (development).
>
> **IRE-3 implemented on development (2026-12-01)** (`research_engine/ea_build.py`, allow-list
> `config/research/ex5_allowlist.json`, [evidence](evidence/ire3/IRE3_LAB_REBUILD.json)):
>
> - **Lab copies (operator approval, read-only, SHA-256 verified):**
>   - image `techi-mt5:89107cf6f57f` (`33b6eb90`), no embedded credentials;
>   - the EA lab prefix (MetaEditor 5.0.0.6328, never logged in); the production MT5 volume was not touched.
> - **Development Mac:** it is arm64, and MetaEditor crashes under x86-64 emulation, so the compile of record needs
>   an x86-64 host.
> - **One approved lab compile on techi-bot** (throwaway container, network none, scratch removed):
>   - 0 errors / 0 warnings;
>   - EX5 `0629955b`, while the recorded EX5 from the same source is `11ad7e4d`.
> - **Revised criterion (operator decision 2026-12-01).** IRE-3 engineering and compilation are **ACCEPTED** under
>   it:
>   - a successful MetaEditor 6328 compile;
>   - artifact-specific integrity;
>   - immutable build provenance: hashes of the source, dependency, compiler, image, Wine prefix and EX5;
>   - functional validation.
> - **Recorded as found:**
>   - binary reproducibility is **NOT MET**;
>   - functional equivalence is **NOT VERIFIED**;
>   - the cause is not established (non-determinism is not proven: no second build was run).
> - **Artifacts:**
>   - `11ad7e4d` is kept unchanged;
>   - `0629955b` is recorded but **not authorized**; a rebuilt EX5 needs its own functional acceptance before
>     promotion.
> - **SHA-256:** exact verification stays mandatory for distribution, installation and evidence collection.
> - IRE-6 uses the same lab.
>
> **IRE-7 prepared:** package `ire7-s01-todate-001` (sha `9d19c858`):
>
> - EX5 `0193e58c`, S01 LIVE_PARITY, XAUUSD M1 with real ticks. The EX5 has its own provenance and allow-list role
>   `research`, independent of the IRE-3 rebuild:
>   - lab compile 2026-11-27 of `883cfa0` (clean), rc 1, 0 errors / 0 warnings, compile log `c10ea3bd`;
>   - `expected.json`, R6.3 `PROVENANCE.json` and `INVENTORY.sha256`;
>   - its toolchain hashes were not recorded at the time, and W8 did not bind the EX5 in `run.json` (M-18). The IRE-7
>     collector binds it (`expert_match`).
> - tester window 2026.05.11–2026.07.31, everything before 2026-08-10;
> - [operator runbook](evidence/ire7/IRE7_OPERATOR_RUNBOOK.md).
>
> **IRE-7 DONE (PASS), 2026-12-01**, recorded in [IRE7_ACCEPTANCE.json](evidence/ire7/IRE7_ACCEPTANCE.json):
>
> - **Attempt 2:** package `ire7-s01-todate-002`, a fresh native run. Client build 6328, tester agent 6230; 100 % real
>   ticks, 37,617,950 ticks, 80,554 bars.
> - **Sealed:** collection `6e0fdfd1`, sealed as evidence `a55f0b79` (`native_reference`).
> - **Verdict: ToDate is EXCLUSIVE.** The tester runs `[FromDate 00:00, ToDate 00:00)` server time. `last_tick_utc` is
>   2026-07-30T20:58:59Z, which is 23:58:59 server time (GMT+3). W8-type runs with ToDate 2026.07.31 did not test
>   July 31. The package margin rule is unchanged.
> - **Separate verdicts:**
>   - evidence integrity: PASS;
>   - engineering: PASS;
>   - profitability: not a qualification (net −564.79 USD, PF 0.47, research net −611.48).
> - **Attempt 1:** preserved supplementary evidence only. 21/21 files verified. The seal refused
>   `missing_evidence: report.htm`. The recovered-report collection is not sealed, and the History Quality
>   discrepancy is preserved.
> - **Seal defect fixed before sealing:** SHA256SUMS is now verified line by line, in the collector's order.
> - **Recorded as found:**
>   - `Deposit=20494.5` ran as 20 494.00;
>   - the terminal pre-downloaded the 2026-08..12 tick files onto the operator's machine. They were not used, not
>     collected and not read by AQ, and are protected under OD-06.
>
> **IRE-6 recorded FAIL (2026-12-01)**, in [IRE6_RESULT.json](evidence/ire6/IRE6_RESULT.json):
>
> - **The run:** one authorized run on techi-bot in a disposable, network-none copy of the lab.
> - **Result:** MT5 6328 starts headless under Wine, then *"tester not started because the account is not
>   specified"*.
> - **Why no retry:** a pass would need an account and broker data. Both are excluded, and a connected terminal also
>   downloads data past the hold-out. Native Windows stays the fallback.
>
> **A3 COMPLETE (CONDITIONAL PASS).** The condition: IRE-1 campaign-digest reproduction waits for OD-07.
>
> **A4-1 DONE on development (2026-12-01)**, in [A4_1_DEV_VERIFICATION.json](evidence/a4/A4_1_DEV_VERIFICATION.json):
>
> - migration 0020 adds append-only tables, and nothing is activated;
> - as `techi_app`, `dbroles verify` passes 25/25;
> - `a55f0b79` is imported byte-faithfully, and the re-import is a no-op;
> - W8 S01/S02 are recorded as `LEGACY_UNVERIFIED`;
> - the read-only API is in place.
>
> **2026-12-01, OD-10 and OD-26 decided:**
> - **UI-4 Research Dashboard:** implemented on development.
> - **Promotion:** switched off (`promotion_disabled`).
> - **Attribution foundation:** implemented. Migration 0021 is only a proposal
>   ([MULTI_TERMINAL_ATTRIBUTION.md](architecture/MULTI_TERMINAL_ATTRIBUTION.md)).
> - **Consolidated RC `v03.6.0-rc1`:** built (image `00af9808`, 0 Critical) and verified at runtime
>   ([RELEASE_STATUS §6g](RELEASE_STATUS.md)).
>
> **`v03.6.0-rc1` DEPLOYED 2026-12-01 16:03 UTC** ([RELEASE_STATUS §6h](RELEASE_STATUS.md)):
> - schema 0020; `dbroles` 25/25;
> - `a55f0b79` imported in production;
> - per-provider compact active.
>
> **Development after the deploy (2026-12-01):**
> - **Evidence storage integration:** the store is in `api_state` (backed up), with the reviewed overlay, the hardened
>   store, upload limits, `verify-store`, and a real-evidence upload workflow that passes.
> - **Multi-terminal foundations:** bindings, the fail-closed identity check, explicit routing and `/terminals`.
> - **`v03.6.1-rc1`:** DEPLOYED 2026-12-01 17:23 UTC (`c7c80ace`). Evidence uploads are enabled, the store lives
>   in `api_state` with its backup and restore verified, and `a55f0b79` is intact ([RELEASE_STATUS §6i](RELEASE_STATUS.md)).
>
> **Multi-terminal (developed 2026-12-01):** migration 0021 revision 2 accepted as the baseline and
> implemented (MT-1 schema, MT-2 writers, MT-3 API and dashboard `/terminals`); PostgreSQL 18.7 verified, `dbroles`
> 31/31. In production since v03.7.0-rc1 (2026-12-02), the second terminal with it (reconciled 2026-12-30; [MT4_SECOND_TERMINAL.md](architecture/MT4_SECOND_TERMINAL.md)).
>
> **MT-5 (developed 2026-12-01, in production since v03.7.0-rc1; recording stays off):** per-terminal gateway configuration, independent monitors with heartbeat,
> fail-closed identity, permissions (global AND terminal), reconciliation and attribution, opt-in recording, dashboard
> status; verified on two isolated gateway apps. 0021 runbook: [migration-0021.md](../deploy/runbooks/migration-0021.md).
>
> **Open (multi-terminal):**
> - MT-6 code: a gateway deals route with genuine deal tickets, the reviewed `ea-scalping` row, EA assignment binding,
>   the terminal entry in a reviewed overlay;
> - production release of 0021 (D-5): a new RC image, approval of its digest, then the runbook.
>
> **2026-12-02:**
> - **Decisions:** D-1..D-8 recorded (OD-37); D-1 completed: a dedicated IC Markets Raw Spread DEMO account.
> - **RC `v03.7.0-rc1`:** built and container-verified. Api `89686e32`, gateway `38c2ee96`
>   ([§6j](RELEASE_STATUS.md)).
>
> **Tracking:** GitHub issue #25 (split from #21).
>
> **2026-12-02 production:** v03.7.0-rc1 Stage 1 deployed; Stage 2 held by the D3 gate. On ea-scalping, the
> first login was refused as `Invalid account`.
>
> **Open:**
> - **v03.7.2-rc1 DEPLOYED** 2026-12-02 10:57 UTC (api `6bdce115`): Settings > MT5 accounts gets a tab per terminal and one "Connect to <terminal>"; the Terminals page becomes read only.
> - **Operator (v03.7.1-rc1 deployed):** configure, bind and first-login the ea-scalping DEMO account from the dashboard. The earlier host credential is wiped. Multi-terminal acceptance follows only after a successful real DEMO connection.
> - **RC v03.7.1-rc1 built:** api `61d747b1`; deploy runbook `deploy/runbooks/terminal-lifecycle.md`; needs approval of the exact digest.
> - **Deferred until this phase ends:** A2 P0, OD-01, OD-02, OD-07, OD-28 and D3.
> - **Maintenance:** the importer CLI `package` path does not store the package archive (`verify-store`
>   `store_missing` after a CLI registration). Production is not affected; it registered through the API.
>
> **Remaining operator actions:**
> - approve the exact api digest for production 0021 (runbook `deploy/runbooks/migration-0021.md`);
> - approve the gateway image separately (it also ships D3, #10);
> - accept ADR-0022;
> - D-7: authorize the `ea-scalping` install and provision its secrets on the host (investor password first);
> - later: binding, risk declaration, Gold Bot assignment and any trading authorization.
>
> REAL stays prohibited.


Renamed 2026-11-30 from "Windows Research Lab" after the operator architecture decision (OD-20). Design:
[architecture/INTEGRATED_RESEARCH_ENGINE.md](architecture/INTEGRATED_RESEARCH_ENGINE.md).

| Field | Content |
|---|---|
| Objective | A Docker-first research engine inside TECHI Quant (engine, jobs, compile of record, evidence) plus a manual native Windows test package for the capabilities that need Windows (W-1..W-4) |
| Status | COMPLETE (CONDITIONAL PASS) 2026-12-01, development only: IRE-1..IRE-5 DONE_DEV (IRE-3 under the revised criterion, IRE-4 accepted), IRE-7 DONE (PASS), IRE-6 recorded FAIL. Condition: IRE-1 campaign-digest reproduction waits for OD-07. No Windows VM is planned. Today tester research and DEMO execution share one operator laptop (M-17) |
| Historical ids | `EA-LAB` (ToDate discrepancy re-test) |
| Dependencies | A2 P0 track, B1 (doc 17) |
| Required implementation | IRE-1 `research-engine` image (engine, backtest, protocol; network none). IRE-2 `research_jobs` queue and job spec with hold-out refusal. IRE-3 `ea-build` job on the EA lab image + EX5 allow-list. IRE-4 manual Windows package builder, checker and PowerShell 5.1 collector. IRE-5 `techi-research-evidence/1` spec for the A4 importer. IRE-6 optional Wine Strategy Tester spike (non-production). IRE-7 `EA-LAB` ToDate re-test (one manual native run) |
| Acceptance | IRE-1..IRE-5 PASS, IRE-7 recorded, IRE-6 recorded PASS or FAIL. No Windows VM; no DEMO key in any research container or package |
| Minimum tests | IRE-1 reproduces recorded campaign trial digests on seen data. Job-schema negative tests (hold-out job, unknown job type, free-form command). Package checker. Bundle negative tests (tampered file, reused nonce, unknown EX5, hold-out `.ini`, DEMO key inside, backslash paths). IRE-6 only on byte-identical S01 July output |
| Model | **Opus 5.5** for isolation, hold-out and evidence binding. **Sonnet 5.5** for images, jobs and PowerShell |
| Parallel | A6, A7, B2 (manual Windows steps serialized on the laptop) |
| Approvals | OD-20 decided (architecture only). OD-09 placement, OD-22 for DEMO EA execution tests; the research DEMO identity (D-A5-04, formerly OD-21) stays OPEN; implementation approval for A3, and each manual native run |

### A4 Evidence Integration

| Field | Content |
|---|---|
| Objective | Windows and DEMO evidence becomes AQ data (M-19) |
| Status | STARTED. **A4-1 DONE on development (2026-12-01)**, verified on PostgreSQL 18.7: migration 0020 (append-only), the importer, the read-only API (`/research/evidence`, `/research/legacy`, `/research/results`), the dashboard client types. `a55f0b79` imported, and W8 S01/S02 recorded as `LEGACY_UNVERIFIED`. In production since v03.6.0-rc1 (2026-12-01; reconciled 2026-12-30). `ea_*` tables are untouched ([verification](evidence/a4/A4_1_DEV_VERIFICATION.json)) |
| Historical ids | `TQIP-P1-P2` (P1-1/P1-2 importer and DEMO ledger), `LIVE-PAPER` (evidence import) |
| Dependencies | A3 (bundle format): met. A2 stabilization track (role split): met, deployed 2026-11-30 (AQ #13). Next task: [A4-1](architecture/A4_EVIDENCE_IMPORTER_TASK.md) |
| Required implementation | (1) `research_*` append-only tables + importer, separate from `ea_*`. (2) Import of the W8 S01/S02 ZIPs. (3) DEMO ledger import. (4) Live PAPER evidence import, plus the shipped `Stop-LivePaper.ps1` OBS-04 fix. (5) Read-only cards, built inside the A8 dashboard track. Migration numbering must follow Part B's 0018 |
| Acceptance | S01/S02 imported byte-faithfully; re-import is a no-op; a tampered bundle is rejected; existing `ea_*` untouched |
| Minimum tests | Bundle verification + idempotency unit tests; import of the W8 ZIPs and one PoC bundle; tamper rejection |
| Model | **Sonnet 5.5** for the importer and migration. **Opus 5.5** for the provenance review |
| Parallel | A6, A7, B2 |
| Approvals | Deploy approval |

### A5 Strategy Factory & Learning Loop v2

| Field | Content |
|---|---|
| Objective | Learn why strategies fail without leaking validation or hold-out data (M-12, M-13, M-14, M-26) |
| Status | IMPLEMENTED 2026-12-02 for every unblocked part (467ff26; docs/phase-3/A5_RESEARCH_LEARNING_ENGINE.md): OD-09/16/17/18/19 decided; spans + firewall, profiles, N_raw accounting + experiments, Docker validator (dev), lessons, AI agent interfaces (paid off), dossier, Research > Learning. Blocked: V spans / first v2 iteration (A6), validator production install, paid agents, factory G4 on N_raw (techi-prereg/2). 23 versions, 0 PASS (doc 05) |
| Historical ids | `TQIP-P1-P2` (P2 Learning Loop) |
| Dependencies | A4. Validator host from A6 |
| Required implementation | LL-0..LL-7 (doc 15): decisions; span registry; lesson builder; external-trial importer; trial ledger v2 with N_raw binding (OD-17); hypothesis registry + diagnosis/QA agents (AI budget approval before LL-4); `techi-prereg/2`; validator host |
| Acceptance | L-1..L-9 PASS (doc 15); no validation or hold-out datum in any generator payload |
| Minimum tests | Lesson-builder determinism; firewall test on generator payloads; existing trial digests reproduce |
| Model | **Opus 5.5** for the methodology and leakage rules. **Sonnet 5.5** for builders and reports |
| Parallel | B3, A6, A7, A8 |
| Approvals | OD-16, OD-17, OD-18, OD-19, OD-09, OD-08. AI budget before LL-4 |

### A6 Research Infrastructure & Historical Data

| Field | Content |
|---|---|
| Objective | A data foundation that can test regime robustness (M-27, M-32) |
| Status | STARTED 2026-12-02: infrastructure implemented (dataset manifests + register + host command, cost register, v2 protocol draft, Research > Data, capacity assessment; docs/phase-3/A6_HISTORICAL_DATA.md). Blocked on operator data: no 2018-2023 export (OD-34), timezone verdicts, commission statement (OD-33), V classification, validator production approval |
| Historical ids | `TQIP-P3`, `SF-2B` (engine and evaluator host) |
| Dependencies | A2 P0 track (hold-out boundary OD-06) |
| Required implementation | (1) Operator export of XAUUSD M1/ticks 2018–2023 (OD-34; runs on the shared laptop, so serialize with B2). (2) Timezone verdict per year. (3) Historical news calendars with SHA-256. (4) Cost-model register: IC Standard vs Raw (OD-33). (5) Linux research VM / validator, plus an isolated hold-out evaluator image with network none (OD-09) |
| Acceptance | Coverage report per year with gaps listed; CONSISTENT timezone per year (or a corrected rule); calendars hashed; cost register version recorded |
| Minimum tests | Calendar builder tests; history probe vs export spot check; evaluator network-none check |
| Model | **Sonnet 5.5** for the tools. **Opus 5.5** for the timezone and cost methodology. **Haiku 5.5** for coverage tables and hash lists |
| Parallel | A1, A3, A4, A5, A7, B1 |
| Approvals | OD-06, OD-09, OD-33, OD-34; the operator export |

### A7 AI Trading & PAPER Improvement

| Field | Content |
|---|---|
| Objective | Make PAPER evidence attributable and fix the exit geometry under controlled experiments (M-15, M-31) |
| Status | STARTED (partial), see §2 (reconciled 2026-12-30). Record of 2026-11-28: AI-signal PAPER is deployed and running: 31 rows = 30 counted + 1 sizing_error; net −510.26 USD (doc 20 §6) |
| Historical ids | `TQIP-P5`, `F7`, `F17-A`, `AIR`, `3.4`, `3.5`, `CR-2`, `CR-3..5` (not authorised) |
| Dependencies | A2 P0 track (OD-06, OD-07). The counterfactual replays quotes inside the open hold-out window, so it runs only under the OD-23 policy |
| Required implementation | (1) Freeze an evaluation epoch. (2) Read-only counterfactual (TQIP P5-1), reusing the F18-B evidence. (3) Shadow A/B (P5-2) with pre-declared criteria and ≥ 50 trades per arm; needs a deploy approval. (4) SL/TP representative rule + optional Gemini `time_horizon` (`F17-A`). (5) Apply or hide the three AI-registry settings (`AIR`). (6) Crypto: record 3.4 acceptance (72 h + one restart); decide 3.5 and the crypto schedule (OD-24); CR-2 review ~2027-02-22. `CR-3..5` stay not authorised |
| Acceptance | Pre-declared criteria evaluated at a fixed trade count before any live PAPER change; shadow arms never place orders; locks unchanged |
| Minimum tests | Representative-selection unit test; "shadow arms place no orders" test; signal_paper regression |
| Model | **Opus 5.5** for the experiment design and data policy. **Sonnet 5.5** for the implementation |
| Parallel | A1, A3–A6, B1–B3 |
| Approvals | OD-06, OD-07, OD-12, OD-23, OD-24. Deploy approval; any live PAPER change |

### A8 Dashboard & Operational Integration

| Field | Content |
|---|---|
| Objective | One Control Center that tells the truth about state (M-21, M-29, M-20) |
| Status | STARTED. UI-1 integrated in development at `c46ec3a` and completed (A7-01, A7-07..A7-10) on `task/a8-ui1-completion`. OD-26 approved 2026-11-30 for offline development and release preparation only. Release candidate on the production baseline: see [RELEASE_STATUS §6a](RELEASE_STATUS.md#6a-ui-1-release-candidate). Deployment approval pending. |
| Historical ids | `SCH` (dry-run/off banner), `L10N`, `TQIP-P1-P2` (P1-3 views) |
| Dependencies | UI-1 can start after A0 acceptance (doc 16). The rest depends on the A2 stabilization track (health). UI-4 depends on A4 |
| Required implementation | UI-1: effective-state ribbon + scheduler banner (one read-only endpoint). UI-2: navigation and terminology. UI-3: governance, history and release views. UI-4: workers, EA, learning, data and health. Message codes for the lab and AI-config errors (`L10N`). OD-26 recommends adding an engage-only kill switch and a read-only viewer role |
| Acceptance | Doc 08 criteria per increment; no new write path without reauth |
| Minimum tests | Component tests of the changed views; the existing dashboard suite stays green; a route check that no new write route lacks reauth |
| Model | **Sonnet 5.5** for the UI. **Haiku 5.5** for i18n keys and message codes |
| Parallel | Everything except other dashboard work (single owner) |
| Approvals | OD-26. Deploy approval per increment |

### A9 Final Integrated Acceptance

| Field | Content |
|---|---|
| Objective | Accept the integrated system end to end |
| Status | NOT STARTED |
| Historical ids | `LC` (first lifecycle transition), `3.8` (release acceptance), `FACR` (backlog after A9 only; its labels "A1–A7/B1–B3" are not program ids) |
| Dependencies | A1..A8, B1..B3 (doc 17). B4..B6 are optional |
| Required implementation | Run: research job → evidence → lesson → campaign → (only if a PASS exists) hold-out → Qualified PAPER. Import the DEMO evidence, if B5 ran. Independent QA |
| Acceptance | Operator acceptance against the phase acceptance criteria above |
| Minimum tests | One E2E run; a trust-boundary review |
| Model | **Opus 5.5** (independent QA) |
| Approvals | Operator acceptance |

### B1 R6.4.1 Safety Remediation

> Not to be confused with the 2026-11-16 Ubuntu "B1" installation preparation report (historical; redacted copy on branch `techi/docs-recovery`).

| Field | Content |
|---|---|
| Objective | Fix the confirmed DEMO-path defects in R6.4 (M-16) |
| Status | COMPLETE (CONDITIONAL PASS), see §2 (reconciled 2026-12-30). The R6.4 package 2e2bddbf must still not be installed (F-3, F-4 confirmed) |
| Historical ids | `R6.4.1`, `R6.4` |
| Dependencies | A0; OD-14 |
| Required implementation | F-3: reset the slippage-failure counter and use `abs()`. F-4: entry counters after a D-3 close. Optional F-2: research limits on commission-adjusted equity. R6.2 stays disabled. Package + QA (TQIP P0-1). Gold Bot repo only |
| Acceptance | QA PASS: host tests for F-3/F-4; mutation suite 28/28 + new; R5 profile unchanged; lab compile 0/0 |
| Minimum tests | Host tests F-3 and F-4; mutation suite; one lab compile (network none) |
| Model | **Sonnet 5.5** for the MQL5 fix. **Opus 5.5** for the safety QA |
| Parallel | A1, A2, A6, A7, A8 (different repository) |
| Approvals | OD-14 to implement. Installing the package is a separate approval |

### B2 Windows Acceptance W9–W13

| Field | Content |
|---|---|
| Objective | Native proof of the R6.4.1 operating procedures |
| Status | NOT STARTED (W9–W13 NOT RUN) |
| Historical ids | `W9-W13`, `R5-SB` (state statement), `R5` (retire after PASS) |
| Dependencies | B1 QA PASS |
| Required implementation | (1) Operator records the current terminal state first: did R5 Stage B run, Live PAPER state, R6.2 state (A1-D27). (2) W9–W13: migration, smoke, W12 expiry drill (separate approval), restart latch, N-01..N-07. (3) Archive R6.2 at W10. (4) Retire R5 for execution tests |
| Acceptance | All N-tests PASS; collector ZIP SHA-256 reviewed; R5 untouched |
| Minimum tests | N-01..N-07 (operator, native) |
| Model | **Opus 5.5** for the acceptance verdict. **Haiku 5.5** for the collector-ZIP checklist |
| Parallel | A3, A4, A7. Not with any other laptop activity |
| Approvals | OD-14 (covers W9–W13), OD-22 (separate DEMO account), the W12 drill approval |

### B3 R6.5 Research Integration

| Field | Content |
|---|---|
| Objective | A research EA v2 that produces methodology-grade evidence (M-12, M-18) |
| Status | STARTED (partial), see §2 (reconciled 2026-12-30). W8: technical PASS, data CONDITIONAL, financial FAIL (reported by the W8 report) |
| Historical ids | `W8`, `R6.3`, `R6.5`, `R6-C` (keep disabled), `TQIP-P6` (optional, tester-only) |
| Dependencies | A6 (data), A3 (engine + manual Windows package). W8 closure can happen now (operator ~1 h) |
| Required implementation | (1) Close W8/R6.3: the operator supplies the native report, Journal and Settings (OD-15). (2) R6.5 B-1..B-13: immutable versions; engine/2 with July regression; tick MFE/MAE; random-entry benchmark; period-class guard; provenance fields. (3) Hold-out guard on both clocks per OD-06 |
| Acceptance | July regression byte-identical; guards tested; QA PASS |
| Minimum tests | Host tests; July regression on the Docker engine twin, with a native reference run from an A3 manual package; hold-out guard test |
| Model | **Opus 5.5** for the methodology. **Sonnet 5.5** for MQL5 |
| Parallel | A5, A7, A8 |
| Approvals | OD-15, OD-16, OD-17, OD-06, OD-34. Approval to build |

### B4 Strategy Campaigns

| Field | Content |
|---|---|
| Objective | Test pre-registered hypotheses on new data |
| Status | NOT STARTED |
| Historical ids | `R6.5` (Campaign 6), `SF-MTF-H1` (decide the H1 basis before any H1 campaign) |
| Dependencies | B3; A5 (LL-3..LL-5) |
| Required implementation | S01/S02 unchanged on 2018–2021. Then ≤ 6 pre-registered variants → D → V once → C veto → H once (separate approval) |
| Acceptance | Gates as decided. If nothing passes, the result is NO QUALIFIED VARIANT, and V is never reused |
| Minimum tests | Pre-registration hash check; hold-out job token required |
| Model | **Opus 5.5** |
| Parallel | A7, A8 |
| Approvals | OD-16, OD-17, OD-19. Campaign approval, AI budget approval, hold-out approval |

### B5 Controlled DEMO Execution: BLOCKED

| Field | Content |
|---|---|
| Objective | Bounded execution evidence (not profit) |
| Status | **BLOCKED**. Autonomous DEMO is locked |
| Historical ids | `W15` |
| Dependencies | B2 PASS, A4, OD-22, **explicit written operator approval** |
| Required implementation | W15: one supervised campaign, ≤ 3 trades, S01 or S02, on a separate DEMO account. Evidence imported via A4 |
| Acceptance | Execution evidence only |
| Minimum tests | Locks verified before and after; emergency-stop drill |
| Model | **Opus 5.5** for the safety gate review |
| Parallel | None (exclusive use of the laptop) |
| Approvals | OD-22 + explicit written approval |

### B6 Integrated EA Lifecycle Management

| Field | Content |
|---|---|
| Objective | EA versions, assignments and evidence managed from AQ |
| Status | NOT STARTED. The EA bridge code is in production but inert: no key, overlay off, 0 portfolios (doc 02 `EAB` row) |
| Historical ids | `EA-PROD`, `EAB`, `SF-3`, `EA-V1`, `LIVE-PAPER` |
| Dependencies | A4, A8 UI-4, B5 |
| Required implementation | (1) Decide where the EA runs (OD-20; `EA-PROD` is blocked by architecture drift). (2) Bridge key + heartbeat. (3) Experimental/Qualified PAPER portfolios at 0.25 % with `counts_as_qualification` false (`SF-3`). (4) EA interpreter v1 native acceptance: E01–E12, parity, restart (`EA-V1`) |
| Acceptance | Lifecycle visible and audited; telemetry authenticity proven |
| Minimum tests | Bridge signature tests; heartbeat end to end; `ea_*` append-only |
| Model | **Opus 5.5** for telemetry authenticity. **Sonnet 5.5** for the implementation |
| Parallel | A7 |
| Approvals | OD-20. Approval per install |

## 4. The 69 historical phases by recommended action

Source: `work/a0-full-system-audit/pending_phases.json`. That file lists every historical phase whose A0 class is not COMPLETE; the COMPLETE ones are only in doc 02.

What each column means:
- **Original id, title, A0 class, priority, still relevant:** copied unchanged from `pending_phases.json`, except that the `SEC-ROT` title is reduced to categories under S4-D2.
- **Recommended action:** A0's recommendation word.
- **Target:** the program phase that owns the work. *Close as superseded* is an A0 **recommendation** (no program work; record the closure with a pointer during the A1 ADR sync). It becomes a closure only when the operator decides OD-30; none of the 17 is closed or accepted today.
- **ODs:** the consolidated decisions, mapped from A0's agent-level decision ids through doc 19 "Source mapping". Lower-level decisions that were not consolidated keep their `A1-Dxx` id.

Current status per phase (2026-11-28) is in [roadmap/PHASE_REGISTRY.json](roadmap/PHASE_REGISTRY.json) (`current_status_2026_11_28`).

**Changed since A0:**
- `GH-SYNC` is done by A2a.1 Stage 3.
- Its A0 blocker "repository is PUBLIC" was refuted by A0 QA (doc 20 §2.2): both repositories were private then. *Since then
  `techi-agent-quant` has been made public (checked 2026-12-22; DECISIONS [OD-29](phase-3/DECISIONS.md#od-29) context 2026-12-19).*

### complete (15)

| Original id | Title | A0 class | Pri | Target | ODs | Still relevant |
|---|---|---|---|---|---|---|
| `BK-9` | Off-VM backup copy | PENDING | P0 | A2 (P0 continuity & security track) | OD-02 | off-VM (NAS) copy ran 2026-12-09 to 2026-12-13; disabled by operator policy since 2026-12-13 |
| `GH-SYNC` | Source of production and EA work exists only on the Mac | PENDING | P0 | A2 (P0 continuity & security track) | OD-01 | yes |
| `W8` | R6.3 S01/S02 July research acceptance | IMPLEMENTED_NOT_ACCEPTED | P0 | B3 | OD-15 | yes |
| `OD-P5` | Seal the real protected hold-out | PENDING | P2 | A1, A2 (P0 continuity & security track) | OD-09, OD-10, OD-06, OD-07, OD-08 | yes |
| `TQIP-P5` | AI-signal PAPER counterfactual (P5-1) and shadow A/B (P5-2) | PENDING | P1 | A7 | OD-23 | yes |
| `TQIP-P1-P2` | v03.5.2: Windows evidence importer, DEMO ledger import, dashboard views, Strategy Learning Loop v2 | PENDING | P1 | A4, A5, A8 | OD-09, OD-10 | yes |
| `TQIP-P3` | Data foundation 2018-2023 | PENDING | P1 | A6 | OD-34, OD-06 | yes |
| `R5-SB` | R5 Stage B time-boxed autonomous DEMO | NOT_VERIFIABLE | P1 | B2 | A1-D27 | yes |
| `R6.3` | R6.3 research EA (Strategy-Tester only), Phases A-F | IMPLEMENTED_NOT_ACCEPTED | P1 | B3 | OD-15 | yes |
| `3.8` | Production readiness (re-scoped to on-prem) | PENDING | P2 | A2, A9 (P0 continuity & security track; stabilization track) | OD-02, OD-27 | yes |
| `3.2a` | Local security foundation (ADR-0015 still Proposed) | IMPLEMENTED_NOT_ACCEPTED | P3 | A1 | OD-30, OD-31 | yes |
| `P2.5/ADR-0013` | Freshness/provenance ADR-0013 (OD-11) | IMPLEMENTED_NOT_ACCEPTED | P3 | A1 | OD-30, OD-31 | yes |
| `3.7/ADR-0016` | MT5 under Wine in the VM (ADR-0016 Proposed) | IMPLEMENTED_NOT_ACCEPTED | P3 | A1 | OD-30, OD-31 | yes |
| `H3-C` | On-prem infrastructure docs (Proxmox → Hyper-V Rev. 2) | PARTIALLY_IMPLEMENTED | P3 | A1 | OD-30, OD-31 | yes |
| `SEC-ROT` | Secret rotation (host remote-management and remote-access credentials, test-generated DB password/session key) | PENDING | P1 | A2 (P0 continuity & security track) | OD-03, OD-04 | yes |

### fix (10)

| Original id | Title | A0 class | Pri | Target | ODs | Still relevant |
|---|---|---|---|---|---|---|
| `R6.4.1` | R6.4 DEMO-path fixes F-3, F-4 (optional F-2) | PENDING | P0 | B1 | OD-14 | yes |
| `R6.4` | R6.4 simplified DEMO operation package | IMPLEMENTED_NOT_DEPLOYED | P0 | B1 | OD-14 | yes |
| `MT5-D3` | Gateway server-time offset detected on the MetaQuotes bootstrap | DEPLOYED 2026-12-18 (observe the DST switch on 2027-03-14) | P1 | A1 | OD-25 | yes |
| `SCH` | AI Scheduler modes (0017), ADAPTIVE_HYBRID live | IMPLEMENTED_NOT_ACCEPTED | P2 | A8, A2 (stabilization track) | — | yes |
| `AIR` | AI model registry gaps (max_retries, effort/thinking, Fusion overrides MT5-only) | IMPLEMENTED_NOT_ACCEPTED | P3 | A7 | — | yes |
| `MT5-D2` | Provenance broker_company shows the terminal distributor | PENDING | P3 | A1 | — | yes |
| `MT5-LU` | Supervisor restart after MT5 LiveUpdate | PENDING | P3 | A1 | — | yes |
| `L10N` | Message codes for lab / AI-config errors | PARTIALLY_IMPLEMENTED | P3 | A8 | — | yes |
| `CI-BILL` | GitHub Actions unavailable since 2026-11-21 | BLOCKED | P2 | A2 (stabilization track) | OD-29 | no: CI runs on GitHub since 2026-12-19 ([record](evidence/release/CI_PERFORMANCE_2026_12_20.json)); OD-29 recorded closure awaits the operator |
| `F17-A` | SL/TP representative and Gemini time_horizon | PENDING | P3 | A7 | A1-D22 | yes |

### release (2)

| Original id | Title | A0 class | Pri | Target | ODs | Still relevant |
|---|---|---|---|---|---|---|
| `v0351` | v03.5.1 promotion pipeline + 0.25 % experimental PAPER risk | IMPLEMENTED_NOT_DEPLOYED | P1 | A1 | OD-09, OD-10, OD-08, OD-11, OD-32 | yes |
| `RISK-025` | Experimental PAPER risk 0.25 % default (65f62c9) | IMPLEMENTED_NOT_DEPLOYED | P1 | A1 | OD-09, OD-10, OD-12 | yes |

### integrate (5)

| Original id | Title | A0 class | Pri | Target | ODs | Still relevant |
|---|---|---|---|---|---|---|
| `SF-2B` | Research engine (engine.py, backtest.py, protocol.py) not in any release image | IMPLEMENTED_NOT_DEPLOYED | P1 | A6, A1 | OD-09, OD-10 | yes |
| `LIVE-PAPER` | Live PAPER on the operator's Windows terminal (EX5 446aa496, C07-06) | NOT_VERIFIABLE | P1 | A4, B6 | A1-D27 | yes |
| `EAB` | EA file bridge (signed manifests) in production | IMPLEMENTED_NOT_DEPLOYED | P2 | B6 | OD-20 | yes |
| `SF-3` | Isolated factory PAPER (Experimental/Qualified PAPER portfolios) | IMPLEMENTED_NOT_DEPLOYED | P2 | B6 | OD-20 | yes |
| `H2` | H2 findings H2-F01..F16 closure tracking | PARTIALLY_IMPLEMENTED | P3 | A2 (stabilization track) | — | partly |

### re-test (6)

| Original id | Title | A0 class | Pri | Target | ODs | Still relevant |
|---|---|---|---|---|---|---|
| `W9-W13` | Windows native N-tests with R6.4.1 | PENDING | P0 | B2 | OD-14, OD-22 | yes |
| `F7` | AI-signal PAPER trading (signal_paper) | IMPLEMENTED_NOT_ACCEPTED | P1 | A7 | OD-23 | yes |
| `EA-V1` | TECHI Strategy EA interpreter v1 native acceptance | IMPLEMENTED_NOT_ACCEPTED | P2 | B6 | — | yes |
| `EA-LAB` | Windows acceptance R1-R4 / R4.2 (ToDate discrepancy) | IMPLEMENTED_NOT_ACCEPTED | P3 | A3 | — | partly |
| `LC` | Strategy lifecycle + Strategy Manager (0015) | IMPLEMENTED_NOT_ACCEPTED | P3 | A1, A9 | — | yes |
| `3.4` | Binance market data acceptance (T-BINR-02/03) | IMPLEMENTED_NOT_ACCEPTED | P3 | A7 | OD-24 | yes |

### replace (1)

| Original id | Title | A0 class | Pri | Target | ODs | Still relevant |
|---|---|---|---|---|---|---|
| `H3-B` | Governance drafts: ADR-0010/0012 amendments, D-55..D-58 | IMPLEMENTED_NOT_ACCEPTED | P3 | A1 | OD-30, OD-31, OD-20 | yes |

### defer (13)

| Original id | Title | A0 class | Pri | Target | ODs | Still relevant |
|---|---|---|---|---|---|---|
| `R6.5` | R6.5 research build and Campaign 6 | BLOCKED | P2 | B3, B4 | OD-16, OD-17, OD-34 | yes |
| `W15` | One bounded autonomous DEMO execution campaign | BLOCKED | P2 | B5 | OD-14, OD-22 | yes |
| `EA-PROD` | TECHI Strategy EA install in the production server terminal | BLOCKED | P2 | B6 | OD-20 | uncertain |
| `R5` | R5 DEMO_ONLY execution EA (frozen) | IMPLEMENTED_NOT_ACCEPTED | P3 | B2 | A1-D27 | until R6.4.1 is accepted |
| `R6-C` | S03-S06 advanced modules | PENDING | P3 | B3 | A1-D24 | low |
| `TQIP-P6` | Martingale/grid tester-only lab | PENDING | P3 | B3 | — | low |
| `SF-MTF-H1` | H1 research programme | PARTIALLY_IMPLEMENTED | P3 | B4 | A1-D18 | maybe |
| `3.5` | Crypto LLM-signal paper | IMPLEMENTED_NOT_ACCEPTED | P3 | A7 | OD-24 | partly |
| `CR-2` | Crypto Phase 2 paper (rule ensemble + LLM veto, three ledgers) | IMPLEMENTED_NOT_ACCEPTED | P3 | A7 | OD-24 | yes |
| `CR-3..5` | Crypto real-money readiness / minimal real money / scale | PENDING | P3 | A7 | — | later |
| `FACR` | Future roadmap: AI Research Lab A1-A7, trading modes B1-B3, adaptive capital C1-C4, multi-MT5 | PARTIALLY_IMPLEMENTED | P3 | A9 | A1-D26 | later |
| `B-2` | Release signing | PENDING | P3 | A2 (stabilization track) | A1-D10 | low (LAN-only) |
| `BASE` | December base-image bump (D-P1-1) | SUPERSEDED | P3 | A2 (stabilization track) | A1-D28 | maintenance |

### close-as-superseded (17)

**Recommended closures, not accepted.** A0 recommends closing these 17 as superseded. Each closure is pending the
operator decision OD-30 (plus OD-31 for `ADR-0021` and `3.1B`, OD-13 for `F17-BL`, OD-14 for `R6-A..D/R6.1/R6.2`).
None is closed, accepted or done; the A0 class column is unchanged.

| Original id | Title | A0 class | Pri | Target | ODs | Still relevant |
|---|---|---|---|---|---|---|
| `R6-A..D/R6.1/R6.2` | R6 scalping DEMO build and news-signer fixes | SUPERSEDED | P3 | close as superseded | OD-14 | no |
| `SF-4` | Library / compare UI incl. Gold Bot + Binance | PARTIALLY_IMPLEMENTED | P3 | close as superseded | — | low |
| `3.3` | Configuration Center (history cutover never done) | PARTIALLY_IMPLEMENTED | P3 | close as superseded | — | no |
| `3.6` | Dual-engine AI (budgets rejected, crypto schedule unused) | PARTIALLY_IMPLEMENTED | P3 | close as superseded | OD-24 | partly |
| `F17-BL` | F17 'final safe point' rollback rule | SUPERSEDED | P2 | close as superseded | OD-13 | no |
| `ADR-0021` | Automated DEMO execution of ensemble signals via the gateway | SUPERSEDED | P3 | close as superseded | OD-30, OD-31 | no |
| `F18-B` | Offline PAPER simulator audit series B2-B6 | ABANDONED | P3 | close as superseded | — | evidence only |
| `F18-C2` | Shadow ledgers | SUPERSEDED | P3 | close as superseded | — | no |
| `3.2b` | Linode provisioning (and the existing Linode VM / NPM) | SUPERSEDED | P2 | close as superseded | OD-30 | no |
| `3.1B` | Cloud-first architecture (ADR-0014 Accepted) | SUPERSEDED | P3 | close as superseded | OD-30, OD-31 | no |
| `R5-B..G` | Linode readiness sprint (Linode parts) | SUPERSEDED | P3 | close as superseded | — | no |
| `P2` | Phase 2 Windows gateway host items | SUPERSEDED | P3 | close as superseded | — | no |
| `L-1` | Legacy hedge-fund loop (checkpoints 0001-0050) | SUPERSEDED | P3 | close as superseded | — | no |
| `L-0` | Upstream roadmap / ADR 0001-0008 | SUPERSEDED | P3 | close as superseded | — | no |
| `GB-LEG` | Original Gold Bot programme (D1-D10, 10 open PRs, 20 open issues) | SUPERSEDED | P3 | close as superseded | OD-30 | no |
| `CAMP-3` | Campaign-3 (M15) | SUPERSEDED | P3 | close as superseded | — | no |
| `v03.4.5` | v03.4.5 release | SUPERSEDED | P3 | close as superseded | — | no |


## 5. Operator decisions → phases

Current decision status and scope are in [phase-3/DECISIONS.md](phase-3/DECISIONS.md); the A0 source is doc 19. Rows marked † had no blocked phase in A0 doc 17; Stage 4 assigns them here.

| OD | Topic (short) | Pri | Phase(s) |
|---|---|---|---|
| OD-01 | Off-Mac source preservation | P0 | A2 P0 (substance executed by A2a.1 Stage 3; still OPEN) |
| OD-02 | DECIDED 2026-12-09 (off-VM NAS copy); the off-VM copy is disabled by operator policy since 2026-12-13, verified local backups only; restore test not required since 2026-12-22 (never done, risk accepted) | P0 | A2 P0 |
| OD-03 | Host remote access on the production VM (M-04) | P0 | A2 P0; A0 acceptance |
| OD-04 | Host remote management + credential rotation (M-05) | P0 | A2 P0 |
| OD-05 | AI-agent host privileges on production (M-06) | P0 | A2 P0 |
| OD-06 | Canonical hold-out boundary | P0 | A2 P0, A6, A7, B3; A0 acceptance |
| OD-07 | Hold-out custody and budget | P0 | A2 P0, A7 |
| OD-08 † | Role of the hold-out | P1 | A1 (Part B gate), A5 |
| OD-09 | Research engine + hold-out evaluator host | P1 | A1 (Part B gate), A5, A6 |
| OD-10 | How v03.5.1 ships (split Part A / Part B) | P1 | A1 |
| OD-11 † | Approval policy with a single operator | P1 | A1 (Part B gate) |
| OD-12 | 0.25 % default for AI-signal PAPER too? | P1 | A1, A7 |
| OD-13 | Rollback baseline replacing F17 | P1 | A1 |
| OD-14 | Approve R6.4.1, then W9–W13 | P0 | B1, B2 |
| OD-15 † | W8 native artefacts | P0 | B3 |
| OD-16 | G3 definition / drawdown latch | P1 | A5, B3, B4 |
| OD-17 | Trial count binding G4 | P1 | A5, B3, B4 |
| OD-18 | Reclassify the factory OOS window as seen | P1 | A5 |
| OD-19 | Next factory direction | P1 | A5, B4 |
| OD-20 | Architecture for automated MT5 research: **decided 2026-11-30** (Docker-first); B6 EA location still open | P1 | A3, B6 |
| OD-21 | Windows research VM placement/edition/identity: **superseded** by OD-20 | P1 | — |
| OD-22 | Separate DEMO account for Windows EA tests | P1 | A3, B2, B5 |
| OD-23 | AI-signal PAPER evaluation policy | P1 | A7; A0 acceptance |
| OD-24 | Crypto AI PAPER | P2 | A7 |
| OD-25 | D3 option A approved for local code and synthetic tests. Release deadline 2027-03-14 | P1 | A1 |
| OD-26 | Control Center delivery and controls: **approved 2026-11-30** for offline UI-1 development and release preparation only | P2 | A8 |
| OD-27 | Alert channel | P1 | A2 stabilization |
| OD-28 | No REAL credentials on any terminal | P2 | A2 P0 |
| OD-29 | GitHub Actions billing | P2 | A2 stabilization |
| OD-30 † | Formal closure of superseded phases | P2 | A1 (closure records) |
| OD-31 | ADR governance sync + uncommitted doc edits | P2 | A1 |
| OD-32 † | PostgreSQL owner/app role split | P1 | A2 stabilization; A1 Part B gate |
| OD-33 † | Which account's costs the gates represent | P1 | A6 |
| OD-34 † | 2018–2023 export timing | P1 | A6, B3 |
| OD-35 † | Home access path (M-28) | P2 | A2 stabilization |

## 6. NOT VERIFIED items that affect planning

| Item | Why it matters | Where it is resolved |
|---|---|---|
| Whether R5 Stage B ever ran; the current Live PAPER, R5 and R6.2 state on the Windows terminal | B2 migration starts from an unknown state | B2 step 1 (A1-D27) |
| Linode VM current state (`3.2b`) | Decommissioning is irreversible | OD-30 (operator) |
| Earlier restore drill of 2026-11-16 (memory only) | There is no evidenced restore | none: not required since 2026-12-22 (OD-02) |
| KEK and recovery keys "recorded separately" (operator statement) | Continuity if the Mac is lost | A2 P0, HDD backup item |
| Two 8-digit test-fixture numbers ending in 361 | They may be real DEMO logins in pushed history | A2 P0 |
| Host capacity for Docker research containers (no Windows VM after OD-20) | A3 placement | OD-09 |
| HDD read-back possibly served from cache | Backup integrity | A2 P0, HDD backup item |
