# A7 decision scorecard

`techi-decision-scorecard/4`. Question: does the vote of each AI agent carry information about the next price move?

- **State:** built and tested on synthetic data. **Closed for live data:** OD-07 is open
  ([proposal](OD_07_SCORECARD_PROPOSAL.md)). Not installed.
- **It never ends and nothing waits for a date.** Every finished session is recorded once; the report may be read every day.
  Models, prompts, the snapshot, the fusion and the schedule may change at any time. Protocol 1 needed fixed versions, protocol
  2 one look on a fixed date; the operator refused both (2026-12-26). Protocol 3 had two sums; a check found a false verdict. None was started.
- **Code:** `maq_api/intelligence/scorecard.py` (the measurement, no database), `scorecard_live.py` (gate, registration, daily
  record, report). Reused: `counterfactual.py`, `research/scalp_stats.py`, `services/decision_snapshot.py`, the live fusion.
- **Never:** no result changes a prompt, a model, a weight, a threshold, a strategy or a risk setting by itself.

What needs no price is already visible without OD-07: [decision statistics](MARKET_AND_DECISION_INTELLIGENCE.md#decision-statistics).

## Three things that are never added up

| Measure | What it is | Where |
|---|---|---|
| Direction | A forecast: where the price is 15, 60 or 240 minutes after the answers. **Not a trading result** | `direction` |
| Plan | A simulation of the agent's own stop, target and time limit. The live entry may widen the stop, use another plan or refuse it | `plan` |
| PAPER | What the system really opened and closed | `/diagnostics`, not this report |

## What is measured, per agent and for the fused decision

| Requirement | Measure |
|---|---|
| Frequency | BUY, SELL, HOLD, invalid, not asked |
| Direction | Share of right calls at 15, 60 and 240 minutes, beside the share needed to pay the costs |
| Advantage | `edge_gross`: the move minus the mean move at the same London hour in **earlier** sessions, if it had ended. `edge_net`: minus the observed spread and 0.05 USD slippage a side. Unit: ATR14 of M15 from the recorded bars |
| Confidence | Brier score against the base rate, calibration by band. The live prompt does not define confidence as a probability |
| HOLD | Size of the move after a HOLD against the move after a call |
| Fusion | Each decision fused again without the agent, under the rules its run recorded |
| Versions | Calls, hit rate and `edge_net` of a version with at least 100 calls in 20 sessions. Description only |
| Errors together | For each pair: same answer beyond chance, correlation of errors and of results |
| Day, week, month | The last 10 days, 8 weeks and 12 months, with sample sizes and intervals. Description only |

Baselines: the direction of the last completed hour, and always BUY.

## The verdict, valid at every look

- **Three sums at 60 minutes, all must cross the boundary:** `edge_net`; the same against the past mean of **every** hour (`edge_every`); and the
  plain result (move minus costs).
  - `edge_net` alone would reward an agent that only calls against the past mean, the plain result alone a rising market.
  - Both together would still reward buying only at the hours that look weaker than the others while the market rises. `edge_every` closes that.
- **Unit:** the total of one session. The calls of one day count as one observation.
- **Boundary:** a normal mixture (`scorecard.boundary`), one-sided 2.5 % shared by six subjects. It holds for all looks together,
  so reading it daily does not make a chance result likelier. At least 20 sessions with calls.
- **Warm-up:** a decision with fewer than 20 decisions of earlier sessions only feeds the control.
- **An agent is judged as operated:** every valid answer counts, whatever version gave it. The verdict is not about the latest version.

| Verdict | Meaning | What may follow |
|---|---|---|
| `carries_information` | all three sums crossed the upper boundary | a proposal for a shadow experiment |
| `does_not_pay` | all three sums crossed the lower boundary | a test of the fusion without the agent |
| `not_known_yet` | neither | nothing; the measurement goes on |
| `too_few_sessions` | fewer than 20 sessions with calls | nothing |

A verdict carries the session it was reached in and stands until the other boundary is crossed; the present strength is beside it.

## What the method can find

Synthetic study, one year, read after every session, 25 calls a session. `edge` is the true net result of a call in ATR.

| True edge | Found by session 65 | by 130 | by 260 |
|---|---|---|---|
| 0.16 | 68 % | 99 % | 100 % |
| 0.08 | 4 % | 31 % | 86 % |
| 0.04 | 0 % | 2 % | 8 % |

300 years a line; sessions count from the first one, warm-up included. On the same years the two sums of protocol 3 find as much, so the third costs
nothing here.

- **An agent that knows nothing** was never called informed: 0 of 400 years in each of seven cases, 0 of 100 in 20 smaller ones (0.42 % is meant).
  They hold random calls, always BUY with crashes or with a rise that starts in the middle, calls against the past mean, and calls at hours that
  look weak or strong while the market rises or falls. 0 of 400 still allows up to 0.9 %.
- **What was wrong before:** with two sums, buying only at hours weaker than the average hour, in a market rising 0.20 ATR an hour, was called informed in
  8.5 % of the years. Now 0 of 400.
- **Silencing, cutting or encouraging an agent after its results** did not raise the false verdicts (an earlier protocol with one sum: at most 0.25 %).
- **An edge that starts after 22 sessions** is found later: 0.08 in about 23 % of the cases by session 130 and in 88 % by 260 (the same earlier run).
- A small advantage stays `not_known_yet` for a long time. That is a limit of the data, not a verdict on the agent.

## Commands (host only)

| Command | Reads | While OD-07 is open |
|---|---|---|
| `maq-api a7 scorecard --input FILE` | a synthetic or authorized dataset, never from 2026-08-10 on | works |
| `maq-api a7 scorecard-protocol` | nothing | works |
| `maq-api a7 scorecard-status` | votes and versions, no price, no result | works |
| `maq-api a7 scorecard-register --operator NAME` | the latest scheduled run, no price | refused, exit 3 |
| `maq-api a7 scorecard-update --operator NAME` | the quotes of the sessions that are over and not recorded yet | refused, exit 3 |
| `maq-api a7 scorecard-report` | the records only, no quote | refused, exit 3 |

- `register` fixes the protocol, the scope and the decision. It fixes no model, prompt, context or fusion rule.
- `update` stores for every decision the moves in ATR, never a price. The quotes may be pruned afterwards. The present retention
  (3,000,000 rows, about 37 days) is enough; it needs no change. Run it at least every two weeks. A session that fails is named, the others are
  recorded, and the command ends with exit 1.
- `status` names sessions that wait and quotes that are gone, and counts runs that cannot be read (`unreadable_runs`) or are left out
  (`runs_left_out`: another timeframe, another trigger, simulated, unfinished). Look at it after each installation.
- `--fusion-config` takes a directory with every `fusion_config.yaml` used; without the file of a run the agents' contribution to that
  decision is not measured.

The protocol sha256 is pinned in `test_a7_scorecard.py`. A change is a new protocol with its own approval.

## Limits

- The quote history has one quote about every 10 seconds. A stop or target touched between two quotes is missed.
- A provider can change a model behind the same name. This cannot be seen.
- The request settings of a provider (thinking, temperature, output limit) are not recorded with a run.
- The fused decision mixes runs with four and with five agents; the versions show how many of each.
- The replay uses today's fusion code. A decision it does not reproduce is counted and left out (`not_reproduced`).
- A plan still open when the minutes end (the daily break, a gap) is left out and counted.
