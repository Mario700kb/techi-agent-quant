# Scalping Experimental PAPER

Protocol `SQ-XAU-SCALP-PAPER-01`, format `techi-scalping-paper-protocol/1`. Issues #31 to #37. In production since 2026-12-19
(v03.26.1-rc1).

Status per protocol (facts from the records; activations are the operator's own actions):

| Protocol | Status | Evidence |
|---|---|---|
| 1 | Activated by the operator on 2026-12-19; the scalping account was already stopped when protocol 4 was activated | [NEXT_ROADMAP](../roadmap/NEXT_ROADMAP_2026-12.md) state table; [V03300_RC1](../evidence/deploy/V03300_RC1_DEPLOYMENT.json) |
| 2 | Deployed with v03.27.0-rc3 (2026-12-20); the running protocol 1 experiment went on under protocol 1 | [V03270_RC3](../evidence/deploy/V03270_RC3_DEPLOYMENT.json) |
| 3 | Deployed with v03.28.0-rc1, not offered; replaced by protocol 4 | [V03280_RC1](../evidence/deploy/V03280_RC1_DEPLOYMENT.json) |
| 4 | Offered with v03.29.0-rc1 (2026-12-21); activated by the operator on 2026-12-22 at 01:57:04 UTC on `ea-scalping` (Raw Spread) | [activation record](../evidence/deploy/SCALPING_P4_ACTIVATION_2026-12-22.json) |
| 5 | Decided on 2026-12-23 (OD-49); not activated | [OD-49](DECISIONS.md#od-49) |

| Identity | sha256 |
|---|---|
| Protocol | `aebd7f1079d1695481202965b34ca3b22a5a3066a21305eb76a82ef8e2255ac9` |
| Approved default configuration | `ef095f1b97946c5108d37c77730eaee1a366a6e04b2ba0e0c52308f8633c1c7f` |

The authoritative text is `maq_api.scalping.protocol.PROTOCOL`. `test_scalping_continuity.py` pins both hashes: a change is a
new protocol and needs a new activation.

## Protocol 2

`SQ-XAU-SCALP-PAPER-02`, sha256 `74fc018437b37c86b843798b2eb1f70bce0fcbf865bbe48ce62ce4cb3f7fcebe` (OD-47,
[ADR-0023](../adr/0023-two-terminals-two-engines.md)). Limits, signals, sizing, fills, exits and evidence rules are those below. What differs:

| | Protocol 1 | Protocol 2 |
|---|---|---|
| Prices, specification, margin terms, bars | `primary` (Standard) | `ea-scalping` (Raw Spread), with a monitor of its own |
| Quote coverage | hourly S0 records | hourly `feed_hour` records of this terminal's own account, about 2 to 3 trading days after the deployment |
| Extra gate | | the terminal is on its bound account, declared as Raw Spread, and current |
| Another account, server or account type while it runs | closes as inconclusive | also opens nothing (`quote_source_changed`) until the source of the activation is back |

- The release with protocol 2 activates protocol 2 only. An experiment that runs under protocol 1 goes on under it, on `primary`, until it ends.
- Without its terminal the engine opens **and closes** nothing, also not at the time limit or after an emergency stop. It never asks `primary`.
- The virtual balance carries over; results are reported per experiment and per evidence class, never added up.
- It needs `TECHI_TERMINAL_MARKET_DATA=ea-scalping` on the host and both account types declared in Settings, MT5 accounts.

## Protocol 4 (operator decision 2026-12-21, AQ #31)

`SQ-XAU-SCALP-PAPER-04`, offered instead of protocol 3 when `MAQ_API_SCALPING_TICK_PROTOCOL=1`. Protocol 3 is not activated any more.
The strategy, fills, exits, costs and risk limits are those of protocol 3, so the effect of the sessions can be seen apart. What changes:

| | Protocol 4 |
|---|---|
| Source | the live ticks of `ea-scalping` (*****870, Raw Spread) only; never another terminal or a polled quote |
| Schedule | the broker's XAUUSD hours in New York time (`scalping/schedule.py`): Sunday 18:00 to Friday 17:00, break 17:00 to 18:00 Monday to Thursday. Asia, Europe and America; the US clock change is part of it |
| No entry | while closed; in the first 60 minutes after any reopening; when the holding time plus 15 minutes would reach the next close; in holiday sessions (the same dates as before) |
| Live conditions | at least 20 ticks in the last 60 s; no new stream, loss or disconnection in the last 300 s; every condition of protocol 3 |
| Blocked entries | every signal of a blocked minute is judged and recorded as refused with all its reasons; nothing is reserved |
| Loss budget | per trading session (key `S` + the session's New York closing date), not per UTC date. A new budget adds every loss booked on the account since the session began, so midnight, a restart or a change of protocol gives no second 3 % |
| Gate | protocol 3's limits (20 good tick hours on 2 trading days in 7 days, the latest 3 good, 95 % good), judged on every clock hour in which protocol 4 may enter at some moment, grouped by session. The break, the hour after a reopening and holiday sessions are never counted and never called good |
| Configuration | `session_start_hour` / `session_end_hour` are not used by it |

The schedule's evidence: the broker's own M5 bars of 2018-2021 and 2024-2025 (a 60-minute break in 796 of 798 cases) and its live quotes of
December 2026. The read-only audit of 2026-12-21 (#31) found that the earlier 07:00-20:00 UTC window was an engineering default.

**Shadow observation.** While protocol 4 is offered and no official experiment of it runs, the same engine runs on its own SQLite database in
the state directory (`scalping/shadow.py`, key `SQ-XAU-SCALP-PAPER-04-SHADOW`). It never writes the official ledger, never opens an official
position and is never reported as an official result. `maq-api scalping shadow-report` reads it.


A local engine that opens and closes **virtual** XAUUSD positions on its own USD 10,000 account, next to Intraday PAPER. It has no
broker route and asks no AI provider. Meeting its conditions means technical readiness for an experiment, not a trading edge.

## Protocol 5 (operator decision 2026-12-23, OD-49)

`SQ-XAU-SCALP-PAPER-05`, sha256 `bbf4d9d136130e1a79bcbd63ca6ba8ec44227d98d0cc3dc6291a46f79aaaec6f`, offered instead of protocol 4. Same
signals, fills, exits, costs and sessions. The operator's configuration alone limits the risk; the table below holds for protocols 1 to 4 and
gives protocol 5's defaults. Decision, reasons and rollback: [DECISIONS.md](DECISIONS.md#od-49).

It has no coverage condition (operator, 2026-12-23): the measured hours are recorded with the activation and refuse nothing. The live
conditions still judge every entry: a living stream, a current tick, 5 minutes without an interruption, at least 20 ticks in a minute.

To use it: save the values in Settings, Scalping; stop the running experiment; activate. Losses already booked in the session count towards the new daily limit, and a daily breaker that has already tripped
holds until the next session.

- Risk per position: volume is never cut to fit the margin. From about 2 % some signals are refused as `margin_insufficient`, above
  about 5 % nearly all (measured on synthetic signals at 4300 with a 2 USD stop).
- Holding time: it must end before the daily close, so 4 hours leave about 18 hours for entries, 12 hours about 10.
- The virtual account has no reset: a balance of 0 or less halts the run.

## The state of the market (operator decision 2026-12-31, OD-66)

`services/market_status.py` answers for one terminal whether gold is open for trading. For entries of protocols 4 to 7 it takes the place of their holiday clause; the texts and sha256 of the protocols stay. Rule `XAU-MARKET-STATUS/1`,
decision and limits: [DECISIONS.md](DECISIONS.md#od-66).

| Shown | When | New entries |
|---|---|---|
| MARKET OPEN | the hours, the terminal's trade mode and the stream all say so | yes, except under a guard, which is named: the first hour after a reopening, before a close, a possible early close |
| MARKET CLOSED | weekend, the broker's published holiday hours, the terminal does not let gold be traded, or a holiday without published hours and 5 minutes without a quote | no |
| SESSION BREAK | the daily break, 17:00 to 18:00 New York | no |
| STREAM UNSETTLED | a new stream, a loss or a disconnection in the last 5 minutes | no |
| STALE QUOTES | no new quote for a minute, or fewer than 20 ticks in the last one | no |
| MARKET STATUS UNKNOWN | no connection, a clock that runs ahead, no quote, or the terminal has not confirmed for 3 minutes | no |

Open positions keep their stop, target and time limit in every state and are only closed at a valid price. A waiting entry is released. Nothing has to be restarted by hand. The hours of a holiday come from the broker's notice (`PUBLISHED`, with its source).
The descriptions of protocols 4 and 6 below still name the old holiday clause: that is the frozen text, which OD-66 replaces.

## Protocol 7 (operator decision 2026-12-30, OD-65)

`SQ-XAU-SCALP-PAPER-07`, sha256 `d645bca1888badd9c47d098e46016d564f51efe442f621e9991ff697fbfe3871`, offered instead of protocol 6 by a release that holds it. It starts only when the operator activates it. A running protocol 6 goes on to its end with its own rules.
**One difference:** an entry fills only at a tick that the broker made, and that arrived here, at least 0.25 s after the decision was stored, the end of the pass and not its start (`protocol.ORDER_SECONDS`, `TickEngine._reached`). Up to protocol 6 any tick newer than the signal's could fill it, also one from before the decision.
Both clocks are asked because they differ. Without such a tick the intent expires. Signals, entry check, sizing, exits, costs, sessions, live conditions and limits are those of protocol 6. No order of ours was ever sent: 0.25 s is an assumption, and real slippage stays unknown.
The `opened` event keeps the moment of the decision (`decided_at`), so every entry can be checked against the rule; `quote_before_decision` in the report counts from the start of the pass.

**What it is (OD-67):** a technical experiment about the quality of the fill, never a candidate strategy. Conditions, criteria and duration are fixed before an activation: [SCALPING_TECHNICAL_CLOSURE.md, section 2](SCALPING_TECHNICAL_CLOSURE.md#2-p7-what-it-is-and-od-57).

## Protocol 6 (operator decision 2026-12-24, OD-52)

`SQ-XAU-SCALP-PAPER-06`, sha256 `f5f5d38e2dc565f91898b35991be62dd83b4df3199221f4da273174a63112c73`, offered instead of protocol 5 until protocol 7. It started only when the operator
activated it. A running protocol 5 goes on to its end with its own rules. Limits, sizing, stop and target distances, fills, exits, costs,
live conditions and the terminal are those of protocol 5. The signals, the entry check and shortened sessions differ:

| Signals | Protocol 5 | Protocol 6 |
|---|---|---|
| M5 trend | EMA20 / EMA50, 0.25 ATR apart | EMA9 / EMA21, 0.25 ATR apart |
| Context (breakout, pullback) | recorded only | the last 6 completed M5 bars (30 minutes) moved to the signal's side |
| Pullback touch | previous low at or below EMA20 (high at or above it) | the previous bar contains EMA20 |
| Reversion | RSI14 without an M5 trend | the same; the trend it reads is the quicker one |

**Entry check** (`risk.plan_problem`), on the pass's own tick when the signal is judged and again at the fill, measured from the close of
the signal's bar:

- `level_lost`: the bid is back at the signal's level (the broken extreme; EMA20; the extreme of the last two bars) or beyond it, or has
  moved against the signal by the whole stop distance.
- `entry_chased`: from the real entry to the plan's own stop and target, net reward/risk after costs is below 1.
- `stop_too_tight`: the stop is less than 5 spreads of this tick.

**Shortened sessions** (`schedule.SHORTENED`): a holiday session whose hours the broker published may be traded up to its listed time. Only
2026-12-24: entries until 18:00 UTC, broker close 18:45 UTC. Every other holiday session stays without entries.

A refusal is recorded (`decision refused`, or `position cancelled` at the fill) and the signal is not tried again. Synthetic comparison and
limits of the evidence: [DECISIONS.md](DECISIONS.md#od-52).

## Limits (operator decision 2026-12-19, #31; protocols 1 to 4)

| Limit | Value | An operator may |
|---|---|---|
| Planned loss per position, modelled costs included | 0.25 % of the lower of balance and equity | lower it |
| Open and pending positions | 5 | lower it |
| Planned loss of all of them together | 1.25 % | lower it |
| Daily equity loss (realized, unrealized, costs; UTC day) | 3 % | lower it |
| Holding time | 15 minutes | lower it |
| Planned reward/risk after costs | at least 1 | raise it |
| Entries | 2 per minute, 30 s apart; no daily quota | change within bounds |

- The running global risk limits apply as well when they are stricter. Two of them describe the Intraday account and are not
  applied here, because they contradict the approved five positions: `max_positions_per_symbol: 2` and `max_same_direction: 4`.
- A stop is an exit rule. A gap, or a move between two polls, can lose more than planned. The same holds for the daily limit.

## Daily breaker

The day's baseline is the higher of balance and equity at the first usable quote of the UTC day, before any exit. The loss of a
position carried over midnight therefore belongs to the new day. The baseline never changes. When the loss reaches the
limit, every virtual position is closed at the observed price and nothing opens until the next day. This is a virtual close: no
broker action exists.

## What the results can show

- The monitor reads a quote about every 2 seconds. This is not a tick stream.
- An entry fills at the first later quote, at the ask (BUY) or bid (SELL) plus slippage. A stop fills at the observed price or
  worse. A target never fills better than its level.
- After more than 10 seconds without a **new** quote nobody knows what happened in between. Only what is seen afterwards is booked:
  - the first quote is beyond the stop: closed at that observed price (`stop_loss`);
  - it is beyond the target: closed at that observed price, never better than the target (`gap_unresolved`). Neither a stop loss nor
    a take profit is recorded, because nobody saw which came first. The result can therefore be better than reality was;
  - it is between them: the position goes on until its exit, the time limit included.

  Every such result is inconclusive, or administrative when the daily breaker, an emergency stop or the kill switch closed it.
  The position that goes on can also end better than reality was, because its stop may have been crossed unseen.
  Reading the same quote again is not a new observation.
- **Only a gain with reliable evidence counts for risk.** Every other gain stays on the virtual balance, and the panel names the sum, but it
  never makes the next position larger, the daily loss smaller or the peak balance higher. A loss always counts.
- A quote older than 10 seconds opens nothing and reaches no target. When it is a new quote, it still closes positions at the stop,
  the time limit, the daily breaker, an emergency stop or the kill switch, never at a better price than the target. The same old
  quote read again closes nothing: every close then waits for the next new quote.
- A quote that the monitor no longer calls current (120 seconds by default) closes nothing. **While every quote is later than that,
  no stop works**, and the panel shows that no usable quote exists.
- A quote more than 2 seconds ahead of the server's clock opens nothing. If the broker's clock runs ahead all the time, the engine
  never enters, and the panel shows why. The S0 records do not reveal this.
- The rules against reversal, grid and averaging down are checked for the signal and again at the price of the fill.

| Evidence class | When |
|---|---|
| reliable | none of the cases below |
| inconclusive | more than 10 s without a new quote, a late quote, another quote source or clock, or held for less than 10 s |
| administrative | closed by the daily breaker, the emergency stop or the kill switch |

The classes are reported apart and never dropped. Commission (7.00 per lot, round trip) and slippage (0.10 per side) are
assumptions, not broker evidence.

## When it enters

Weekdays, 07:00 to 20:00 UTC by default. There is no entry when the market closes within the holding time (the daily break starts
earlier in summer), while the trade server's clock is unknown, or on US and year-end holidays with a closed or shortened session
(observed days included), such as 24 to 26 December, 31 December and 1 January. This is the rule of protocols 1 to 3; since OD-66 protocols 4 to 7 follow the real state of the market.

## Activation

Two separate approvals: the deployment with `TECHI_SCALPING_PAPER=1`, then the activation in the dashboard with a new password and
code. The activation names both hashes, records the data-use statement and needs every gate:

1. allowed by the server configuration
2. no broker route (all execution locks closed)
3. a valid configuration with costs
4. readable global risk limits
5. a consistent virtual ledger
6. no position left from an earlier run
7. the global kill switch released
8. measured quote coverage (below)
9. the XAUUSD specification known
10. enough server resources

**Quote coverage** reads the hourly S0 records of the last 7 days, and only the hours in which the engine may enter. These limits were
fixed before any recorded value was read.

| Check | Limit |
|---|---|
| Good hours | at least 20, on at least 2 days, each day with proof of the broker server |
| Complete hours (at least 1,500 samples, about 51 minutes); a missing hour counts as incomplete | 90 % |
| Good hours among the complete ones | 95 % |
| The last 3 trading hours | all good |
| Broker server | proof is a recorded quote or analysis that names the current server; any record of another one closes the gate |

A good hour has a quote age of at most 5 s, a quote interval of at most 10 s, a sampling interval of at most 5 s and a spread of at
most 3 bps (each at p95), at most 2 % gaps and at most 5 % unavailable samples. S0 starts an hour again after an API restart, so a
restart more than about 9 minutes into a trading hour makes it incomplete, and the activation then waits for three full hours.

## Stops

| Action | New entries | Open virtual positions | Intraday PAPER |
|---|---|---|---|
| Stop | none | run to stop, target or time limit | unchanged |
| Emergency stop | none | closed at the next observed price | unchanged |
| Intraday PAPER's own stop (`/charts/intraday`, since v03.27.0-rc3) | unchanged | unchanged | stopped; its emergency stop also closes its position. A release before v03.27.0-rc3 ignores this stop: after a rollback switch the AI schedule off instead |
| Global kill switch, `halt_new` | none | run to their exit | its own rule |
| Global kill switch, `flatten` | none | closed at the next observed price | its own rule |
| Contradicting ledger or unusable configuration (automatic halt) | none | still protected | unchanged |
| 10 failed passes within 5 minutes (automatic halt, stored on the next pass that reaches the database) | none | still protected | unchanged |
| Server setting removed | none; needs a new activation | still protected | unchanged |

The observation also ends by itself after 60 completed trading days. A stop is final for that activation. After a restart, waiting intents are dropped and open positions stay protected.

## Errata of the protocol texts (2026-12-23)

The texts of protocols 1 to 4 are part of their hashes and are not changed. In three places they say something else than the code does. **The code decides**; the
engine behaves the same as before.

| Id | The text says | The code does |
|---|---|---|
| SC-1 | Pullback: the bar before touched EMA20 | BUY: the low of the bar before is at or below EMA20 (SELL: its high at or above). A bar that lies wholly on the other side counts too |
| SC-2 | The limit of 2.5 ATR on the signal bar's range is named for the breakout only | The limit applies to the pullback as well (`scalping/signals.py`) |
| SC-10 | No entry at a worse or near-equal price than an open one of the same side | Near-equal prices are refused, as the text says. Beyond that spacing the **better** price is refused (BUY below, SELL above an open one: averaging down) and the worse price is allowed |

A later protocol states these rules as they run, or changes them on purpose.

## Continuity of the earlier experiments

- A0, ENTRY-01, EXIT-01 (P4), EXIT-02 (P5), EXIT-03 (P-AI), S0 and S1 keep their protocols, hashes, gates and records. No
  code of `maq_api.fusion2` changed.
- S0 still needs its 10 complete trading days. This protocol reads the S0 records and does not judge S0. S1 stays not startable.
- Four-agent and five-agent entries stay apart, as before. Since #35 a scheduled run can also leave out a provider that cannot be
  called. That provider abstains exactly as after a failed call, and `agents_left_out` in the request names it.
- No protected or historical price was read for development. Signal parameters are fixed constants, not fitted.
- `test_scalping_continuity.py` compares the earlier tables before and after the migration, a full run and the rollback.

## Rollback

1. Use the emergency stop in the dashboard and wait until no position is open. Then remove `TECHI_SCALPING_PAPER`.
2. The previous API image refuses a newer schema. Run `maq-api db downgrade --to 0025_nvidia_agent` first. It refuses while
   the scalping tables hold rows, unless `MAQ_ALLOW_DROP_SCALPING=<account>+<experiments>+<days>+<positions>+<events>` confirms the
   exact counts. Export the rows before that.
