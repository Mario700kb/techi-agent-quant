# Image security review (R5-B8, 2026-11-16)

Read-only review plus the CI changes listed in §6. No image was pinned, no waiver was added,
no gate was weakened. Evidence: Security run **43770950619** on `26f8cdc` (baseline).

## 1. Summary

| Image | Role | State | Gate | Status |
|---|---|---|---|---|
| `techi-api` (python:3.13-slim-trixie, digest-pinned, D-49) | cloud + local | built in CI | Grype `--fail-on critical` (job `container`) | **PASS** on the baseline; plus image policy; plus the new `release-artifact` round trip |
| `postgres:18.6-bookworm@f1ea2a1a…` | **CI-only** (D-48) | throw-away stacks | report only (`image-postgres-report`) | 6 Critical (count from the run log) |
| `postgres:18.7-*` | the cloud database | **not pinned** | none yet | **BLOCKED** until eligible (§2) |
| `caddy:2.11.8-alpine@f6228111…` | local/CI proxy and the R5-B9 edge emulator; **not deployed** (D-53) | pinned | `--fail-on critical` (job `image-caddy`) | **FAIL**: CVE-2026-4738 (zlib 1.3.2-r1, fixed 1.4-r0) |
| `jc21/nginx-proxy-manager` | the cloud edge (D-53) | `:latest` on the VM, **not pinned in Git** | none | **BLOCKED** (§4) |
| backup image (FROM the pinned postgres) | cloud | not buildable until 18.7 | inherits | **BLOCKED** with 18.7 |

## 2. PostgreSQL 18.7 eligibility (B-OP-2)

- D-06 / M0-D4: an image is eligible 7 days after release. The repository records the
  eligibility dates as **2026-11-19 (bookworm)** and **2026-11-22 (trixie)**
  (PHASE_3_2A_IMPLEMENTATION_REPORT §14.3). Today is 2026-11-16: **not eligible, not pinned.**
- Bookworm vs trixie: the 18.6-**bookworm** CI image reports 6 Critical findings. The R4
  notes (2026-11-15) name them as Debian 12 won't-fix entries in glibc (CVE-2026-5450),
  libxml2 (CVE-2026-6653) and sqlite (CVE-2025-7458); the package list was not re-read in this
  sprint (the run log prints only the count). The api image already moved from bookworm to
  trixie for the same class of findings (B-OP-1, D-49).
- **Recommendation:** pin **18.7-trixie** after 2026-11-22, scan it with Grype, then convert
  `image-postgres-report` into a `--fail-on critical` gate for the pinned image and switch the
  CI service from 18.6. If the operator wants 18.7-bookworm on 11-19 instead, the same 6
  findings would need individual, reviewed waivers (not added here).
- What follows from the pin (one change): `TECHI_POSTGRES_IMAGE` in `deploy/config`, the CI
  `TECHI_CI_POSTGRES_IMAGE`, the `postgres` CI service, `compose-linux`, `edge-linux`, the
  `test_postgres_is_18_6_only_in_ci_…` tests, and the backup image build
  (`tools/release/release.py build --image backup --postgres-image …`).

## 3. Caddy (legacy/local gate)

The Caddy job still fails on CVE-2026-4738. Caddy is not part of the cloud topology (D-53 (b)),
and R5-B1 removes it from the cloud overlay, but the gate is **not bypassed**: the operator
rejected a derived image and a waiver (R4). Remaining option: (C) wait for an upstream
rebuild that carries zlib ≥ 1.4-r0 and is ≥ 7 days old, then bump the digest in
`compose.yaml` and `tests/edge/compose.edge-test.yaml`. The R5-B9 emulator reuses the same
pinned image, so it adds no new image to review.

## 4. Nginx Proxy Manager (production edge)

D-53 requires NPM to be pinned by version **and** digest and scanned with `--fail-on critical`.
That cannot be done from the repository today:

1. the version and full digest live in the operator's notes, not in Git (D-53);
2. 2.17.0 was released 2026-11-12 (eligible from 2026-11-19); 2.16.0 is eligible but showed
   more Critical findings (47 vs 31, R4 notes);
3. most 2.17.0 findings were assessed as not applicable at runtime (R4 "B-NPM-1"), which can
   only become a waiver with **individual** operator approval (none added).

**Prerequisites to unblock:** the operator records the NPM version + index digest in Git
(e.g. `security/edge-images.yaml`); then a report job (like `image-postgres-report`) is added,
followed by a gate once the waiver decision is made. NPM's live configuration remains out of
scope (R5).

## 5. API image gate

Unchanged and passing: Grype `--fail-on critical` on `techi-api:ci`, the image policy
(`check_image.py`: non-root 10001, no secret/database files, read-only root, broker writes
locked). New in R5-B4: the `release-artifact` job builds linux/amd64 from the commit with
`MAQ_BUILD_COMMIT`, removes the image, reloads it from the archive, verifies the image id
against the manifest and re-runs the image policy on the reloaded image. The Grype scan and
the release build are separate builds of the same commit; using one image id for both is a
later improvement (§7).

## 6. CI changes in R5-B

| Job | Workflow | Gate |
|---|---|---|
| `release-artifact` | CI | build + verify + reload + image policy (never published) |
| `edge-linux` | Security | cloud overlay behind the NPM emulation (spoofing, enrolment, SSE, isolation) |

Both are independent jobs; neither uses `continue-on-error`, and no existing gate changed.

## 7. Open items

- B-OP-2 pin (date-gated) → PostgreSQL gate.
- Caddy upstream rebuild (option C).
- NPM pin + scan (operator data + waiver decision).
- Scan the exact release image id (one build feeding both `container` and `release-artifact`).
