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

## Verify

```sh
docker image ls --format '{{.Repository}}:{{.Tag}} {{.ID}}' | grep -E '^techi-(api|research-worker|research-engine):'
techi-healthcheck --skip backup   # the sandbox_image check must be ok
```

For later releases substitute the new label and IDs and keep exactly current + N-1 tagged. `techi-deploy apply`
writes `release-<label>.json` (API image ID, the previous API image ID, compose file hashes) into the ops state
directory. It records the API only; the worker and sandbox IDs come from the release evidence, the worker env file and
the launcher config.
