# Phase 3.2a / M0 — Implementation Readiness Report (final review)

- Date: 2026-11-15. M0 initial pass and M0 final review, the same day.
- Authorization:
  - The operator approved **Phase 3.2a M0 only**.
  - The final review is documentation-only: record the Windows shim evidence, update this
    report, review and refine ADR-0015, and prepare decisions.
  - **M1–M8 are not authorized.** Cloud deployment is not authorized.
- Scope: read-only verification and documentation. **No change** to:
  - application source, dependencies, lockfiles or CI workflows;
  - databases, migrations, credentials, MT5 or the GitHub CLI default;
  - Docker images or containers (none pulled or created);
  - Git history (no commit, push, merge or PR).

  No AI inference was run, and nothing was installed.
- Repository `Mario700kb/techi-agent-quant`, branch `techi/development`.

---

## 1. Baseline and CI verification

| # | Check | Result | Evidence (final review, 2026-11-15) |
|---|---|---|---|
| 1 | Repository and branch | **PASS** | `origin` = `https://github.com/Mario700kb/techi-agent-quant.git`; branch `techi/development` |
| 2 | Local HEAD = remote HEAD | **PASS** | local, `@{u}` and `git ls-remote origin refs/heads/techi/development` are all `dbbe6efe7f90b692ab6a651c6199f8fb14b630fb` |
| 3 | Phase 3.1B closed | **PASS** | `dbbe6ef docs: close phase 3.1b with verified prerequisites` is on the remote |
| 4 | CI run `43654974158` | **PASS** | conclusion **`success`**, `headSha` = `dbbe6ef…`, all five jobs green. It is the most recent run on the branch |
| 5 | ADR statuses | **PASS** | 0013 **Proposed**, 0014 **Accepted**, 0015 **Proposed** (file headers and ADR index agree) |
| 6 | B1–B7 | **all OPEN** | re-confirmed in source during M0. No source change since `dbbe6ef` |
| 7 | Working tree | **as expected** | only the M0 documentation changes listed in §12; no unrelated changes existed, and none were touched |
| 8 | Existing migration files | 0001, 0002, 0003 only | `packages/maq-api/src/maq_api/db/migrations/versions/`. Migrations 0004–0009 exist only in documents |
| 9 | GitHub CLI targeting | **finding (unchanged)** | `gh repo set-default --view` → none set. Without an explicit repository, `gh` resolves to the **upstream** `Caesarcph/multi-agent-quant`. Every query here named `Mario700kb/techi-agent-quant` (`-R`, positionally for `gh repo view`, or full API paths). The default was **not** changed (decision M0-D1) |

## 2. Windows Codex shim — M0.2 **PASS** (evidence collected)

