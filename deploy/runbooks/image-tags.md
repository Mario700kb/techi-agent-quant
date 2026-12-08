# Image tags for deployed and rollback images (P0-02)

Status: **operator-executed; requires written approval** for the exact commands below. Agents prepare, never run
them on the production VM.

## Why

The sandbox image, the worker image and the rollback images are untagged (`<none>`). A `docker image prune` deletes
untagged images, and the launcher config pins the sandbox by image ID: a missing sandbox image stops every research
job. `techi-healthcheck` raises a critical `sandbox_image` check when the pinned image is absent.

## Rules

1. **Never run `docker image prune` (or `docker system prune`) without an explicit ID list** approved in writing.
   Remove an image only by `docker rmi <id>` for an ID named in the approval.
2. Retention: keep the **current** release images and the **previous (N-1)** release images tagged. Older images are
   removed only on written approval, by ID.
3. Tagging adds a name to an existing image; it changes no container, no config and no image ID.

## Commands (release v03.12.3-rc1; run on the production VM after approval)

Full IDs are taken from the recorded release evidence (`docs/evidence/deploy/V03123_RC1_DEPLOYMENT.json`,
`docs/evidence/deploy/V03120_RC1_DEPLOYMENT.json`). Confirm each against `docker image ls --no-trunc` before tagging.

Deployed images (v03.12.3-rc1):

```sh
docker tag sha256:b3bfaf8e05bd4adaf3d13330808d166967199120d3d5fde500b0cf43f8340040 techi-api:v03.12.3-rc1
docker tag sha256:b9045c83764b19dcf7e80db34711f34e92b27169add3e059f895ba89d46c744d techi-research-worker:v03.12.3-rc1
# the sandbox pinned in the launcher config (engine unchanged since v03.12.1-rc1)
docker tag sha256:9694c83db0d8551ac6198702aa365f774592c0ccb249bc836233a28de4605f43 techi-research-engine:v03.12.3-rc1-sandbox
```

Rollback images (N-1):

```sh
docker tag sha256:e4b779cacdeac43336915dba4088f82867ee41fe639acab0179eba46075d89fd techi-api:rollback-pre-v03.12.3-rc1
docker tag sha256:5e731db50d7bba4021e48992235edb9ee24e8bf56d02acb0e8c0fdd1f31c7f6b techi-research-engine:rollback-pre-v03.12.3-rc1-sandbox
# worker: the evidence names "b5e39250" for the pre-v03.12.3 worker but records no full ID: get it from the
# env file .pre-v03123-rc1 / `docker image ls --no-trunc`, then:  docker tag <full id> techi-research-worker:rollback-pre-v03.12.3-rc1
# (the older worker 2b7d5e08, full ID sha256:2b7d5e08fe0a1722c02c5560e26d313ff5612dca0d0dc2fbdd2118a17ee197a6, is
#  recorded in V03120_RC1_DEPLOYMENT.json; tag it the same way only if the operator wants it kept)
```

A pre-P0-01 worker image needs the previous compose file too (`deploy/research-worker/README.md`, Rollback).

If a command reports an unknown ID, stop and re-check it with `docker image ls --no-trunc`.

## Commands (release v03.12.7-rc1; state of the production VM read 2026-12-08, run after approval)

Already done (`docs/evidence/deploy/V03124_RC1_HOST_OPS.json`): the v03.12.3/v03.12.4 release tags and the
`rollback-pre-v03.12.3-rc1` api, worker and sandbox tags. The worker `v03.12.5-rc1`/`v03.12.7-rc1` and sandbox
`v03.12.5-rc1`/`v03.12.6-rc1` tags exist. Still without a release-name tag (verified by `docker image ls -a`):

| Image (ID, first 12) | Role | Tag to add |
|---|---|---|
| `8a4e5310b4df` | API running now (v03.12.7-rc1; only the commit tag `techi-api:2c1c5e9535cf` exists) | `techi-api:v03.12.7-rc1` |
| `c7b2ada11139` | API N-1 and rollback target of v03.12.7-rc1 (v03.12.5/6-rc1; only `techi-api:6e2180889531`) | `techi-api:v03.12.5-rc1` |
| `4cbb0e72d452` | sandbox pinned in the launcher config (unchanged in v03.12.7-rc1; only `...:v03.12.6-rc1-sandbox`) | `techi-research-engine:v03.12.7-rc1-sandbox` |
| `2b7d5e08fe0a` | worker v03.12.0-rc1 (rollback of V03122; **the only remaining image with no name at all**, `<none>:<none>`) | `techi-research-worker:v03.12.0-rc1` |

