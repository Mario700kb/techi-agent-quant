# R5-G — Deployment blocker resolution (2026-11-16)

> **Historical record. Superseded in part (2026-11-16).**
> - "Not committed" below describes the state at the time of writing. The R5-G code changes
>   are in `73e8125` (H1, pushed in H3-A), and this report was committed in the Git closeout.
> - **§5.1/§5.3:** the statements that "a passphrase-encrypted identity is supported" or
>   "accepted" are **no longer true**. H1 finding H1-1 makes `check_identity_file` refuse
>   such files (`H1_REVIEW.md` §2).
> - **§4.4:** the operator chose P-A, **18.7-alpine** (D-55 draft, `H2_POSTGRES_ALPINE_PLAN.md`).
> - **§7 and the Linode items in §8–§10** are superseded by the on-premises, LAN-only target
>   (ADR-0017 Revision 1).
>
> Still valid: the Caddy findings (G-7 **open**), the PostgreSQL scan and compatibility
> evidence, and the age/S3 approval matrix. The original text below is unchanged.

**Not committed.** This mission authorized investigation, documentation, disposable local
experiments and independently safe local fixes only. No commit, push, Linode, NPM, real-data,
production-secret, broker, paid-AI, waiver, deployment or `main` action was taken.
`BROKER_WRITES_LOCKED: Final = True` (`packages/maq-core/src/maq_core/safety.py:46`);
`HOST_TOTP_ENROLMENT_ACTIVATED: Final = False` (`packages/maq-api/src/maq_api/security/admin_cli.py:40`).

Evidence labels used throughout:

| Label | Meaning |
|---|---|
| **Verified PASS** | executed in this session, output checked |
| **Reported PASS** | from an earlier run or report, not re-executed here |
| **Not executed** | possible, but not run here (the reason is given) |
| **Blocked** | needs a forbidden action, an unapproved dependency, or a date |
| **Operator decision** | engineering cannot close it |

No mock or emulation result below is claimed to prove production compatibility.

---

## 1. Executive summary

1. **Caddy (G1).** The newest official image, `caddy:2.11.9-alpine` (pushed 2026-11-13), **still
   ships `zlib 1.3.2-r1`**, so a version bump alone does not clear CVE-2026-4738.
   - The fixed package (`zlib 1.4-r0`) has been in Alpine `v3.24/main` since **2026-11-06**.
     However, the `alpine:3.24.4` base (2026-11-08) and every official Caddy image so far
     predate it.
   - A rebuild with `apk upgrade zlib` clears the Critical finding: **Verified** in a
     throw-away experiment, which was not adopted, because the operator rejected a derived
     image in R4.
   - **Recommendation: option C.** Wait for the upstream rebuild, apply the 7-day rule, then
     bump both pins in one change. The new pin-consistency test guards that change.
