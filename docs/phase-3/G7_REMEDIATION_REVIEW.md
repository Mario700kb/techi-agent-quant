# G-7 — Caddy CVE-2026-4738: Remediation Research

> **Recovered historical report (A2a.1 Stage 5).** Untracked original kept locally at `~/Techi-Multi-Agent-Quant/multi-agent-quant/docs/phase-3/G7_REMEDIATION_REVIEW.md` (SHA-256 `b6532aa30e3b6e2d9b3e897aba125a3ed4e6fdd323fd54bd9d008c5c2feb7cd1`). One vulnerability list was reduced under S4-D2 and is marked `[REDACTED: <category>]`. Later status: G-7 was closed on 2026-11-16 by D-59 (derived edge image, [DECISIONS.md](DECISIONS.md) D-59); this report's "G-7 OPEN" and Option C verdicts are historical. See [HISTORICAL_RECOVERY_NOTE.md](HISTORICAL_RECOVERY_NOTE.md).


- **Date:** 2026-11-16 · **Branch:** `techi/development` · **HEAD:** `db03163` (= origin)
- **Scope:** research only. **No waiver, no custom or derived image, no security-policy change,
  no application code change, no deployment, no commit or push.** Nothing in the repository was
  modified, apart from adding this untracked report.
- **Restriction respected:** the Grype gate (`--fail-on critical`, `security/grype-waivers.yaml`
  with `waivers: []`) is unchanged and was applied exactly as CI applies it.

## 1. Verdict

**No official Caddy or Nginx image passes the Critical gate today.** Every Alpine-based
candidate fails on the **same** finding, and the Debian (trixie) Nginx images fail on 18 Critical
`wont-fix` findings. The cause is the shared base image `alpine:3.24.4`, which ships
zlib 1.3.2-r1. The fixed zlib 1.4-r0 has been in Alpine `v3.24/main` since 2026-11-06, but no
official base or application image has been rebuilt with it yet.

| Decision | Verdict |
|---|---|
| Switch the edge/proxy to official Nginx now | **NO-GO**: it fails the same gate (Alpine) or a worse one (trixie); it would add switching cost for no security gain |
| Bump Caddy to 2.11.9 now | **NO-GO**: still Critical (same zlib), and not eligible under the 7-day rule before 2026-11-20 |
| Waiver, derived image, or `apk upgrade` layer | **not allowed** (operator restriction; R4) |
| **Option C: wait for the official rebuild, then bump Caddy** | **GO (recommended)**: lowest risk and lowest change; the monitoring procedure is in §7 |
| G-7 status | **OPEN, blocking for deployment** |

## 2. Method (reproducing the CI `image-caddy` job)

| Item | Value |
|---|---|
| Scanner | Grype **v0.121.2** `linux_amd64`, the CI pin: `GRYPE_URL`/`GRYPE_SHA256` from `.github/workflows/security.yml:26-27`. The downloaded tarball was checked against SHA-256 `9c8965ce…8f12` (OK) |
| Runtime | a throwaway `linux/amd64` container from the already-approved api base `python:3.13-slim-trixie@sha256:e48f59cd…ee9ed90` (emulated on an arm64 Mac); the binary, DB and config were mounted from the session scratch directory |
| DB | `grype db update` **had to succeed** (`GRYPE_DB_REQUIRE_UPDATE_CHECK=true`, `GRYPE_DB_VALIDATE_AGE=true`): schema v6.1.10, built **2026-11-16T06:30:54Z**, status valid |
| Config | `tools/ci/grype_waivers.py security/grype-waivers.yaml` gives `fail-on-severity: critical`, `ignore: []` (0 waivers), identical to CI |
| Target | `registry:<repo>@sha256:<index digest>` with `--platform linux/amd64` (and `linux/arm64` for parity), `--fail-on critical` |
| Exit code | `2` means the Critical threshold was reached (the same failure CI reports) |

## 3. Pinned image and the exact finding

