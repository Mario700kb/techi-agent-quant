# Runbook: delivery levels, QA evidence and one release from one commit (P1-05, P1-06, P1-14)

Status: tooling only (`tools/release/delivery.py`, `tools/release/release.py`; standard library only, nothing is
pushed). Builds run on the operator's workstation or CI, never on the 1 GB VM. Deploying a built release still needs
the operator's approval (AGENTS.md "Delivery workflow"). Written 2026-12-09.

## 1. QA levels and what triggers them (`delivery.py qa`)

```sh
python3 tools/release/delivery.py qa --from <deployed ref> --to WORKTREE --run [--full]
```

| Level | Trigger (highest level of any changed file wins) | What runs |
|---|---|---|
| FAST | frontend outside the security boundary; tests only | changed / related tests (`vitest related`, pytest files that name a changed module), `tsc --noEmit` |
| STANDARD | other backend, configuration, compose, host tooling, gateway / backup / edge / research-engine image inputs, migrations without a CRITICAL path | targeted tests; target at most 10 minutes |
| CRITICAL | a path in `CRITICAL` of `delivery.py`: authentication, authorization, sessions, CSRF, migrations, database roles, trading locks, risk, broker / execution, paid AI calls, dependency locks, `docker/api/Dockerfile`, research runner / broker | targeted tests plus the area suites (`AREA_SUITES`) |
| FULL | a scope, not a level: `uv.lock` / `pyproject.toml` change (automatic), `--full`, a failed targeted run, and before every release candidate that groups several changes | the whole Python suite (`packages/maq-api`, `tests`) and the whole web suite |

The printed JSON carries `qa_level` and `full_suite`. Docs, tests and dev changes never build or deploy.

## 2. Evidence cache key (`.qa-evidence/ledger.jsonl`)

A passing run is reused only when its key is identical. The key is the SHA-256 of:

- the command and the blob hash of every input: the changed files, the selected tests and the **whole tree** of every
  touched package / service / component (all files, not only `*.py`; caches, `node_modules` and `.venv` excluded);
- `uv.lock`, every `pyproject.toml`, `.python-version`, the dashboard lock and tool configuration;
- the interpreter version (`sys.version` of the tool);
- every `conftest.py` and every file under a `fixtures` / `golden` / `testdata` / `data` folder of the test roots;
- the relevant environment: names and hashed values of `MAQ_*`, `TECHI_*`, `TZ`, `PYTHONHASHSEED`, `UV_PYTHON`
  (values are never stored);
- the commit sha of the `--from` ref (a moved tag or branch is a new key).

A lock, fixture, conftest, non-Python package file, environment or `--from` change therefore cannot reuse an old pass
(`tests/test_delivery.py::TestEvidenceKeyP106`). Note: the interpreter hashed is the one running `delivery.py`; `uv run`
resolves its own, pinned by `.python-version` and `pyproject.toml`, both in the key.

## 3. One release from one commit (`release.py build-set`)

Prepare a **fresh** output folder (archives and manifests are never overwritten) and a clean working tree on the
release commit.

```sh
python3 tools/release/release.py build-set --out releases/<commit> \
  --images api,worker,sandbox,backup,edge,mt5 \
  --postgres-image postgres:18.7-bookworm@sha256:<verified digest> \
  --scan-with <approved grype> --grype-config <waivers> [--release v03.x.y]
# or one image:  release.py build --image worker --out releases/<commit> --scan-with <approved grype>
```

| Image | Input | Notes |
|---|---|---|
| `api` | `docker/api/Dockerfile` | `--release` applies to this image only |
| `worker`, `sandbox` | `docker/research-engine/Dockerfile` | worker carries the code-hash label; sandbox is pinned by id in the launcher, so using a new one is a separate decision |
| `backup` | `docker/backup/Dockerfile` | needs `--postgres-image` (digest) |
| `edge` | `docker/edge/Dockerfile` | Caddy pin: `--caddy-image`, default the single pin in `compose.yaml` |
| `mt5` | `docker/mt5/Dockerfile` | linux/amd64 only; DEMO accounts only; switching the running gateway stays a maintenance-window decision |

