# A7 decision scorecard

`techi-decision-scorecard/2`. Question: does the vote of each AI agent carry information about the next price move?

- **State:** built and tested on synthetic data. **Closed for live data:** OD-07 is open
  ([proposal](OD_07_SCORECARD_PROPOSAL.md)). Not installed.
- **Development goes on while it measures.** Models, prompts, the snapshot, the fusion and the schedule may change at any
  time. Protocol 1 needed fixed versions; the operator refused that on 2026-12-26 and it was never started.
- **Code:** `maq_api/intelligence/scorecard.py` (the measurement, no database), `scorecard_live.py` (the gate, the
  registration, the blind status, the one look). Reused: `counterfactual.py`, `research/scalp_stats.py`,
  `services/decision_snapshot.py`, the live fusion function. No new engine, table, route or scheduler.
- **Never:** no result changes a prompt, a model, a weight, a threshold, a strategy or a risk setting. A result can only
  support a separate proposal.

## Three things that are never added up

| Measure | What it is | Where |
|---|---|---|
| Direction | A forecast: where the price is 15, 60 or 240 minutes after the answers. **Not a trading result** | `direction` |
| Plan | A simulation of the agent's own stop, target and time limit. The live entry may widen the stop, use another plan or refuse it | `plan` |
| PAPER | What the system really opened and closed | `/diagnostics`, not this report |

A call can be right on direction and lose on its plan. A test covers that case.

## What is measured, per agent

| Requirement | Measure |
|---|---|
| Frequency | BUY, SELL, HOLD, invalid, not asked |
| Direction | Share of right calls at 15, 60 and 240 minutes, beside the share needed to pay the costs |
| Advantage | `edge_gross`: the move minus the mean move at the same London hour in other sessions. `edge_net`: minus the observed spread and 0.05 USD slippage a side. Unit: ATR14 of M15, computed here from the recorded bars, never the number shown to the agents |
| Confidence | Brier score against the base rate, calibration by band, rank correlation with the result. The live prompt does not define confidence as a probability |
| HOLD | Size of the move after a HOLD against the move after a call, and the result of the others' calls it did not join |
| Fusion | Each decision fused again without the agent, under the rules its run recorded (only rules whose voters are these five): signals it made possible, prevented or turned |
| Versions | Calls, hit rate and `edge_net` of each version, when it has at least 100 calls in 20 sessions. Description only |
| Errors together | For each pair: same answer beyond chance, same side, correlation of errors and of results |

Baselines: the direction of the last completed hour, and always BUY. The fused decision is measured as a sixth subject.

## Fixed before the start

- **Period:** 2027-01-04 to 2027-04-05 (13 weeks). **One look**, not before 2027-04-06.
- **Decisions:** real scheduled XAUUSD M15 runs. Entry: the first quote within 60 seconds after the last answer.
- **Primary endpoint:** mean `edge_net` at 60 minutes. Everything else describes and carries no p-value.
- **Test:** whole sessions resampled 10,000 times; Holm over six subjects; one-sided 0.025; at least 200 votes in 40
  sessions, and at least 15 % of them in each third of the period. The thirds are thirds of the calendar: days without a run count.

| Verdict | Rule | What may follow |
|---|---|---|
| `carries_information` | adjusted p of "edge_net <= 0" at most 0.025 | a proposal for a shadow experiment |
| `does_not_pay` | adjusted p of "edge_net >= 0" at most 0.025 | a test of the fusion without the agent. The verdict is about its calls taken alone |
| `inconclusive` | neither | nothing |
| `not_enough_votes` | below the minimum | nothing |
| `votes_not_spread` | a third of the period, by date, holds less than 15 % of the votes | nothing |

## Agents that change

- An agent is judged **as operated**: every valid answer counts, whatever version gave it.
- One version = model, prompt sha256, schema sha256, request format, request epoch and snapshot fields. For the fused
  decision: its fusion configuration, extra agents and profile overrides. The run records them; nothing has to be done by hand.
- The verdict is about the period, **not about the latest version**. The report gives the latest version's share of the calls.
- Two versions met different markets. Their difference is shown and is no test of the change.
- No change may follow from this measurement: it is blind until the look.

**Why the votes must be spread.** An agent that knows nothing, 25 calls a day, 10,000 simulated periods a case, share of
false results at a one-sided 2.5 % (before the correction for six subjects):

| What was done after seeing how the agent did | Without the rule | With it |
|---|---|---|
| Nothing (the baseline; it is already 2.8 to 3.2 %) | 2.8 / 3.2 % | 2.8 / 3.2 % |
| Nearly silenced after it was winning (false "informed") | 7.2 % | 1.8 % |
| Nearly silenced after it was losing (false "does not pay") | 6.7 % | 1.4 % |
| Cut to 35 % after it was winning (false "informed") | 3.5 % | 3.5 % |
| Fewer calls after losing, more after winning (false "does not pay") | 3.8 % | 3.6 % |

