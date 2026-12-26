# OD-07 proposal: quotes for the A7 decision scorecard

**Status: PROPOSAL, 2026-12-26. Not approved.** OD-07 stays OPEN in [DECISIONS](DECISIONS.md#od-07). The machine-readable
scope is `scorecard_live.SCOPE`; `maq-api a7 scorecard-protocol` prints it. This text is about
protocol 2: models, prompts, context and fusion may change during the period. It replaces the proposal of the same day for
protocol 1, which the operator did not accept.

| Point | Proposal |
|---|---|
| Start | 2027-01-04T00:00Z. Nothing earlier is read: not the 897 gold analyses made so far, not their quotes |
| End | 2027-04-05T00:00Z for decisions; quotes up to 4 hours and 2 minutes later |
| Data | XAUUSD bid, ask and quote time in `market_snapshots`, Intraday terminal only. Votes and fused decisions of scheduled runs |
| Not included | ticks, Scalping, other instruments, bars from another source |
| Purpose | One measurement: did each agent's votes, as operated in the period, carry information? |
| Development | Goes on. Nothing is frozen but the rules of the measurement; every vote names its version |
| Looks | One, not before 2027-04-06. It is recorded before the first quote is read; a failed look is used up |
| Isolation | Host command only. No route, dashboard, scheduler, Learning or research module reads it; a test proves it. The report holds aggregates only and is stored with the audit records |
| Before the look | `scorecard-status` shows votes and versions, never a price or a result |

**Forbidden with the data and with the result:** using it to change or tune a prompt, fusion weights, thresholds, quorum, strategy
research, Learning, risk settings, evaluation of the protected hold-out.

**After the look** the period counts as seen. It can never again serve as untouched data for an agent, a prompt or a
fusion rule, and it is no evidence for a strategy.

**What approval does not change:** the historical protected data stay closed; `FORWARD_DATA_POLICY` stays `None`; the narrow
scope of AI Fusion 2.1 is unchanged; custody and budget of the hold-out stay open.

**Cost to the hold-out.** Strategies must still be judged on data from 2026-08-10 on. This look reads the moves after AI
votes and publishes only averages per agent. It gives no price level and no trading rule, but it does say whether calls
made in these 13 weeks were right on average. That is the price of the decision.

**If the approval or the preparation comes after 2027-01-04**, the period is moved to a later Monday before anything is
read. That is a new protocol sha256 and a new approval.

**To approve,** the operator states in writing: scope and protocol sha256
`099303bb04653d30612194a3e14e81065c0ac7c1ff2df8f7560792c7b4fef067`.
