# Strategy research plan: Scalping P5 candidates and Intraday exits (2026-12-21)

Status: **PREREGISTRATION DRAFT, awaiting operator approval.** Nothing here runs, changes production, opens a
campaign, spends AI budget or touches the protected hold-out. The frozen hypotheses are in
[STRATEGY_RESEARCH_PREREG_2026_12_21.json](STRATEGY_RESEARCH_PREREG_2026_12_21.json); its sha256 is recorded in the
GitHub issue that tracks this plan. A change after approval is a new preregistration version, never an edit.

Scope rules (operator directive 2026-12-21): Protocols 1-4, their hashes, gates and evidence stay unchanged; no P5
deployment, no risk-limit change, no hold-out access, no AI budget increase, no broker execution, no Intraday change.
Production and shadow observations may only **suggest** hypotheses; they are never a tuning dataset and never
validation evidence.

## 1. What the observations suggest (hypothesis sources only)

| Source | Positions | Net | Mean R | Wins | Notes |
|---|---|---|---|---|---|
| Scalping P1 (primary, polled quotes) | 14 | -147.08 | -0.43 | 5 | all SELL; breakout -0.75 R, pullback -0.12 R |
| P4 shadow (870, ticks, hypothetical) | 21 | -298.85 | -0.61 | 5 | 18 SELL; breakout -1.02 R; session loss budget reached in Europe |
| Intraday AI PAPER | 60 rows (59 trades + 1 `sizing_error` row with 0) | -49.42 | +0.03 | 27 | 55 % end by time (+0.14 R), 18 stops, 8 targets |

Every number is after 2026-08-10, i.e. inside the protected window: **monitoring only** (OD-06 / OD-07).

Scalping entry timing (verified in code and data): `scalping.signals.evaluate` judges the newest **completed** M1
bar; the fill is the first quote after it (second :01-:05 of the next minute). The stop is
`max(1.5 x ATR(M1), MIN_STOP_SPREADS x spread)` (median 2.27-2.29 USD, about 0.7 x the M5 ATR). The median favourable
excursion until exit was 0.31-0.32 of the stop distance; 9 of 25 stop-outs came within 2 minutes.

## 2. Definitions verified (scalping)