- The rule stops the large errors. For the milder reactions a small one remains, up to about one point.
- Nobody sees these results before the look. The table assumes somebody guessed them, for example from the PAPER account.
- A change of the prompt or the model itself was not simulated here; the next section has agents that become better.
- The rule can also refuse an honest change: in 20 of 240 periods in which DeepSeek called less than half as often for a third
  of the time, its result was `votes_not_spread`.

The protocol sha256 is pinned in `test_a7_scorecard.py`. A change is a new protocol with its own approval.

## What the method can and cannot find

Synthetic study with unchanged agents, 1,360 simulated periods, vote frequencies as recorded in November and December 2026:

- **Nobody knows anything:** 0 of 640 periods called an agent informed, also with clustered votes and a drifting market.
- **An agent that knows something** is found this often:

| Agent | Votes in the period | True share of right calls | Found |
|---|---|---|---|
| deepseek | about 1,600 | 57.5 % | 17 % |
| deepseek | about 1,600 | 60 % | 74 % |
| deepseek | about 1,600 | 65 % | 100 % |
| gemini | about 500 | 65 % | 82 % |
| claude | about 290 | 70 % | 93 % |
| gpt | about 80 | any | never tested: too few votes |

**When the knowledge arrives during the period** (deepseek, 65 % right from then on; 120 periods a case):

| Improved | Right calls over the period | Found |
|---|---|---|
| from the start | 65 % | 100 % |
| after a third | 60 % | 47 % |
| after two thirds | 55 % | 0 % |

So an improvement made late is not seen here. Of 360 further periods in which nobody knew anything while an agent changed
how often it calls, none called an agent informed.

About 55 % right calls pay the costs in this simulation. So a small real advantage will read `inconclusive`. That is a
limit of 13 weeks, not a verdict on the agent.

## Before the start

1. The written OD-07 decision; `OD07_DECISION` names it (a reviewed commit).
2. **Quote history.** `market_snapshots` keeps the newest 3,000,000 rows, about 37 days. 13 weeks need about 7.5 million.
   `TECHI_SNAPSHOT_RETENTION` must be 10,000,000 (the allowed maximum; about 1.9 GB more disk) before the start.
   `register` refuses below 9,000,000, `scorecard-status` shows whether the start is still kept, and `look` refuses, without
   using the look, when it is not.
3. `maq-api a7 scorecard-register --operator <name>`. It fixes the protocol, the scope and the decision, and checks that the
   latest scheduled run can be read. It fixes no model, prompt, context or fusion rule.

## During the period

- Look at `unreadable_runs` in `scorecard-status` after each installation. A changed snapshot can take away the
  completed bars, the pip size or the broker server; those runs are lost for the measurement, never for trading.
- Look at `runs_left_out`: runs on another timeframe, with another trigger, simulated or unfinished. A schedule moved off
  M15 ends the measurement without an error. `shown_atr_differs` counts runs whose agents saw another ATR than this unit.
- Keep the old file when `fusion_config.yaml` changes. `--fusion-config` takes a directory with all of them; without the file
  of a run, the contribution of the agents to that fused decision is not measured (`fusion_rules_not_replayable`).

## Commands (host only)

| Command | Reads | While OD-07 is open |
|---|---|---|
| `maq-api a7 scorecard --input FILE` | a synthetic or authorized dataset, never from 2026-08-10 on | works |
| `maq-api a7 scorecard-protocol` | nothing | works |
| `maq-api a7 scorecard-status` | votes and versions, no price, no result | works |
| `maq-api a7 scorecard-register` | the latest scheduled run, no price | refused, exit 3 |
| `maq-api a7 scorecard-look` | the quotes, once; afterwards the stored report | refused, exit 3 |

Before the claim, the whole evaluation runs once on the real votes with invented prices, so a fault of the code shows while
it costs nothing. The claim is committed before the first quote is read, and the report is stored before it is shown. A look
that fails after the claim is used up. A protocol, scope or decision changed after the registration refuses the look without using it.

## Limits

- The quote history has one quote about every 10 seconds. A stop or target touched between two quotes is missed.
- A provider can change a model behind the same name. This cannot be seen.
- Position advice can add a section to a scheduled request while a position is open; the snapshot does not show it.
- The fused decision mixes runs with four and with five agents; the versions show how many of each.
- Confidence is described over all versions. Two models may use the number differently.
- A run on another timeframe than M15 is not measured. A sixth agent is not a subject. Fused decisions with
  its vote still count for the fusion's own result, but not for the contribution of the five (`rules_not_available`).
- The replay uses today's fusion code. A decision it does not reproduce is counted and left out (`not_reproduced`).
- The request settings of a provider (thinking, temperature, output limit) are not recorded with a run. The report lists the
  code builds and risk configurations seen; the entry limits shown to the agents come from the latter.
- With only 40 sessions the test is slightly liberal: 0.7 to 0.9 % false positives where 0.42 % is meant. With the 65
  sessions expected in 13 weeks it is not (0.3 to 0.5 %).
- A plan still open when the minutes end (the daily break, a gap) is left out and counted.
