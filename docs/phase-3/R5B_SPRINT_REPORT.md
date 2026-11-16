# R5-B — Linode readiness engineering sprint: report (2026-11-16)

Local engineering only. **No commit, push, deployment, Linode or NPM change, real-database
access, broker write or paid AI call.** `BROKER_WRITES_LOCKED: Final = True` is unchanged
(`packages/maq-core/src/maq_core/safety.py:46`). Reference: R5-A readiness audit (findings
C-1…C-5, H-1…H-6, M-1…M-6, L-1…L-6).

> **Corrections (R5-C review, applied in R5-D, 2026-11-16).** This report overstated some
> evidence. Where it conflicts with docs/phase-3/R5D_CORRECTIVE_REPORT.md, the R5-D report wins:
> - The edge rehearsal ran against an **emulation** of NPM (Caddy). It says nothing about
>   NPM's own behaviour. "HSTS present" was the emulator's own header, not the app's or NPM's.
>   The `X-Real-IP` spoof "passed" only because the api never reads that header. NPM's
>   recorded `X-Real-IP` trust (B-NPM-1) was not modelled; R5-D adds a model of it and shows
>   that addresses behind such an edge can be chosen by the client.
> - The SSH-tunnel TOTP enrolment path (§7 item 6) is **withdrawn** (its admin /32 lies in a
>   range NPM trusts). R5-D replaces it with a host command that is prepared but not activated.
> - §12 "all existing jobs as before" was wrong: the new tests would have broken the required
>   `Tests (windows-latest)` check. R5-D fixes the tests; Windows execution remains unverified
>   until GitHub CI runs.
> - A test contained a real public address range; it was replaced by an RFC 5737 range.
> - Retention could delete the only valid backup set; R5-D counts verified sets only.

## 1. Executive summary

All ten workstreams produced tested code or documents. Every task that needed something not
yet approved is marked BLOCKED and was not forced. The cloud stack (`compose.yaml` +
`compose.linode.yaml`) now renders without Caddy, without any published port and without
`build:`. It refuses to run without PostgreSQL, logs redacted JSON, and was rehearsed
end to end behind an NPM *emulation* (see the corrections above): spoofed client addresses were ignored, TOTP enrolment
worked through the proxy, SSE streamed, and the api and database were isolated. Release
archives, encrypted backups, restore promotion, preflight and health checks exist as dry-run
or read-only host tools. Production deployment remains **NO-GO** (§16).

## 2. Baseline and final state

| | |
|---|---|
| Repository / branch | `Mario700kb/techi-agent-quant` / `techi/development` |
| Baseline HEAD | `26f8cdc1e0a7e6d54ed47bd052155991a836c465` (= `origin/techi/development`); tree clean at start |
| Final HEAD | unchanged (no commit) |
| Working tree | 17 modified, 20 new paths (§6); uncommitted, for review |
| Baseline tests | 1189 passed, 13 skipped |
| Final tests | **1372 passed, 16 skipped** (+186 tests; 3 new skips explained in §8) |

## 3. Workstreams completed

| Workstream | Status | Tests | Remaining blockers |
|---|---|---|---|
| R5-B1 cloud compose | **Complete** (local) | `test_compose_linode.py` 19; edge rehearsal PASS | NPM must join `ingress` (NPM approval); real `TECHI_*` values; domain |
| R5-B2 database readiness | **Complete** | `test_readiness.py` 21 (PG test passed on PG 18.6); `test_auth.py` assertion tightened | — |
| R5-B3 structured logging | **Complete** | `test_logging_setup.py` 25; JSON fields checked in the rehearsal | — |
| R5-B4 build & release | **Complete** for archive transport; amd64 build runs in CI only | `test_release.py` 12; real arm64 build + image policy locally | OD-10 (GHCR vs archive); first `release-artifact` CI run needs a push |
| R5-B5 backup & DR | **Partial**: application side complete and tested with an age stand-in | backupctl 33 (1 skip), promote 18, state snapshot 5, db copy +7 | `age` and S3 client need D-06 approval; bucket (3.2b); drills D1/D2/D6 not executed |
| R5-B6 deployment kit | **Complete** (templates, not installed) | `test_deploy_kit.py` 8, `test_preflight.py` 22 | 3.2b approval to install |
| R5-B7 monitoring | **Complete** with local adapters | `test_healthcheck.py` 16 | e-mail (OD-12); external uptime monitor (3.2b) |
| R5-B8 image security | **Partial / BLOCKED** | review + CI jobs | PG 18.7 not eligible yet; Caddy CVE (not bypassed); NPM not pinned in Git |
| R5-B9 NPM compatibility | **Partial**: emulated edge PASS | `edge-rehearsal.sh` PASS locally; CI `edge-linux` added | a D-06-approved NPM image; NPM admin-UI isolation |
| R5-B10 documentation | **Complete** | doc tests in `test_deploy_kit.py` | ADR-0014 amendment due at 3.3 (D-54) |
| T-MIG-05 preparation | **Complete** (tests); execution **BLOCKED** | db copy +7 on SQLite and PG | B-REH-1 authorization, PG 18.7 |

