# A7 decision scorecard

`techi-decision-scorecard/1`. Question: does the vote of each AI agent carry information about the next price move?

- **State:** built and tested on synthetic data. **Closed for live data:** OD-07 is open
  ([proposal](OD_07_SCORECARD_PROPOSAL.md)). Not installed.
- **Operator, 2026-12-26:** no 13-week freeze of models, prompts or context. Protocol 1 needs one, so it will not be started
  as written. A protocol that allows changes is a new protocol with its own approval.
- **Code:** `maq_api/intelligence/scorecard.py` (the measurement, no database), `scorecard_live.py` (the gate, the frozen
  versions, the blind status, the one look). Reused: `counterfactual.py`, `research/scalp_stats.py`,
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
| Frequency | BUY, SELL, HOLD, invalid, not asked, other version |
| Direction | Share of right calls at 15, 60 and 240 minutes, beside the share needed to pay the costs |
| Advantage | `edge_gross`: the move minus the mean move at the same London hour in other sessions. `edge_net`: minus the observed spread and 0.05 USD slippage a side. Unit: ATR14 of M15 |
| Confidence | Brier score against the base rate, calibration by band, rank correlation with the result. The live prompt does not define confidence as a probability |
| HOLD | Size of the move after a HOLD against the move after a call, and the result of the others' calls it did not join |
| Fusion | Each decision fused again without the agent: signals it made possible, prevented or turned |
| Errors together | For each pair: same answer beyond chance, same side, correlation of errors and of results |

Baselines: the direction of the last completed hour, and always BUY. The fused decision is measured as a sixth subject.

## Fixed before the start

- **Period:** 2027-01-04 to 2027-04-05 (13 weeks). **One look**, not before 2027-04-06.
- **Decisions:** real scheduled XAUUSD M15 runs. Entry: the first quote within 60 seconds after the last answer.
- **Primary endpoint:** mean `edge_net` at 60 minutes. Everything else describes and carries no p-value.
- **Test:** whole sessions resampled 10,000 times; Holm over six subjects; one-sided 0.025; at least 200 votes in 40
  sessions.

| Verdict | Rule | What may follow |
|---|---|---|
| `carries_information` | adjusted p of "edge_net <= 0" at most 0.025 | a proposal for a shadow experiment |
| `does_not_pay` | adjusted p of "edge_net >= 0" at most 0.025 | a test of the fusion without the agent. The verdict is about its calls taken alone |
| `inconclusive` | neither | nothing |
| `not_enough_votes` | below the minimum | nothing |

**Versions.** `freeze` records, before the start, the model, prompt sha256, schema sha256, request format, request epoch and
snapshot fields of every agent, and the fusion configuration. A vote under another version is counted and never
measured. A failed answer is counted as invalid, not as a version change. The fused decision counts only when the fusion
configuration and every answer it used are the frozen ones.

The protocol sha256 is pinned in `test_a7_scorecard.py`. A change is a new protocol with its own approval.

## What the method can and cannot find

Synthetic study, 1,360 simulated periods, vote frequencies as recorded in November and December 2026:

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

About 55 % right calls pay the costs in this simulation. So a small real advantage will read `inconclusive`. That is a
limit of 13 weeks, not a verdict on the agent.

## Before the start

1. The written OD-07 decision; `OD07_DECISION` names it (a reviewed commit).
2. **Quote history.** `market_snapshots` keeps the newest 3,000,000 rows, about 37 days. 13 weeks need about 7.5 million.
   `TECHI_SNAPSHOT_RETENTION` must be 10,000,000 (the allowed maximum; about 1.9 GB more disk) before the start.
   `freeze` refuses below 9,000,000, `scorecard-status` shows whether the start is still kept, and `look` refuses, without
   using the look, when it is not.
3. One NVIDIA model for the whole period. Three were used between 2026-12-21 and 2026-12-24.
4. `maq-api a7 scorecard-freeze --operator <name>` after the last change of a model, prompt or context.

5. No fusion change in the live AI profile (`freeze` refuses it: the replay reads `fusion_config.yaml`).

During the period a change of an agent's model, prompt or snapshot ends that agent's measurement.

## Commands (host only)

| Command | Reads | While OD-07 is open |
|---|---|---|
| `maq-api a7 scorecard --input FILE` | a synthetic or authorized dataset, never from 2026-08-10 on | works |
| `maq-api a7 scorecard-protocol` | nothing | works |
| `maq-api a7 scorecard-status` | votes and versions, no price, no result | works |
| `maq-api a7 scorecard-freeze` | the latest scheduled runs | refused, exit 3 |
| `maq-api a7 scorecard-look` | the quotes, once; afterwards the stored report | refused, exit 3 |

The claim is committed before the first quote is read, and the report is stored before it is shown. A look that fails is
used up. A protocol, scope or decision changed after the freeze refuses the look without using it.

## Limits

- The quote history has one quote about every 10 seconds. A stop or target touched between two quotes is missed.
- A provider can change a model behind the same name. This cannot be seen.
- Position advice can add a section to a scheduled request while a position is open; the snapshot does not show it.
- A run the schedule starts without the fifth agent follows other fusion rules: its fused decision is not measured.
- The request settings of a provider (thinking, temperature, output limit) are not recorded with a run. The report lists the
  code builds and risk configurations seen; the entry limits shown to the agents come from the latter.
- With only 40 sessions the test is slightly liberal: 0.7 to 0.9 % false positives where 0.42 % is meant. With the 65
  sessions expected in 13 weeks it is not (0.3 to 0.5 %).
- A plan still open when the minutes end (the daily break, a gap) is left out and counted.
