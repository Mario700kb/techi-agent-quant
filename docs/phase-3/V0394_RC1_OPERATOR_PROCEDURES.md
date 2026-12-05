# v03.9.4-rc1 operator procedures (prepared 2026-12-04)

**Status 2026-12-04 22:50 UTC:**
- v03.9.4-rc1 is deployed, and §3.3 paid generation is released (v03.9.4-rc2).
- §1 and §2 remain operator actions in the dashboard. A host-side call would bypass the route's reauth and was
  refused.
- §3.1 and §3.2 stay disabled until an eligible candidate exists.

Release candidate: [RELEASE_STATUS §6t](../RELEASE_STATUS.md), [manifest](../evidence/release/V0394_RC1_MANIFEST.json).
Each procedure below needs its own explicit operator approval. Deploying the candidate itself changes no flag:
- paid generation, exploratory PAPER and candle recording stay disabled;
- AI-signal PAPER is unchanged;
- no EA execution, DEMO or REAL.

All numbers come from a read-only check on production on 2026-12-04. It ran the candidate API image `5921debb` in a
one-off container. Every write it made was inside a transaction or savepoint that was rolled back. Row counts were
identical before and after: audit 567, config versions 77, factory campaigns 4, strategy versions 29.

## 1. B3 hypothesis registration (prerequisite for B3 learning)

**State.** No hypothesis is registered in production. The three B3 wave-1 hypotheses exist only as frozen manifests:
- [hypothesis.B3-H1.json](b3/manifests/hypothesis.B3-H1.json), [-H3](b3/manifests/hypothesis.B3-H3.json) and
  [-H5](b3/manifests/hypothesis.B3-H5.json);
- format `techi-hypothesis/1`, frozen in `a34d2e0` before any B3 backtest.

**What is registered.** Exactly the manifest content, through the existing authorized route
`POST /api/v1/research/hypotheses` (session, CSRF and reauth).
- The plan with every body and expected sha256 is
  [B3_HYPOTHESIS_REGISTRATION.json](b3/registration/B3_HYPOTHESIS_REGISTRATION.json).

| Order | Expected key | Manifest (sha256) | Stored content sha256 | Applies to |
|---|---|---|---|---|
| 1 | h-0002 | B3-H1 (`5ebbb91e…`) | `b68673a5749a…` | H1-TSM, H1-TSM-V1 |
| 2 | h-0003 | B3-H3 (`e61c1165…`) | `10b3fad75292…` | H3-SPB, H3-SPB-V1 |
| 3 | h-0004 | B3-H5 (`13bbb956…`) | `6fd98dd4c0c2…` | H5-VEX, H5-VEX-V1 |

**Dry run (done, read-only).** `research_hypotheses.create` ran inside a savepoint and was rolled back:
- the stored content equals the manifest content 3/3 (the only normalization is that applies_to is sorted);
- no hypothesis exists, so there is no duplicate;
- all six versions are registered.

**Why not the dashboard form.** The "Propose hypothesis" form accepts one version and no `family`. It cannot
reproduce the frozen manifests byte for byte, so the procedure uses the same route with the full body.

**Steps (operator).** These are still to do (2026-12-04).
1. Sign in to the dashboard.
2. Open the 5-minute reauth window from any reauth prompt, or set PASSWORD and CODE in the script.
3. Paste [register_b3_hypotheses.console.js](b3/registration/register_b3_hypotheses.console.js) once into the browser
   console of that tab. It reads the CSRF token from `GET /api/v1/auth/session`, posts the three bodies in order and
   prints `OK` only when the stored sha256 equals the plan. It stops at the first difference.
4. Verification (Claude, read-only): 3 documents h-0002..h-0004 (h-0001 is an rc-0011 improvement-round hypothesis since 2026-12-05), status `proposed`, evidence_refs empty, sha256 as in
   the table above. N_raw 283 and N_sel 25 unchanged. No evidence, trial or campaign row changed.

