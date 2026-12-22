# Backend requirements for the complete Figma V3.1

**Status (2026-12-22):** B14-B16 are deployed in v03.31.0-rc1 (2026-12-22,
[record](../evidence/deploy/V03310_RC1_DEPLOYMENT.json)). B1-B13 were not implemented when this list was written
(2026-12-21); their current state is not verified here.

Every item is read-only data except B12. Until an item exists the dashboard shows a dash or an explained empty state, never an estimate.

| Id | Data | Used by |
|---|---|---|
| B1 | Availability of the sources per hour, 24 h (361, 870, Binance) | Overview |
| B1b | The operator's completed actions (7 days) and opened / closed per day | Operator Actions |
| B2 | Series of the price age of 361 (60 min) | System |
| B3 | AI spend per provider per day; research spend per month; spend and versions in the campaign list | AI, Research |
| B4 | Scalping refusals by UTC hour (5 days) and the last time per reason | Scalping › Analytics |
| B5 | Distribution of the tick delay and the p50 / p95 series (60 min) | Scalping, System |
| B6 | CPU and memory of the host (value and 6 h history) | System |
| B7 | State of the backup restore test | System |
| B8 | Native acceptance per version | Research, Overview |
| B9 | Gateway image and clock correction per terminal | System |
| B10 | The api / worker / sandbox images in the release identity | System |
| B11 | Drawdown in %, how many gates passed (n/6), the scenario label of every test, the campaign family | Strategies, Research |
| B12 | Restart of the primary terminal from the dashboard (a new action; needs a separate decision) | Settings |
| B13 | Number and key of the protocol that is running, apart from the one offered | Scalping |

## Cost of existing reads (found with production data, 2026-12-21)

| Id | Finding | Needed |
|---|---|---|
| B14 | `GET /factory/manager` takes about 2 s and `GET /research/campaigns/{key}` 2 to 3 s of the API process; several at once took 5 to 21 s, filled the database pool and made the scheduled-analysis tick fail twice (19:00 and 19:02 UTC) | a cached or stored summary, and a limit on the server for how many of these run together. Until then the dashboard sends them one at a time and keeps them for ten minutes |
| B15 | `GET /research/learning` computes for 40 s and more (498 evidence records, 433 469 trades) | store its result when evidence is imported. Until then no page reads it by itself: the operator asks for it, and Version comparison uses the few versions that passed development |
| B16 | `GET /router` takes about 2.7 s (567 KB) and `GET /ea` about 0.9 s | a small status answer. Until then they are read every 5 minutes and every 30 s |

### B14-B16 (built 2026-12-21; deployed in v03.31.0-rc1 on 2026-12-22)

Built on `techi/development` as display views of `research/ledger_cache.py` (`View`): each of the five reads is computed
in one database snapshot, kept with the marks of every table it read, served again while they are unchanged and served
marked stale (one background refresh) after a change. At most two heavy computations run at once; the research record
and the campaign views share one of the two slots. A waiting request holds no database connection and is refused with
503 `display_busy` after its wait. The response header `X-Display-Cache` says `hit`, `stale`, `miss` or `off`. No
gate, decision, engine, assignment or start reads a view. After a successful write through the API a changed view
is computed for the next request instead of being served stale (the research record excepted: it is still served stale
while it is recomputed). B16 keeps the full router answer (the Assignment page lists
every version) instead of a smaller one.

LAB (PostgreSQL 18.7, synthetic data at production volume): the 19:00 UTC incident replayed with 16 reads at once took
59 s, filled the pool (15 of 15) and refused the scheduler's probe 33 times; with the views it took 17.9 s, peaked at 11
connections and refused nothing. A repeated read takes 3-50 ms instead of 0.4-16 s. Evidence:
`tasks/v31-backend-optimization-20261221` (outside Git).

