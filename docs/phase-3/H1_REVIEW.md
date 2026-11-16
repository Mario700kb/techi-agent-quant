# R5-H · H1 review: R5-G security fix commit

> **Historical record (2026-11-16).** "Pushed: No" below describes the state at the time of
> writing. `73e8125` was pushed to `techi/development` in H3-A. CI then passed on Ubuntu and
> Windows, and Security failed only on the known Caddy gate (G-7) (`H3_A_REVIEW.md`). The R5-F
> and R5-G reports were committed later, in the Git closeout. The findings H1-1 … H1-4 and the
> evidence are unchanged.

| | |
|---|---|
| Date | 2026-11-16 |
| Branch | `techi/development` |
| Baseline | `a6f7600` (equal to `origin/techi/development` before the commit) |
| **Commit** | **`73e81254f5d3b3d1ca155bb1f6131eb2554d3a6c`** (`73e8125`) |
| Subject | `fix(security): reject age plugin identities and enforce image pin consistency` |
| Pushed | **No.** The local branch is 1 commit ahead of origin. Pushing needs separate approval. |
| Result | **H1 complete.** H2 needs operator approval. |

Safety constants are unchanged: `BROKER_WRITES_LOCKED: Final = True` (`maq_core/safety.py:46`) and
`HOST_TOTP_ENROLMENT_ACTIVATED: Final = False` (`maq_api/security/admin_cli.py:40`).

## 1. Scope

Working tree before staging: 3 modified files (R5-G) and 2 untracked reports. The commit holds
exactly the 3 files that were in scope:

| File | +/- | Content |
|---|---|---|
| `deploy/techi_ops/backup.py` | +47 −3 | `check_identity_file`, run before every `age -d -i`. `age` gets an absolute identity path. The result reports the identity kind. |
| `tests/test_backupctl.py` | +109 | `TestR5GIdentityPolicy` (14 tests: the 11 from R5-G plus 3 added in this review) |
| `tests/test_ci_security.py` | +39 | `TestImagePinsHaveOneSource` (3 tests) |

**Not committed (operator decision):** `docs/phase-3/R5F_CI_RECOVERY_REPORT.md` and
`docs/phase-3/R5G_DEPLOYMENT_BLOCKERS_REPORT.md` are still untracked. Both were inspected: gitleaks
found nothing, and commit hygiene, which counts public IPv4 addresses, found 0 problems. The R5-G
plan (§7 row 1) proposed committing them together with the code. H1 listed only the 3 code files,
and the commit subject covers the fix only, so the reports were left out. I suggest committing them
with the H2 documentation commit. R5-G §5.2 says "a passphrase-encrypted identity is supported".
That statement is no longer true (§2, finding H1-1). The D-48 amendment should record the change.
`H1_REVIEW.md` (this file) is also uncommitted.

## 2. Review findings: changes made before committing

The R5-G diff passed its own tests: 11 identity-policy tests and 3 pin tests, all green. Reading the
code against `age` 1.1.1 (`cmd/age/parse.go`, `encrypted_keys.go`), I found three gaps in invariant 1,
"plugin identities are refused before any age decryption". I fixed them in the same commit. Each fix
makes the check stricter, and each has a test that fails on the R5-G version.

| # | Finding | Severity | Fix | Test |
|---|---|---|---|---|
| H1-1 | The check **accepted** passphrase-encrypted identity files without looking inside. `age` decrypts such a file and then parses the content with the same parser that builds `AGE-PLUGIN-` identities. An encrypted file could therefore still start a plugin, which bypasses the guard. | Medium. The attacker must be able to write the identity file. Owner, mode and private-directory checks already apply. | Refused. The operator first decrypts the identity onto tmpfs with `age -d -o`. That step uses scrypt only, no plugin. The plaintext then goes through the check. | `test_passphrase_encrypted_identity_is_refused_before_age_runs` (2 cases: binary and armored header). It asserts that `age` is never called and the output directory stays empty. |
| H1-2 | SSH-key detection used `text.lstrip()`. `age` decides "SSH key" from the file's first bytes and skips no whitespace. The two rules disagreed for ` -----BEGIN …`. This could not be exploited: `age` then rejects the line. The check still did not match the parser it protects. | Low | The check uses `data.startswith(...)` on the raw bytes, the same rule as `age`. | `test_anything_else_is_refused[ -----BEGIN …]` |
| H1-3 | `age -i -` reads the identity from **stdin**. A relative path `-` would be checked as the file `./-` while `age` read something else. | Low | `identity = identity.absolute()` before the check, so `age` always gets the checked path. | `test_round_trip_reports_the_identity_kind`: relative input, and it asserts that every `-i` argument is absolute. |
| H1-4 | `test_anything_else_is_refused` used `match="identity"`. Every refusal message contains that word, so the test could not tell the cases apart. | Test quality | Each case now names its expected refusal. | same test, 5 cases |

**Operator impact of H1-1:** none in the documented procedures. `deploy/runbooks/disaster-recovery.md`
§2 and §4 and `deploy/README.md` never use an encrypted identity. The key is kept in the password
manager and on offline media. For a drill on the VM it sits on tmpfs and is removed afterwards. If
you want encrypted identities back, this decision is yours. It would need `age` ≥ 1.2.1 (the
upstream fix), not Ubuntu's 1.1.1, which ties it to H3.

## 3. Validation of the six H1 criteria

