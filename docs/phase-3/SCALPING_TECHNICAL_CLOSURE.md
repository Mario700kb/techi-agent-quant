# Scalping: technical closure (2026-12-31)

Decision [OD-67](DECISIONS.md#od-67), AQ #31. Three things: how experiment P6 ends and what P7 is, why the engine pauses on slow database commits, and the last correction of the gateway.
What may still be researched stands apart in [SF_RESEARCH_REORIENTATION.md](SF_RESEARCH_REORIENTATION.md).

| Part | State on 2026-12-31 |
|---|---|
| P6 | **Ended**: stopped by the operator on 2026-12-31 at 11:43 UTC, no position left open |
| P7 | **Running** since 2026-12-31 11:50 UTC, activated by the operator ([record](../evidence/deploy/SCALPING_P7_ACTIVATION_2026-12-31.json)): a technical experiment about the fill, never a candidate strategy |
| Pauses on `protect_commit` | Narrowed to the storage path below PostgreSQL; the host is the most likely place, not proven |
| "positions are still being closed" | A wrong text, not a fault. Corrected, waits for the next API release |
| Gateway | **Installed** on both terminals on 2026-12-31 at 11:47 and 11:48 UTC ([record](../evidence/deploy/GATEWAY_437a684d_2026-12-31.json)) |
| Real market state | Installed on 2026-12-31 with v03.46.0-rc1 ([OD-66](DECISIONS.md#od-66)) |

## 1. P6: the end of the experiment

P6 (`SQ-XAU-SCALP-PAPER-06`, sha256 `f5f5d38e…2c73`) ran from 2026-12-24 11:56 to 2026-12-31 11:43 UTC. The operator's audit and the studies on history show no advantage; new variants of breakout, pullback and reversion with other parameters are not proposed.

**What is kept.** Every position, event, day, quote used at a fill and protocol text is append-only and stays: nothing is deleted, recomputed or pooled with another protocol. Counts after the stop, no money figure:

| | |
|---|---:|
| Entries filled, all closed | 223 |
| Evidence reliable / inconclusive | 208 / 15 (6.7 %) |
| Filled at a quote from before the pass that decided | 67 (30 %) |
| Filled earlier than 0.25 s after the start of that pass | 172 (77 %) |
| Released before a fill | 8 (4 slow passes, 2 price ran away, 1 same price, 1 level lost) |
| Entries in a full session (28, 29, 30 December) | 58, 61, 64 |

**How it ended.** The operator pressed **Stop** on the Scalping page, not Emergency Stop. No position was open and none was closed or changed for it. The stop is final for this activation.

## 2. P7: what it is, and OD-57

[OD-57](DECISIONS.md#od-57) says: no new scalping study on completed M1 and M5 candles, no protocol 7. [OD-65](DECISIONS.md#od-65) later had a protocol 7 written, because 30 % of the P6 entries used a quote from before the decision. OD-67 settles how the two are read together:

* **OD-57 stays.** Its words are "no protocol 7", written when a protocol 7 would have been a new trading idea. That is the reading adopted with OD-67. This P7 has the signals, exits, sizes and limits of P6; the one difference is that an entry fills only at a tick made and received at least 0.25 s after the stored decision.
* **P7 is a technical experiment about the quality of the fill.** Its profit or loss is no evidence for or against an edge, is never pooled with P6, opens no closed family and never leads to a promotion.

**The plan is written before the start:** [PLAN.json](../evidence/scalping-p7/PLAN.json), sha256 `76f24d776a17453940f995962c2b1cd5cfb633442adc0119e94eb017a0330a77`. It is committed before the activation. The operator gives this sha256 as the data-use reference, so the criteria belong to the experiment and cannot be changed after a result. The page checks only the length of that field; the stored reference is compared right after the activation.

**Before the activation:** P6 is stopped and holds no position; the gateway of section 4 is installed and accepted, or the operator leaves it out (changing it in the middle would give one experiment two data chains); the configuration is the one of P6 (sha256 `5f1f594c…06b2`), so that the fill stays the only difference; password and code.

**End:** the close of the first session at which 10 sessions **and** 300 closed entries are reached, otherwise the close of session 20 or 45 calendar days after the activation, whichever comes first. A session counts when the experiment was active before its first entry hour and not stopped or halted before the end of its last one; restarts and lost streams in between are reported. The operator stops it then; no code does (the engine itself ends only after 60 trading days). It is judged on the entries up to that close, also when the stop comes later. At the rate of P6, 300 entries need 5 to 6 sessions, so the 10 sessions decide.

**FAIL is judged first** and stays, whatever is stopped, installed or changed afterwards.

| Verdict | When |
|---|---|
| FAIL | One entry with a quote that the broker made earlier than 0.25 s after the stored decision, or one halt because the stored state contradicts itself (the plan lists the six reasons). The engine refuses the first case itself: finding one means a defect |
| PASS | No such case, both minima reached, and at most 10 % of the entries inconclusive (P6: 6.7 %), counted against reliable and inconclusive ones |
| INCONCLUSIVE | Everything else: an earlier stop, a halt for another reason (failed passes, the virtual account used up), or a change of engine, configuration or gateway. The plan names the files that count as the engine; any other release and every restart is no change |

**Reported without a limit:** the time from the stored decision to the quote that filled (median, 95th percentile); the price from the signal's quote to the fill, in basis points and as a share of the risk, with a session as one draw; entries released or refused after the decision, by reason, slow passes apart.
The figures are in the stored positions and events; one read-only query is needed at the end, no change of the engine. There is one run and no second one for a better number.

**What it cannot say:** real slippage, order time, rejections and partial fills, because no order of ours is ever sent and the 0.25 s are an assumption. The arrival time of the quote that filled is not stored: the engine checks it, the record cannot.

**Activated** by the operator on 2026-12-31 at 11:50 UTC with the protocol and the configuration of the plan. The stored reference is not the plan's sha256 but a free text; that the plan is older is shown by its commit ([record](../evidence/deploy/SCALPING_P7_ACTIVATION_2026-12-31.json)). The first session that can count is that of 2027-01-04.

**Recommendation before the activation:** P7 is worth its time only as the acceptance test of the finished engine. Without a candidate strategy nobody needs its cost figure yet, so leaving Scalping stopped after P6 is an equally sound choice.

## 3. Why `protect_commit` is slow

A pass of the engine that takes longer than 1.5 s stops new entries for 60 s (`overload`). Read-only audit of the PostgreSQL log from 2026-12-09 to 2026-12-31 10:28 UTC, the system statistics and a sampler that looks at the disk ten times a second.

**Finding: the commit waits for one small write that does not finish in time, below PostgreSQL and below the volume layer.** Caught live on 2026-12-31:

| UTC | What was seen |
|---|---|
| 10:28:00.8 to 10:28:02.7 | One single 8 kB write in flight on the database volume, nothing else on the disk; the sampler itself woke up on time, so the VM was not paused |
| the same moment | PostgreSQL logged two `COMMIT` of 1,991 ms and 1,889 ms |
| 10:29:10 and 10:37:08 | The same picture for 0.5 s and 0.4 s |
| 10:51 to 11:10, five times | 0.3 to 0.7 s, with a finer sampler: write time of the disk 352 to 827 ms, equal to that of the database volume within 1 ms. Flushes: 0 to 15 ms together in four of the five, one flush of 801 ms in the fifth |

In the five stalls with the finer sampler the wait counts as write time of the disk's device and equals that of the database volume. So it was not the volume layer and not the kernel's write-back throttling. The cache flush alone does not explain it: in four of the five the flushes were fast, in one a flush waited as well.
In every stall the disk's own counter showed no write in flight at the moments looked at. It is therefore **open whether the write waited in the VM's own disk driver or on the host**. No stall above one second was caught by the finer sampler in its half hour.

| Suspect | Evidence | Verdict |
|---|---|---|
| Size of the problem | 3,962 separate stalls above 1 s in 22 days; median 2.0 s, 90th percentile 4.4 s, longest 19.2 s. They take 0.94 % of the time | |
| Checkpoints | 6,211 of them; 112 stalls within 5 s of the end of one, 132 expected by chance | **Not the cause** |
| WAL settings | `fdatasync`, 4.5 flushes a second, WAL buffers never full | **Not the cause** |
| Database locks | 46 waits in 22 days, none after 25 December, no deadlock | **Not the cause** |
| Processor of the VM | 88 to 90 % idle; no late wake-up of the sampler during a stall | **Not the cause** |
| Backups | Since 28 December five times more stalls while one runs, but only 21 of 1,095 | Adds 2 % |
| Our own load | About 12 writes a second, 60 kB/s. In quiet periods still 11 stalls an hour, in busy ones 20 | Adds to it, does not explain it |
| Waiting time of the disk | Moves with the stalls (rank correlation 0.82) | **Where the time goes** |
| Host: shared storage, cache of the controller, other VMs | A normal flush needs 4 to 7 ms, slow for an SSD behind a protected write cache. More stalls at 10 to 11 and 20 to 23 UTC, fewest at 3 to 7 | **Most likely, not proven; not visible from inside the VM** |

**What it does to Scalping.** Most of the 21 recorded pauses had 0.02 to 0.07 s of own work and spent the rest in a commit. Ticks are kept and applied in order, so no exit price changes; an exit is stored later, and entries pause. The pauses cover at most about 12 % of the time (upper estimate).

**"positions are still being closed" is something else.** It is the note of an activation gate for the *next* protocol. It was red whenever the running P6 held any position, although nothing was being closed. The gate itself is right and unchanged; its text now names the three cases: the running experiment holds a position, a stopped run still has one, or an emergency stop is closing them.

**Next evidence, on the host (operator, read only):**

1. Is the write cache of the storage controller on, and is its battery or capacitor healthy?
2. The write latency of each virtual disk for one hour, best 20:00 to 21:00 UTC, next to the exact times of the stalls.
3. Do the other VMs have old snapshots, or backups and virus scans at 10 to 11 and 20 to 23 UTC?

If the host shows nothing at the second of a stall, the VM's own disk driver is the place; a trace of single requests in the VM (issue to completion) would then show it.

**Not proposed:** a new disk before this evidence, `synchronous_commit = off`, `fsync = off`, or a longer limit than 1.5 s. Each of the last three would hide the problem by weakening a protection.
**An option without weaker durability:** an idle pass of the engine writes a new version number each time (about 480,000 writes in 3.4 days). Not storing it when nothing changed would remove many flushes. It touches the engine's ledger, so it is a change of its own and is not built.

## 4. Gateway

The correction of [OD-65](DECISIONS.md#od-65): after a rewritten history, ticks of one millisecond keep the terminal's order, and a time limit no longer loses a cancellation.

| | |
|---|---|
| Image | `sha256:42b2e61f…0903`, commit `437a684d`, built on the running image. Three source files differ, no dependency |
| Before, and the way back | `sha256:0ce6eab5…253b` |
| Test of the image under Wine with a simulated terminal | passed. The real terminals are checked right after the installation, before and after compared |
| Vulnerabilities | 0 critical, 21 high (by vulnerability and package), exactly those of the running image |
| Installation script | The reviewed one with new names and window, for both terminals, and three corrections of the review. 38 checks on a simulated server, also a sick image, a dead terminal and open positions; 44 more for the procedure around it, which also catch ten deliberately wrong versions |
| Restart | One terminal at a time, a few minutes each; back to the old image by itself when the new one does not come up. "Healthy" means that the gateway answers; whether the terminal is logged in is the acceptance's question |
| Installed | 2026-12-31 with the market open, by the operator's own approval of that: `ea-scalping` 11:47, `primary` 11:48 UTC. One restart each; the ten checks of the acceptance passed on both. **Open:** the 15-minute check of the live ticks was cut off by a lost connection and is repeated after the market opens on 2027-01-03 |

It is refused while Scalping holds a virtual position priced by that terminal. An open Intraday PAPER trade is named, not refused: with the market closed it has no price anyway. Risk, strategies, accounts, passwords and locks do not change.
