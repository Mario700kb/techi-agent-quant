# Runbook: one memory budget for the production VM (P1-09)

**State (2026-12-09): changed in Git, NOT deployed.** Roadmap P1-09: MT5 1.5 GiB each (2 GiB chosen after the
measurement, section 3 item 2), sandbox 2 GiB with one job at a time, OOM priority for postgres and MT5, measure the peak of one full backtest. Acceptance: the sum of the limits is about
8 GiB with priorities, and no OOM kill with both MT5 terminals and a sandbox running. Tests:
`tests/test_compose_memory_budget.py`, `tests/test_compose_mt5_ea_terminal.py`,
`packages/maq-api/tests/test_research_launcher.py`.

## 1. Inventory (production read-only measurement 2026-12-09, idle market monitoring, no backtest running)

VM: 7422 MiB RAM, 8 vCPU; 1917 MiB used, 5504 MiB available; no OOM kill in the kernel log of the last 14 days.
(Restricted evidence; host names and addresses are not recorded in Git.)

| Service | Defined in | Limit before (mem / mem+swap / oom_score_adj) | Used | Limit in Git now |
|---|---|---|---|---|
| postgres | compose.yaml + compose.onprem.yaml | 1024 MiB / 2 GiB (implicit) / 0 | 313 MiB | 1024 MiB / unchanged / **-500** |
| api | compose.yaml | 1536 MiB / 3 GiB (implicit) / 0 | 208 MiB | unchanged |
| proxy (edge) | compose.yaml + compose.onprem.edge.yaml | 128 MiB / 256 MiB / 0 | 37 MiB | unchanged |
| mt5 (primary terminal) | compose.onprem.mt5.yaml | 3072 / 3072 MiB / 300 | 226 MiB (peak 1362) | **2048 / 2048 MiB / -300** (`TECHI_MT5_MEM_LIMIT`) |
| mt5-ea (ea-scalping terminal) | compose.onprem.mt5-ea-terminal.yaml | 2560 / 2560 MiB / 400 | 290 MiB (peak 1398) | **2048 / 2048 MiB / -200** (`TECHI_MT5EA_MEM_LIMIT`) |
| research-worker | compose.research-worker.yaml | 512 / 512 MiB / 0 | 105 MiB | 512 / 512 MiB / **500** |
| research sandbox (per job, one at a time) | `/etc/techi/research-launcher.json` limits, cap in `deploy/host/techi-research-launcher` | 3072 / 3072 MiB / 0 | not measured | 3072 MiB until measured (target 2048) / **1000** (fixed in the launcher) |
| research-validator, research-acquire (operator one-offs) | compose.research-validator.yaml / -acquire.yaml | 2 GiB / 2 GiB / 0 | not running | unchanged / **800** |
| migrate, backup, restore, state-snapshot (one-shot) | compose.yaml + overlay | 512 / 256 / 256 / 256 MiB | exit after the job | 512 / **768 / 768 / 768 MiB** (2026-12-22: the state archive reached 294 MB and its job was killed at 256; their tmpfs output counts against the limit) |

Before P1-09 the terminals had a POSITIVE oom_score_adj (300 / 400): under host memory pressure the kernel would have
ended a terminal first, the opposite of the roadmap. Note: `oom_score_adj` only orders victims of a host-wide OOM; a
container that reaches its own `mem_limit` is limited inside its own cgroup whatever the value.

## 2. Sum of the limits (resident services; one-shot jobs excluded)

| | Before | After (Git) | After the sandbox measurement |
|---|---|---|---|
| Resident (postgres, api, proxy, 2 x MT5, worker) | 8832 MiB (8.63 GiB) | **7296 MiB (7.13 GiB)** | 7296 MiB |
| + one research sandbox | 11904 MiB (11.63 GiB) | **10368 MiB (10.13 GiB)** (sandbox 3072) | **9344 MiB (9.13 GiB)** (sandbox 2048) |

The VM has 7422 MiB of RAM plus a 4 GiB swap file. The sum of the limits exceeds physical RAM by 1922 MiB with a
2048 MiB sandbox (9344 - 7422) and by 2946 MiB with today's 3072 MiB sandbox (10368 - 7422). Without the sandbox the
resident limits (7296 MiB) fit in RAM. The limits are ceilings, not reservations (the measured peaks add up to 4070 MiB); the over-commit is accepted with priorities:
order of victims sandbox (1000) > one-offs (800) > worker (500) > api, proxy (0) > ea-scalping (-200) > primary
MT5 (-300) > postgres (-500).