```sh
docker tag sha256:8a4e5310b4dfac2533a548093a9b8d98600af787a2aac5362b3e7eca5a9fd37c techi-api:v03.12.7-rc1
docker tag sha256:c7b2ada11139357c0256e053ad20c174128943b8bbf1e95cc494e47dbda9282b techi-api:v03.12.5-rc1
docker tag sha256:4cbb0e72d45268e25933f3ba7426d6e8b0cc3c525e0c419077ae27d078478c6b techi-research-engine:v03.12.7-rc1-sandbox
docker tag sha256:2b7d5e08fe0a1722c02c5560e26d313ff5612dca0d0dc2fbdd2118a17ee197a6 techi-research-worker:v03.12.0-rc1
docker image ls --no-trunc --format '{{.ID}} {{.Repository}}:{{.Tag}}' | grep -E '8a4e5310|c7b2ada1|4cbb0e72|2b7d5e08'
docker images -a -f dangling=true -q      # expect no output
```

The full IDs come from `V03127_RC1_DEPLOYMENT.json`, `V03125_RC1_DEPLOYMENT.json`, `V03126_RC1_DEPLOYMENT.json` and
`V03120_RC1_DEPLOYMENT.json`; the PostgreSQL image appears as `postgres:<none>` because it is pinned by digest (not an untagged
release image). Tagging is additive and has no rollback.

## Cleanup proposal (NOT executed; needs written approval naming the IDs)

Never `docker image prune`. Remove only by `docker rmi <id>` for an approved ID, never an image in use (`docker ps`: api
`8a4e5310`, worker `c7c04a17`, mt5 `b455c49a`, proxy `f48b9959`, PostgreSQL) or one the launcher config pins.

- **Keep**: current v03.12.7 (`8a4e5310`, `c7c04a17`, `4cbb0e72`), N-1 (`c7b2ada1`, `b3874198`, `65612411`), the
  v03.12.4 set that V03125 rolls back to (`d4ee6ac5`, `1cd301e0`, `9694c83d`), the `rollback-pre-v03.12.3-rc1` trio
  (`e4b779ca`, `b5e39250`, `5e731db5`), `b9045c83`/`b3bfaf8e` (v03.12.3), the MT5 images (`b455c49a`, and `33b6eb90`, the EA
  lab base), the backup, edge and PostgreSQL images.
- **Candidates for removal** (older than every rollback record, about 14 images, roughly 6 to 7 GB; layers are shared, so the
  freed space is NOT VERIFIED): `53624f2b`, `0a9ca6e8`, `be0cb415` (3548c79), `30fec9d8`, `1ad9b586`, `fcf89dd5` (e4c5cc1),
  `0c6d0a79`, `70121676` (730cff1), `b49e0d9a`, `ec12faf8` (7ed4696), `7a27f51b`, `6ec8b15d`, `78672d63` (25ce5b1), `3a9f31cb`,
  `6ed8b01b` (2bb2006), `b0a0c9e1` (1a593ec), `00b5b212` (api 5589af53, 488 MB). The V03120 rollback names `be0cb415`,
  `0a9ca6e8` and `53624f2b`: keep them if the operator still wants a rollback to v03.12.0.
- **Release archives in the operator's home on the VM** (about 800 MB): `release-v03124` (203 MB, api + worker, both tagged
  and recorded), `release-v03125` (300 MB, api + worker + sandbox), `release-v03126` (97 MB, the CURRENT pinned sandbox),
  `release-v03127` (203 MB, current api + worker). Proposal: keep v03125, v03126 and v03127 (they hold the only archives of
  N-1, the pinned sandbox and the current images), remove `release-v03124` and the loose probe scripts
  (`rc26*.py`, `gaps*.py`, `rc27*.py`) AFTER (1) each archive's sha256 equals the value in its deployment record and (2) the
  workstation (which built them) still has the same files. Check: `sha256sum -c SHA256SUMS` inside each directory.
  The disk is at 62 % with about 23 GB free, so this is housekeeping, not urgent. Never prune without the checksums matching.

## Verify

```sh
docker image ls --format '{{.Repository}}:{{.Tag}} {{.ID}}' | grep -E '^techi-(api|research-worker|research-engine):'
techi-healthcheck --skip backup   # the sandbox_image check must be ok
```

For later releases substitute the new label and IDs and keep exactly current + N-1 tagged. `techi-deploy apply`
writes `release-<label>.json` (API image ID, the previous API image ID, compose file hashes) into the ops state
directory. It records the API only; the worker and sandbox IDs come from the release evidence, the worker env file and
the launcher config.