| Item | Value |
|---|---|
| Pinned | `caddy:2.11.8-alpine@sha256:f6228111e5fafa1a5238258d0858e103f10599b8d1659a146e7726681a002bb9` (`compose.yaml:128`, `tests/edge/compose.edge-test.yaml:6`) |
| Platforms | linux/amd64 `84202bd39c87…`, linux/arm64/v8 `d48486623b15…` (+ arm/v6, arm/v7, ppc64le, riscv64, s390x), each with an attestation manifest |
| Distro | Alpine **3.24.3** |
| Critical | **zlib 1.3.2-r1, CVE-2026-4738, fixed in 1.4-r0** (the only Critical) |
| Other | 4 High, 9 Medium (amd64) |
| CI evidence | `image-caddy` failed with this finding on `a6f7600`, `73e8125`, `342796b` and `db03163` (Security runs 43857747429, 43887689643, 43901262576, 43910753360) |

## 4. Candidates: tags, digests, provenance, eligibility

The push dates are Docker Hub `tag_last_pushed`. D-06 (7-day rule) counts from the digest's
push. "Built" is `buildFinishedOn` from the image's SLSA provenance.

| Image (tag) | Index digest | linux/amd64 | linux/arm64 | Pushed | Built | 7-day eligible |
|---|---|---|---|---|---|---|
| `caddy:2.11.9-alpine` (= `2.11-alpine` = `2-alpine` = `alpine`) | `sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0` | `fc9cbc100585…` | `9ee998103a2b…` | 2026-11-13 | 2026-11-05 | 2026-11-20 |
| `caddy:2.11.9` (adds Windows images; **identical Linux images** to `-alpine`) | `sha256:4e2425f6009577e7c651010f16679c28f7d12df3e7b1914f941a7a3370746b3c` | `fc9cbc100585…` | `9ee998103a2b…` | 2026-11-13 | — | 2026-11-20 |
| `nginx:1.31.8-alpine` (mainline) | `sha256:fed7e14be83cbd2661a75cdc5b872d936cf155d46c327084d30b8df19ae88d72` | `697b0b156c70…` | `5e3f1baf6e65…` | 2026-11-13 | 2026-11-05 | 2026-11-20 |
| `nginx:1.30.6-alpine` (stable) | `sha256:901e593c95dc85f5a729f5765516321366ef4ac401821431d408897e95287d0a` | `bb8f722b4be0…` | `564a09935b00…` | 2026-11-13 | — | 2026-11-20 |
| `nginx:1.31.8-alpine-slim` | `sha256:4c734d33ee731135dc9f2349914a34551c920f4451fca8bb05bf5880eb9079e8` | `ec64c3fd6629…` | `809d5e3288a0…` | 2026-11-10 | 2026-11-05 | 2026-11-17 |
| `nginx:1.30.6-alpine-slim` | `sha256:e2355aa95529a7999dad94ddcb45a8768abf6fb0b204c93b1a3ffce477d7b893` | `95af6eee6124…` | `301e77a30f7f…` | 2026-11-10 | — | 2026-11-17 |
| `nginx:1.31.8` (= `1.31.8-trixie`) | `sha256:165ddde8751e75a1c907d24ef10d9f6deb08b57e0fe56caf67512486aff76d82` | `5cb45c657131…` | `089c73daf160…` | 2026-11-05 | — | yes (since 11-12) |
| `nginx:1.30.6` (= `1.30.6-trixie`) | `sha256:42c68eab6f7e22611786a9fe1d1c019e275c50185bd54b8f75dc2b9184322703` | `909063468649…` | `7741be97ccd7…` | 2026-11-05 | — | yes (since 11-12) |
| `alpine:3.24.4` (base, for the root cause) | `sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf` | — | — | 2026-11-08 | — | — |

**Provenance (verified):** every index carries BuildKit attestation manifests (provenance and SBOM)
for each platform; for the Nginx images, 8 attestations per index. The SLSA provenance names the
builder `https://github.com/docker-library` and the upstream source at a pinned commit:
- Caddy: `caddyserver/caddy-docker.git#d322e668…:2.11/alpine`;
- Nginx: `nginx/docker-nginx.git#6fabb4c9…:mainline/alpine` and `…:mainline/alpine-slim`.