## 4. Partially completed (what is missing)

- **B4:** the linux/amd64 archive is only built in CI (`release-artifact`). Locally I built
  and verified the mechanics on arm64 (`--allow-dirty`, `dirty: true` recorded). The Grype
  scan and the release build are two builds of the same commit; unifying them is §15 item 6.
- **B5:** encryption and off-site upload are implemented behind the `age` / backend
  interfaces and tested with a stand-in that speaks age's CLI. The test with the real binary
  is skipped (BLOCKED). No backup, restore or promotion ran against real data.
- **B8/B9:** see §5.

## 5. Blocked workstreams (exact prerequisites)

| Item | Why blocked | Unblocks when |
|---|---|---|
| Pin PostgreSQL 18.7 | 7-day rule: eligible 2026-11-19 (bookworm) / 2026-11-22 (trixie) | operator verifies the digest on/after the date; trixie recommended (IMAGE_SECURITY_R5B8 §2) |
| Caddy gate green | CVE-2026-4738 in zlib; derived image and waiver rejected | upstream rebuild with zlib ≥ 1.4-r0, ≥ 7 days old |
| NPM scan / real-NPM tests | NPM version + digest not in Git; 2.17.0 eligible from 2026-11-19; waivers need individual approval | operator records the pin; then report → gate |
| `age` (backup encryption) | new host dependency, D-06 review not done | approval + install from Ubuntu/upstream release with checksum |
| S3 / Object Storage upload | no approved client, no bucket | D-06 approval of a client + 3.2b bucket |
| E-mail alerts | provider not chosen | OD-12 |
| NPM admin-UI isolation test (`:81`) | needs the real NPM image | as NPM above |
| Drills D1 / D2 / D6, 72 h measurement | need the VM stack (3.2b) | 3.2b approval |
| T-MIG-05 execution | real-data rehearsal | B-REH-1 + PG 18.7 |

## 6. Modified and created files

**Modified (17):** `.github/workflows/ci.yml` (job `release-artifact`),
`.github/workflows/security.yml` (job `edge-linux`), `CLAUDE.md`, `compose.yaml` (build
args, header), `docs/operations/local-docker.md`, `docs/operations/migration-rehearsal.md`,
`docs/phase-3/DOCKER_TOPOLOGY.md`, `docs/phase-3/LINODE_DEPLOYMENT_DESIGN.md`,
`packages/maq-api/src/maq_api/{app,cli,context,settings}.py`,
`packages/maq-api/src/maq_api/db/session.py`, `packages/maq-api/tests/test_auth.py`,
`packages/maq-api/tests/test_db_copy.py`, `pyproject.toml` (mypy files),
`tools/ci/check_ci_policy.py`.

**Created:** `compose.linode.yaml`; `deploy/` (`README.md`, `bin/` 5 entry points,
`techi_ops/` common/backup/promote/monitor/preflight, `systemd/` 6 templates,
`config/techi.env.example` (moved from `env/` in R5-F), `runbooks/` 4); `packages/maq-api/src/maq_api/{logging_setup,
readiness,state_snapshot}.py`; tests `packages/maq-api/tests/test_{logging_setup,readiness,
state_snapshot}.py`, `tests/test_{backupctl,compose_linode,deploy_kit,healthcheck,preflight,
release,restore_promote}.py`, `tests/edge/` (emulation Caddyfile, compose file, client);
`tools/ci/edge-rehearsal.sh`; `tools/release/` (`release.py`); this report and
`docs/phase-3/IMAGE_SECURITY_R5B8.md`. No dependency, lockfile or `requirements*.txt` changed.

## 7. Important architectural changes