**History rules.**
- Registration adds three immutable documents. Nothing recorded earlier is rewritten, and B3 is not rerun.
- Moving a hypothesis to `under_test`, `rejected` or `supported` is a SEPARATE operator decision. It needs accepted,
  learning-eligible evidence ids (rc-0002 or rc-0003) and a reason.
- A wrong registration cannot be deleted. It can only be `retired` with a reason.

## 2. First autonomous pilot campaign (prepared, NOT created; the operator creates and starts it)

**Requested allocation vs supported.** The requested allocation was 3 initial versions, up to 3 improved and 6 in
total. The existing workflow cannot express it:
- the initial generation request asks for `max_generated` / number of templates candidates;
- templates must be distinct, and only M15 v0.4 is ready;
- an improvement round asks for the remaining count, and it runs only while fewer than `max_generated` versions
  exist.

Two configurations are supported:
- **(A) Recommended, prepared below:** `max_generated` 6 and `max_iterations` 2. The first call asks for 6
  candidates. Improvement rounds (at most 2) use whatever remains when fewer than 6 are accepted. Total is 6 or fewer.
- **(B)** `max_generated` 3: 3 initial versions and no improvement round.

No feature is added to change this.

**Dashboard form** (Strategy Research > Automated campaigns > create):

| Field | Value |
|---|---|
| Name | SF-XAU-M15 autonomous pilot 1 |
| Mode | Generate new strategies with the AI factory |
| AI model | claude-opus-5-5, effort model default (medium) |
| Strategy families | SF-XAU-M15-MOM-001 v0.4 (the only generator-ready template) |
| Development dataset | IS ICMarkets (`1a6e3a55…`) |
| Cost profile | cp-0001 |
| Gating scenario | base |
| Stress scenarios | combined_stress |
| Robustness dataset | HistData D (`de3dd4a1…`) |
| Maximum generated strategies | 6 |
| Maximum improvement iterations | 2 |
| Maximum backtests | 24 |
| Maximum duration (hours) | 72 |
| Maximum AI spending (USD) | 5 |
| Exploratory PAPER | off |

Then: Create (reauth), check the draft, Start (fresh reauth). The form's cost preview shows the worst case per call
(about 0.45 USD).

**Template.**
- `SF-XAU-M15-MOM-001` v0.4, version `5340e645e332…`, is the only generator-ready template:
  - recorded evidence on ICMarketsSC-Demo;
  - `techi-market-research/2` snapshot `3c33a000f7ef…` of its own timeframe.
- `SF-XAU-M5-MOM-001` v0.3.1 has only a format-1 snapshot, so it is not usable by generator 5.

**Body** (validated by the real `campaigns.create` inside a savepoint, rolled back; it would be `rc-0004`, draft,
planner 2):

```json
{"format": "techi-research-campaign/1", "name": "SF-XAU-M15 autonomous pilot 1", "mode": "generate",
 "strategies": [], "roles": {},
 "generation": {"model": "claude-opus-5-5", "templates": ["5340e645e332c8667ae9cfd4f80c00a7bc9cff702e0607435c09c80708223e70"]},
 "development": {"dataset": "1a6e3a55e5c10bfa7a275162d5a04dbdb30cd35e234da793def0b76ae6f17ead", "cost_profile": "cp-0001",
                 "gating_scenario": "base", "stress_scenarios": ["combined_stress"]},
 "robustness": {"dataset": "de3dd4a1e426080fe52e69ca0f29c362bf9015dac8a7fd04ee8b5f0716ce6499", "enabled": true},
 "limits": {"max_generated": 6, "max_iterations": 2, "max_backtests": 24, "max_duration_hours": 72, "max_ai_usd": 5.0},
 "exploratory_paper": {"auto_enroll": false, "max_strategies": 0}, "planner": 2, "seed": 1}
```

The data are authorized D only:
- development: IS dataset `1a6e3a55` (MT5 M5, ICMarketsSC-Demo, aggregated to M15 by `techi-aggregate/1`);
- robustness: HistData D `de3dd4a1`, for survivors only;
- costs: cp-0001, with base gating and combined_stress mandatory.

