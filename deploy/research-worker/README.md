# Production research worker (OD-09, installed 2026-12-04)

Runs queued research backtests on techi-bot, one at a time. A separate Compose project (`techi-research`):
starting, stopping or updating it never touches the main stack (api, postgres, proxy, mt5, NPM).

| Part | What it is |
|---|---|
| `compose.research-worker.yaml` | the control plane `research-worker`: image `TECHI_RESEARCH_WORKER_IMAGE` (research-engine build with `UV_EXTRAS=--extra postgres`), `restart: unless-stopped`, user 10001, **no Docker socket, no docker group**, read-only root, all capabilities dropped, 0.5 CPU / 512 MiB / 128 pids, network `techi_backend` only, DB role `techi_app` from its secret file |
| `research_worker.py` | the loop: `jobs.lease` (concurrency 1) → `broker.execute` (staging) → request to the host launcher → `jobs.complete` / `jobs.fail` → seal + import the evidence into the API store |
| `../host/techi-research-launcher` (+ `.service`) | root systemd service, standard library only: validates each request (worker uid, strict keys, the ONE approved image of `/etc/techi/research-launcher.json`, the job's own real `in`/`out` directories under `/srv/techi/research-work`, exactly the four input files, an empty output) and runs ONE fixed `docker run`; never `--privileged`, a host network, a device, a capability or another mount; kills a run at the wall limit |
| sandbox (per job) | image `TECHI_RESEARCH_ENGINE_IMAGE` (no database driver): `--network none --read-only --cap-drop ALL --security-opt no-new-privileges --user 10001:10001`, no Docker socket, no credential, inputs read-only, one output dir; limits from the launcher config (2 CPU, 3 GiB, no swap, 64 pids, 900 s wall, 900 s CPU) |
| `stage_inputs.py` | fills `/srv/techi/research-store` from registered records only (strategy versions, class-D datasets with matching sha256, `techi-research-costs/2` per published cost profile and scenario); idempotent, never overwrites; writes `index.json` |
| `/etc/techi/research-worker.env` | the two image ids, the docker group id, the worker name |

Host folders (owner 10001, 0750): `/srv/techi/research-store` (read-only in the worker), `/srv/techi/research-work`
(per-job staging, bound at the same path because the launcher validates and mounts the host paths),
`/srv/techi/research-launch/{requests,results}` (worker ↔ launcher),
`/srv/techi/research-outbox` (a bundle stays here only if its import was refused). Evidence lands in the API's
existing store (`research-evidence` subpath of the `techi_api_state` volume).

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
  -v /opt/techi/deploy/research-worker:/opt/research-worker:ro -v /srv/techi/research-store:/store \
  -v /srv/techi/research-acquisition:/acq:ro "$TECHI_RESEARCH_WORKER_IMAGE" \
  /opt/research-worker/stage_inputs.py --store /store --acquisition /acq
```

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
  -v /opt/techi/deploy/research-worker:/opt/research-worker:ro -v /srv/techi/research-store:/store:ro \
  -v /srv/techi/research-datasets:/out "$TECHI_RESEARCH_WORKER_IMAGE" /opt/research-worker/merge_histdata.py \
  --index /store/index.json --datasets /store/datasets --first 2018-01 --last 2021-11 \
  --out /out/XAUUSD_M1_HISTDATA_D_2018-01_2021-11.csv
# then: maq-api research-data register (dry run, then --execute --operator <you>) and stage_inputs.py --extra
```

Exploratory PAPER needs closed MT5 candles: `MAQ_API_MT5_CANDLE_RECORDING=1` in the api (off by default) and a
reviewed release of `EXPLORATORY_PAPER_RELEASED`.