1. **Cloud topology as an overlay:** `ingress` (internal; NPM ↔ api), `backend` (internal;
   postgres), `egress` (api outbound). Caddy is in the `local-caddy` profile only. Every
   deployment value is a required variable. The VM never builds or pulls (`--no-build
   --pull never`); images are immutable ids or digests.
2. **No SQLite fallback in cloud mode:** `MAQ_API_REQUIRE_POSTGRES=1`, plus `serve
   --behind-proxy` refuses SQLite. A PostgreSQL connect timeout is set (5 s default).
3. **Readiness is a host command** (`maq-api ready`), not a route: the public route list and
   `livez` are unchanged.
4. **Access log owned by the app:** uvicorn's access log (with query strings) is replaced. The
   request id is always generated by the server.
5. **Encryption on the host:** plaintext exists only in tmpfs staging, and only ciphertext is
   persisted. The host holds public recipients only.
6. ~~**Fixed TOTP enrolment path for the cloud:** an SSH tunnel through NPM~~ *(withdrawn in R5-D: see the corrections)*, with the observed
   /32 as the admin network (H-1). It was rehearsed through the NPM emulation.

## 8. Tests executed and exact results

| Run | Result |
|---|---|
| Full suite, SQLite (macOS arm64, Python 3.13) | **1372 passed, 16 skipped** (90.8 s) |
| `packages/maq-api` on **PostgreSQL 18.6** (throw-away container, removed) | **501 passed, 0 skipped** (55.8 s) |
| `tools/ci/edge-rehearsal.sh` (Docker Desktop arm64, image built from the working tree, PG 18.6 CI-only) | **EDGE REHEARSAL: PASS**: spoofed XFF/X-Real-IP → 401, clients logged as the real peers; direct untrusted peer ignored; enrolment 200/200/200/200; SSE ticks at 0.01 / 0.52 / 1.03 s; HSTS present; 2 MB body refused (connection reset by the edge); unknown Host refused; api/postgres unreachable from the client network; no published port; no leftovers |
| Real `release.py build` (linux/arm64, `--allow-dirty`) + `check_image.py` on the result | archive 99,972,096 B with manifest; image policy 0 violations; revision label = baseline commit |
| `docker compose config` of the merged overlay | 3 default services, no port, no build, `edge` network not created |
| `ruff check .`, `ruff format --check .` | clean (287 files) |
| `mypy` strict | clean, **113 files** (now includes `deploy/techi_ops`, `tools/release`) |
| `tools/ci/check_ci_policy.py` | 0 violations (now also reads `compose.linode.yaml`) |
| `maq config validate` | valid |
| `gitleaks` 8.30.1: working tree and full history | no leaks found |

**New skips (3):** `test_with_real_age` (BLOCKED: age not approved), `test_readiness_on_postgresql`
and one PG db-copy test (need `MAQ_TEST_POSTGRES_URL`; both **passed** in the PG run above).
**Not executed:** CI itself (needs a push), `release-artifact` on amd64, `edge-linux` on native
Linux UIDs, dashboard `npm` checks (dashboard unchanged), shellcheck (not installed; `bash -n`
only), the real-age test, any drill on the VM.

## 9. Security findings (from this sprint)

| Finding | Severity | Resolution |
|---|---|---|
| A malformed DB URL escaped as a raw `ValueError` traceback | Low | now a `SettingsError` that names the setting, never the URL (tested) |
| `maq-api ready` crashed (traceback) when the engine could not be created (found on the real image) | Low | reported as `unavailable`, tested |
| uvicorn's access log printed query strings | Low | replaced by the redacting access log |
| `db copy --report` copied first and refused the existing report afterwards | Low | refused before any copy |
| A broken encryptor that prepended an age header to plaintext would have passed my first ciphertext check | Medium (own code, pre-merge) | the check now requires age v1 stanzas and a MAC line and rejects any visible plaintext |
| Preflight missed an empty `build: {}` | Low (own code) | `"build" in service` |
| `TECHI_ADMIN_NETWORKS` overlapping the ingress subnet would make NPM's own address an admin network | Medium (configuration) | the preflight refuses it |
| Container HEALTHCHECK uses `Host: 127.0.0.1` | Info | the overlay allows `127.0.0.1` besides the domain; NPM never forwards it (single proxy host + default site) |

Unchanged and still open: Caddy CVE-2026-4738 (local/CI only), NPM not pinned or scanned,
PG 18.6 is CI-only.

## 10. Database migration readiness