These are Docker Official Images. No candidate was pulled into or run in the project; they were
scanned straight from the registry by digest.

**Architecture:** every candidate provides linux/amd64 (the on-prem Proxmox server, CI) and
linux/arm64/v8 (local Macs). The arm64 scans of `caddy:2.11.9-alpine` and
`nginx:1.31.8-alpine-slim` give **the same Critical** as amd64.

## 5. Scan results (amd64, same DB, CI config)

| Image | Distro | Critical | High | Medium | Low | Gate | Critical findings |
|---|---|---|---|---|---|---|---|
| `caddy:2.11.8-alpine` (**pinned**) | Alpine 3.24.3 | **1** | 4 | 9 | 0 | **FAIL** | zlib 1.3.2-r1 CVE-2026-4738 (fix 1.4-r0) |
| `caddy:2.11.9-alpine` | Alpine 3.24.4 | **1** | 3 | 9 | 0 | **FAIL** | the same |
| `nginx:1.31.8-alpine` | Alpine 3.24.4 | **1** | 3 | 4 | 0 | **FAIL** | the same |
| `nginx:1.30.6-alpine` | Alpine 3.24.4 | **1** | 3 | 4 | 0 | **FAIL** | the same |
| `nginx:1.31.8-alpine-slim` | Alpine 3.24.4 | **1** | 0 | 3 | 0 | **FAIL** | the same |
| `nginx:1.30.6-alpine-slim` | Alpine 3.24.4 | **1** | 0 | 3 | 0 | **FAIL** | the same |
| `nginx:1.31.8` (trixie) | Debian 13.7 | **18** | 152 | 111 | 19 | **FAIL** | 18 Critical base-package findings, **all Debian `wont-fix`** [REDACTED: CVE and package list of a non-adopted image; see the local original] |
| `nginx:1.30.6` (trixie) | Debian 13.7 | **18** | 152 | 111 | 19 | **FAIL** | the same 18 |
| `alpine:3.24.4` (base) | Alpine 3.24.4 | **1** | 0 | 3 | 0 | **FAIL** | zlib 1.3.2-r1 CVE-2026-4738: **the root cause** |

arm64 parity: `caddy:2.11.9-alpine` C=1/H=3/M=9 and `nginx:1.31.8-alpine-slim` C=1/H=0/M=3, both
with the same zlib Critical.

**Fix availability (verified):** Alpine's `v3.24/main/x86_64/APKINDEX` lists **`zlib 1.4-r0`**, built
2026-11-06. Caddy 2.11.9 and Nginx 1.31.8 were built on 2026-11-05, the day before; their 11-13
pushes are re-pushes of those builds. `alpine:3.24.4` (2026-11-08) still contains 1.3.2-r1.

## 6. Caddy versus Nginx for this deployment

Both meet the functional requirements. Neither is compliant today.

