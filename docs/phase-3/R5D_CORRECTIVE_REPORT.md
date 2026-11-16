# R5-D — Corrective engineering report (2026-11-16)

Corrects the R5-C review findings in the uncommitted R5-B tree. **No commit, push,
deployment, Linode or NPM change, real-database access, broker write, paid AI call or waiver.**
`BROKER_WRITES_LOCKED: Final = True` (`packages/maq-core/src/maq_core/safety.py:46`); lockfiles
unchanged. Baseline HEAD `26f8cdc` is unchanged; the tree has 18 modified and 24 new paths.

## 1. Findings and resolutions

| ID | Finding (R5-C) | Resolution | Regression tests |
|---|---|---|---|
| **P0-1** | a real public address range in a test (public repository) | replaced by RFC 5737; preflight "private" now means RFC 1918/ULA (Python's `is_private` also accepts documentation ranges); a scanner refuses any globally routable IPv4 literal in R5 paths (repository text only; runtime unaffected; no deny-list that would repeat the address) | `tests/test_public_ip_hygiene.py` (48), `test_preflight.py` |
| **P1-1** | new tests broke `Tests (windows-latest)` (required on `main`) | no import-time POSIX call; `tests/markers.py` (`posix_only`, `posix_shell`) on POSIX-only parts only; fake `age`/`docker`/`grype` run through `sys.executable` (no shebang, no PATH lookup); mode asserts guarded; symlink optional; merged-Compose tests skipped on Windows (Linux target) while static overlay tests still run | collection with `os.getuid/getgid/geteuid` removed: 1479 collected, 0 errors. **Windows execution: PENDING GitHub CI** |
| **P1-2** | retention could delete the only valid set | sets are verified (SHA-256, age structure, anchor, regular files, names bound to the set's stamp); invalid sets never count and are **never deleted**; keep = newest N *valid* + valid within D days; a file claimed by two manifests blocks deletion; re-verify right before deleting; dry run default unchanged | `TestR5DHardening` in `test_backupctl.py` (corrupt recent + one valid old; only-valid count; cross-set manifest; names bound to stamp; symlinked member) |
| **P1-3** | web enrolment relied on a client address that NPM's X-Real-IP trust lets a client choose | (a) **new, found in R5-D:** behind the proxy a forwarded `127.0.0.1` counted as loopback = admin network, even with `TECHI_ADMIN_NETWORKS` empty. Fixed: `AuthService(loopback_is_local=False)` when `behind_proxy`. (b) host enrolment `maq-api admin enrol-totp` (password + lockout, code claimed once, recovery codes, all sessions revoked, audit `channel: host_cli`, interactive TTY only), **gated by `HOST_TOTP_ENROLMENT_ACTIVATED: Final = False`** → activation BLOCKED (ADR-0015 amendment). (c) cloud keeps `TECHI_ADMIN_NETWORKS` empty; preflight warns otherwise; SSH-tunnel runbook withdrawn; false claims corrected | `test_host_enrolment.py` (12): gate, non-TTY, wrong password (counted, persisted, nothing stored), unknown user, wrong code, closed window / enrolled / locked, full flow + replay refused, forwarded loopback refused through a trusted proxy. Edge rehearsal step 6 |
| P2-1 | promote left no `techi` DB if the 2nd rename failed | the parked live DB is renamed back at once; if that fails, the exact manual SQL is given; nothing dropped | `test_restore_promote.py` (+2) |
| P2-2 | backup staging not tied to Compose's `TECHI_BACKUP_DIR`; no tmpfs check | `techi-backupctl staging --env-file` (private, tmpfs, empty) runs before any dump, in dry runs too; no separate override | `test_backupctl.py::test_staging_check`; `test_deploy_kit.py` (real tmpfs case runs on Linux CI; also executed in a Linux container, §3) |
| P2-3 | signature optional; shipped archive never scanned | `build --scan-with grype` scans the built image (Critical → no manifest, no archive); `verify` needs a signature (`--allow-unsigned` = CI round trip only) and a recorded passing scan of the same image id; CI job moved to Security next to Grype | `test_release.py::TestR5DReleaseGates` (6), CI-job test |
| P2-4 | `verify --identity` decrypted to the default temp dir | `--work-dir` required, private and tmpfs; `decrypt --to` must be tmpfs; `--plaintext-on-disk-ok` is the explicit exception (encrypted workstation disk) | `test_decrypt_requires_tmpfs_unless_disk_is_accepted`, round-trip test |
| P2-5 | upload trusted the manifest | `verify` (used by upload) checks the age v1 structure of every ciphertext; names bound to the set | `test_upload_refuses_a_plaintext_disguised_by_its_manifest` |
| P2-6 | SQL errors could carry bound values | `hide_parameters=True` on every engine | `test_database_errors_hide_bound_parameters` |
| P3-1 | `ready` created a SQLite file | a missing file is reported `missing:`; nothing is created | `test_readiness_never_creates_a_sqlite_file` |
| P3-2 | no positive PG serve test | `serve_refusals == []` and full readiness on PostgreSQL | `test_serve_behind_proxy_has_no_refusal_on_postgresql` (ran on PG 18.6) |
| P3-3 | systemd dirs / ProtectHome | tmpfiles creates every `ReadWritePaths` dir; `DOCKER_CONFIG=/etc/techi/docker` | `test_every_read_write_path_is_created_by_tmpfiles` |
| P3-4 | no platform check | `verify --expect-platform` (default `linux/amd64`) | `test_only_the_vm_platform_by_default` |
| P3-5 | overstated claims | corrections block in R5B report; edge script wording; README release section | — |
| P3-6 | metadata endpoint reachable | **no Compose network change** (the api needs `egress`); host rule template `deploy/host/docker-user-metadata.rules` + read-only `techi-preflight --check-metadata-block` | `test_metadata_block_check` (3), template test |
| P3-7 | RW state snapshot mount | rationale documented (SQLite `-shm` read marks; `immutable=1` unsafe with a writer); data files proven unchanged | existing snapshot tests |

## 2. Files

**Modified (18):** `.github/workflows/security.yml`, `CLAUDE.md`, `compose.yaml`,
`docs/operations/{local-docker,migration-rehearsal}.md`,
`docs/phase-3/{DOCKER_TOPOLOGY,LINODE_DEPLOYMENT_DESIGN}.md`,
`packages/maq-api/src/maq_api/{app,cli,context,settings}.py`, `…/db/session.py`,
`…/security/{admin_cli,auth}.py`, `packages/maq-api/tests/{test_auth,test_db_copy}.py`,
`pyproject.toml`, `tools/ci/check_ci_policy.py`. (`ci.yml` is back to baseline: the release job
moved to Security.)

**New (24):** as R5-B plus `packages/maq-api/tests/test_host_enrolment.py`, `tests/markers.py`,
`tests/test_public_ip_hygiene.py`, `deploy/runbooks/totp-enrolment.md` (replaces the withdrawn
`totp-enrolment-ssh-tunnel.md`), `deploy/host/docker-user-metadata.rules`, this report.

## 3. Tests and exact outcomes

| Command | Outcome |
|---|---|
| `uv run --frozen pytest -q -p no:cacheprovider` (macOS arm64, Py 3.13) | **1461 passed, 18 skipped** |
| `MAQ_TEST_POSTGRES_URL=… pytest packages/maq-api` on throw-away PostgreSQL 18.6 (removed) | **517 passed, 0 skipped** |
| `tools/ci/edge-rehearsal.sh` (Docker Desktop arm64; image built from this tree; PG 18.6 CI-only) | **EDGE REHEARSAL: PASS**, incl. step 6: forwarded `127.0.0.1` → 401; forwarded admin address → 200 *risk reproduced on the emulation*; no leftovers |
| `techi-backup-run` inside a Linux container on real tmpfs (`/dev/shm`) | dry run exit 0; leftover staging exit 2; docker never called |
| collection with POSIX uid functions removed | 1479 collected, 0 errors |
| `ruff check .` / `ruff format --check .` / `mypy` strict | clean / 290 formatted / 113 files, no issues |
| `check_ci_policy.py` | 0 violations |
| `gitleaks dir .` and `gitleaks git .` | no leaks |
| trading-lock tests (`test_execution_lockdown`, `test_run_loop_safety`) + IP hygiene | 133 passed |

## 4. Explicitly unverified

- **Windows:** no Windows runner here. Tests are written to run there; **PASS is not claimed**
  until `Tests (windows-latest, Python 3.13)` runs on GitHub.
- **NPM itself:** every proxy result is from a Caddy **emulation**. NPM's real headers, its
  `set_real_ip_from` list (B-NPM-1, not re-verified) and its admin UI are untested.
- `grype docker:<tag>` inside `release-artifact`, the amd64 build and `edge-linux` on native
  Linux UIDs: run only when CI runs.
- `ssh-keygen -Y` on the Windows runner (test skipped there).
- systemd units, `DOCKER_CONFIG` with `ProtectHome`, the metadata rule (IPv6 address not
  verified): never applied to a host.
- Real `age` (not approved), S3 (blocked), drills D1/D2/D6.

## 5. Remaining risks

1. Behind NPM, a client in a trusted range can still choose its address: per-IP rate limits
   can be evaded (the global failure delay and per-account lockout still apply). Fix is NPM
   work (restrict `X-Real-IP` trust), separate approval.
2. Host enrolment is not activated: **no admin can complete TOTP enrolment on the VM** until
   the ADR-0015 amendment is accepted (intended fail-closed state; blocks 3.2b go-live).
3. `serve --behind-proxy`'s A-3 check (3.2a code, unchanged) still uses Python's
   `is_private`, which accepts documentation ranges; harmless (unroutable) but inconsistent
   with the stricter preflight.
4. Caddy CI gate stays red (CVE-2026-4738; not bypassed).

## 6. Readiness

- **Windows CI:** prepared; unverified (§4).
- **Backup/restore:** application side corrected and tested with an age stand-in; real
  encryption, off-site upload and drills not done → not production-ready.
- **Security:** P0/P1 resolved locally; one additional exploit path (forwarded loopback) found
  and fixed; residual NPM risk documented.

## 7. GO / NO-GO

| Decision | Verdict |
|---|---|
| Commit R5-B + R5-D | **GO for operator review**; commit only after the operator approves |
| Push to `techi/development` | **Conditional GO** after the commit: expected red `image-caddy` (known); Windows and the new CI jobs are verified by that run, and any failure blocks further steps |
| Phase 3.2b | **NO-GO** (host enrolment activation, PG 18.7, VM RAM, `age`, NPM pin/real_ip, B-REH-1, B-REV-1, B-ADR-1) |
| Production deployment | **NO-GO** |
