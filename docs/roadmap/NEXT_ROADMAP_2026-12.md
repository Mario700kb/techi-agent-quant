# Architecture review and next development roadmap

**Date:** 2026-12-19 · **Status:** steps 1 to 5 APPROVED for development (OD-46) and changed by OD-47: **two terminals, no failover, no
third terminal.** No deployment is approved.

- **Asked by the operator on 2026-12-19:** continue the architecture and phase review, and prepare the next roadmap separately from
  v03.26.2-rc1, with priority on independent market-data routing, the multi-terminal architecture and dedicated trading charts.
- **Basis:** code at `81ee550`, the deployment records, and read-only checks of production on 2026-12-19.
- **The candidate v03.26.2-rc1 (`076bf10`) takes nothing from this document.**
- **The feature freeze of 2026-12-04** is lifted for the five packages below only.
- **Sections 1 and 2 describe the state before this wave.** The state of each package is in section 5.

Marks: **[V]** checked in the code or in production for this review · **[R]** reported by a code reading, not reproduced.

## 1. The result in short

1. One poll loop on one terminal feeds every MT5 consumer. When it stops, PAPER stops and targets are not evaluated. [V]
2. The second terminal is not a ready substitute. It is on the same broker server, but its account is Raw Spread and the primary one is
   Standard. Their prices can differ, and the stored provenance compares the server only. [V]
3. The multi-terminal foundation is live, but most of it is display only: no order, deal or position snapshot has ever been recorded. [V]
4. A candlestick chart already exists. The work is to correct and extend it, not to add another one. [V]
5. A third terminal is not possible safely today: its egress would be unfiltered, and the VM's memory limits are already at its RAM. [V]

## 2. Architecture review

### 2.1 Market data

```
MT5 primary (Standard, *****361) -> gateway -> MarketMonitor (one loop, 2 s) -> analysis, PAPER, scalping, Fusion 2 copies,
                                                                                S0, strategy router, dashboard, quote history
MT5 ea-scalping (Raw, *****870)  -> gateway -> TerminalMonitor -> account, positions, deals; no quotes
Binance                          -> its own feed -> crypto only
```

Measured by S0 in 44 recorded weekday hours, 07:00 to 20:00 UTC [V]: poll interval 2.0 s median, 2.27 s in the worst hour's p95;
quote age 1.7 s median, 20 s in the worst hour's p95; 12 gaps above 10 s; 787 of 75,350 polls (1.0 %) without a usable quote.

| # | Finding | Effect | Mark |
|---|---|---|---|
| M1 | `MarketMonitor` mixes market data with account data under one state; a failing `/account` or `/status` also stops quotes | one fault stops both | [V] |
| M2 | PAPER exits need a fresh quote from the monitor; without one nothing closes, the time limit and the kill switch included | late exits after an outage | [V] |
| M3 | A PAPER position entered on one broker is closed at another broker's price and only flagged. Not seen so far: all 31 exits that record it kept their server; 28 older ones do not say | wrong result after an account switch | [V] |
| M4 | `market_candles` has no server column; two brokers' candles would share one key | latent: recording is off | [V] |
| M5 | `/bars` applies today's server offset to every bar | after a US clock change, older bars move by one hour. Next: 2027-03-14 | [V] |
| M6 | A database read runs inside the asynchronous poll (`account_gate`) | a busy pool can lose a poll | [V] |
| M7 | Quotes of a second broker server for XAUUSD within seven days close the Scalping activation gate | do not move primary to another server before an activation | [V] |
| M8 | The quote history keeps 3,000,000 ids for all sources together. At about 80,000 a day the first rows are deleted around 2026-12-30 | the history becomes a rolling window of about five weeks | [V] |

**Frozen texts.** The scalping protocol, S0 and the Fusion 2.1 plan name the monitor's two-second poll as their source. Another source or
pace is a new protocol, never an edit.

### 2.2 Terminals

| Layer | State |
|---|---|
| Registry, bindings, per-terminal monitoring, accounts, restart service, `/terminals` | in use |
| Deal ledger | code deployed, recording off, 0 rows; the primary gateway image has no `/deals` route [V] |
| `resolve_route`, per-terminal permissions, account risk limits | display only; nothing routes through them [V] |
| EA bridge | inert, and wired to `primary`, while the Gold Bot belongs to `ea-scalping` [R] |