The set is built from one commit: HEAD is re-read after every image and a move aborts the run. Result:
`release-<commit12>.json` (`techi-release-set/1`) listing every image id, archive SHA-256, manifest SHA-256 and the
`timings` block (the template for the deployment JSON):

```json
"timings": {"build_seconds": {"api": 0.0}, "build_seconds_total": 0.0,
            "transfer_seconds": null, "recreate_seconds": null}
```

`build_seconds` is measured by the build (every image manifest also has `timings.build_seconds`). After the transfer
and the recreate, record them: `release.py timing --manifest release-<commit12>.json --transfer-seconds N
--recreate-seconds N`, then copy the `timings` block into the deployment evidence JSON.

`release.py verify-set --manifest release-<commit12>.json [--load]` runs `verify` on every member (archive SHA-256,
recorded passing Grype scan of the same image id, platform; the supply-chain sidecar if present, section 4).

## 4. Supply chain per release (`release.py attest`, P1-14)

Per image, after the build:

```sh
python3 tools/release/release.py attest --manifest releases/<commit>/<name>.manifest.json \
  --from <previously deployed ref> --syft <approved syft> --gitleaks <approved gitleaks>
```

Writes next to the manifest `<name>.sbom.cdx.json` (Syft, CycloneDX JSON, of the archive), `<name>.gitleaks.json`
(Gitleaks over `<from>..<release commit>`, redacted; any finding fails the step) and `<name>.supply-chain.json` with
the SHA-256 of both reports, the tool versions and the manifest's Grype result. `verify` re-checks every hash when
the sidecar exists: any mismatch (SBOM, gitleaks report, image id, archive, commit) fails with exit 1.
The sidecar is **opt-in** until syft, gitleaks and age are approved: without it `verify` prints a `WARNING: no
supply-chain sidecar` line on stderr (and reports `"supply_chain": null`) and passes. Add `--require-supply-chain` to
`verify`, `verify-set` or `bundle` to make a missing sidecar fail; use it for every release once the tools are
approved. `--allow-no-supply-chain` is still accepted and does nothing.
Archive the folder under `tasks/` with the release evidence.

**BLOCKED (exit 3):** the tools are never looked up on `PATH`. Without an explicit `--syft` / `--gitleaks` path to an
approved, installed binary the step stops with exit 3 and writes nothing. Status 2026-12-09: `syft` is not installed
(needs operator approval, version and advisory check); `gitleaks` and `age` exist on the workstation but are not
recorded as approved.

## 5. Age-sealed image bundle for off-VM storage (`release.py bundle`)

```sh
python3 tools/release/release.py bundle --manifest releases/<commit>/release-<commit12>.json \
  --age <approved age> --recipients <public recipients file> [--out PATH]
```

Verifies the set first, then streams one tar (set manifest, image manifests, archives, checksums, supply-chain files)
into `age -R`: no plaintext copy of the images is written. Writes `release-<commit12>.bundle.tar.age` and its
`.sha256`, and records both in the set manifest. A recipients file holding a private key is refused. Store the bundle
**off the VM** (the operator's decision where).

**BLOCKED (exit 3):** without `--age` naming the approved binary (D-06) the step stops with exit 3; it is never
skipped silently. The bundle is a documented step of every release, not an optional extra, once `age` is approved.

## 6. Order of a release (tooling part)

1. `delivery.py qa --from <deployed ref> --to HEAD --run` (add `--full` for a release candidate).
2. `delivery.py plan --from <deployed ref>` to see which images changed.
3. `release.py build-set ...` (or `build --image X` for one changed image).
4. `release.py attest` for each image; `release.py verify-set`.
5. Operator approval, transfer, `techi-deploy apply` (dry run first); `release.py timing` with the measured seconds.
6. `release.py bundle` when `age` is approved.
