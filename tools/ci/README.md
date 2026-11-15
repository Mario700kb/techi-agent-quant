# CI security tooling (Phase 3.2a / M1)

Every gate fails closed; see `.github/workflows/security.yml` and ADR-0015 §16.

| File | Purpose |
|---|---|
| `install-verified-binary.sh` | downloads a GitHub release archive over HTTPS and installs it only if its pinned SHA-256 matches (gitleaks v8.30.1, Grype v0.121.2) |
| `pip-audit/requirements.{in,txt}` | the isolated, hash-pinned `pip-audit` 2.10.1 tool (M0-D2); never part of `uv.lock` |
| `grype_waivers.py` | validates `security/grype-waivers.yaml` (CVE/GHSA id, package, reason, owner, approval and expiry ≤ 90 days) and writes the Grype config; an invalid or expired waiver fails the scan |
| `check_ci_policy.py` | actions pinned by commit SHA, images by digest (or a required `${VAR:?}`), no `pull_request_target`, no `curl \| sh`, no Trivy, no `continue-on-error`, checkout without persisted credentials |
| `check_image.py` | api image policy: UID 10001, no secret env values, read-only root (writes only to `/tmp` and the state volume), no databases / `.env*` / credential files / `.git` / `node_modules`, `BROKER_WRITES_LOCKED` |
| `compose-secret-check.sh` | T-SEC-C02 on native Linux only (file-secret ownership and modes) |
| `compose-rehearsal.sh` | the real `compose.yaml` on native Linux only: migrate, sign-in refusals through Caddy, audit append-only triggers, backup (UID 10001) with audit anchor, restore into a new database, anchor verification and tamper detection |

Regenerating the pip-audit pins (7-day rule: pick the cutoff date 7 days back):

```bash
uv pip compile tools/ci/pip-audit/requirements.in --generate-hashes --universal \
  --python-version 3.11 --exclude-newer <YYYY-MM-DD>T00:00:00Z --no-header \
  -o tools/ci/pip-audit/requirements.txt
```

Changing a pinned binary or image: verify the release's `checksums.txt` against the GitHub asset
digest (and the registry digest against the Docker Hub API), confirm the 7-day rule, record
the values in DECISIONS, then update the workflow env or the `ARG` default. Security-fix
exceptions to the 7-day rule follow the nine criteria of ADR-0015 §16 and are never automatic.