The backtest budget is 24 = 6 versions x (base + stress) x (development + robustness).

**Cost.** The pricing comes from the authoritative registry `factory/research_models.yaml`:
- Claude Opus 5.5: 4 USD input / 20 USD output per Mtok, verified 2026-11-25;
- effort `medium`;
- each child call is capped at 12 000 output tokens.

| Item | USD |
|---|---|
| Generation call (6 candidates; request 88 281 chars; preview worst case = input estimate + 12 000 output tokens) | 0.4497 |
| Improvement call bound (first call + 60 000 chars of improvement block) | 0.6374 each |
| **Worst case** (1 generation + 2 improvement rounds) | **1.72** |
| Expected (recorded calls with comparable output caps: 0.11–0.21 per call) | ≈ 0.25 (1 call) to ≈ 1.0 (3 calls) |
| Hard budget (`max_ai_usd`; `generator.reserve` refuses above the remainder under the parent lock) | 5.00 |

**Compatibility with the model and the limits.**
- 12 000 output tokens for 6 candidates is within the model limit (max 128 000).
- Thinking tokens are billed as output inside that cap, so a cut-off is possible:
  - it counts as a call with no candidates;
  - it is never retried.
- The 5 USD budget is about 3x the worst case, so it never binds before the call limits do.
- With one template, the first call asks for all 6 candidates. An improvement round runs only when:
  - fewer than 6 versions were accepted; and
  - at least one eligible development lesson exists (`techi-dev-lesson/1`: PASS run, at least 30 trades,
    `xauusd-factory-is`).
- "Max 2 improvement rounds" is therefore a ceiling. It can be 0.

**Prerequisites.**
- §3.3 is deployed. Before that, a started generate campaign completes at once with "generation unavailable"
  and wastes a campaign key, so do NOT create the pilot before §3.3.
- Explicit approval of this body and of the 5 USD budget.

**Stop.**
- `pause` stops new AI requests at once, because the AI loop answers running campaigns only.
- `cancel` ends the campaign.
- A request already holding a reservation is never called again.

## 3. Activation procedures (all three stay DISABLED; separate approvals)

Common rules for all three:
- a backup is taken by `techi-deploy apply` and verified;
- PostgreSQL, MT5, mt5-ea and the proxy are never restarted;
- the 5-minute observation (`techi-deploy observe --minutes 5`) follows every change;
- rollback = the previous image or env, applied with the same command.

### 3.1 MAQ_API_MT5_CANDLE_RECORDING (exploratory PAPER input)

- **Changes.** The api stores CLOSED XAUUSD M5 and M15 MT5 candles (`market_candles`, engine `mt5`), 60 bars per
  read, every 60 s.
  - It never stores the forming bar.
  - It never writes when the account is not DEMO or the link is down.
  - It has no order path.
- **Prerequisites.**
  - The MT5 gateway is healthy, and the active account is DEMO (ICMarketsSC-Demo).
  - The gateway clock offset is verified.
  - No account switch is in progress.
- **Steps.**
  1. Add `MAQ_API_MT5_CANDLE_RECORDING=1` to the api env (`/etc/techi` compose-stack env).
  2. Run `techi-deploy apply --label candles-on` with the CURRENT api image (env change only).
- **Health checks.**
  - The api log has no recorder error.
  - `market_candles` mt5 rows grow by about 12 M5 and 4 M15 per hour on market days.
  - Closed bars only: the newest `open_time` + timeframe <= now.
  - Gateway read latency is unchanged.
- **Resources.**
  - 2 bar reads per minute on the gateway.
  - About 384 rows per day (about 140 000 rows per year).
  - There is no retention job for mt5 candles, so growth is small and unbounded until one is added.
- **Rollback.** Remove the variable and run `apply` again. Stored candles stay and are harmless.

### 3.2 Exploratory PAPER (research-engine replay)

- **Changes.**
  - The worker replays enrolled versions on recorded candles with the backtest semantics. This is the third PAPER
    engine, separate from AI-signal PAPER and the EA.
  - It sends no order and changes no lifecycle state.
