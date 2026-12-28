# A7 decision scorecard

`techi-decision-scorecard/5`. Two questions, never added up: does each AI agent **know the direction**, and do its BUY and SELL **calls pay their costs**?

- **State:** tested on synthetic data. **OD-07 is decided for it** (2026-12-27, [decision](DECISIONS.md#od-07), [scope](OD_07_SCORECARD_PROPOSAL.md)). Installed with v03.38.1-rc1 and
  registered on 2026-12-27: it measures from the session that begins at 22:00 UTC that day.
  Since v03.39.0-rc1 (2026-12-28) a timer records every hour and AI & Fusion, Controls shows the recorded results read-only.
- **It never ends and nothing waits for a date.** Every finished session is recorded once; the report may be read every day.
  Models, prompts, the snapshot, the fusion and the schedule may change at any time. Protocol 1 needed fixed versions, protocol
  2 one look on a fixed date; the operator refused both (2026-12-26). Protocol 3 had two sums; a check found a false verdict. Protocol 4 had only the
  second question, which an agent with one or two calls a day cannot answer in a year. None was started.
- **Code:** `maq_api/intelligence/scorecard.py` (the measurement, no database), `scorecard_live.py` (gate, registration, daily
  record, report). Reused: `counterfactual.py`, `research/scalp_stats.py`, `services/decision_snapshot.py`, the live fusion.
- **Never:** no result changes a prompt, a model, a weight, a threshold, a strategy or a risk setting by itself.

What needs no price is already visible without OD-07: [decision statistics](MARKET_AND_DECISION_INTELLIGENCE.md#decision-statistics).

## The probability in every answer

Every gold request ends with one more question: **the probability that the bid is higher 60 minutes from now** (`p_up_60m`, 0 to 1), for BUY, SELL and
HOLD alike. In production since v03.38.0-rc2 (2026-12-27).

- **Nothing reads it but this scorecard:** no vote, regime, stop, size, risk limit or schedule. A test compares the fused decision with and without it.
- **A missing or impossible number never refuses an answer.** It is dropped and counted, never filled in.
- **It changes the request,** so such runs carry `direction-probability/1` in their request epoch and are not pooled with earlier ones. The pairs of
  AI Fusion 2.1 count apart again from the installation on, as with every changed request. Other instruments' requests stay byte for byte.
- `scorecard-status` shows without a price how many answers gave it and how many different numbers each agent used. **Usable** after ten sessions:
  at least 95 % of the answers and at least 5 different numbers per agent, and no visible shift of BUY, SELL and HOLD. Else the question is taken out.

**Does the agent know the direction?** Weight `w = 2p - 1`, no costs. Four sums over the sessions, all must cross the boundary:

| Sum | What it takes away |
|---|---|
| `w x (move - mean move at this hour)` | the hour of the day |
| `w x (move - mean move of every hour)` | the drift known so far |
| `w x move` | a call against the past mean |
| `(w - the agent's own usual w) x move` | a standing lean: "always up" is lucky, not knowing, when a rise begins |

All means come from earlier sessions. The verdict is `knows_direction`, `wrong_direction`, `not_known_yet` or `too_few_sessions`; the numbers are never turned
round for use. Beside it, as a description: Brier score against the base probability (share of rises in earlier sessions) and against 0.5, calibration
by band, the number of different values, and how often a call is on the side of its own number.

Synthetic, the shipped code: **0 false verdicts in 2 250 years** of probabilities that know nothing: random, always up in strong and extreme rises that also
begin in the middle, following or opposing the past, picking weak or strong hours (150 years a case), and sized by the agent's own day (750 years).
0 of 150 still allows up to 2.5 % a case.

The independent review found what the first draft missed: an agent that bets until it is a little ahead for the day, then says 0.50, was called informed in
32 of 300 years. The boundary now takes the larger of two spreads: the squared session sums, and the squared single answers times the most answers
whose hour runs at the same time. The same holds for the calls: "call until ahead, then HOLD" at no cost, 0 of 450 years.

The first draft also had three sums and called "always up" informed in 198 of 200 years when an extreme rise began in the middle; the fourth closes that.

**Known limit (audit of 2026-12-27):** an agent's usual lean is taken over all its versions. If a changed request moves an ignorant agent from 0.50 to 0.65 just when a rise begins, it is called informed in 0 of 200 years at up to 0.05 ATR an hour,
9 at 0.10 and 172 at 0.20. Rises that strong are not realistic for a year; a verdict reached soon after a change of model or prompt is read with that in mind.

| Right side of the move, all answers | Found by session 65 | by 130 | by 260 |
|---|---:|---:|---:|
| 52.2 % | 1 % | 7 % | 27 % |
| 54.6 % | 26 % | 85 % | 100 % |
| 56.9 % | 91 % | 100 % | 100 % |

105 years a line, 44 answers a session that keep their opinion for hours. Knowing the direction is not a profit: a skill can be real and still not pay its costs, which is why the calls are judged apart.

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
| Probability | See above |
| Confidence | Brier score against the base rate, calibration by band. The live prompt does not define confidence as a probability |
| HOLD | Size of the move after a HOLD against the move after a call |
| Fusion | Each decision fused again without the agent, under the rules its run recorded |
| Versions | Calls, hit rate and `edge_net` of a version with at least 100 calls in 20 sessions. Description only |
| Errors together | For each pair: same answer beyond chance, correlation of errors and of results |
| Day, week, month | The last 10 days, 8 weeks and 12 months, with sample sizes and intervals. Description only |

Baselines: the direction of the last completed hour, and always BUY.

## The verdict on the calls, valid at every look

- **Three sums at 60 minutes, all must cross the boundary:** `edge_net`; the same against the past mean of **every** hour (`edge_every`); and the
  plain result (move minus costs).
  - `edge_net` alone would reward an agent that only calls against the past mean, the plain result alone a rising market.
  - Both together would still reward buying only at the hours that look weaker than the others while the market rises. `edge_every` closes that.
- **Unit:** the total of one session. The calls of one day count as one observation.
- **Boundary:** a normal mixture (`scorecard.boundary`), one-sided 2.5 % shared by eleven tests (the calls of six subjects,
  the probability of five agents). It holds for all looks together,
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

Calls only, measured for protocol 4 (error shared by six tests; with eleven it finds slightly less). Synthetic study, one year, read after every session, 25 calls a session. `edge` is the true net result of a call in ATR.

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

| Command | Reads | Without a decision in the image |
|---|---|---|
| `maq-api a7 scorecard --input FILE` | a synthetic or authorized dataset, never from 2026-08-10 on | works |
| `maq-api a7 scorecard-protocol` | nothing | works |
| `maq-api a7 scorecard-status` | votes and versions, no price, no result | works |
| `maq-api a7 scorecard-register --operator NAME` | the latest scheduled run, no price | refused, exit 3 |
| `maq-api a7 scorecard-update --operator NAME` | the quotes of the sessions that are over and not recorded yet | refused, exit 3 |
| `maq-api a7 scorecard-report` | the records only, no quote | refused, exit 3 |

- `register` fixes the protocol, the scope and the decision. It fixes no model, prompt, context or fusion rule.
- `update` stores for every decision the moves in ATR, never a price. The quotes may be pruned afterwards. The present retention
  (3,000,000 rows, about 37 days) is enough; it needs no change. A host
  timer runs it every hour ([alerting.md](../../deploy/runbooks/alerting.md) section 1c); without the timer run it at least every two weeks. A session that fails is named, the others are
  recorded, and the command ends with exit 1.
- `status` names sessions that wait and quotes that are gone, and counts runs that cannot be read (`unreadable_runs`) or are left out
  (`runs_left_out`: another timeframe, another trigger, simulated, unfinished). Look at it after each installation.
- `--fusion-config` takes a directory with every `fusion_config.yaml` used; without the file of a run the agents' contribution to that
  decision is not measured.

- `update --display FILE` also writes what the dashboard shows (operator's addition of 2026-12-27, [OD-07](DECISIONS.md#od-07)): the figures of `status` and `report`, copied, without a price, a
  single decision or a snapshot. The report is made again only when a session was recorded (about 1 s of CPU after a month, 11 s after a year). The page is AI & Fusion, Controls. A file older than
  2 h 15 min is shown as overdue. By period the method gives calls and hit rates only: no Brier score, no verdict.
  A figure of fewer than 10 decisions is left out (it would tell single results) and so are the ends of an interval of fewer than 20 sessions; the counts stay. The host report shows both.

The protocol sha256 is pinned in `test_a7_scorecard.py`. A change is a new protocol with its own approval.

## Limits

- The quote history has one quote about every 10 seconds. A stop or target touched between two quotes is missed.
- A provider can change a model behind the same name. This cannot be seen.
- The request settings of a provider (thinking, temperature, output limit) are not recorded with a run.
- The fused decision mixes runs with four and with five agents; the versions show how many of each.
- The replay uses today's fusion code. A decision it does not reproduce is counted and left out (`not_reproduced`).
- A plan still open when the minutes end (the daily break, a gap) is left out and counted.