The evidence was **supplied by the operator** from the Windows host on 2026-11-15. It was not
inspected from the Mac. It can be reviewed independently through the hash and the supplied
content, which are recorded in full in the
[Windows guide, M0.2](../operations/phase-3-2a-windows-prerequisites.md#m02--read-only-inspection-of-the-codexcmd-shim-phase-32a--m0).

| Item | Value / finding | Basis |
|---|---|---|
| File | `codex.cmd`, 341 bytes, SHA-256 `C54DB6755E710C39703F7C37512F9E35ED41042D8080558D2B84B8D2694323C3` | operator-supplied |
| Transcription integrity | the supplied text with CRLF endings and a trailing CRLF is **exactly 341 bytes with that SHA-256** (the LF and no-trailing-newline variants do not match) | recomputed on the Mac |
| Origin of the content | byte-identical to npm `cmd-shim`'s template **before** commit `1c2f94cc1` (2026-06-19, "Fixed an issue with files named node.js on Windows"; in v9.0.2), with empty extra arguments (hence the double space) | `npm/cmd-shim` source at `1ca32a369` (old) and `HEAD` (new) |
| `endLocal & goto #_undefined_# 2>NUL \|\| title %COMSPEC% & …` | the generator's trick to suppress "Terminate batch job (Y/N)?" (npm/cli#969); not a modification | upstream comments |
| Program selection | an adjacent `%dp0%\node.exe` if present; otherwise `node`, resolved by cmd (current directory first, then `PATH`) | shim text |
| `PATHEXT` weakness | in this older layout the `.JS` removal happens inside `SETLOCAL` and is undone by `endLocal` before `node` is resolved. A `node.js` file in the working directory, or earlier on `PATH`, could then be run by Windows Script Host. This is our reading of the batch semantics and the upstream fix; **not tested on Windows**. Whether an adjacent `node.exe` exists is **unknown** | analysis |
| Entry point | `%dp0%\node_modules\@openai\codex\bin\codex.js` | shim text |
| Launch chain | at tag `rust-v0.169.0`, `codex.js` resolves `@openai/codex-win32-x64` → `vendor\x86_64-pc-windows-msvc\bin\codex.exe` and **spawns it as a child on Windows** (`stdio: inherit`, full env + `CODEX_MANAGED_*`). The tree is `cmd.exe → node.exe → codex.exe` | `openai/codex` source at the tag; the installed npm package was **not** verified against it |
| Argument forwarding | `%*`: raw arguments pass through cmd parsing (metacharacters, `%VAR%` expansion) — the "BatBadBut" class | shim text |
| Credentials | none visible; only path logic | supplied content |
| Earlier evidence | Codex CLI 0.169.0 and Claude Code 2.1.325 (native `.exe`) `--version` exit 0 with `shell=False`; timeout test: `shell=True` 19.2 s vs 3 s, `Popen` + `taskkill /T /F` 3.2 s, 0 leftover processes | operator-reported 2026-11-14 (D-47) |
| Not proven | sign-in, model access, real inference, timeout enforcement through the shim, cancellation | — |

### M2 implementation requirements (specified, not implemented)

Full text in [ADR-0015 §11–13](../adr/0015-local-security-foundation.md).

1. **Structured argv:** `Popen(list, shell=False)` only; no string command, `list2cmdline` or
   `cmd /c` on a provider path.
2. **No shell interpolation:**
   - fixed templates; variables only `{model}` (regex + allowlist; never starting with `-`) and
     an api-generated `{output_file}`;
   - the prompt only on stdin.
3. **`.cmd` handling — bypass the shim:**
   - (A) preferred: absolute `node.exe` + absolute `codex.js`;
   - (B) alternative: absolute native `codex.exe`;
   - fallback only: the shim under the strict allowlist, covering its path too. No spaces are
     allowed, and the mode is reported as degraded.
4. **`.exe` handling:** `claude.exe` is spawned directly.
5. **Explicit resolution:** absolute paths, plus SHA-256 and version, recorded at probe time;
   a mismatch gives `executable_changed`; no resolution at call time; `.ps1` refused.
6. **Paths with spaces:** safe in direct mode (MSVCRT quoting, no cmd); refused in fallback
   mode.
7. **Argument-injection protection:**
   - cmd never parses arguments in direct mode;
   - payload tests cover `&`, `|`, `^`, `%VAR%`, quotes and a leading `-`.
8. **Environment:**
   - an allowlist only;
   - never `NODE_OPTIONS`, `NODE_PATH` or other `NODE_*`;
   - never `MAQ_*` or provider, Binance or session secrets.
9. **Working directory:** an empty, api-owned directory (this also neutralises the `node.js`
   lookup hazard).
10. **Process tree:**
    - a suspended spawn, assigned to a Job Object (`KILL_ON_JOB_CLOSE`, no breakaway), then
      resumed;
    - `TerminateJobObject`, with `taskkill /T /F` as the fallback;
    - POSIX: `killpg`;
    - `communicate()` always with a timeout.
11. **Cleanup verification:**
    - job process list = 0, or `killpg(pgid, 0)` → `ProcessLookupError`;
    - otherwise `cleanup_incomplete`, CRITICAL, and the account is blocked;
    - the output file is removed in `finally`.
12. **No sensitive logging:** never the prompt, the environment, stdout payloads or
    credential-file contents. A test checks this.
13. **Windows regression tests** on `windows-latest`:
    - `.cmd` and `.exe` doubles with grandchildren;
    - a path with spaces;
    - injection payloads;
    - timeout and cancellation with 0 leftover processes;
    - the environment allowlist;
    - log capture.
14. **Host re-check after M2:** check 7 with the new runner against a harmless double, and
    `--version` for both CLIs. Never a prompt.
15. **M2 pre-check:** a read-only command (Windows guide) collects the absolute `node.exe`,
    `codex.js` and `codex.exe` paths and hashes. It runs only once M2 is approved.

## 3. ADR-0015 review findings

ADR-0015 was compared with:
- ADR-0014;
- PHASE_3_REVISED_ROADMAP;
- DATABASE_DESIGN;
- SECURITY_AND_RISK;
- CLOUD_SECURITY;
- CLOUD_DATABASE_MIGRATION;
- DOCKER_TOPOLOGY;
- CONFIGURATION_CENTER;
- DEPENDENCY_REVIEW_3_2A;
- the M0 initial report.

**The M0 draft had defects, and they are corrected in the revised ADR** (status still
**Proposed**):

| # | Area | Finding | Resolution in the revised ADR |
|---|---|---|---|
| R-1 | Migration order | the M0 draft's "swap 0004/0005" **does not work**: `credentials.created_by` → `operators` (DATABASE_DESIGN §3.3), so a credentials-first revision would reference a later table | §14: one-way dependencies; `credentials` and `config_audit_events` move into 0004 after the operator tables; no `operators → credentials` FK (§4 below) |
| R-2 | Audit table | the draft named a `credential_audit` table that does not exist in the design; the designed table is `config_audit_events` (DATABASE_DESIGN §3.6). Auth events need it from 3.2a, but it was planned in 0005 | §1 audit and §14: `config_audit_events` in 0004 |
| R-3 | Credential owner model | `credentials.owner_type` lists only `trading_connection` and `ai_account`; TOTP needs `operator` / `totp_secret` | §9: values added; partial unique index for one active TOTP secret |
| R-4 | TOTP enrolment | password-only enrolment had no window limit, so a stolen password could enrol an attacker's authenticator before the real operator does | §2: enrolment-only state limited to loopback/admin network and 24 h; then host `reset-mfa` |
| R-5 | TOTP brute force | no per-pre-auth-token attempt limit | §2: 5 attempts per token; failures count towards lockout |
| R-6 | Recovery-code strength | unspecified | §2: ≥ 50 bits each, Argon2id |
| R-7 | KEK outage versus login | not addressed. With mandatory TOTP, a KEK outage locks every operator out of the UI, a stronger effect than CLOUD_SECURITY §4.5 implies | §2/§10: TOTP fails closed; recovery codes (no KEK needed) remain; `admin create` refused while the store is unavailable; stated as a consequence |
| R-8 | B5 mapping | the draft closed B5 at M4. CLOUD_SECURITY §0 closes B5 by file secrets (D-32), which is M3 | blocker mapping: B5 at M3; the store is still needed before 3.3 stores credentials |
| R-9 | Codex launch | the draft assumed only "cmd parsing". The shim also has the cwd-first `node` lookup, the pre-fix `PATHEXT` weakness and a 3-level tree | §12: the shim is bypassed for provider calls (A/B); fallback strictly limited |
| R-10 | Child environment | `NODE_OPTIONS` (code injection into Node) not excluded | §11: `NODE_*` never passed |
| R-11 | Cleanup verification | the kill was specified, but its success was not verified | §13: job process count / `killpg` probe; `cleanup_incomplete` blocks the account |
| R-12 | Logging | no rule against sensitive command-line logging | §11: explicit list; test |
| R-13 | PostgreSQL 18 volume | DOCKER_TOPOLOGY mounts `pgdata` at `/var/lib/postgresql/data`; the official 18 image uses `PGDATA=/var/lib/postgresql/18/docker` and `VOLUME /var/lib/postgresql` | §15: mount `/var/lib/postgresql`; DOCKER_TOPOLOGY to be corrected in M6 |
| R-14 | Grype DB | `require-update-check` defaults to false, so a failed DB update falls back silently to a cached DB | §16: `GRYPE_DB_REQUIRE_UPDATE_CHECK=true`; fail-on/waiver policy |
| R-15 | Windows KEK mode check | POSIX mode checks do not apply on Windows | §10: warn-only for local development; `--behind-proxy` refused without the check |

**Areas reviewed and found consistent (with the corrections above):**
1. Session lifecycle (D-03, D-36).
2. CSRF/Origin (CLOUD_SECURITY §2.4).
3. Trusted-proxy boundary (§2.6, D-42).
4. Bind defaults (D-42).
5. Health/OpenAPI exposure (D-23, D-24, §2.7).
6. Envelope encryption (SECURITY_AND_RISK §4.1).
7. KEK lifecycle (CLOUD_SECURITY §4.3; OD-5).
8. Local Docker security (DOCKER_TOPOLOGY, T-IMG-*).
9. CI controls (D-45).
10. Rollback (DATABASE_DESIGN §5).

ADR-0014 is not contradicted: everything in ADR-0015 is local or CI work, and the cloud items
stay in 3.2b.

## 4. Migration dependency verdict

| Category | Content | Status |
|---|---|---|
| **Existing migration files** | 0001, 0002, 0003 | unchanged, and nothing in M0 touches them |
| **Confirmed dependency in the planned design** | `credentials.created_by FK operators`; `operator_sessions.operator_id FK operators`; `config_audit_events.actor_operator_id FK operators`; `trading_connections.*_credential_id FK credentials`; `ai_accounts.credential_id FK credentials` | from DATABASE_DESIGN §3 |
| **Proposed cloud amendment that creates the cycle** | `operators.totp_credential_id FK credentials` (CLOUD_DATABASE_MIGRATION §3, row 0004) together with `credentials.created_by FK operators` | a design-level cycle **and** a forward reference (0004 → a table in 0005). Not a failure: unimplemented |
| **Documentation inconsistencies** | (1) DATABASE_DESIGN still has `operators.totp_secret_ref` ("future"), while the cloud amendment adds `totp_credential_id`. (2) The roadmap places "0005 tables" in 3.2a and "0005 (rest)" in 3.3, but one revision cannot span phases. (3) `config_audit_events` is needed by 3.2a auth events but planned in 0005 | to be corrected when M0-D6 is approved |
| **Proposed order (ADR-0015 §14)** | **0004** `operator_auth` (3.2a/M5): `operators` → `operator_sessions` → `operator_recovery_codes` → `credentials` → `config_audit_events`. **0005** `config_center` (3.3): `trading_engines` → `trading_connections` → `ai_accounts` → `ai_account_tests`. 0006–0009 unchanged. No migration renumbered. No `operators → credentials` FK; the TOTP secret is found via `(owner_type='operator', owner_id, kind='totp_secret')` with a partial unique index | proposed (M0-D6) |

**Verdict:**
- The proposed order is **valid on a fresh PostgreSQL database**: every FK points to a table
  created earlier, there are no cycles and no `ADD CONSTRAINT` is needed.
- It is valid on **SQLite**: create-only operations, and partial indexes are supported.
- It is **compatible with the copy rehearsal**:
  - the copy runs at source revision 0003 into an empty target at 0003 (D-37), then
    `upgrade head` creates empty 0004+ tables;
  - later copies have a topological order;
  - the `config_audit_events` hash chain is copied verbatim and re-verified.
- It replaces the M0 draft's swap proposal.

## 5. Credential-store sequencing

**Question:** must the encrypted credential-store core precede TOTP enrolment? **Yes, the crypto
code must.**
- A TOTP secret cannot be hashed: the server must recompute codes.
- The design requires the secret to be encrypted by the credential store (CLOUD_SECURITY §2.1).

The credentials *table* does not need to precede `operators`.

| Aspect | Consequence of "crypto core (M4, schema-free) → auth + tables (M5)" |
|---|---|
| Authentication | password and sessions need no KEK. TOTP enrolment and verification do, so mandatory TOTP is real from the first M5 commit and no TOTP-less interim mode exists |
| Encryption-key initialization | bootstrap order `secrets init` → `admin create` → login → enrolment, enforced: `admin create` refuses while the store is unavailable |
| Recovery | KEK loss makes TOTP secrets unrecoverable. Recovery codes (Argon2, no KEK) bridge the gap, then host `reset-mfa` and re-enrolment. `rotate-kek` includes TOTP rows. A DB restore needs the matching KEK version |
| Database FKs | one-way: `operators ← credentials`; no cycle (§4) |
| Local development | each developer runs `secrets init --out <git-ignored path>`; tests use a temporary-directory KEK; on Windows the POSIX mode check is replaced by a warning (local only) |
| Secret storage | in 3.2a only TOTP secrets (and test rows) are stored, through authenticated enrolment within the enrolment window. No user credential is stored and no credential route is mounted |
| Failure behaviour | KEK unavailable → TOTP and enrolment fail closed; sign-in only with recovery codes, audited as CRITICAL; the KEK becomes availability-critical for UI logins (stated in ADR-0015 Consequences) |

**Milestone reorder: justified.** The proposed boundaries are in §9. The change against the
Phase 3.1B closure plan: the crypto core moves before operator auth, and the tables move into
0004. This is a **proposal**. PHASE_3_REVISED_ROADMAP (accepted with ADR-0014) and
DATABASE_DESIGN / CLOUD_DATABASE_MIGRATION are **not** edited until the operator approves
M0-D6.

## 6. Dependency and security review (re-verified)

Sources checked on 2026-11-15, all read-only:
- the PyPI JSON and Integrity (provenance) APIs;
- OSV.dev;
- GitHub releases, refs and contents;
- Docker Hub tags;
- `docker-library/postgres`;
- postgresql.org (security page and 18.7 release notes);
- `nodejs.org/dist/index.json`.

The 7-day cutoff is **2026-11-08**. Nothing was installed, pulled or executed. The only
release files fetched were the gitleaks and Grype `checksums.txt` text files.

### 6.1 Python packages

| Package | Candidate (upload) | Py 3.11/3.13 · Linux/Windows | OSV at candidate | Provenance (PyPI Integrity API) | Age |
|---|---|---|---|---|---|
| `cryptography` | 50.0.2 (2026-09-30) | ✅ `cp311-abi3`; `manylinux` x86_64, `win_amd64` | 0. Floor `>=50.0.2` (CVE-2026-69247 fixed in 50.0.0; -69248/-69249 fixed in 49.0.0) | attestation present: GitHub `pyca/cryptography`, `pypi-publish.yml` | ✅ |
| `argon2-cffi` | 25.1.0 (2025-06-03) | ✅ pure Python | 0 | attestation present: `hynek/argon2-cffi`, `pypi-package.yml` | ✅ |
| `argon2-cffi-bindings` | **26.1.0** (2026-08-20); 26.2.0 (2026-11-13) | ✅ `cp310-abi3` | 0 / 0 | 26.1.0 attestation present: `hynek/argon2-cffi-bindings`, `wheels.yml` | 26.1.0 ✅; 26.2.0 ❌ until 2026-11-20 |
| `cffi` | 2.1.1 (2026-08-03) | ✅ | 0 | **none** for the sampled wheel (HTTP 404) | ✅ |
| `pycparser` | 3.12 (2026-10-22) | ✅ | 0 | **none** for the sampled wheel (HTTP 404) | ✅ |
| `pip-audit` | 2.10.1 (2026-06-10) | ✅ pure Python | 0 | attestation present: `pypa/pip-audit`, `release.yml` | ✅ |

Notes:
- **Provenance:** we retrieved the attestation **metadata**; we did not verify the Sigstore
  bundles cryptographically. PyPI verifies attestations at upload.
- **Hashes:** per-file SHA-256 for every package is recorded by `uv lock` at M4/M5 and was not
  invented here.

### 6.2 `pip-audit` placement (M0-D2)

| Criterion | Dev group (approved in P3) | **Isolated CI tool (recommended)** |
|---|---|---|
| Dependency isolation | adds ≥ 8 direct requirements that are not in `uv.lock` today (`CacheControl[filecache]`, `cyclonedx-python-lib`, `pip-api`, `pip-requirements-parser`, `requests`, `tomli`, `tomli-w`, `platformdirs`) plus their transitive packages to the developer environment and `requirements-dev.txt` | none in `uv.lock`; never in the application, the images or developer installs |
| Exact pinning | `uv.lock` | a CI-only requirements file with exact versions |
| Hash verification | `uv.lock` hashes | `--require-hashes` on install |
| Reproducibility | locked | locked by the hash file; updates reviewed (a Dependabot `pip` entry would be a later CI change) |
| Audit command | `uv export --frozen` → `pip-audit --disable-pip --require-hashes --strict -r <file>` (flags confirmed in pip-audit 2.10.1 `--help`) | same |
| Run-time data | the advisory service is queried live; results depend on the date (recorded) | same |

The exact transitive set is **UNKNOWN** until resolution at M1. M0 ran no resolver.

### 6.3 CI binaries and actions

| Tool | Candidate | Authenticity / integrity (verified) | Advisories | Age |
|---|---|---|---|---|
| `gitleaks` binary | v8.30.1 (2026-03-21), commit `83d9cd68…` (lightweight tag, unsigned) | no signature or attestation published. `checksums.txt` SHA-256 = GitHub asset digest `061476c2…2fae`; `linux_x64.tar.gz` `551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb` in both | OSV 0 | ✅ |
| Grype via `anchore/scan-action` (approved) | action v7.4.2 (latest, 2026-08-28) @ `27805bf3b4e84b4a5c980df22ed233c00390a439` | the action's built-in default is **Grype v0.118.0**. It fetches `install.sh` from the Grype repository **by tag** (mutable) and checks the binary against the same release's `checksums.txt`; cosign is off by default | OSV 0 | ✅ |
| Grype binary (alternative, M0-D3) | v0.121.2 (2026-11-05) @ `82d7a0ea…` | `checksums.txt` SHA-256 = GitHub asset digest `031a06d6…fc65`; `linux_amd64.tar.gz` `9c8965ced9df657e5e851c14021bae838802f711edd7a48f9bc3c923a8d28f12` in both; a Sigstore bundle exists for `checksums.txt` (verifying it would need `cosign`, which is not approved) | OSV 0 | v0.121.2 ✅; v0.121.3 ❌ (2026-11-09) |
| Grype DB (run time) | `grype.anchore.io/databases` | at v0.121.2: auto-update on, age validation on (≤ 5 days), checksum validation on; **`require-update-check` off** by default | — | n/a (data) |
| Docker Buildx | runner-provided (upstream latest v0.39.0, 2026-11-11) | not independently verifiable; record `docker buildx version` per run | — | not controllable |

**Grype recommendation (M0-D3, needs approval):** the SHA-256-pinned binary v0.121.2. It removes
the mutable-tag installer path. If the approved `scan-action` route is kept instead, M1 must set
`grype-version: v0.121.2`; otherwise Grype v0.118.0 runs. Either way, set
`GRYPE_DB_REQUIRE_UPDATE_CHECK=true` and `--fail-on critical`, with expiring, reviewed waivers.

### 6.4 PostgreSQL (M0-D4)

| Item | Value |
|---|---|
| Major | 18 (current major). psycopg 3.3.9 (locked) is past 3.2.8, which added PG 18 libpq support. SQLAlchemy 2.1.8 and Alembic 1.20.1 are locked. Server compatibility is **to be proven** by T-DB-C01/C02 |
| `18.7-bookworm` | pushed 2026-11-12; index digest `sha256:ece55f7868da684e400f82f1030a050718adbdd65c23aa500c486f6e2950dc0f`; amd64 + arm64/v8. Same digest as `18-bookworm` today |
| `18.6-bookworm` | pushed 2026-11-05; index digest `sha256:f1ea2a1a4fb7b68d4836be1fdcb8a6466a89b072158bf9d97663600538c294c5`; amd64 + arm64/v8 |
| Advisories (re-counted from the postgresql.org security table, unique CVE IDs) | **52 CVEs list 18.7 as the fix**, and all 52 list major 18 as affected, so 18.6 is affected. CVSS: 32 at 8.8, 35 ≥ 8.0, maximum 8.8. Components: 43 core server, 3 contrib, **6 client tools** (`pg_dump`, `pg_restore`, `reindexdb`, `vacuumdb`, `pg_basebackup`). Privileges: 44 PR:L, 3 PR:H, **5 PR:N** (CVE-2026-120145 logical replication, UI:R; CVE-2026-116322 pre-auth cancel spinlock leak, availability 5.3; CVE-2026-116330 and CVE-2026-116314 `pg_dump`/`pg_restore` archive handling, UI:R; CVE-2026-16240 `pg_basebackup`, 3.7) |
| Applicability — **M1 CI service** | an ephemeral container with test data and no untrusted client; only the test suite connects. The server CVEs need a DB role (PR:L) or a crafted replication/archive input that CI never processes. **Low.** The exception criterion "confirmed applicability" is **not** met for CI |
| Applicability — local Compose (M6), backups (3.2b), production | **material.** The backup and restore path (D-38, restore drills) uses `pg_dump`/`pg_restore`: CVE-2026-116330 (8.8), CVE-2026-116314 (8.8) and CVE-2026-116318 (8.8). Any SQL-injection path in the app reaches the PR:L server CVEs. **18.6 must not be used for these** |
| Image layout change | from 18 on: `PGDATA=/var/lib/postgresql/18/docker`, `VOLUME /var/lib/postgresql` (docker-library Dockerfile). DOCKER_TOPOLOGY's `/var/lib/postgresql/data` mount must change in M6 |

**Recommendation:**
- Do **not** pin an image merely because it is newer, and do **not** use the exception now.
- 18.7 meets the 7-day rule on **2026-11-19**. Pin the `18.7-bookworm` digest as re-read on
  that date, provided no newer advisory affects 18.7.
- If M1 is approved before then, either wait for that date, or use 18.6 **for the ephemeral
  CI service only**, documented, with a mandatory move to ≥ 18.7 before M6.
- 18.6 must never be used in Compose, backups or production.

### 6.5 Additional container images (M0-D5)

| Image | Needed by | Strictly necessary? | Recommendation | Candidate (Docker Hub, 2026-11-15) |
|---|---|---|---|---|
| `python:3.13-slim-bookworm` (Docker Official Image) | M6 api and backup images | **yes** (runtime base) | approve; pin by digest at M6 | pushed 2026-11-05; amd64 + arm64 |
| `node:<LTS>-bookworm-slim` (Docker Official Image) | M6 dashboard build stage | **avoidable**: build `dashboard/dist` in the existing CI dashboard job (which uses the runner's Node; there is no `setup-node`) and copy the artifact in. But T-IMG-01 ("builds from a clean checkout with `npm ci`") assumes an in-image build | approve for the build stage only (never in the runtime stage) to keep T-IMG-01; LTS line chosen at M6 (current LTS lines: 26 "Lithium", 24 "Krypton", 22 "Jod"; their latest security releases are dated 2026-11-10/11, which is < 7 days) | `node:24-bookworm-slim` pushed 2026-11-11 |
| `uv` | M6 build stage | **avoidable as a separate image**: the official `ghcr.io/astral-sh/uv` image (digest), or the `uv` release binary with SHA-256 (as for gitleaks). One of the two is needed | the official image, digest-pinned, at the version matching CI (the CI `setup-uv` step does not pin a uv version today) | latest uv 0.13.8 (2026-11-12, < 7 days); 0.13.7 (2026-11-03) |
| `caddy` (Docker Official Image) | M6 proxy; T-PROXY-02/03 | necessary only if T-PROXY-02/03 run in 3.2a. CLOUD_OPERATIONS §7.3 schedules Caddy for 3.2b | approve `caddy:2-alpine` **for local use** in 3.2a (digest-pinned), **or** move T-PROXY-02/03 to 3.2b; T-PROXY-01 is app-level and needs no proxy | `2-alpine` pushed 2026-11-13 (< 7 days) |
| `busybox` | T-SEC-C02 procedure (CLOUD_SECURITY §4.6) | **not necessary**: the test needs only `sh`, `stat`, `cat`, `wc`, which the approved `postgres` (or the `python`) image provides. The Caddy healthcheck's "busybox `wget`" is the busybox inside the Alpine-based Caddy image, not a separate image | do not add; amend the T-SEC-C02 procedure to use an approved image | — |

No image was pulled. Digests are read and pinned when each image is first used.

## 7. Decision register (M0-D1 … M0-D8)

`M0-Dn` corresponds to the operator brief's D1–D8. The prefix avoids confusion with
DECISIONS.md D-01 … D-47. **No entry is approved by this report.**

| ID | Topic | Current proposal | Recommended choice | Evidence | Security implications | Alternatives | Operator approval needed |
|---|---|---|---|---|---|---|---|
| **M0-D1** | GitHub CLI default repository | none set; explicit `-R` rule | operator runs `gh repo set-default Mario700kb/techi-agent-quant` once; scripts and instructions keep naming the repository explicitly | §1 #9: implicit resolution → upstream `Caesarcph/multi-agent-quant` | without it, a PR, ruleset or run query could target the upstream project | keep the explicit-only rule (works, but is error-prone) | **yes** (operator action; not done here) |
| **M0-D2** | `pip-audit` isolation | P3: dev group | **isolated CI tool**: exact version, `--require-hashes` install into a throwaway venv, audit of the `uv export` requirements with `--disable-pip --require-hashes --strict` | §6.2; PyPI attestation present for pip-audit 2.10.1 | keeps ≥ 8 new packages (plus transitive ones) out of the application and developer graph; the tool still runs pinned and hash-verified | dev group as approved (simpler; larger graph) | **yes** (changes the P3 placement) |
| **M0-D3** | Grype installation | P3: `anchore/scan-action` (SHA-pinned) | **SHA-256-pinned `anchore/grype` v0.121.2 binary** + `GRYPE_DB_REQUIRE_UPDATE_CHECK=true` + `--fail-on critical` + expiring waivers | §6.3: default v0.118.0; tag-fetched `install.sh`; checksums cross-checked | removes the mutable-tag installer path (the Trivy attack class); the DB update fails closed | keep `scan-action@27805bf…` **with** `grype-version: v0.121.2` (approved route, weaker install path) | **yes** (the binary is a change of mechanism; not silently replaced) |
| **M0-D4** | PostgreSQL version policy | "major chosen in 3.2a; digest" | **major 18**; pin `18.7-bookworm` by digest on or after **2026-11-19**; never 18.6 outside ephemeral CI; no exception now | §6.4: 52 CVEs, applicability per use, digests, platforms, PG18 volume change | CI risk is low with 18.6; backups and production risk is material (client-tool CVEs), hence ≥ 18.7 before M6 | 17.12 (same fixes, older major; no benefit found); use the exception now (not justified for CI) | **yes** |
| **M0-D5** | Additional images | not in P3 | approve `python:3.13-slim-bookworm`, a `node` LTS slim image (build stage only), `ghcr.io/astral-sh/uv` and `caddy:2-alpine` (local 3.2a use), all digest-pinned; **do not** add `busybox` (use the approved `postgres` image for T-SEC-C02) | §6.5 | each image adds supply-chain surface. Official images only; digest pins; Dependabot `docker` ecosystem in M6 (a CI change, later) | build the dashboard outside the image (drops Node; conflicts with T-IMG-01); `uv` release binary instead of its image; defer Caddy (and T-PROXY-02/03) to 3.2b | **yes** (before M4 for T-SEC-C02, before M6 for the rest) |
| **M0-D6** | Milestone and migration ordering | 3.1B plan: auth (0004) before credentials (0005); M0 draft: swap (**flawed**) | **M4 schema-free crypto core → M5 auth + 0004 `operator_auth` containing `operators`, `operator_sessions`, `operator_recovery_codes`, `credentials`, `config_audit_events`; 0005 `config_center` = 3.3; no `operators → credentials` FK** | §4–5; DATABASE_DESIGN §3.1/3.3/3.6; CLOUD_DATABASE_MIGRATION §3 | mandatory TOTP from the start; no FK cycle; a clean copy order; the KEK becomes login-critical (mitigated by recovery codes) | keep both FKs with a deferred/ALTER constraint (rejected); ciphertext columns on `operators` (rejected) | **yes**. On approval, amend DATABASE_DESIGN §2–3, CLOUD_DATABASE_MIGRATION §3 and the roadmap row for 3.2a |
| **M0-D7** | 7-day security-fix exception | ADR-0015 draft: narrow exception | **adopt the nine criteria in ADR-0015 §16**: verified advisory, specific affected version, confirmed applicability per use, verified fixed release, trusted origin, digest/hash integrity, documented approval per artifact, rollback plan, expiry at day 7; never automatic | §6.4 shows the criteria working: for CI, applicability is not met, so no exception | prevents both a pinned vulnerable version and a rushed, unverified "security" release | no exception (always wait), or a blanket exception for "security releases" (rejected: automatic) | **yes** |
| **M0-D8** | ADR-0015 acceptance | Proposed | keep **Proposed** until the operator has reviewed the revised text. Acceptance may come before M2 (it governs M2–M7) or at M8 | §3 review findings R-1 … R-15 | accepting fixes the security design that M2–M7 implement | accept now; accept with amendments; accept per section | **yes** |

## 8. B1–B7 status

**All seven remain OPEN.** No source change was made. Proposed closure:

| Blocker | Milestone |
|---|---|
| B7 | M2 |
| B3 (Host/Origin), B4, B5 (`*_FILE`), B6 | M3 |
| B1, B2 (enforcement), CSRF | M5 |

Mandatory security review R2 after M5. Cloud deployment stays blocked until B1–B6 are closed
and reviewed, and 3.2b is separately approved.

## 9. Proposed M1–M8 boundaries (revised; each needs separate approval)

| M | Milestone | Content | Dependencies added | Closes |
|---|---|---|---|---|
| M1 | CI security pipeline | PostgreSQL service job + migration round-trip (M0-D4); `pip-audit` (M0-D2); `gitleaks` binary (SHA-256); Grype (M0-D3); `npm audit`; ruff `S` | `pip-audit` (isolated or dev group) | — |
| M2 | Safe CLI runner | ADR-0015 §11–13; M2 pre-check output first | none (ctypes) | **B7** |
| M3 | Exposure hardening | `*_FILE` settings; bind policy + `--behind-proxy`; Host + Origin; trusted proxies; docs off; `/livez`; route permission classification | none | **B3** (Host/Origin), **B4**, **B5**, **B6** |
| R1 | Review (recommended) | M2 + M3 | — | — |
| M4 | Crypto core (schema-free) | `KekProvider` (file); AES-GCM envelope + AAD; fingerprint; `secrets init/status/export-recovery/import-recovery`; T-SEC-C02 on Linux CI with an approved image; T-KEK-01/02/04 | `cryptography` | — |
| M5 | Operator auth + security tables | migration **0004** (§4 order); Argon2id; sessions; mandatory TOTP with enrolment window, replay and attempt limits; recovery codes; CSRF; rate limits; audit chain; admin CLI; `rotate-kek` over rows (T-KEK-03/05); dashboard login; `/health` and data routes behind auth | `argon2-cffi` | **B1**, **B2**, CSRF part of B3 |
| R2 | **Security review (mandatory)** | M2–M5, before M6 | — | review of B1–B7 |
| M6 | Docker foundation (local) | Dockerfiles, Compose (PostgreSQL 18 volume at `/var/lib/postgresql`), `.dockerignore`, Caddyfile per M0-D5 | base images (M0-D5) | re-verifies B4 |
| M7 | SQLite → PostgreSQL tooling | `db copy` + validation; T-MIG-05 rehearsal on a privately transferred P4 copy | none | — |
| M8 | Close-out | 3.2a report; ADR-0015 for acceptance if not accepted earlier | — | — |

## 10. Security acceptance criteria for Phase 3.2a

- [ ] No `shell=True`, `list2cmdline` or `cmd /c` on provider paths. Codex is launched without
      the shim. Tree kill and cleanup verification pass on Linux and Windows CI and in the host
      re-check.
- [ ] The public route list is exact; every other route answers 401 without a session.
- [ ] No session without TOTP. Replay refused. Attempt limits enforced. Enrolment window
      enforced. Recovery codes single-use. No bypass flag.
- [ ] Every non-GET is Origin- and CSRF-checked; an unknown Host gets 400.
- [ ] Bind, proxy and worker refusals as in ADR-0015 §6.
- [ ] Docs and OpenAPI give 404 unless explicitly enabled on loopback.
- [ ] `*_FILE` settings fail closed. No secret in `docker inspect`. T-SEC-C02 recorded on Linux.
- [ ] KEK failure modes fail closed (T-KEK-01..05). No route returns a value, ciphertext or
      nonce.
- [ ] Migrations round-trip on SQLite and PostgreSQL 18; no FK cycle; `db copy` validation
      passes.
- [ ] CI: SHA-pinned actions, digest-pinned images, SHA-256-verified binaries. Grype DB update
      check fails closed. No critical finding without an expiring waiver.
- [ ] `BROKER_WRITES_LOCKED = True`; `tests/test_execution_lockdown.py` passes without the
      `simulated_broker_writes` fixture.
- [ ] No paid AI call during 3.2a.

## 11. Remaining risks and uncertainties

**Architecture decisions pending:** M0-D2 … M0-D8 (§7). The planning documents
(DATABASE_DESIGN, CLOUD_DATABASE_MIGRATION, roadmap row 3.2a, DOCKER_TOPOLOGY) keep their
known inconsistencies until M0-D6 and M0-D5 are decided.

**Dependency uncertainties:**
- the `pip-audit` transitive set (UNKNOWN until resolution);
- no PyPI attestation for `cffi`/`pycparser` (hash-pinned through the lock);
- Sigstore bundles not cryptographically verified;
- Buildx is unpinnable;
- Node, `uv` and Caddy have only < 7-day candidates today;
- the PostgreSQL 18 server compatibility is unproven until T-DB-C01/C02;
- the installed npm Codex package is not verified against the GitHub tag that was read.

**Windows:**
- whether an adjacent `node.exe` exists is unknown (M2 pre-check);
- the `PATHEXT` analysis is untested on Windows;
- the PowerShell commands are not machine-validated;
- the P4/P7/M0.2 evidence is operator-supplied.

**Process risks:**
- the GitHub ruleset P6 is still not exercised by a real protected operation;
- `gh` resolves to the upstream repository by default (M0-D1);
- the M0 documents are uncommitted.

## 12. Documentation files changed by M0 (initial pass + final review)

| File | Change |
|---|---|
| `docs/adr/0015-local-security-foundation.md` | **new**; revised in the final review (status **Proposed**) |
| `docs/adr/README.md` | one row: ADR-0015 Proposed |
| `docs/phase-3/PHASE_3_2A_M0_REPORT.md` | **new**: this report (final review) |
| `docs/operations/phase-3-2a-windows-prerequisites.md` | M0.2 section: evidence recorded (PASS), independent review, the command kept for re-runs, the M2 pre-check command; one P7 line updated |
| `docs/phase-3/DEPENDENCY_REVIEW_3_2A.md` | one status line pointing to this report |

No file outside `docs/` changed (§13).

## 13. Validation (final review)

All checks are read-only, run on 2026-11-15.

| Check | Method | Result |
|---|---|---|
| Documentation links | relative links and `#anchors` (GitHub slug rules) | changed files: **21 links, 0 broken**; all of `docs/phase-3`, `docs/adr`, `docs/operations`: **74 links, 0 broken** |
| ADR numbering and status | file names + headers + index | 0001–0015 contiguous; 0013 **Proposed**, 0014 **Accepted**, 0015 **Proposed**; index has one 0015 row (Proposed) |
| Decision references | every `D-nn` cited in ADR-0015 and this report looked up in DECISIONS.md | all 16 cited IDs exist (D-01, D-03, D-04, D-21, D-22, D-23, D-24, D-31, D-32, D-36, D-37, D-38, D-42, D-44, D-45, D-47); M0-D1 … M0-D8 defined once (§7); no stale `OD-M0-n` references remain |
| Shim transcription | the `bat` block in the Windows guide, CRLF | **341 bytes, SHA-256 equals** `C54DB675…2694323C3` |
| Source / dependency / CI | `git status`; `git diff --quiet` on `packages`, `agents`, `services`, `scripts`, `tools`, `config`, `dashboard`, `uv.lock`, `requirements*.txt`, `pyproject.toml`, `.github` | only the 5 documentation files of §12; everything else **untouched**; HEAD still `dbbe6ef`; `BROKER_WRITES_LOCKED: Final = True` |
| Secrets | `gitleaks dir` (8.30.1, already installed locally) over the two new files and the tracked diff; grep for e-mail, home-path, key and token patterns | **no leaks found**; the only pattern hits are the repository name `Mario700kb/techi-agent-quant` |
| Docker / installs | — | no image pulled, no container created, nothing installed |
| Tests | not run: no code changed | — |

## 14. M0 final review verdict

Separate decisions:

| Decision | Verdict |
|---|---|
| **A. M0 evidence collection** | **COMPLETE.** M0.1 baseline PASS; **M0.2 shim evidence PASS** (operator-supplied, transcription hash-verified, origin identified); M0.3 dependency evidence recorded with verified values and explicit UNKNOWN/PENDING items |
| **B. M0 documentation** | **COMPLETE.** ADR-0015 revised (R-1 … R-15); decision register prepared; migration verdict recorded |
| **C. Architecture acceptance** | **NOT YET.** ADR-0015 **Proposed**; M0-D2 … M0-D8 await the operator; the planning documents stay inconsistent until M0-D6 |
| **D. M1 implementation authorization** | **NOT AUTHORIZED.** M1 depends on M0-D2, -D3, -D4 and -D7 |
| **E. Cloud deployment** | **NOT AUTHORIZED / NOT READY.** B1–B7 open; no image, stack or VM |

**M0 FINAL REVIEW — CONDITIONAL PASS**

Conditions, all operator decisions; none of them is missing evidence:
1. Decide M0-D6 (migration and milestone order). Until then the architecture question this
   milestone was meant to settle has a verified recommendation but no decision, and the
   planning documents contain the known inconsistencies of §4.
2. Decide M0-D2, M0-D3, M0-D4 and M0-D7, which M1 needs.

When these are recorded, M0 becomes a **PASS** without further evidence work. M0-D1, M0-D5 and
M0-D8 are needed later (before PR work, M4/M6, and M2–M8 respectively) and do not hold M0 open.

STOP — Awaiting operator review. No commit, no push, no M1 implementation.
