# Live ticks of the scalping terminal (MT-4)

**State 2026-12-31:** in production since v03.28.0-rc1 (2026-12-20). The ticks of *****870 are read, judged and measured (`tick_hour`); an activation offers
protocol 7 (OD-65) since v03.45.0-rc2 (2026-12-31): the tick rules described here, as in protocol 6 (OD-52), with one difference: only a tick from at least 0.25 s after the stored decision fills an entry. This page was written for protocol 3.

**Changed with v03.45.0-rc2 (OD-64, 2026-12-31):** the delays and spreads of an hour come from an even random sample of up to 60 000 ticks, not from its first 60 000; such an hour carries `"sample": "even"`. The limits of the
activation gate are unchanged, but a busier hour can be judged differently from before, and for seven days hours of both kinds are counted together. A running experiment does not read them.

Every tick of *****870 reaches the scalping engine in order and once. Intraday stays on *****361 with its polled quotes: nothing listens to that
terminal's ticks, and its collector sleeps.

## The path

| Step | Where | Rule |
|---|---|---|
| Read | gateway, `maq_mt5_gateway/ticks.py` | `copy_ticks_from` about every 100 ms, the last second again each time; at most a fifth of the terminal's single worker |
| Send | `GET /ticks/XAUUSD/stream`, WebSocket `techi-ticks/1` | the gateway's read token; only the gateway speaks; a heartbeat every second |
| Receive | api, `maq_brokers/tick_stream.py`, `services/tick_feed.py` | numbers without a hole; resumes where it was; every loss is counted |
| Judge | `scalping/tick_engine.py`, `ledger.observe_ticks` | every tick in memory; the database only for a decision, and once a second |
| Show | `/api/v1/stream` (the SSE connection that is open anyway) | the latest price, at most five a second |

MT5's Python API cannot announce a tick, so the first step asks. Everything after it is pushed. What the broker's server never sent to the terminal
cannot be known: MT5 numbers no ticks.

## What is guaranteed

- **No hidden hole.** A stream's ticks are numbered 1, 2, 3, and so on. When the gateway cannot vouch for that (another account, a history the terminal
  rewrote, an outage above 10 minutes) a new stream begins, and a position held across it is inconclusive.
- **Never retrospective wins.** A tick that arrives more than 3 s late, or behind a hole, can reach a stop or the time limit. It never books a target and
  never opens anything. The breaker, the emergency stop and the kill switch close only at a price that is current.
- **What stays unseen.** The first, partial minute of a stream is not compared with the terminal's history, and neither is a tick the terminal fills in
  more than five minutes late. A hole found by the comparison ends the stream up to about a minute after it happened: the hour then does not count
  as evidence, but a result booked in between keeps its class.
- **Once.** A position stores the last tick applied to it. The same tick again changes nothing; a pass that was not stored is repeated with the same ticks.
- **No other price.** Without a living stream nothing opens and nothing closes. Neither *****361 nor a polled quote is used instead.
- **No way to a broker.** The stream has no message that could be an order; anything a listener sends ends its connection.

## Protocol 3

`SQ-XAU-SCALP-PAPER-03`: the signals, limits, sizing and costs of protocol 2, judged on every tick. Protocols 1 and 2 are unchanged, also when they run
on the new engine.

| Setting | Effect |
|---|---|
| `TECHI_TICK_STREAM=ea-scalping` | follow and measure the ticks (`tick_hour`); needs `TECHI_TERMINAL_MARKET_DATA` and the new gateway image |
| `TECHI_SCALPING_TICK_PROTOCOL=1` | the next activation offers protocol 3 instead of 2. An experiment that runs under 1 or 2 goes on unchanged |

Both are off by default and start nothing. The activation stays the operator's own, with every gate met: at least 20 good session hours on 2 trading days
from *****870. A good hour has no loss, p95 of at most 250 ms and p99 of at most 1 s from the gateway to the decision, and at least 99.9 % agreement with
the terminal's own tick history. The limits were fixed before any measurement of the real terminal (`protocol.COVERAGE_V3`).

Taking the permission away ends a running experiment of protocol 3. Its open positions are then protected with polled quotes of the same terminal, and
their results are inconclusive. **Roll back to v03.27.0-rc3 only when protocol 3 holds no position:** that release also ends the experiment and protects the
positions with polled quotes, but it would call a result reliable. Use the emergency stop first.

## Measured (simulated terminal, 1.5 ms per call, five open positions)

| Ticks per second | Gateway to decision p50 / p95 / p99 | Missing | Gateway CPU |
|---|---|---|---|
| 10 | 4.7 / 24 / 27 ms | 0 | 4.5 % of a core |
| 200 | 6.1 / 27 / 30 ms | 0 | 12 % of a core |

Twenty cut connections were back within 0.14 s without a loss. After 8 s without a network the stream was back in 1.6 s and the missed ticks were read
back. With a terminal that needs 5 ms per call the p99 is 41 ms. Prices and account reads of other callers did not become slower. The real terminal under Wine has not been measured.