- **Planned loss (R money)** = `volume x ((stop + slippage_per_side) x value_per_price + commission_per_lot)`
  (`scalping/risk.py`): exit slippage 0.10 and commission 7.00 per lot round trip are included; entry slippage and
  the spread are inside the fill price. Example (shadow #1): 0.06 lot, stop 3.4982 -> 0.06 x (3.5982 x 100 + 7) = 22.009.
- **Net reward/risk** = `(target - c) / (stop + c)` with `c = slippage + commission / value_per_price`; the target is
  chosen so this equals `TARGET_R` = 1.2 (`signals.py`). Because costs are already in it, the **break-even hit rate
  is 1 / (1 + 1.2) = 45.5 %** (not ~50 %).
- **Realized R** = `net / risk_money`. A stop fill realizes about -1.0 R (-1.003 R on shadow #1).
- **Excursions** in this plan are reported twice: in price units (USD per ounce) and in **price R** = excursion /
  stop distance. Money R and price R differ by the costs and are never mixed.

## 3. Available data (registered, read on 2026-12-21)

| Span | Source | Timeframe | Period | Bid/ask | Use |
|---|---|---|---|---|---|
| D `xauusd-histdata-d` | HistData (third party) | M1 (48 files) | 2018-01 .. 2021-12 | bid OHLC; ask = source markup, **not an execution cost** | only M1 data today |
| D `xauusd-factory-is` | IC Markets MT5 export | M5 | 2024-01 .. 2025-09 | bid OHLC + broker bar spread (not a cost) | Intraday studies; contaminated by earlier trials |
| D `xauusd-histdata-d` | IC Markets MT5 export | M5 | 2019-01 .. 2020-12 | as above | robustness |
| V candidate | IC Markets MT5 export | M5, H1 | 2022-01 .. 2023-12 | as above | validation only after an operator decision |
| H (protected) | everything on or after 2026-08-10 | | | | **sealed** |

Limitations (documented, not worked around):
1. **No broker M1 and no historical tick or executable bid/ask data exist for a development period.** HistData M1 is a
   third-party feed: its spread is never an execution cost; costs come from the frozen modeled cost profile.
2. The live 870 ticks (since 2026-12-20) are in the protected window and production observations: not usable.
3. Fills are bar-based and conservative (next-bar open + modeled spread + slippage; stop first when a bar touches both
   levels). **No tick-level fill is ever derived from M1 or M5 bars.**
4. An M1 validation set does not exist (the V candidate is M5/H1 only).

## 4. Scalping research campaign (P5 candidates; research only)

Baseline **B0** = the frozen P1-P4 signal rules (`SIGNALS`, `STOP_ATR` 1.5, `TARGET_R` 1.2, 900 s) replayed on the same
data with the same fill model. Every variant is compared with B0 **at the same monetary risk** (0.25 % of a 10,000 USD
virtual account per position, the same 5 / 1.25 % / 3 % limits), costs from the Raw cost profile, and stress scenarios
(spread x1.5 and x2, slippage x2, combined).

| Id | Hypothesis | Variant (pre-declared grid) |
|---|---|---|
| S1 | Entry timing vs stop: entries at the signal bar's extreme are stopped early | diagnostic: close location within the signal bar, stop / bar range, time to stop |
| S2 | Volatility-adjusted stop | stop = k x ATR(M1), k in {1.0, 1.5, 2.0, 2.5}; and k x ATR(M5), k in {0.5, 0.75, 1.0}; target keeps net 1.2 R. **Two-sided: wider is not assumed better** |
| S3 | Structure stop | stop beyond the last M1 swing (5-bar fractal) + 1 spread, bounded by [1.0, 4.0] x ATR(M1) |
| S4 | Breakout false-signal filter | close beyond the 20-bar level by >= f x ATR(M1), f in {0.1, 0.25}; bar range <= 1.5 x ATR |
| S5 | Breakout retest | limit at the broken level within N in {3, 5} bars; unfilled = no trade (counted) |
| S6 | Pullback limit entry | limit at r in {30 %, 50 %} retracement of the signal bar, valid 3 bars; filled only if the bar trades through the limit by >= 1 spread |
| S7 | Tick-confirmed entry | **BLOCKED**: no eligible tick data (section 3); needs requirement R5 |
| S8 | Pullback only | B0 with breakout and reversion disabled |
| S9 | Regime adaptation | entries only when ATR(M5) percentile (rolling 20 days) is in a pre-declared band {20-80 %}; H1 trend agreement on/off |
| S10 | BUY/SELL asymmetry | diagnostic per side on B0 and on the best variant; **no side-specific parameters** |
| S11 | Holding time vs target | fixed-horizon counterfactual: probability of +1.2 R before -1 R within 5 / 10 / 15 / 30 min by stop width |
| S12 | Session | results per session (Asia / Europe / America, New York schedule of P4); a session filter only as a separate pre-declared variant |

Excursions (S1, S11): MFE/MAE **until exit**, and **counterfactual** MFE/MAE over a fixed 15-minute horizon from the
fill, stop first on ambiguous bars (the semantics of `maq_api.intelligence.counterfactual`). The two are reported
apart.

Data plan: development on HistData M1 2018-2019, robustness on HistData M1 2020-2021 (a split pre-declared here;
needs the operator's span decision, see D1); M5 context derived by `techi-aggregate-m1/1`.

## 5. Intraday investigation (no change to the running strategy)

| Id | Question | Method | Data |
|---|---|---|---|
| I1 | Target distance vs holding time | hit probability of the live stop/target construction (structure stop, R:R 1.5) within 1 / 2 / 4 / 8 h, random entries (benchmark v2 semantics) | D M5 2024-01..2025-09; zero AI |
| I2 | Time-based exits | same entries: exit at 1 / 2 / 4 h vs target/stop | same |
| I3 | Confidence calibration | win rate and mean R by confidence bucket | recorded trades: **descriptive monitoring only** (n = 59) |
| I4 | Directional asymmetry | R by side | recorded trades, descriptive |
| I5 | Market regime | R by recorded regime / ATR percentile | recorded trades, descriptive |
| I6 | Agent combinations | R by agreeing-agent set | recorded agent outputs, descriptive |

Reconciliation (I0): 60 closed rows = 59 trades + 1 `sizing_error` (0 USD); net -49.42 USD; mean R = mean(profit /
risk_money) = +0.032. The dashboard counters and the `/charts` and A7 views must agree with these definitions; 27
older rows have no recorded terminal and stay listed, never drawn.

I3-I6 cannot reach any statistical conclusion with 59 trades (minimum 200 per bucket comparison); they are reported
as monitoring. Counterfactual exits on recorded trades would read bars inside the protected window: refused until the
operator decides OD-07.

## 6. Acceptance criteria (frozen)

A scalping variant becomes a **development candidate** only if, on the development span:
1. >= 100 trades (G5) and the existing development gates of `research.qualification` pass;
2. net expectancy > 0 R after the **combined stress** scenario;
3. mean R minus B0's mean R >= +0.10 R with the 95 % block-bootstrap (1-day blocks) lower bound > 0;
4. it beats the random benchmark v1 (G2) as today;
5. N_sel counts every variant of S2-S12 (DSR, G4 diagnostic at this stage).

It reaches **robustness pass** only with the same signs on 2020-2021. Only then can a P5 protocol be written, and it
still needs its own forward shadow observation and the existing activation gates. A variant that fails is recorded
with its lesson; nothing is retuned on the same data after its result is seen.

Intraday: a change proposal needs I1/I2 effects with the same acceptance rules on D data, and is a separate,
operator-approved release.

## 7. Implementation requirements

| Id | Requirement | Notes |
|---|---|---|
| R1 | Scalping replay runner in the research engine (`research_engine`, research job kind) | reuses `scalping.signals` / `scalping.risk` unchanged; parity test: B0 replay reproduces the live engine's decisions on a fixed synthetic bar sequence |
| R2 | M1 strategy timeframe for the scalping family in `research.resolution` (third-party M1 identity; MT5 M1 export) | ONE compatibility rule; no second copy |
| R3 | Excursion metrics until exit and over a fixed horizon, price units and price R | reuse `intelligence.counterfactual` semantics |
| R4 | Variant grid as declarative parameters recorded in the experiment (trial kind `variant`) | every variant counted in N_sel / N_raw |
| R5 | (optional) read-only MQL5 tick export (`CopyTicksRange`, DEMO, end <= 2026-08-08) + importer | unblocks S7; operator runs it |
| R6 | MT5 M1 export from the 870 Raw terminal, 2024-01..2025-09 (existing `TechiFactoryExport.mq5`, `InpTimeframe = PERIOD_M1`, `InpTo <= 2026-08-08`) | broker M1 with bar spread; registration needs R2 |
| R7 | NVIDIA: refuse models whose catalogue entry does not offer chat completions (`supported_endpoints`) | prevents the 404 class below |

**Correction 2026-12-23 (R5, R6):** the end date 2026-08-08 is wrong for development data. Development ends at **2025-09-25T09:40Z** (`research.spans`, `xauusd-factory-is`);
an export that goes past it becomes class C (veto only) as a whole. `TechiFactoryExport.mq5` defaults to an end inside the hold-out, so the end is always set by hand and checked before
the start. No export under R5 or R6 is recorded.

No migration, no API route change, no dashboard change is needed for R1-R4 (results appear in the existing research
views).

## 8. Budget

- AI: **0 USD.** Every variant is pre-declared; no generator call. An AI-generated round later would be a separate
  approval under the existing campaign ceiling.
- Compute: the research worker (2 CPU / 3 GiB / 900 s per job). Estimate: about 40 variants x (base + 4 stress) on
  about 1 M M1 bars per span, roughly 4-8 worker hours.
- Development: R1-R4 about 2 days with tests and independent review; R5-R7 optional.

## 9. Operator decisions needed

- D1: approve the M1 development/robustness split of HistData D (2018-2019 / 2020-2021) for the scalping family.
- D2: optionally run the M1 export (R6) and later the tick export (R5) on the 870 DEMO terminal.
- D3: approve this preregistration (sha256 in the issue) and the 0-USD research campaign.
- D4: NVIDIA recovery (section 10).

## 10. NVIDIA diagnosis (2026-12-21, read only, no AI call)

| Check | Result |
|---|---|
| Configured model | `nvidia/nemotron-3.5-decision-8b` (set 2026-12-21 02:04 UTC) |
| Errors | 15 of 15 calls `NotFoundError 404`, about 0.3 s each |
| Cause | NVIDIA's catalogue lists this model with `supported_endpoints: ["/v1/decisions", "/v1/systemone"]`: it has **no chat completions endpoint**, which the agent uses |
| Authentication | not the cause (404 is per model; the catalogue answers without a key, so a key is only proven by a real call) |
| Rate limits / timeouts | none in this period (7 timeouts of about 56 s on 2026-12-18 with Ultra) |
| Last working configuration | `nemotron-3-ultra-550b-a55b`, 36 good answers on 2026-12-18; HTTP 400 on every call since 2026-12-20 23:15 UTC (cause not stored) |
| Partly working | `nemotron-3.5-lightning-30b-a3b`: 1 good, 1 schema refusal (missing `volume`) |

Recovery proposal (operator action in Settings -> AI Providers; nothing changed silently): select
`nemotron-3.5-lightning-30b-a3b` (chat model, listed, answered once correctly). Test before trusting it: with operator
approval, at most 3 diagnostic calls (NVIDIA trial credits, no USD), small synthetic prompt, the production request
options; accept when 3 of 3 answers pass the real schema parser. The Ultra 400 needs one approved diagnostic call to
read NVIDIA's error body.