- **Gate.** The code constant `research/exploratory_paper.py` `EXPLORATORY_PAPER_RELEASED = False`.
  - Activation is a reviewed one-line change and a rebuild of the api AND worker images: the worker imports the
    constant through `research_engine/exploratory.py`.
- **Prerequisites.**
  - §3.1 has run long enough to cover the strategy warm-up.
  - At least one version is eligible: `qualification.exploratory_paper_eligible`, development pass AND robustness
    pass. **Today no version is eligible**: the six B3 versions are at `research_eligible` only, so activation would
    have no effect.
- **Steps.**
  1. Approve the constant change and commit it.
  2. Build the api and worker images, scan and verify them.
  3. Run `techi-deploy apply` (api), then the worker env and `compose up` (worker).
- **Health checks.**
  - The worker log shows "exploratory PAPER: N state version(s)" every 30 s while idle.
  - Enrollments are `active`, and there are no `stale` states beyond the candle lag.
  - The research queue still has priority.
- **Resources.** One replay per enrollment every 30 s. At most 3 enrollments per campaign.
- **Rollback.** Previous api and worker images (constant False). Recorded states stay readable.

### 3.3 Paid AI generation (campaign generation and improvement): RELEASED 2026-12-04 22:45 UTC (v03.9.4-rc2, api `ebfb478b`)

- **Changes.**
  - The api AI loop (every 20 s) answers queued AI requests of RUNNING campaigns.
  - Each answer is ONE paid call per child factory campaign. A reservation is committed before the call; there is
    no retry; the parent's budget is checked under a lock.
- **Gates.**
  - (a) The code constant `factory/research_lab.py` `PAID_GENERATION_FROM_UI = False`. The loop starts only if it is
    True at api start-up.
  - (b) The server ceiling `MAQ_API_ENABLE_PAID_ANALYSIS`.
  - (c) The panel paid-analysis switch.
  - (d) An enabled Claude api_key account.
  - (e) A priced, verified model.
- **Important.** In production, (b), (c) and (d) are ALREADY ON (live AI analysis; read 2026-12-04). The constant is
  therefore the only gate left.
  - Turning (b) or (c) off would also stop the live AI analysis, so they cannot serve as a separate switch for
    generation.
  - The working controls are the constant (image), the campaign's own `max_ai_usd` and `pause`.
- **Prerequisites.**
  - A reviewed approval of the constant change.
  - The pilot body (§2) and its budget approved.
  - The Claude account has funds for at least 5 USD.
- **Steps.**
  1. Commit the constant change.
  2. Build the api image only. The worker never calls a model.
  3. Run `techi-deploy apply`.
  4. Create the pilot draft in Strategy Research and start it.
- **Health checks.**
  - Startup log: the AI loop is started.
  - The AI section of the campaign shows each request (pending, running, finished) and its child, cost and
    candidates.
  - The factory reservation ledger equals the campaign's AI spend.
  - No request is answered twice.
  - Spend stays at or below 5 USD.
- **Resources.** One HTTPS call per request, plus the registration and backtests of at most 6 versions (24 jobs at
  concurrency 1, worker limits unchanged).
- **Rollback.**
  - First `pause` the campaign (immediate).
  - Then redeploy the previous api image (constant False). Recorded calls and versions stay; nothing is deleted.

## 4. HistData holiday gaps (robustness limitation, not a blocker)

- `techi-xau-holiday-closures/1` covers documented IC Markets closures 2024-01..2025-09 only.
- The HistData D 2018–2021 robustness dataset has no documented closure calendar. A position open across such a gap
  fails closed:
  - the outcome is `gap_open_position`;
  - it is shown as a technical failure, never as a financial reason or a lesson.
- No schedule is invented and the gap policy is unchanged.
- Effect: a robustness run of a survivor can end INCONCLUSIVE instead of PASS or FAIL.
- Resolution needs a documented source calendar as a new calendar version (a later, separate decision).
