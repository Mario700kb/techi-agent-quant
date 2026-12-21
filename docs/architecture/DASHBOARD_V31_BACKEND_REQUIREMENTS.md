# Backend requirements for the complete Figma V3.1 (not implemented)

Every item is read-only data except B12. Until an item exists the dashboard shows a dash or an explained empty state, never an estimate.

| Id | Data | Used by |
|---|---|---|
| B1 | Disponueshmëria e burimeve për orë, 24 h (361, 870, Binance) | Overview |
| B1b | Veprimet e kryera të operatorit (7 ditë) dhe hapur/mbyllur në ditë | Operator Actions |
| B2 | Seria e moshës së çmimit të 361 (60 min) | System |
| B3 | Shpenzimi AI për ofrues në ditë; shpenzimi i kërkimit në muaj; shpenzim dhe versione në listën e fushatave | AI, Research |
| B4 | Refuzimet Scalping sipas orës UTC (5 ditë) dhe koha e fundit për arsye | Scalping › Analytics |
| B5 | Shpërndarja e vonesës së tick-eve dhe seritë p50/p95 (60 min) | Scalping, System |
| B6 | CPU dhe memoria e host-it (vlera dhe histori 6 h) | System |
| B7 | Gjendja e testit të rikthimit të backup-it | System |
| B8 | Native acceptance për version | Research, Overview |
| B9 | Imazhi i gateway-t dhe rregullimi i orës për terminal | System |
| B10 | Imazhet api / worker / sandbox në identitetin e release-it | System |
| B11 | Drawdown në %, sa porta kaluan (n/6), etiketa e skenarit për çdo provë, familja e fushatës | Strategies, Research |
| B12 | Rinisja e terminalit kryesor nga dashboard-i (veprim i ri, kërkon vendim të veçantë) | Settings |
| B13 | Numri dhe çelësi i protokollit që po punon, veç nga ai i ofruar | Scalping |

## Cost of existing reads (found with production data, 2026-12-21)

| Id | Finding | Needed |
|---|---|---|
| B14 | `GET /factory/manager` takes about 2 s and `GET /research/campaigns/{key}` 2 to 3 s of the API process; several at once took 5 to 21 s, filled the database pool and made the scheduled-analysis tick fail twice (19:00 and 19:02 UTC) | a cached or stored summary, and a limit on the server for how many of these run together. Until then the dashboard sends them one at a time and keeps them for ten minutes |
| B15 | `GET /research/learning` computes for 40 s and more (498 evidence records, 433 469 trades) | store its result when evidence is imported. Until then no page reads it by itself: the operator asks for it, and Version comparison uses the few versions that passed development |
| B16 | `GET /router` takes about 2.7 s (567 KB) and `GET /ea` about 0.9 s | a small status answer. Until then they are read every 5 minutes and every 30 s |

### Status of B14-B16 (2026-12-21, development; not deployed)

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

