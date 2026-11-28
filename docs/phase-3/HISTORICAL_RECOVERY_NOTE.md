# Historical documentation recovery note (A2a.1 Stage 5)

- **Date:** 2026-11-28.
- **Branch:** `techi/docs-recovery`, based on `techi/v0351-release` @ `1a21bd9`.
- **Basis:** operator decision S4-D3 (preserve the 16 uncommitted documentation files; redact the two sensitive
  reports; keep the originals untouched; resolve conflicts without changing historical decisions or ADR statuses)
  and S4-D2 (vulnerability descriptions in Git are reduced to finding id, severity, status, owner and a safe local
  reference).
- **Status of the recovered content:** historical drafts and reports of 2026-11-16 to 2026-11-25. **Nothing here is
  accepted by this recovery.** ADR-0016, ADR-0017 and ADR-0021 stay **Proposed**. D-55 to D-58 (including the
  Revision 2 drafts in `H3_B_GOVERNANCE_DRAFTS.md` §8) stay **drafts**. No ADR status and no historical decision was
  changed.
- **Current state:** these documents do not describe the current system. For that, see
  [PROJECT_STATE.md](../PROJECT_STATE.md) and, once merged from the `techi/docs` branch, `docs/PROJECT_STATE.md`,
  `docs/architecture/AS_IS_ARCHITECTURE.md` and `docs/architecture/TO_BE_ARCHITECTURE.md`.

## 1. Source

All 16 files come from the working copy of the Agent Quant main checkout (`techi/binance-3-4` @ `81d12be`), where
they were uncommitted. Their SHA-256 values were re-checked on 2026-11-28 and equal the Stage 4 register
(`docs/evidence/UNCOMMITTED_WORK_REGISTER.md` on `techi/docs`, items 1–11 and 13–17). The main checkout was only read.

## 2. What was recovered and how

| File | Kind | How |
|---|---|---|
| `docs/adr/0016-mt5-wine-demo-gateway.md` | modified | Revision 2 draft (single Hyper-V VM, MT5/Wine container). Base equal on both branches; working copy taken byte for byte |
| `docs/adr/0017-on-premises-deployment.md` | modified | Revision 2 draft (one Ubuntu VM on a Hyper-V host). Same |
| `docs/phase-3/H2_FINAL_REVIEW.md`, `H2_MT5_WINE_DESIGN.md`, `H3_B_REVIEW.md`, `H3_C_ONPREM_INFRASTRUCTURE.md`, `H3_C_REVIEW.md`, `MT5_CLOUD_OPTIONS.md`, `PHASE_3_REVISED_ROADMAP.md` | modified | "Superseded in part (INFRA-03 Revision 2)" banners; bodies unchanged. Byte for byte |
| `docs/phase-3/H3_B_GOVERNANCE_DRAFTS.md` | modified | New §8: D-56, D-57 and D-58 Revision 2 drafts, the authorization table (§8.4) and the traceability matrix T-01..T-24 (§8.5). Byte for byte |
| `docs/adr/README.md` | modified | **Manual merge.** Started from the `1a21bd9` index (rows 0019 and 0020 unchanged); rows 0016 and 0017 take the Revision 2 titles, status 📝 Proposed (2026-11-16) unchanged; a new row 0021, 📝 Proposed (2026-11-18); and (Lead, Stage 5) a row 0018 that repeats the status recorded in the ADR-0018 file itself (Accepted, operator 2026-11-17). No ADR status was changed |
| `docs/adr/0021-automated-demo-execution.md` | new | Byte for byte. Status Proposed |
| `docs/phase-3/H3_D_POSTPUSH_REPORT.md` | new | Byte for byte |
| `docs/phase-3/G7_REMEDIATION_REVIEW.md` | new | Header note added; one vulnerability list reduced (S4-D2) |
| `docs/phase-3/TECHI_QUANT_UBUNTU_PHASE_A_REPORT.md` | new | **Redacted copy** (§3) with a header note |
| `docs/phase-3/TECHI_QUANT_UBUNTU_B1_INSTALLATION_PREPARATION_REPORT.md` | new | **Redacted copy** (§3) with a header note |

Not recovered here: `dashboard/tsconfig.tsbuildinfo` (a build artefact, ignored by `*.tsbuildinfo` on this branch)
and the ic2b test edit (its own review branch, never merged into a release branch, S4-D4).

## 3. Redactions

Every redaction is marked in place as `[REDACTED: <category>]`. Values are not repeated anywhere in Git. The
unredacted originals stay untracked in the main checkout and in the Stage 2 backup.

| File | Markers | Categories (count) |
|---|---|---|
| `TECHI_QUANT_UBUNTU_PHASE_A_REPORT.md` | 17 | vulnerability and hardening detail (7), host system detail (4), host account detail (3), Docker address (1), port (1), link-local address (1) |
| `TECHI_QUANT_UBUNTU_B1_INSTALLATION_PREPARATION_REPORT.md` | 24 | port (9), vulnerability and hardening detail (5), host account detail (4), link-local address (2), key file path (2), user name (1), host network detail (1) |
| `G7_REMEDIATION_REVIEW.md` | 1 | vulnerability detail (CVE and package list of a non-adopted image) |

Kept on purpose:
- loopback and unspecified addresses (allowed by the publication pattern set);
- the internal gateway port of ADR-0016 and the secret directory and file names, which are already committed in
  deploy and Compose files on `1a21bd9`;
- generic host-hardening design notes (the container-runtime / host-firewall interaction, software versions and
  VM size in the Phase A report, the secret directory layout and operator sudo runbooks): design categories that
  already exist in committed files on `1a21bd9`, with no site-specific value;
- finding ids (G-7, its CVE id, the two fixable zlib CVE ids, RR-*, H3D-8, OD-A*, RK-*), severities and states.

## 4. Things a reader must know

- **Later events.** G-7 was closed on 2026-11-16 by D-59 (a derived edge image; [DECISIONS.md](DECISIONS.md)
  D-59). The "G-7 open" statements in these reports are historical. The VM preparation and bootstrap steps in the
  Phase A and B1 reports were proposals; whether each was executed as written is NOT VERIFIED here.
- **"B1" naming.** In these reports, B1 is the Ubuntu installation preparation of 2026-11-16. It is not the
  program phase "B1 R6.4.1 Safety Remediation" of the A2 roadmap.
- **"The repository is public."** The Phase A and B1 reports say so because Agent Quant history was public at least
  until 2026-11-16; when it became private is NOT VERIFIED. Both repositories are private now.
- **References that now resolve.** Committed files on `1a21bd9` already cite these documents:
  `compose.onprem.yaml`, `compose.onprem.edge.yaml`, `deploy/host/techi-edge-firewall` and
  `tests/test_compose_onprem.py` cite "B1 §…"; `docker/edge/Dockerfile` and `DECISIONS.md` D-59 cite
  `G7_REMEDIATION_REVIEW` §5/§7; ADR-0018 cites D-58 Rev. 2; several MT5 image files cite ADR-0016 Rev. 2.