| # | Finding | Effect | Mark |
|---|---|---|---|
| T1 | The health check and the deployment observation do not watch `mt5-ea`, in the candidate either | the second terminal can be down without an alert | [V] |
| T2 | The egress firewall knows exactly two terminal networks | a third terminal would have open egress | [V] |
| T3 | The limits of the resident containers add up to 7,296 MiB on a VM with 7,422 MiB, before the research sandbox (3,072 MiB). Use today is about 2,050 MiB | a third terminal with the same limit needs more RAM | [V] |
| T4 | EA assignments are append-only, but the unique magic index covers every `active` row | the same magic cannot be assigned again; fix before any magic is written | [V] |
| T5 | A replaced strategy version keeps its magic as active | a deal could be attributed to the old version | [R] |
| T6 | `ea-scalping` signs in with a password that can trade (#25). The locks and the gateway refuse every write | defence in depth is missing | [R] |

### 2.3 Charts

`CandleChart` is our own SVG chart: zoom, pan, crosshair, EMA 20/50, volume, AI markers, and entry, stop and target of open PAPER positions.
It has no chart library, and none is needed for the next steps: at most 500 bars are drawn.

| # | Finding | Mark |
|---|---|---|
| C1 | The price line uses the last tick at any age; only the badge says that it is old | [V] |
| C2 | Zoom and position are lost whenever the oldest bar leaves the window, so at every new bar | [V] |
| C3 | Bars do not name their broker server | [V] |
| C4 | No exits, no closed trades, no scalping positions on the chart | [R] |
| C5 | No history beyond 500 bars; the gateway has no display route for older bars | [V] |
| C6 | The mouse wheel may not zoom until the bar count changes | [R] |

**Blinding.** The results of the Fusion 2 copies stay hidden before 50 pairs. A chart that drew their entries and exits would show them.

### 2.4 Across the system

- **Restore is not proven.** Backups are created and verified, but no set has been restored in an isolated drill (#8).
- **Alerts stay on the host.** No message leaves it (#14, OD-27).
- **One VM and one broker** carry everything.

These three weigh more for reliability than any new feature.

## 3. Phase review

| Phase | Registry status | What is left |
|---|---|---|
| A0 audit | complete | nothing (#7) |
| A1 pending releases | partial | Part A waits for OD-10, OD-12 and OD-13 (#19); ADR status waits for OD-31 (#20); observe the clock change of 2027-03-14 (#10) |
| A2 stabilization | partial | alert channel (#14; Telegram live since 2026-12-22); first CI run on GitHub (#15; passed 2026-12-19); egress allowlist (#17); NPM (#12) |
| A3 research engine | complete, conditional | nothing new |
| A4 evidence | partial | the DEMO ledger is empty until recording starts |
| A5 factory and learning | partial | in production; no strategy has qualified |
| A6 historical data | partial | hold-out custody (OD-07) |
| A7 AI and PAPER | partial | Fusion 2.1 experiments run; Scalping PAPER protocol 4 activated by the operator 2026-12-22 (#31) |
| A8 dashboard | partial | charts (section 4) |
| A9 final acceptance | not started | after A1 to A8 |
| B1 EA safety | complete, conditional | nothing new |
| B2 Windows acceptance | not started | operator sessions on Windows; not rechecked today |
| B3, B4 research campaigns | partial | operator starts and AI budget |
| B5 controlled DEMO | blocked | needs B2 and written approval; the locks stay |
| B6 EA lifecycle | not started | needs MT-2 and MT-4 below |

Recommendation: no new program phases. The three tracks below belong to A2 (terminals), A7 (market data) and A8 (charts).

## 4. Target design

[ADR-0023](../adr/0023-two-terminals-two-engines.md): *****361 (Standard) serves Intraday PAPER, *****870 (Raw Spread) serves Scalping
Experimental PAPER. Each engine uses its own terminal's quotes, specifications, spreads, costs, charts and candle history. Without its
terminal an engine waits; it never uses the other one.

The earlier proposal of a comparison source, a dedicated third terminal and a failover (steps MD-2 to MD-4 and MT-4) was **rejected by the
operator on 2026-12-19**, with its memory and account needs.

## 5. Roadmap

Every step is its own release with its own approval. Nothing here lifts a lock, places an order or adds a paid AI call.

| Order | Release | Content | State on 2026-12-20 | Needs before deployment |
|---|---|---|---|---|
| 0 | v03.26.2-rc1 | maintenance, unchanged | **deployed** 2026-12-19, [record](../evidence/deploy/V03262_RC1_DEPLOYMENT.json) | done |
| 1 | v03.26.3-rc1 | **MT-1, CH-1:** both terminals watched; honest chart prices; polling defects | **deployed** 2026-12-19, [record](../evidence/deploy/V03263_RC1_DEPLOYMENT.json) | done |
| 2 | v03.27.0-rc3 | **MD-1, MT-2, CH-2:** a price source per engine, scalping protocol 2, deal ownership, two chart pages, migration 0027 | **deployed** 2026-12-20, [record](../evidence/deploy/V03270_RC3_DEPLOYMENT.json) | done |
| 3 | gateway | **MT-3:** right times across a clock change, older candles, `/deals` on primary | on `ea-scalping` since 2026-12-20 (`0ce6eab5`, with the live ticks), [record](../evidence/deploy/V03280_RC1_DEPLOYMENT.json); `primary` open | approval of an MT5 change; live before **2027-03-14** |
| 4 | activation | scalping protocol 2 on *****870 | not started | 2 to 3 trading days of measurement; the operator's own activation |

**Done on 2026-12-19/20:** scalping protocol 1 activated by the operator; the three releases in one closed market (operator decision: no waiting weeks).

**State on 2026-12-22** (facts from the records; no decision is made here):

| Item | State on 2026-12-22 | Evidence |
|---|---|---|
| Scalping protocol 2 | deployed with v03.27.0-rc3 (2026-12-20); the running protocol 1 experiment went on under protocol 1 | [record](../evidence/deploy/V03270_RC3_DEPLOYMENT.json) |
| Scalping protocol 3 | deployed with v03.28.0-rc1, not offered | [record](../evidence/deploy/V03280_RC1_DEPLOYMENT.json) |
| Scalping protocol 4 | offered in v03.29.0-rc1 (2026-12-21); activated by the operator on 2026-12-22 at 01:57:04 UTC on *****870 | [offer](../evidence/deploy/V03290_RC1_DEPLOYMENT.json), [activation](../evidence/deploy/SCALPING_P4_ACTIVATION_2026-12-22.json) |
| CI | on GitHub Actions: first passing manual full run 2026-12-19, `fast.yml` per push since 2026-12-20 (#15) | [record](../evidence/release/CI_PERFORMANCE_2026_12_20.json) |
| Migration 0027 (N-8) | deployed 2026-12-20 with v03.27.0-rc3 | [record](../evidence/deploy/V03270_RC3_DEPLOYMENT.json) |
**Next, each with its own approval:** both account types declared, then the second price source (`prices`); protocol 2 after its measured coverage; the
gateway on *****870, then on *****361 by 2027-02-28. The results of the final verification and the open findings are in the
[record](../evidence/release/NEXT_WAVE_2026_12_CANDIDATES.json), section `final_verification`.

**In parallel, without a release:** the alert channel (#14; Telegram live since 2026-12-22) and the investor password of *****870 (#25).

### What stays out

- A third terminal, another account, more memory for one, and any failover between terminals (OD-47).
- Another chart library, a tick database, a message broker or another server.
- MT5 candle recording: it stays off under the rule of 2026-12-04.
- Another source for a running experiment.
- Execution, DEMO writes, REAL.

### Tests and review

| Change | Level |
|---|---|
| charts, monitoring | targeted tests |
| price sources, migration, exits | independent review, PostgreSQL migration round trip, replay of identical decisions on synthetic data |
| gateway | independent review, isolated rehearsal, written rollback, operator approval for each |

Full CI runs on GitHub (OD-29).

## 6. Decisions for the operator

| # | Question | State |
|---|---|---|
| N-1 | Lift the feature freeze? | decided: for the five packages (OD-46) |
| N-2 | May another source take part in a decision? | decided: no (OD-47) |
| N-3 | What happens to an Intraday PAPER position when the broker changes? | open; today it is closed at the new broker's price and marked |
| N-4 | A third terminal? | decided: no (OD-47) |
| N-5 | One controlled change of the primary MT5 gateway? | open; by 2027-02-28 |
| N-6 | Price history from 2026-08-10 on in the chart? | decided for the operator's display only; never research |
| N-7 | Investor password for *****870 (#25)? | open |
| N-8 | Migration 0027 in production? | deployed 2026-12-20 with v03.27.0-rc3 ([record](../evidence/deploy/V03270_RC3_DEPLOYMENT.json)) |

## 7. What was not checked

- Nothing was executed against a terminal, and no latency was measured beyond the S0 records.
- Findings marked [R] come from reading the code.
- The chart was not opened in a browser at the review. The new chart pages were, on synthetic data.
- The Gold Bot repository and the state of the Windows sessions were not reviewed.
