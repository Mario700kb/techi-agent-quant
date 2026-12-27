# OD-07 proposal: quotes for the A7 decision scorecard

**Status: PROPOSAL, 2026-12-27. Not approved.** OD-07 stays OPEN in [DECISIONS](DECISIONS.md#od-07). The machine-readable
scope is `scorecard_live.SCOPE`; `maq-api a7 scorecard-protocol` prints it. This text is about protocol 5: continuous, without an
end date and without any freeze. It replaces the proposals for protocols 1 to 4. New in it: each
agent's stated probability of a rise, in every answer, HOLD included.

| Point | Proposal |
|---|---|
| Start | The first session after the registration. Nothing earlier is read: not the 897 gold analyses made before, not their quotes |
| End | None. The operator can end it at any time; the records stay |
| Data | XAUUSD bid, ask and quote time in `market_snapshots`, Intraday terminal only. Votes and fused decisions of scheduled runs |
| Kept | The moves after each decision and the spread, in ATR, and the result of each agent's own simulated plan in R. No price |
| Not included | ticks, Scalping, other instruments, bars from another source |
| Purpose | Measure all the time whether each agent, as operated, knows the direction and whether its calls pay their costs |
| Development | Goes on. Nothing is frozen but the rules of the measurement; every vote names its version |
| Looks | Any number. The verdict's boundary holds for all of them together |
| Isolation | Host command only. No route, dashboard, scheduler, Learning or research module reads it; a test proves it |

**Forbidden with the data and with the result:** an automatic change of a prompt, a weight, a threshold or the quorum; strategy
research; Learning; risk settings; evaluation of the protected hold-out.

**The price of the decision.** Every recorded session counts as seen. It can never again serve as untouched data for an agent, a prompt
or a fusion rule, and it is no evidence for a strategy. The report gives no price level and no trading rule, but it does say whether calls
were right on average. Because it has no end, this holds for every session from the registration on, until the operator ends it.

**What it needs first:** the probability is asked only after an installation. Without it, protocol 5 answers the question about the calls alone.

**What approval does not change:** the historical protected data stay closed; `FORWARD_DATA_POLICY` stays `None`; the narrow
scope of AI Fusion 2.1 is unchanged; custody and budget of the hold-out stay open.

**To approve,** the operator states in writing: scope and protocol sha256
`621034c36f4491315a74ef4ca25c19256b49d74bb844832225e5fc0037de2cc4`.
