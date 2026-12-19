# Architecture review and next development roadmap

**Date:** 2026-12-19 · **Status:** PROPOSED. It approves nothing and changes no code, setting or production system.

- **Asked by the operator on 2026-12-19:** continue the architecture and phase review, and prepare the next roadmap separately from
  v03.26.2-rc1, with priority on independent market-data routing, the multi-terminal architecture and dedicated trading charts.
- **Basis:** code at `81ee550`, the deployment records, and read-only checks of production on 2026-12-19.
- **The candidate v03.26.2-rc1 (`076bf10`) takes nothing from this document.**
- **The feature freeze of 2026-12-04 still applies.** Building any part needs decision N-1 below.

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
| A2 stabilization | partial | restore drill (#8); alert channel (#14); first CI run on GitHub (#15); egress allowlist (#17); NPM (#12) |
| A3 research engine | complete, conditional | nothing new |
| A4 evidence | partial | the DEMO ledger is empty until recording starts |
| A5 factory and learning | partial | in production; no strategy has qualified |
| A6 historical data | partial | hold-out custody (OD-07) |
| A7 AI and PAPER | partial | Fusion 2.1 experiments run; Scalping PAPER waits for its activation (#31) |
| A8 dashboard | partial | charts (section 4) |
| A9 final acceptance | not started | after A1 to A8 |
| B1 EA safety | complete, conditional | nothing new |
| B2 Windows acceptance | not started | operator sessions on Windows; not rechecked today |
| B3, B4 research campaigns | partial | operator starts and AI budget |
| B5 controlled DEMO | blocked | needs B2 and written approval; the locks stay |
| B6 EA lifecycle | not started | needs MT-2 and MT-4 below |

Recommendation: no new program phases. The three tracks below belong to A2 (terminals), A7 (market data) and A8 (charts).

## 4. Target design

### 4.1 Rules for market-data routing

1. **A source is more than a server:** terminal or provider, broker server, **account type** and symbol, under one `source_id`.
2. **Every consumer declares what it needs:**

| Policy | Who | When its source fails |
|---|---|---|
| pinned | analysis, PAPER entries, scalping, Fusion 2 experiments, S0 | no data, no decision |
| protect | exits, time limits, kill switch | an equal source only; otherwise wait and report |
| display | dashboard | another source may be shown, with its name |

3. **Equal means the same broker server and the same account type**, proven by measurement. There is no automatic change to any other source.
4. **Every stored row names its source.** Old rows stay as they are.
5. **External data** may be shown or compared. It never prices an entry, an exit or a cost.

### 4.2 Why not use `ea-scalping` as the backup now

It costs nothing and protects against a stopped primary terminal. But Raw and Standard spreads differ, so stops, costs and experiments would
change without a trace. It is useful as a **measured comparison source**. A real backup is a separate Standard account on its own terminal.

## 5. Roadmap

Every step is its own release with its own approval. Nothing here lifts a lock, places an order or adds a paid AI call.

| Order | Step | Content | Done when | Needs |
|---|---|---|---|---|
| 0 | v03.26.2-rc1 | already accepted, unchanged | deployed and observed | Scalping acceptance, operator |
| 1 | **Corrective release** | MT-1: watch `mt5-ea` (T1). CH-1: C1, C2, C3, C6. M6 | a stopped second terminal alerts in a test; an old price is not drawn as current | N-1 |
| 2 | **MD-1: the routing layer, one source** | `source_id` and policies in front of the monitor; primary is still the only source; additive migration; M4 | identical decisions on the same synthetic input; every frozen protocol hash unchanged | N-1 |
| 3 | **MT-2: assignment fix** | T4, T5; bindings written with a magic | the same magic can be withdrawn and assigned again; no wrong attribution | in the same migration window as step 2 |
| 4 | **CH-2: trading chart page** | entries, exits, stops, targets, AI decisions and scalping positions; one trade in focus; Fusion 2 copies excluded | synthetic acceptance on desktop and phone; nothing from a blinded experiment is visible | N-1; independent of step 2 |
| 5 | **MT-3: primary gateway release** | `/deals`, older bars for display (C5), correct bar times over a clock change (M5) | one controlled change of primary; then deal recording on | N-5; live before **2027-03-14** |
| 6 | **MD-2: comparison source** | read quotes of `ea-scalping`, store the comparison only | report after five full trading days: spread, age, gaps, availability | N-2 |
| 7 | **MT-4: terminals as configuration** | one reviewed list for firewall, start order, mounts, backup, restart service; EA bridge per terminal | a simulated third terminal is filtered, watched and saved without a code change | before step 8 |
| 8 | **MD-3: dedicated market-data terminal** | third MT5 terminal, Standard DEMO account, no EA, read only | five trading days equal to primary within limits fixed beforehand | N-4, step 7 |
| 9 | **MD-4: failover** | first for `protect`, then a separate decision for entries, with new protocol versions | a forced primary outage closes a virtual position on time from the equal source | N-2, N-3, step 8 |
| 10 | **CH-3: source selector and history** | older bars, comparison of two sources, terminal selector | each chart names server, account type and source | steps 5 and 6 |

**Real dependencies:** 2 after 1 · 4 after 1, in parallel with 2 · 6 after 2 · 8 after 6 and 7 · 9 after 8 · 10 after 5 and 6. Step 5 depends
on nothing but its approval and its date.

**Order of value.** Steps 1 and 2 remove blind spots without changing a decision. Step 5 is the only one with a fixed date. Steps 7 to 9 cost
memory, an account and operator time; step 6 shows first whether they are worth it.

**Before step 8, in parallel:** the restore drill (#8) and the alert channel (#14).

### What stays out

- Another chart library, a tick database, a message broker or another server.
- MT5 candle recording: it stays off under the rule of 2026-12-04.
- Another source for a running experiment.
- Execution, DEMO writes, REAL.

### Tests and review

| Change | Level |
|---|---|
| charts, monitoring | targeted tests |
| routing layer, migration, exits | independent review, PostgreSQL migration round trip, replay of identical decisions on synthetic data |
| gateway, third terminal, failover | independent review, isolated rehearsal, written rollback, operator approval for each |

Full CI runs on GitHub (OD-29).

## 6. Decisions for the operator

| # | Question | Recommendation |
|---|---|---|
| N-1 | Lift the feature freeze for these three tracks? | yes, for steps 1 to 5 only; decide again after step 6 |
| N-2 | May another source ever take part in a decision? | only an equal one (same server and account type); otherwise stop |
| N-3 | What happens to a PAPER position when the broker changes? | keep it open and unpriced, and close it as "source changed" without counting the result |
| N-4 | A third terminal: more RAM and a Standard DEMO account? | decide after step 6; 16 GB for the VM, because the limits with a third terminal and the sandbox add up to 12,416 MiB |
| N-5 | One controlled change of the primary MT5 gateway? | yes, by 2027-02-28 |
| N-6 | May the chart show price history from 2026-08-10 on? | yes for the operator's view only; never an export or an input to research. Recent prices are already shown |
| N-7 | Investor password for *****870 (#25)? | yes, now; it needs no release |

## 7. What was not checked

- Nothing was executed against a terminal, and no latency was measured beyond the S0 records.
- Findings marked [R] come from reading the code.
- The chart was not opened in a browser.
- The Gold Bot repository and the state of the Windows sessions were not reviewed.