| Concern | Caddy (current) | Official Nginx |
|---|---|---|
| TLS on the LAN, internal CA (H3-C §7) | `tls internal` or files from the internal CA; TLS 1.3 default | `ssl_certificate` files from the internal CA; TLS 1.3 to configure |
| mTLS device certificates (OD-H3C-3) | `tls { client_auth … }` | `ssl_verify_client on` + `ssl_client_certificate`; CRL via `ssl_crl` |
| Reverse proxy, forwarding-header hygiene (T-PROXY-02) | implemented: `header_up X-Forwarded-For {remote_host}`, removes `X-Real-IP` / `X-Forwarded-Host` | `proxy_set_header X-Forwarded-For $remote_addr` (replace, never `$proxy_add_x_forwarded_for`), `proxy_set_header X-Real-IP ""` |
| SSE `/api/v1/stream`, WebSocket | streams by default | needs `proxy_buffering off`, `proxy_http_version 1.1`, and `Upgrade`/`Connection` headers for WebSocket |
| Security headers, body limit, unknown-Host refusal | implemented (`-Server`, HSTS, 1 MB, catch-all `abort`) | `server_tokens off`, `add_header … always`, `client_max_body_size 1m`, a `default_server` returning `444` |
| Log redaction (Authorization, Cookie, CSRF, Set-Cookie) | implemented (`format filter`) | a custom `log_format` that omits them (Nginx does not log request headers by default) |
| Non-root, read-only root, `cap_drop: [ALL]` (compose rules) | runs today as `10002:10002`, read-only, tmpfs `/data` `/config` | possible without a derived image: own config mounted read-only, `listen` ≥ 1024, `pid` and temp paths on tmpfs, entrypoint scripts bypassed. **Not yet verified** against `check_ci_policy` and T-SEC-C02 |
| LAN-only deployment | binds to the service-VLAN address only | the same |
| Attack surface | one static Go binary (`admin off`) | C, a mature hardened code base; `-slim` has fewer modules and the fewest findings (H=0) |
| **Switching cost** | none | new config; a rewrite of `tools/ci/edge-rehearsal.sh` and `tests/edge/`; compose and CI changes; `TestImagePinsHaveOneSource` extended; a D-06 review; ADR-0017 OD-H3-3 and docs |
| Maintenance | the official image follows the Caddy release cadence | the official image follows the Nginx mainline/stable cadence; `-slim` updates less often |

## 7. Recommendation: Option C with an explicit watch procedure

1. **Keep `caddy:2.11.8-alpine@sha256:f6228111…` pinned. G-7 stays open.** No waiver and no
   derived image.
2. **Watch daily** (read-only):
   - `caddy` tags on Docker Hub (`2.11-alpine`, `2-alpine`) for a **new index digest**;
   - `alpine:3.24` for a rebuild that contains zlib ≥ 1.4-r0.
3. **When a new official Caddy digest appears:** run the §2 procedure (pinned Grype, a fresh DB,
   amd64 **and** arm64). It qualifies only if it has **0 Critical** on both.
4. **The 7-day rule** starts at that digest's push (D-06). A tag re-push restarts the clock for
   the new digest.
5. **Then one change:**
   - bump `compose.yaml:128` and `tests/edge/compose.edge-test.yaml:6` together
     (`TestImagePinsHaveOneSource` enforces identical pins);
   - CI `image-caddy`, `compose-linux` and `edge-linux` must pass;
   - record it in DECISIONS.
6. **Fallback, only if the wait becomes unacceptable:** the official Nginx Alpine images
   (preferably `alpine-slim`) inherit the same base and qualify **at the same moment**, so they are
   **not** a faster path. A path independent of any proxy image is TLS inside `maq-api serve`
   (H3-C §7.2, option T4). That is an application code change outside this task's scope, and it
   would not clear the CI gate: Caddy is still scanned as the local/CI proxy.

**What G-7 blocks:** the CI Security workflow (the `image-caddy` job) and any deployment that
needs a TLS terminator (H3C-1). It does not block local development or H3-E (dashboard) work.

## 8. GO / NO-GO

| Item | Verdict |
|---|---|
| Change the Caddy pin today | **NO-GO**: no compliant digest exists |
| Switch to Nginx | **NO-GO**: no compliant official Nginx image exists; no security gain |
| Option C (watch, then a reviewed bump) | **GO**, pending operator approval of the watch procedure |
| Waiver, derived image or policy change | **not proposed, not allowed** |
| Deployment | **NO-GO** (G-7 open, among others) |

## 9. Evidence files (session scratch directory, not in the repository)

The Grype JSON for every image and platform, the verified Grype tarball, and the generated config
(`grype.yaml`: 0 waivers, fail-on critical). They were produced by a throwaway container and kept
outside the repository.

## 10. Stop

Research complete. **Waiting for the operator's approval.** Nothing was changed, committed or
pushed.