| # | Criterion | Result | Evidence |
|---|---|---|---|
| 1 | Plugin identities are refused before any `age` decryption | **PASS** (after H1-1..3) | `decrypt` runs `check_identity_file` before `find_age` and before any `self.run`. `verify --identity` reaches `age` only through `decrypt`. No other `-i` call exists: `seal` runs `age --version` and encrypts to recipients. In the tests, `calls == []` for 3 plugin cases and 2 encrypted cases. Plugin *recipients* (`age1yubikey1…`) never match `RECIPIENT`. |
| 2 | No unsafe fallback to persistent disk | **PASS** | `require_tmpfs` refuses `False` **and** `None` (unreadable mount table). Disk is allowed only with the explicit `--plaintext-on-disk-ok`. `verify --identity` without `--work-dir` is refused, and the work directory must be private and on tmpfs. The temporary directory is created inside it and removed in `finally`. Unchanged since R5-D and covered by `test_decrypt_requires_tmpfs_unless_disk_is_accepted` and `test_real_mount_table_enforces_tmpfs`. |
| 3 | The 11 backup regression tests are meaningful | **PASS**, now 14 | Mutation run: against the R5-G `backup.py`, the 3 new or changed tests fail (4 cases). Against `a6f7600`, 13 of 14 fail. The only pass is `test_plugin_recipients_never_match`, which guards behaviour that already existed. This matches R5-G E-11 (10 of 11 failed). |
| 4 | The 3 digest tests enforce the invariant | **PASS** | I changed tracked files one at a time and restored each from Git. (a) An edge Caddy digest differing from `compose.yaml` fails the Caddy test. (b) An edge Caddy tag change fails it. (c) The 3rd of the 4 PostgreSQL 18.6 digests in `security.yml` differing fails the per-tag test. (d) An 18.6 pin in `compose.linode.yaml` fails the per-tag test and the CI-only test. Coverage: every `caddy:`/`postgres:` digest pin in tracked non-docs files is inside the test's glob set (`compose.yaml` and the edge compose: Caddy 2.11.8; `security.yml` ×4: PG 18.6). |
| 5 | No secret, public IP, database or artifact staged | **PASS** | `check_commit_hygiene.py --staged`: 0 problems (artifacts and routable IPv4). `gitleaks git --staged`: no leaks. Gitleaks full history (58 commits) after the commit: no leaks. The only key-like strings are the existing synthetic `IDENTITY` (`gitleaks:allow`) and the synthetic plugin string. A new test literal first matched the gitleaks `private-key` rule. It is now built from `backup.SSH_PRIVATE`, with no allow-comment needed. |
| 6 | Existing security gates unchanged | **PASS** | `git diff HEAD~1 --name-only` holds the 3 files only. Unchanged: `.github/`, `tools/ci/`, `.gitignore`, `pyproject.toml`, `uv.lock`, `compose*.yaml`, `tests/edge/`, `docker/`, the Grype waivers and both safety constants. |

## 4. Checks run (macOS, local; final content)

| Check | Command | Result |
|---|---|---|
| Full pytest | `uv run pytest` | **1506 passed, 19 skipped** (R5-G 1503/19, plus 3) |
| Backup-focused tests | `uv run pytest tests/test_backupctl.py tests/test_ci_security.py` | 100 passed, 2 skipped (real `age` not installed, D-06; real `/dev/shm` Linux only) |
| Ruff | `ruff check .` / `ruff format --check .` | passed / 291 files formatted |
| Mypy strict | `uv run mypy` | no issues, 113 source files |
| CI policy | `tools/ci/check_ci_policy.py .` | 0 violations |
| Commit hygiene | `check_commit_hygiene.py` and `--staged` | 0 problems / 0 problems |
| Gitleaks | `gitleaks git` (history), `--staged`, `dir` per file | no leaks |

**Not run here:** CI on Ubuntu or Windows (that needs a push), the PostgreSQL 18.6 `maq-api` suite
(no PostgreSQL code changed), and the edge rehearsal (no edge files changed). The new tests use
`posix_only` only where they need modes. The relative-path test uses `monkeypatch.chdir` and works on
Windows paths. **Windows CI is the first remote confirmation.**

## 5. Risks

| Risk | Rating | Note |
|---|---|---|
| Hardware-key (YubiKey, plugin) identities cannot be used for restore | accepted (R5-G) | By design until `age` ≥ 1.2.1 is approved (H3). Use the X25519 offline identity. |
| Passphrase-encrypted identities no longer accepted (H1-1) | low | Not used in any runbook. A drill decrypts the identity onto tmpfs first. Update R5-G §5.2 in H2. |
| Ubuntu `age` 1.1.1 still carries the GHSA-32gq advisory | open | The guard reduces the exposure but does not close the advisory. H3 decides the version. |
| A partial plaintext file stays in `--to` if `age` fails halfway through `decrypt` | low, existing | tmpfs and private only. `verify` removes its work directory. Not changed in H1. Noted for H3 failure handling. |
| The pin tests cover only their glob set | low | A pin added outside it, e.g. under `packages/`, would not be caught. Every current pin is covered. |
| Windows and Ubuntu CI not yet run on `73e8125` | medium until push | Local macOS only. Push approval triggers CI. |

## 6. Rollback

The commit is local only, so no remote state exists:

```bash
git reset --soft HEAD~1      # undo the commit, keep the changes staged (before push)
# after a push (never force-push):
git revert 73e8125
```

The change touches host tooling and tests only. No runtime service, image, migration or
configuration changed, so a revert needs no data step.

## 7. Operator decisions requested

1. **Approve H1**, including the review tightening H1-1..3 (the passphrase-encrypted refusal changes
   behaviour that R5-G documented).
2. **Push** `73e8125` to `techi/development`: separate approval. CI on Ubuntu 3.11/3.13 and Windows
   must then run green.
3. **R5-F and R5-G reports**: commit them with the H2 documentation commit (my suggestion), or
   separately.
4. **Proceed to H2** (PostgreSQL 18.7 Alpine, D-48 amendment).