**Measured 2026-12-09 (read only, cgroup v2, containers up 4 days):** memory.peak mt5 1362 MiB, mt5-ea 1398 MiB,
postgres 595 MiB, api 527 MiB, proxy 70 MiB, worker 118 MiB; oom_kill 0 everywhere; swap 4 GiB file (694 MiB used);
VM 7422 MiB. The MT5 peaks are above the 1200 MiB threshold of item 2 below, so the terminals get 2048 MiB (not the
roadmap's 1.5 GiB). The roadmap's "sum about 8 G" is therefore not reached safely (9344 MiB with a 2048 MiB sandbox);
the OOM priorities protect postgres and the terminals. `compose.onprem.mt5-ea-terminal.yaml` IS part of the running
stack (compose config_files label of techi-mt5-ea-1).

## 3. Numbers to confirm (assumptions)

1. **Sandbox peak of one full backtest: not measured.** The sandbox stays at 3072 MiB in the launcher config until the
   measurement in section 4 shows a peak at or below about 1640 MiB (2048 MiB with 25 % headroom). Then the operator
   sets `limits.memory_mb` to 2048 in `/etc/techi/research-launcher.json` (no image change; the cap 3072 stays).
2. **MT5 (decided from the measurement):** the rule was "a `memory.peak` above about 1200 MiB rules out 1.5 GiB".
   The peaks are 1362 MiB (mt5) and 1398 MiB (mt5-ea) over 4 days, so 1536 MiB is too tight and **2048 MiB is
   chosen**: about 650 MiB (32 % of the limit) above the higher peak (`memory.peak` includes reclaimable page cache, so the real
   working set is lower). Worst case: the peak plus a completely full 512 MiB `/tmp` tmpfs (charged to the same
   limit) is about 1910 MiB, still below 2048 MiB. After the change watch `memory.events` (`max` and `oom_kill`) of
   both terminals (section 4a); if `oom_kill` grows or `max` keeps rising, set the rollback variable
   (`TECHI_MT5_MEM_LIMIT=3072m` / `TECHI_MT5EA_MEM_LIMIT=2560m`) and recreate. The one-shot installers `mt5-install`
   / `mt5-ea-install` inherit the same 2048 MiB limit; their peak is not measured (the same variables cover them).
3. postgres (peak 595 MiB) keeps 1024 MiB (`shared_buffers` 256 MB, 30 connections) and its implicit 2 GiB mem+swap;
   api (peak 527 MiB) keeps 1536 MiB. Swap: a 4 GiB file (694 MiB used).
4. Confirmed: `compose.onprem.mt5-ea-terminal.yaml` is part of the running stack (config_files label of the
   ea-scalping container), although the Git example `deploy/config/compose-stack.env.example` does not list it.

## 4. Measurement procedure (read-only; the backtest itself is started by the operator)

```bash
cg() { d=/sys/fs/cgroup/system.slice/docker-$1.scope; [ -d "$d" ] || d=/sys/fs/cgroup/docker/$1; echo "$d"; }
```

**4a. High-water marks since container start** (cgroup v2, kernel 5.19 or newer):

```bash
for id in $(docker ps -q --no-trunc); do d=$(cg "$id")
  printf '%s peak=%s MiB oom_kill=%s\n' "$(docker inspect -f '{{.Name}}' "$id")" \
    "$(( $(cat "$d/memory.peak") / 1048576 ))" "$(awk '/^oom_kill /{print $2}' "$d/memory.events")"
done
```

**4b. One full backtest** (operator starts the campaign or the next queued job from the dashboard; choose the longest
window on the largest registered dataset, which is the worst case). In a second terminal, while the job runs:

```bash
while :; do for id in $(docker ps -q --no-trunc --filter name=techi-research-); do
    echo "$(date -u +%FT%TZ) ${id:0:12} $(( $(cat "$(cg "$id")/memory.peak") / 1048576 )) MiB"; done
  sleep 2; done | tee "$HOME/sandbox-peak-$(date -u +%Y%m%d).log"
```

`memory.peak` only grows, so the last line per container is its peak (the `--rm` container disappears at the end).
Take the maximum over all jobs of the campaign. Afterwards: `journalctl -k --since -2h | grep -i -E 'oom|killed process'`
must be empty, and no job result may show return code 137. Record the numbers (time stamped) in the restricted evidence.

Decision: sandbox limit = 2048 MiB if peak x 1.25 <= 2048, else the peak x 1.25 rounded up to 256 MiB (at most 3072).

## 5. Production execution plan (each step needs the operator's written approval)

**Window:** recreating `mt5` / `mt5-ea` restarts the Wine terminals (market data pause, terminal login again), so use
a maintenance window, preferably the XAUUSD weekend closure. Recreating postgres restarts the database (the api's
requests fail with `database_busy` for well under a minute and its pool reconnects). `docker update` cannot change
`oom_score_adj`, so every priority change needs a recreate.

**Pre-checks:** the nightly backup is verified (`techi-backupctl status`); section 4a recorded; no research job running
(`docker ps --filter name=techi-research-` empty, worker log idle); save the current limits for the rollback record:
`docker inspect -f '{{.Name}} {{.HostConfig.Memory}} {{.HostConfig.MemorySwap}} {{.HostConfig.OomScoreAdj}}' $(docker ps -q)`;
copy every file below to `<file>.pre-p109` in `/opt/techi`.

**Install** the release commit's `compose.onprem.yaml`, `compose.onprem.mt5.yaml`, `compose.onprem.mt5-ea-terminal.yaml`,
`compose.research-worker.yaml`, `compose.research-validator.yaml`, `compose.research-acquire.yaml` and
`deploy/host/techi-research-launcher` (sha256 checked against the manifest). Render before and after with the stack
command from `/etc/techi/compose-stack.env` plus `config`; the diff may contain only `mem_limit`, `memswap_limit` and
`oom_score_adj` lines.

**Order** (`$STACK` = the full main-stack compose command of `compose-stack.env.example`):

1. Launcher (no container): `sudo systemctl restart techi-research-launcher`; `techi-research-launcher check` prints
   `--oom-score-adj 1000`; the sandbox memory stays 3072 MiB until section 4b.
2. Worker: `docker compose -p techi-research --env-file /etc/techi/research-worker.env -f /opt/techi/compose.research-worker.yaml up -d research-worker`
   (a leased job is leased again after 30 minutes; do it between jobs).
3. postgres: `$STACK up -d --no-deps postgres`; wait until healthy; `techi-dbroles check-api`.
4. Primary terminal: `$STACK up -d --no-deps mt5`; then ea-scalping: `$STACK up -d --no-deps mt5-ea` (its overlay is in the running stack,
   section 3 item 4). Both must come back verified on the Terminals page (connect again from
   the dashboard if a terminal asks for it).

**Post-checks:** the `docker inspect` line above shows `2147483648 2147483648` (memory and memory+swap, 2 GiB) for both
terminals, oom_score_adj -500 (postgres) / -300 (mt5) / -200 (mt5-ea) / 500 (research-worker), unchanged 1073741824
(postgres) and 1610612736 (api) memory;
`techi-healthcheck` all ok (`gateway_data` fresh again within 5 minutes); `free -m`; 5-minute observation; no OOM in
`journalctl -k`. Then run section 4b once (the operator's campaign) and apply the sandbox decision.

**Rollback:** memory only: set `TECHI_MT5_MEM_LIMIT=3072m` and `TECHI_MT5EA_MEM_LIMIT=2560m` in the env file and repeat
step 4. Everything: restore the `*.pre-p109` files (compose files and the launcher), `systemctl restart
techi-research-launcher`, and repeat steps 2 to 4 for the services that were changed.

## 6. Execution record (2026-12-09)

Applied: launcher (sandbox `--oom-score-adj 1000`, memory 3072 MiB), worker (oom 500), postgres (oom -500, 12 s restart),
primary terminal (2 GiB, oom -300). Observed on the primary restart: the terminal boots on its host bootstrap account and
the api reconciler logs it back into the active DEMO account automatically (about 90 s); wait for that before checking
identity. **Not applied: ea-scalping (mt5-ea).** Its account is connected from the dashboard only (no host bootstrap
login), so a recreate needs the operator present to reconnect it (Terminals > ea-scalping, reauth) and is subject to the
isolation decision for that session; until then it keeps 2.5 GiB / oom 400 and picks up 2 GiB / -200 at its next
recreate. Evidence: docs/evidence/ops/STABILIZATION_C2_C6_20261209.json.
