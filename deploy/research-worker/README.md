# Production research worker (OD-09, installed 2026-12-04)

Runs queued research backtests on techi-bot, one at a time. A separate Compose project (`techi-research`):
starting, stopping or updating it never touches the main stack (api, postgres, proxy, mt5, NPM).

| Part | What it is |
|---|---|
| `compose.research-worker.yaml` | the control plane `research-worker`: image `TECHI_RESEARCH_WORKER_IMAGE` (Dockerfile target `worker`: PostgreSQL driver and the control-plane code below), `restart: unless-stopped`, user 10001, **no Docker socket, no docker group**, read-only root, all capabilities dropped, 0.5 CPU / 512 MiB / 128 pids, network `techi_backend` only, DB role `techi_app` from its secret file |
| `research_worker.py`, `limits.json`, `stage_inputs.py`, `merge_histdata.py` | baked into the worker image at `/opt/research-worker` (root-owned, read-only to uid 10001); NOT mounted from the host. The loop of `research_worker.py`: `jobs.lease` (concurrency 1) → `broker.execute` (staging) → request to the host launcher → `jobs.complete` / `jobs.fail` → seal + import the evidence into the API store |
| `../host/techi-research-launcher` (+ `.service`) | root systemd service, standard library only: validates each request (worker uid, strict keys, the ONE approved image of `/etc/techi/research-launcher.json`, the job's own real `in`/`out` directories under `/srv/techi/research-work`, exactly the four input files, an empty output) and runs ONE fixed `docker run`; never `--privileged`, a host network, a device, a capability or another mount; kills a run at the wall limit |
| sandbox (per job) | image `TECHI_RESEARCH_ENGINE_IMAGE` (no database driver): `--network none --read-only --cap-drop ALL --security-opt no-new-privileges --user 10001:10001`, no Docker socket, no credential, inputs read-only, one output dir; limits from the launcher config (2 CPU, 3 GiB, no swap, 64 pids, 900 s wall, 900 s CPU) |
| `stage_inputs.py` | fills `/srv/techi/research-store` from registered records only (strategy versions, class-D datasets with matching sha256, `techi-research-costs/2` per published cost profile and scenario); idempotent, never overwrites; writes `index.json` |
| `/etc/techi/research-worker.env` | the two image ids, the worker name, optionally `TECHI_WORKER_HOST_RESERVE_MB` (F23; 0..4096, default 512). No docker group id: the worker has no `group_add` and never needs one (F27, 2026-12-13; remove a leftover `*_GID` line if the host file still has one) |
| `healthcheck.py` | F23: baked into the worker image beside `research_worker.py`; the compose healthcheck (`python -I /opt/research-worker/healthcheck.py`) reads the worker's heartbeat file on its `/tmp` tmpfs and is unhealthy when it is older than `TECHI_WORKER_HEARTBEAT_MAX_AGE_SECONDS` (900), stopped, or after 30 failing loop passes in a row. Stuck jobs (oldest lease, expired leases) are in `GET /research/overview` → `worker_leases`. Healthy never means a backtest succeeded |

Host folders (owner 10001, 0750): `/srv/techi/research-store` (read-only in the worker), `/srv/techi/research-work`
(per-job staging, bound at the same path because the launcher validates and mounts the host paths),
`/srv/techi/research-launch/{requests,results}` (worker ↔ launcher),
`/srv/techi/research-outbox` (a bundle stays here only if its import was refused). Evidence lands in the API's
existing store (`research-evidence` subpath of the `techi_api_state` volume).

## How the worker code is deployed (P0-01)

The control-plane code is deployed **only by a new worker image**. Never copy files to the host, never bind-mount
this directory into the container (a host copy once drifted from the shipped image, so a release did not take
effect). The image carries the label `org.techi.worker-code.sha256` = sha256 of `research_worker.py`; the build
fails if the build arg does not match the copied file.

```sh
# build (operator-approved release build; the sandbox image is NOT rebuilt and its pinned ID does not change)
docker buildx build -f docker/research-engine/Dockerfile --target worker \
  --build-arg UV_EXTRAS="--extra postgres" --build-arg MAQ_BUILD_COMMIT=<commit> \
  --build-arg TECHI_WORKER_CODE_SHA256=$(sha256sum deploy/research-worker/research_worker.py | cut -d' ' -f1) \
  -t techi-research-worker:<label> .
```

Deploy order (each step needs the operator's written approval):

1. Build the worker image and load it on the host (`docker load`); note its ID.
2. Keep a copy of the CURRENT compose file and worker env file (rollback needs them).
3. Install the new `compose.research-worker.yaml` (no bind-mount) and set `TECHI_RESEARCH_WORKER_IMAGE` in the worker
   env file to the new ID. Never install the new compose before the image is loaded.
4. `$P up -d` (see Operate).
5. `techi-deploy verify-worker` (read-only; exit 1 on a mount at /opt/research-worker or a code hash different from
   the image label). Repeat after every worker start.
6. Tag the images (`deploy/runbooks/image-tags.md`) so a prune cannot delete them.

**Rollback:** an image built before P0-01 (for example the v03.12.3-rc1 worker and every earlier one) has no
`/opt/research-worker`, so the new compose cannot start it. Rolling back to such an image requires restoring the
PREVIOUS compose file (the copy from step 2, with the bind-mount) together with the previous env file; after that the
worker runs the host file again and `verify-worker` fails by design (no mount allowed, no label). Rolling back to a
worker image built by this change needs only the previous env file.

**Host health report:** the `sandbox_image` check is a new name in the host report. Deploy the API image that knows it
before, or together with, the new `techi-healthcheck`; an API that does not know the name rejects the whole report
and the dashboard Host Health panel stays empty.

## Operate

```sh
P="docker compose -p techi-research --env-file /etc/techi/research-worker.env -f /opt/techi/compose.research-worker.yaml"
sudo $P ps            # status
sudo $P logs -f       # leased / succeeded / failed / evidence lines
sudo $P restart       # or: stop / up -d
```

After registering a new strategy version, dataset or cost profile, stage it (same image, store writable):

```sh
. /etc/techi/research-worker.env
sudo docker run --rm --user 10001:10001 --network techi_backend --read-only --cap-drop ALL \
  --security-opt no-new-privileges --memory 1g --cpus 1 --tmpfs /tmp:size=64m --entrypoint python -e PYTHONPATH=/app \
  -e TECHI_WORKER_DATABASE_URL=postgresql+psycopg://techi_app@postgres:5432/techi \
  -e TECHI_WORKER_DB_PASSWORD_FILE=/run/secrets/db -v /etc/techi/secrets/techi_db_app_password:/run/secrets/db:ro \
  -v /srv/techi/research-store:/store \
  -v /srv/techi/research-acquisition:/acq:ro "$TECHI_RESEARCH_WORKER_IMAGE" \
  /opt/research-worker/stage_inputs.py --store /store --acquisition /acq
```

### Concurrency and limits without a release (2026-12-21)

Everything below is configuration of the installed image and launcher; no rebuild. Defaults keep one job at a time.

1. Launcher (`/etc/techi/research-launcher.json`, root-owned): add `"parallel": <1..10>` (requests run at once) and
   `"cpu_shares": <2..1024>` (sandbox CPU weight; trading, API and database containers keep Docker's default 1024, so
   e.g. 128 gives them priority under contention). `parallel > 1` is refused without `cpu_shares`. **`parallel` must be
   >= `TECHI_WORKER_CONCURRENCY` + 1**: a confirmatory look sends its own request (the worker cannot read this file).
   Check, then restart the host service:
   `sudo /opt/techi/deploy/host/techi-research-launcher check && sudo systemctl restart techi-research-launcher`.
   Restart it only when no job runs (drain the worker first). A claimed request, or one still in place whose container
   exists, is killed and answered `refused: interrupted`; one whose result exists is dropped. With `parallel` 1 a sandbox
   that ended while the launcher was down leaves no trace: its request is refused (`output_not_empty`). One `serve` runs
   at a time (a lock in systemd's RuntimeDirectory; do not start a second one by hand).
2. Worker (`/etc/techi/research-worker.env`): `TECHI_WORKER_CONCURRENCY=<1..10>` (job slots),
   `TECHI_WORKER_BACKTEST_MEMORY_MB=<256..limits memory>` (a backtest sandbox's lower memory limit, reserved for the
   job's whole run by admission), `TECHI_WORKER_HOST_RESERVE_MB` (memory kept free for the trading stack),
   `TECHI_WORKER_MAX_CPU_SOME_AVG10` (CPU pressure bound, default 20), `TECHI_WORKER_MEM_LIMIT` (the worker container
   itself, default 512m) and `TECHI_WORKER_STOP_GRACE_PERIOD=20m` (wall 900 s + launch margin 120 s + staging +
   import). Then `sudo $P up -d` (recreates the worker only). An invalid value stops the worker at start with its reason.
3. **With more than one slot, every stop or recreate must drain first**: set the 20m grace above, or
   `sudo docker stop --time 1500 techi-research-research-worker-1` before `up -d`. A shorter stop kills the worker while
   jobs run: their leases expire after 30 minutes and the jobs run again (attempt 2); results are never doubled, but
   time is lost.
4. Raise in steps (1 -> 5 -> 10) and watch `docker stats`, `/proc/pressure/cpu`, `free -m`, the tick latency and the
   API latency. Admission lowers the running count by itself: one job per pass, each running job keeps its full memory
   need reserved, and a new job needs MemAvailable + the sandboxes' measured use - all reservations >= its need + the
   reserve, with CPU pressure under the bound. Campaign, confirmatory and factor-study ticks run only while no job runs.

## Behaviour to know

- **Recovery:** the container restarts by itself after a crash. A job that was running when the worker died keeps its
  lease for 30 minutes, then the worker leases it again (attempt 2).
- **N_raw:** evidence of a non-synthetic dataset is an accepted research trial and counts in N_raw (OD-17). A
  dataset whose header says `source=synthetic` is imported as synthetic: never learning-eligible, never counted.
- **Firewall:** `jobs.submit` refuses U, V and H windows for development; the runner re-checks the hold-out, the span
  register, warm-up and derived data inside the sandbox. The store holds class-D datasets only.
- **Cost profiles:** a modeled Standard profile declares its zero separate commission (`zero_reason`
  `standard_account_cost_in_spread`, its cost is the spread markup); any other zero commission stays refused.
- **Dashboard:** the api mounts this store read-only (`compose.onprem.research-store.yaml`) and Research > Backtest jobs
  offers strategies, datasets and cost documents by name, with the dataset range and the warm-up need.

## Automated campaigns (2026-12-04)

The worker also advances every running campaign (`maq_api.research.campaigns`, `techi-research-campaign/1`) while the
queue is idle (every 30 s), and replays exploratory PAPER enrollments (no-op while `EXPLORATORY_PAPER_RELEASED` is
False). Campaign progress is derived from `research_jobs` and the sealed evidence, so a restart resumes exactly; the
orchestrator writes a registered version's own spec into `/srv/techi/research-store/strategies` (the only writable
part of the store) and registers every evidence record in the campaign's experiment (gating, `stress_scenario`,
robustness `correlated`). G2 is computed inside each sandbox run (`techi-random-benchmark/1`, seeds 0..199) and sealed
in the evidence (`benchmark`).

Robustness dataset (HistData D 2018-01..2021-11, merged from the 47 registered partitions; register it like any other
dataset, then stage it):

```sh
. /etc/techi/research-worker.env
sudo docker run --rm --user 10001:10001 --read-only --network none --cap-drop ALL --entrypoint python \
  -v /srv/techi/research-store:/store:ro \
  -v /srv/techi/research-datasets:/out "$TECHI_RESEARCH_WORKER_IMAGE" /opt/research-worker/merge_histdata.py \
  --index /store/index.json --datasets /store/datasets --first 2018-01 --last 2021-11 \
  --out /out/XAUUSD_M1_HISTDATA_D_2018-01_2021-11.csv
# then: maq-api research-data register (dry run, then --execute --operator <you>) and stage_inputs.py --extra
```

Exploratory PAPER needs closed MT5 candles: `MAQ_API_MT5_CANDLE_RECORDING=1` in the api (off by default) and a
reviewed release of `EXPLORATORY_PAPER_RELEASED`.