Tooling **ready** and now also covered for failure modes (mid-copy failure commits no row;
retry refused; source change detected; unknown tables, revisions, non-empty WAL/journal and
existing reports refused) on SQLite and PostgreSQL 18.6. Execution **not ready**: B-REH-1
authorization, PG 18.7, and the P-4 WAL check on the private copy
(migration-rehearsal.md §1a). The Windows SQLite file stays authoritative until the 3.3 cutover.

## 11. Backup and DR readiness

Application side **ready for review**: dump + anchor + state snapshot, host-side age sealing
(public recipients only), set manifest, verify, decrypt for drills, verified local-dir
upload, retention (dry run unless `--apply --confirm PRUNE`), freshness status, and promotion
(dry run unless confirmed; never drops). **Not production-ready:** `age` and S3 client BLOCKED,
no bucket, no drill measured. RPO 6 h / RTO 1 h / 4 h are stated as **assumptions**
(runbooks/disaster-recovery.md §1). NPM's `npm_data` remains an external backup boundary.

## 12. CI readiness

~~Expected after a push of this tree: all existing jobs as before.~~ *(Wrong, see the corrections: Windows tests would have failed.)* `image-caddy` stays **red**
(CVE, not bypassed). New jobs: `release-artifact` (CI) and `edge-linux` (Security). Both are
independent, use the existing SHA-pinned checkout, and run under 0 policy violations. Neither
has run on GitHub yet.

## 13. Remaining operator decisions

OD-10 (GHCR vs archive; recommendation: archive + SSH signature for 3.2b), OD-12 (e-mail
provider), D-06 approval of `age` and of an S3 client, bookworm vs **trixie** for PG 18.7,
NPM pin (version + digest into Git) and the waiver policy for its findings, the Caddy option
(wait for upstream), the ingress subnet / addresses / domain, B-REH-1, B-REV-1 (human review),
B-ADR-1 (ADR-0015 stays *Proposed*), 3.2b authorization (VM resize, firewall, DNS, bucket).

## 14. Remaining production blockers

1. VM is 1 GB (the preflight fails below 3.5 GiB): resize to Shared 4 GB (C-1).
2. PostgreSQL 18.7 not pinned (C-2).
3. Backup encryption and off-site copy not operable (`age`, S3, bucket) (C-5).
4. NPM: not pinned or scanned; not attached to `ingress`; proxy host not configured (NPM scope).
5. CI Security red on Caddy.
6. B-REH-1, B-REV-1, B-ADR-1, 3.2b authorization; host baseline (LINODE §7) not met.
7. Alerting provider (OD-12) and external uptime monitor.
8. Drills D1/D3/D6 and the 72 h measurement (3.2b).

## 15. Recommended next engineering phase (after review)

1. Operator review of this tree, then commit/push (approval) and green CI including
   `release-artifact` and `edge-linux`.
2. On/after 2026-11-22: pin PG 18.7-trixie, turn the report into a gate, build the backup image.
3. D-06 review of `age` (and an S3 client); then the real-age test and a local seal/decrypt drill.
4. NPM pin in Git → report job; repeat the edge rehearsal with the approved NPM image.
5. 3.2b, with approval: resize, host baseline, NPM attach + proxy host, first start by
   runbooks/deploy-dry-run.md, TOTP enrolment by the host command (R5-D; activation BLOCKED), drills.
6. One build for scan and release (scan the archived image id).

## 16. GO / NO-GO

| Decision | Verdict |
|---|---|
| Review and commit the R5-B work | **GO for review** (operator approval needed to commit/push) |
| Next engineering steps 2–4 above (local/CI) | **GO when their approvals/dates arrive** |
| Phase 3.2b provisioning | **NO-GO** until §14 items 1, 2, 5, 6 (and 3 before real data) |
| Production deployment on Linode | **NO-GO** |

## Prioritized actions that need operator approval

1. Review, then authorize commit + push of this working tree (CI evidence for B4/B9).
2. Resize the VM to Shared 4 GB (C-1).
3. After 2026-11-22: approve the PG 18.7-trixie digest (B-OP-2).
4. D-06 approval of `age`; choose the off-site target and approve an S3 client.
5. Record the NPM version + digest in Git; decide on NPM findings; later approve the NPM
   changes (attach to `ingress`, proxy host).
6. Decide OD-10 (recommendation: archive + SSH signature) and OD-12.
7. B-REH-1 (T-MIG-05), B-REV-1, B-ADR-1, then the 3.2b authorization.
