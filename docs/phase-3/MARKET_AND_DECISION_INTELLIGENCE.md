# Market, COMEX and decision intelligence

One package, 2026-12-26 ([OD-53](DECISIONS.md#od-53)). Four parts on the existing architecture: no new engine, table, scheduler or order
path. **Installed 2026-12-26** (v03.37.0-rc1, then v03.37.1-rc1).

| Part | Code | State |
|---|---|---|
| Market context | `services/market_context.py` | On in production (`TECHI_MARKET_CONTEXT=1`); off by default |
| Decision statistics | `services/decision_stats.py` | Active; read only |
| COMEX order flow | `features/orderflow.py`, `research/comex.py`, `intelligence/comex_value.py` | Checked on one real week (2024-06-03 to 07); local research only |
| Agents by function | `intelligence/specialists.py` | LAB comparison only |

The measurement of the agents' forecasts has its own document: [A7 decision scorecard](A7_DECISION_SCORECARD.md).

## Market context

A section `market_context` in the snapshot of XAUUSD analyses. Production sends `techi-market-context/2` since v03.37.1-rc1.

| Item | Content | Source |
|---|---|---|
| `sessions` | Asia, London and New York: open since, closing in, next opening, next break | Clock of each city, so summer time is right |
| `trend` | M15, H1, H4: state, slope of the EMA50, ADX | Completed bars of the same terminal; rules of `research.regimes` |
| `dollar` | Change over the last 24 H1 bars | A proxy made of four currency pairs, not the DXY |
| `silver` | Change over 24 H1 bars, gold against silver, correlation over 120 bars | XAGUSD of the same broker |
| `events` | CPI, employment, Fed, PPI, PCE, GDP, retail sales: time and minutes left | Official release dates for 2027 (`econ_events_2027.json`), checked 2026-12-26. From `/2` on `covers` names what the list leaves out |

- **Every item has a status.** `ok`, `stale` (values left out) or `unavailable` (with the reason). Nothing is filled in.
- **It never stops an analysis.** It is read last, when the analysis already has its data. All reads together have 12 seconds, and one slow failure
  ends them. Afterwards the quote is read again; if that fails the first one stays.
- **It is context, not a rule.** Entries, sizes, votes, quorum and limits are unchanged.
- **A changed request is a new version:** `request_epoch` gets `+market-context/1` (or `/2`), so results before and after are not pooled.
- **Off means off:** without the setting nothing is read and the request is the same byte for byte.
- **The calendar has times only,** no result, forecast or reaction. The Fed dates are tentative by the Fed's own statement. Three
  releases rest on the government's annual schedule, because the agency's own page refuses automated reading. The dates must be
  compared again from time to time; after 120 days the section says so itself.
- **Side effect:** the first read adds XAGUSD to the terminal's symbol list.
- **What `/2` changed** (2026-12-26; no analysis ran with `/1`):
  - `covers` tells the agents that the list holds seven US releases only, and that an empty list never means that nothing is scheduled. This
    matters at once: none of the seven falls in the week of 28 December. Fed dates are marked `tentative`.
  - The calendar starts with the trading day (17:00 New York), so it is there from Sunday's opening.
  - Gold opens on Sunday at 18:00 New York, an hour after the currencies. `/1` counts that hour as open and calls the H1 trend, the dollar and
    silver stale during the first hour of the week; the values are left out, never wrong.
  - The quote read after the context has its own limit of 5 seconds, and an account switch during the read is a named refusal.
- **Known limit:** US holidays on which the broker closes early are not known. `covers` says so.
- **View:** Trading > Intraday > Performance > "Market context" (`GET /market-context`). It reads the clock, the calendar and the latest
  recorded analysis, never a terminal.

## Decision statistics

`GET /ai-diagnostics/decision-statistics`; Diagnostics > "Decision statistics".

- **By** agent, model, prompt and request version; the fused decision by fusion configuration, epoch and request version.
- **For** the trading session, the week, the month and all time, with 14 days, 8 weeks and 12 months of history.
- **Figures:** valid answers, BUY / SELL / HOLD, share of calls, confidence, cost, the number of PAPER trades voted for, and the R of the fused decision.
- **Unknown is not zero** (`techi-decision-statistics/3`): a cost is empty when no call has a known one (a model without a price), and a PAPER close without a
  tick value (`profit_unknown`) is no result. `/ai-diagnostics` counts such closes in `window.result_unknown`.
- **No R for one agent**: a trade has one result, whoever voted for it. At least two agents wanted it, and the calls that
  opened nothing are missing. For the same reason the page no longer shows a hit rate or win rate per agent.
- **Uncertainty:** the number of cases and a 95 % interval that counts one session as one observation. No interval below 5 sessions.
- **Not shown:** where the price went after a call. That needs OD-07. PAPER results depend on the entry rules.
- Computed on read. A change of a model or prompt starts a version by itself; nothing is frozen and no weight changes.

## COMEX order flow

**Open since 2026-12-27 for local research with fixed rules; closed for machine learning, hosted models and live use** (`comex.GRANTS`). Databento's
licensing FAQ: "You do NOT need a license to access historical (T+1) data"; its User Agreement 1.1 allows use "solely for its internal business
purposes" and 1.5(e) forbids "any purpose prohibited by the relevant Third-Party Provider". The rights end with the account (9.3).

**The sample** (bought 2026-12-27 for 2.28 USD of the credit, limit 3 USD; `tools/research/databento_buy.py`): one week of `tbbo` and `mbp-1`, one day of
`mbo`. The files stay on the operator's computer. `tools/research/comex_sample_check.py` prints PASS or FAIL only, because its reader may be a hosted
model; the figures stay in a local file.

- `mbp-1` holds every trade of `tbbo` with the same quote before it, so the cheaper schema is enough.
- The order-book file holds the same trades one by one. Clocks of GC and XAUUSD agree (five-minute bars: a shift below that is not visible).
- Our choice of the leading contract is the vendor's. No figure read the future, no volume was lost.
- Two checks failed first. Repeated prints of one message were taken for duplicates: they are trades, and the rule was corrected. A file asked for as
  `GC.v.0` does not name its contract: `comex.parse(names=)` takes it from the vendor's free table.

| Figure | Data needed |
|---|---|
| Aggressor buy and sell volume, imbalance of trades, CVD, volume profile | `trades` |
| Absorption and exhaustion as proxies, divergence of GC and XAUUSD | `trades` (and the broker's M1 bars) |
| Effective spread | `tbbo` |
| Imbalance of the best quotes | `mbp-1` |
| Depth on ten levels | `mbp-10` |
| Real absorption, icebergs, queue | `mbo` |

- **Contract change:** the leading contract comes from the volume of the **previous** session and never goes back. Cumulative figures start
  again with each session.
- **Time:** a figure is known only after its interval ended, its last trade arrived and a delay passed. 2 seconds are assumed until measured.
  `clock_shift` checks COMEX against MT5.
- **A window is time.** An interval without a trade is no flow; one that has not arrived yet makes the figure unknown.
- **Quality:** late, unordered or badly stamped trades, trades without a side and gaps are counted; a poor interval gives no figure.
- **Periods:** 2019-2020 and 2024 to 2025-09-25. The rest of 2025 is refused although the operator named 2024-2025: the factory has already
  used it, so it can only veto (`research.spans`, class C).

**Does it add anything after costs?** `techi-comex-value/1` takes the system's own decisions and leaves out those the flow opposes (`veto`), or
keeps only those it supports (`confirm`). It counts only if the result improves after costs, the kept trades are better than those left out, in both
halves of the period, and still so at twice the delay. The second condition matters: a system that loses its costs improves by leaving out any trade. Scalping: 1, 5, 15 minutes. Intraday: 15, 60 minutes. There are no
recorded AI decisions in the open periods, so this first works for strategies replayed on those years, not for the agents.

**Backtest link** (`intelligence/comex_replay.py`, `techi-comex-replay/1`): takes a Strategy Factory rule and its registered bars, prices each signal at the
next open, and asks `techi-comex-value/1` whether the signals the flow opposes are worse, at 2 and at 4 seconds of delay. No verdict below 90 % flow
coverage. Tested on synthetic data only: no strategy was run on the sample. The strategy's own stop, target and position rules are not replayed.

**One decision after Fusion** (`intelligence/flow_filter.py`, `techi-flow-filter/1`, LAB): a decided BUY or SELL and its time against the flow known at that
moment gives `keep`, `veto` or `no_opinion` with one reason, by the rules of `techi-comex-value/1` and the window of `techi-comex-replay/1`. Stale or missing
flow and an expired signal (its own end, or older than the flow window) give no opinion, which leaves the decision as it is. It opens nothing, turns no
side, has no size, stores nothing and no module imports it. It judges a trade about to be taken, so it needs the grant `automated_trading`, which is closed:
every real datum is refused. Whether it is useful has not been measured.

**A flow rule** (`intelligence/flow_rules.py`, `techi-flow-rule/1`, LAB, synthetic cells only) declares when and on which side: conditions on six
figures (`gc_imbalance`, `gc_net_volume`, `gc_session_net_volume`, `gc_absorption`, `gc_exhaustion`, `gc_lead`), a window and a delivery delay, as a signal of
its own or to confirm or veto a strategy's signals. It has no exit, size or cost. `evaluate` gives each decision only the flow known by then and returns the
signals plus the columns `engine.run(external=)` reads. Real data need `internal_backtest`, `local_storage` and `derived_figures`; the last is closed. It is
no factory strategy: `factory/spec.py` has no such operand. Every hosted agent's payload (generator, post-mortem) is refused by `research/firewall.py`
(`licensed_data`) when it carries a mark of COMEX data: a `gc_` figure, a format, the dataset or a contract name. A sentence without a mark is not recognised.

**The study** (`docs/phase-3/SF_COMEX_EDGE.md`): eight conditions of the flow and the filter of existing signals on 2024 to September 2025, one exploratory run on 2026-12-27: NO-GO for all eight conditions. A second
plan does the same on one-minute bars and for protocol 6; it stays closed while the broker's M1 history is in quarantine.

**Where it would connect, after licence and proof**

| User | Interface that exists |
|---|---|
| Intraday agents and Fusion | One item `comex` of the market context (`comex.context_item`); refused until derived figures and hosted AI are confirmed |
| Scalping | A veto before an entry, as a new protocol; never a change of a running one |
| Strategy Factory | LAB: `comex_replay`. Campaigns: the source `comex_gc_trades` in `features/external.py`, status `disabled` |
| Learning | Only through strategies tested with it, by the rules in force |

**Costs.** `tools/research/databento_cost.py` asks Databento's free metadata service for a day, a week, a month and the periods, in `trades`,
`tbbo`, `mbp-1` and `mbo`. It can call six metadata functions and nothing else, and sends the key to one address only. It needs a Databento API key in a file (mode 600); without one it prints its plan.

**CME and AI (found 2026-12-26, not confirmed for this purchase).** CME's licence notice of June 2026 forbids the use of its information for machine
learning, AI or language models, including training and automated signals, for most customers from 17 September 2026. A notice of 1 December 2026 is
reported to allow more to non-professional users from March 2027, with AI models that run locally only. Whether either binds a buyer of history
through Databento is open. Until a written answer: no COMEX figure goes to a hosted agent and no model is trained on it.

**The local way (preferred).** The order flow figures are arithmetic and need no AI. Our own code can compute them on our own computer and a fixed rule can
oppose or support a decision after the agents voted, without showing them anything. Two consequences: strategies tested with COMEX stay out of Learning,
because its lessons go to a hosted model; and history is enough for research only, a live rule needs a licensed live feed.

## Agents by function

**How alike the agents are today** (897 gold analyses, votes only; the versions are pooled):

| Agent | Valid answers | Share of BUY or SELL |
|---|---|---|
| deepseek | 868 | 59 % |
| gemini | 825 | 19 % |
| nvidia | 155 of 241 | 15 % |
| claude | 882 | 11 % |
| gpt | 866 | 3 % |

- **They are not copies.** Agreement beyond chance (kappa) is at most 0.32, the correlation of their directions at most 0.41 (claude and
  gemini). High plain agreement comes from everybody saying HOLD.
- **They take part very unequally.** Two or more agents called the same side in 157 analyses. DeepSeek was one of them in 142; without it
  103 would have had one voice left. GPT was one of them in 17.
- This says nothing about who is right.

**The alternative.** Four functions instead of five equal analysts:

| Function | Decided by | Reads |
|---|---|---|
| Structure and trend | agent | bars, levels, forming bar, trend, sessions |
| Dollar and silver | agent | dollar, silver, trend, levels |
| Scheduled events | code | calendar, sessions |
| Costs and limits | code | quote, stop distances, entry rules |

Events and costs are known facts. An agent would be paid to repeat them.

**Simulation** (`specialists.compare`, synthetic, every panel decides on 10 % of the cases; net result of a decision in ATR, standard
error 0.003; both sources informative):

| Errors in common | Extra error of reading everything | Five equal (today) | Two by function | Five by function |
|---|---|---|---|---|
| 0.1 | none | **+0.105** | +0.055 | +0.081 |
| 0.1 | half | +0.082 | +0.058 | +0.086 |
| 0.1 | double | +0.057 | +0.054 | **+0.086** |
| 0.4 | none | **+0.091** | +0.050 | +0.072 |
| 0.4 | half | +0.064 | +0.051 | +0.068 |
| 0.4 | double | +0.046 | +0.054 | **+0.071** |

- **Specialisation pays only if an agent reads its own part clearly better than it reads everything.** Otherwise five equal agents win.
- That is not known for the real agents, and a simulation cannot show it.
- **So nothing changes now.** The question can be answered by asking the same agents twice, once with everything and once with their part, on the
  same moments. That is a paid shadow and needs its own approval, and OD-07 to judge the direction.