2. **PostgreSQL 18.7 (G2). New finding:** neither Debian candidate passes a
   `--fail-on critical` gate.

   | Candidate | Critical | High | Eligible |
   |---|---|---|---|
   | `18.7-bookworm` | 6 (Debian won't-fix: glibc, libxml2, sqlite) | — | 2026-11-19 |
   | `18.7-trixie` (recommended in R5-B8) | **1** (libxml2 CVE-2026-6653, won't-fix) | 117 | 2026-11-22 |
   | `18.7-alpine` | **0** | **0** (4 Medium) | 2026-11-22 |

   - All three passed the full `maq-api` suite on disposable containers (518/518 each).
   - Choosing the variant is an **operator decision** that has to be made **before the
     first real cluster**. Switching bookworm ↔ trixie on an existing data directory produced
     a *collation version mismatch* (Verified). Alpine changes the postgres UID from 999 to 70.
3. **Backup/DR (G3).**
   - Ubuntu 24.04's `age` is **1.1.1**: three no-change rebuilds, *without* the upstream fix
     for GHSA-32gq-x56h-299c (plugin identities can start external programs).
   - **Implemented locally:** plugin identities are now refused before `age -d` runs, for
     any age version.
   - An approval matrix for `age`, the S3 client and storage is in §5. Nothing was provisioned.
4. **Release distribution (G4).** Recommend **B, the signed archive over SSH**, for this
   scale: it is already implemented and verified in CI (`release-artifact`). GHCR (A) is
   deferred. OD-10 stays an operator decision.
5. **Linode (G5) and governance (G6).**
   - §7 has the operator checklist, with NPM's dependencies documented but untouched.
   - §8 has the exact evidence each governance gate needs.
   - §10 is a proposed approval sequence. No gate was closed.
6. **Verdict.** GO to review and commit the R5-G local changes once the operator approves.
   **NO-GO** for the PostgreSQL pin (date and decision), for 3.2b and for production (§12).

## 2. Verified baseline

| Item | Value | Label |
|---|---|---|
| Repository / branch | `Mario700kb/techi-agent-quant`, `techi/development` | Verified |
| HEAD = `origin/techi/development` | `a6f760048c7d52aa9ade0254c44b2c7190ea2a9e` (fetched) | Verified |
| CI / Security on `a6f7600` | CI 43857747412 success; Security 43857747429 green except the Caddy gate | Reported (R5-F) |
| Working tree before R5-G | only `docs/phase-3/R5F_CI_RECOVERY_REPORT.md` untracked | Verified |
| Locks | as stated at the top | Verified |
| Local tools | Docker 29.6.2 (linux/aarch64 VM; amd64 images run emulated); **no** grype, age, rclone, aws, psql on the host | Verified |
| Scanner | the CI-pinned **Grype v0.121.2 linux_amd64** binary (M0-D3), SHA-256 `9c8965ce…8f12` verified, run inside a throw-away amd64 container; DB schema v6.1.10 built 2026-11-16T06:30Z; `GRYPE_DB_REQUIRE_UPDATE_CHECK=true`; config from `security/grype-waivers.yaml` (0 waivers, fail-on critical), i.e. the CI settings | Verified |

## 3. Caddy remediation (G1)

### 3.1 Facts (all Verified 2026-11-16)

| Item | Finding |
|---|---|
| Pinned image | `caddy:2.11.8-alpine@sha256:f6228111…02bb9`: `compose.yaml:128` and `tests/edge/compose.edge-test.yaml:6` |
| Affected package | `zlib 1.3.2-r1` (Alpine 3.24.3). Grype: **CVE-2026-4738**, Critical (CVSS 4.0 9.4), fix `1.4-r0` |
| What the CVE is | per the advisory text, a bounds issue in zlib's `contrib/infback9` code (first reported against GDAL). Alpine's secdb lists it as fixed in `zlib 1.4-r0`. Whether Caddy can reach that code at all is **not** used as an argument here: that would be a waiver, and none is proposed |
| Fixed package available | `zlib 1.4-r0` in `alpine/v3.24/main`, built **2026-11-06T18:22Z** (APKINDEX); also in `edge` |
| Newest official images | `caddy:2.11.9-alpine` = `2.11-alpine` = `2-alpine` = `sha256:003a9780…836f0`, pushed **2026-11-13**, Alpine 3.24.4, **zlib 1.3.2-r1** → still Critical |
| Base image | `alpine:3.24.4` = `3.24` (`sha256:f59abe65…71bf`, 2026-11-08): **zlib 1.3.2-r1** |
| D-06 eligibility | 2.11.9 becomes eligible on 2026-11-20 but does not fix the CVE. **No eligible image fixes it today** |

Grype results (amd64, same DB):

| Image | Critical | High | Medium |
|---|---|---|---|
| `caddy:2.11.8-alpine` (pinned) | 1 (zlib) | 4 (go-jose v3/v4, x/net, klauspost/compress) | 9 |
| `caddy:2.11.9-alpine` | 1 (zlib) | 3 (go-jose v4 fixed) | 9 |
| throw-away rebuild: pinned image + `apk upgrade zlib` | **0** | 4 | 9 |

### 3.2 Options

| # | Option | Clears the gate | Cost / risk | Status |
|---|---|---|---|---|
| **C** | **Wait for the official rebuild** (a new `alpine:3.24` with zlib ≥ 1.4-r0, then a Caddy rebuild); then the 7-day rule; then bump both pins | yes, once available | no new artifact; **date unknown** (depends on Alpine and Docker Official Images) | **recommended** |
| D | Derived image (`FROM caddy@digest` + `apk upgrade zlib`) | yes (Verified in the experiment) | a new image to build, scan and pin; builds are no longer reproducible from digests alone (`apk` resolves at build time). **Rejected by the operator in R4** | needs re-approval |
| E | Build Caddy from source on a distroless/static base | likely | new build chain and new dependencies (Go toolchain, xcaddy) | not proposed |
| F | Remove Caddy from CI/local | — | Caddy still carries the 3.2a evidence (`compose-linux`) and the NPM emulation (`edge-linux`) | **forbidden** without architectural approval |
| — | Waiver / suppression | — | — | **not allowed** |

Bumping to 2.11.9 alone, before the fix, would clear one High (go-jose v4) and not the
Critical. It is not worth a separate pin change.

### 3.3 Implemented regression test (uncommitted)

`tests/test_ci_security.py::TestImagePinsHaveOneSource` contains three tests:
- all Caddy pins (`compose.yaml`, `tests/edge/*.yaml`, workflows, `deploy/`, `tools/ci/*.sh`,
  Dockerfiles) are one tag and one digest;
- each PostgreSQL tag has one digest;
- CI-only 18.6 never appears outside `.github/workflows/` and `tools/ci/`.

This matters because the CI Caddy job scans the digest in `compose.yaml` only. Without the
test, a bump could leave the edge emulator on the vulnerable image and the gate would stay
green.

**Mutation check (Verified):** changing only the edge pin fails
`test_caddy_has_exactly_one_pin_everywhere`; the file was restored.

### 3.4 Procedure when the upstream fix lands (option C)

1. Check `hub.docker.com/v2/repositories/library/caddy/tags?name=2.11` for a new digest.
2. Inspect it: `docker run --rm --entrypoint sh caddy@<digest> -c 'apk info -v | grep ^zlib'`
   must show ≥ `1.4-r0`.
3. Run the pinned Grype with the CI config: 0 Critical.
4. Wait until push date + 7 days (D-06).
5. Change `compose.yaml:128` and `tests/edge/compose.edge-test.yaml:6` in one commit; run the
   pin tests, `edge-linux`, `compose-linux` and `image-caddy`.
6. **Rollback:** revert that commit (the previous digest stays pullable).

## 4. PostgreSQL 18.7 candidates (G2)

### 4.1 Availability, digests, eligibility (Verified)

PostgreSQL **18.7 was released on 2026-11-12** (postgresql.org release notes). The notes say:
"A dump/restore is not required for those running 18.X". They advise REINDEX for some
index-corruption fixes, which is irrelevant for a new cluster.

| Tag | Index digest | Tag pushed (Docker Hub) | 7-day eligible from | Base |
|---|---|---|---|---|
| `18.7-bookworm` | `sha256:ece55f7868da684e400f82f1030a050718adbdd65c23aa500c486f6e2950dc0f` | 2026-11-12T22:18Z | **2026-11-19T22:18Z** | Debian 12, glibc 2.36, UID 999 |
| `18.7-trixie` (= `18.7`) | `sha256:2ea8630df176ad090ec92136dee850397c5af8781e4bcf2e4162593691c61bbc` | 2026-11-15T01:08Z | **2026-11-22T01:08Z** | Debian 13, glibc 2.41, UID 999 |
| `18.7-alpine` (= `alpine3.24`) | `sha256:b6972e1115a4ff8eba5d7f7d19184926d1e16d7d1136ae1e1a7ebf286da0f015` | 2026-11-15T04:08Z | **2026-11-22T04:08Z** | Alpine 3.24, musl, **UID 70** |
| `18.6-bookworm` (CI only, D-48) | `sha256:f1ea2a1a…294c5` | 2026-11-05 | — | |

**Caution:** official tags are re-pushed when their base image changes. A pin must name the
**verified digest**, and the 7-day clock belongs to that digest. If the tag moves before
pinning, the new digest starts its own clock.

### 4.2 Security scan (Verified, amd64, same DB as §2)

| Image | Critical | High | Medium | Critical findings |
|---|---|---|---|---|
| `18.6-bookworm` (CI) | 6 | 107 | 165 | as below (reproduces the R5-B8 count) |
| `18.7-bookworm` | **6** | 110 | 172 | CVE-2026-5450 glibc (`libc6`, `libc-bin`, `libc-l10n`, `locales`), CVE-2025-7458 `libsqlite3-0`, CVE-2026-6653 `libxml2`. All Debian **won't-fix** |
| `18.7-trixie` | **1** | 117 | 129 | CVE-2026-6653 `libxml2 2.12.7+dfsg+really2.9.14-2.1+deb13u3` (UAF in `xmlParseInternalSubset`, CVSS 9.8), Debian **won't-fix**. Two of the 117 Highs have fixes (`zlib1g` → `+deb13u1`), which a base refresh would pick up |
| `18.7-alpine` | **0** | **0** | 4 | — |

**This corrects IMAGE_SECURITY_R5B8 §2.** R5-B8 assumed that pinning 18.7-trixie and then
turning `image-postgres-report` into a gate would pass. With today's DB it would **fail**,
on libxml2.

### 4.3 Compatibility (disposable containers, synthetic data only)

| Check | trixie | bookworm | alpine | Label |
|---|---|---|---|---|
| `packages/maq-api/tests` with `MAQ_TEST_POSTGRES_URL` (migrations round trip, drift, copy tooling, API, the PG-only tests) | **518 passed, 0 skipped** (64 s) | **518 passed** (67 s) | **518 passed** (64 s) | Verified (amd64 images, emulated) |
| Server version | 18.7 (Debian 18.7-1.pgdg13+2) | 18.7 (Debian 18.7-1.pgdg12+2) | 18.7 (musl, gcc 15.2) | Verified |
| `maq-api db upgrade` on 18.6 → `pg_dump -Fc` with the **18.7** client → `pg_restore` into a **new** database on 18.7-trixie | 1,000,000 synthetic rows: content digest equal; schema dump identical (457 lines); alembic `0004a`; both audit triggers present; **TRUNCATE refused ("append-only")** after the restore | — | — | Verified |
| In-place minor upgrade 18.6-bookworm → 18.7-**bookworm** (same data dir) | — | starts; data intact; 0 collation warnings | — | Verified |
| In-place 18.6-**bookworm** → 18.7-**trixie** (same data dir) | starts, but **"collation version mismatch: created with 2.36, OS provides 2.41"** (21 warnings) | — | — | Verified |
| Real `compose.yaml` rehearsal (`tools/ci/compose-rehearsal.sh`) with an 18.7 image | — | — | — | **Not executed**: needs native Linux + `sudo` chown; this belongs in CI `compose-linux` with the pin |
| Backup image `FROM` the candidate | scripts are POSIX `sh` (`docker/backup/*.sh`), so all three bases work | | | Verified by inspection only |

Consequences:
- The variant is chosen **once, before the first real cluster**. Changing distro later means a
  logical dump/restore, which was verified to work, or a reindex plus `REFRESH COLLATION
  VERSION`.
- Alpine is musl-based. With the libc provider, text ordering for `en_US.utf8` is effectively
  byte order. Nothing in the API is known to depend on locale ordering, but this is **not
  proven by the tests**.
- Alpine also runs postgres as **UID 70**. Seven places assume 999 and would change:
  - `deploy/techi_ops/preflight.py:262` (`--pg-uid` default);
  - the `compose.yaml:54,176` comments;
  - `deploy/README.md:40`;
  - `docs/operations/local-docker.md:41-58`;
  - `tools/ci/compose-rehearsal.sh:49`;
  - `tools/ci/edge-rehearsal.sh:77`;
  - the secret `techi_db_password_pg` ownership.

### 4.4 Options and recommendation (operator decision)

| # | Choice | Gate on the pinned image | Changes beyond the pin | Notes |
|---|---|---|---|---|
| **P-A** | **18.7-alpine** | passes today (0/0) | UID 999 → 70 (seven places, §4.3); amend M0-D4 / D-48 (variant); doc updates | strongest scan result; musl/collation difference; earliest 2026-11-22 |
| P-B | 18.7-trixie + **one** reviewed waiver for CVE-2026-6653 (libxml2: reachable only through SQL XML functions, which TECHI never calls; the DB is on an internal network; expires ≤ 90 days) | passes with the waiver | none (glibc, UID 999 as designed) | needs the operator's individual waiver approval (ADR-0015 §16); **not added** |
| P-C | 18.7-bookworm + 6 waivers | passes with 6 waivers | none | **not recommended**: 6 won't-fix Criticals, older glibc |
| P-D | wait for a Debian fix of libxml2 | unknown | none | no date; marked won't-fix |

**Engineering recommendation:** **P-A (alpine)**, if the operator accepts the variant change.
It is the only candidate that passes the existing gate **without any waiver**. Since no
PostgreSQL data exists yet, the switching cost will never be lower. **Fallback: P-B.** The
decision is needed before 2026-11-22.

### 4.5 Exact pinning procedure (on or after the eligibility date; not done)

1. **Re-check** that the tag still resolves to the digest in §4.1; if not, the new digest
   restarts the clock. Re-scan it with the pinned Grype and a fresh DB.
2. **CI:** in `.github/workflows/security.yml`, set lines 29 (`TECHI_CI_POSTGRES_IMAGE`), 109
   (service), 263 and 281 (`TECHI_POSTGRES_IMAGE`) to the 18.7 digest. Turn
   `image-postgres-report` into a `--fail-on critical` step on that digest.
3. **Tests:** update `tests/test_ci_security.py:117,145` (the 18.6 assertions) to the new rule.
   `TestImagePinsHaveOneSource` keeps every line identical.
4. **Deployment:** the operator sets `TECHI_POSTGRES_IMAGE=<tag>@<digest>` in the VM's env
   file. The template `deploy/config/techi.env.example:23` stays a placeholder (a test enforces
   this). Build the backup image with
   `tools/release/release.py build --image backup --postgres-image <same digest>`.
5. **For P-A only:** the UID changes from §4.3, and the D-48 amendment.
6. **Evidence:** CI green including `postgres`, `compose-linux`, `edge-linux`, and the new PG
   gate. Record a DECISIONS entry with the digest, date and scan counts.
7. **Rollback:** revert the pin commit. No real cluster exists before B-REH-1, so there is no
   data to roll back.

## 5. Backup and disaster recovery (G3)

### 5.1 Dependency approval matrix (D-06: version, advisories, 7-day age, channel)

| Component | Candidate | Version / date | 7-day | Advisories (OSV, 2026-11-16) | Channel | Recommendation | Approval |
|---|---|---|---|---|---|---|---|
| Encryption | **age, upstream** | v1.3.2, 2026-08-29 | ✅ | 0 at 1.3.2 | GitHub release binary; record SHA-256 at approval (M0-D3 pattern). Upstream signature/provenance to be checked in the 3.2b review | **recommended** | operator (D-06) |
| Encryption | age, Ubuntu 24.04 | 1.1.1-1ubuntu0.24.04.3 (no-change rebuild, 2025-06-19) | ✅ | **GHSA-32gq-x56h-299c (Go) not fixed**: upstream fix 1.2.1; the changelog shows only rebuilds | signed apt, unattended upgrades | acceptable **only** with the new identity guard (§5.3); still an unfixed advisory | operator |
| S3 client | **rclone, upstream** | v1.76.0, 2026-11-06 | ✅ (since 11-13) | 0 at 1.76.0 | release binary, pinned SHA-256 | **recommended**; use only `copyto`/`check`/`lsjson`, never `serve`/`rcd` (most 2026 advisories are in those) | operator (D-06) |
| S3 client | rclone, Ubuntu 24.04 | 1.60.1+dfsg-3ubuntu0.24.04.6 | ✅ | 48 Go advisories affect 1.60.1 upstream; Ubuntu backported some (USN-8299-1, USN-8782-1); coverage of the S3-relevant ones (GHSA-gx4c token leak on redirect, GHSA-38xv root escape) **not verified** | signed apt | not recommended | — |
| S3 client | s3cmd, Ubuntu | 2.4.0-2 | ✅ | not checked | signed apt (Python) | alternative if a Python tool is preferred | operator |
| S3 client | aws-cli | not in the noble archive | — | — | vendor installer | not recommended (size, channel) | — |
| Alternative design | restic, Ubuntu 0.16.4 / upstream 0.19.1 | | | not checked | | not recommended now: it replaces the reviewed age sealing and manifests with its own repository format | — |
| Storage | Linode Object Storage (same region) | — | — | — | provider service | per CLOUD_OPERATIONS §1 (≈ $5/month; pricing to re-check). Bucket, versioning/object-lock support and key scoping (read-write per bucket) **unverified**, **not provisioned** | operator (3.2b) |
| Recovery key | age X25519 identity, generated offline | — | — | — | operator workstation or password manager; a passphrase-encrypted identity is supported | the VM holds **public recipients only** (enforced); two offline copies; a yearly restore drill | operator |

### 5.2 Current state of the controls

| Control | State | Label |
|---|---|---|
| Plaintext only on tmpfs; set manifests; ciphertext structure check; verified-only retention; never delete an invalid set | implemented (R5-B/D/F); tests pass on Linux and Windows | Reported PASS (CI `a6f7600`), Verified locally |
| Real `age` round trip | test exists (`tests/test_backupctl.py`, real-age test) and **skips** where age is absent | **Blocked** (D-06) |
| Off-site upload `local-dir` (verify at the destination) | implemented and tested | Verified |
| Off-site upload `s3` | exits 3 (BLOCKED) by design | **Blocked** (client + bucket) |
| Restore integrity: logical dump/restore across 18.6 → 18.7, schema and trigger equality, append-only after the restore | §4.3 | Verified (disposable) |
| RPO observation: `techi-backupctl status --max-age-hours` (age of the newest **verified** set; exit 1 when stale) | implemented | Verified (tests) |
| RTO measurement | local indicator only: a 196 MB database (1 M rows) dumped in 3 s and restored in 3 s, emulated amd64 on a Mac. **Not representative** of a 1 vCPU / 4 GB VM with off-site download and decryption | **Not executed** for real; requires the DR drill on the VM (`deploy/runbooks/disaster-recovery.md`) |

The targets are unchanged and **not claimed** until a drill passes: RPO 6 h, RTO 4 h for VM
loss and 30 min for an app error (CLOUD_OPERATIONS §1).

### 5.3 Implemented: refuse age plugin identities (uncommitted)

- **What:** `deploy/techi_ops/backup.py::check_identity_file` runs before every `age -d`
  (`decrypt`, and `verify --identity` through it).
  - **Accepted:** `AGE-SECRET-KEY-1…` lines (comments allowed), an SSH private key, or a
    passphrase-encrypted identity (its content cannot be inspected).
  - **Refused:** any `AGE-PLUGIN-…` line, case-insensitive; any other line; an empty file; a
    file writable by group or other (POSIX).
  - The content is never echoed. The result reports the identity kind.
  - Recipients were already restricted (no plugin recipients); a test now pins that.
- **Why:** without the guard, `age -d -i` with a plugin identity starts `age-plugin-<name>`
  from `PATH`. Ubuntu's age 1.1.1 also lacks the upstream name validation. The guard works
  for any age version.
- **Tests:** `tests/test_backupctl.py::TestR5GIdentityPolicy`, 11 tests. They prove that age
  is never invoked and that nothing is written. With the previous `backup.py`, 10 of 11
  **fail**. The one that passes covers the recipient regex, which already blocked plugin
  recipients.
- **Risk:** low. A legitimate hardware-key (plugin) identity can no longer be used for
  restores; that is intended. A plugin would need its own D-06 approval and a code change.
- **Rollback:** revert the change in `backup.py` (≈ 40 lines) and the test class.
- **Approval:** the commit, like any change.

## 6. Release distribution (G4)

| Criterion | A. Private GHCR | **B. Signed archive over SSH** (implemented) |
|---|---|---|
| Security | a pull credential on the VM (a token with package-read scope); GHCR becomes a new third party in the trust chain; token rotation | **no new credential on the VM**; trust rests on the operator's SSH key (`ssh-keygen -Y` signature, mandatory on the VM) |
| Operational complexity | `docker pull` by digest is simple; account, token and quota setup (GHCR private storage pricing **unverified**) | `release.py build` → `scp` → `release.py verify --load`; three commands, no account |
| Artifact integrity | content-addressed digest | SHA-256 manifest + image-id check after `docker load` + signature + **a recorded passing Grype scan of the same image id** (refused otherwise) |
| Rollback | pull the previous digest (needs the registry reachable) | keep N = 3 archives and images on the VM; `deploy/runbooks/rollback.md` |
| Auditability | registry and package audit logs | the manifest records commit, branch, platform, scan counts and signature; the archives are kept with the backups |
| CI integration | push credentials in CI and a release environment | **verified in CI:** `release-artifact` builds linux/amd64, scans the same image (0 Critical), reloads and checks it (unsigned in CI by design) |
| Recovery after VM loss | pull again (needs a token on the new VM) | the archive must live **off the VM**: on the operator's workstation, and (once storage is approved) next to the encrypted backups. Images contain no secrets (image policy) |

**Recommendation: B for 3.2b.** It is already built, needs no credential or cost, and has
the stronger integrity chain. Revisit A when releases become frequent. Because the
repository is public, a *public* GHCR package (no token needed) is a third option, but it is
a separate OD-10 decision. **OD-10 stays open.** Nothing was published.

## 7. Linode infrastructure checklist (G5, operator)

No item was executed. The column "Known state" draws on D-53 (the 2026-11-15 audit); host
details stay in the operator's notes.

| # | Area | Required for 3.2b | Known state | Evidence / test |
|---|---|---|---|---|
| L-1 | **RAM** | resize to 4 GB (D-28): the estimate is 1.0–1.6 GB steady and 2.5–2.8 GB peak (LINODE_DEPLOYMENT_DESIGN §3) | **1 GB** | `techi-preflight` (host check ≥ 3.5 GiB) PASS |
| L-2 | CPU / disk | 2 vCPU / 80 GB on the 4 GB plan; year 1 ≈ 12–18 GB | 1 vCPU / 25 GB | `df -h`, `nproc` recorded |
| L-3 | Swap | 1 GB swap file, `vm.swappiness=10` | 496 MB partition | `swapon --show` |
| L-4 | Docker daemon | `live-restore`, `userland-proxy:false` (applied), json-file log limits, `no-new-privileges`, no TCP socket | partly | `docker info`, `dockerd --validate` |
| L-5 | Docker config | `DOCKER_CONFIG=/etc/techi/docker` (systemd units) | not created | `deploy/systemd/techi-tmpfiles.conf` applied |
| L-6 | Host / Cloud Firewall | Cloud Firewall: 443/80 (allowlist during the dark launch), 22 from operator IPs, default deny; no tunnel port | operator's own work | Linode firewall export (kept private) |
| L-7 | Metadata block | `deploy/host/docker-user-metadata.rules` in DOCKER-USER | not applied | `techi-preflight --check-metadata-block` |
| L-8 | ZeroTier (D-54) | signed apt repo; private network; static member IPs; `zt*` iptables filter; DOCKER-USER narrowed to the api address; D-06 review (version, advisories, licence) | not installed | `zerotier-cli info` ONLINE; T-NET-04 |
| L-9 | Secrets directories | `/etc/techi/secrets` root 0700; files 0400 owned by 10001, and by the postgres UID (**999, or 70 with P-A**) | not created | `techi-preflight` secrets check |
| L-10 | Backup storage | `/run/techi/backup-staging` (tmpfs, 10001), `/var/backups/techi`; recipients file; bucket (§5.1) | not created; **Blocked** (age, S3, bucket) | `techi-backupctl staging --env-file`; drill |
| L-11 | systemd | `techi.service`, backup and healthcheck timers, tmpfiles (`deploy/systemd/*`) | not installed | `systemctl list-timers` |
| L-12 | Network isolation | `ingress`/`backend` internal, `egress` outbound; api publishes no port | in Git; tested (`edge-linux` on the **emulation**) | T-NET-*, T-ADM-02 on the VM |
| L-13 | Health monitoring | `techi-healthcheck` (stdout/outbox); e-mail **Blocked** (OD-12) | not installed | timer output |
| L-14 | Rollback readiness | 3 releases kept; previous archives off the VM; `deploy/runbooks/rollback.md` rehearsed | not started | dry run per `deploy/runbooks/deploy-dry-run.md` |
| L-15 | Time / updates | `systemd-timesyncd`; unattended security upgrades without automatic reboot | not verified | `timedatectl` |

**NPM: out of scope for changes; unresolved dependencies (documented only):**
1. Pin version + digest in Git (e.g. `security/edge-images.yaml`), then a report job, then a
   `--fail-on critical` gate. The version and digest are in the operator's notes.
2. Its `X-Real-IP` trust: per-IP limits can be evaded (B-NPM-1). The fix lives in NPM's
   proxy-host configuration and is verified by T-PROXY-02 on the VM.
3. Attach it to the `ingress` network with a fixed address that equals
   `MAQ_API_TRUSTED_PROXIES`.
4. Proxy-host settings per the D-53 table: 1 MB body, timeouts, HSTS, default site 444.
5. Decide IPv6 (an IPv6-enabled network, or an A record only).
6. Put `npm_data` in the backup scope.
7. Keep the admin UI reachable only through an SSH tunnel.

## 8. Governance closure requirements (G6; nothing closed)

| Gate | Exact evidence required | Depends on | Owner |
|---|---|---|---|
| **B-OP-2** (PG pin) | variant decision (§4.4); digest ≥ 7 days; scan; CI switched; DECISIONS entry | the date; the decision | operator + agent |
| **B-REH-1** | migration-rehearsal.md preconditions P-1 … P-7: P-1 authorization entry; P-2 the **pinned** 18.7 digest; P-4 the private P4 copy whose SHA-256 equals the D-46 value; P-7 source revision `0003`. Then the §3 acceptance: `copy.json` ok and every table matching; the census reproduced (3 runs, all simulated); target at `0004a`, operators empty; api serves with `MAQ_API_AUTO_MIGRATE=0`; the copy destroyed and that recorded | B-OP-2 | operator (authorization), agent (execution) |
| **B-REV-1** | an independent **human** review (agent reviews R2, R3 and R5-C do not count). The record holds: the reviewer's role, the commit SHA, the scope (B1–B6, 0004a, restore, R5 proxy/loopback trust, host enrolment, backup tooling, the R5-G identity guard) and every finding with its disposition | a frozen commit | operator / reviewer |
| **B-ADR-1** | ADR-0015 moved from Proposed to Accepted by the operator, with the amendments listed: 0004a, A-3, D-53 topology b, `loopback_is_local=False`, host TOTP enrolment, the PG variant; committed together with a DECISIONS entry | B-REV-1 findings resolved | operator |
| **ADR-0015 amendment: host enrolment** | an amendment text approved; then a **separate** commit flips `HOST_TOTP_ENROLMENT_ACTIVATED` with tests (`test_host_enrolment.py`) green in CI | B-ADR-1 | operator |
| **3.2b authorization** | a DECISIONS entry naming: VM resize, Cloud Firewall, Object Storage + keys, DNS, operator IPs (private notes), the age keypair, OD-10 (release transport), OD-12 (alerts), the NPM pin and settings, plus checklist §7 complete | all of the above | operator |

## 9. Remaining Critical/High risks

| # | Risk | Severity | Mitigation / owner |
|---|---|---|---|
| R-1 | Caddy CVE-2026-4738 (local/CI image; not deployed) | Critical (gate) | option C (§3); operator if a derived image is reconsidered |
| R-2 | No PostgreSQL 18.7 variant passes the gate without a decision | Critical (gate) | §4.4: P-A, or P-B with a waiver; operator before 2026-11-22 |
| R-3 | NPM unpinned and unscanned; X-Real-IP trust lets clients evade per-IP limits | High | §7 NPM 1–2; operator |
| R-4 | No real `age` or S3 client; backups not off-site; no drill | High | §5.1; operator (D-06); drill on the VM |
| R-5 | VM at 1 GB: the full stack does not fit (OOM risk) | High | L-1 |
| R-6 | Host TOTP enrolment not activated: no safe first-operator path in the cloud | High | ADR-0015 amendment |
| R-7 | ZeroTier third-party controller trust | High (D-54) | mitigations 1–5 in D-54; 3.3 |
| R-8 | Ubuntu age 1.1.1 advisory GHSA-32gq | Medium after the R5-G guard | upstream age 1.3.2 or keep the guard |
| R-9 | 61 High (api image), 117 High (PG trixie), mostly Debian not-fixed/won't-fix | High (count) | no gate on High by design; refresh base digests periodically |

## 10. Proposed implementation sequence (each step needs its listed approval)

| # | Change | Files | Risk | Dependencies | Test plan | Rollback | Operator approval |
|---|---|---|---|---|---|---|---|
| 1 | **Commit R5-G local changes** (identity guard, pin tests, R5-F + R5-G reports) | `deploy/techi_ops/backup.py`, `tests/test_backupctl.py`, `tests/test_ci_security.py`, `docs/phase-3/R5F_CI_RECOVERY_REPORT.md`, `docs/phase-3/R5G_DEPLOYMENT_BLOCKERS_REPORT.md` | low | none | full suite and CI on all three OSes | revert the commit | commit + push |
| 2 | **PG variant decision** | DECISIONS (D-48 amendment if P-A) | — | §4 | — | — | **decision**, by 2026-11-22 |
| 3 | **B-OP-2 pin** (§4.5) | `security.yml:29,109,263,281`, `test_ci_security.py:117,145`, backup image build, docs; for P-A the UID files in §4.3; for P-B `security/grype-waivers.yaml` (one waiver) | medium (CI paths) | step 2; the date; re-verified digest | `postgres` (518), `compose-linux`, `edge-linux`, new PG gate | revert the commit | commit; the waiver for P-B |
| 4 | Preflight compares the env file's `TECHI_POSTGRES_IMAGE` with the digest recorded in Git (proposal) | `deploy/techi_ops/preflight.py`, `tests/test_preflight.py` | low | step 3 | unit tests: mismatch fails | revert | commit |
| 5 | **Caddy bump** when upstream is fixed and eligible (§3.4) | `compose.yaml:128`, `tests/edge/compose.edge-test.yaml:6` | low | the upstream rebuild + 7 days | pin tests, `image-caddy`, `edge-linux`, `compose-linux` | revert | commit |
| 6 | age + S3 client approval; real-age test in CI (SHA-pinned age) | CI workflow (install step), `deploy/README.md`, host install notes | low/medium | step 1 | the real-age test runs instead of skipping; round trip; ciphertext checks | remove the step | **D-06** |
| 7 | `s3` upload backend (rclone `copyto`/`check`, key-scoped) | `deploy/techi_ops/backup.py`, tests with a local stand-in | medium | step 6; bucket decision | upload, then a remote check, a checksum mismatch, a partial upload | keep BLOCKED (revert) | D-06 + bucket |
| 8 | B-REV-1 human review on the frozen commit | — | — | steps 1, 3 | §8 | — | operator / reviewer |
| 9 | B-ADR-1 + the host-enrolment amendment; then the activation commit | `docs/adr/0015-…`, `admin_cli.py:40` (separate commit) | medium (auth) | step 8 | `test_host_enrolment.py`, the TOTP/proxy suite (55) | flip back to `False` | **ADR acceptance** |
| 10 | B-REH-1 rehearsal (T-MIG-05) | — (procedure) | medium (real-data copy) | steps 3, 8 | migration-rehearsal §3 | `compose down -v`, delete the copy | **authorization** |
| 11 | Linode preparation §7 (operator's own work) and NPM items | the host, not Git | — | the resize | `techi-preflight`, T-NET/T-PROXY/T-ADM on the VM | VM snapshot | operator |
| 12 | 3.2b authorization | DECISIONS | — | all of the above | §8 | — | **operator** |

## 11. Exact tests and evidence (this session)

| # | Test / command | Result | Label |
|---|---|---|---|
| E-1 | `git rev-parse HEAD origin/techi/development` | both `a6f7600…` | Verified |
| E-2 | Docker Hub tag API (Caddy, PostgreSQL, Alpine) | §3.1, §4.1 | Verified |
| E-3 | `apk policy zlib` in a throw-away container; v3.24 APKINDEX; Alpine secdb v3.24 | `1.4-r0` available, built 2026-11-06; fixes CVE-2026-4738 | Verified |
| E-4 | Grype v0.121.2 (SHA-verified), CI config, 7 images | §3.1, §4.2 | Verified |
| E-5 | throw-away `apk upgrade zlib` rebuild | 0 Critical (experiment removed, not adopted) | Verified |
| E-6 | `packages/maq-api/tests` on 18.7 trixie, bookworm, alpine | 518 passed each, 0 skipped | Verified (emulated amd64) |
| E-7 | 18.6 → 18.7 dump/restore into a new DB, schema/trigger/content equality, TRUNCATE refused | pass | Verified (disposable) |
| E-8 | in-place 18.6-bookworm → 18.7-bookworm / → 18.7-trixie | clean / collation mismatch | Verified (disposable) |
| E-9 | Ubuntu 24.04 `apt-cache policy` (age, rclone, s3cmd, awscli, restic); age changelog; OSV for age 1.1.1/1.3.2, rclone 1.60.1/1.76.0 | §5.1 | Verified |
| E-10 | `tests/test_backupctl.py` | 54 passed, 2 skipped (real age; Linux /dev/shm) | Verified (macOS) |
| E-11 | `TestR5GIdentityPolicy` against the **previous** `backup.py` | 10 of 11 fail (expected) | Verified |
| E-12 | `TestImagePinsHaveOneSource` + mutation of the edge pin | 3 pass; the mutation fails the test; file restored | Verified |
| E-13 | full `uv run pytest` | **1503 passed, 19 skipped** (was 1489 / 19; +14 new tests) | Verified (macOS arm64) |
| E-14 | `ruff check`, `ruff format --check`, `mypy` (113 files), `check_ci_policy.py`, `check_commit_hygiene.py` | clean / 291 formatted / no issues / 0 violations / 0 problems | Verified |
| E-15 | `gitleaks dir` and `gitleaks git` | no leaks | Verified |
| E-16 | CI on Ubuntu/Windows for the R5-G changes | — | **Not executed** (no push authorized) |
| E-17 | `compose-rehearsal.sh` with an 18.7 image | — | **Not executed** (native Linux + sudo; CI after the pin) |
| E-18 | real `age`, real S3, NPM, VM checks | — | **Blocked** |

Cleanup (Verified): every `r5g-*` container, volume and network was removed; the throw-away
Caddy image was removed; the image archives were deleted. The scan JSON stays only in the
session's scratch directory, outside the repository.

## 12. GO / NO-GO

| Decision | Verdict |
|---|---|
| Commit the R5-G local changes (step 1) | **GO once the operator approves** (local checks green; CI not yet run) |
| Pin PostgreSQL 18.7 | **NO-GO until** the variant decision (§4.4) and 2026-11-22 (alpine/trixie) or 2026-11-19 (bookworm, not recommended) |
| Caddy gate | **NO-GO**: no eligible fixed image yet; option C, with no waiver or bypass |
| Treat the Security workflow as PASS | **NO** (Caddy) |
| B-REH-1 / B-REV-1 / B-ADR-1 / host enrolment | **open**: operator gates (§8) |
| Phase 3.2b | **NO-GO** |
| Production deployment | **NO-GO** |
